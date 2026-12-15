"""Page santé, lot 1: enriched /healthz, private metrics and readable journal (SA-5, SA-8 to SA-11, SA-16)."""
import json
import re
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.real_hub import world
from tests.test_rooms import auth, path, resume, until

TOKEN = 'sante-token-for-tests'
SENTINEL = 'SENTINEL-SANTE-0123456789'
FORBIDDEN = re.compile(r'cost|eur|price|key|name|text', re.I)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv('RPG_SANTE_TOKEN', TOKEN)
    monkeypatch.setenv('RPG_VERSION', '3f2c9ab')
    application = create_app(Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite')))
    with TestClient(application) as client:
        application.client = client
        yield application


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setenv('RPG_SANTE_TOKEN', TOKEN)
    value = world(tmp_path)
    with TestClient(value.app) as client:
        value.client = client
        assert client.post(path(value, 'table'), headers=auth(value)).status_code == 201
        yield value
    value.accounts.close()


def sante(token=TOKEN):
    return {'X-Sante-Token': token}


def test_healthz_body_matches_the_contract(app):
    body = app.client.get('/healthz').json()
    assert body.keys() == {'status', 'service', 'version', 'started_at', 'dependencies'}
    assert body['status'] == 'ok' and body['service'] == 'rpg-table' and body['version'] == '3f2c9ab'
    assert re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z', body['started_at'])
    database = body['dependencies']['database']
    assert database['status'] == 'ok' and type(database['latency_ms']) is int
    assert body['dependencies'].keys() == {'database'}


@pytest.mark.parametrize('value', [None, ''])
def test_version_is_null_without_the_build_argument(tmp_path, monkeypatch, value):
    if value is None:
        monkeypatch.delenv('RPG_VERSION', raising=False)
    else:
        monkeypatch.setenv('RPG_VERSION', value)
    with TestClient(create_app(Settings(database_url='sqlite:///' + str(tmp_path / 't.sqlite')))) as client:
        assert client.get('/healthz').json()['version'] is None


def test_database_down_degrades_without_error_text_and_is_cached(app, monkeypatch):
    import rpg_table.api.app as module
    # Horloge figée : sur un hôte chargé, deux appels peuvent être séparés de plus de 10 s.
    monkeypatch.setattr(module, 'monotonic', lambda: 1000.0)
    engine, calls = app.state.store.engine, []

    def broken():
        calls.append(1)
        raise RuntimeError('database password=SENTINEL unreachable')
    monkeypatch.setattr(engine, 'connect', broken)
    app.state.health.clear()
    response = app.client.get('/healthz')
    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'degraded'
    assert body['dependencies']['database']['status'] == 'down'
    assert type(body['dependencies']['database']['latency_ms']) is int
    assert 'SENTINEL' not in response.text and 'unreachable' not in response.text
    # Kept 10 s: a second call does not touch the database.
    count = len(calls)
    assert app.client.get('/healthz').json()['status'] == 'degraded'
    assert len(calls) == count == 1


def test_database_check_is_cached_for_ten_seconds(app, monkeypatch):
    import rpg_table.api.app as module
    now = [1000.0]
    monkeypatch.setattr(module, 'monotonic', lambda: now[0])
    app.state.health.clear()
    engine, calls = app.state.store.engine, []
    connect = engine.connect
    monkeypatch.setattr(engine, 'connect', lambda: calls.append(1) or connect())
    app.client.get('/healthz'); app.client.get('/healthz')
    assert len(calls) == 1
    now[0] += 9.9
    app.client.get('/healthz')
    assert len(calls) == 1
    now[0] += 0.2
    app.client.get('/healthz')
    assert len(calls) == 2


@pytest.mark.parametrize('headers', [{}, sante('wrong-token'), sante('')])
def test_no_metrics_without_the_right_token(app, headers):
    assert 'metrics' not in app.client.get('/healthz', headers=headers).json()


def test_no_metrics_when_the_server_token_is_empty(tmp_path, monkeypatch):
    monkeypatch.setenv('RPG_SANTE_TOKEN', '')
    with TestClient(create_app(Settings(database_url='sqlite:///' + str(tmp_path / 't.sqlite')))) as client:
        assert 'metrics' not in client.get('/healthz', headers=sante('')).json()
        assert client.get('/healthz/journaux', headers=sante('')).status_code == 404


def test_metrics_with_the_right_token(app):
    metrics = app.client.get('/healthz', headers=sante()).json()['metrics']
    empty = {'count': 0, 'p50_ms': None, 'max_ms': None, 'over_target': 0}
    assert metrics == {'connections': {'active_sessions': 0, 'connections': 0, 'latency_ms_p50': None,
                                       'latency_ms_max': None, 'sessions': []},
                       'timings': {'window_s': 3600, 'table_open': {'target_ms': 3000, **empty},
                                   'view_switch': {'target_ms': 1000, **empty}}}


def test_journal_is_hidden_without_the_token(app):
    unknown = app.client.get('/nowhere')
    for headers in ({}, sante('wrong-token')):
        response = app.client.get('/healthz/journaux?limit=0', headers=headers)
        assert response.status_code == 404
        assert response.json()['error'] == unknown.json()['error']
    assert '/healthz/journaux' not in app.client.get('/api/openapi.json').text


def test_journal_returns_the_request_line_after_a_cursor_without_healthz_or_secrets(app):
    first = app.client.get('/healthz/journaux', headers=sante()).json()
    assert first['instance'] and first['lost'] == 0
    cursor = first['next']
    rid = str(uuid4())
    response = app.client.get('/api/v1/sessions/' + str(uuid4()) + '/state?lang=xx',
                              headers={'X-Request-ID': rid, 'Authorization': 'Bearer ' + SENTINEL})
    assert response.status_code == 422
    app.client.get('/healthz')
    response = app.client.get(f'/healthz/journaux?after={cursor}', headers=sante())
    assert response.headers['content-type'] == 'application/json'
    page = json.loads(response.text)
    assert page['lines'] and all(type(line['seq']) is int for line in page['lines'])
    assert page['instance'] == first['instance']
    row = next(line for line in page['lines'] if line['event'] == 'http.completed' and line['request_id'] == rid)
    assert row['route'] == '/api/v1/sessions/{ident}/state' and row['status'] == 422
    assert all(line['seq'] > cursor for line in page['lines'])
    assert [line['seq'] for line in page['lines']] == sorted(line['seq'] for line in page['lines'])
    assert page['next'] == page['lines'][-1]['seq']
    assert not any(str(line.get('route', '')).startswith('/healthz') for line in page['lines'])
    assert SENTINEL not in str(page)
    # Nothing new: `next` stays on the cursor.
    again = app.client.get(f'/healthz/journaux?after={page["next"]}', headers=sante()).json()
    assert again['lines'] == [] and again['next'] == page['next'] and again['lost'] == 0


def test_journal_limit_and_lost_lines(app):
    from rpg_table.logging_utils import JOURNAL, log_event
    start = app.client.get('/healthz/journaux', headers=sante()).json()['next']
    for _ in range(3):
        log_event('test.line', 'Test line')
    page = app.client.get(f'/healthz/journaux?after={start}&limit=2', headers=sante()).json()
    assert [line['event'] for line in page['lines']] == ['test.line', 'test.line'] and page['next'] == start + 2
    for _ in range(JOURNAL.lines.maxlen + 5):
        log_event('test.line', 'Test line')
    page = app.client.get(f'/healthz/journaux?after={start}&limit=1', headers=sante()).json()
    assert page['lost'] == 3 + 5 and page['lines'][0]['seq'] == start + 9
    for query in ('limit=0', 'limit=5001', 'limit=abc', 'after=-1', 'after=x', 'other=1'):
        response = app.client.get('/healthz/journaux?' + query, headers=sante())
        assert response.status_code == 422 and response.json()['error']['code'] == 'validation_error'


def test_player_latency_feeds_connection_metrics_without_names(live):
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice, \
            live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(alice); resume(bob)
        metrics = live.client.get('/healthz', headers=sante()).json()['metrics']['connections']
        assert metrics['active_sessions'] == 1 and metrics['connections'] == 2 and metrics['latency_ms_p50'] is None
        # Old clients (empty payload) and invalid values keep working and are ignored.
        for payload in ({}, {'latency_ms': -1}, {'latency_ms': 60001}, {'latency_ms': 12.5}, {'latency_ms': True},
                        {'latency_ms': '40'}):
            alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': payload})
            assert until(alice, 'pong')['payload'] == {}
        assert live.client.get('/healthz', headers=sante()).json()['metrics']['connections']['latency_ms_max'] is None
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {'latency_ms': 40}})
        until(alice, 'pong')
        bob.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {'latency_ms': 120}})
        until(bob, 'pong')
        bob.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {'latency_ms': 'x'}})
        until(bob, 'pong')
        bob.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {'other': 1}})
        assert until(bob, 'error')['payload']['error']['code'] == 'bad_request'
        body = live.client.get('/healthz', headers=sante())
        metrics = body.json()['metrics']['connections']
        assert metrics['latency_ms_max'] == 120 and metrics['latency_ms_p50'] == 80
        assert metrics['sessions'] == [{'session_id': str(live.session_id), 'connections': 2, 'latency_ms_p50': 80}]
        keys = set()

        def walk(value):
            if isinstance(value, dict):
                keys.update(value); [walk(v) for v in value.values()]
            elif isinstance(value, list):
                [walk(v) for v in value]
        walk(body.json()['metrics'])
        assert not any(FORBIDDEN.search(key) for key in keys)
        text = body.text
        assert 'alice' not in text and 'bob' not in text and live.alice.id not in text and live.tokens['alice'] not in text
    # Rooms are kept after the last peer leaves; they are no longer an active session.
    for _ in range(50):
        metrics = live.client.get('/healthz', headers=sante()).json()['metrics']['connections']
        if not metrics['connections']:
            break
        time.sleep(0.05)
    assert metrics == {'active_sessions': 0, 'connections': 0, 'latency_ms_p50': None, 'latency_ms_max': None, 'sessions': []}


