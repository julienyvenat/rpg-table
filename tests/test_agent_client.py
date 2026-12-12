"""Boundary tests for untrusted gm SSE/replay, complementary to the real stack."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from rpg_table.agent_client import AgentClient, TurnRefused
from rpg_table.errors import TableError


TURN = str(uuid4())


class Tokens:
    def __init__(self):
        self.calls = []

    async def _token(self, audience, rid, *, scopes, min_validity=0):
        self.calls.append((audience, scopes, rid))
        return 'PRIVATE_MACHINE_TOKEN'


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk


def frame(**changes):
    return {'turn_id': TURN, 'seq': 1, 'event_visibility': 'all', 'text': 'Narration sûre', **changes}


def test_frame_visibility_never_promotes_internal_or_gm_data():
    assert AgentClient.frame('narration', frame())['visibility'] == 'public'
    assert AgentClient.frame('narration', frame(event_visibility='gm'))['visibility'] == 'gm'
    for kind in ('intent', 'effect.proposed', 'effect.rejected', 'resolution.warning', 'resolution.refused'):
        value = AgentClient.frame(kind, frame(text='GM_SECRET'))
        assert value['visibility'] == 'gm'
        assert value['data']['text'] == 'GM_SECRET'
    assert AgentClient.frame('roll', frame(visibility='gm'))['data']['visibility'] == 'gm'
    assert 'turn_id' not in AgentClient.frame('narration', frame())['data']


@pytest.mark.parametrize('kind,value,seq', [
    ('unexpected.secret', frame(), None), ('narration', [], None),
    ('narration', frame(seq=True), None), ('narration', frame(seq=0), None),
    ('narration', frame(turn_id='not-a-uuid'), None),
    ('narration', frame(event_visibility='public'), None),
    ('narration', frame(), '2'),
    ('narration', frame(text='é' * 25000), None),
])
def test_invalid_or_oversized_frames_fail_closed(kind, value, seq):
    with pytest.raises(TableError) as error:
        AgentClient.frame(kind, value, seq)
    assert error.value.status == 503


def client_for_response(response):
    tokens = Tokens()
    requests = []

    def handle(request):
        requests.append(request)
        return response

    client = AgentClient(SimpleNamespace(gm_agents_origin='https://gm.example'), tokens,
                         transport=httpx.MockTransport(handle))
    return client, tokens, requests


def test_sse_fragmented_utf8_multiline_crlf_and_comments_use_fixed_origin():
    data = json.dumps(frame(), ensure_ascii=False).encode()
    # JSON whitespace permits multiline data; the UTF-8 sequence itself is split
    # across network chunks to exercise buffering before decoding.
    data = data.replace(b', "text"', b',\r\ndata: "text"')
    wire = b': keepalive\r\nid: 1\r\nevent: narration\r\ndata: ' + data + b'\r\n\r\n'
    split = wire.index('û'.encode()) + 1
    client, tokens, requests = client_for_response(httpx.Response(200,
        headers={'content-type': 'text/event-stream; charset=utf-8'},
        stream=Chunks([wire[:17], wire[17:split], wire[split:]])))

    async def run():
        return [event async for event in client.stream(TURN, {'text': 'Action'}, 'request-1')]

    events = asyncio.run(run())
    assert len(events) == 1 and events[0]['data']['text'] == 'Narration sûre'
    assert events[0]['seq'] == 1 and events[0]['turn_id'] == TURN
    assert str(requests[0].url) == f'https://gm.example/api/v1/sessions/{TURN}/turns'
    assert requests[0].headers['authorization'] == 'Bearer PRIVATE_MACHINE_TOKEN'
    assert requests[0].headers['accept'] == 'text/event-stream'
    assert tokens.calls == [('gm-agents', ['gm-agents:run'], 'request-1')]


@pytest.mark.parametrize('wire', [
    b'event: narration\nid: 1\ndata: {"unfinished":',
    b'event: narration\nid: 1\ndata: not-json\n\n',
    b'event: narration\nid: 1\ndata: \xff\n\n',
    b'x' * 65537,
    b'event: narration\nid: 2\ndata: ' + json.dumps(frame()).encode() + b'\n\n',
])
def test_sse_corruption_limits_and_truncated_disconnect_are_errors(wire):
    client, _, _ = client_for_response(httpx.Response(200, headers={'content-type': 'text/event-stream'},
        stream=Chunks([wire])))

    async def run():
        return [event async for event in client.stream(TURN, {}, 'rid')]

    with pytest.raises(TableError) as error:
        asyncio.run(run())
    assert error.value.status == 503


@pytest.mark.parametrize('status,content_type,expected', [(200, 'application/json', 503),
    (302, 'text/event-stream', 503), (503, 'text/event-stream', 503), (409, 'text/event-stream', 409)])
def test_stream_rejects_wrong_content_redirects_and_http_errors(status, content_type, expected):
    client, _, _ = client_for_response(httpx.Response(status,
        headers={'content-type': content_type, 'location': 'https://untrusted.example'}, content=b'PRIVATE_UPSTREAM_ERROR'))

    async def run():
        return [event async for event in client.stream(TURN, {}, 'rid')]

    with pytest.raises(TableError) as error:
        asyncio.run(run())
    assert error.value.status == expected
    assert 'PRIVATE_UPSTREAM_ERROR' not in str(error.value)


def test_turn_reconciliation_preserves_gaps_and_secret_visibility():
    value = {'turn_id': TURN, 'status': 'completed', 'events': [
        {'seq': 1, 'event': 'turn.started', 'visibility': 'all', 'data': {}},
        {'seq': 4, 'event': 'narration', 'visibility': 'gm', 'data': {'text': 'GM_SECRET'}},
        {'seq': 5, 'event': 'turn.completed', 'visibility': 'all', 'data': {}}]}
    client, _, requests = client_for_response(httpx.Response(200, json=value))
    status, turn, events = asyncio.run(client.lookup_turn(TURN, 'operation', 'user/alice', 'rid'))
    assert status == 'completed' and turn == TURN
    assert [event['seq'] for event in events] == [1, 4, 5]
    assert events[1]['visibility'] == 'gm'
    assert requests[0].url.params['subject_sub'] == 'user/alice'


@pytest.mark.parametrize('mutate', [
    lambda value: value.update(status='unknown'),
    lambda value: value.update(turn_id='invalid'),
    lambda value: value['events'].append(value['events'][0]),
    lambda value: value['events'][0].update(seq=True),
    lambda value: value['events'][0].update(data=[]),
    lambda value: value.update(events=[{}] * 2001),
])
def test_malformed_reconciliation_is_never_accepted(mutate):
    value = {'turn_id': TURN, 'status': 'running', 'events': [
        {'seq': 1, 'event': 'turn.started', 'visibility': 'all', 'data': {}}]}
    mutate(value)
    client, _, _ = client_for_response(httpx.Response(200, json=value))
    with pytest.raises(TableError) as error:
        asyncio.run(client.lookup_turn(TURN, 'op', 'user/alice', 'rid'))
    assert error.value.status == 503


def test_cold_session_creation_has_its_own_total_budget_and_metadata_stays_bounded():
    tokens=Tokens()
    async def handle(request):
        await asyncio.sleep(.02)
        return httpx.Response(200,json={'id':TURN})
    client=AgentClient(SimpleNamespace(gm_agents_origin='https://gm.example'),tokens,
        transport=httpx.MockTransport(handle))
    client.metadata_timeout=.005
    client.session_timeout=.2
    async def run():
        assert (await client.request('POST','/sessions','rid',body={'operation_id':TURN}))['id']==TURN
        with pytest.raises(TableError) as error:
            await client.request('GET','/sessions/'+TURN,'rid',subject='gm')
        assert error.value.status==503
        with pytest.raises(TableError):
            await client.request('POST','/sessions','rid',body={},timeout=.005)
    asyncio.run(run())


@pytest.mark.parametrize('remaining,expected,refreshes', [(100,'fresh-token',1),(200,'cached-token',0)])
def test_stream_token_covers_the_whole_turn_before_post(tmp_path,remaining,expected,refreshes):
    from time import monotonic
    from rpg_table.config import Settings
    from rpg_table.sources import Sources
    secret = tmp_path/'hub.secret'
    secret.write_text('machine-secret');secret.chmod(0o600)
    settings = Settings(hub_secret_file=secret)
    minted, posted = [], []
    def hub(request):
        minted.append(request)
        return httpx.Response(200,json={'access_token':'fresh-token','expires_in':300})
    def gm(request):
        posted.append(request.headers['authorization'])
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
            content=b'event: turn.completed\ndata: '+json.dumps(frame()).encode()+b'\n\n')
    sources = Sources(settings,transports={'hub':httpx.MockTransport(hub)})
    sources.tokens[('gm-agents',('gm-agents:run',))] = ('cached-token',monotonic()+remaining)
    client = AgentClient(settings,sources,transport=httpx.MockTransport(gm))
    async def exercise():
        for _ in range(2):
            assert len([f async for f in client.stream(TURN,{},'rid')]) == 1
    asyncio.run(exercise())
    assert posted == ['Bearer '+expected]*2 and len(minted) == refreshes


def test_short_machine_token_refuses_stream_before_post_but_can_serve_metadata(tmp_path):
    from rpg_table.config import Settings
    from rpg_table.sources import Sources
    secret = tmp_path/'hub.secret';secret.write_text('machine-secret');secret.chmod(0o600)
    settings = Settings(hub_secret_file=secret)
    def hub(request):
        return httpx.Response(200,json={'access_token':'short-token','expires_in':120})
    def gm(request):
        pytest.fail('No turn POST may use a token shorter than the turn deadline')
    sources = Sources(settings,transports={'hub':httpx.MockTransport(hub)})
    client = AgentClient(settings,sources,transport=httpx.MockTransport(gm))
    async def exercise():
        with pytest.raises(TableError) as error:
            [f async for f in client.stream(TURN,{},'rid')]
        assert error.value.status == 503
        assert (await client.headers('metadata-rid'))['Authorization'] == 'Bearer short-token'
    asyncio.run(exercise())


@pytest.mark.parametrize('timeout',[29,241,True,120.0,'120',None])
def test_turn_timeout_rejects_unsafe_direct_settings(timeout):
    from rpg_table.config import Settings
    with pytest.raises(ValueError):
        Settings(agent_turn_timeout_s=timeout)


def test_long_turn_profile_reserves_its_actual_token_lifetime(tmp_path,monkeypatch):
    from time import monotonic
    from rpg_table.config import Settings
    from rpg_table.sources import Sources
    from rpg_table.agents import Agents
    secret=tmp_path/'hub.secret';secret.write_text('machine-secret');secret.chmod(0o600)
    monkeypatch.setenv('TABLE_AGENT_TURN_TIMEOUT_S','240')
    settings=Settings.from_env();assert settings.agent_turn_timeout_s==240
    from dataclasses import replace
    settings=replace(settings,hub_secret_file=secret)
    minted,posted=[],[]
    def hub(request):
        minted.append(True)
        return httpx.Response(200,json={'access_token':'fresh-token','expires_in':300})
    def gm(request):
        posted.append(request.headers['authorization'])
        return httpx.Response(200,headers={'content-type':'text/event-stream'},
            content=b'event: turn.completed\ndata: '+json.dumps(frame()).encode()+b'\n\n')
    sources=Sources(settings,transports={'hub':httpx.MockTransport(hub)})
    # This cache entry covers the old 120s profile but not the 240s profile.
    sources.tokens[('gm-agents',('gm-agents:run',))]=('old-token',monotonic()+200)
    client=AgentClient(settings,sources,transport=httpx.MockTransport(gm))
    rooms=SimpleNamespace(hub=None,store=None,sources=sources)
    assert Agents(rooms,client).turn_timeout==client.turn_timeout==240
    async def exercise():
        assert len([f async for f in client.stream(TURN,{},'rid')])==1
    asyncio.run(exercise())
    assert minted==[True] and posted==['Bearer fresh-token']


async def silent_turn(keepalive):
    """Un vrai socket : en-têtes, 0,6 s sans événement (signe de vie toutes les 0,1 s ou rien), puis la narration."""
    async def serve(reader, writer):
        await reader.readuntil(b'\r\n\r\n')
        writer.write(b'HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\n')
        for _ in range(6):
            await writer.drain()
            await asyncio.sleep(0.1)
            if keepalive:
                writer.write(b': keepalive\n\n')
        writer.write(b'id: 1\nevent: narration\ndata: ' + json.dumps(frame()).encode() + b'\n\n')
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(serve, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    client = AgentClient(SimpleNamespace(gm_agents_origin=f'http://127.0.0.1:{port}'), Tokens())
    client.stream_read_timeout = 0.3  # 15 s en vrai : le tour se tait deux fois plus longtemps
    try:
        return [event async for event in client.stream(TURN, {}, 'rid')]
    finally:
        server.close()


def test_a_turn_silent_longer_than_the_read_timeout_survives_thanks_to_keepalive():
    # YVE-198 : un appel au vrai modèle dépasse le délai de lecture ; sans signe de vie, la table coupait le flux.
    with pytest.raises(TableError) as error:
        asyncio.run(silent_turn(keepalive=False))
    assert error.value.status == 503
    events = asyncio.run(silent_turn(keepalive=True))
    assert [event['data']['text'] for event in events] == ['Narration sûre']


@pytest.mark.parametrize('status,code', [(409, 'conflict'), (429, 'rate_limited')])
def test_a_turn_refused_before_it_starts_is_a_refusal_with_the_upstream_reason(monkeypatch, status, code):
    # YVE-198 : gm-agents refuse le tour avant de le créer (tour en cours, MJ IA suspendu…) ; la table le sait sans relecture.
    logged = []
    monkeypatch.setattr('rpg_table.agent_client.log_event', lambda *args, **fields: logged.append((args, fields)))
    body = {'error': {'code': code, 'message': 'Refused', 'details': [{'code': 'turn_in_progress'}]}, 'request_id': 'r'}
    client, _, _ = client_for_response(httpx.Response(status, json=body))

    async def run():
        return [event async for event in client.stream(TURN, {}, 'rid')]
    with pytest.raises(TurnRefused) as error:
        asyncio.run(run())
    assert (error.value.status, error.value.code) == (status, code)
    assert logged[0][1] == {'upstream': 'rpg-gm-agents', 'status': status, 'reason': 'turn_in_progress'}


def test_an_unreadable_refusal_keeps_its_status_without_reason(monkeypatch):
    logged = []
    monkeypatch.setattr('rpg_table.agent_client.log_event', lambda *args, **fields: logged.append((args, fields)))
    client, _, _ = client_for_response(httpx.Response(409, content=b'<html>' + b'x' * 10000))

    async def run():
        return [event async for event in client.stream(TURN, {}, 'rid')]
    with pytest.raises(TurnRefused) as error:
        asyncio.run(run())
    assert error.value.status == 409 and logged[0][1]['reason'] is None


class Broken(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b'{"error": '
        raise httpx.ReadTimeout('coupé')


@pytest.mark.parametrize('stream', [Broken(), Chunks([b'[' * 4000 + b']' * 4000])])
def test_a_refusal_whose_body_cannot_be_read_is_still_a_refusal(monkeypatch, stream):
    # Revue YVE-198 : un corps coupé ou piégé ne doit pas ramener l'action à « incertaine » (503 puis relecture 404).
    monkeypatch.setattr('rpg_table.agent_client.log_event', lambda *args, **fields: None)
    client, _, _ = client_for_response(httpx.Response(409, stream=stream))

    async def run():
        return [event async for event in client.stream(TURN, {}, 'rid')]
    with pytest.raises(TurnRefused) as error:
        asyncio.run(run())
    assert error.value.status == 409


def test_gm_only_events_of_a_player_turn_are_kept_for_the_gm_only():
    """gm-agents envoie à la table tout le tour d'un joueur (garde-fous GF-24, YVE-188) : ses événements MJ connus sont
    rangés pour le MJ seul, jamais publics, et ne font jamais échouer le tour."""
    for kind in ('resolution.warning', 'narration.corrected', 'hidden_roll.narrated'):
        assert AgentClient.frame(kind, frame(event_visibility='gm'))['visibility'] == 'gm'
        assert AgentClient.frame(kind, frame())['visibility'] == 'gm'
