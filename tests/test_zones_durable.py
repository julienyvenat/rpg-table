"""Zones d'effet, lots 4 et 5 : zones durables (ZE-12 à ZE-15) et zones cachées (ZE-16, ZE-17).

Vrai hub, double HTTP de rpg-rules qui répond comme le contrat : `spell.cast` porte `lingering`, `zone_trigger` dit si
la zone agit et demande la sauvegarde. Le parcours avec le vrai rpg-rules (Nuage puant du paquet 1.4.0) est dans
test_zones_durable_real.py.
"""
import json
import math
import time
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_state import body
from tests.test_zones import Rules, Sources, post, socket, sphere, version, wait

CLOUD = 'spell/stinking-cloud'


class LingeringRules(Rules):
    """A cloud that stays (sphere, concentration, 1 minute) and poisons on a failed Constitution save."""

    def __init__(self):
        super().__init__()
        self.triggers, self.seconds, self.moves, self.radius = ['enter', 'turn_start', 'moved_into'], 60, None, 2

    def __call__(self, request):
        if self.down or request.method == 'GET':
            return super().__call__(request)
        payload = json.loads(request.content)
        action, context = payload['action'], payload['context']
        creatures = {c['id']: c for c in context['creatures']}
        rolls = {r['id']: r for r in payload.get('rolls') or []}
        if action['kind'] == 'area_of_effect':
            response = super().__call__(request)
            data = json.loads(response.content)
            origin = action['area'].get('origin') or {'x': 0, 'y': 0}
            r = self.radius
            data['data']['effects'][0]['cells'] = [[x, y] for x in range(int(origin['x']) - r, int(origin['x']) + r + 1)
                                                   for y in range(int(origin['y']) - r, int(origin['y']) + r + 1)
                                                   if math.hypot(x + .5 - origin['x'], y + .5 - origin['y']) <= r]
            return httpx.Response(200, json=data)
        if action['kind'] == 'cast_spell' and action.get('spell') == CLOUD and not action.get('preview'):
            self.requests.append(payload)
            lingering = {'triggers': self.triggers, 'once_per_turn': True, **({'moves': self.moves} if self.moves else {})}
            effects = [{'brick': 'spell.cast', 'creature': action['user'], 'spell': CLOUD, 'slot_level': 3, 'concentration': True,
                        'duration': {'kind': 'timed', 'amount': 1, 'unit': 'minute', 'seconds': self.seconds}, 'lingering': lingering}]
            return self.answer(action, {'outcome': 'effects', 'effects': effects})
        if action['kind'] in ('zone_trigger', 'apply_condition'):
            self.requests.append(payload)
            target = action['targets'][0] if action['kind'] == 'zone_trigger' else action['target']
            source = action.get('user')
            header = [{'brick': 'outcome.zone_trigger', 'spell': action.get('spell'), 'user': source, 'trigger': action['event']['type'],
                       'creatures': [target], 'triggered': action['event']['type'] in self.triggers}] if action['kind'] == 'zone_trigger' else []
            if header and not header[0]['triggered']:
                return self.answer(action, {'outcome': 'effects', 'effects': header})
            if 'saving_throw:' + target not in rolls:
                return self.answer(action, {'outcome': 'roll_required', 'rolls': [{'id': 'saving_throw:' + target, 'creature': target,
                    'test': 'saving_throw', 'ability': 'con', 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}}]})
            instance = 'condition/poisoned' + ('@' + source if source else '')
            record = {'id': 'condition/poisoned', 'instance': instance, 'source': source, 'parent': None,
                      'applied_at': context.get('clock_seconds', 0), 'expires_at': None, 'end_triggers': []}
            current = [c for c in creatures[target].get('conditions') or [] if c.get('instance') != instance]
            effects = header + [{'brick': 'outcome.d20_test', 'test': 'saving_throw', 'creature': target,
                                 'dice': rolls['saving_throw:' + target]['dice'], 'success': False},
                                {'brick': 'effect.apply_condition', 'creature': target, 'condition': 'condition/poisoned', **record}]
            return self.answer(action, {'outcome': 'effects', 'effects': effects, 'conditions': {target: current + [record]}})
        if action['kind'] == 'convert_duration':
            seconds = {'round': 6, 'minute': 60, 'hour': 3600}.get(action['duration']['unit'])
            return self.answer(action, {'outcome': 'effects', 'effects': [{'brick': 'time.duration', 'seconds': seconds}]})
        if action['kind'] == 'condition_event':
            self.requests.append(payload)
            return self.answer(action, {'outcome': 'effects', 'effects': []})
        return super().__call__(request)

    @staticmethod
    def answer(action, data):
        envelope = {'contract_version': '1', 'catalog': {'version': '1.4.0', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        return httpx.Response(200, json={'data': envelope | data, 'lang': 'en', 'license': 'CC-BY-4.0', 'attribution': 'SRD'})

    def triggered(self):
        """One entry per trigger: its first round trip (the second one carries the table's save)."""
        return [r['action'] for r in self.requests if r['action']['kind'] in ('zone_trigger', 'apply_condition') and not r.get('rolls')]


class CombatSources(Sources):
    async def combat_mechanics(self, token, context, rid, *, owners=None):
        return {'bonus': 1, 'walk_speed_ft': 30, 'provenance': {'edition_id': context['edition_id'],
                'sources': {'license': 'CC-BY-4.0', 'attribution': 'SRD'}}}


@pytest.fixture
def table(live):
    rules = LingeringRules()
    sources = CombatSources(rules)
    live.app.state.rooms.sources = sources
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/ally', 'name': {'fr': 'Allié'},
                                       'x': 3, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, sources, [t['id'] for t in command['state']['tokens']]


def state(live, who='gm'):
    return live.client.get(path(live, 'state'), headers=auth(live, who)).json()


def token(live, ident, who='gm'):
    return next((t for t in state(live, who)['tokens'] if t['id'] == ident), None)


def conditions(live, ident, who='gm'):
    return [c['id'] for c in ((token(live, ident, who) or {}).get('rules') or {}).get('conditions', [])]


def move(live, ident, x, y, who='gm', status=200):
    response = live.client.post(path(live, f'tokens/{ident[6:]}/move'), headers=auth(live, who),
                                json=operation(version(live)) | {'x': x, 'y': y} | ({'override_speed': True} if who == 'gm' else {}))
    assert response.status_code == status, response.text
    return response.json()


def zones(live, who='gm', status='active'):
    response = live.client.get(path(live, 'zones'), headers=auth(live, who), params={'status': status})
    assert response.status_code == 200, response.text
    return response.json()['items']


def cast_cloud(live, hero, x=10, y=8):
    """Alice places her Stinking Cloud, the GM applies it with nobody inside: the zone stays on the map."""
    submit = {'placement_id': str(uuid4()), 'user': hero, 'spell': CLOUD, 'template': sphere(x, y), 'operation_id': str(uuid4()),
              'label': 'Nuage puant'}
    zone = post(live, 'zones', submit, who='alice', status=201)
    done = post(live, f'zones/{zone["id"][5:]}/apply', operation(version(live)) | {'targets': []})
    return done


def test_stinking_cloud_stays_acts_on_entry_and_ends_with_concentration(table):
    """Critère 4 (avec le double) : le nuage reste affiché, agit sur une créature qui y entre, disparaît quand la
    concentration est rompue (ZE-12 à ZE-14)."""
    live, rules, _, (hero, dragon, ally) = table
    with socket(live, 'alice') as alice, socket(live, 'gm', view='tv') as tv:
        done = cast_cloud(live, hero)
        assert done['status'] == 'active' and done['durable']['concentration'] is True and done['durable']['expires_at'] == 60
        assert done['durable']['triggers'] == ['enter', 'turn_start', 'moved_into'] and done['durable']['visibility'] == 'public'
        shown = wait(alice, 'zone.active')['payload']
        assert shown['id'] == done['id'] and shown['check']['cells'] and 'hits' not in shown['durable']
        assert wait(tv, 'zone.active')['payload']['id'] == done['id']
        assert (token(live, hero).get('rules') or {}).get('concentrating_on') == CLOUD
        # ZE-12: every screen reloads the zones on the map, players and the TV included.
        assert [z['id'] for z in zones(live, 'alice')] == [z['id'] for z in zones(live)] == [done['id']]

        # ZE-13: the ally enters the cloud; the table signals it, rpg-rules asks for the save, the table rolls it.
        move(live, ally, 10, 8)
        [trigger] = rules.triggered()
        assert trigger['kind'] == 'zone_trigger' and trigger['spell'] == CLOUD and trigger['user'] == hero
        assert trigger['event'] == {'type': 'enter', 'creature': ally} and trigger['targets'] == [ally]
        assert conditions(live, ally) == conditions(live, ally, 'alice') == ['condition/poisoned']
        event = wait(alice, 'zone.triggered')['payload']
        assert event['zone'] == done['id'] and event['creature'] == ally and event['trigger'] == 'enter'
        assert event['outcome'] == 'effects' and event['resolution_id'].startswith('resolution/')
        # Moving inside the cloud is not entering it again.
        move(live, ally, 11, 8)
        assert len(rules.triggered()) == 1
        # A creature that walks around the cloud never triggers it.
        move(live, ally, 3, 3)
        assert len(rules.triggered()) == 1

        # ZE-14: broken concentration, the zone disappears for everyone.
        response = live.client.post(path(live, 'concentration/end'), headers=auth(live, 'alice'),
                                    json=operation(version(live)) | {'token_id': hero})
        assert response.status_code == 200, response.text
        ended = wait(alice, 'zone.ended')['payload']
        assert ended['id'] == done['id'] and ended['status'] == 'ended' and ended['durable']['end_reason'] == 'concentration'
        assert wait(tv, 'zone.ended')['payload']['id'] == done['id']
    assert zones(live) == zones(live, 'alice') == []
    assert [z['durable']['end_reason'] for z in zones(live, status='ended')] == ['concentration']
    move(live, ally, 10, 8)
    assert len(rules.triggered()) == 1  # an ended zone does nothing


def test_turn_start_once_per_turn_and_end_of_duration(table):
    """ZE-13 : début de tour dans la zone ; ZE-14 : la zone finit quand l'horloge dépasse la durée du sort."""
    live, rules, _, (hero, dragon, ally) = table
    rules.seconds = 12
    done = cast_cloud(live, hero, 3, 3)  # the ally stands inside, the GM's list leaves it out at the cast
    response = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(version(live)) | {'token_ids': [ally]})
    assert response.status_code == 200, response.text
    step = lambda: live.client.post(path(live, 'combat/next'), headers=auth(live), json=operation(version(live)))
    assert step().status_code == 200
    [trigger] = rules.triggered()
    assert trigger['event'] == {'type': 'turn_start', 'creature': ally}
    assert conditions(live, ally) == ['condition/poisoned']
    # The turn end is signalled too, but this cloud does not act then: no rules call for it.
    assert all(a['event']['type'] != 'turn_end' for a in rules.triggered())
    # Round 3: the clock passed 12 s, the spell is over.
    assert step().status_code == 200
    assert zones(live) == [] and zones(live, status='ended')[0]['durable']['end_reason'] == 'duration'
    assert zones(live, status='ended')[0]['id'] == done['id']


def test_a_creature_hit_at_the_cast_is_not_hit_again_this_turn(table):
    live, rules, _, (hero, dragon, ally) = table
    response = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(version(live)) | {'token_ids': [ally]})
    assert response.status_code == 200, response.text
    submit = {'placement_id': str(uuid4()), 'user': hero, 'spell': CLOUD, 'template': sphere(10, 8), 'operation_id': str(uuid4())}
    zone = post(live, 'zones', submit, who='alice', status=201)
    done = post(live, f'zones/{zone["id"][5:]}/apply', operation(version(live)) | {'targets': [ally]})
    assert done['durable']['hits'] == {ally: f'1:{ally}'}
    move(live, ally, 10, 8)
    assert rules.triggered() == []  # once per turn: the cast already hit it this turn


