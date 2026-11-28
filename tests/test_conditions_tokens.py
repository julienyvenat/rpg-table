"""États sur les jetons, lot 2 (ET-1 à ET-3, ET-10 à ET-12) : pose, routine de règles, visibilité par rôle.

Le double de rpg-rules ne connaît que le contrat : il lit la définition de chaque état dans `definitions`, ce qui
montre que la table n'en code aucun (ET-0). Le parcours avec le vrai rpg-rules est dans test_conditions_tokens_real.py.
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Rules, Sources, state
from tests.test_state import body


class StateRules(Rules):
    """Conditions as the contract describes them: save first, one instance per source, included conditions."""

    def __init__(self):
        super().__init__()
        self.definitions = {'condition/restrained': {'includes': []}, 'condition/poisoned': {'includes': []},
                            'condition/unconscious': {'includes': ['condition/prone']}, 'condition/prone': {'includes': []},
                            'condition/invisible': {'includes': []}, 'condition/paralyzed': {'includes': [], 'repeat_save': True}}
        self.catalog_calls = 0

    def __call__(self, request):
        if request.method == 'GET' and request.url.path.endswith('/resolution/conditions'):
            self.catalog_calls += 1
            if self.down:
                raise httpx.ConnectError('down')
            items = [{'id': cid, 'name': cid.split('/')[-1].title(), 'text_md': 'Rule text of ' + cid, 'executable': True,
                      'effects': [{'brick': 'effect.roll_mode', 'description': 'Disadvantage on attack rolls'}], 'end_triggers': []}
                     for cid in self.definitions]
            return httpx.Response(200, json={'data': {'catalog': {'version': '9.9.9'}, 'conditions': items,
                                                      'abilities': [{'id': 'dex', 'name': 'Dexterity'}]}})
        payload = json.loads(request.content) if request.content else {}
        action = payload.get('action') or {}
        if not self.down and action.get('kind') == 'condition_event':
            return self.event(payload)
        if self.down or action.get('kind') not in ('apply_condition', 'remove_condition', 'attack_roll'):
            return super().__call__(request)
        self.requests.append(payload)
        context, rolls = payload['context'], {r['id']: r for r in payload.get('rolls', [])}
        creatures = {c['id']: c for c in context['creatures']}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': action['kind'], 'label': action.get('label')}}
        if action['kind'] == 'attack_roll':
            target = creatures[action['target']]
            sources = [c['id'] for c in target['conditions'] if c['id'] == 'condition/invisible']
            data = {'outcome': 'roll_required', 'rolls': [{'id': 'attack_roll:' + action['rollers'][0], 'creature': action['rollers'][0],
                    'mode': 'disadvantage' if sources else 'normal', 'disadvantage_sources': sources,
                    'dice': {'count': 2 if sources else 1, 'faces': 20, 'keep': 'lowest' if sources else 'single'}}]}
            return httpx.Response(200, json={'data': envelope | data})
        target, cid, source = action['target'], action['condition'], action.get('source')
        current = list(creatures[target]['conditions'])
        unknown = [c['id'] for c in current if c['id'] not in self.definitions]
        if unknown:
            data = {'outcome': 'gm_referral', 'referral': {'reason': 'condition_not_encoded', 'conditions': unknown,
                    'rules': [{'ref': c, 'title': c.split('/')[-1].upper(), 'text_md': 'Text of ' + c.split('/')[-1].upper()} for c in unknown]}}
        elif cid not in self.definitions:
            data = {'outcome': 'gm_referral', 'referral': {'reason': 'condition_not_encoded', 'conditions': [cid], 'rules': []}}
        elif action['kind'] == 'remove_condition':
            gone = [c['instance'] for c in current if c['id'] == cid and c.get('source') == source and not c.get('parent')]
            kept = [c for c in current if c['instance'] not in gone and c.get('parent') not in gone]
            data = {'outcome': 'effects', 'effects': [{'brick': 'effect.remove_condition', 'creature': target, 'condition': c['id'],
                    'instance': c['instance']} for c in current if c not in kept], 'conditions': {target: kept}}
        elif 'check' in action and 'saving_throw:' + target not in rolls:
            data = {'outcome': 'roll_required', 'rolls': [{'id': 'saving_throw:' + target, 'creature': target, 'test': 'saving_throw',
                    'ability': action['check']['ability'], 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}}]}
        else:
            effects = []
            if 'check' in action:
                die = rolls['saving_throw:' + target]['dice'][0]
                effects.append({'brick': 'outcome.d20_test', 'test': 'saving_throw', 'creature': target, 'dice': [die],
                                'success': die >= action['check']['dc']})
            if effects and effects[0]['success']:
                data = {'outcome': 'effects', 'effects': effects, 'conditions': {},
                        'notes': [{'code': 'saved', 'creature': target, 'condition': cid}]}
            else:
                key = cid + ('@' + source if source else '')
                added = [{'id': cid, 'instance': key, 'source': source, 'parent': None,
                          'applied_at': context['clock_seconds'], 'expires_at': None, 'end_triggers': []}]
                added += [{'id': child, 'instance': key + '>' + child, 'source': source, 'parent': key,
                           'applied_at': context['clock_seconds'], 'expires_at': None, 'end_triggers': []}
                          for child in self.definitions[cid]['includes']]
                kept = [c for c in current if c.get('instance') not in {a['instance'] for a in added}
                        and not (c['id'] == cid and c.get('source') == source and 'instance' not in c)]
                effects += [{'brick': 'effect.apply_condition', 'creature': target, 'condition': a['id'], **a} for a in added]
                data = {'outcome': 'effects', 'effects': effects, 'conditions': {target: kept + added}}
        return httpx.Response(200, json={'data': envelope | data})


    def event(self, payload):
        """Repeat saves (RM-8): a condition whose definition says so ends on a save at the end of its owner's turn."""
        self.requests.append(payload)
        action, rolls = payload['action'], {r['id']: r for r in payload.get('rolls', [])}
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': 'condition_event', 'label': None}}
        event, pending, effects, conditions = action['event'], [], [], {}
        for creature in payload['context']['creatures']:
            for c in creature['conditions']:
                if not (self.definitions.get(c['id']) or {}).get('repeat_save') or event != {'type': 'turn_end', 'creature': creature['id']}:
                    continue
                rid = f"repeat_save:{creature['id']}:{c['instance']}"
                if rid not in rolls:
                    pending.append({'id': rid, 'creature': creature['id'], 'test': 'saving_throw', 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}})
                else:
                    effects.append({'brick': 'outcome.d20_test', 'creature': creature['id'], 'roll_id': rid, 'success': True})
                    effects.append({'brick': 'effect.remove_condition', 'creature': creature['id'], 'condition': c['id'], 'instance': c['instance']})
                    conditions[creature['id']] = [x for x in creature['conditions'] if x is not c]
        data = ({'outcome': 'roll_required', 'rolls': pending} if pending
                else {'outcome': 'effects', 'effects': effects, 'conditions': conditions})
        return httpx.Response(200, json={'data': envelope | data})


