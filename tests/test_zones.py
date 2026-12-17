"""Zones d'effet, lots 0 à 3 : gabarit en direct, créatures touchées, portée, correction du MJ et application.

Vrai hub, double HTTP de rpg-rules qui répond comme le contrat (outcome.zone, spell.preview). Le parcours avec le
vrai rpg-rules et le vrai rpg-codex (seuil en règle maison) est dans test_zones_real.py.
"""
from contextlib import contextmanager
import json
import math
from time import perf_counter
from uuid import uuid4

import httpx
import pytest

from rpg_table.errors import TableError
from tests.support.real_hub import StateReferences
from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_state import body

FIREBALL = 'spell/fireball'
SHAPES = {'cone': {'geometry': 'cone', 'width_ratio': 1}, 'line': {'geometry': 'line', 'default_width_feet': 5},
          'sphere': {'geometry': 'radius'}, 'emanation': {'geometry': 'emanation'}}


class Rules:
    """rpg-rules double: zones by distance to the origin, a fireball recipe (sphere 20 ft, range 150 ft)."""

    def __init__(self):
        self.requests, self.catalogs, self.down, self.confirm = [], 0, False, False

    def __call__(self, request):
        if self.down:
            raise httpx.ConnectError('down')
        if request.method == 'GET':
            self.catalogs += 1
            return httpx.Response(200, json={'data': {'zones': {'shapes': SHAPES, 'coverage_threshold': 0.4},
                                                      'labels': {'shape:sphere': 'Sphère'}, 'house_rule_parameters': {}}})
        payload = json.loads(request.content)
        self.requests.append(payload)
        action, context = payload['action'], payload['context']
        creatures = {c['id']: c for c in context['creatures']}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        threshold = next((r['recipe']['value'] for r in context.get('house_rules', [])
                          if r['target'] == 'parameter/zones-coverage-threshold'), 0.4)
        if action['kind'] == 'area_of_effect' and 'origin' not in action['area'] and 'origin_creature' not in action['area']:
            return httpx.Response(422, json={'error': {'code': 'validation_error', 'message': 'Zone origin required'}})
        if action['kind'] == 'area_of_effect':
            area = action['area']
            radius = area['size_feet'] / 5
            origin = area.get('origin') or {'x': 0, 'y': 0}
            touched = [{'creature': cid, 'cells_covered': 1, 'max_coverage': 1.0} for cid, c in creatures.items()
                       if 'position' in c and math.hypot(c['position']['x'] + .5 - origin['x'], c['position']['y'] + .5 - origin['y']) <= radius]
            in_range = None
            if action.get('range_feet') is not None and action.get('user') in creatures:
                user = creatures[action['user']]['position']
                in_range = math.hypot(origin['x'] - user['x'], origin['y'] - user['y']) * 5 <= action['range_feet']
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.zone', 'shape': area['shape'], 'size_feet': area['size_feet'],
                    'coverage_threshold': threshold, 'in_range': in_range, 'range_feet': action.get('range_feet'), 'touched': touched,
                    'unplaced': [], 'cells': [[int(origin['x']), int(origin['y'])]]}]}
            if any(r['target'].startswith('parameter/') for r in context.get('house_rules', [])):
                envelope['catalog']['house_rules'] = [{'id': r['id'], 'target': r['target']} for r in context['house_rules']]
        elif action['kind'] == 'cast_spell' and action.get('preview'):
            data = {'outcome': 'effects', 'effects': [{'brick': 'spell.preview', 'creature': action['user'], 'spell': action['spell'],
                    'status': 'validated', 'slot_level': 3, 'area': {'shape': 'sphere', 'size_feet': 20},
                    'range': {'kind': 'feet', 'feet': 150}}]}
        elif action['kind'] == 'cast_spell' and self.confirm and not action.get('confirm_consumption'):
            data = {'outcome': 'effects', 'effects': [{'brick': 'spell.preview', 'creature': action['user']},
                    {'brick': 'spell.confirmation', 'creature': action['user'], 'consume': ['diamond']}]}
        elif action['kind'] == 'cast_spell':
            data = {'outcome': 'effects', 'effects': [{'brick': 'outcome.damage', 'creature': target, 'total': 21,
                    'hit_points': {'after': {'current': 9, 'max': 30, 'temp': 0}}} for target in action['targets']]}
        else:
            data = {'outcome': 'gm_referral', 'referral': {'reason': 'unknown', 'rules': []}}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})