def test_the_caster_moves_the_zone_when_the_rules_allow_it(table):
    """ZE-15 : déplacement par le lanceur, même vérification de portée, créature sur laquelle la zone se déplace."""
    live, rules, _, (hero, dragon, ally) = table
    rules.moves = {'feet': 10, 'when': 'user_turn_start', 'direction': 'away_from_user'}
    done = cast_cloud(live, hero)
    ident = done['id'][5:]
    with socket(live, 'gm', view='tv') as tv:
        far = {'operation_id': str(uuid4()), 'template': {'shape': 'sphere', 'origin': {'x': 40, 'y': 0}}}
        post(live, f'zones/{ident}/move', far, who='alice', status=422)  # out of range, as when placing it
        onto = {'operation_id': str(uuid4()), 'template': {'shape': 'sphere', 'size_feet': 500, 'origin': {'x': 3, 'y': 3}}}
        moved = post(live, f'zones/{ident}/move', onto, who='alice')
        assert moved['template']['origin'] == {'x': 3, 'y': 3} and moved['template']['size_feet'] == 20  # the spell's size stays
        assert post(live, f'zones/{ident}/move', onto, who='alice') == moved  # same operation, same answer
        assert wait(tv, 'zone.moved')['payload']['template']['origin'] == {'x': 3, 'y': 3}
    # The cloud moves onto the ally and onto its own caster standing next to it.
    assert {(a['event']['type'], a['event']['creature']) for a in rules.triggered()} == {('moved_into', ally), ('moved_into', hero)}
    # A zone the rules do not let move stays where it is, except for the GM.
    rules.moves = None
    other = cast_cloud(live, hero, 14, 2)
    post(live, f'zones/{other["id"][5:]}/move', {'operation_id': str(uuid4()), 'template': {'shape': 'sphere', 'origin': {'x': 15, 'y': 2}}},
         who='alice', status=409)
    post(live, f'zones/{other["id"][5:]}/move', {'operation_id': str(uuid4()), 'template': {'shape': 'sphere', 'origin': {'x': 15, 'y': 2}}})


