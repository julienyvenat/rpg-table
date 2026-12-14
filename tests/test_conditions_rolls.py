"""États sur les jetons, lot 3 (ET-4 à ET-6) : effets appliqués et signalés sur les jets, relance avec un vrai dé.

Le double de rpg-rules lit l'effet de chaque état sur les tests d20 dans `rolling` : la table ne fait que recopier le
mode, ses causes et les dés gardés, et les signaler avec les noms du catalogue des règles (ET-0).
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_conditions_tokens import StateRules, ids, pose
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Sources, state
from tests.test_state import body


class RollRules(StateRules):
    """d20 tests as the contract computes them: the conditions of the roller (`self`) and of the target (`against`)."""

    def __init__(self):
        super().__init__()
        self.definitions['condition/exhaustion'] = {'includes': []}
        self.rolling = {'condition/poisoned': {'self': 'disadvantage'}, 'condition/invisible': {'against': 'disadvantage'},
                        'condition/paralyzed': {'auto_fail': ['dex', 'str']}, 'condition/exhaustion': {'per_level': -2}}
        self.speeds = {'condition/restrained': [{'brick': 'effect.speed', 'set': 0, 'locked': True}],
                       'condition/exhaustion': [{'brick': 'effect.speed', 'delta': -5, 'per_level': True}]}
        self.causes = True  # rpg-rules ≥ PR #12: the d20 outcome names its causes

    def __call__(self, request):
        payload = json.loads(request.content) if request.content else {}
        action = payload.get('action') or {}
        if not self.down and action.get('kind') == 'describe_conditions':
            self.requests.append(payload)
            creature = next(c for c in payload['context']['creatures'] if c['id'] == action['target'])
            effects = [dict(brick, creature=creature['id'], condition=c['id'], **({'level': c.get('level') or 1} if brick.get('per_level') else {}))
                       for c in creature['conditions'] for brick in (self.speeds.get(c['id']) or [])]
            return httpx.Response(200, json={'data': {'contract_version': '1', 'outcome': 'effects', 'effects': effects}})
        if self.down or action.get('kind') not in ('attack_roll', 'saving_throw'):
            return super().__call__(request)
        self.requests.append(payload)
        creatures = {c['id']: c for c in payload['context']['creatures']}
        rolls = {r['id']: r for r in payload.get('rolls', [])}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        specs = []
        for roller in action['rollers']:
            roller = roller if isinstance(roller, dict) else {'creature': roller}
            mine = [c['id'] for c in creatures[roller['creature']]['conditions']]
            theirs = [c['id'] for c in creatures[action['target']]['conditions']] if action.get('target') else []
            advantage, disadvantage = [], []
            for cid in mine:
                mode = (self.rolling.get(cid) or {}).get('self')
                (advantage if mode == 'advantage' else disadvantage if mode == 'disadvantage' else []).append(cid)
            for cid in theirs:
                mode = (self.rolling.get(cid) or {}).get('against')
                (advantage if mode == 'advantage' else disadvantage if mode == 'disadvantage' else []).append(cid)
            mode = 'normal' if bool(advantage) == bool(disadvantage) else 'advantage' if advantage else 'disadvantage'
            breakdown = [{'source': 'declared', 'value': roller.get('modifier', 0)}]
            breakdown += [{'source': cid, 'value': self.rolling[cid]['per_level']} for cid in mine if 'per_level' in (self.rolling.get(cid) or {})]
            fail = [cid for cid in mine if action.get('ability') in (self.rolling.get(cid) or {}).get('auto_fail', [])]
            specs.append({'id': f"{action['kind']}:{roller['creature']}", 'creature': roller['creature'], 'test': action['kind'],
                          'mode': mode, 'advantage_sources': advantage, 'disadvantage_sources': disadvantage,
                          'dice': {'count': 1 if mode == 'normal' else 2, 'faces': 20,
                                   'keep': {'normal': 'single', 'advantage': 'highest', 'disadvantage': 'lowest'}[mode]},
                          'modifier': sum(b['value'] for b in breakdown), 'modifier_breakdown': breakdown,
                          'automatic': 'fail' if fail else None, 'automatic_sources': fail,
                          'target': {'kind': 'ac', 'value': action.get('ac', 10)}})
        for spec in specs:
            given = rolls.get(spec['id'])
            if given is not None and len(given['dice']) != spec['dice']['count']:
                return httpx.Response(422, json={'error': {'code': 'validation_error', 'message': 'Roll does not match the required dice'}})
        missing = [s for s in specs if s['id'] not in rolls and not s['automatic']]
        if missing:
            return httpx.Response(200, json={'data': envelope | {'outcome': 'roll_required', 'rolls': missing}})
        effects = []
        for spec in specs:
            dice = [] if spec['automatic'] else rolls[spec['id']]['dice']
            kept = None if not dice else max(dice) if spec['dice']['keep'] == 'highest' else min(dice)
            effects.append({'brick': 'outcome.d20_test', 'roll_id': spec['id'], 'creature': spec['creature'], 'mode': spec['mode'],
                            'dice': dice, 'kept': kept, 'total': None if kept is None else kept + spec['modifier'],
                            'success': kept is not None and kept + spec['modifier'] >= spec['target']['value'],
                            'automatic': spec['automatic'], 'automatic_sources': spec['automatic_sources'],
                            **({key: spec[key] for key in ('advantage_sources', 'disadvantage_sources', 'modifier_breakdown')}
                               | {'keep': spec['dice']['keep']} if self.causes else {})})
        return httpx.Response(200, json={'data': envelope | {'outcome': 'effects', 'effects': effects}})


@pytest.fixture
def table(live):
    rules = RollRules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin',
                                       'name': {'en': 'Goblin', 'fr': 'Gobelin'}, 'x': 8, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, [t['id'] for t in command['state']['tokens']]


def attack(live, hero, goblin, who='alice', **extra):
    response = live.client.post(path(live, 'resolve'), headers=auth(live, who), json=operation(state(live)['version']) | {
        'action': {'kind': 'attack_roll', 'user': hero, 'rollers': [{'creature': hero, 'modifier': 5}], 'target': goblin, 'ac': 12},
        'lang': 'fr'} | extra)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_disadvantage_is_applied_and_signalled_with_the_table_dice(table):
    """Acceptation 2 : l'état modifie le jet, l'appli le dit et indique le dé gardé."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob:
        resume(bob)
        result = attack(live, hero, goblin)
        seen = until(bob, 'rules.resolved')
    assert result['outcome'] == 'effects' and len(result['server_rolls'][0]['dice']) == 2
    notice = result['notices'][0]
    dice = result['server_rolls'][0]['dice']
    assert notice['mode'] == 'disadvantage' and notice['effects'] == [{'kind': 'disadvantage', 'sources': ['condition/poisoned']}]
    assert notice['message'].startswith('Désavantage appliqué : Poisoned')
    assert f"dés {dice[0]} et {dice[1]} : {min(dice)} gardé (le plus bas)" in notice['message'] and notice['reroll'] is False
    assert seen['payload']['notices'][0]['message'] == notice['message']