class Sources(StateReferences):
    """Fixed origins: the rules double; the codex publishes the universe's house rules; no sheet service."""

    def __init__(self, rules):
        self.origins = {'rules': 'https://rules.test', 'characters': 'https://characters.test'}
        self.transports, self.transport = {'rules': httpx.MockTransport(rules)}, None
        self.house_rules, self.reads = [], []

    async def read(self, service, path, rid, *, params=None):
        self.reads.append((service, path, params))
        if service == 'codex' and path == '/api/v1/universes/aria/house-rules/context':
            if self.house_rules is None:
                raise TableError(503)
            return {'universe_id': 'universe/aria', 'edition_id': 'dnd5e-srd-5.2.1', 'house_rules': self.house_rules}
        raise TableError(503)

    async def npc(self, ref, context, rid, **kwargs):
        raise TableError(422)


@pytest.fixture
def table(live):
    rules = Rules()
    sources = Sources(rules)
    live.app.state.rooms.sources = sources
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/ally', 'name': {'fr': 'Allié'},
                                       'x': 3, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    tokens = [t['id'] for t in command['state']['tokens']]
    return live, rules, sources, tokens


def version(live):
    return live.client.get(path(live, 'state'), headers=auth(live)).json()['version']


def post(live, suffix, payload, who='gm', status=200):
    response = live.client.post(path(live, suffix), headers=auth(live, who), json=payload)
    assert response.status_code == status, response.text
    return response.json()


def sphere(x, y, size=20):
    return {'shape': 'sphere', 'size_feet': size, 'origin': {'x': x, 'y': y}}


def frame(placement, **extra):
    return {'v': 1, 'type': 'zone.preview', 'request_id': str(uuid4()),
            'payload': {'placement_id': placement, 'state': 'drag', 'template': {'geometry': 'radius', **sphere(4, 4)}, **extra}}


@contextmanager
def socket(live, who, view='default'):
    with live.client.websocket_connect(path(live), headers=auth(live, who), subprotocols=['rpg-table.v1']) as ws:
        ws.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': view}})
        until(ws, 'session.ready'); until(ws, 'state.snapshot')
        yield ws


def wait(ws, kind, limit=100):
    for _ in range(limit):
        event = ws.receive_json()
        if event['type'] == kind:
            return event
    raise AssertionError('Expected ' + kind)


def test_live_template_is_relayed_to_the_room_without_rules_or_storage(table):
    """ZE-4 et ZE-5b : pendant le glissement, la salle reçoit chaque image du gabarit ; rpg-rules n'est pas appelé."""
    live, rules, _, (hero, dragon, ally) = table
    placement = str(uuid4())
    with socket(live, 'gm') as gm, socket(live, 'gm', view='tv') as tv, socket(live, 'alice') as alice:
        before = live.client.get(path(live, 'events'), headers=auth(live)).json()
        for step in range(30):  # a 30-frame drag: its own rate bucket, never a 429
            alice.send_json(frame(placement, user=hero, template={'geometry': 'radius', **sphere(4 + step / 10, 4)}))
        received = [wait(gm, 'zone.preview')]
        while received[-1]['payload']['template']['origin']['x'] != 6.9:  # older frames may be merged, the last one always arrives
            received.append(wait(gm, 'zone.preview'))
        assert all(e['payload']['actor_sub'] == live.alice.id and e['payload']['placement_id'] == placement for e in received)
        assert 'transient' not in received[0] and 'seq' not in received[0] and len(received) <= 30
        assert wait(tv, 'zone.preview')['payload']['template']['geometry'] == 'radius'
        # ZE-5b, 2: a frame reaches the other screens well under 150 ms (membership check reused for 2 s).
        delays = []
        for step in range(5):
            started = perf_counter()
            alice.send_json(frame(placement, template={'geometry': 'radius', **sphere(8, step)}))
            while wait(gm, 'zone.preview')['payload']['template']['origin']['y'] != step:
                pass
            delays.append(perf_counter() - started)
        assert max(delays) < .15, delays
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        assert wait(alice, 'pong')['type'] == 'pong'  # previews are never acknowledged, the socket stays healthy
    assert rules.requests == [] and rules.catalogs == 0
    assert live.client.get(path(live, 'events'), headers=auth(live)).json() == before


