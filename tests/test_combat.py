"""Combat transaction/policy tests with explicit mechanics doubles and real hub identity."""
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlmodel import Session, select
from sqlalchemy import text

from rpg_table.errors import TableError
from rpg_table.store import RollRecord, JournalDelivery, StateEvent
from tests.support.real_hub import StateReferences
from tests.test_rooms import live, auth, path
from tests.test_state import body
from tests.test_battlemap import owned, operation


class Mechanics(StateReferences):
    speed = 30
    missing = False
    async def combat_mechanics(self, token, context, rid, *, owners=None):
        if self.missing and token['visibility'] == 'gm':
            raise TableError(422, code='insufficient_data')
        return {'bonus':2 if token['visibility'] == 'public' else 3, 'walk_speed_ft':self.speed,
            'provenance':{'edition_id':context['edition_id'], 'catalog':{'version':'1','sha256':'a'*64},
                'sources':{'license':'CC-BY-4.0','attribution':'Legal original','references':['PRIVATE_CLASS_CHOICE']}}}


def configured(live, monkeypatch):
    command = body()
    command['state']['map'].update(distance_per_cell=1.5,unit='m')
    command['state']['tokens'][0].update(id='token/00000000-0000-4000-8000-000000000001',source_ref=owned(live),x=1,y=1)
    command['state']['tokens'][1].update(id='token/00000000-0000-4000-8000-000000000002',source_ref='codex:npc/secret-wolf')
    assert live.client.put(path(live,'state'),headers=auth(live),json=command).status_code == 200
    metrics = Mechanics()
    live.app.state.rooms.sources = metrics
    results = iter([9,8])  # d20 results10/9 + bonuses2/3 => tie12; larger bonus acts first.
    from rpg_table.dice import evaluate
    monkeypatch.setattr('rpg_table.store.evaluate', lambda expression: evaluate(expression,randbelow=lambda _:next(results)))
    return [t['id'] for t in command['state']['tokens']], metrics


def snapshot(live, who='gm'):
    result = live.client.get(path(live,'state'),headers=auth(live,who))
    assert result.status_code == 200, result.text
    return result.json()


def start(live, ids):
    cmd=operation(snapshot(live)['version'])|{'token_ids':ids}
    response=live.client.post(path(live,'combat/start'),headers=auth(live),json=cmd)
    assert response.status_code == 200,response.text
    return cmd,response.json()


def next_turn(live):
    cmd=operation(snapshot(live)['version'])
    result=live.client.post(path(live,'combat/next'),headers=auth(live),json=cmd)
    assert result.status_code == 200,result.text
    return cmd,result.json()


def test_authoritative_initiative_order_secret_retry_round_and_mcp(live, monkeypatch):
    ids,_=configured(live,monkeypatch)
    cmd,receipt=start(live,ids)
    state=snapshot(live)
    assert state['combat']['active_token_id']==ids[1]
    assert [e['initiative'] for e in state['combat']['order']]==[12,12]
    assert [e['bonus'] for e in state['combat']['order']]==[3,2]
    public=snapshot(live,'alice')
    assert len(public['combat']['order'])==1 and public['combat']['active_token_id'] is None
    assert 'PRIVATE_CLASS' not in str(public) and 'GM_SECRET' not in str(public)
    assert public['combat']['order'][0]['provenance']['sources']['attribution']=='Legal original'
    assert live.client.get(path(live,'rolls'),headers=auth(live,'alice')).json()['total']==1
    assert live.client.get(path(live,'rolls'),headers=auth(live)).json()['total']==2
    assert live.client.post(path(live,'combat/start'),headers=auth(live),json=cmd).json()==receipt
    assert live.client.post(path(live,'combat/start'),headers=auth(live),json=cmd|{'token_ids':ids[::-1]}).status_code==409
    assert live.client.post(path(live,'combat/next'),headers=auth(live,'alice'),json=operation(state['version'])).status_code==403
    next_cmd,next_receipt=next_turn(live)
    assert snapshot(live)['combat']['active_token_id']==ids[0]
    assert live.client.post(path(live,'combat/next'),headers=auth(live),json=next_cmd).json()==next_receipt
    next_turn(live)
    assert snapshot(live)['combat']['round']==2
    # MCP invokes exactly the REST authority and preserves the versioned receipt.
    from tests.test_dice import MCP_HEADERS
    args=operation(snapshot(live)['version'])|{'session_id':live.session_id}
    response=live.client.post('/mcp',headers=MCP_HEADERS|auth(live)|{'Host':'127.0.0.1'},
        json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'next_turn','arguments':args}})
    result=response.json()['result']
    assert not result.get('isError'), result
    replay=live.client.post(path(live,'combat/next'),headers=auth(live),json={k:v for k,v in args.items() if k!='session_id'})
    assert replay.json()==result['structuredContent']


