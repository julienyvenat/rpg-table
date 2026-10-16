"""Transaction and policy regressions; authoritative source integration is separate."""
from uuid import uuid4

from sqlmodel import Session

from tests.test_rooms import live, auth, path, resume, until
from tests.test_state import body


def operation(version):
    return {'operation_id': str(uuid4()), 'expected_version': version}


def owned(live):
    from rpg_hub.core.campaigns import Membership
    with Session(live.accounts.engine) as db:
        return db.get(Membership, (live.campaign.id, live.alice.id)).character_ref


def setup(live):
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return command['state']['tokens'][0]['id'][6:], command['state']['tokens'][1]['id'][6:]


def test_move_owner_gm_bounds_and_unchanged_retry(live):
    token, secret = setup(live)
    route = path(live, 'tokens/'+token+'/move')
    move = operation(2) | {'x': 9, 'y': 7}
    result = live.client.post(route, headers=auth(live, 'alice'), json=move)
    assert result.status_code == 200, result.text
    retry = live.client.post(route, headers=auth(live, 'alice'), json=move)
    assert retry.json() == result.json()
    assert live.client.post(route, headers=auth(live, 'bob'), json=operation(3)|{'x': 8, 'y': 7}).status_code == 403
    assert live.client.post(path(live, 'tokens/'+secret+'/move'), headers=auth(live, 'alice'), json=operation(3)|{'x':1,'y':1}).status_code == 404
    assert live.client.post(route, headers=auth(live), json=operation(3)|{'x':20,'y':7}).status_code == 422
    assert live.client.post(route, headers=auth(live), json=operation(3)|{'x':True,'y':7}).status_code == 422
    assert live.client.get(path(live,'state'),headers=auth(live)).json()['version'] == 3


def test_crud_reveal_delete_retry_and_cross_route_collision(live):
    setup(live)
    create = operation(2) | {'source_ref':'codex:npc/friend','name':{'en':'Friend'},'x':1,'y':1}
    response = live.client.post(path(live, 'tokens'), headers=auth(live), json=create)
    assert response.status_code == 200, response.text
    assert live.client.post(path(live,'tokens'),headers=auth(live),json=create).json() == response.json()
    snapshot = live.client.get(path(live,'state'),headers=auth(live)).json()
    token = next(t for t in snapshot['tokens'] if t['name']['en'] == 'Friend')['id'][6:]
    assert len(live.client.get(path(live,'state'),headers=auth(live,'alice')).json()['tokens']) == 1
    change = operation(3)|{'visibility':'public'}
    assert live.client.patch(path(live,'tokens/'+token),headers=auth(live),json=change).status_code == 200
    assert len(live.client.get(path(live,'state'),headers=auth(live,'alice')).json()['tokens']) == 2
    assert live.client.post(path(live,'chat'),headers=auth(live),json={'operation_id':change['operation_id'],'text':'collision'}).status_code == 409
    assert live.client.patch(path(live,'tokens/'+token),headers=auth(live),json=operation(4)|{'size':None}).status_code == 422
    delete = operation(4)
    route = path(live,'tokens/'+token)
    removed = live.client.request('DELETE',route,headers=auth(live),json=delete)
    assert removed.status_code == 200
    assert live.client.request('DELETE',route,headers=auth(live),json=delete).json() == removed.json()
    assert live.client.patch(route,headers=auth(live,'alice'),json=operation(5)|{'visibility':'public'}).status_code == 403


def test_websocket_move_and_map_bounds(live):
    token, _ = setup(live)
    with live.client.websocket_connect(path(live),headers=auth(live,'alice'),subprotocols=['rpg-table.v1']) as player:
        resume(player); until(player,'presence.updated')
        player.send_json({'v':1,'type':'token.move','request_id':str(uuid4()),'payload':operation(2)|{'token_id':token,'x':3,'y':4}})
        assert 'GM_SECRET' not in str(until(player,'state.updated'))
        assert until(player,'ack')['payload']['version'] == 3
        player.send_json({'v':1,'type':'token.move','request_id':str(uuid4()),'payload':operation(3)|{'token_id':'invalid','x':3,'y':4}})
        assert until(player,'error')['payload']['error']['code'] == 'validation_error'
    assert live.client.patch(path(live,'map'),headers=auth(live),json=operation(3)|{'map':{'width':1,'height':1}}).status_code == 422
    assert live.client.get(path(live,'state'),headers=auth(live)).json()['version'] == 3


def test_mcp_move_uses_same_receipt_and_strict_arguments(live):
    from tests.test_dice import MCP_HEADERS
    token, _ = setup(live)
    move = operation(2)|{'x':2,'y':4}
    args = move|{'session_id':live.session_id,'token_id':token}
    def call(arguments):
        response = live.client.post('/mcp',headers=MCP_HEADERS|auth(live,'alice')|{'Host':'127.0.0.1'},
            json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'move_token','arguments':arguments}})
        assert response.status_code == 200, response.text
        return response.json()['result']
    result = call(args)
    assert not result.get('isError'), result
    retry = live.client.post(path(live,'tokens/'+token+'/move'),headers=auth(live,'alice'),json=move)
    assert retry.json() == result['structuredContent']
    for extra in ({'actor_sub':live.bob.id},{'x':True}):
        invalid = call(args|extra)
        assert invalid['isError'] and invalid['structuredContent']['error']['code'] == 'validation_error'


def test_patch_omitted_asset_and_explicit_null_are_distinct_operations(live):
    token, _ = setup(live)
    route = path(live, 'tokens/'+token)
    command = operation(2)|{'name':{'en':'Renamed'}}
    assert live.client.patch(route, headers=auth(live), json=command).status_code == 200
    # Clearing a reference is not the same command as leaving it untouched.
    assert live.client.patch(route, headers=auth(live), json=command|{'asset_ref':None}).status_code == 409


def test_owner_reassigned_during_source_validation_and_before_receipt(live):
    from rpg_hub.core.sessions import SessionParticipant
    token, _ = setup(live)
    route = path(live, 'tokens/'+token+'/move')
    previous = operation(2)|{'x':3,'y':3}
    assert live.client.post(route,headers=auth(live,'alice'),json=previous).status_code == 200
    def reassign():
        with Session(live.accounts.engine) as db:
            participant = db.get(SessionParticipant, ('session/'+live.session_id,live.alice.id))
            participant.character_ref = 'characters:character/'+str(uuid4())
            db.add(participant);db.commit()
    class ReassignReferences:
        async def validate_state(self, *args, **kwargs):
            reassign()
    live.app.state.rooms.sources = ReassignReferences()
    attempted = operation(3)|{'x':4,'y':4}
    assert live.client.post(route,headers=auth(live,'alice'),json=attempted).status_code == 403
    assert live.client.get(path(live,'state'),headers=auth(live)).json()['version'] == 3
    # Still a member/participant, but no longer entitled to this token's receipt.
    assert live.client.post(route,headers=auth(live,'alice'),json=previous).status_code == 403
