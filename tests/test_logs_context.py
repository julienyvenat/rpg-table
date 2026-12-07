"""Page santé, lot 0: action context on every line, secret filter, one request id along REST, WebSocket and AI turns (SA-7)."""
import asyncio
import io
import json
import logging
from uuid import uuid4

import httpx
import httpx2
import pytest

from rpg_table.logging_utils import (CONTEXT, LOGGER_NAME, NO_REQUEST_ID, LibraryFormatter, begin, bind, line,
                                     propagate_request_id, redact)
from tests.test_agents import bridge, command, frame
from tests.test_rooms import auth, live, path, resume, until

SENTINELS = {
    'jwt': 'eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiJTRU5USU5FTCJ9.c2lnbmF0dXJlU0VOVElORUw',
    'anthropic': 'sk-ant-api03-SENTINELKEY0123456789',
    'google': 'AIzaSENTINELKEY0123456789abcdef',
    'password': 'SENTINEL-PASSWORD-42',
    'signature': 'SENTINELSIGNATURE42',
}


class Recorder(httpx.AsyncBaseTransport):
    """Delegates to the real hub and keeps the X-Request-ID of every table -> hub call."""
    def __init__(self, inner):
        self.inner, self.ids = inner, []

    async def handle_async_request(self, request):
        self.ids.append(request.headers.get('x-request-id'))
        return await self.inner.handle_async_request(request)


@pytest.fixture
def logs():
    stream, logger = io.StringIO(), logging.getLogger(LOGGER_NAME)
    handler = logging.StreamHandler(stream)
    logger.addHandler(handler)
    old = logger.level
    logger.setLevel(logging.INFO)
    yield stream
    logger.removeHandler(handler)
    logger.setLevel(old)


def events(stream):
    return [json.loads(row) for row in stream.getvalue().splitlines() if row.startswith('{')]


def test_redact_masks_known_secret_shapes_and_keeps_ordinary_fields():
    text = (f"Bearer {SENTINELS['jwt']} {SENTINELS['anthropic']} {SENTINELS['google']} password={SENTINELS['password']} "
            f"https://bob:{SENTINELS['password']}@hub/x?a=1&sig={SENTINELS['signature']}")
    masked = redact(text)
    assert not [name for name, value in SENTINELS.items() if value in masked], masked
    ordinary = '{"route": "/api/v1/sessions/{ident}/ws", "type": "token.move", "status": "ok"}'
    assert redact(ordinary) == ordinary


def test_lines_carry_the_action_context_and_library_lines_stay_opaque():
    rid = str(uuid4())
    token = begin(rid, session_id='s-1')
    try:
        bind(user_id='alice', other='ignored')
        own = json.loads(line('ws.command', 'WebSocket command completed', type='chat.send'))
        record = logging.LogRecord('uvicorn.error', logging.ERROR, 'x', 1, 'Bearer ' + SENTINELS['jwt'], (), None)
        library = json.loads(LibraryFormatter().format(record))
    finally:
        CONTEXT.reset(token)
    assert own['request_id'] == library['request_id'] == rid
    assert own['session_id'] == 's-1' and own['user_id'] == 'alice' and 'other' not in own
    assert library['event'] == 'library_event' and SENTINELS['jwt'] not in json.dumps(library)
    assert 'request_id' not in json.loads(line('x', 'y'))


@pytest.mark.parametrize('client', [httpx, httpx2], ids=['httpx', 'httpx2'])
def test_outgoing_calls_carry_the_action_request_id(client):
    propagate_request_id()
    propagate_request_id()
    seen, rid = [], str(uuid4())
    transport = client.MockTransport(lambda request: seen.append(request.headers.get('x-request-id')) or client.Response(204))

    async def call():
        async with client.AsyncClient(transport=transport) as http:
            await http.get('http://gm.invalid/x')

    token = begin(rid)
    try:
        client.Client(transport=transport).get('http://hub.invalid/x')
        asyncio.run(call())
        client.Client(transport=transport).get('http://hub.invalid/x', headers={'X-Request-ID': 'explicit'})
        client.Client(transport=transport).get('https://provider.invalid/x', extensions={NO_REQUEST_ID: True})
    finally:
        CONTEXT.reset(token)
    client.Client(transport=transport).get('http://hub.invalid/x')
    assert seen == [rid, rid, 'explicit', None, None]