@pytest.fixture
def table(live):
    rules = StateRules()
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin',
                                       'name': {'en': 'Goblin', 'fr': 'Gobelin'}, 'x': 8, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, [t['id'] for t in command['state']['tokens']]


def pose(live, who='gm', status=200, **command):
    response = live.client.post(path(live, 'conditions'), headers=auth(live, who),
                                json=operation(state(live)['version']) | command)
    assert response.status_code == status, response.text
    return response.json()


def change(live, route, who='gm', status=200, **command):
    response = live.client.post(path(live, 'conditions/' + route), headers=auth(live, who),
                                json=operation(state(live)['version']) | command)
    assert response.status_code == status, response.text
    return response.json()


def token(live, ident, who='gm'):
    return next((t for t in state(live, who)['tokens'] if t['id'] == ident), None)


def ids(live, ident, who='gm'):
    return [c['id'] for c in ((token(live, ident, who) or {}).get('rules') or {}).get('conditions', [])]


def test_a_player_pose_applies_or_not_by_the_rules_save(table):
    """Acceptation 1 : la sauvegarde calculée par les règles décide, sans IA ; la routine lance le dé de la table."""
    live, rules, (hero, dragon, goblin) = table
    saved = pose(live, 'alice', target=goblin, condition='condition/restrained', source=hero, label='Toile d’araignée',
                 save={'ability': 'dex', 'dc': 1})
    assert saved['outcome'] == 'effects' and saved['rules']['notes'][0]['code'] == 'saved'
    assert len(saved['server_rolls']) == 1 and ids(live, goblin) == []
    sent = rules.requests[-1]['action']
    assert sent == {'kind': 'apply_condition', 'target': goblin, 'condition': 'condition/restrained', 'label': 'Toile d’araignée',
                    'source': hero, 'check': {'test': 'saving_throw', 'ability': 'dex', 'dc': 1}}
    failed = pose(live, 'alice', target=goblin, condition='condition/restrained', source=hero, save={'ability': 'dex', 'dc': 30},
                  dice='manual', rolls=[{'id': 'saving_throw:' + goblin, 'dice': [1]}])
    assert failed['applied'] == [{'brick': 'conditions', 'creature': goblin}] and failed['server_rolls'] == []
    assert ids(live, goblin) == ids(live, goblin, 'bob') == ['condition/restrained']
    meta = token(live, goblin, 'bob')['rules']['condition_meta']['condition/restrained@' + hero]
    assert meta['visibility'] == 'known' and meta['posed_by'] == 'player' and meta['source'] == hero and 'manual' not in meta