def test_movement_budget_diagonal_conversion_reset_and_explicit_gm(live,monkeypatch):
    ids,metrics=configured(live,monkeypatch);start(live,ids)
    route=path(live,'tokens/'+ids[0][6:]+'/move')
    def move(x,y,who='alice',**extra):
        return live.client.post(route,headers=auth(live,who),json=operation(snapshot(live)['version'])|{'x':x,'y':y}|extra)
    assert move(2,2).status_code==409
    assert move(2,2,override_speed=True).status_code==403
    next_turn(live)
    assert move(3,3).status_code==200
    assert snapshot(live)['combat']['moved_ft']==pytest.approx(10)  # 1,5 m = 5 pieds (MD-4 : « reste 3 m » exact)
    assert move(4,4).status_code==200
    assert snapshot(live)['combat']['moved_ft']==pytest.approx(15)
    before=snapshot(live)
    assert move(10,4).status_code==409
    assert snapshot(live)==before
    metrics.speed=0
    assert move(5,4).status_code==409  # speed is revalidated, not frozen at start.
    assert snapshot(live)==before
    assert move(12,6,'gm',override_speed=True).status_code==200
    assert snapshot(live)['combat']['moved_ft']==before['combat']['moved_ft']
    last=live.client.get(path(live,'events'),headers=auth(live)).json()['items'][-1]
    assert last['payload']['change']=={'type':'token.move','placement_gm':True}
    next_turn(live);next_turn(live)
    assert snapshot(live)['combat']['moved_ft']==0


def test_active_removal_ends_last_combat_without_moving_map(live,monkeypatch):
    ids,_=configured(live,monkeypatch);start(live,ids)
    before=snapshot(live)
    # Active hidden token removed: successor gets the turn once, no skip.
    result=live.client.request('DELETE',path(live,'tokens/'+ids[1][6:]),headers=auth(live),json=operation(before['version']))
    assert result.status_code==200,result.text
    state=snapshot(live)
    assert state['combat']['active_token_id']==ids[0] and state['combat']['round']==1
    remaining=deepcopy(state['tokens'][0])
    result=live.client.request('DELETE',path(live,'tokens/'+ids[0][6:]),headers=auth(live),json=operation(state['version']))
    assert result.status_code==200,result.text
    assert snapshot(live)['phase']=='narrative' and snapshot(live)['combat'] is None
    assert snapshot(live)['map']==before['map']


def test_missing_mechanics_and_mid_transaction_failure_publish_nothing(live,monkeypatch):
    ids,metrics=configured(live,monkeypatch)
    metrics.missing=True
    cmd=operation(2)|{'token_ids':ids}
    response=live.client.post(path(live,'combat/start'),headers=auth(live),json=cmd)
    assert response.status_code==422 and response.json()['error']['code']=='insufficient_data'
    assert snapshot(live)['version']==2
    with Session(live.app.state.store.engine) as db:
        assert not db.exec(select(RollRecord)).all()
    metrics.missing=False
    insert=live.app.state.store.initiative
    calls=0
    def interrupted(*args):
        nonlocal calls
        calls+=1
        if calls==2:raise TableError(503)
        return insert(*args)
    monkeypatch.setattr(live.app.state.store,'initiative',interrupted)
    assert live.client.post(path(live,'combat/start'),headers=auth(live),json=cmd).status_code==503
    with Session(live.app.state.store.engine) as db:
        assert not db.exec(select(RollRecord)).all()
        assert not db.exec(select(JournalDelivery)).all()
        assert len(db.exec(select(StateEvent)).all())==1
    assert snapshot(live)['version']==2 and snapshot(live)['last_seq']==1


def test_refusal_names_every_token_without_mechanics_and_readiness_flags_them_first(live,monkeypatch):
    """YVE-543 : un pion sans statistiques est signalé avant le lancement (MJ seul) ; s'il est choisi quand même, le refus
    nomme chaque pion en cause, et les autres combattent sans lui."""
    ids,metrics=configured(live,monkeypatch)
    metrics.missing=True  # the hidden wolf has no stat block
    ready=live.client.get(path(live,'combat/readiness'),headers=auth(live))
    assert ready.status_code==200,ready.text
    assert ready.json()=={'items':[{'token_id':ids[0],'ready':True,'reason':None},{'token_id':ids[1],'ready':False,'reason':'insufficient_data'}]}
    assert live.client.get(path(live,'combat/readiness'),headers=auth(live,'alice')).status_code==403
    response=live.client.post(path(live,'combat/start'),headers=auth(live),json=operation(2)|{'token_ids':ids})
    assert response.status_code==422,response.text
    assert response.json()['error']['details']==[{'token_id':ids[1],'reason':'insufficient_data'}]
    everyone=metrics.combat_mechanics
    async def none(*args,**kwargs):
        raise TableError(422,code='insufficient_data')
    metrics.combat_mechanics=none  # every token refused: all are named, not only the first
    response=live.client.post(path(live,'combat/start'),headers=auth(live),json=operation(2)|{'token_ids':ids})
    assert [d['token_id'] for d in response.json()['error']['details']]==ids
    metrics.combat_mechanics=everyone
    start(live,[ids[0]])
    assert [e['token_id'] for e in snapshot(live)['combat']['order']]==[ids[0]]