def test_websocket_command_is_traced_by_its_request_id_without_private_content(live, logs):
    hub = live.app.state.hub
    hub.transport = recorder = Recorder(hub.transport)
    handshake, rid = str(uuid4()), str(uuid4())
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice') | {'X-Request-ID': handshake},
                                       subprotocols=['rpg-table.v1']) as socket:
        resume(socket)
        assert handshake in recorder.ids
        recorder.ids.clear()
        socket.send_json({'v': 1, 'type': 'chat.send', 'request_id': rid,
            'payload': {'operation_id': str(uuid4()), 'text': 'Sentinel-private-chat password=' + SENTINELS['password']}})
        assert until(socket, 'ack')['request_id'] == rid
        socket.send_json({'v': 1, 'type': 'chat.send', 'request_id': str(uuid4()), 'payload': {'text': ''}})
        until(socket, 'error')
    assert recorder.ids and set(recorder.ids) - {None} >= {rid}
    rows = events(logs)
    done = next(e for e in rows if e['event'] == 'ws.command' and e['request_id'] == rid)
    assert done['type'] == 'chat.send' and done['status'] == 'ok' and done['level'] == 'INFO'
    assert done['session_id'] == str(live.session_id) and done['user_id'] == live.alice.id
    assert any(e['event'] == 'ws.command' and e['status'] == 'validation_error' and e['level'] == 'WARNING' for e in rows)
    text = logs.getvalue()
    assert 'Sentinel-private-chat' not in text and SENTINELS['password'] not in text
    assert live.tokens['alice'] not in text


def test_rest_request_line_has_game_and_user(live, logs):
    rid = str(uuid4())
    response = live.client.get(path(live, 'events'),
                               headers=auth(live, 'alice') | {'X-Request-ID': rid, 'X-Api-Key': SENTINELS['password']})
    assert response.status_code == 200, response.text
    assert response.headers['x-request-id'] == rid
    row = next(e for e in events(logs) if e['event'] == 'http.completed' and e['request_id'] == rid)
    assert row['session_id'] == str(live.session_id) and row['user_id'] == live.alice.id
    assert SENTINELS['password'] not in logs.getvalue()


def test_queued_ai_turn_keeps_the_request_id_of_the_command_that_queued_it(bridge):
    b, rid, seen = bridge, str(uuid4()), []
    stream = b.remote.stream

    def traced(session, body, request):
        seen.append((request, dict(CONTEXT.get() or {})))
        return stream(session, body, request)
    b.remote.stream = traced
    turn = str(uuid4())
    b.remote.frames = [frame(turn, 1, text='ok'), frame(turn, 2, event='turn_completed', status='completed')]

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), rid)
        await b.agents.drain(b.session)
    asyncio.run(run())
    assert seen and seen[0][0] == rid
    assert seen[0][1] == {'request_id': rid, 'session_id': b.session, 'user_id': 'alice'}
    assert CONTEXT.get() is None and b.agents.origins == {}


def test_unreachable_gm_agents_is_logged_with_the_action_request_id(logs):
    """Page santé, recette du lot 6 : l'admin suit l'action par son identifiant et voit pourquoi le tour a échoué."""
    from types import SimpleNamespace
    from rpg_table.agent_client import AgentClient
    from rpg_table.errors import TableError
    from tests.test_agent_client import Tokens

    def down(request):
        raise httpx.ConnectError('connection refused', request=request)
    client = AgentClient(SimpleNamespace(gm_agents_origin='https://gm.example'), Tokens(),
                         transport=httpx.MockTransport(down))
    rid = str(uuid4())

    async def run():
        token = begin(rid, session_id='s1', user_id='alice')
        try:
            for call in (client.request('GET', '/sessions/x', rid), anext(client.stream('x', {}, rid))):
                with pytest.raises(TableError):
                    await call
        finally:
            CONTEXT.reset(token)
    asyncio.run(run())
    rows = [e for e in events(logs) if e['event'] == 'upstream.failed']
    assert len(rows) == 2 and all(row['level'] == 'WARNING' and row['request_id'] == rid and row['session_id'] == 's1'
                                  and row['upstream'] == 'rpg-gm-agents' and row['error_type'] == 'ConnectError'
                                  for row in rows), rows
    assert 'PRIVATE_MACHINE_TOKEN' not in logs.getvalue()


def test_an_ai_turn_that_does_not_complete_is_logged_under_the_request_id_that_queued_it(bridge, logs):
    b, rid = bridge, str(uuid4())
    b.remote.missing = True  # gm-agents ne répond plus : ni flux ni état du tour

    async def run():
        await b.agents.enqueue(b.alice, b.session, command(b), rid)
        await b.agents.drain(b.session)
    asyncio.run(run())
    row = next(e for e in events(logs) if e['event'] == 'agent.action_failed')
    assert row['level'] == 'WARNING' and row['request_id'] == rid and row['session_id'] == b.session
    assert row['status'] == 'uncertain' and row['error_code'] == 'reconciliation_required'
    assert row['action_id'].startswith('action/') and 'I investigate' not in logs.getvalue()


def test_a_failing_journal_never_breaks_the_request(live, monkeypatch):
    import rpg_table.logging_utils as logs
    def broken(*args, **kwargs):
        raise RuntimeError('journal down')
    monkeypatch.setattr(logs, 'line', broken)
    response = live.client.get(path(live, 'events'), headers=auth(live, 'alice'))
    assert response.status_code == 200 and logs.CONTEXT.get() is None