def test_the_caster_or_the_gm_ends_a_zone(table):
    live, rules, _, (hero, dragon, ally) = table
    done = cast_cloud(live, hero)
    ident = done['id'][5:]
    end = {'operation_id': str(uuid4())}
    ended = post(live, f'zones/{ident}/end', end, who='alice')
    assert ended['status'] == 'ended' and ended['durable']['end_reason'] == 'manual'
    assert post(live, f'zones/{ident}/end', end, who='alice') == ended
    post(live, f'zones/{ident}/end', {'operation_id': str(uuid4())}, status=409)


def gas_trap(x=14, y=8, **extra):
    return {'placement_id': str(uuid4()), 'template': sphere(x, y, 5), 'label': 'Piège à gaz', 'hidden': True,
            'effect': {'triggers': ['enter'], 'save': {'ability': 'con', 'dc': 13}, 'condition': 'condition/poisoned'},
            'operation_id': str(uuid4()), **extra}


def test_a_hidden_gas_trap_is_never_sent_to_players_until_it_goes_off(table):
    """Critère 5, ZE-16, ZE-17 : piège posé par le MJ, invisible des joueurs (REST, WebSocket) jusqu'à son déclenchement."""
    live, rules, _, (hero, dragon, ally) = table
    trap = gas_trap()
    with socket(live, 'alice') as alice, socket(live, 'gm', view='tv') as tv, socket(live, 'gm') as gm:
        # The GM's live template and the rules' answer stay on GM screens.
        gm.send_json({'v': 1, 'type': 'zone.preview', 'request_id': str(uuid4()), 'payload': {'placement_id': trap['placement_id'],
                      'state': 'drag', 'hidden': True, 'template': {'geometry': 'radius', **sphere(14, 8, 5)}}})
        assert wait(gm, 'zone.preview')['payload']['placement_id'] == trap['placement_id']
        checked = post(live, 'zones/check', {k: v for k, v in trap.items() if k != 'operation_id'})
        assert checked['status'] == 'checked'
        zone = post(live, 'zones', trap, status=201)
        assert zone['status'] == 'active' and zone['durable']['visibility'] == 'hidden' and zone['durable']['armed'] is True
        assert wait(gm, 'zone.active')['payload']['id'] == zone['id']
        assert zones(live, 'alice') == [] and zones(live, 'alice', status='ended') == []
        assert [z['id'] for z in zones(live)] == [zone['id']]
        # Alice's hero walks next to the trap: nothing. Then into it: the trap goes off and is discovered.
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        before = []
        while (event := alice.receive_json())['type'] != 'pong':
            before.append(event)
        tv.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        while (event := tv.receive_json())['type'] != 'pong':
            before.append(event)
        assert zone['id'] not in json.dumps(before) and trap['placement_id'] not in json.dumps(before), [e for e in before if zone['id'] in json.dumps(e) or trap['placement_id'] in json.dumps(e)]
        assert 'Piège' not in json.dumps(before) and not any(e['type'].startswith('zone.') for e in before)
        move(live, hero, 14, 8, who='alice')
        [trigger] = rules.triggered()
        assert trigger == {'kind': 'apply_condition', 'target': hero, 'condition': 'condition/poisoned', 'label': 'Piège à gaz',
                           'check': {'test': 'saving_throw', 'ability': 'con', 'dc': 13}}
        revealed = wait(alice, 'zone.revealed')['payload']
        assert revealed['id'] == zone['id'] and revealed['durable']['revealed']['reason'] == 'triggered'
        assert 'effect' not in revealed['durable'] and 'hits' not in revealed['durable']  # the DC stays with the GM
        assert wait(alice, 'zone.triggered')['payload']['creature'] == hero
        assert conditions(live, hero, 'alice') == ['condition/poisoned']
    # Single use: the discovered trap stays on the map, disarmed.
    [shown] = zones(live, 'alice')
    assert shown['durable']['armed'] is False and shown['durable']['visibility'] == 'revealed'
    move(live, hero, 2, 3, who='alice')
    move(live, hero, 14, 8, who='alice')
    assert len(rules.triggered()) == 1


