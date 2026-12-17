"""Mesure des distances, lot 1 : outil « Mesurer », règle multi-segments, mesure privée ou partagée sur la télé.

Vrai hub, double HTTP de rpg-rules qui répond comme le contrat `measure_path` (paquet 1.8.0). Le parcours avec le vrai
rpg-rules (« 9 m (6 cases) », règle maison des diagonales) est dans test_measures_real.py.
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_zones import Sources, socket


class Rules:
    """rpg-rules double: `measure_path` counts one cell per step (diagonals included), or alternates 1-2 by house rule."""

    def __init__(self):
        self.requests, self.down = [], False

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        payload = json.loads(request.content)
        self.requests.append(payload)
        action, context = payload['action'], payload['context']
        if action['kind'] != 'measure_path':
            return httpx.Response(200, json={'data': {'outcome': 'gm_referral', 'referral': {'reason': 'unknown'}}})
        method = next((r['recipe']['value'] for r in context['house_rules']
                       if r['target'] == 'parameter/distances-diagonal-method'), 'equal')
        cells, diagonals = 0, 0
        for a, b in zip(action['path'], action['path'][1:]):
            # Height is one more direction of the grid (paquet 1.9.0): 1.5 m = 1 cell, a step up counts like a diagonal.
            dx, dy = abs(b['x'] - a['x']), abs(b['y'] - a['y'])
            dz = round(abs(b.get('altitude_m', 0) - a.get('altitude_m', 0)) / 1.5)
            cells += max(dx, dy, dz)
            diagonals += min(dx, dy)
        if method == 'alternate':
            cells += diagonals // 2
        effect = {'brick': 'outcome.distance', 'cells': cells, 'feet': cells * 5, 'meters': cells * 1.5,
                  'movement_cells': cells, 'movement_feet': cells * 5, 'movement_meters': cells * 1.5, 'difficult_cells': [],
                  'segments': [], 'diagonal_method': method, 'rules': ['rule:grid_movement']}
        envelope = {'contract_version': '1', 'catalog': {'version': '1.8.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': 'measure_path'}, 'outcome': 'effects', 'effects': [effect]}
        return httpx.Response(200, json={'data': envelope, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


@pytest.fixture
def table(live):
    rules = Rules()
    sources = Sources(rules)
    live.app.state.rooms.sources = sources
    command = body()
    command['state']['map'].update(distance_per_cell=1.5, unit='m')
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, sources


def points(*xy):
    return [{'x': x, 'y': y} for x, y in xy]


def measure(live, who, measure_id, *xy, shared=False, status=200):
    response = live.client.post(path(live, 'measures'), headers=auth(live, who),
                                json={'measure_id': measure_id, 'points': points(*xy), 'shared': shared, 'lang': 'fr'})
    assert response.status_code == status, response.text
    return response.json()


def drain(ws):
    """Every event up to the pong of a ping: what this screen received meanwhile."""
    ws.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
    seen = []
    while (event := ws.receive_json())['type'] != 'pong':
        seen.append(event)
    return [e for e in seen if e['type'].startswith('measure.')]


def test_ruler_in_metres_and_cells_with_several_segments(table):
    """MD-1, MD-2 : la règle donne mètres et cases ; un point de passage par appui ; un seul appel au moteur."""
    live, rules, _ = table
    first = measure(live, 'alice', str(uuid4()), (2, 3), (8, 3))
    assert first['distance'] == {'cells': 6, 'feet': 30, 'meters': 9.0} and first['approximate'] is False
    assert first['shared'] is False and first['diagonal_method'] == 'equal' and first['actor_sub'] == live.alice.id
    turning = measure(live, 'alice', str(uuid4()), (2, 3), (5, 6), (5, 9))
    assert turning['distance']['cells'] == 6 and turning['points'] == points((2, 3), (5, 6), (5, 9))
    sent = rules.requests[-1]
    assert sent['action'] == {'kind': 'measure_path', 'path': points((2, 3), (5, 6), (5, 9))}
    # Nothing of the map reaches the engine: no creature, so no hidden token, can change or leak through a measure.
    assert sent['context']['creatures'] == [{'id': 'measure'}]
    assert sent['context']['grid'] == {'distance_per_cell': 1.5, 'unit': 'm'}
    # A point off the map, a single point or too many points: refused before any call.
    calls = len(rules.requests)
    measure(live, 'alice', str(uuid4()), (2, 3), (20, 3), status=422)
    measure(live, 'alice', str(uuid4()), (2, 3), status=422)
    measure(live, 'alice', str(uuid4()), *[(i % 20, 0) for i in range(51)], status=422)
    assert len(rules.requests) == calls


def test_private_measure_only_reaches_its_author_and_a_shared_one_every_screen(table):
    """MD-8, MD-9 (test par rôle) : privée, rien ne part vers les autres écrans ; partagée, la télé, les joueurs et le MJ
    la reçoivent ; ne plus la partager l'efface chez eux."""
    live, rules, _ = table
    ident = str(uuid4())
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'bob') as bob, socket(live, 'alice') as alice:
        measure(live, 'alice', ident, (2, 3), (8, 3))
        assert drain(gm) == drain(tv) == drain(bob) == drain(alice) == []
        listed = {who: live.client.get(path(live, 'measures'), headers=auth(live, who)).json()['items'] for who in ('alice', 'bob', 'gm')}
        assert [m['measure_id'] for m in listed['alice']] == [ident] and listed['bob'] == listed['gm'] == []
        calls = len(rules.requests)
        shared = measure(live, 'alice', ident, (2, 3), (8, 3), shared=True)
        assert len(rules.requests) == calls  # same points: sharing reuses the engine's answer
        for screen in (tv, bob, gm, alice):
            [event] = drain(screen)
            assert event['type'] == 'measure.shared' and 'seq' not in event and 'transient' not in event
            assert event['payload'] == shared and event['payload']['distance']['meters'] == 9.0
        tv_list = live.client.get(path(live, 'measures') + '?view=tv', headers=auth(live)).json()['items']
        assert [m['measure_id'] for m in tv_list] == [ident]
        measure(live, 'alice', ident, (2, 3), (8, 3), shared=False)
        for screen in (tv, bob, gm):
            assert [e['type'] for e in drain(screen)] == ['measure.cleared']
        assert live.client.get(path(live, 'measures') + '?view=tv', headers=auth(live)).json()['items'] == []
    # Never in the journal: a measure is not kept after the game.
    events = live.client.get(path(live, 'events'), headers=auth(live)).json()
    assert 'measure' not in json.dumps(events)


