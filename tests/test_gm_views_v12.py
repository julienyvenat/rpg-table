"""Refonte v1.2 (compléments du lot 1) : vues MJ en narration et en exploration, repos et ellipse.

Avec le vrai hub et un double HTTP de rpg-rules (celui du lot 9). Les champs MJ ajoutés — scène en cours,
hors scénario (MJ-6), lieux visités (MJ-7) — et les éléments cachés ne sortent jamais vers les joueurs ni la
TV, en REST, en WebSocket et en MCP. Repos et ellipse avancent l'horloge et listent les états expirés (PI-9).
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Rules, Sources
from tests.test_skeleton import MCP_HEADERS
from tests.test_state import body
from tests.test_table_modes import tv_resume, ws

SCENE, PLACE, TRAP = 'SCENE_SECRET_CRYPT', 'PLACE_SECRET_TOWER', 'TRAP_SECRET_PIT'
UNITS = {'round': 6, 'minute': 60, 'hour': 3600, 'day': 86400, 'short_rest': 3600, 'long_rest': 28800}


class TimedRules(Rules):
    """The lot 9 double with every time unit published by the SRD package (day, long_rest)."""

    def __init__(self):
        super().__init__()
        self.units = dict(UNITS)

    def __call__(self, request):
        if request.method == 'GET':
            return super().__call__(request)
        payload = json.loads(request.content)
        action = payload['action']
        if action['kind'] == 'convert_duration':
            self.requests.append(payload)
            duration = action['duration']
            # A unit the package does not publish has no seconds (special duration, referred to the GM).
            seconds = duration['amount'] * self.units[duration['unit']] if duration['unit'] in self.units else None
            data = {'outcome': 'effects', 'effects': [{'brick': 'time.duration', 'seconds': seconds}]}
            envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                        'action': {'kind': 'convert_duration', 'label': None}}
            return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})
        return super().__call__(request)


@pytest.fixture
def table(live):
    rules = TimedRules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, [t['id'] for t in command['state']['tokens']]


def state(live, who='gm'):
    return live.client.get(path(live, 'state'), headers=auth(live, who)).json()


def clock(live, who='gm', status=200, **extra):
    response = live.client.post(path(live, 'clock'), headers=auth(live, who), json=operation(state(live)['version']) | extra)
    assert response.status_code == status, response.text
    return response.json()


def prone(live, target):
    response = live.client.post(path(live, 'resolve'), headers=auth(live), json=operation(state(live)['version'])
                                | {'action': {'kind': 'apply_condition', 'target': target, 'condition': 'condition/prone'}})
    assert response.status_code == 200, response.text


def test_rest_advances_the_clock_by_its_rules_length_and_lists_expired_states(table):
    live, rules, (hero, dragon) = table
    prone(live, dragon)
    rested = clock(live, rest='long', lang='fr')
    # PI-9: the rest is a GM action; its length comes from rpg-rules (long_rest), never from the table.
    assert rested['clock'] == {'seconds': 28800, 'visible': True}
    assert {'kind': 'convert_duration', 'duration': {'amount': 1, 'unit': 'long_rest'}} in [r['action'] for r in rules.requests]
    assert rested['expired'] == [{'brick': 'effect.remove_condition', 'creature': dragon, 'condition': 'condition/prone'}]
    assert rested['ask_rest'] is False
    assert any(r['action'] == {'kind': 'condition_event', 'event': {'type': 'rest', 'rest': 'long'}} for r in rules.requests)
    # After an ellipse, the rest offered by the clock is taken in the time already passed: no second advance.
    ellipse = clock(live, duration={'amount': 1, 'unit': 'day'})
    assert ellipse['clock']['seconds'] == 28800 + 86400 and ellipse['ask_rest'] is True
    within = clock(live, rest='short', seconds=0)
    assert within['clock']['seconds'] == 28800 + 86400 and within['expired'] == []
    # A retry of the same rest returns the same receipt and never moves the clock twice.
    command = operation(state(live)['version']) | {'rest': 'short'}
    first = live.client.post(path(live, 'clock'), headers=auth(live), json=command).json()
    assert live.client.post(path(live, 'clock'), headers=auth(live), json=command).json() == first
    assert state(live)['clock']['seconds'] == 28800 + 86400 + 3600
    # Players never rest or jump time themselves.
    clock(live, 'alice', status=403, rest='long')
    clock(live, 'alice', status=403, duration={'amount': 1, 'unit': 'day'})


def test_rest_without_a_published_length_is_referred_to_the_gm(table):
    live, rules, _ = table
    del rules.units['short_rest']
    version = state(live)['version']
    referred = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(version) | {'rest': 'short'}).json()
    assert referred['outcome'] == 'gm_referral' and referred['clock']['seconds'] == 0
    assert state(live)['version'] == version


def secrets(live):
    """GM bookkeeping of the v1.2 views: current scene, off-script flag, places, a hidden trap and a hidden zone."""
    notes = live.client.patch(path(live, 'notes'), headers=auth(live), json=operation(state(live)['version']) | {
        'notes': {'scenario': 'S', 'next_step': 'N', 'goal': 'G', 'current_scene': SCENE, 'off_script': True}})
    assert notes.status_code == 200, notes.text
    for kind, name, extra in (('place', PLACE, {}), ('trap', TRAP, {}), ('place', 'Taverne', {'visibility': 'public'})):
        created = live.client.post(path(live, 'elements'), headers=auth(live),
                                   json=operation(state(live)['version']) | {'kind': kind, 'label': {'fr': name}} | extra)
        assert created.status_code == 200, created.text
    tavern = next(e for e in state(live)['elements'] if e['label']['fr'] == 'Taverne')
    visited = live.client.patch(path(live, 'elements/' + tavern['id'][8:]), headers=auth(live),
                                json=operation(state(live)['version']) | {'visited': True})
    assert visited.status_code == 200, visited.text
    zone = live.client.put(path(live, 'fog'), headers=auth(live), json=operation(state(live)['version']) | {'fog': [{'x': 0, 'y': 0, 'w': 2, 'h': 2}]})
    assert zone.status_code == 200, zone.text


def test_gm_view_fields_and_hidden_elements_never_reach_players_or_tv(table):
    live, _, _ = table
    with ws(live, 'alice') as alice, ws(live, 'bob') as tv:
        resume(alice); tv_resume(tv)
        secrets(live)
        for socket in (alice, tv):
            for _ in range(6):  # notes, three elements, visited, hidden zone
                event = until(socket, 'state.updated')
                text = json.dumps(event)
                assert SCENE not in text and PLACE not in text and TRAP not in text and 'off_script' not in text and 'visited' not in text
    gm = state(live)
    assert gm['notes']['current_scene'] == SCENE and gm['notes']['off_script'] is True
    places = {e['label']['fr']: e['visited'] for e in gm['elements'] if e['kind'] == 'place'}
    assert places == {PLACE: False, 'Taverne': True}
    for who in ('alice', 'bob'):
        player = state(live, who)
        assert 'notes' not in player
        # The revealed tavern is shown without the GM's bookkeeping; the hidden place and trap never are.
        assert [e['label']['fr'] for e in player['elements']] == ['Taverne'] and 'visited' not in player['elements'][0]
        for secret in (SCENE, PLACE, TRAP):
            assert secret not in json.dumps(player)
            assert secret not in live.client.get(path(live, 'events'), headers=auth(live, who)).text
    with ws(live, 'alice') as alice:
        snapshot = json.dumps(resume(alice))
        assert SCENE not in snapshot and PLACE not in snapshot and 'visited' not in snapshot
    with ws(live) as tv:  # the GM signed in on the TV still gets the public projection
        snapshot = json.dumps(tv_resume(tv))
        assert SCENE not in snapshot and TRAP not in snapshot and 'off_script' not in snapshot


def tool(live, who, name, arguments):
    response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live, who) | {'Host': '127.0.0.1'},
        json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
    assert response.status_code == 200, response.text
    return response.json()['result']


def test_mcp_gives_the_ai_gm_the_omniscient_view_and_players_the_filtered_one(table):
    live, _, (hero, dragon) = table
    secrets(live)
    gm = tool(live, 'gm', 'get_table_state', {'session_id': live.session_id})['structuredContent']
    assert gm['notes']['current_scene'] == SCENE and gm['notes']['off_script'] is True
    assert {e['label']['fr'] for e in gm['elements']} == {PLACE, TRAP, 'Taverne'}
    player = tool(live, 'alice', 'get_table_state', {'session_id': live.session_id})
    text = json.dumps(player)
    assert not player.get('isError'), player
    assert SCENE not in text and PLACE not in text and TRAP not in text and 'visited' not in text and 'off_script' not in text
    # The AI GM rests the party through MCP: same clock, same expired states.
    prone(live, dragon)
    rested = tool(live, 'gm', 'advance_clock', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                               'expected_version': state(live)['version'], 'rest': 'short'})
    assert not rested.get('isError'), rested
    assert rested['structuredContent']['clock']['seconds'] == 3600
    assert rested['structuredContent']['expired'][0]['condition'] == 'condition/prone'
    refused = tool(live, 'alice', 'advance_clock', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                                                   'expected_version': state(live)['version'], 'rest': 'long'})
    assert refused.get('isError')


def test_partial_notes_keep_the_scene_and_a_hidden_clock_hides_the_rest_length(table):
    live, _, _ = table
    secrets(live)
    legacy = live.client.patch(path(live, 'notes'), headers=auth(live), json=operation(state(live)['version'])
                               | {'notes': {'scenario': 'S2', 'next_step': 'N2', 'goal': 'G2'}})
    assert legacy.status_code == 200, legacy.text
    assert state(live)['notes'] == {'scenario': 'S2', 'next_step': 'N2', 'goal': 'G2', 'current_scene': SCENE, 'off_script': True}
    clock(live, visible=False)
    with ws(live, 'alice') as alice, ws(live) as gm:
        last = state(live)['last_seq']
        resume(alice, last); resume(gm, last)
        clock(live, rest='long')
        change = until(alice, 'state.updated')['payload']['change']
        assert change == {'type': 'clock.advanced', 'visible': False}
        assert until(gm, 'state.updated')['payload']['change']['seconds'] == 28800


def test_rests_are_those_of_the_rules_module(table):
    """SR-3: the table offers and checks the module's rests; their length is the module's time unit."""
    from tests.support.rules_module import other_module
    live, rules, _ = table
    rules.facets = other_module(json.loads(json.dumps(rules_module_economy()['per_turn'])),
                                rests=[{'id': 'long', 'unit': 'day', 'label': 'Repos long'}])
    clock(live, status=422, rest='short')
    assert clock(live, rest='long')['clock']['seconds'] == 86400
    assert {'kind': 'convert_duration', 'duration': {'amount': 1, 'unit': 'day'}} in [r['action'] for r in rules.requests]


def rules_module_economy():
    from tests.support.rules_module import FACETS
    return FACETS['action_economy/en']['data']
