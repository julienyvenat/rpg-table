import asyncio
from copy import deepcopy
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session, select

from rpg_table.migrations import LATEST
from rpg_table.api.app import create_app
from rpg_table.errors import TableError
from rpg_table.state import Update
from rpg_table.store import RoomRecord, ChatEvent, JournalDelivery, StateEvent, Store
from tests.test_rooms import live, auth, path, resume, until


def body(version=1):
    return {'operation_id': str(uuid4()), 'expected_version': version, 'state': {
        'map': {'width': 20, 'height': 12, 'cell_size': 32, 'distance_per_cell': 5, 'unit': 'ft'},
        'tokens': [
            {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/tavern-keeper',
             'name': {'en': 'Innkeeper', 'fr': 'Aubergiste'}, 'x': 2, 'y': 3, 'visibility': 'public'},
            {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:monster/hidden-dragon',
             'name': {'en': 'GM_SECRET_DRAGON'}, 'x': 4, 'y': 5, 'visibility': 'gm'}],
        'phase': 'narrative'}}


def test_persistent_state_projection_and_reconnection(live):
    command = body()
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        response = live.client.put(path(live, 'state'), headers=auth(live), json=command)
        assert response.status_code == 200, response.text
        event = until(alice, 'state.updated')
        assert len(event['payload']['state']['tokens']) == 1
        assert 'GM_SECRET' not in str(event)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        snapshot = resume(alice)['payload']
        assert snapshot['map']['width'] == 20 and snapshot['version'] == 2
        assert len(snapshot['tokens']) == 1
        assert 'GM_SECRET' not in str(until(alice, 'state.updated'))
    # Simulate process restart using the same file; no state comes from a process cache.
    app = create_app(live.settings, hub_transport=live.transport, identity_transport=live.transport, sources=live.app.state.sources)
    with TestClient(app) as restarted:
        gm = restarted.get(path(live, 'state'), headers=auth(live)).json()
        player = restarted.get(path(live, 'state'), headers=auth(live, 'alice')).json()
        assert len(gm['tokens']) == 2 and gm['map']['height'] == 12 and gm['version'] == 2
        assert len(player['tokens']) == 1 and 'GM_SECRET' not in str(player)
        events = restarted.get(path(live, 'events'), headers=auth(live, 'alice')).json()
        assert events['total'] == 1 and 'GM_SECRET' not in str(events)


def test_state_replace_websocket_and_denied_player(live):
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm); until(gm, 'presence.updated')
        gm.send_json({'v': 1, 'type': 'state.replace', 'request_id': str(uuid4()), 'payload': body()})
        assert len(until(gm, 'state.updated')['payload']['state']['tokens']) == 2
        assert until(gm, 'ack')['payload']['version'] == 2
    assert live.client.put(path(live, 'state'), headers=auth(live, 'alice'), json=body(2)).status_code == 403
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json({'v': 1, 'type': 'state.replace', 'request_id': str(uuid4()), 'payload': body(2)})
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'


def test_versions_idempotency_and_cross_command_conflict(live):
    command = body()
    result = live.client.put(path(live, 'state'), headers=auth(live), json=command)
    assert result.status_code == 200
    retry = live.client.put(path(live, 'state'), headers=auth(live), json=command)
    assert retry.json() == result.json()
    changed = deepcopy(command); changed['state']['tokens'] = []
    assert live.client.put(path(live, 'state'), headers=auth(live), json=changed).status_code == 409
    assert live.client.put(path(live, 'state'), headers=auth(live), json=body()).status_code == 409
    chat = {'operation_id': command['operation_id'], 'text': 'collision'}
    assert live.client.post(path(live, 'chat'), headers=auth(live), json=chat).status_code == 409
    operation = str(uuid4())
    assert live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': operation, 'text': 'chat'}).status_code == 200
    new = body(2); new['operation_id'] = operation
    assert live.client.put(path(live, 'state'), headers=auth(live), json=new).status_code == 409
    page = live.client.get(path(live, 'events'), headers=auth(live)).json()
    assert [e['seq'] for e in page['items']] == [1, 2]
    assert [e['type'] for e in page['items']] == ['state.updated', 'chat.message']