def test_invalid_or_tv_frames_are_refused(table):
    live, _, _, _ = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        bad = frame(str(uuid4()))
        bad['payload']['arrows'] = [{'start': {'x': 0, 'y': 0}, 'end': {'x': 1, 'y': 1}}] * 11
        alice.send_json(bad)
        assert until(alice, 'error')['payload']['error']['code'] == 'validation_error'


def test_finger_stop_asks_the_rules_once_and_highlights_what_each_audience_sees(table):
    """ZE-6 à ZE-8 : un appel, toutes les positions ; le MJ voit tout, les joueurs et la télé jamais le pion caché."""
    live, rules, sources, (hero, dragon, ally) = table
    sources.house_rules = [
        {'id': 'house-rule/generous', 'universe': 'universe/aria', 'target': 'parameter/zones-coverage-threshold', 'mode': 'replace',
         'recipe': {'value': 0.25}, 'status': 'validated', 'validator': 'user/gm', 'validated_at': '2026-11-28T08:00:00Z', 'revision': 2,
         'title': {'en': 'Generous', 'fr': 'Généreux'}},
        {'id': 'house-rule/poison', 'universe': 'universe/aria', 'target': 'condition/poisoned', 'mode': 'replace', 'recipe': {},
         'status': 'validated', 'validator': 'user/gm', 'validated_at': '2026-11-28T08:00:00Z', 'revision': 1, 'title': {'en': 'P'}}]
    placement = str(uuid4())
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        result = post(live, 'zones/check', {'placement_id': placement, 'template': sphere(4, 4, 15), 'label': 'Souffle'})
        assert set(result['touched']) == {hero, dragon, ally} and result['status'] == 'checked'
        assert result['coverage_threshold'] == 0.25 and result['house_rules'] == ['parameter/zones-coverage-threshold']
        seen = until(alice, 'zone.preview')['payload']
        assert seen['state'] == 'checked' and set(seen['touched']) == {hero, ally} and 'touched_public' not in seen
        assert dragon not in json.dumps(seen)
    [sent] = rules.requests
    assert sent['action'] == {'kind': 'area_of_effect', 'area': sphere(4, 4, 15), 'include_cells': True, 'label': 'Souffle'}
    assert {c['id']: c['position'] for c in sent['context']['creatures']} == {hero: {'x': 2, 'y': 3}, dragon: {'x': 4, 'y': 5},
                                                                             ally: {'x': 3, 'y': 3}}
    assert [r['target'] for r in sent['context']['house_rules']] == ['parameter/zones-coverage-threshold']
    assert sent['context']['grid'] == {'distance_per_cell': 5, 'unit': 'ft'}
    # A GM template from the hidden dragon stays on GM screens: its origin would show where the dragon stands.
    with socket(live, 'alice') as alice, socket(live, 'gm') as gm:
        post(live, 'zones/check', {'placement_id': placement, 'user': dragon, 'template': sphere(4, 4, 15)})
        gm.send_json(frame(placement, user=dragon))
        assert wait(gm, 'zone.preview')['payload']['user'] == dragon
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        seen = []
        while (event := alice.receive_json())['type'] != 'pong':
            seen.append(event)
        assert not [e for e in seen if e['type'] == 'zone.preview'] and dragon not in json.dumps(seen)
    # A player's template is checked with every creature (ZE-6), but the hidden dragon is never returned to the player.
    mine = post(live, 'zones/check', {'placement_id': str(uuid4()), 'user': hero, 'template': sphere(4, 4, 15)}, who='alice')
    assert set(mine['touched']) == {hero, ally} and dragon not in json.dumps(mine)
    assert dragon in {c['id'] for c in rules.requests[-1]['context']['creatures']}
    # Alice never moves, checks or clears the GM's live template.
    post(live, 'zones/check', {'placement_id': placement, 'user': hero, 'template': sphere(4, 4, 15)}, who='alice', status=403)
    # Codex down: the system threshold applies and the table says so.
    sources.house_rules = None
    live.app.state.zones.house.clear()
    fallback = post(live, 'zones/check', {'placement_id': placement, 'template': sphere(4, 4, 15)})
    assert fallback['coverage_threshold'] == 0.4 and fallback['notes'] == ['house_rules_unavailable']