def test_the_gm_reveals_or_marks_a_hidden_zone_discovered(table):
    live, rules, _, (hero, dragon, ally) = table
    zone = post(live, 'zones', gas_trap(), status=201)
    ident = zone['id'][5:]
    reveal = {'operation_id': str(uuid4()), 'reason': 'discovered'}
    post(live, f'zones/{ident}/reveal', reveal, who='alice', status=403)
    post(live, f'zones/{ident}/end', {'operation_id': str(uuid4())}, who='alice', status=404)  # not even its existence
    with socket(live, 'alice') as alice:
        shown = post(live, f'zones/{ident}/reveal', reveal)
        assert shown['durable']['visibility'] == 'revealed' and shown['durable']['revealed']['reason'] == 'discovered'
        assert wait(alice, 'zone.revealed')['payload']['id'] == zone['id']
    assert post(live, f'zones/{ident}/reveal', reveal) == shown
    post(live, f'zones/{ident}/reveal', {'operation_id': str(uuid4())}, status=409)
    assert [z['id'] for z in zones(live, 'alice')] == [zone['id']]


def test_only_the_gm_hides_a_zone_or_sets_its_effect(table):
    live, rules, _, (hero, dragon, ally) = table
    post(live, 'zones', gas_trap(user=hero), who='alice', status=403)
    post(live, 'zones/check', {k: v for k, v in gas_trap().items() if k != 'operation_id'}, who='alice', status=403)
    visible = gas_trap(hidden=False, effect={'triggers': ['enter']})
    with socket(live, 'alice') as alice:
        zone = post(live, 'zones', visible, status=201)
        assert wait(alice, 'zone.active')['payload']['id'] == zone['id']
        # A zone without an effect is only signalled to the GM when a creature enters it.
        move(live, hero, 14, 8, who='alice')
        event = wait(alice, 'zone.triggered')['payload']
        assert event['outcome'] == 'manual' and event['creature'] == hero
    assert rules.triggered() == []
    with pytest.raises(Exception):
        post(live, 'zones', gas_trap(effect={'damage': [{'dice': '2d6', 'damage_type': 'poison'}], 'condition': 'condition/poisoned'}),
             status=201)


