import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlmodel import Session, select

from rpg_table.api.app import create_app
from rpg_table.dice import parse, evaluate, RollCommand
from rpg_table.errors import TableError
from rpg_table.store import RollRecord, JournalDelivery
from tests.test_rooms import live, auth, path, resume, until
from tests.test_skeleton import MCP_HEADERS


@pytest.mark.parametrize('expression', ['', '3', '0d6', '1d1', '101d6', '100d6+1d4', '1d1001', '1d6+', '1d6**2', '__import__(x)', '1d6 adv', '2d20 dis', '1d20+1d4 adv', '-d20 adv', '1d20+10001', '1d6+5000+5001', '1d6/2', '1d6\t+2', '١d6', '+'.join(['1d2'] * 21)])
def test_invalid_notation_rejected(expression):
    with pytest.raises(TableError) as error:
        parse(expression)
    assert error.value.status == 422


def test_additive_signed_pools_and_boundaries():
    values = iter([19, 3, 0])
    result = evaluate(parse(' d20 + 1d4 - d6 - 2 '), randbelow=lambda sides: next(values))
    assert result['expression'] == '1d20+1d4-1d6-2'
    assert result['dice'] == [20, 4, 1] and result['kept'] == [20, 4, -1]
    assert result['total'] == 21 and result['modifier'] == -2
    assert evaluate(parse('100d1000+10000'), randbelow=lambda sides: sides - 1)['total'] == 110000
    assert evaluate(parse('-d6+3'), randbelow=lambda sides: 0)['total'] == 2


@pytest.mark.parametrize('mode,total,natural', [('adv', 25, 20), ('dis', 6, 1)])
def test_adv_dis_keep_raw_and_apply_modifier_once(mode, total, natural):
    values = iter([0, 19])
    result = evaluate(parse('1d20+5 ' + mode), randbelow=lambda sides: next(values))
    assert result['dice'] == [1, 20] and result['kept'] == [natural]
    assert result['total'] == total and result['natural'] == natural
    assert result['crit'] == ('crit' if mode == 'adv' else 'fumble')


def command(visibility='public'):
    return {'operation_id': str(uuid4()), 'expression': '1d20+2 adv', 'reason': 'Attack', 'visibility': visibility}


def test_roll_retry_histories_and_transactional_journal(live, monkeypatch):
    count = []
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: count.append(sides) or 0)
    body = command()
    first = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body)
    assert first.status_code == 200 and first.json()['total'] == 3
    retry = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body)
    assert retry.json()['roll_id'] == first.json()['roll_id'] and count == [20, 20]
    changed = body | {'expression': '1d20+3 adv'}
    assert live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=changed).status_code == 409
    assert count == [20, 20]
    assert live.client.post(path(live, 'chat'), headers=auth(live, 'alice'), json={'operation_id': body['operation_id'], 'text': 'collision'}).status_code == 409
    with Session(live.app.state.store.engine) as db:
        roll = db.exec(select(RollRecord)).one()
        delivery = db.get(JournalDelivery, roll.id)
        assert delivery.entry['type'] == 'roll' and delivery.entry['visibility'] == 'public'
        assert delivery.entry['data']['total'] == 3
    app = create_app(live.settings, hub_transport=live.transport, identity_transport=live.transport, sources=live.app.state.sources)
    with TestClient(app) as client:
        response = client.get(path(live, 'rolls'), headers=auth(live, 'alice'))
        assert response.json()['total'] == 1 and response.json()['items'][0]['payload']['total'] == 3


def test_secret_roll_absent_from_player_live_replay_pages_and_totals(live):
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        secret = command('gm') | {'reason': 'GM_SECRET_DRAGON'}
        assert live.client.post(path(live, 'rolls'), headers=auth(live), json=secret).status_code == 200
        public = command()
        assert live.client.post(path(live, 'rolls'), headers=auth(live), json=public).status_code == 200
        # A secret event must never be present even before the next public event: only the bare indicator (JC-3).
        assert alice.receive_json() == {'v': 1, 'type': 'gm.rolling', 'payload': {}}
        event = alice.receive_json()
        assert event['type'] == 'roll.result' and event['payload']['reason'] == 'Attack'
    for suffix in ('rolls', 'events'):
        response = live.client.get(path(live, suffix) + '?limit=1', headers=auth(live, 'alice'))
        assert response.json()['total'] == 1 and 'GM_SECRET' not in response.text
        assert live.client.get(path(live, suffix), headers=auth(live)).json()['total'] == 2
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        event = alice.receive_json()
        assert event['type'] == 'roll.result' and 'GM_SECRET' not in str(event)
        assert alice.receive_json()['type'] == 'presence.updated'
    assert live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=secret | {'operation_id': str(uuid4())}).status_code == 403


