import asyncio
from datetime import timedelta
from time import time, monotonic
from uuid import UUID, uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from starlette.websockets import WebSocketDisconnect

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from rpg_table.errors import TableError
from rpg_table.store import ChatEvent, JournalDelivery
from tests.support.real_hub import world


@pytest.fixture
def live(tmp_path):
    value = world(tmp_path)
    with TestClient(value.app) as client:
        value.client = client
        response = client.post(f'/api/v1/sessions/{value.session_id}/table', headers=auth(value))
        assert response.status_code == 201, response.text
        yield value
    value.accounts.close()


def auth(live, who='gm'):
    return {'Authorization': 'Bearer ' + live.tokens[who]}


def path(live, suffix='ws', ident=None):
    return f'/api/v1/sessions/{ident or live.session_id}/{suffix}'


def resume(socket, after=0):
    socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': after}})
    assert until(socket, 'session.ready')['payload']['role'] in ('gm', 'player')
    return until(socket, 'state.snapshot')


def until(socket, kind):
    for _ in range(20):
        event = socket.receive_json()
        if event['type'] == kind:
            return event
    raise AssertionError('Expected ' + kind)


def test_real_hub_jwt_two_players_chat_outbox_replay(live):
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        assert resume(alice)['payload']['last_seq'] == 0
        with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
            resume(bob)
            presence = live.client.get(path(live, 'presence'), headers=auth(live)).json()
            assert presence['total'] == 2
            operation = str(uuid4())
            command = {'v': 1, 'type': 'chat.send', 'request_id': str(uuid4()), 'payload': {'operation_id': operation, 'text': 'Bonjour le monde'}}
            alice.send_json(command)
            event = until(bob, 'chat.message')
            assert event['payload']['actor_sub'] == live.alice.id
            assert until(alice, 'chat.message')['event_id'] == event['event_id']
            assert until(alice, 'ack')['payload']['operation_id'] == operation
            # Idempotent retry neither duplicates the stored message nor generates another die/action.
            alice.send_json(command)
            assert until(alice, 'ack')['payload']['event_id'] == event['event_id']
            assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 1
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        assert resume(bob)['payload']['last_seq'] == 1
        assert until(bob, 'chat.message')['event_id'] == event['event_id']
    # Drive one real journal delivery without depending on a wall-clock retry interval.
    async def deliver():
        rows = live.app.state.store.pending(time())
        for row in rows:
            result = await live.app.state.hub.append(row.session_id, row.entry, str(uuid4()))
            assert result['event_id'] == event['event_id']
            live.app.state.store.delivery(row.event_id, sent=True)
    live.client.portal.call(deliver)
    from rpg_hub.core.journal import LogEntry
    with Session(live.accounts.engine) as db:
        rows = db.exec(select(LogEntry)).all()
        assert len(rows) == 1 and rows[0].text == 'Bonjour le monde'
        assert rows[0].sender_ref == 'service/table'
    with Session(live.app.state.store.engine) as db:
        assert db.exec(select(JournalDelivery)).one().status == 'sent'


def test_current_membership_revoked_before_write_and_delivery(live):
    from rpg_hub.core.campaigns import Membership
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        with Session(live.accounts.engine) as db:
            member = db.get(Membership, (live.campaign.id, live.alice.id))
            member.active = False; db.add(member); db.commit()
        # An already valid JWT is no longer sufficient, including idle recipient delivery.
        result = live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'AFTER_EXCLUSION'})
        assert result.status_code == 200
        with pytest.raises(WebSocketDisconnect):
            alice.receive_json()
        assert live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
            json={'operation_id': str(uuid4()), 'text': 'DENIED_WRITE'}).status_code == 404
    assert live.client.get(path(live, 'events'), headers=auth(live)).json()['total'] == 1