def test_refusals_of_the_gm_buttons_come_back_on_the_socket_without_closing_it(live,monkeypatch):
    """YVE-543 (revue) : retirer un pion déjà parti, lancer avec un pion retiré entre-temps ou pendant que les fiches ne
    répondent pas : le MJ reçoit le refus, la connexion reste ouverte (sinon la commande repart à chaque reconnexion)."""
    ids,metrics=configured(live,monkeypatch)
    from tests.test_rooms import resume, until
    def command(socket, kind, payload):
        socket.send_json({'v':1,'type':kind,'request_id':str(uuid4()),'payload':operation(snapshot(live)['version'])|payload})
        return until(socket,'error')['payload']['error']
    with live.client.websocket_connect(path(live),headers=auth(live),subprotocols=['rpg-table.v1']) as gm:
        resume(gm)
        gone=str(uuid4())
        assert command(gm,'token.delete',{'token_id':gone})['code']=='not_found'
        assert command(gm,'combat.start',{'token_ids':[ids[0],'token/'+gone]})['code']=='not_found'
        async def unreachable(*args,**kwargs):
            raise TableError(503,code='rules_unavailable')
        metrics.combat_mechanics=unreachable
        assert command(gm,'combat.start',{'token_ids':ids})['code']=='rules_unavailable'
        gm.send_json({'v':1,'type':'ping','request_id':str(uuid4()),'payload':{}})
        assert until(gm,'pong')


def test_full_state_cannot_forge_or_end_combat(live,monkeypatch):
    ids,_=configured(live,monkeypatch);start(live,ids)
    state=snapshot(live)
    payload={k:v for k,v in state.items() if k in ('map','tokens','phase','combat')}
    for token in payload['tokens']:token.pop('owner_sub',None)
    payload['combat']['round']=99
    assert live.client.put(path(live,'state'),headers=auth(live),json=operation(state['version'])|{'state':payload}).status_code==422
    payload.update(phase='narrative',combat=None)
    assert live.client.put(path(live,'state'),headers=auth(live),json=operation(state['version'])|{'state':payload}).status_code==409
    assert snapshot(live)['combat']['round']==1


def test_mechanics_contract_fails_closed_without_invented_values():
    from rpg_table.combat import mechanics
    base={'version':1,'combat':{'schema_version':'1','edition_id':'edition','character_version':1,
        'catalog':{'version':'1','sha256':'a'*64},'capabilities':{'scope':'effective_passive_parameters_within_reviewed_coverage'},
        'initiative_bonus':-2,'walk_speed_ft':0,'sources':{'license':'CC-BY-4.0','attribution':'Original'}}}
    assert mechanics(base,'edition')['bonus']==-2
    assert mechanics(base,'edition')['walk_speed_ft']==0
    for changes in ({'initiative_bonus':None},{'initiative_bonus':True},{'walk_speed_ft':True},
                    {'walk_speed_ft':float('nan')},{'walk_speed_ft':-1},{'edition_id':'wrong'},
                    {'character_version':True},{'catalog':{'sha256':None}},{'capabilities':{}}):
        with pytest.raises(TableError) as error:mechanics(base|{'combat':base['combat']|changes},'edition')
        assert error.value.status==422 and error.value.code=='insufficient_data'
    for invalid in ({},{'data':{'stat_block':None}},{'data':{'stat_block':{'base':{}}},'resolved_rules':{'data':'bad'}}):
        with pytest.raises(TableError) as error:mechanics(invalid,'edition',npc=True)
        assert error.value.code=='insufficient_data'