def test_spell_range_comes_from_the_recipe_and_out_of_range_blocks_validation(table):
    """ZE-9, critère 6b : hors de portée → refus ; replacé à portée → validé. Le joueur ne choisit ni taille ni portée."""
    live, rules, _, (hero, dragon, ally) = table
    template = post(live, 'zones/template', {'user': hero, 'spell': FIREBALL}, who='alice')
    assert template['area'] == {'shape': 'sphere', 'size_feet': 20} and template['range_feet'] == 150
    placement = str(uuid4())
    far = {'placement_id': placement, 'user': hero, 'spell': FIREBALL, 'range_feet': 100000,
           'template': {'shape': 'line', 'size_feet': 1000, 'origin': {'x': 40, 'y': 3}}}
    red = post(live, 'zones/check', far, who='alice')
    assert red['in_range'] is False
    sent = rules.requests[-1]['action']
    assert sent['range_feet'] == 150 and sent['area']['shape'] == 'sphere' and sent['area']['size_feet'] == 20
    post(live, 'zones', far | {'operation_id': str(uuid4())}, who='alice', status=422)
    # A template the rules refuse (no origin) is not a way around the range check.
    refused = far | {'template': {'shape': 'sphere'}}
    assert post(live, 'zones/check', refused, who='alice')['fallback'] == 'invalid_request'
    post(live, 'zones', refused | {'operation_id': str(uuid4())}, who='alice', status=422)
    near = far | {'template': sphere(4, 4)}
    green = post(live, 'zones/check', near, who='alice')
    assert green['in_range'] is True and set(green['touched']) == {hero, ally}
    pending = post(live, 'zones', near | {'operation_id': str(uuid4())}, who='alice', status=201)
    assert pending['status'] == 'pending' and pending['spell'] == FIREBALL and dragon not in json.dumps(pending)
    gm = live.client.get(path(live, 'zones'), headers=auth(live), params={'status': 'pending'}).json()['items']
    # The GM sees the hidden dragon caught in Alice's fireball (ZE-10); Alice does not.
    assert [z['id'] for z in gm] == [pending['id']] and set(gm[0]['check']['touched']) == {hero, ally, dragon}
    assert live.client.get(path(live, 'zones'), headers=auth(live, 'bob')).json()['items'] == []
    # Only the owner of the caster places its spell.
    post(live, 'zones/template', {'user': hero, 'spell': FIREBALL}, who='bob', status=403)
    post(live, 'zones/check', near, who='bob', status=403)