def test_gm_shows_a_measure_and_nobody_else_touches_it(table):
    """MD-11 : le MJ mesure tout et montre sa mesure ; un joueur ne déplace ni n'efface la mesure d'un autre."""
    live, _, _ = table
    ident = str(uuid4())
    with socket(live, 'gm', view='tv') as tv:
        measure(live, 'gm', ident, (4, 5), (4, 9), shared=True)
        assert [e['type'] for e in drain(tv)] == ['measure.shared']
        measure(live, 'alice', ident, (0, 0), (1, 1), status=403)
        assert live.client.delete(path(live, f'measures/{ident}'), headers=auth(live, 'alice')).status_code == 403
        assert live.client.delete(path(live, f'measures/{ident}'), headers=auth(live)).status_code == 204
        assert [e['type'] for e in drain(tv)] == ['measure.cleared']
    # The GM clears a measure shared by a player from the TV; a private one is not theirs to see or remove.
    private, public = str(uuid4()), str(uuid4())
    measure(live, 'alice', private, (0, 0), (1, 1))
    measure(live, 'alice', public, (0, 0), (2, 2), shared=True)
    assert live.client.delete(path(live, f'measures/{private}'), headers=auth(live)).status_code == 404
    assert live.client.delete(path(live, f'measures/{public}'), headers=auth(live)).status_code == 204


