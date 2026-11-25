"""One durable public stage, explicitly controlled by the campaign GM."""
from copy import deepcopy
import json
from time import time
from typing import Literal
from uuid import UUID,uuid4

import httpx
from fastapi import Query,Request
from fastapi.responses import Response
from pydantic import Field,StrictInt
from sqlmodel import Session,select

from .actions import Operation,Activity,AgentControl
from .action_store import digest
from .auth import scope,bounded_json
from .errors import TableError
from .media_events import IMAGES,AUDIO,MAXIMUM,legal
from .store import RoomRecord
from .realtime import Room

class StageCommand(Operation):
    expected_version:StrictInt=Field(ge=0)
    channel:Literal['image','music','voice','npc','all']
    action:Literal['show','hide','play','pause','stop']
    asset_ref:str|None=Field(default=None,pattern=r'^media:asset/[0-9a-f-]{36}$')
    npc_ref:str|None=Field(default=None,pattern=r'^codex:npc/[a-z0-9]+(?:[_-][a-z0-9]+)*$')
    npc_revision:StrictInt|None=Field(default=None,ge=1)
    fields:list[Literal['role','appearance','body']]=Field(default_factory=list,max_length=3)
    volume:float=Field(default=.35,ge=0,le=1,allow_inf_nan=False)
    loop:bool=True
    lang:Literal['fr','en']='fr'


def empty():return {'version':0,'image':None,'music':None,'voice':None,'npc':None}

def text(value,lang,limit=2000):
    if isinstance(value,str):return value[:limit]
    if isinstance(value,dict):return next((value[k][:limit] for k in ('text',lang,'fr','en') if isinstance(value.get(k),str)), '')
    return ''

def npc_card(value,ref,fields,lang):
    if type(value.get('revision')) is not int or not isinstance(value.get('data') or {},dict):raise TableError(503)
    card={'name':text(value.get('name'),lang,200)}
    for field in fields:card[field]=text(value.get('body') if field=='body' else (value.get('data') or {}).get(field),lang)
    return {'ref':ref,'revision':value['revision'],'card':card}