@pytest.mark.parametrize('who', ['outsider'])
def test_no_global_admin_or_cross_campaign_access(live, who):
    assert live.client.get(path(live, 'state'), headers=auth(live, who)).status_code == 404
    assert live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
        json={'operation_id': str(uuid4()), 'text': 'not sent'},).status_code == 200
    assert live.client.get(path(live, 'events', live.other_id), headers=auth(live, 'alice')).status_code == 404
    assert live.client.post(path(live, 'table', live.other_id), headers=auth(live)).status_code == 201
    assert live.client.get(path(live, 'events', live.other_id), headers=auth(live)).json()['total'] == 0


def test_session_participant_is_checked_and_expiry_is_real(live):
    from rpg_hub.core.sessions import SessionParticipant
    with Session(live.accounts.engine) as db:
        row = db.get(SessionParticipant, ('session/' + live.session_id, live.alice.id))
        row.last_seen -= timedelta(seconds=91); db.add(row); db.commit()
    # Campaign member without a live session participation cannot join or write.
    with pytest.raises(WebSocketDisconnect):
        with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']):
            pass
    assert live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
        json={'operation_id': str(uuid4()), 'text': 'not sent'}).status_code == 404
    # Real hub rejects a machine presence heartbeat: this must stay explicit for ticket10.
    async def attempt():
        with pytest.raises(TableError) as error:
            await live.app.state.hub.request('PUT', f'/api/v1/sessions/{live.session_id}/presence', str(uuid4()), json={'character_ref': None})
        assert error.value.status == 503
    live.client.portal.call(attempt)


def test_hub_real_rotation_and_wrong_identity(live):
    assert live.client.get(path(live, 'state'), headers=auth(live, 'alice')).status_code == 200
    live.issuer.rotate()
    rotated = live.issuer.user_token(live.cookies['alice'], 'rpg-table')['access_token']
    assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer ' + rotated}).status_code == 401
    live.app.state.identity.cache._clock = lambda: monotonic() + 31
    assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer ' + rotated}).status_code == 200
    # Previous key remains trusted during rotation overlap.
    assert live.client.get(path(live, 'state'), headers=auth(live, 'alice')).status_code == 200
    wrong_audience = live.issuer.user_token(live.cookies['alice'], 'rpg-hub')['access_token']
    assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer ' + wrong_audience}).status_code == 401
    forged = jwt.encode({'sub': live.alice.id}, 'invalid-test-key-of-at-least-32-characters', algorithm='HS256', headers={'typ': 'at+jwt', 'kid': 'fake'})
    assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer ' + forged}).status_code == 401
    assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer invalid'}).status_code == 401
    live.app.state.identity.settings = Settings(issuer='https://wrong.example')
    assert live.client.get(path(live, 'state'), headers=auth(live)).status_code == 401


def test_claims_and_expiration_rejected_using_hub_key(live):
    from cryptography.hazmat.primitives import serialization
    key_path = sorted((live.issuer.key_dir).glob('*.pem'))[0]
    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    claims = jwt.decode(live.tokens['alice'], options={'verify_signature': False})
    header = jwt.get_unverified_header(live.tokens['alice'])
    variants = [claims | {'exp': int(time()) - 1, 'nbf': int(time()) - 10, 'iat': int(time()) - 10},
        claims | {'iss': 'urn:rpg:dev:local'}, claims | {'exp': claims['iat'] + 901},
        claims | {'aud': ['rpg-table']}, claims | {'iat': True}, claims | {'scope': ['hub:read']}]
    for variant in variants:
        token = jwt.encode(variant, key, algorithm='RS256', headers=header)
        assert live.client.get(path(live, 'state'), headers={'Authorization': 'Bearer ' + token}).status_code == 401
    with pytest.raises(ValueError):
        Settings(issuer='urn:rpg:dev:local')


