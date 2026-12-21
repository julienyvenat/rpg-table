"""Explicit GM publication and protected media delivery; no upstream URLs reach clients."""
import json
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request, Query
from fastapi.responses import Response
from pydantic import Field, model_validator
from sqlalchemy import func
from sqlmodel import Session, select

from rpg_table.actions import Operation, AgentControl, Activity, activity_view
from rpg_table.action_store import digest
from rpg_table.auth import scope
from rpg_table.errors import TableError
from rpg_table.realtime import Room

# Ambience reuses media's audio asset type until media gets a dedicated one; MP3 only.
KINDS = {'scene':('scene',), 'battlemap':('battlemap',), 'token':('portrait',), 'voice':('voice',), 'ambience':('voice',)}
IMAGES = ('image/png', 'image/jpeg')
AUDIO = ('audio/wav', 'audio/mpeg')
MAXIMUM = 8 * 1024 * 1024


class Publication(Operation):
    # Sans asset_ref, une image de scène diffusée par son job : remplacement d'abord, vraie image ensuite (lot 2 des
    # messages guidés, voir media_recovery.py).
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/[0-9a-f-]{36}$')
    kind: Literal['scene','battlemap','token','voice','ambience']
    job_ref: str | None = Field(default=None, pattern=r'^media:job/[0-9a-f-]{36}$')
    visibility: Literal['public','gm'] = 'public'

    @model_validator(mode='after')
    def something_to_publish(self):
        if self.asset_ref is None and self.job_ref is None:
            raise ValueError('asset_ref or job_ref required')
        return self


def legal(value):
    """Preserve attribution without copying prompts, costs or generation parameters."""
    if isinstance(value,list):
        return [legal(item) for item in value[:30] if isinstance(item,dict)]
    if not isinstance(value,dict): return {}
    return {key:value[key] for key in ('license','attribution','modifications') if key in value}


IMAGE_KINDS=('scene','battlemap','token')


def published_image(store,session,ref):
    """Écran salle (lot 1) : le MJ ne montre qu'une image déjà publiée dans la séance, publique ou privée."""
    with store.lock,Session(store.engine) as db:
        return db.exec(select(Activity.id).where(Activity.session_id==session,Activity.type=='media.published',
            Activity.payload['asset_ref'].as_string()==ref,Activity.payload['kind'].as_string().in_(IMAGE_KINDS))).first() is not None


def on_screen(state):
    """L'image que l'écran salle montre en ce moment (imposée ou de pause), sinon None."""
    screen=state.get('screen') or {}
    return (screen.get('content') or {}).get('asset_ref') if screen.get('mode') in ('show','pause') else None