class Presentation:
    def __init__(self,rooms):
        self.rooms,self.store,self.hub,self.sources=rooms,rooms.store,rooms.hub,rooms.sources

    async def context(self,actor,ident,rid,gm=False):
        if actor.get('token_use')!='user':raise TableError(403)
        ctx=await self.hub.authorize(actor,ident,rid,permission='write' if gm else 'read',gm=gm,running=True)
        self.store.snapshot(ident,ctx['campaign_ref'],role=ctx['role'])
        return ctx

    async def final(self,actor,ident,rid,old,gm=False):
        ctx=await self.context(actor,ident,rid,gm)
        if any(ctx[k]!=old[k] for k in ('campaign_ref','universe_ref','edition_id')):raise TableError(409)
        scope(actor,'write' if gm else 'read')
        return ctx

    def latest(self,db,ident):
        row=db.exec(select(Activity).where(Activity.session_id==ident,Activity.type=='presentation.updated').order_by(Activity.seq.desc()).limit(1)).first()
        return deepcopy(row.payload) if row else empty()

    async def metadata(self,ref,channel,ctx,rid,*,public=True):
        ident=self.sources._uuid(ref,'media:asset/')
        value=await self.sources.read('media','/api/v1/assets/'+ident,rid)
        kinds={'image':('scene','cover','portrait','battlemap'),'music':('music',),'voice':('voice',)}
        if (value.get('id')!='asset/'+ident or value.get('campaign_ref')!=ctx['campaign_ref']
                or value.get('universe_ref')!=ctx['universe_ref'] or value.get('type') not in kinds[channel]
                or value.get('mime') not in (IMAGES if channel=='image' else AUDIO)
                or type(value.get('size_bytes')) is not int or not 0<value['size_bytes']<=MAXIMUM
                or value.get('url')!='/api/v1/assets/'+ident+'/file' or public and value.get('revealed') is not True):raise TableError(422)
        return {'asset_ref':ref,'label':text(value.get('title'), 'fr',200) or text(value.get('display_title'),'fr',200) or 'Média',
                'mime':value['mime'],'size_bytes':value['size_bytes'],'sources':legal(value.get('provenance',{}))}

    async def visible(self,state,ctx,rid):
        result=deepcopy(state)
        for channel in ('image','music','voice'):
            item=result[channel]
            if item is None:continue
            if channel=='voice' and ctx['session'].get('voice_enabled') is not True:
                result[channel]=None;continue
            try:meta=await self.metadata(item['asset_ref'],channel,ctx,rid,public=True)
            except TableError as error:
                if error.status==422:result[channel]=None;continue
                raise
            result[channel]=item|meta
        if result['npc']:
            try:
                value=await self.sources.npc(result['npc']['ref'],ctx,rid)
                if value.get('revision')!=result['npc']['revision']:result['npc']=None
            except TableError as error:
                if error.status==422:result['npc']=None
                else:raise
        return result

    async def get(self,actor,ident,rid):
        ctx=await self.context(actor,ident,rid)
        with Session(self.store.engine) as db:state=self.latest(db,ident)
        state=await self.visible(state,ctx,rid)
        current=await self.final(actor,ident,rid,ctx)
        enabled=current['session'].get('voice_enabled') is True
        if not enabled:state['voice']=None
        if state['npc']:state['npc']={'card':state['npc']['card']}
        return state|{'server_time':time(),'voice_enabled':enabled}

    async def reveal(self,ref,channel,ctx,rid,actor,session):
        # Choosing Diffuser is the explicit publication action, including an imported private file.
        await self.metadata(ref,channel,ctx,rid,public=False)
        asset=await self.sources.read('media','/api/v1/assets/'+ref.split('/')[-1],rid)
        if asset.get('revealed') is not True:
            token=await self.sources._token('media',rid,scopes=['media:generate'])
            await self.final(actor,session,rid,ctx,True)
            async with httpx.AsyncClient(timeout=5,follow_redirects=False,trust_env=False,
                    transport=self.sources.transports.get('media',self.sources.transport)) as client:
                await bounded_json(client,'PATCH',self.sources.origins['media']+'/api/v1/presentation-assets/'+ref.split('/')[-1]+'/visibility',
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':rid},
                    json={'operation_id':str(uuid4()),'expected_version':asset.get('visibility_version'),'revealed':True,'owner_sub':actor['sub'],'campaign_ref':ctx['campaign_ref']})
        return await self.metadata(ref,channel,ctx,rid,public=True)

    async def command(self,actor,ident,body,rid):
        async with self.rooms.rooms.setdefault(ident,Room()).lock:
            ctx=await self.context(actor,ident,rid,True)
            operation=str(body.operation_id);hashed=digest({'kind':'presentation','body':body.model_dump(mode='json')})
            with Session(self.store.engine) as db:
                old=db.get(AgentControl,(ident,actor['sub'],operation))
                if old:
                    if old.command_hash!=hashed:raise TableError(409)
                    receipt=deepcopy(old.response)
                else:receipt=None
                current=self.latest(db,ident)
            if receipt is not None:
                await self.final(actor,ident,rid,ctx,True)
                return receipt
            if current['version']!=body.expected_version:raise TableError(409)
            state=deepcopy(current);channel=body.channel;action=body.action
            if channel=='all':
                if action!='stop':raise TableError(422)
                state=empty()
            elif channel=='image':
                if action=='hide':state['image']=None
                elif action=='show' and body.asset_ref:state['image']=await self.reveal(body.asset_ref,channel,ctx,rid,actor,ident)
                else:raise TableError(422)
            elif channel=='npc':
                if action=='hide':state['npc']=None
                elif action=='show' and body.npc_ref:
                    value=await self.sources.npc(body.npc_ref,ctx,rid,lang=body.lang)
                    if body.npc_revision is not None and value.get('revision')!=body.npc_revision:raise TableError(409)
                    state['npc']=npc_card(value,body.npc_ref,body.fields,body.lang)
                else:raise TableError(422)
            elif channel in ('music','voice'):
                item=state[channel]
                if action=='stop':state[channel]=None
                elif channel=='music' and action=='pause' and item:
                    item['position']+=max(0,time()-item['started_at']) if item['playing'] else 0
                    item['playing']=False;item['started_at']=None
                elif action=='play':
                    if channel=='voice' and ctx['session'].get('voice_enabled') is not True:raise TableError(409,code='voice_disabled')
                    ref=body.asset_ref or (item or {}).get('asset_ref')
                    if not ref:raise TableError(422)
                    meta=await self.reveal(ref,channel,ctx,rid,actor,ident)
                    resume=channel=='music' and item and item['asset_ref']==ref and item['playing'] is False
                    state[channel]=meta|{'playing':True,'position':item['position'] if resume else 0,'started_at':time(),
                        'loop':body.loop if channel=='music' else False,'volume':body.volume,'play_id':str(uuid4())}
                else:raise TableError(422)
            state=await self.visible(state,ctx,rid)
            final=await self.final(actor,ident,rid,ctx,True)
            if final['session'].get('voice_enabled') is not True:
                if channel=='voice' and action=='play':raise TableError(409,code='voice_disabled')
                state['voice']=None
            state['version']=current['version']+1
            with self.store.lock,Session(self.store.engine) as db:
                self.store.transaction(db)
                room=db.get(RoomRecord,ident)
                if not room or room.campaign_ref!=ctx['campaign_ref']:raise TableError(404)
                if self.latest(db,ident)['version']!=current['version'] or self.store.any_operation_used(db,ident,actor['sub'],operation):raise TableError(409)
                scope(actor,'write')
                event=self.store._activity(db,room,actor['sub'],'presentation.updated',state,'gm')
                event.operation_id=operation
                receipt={'version':state['version'],'event_id':event.id,'operation_id':operation}
                db.add(AgentControl(session_id=ident,actor_sub=actor['sub'],operation_id=operation,command_hash=hashed,response=receipt));db.commit()
            # Projection clients poll the bounded public endpoint, never the privileged GM websocket.
            return receipt

    async def file(self,actor,ident,asset,rid,consent):
        state=await self.get(actor,ident,rid)
        item=next((state[ch] for ch in ('image','music','voice') if state[ch] and state[ch]['asset_ref']=='media:asset/'+asset),None)
        if item is None:raise TableError(404)
        if item['mime'] in AUDIO and not consent:raise TableError(403)
        token=await self.sources._token('media',rid)
        async with httpx.AsyncClient(timeout=10,trust_env=False,follow_redirects=False,
                transport=self.sources.transports.get('media',self.sources.transport)) as client:
            async with client.stream('GET',self.sources.origins['media']+'/api/v1/assets/'+asset+'/file',
                    headers={'Authorization':'Bearer '+token,'X-Request-ID':rid,'Accept-Encoding':'identity'}) as response:
                if response.status_code!=200 or response.headers.get('content-type','').split(';')[0]!=item['mime']:raise TableError(503)
                raw=bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw)>MAXIMUM:raise TableError(503)
        if len(raw)!=item['size_bytes']:raise TableError(503)
        latest=await self.get(actor,ident,rid)
        if not any(latest[ch] and latest[ch]['asset_ref']==item['asset_ref'] for ch in ('image','music','voice')):raise TableError(404)
        scope(actor,'read')
        return bytes(raw),item['mime']


