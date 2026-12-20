"""États sur les jetons : ce que les joueurs ne doivent jamais apprendre (ET-4, ET-9, ET-11), et le repli sans heure.

Le vrai rpg-rules liste dans `rules` les états qui ont joué sur un test d20, et nomme l'instance d'un état dans les
chemins `referral.missing`. Un état caché, ou porté par un jeton du seul MJ, n'en sort pas vers les joueurs.
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_conditions_durations import DurationRules, clock, step
from tests.test_conditions_rolls import RollRules, attack
from tests.test_conditions_tokens import ids, pose
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Sources, state
from tests.test_state import body


class CitingRules(RollRules):
    """Like the d20 kernel of rpg-rules: each spec and outcome cites its rules, condition ids included."""

    def __call__(self, request):
        response = super().__call__(request)
        payload = json.loads(request.content) if request.content else {}
        if (payload.get('action') or {}).get('kind') != 'attack_roll' or response.status_code != 200:
            return response
        data = response.json()
        for item in data['data'].get('rolls') or []:
            item['rules'] = ['rule/d20-test'] + item['advantage_sources'] + item['disadvantage_sources']
        for effect in data['data'].get('effects') or []:
            if effect.get('brick') == 'outcome.d20_test':
                effect['rules'] = ['rule/d20-test'] + effect.get('advantage_sources', []) + effect.get('disadvantage_sources', [])
        return httpx.Response(200, json=data)


def setup(live, rules):
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'][0]['rules'] = {'conditions': []}
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin',
                                       'name': {'en': 'Goblin', 'fr': 'Gobelin'}, 'x': 8, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return [t['id'] for t in command['state']['tokens']]


@pytest.mark.parametrize('dice', ['server', 'manual'])
def test_a_hidden_cause_is_not_named_in_the_rules_cited_to_the_player(live, dice):
    hero, dragon, goblin = setup(live, CitingRules())
    pose(live, target=goblin, condition='condition/invisible', visibility='hidden')
    result = attack(live, hero, goblin, dice=dice)
    assert 'invisible' not in json.dumps(result).lower() and 'rule/d20-test' in json.dumps(result)


def test_a_known_condition_on_a_gm_only_token_is_not_named_to_the_table(live):
    hero, dragon, goblin = setup(live, RollRules())
    pose(live, target=dragon, condition='condition/invisible', source=goblin)  # known, but the dragon is GM-only
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob)
        response = live.client.post(path(live, 'resolve'), headers=auth(live), json=operation(state(live)['version']) | {
            'action': {'kind': 'attack_roll', 'rollers': [{'creature': goblin, 'modifier': 3}], 'target': dragon, 'ac': 12},
            'lang': 'fr', 'visibility': 'public'})
        assert response.status_code == 200, response.text
        seen = until(bob, 'rules.resolved')
    assert 'invisible' not in json.dumps(seen).lower()


def test_without_the_rules_hour_no_timed_condition_ends_without_the_gm(live):
    """§7 : rpg-rules ne donne pas son heure ; l'état d'une heure n'est pas retiré d'office, le MJ est notifié."""
    hero, dragon, goblin = setup(live, DurationRules())
    pose(live, target=hero, condition='condition/invisible', source=hero, end_triggers=[{'brick': 'end.duration', 'seconds': 3600}])
    gateway = live.app.state.rooms.resolver.gateway
    original = gateway.seconds

    async def no_hour(edition, unit, rid):
        return None if unit == 'hour' else await original(edition, unit, rid)
    gateway.units.pop((None, 'hour'), None)
    gateway.seconds = no_hour
    result = clock(live, seconds=3600)
    assert ids(live, hero) == ['condition/invisible'] and [d['condition'] for d in result['due']] == ['condition/invisible']


def test_a_players_own_condition_keeps_its_name_when_an_unseen_creature_carries_it_too(live):
    """Un état sans source a pour clé son identifiant : la même clé sur un jeton du MJ ne masque pas celui du joueur."""
    hero, dragon, goblin = setup(live, RollRules())
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    assert attack(live, hero, goblin)['notices'][0]['message'].startswith('Désavantage appliqué : Poisoned ;')
    pose(live, target=dragon, condition='condition/poisoned')  # sourceless, on the GM-only dragon
    after = attack(live, hero, goblin)
    assert after['notices'][0]['message'].startswith('Désavantage appliqué : Poisoned ;') and 'hidden' not in json.dumps(after['rules'])


def test_a_hidden_condition_stays_secret_when_its_bare_key_is_known_on_another_creature(live):
    """La même clé sans source, connue sur le héros et cachée sur le gobelin : le secret suit le jeton (ET-11)."""
    hero, dragon, goblin = setup(live, DurationRules())
    start = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(state(live)['version']) | {'token_ids': [hero, goblin]})
    assert start.status_code == 200, start.text
    pose(live, target=hero, condition='condition/prone')  # known, no source: its key is the bare id
    pose(live, target=goblin, condition='condition/prone', visibility='hidden', end_triggers=[{'brick': 'end.rounds', 'count': 1}])
    pose(live, target=goblin, condition='condition/poisoned', visibility='hidden', end_triggers=[{'brick': 'end.duration', 'seconds': 60}])
    # The player's pose on the goblin: rpg-rules answers with the goblin's whole list, the hidden prone stays out.
    result = pose(live, 'alice', target=goblin, condition='condition/restrained', source=hero)
    assert 'condition/prone' not in [c.get('id') for c in (result.get('rules') or {}).get('conditions', {}).get(goblin, [])]
    assert 'condition/prone' not in ids(live, goblin, 'alice') and ids(live, hero, 'alice') == ['condition/prone']
    step(live); step(live)
    assert 'condition/prone' not in ids(live, goblin)
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    ended = [x for e in events if (e['payload'].get('change') or {}).get('type') == 'rules.turn' for x in e['payload']['change'].get('ended', [])]
    assert not any(x.get('creature') == goblin for x in ended)


def test_a_public_resolution_never_names_a_gm_only_target_to_the_table(live):
    """YVE-440: without walls, `rules.resolved` keeps no mention of a GM-only creature, not even in the action."""
    hero, dragon, goblin = setup(live, RollRules())
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob)
        response = live.client.post(path(live, 'resolve'), headers=auth(live), json=operation(state(live)['version']) | {
            'action': {'kind': 'attack_roll', 'rollers': [{'creature': goblin, 'modifier': 3}], 'target': dragon, 'ac': 12},
            'lang': 'fr', 'visibility': 'public'})
        assert response.status_code == 200, response.text
        seen = until(bob, 'rules.resolved')
    assert dragon not in json.dumps(seen), seen