def test_strict_protocol_validation_and_no_browser_bearer(live):
    for suffix, headers, protocols in [('?token=DO_NOT_LOG', auth(live), ['rpg-table.v1']),
            ('', auth(live), []), ('', auth(live) | {'Origin': 'https://evil.example'}, ['rpg-table.v1']),
            ('', auth(live) | {'Cookie': 'secret=invalid'}, ['rpg-table.v1'])]:
        with pytest.raises(WebSocketDisconnect):
            with live.client.websocket_connect(path(live) + suffix, headers=headers, subprotocols=protocols):
                pass
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as socket:
        resume(socket); until(socket, 'presence.updated')
        socket.send_text('{invalid')
        assert until(socket, 'error')['payload']['error']['code'] == 'bad_request'
        socket.send_json({'v': 1, 'type': 'chat.send', 'request_id': str(uuid4()),
            'payload': {'operation_id': str(uuid4()), 'text': 'text', 'actor_sub': live.alice.id}})
        assert until(socket, 'error')['payload']['error']['code'] == 'validation_error'
        socket.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        assert until(socket, 'pong')['payload'] == {}
    for bad in ({'v': 2}, {'v': True}):
        with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as socket:
            socket.send_json(bad)
            with pytest.raises(WebSocketDisconnect):
                socket.receive_json()


def test_rest_envelope_idempotency_and_redaction(live, caplog):
    operation = str(uuid4())
    for _ in range(2):
        result = live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': operation, 'text': 'Sentinel-private-chat'})
        assert result.status_code == 200
    result = live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': operation, 'text': 'different'})
    assert result.status_code == 409
    for query in ('?lang=es', '?limit=201', '?offset=-1', '?unknown=SECRET', '?limit=1&limit=2'):
        result = live.client.get(path(live, 'events') + query, headers=auth(live))
        assert result.status_code == 422
        assert result.json()['error']['details'] == []
    assert live.client.get('/missing').json()['error']['code'] == 'not_found'
    assert live.client.get(path(live, 'state')).status_code == 401
    assert live.tokens['gm'] not in caplog.text
    assert 'Sentinel-private-chat' not in caplog.text
    result = live.client.get(path(live, 'events') + '?limit=1&offset=99', headers=auth(live))
    assert result.headers['cache-control'] == 'no-store'
    assert result.json()['total'] == 1 and result.json()['items'] == []
    UUID(result.headers['x-request-id'])


def test_missing_hub_fails_closed_and_chat_survives_restart(live):
    result = live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'durable'})
    assert result.status_code == 200
    # New app on same persistent database; remote hub continues to be the authority.
    app = create_app(live.settings, hub_transport=live.transport, identity_transport=live.transport, sources=live.app.state.sources)
    with TestClient(app) as second:
        result = second.get(path(live, 'events'), headers=auth(live))
        assert result.json()['total'] == 1
        assert result.json()['items'][0]['payload']['text'] == 'durable'
    async def broken(request):
        return httpx.Response(503, json={'secret': 'UPSTREAM_SECRET'})
    live.app.state.hub.transport = httpx.MockTransport(broken)
    result = live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'not saved'})
    assert result.status_code == 503 and 'UPSTREAM_SECRET' not in result.text
    with Session(live.app.state.store.engine) as db:
        assert len(db.exec(select(ChatEvent)).all()) == 1


def test_machine_allocation_revocation_blocks_current_token(live):
    from rpg_hub.identity.issuer import ServiceClient
    with Session(live.accounts.engine) as db:
        client = db.get(ServiceClient, 'table')
        client.active = False; db.add(client); db.commit()
    result = live.client.post(path(live, 'chat'), headers=auth(live),
        json={'operation_id': str(uuid4()), 'text': 'MUST_NOT_SAVE'})
    assert result.status_code == 503
    with Session(live.app.state.store.engine) as db:
        assert db.exec(select(ChatEvent)).all() == []