def test_gm_removes_an_ally_and_only_the_confirmed_creatures_are_affected(table):
    """ZE-10, ZE-11, critère 3 : le MJ retire l'allié et ajoute le dragon ; le sort ne touche que la liste confirmée."""
    live, rules, _, (hero, dragon, ally) = table
    placement = str(uuid4())
    submit = {'placement_id': placement, 'user': hero, 'spell': FIREBALL, 'template': sphere(4, 4), 'operation_id': str(uuid4())}
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm)
        zone = post(live, 'zones', submit, who='alice', status=201)
        assert post(live, 'zones', submit, who='alice', status=201) == zone  # same operation: same zone
        assert until(gm, 'zone.pending')['payload']['id'] == zone['id']
    ident = zone['id'].removeprefix('zone/')
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        applying = operation(version(live)) | {'targets': [dragon]}
        done = post(live, f'zones/{ident}/apply', applying)
        assert done['status'] == 'applied' and done['targets'] == [dragon] and done['outcome'] == 'effects'
        cast = rules.requests[-1]['action']
        assert cast['kind'] == 'cast_spell' and cast['targets'] == [dragon] and cast['user'] == hero and 'area' not in cast
        # Every event Alice receives (rules.resolved, state.updated, zone.applied...) is silent about the hidden dragon.
        seen = []
        while not ((event := alice.receive_json())['type'] == 'zone.preview' and event['payload']['state'] == 'clear'):
            seen.append(event)
        types = {e['type'] for e in seen}
        assert {'rules.resolved', 'state.updated', 'zone.applied'} <= types and dragon not in json.dumps(seen)
        applied = next(e for e in seen if e['type'] == 'zone.applied')['payload']
        assert applied['id'] == zone['id'] and applied['targets'] == []
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    hp = {t['id']: (t.get('rules') or {}).get('hit_points') for t in state['tokens']}
    assert hp[dragon] == {'current': 9, 'max': 30, 'temp': 0} and hp[ally] is None
    assert post(live, f'zones/{ident}/apply', applying) == {k: v for k, v in done.items() if k not in ('rules', 'applied')}
    post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [ally]}, status=409)
    post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [ally]}, who='alice', status=403)


def test_consumed_component_is_confirmed_before_applying(table):
    live, rules, _, (hero, dragon, ally) = table
    rules.confirm = True
    zone = post(live, 'zones', {'placement_id': str(uuid4()), 'user': hero, 'spell': FIREBALL, 'template': sphere(4, 4),
                                'operation_id': str(uuid4())}, who='alice', status=201)
    ident = zone['id'].removeprefix('zone/')
    asked = post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [dragon]})
    assert asked['status'] == 'pending' and asked['needs'] == 'confirmation'
    done = post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [dragon], 'confirm_consumption': True})
    assert done['status'] == 'applied'


def test_rules_down_the_gm_picks_the_creatures_and_the_turn_goes_on(table):
    """Repli : rpg-rules indisponible → gabarit non vérifié mais validable ; le MJ choisit lui-même la liste."""
    live, rules, _, (hero, dragon, ally) = table
    rules.down = True
    check = post(live, 'zones/check', {'placement_id': str(uuid4()), 'user': hero, 'template': sphere(4, 4)}, who='alice')
    assert check['status'] == 'unchecked' and check['fallback'] == 'rules_unavailable' and check['in_range'] is None
    zone = post(live, 'zones', {'placement_id': str(uuid4()), 'user': hero, 'template': sphere(4, 4), 'operation_id': str(uuid4())},
                who='alice', status=201)
    assert zone['check']['status'] == 'unchecked'
    done = post(live, f"zones/{zone['id'].removeprefix('zone/')}/apply", operation(version(live)) | {'targets': [hero, ally]})
    assert done['status'] == 'applied' and done['outcome'] == 'manual' and done['targets'] == [hero, ally]
    # The spell template is not available while the rules are down: never cached as a refusal.
    unavailable = post(live, 'zones/template', {'user': hero, 'spell': FIREBALL}, who='alice')
    assert unavailable['available'] is False and unavailable['reason'] == 'rules_unavailable'
    # The caster still draws the spell's zone by hand with a fallback shape; it is unchecked but validatable.
    catalog = live.client.get(path(live, 'zones/catalog'), headers=auth(live, 'alice')).json()
    assert catalog['available'] is False and catalog['shapes']['radius']['geometry'] == 'radius'
    by_hand = {'placement_id': str(uuid4()), 'user': hero, 'spell': FIREBALL, 'template': {'shape': 'radius', 'size_feet': 20,
               'origin': {'x': 4, 'y': 4}}}
    check = post(live, 'zones/check', by_hand, who='alice')
    assert check['status'] == 'unchecked' and check['fallback'] == 'rules_unavailable' and check['template']['geometry'] == 'radius'
    spell = post(live, 'zones', by_hand | {'operation_id': str(uuid4())}, who='alice', status=201)
    assert spell['status'] == 'pending' and spell['spell'] == FIREBALL and spell['check']['status'] == 'unchecked'
    rules.down = False
    assert post(live, 'zones/template', {'user': hero, 'spell': FIREBALL}, who='alice')['available'] is True