def test_a_hidden_spell_zone_stays_with_the_gm(table):
    """A lingering spell cast from a hidden token and hidden by the GM: no frame, list or event reaches the players."""
    live, rules, _, (hero, dragon, ally) = table
    submit = {'placement_id': str(uuid4()), 'user': dragon, 'spell': CLOUD, 'template': sphere(10, 8), 'hidden': True,
              'operation_id': str(uuid4())}
    with socket(live, 'alice') as alice:
        zone = post(live, 'zones', submit, status=201)
        done = post(live, f'zones/{zone["id"][5:]}/apply', operation(version(live)) | {'targets': []})
        assert done['status'] == 'active' and done['durable']['visibility'] == 'hidden'
        assert rules.requests[-1]['action']['kind'] == 'cast_spell'
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        seen = []
        while (event := alice.receive_json())['type'] != 'pong':
            seen.append(event)
        assert not any(e['type'].startswith('zone.') for e in seen) and zone['id'] not in json.dumps(seen)
    assert zones(live, 'alice') == []


def test_mcp_tools_let_the_ai_gm_place_correct_and_hide_zones(table):
    """ZE-18 : le MJ IA place une zone, lit les créatures touchées, corrige la liste et applique ; il pose un piège caché
    qu'un joueur ne voit pas par MCP, puis le révèle. Mêmes routes et mêmes droits que le MJ humain."""
    from tests.test_gm_views_v12 import tool
    live, rules, _, (hero, dragon, ally) = table
    sid = live.session_id
    catalog = tool(live, 'gm', 'zone_catalog', {'session_id': sid})['structuredContent']
    assert catalog['available'] and 'sphere' in catalog['shapes']
    placement = str(uuid4())
    breath = {'session_id': sid, 'placement_id': placement, 'template': sphere(3, 3, 10), 'user': dragon, 'label': 'Souffle'}
    checked = tool(live, 'gm', 'check_zone', breath)['structuredContent']
    assert ally in checked['touched'] and hero in checked['touched']
    placed = tool(live, 'gm', 'place_zone', breath | {'operation_id': str(uuid4())})['structuredContent']
    [pending] = tool(live, 'gm', 'list_zones', {'session_id': sid, 'status': 'pending'})['structuredContent']['items']
    assert pending['id'] == placed['id'] and set(pending['check']['touched']) >= {ally, hero}
    applied = tool(live, 'gm', 'apply_zone', {'session_id': sid, 'zone_id': placed['id'], 'operation_id': str(uuid4()),
                                             'expected_version': version(live), 'targets': [hero]})['structuredContent']
    assert applied['status'] == 'applied' and applied['targets'] == [hero]
    trap = {'session_id': sid, 'placement_id': str(uuid4()), 'operation_id': str(uuid4()), 'template': sphere(14, 8, 5),
            'label': 'Piège à gaz', 'hidden': True,
            'effect': {'save': {'ability': 'con', 'dc': 13}, 'condition': 'condition/poisoned'}}
    zone = tool(live, 'gm', 'place_zone', trap)['structuredContent']
    assert zone['status'] == 'active' and zone['durable']['visibility'] == 'hidden'
    assert tool(live, 'alice', 'list_zones', {'session_id': sid, 'status': 'active'})['structuredContent']['items'] == []
    assert tool(live, 'alice', 'place_zone', trap | {'operation_id': str(uuid4()), 'placement_id': str(uuid4())}).get('isError')
    assert tool(live, 'alice', 'reveal_zone', {'session_id': sid, 'zone_id': zone['id'], 'operation_id': str(uuid4())}).get('isError')
    shown = tool(live, 'gm', 'reveal_zone', {'session_id': sid, 'zone_id': zone['id'], 'operation_id': str(uuid4()),
                                            'reason': 'discovered'})['structuredContent']
    assert shown['durable']['visibility'] == 'revealed'
    assert [z['id'] for z in tool(live, 'alice', 'list_zones', {'session_id': sid, 'status': 'active'})['structuredContent']['items']] == [zone['id']]
    ended = tool(live, 'gm', 'end_zone', {'session_id': sid, 'zone_id': zone['id'], 'operation_id': str(uuid4())})['structuredContent']
    assert ended['status'] == 'ended'
    assert tool(live, 'gm', 'end_zone', {'session_id': sid, 'zone_id': 'nope', 'operation_id': str(uuid4())}).get('isError')


