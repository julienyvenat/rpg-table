"""CDC Hauteur et altitude, lot 1 (HA-1 à HA-4, HA-10 côté table) : l'altitude des jetons, montée et descente dans la
limite des règles, correction par le MJ, chute résolue par le moteur.

Le double de rpg-rules suit le contrat du paquet 1.9.0 (`measure_path` avec `movement_mode`, action `fall`,
brique `effect.falls`) sans connaître aucune règle : il compte une case par pas, l'escalade double, et seule la
créature `flyers` sait voler. Le parcours avec le vrai moteur est dans test_altitude_real.py.
"""
import json

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_rules_engine import Rules, Sources, resolve, state
from tests.test_state import body


def level(point):
    return round((point.get('altitude_m') or 0) / 1.5)


class Heights(Rules):
    """Le double du moteur, avec la hauteur : 30 pieds à pied, 60 en vol pour les créatures de `flyers`."""

    def __init__(self):
        super().__init__()
        self.flyers, self.fall_down = set(), False

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        payload = json.loads(request.content)
        action = payload['action']
        envelope = {'contract_version': '1', 'catalog': {'version': '1.9.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        creatures = {c['id']: c for c in payload['context']['creatures']}
        if action['kind'] == 'measure_path':
            self.requests.append(payload)
            mode, points = action.get('movement_mode') or 'walk', action['path']
            cells = climbed = 0
            for a, b in zip(points, points[1:]):
                vertical = abs(level(b) - level(a))
                cells += max(abs(b['x'] - a['x']), abs(b['y'] - a['y']), vertical)
                climbed += vertical if mode == 'walk' else 0
            movement = (cells + climbed) * 5
            effect = {'brick': 'outcome.distance', 'user': action['user'], 'cells': cells, 'feet': cells * 5,
                      'meters': cells * 1.5, 'movement_cells': cells + climbed, 'movement_feet': movement,
                      'movement_meters': movement * 0.3, 'movement_mode': mode, 'climbing': bool(climbed),
                      'diagonal_method': 'equal', 'segments': [], 'difficult_cells': 0, 'rules': []}
            if mode == 'fly' and action['user'] not in self.flyers:
                effect.update(allowed=False, refusal='no_fly_speed')
            left = action.get('movement_left_feet', 60 if mode == 'fly' else 30)
            effect.update(movement_left_feet=left, remaining_feet=max(0, left - movement), within_movement=movement <= left)
            data = {'outcome': 'effects', 'effects': [effect]}
        elif action['kind'] == 'fall':
            self.requests.append(payload)
            if self.fall_down:
                raise httpx.ConnectError('down')
            creature = creatures[action['user']]
            meters = creature['position'].get('altitude_m', 0) - action.get('landing_altitude_m', 0)
            dice = int(meters // 3)
            rolls = {r['id']: r for r in payload.get('rolls', [])}
            if dice and 'damage:fall' not in rolls:
                # As rpg-rules 1.9.0: the damage roll of a fall names no creature.
                data = {'outcome': 'roll_required', 'rolls': [{'id': 'damage:fall', 'creature': None,
                        'dice': {'count': dice, 'faces': 6, 'keep': 'sum'}}]}
            else:
                total = sum(rolls['damage:fall']['dice']) if dice else 0
                fall = {'brick': 'outcome.fall', 'creature': creature['id'], 'fall_meters': meters, 'fall_feet': meters / 0.3,
                        'dice': dice, 'damage_type': 'bludgeoning', 'prone': bool(dice), 'rules': ['rule:falling']}
                hit_points = creature.get('hit_points') or {'current': 30, 'max': 30, 'temp': 0}
                after = dict(hit_points, current=max(0, hit_points['current'] - total))
                prone = {'id': 'condition/prone', 'instance': 'condition/prone', 'applied_at': 0}
                data = {'outcome': 'effects', 'effects': [fall] + ([
                    {'brick': 'outcome.damage', 'creature': creature['id'], 'total': total, 'damage_type': 'bludgeoning',
                     'hit_points': {'before': hit_points, 'after': after}},
                    {'brick': 'effect.apply_condition', 'creature': creature['id'], **prone}] if dice else []),
                    'conditions': {creature['id']: [prone]} if dice else {}}
        elif action['kind'] == 'apply_condition':
            response = super().__call__(request)
            data = response.json()['data']
            target = creatures[action['target']]
            altitude = target['position'].get('altitude_m', 0)
            if target.get('flying') and altitude > 0 and action['condition'] in ('condition/prone', 'condition/incapacitated'):
                data['effects'].append({'brick': 'effect.falls', 'creature': target['id'], 'altitude_m': altitude,
                                        'reason': action['condition'], 'rules': ['rule:flying']})
            return httpx.Response(200, json={'data': data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})
        else:
            return super().__call__(request)
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


@pytest.fixture
def table(live):
    rules = Heights()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    tokens = [t['id'] for t in command['state']['tokens']]
    return live, rules, tokens


def token_of(live, ident, who='gm'):
    return next((t for t in state(live, who)['tokens'] if t['id'] == ident), None)


def move(live, ident, x, y, who='alice', status=200, **extra):
    response = live.client.post(path(live, f'tokens/{ident[6:]}/move'), headers=auth(live, who),
                                json=operation(state(live)['version']) | {'x': x, 'y': y} | extra)
    assert response.status_code == status, response.text
    return response.json()


def patch(live, ident, change, who='gm', status=200):
    response = live.client.patch(path(live, f'tokens/{ident[6:]}'), headers=auth(live, who),
                                 json=operation(state(live)['version']) | change)
    assert response.status_code == status, response.text
    return response.json()


def test_gm_sets_any_altitude_players_see_it_only_on_tokens_they_see(table):
    live, rules, (hero, dragon) = table
    # HA-1: 0 by default, and a token without altitude keeps its exact shape.
    assert 'altitude_m' not in token_of(live, dragon)
    # HA-4: the GM corrects any token, without the rules (no request to rpg-rules).
    patch(live, dragon, {'altitude_m': 9})
    assert token_of(live, dragon)['altitude_m'] == 9 and rules.requests == []
    # Undiscovered enemy: its altitude never leaves the server (players and TV).
    for who in ('alice', 'bob'):
        assert token_of(live, dragon, who) is None and 'altitude' not in json.dumps(state(live, who))
    patch(live, dragon, {'visibility': 'public'})
    assert token_of(live, dragon, 'alice')['altitude_m'] == 9
    patch(live, dragon, {'altitude_m': 0})
    assert 'altitude_m' not in token_of(live, dragon)
    patch(live, hero, {'altitude_m': 3}, who='alice', status=403)
    patch(live, dragon, {'altitude_m': 10001}, status=422)
    patch(live, dragon, {'altitude_m': None}, status=422)


def test_player_climbs_within_the_rules_without_flying(table):
    live, rules, (hero, _) = table
    # HA-3: going up 3 m (2 cells) on foot is climbing: the engine is asked to fly first, then to climb.
    move(live, hero, 2, 3, altitude_m=3)
    assert token_of(live, hero, 'alice')['altitude_m'] == 3
    sent = [r['action'] for r in rules.requests]
    assert [a['movement_mode'] for a in sent] == ['fly', 'walk'] and all(a['user'] == hero for a in sent)
    assert sent[-1]['path'] == [{'x': 2, 'y': 3, 'altitude_m': 0}, {'x': 2, 'y': 3, 'altitude_m': 3}]
    assert sent[-1]['movement_left_feet'] == 30  # out of combat too: the walking speed of the sheet, read by the table
    # 9 m more on foot costs more than its speed: refused, nothing changes.
    version = state(live)['version']
    refused = move(live, hero, 3, 3, altitude_m=12, status=409)
    assert refused['error']['code'] == 'altitude_out_of_reach'
    assert state(live)['version'] == version and token_of(live, hero)['altitude_m'] == 3
    # A move that keeps its altitude in the air is checked too; one on the ground never asks the engine.
    count = len(rules.requests)
    move(live, hero, 3, 3)
    assert len(rules.requests) == count + 2 and token_of(live, hero)['altitude_m'] == 3
    move(live, hero, 3, 3, altitude_m=0)
    count = len(rules.requests)
    move(live, hero, 4, 3)
    assert len(rules.requests) == count and 'altitude_m' not in token_of(live, hero)


def test_flyer_flies_and_the_gm_places_freely(table):
    live, rules, (_, dragon) = table
    rules.flyers.add(dragon)
    move(live, dragon, 4, 5, who='gm', altitude_m=9)
    assert token_of(live, dragon)['altitude_m'] == 9
    assert [r['action']['movement_mode'] for r in rules.requests] == ['fly']
    assert move(live, dragon, 4, 5, who='gm', altitude_m=99, status=409)['error']['code'] == 'altitude_out_of_reach'
    count = len(rules.requests)
    move(live, dragon, 4, 5, who='gm', altitude_m=99, override_speed=True)
    assert token_of(live, dragon)['altitude_m'] == 99 and len(rules.requests) == count


def test_climbing_in_combat_spends_the_engine_cost(table):
    live, rules, (hero, dragon) = table
    started = live.client.post(path(live, 'combat/start'), headers=auth(live),
                               json=operation(state(live)['version']) | {'token_ids': [hero]})
    assert started.status_code == 200, started.text
    move(live, hero, 3, 3, altitude_m=3)  # 1 across and 2 up on foot: 2 cells, plus 2 climbed: 20 ft
    combat = state(live)['combat']
    assert combat['moved_ft'] == 20
    assert rules.requests[-1]['action']['movement_left_feet'] == 30
    refused = move(live, hero, 3, 3, altitude_m=6, status=409)
    assert refused['error']['code'] == 'movement_exceeded' and state(live)['combat']['moved_ft'] == 20


def test_rules_unreachable_refuse_a_player_climb_but_not_a_flat_move(table):
    live, rules, (hero, _) = table
    rules.down = True
    assert move(live, hero, 2, 3, altitude_m=3, status=503)['error']['code'] == 'service_unavailable'
    move(live, hero, 3, 3)


def test_a_flyer_knocked_prone_falls_and_takes_the_engine_damage(table):
    live, rules, (hero, dragon) = table
    patch(live, dragon, {'altitude_m': 9, 'visibility': 'public'})
    rolls = live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total']
    result = resolve(live, {'kind': 'apply_condition', 'condition': 'condition/prone', 'target': dragon})
    falls = [r for r in rules.requests if r['action']['kind'] == 'fall']
    assert [r['action'] for r in falls][-1] == {'kind': 'fall', 'user': dragon, 'landing_altitude_m': 0}
    creature = next(c for c in falls[0]['context']['creatures'] if c['id'] == dragon)
    assert creature['position'] == {'x': 4, 'y': 5, 'altitude_m': 9} and creature['flying'] is True
    after = token_of(live, dragon)
    assert 'altitude_m' not in after and after['rules']['hit_points']['current'] < 30
    assert [c['id'] for c in after['rules']['conditions']] == ['condition/prone']
    # The fall dice are table rolls, in the journal.
    assert live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total'] == rolls + 1
    assert result['outcome'] == 'effects' and result['falls'][0]['creature'] == dragon


def test_a_hidden_flyer_knocked_down_in_public_falls_for_the_gm_only(table):
    live, rules, (hero, dragon) = table
    patch(live, dragon, {'altitude_m': 9})
    result = resolve(live, {'kind': 'apply_condition', 'condition': 'condition/prone', 'target': dragon})
    assert 'altitude_m' not in token_of(live, dragon) and 'falls' not in result  # its fall is not in a public receipt
    # Its dice would give its altitude away (1d6 per 3 m): GM rolls only, nothing public about it.
    assert live.client.get(path(live, 'rolls'), headers=auth(live, 'alice')).json()['total'] == 0
    assert live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total'] == 1


def test_a_fall_cut_short_is_finished_by_the_replay_never_twice(table):
    live, rules, (hero, dragon) = table
    patch(live, dragon, {'altitude_m': 9, 'visibility': 'public'})
    command = operation(state(live)['version']) | {'action': {'kind': 'apply_condition', 'condition': 'condition/prone',
                                                              'target': dragon}}
    rules.fall_down = True
    first = live.client.post(path(live, 'resolve'), headers=auth(live), json=command).json()
    assert first['outcome'] == 'effects' and token_of(live, dragon)['altitude_m'] == 9
    rules.fall_down = False
    patch(live, hero, {'name': {'en': 'Lyra'}})  # the table moved on since: the fall takes the version it finds
    replay = live.client.post(path(live, 'resolve'), headers=auth(live), json=command).json()
    assert 'altitude_m' not in token_of(live, dragon) and replay['falls'][0]['creature'] == dragon
    count = live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total']
    live.client.post(path(live, 'resolve'), headers=auth(live), json=command)
    assert live.client.get(path(live, 'rolls'), headers=auth(live)).json()['total'] == count


def test_a_dry_run_replayed_never_makes_a_creature_fall(table):
    live, rules, (hero, dragon) = table
    patch(live, dragon, {'altitude_m': 9, 'visibility': 'public'})
    command = operation(state(live)['version']) | {'apply': False, 'action': {
        'kind': 'apply_condition', 'condition': 'condition/prone', 'target': dragon}}
    for _ in range(2):
        assert live.client.post(path(live, 'resolve'), headers=auth(live), json=command).status_code == 200
    assert token_of(live, dragon)['altitude_m'] == 9 and not [r for r in rules.requests if r['action']['kind'] == 'fall']


def test_a_player_never_digs_below_the_ground_but_climbs_out_of_a_pit(table):
    live, rules, (hero, _) = table
    move(live, hero, 2, 3, altitude_m=-1.5, status=422)
    assert rules.requests == []
    patch(live, hero, {'altitude_m': -6})  # the GM puts the character at the bottom of a pit
    move(live, hero, 2, 3, altitude_m=-4.5)
    assert token_of(live, hero)['altitude_m'] == -4.5
    move(live, hero, 2, 3, altitude_m=-7.5, status=422)


def test_in_combat_a_flyer_flies_after_walking_within_its_fly_speed(table):
    live, rules, (_, dragon) = table
    rules.flyers.add(dragon)
    started = live.client.post(path(live, 'combat/start'), headers=auth(live),
                               json=operation(state(live)['version']) | {'token_ids': [dragon]})
    assert started.status_code == 200, started.text
    move(live, dragon, 10, 5, who='gm')  # 6 cells on foot: its 30 ft of walking spent, no rules asked
    assert state(live)['combat']['moved_ft'] == 30 and rules.requests == []
    move(live, dragon, 10, 5, who='gm', altitude_m=3)  # 2 cells up in flight: 40 ft of its 60
    assert state(live)['combat']['moved_ft'] == 40 and token_of(live, dragon)['altitude_m'] == 3


def test_the_gm_drops_a_creature_and_a_hidden_fall_stays_hidden(table):
    live, rules, (hero, dragon) = table
    patch(live, dragon, {'altitude_m': 4.5})
    resolve(live, {'kind': 'fall', 'user': dragon}, visibility='gm')
    assert 'altitude_m' not in token_of(live, dragon)
    assert live.client.get(path(live, 'rolls'), headers=auth(live, 'alice')).json()['total'] == 0
    assert 'altitude' not in json.dumps(state(live, 'alice'))


def test_mcp_gm_sets_altitude_and_moves_with_it(table):
    from tests.test_dice import MCP_HEADERS
    live, rules, (hero, dragon) = table
    rules.flyers.add(dragon)

    def call(name, arguments, who='gm'):
        response = live.client.post('/mcp', headers=MCP_HEADERS | auth(live, who) | {'Host': '127.0.0.1'},
            json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
        assert response.status_code == 200, response.text
        return response.json()['result']

    base = {'session_id': live.session_id, 'token_id': dragon[6:]}
    result = call('set_token_altitude', base | operation(state(live)['version']) | {'altitude_m': 9})
    assert not result.get('isError'), result
    assert token_of(live, dragon)['altitude_m'] == 9
    result = call('move_token', base | operation(state(live)['version']) | {'x': 5, 'y': 5, 'altitude_m': 6})
    assert not result.get('isError'), result
    assert token_of(live, dragon)['altitude_m'] == 6
    strict = call('set_token_altitude', base | operation(state(live)['version']) | {'altitude_m': '9'})
    assert strict['isError'] and strict['structuredContent']['error']['code'] == 'validation_error'
    refused = call('set_token_altitude', {'session_id': live.session_id, 'token_id': hero[6:]}
                   | operation(state(live)['version']) | {'altitude_m': 3}, who='alice')
    assert refused['isError']