def test_cancel_by_its_author_or_the_gm_only(table):
    live, _, _, (hero, dragon, ally) = table
    zone = post(live, 'zones', {'placement_id': str(uuid4()), 'user': hero, 'template': sphere(4, 4), 'operation_id': str(uuid4())},
                who='alice', status=201)
    ident = zone['id'].removeprefix('zone/')
    post(live, f'zones/{ident}/cancel', {'operation_id': str(uuid4())}, who='bob', status=404)
    cancel = {'operation_id': str(uuid4())}
    assert post(live, f'zones/{ident}/cancel', cancel, who='alice')['status'] == 'cancelled'
    assert post(live, f'zones/{ident}/cancel', cancel, who='alice')['status'] == 'cancelled'
    post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': []}, status=409)


def test_catalog_shapes_and_gridless_map(table):
    """ZE-5 : formes fournies par les règles ; une carte sans quadrillage le dit, une carte quadrillée garde sa forme."""
    live, rules, _, _ = table
    catalog = live.client.get(path(live, 'zones/catalog'), headers=auth(live, 'alice')).json()
    assert catalog['available'] is True and catalog['shapes']['sphere']['label'] == 'Sphère' and catalog['grid']['snap'] is True
    live.client.get(path(live, 'zones/catalog'), headers=auth(live, 'alice'))
    assert rules.catalogs == 1
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert 'grid' not in state['map']
    gridless = dict(state['map'], grid=False)
    response = live.client.patch(path(live, 'map'), headers=auth(live), json=operation(state['version']) | {'map': gridless})
    assert response.status_code == 200, response.text
    assert live.client.get(path(live, 'state'), headers=auth(live, 'alice')).json()['map']['grid'] is False
    assert live.client.get(path(live, 'zones/catalog'), headers=auth(live)).json()['grid']['snap'] is False


def test_emanation_starts_from_its_caster(table):
    live, rules, _, (hero, dragon, ally) = table
    result = post(live, 'zones/check', {'placement_id': str(uuid4()), 'user': hero,
                                        'template': {'shape': 'emanation', 'size_feet': 10, 'origin': {'x': 9, 'y': 9}}}, who='alice')
    assert result['template']['origin_creature'] == hero and 'origin' not in rules.requests[-1]['action']['area']


def test_the_rules_get_the_altitude_of_each_creature(table):
    """HA-9 : la sphère touche une créature en l'air dans son rayon, pas au-delà ; le moteur en a besoin de l'altitude."""
    live, rules, _, (hero, dragon, ally) = table
    response = live.client.patch(path(live, f"tokens/{dragon.split('/', 1)[1]}"), headers=auth(live),
                                 json=operation(version(live)) | {'altitude_m': 9})
    assert response.status_code == 200, response.text
    post(live, 'zones/check', {'placement_id': str(uuid4()), 'template': sphere(4, 4, 15)})
    positions = {c['id']: c['position'] for c in rules.requests[-1]['context']['creatures']}
    assert positions == {hero: {'x': 2, 'y': 3}, dragon: {'x': 4, 'y': 5, 'altitude_m': 9}, ally: {'x': 3, 'y': 3}}