def attach_presentation(app,rooms,actor,query):
    service=Presentation(rooms);app.state.presentation=service
    @app.get('/api/v1/sessions/{ident}/presentation')
    async def get(ident:UUID,request:Request):
        query(request,set());return await service.get(await actor(request),str(ident),request.state.request_id)
    @app.post('/api/v1/sessions/{ident}/presentation')
    async def update(ident:UUID,body:StageCommand,request:Request):
        query(request,set());who=await actor(request);rooms.rate(who['sub'])
        return await service.command(who,str(ident),body,request.state.request_id)
    @app.get('/api/v1/sessions/{ident}/presentation/files/{asset}')
    async def file(ident:UUID,asset:UUID,request:Request):
        query(request,set());raw,mime=await service.file(await actor(request),str(ident),str(asset),request.state.request_id,request.headers.get('X-Voice-Consent')=='true')
        return Response(raw,media_type=mime,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    @app.get('/api/v1/sessions/{ident}/presentation/choices')
    async def choices(ident:UUID,request:Request,offset:int=Query(0,ge=0)):
        query(request,{'offset'});who=await actor(request);ctx=await service.context(who,str(ident),request.state.request_id,True)
        page=await service.sources.read('media','/api/v1/assets',request.state.request_id,
            params={'campaign_ref':ctx['campaign_ref'],'universe_ref':ctx['universe_ref'],'limit':50,'offset':offset,'lang':'fr'})
        if not isinstance(page.get('items'),list) or type(page.get('total')) is not int or page['total']<0 or len(page['items'])>50:raise TableError(503)
        items=[]
        for row in page['items']:
            if not isinstance(row,dict) or row.get('campaign_ref')!=ctx['campaign_ref'] or row.get('universe_ref')!=ctx['universe_ref']:raise TableError(503)
            if (row.get('mime') not in (*IMAGES,*AUDIO) or row.get('type') not in ('scene','portrait','cover','battlemap','music','voice')
                    or type(row.get('size_bytes')) is not int or not 0<row['size_bytes']<=MAXIMUM):continue
            ref='media:'+row.get('id','');service.sources._uuid(ref,'media:asset/')
            items.append({'ref':ref,'label':text(row.get('title'),'fr',200) or 'Média','type':row['type']})
        await service.final(who,str(ident),request.state.request_id,ctx,True)
        return {'items':items,'total':page['total'],'offset':offset,'limit':50}

    @app.get('/api/v1/sessions/{ident}/presentation/npc-preview')
    async def npc_preview(ident:UUID,request:Request,
            npc_ref:str=Query(pattern=r'^codex:npc/[a-z0-9]+(?:[_-][a-z0-9]+)*$',max_length=128),
            fields:str=Query(default='',max_length=32)):
        query(request,{'npc_ref','fields'})
        selected=fields.split(',') if fields else []
        if len(set(selected))!=len(selected) or set(selected)-{'role','appearance','body'}:raise TableError(422)
        who=await actor(request);ctx=await service.context(who,str(ident),request.state.request_id,True)
        value=await service.sources.npc(npc_ref,ctx,request.state.request_id,lang='fr')
        card=npc_card(value,npc_ref,selected,'fr')
        await service.final(who,str(ident),request.state.request_id,ctx,True)
        return card

    @app.post('/api/v1/sessions/{ident}/presentation/import')
    async def upload(ident:UUID,request:Request,operation_id:UUID,kind:Literal['scene','music','voice'],
                     title:str=Query(min_length=1,max_length=200),credit:str=Query(default='',max_length=1000)):
        query(request,{'operation_id','kind','title','credit'})
        who=await actor(request);rooms.rate(who['sub']);ctx=await service.context(who,str(ident),request.state.request_id,True)
        raw=bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw)>MAXIMUM:raise TableError(413)
        token=await service.sources._token('media',request.state.request_id,scopes=['media:generate'])
        await service.final(who,str(ident),request.state.request_id,ctx,True)
        async with httpx.AsyncClient(timeout=30,trust_env=False,follow_redirects=False,
                transport=service.sources.transports.get('media',service.sources.transport)) as client:
            result=await bounded_json(client,'POST',service.sources.origins['media']+'/api/v1/presentation-assets',
                params={'operation_id':str(operation_id),'kind':kind,'title':title,'credit':credit,'owner_sub':who['sub'],
                    'campaign_ref':ctx['campaign_ref'],'universe_ref':ctx['universe_ref'],'lang':'fr'},content=bytes(raw),
                headers={'Authorization':'Bearer '+token,'X-Request-ID':request.state.request_id,'Content-Type':request.headers.get('content-type','')})
        await service.final(who,str(ident),request.state.request_id,ctx,True)
        try: service.sources._uuid(result['asset_ref'],'media:asset/')
        except (KeyError,TypeError,TableError):raise TableError(503) from None
        return {'asset_ref':result['asset_ref'],'label':title,'type':kind}
    return service
