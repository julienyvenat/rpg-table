"""Publication transaction and opt-in boundaries; only this unit fixture doubles media."""
from time import time
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session,select

from rpg_table.auth import bearer
from rpg_table.media_events import attach_media
from rpg_table.sources import Sources
from rpg_table.store import JournalDelivery
from tests.test_rooms import live,auth,path,resume,until


@pytest.fixture
def media(live):
    ref='media:asset/'+str(uuid4());ident=ref.split('/')[-1]
    value={'id':'asset/'+ident,'type':'scene','mime':'image/png','size_bytes':4,'campaign_ref':live.campaign.id,
        'universe_ref':'codex:universe/aria','url':'/api/v1/assets/'+ident+'/file','revealed':True,
        'provenance':{'license':'CC0','prompt':'GM_SECRET_PROMPT'}}
    requests=[]
    def remote(request):
        requests.append(request)
        if request.url.path.endswith('/file'): return httpx.Response(200,content=b'data',headers={'content-type':value['mime']})
        return httpx.Response(200,json=value)
    sources=Sources(live.settings,transport=httpx.MockTransport(remote))
    async def token(*args,**kwargs): return 'UNIT_MACHINE_TOKEN'
    sources._token=token
    live.app.state.rooms.sources=sources
    async def actor(request):return await live.app.state.identity.verify(bearer(request.headers))
    def query(request,allowed):
        from rpg_table.errors import TableError
        if set(request.query_params)-allowed:raise TableError(422)
    service=getattr(live.app.state,'media_events',None)
    if service: service.sources=sources
    else: service=attach_media(live.app,live.app.state.rooms,actor,query)
    return live,service,ref,value,requests


def command(ref,**extra):
    return {'operation_id':str(uuid4()),'asset_ref':ref,'kind':'scene',**extra}


def test_explicit_gm_publication_private_filter_websocket_receipt_and_journal(media):
    live,service,ref,value,requests=media
    route=path(live,'media');body=command(ref)
    assert live.client.post(route,headers=auth(live,'alice'),json=body).status_code==403
    with live.client.websocket_connect(path(live),headers=auth(live,'alice'),subprotocols=['rpg-table.v1']) as ws:
        resume(ws)
        result=live.client.post(route,headers=auth(live),json=body)
        assert result.status_code==200,result.text
        event=until(ws,'media.published')
        assert event['event_id']==result.json()['event_id']
        assert 'GM_SECRET' not in str(event)
    assert live.client.post(route,headers=auth(live),json=body).json()==result.json()
    assert live.client.post(route,headers=auth(live),json=body|{'visibility':'gm'}).status_code==409
    secret=command(ref,visibility='gm')
    assert live.client.post(route,headers=auth(live),json=secret).status_code==200
    assert live.client.get(route,headers=auth(live,'alice')).json()['total']==1
    assert live.client.get(route,headers=auth(live)).json()['total']==2
    url=route+'/'+ref.split('/')[-1]+'/file'
    assert live.client.get(url,headers=auth(live,'alice')).content==b'data'
    value['revealed']=False
    assert live.client.get(url,headers=auth(live,'alice')).status_code==404
    assert live.client.get(route,headers=auth(live,'alice')).json()['items']==[]
    assert live.client.get(url,headers=auth(live)).content==b'data'
    assert live.client.post(route,headers=auth(live),json=body).status_code==422
    with Session(live.app.state.store.engine) as db:
        rows=db.exec(select(JournalDelivery)).all()
        assert len(rows)==2
        public=next(row for row in rows if row.event_id==result.json()['event_id'])
        assert public.entry['type']=='message'
    assert all(request.url.host=='media.jdr.yvenat.eu' and request.headers['authorization']=='Bearer UNIT_MACHINE_TOKEN' for request in requests)


def test_voice_requires_live_session_optin_and_explicit_browser_consent(media):
    from rpg_hub.core.sessions import GameSession
    live,service,ref,value,_=media
    value.update(type='voice',mime='audio/wav')
    route=path(live,'media');body=command(ref,kind='voice')
    assert live.client.post(route,headers=auth(live),json=body).status_code==409
    with Session(live.accounts.engine) as db:
        game=db.get(GameSession,'session/'+live.session_id);game.voice_enabled=True;db.add(game);db.commit()
    assert live.client.post(route,headers=auth(live),json=body).status_code==200
    url=route+'/'+ref.split('/')[-1]+'/file'
    assert live.client.get(url,headers=auth(live,'alice')).status_code==403
    assert live.client.get(url,headers=auth(live,'alice')|{'X-Voice-Consent':'true'}).content==b'data'
    with Session(live.accounts.engine) as db:
        game=db.get(GameSession,'session/'+live.session_id);game.voice_enabled=False;db.add(game);db.commit()
    assert live.client.get(url,headers=auth(live,'alice')|{'X-Voice-Consent':'true'}).status_code==409