def test_client_timings_feed_open_and_view_switch_metrics_without_identity(live):
    """Accès rapide lot 1 (ART-6, SA-10b) : temps d'ouverture et de changement de vue mesurés par le navigateur."""
    def timing(socket, kind, duration):
        socket.send_json({'v': 1, 'type': 'timing', 'request_id': str(uuid4()),
                          'payload': {'kind': kind, 'duration_ms': duration}})

    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        for duration in (1200, 2500, 4100):
            timing(alice, 'table_open', duration)
        for duration in (300, 1500):
            timing(alice, 'view_switch', duration)
        # Invalid frames are refused one by one; the socket stays open and nothing is recorded.
        for payload in ({}, {'kind': 'other', 'duration_ms': 10}, {'kind': 'table_open', 'duration_ms': -1},
                        {'kind': 'table_open', 'duration_ms': 120001}, {'kind': 'table_open', 'duration_ms': 1.5},
                        {'kind': 'table_open', 'duration_ms': True}, {'kind': 'table_open', 'duration_ms': '10'},
                        {'kind': 'table_open', 'duration_ms': 10, 'user': 'alice'}):
            alice.send_json({'v': 1, 'type': 'timing', 'request_id': str(uuid4()), 'payload': payload})
            assert until(alice, 'error')['payload']['error']['code'] in ('bad_request', 'validation_error')
        # The ping/pong round trip orders the frames: every timing above has been handled.
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        until(alice, 'pong')
        body = live.client.get('/healthz', headers=sante())
        timings = body.json()['metrics']['timings']
        assert timings['table_open'] == {'target_ms': 3000, 'count': 3, 'p50_ms': 2500, 'max_ms': 4100, 'over_target': 1}
        assert timings['view_switch'] == {'target_ms': 1000, 'count': 2, 'p50_ms': 900, 'max_ms': 1500, 'over_target': 1}
        assert 'alice' not in body.text and live.alice.id not in body.text and str(live.session_id) not in str(timings)


def test_timings_keep_only_the_last_hour():
    from rpg_table.timings import Timings
    clock = [1000.0]
    timings = Timings(clock=lambda: clock[0])
    timings.add('table_open', 5000)
    clock[0] += 3599
    timings.add('table_open', 1000)
    assert timings.summary()['table_open']['count'] == 2
    clock[0] += 2
    assert timings.summary()['table_open'] == {'target_ms': 3000, 'count': 1, 'p50_ms': 1000, 'max_ms': 1000,
                                               'over_target': 0}
