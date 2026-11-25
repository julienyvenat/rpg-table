import pytest,httpx
from uuid import uuid4
from sqlmodel import Session
from tests.test_rooms import live,auth,path
from tests.test_browser_revocation import signed_browser
from rpg_table.sources import Sources

@pytest.fixture
def stage(live):
 sources=Sources(live.settings,hub=live.app.state.hub)
 asset=str(uuid4());ref='media:asset/'+asset
 rows={'asset':{'id':'asset/'+asset,'type':'scene','campaign_ref':live.campaign.id,'universe_ref':live.campaign.universe_ref,'mime':'image/png','size_bytes':3,'url':'/api/v1/assets/'+asset+'/file','revealed':True,'title':{'fr':'Public title'},'prompt':'PRIVATE_PROMPT','generation_parameters':{'secret':'PRIVATE_PARAMS'},'provenance':{}}}
 calls=[]
 async def read(service,route,rid,*,params=None):
  calls.append((service,route,params))
  assert service=='media'
  return dict(rows['asset'])
 async def npc(ref,ctx,rid,**kwargs):
  return {'id':'npc/guide','type':'npc','universe_id':'universe/aria','revision':1,'name':{'text':'Guide'},'body':{'text':'BIO_EXPLICIT'},'data':{'role':'ROLE_EXPLICIT','appearance':'APPEARANCE_EXPLICIT','secret':'GM_ONLY_SECRET','stat_block':{'SECRET_STATS':True}}}
 async def token(service,rid,**kwargs):return 'read-token'
 sources.read=read;sources.npc=npc;sources._token=token
 sources.transport=httpx.MockTransport(lambda r:httpx.Response(200,content=b'PNG',headers={'content-type':rows['asset']['mime']}))
 live.app.state.presentation.sources=sources
 return live,rows,sources,ref,calls

def command(stage,**patch):
 live=stage[0]
 body={'operation_id':str(uuid4()),'expected_version':0,'channel':'image','action':'show','asset_ref':stage[3],**patch}
 return live.client.post(path(live,'presentation'),headers=auth(live),json=body),body

def test_gm_cookie_uses_same_public_projection_and_no_secrets(stage):
 live,rows,sources,ref,_=stage
 assert command(stage)[0].status_code==200
 gm=live.client.get(path(live,'presentation'),headers=auth(live)).json()
 player=live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()
 assert gm['image']==player['image'] and gm['version']==player['version']==1
 assert not any(s in str(gm) for s in ('PRIVATE_PROMPT','PRIVATE_PARAMS','generation_parameters'))
 browser,cookie=signed_browser(live);live.client.cookies.set(browser.cookie,cookie)
 rows['asset']['revealed']=False
 hidden=live.client.get(path(live,'presentation'))
 assert hidden.status_code==200 and hidden.json()['image'] is None
 assert live.client.get(path(live,'presentation/files/'+ref.split('/')[-1])).status_code==404


def test_cas_replay_and_stop_are_durable(stage):
 live=stage[0]
 first,body=command(stage)
 assert first.status_code==200
 replay=live.client.post(path(live,'presentation'),headers=auth(live),json=body)
 assert replay.status_code==200 and replay.json()==first.json()
 assert command(stage)[0].status_code==409
 assert command(stage,channel='all',action='stop',expected_version=1)[0].status_code==200
 assert live.client.post(path(live,'presentation'),headers=auth(live),json=body).status_code==200
 assert live.client.get(path(live,'presentation'),headers=auth(live)).json()['image'] is None


def test_player_and_outsider_cannot_write_or_read_foreign(stage):
 live=stage[0]
 _,body=command(stage)
 assert live.client.post(path(live,'presentation'),headers=auth(live,'alice'),json=body).status_code==403
 assert live.client.get(path(live,'presentation'),headers=auth(live,'outsider')).status_code==404


def test_logout_during_get_discards_projection(stage):
 live,_,sources,_,_=stage
 assert command(stage)[0].status_code==200
 browser,cookie=signed_browser(live);live.client.cookies.set(browser.cookie,cookie)
 original=sources.read
 async def read(*args,**kwargs):
  value=await original(*args,**kwargs);browser.logout(cookie);return value
 sources.read=read
 response=live.client.get(path(live,'presentation'))
 assert response.status_code==401 and 'Public title' not in response.text


def test_file_rechecks_revelation_after_download(stage):
 live,rows,sources,ref,_=stage
 assert command(stage)[0].status_code==200
 def transport(request):
  rows['asset']['revealed']=False
  return httpx.Response(200,content=b'PNG',headers={'content-type':'image/png'})
 sources.transport=httpx.MockTransport(transport)
 response=live.client.get(path(live,'presentation/files/'+ref.split('/')[-1]),headers=auth(live,'alice'))
 assert response.status_code==404 and response.content!=b'PNG'


def test_npc_card_contains_only_explicitly_selected_fields(stage):
 live=stage[0]
 response,_=command(stage,channel='npc',action='show',npc_ref='codex:npc/guide',fields=['appearance'])
 assert response.status_code==200
 data=live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()
 assert data['npc']['card']=={'name':'Guide','appearance':'APPEARANCE_EXPLICIT'}
 assert not any(x in str(data) for x in ('GM_ONLY_SECRET','SECRET_STATS','BIO_EXPLICIT','ROLE_EXPLICIT'))


def test_historical_presentation_events_do_not_bypass_current_projection(stage):
 live,rows,_,ref,_=stage
 assert command(stage)[0].status_code==200
 rows['asset']['revealed']=False
 assert live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()['image'] is None
 events=live.client.get(path(live,'events'),headers=auth(live,'alice')).json()
 assert ref not in str(events)


def test_voice_disabled_during_last_metadata_wait_is_not_projected(stage):
 from rpg_hub.core.sessions import GameSession
 live,rows,sources,_,_=stage
 with Session(live.accounts.engine) as db:
  row=db.get(GameSession,'session/'+live.session_id);row.voice_enabled=True;db.add(row);db.commit()
 rows['asset'].update(type='voice',mime='audio/mpeg')
 assert command(stage,channel='voice',action='play')[0].status_code==200
 original=sources.read
 async def read(*args,**kwargs):
  value=await original(*args,**kwargs)
  with Session(live.accounts.engine) as db:
   row=db.get(GameSession,'session/'+live.session_id);row.voice_enabled=False;db.add(row);db.commit()
  return value
 sources.read=read
 data=live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()
 assert data['voice'] is None and data['voice_enabled'] is False

@pytest.mark.parametrize('channel,kind,mime',[('image','scene','image/png'),('music','music','audio/mpeg'),('voice','voice','audio/mpeg')])
def test_current_files_are_no_store_and_audio_requires_consent(stage,channel,kind,mime):
 from rpg_hub.core.sessions import GameSession
 live,rows,_,ref,_=stage
 if channel=='voice':
  with Session(live.accounts.engine) as db:
   row=db.get(GameSession,'session/'+live.session_id);row.voice_enabled=True;db.add(row);db.commit()
 rows['asset'].update(type=kind,mime=mime)
 assert command(stage,channel=channel,action='show' if channel=='image' else 'play')[0].status_code==200
 endpoint=path(live,'presentation/files/'+ref.split('/')[-1])
 response=live.client.get(endpoint,headers=auth(live,'alice'))
 if channel!='image':
  assert response.status_code==403
  response=live.client.get(endpoint,headers=auth(live,'alice')|{'X-Voice-Consent':'true'})
 assert response.status_code==200 and response.content==b'PNG'
 assert response.headers['Cache-Control']=='no-store'
 assert response.headers['X-Content-Type-Options']=='nosniff'
