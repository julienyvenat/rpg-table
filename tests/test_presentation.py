from uuid import uuid4
from tests.test_presentation_security import stage
from tests.test_rooms import live,auth,path


def post(live,version,channel,action,**extra):
 return live.client.post(path(live,'presentation'),headers=auth(live),json={'operation_id':str(uuid4()),'expected_version':version,'channel':channel,'action':action,**extra})


def test_music_pause_resume_preserves_server_position(stage,monkeypatch):
 import rpg_table.presentation as module
 live,rows,_,ref,_=stage
 rows['asset'].update(type='music',mime='audio/wav')
 stamp=[1000.0];monkeypatch.setattr(module,'time',lambda:stamp[0])
 assert post(live,0,'music','play',asset_ref=ref).status_code==200
 first=live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()
 assert first['music']['playing'] and first['music']['loop']
 stamp[0]+=37
 assert post(live,1,'music','pause').status_code==200
 paused=live.client.get(path(live,'presentation'),headers=auth(live)).json()
 assert paused['music']['playing'] is False and paused['music']['position']==37
 stamp[0]+=10
 assert post(live,2,'music','play').status_code==200
 resumed=live.client.get(path(live,'presentation'),headers=auth(live,'bob')).json()
 assert resumed['music']['position']==37 and resumed['music']['started_at']==1047
 assert resumed['music']['play_id']!=first['music']['play_id']
 assert post(live,3,'music','stop').status_code==200
 assert live.client.get(path(live,'presentation'),headers=auth(live)).json()['music'] is None


def test_npc_shows_only_selected_fields_and_retires_on_revision_change(stage):
 live,_,sources,_,_=stage
 assert post(live,0,'npc','show',npc_ref='codex:npc/guide').status_code==200
 state=live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()
 assert set(state['npc'])=={'card'}
 assert state['npc']['card']=={'name':'Guide'}
 assert 'GM_ONLY_SECRET' not in str(state) and 'SECRET_STATS' not in str(state)
 assert post(live,1,'npc','show',npc_ref='codex:npc/guide',fields=['role','appearance']).status_code==200
 state=live.client.get(path(live,'presentation'),headers=auth(live,'bob')).json()
 assert state['npc']['card']=={'name':'Guide','role':'ROLE_EXPLICIT','appearance':'APPEARANCE_EXPLICIT'}
 original=sources.npc
 async def changed(*args,**kw):return (await original(*args,**kw))|{'revision':2}
 sources.npc=changed
 assert live.client.get(path(live,'presentation'),headers=auth(live,'alice')).json()['npc'] is None


def test_stage_commands_do_not_modify_battlemap_version(stage):
 live,_,_,ref,_=stage
 before=live.client.get(path(live,'state'),headers=auth(live)).json()
 assert post(live,0,'image','show',asset_ref=ref).status_code==200
 after=live.client.get(path(live,'state'),headers=auth(live)).json()
 assert before['version']==after['version']


def test_npc_preview_is_gm_only_and_revision_protects_confirmation(stage):
 live,_,_,_,_=stage
 route=path(live,'presentation/npc-preview')+'?npc_ref=codex:npc/guide&fields=appearance'
 assert live.client.get(route,headers=auth(live,'alice')).status_code==403
 preview=live.client.get(route,headers=auth(live)).json()
 assert preview['card']=={'name':'Guide','appearance':'APPEARANCE_EXPLICIT'}
 assert post(live,0,'npc','show',npc_ref='codex:npc/guide',npc_revision=2).status_code==409
 assert post(live,0,'npc','show',npc_ref='codex:npc/guide',npc_revision=preview['revision'],fields=['appearance']).status_code==200