class MediaEvents:
    def __init__(self,rooms):
        self.rooms,self.store,self.hub,self.sources=rooms,rooms.store,rooms.hub,rooms.sources

    def room(self,session):
        return self.rooms.rooms.setdefault(session,Room())

    async def context(self,actor,session,rid,*,gm=False):
        # Une télé rattachée (P-5) lit les publications publiques (rôle joueur imposé par authorize_tv), sans plus.
        if actor['token_use']!='user' and (actor['token_use']!='tv' or gm): raise TableError(403)
        context=await self.hub.authorize(actor,session,rid,permission='write' if gm else 'read',
            gm=gm,running=gm)
        self.store.snapshot(session,context['campaign_ref'],role=context['role'])
        return context

    @staticmethod
    def voice(context,consent=True):
        if context.get('session',{}).get('voice_enabled') is not True:
            raise TableError(409,code='voice_disabled')
        if not consent: raise TableError(403,code='voice_consent_required')

    async def metadata(self,ref,kind,context,rid,*,public):
        ident=self.sources._uuid(ref,'media:asset/')
        value=await self.sources.read('media','/api/v1/assets/'+ident,rid)
        if (value.get('id')!='asset/'+ident or value.get('type') not in KINDS[kind]
                or value.get('campaign_ref')!=context['campaign_ref']
                or value.get('universe_ref')!=context['universe_ref']
                or value.get('mime') not in (AUDIO if kind=='voice' else ('audio/mpeg',) if kind=='ambience' else IMAGES)
                or type(value.get('size_bytes')) is not int or not 1<=value['size_bytes']<=MAXIMUM
                or value.get('url')!='/api/v1/assets/'+ident+'/file'
                or public and value.get('revealed') is not True):
            raise TableError(422)
        provenance=value.get('provenance',{})
        if isinstance(provenance,dict) and 'sources' in provenance: provenance=provenance['sources']
        result={'asset_ref':ref,'kind':kind,'mime':value['mime'],'size_bytes':value['size_bytes'],
            'sources':legal(provenance)}
        if len(json.dumps(result,ensure_ascii=False).encode())>32768: raise TableError(503)
        return result

    @staticmethod
    def same_context(old,new):
        if any(old[key]!=new[key] for key in ('campaign_ref','universe_ref','edition_id')):
            raise TableError(409)

    def persist(self,session,campaign,actor,command,metadata):
        from rpg_table.store import RoomRecord,JournalDelivery
        operation=str(command.operation_id)
        hashed=digest({'kind':'media.publish','body':command.model_dump(mode='json')})
        with self.store.lock,Session(self.store.engine) as db:
            self.store.transaction(db)
            room=db.get(RoomRecord,session)
            if room is None or room.campaign_ref!=campaign: raise TableError(404)
            old=db.get(AgentControl,(session,actor['sub'],operation))
            if old:
                if old.command_hash!=hashed or old.response is None: raise TableError(409)
                return old.response,None
            if self.store.any_operation_used(db,session,actor['sub'],operation): raise TableError(409)
            scope(actor,'write')
            event=self.store._activity(db,room,actor['sub'],'media.published',metadata,command.visibility)
            event.operation_id=operation
            receipt={'operation_id':operation,'event_id':event.id,'seq':event.seq,'asset_ref':command.asset_ref}
            db.add(AgentControl(session_id=session,actor_sub=actor['sub'],operation_id=operation,
                command_hash=hashed,response=receipt))
            db.add(JournalDelivery(event_id=event.id,session_id=session,entry={'event_id':event.id,
                'type':'message','visibility':command.visibility,'text':'Media published','data':metadata}))
            db.commit()
            return receipt,activity_view(event)

    async def publish(self,actor,session,command,rid):
        if command.asset_ref is None:
            return await self.recovery.request(actor,session,command,rid)
        async with self.room(session).lock:
            context=await self.context(actor,session,rid,gm=True)
            if command.kind=='voice': self.voice(context)
            metadata=await self.metadata(command.asset_ref,command.kind,context,rid,public=command.visibility=='public')
            if command.job_ref:
                ident=self.sources._uuid(command.job_ref,'media:job/')
                job=await self.sources.read('media','/api/v1/jobs/'+ident,rid)
                assets=job.get('asset_ids')
                if (job.get('id')!='job/'+ident or job.get('status')!='done'
                        or not isinstance(assets,list) or not 1<=len(assets)<=64
                        or not all(isinstance(ref,str) for ref in assets)
                        or command.asset_ref.removeprefix('media:') not in assets):
                    raise TableError(422)
            current=await self.context(actor,session,rid,gm=True)
            self.same_context(context,current)
            if command.kind=='voice': self.voice(current)
            # Re-read revelation after job/context awaits; an earlier metadata check is not an authorization lease.
            metadata=await self.metadata(command.asset_ref,command.kind,current,rid,public=command.visibility=='public')
            final=await self.context(actor,session,rid,gm=True)
            self.same_context(current,final)
            if command.kind=='voice': self.voice(final)
            receipt,event=self.persist(session,final['campaign_ref'],actor,command,metadata)
            if event: await self.rooms.broadcast(self.room(session),event)
            return receipt

    def publications(self,session,role,*,limit=100,offset=0,asset_ref=None):
        with self.store.lock,Session(self.store.engine) as db:
            query=select(Activity).where(Activity.session_id==session,Activity.type=='media.published')
            if role!='gm': query=query.where(Activity.visibility=='public')
            if asset_ref: query=query.where(Activity.payload['asset_ref'].as_string()==asset_ref)
            total=db.exec(select(func.count()).select_from(query.subquery())).one()
            return db.exec(query.order_by(Activity.seq.desc()).offset(offset).limit(limit)).all(),total

    def witnessed(self,session,actor):
        """Publications publiques qu'un observateur peut lister (OB-11) : celles d'après son admission, et la dernière de
        scène et d'ambiance, que la télé montre encore ; jamais l'historique d'avant (ni voix, ni document)."""
        from rpg_table.hub import witnessed
        rows,_=self.publications(session,'player',limit=10000)
        latest={}
        for row in rows: latest.setdefault(row.payload.get('kind'),row.id)
        return [row for row in rows if witnessed(actor,row.created_at)
                or row.payload.get('kind') in ('scene','ambience') and latest.get(row.payload.get('kind'))==row.id]

    async def listing(self,actor,session,rid,limit,offset,view='default'):
        context=await self.context(actor,session,rid)
        if '_observer' in actor:
            kept=self.witnessed(session,actor)
            rows,total=kept[offset:offset+limit],len(kept)
        else:
            rows,total=self.publications(session,'player' if view=='tv' else context['role'],limit=limit,offset=offset)
        # Paginate before remote reads: historical publication count cannot amplify a request.
        items=[]
        for row in rows:
            try:
                value=await self.metadata(row.payload['asset_ref'],row.payload['kind'],context,rid,
                    public=row.visibility=='public')
            except TableError as error:
                if error.status==422: continue
                raise
            items.append({'event_id':row.id,'seq':row.seq,'visibility':row.visibility,'media':value})
        current=await self.context(actor,session,rid)
        self.same_context(context,current)
        recovery=getattr(self,'recovery',None)
        return {'items':items,'total':total,'limit':limit,'offset':offset,
            'voice_enabled':current.get('session',{}).get('voice_enabled') is True,
            'pending':recovery.waiting(session,'player' if view=='tv' else context['role']) if recovery else []}

    async def file(self,actor,session,ident,rid,*,consent=False,view='default'):
        context=await self.context(actor,session,rid)
        ref='media:asset/'+ident
        rows,_=self.publications(session,'player' if view=='tv' else context['role'],asset_ref=ref,limit=1)
        if '_observer' in actor:
            rows=[row for row in self.witnessed(session,actor) if row.payload['asset_ref']==ref][:1]
        from rpg_table.hub import public_screen
        if not rows and view=='tv' and (public_screen(actor) or context['role']=='gm') \
                and on_screen(self.store.snapshot(session,context['campaign_ref'],role='gm'))==ref:
            # ES-8 : un document privé du MJ n'atteint l'écran salle que pendant que le MJ l'y montre ; jamais un joueur.
            rows,_=self.publications(session,'gm',asset_ref=ref,limit=1)
            rows=[row for row in rows if row.payload['kind'] in IMAGE_KINDS]
        if not rows: raise TableError(404)
        # A private publication cannot bypass a public publication's revelation check for a player.
        row=rows[0]
        kind=row.payload['kind']
        if kind=='voice': self.voice(context,consent)
        try:
            metadata=await self.metadata(ref,kind,context,rid,public=row.visibility=='public')
        except TableError as error:
            if error.status==422: raise TableError(404) from None
            raise
        try:
            headers={'Authorization':'Bearer '+await self.sources._token('media',rid),'X-Request-ID':rid}
            async with httpx.AsyncClient(timeout=5,trust_env=False,follow_redirects=False,
                    transport=self.sources.transports.get('media',self.sources.transport)) as client:
                async with client.stream('GET',self.sources.origins['media']+'/api/v1/assets/'+ident+'/file',headers=headers) as response:
                    if response.status_code!=200: raise TableError(404 if response.status_code==404 else 503)
                    mime=response.headers.get('content-type','').split(';')[0].strip().lower()
                    if mime!=metadata['mime']: raise TableError(503)
                    raw=bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw)>MAXIMUM: raise TableError(503)
            if len(raw)!=metadata['size_bytes']: raise TableError(503)
        except (httpx.HTTPError,ValueError,KeyError,TypeError):
            raise TableError(503) from None
        await self.metadata(ref,kind,context,rid,public=row.visibility=='public')
        current=await self.context(actor,session,rid)
        self.same_context(context,current)
        if kind=='voice': self.voice(current,consent)
        return bytes(raw),metadata['mime']


def attach_media(app,rooms,actor,query):
    service=MediaEvents(rooms)
    app.state.media_events=service

    @app.post('/api/v1/sessions/{ident}/media')
    async def publish(ident:UUID,body:Publication,request:Request):
        query(request,set())
        principal=await actor(request)
        rooms.rate(principal['sub'])
        return await service.publish(principal,str(ident),body,request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/media')
    async def listing(ident:UUID,request:Request,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0),
            view:Literal['default','tv']='default'):
        query(request,{'limit','offset','view'})
        return await service.listing(await actor(request),str(ident),request.state.request_id,limit,offset,view)

    @app.get('/api/v1/sessions/{ident}/media/{asset}/file')
    async def file(ident:UUID,asset:UUID,request:Request,view:Literal['default','tv']='default'):
        query(request,{'view'})
        raw,mime=await service.file(await actor(request),str(ident),str(asset),request.state.request_id,
            consent=request.headers.get('X-Voice-Consent')=='true',view=view)
        return Response(raw,media_type=mime,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})

    return service
