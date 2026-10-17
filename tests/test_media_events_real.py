"""Actual jobs/revelation/files and authority over HTTP; deterministic image/audio providers only."""
from time import monotonic,sleep,time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session,select

from rpg_table.api.app import create_app
from rpg_table.auth import bearer
from rpg_table.config import Settings
from rpg_table.errors import TableError
from rpg_table.media_events import attach_media
from rpg_table.store import JournalDelivery
from tests.support.battlemap_stack import Stack,battlemap_seed,missing_reason
from tests.test_rooms import resume,until


def ready_app(settings):
    app=create_app(settings)
    if not getattr(app.state,'media_events',None):
        async def actor(request):return await app.state.identity.verify(bearer(request.headers))
        def query(request,allowed):
            if set(request.query_params)-allowed:raise TableError(422)
        attach_media(app,app.state.rooms,actor,query)
    return app


def test_actual_generated_images_voice_publication_optin_revoke_and_restart(tmp_path):
    reason=missing_reason()
    if reason:pytest.skip(reason)
    stack=Stack(tmp_path).start()
    try:
        battlemap_seed(stack)
        secret=tmp_path/'table.secret';secret.touch(mode=0o600);secret.write_text(stack.seed['table_secret'])
        settings=Settings(database_url='sqlite:///'+str(tmp_path/'table.sqlite'),development=True,
            issuer=stack.urls['hub'],jwks_url=stack.urls['hub']+'/.well-known/jwks.json',hub_origin=stack.urls['hub'],
            hub_secret_file=secret,**{key+'_origin':stack.urls[key] for key in ('media','rules','characters','codex')})
        gm={'Authorization':'Bearer '+stack.user_token('admin','table')}
        player={'Authorization':'Bearer '+stack.user_token('alice','table')}
        base='/api/v1/sessions/'+stack.seed['session_id']
        media_token=stack.user_token('admin','media')
        def job(kind):
            body={'campaign_ref':stack.hub['campaign_id'],'universe_ref':'codex:universe/aria'}
            if kind=='scene':body|={'provider':'fake-image','image':{'type':'scene','prompt':'GM_SECRET image prompt','width':64,'height':64}}
            else:body|={'provider':'fake-speech','speech':{'text':'A real generated tone','voice_id':'alloy','lang':'en','format':'wav'}}
            response=stack.api('media','POST','/api/v1/'+('images' if kind=='scene' else 'speech'),media_token,json=body)
            deadline=monotonic()+20
            while monotonic()<deadline:
                value=stack.api('media','GET',response.headers['location'],media_token).json()
                if value['status']=='done':return value
                assert value['status']!='failed',value
                sleep(.1)
            pytest.fail('Real media job did not complete')
        scene,voice=job('scene'),job('voice')
        scene_ref='media:'+scene['asset_ids'][0];voice_ref='media:'+voice['asset_ids'][0]
        def reveal(ref,revealed):
            route='/api/v1/assets/'+ref.split('/')[-1]
            value=stack.api('media','GET',route,media_token).json()
            return stack.api('media','PATCH',route+'/visibility',media_token,json={
                'operation_id':str(uuid4()),'expected_version':value['visibility_version'],'revealed':revealed})
        def publish(ref,kind,**extra):return {'operation_id':str(uuid4()),'asset_ref':ref,'kind':kind,**extra}
        app=ready_app(settings)
        with TestClient(app) as client:
            assert client.post(base+'/table',headers=gm).status_code==201
            command=publish(scene_ref,'scene',job_ref='media:'+scene['id'])
            assert client.post(base+'/media',headers=gm,json=command).status_code==422
            reveal(scene_ref,True)
            assert client.post(base+'/media',headers=player,json=command).status_code==403
            with client.websocket_connect(base+'/ws',headers=player,subprotocols=['rpg-table.v1']) as ws:
                resume(ws)
                response=client.post(base+'/media',headers=gm,json=command)
                assert response.status_code==200,response.text
                receipt=response.json()
                event=until(ws,'media.published')
                assert event['event_id']==receipt['event_id'] and 'GM_SECRET' not in str(event)
            assert client.post(base+'/media',headers=gm,json=command).json()==receipt
            assert client.post(base+'/media',headers=gm,json=command|{'visibility':'gm'}).status_code==409
            for ref,kind in [(stack.seed['map'],'battlemap'),(stack.seed['portrait'],'token')]:
                result=client.post(base+'/media',headers=gm,json=publish(ref,kind))
                assert result.status_code==200,result.text
            private=client.post(base+'/media',headers=gm,json=publish(stack.seed['concealed'],'battlemap',visibility='gm'))
            assert private.status_code==200,private.text
            assert client.get(base+'/media',headers=player).json()['total']==3
            file_path=base+'/media/'+scene_ref.split('/')[-1]+'/file'
            downloaded=client.get(file_path,headers=player)
            assert downloaded.status_code==200 and downloaded.content.startswith(b'\x89PNG'),downloaded.text
            assert 'token' not in downloaded.headers and downloaded.headers['cache-control']=='no-store'
            concealed=base+'/media/'+stack.seed['concealed'].split('/')[-1]+'/file'
            assert client.get(concealed,headers=player).status_code==404
            assert client.get(concealed,headers=gm).status_code==200
            reveal(voice_ref,True)
            audio_command=publish(voice_ref,'voice',job_ref='media:'+voice['id'])
            assert client.post(base+'/media',headers=gm,json=audio_command).status_code==409
            hub_auth={'Authorization':'Bearer '+stack.user_token('admin','hub')}
            context_url=stack.urls['hub']+base+'/context'
            context=httpx.get(context_url,headers=hub_auth).json()
            enabled=httpx.patch(stack.urls['hub']+base,headers=hub_auth,
                json={'expected_version':context['session']['version'],'voice_enabled':True})
            assert enabled.status_code==200,enabled.text
            audio=client.post(base+'/media',headers=gm,json=audio_command)
            assert audio.status_code==200,audio.text
            audio_path=base+'/media/'+voice_ref.split('/')[-1]+'/file'
            assert client.get(audio_path,headers=player).status_code==403
            played=client.get(audio_path,headers=player|{'X-Voice-Consent':'true'})
            assert played.status_code==200 and played.content.startswith(b'RIFF'),played.text
            disabled=httpx.patch(stack.urls['hub']+base,headers=hub_auth,
                json={'expected_version':enabled.json()['version'],'voice_enabled':False})
            assert disabled.status_code==200,disabled.text
            assert client.get(audio_path,headers=player|{'X-Voice-Consent':'true'}).status_code==409
            # Drive the real hub journal route, proving legal entry type and stable event deduplication.
            async def deliver():
                for row in app.state.store.pending(time()):
                    value=await app.state.hub.append(row.session_id,row.entry,str(uuid4()))
                    assert value['event_id']==row.event_id
                    app.state.store.delivery(row.event_id,sent=True)
            client.portal.call(deliver)
            with Session(app.state.store.engine) as db:
                delivery=db.get(JournalDelivery,receipt['event_id'])
            async def repeat_delivery():
                for _ in range(2):
                    assert (await app.state.hub.append(delivery.session_id,delivery.entry,str(uuid4())))['event_id']==receipt['event_id']
            client.portal.call(repeat_delivery)
            journal=httpx.get(stack.urls['hub']+base+'/journal',headers=hub_auth)
            assert journal.status_code==200,journal.text
            assert sum(item['event_id']==receipt['event_id'] for item in journal.json()['items'])==1
        with TestClient(ready_app(settings)) as client:
            assert client.post(base+'/media',headers=gm,json=command).json()==receipt
            assert client.get(base+'/media',headers=player).json()['total']==4
            reveal(scene_ref,False)
            assert client.get(file_path,headers=player).status_code==404
            assert all(item['media']['asset_ref']!=scene_ref for item in client.get(base+'/media',headers=player).json()['items'])
            stack.hub_cmd(op='exclude_alice')
            assert client.get(base+'/media',headers=player).status_code==404
            stack.procs['hub'].terminate();stack.procs['hub'].wait(timeout=10)
            assert client.get(file_path,headers=gm).status_code==503
    finally:stack.stop()