def test_v4_upgrade_preserves_map_tokens_and_old_state_operation(tmp_path):
    import hashlib,json
    from rpg_table.store import Store,PersistentState,RoomRecord
    from rpg_table.state import Update
    location='sqlite:///'+str(tmp_path/'upgrade.sqlite')
    store=Store(location)
    ident=str(uuid4()); campaign='campaign/'+str(uuid4())
    store.create(ident,campaign)
    command=body();command['state']['tokens'][1]['source_ref']='codex:npc/secret-wolf'
    request=Update.model_validate(command)
    receipt,_=store.update_state(ident,campaign,'user/gm',request,{})
    legacy=request.model_dump(mode='json');legacy['state'].pop('combat',None)
    for key in ('mode','fog','elements','notes','scene','clock'):legacy['state'].pop(key)  # absent from pre-mode fingerprints
    expected_hash=hashlib.sha256(json.dumps(legacy,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    with Session(store.engine) as db:
        old=db.exec(select(StateEvent)).one()
        assert old.command_hash==expected_hash
        state=db.get(PersistentState,ident)
        old_state=deepcopy(state.data);old_state.pop('combat',None);old_state['phase']='combat'
        state.data=old_state;db.add(state);db.commit()
    with store.engine.begin() as connection:
        connection.execute(text('UPDATE table_schema_version SET version=4'))
    store.engine.dispose()
    reopened=Store(location)
    state=reopened.snapshot(ident,campaign,role='gm')
    assert state['phase']=='narrative' and state['combat'] is None and state['version']==3
    assert state['map']==old_state['map'] and state['tokens']==old_state['tokens']
    replay,created=reopened.update_state(ident,campaign,'user/gm',request,{})
    assert not created and replay['event_id']==receipt['event_id']
    reopened.engine.dispose()


def test_equal_total_and_bonus_sort_by_stable_token_id(live,monkeypatch):
    ids,metrics=configured(live,monkeypatch)
    original=metrics.combat_mechanics
    async def equal(*args,**kwargs):
        return await original(*args,**kwargs)|{'bonus':2}
    monkeypatch.setattr(metrics,'combat_mechanics',equal)
    from rpg_table.dice import evaluate
    monkeypatch.setattr('rpg_table.store.evaluate',lambda expr:evaluate(expr,randbelow=lambda _:9))
    state=snapshot(live)
    state={k:v for k,v in state.items() if k in ('map','tokens','phase','combat')}
    state['tokens'].reverse()
    for token in state['tokens']:token.pop('owner_sub',None)
    assert live.client.put(path(live,'state'),headers=auth(live),json=operation(2)|{'state':state}).status_code==200
    start(live,ids[::-1])
    assert [e['token_id'] for e in snapshot(live)['combat']['order']]==sorted(ids)


def test_zero_speed_never_grants_a_step_even_on_a_tiny_grid():
    from types import SimpleNamespace
    from rpg_table.combat import move_in_combat
    state={'map':{'distance_per_cell':1e-12,'unit':'ft'},
        'combat':{'active_token_id':'token/a','moved_ft':0,'order':[{'token_id':'token/a','walk_speed_ft':0}]}}
    with pytest.raises(TableError) as error:
        move_in_combat(state,{'id':'token/a','x':0,'y':0},SimpleNamespace(x=1,y=1,override_speed=False),'player')
    assert error.value.code=='movement_exceeded' and state['combat']['moved_ft']==0


def test_gm_excluded_during_mechanics_lookup_never_rolls(live,monkeypatch):
    from rpg_hub.core.campaigns import Membership
    ids,metrics=configured(live,monkeypatch)
    original=metrics.combat_mechanics
    async def revoke(*args,**kwargs):
        result=await original(*args,**kwargs)
        with Session(live.accounts.engine) as db:
            membership=db.get(Membership,(live.campaign.id,live.gm.id))
            membership.active=False;db.add(membership);db.commit()
        return result
    monkeypatch.setattr(metrics,'combat_mechanics',revoke)
    response=live.client.post(path(live,'combat/start'),headers=auth(live),json=operation(2)|{'token_ids':ids})
    assert response.status_code==404
    with Session(live.app.state.store.engine) as db:
        assert not db.exec(select(RollRecord)).all()
        assert len(db.exec(select(StateEvent)).all())==1


def test_gm_can_advance_and_end_when_character_owner_leaves_roster(live,monkeypatch):
    from rpg_hub.core.sessions import SessionParticipant
    ids,_=configured(live,monkeypatch);start(live,ids)
    with Session(live.accounts.engine) as db:
        participant=db.get(SessionParticipant,('session/'+live.session_id,live.alice.id))
        participant.active=False;db.add(participant);db.commit()
    next_turn(live)
    state=snapshot(live)
    route=path(live,'tokens/'+ids[0][6:]+'/move')
    assert live.client.post(route,headers=auth(live,'alice'),json=operation(state['version'])|{'x':2,'y':2}).status_code==404
    result=live.client.post(path(live,'combat/end'),headers=auth(live),json=operation(state['version']))
    assert result.status_code==200,result.text
    final=snapshot(live)
    assert final['phase']=='narrative' and any(t['id']==ids[0] for t in final['tokens'])
    assert next(t for t in final['tokens'] if t['id']==ids[0])['owner_sub']==live.alice.id