def test_ws_roll_and_concurrent_retry(live, monkeypatch):
    values = []
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: values.append(sides) or 1)
    body = command()
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        alice.send_json({'v': 1, 'type': 'roll.request', 'request_id': str(uuid4()), 'payload': body})
        assert until(alice, 'roll.result')['payload']['total'] == 4
        assert until(alice, 'ack')['payload']['roll_id'].startswith('roll/')
    async def race():
        actor = await live.app.state.identity.verify(live.tokens['alice'])
        parsed = RollCommand.model_validate(body)
        results = await asyncio.gather(*(live.app.state.rooms.roll(actor, live.session_id, parsed, str(uuid4())) for _ in range(4)))
        assert len({row['roll_id'] for row in results}) == 1
    live.client.portal.call(race)
    assert values == [20, 20]


def test_roll_rollback_does_not_persist_partial_event(live, monkeypatch):
    def failed(expression):
        raise TableError(503)
    monkeypatch.setattr('rpg_table.store.evaluate', failed)
    assert live.client.post(path(live, 'rolls'), headers=auth(live), json=command()).status_code == 503
    assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 0
    with Session(live.app.state.store.engine) as db:
        assert db.exec(select(RollRecord)).all() == []
        assert db.exec(select(JournalDelivery)).all() == []


def mcp_call(live, arguments, who='gm'):
    response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live, who) | {'Host': '127.0.0.1'},
        json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'roll', 'arguments': arguments}})
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    return response.json()['result']


def test_mcp_roll_shared_identity_retry_and_errors(live):
    body = command()
    args = body | {'session_id': live.session_id}
    result = mcp_call(live, args, 'alice')
    assert not result.get('isError') and result['structuredContent']['roll_id'].startswith('roll/')
    retry = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body)
    assert retry.json()['roll_id'] == result['structuredContent']['roll_id']
    invalid = mcp_call(live, args | {'expression': 'CLIENT_SECRET_BAD_DICE'})
    assert invalid['isError'] and invalid['structuredContent']['error']['code'] == 'validation_error'
    assert 'CLIENT_SECRET' not in json.dumps(invalid)
    invalid = mcp_call(live, args | {'seed': 'DO_NOT_ECHO'})
    assert invalid['isError'] and 'DO_NOT_ECHO' not in json.dumps(invalid)
    denied = mcp_call(live, args, 'outsider')
    assert denied['isError'] and denied['structuredContent']['error']['code'] == 'not_found'


def test_real_dice_faces_are_bounded_and_modifier_added_by_server():
    result = evaluate(parse('1d20+5'), entered=[14])
    assert result['source'] == 'manual' and result['total'] == 19 and result['natural'] == 14
    assert evaluate(parse('1d20+2 adv'), entered=[3, 18])['total'] == 20
    assert evaluate(parse('2d6+1d4-1'), entered=[6, 6, 4])['total'] == 15
    assert evaluate(parse('1d20'), randbelow=lambda sides: 0)['source'] == 'server'
    for expression, faces in (('1d20+5', [21]), ('1d20+5', [14, 2]), ('1d20 adv', [5]), ('2d6', [6, 7]), ('1d20', [])):
        with pytest.raises(TableError) as error:
            evaluate(parse(expression), entered=faces)
        assert error.value.status == 422
    with pytest.raises(ValueError):
        RollCommand.model_validate({'operation_id': str(uuid4()), 'expression': '1d20', 'entered': [0]})


def test_real_dice_roll_over_http_retry_and_hash_compatibility(live, monkeypatch):
    monkeypatch.setattr('rpg_table.dice.secrets.randbelow', lambda sides: (_ for _ in ()).throw(AssertionError('no server draw')))
    body = command() | {'expression': '1d20+4', 'entered': [11]}
    first = live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body)
    assert first.status_code == 200, first.text
    assert first.json()['source'] == 'manual' and first.json()['total'] == 15 and first.json()['modifier'] == 4
    assert live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body).json()['roll_id'] == first.json()['roll_id']
    assert live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=body | {'entered': [12]}).status_code == 409
    assert live.client.post(path(live, 'rolls'), headers=auth(live, 'alice'), json=command() | {'expression': '1d20', 'entered': [25]}).status_code == 422
    # A server roll hashes exactly as before manual entry existed (no "entered" key).
    plain = RollCommand.model_validate(command())
    assert 'entered' not in plain.hashed('1d20+2 adv')