def test_engine_down_gives_an_approximate_flat_distance(table):
    """Robustesse : moteur indisponible → distance à plat calculée par la table, signalée approximative, jamais bloquée."""
    live, rules, _ = table
    rules.down = True
    result = measure(live, 'alice', str(uuid4()), (2, 3), (8, 3), (8, 7))
    assert result['approximate'] is True and result['distance'] == {'cells': 10, 'feet': 50, 'meters': 15.0}
    assert result['notes'] == ['rules_unavailable'] and result['diagonal_method'] is None


def test_house_rule_of_the_universe_sets_the_diagonals(table):
    """MD-1 : méthode des diagonales du système, ou celle d'une règle maison validée de l'univers."""
    live, rules, sources = table
    sources.house_rules = [
        {'id': 'house-rule/diagonals', 'universe': 'universe/aria', 'target': 'parameter/distances-diagonal-method',
         'mode': 'replace', 'recipe': {'value': 'alternate'}, 'status': 'validated', 'validator': 'user/gm',
         'validated_at': '2026-12-15T08:00:00Z', 'revision': 1, 'title': {'en': 'Diagonals', 'fr': 'Diagonales'}},
        {'id': 'house-rule/zones', 'universe': 'universe/aria', 'target': 'parameter/zones-coverage-threshold',
         'mode': 'replace', 'recipe': {'value': 0.25}, 'status': 'validated', 'validator': 'user/gm',
         'validated_at': '2026-12-15T08:00:00Z', 'revision': 1, 'title': {'en': 'Zones'}}]
    result = measure(live, 'alice', str(uuid4()), (0, 0), (4, 4))
    assert result['distance']['cells'] == 6 and result['diagonal_method'] == 'alternate'
    assert [r['target'] for r in rules.requests[-1]['context']['house_rules']] == ['parameter/distances-diagonal-method']


def test_tv_and_strangers_do_not_measure(table):
    live, _, _ = table
    response = live.client.post(path(live, 'measures'), headers=auth(live, 'outsider'),
                                json={'measure_id': str(uuid4()), 'points': points((0, 0), (1, 1))})
    assert response.status_code in (403, 404)
    assert live.client.get(path(live, 'measures'), headers=auth(live, 'outsider')).status_code in (403, 404)


def test_a_paired_tv_shows_shared_measures_and_never_measures(table):
    """MD-9 avec une vraie télé appairée (cookie, `token_use: tv`) : elle reçoit la mesure partagée, ne liste jamais une
    mesure privée et ne mesure pas elle-même."""
    from tests.test_tv_pairing import Tv, attach
    live, _, _ = table
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    tv.open()
    private, public = str(uuid4()), str(uuid4())
    with tv.ws() as screen:
        screen.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        measure(live, 'alice', private, (2, 3), (8, 3))
        assert drain(screen) == []
        shared = measure(live, 'alice', public, (2, 3), (5, 3), shared=True)
        assert [e['payload'] for e in drain(screen)] == [shared]
    assert [m['measure_id'] for m in tv.get('measures').json()['items']] == [public]
    refused = live.client.post(path(live, 'measures'), headers=tv.headers(),
                               json={'measure_id': str(uuid4()), 'points': points((0, 0), (1, 1))})
    assert refused.status_code == 403


def test_measures_leave_with_the_map_and_with_the_game(table):
    """Non conservées : une autre carte efface les règles de l'ancienne ; la fin de la partie les efface toutes, et l'on
    ne mesure plus. Un trajet plus long que le moteur ne l'accepte est refusé avant l'appel."""
    live, rules, _ = table
    measure(live, 'alice', str(uuid4()), *[(0, 0), (19, 0)] * 50, status=422)  # 50 points, plus de 2 000 cases
    first = str(uuid4())
    with socket(live, 'gm', view='tv') as tv:
        measure(live, 'alice', first, (2, 3), (8, 3), shared=True)
        drain(tv)
        state = live.client.get(path(live, 'state'), headers=auth(live)).json()
        moved = live.client.patch(path(live, 'map'), headers=auth(live), json={
            'operation_id': str(uuid4()), 'expected_version': state['version'], 'map': state['map'] | {'width': 30}})
        assert moved.status_code == 200, moved.text
        assert [e['payload'] for e in drain(tv) if e['type'] == 'measure.cleared'] == [{'measure_id': first}]
        second = str(uuid4())
        measure(live, 'alice', second, (2, 3), (8, 3), shared=True)
        private = str(uuid4())
        measure(live, 'alice', private, (2, 3), (4, 3))
        drain(tv)
        version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
        ended = live.client.post(path(live, 'end'), headers=auth(live), json={'operation_id': str(uuid4()), 'expected_version': version})
        assert ended.status_code == 200, ended.text
        assert [e['payload'] for e in drain(tv) if e['type'] == 'measure.cleared'] == [{'measure_id': second}]
    assert live.app.state.measures.sessions.get(live.session_id) is None
    measure(live, 'alice', str(uuid4()), (2, 3), (8, 3), status=409)