def test_players_pose_only_from_their_own_character(table):
    live, rules, (hero, dragon, goblin) = table
    pose(live, 'alice', target=goblin, condition='condition/prone', status=403)  # no source
    pose(live, 'alice', target=goblin, condition='condition/prone', source=goblin, status=403)
    pose(live, 'bob', target=goblin, condition='condition/prone', source=hero, status=403)
    pose(live, 'alice', target=dragon, condition='condition/prone', source=hero, manual=True, status=403)
    change(live, 'reveal', 'alice', token_id=goblin, instance='condition/prone', status=403)


def test_a_hidden_condition_never_reaches_players_until_revealed(table):
    """Acceptation 5 et §7 : REST, WebSocket et réponses de règles filtrés par rôle."""
    live, rules, (hero, dragon, goblin) = table
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        pose(live, target=goblin, condition='condition/invisible', visibility='hidden')
        pose(live, target=goblin, condition='condition/unconscious', source=dragon, visibility='hidden')
        event = until(alice, 'state.updated')
        assert 'invisible' not in json.dumps(event) and 'unconscious' not in json.dumps(event)
    assert ids(live, goblin) == ['condition/invisible', 'condition/unconscious', 'condition/prone']
    assert ids(live, goblin, 'alice') == [] and token(live, goblin, 'alice')['rules']['condition_meta'] == {}
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()
    assert 'invisible' not in json.dumps(events) and 'unconscious' not in json.dumps(events)
    # The player's attack: disadvantage applies, its hidden cause is not named.
    attack = live.client.post(path(live, 'resolve'), headers=auth(live, 'alice'), json=operation(state(live)['version']) | {
        'action': {'kind': 'attack_roll', 'user': hero, 'rollers': [hero], 'target': goblin}, 'dice': 'manual'})
    assert attack.status_code == 200, attack.text
    roll = attack.json()['rules']['rolls'][0]
    assert roll['mode'] == 'disadvantage' and roll['disadvantage_sources'] == ['hidden']
    assert 'invisible' not in attack.text
    # The GM reveals the unconscious goblin: the included prone condition follows, invisible stays secret.
    gm_view = token(live, goblin)['rules']['condition_meta']
    revealed = change(live, 'reveal', token_id=goblin, instance='condition/unconscious@' + dragon)
    assert revealed['change']['type'] == 'conditions.revealed'
    assert ids(live, goblin, 'alice') == ['condition/unconscious', 'condition/prone']
    assert {m['visibility'] for k, m in token(live, goblin, 'alice')['rules']['condition_meta'].items()} == {'revealed'}
    assert gm_view['condition/invisible']['visibility'] == 'hidden' and gm_view['condition/invisible']['posed_by'] == 'gm'
    change(live, 'reveal', token_id=goblin, instance='condition/nope', status=404)


def test_an_announced_gm_pose_is_known_and_stacking_comes_from_the_rules(table):
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    pose(live, target=hero, condition='condition/poisoned', source=goblin)
    assert ids(live, hero, 'alice') == ['condition/poisoned']  # same source: one instance (ET-3, from the rules)
    pose(live, target=hero, condition='condition/poisoned', source=dragon, visibility='hidden')
    assert ids(live, hero) == ['condition/poisoned', 'condition/poisoned'] and ids(live, hero, 'alice') == ['condition/poisoned']