def test_the_tv_under_a_gm_login_never_lists_a_hidden_zone(table):
    """ZE-16 (revue) : la télé ouverte avec le compte du MJ demande la vue publique (`view=tv`)."""
    live, rules, _, (hero, dragon, ally) = table
    zone = post(live, 'zones', gas_trap(), status=201)
    response = live.client.get(path(live, 'zones'), headers=auth(live), params={'status': 'active', 'view': 'tv'})
    assert response.status_code == 200 and response.json()['items'] == []
    pending = live.client.get(path(live, 'zones'), headers=auth(live), params={'status': 'pending', 'view': 'tv'}).json()
    assert pending['items'] == [] and [z['id'] for z in zones(live)] == [zone['id']]


def test_moving_a_hidden_zone_keeps_its_frames_and_checks_with_the_gm(table):
    """ZE-16 (revue) : le pavé de déplacement reprend l'identifiant de placement ; ses images restent au MJ."""
    live, rules, _, (hero, dragon, ally) = table
    trap = gas_trap()
    zone = post(live, 'zones', trap, status=201)
    with socket(live, 'alice') as alice, socket(live, 'gm') as gm:
        gm.send_json({'v': 1, 'type': 'zone.preview', 'request_id': str(uuid4()), 'payload': {'placement_id': trap['placement_id'],
                      'state': 'drag', 'template': {'geometry': 'radius', **sphere(12, 6, 5)}}})
        assert wait(gm, 'zone.preview')['payload']['template']['origin'] == {'x': 12, 'y': 6}
        post(live, 'zones/check', {'placement_id': trap['placement_id'], 'template': sphere(12, 6, 5)})
        post(live, f'zones/{zone["id"][5:]}/move', {'operation_id': str(uuid4()), 'template': {'shape': 'sphere', 'origin': {'x': 12, 'y': 6}}})
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': str(uuid4()), 'payload': {}})
        seen = []
        while (event := alice.receive_json())['type'] != 'pong':
            seen.append(event)
        assert not any(e['type'].startswith('zone.') for e in seen), seen


