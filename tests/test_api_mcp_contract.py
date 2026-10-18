"""Contract acceptance: one authority and identical receipts across REST and MCP."""
from uuid import UUID, uuid4
import pytest

from tests.test_rooms import live, auth, path
from tests.test_combat import configured, snapshot
from tests.test_battlemap import operation
from tests.test_dice import MCP_HEADERS


def call(live, name, arguments, who='gm', headers=None):
    result=live.client.post('/mcp',headers=MCP_HEADERS|(headers if headers is not None else auth(live,who))|{'Host':'127.0.0.1'},
        json={'jsonrpc':'2.0','id':1,'method':'tools/call','params':{'name':name,'arguments':arguments}})
    assert result.status_code==200,result.text
    return result.json()['result']


def ok(response):
    assert not response.get('isError'),response
    return response['structuredContent']


def failed(response, code):
    assert response.get('isError'),response
    value=response['structuredContent']
    assert value['error']['code']==code and value['error']['details']==[]
    UUID(value['request_id'])
    return value


def test_same_authority_read_combat_move_roll_and_receipts(live,monkeypatch):
    ids,_=configured(live,monkeypatch)
    start=operation(snapshot(live)['version'])|{'token_ids':ids}
    receipt=ok(call(live,'start_combat',{'session_id':live.session_id}|start))
    assert live.client.post(path(live,'combat/start'),headers=auth(live),json=start).json()==receipt
    state=ok(call(live,'get_table_state',{'session_id':live.session_id,'lang':'fr'}))
    assert state==live.client.get(path(live,'state')+'?lang=fr',headers=auth(live)).json()
    player=ok(call(live,'get_table_state',{'session_id':live.session_id},'alice'))
    assert len(player['tokens'])==1 and player['combat']['active_token_id'] is None
    assert 'PRIVATE_CLASS_CHOICE' not in str(player)
    assert 'PRIVATE_CLASS_CHOICE' in str(state)
    advance=operation(state['version'])
    receipt=ok(call(live,'next_turn',{'session_id':live.session_id}|advance))
    assert live.client.post(path(live,'combat/next'),headers=auth(live),json=advance).json()==receipt
    player=ok(call(live,'get_table_state',{'session_id':live.session_id},'alice'))
    move=operation(player['version'])|{'x':2,'y':2,'override_speed':False}
    moved=ok(call(live,'move_token',{'session_id':live.session_id,'token_id':ids[0][6:]}|move,'alice'))
    assert live.client.post(path(live,'tokens/'+ids[0][6:]+'/move'),headers=auth(live,'alice'),json=move).json()==moved
    failed(call(live,'move_token',{'session_id':live.session_id,'token_id':ids[0][6:]}|move,'bob'),'forbidden')
    # RNG is an explicit deterministic double; authority/persistence/transports stay real.
    from rpg_table.dice import evaluate
    monkeypatch.setattr('rpg_table.store.evaluate',lambda expression:evaluate(expression,randbelow=lambda _:0))
    roll={'operation_id':str(uuid4()),'expression':'1d6+2','reason':'Contract acceptance','visibility':'public','lang':'en'}
    rolled=ok(call(live,'roll',{'session_id':live.session_id}|roll,'alice'))
    assert rolled['total']==3
    retried=live.client.post(path(live,'rolls'),headers=auth(live,'alice'),json=roll).json()
    # Delivery progresses independently between transports; the durable roll stays identical.
    assert rolled.pop('journal_status') in ('pending','sent')
    assert retried.pop('journal_status') in ('pending','sent')
    assert retried==rolled
    ending=operation(snapshot(live)['version'])
    ended=ok(call(live,'end_combat',{'session_id':live.session_id}|ending))
    assert live.client.post(path(live,'combat/end'),headers=auth(live),json=ending).json()==ended
    assert snapshot(live)['combat'] is None
    assert len(snapshot(live)['tokens'])==2


def test_business_tools_reject_ambient_cookies_and_preserve_safe_errors(live):
    args={'session_id':live.session_id}
    failed(call(live,'get_table_state',args,headers={}), 'unauthorized')
    failed(call(live,'get_table_state',args,headers=auth(live)|{'Cookie':'untrusted=ambient'}), 'unauthorized')
    failed(call(live,'get_table_state',args,headers=auth(live)|{'Origin':live.settings.allowed_origins[0]}), 'unauthorized')
    failed(call(live,'get_table_state',args|{'actor_sub':'FORGED_PRIVATE_IDENTITY'}), 'validation_error')
    failed(call(live,'get_table_state',args|{'lang':'de'}),'validation_error')
    failed(call(live,'unknown_mutation',{'private':'DO_NOT_ECHO'}),'not_found')
    failed(call(live,'get_table_state',args,'outsider'),'not_found')
    failed(call(live,'get_table_state',{'session_id':str(uuid4())}),'service_unavailable')


@pytest.mark.parametrize('name,changes',[
    ('move_token',{'expected_version':True}),('move_token',{'x':1.0}),
    ('move_token',{'override_speed':'true'}),('roll',{'expression':True}),
    ('start_combat',{'token_ids':['token/not-a-uuid']}),('next_turn',{'expected_version':'1'}),
])
def test_mcp_strict_fields_cannot_coerce_or_add_effects(live,name,changes):
    args={'session_id':live.session_id,'operation_id':str(uuid4())}
    if name=='roll':
        args['expression']='1d20'
    elif name=='move_token':
        args|={'token_id':str(uuid4()),'expected_version':1,'x':0,'y':0}
    else:
        args['expected_version']=1
        if name=='start_combat':
            args['token_ids']=['token/'+str(uuid4())]
    args|=changes
    failed(call(live,name,args),'validation_error')
    assert live.client.get(path(live,'rolls'),headers=auth(live)).json()['total']==0
    assert snapshot(live)['last_seq']==0