def test_the_rules_definition_drives_the_table(table):
    """Acceptation 6 : un état inconnu des règles est renvoyé au MJ ; une nouvelle définition change la pose."""
    live, rules, (hero, dragon, goblin) = table
    unknown = pose(live, target=goblin, condition='condition/blessed')
    assert unknown['outcome'] == 'gm_referral' and ids(live, goblin) == []
    assert live.client.get(path(live, 'referrals'), headers=auth(live)).json()['items'][0]['subject'] == 'condition/blessed'
    rules.definitions['condition/blessed'] = {'includes': ['condition/prone']}
    pose(live, target=goblin, condition='condition/blessed')
    assert ids(live, goblin) == ['condition/blessed', 'condition/prone']
    names = {c['id']: c['name'] for c in live.client.get(path(live, 'conditions/catalog'), headers=auth(live, 'alice')).json()['conditions']}
    assert names['condition/blessed'] == 'Blessed'
    catalog = live.client.get(path(live, 'conditions/catalog'), headers=auth(live, 'alice')).json()
    assert catalog['abilities'] == [{'id': 'dex', 'name': 'Dexterity'}] and catalog['round_seconds'] == 6


def test_rules_down_the_gm_decides_by_hand_and_the_turn_goes_on(table):
    """§7 : rpg-rules injoignable, renvoi au MJ, puis pose et retrait manuels ; rien n'est bloqué."""
    live, rules, (hero, dragon, goblin) = table
    rules.down = True
    down = pose(live, target=goblin, condition='condition/prone', source=hero)
    assert down['rules']['referral']['reason'] == 'rules_unavailable' and ids(live, goblin) == []
    catalog = live.client.get(path(live, 'conditions/catalog'), headers=auth(live)).json()
    assert catalog['available'] is False and catalog['conditions'] == []
    manual = pose(live, target=goblin, condition='condition/prone', source=hero, manual=True, visibility='hidden')
    assert manual['manual'] is True and manual['change']['posed'] == 'condition/prone#' + hero
    assert token(live, goblin)['rules']['conditions'] == [{'id': 'condition/prone', 'applied_at': 0, 'source': hero}]
    assert ids(live, goblin, 'alice') == []
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()
    assert 'condition/prone' not in json.dumps(events)
    # Back online, rpg-rules keys the manual record: the GM's hidden choice is kept on the new instance.
    rules.down = False
    pose(live, target=goblin, condition='condition/prone', source=hero, visibility='hidden')
    assert list(token(live, goblin)['rules']['condition_meta']) == ['condition/prone@' + hero]
    assert token(live, goblin)['rules']['condition_meta']['condition/prone@' + hero]['manual'] is True
    assert ids(live, goblin, 'alice') == []
    removed = change(live, 'remove', token_id=goblin, instance='condition/prone@' + hero)
    assert removed['outcome'] == 'effects' and ids(live, goblin) == []
    rules.down = True
    pose(live, target=goblin, condition='condition/prone', manual=True)
    change(live, 'remove', token_id=goblin, instance='condition/prone#', manual=True)
    assert ids(live, goblin) == [] and token(live, goblin)['rules']['condition_meta'] == {}
    change(live, 'remove', token_id=goblin, instance='condition/prone#', manual=True, status=404)


def test_mcp_tools_pose_and_reveal_through_the_same_authority(table):
    from tests.test_gm_views_v12 import tool
    live, rules, (hero, dragon, goblin) = table
    posed = tool(live, 'gm', 'pose_condition', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                 'expected_version': state(live)['version'], 'target': goblin, 'condition': 'condition/poisoned',
                 'visibility': 'hidden'})
    assert not posed.get('isError') and ids(live, goblin, 'alice') == []
    shown = tool(live, 'gm', 'reveal_condition', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                 'expected_version': state(live)['version'], 'token_id': goblin, 'instance': 'condition/poisoned'})
    assert not shown.get('isError') and ids(live, goblin, 'alice') == ['condition/poisoned']
    listed = tool(live, 'alice', 'list_conditions', {'session_id': live.session_id, 'lang': 'fr'})
    assert not listed.get('isError') and listed['structuredContent']['available'] is True