def test_height_between_two_tokens_counts_and_a_hidden_token_lends_none(live):
    """MD-3, HA-11 : un point posé sur un jeton prend son altitude ; le moteur compte la hauteur. Test par rôle : un
    jeton que le joueur ne perçoit pas ne prête pas son altitude, la mesure est celle d'une case vide."""
    rules = Rules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    keeper, dragon = command['state']['tokens']
    keeper['altitude_m'] = 9  # 6 cells up
    dragon['altitude_m'] = 12
    command['state']['map'].update(distance_per_cell=1.5, unit='m')
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    up = measure(live, 'alice', str(uuid4()), (2, 3), (4, 3))
    assert up['distance']['cells'] == 6 and up['altitudes_m'] == [9, 0] and up['approximate'] is False
    assert rules.requests[-1]['action']['path'] == [{'x': 2, 'y': 3, 'altitude_m': 9}, {'x': 4, 'y': 3}]
    assert up['points'] == points((2, 3), (4, 3))  # the ruler itself stays the author's cells
    # The dragon only the GM sees: same answer as an empty cell, nothing of its altitude reaches the engine.
    hidden, empty = measure(live, 'alice', str(uuid4()), (4, 5), (8, 5)), measure(live, 'alice', str(uuid4()), (4, 6), (8, 6))
    assert hidden['distance'] == empty['distance'] and 'altitudes_m' not in hidden and 'altitudes_m' not in empty
    assert rules.requests[-2]['action']['path'] == points((4, 5), (8, 5))
    gm = measure(live, 'gm', str(uuid4()), (4, 5), (8, 5))
    assert gm['distance']['cells'] == 8 and gm['altitudes_m'] == [12, 0]
    # Shared, the GM's ruler goes to the TV and every screen: it takes only the heights the party perceives.
    shown = measure(live, 'gm', gm['measure_id'], (4, 5), (8, 5), shared=True)
    assert shown['distance'] == empty['distance'] and 'altitudes_m' not in shown
    # A flat ruler is the 1.8.0 question; the engine down, the table measures flat and says so.
    measure(live, 'alice', str(uuid4()), (5, 1), (8, 1))
    assert rules.requests[-1]['action']['path'] == points((5, 1), (8, 1))
    rules.down = True
    flat = measure(live, 'alice', str(uuid4()), (2, 3), (4, 3))
    assert flat['approximate'] is True and flat['distance']['cells'] == 2 and flat['altitudes_m'] == [9, 0]


def test_same_points_after_an_altitude_change_ask_the_engine_again(table):
    """La même règle, le jeton monté entre-temps : la distance n'est pas celle d'avant."""
    live, rules, _ = table
    ident = str(uuid4())
    assert measure(live, 'alice', ident, (2, 3), (4, 3))['distance']['cells'] == 2
    from tests.test_altitude import patch
    keeper = live.client.get(path(live, 'state'), headers=auth(live)).json()['tokens'][0]['id']
    patch(live, keeper, {'altitude_m': 6})
    again = measure(live, 'alice', ident, (2, 3), (4, 3), shared=True)
    assert again['distance']['cells'] == 4 and again['altitudes_m'] == [6, 0]