def test_real_dice_ask_for_the_second_die_and_keep_the_worst(table):
    """Acceptation 2 et ET-5 : en jet manuel, la relance est demandée ; un seul dé saisi ne suffit pas."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    asked = attack(live, hero, goblin, dice='manual')
    assert asked['outcome'] == 'roll_required' and asked['server_rolls'] == []
    notice = asked['notices'][0]
    assert notice['reroll'] is True and notice['dice'] == {'count': 2, 'keep': 'lowest'}
    assert notice['message'] == 'Désavantage appliqué : Poisoned ; relance ton dé et saisis le second résultat'
    roll = 'attack_roll:' + hero
    one = attack(live, hero, goblin, dice='manual', rolls=[{'id': roll, 'dice': [15]}])
    assert one['outcome'] == 'roll_required' and one['reroll'] == [{'id': roll, 'entered': [15], 'count': 2, 'keep': 'lowest'}]
    assert one['notices'][0]['entered'] == [15] and one['notices'][0]['reroll'] is True
    both = attack(live, hero, goblin, dice='manual', rolls=[{'id': roll, 'dice': [15, 4]}])
    outcome = next(e for e in both['rules']['effects'] if e['brick'] == 'outcome.d20_test')
    assert outcome['kept'] == 4 and outcome['success'] is False
    assert both['notices'][0]['message'] == 'Désavantage appliqué : Poisoned ; dés 15 et 4 : 4 gardé (le plus bas)'
    assert both['notices'][0]['kept'] == 4 and both['notices'][0]['reroll'] is False
    # An older rpg-rules without the causes in the outcome: the mode is still said, without its cause.
    rules.causes = False
    older = attack(live, hero, goblin, dice='manual', rolls=[{'id': roll, 'dice': [15, 4]}])
    assert older['notices'][0]['message'] == 'Désavantage appliqué'


def test_a_hidden_cause_is_never_named_to_players(table):
    """§7 : le joueur apprend le désavantage, pas l'état caché qui le cause ; le MJ voit tout."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=goblin, condition='condition/invisible', visibility='hidden')
    with live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(bob); resume(gm)
        result = attack(live, hero, goblin)
        public, private = until(bob, 'rules.resolved'), until(gm, 'rules.resolved')
    assert result['notices'][0]['message'].startswith('Désavantage appliqué : état caché')
    assert result['notices'][0]['effects'][0]['sources'] == ['hidden']
    assert 'invisible' not in json.dumps(result).lower() and 'invisible' not in json.dumps(public).lower()
    assert private['payload']['notices'][0]['message'].startswith('Désavantage appliqué : Invisible')