def test_a_spell_zone_moves_without_casting_again(table):
    """ZE-15 (revue) : déplacer ne relance pas le sort ; la portée enregistrée au lancement suffit."""
    live, rules, _, (hero, dragon, ally) = table
    rules.moves = {'feet': 10, 'when': 'user_turn_start', 'direction': 'away_from_user'}
    done = cast_cloud(live, hero)
    before = len([r for r in rules.requests if r['action']['kind'] == 'cast_spell'])
    moved = post(live, f'zones/{done["id"][5:]}/move', {'operation_id': str(uuid4()),
                 'template': {'shape': 'sphere', 'origin': {'x': 11, 'y': 8}}}, who='alice')
    assert moved['template']['origin'] == {'x': 11, 'y': 8}
    assert len([r for r in rules.requests if r['action']['kind'] == 'cast_spell']) == before
    assert [r for r in rules.requests if r['action']['kind'] == 'area_of_effect'][-1]['action']['range_feet'] == 150


def test_casting_the_same_spell_again_ends_the_first_zone(table):
    live, rules, _, (hero, dragon, ally) = table
    first = cast_cloud(live, hero, 10, 8)
    second = cast_cloud(live, hero, 14, 2)
    assert [z['id'] for z in zones(live)] == [second['id']]
    [ended] = zones(live, status='ended')
    assert ended['id'] == first['id'] and ended['durable']['end_reason'] == 'concentration'