@pytest.mark.parametrize('change', ['bounds', 'duplicate', 'size', 'grid', 'name', 'phase', 'owner'])
def test_state_invariants_reject_without_partial_write(live, change):
    command = body()
    if change == 'bounds': command['state']['tokens'][0]['x'] = 20
    if change == 'duplicate': command['state']['tokens'][1]['id'] = command['state']['tokens'][0]['id']
    if change == 'size': command['state']['tokens'][0]['size'] = 5
    if change == 'grid': command['state']['map']['width'] = True
    if change == 'name': command['state']['tokens'][0]['name'] = {'en': None, 'fr': None}
    if change == 'phase': command['state']['phase'] = 'anything'
    if change == 'owner': command['state']['tokens'][0]['owner_sub'] = 'user/forged'
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 422
    snapshot = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert snapshot['version'] == 1 and snapshot['tokens'] == []
    assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 0


def test_character_owner_derived_from_hub_roster(live):
    from rpg_hub.core.campaigns import Membership
    with Session(live.accounts.engine) as db:
        member = db.get(Membership, (live.campaign.id, live.alice.id))
        character = member.character_ref
    command = body(); command['state']['tokens'][0]['source_ref'] = character
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert state['tokens'][0]['owner_sub'] == live.alice.id
    command = body(2); command['state']['tokens'][0]['source_ref'] = 'characters:character/not-in-roster'
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 422


def test_concurrent_state_updates_only_one_commits(live):
    async def race():
        actor = await live.app.state.identity.verify(live.tokens['gm'])
        results = await asyncio.gather(*(live.app.state.rooms.replace_state(actor, live.session_id,
            Update.model_validate(body()), str(uuid4())) for _ in range(2)), return_exceptions=True)
        assert sum(isinstance(result, dict) for result in results) == 1
        assert sum(isinstance(result, TableError) and result.status == 409 for result in results) == 1
    live.client.portal.call(race)
    assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 1


def test_migration_adopts_02_data_and_rejects_future_schema(tmp_path):
    location = 'sqlite:///' + str(tmp_path / 'legacy.sqlite')
    engine = create_engine(location)
    for table in (RoomRecord.__table__, ChatEvent.__table__, JournalDelivery.__table__):
        table.create(engine)
    ident = str(uuid4())
    with Session(engine) as db:
        db.add(RoomRecord(id=ident, campaign_ref='campaign/old', seq=1))
        db.add(ChatEvent(id=str(uuid4()), session_id=ident, seq=1, actor_sub='user/old', operation_id=str(uuid4()), text='legacy message', created_at='2026-10-15T00:00:00Z'))
        db.commit()
    engine.dispose()
    store = Store(location)
    assert store.messages(ident)[0][0]['payload']['text'] == 'legacy message'
    assert store.snapshot(ident, 'campaign/old')['tokens'] == []
    with store.engine.begin() as connection:
        assert connection.execute(text('SELECT version FROM table_schema_version')).scalar() == LATEST
        connection.execute(text('UPDATE table_schema_version SET version=999'))
    store.engine.dispose()
    with pytest.raises(RuntimeError, match='newer'):
        Store(location)


def test_token_identifier_cannot_be_reassigned(live):
    command = body()
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    deleted = body(2); deleted['state']['tokens'] = []
    assert live.client.put(path(live, 'state'), headers=auth(live), json=deleted).status_code == 200
    changed = deepcopy(command); changed['operation_id'] = str(uuid4()); changed['expected_version'] = 3
    changed['state']['tokens'][0]['source_ref'] = 'codex:npc/impostor'
    assert live.client.put(path(live, 'state'), headers=auth(live), json=changed).status_code == 409
    assert live.client.get(path(live, 'state'), headers=auth(live)).json()['tokens'] == []


def test_large_state_rejected_before_persistence_or_broadcast(live):
    command = body()
    template = command['state']['tokens'][0]
    template['name'] = {'en': 'é' * 200, 'fr': 'é' * 200}
    command['state']['tokens'] = [dict(template, id='token/' + str(uuid4())) for _ in range(100)]
    response = live.client.put(path(live, 'state'), headers=auth(live), json=command)
    assert response.status_code == 422
    snapshot = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert snapshot['version'] == 1 and snapshot['tokens'] == []
    assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 0


def test_multibyte_snapshot_and_event_fit_wire_limit(live):
    import json
    command = body()
    template = command['state']['tokens'][0]
    template['name'] = {'en': 'é' * 200, 'fr': 'é' * 200}
    command['state']['tokens'] = [dict(template, id='token/' + str(uuid4())) for _ in range(40)]
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm); until(gm, 'presence.updated')
        assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
        raw = gm.receive_text()
        assert len(raw.encode('utf-8')) <= 65536
        assert json.loads(raw)['type'] == 'state.updated'
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        gm.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {}})
        until(gm, 'session.ready')
        raw = gm.receive_text()
        assert len(raw.encode('utf-8')) <= 65536
        assert len(json.loads(raw)['payload']['tokens']) == 40