def test_review_fixes_keep_hidden_conditions_with_the_gm(table):
    """Revue indépendante : jets de sauvegarde répétés, changements d'état, états inclus, renvois, retries."""
    live, rules, (hero, dragon, goblin) = table
    # A hidden paralysis ending on a repeat save: the table's roll and the state change stay with the GM.
    pose(live, target=goblin, condition='condition/paralyzed', source=dragon, visibility='hidden')
    start = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(state(live)['version']) | {'token_ids': [hero, goblin]})
    assert start.status_code == 200, start.text
    for _ in range(3):
        if not ids(live, goblin):
            break
        assert live.client.post(path(live, 'combat/next'), headers=auth(live), json=operation(state(live)['version'])).status_code == 200
    assert ids(live, goblin) == []
    gm_rolls = live.client.get(path(live, 'rolls'), headers=auth(live)).json()
    assert 'paralyzed' in json.dumps(gm_rolls)
    for who in ('alice', 'bob'):
        seen = json.dumps(live.client.get(path(live, 'rolls'), headers=auth(live, who)).json())
        seen += json.dumps(live.client.get(path(live, 'events'), headers=auth(live, who)).json())
        assert 'paralyzed' not in seen and '"action_kind": "apply_condition"' not in seen
    # An included condition under a hidden parent cannot be revealed alone (its key names the parent).
    pose(live, target=goblin, condition='condition/unconscious', source=dragon, visibility='hidden')
    change(live, 'reveal', token_id=goblin, instance=f'condition/unconscious@{dragon}>condition/prone', status=409)
    # The player's own request is not redacted, even if the target secretly carries the same condition.
    pose(live, target=goblin, condition='condition/poisoned', source=dragon, visibility='hidden')
    saved = pose(live, 'alice', target=goblin, condition='condition/poisoned', source=hero, save={'ability': 'dex', 'dc': 1})
    assert saved['rules']['notes'] == [{'code': 'saved', 'creature': goblin, 'condition': 'condition/poisoned'}]
    # A retried removal answers with its receipt.
    removal = operation(state(live)['version']) | {'token_id': goblin, 'instance': 'condition/poisoned@' + dragon}
    first = live.client.post(path(live, 'conditions/remove'), headers=auth(live), json=removal)
    assert first.status_code == 200, first.text
    assert live.client.post(path(live, 'conditions/remove'), headers=auth(live), json=removal).json() == first.json()


def test_referral_texts_and_manual_collisions(table):
    live, rules, (hero, dragon, goblin) = table
    rules.down = True
    pose(live, target=goblin, condition='condition/cursed', manual=True, visibility='hidden')
    pose(live, target=hero, condition='condition/prone', manual=True)
    rules.down = False
    # rpg-rules cannot execute the hidden condition: its name and text never reach the player.
    answer = live.client.post(path(live, 'conditions'), headers=auth(live, 'alice'),
                              json=operation(state(live)['version']) | {'target': goblin, 'condition': 'condition/prone', 'source': hero})
    assert answer.status_code == 200 and answer.json()['outcome'] == 'gm_referral'
    assert 'CURSED' not in answer.text and 'cursed' not in answer.text
    # A manual pose of a condition already there replaces it: one record, so rpg-rules never sees a duplicate.
    pose(live, target=goblin, condition='condition/prone', source=hero)
    rules.down = True
    pose(live, target=goblin, condition='condition/prone', manual=True)
    assert ids(live, goblin).count('condition/prone') == 1


def test_players_cannot_hide_nor_tune_their_conditions(table):
    live, rules, (hero, dragon, goblin) = table
    pose(live, 'alice', target=goblin, condition='condition/prone', source=hero, visibility='hidden', status=403)
    pose(live, 'alice', target=goblin, condition='condition/prone', source=hero, level=6, status=403)
    pose(live, 'alice', target=goblin, condition='condition/prone', source=hero, end_triggers=[{'brick': 'end.rounds', 'count': 99}], status=403)


def test_manual_pose_keeps_other_sources_and_receipts_are_bound_to_removals(table):
    live, rules, (hero, dragon, goblin) = table
    pose(live, 'alice', target=goblin, condition='condition/poisoned', source=hero)
    rules.down = True
    pose(live, target=goblin, condition='condition/poisoned', source=dragon, manual=True)
    assert ids(live, goblin) == ['condition/poisoned', 'condition/poisoned']  # the rules' stacking by source is kept
    rules.down = False
    posed = operation(state(live)['version']) | {'target': goblin, 'condition': 'condition/prone'}
    assert live.client.post(path(live, 'conditions'), headers=auth(live), json=posed).status_code == 200
    reused = {'operation_id': posed['operation_id'], 'expected_version': state(live)['version'], 'token_id': goblin,
              'instance': 'condition/prone'}
    assert live.client.post(path(live, 'conditions/remove'), headers=auth(live), json=reused).status_code == 409