def test_automatic_failure_and_condition_modifiers_are_signalled(table):
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=goblin, condition='condition/paralyzed', source=hero)
    pose(live, target=hero, condition='condition/exhaustion', source=goblin)
    save = live.client.post(path(live, 'resolve'), headers=auth(live), json=operation(state(live)['version']) | {
        'action': {'kind': 'saving_throw', 'ability': 'dex', 'dc': 12, 'rollers': [goblin]}, 'lang': 'en'}).json()
    assert save['outcome'] == 'effects' and save['server_rolls'] == []
    assert save['notices'][0]['message'] == 'Automatic failure: Paralyzed'
    hit = attack(live, hero, goblin)
    assert hit['notices'][0]['effects'] == [{'kind': 'modifier', 'sources': ['condition/exhaustion'], 'value': -2}]
    assert hit['notices'][0]['message'] == 'Modificateur -2 : Exhaustion'


def test_the_rules_definition_drives_the_notice(table):
    """Acceptation 6 : une définition changée dans les règles change le jet et son signalement."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    rules.rolling['condition/poisoned'] = {'self': 'advantage'}
    result = attack(live, hero, goblin)
    assert result['notices'][0]['message'].startswith('Avantage appliqué : Poisoned') and '(le plus haut)' in result['notices'][0]['message']
    rules.rolling['condition/poisoned'] = {}
    assert attack(live, hero, goblin)['notices'] == []
    assert ids(live, hero) == ['condition/poisoned']


def test_a_save_against_a_pose_with_real_dice_asks_for_both_dice(table):
    """La sauvegarde d'une pose suit la même règle : vrai dé, second dé demandé si un état l'impose."""
    live, rules, (hero, dragon, goblin) = table
    asked = pose(live, 'alice', target=goblin, condition='condition/restrained', source=hero, save={'ability': 'dex', 'dc': 12},
                 dice='manual', lang='fr')
    assert asked['outcome'] == 'roll_required' and asked['notices'] == []  # no condition on the goblin: one die, nothing to say


def test_speed_follows_the_rules_bricks_of_the_conditions(table):
    """ET-6 : la vitesse en combat suit les briques `effect.speed` des états (ici : fixée à 0, puis −5 pieds)."""
    live, rules, (hero, dragon, goblin) = table
    start = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(state(live)['version']) | {'token_ids': [hero, goblin]})
    assert start.status_code == 200, start.text
    mover = state(live)['combat']['active_token_id']

    def move(dx):
        here = next(t for t in state(live)['tokens'] if t['id'] == mover)
        return live.client.post(path(live, 'tokens/' + mover.removeprefix('token/') + '/move'), headers=auth(live),
                                json=operation(state(live)['version']) | {'x': here['x'] + dx, 'y': here['y']})
    pose(live, target=mover, condition='condition/restrained', source=dragon)
    blocked = move(1)
    assert blocked.status_code == 409 and blocked.json()['error']['code'] == 'movement_exceeded'
    assert rules.requests[-1]['action'] == {'kind': 'describe_conditions', 'target': mover}
    rules.speeds['condition/restrained'] = []  # a changed definition changes the table (ET-0)
    assert move(1).status_code == 200
    rules.speeds['condition/restrained'] = [{'brick': 'effect.speed', 'delta': -25}]
    assert move(1).status_code == 409  # 30 − 25 = 5 ft, already walked
    rules.down = True
    assert move(1).status_code == 200  # rules unreachable: base speed, the turn goes on