@pytest.mark.parametrize('field,invalid',[('campaign_ref','campaign/other'),('universe_ref','codex:universe/other'),
    ('type','portrait'),('mime','image/svg+xml'),('url','https://evil.invalid/file'),('size_bytes',8388609)])
def test_invalid_reference_context_type_and_bounded_format(media,field,invalid):
    live,_,ref,value,_=media
    value[field]=invalid
    assert live.client.post(path(live,'media'),headers=auth(live),json=command(ref)).status_code==422
    assert live.client.get(path(live,'media'),headers=auth(live)).json()['total']==0


def test_media_requested_sse_and_reconciliation_are_private_without_aborting():
    import asyncio
    import json
    from types import SimpleNamespace
    from rpg_table.agent_client import AgentClient
    from tests.test_agent_client import Tokens
    value={'turn_id':str(uuid4()),'seq':2,'event_visibility':'all','job_id':'job/'+str(uuid4()),'kind':'image','status':'queued'}
    assert AgentClient.frame('media.requested',value)['visibility']=='gm'
    assert AgentClient.frame('media.failed',value|{'code':'provider_rejected'})['visibility']=='gm'
    client=AgentClient(SimpleNamespace(gm_agents_origin='https://gm.example'),None)
    async def request(*args,**kwargs):
        return {'turn_id':value['turn_id'],'status':'completed','events':[
            {'seq':2,'event':'media.requested','visibility':'all','data':value}]}
    client.request=request
    assert asyncio.run(client.lookup_turn(str(uuid4()),str(uuid4()),'user/'+str(uuid4()),'rid'))[2][0]['visibility']=='gm'
    wire=''.join('id: '+str(seq)+'\nevent: '+kind+'\ndata: '+json.dumps(value|{'seq':seq})+'\n\n'
        for seq,kind in [(1,'media.requested'),(2,'media.failed'),(3,'turn.completed')])
    streamed=AgentClient(SimpleNamespace(gm_agents_origin='https://gm.example'),Tokens(),
        transport=httpx.MockTransport(lambda request:httpx.Response(200,content=wire,
            headers={'content-type':'text/event-stream'})))
    async def collect():return [item async for item in streamed.stream(str(uuid4()),{},'rid')]
    events=asyncio.run(collect())
    assert [item['event'] for item in events]==['media.requested','media.failed','turn.completed']
    assert [item['visibility'] for item in events]==['gm','gm','public']


def test_revelation_revoked_between_publication_checks_leaves_no_event(media):
    live,service,ref,value,_=media
    original=service.sources.read
    calls=[]
    async def revoke(*args,**kwargs):
        calls.append(1)
        if len(calls)==2:value['revealed']=False
        return await original(*args,**kwargs)
    service.sources.read=revoke
    response=live.client.post(path(live,'media'),headers=auth(live),json=command(ref))
    assert response.status_code==422,response.text
    assert live.client.get(path(live,'events'),headers=auth(live)).json()['total']==0


def test_operation_namespace_job_mismatch_and_bounded_file_response(media):
    live,service,ref,value,_=media
    body=command(ref)
    assert live.client.post(path(live,'media'),headers=auth(live),json=body|{'job_ref':'media:job/'+str(uuid4())}).status_code==422
    assert live.client.post(path(live,'media'),headers=auth(live),json=body).status_code==200
    assert live.client.post(path(live,'chat'),headers=auth(live),json={'operation_id':body['operation_id'],'text':'collision'}).status_code==409
    for status,content,mime in [(302,b'',value['mime']),(200,b'x'*8388609,value['mime']),(200,b'data','text/html')]:
        service.sources.transport=httpx.MockTransport(lambda request:httpx.Response(status,content=content,headers={'content-type':mime})
            if request.url.path.endswith('/file') else httpx.Response(200,json=value))
        response=live.client.get(path(live,'media/'+ref.split('/')[-1]+'/file'),headers=auth(live))
        assert response.status_code==503,response.text