def test_a_zone_from_a_hidden_token_never_locates_it_for_players(table):
    """Bloquant de la revue : appliquée, une émanation du dragon caché ne donne aux joueurs ni jeton, ni origine, ni cases."""
    live, rules, _, (hero, dragon, ally) = table
    placement = str(uuid4())
    breath = {'placement_id': placement, 'user': dragon, 'template': {'shape': 'emanation', 'size_feet': 10}}
    with socket(live, 'alice') as alice:
        zone = post(live, 'zones', breath | {'operation_id': str(uuid4())}, status=201)
        post(live, 'zones', breath | {'operation_id': str(uuid4())}, status=409)  # the same template waits already
        done = post(live, f"zones/{zone['id'].removeprefix('zone/')}/apply", operation(version(live)) | {'targets': [hero]})
        assert done['user'] == dragon and done['template']['origin_creature'] == dragon
        applied = wait(alice, 'zone.applied')['payload']
        assert dragon not in json.dumps(applied) and applied['user'] is None and applied['check']['cells'] is None
        assert applied['targets'] == [hero] and 'command_hash' not in applied['check']
    mine = live.client.get(path(live, 'zones'), headers=auth(live, 'alice')).json()['items']
    assert mine == []


def test_an_interrupted_application_can_be_applied_again(table):
    live, _, _, (hero, dragon, ally) = table
    zone = post(live, 'zones', {'placement_id': str(uuid4()), 'user': hero, 'template': sphere(4, 4), 'operation_id': str(uuid4())},
                who='alice', status=201)
    from sqlmodel import Session
    from rpg_table.zones import ZonePlacement
    ident = zone['id'].removeprefix('zone/')
    store = live.app.state.store
    with Session(store.engine) as db:
        row = db.get(ZonePlacement, ident)
        row.status, row.check = 'applying', dict(row.check, applying_since=0)
        db.add(row); db.commit()
    pending = live.client.get(path(live, 'zones'), headers=auth(live), params={'status': 'pending'}).json()['items']
    assert [z['status'] for z in pending] == ['applying']
    assert post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [ally]})['status'] == 'applied'


def test_an_apply_interrupted_after_the_rules_resolution_is_finished_not_resolved_again(table):
    """Restart between the rules resolution and the zone update: the retry finishes it, the damage is dealt once."""
    live, rules, _, (hero, dragon, ally) = table
    zone = post(live, 'zones', {'placement_id': str(uuid4()), 'user': hero, 'spell': FIREBALL, 'template': sphere(4, 4),
                                'operation_id': str(uuid4())}, who='alice', status=201)
    from sqlmodel import Session
    from rpg_table.zones import ZonePlacement
    ident = zone['id'].removeprefix('zone/')
    store = live.app.state.store
    assert post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [dragon]})['status'] == 'applied'
    casts = [r for r in rules.requests if r['action']['kind'] == 'cast_spell' and not r['action'].get('preview')]
    # The state a crash leaves behind: the resolution is stored, the row is still `applying`.
    with Session(store.engine) as db:
        row = db.get(ZonePlacement, ident)
        row.status, row.targets, row.outcome, row.resolution_id = 'applying', None, None, None
        row.check = {k: v for k, v in row.check.items() if k != 'apply_operation'} | {'applying_since': 0}
        db.add(row); db.commit()
    again = post(live, f'zones/{ident}/apply', operation(version(live)) | {'targets': [ally]})
    assert again['status'] == 'applied' and again['targets'] == [dragon] and again['outcome'] == 'effects'
    assert [r for r in rules.requests if r['action']['kind'] == 'cast_spell' and not r['action'].get('preview')] == casts
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    hp = {t['id']: (t.get('rules') or {}).get('hit_points') for t in state['tokens']}
    assert hp[dragon] == {'current': 9, 'max': 30, 'temp': 0} and hp[ally] is None