def test_participant_beyond_first_hub_context_page(live):
    from rpg_hub.core.accounts import User, now
    from rpg_hub.core.campaigns import Membership
    from rpg_hub.core.sessions import SessionParticipant
    # Real hub query sorts by subject, so place Alice after 201 current participants.
    with Session(live.accounts.engine) as db:
        for i in range(201):
            sub = f'user/00000000-0000-0000-0000-{i:012d}'
            db.add(User(id=sub, username=f'roster{i}', password_hash='unused'))
            db.add(Membership(campaign_id=live.campaign.id, user_id=sub, role='player', character_ref=f'characters:character/pj{i}'))
            db.add(SessionParticipant(session_id='session/' + live.session_id, user_id=sub,
                character_ref=f'characters:character/pj{i}', last_seen=now()))
        db.commit()
    result = live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
        json={'operation_id': str(uuid4()), 'text': 'After page one'})
    assert result.status_code == 200


def test_concurrent_retry_and_transactional_outbox(live):
    async def concurrent():
        from rpg_table.realtime import Chat
        actor = await live.app.state.identity.verify(live.tokens['gm'])
        body = Chat(operation_id=uuid4(), text='concurrent')
        results = await asyncio.gather(*(live.app.state.rooms.chat(actor, live.session_id, body, str(uuid4())) for _ in range(8)))
        assert len({r['event_id'] for r in results}) == 1
    live.client.portal.call(concurrent)
    with Session(live.app.state.store.engine) as db:
        assert len(db.exec(select(ChatEvent)).all()) == 1
        assert len(db.exec(select(JournalDelivery)).all()) == 1


def test_socket_expires_without_client_activity(live):
    from cryptography.hazmat.primitives import serialization
    key = serialization.load_pem_private_key(next(live.issuer.key_dir.glob('*.pem')).read_bytes(), password=None)
    claims = jwt.decode(live.tokens['gm'], options={'verify_signature': False})
    claims['exp'] = int(time()) + 2
    token = jwt.encode(claims, key, algorithm='RS256', headers=jwt.get_unverified_header(live.tokens['gm']))
    with live.client.websocket_connect(path(live), headers={'Authorization': 'Bearer ' + token}, subprotocols=['rpg-table.v1']) as socket:
        resume(socket); until(socket, 'presence.updated')
        with pytest.raises(WebSocketDisconnect) as error:
            socket.receive_json()
        assert error.value.code == 1008


def test_invalid_frames_share_subject_rate_limit(live):
    from rpg_table.realtime import Room, Peer
    from unittest.mock import AsyncMock
    class Frames:
        async def receive(self):
            return {'type': 'websocket.receive', 'text': '{invalid'}
    async def flood():
        actor = await live.app.state.identity.verify(live.tokens['gm'])
        rooms = live.app.state.rooms
        rooms.rates[actor['sub']] = (0, monotonic())
        # The parser must debit malformed input before emitting replies or calling hub.
        with pytest.raises(TableError) as error:
            await rooms.read_command(Frames(), 1, actor)
        assert error.value.status == 429
        socket = AsyncMock()
        peer = Peer(socket, actor, live.session_id)
        for i in range(101):
            await rooms.queue(peer, {'type': 'test'})
        socket.close.assert_awaited_once_with(code=1013)
    live.client.portal.call(flood)


def test_configured_logs_stderr_redacted_and_correlated(live, capsys):
    import json
    import logging
    from rpg_table.logging_utils import configure_logging
    logger, root = logging.getLogger('rpg-table.requests'), logging.getLogger()
    old, old_root = (logger.handlers[:], logger.level, logger.propagate), (root.handlers[:], root.level)
    try:
        configure_logging()
        response = live.client.get(path(live, 'events') + '?unknown=SECRET_QUERY',
            headers=auth(live) | {'X-Request-ID': str(uuid4())})
        captured = capsys.readouterr()
        assert captured.out == ''
        records = [json.loads(line) for line in captured.err.splitlines() if line]
        record = next(row for row in records if row['request_id'] == response.headers['x-request-id'])
        assert record['timestamp'].endswith('Z') and record['status'] == 422
        assert 'SECRET_QUERY' not in captured.err and live.tokens['gm'] not in captured.err
    finally:
        logger.handlers, logger.level, logger.propagate = old
        root.handlers, root.level = old_root