def test_a_turn_end_counts_in_the_turn_that_ends(table):
    live, rules, _, (hero, dragon, ally) = table
    rules.triggers = ['turn_end', 'moved_into']
    done = cast_cloud(live, hero, 3, 3)
    response = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(version(live)) | {'token_ids': [ally]})
    assert response.status_code == 200, response.text
    assert live.client.post(path(live, 'combat/next'), headers=auth(live), json=operation(version(live))).status_code == 200
    [active] = zones(live)
    assert active['durable']['hits'] == {ally: f'1:{ally}'}  # the turn of round 1 that ended, not round 2's
    assert active['id'] == done['id']


def test_a_lingering_zone_from_a_hidden_token_is_drawn_without_naming_it(table):
    live, rules, _, (hero, dragon, ally) = table
    submit = {'placement_id': str(uuid4()), 'user': dragon, 'spell': CLOUD, 'template': sphere(10, 8), 'operation_id': str(uuid4())}
    zone = post(live, 'zones', submit, status=201)
    post(live, f'zones/{zone["id"][5:]}/apply', operation(version(live)) | {'targets': []})
    [shown] = zones(live, 'alice')
    assert shown['check']['cells'] and shown['user'] is None and dragon not in json.dumps(shown)


def test_the_host_journal_lists_the_zones_the_ai_gm_placed_and_ended(table):
    """CM-12 (recette Claude MJ, YVE-73) : les zones et pièges posés par le MJ IA, Claude compris, sont au journal de
    l'hôte, comme ses jets et ses effets de règles ; le piège caché y est marqué caché et n'atteint pas les joueurs."""
    from tests.test_console import ai_campaign, journal
    from tests.test_voice_private import gm_agents_token
    live, _, _, _ = table
    ai_campaign(live)
    live.tokens['ai'] = gm_agents_token(live)
    trap = post(live, 'zones', gas_trap(), who='ai', status=201)
    cloud = post(live, 'zones', {'placement_id': str(uuid4()), 'operation_id': str(uuid4()), 'template': sphere(6, 6, 10),
                                 'label': 'Nuage de goudron', 'effect': {'triggers': ['turn_start'],
                                 'save': {'ability': 'con', 'dc': 12}, 'condition': 'condition/poisoned'}}, who='ai', status=201)
    time.sleep(0.01)
    post(live, f"zones/{cloud['id'].removeprefix('zone/')}/end", {'operation_id': str(uuid4())}, who='ai')
    post(live, 'zones', gas_trap(x=2, y=2, label='Piège du MJ humain'), status=201)  # hors du journal du MJ IA
    items = [item for item in journal(live)['items'] if item['type'].startswith('zone.')]
    assert [(item['summary'], item['hidden'], item['actor']) for item in items] == [
        ('Zone d’effet terminée : Nuage de goudron', False, 'ai'), ('Zone d’effet posée : Nuage de goudron', False, 'ai'),
        ('Zone d’effet posée : Piège à gaz (cachée)', True, 'ai')]
    assert items[2]['detail']['zone_id'] == trap['id'] and items[2]['detail']['visibility'] == 'hidden'
    assert items[0]['at'] > items[1]['at']  # chaque geste à sa date
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).text
    assert 'Piège à gaz' not in events
