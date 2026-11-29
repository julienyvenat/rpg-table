"""États sur les jetons, lot 4 (ET-7 à ET-9) : rounds, concentration rompue, repos, durées en heures notifiées au MJ.

Le double de rpg-rules lit les déclencheurs de fin de chaque instance (`end_triggers`), comme le contrat : la table
ne connaît aucune durée (ET-0). Elle signale le temps et les événements, rpg-rules dit ce qui prend fin.
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation, owned
from tests.test_conditions_tokens import StateRules, change, ids, pose, token
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_rules_engine import Sources, state
from tests.test_state import body


class DurationRules(StateRules):
    """Durations, rests and concentration read from each instance's end triggers; an included condition can persist."""

    def __call__(self, request):
        payload = json.loads(request.content) if request.content else {}
        action = payload.get('action') or {}
        kind = action.get('kind')
        timed = kind == 'apply_condition' and action.get('end_triggers')
        event = (action.get('event') or {}).get('type') if kind == 'condition_event' else None
        if self.down or request.method == 'GET' or not (timed or kind == 'expire_conditions' or event in ('rest', 'concentration_ended')):
            return super().__call__(request)
        self.requests.append(payload)
        context = payload['context']
        clock = context['clock_seconds']
        records = {c['id']: [dict(x) for x in c['conditions']] for c in context['creatures']}
        effects, changed = [], set()

        def end(cid, record, reason):
            records[cid].remove(record)
            changed.add(cid)
            effects.append({'brick': 'effect.remove_condition', 'creature': cid, 'condition': record['id'],
                            'instance': record['instance'], 'reason': reason})
            for child in [r for r in records[cid] if r.get('parent') == record['instance']]:
                records[cid].remove(child)
                effects.append({'brick': 'effect.remove_condition', 'creature': cid, 'condition': child['id'],
                                'instance': child['instance'], 'reason': 'parent_ended'})
                if (self.definitions.get(record['id']) or {}).get('persists'):
                    alone = dict(child, parent=None, instance=child['id'] + '@' + str(child.get('source')))
                    records[cid].append(alone)
                    effects.append({'brick': 'effect.apply_condition', 'creature': cid, 'condition': alone['id'],
                                    'instance': alone['instance'], 'persisted_from': record['instance']})

        if timed:
            target, cid, source, triggers = action['target'], action['condition'], action.get('source'), action['end_triggers']
            span = next((t.get('seconds') or 6 * t.get('count', 0) for t in triggers if t['brick'] in ('end.duration', 'end.rounds')), None)
            key = cid + ('@' + source if source else '')
            added = [{'id': cid, 'instance': key, 'source': source, 'parent': None, 'applied_at': clock,
                      'applied_round': context.get('round'), 'applied_turn': context.get('turn'),
                      'expires_at': clock + span if span else None, 'end_triggers': triggers}]
            added += [{'id': child, 'instance': key + '>' + child, 'source': source, 'parent': key, 'applied_at': clock,
                       'expires_at': None, 'end_triggers': []} for child in self.definitions[cid]['includes']]
            records[target] = [r for r in records[target] if r['instance'] not in {a['instance'] for a in added}] + added
            changed.add(target)
            effects += [{'brick': 'effect.apply_condition', 'creature': target, 'condition': a['id'], **a} for a in added]
        elif kind == 'expire_conditions':
            for cid in records:
                for record in list(records[cid]):
                    if record in records[cid] and record.get('expires_at') is not None and record['expires_at'] <= clock:
                        end(cid, record, 'expired')
        else:
            happened = action['event']
            for cid in records:
                for record in list(records[cid]):
                    for trigger in record.get('end_triggers', []):
                        rest = trigger['brick'] == 'end.rest' and event == 'rest' and (trigger['rest'] == 'short' or happened['rest'] == 'long')
                        broken = (trigger['brick'] == 'end.concentration' and event == 'concentration_ended'
                                  and record.get('source') == happened['creature'])
                        if (rest or broken) and record in records[cid]:
                            end(cid, record, 'rest' if rest else 'concentration_ended')
        envelope = {'contract_version': '1', 'catalog': {'version': '9.9.9', 'sha256': 'c' * 64}, 'request_digest': 'd' * 64,
                    'action': {'kind': kind, 'label': action.get('label')}}
        data = {'outcome': 'effects', 'effects': effects, 'conditions': {cid: records[cid] for cid in changed}}
        return httpx.Response(200, json={'data': envelope | data})


@pytest.fixture
def table(live):
    rules = DurationRules()
    rules.definitions['condition/unconscious']['persists'] = True
    live.app.state.rooms.sources = Sources(rules)
    command = body()
    command['state']['tokens'][0]['source_ref'] = owned(live)
    command['state']['tokens'][0]['rules'] = {'conditions': [], 'concentrating_on': 'spell/hold-person'}
    command['state']['tokens'].append({'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin',
                                       'name': {'en': 'Goblin', 'fr': 'Gobelin'}, 'x': 8, 'y': 3, 'visibility': 'public'})
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    return live, rules, [t['id'] for t in command['state']['tokens']]


def clock(live, **command):
    response = live.client.post(path(live, 'clock'), headers=auth(live), json=operation(state(live)['version']) | command)
    assert response.status_code == 200, response.text
    return response.json()


def step(live):
    response = live.client.post(path(live, 'combat/next'), headers=auth(live), json=operation(state(live)['version']))
    assert response.status_code == 200, response.text


def test_a_condition_in_rounds_ends_at_the_right_round(table):
    """Acceptation 3 : posé au round 1 pour un round, l'état reste pendant le round et disparaît au début du round 2."""
    live, rules, (hero, dragon, goblin) = table
    start = live.client.post(path(live, 'combat/start'), headers=auth(live), json=operation(state(live)['version']) | {'token_ids': [hero, goblin]})
    assert start.status_code == 200, start.text
    pose(live, 'alice', target=goblin, condition='condition/restrained', source=hero)
    pose(live, target=goblin, condition='condition/poisoned', source=hero, end_triggers=[{'brick': 'end.rounds', 'count': 1}])
    first = state(live)['combat']['active_token_id']
    step(live)
    assert state(live)['combat']['round'] == 1 and 'condition/poisoned' in ids(live, goblin)
    step(live)
    assert state(live)['combat']['round'] == 2 and state(live)['combat']['active_token_id'] == first
    assert ids(live, goblin) == ids(live, goblin, 'alice') == ['condition/restrained']
    ended = next(e for e in reversed(live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items'])
                 if (e['payload'].get('change') or {}).get('type') == 'rules.turn')
    assert [e['condition'] for e in ended['payload']['change']['ended']] == ['condition/poisoned']


def test_broken_concentration_ends_what_depends_on_it(table):
    """Acceptation 3 : une concentration rompue retire ses effets, ceux des autres lanceurs restent."""
    live, rules, (hero, dragon, goblin) = table
    tied = [{'brick': 'end.concentration', 'creature': 'source'}]
    pose(live, target=goblin, condition='condition/paralyzed', source=hero, end_triggers=tied)
    pose(live, target=goblin, condition='condition/poisoned', source=dragon, end_triggers=tied, visibility='hidden')
    denied = live.client.post(path(live, 'concentration/end'), headers=auth(live, 'bob'),
                              json=operation(state(live)['version']) | {'token_id': hero})
    assert denied.status_code == 403
    broken = live.client.post(path(live, 'concentration/end'), headers=auth(live, 'alice'),
                              json=operation(state(live)['version']) | {'token_id': hero})
    assert broken.status_code == 200, broken.text
    assert rules.requests[-1]['action']['event'] == {'type': 'concentration_ended', 'creature': hero}
    assert ids(live, goblin) == ['condition/poisoned'] and ids(live, goblin, 'alice') == []
    assert token(live, hero)['rules']['concentrating_on'] is None
    assert {'brick': 'concentration_ended', 'creature': hero} in broken.json()['applied']
    assert 'poisoned' not in broken.text  # the hidden condition of another caster is not named to the player
    # The GM breaks the dragon's concentration (a GM-only caster can be ended by the GM only).
    assert live.client.post(path(live, 'concentration/end'), headers=auth(live),
                            json=operation(state(live)['version']) | {'token_id': dragon}).status_code == 200
    assert ids(live, goblin) == []


def test_a_rest_ends_the_conditions_that_depend_on_it(table):
    """Acceptation 4 : un repos court retire ce qui finit au repos court, un repos long le reste."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/poisoned', source=goblin, end_triggers=[{'brick': 'end.rest', 'rest': 'long'}])
    pose(live, target=hero, condition='condition/prone', source=goblin, end_triggers=[{'brick': 'end.rest', 'rest': 'short'}])
    pose(live, target=goblin, condition='condition/restrained', source=hero)
    short = clock(live, rest='short', seconds=0)
    assert [e['condition'] for e in short['ended']] == ['condition/prone']
    assert ids(live, hero) == ['condition/poisoned']
    long = clock(live, rest='long', seconds=0)
    assert [e['condition'] for e in long['ended']] == ['condition/poisoned']
    assert ids(live, hero) == [] and ids(live, goblin) == ['condition/restrained']


def test_an_hour_long_duration_is_notified_to_the_gm_who_decides(table):
    """Acceptation 4 et ET-9 : la durée en heures écoulée n'est pas retirée d'office ; le MJ est notifié, le joueur non."""
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=hero, condition='condition/invisible', source=hero, end_triggers=[{'brick': 'end.duration', 'seconds': 3600}])
    pose(live, target=goblin, condition='condition/unconscious', source=dragon, visibility='hidden',
         end_triggers=[{'brick': 'end.duration', 'seconds': 7200}])
    pose(live, target=goblin, condition='condition/restrained', source=hero, end_triggers=[{'brick': 'end.duration', 'seconds': 60}])
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm, \
            live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(gm); resume(alice)
        first = clock(live, seconds=3600)
        notice = until(gm, 'conditions.due')
        assert [e['condition'] for e in first['expired']] == ['condition/restrained']  # a minute ends on its own
        assert [d['instance'] for d in first['due']] == ['condition/invisible@' + hero] == [d['instance'] for d in notice['payload']['items']]
        assert notice['visibility'] == 'gm' and notice['payload']['clock'] == 3600
        seen = until(alice, 'state.updated')
        assert 'conditions.due' not in json.dumps(seen) and '"due"' not in json.dumps(seen)
    assert ids(live, hero) == ids(live, hero, 'alice') == ['condition/invisible']
    assert token(live, hero)['rules']['condition_meta']['condition/invisible@' + hero]['due'] == 3600
    assert 'due' not in token(live, hero, 'alice')['rules']['condition_meta']['condition/invisible@' + hero]
    # Later: the goblin's two-hour condition is due; its included prone does not persist alone; no second notice.
    second = clock(live, seconds=3600)
    assert [d['instance'] for d in second['due']] == ['condition/unconscious@' + dragon] and second['due'][0]['hidden'] is True
    assert ids(live, goblin) == ['condition/unconscious', 'condition/prone'] and ids(live, goblin, 'alice') == []
    listed = live.client.get(path(live, 'conditions/due'), headers=auth(live)).json()
    assert {d['instance'] for d in listed['items']} == {'condition/invisible@' + hero, 'condition/unconscious@' + dragon}
    assert live.client.get(path(live, 'conditions/due'), headers=auth(live, 'alice')).status_code == 403
    # The GM decides: the invisibility is removed, the goblin stays unconscious.
    change(live, 'remove', token_id=hero, instance='condition/invisible@' + hero)
    assert ids(live, hero) == []
    listed = live.client.get(path(live, 'conditions/due'), headers=auth(live)).json()
    assert [d['instance'] for d in listed['items']] == ['condition/unconscious@' + dragon]


def test_mcp_tools_for_durations_and_concentration(table):
    from tests.test_gm_views_v12 import tool
    live, rules, (hero, dragon, goblin) = table
    pose(live, target=goblin, condition='condition/paralyzed', source=hero, end_triggers=[{'brick': 'end.concentration', 'creature': 'source'}])
    pose(live, target=goblin, condition='condition/poisoned', source=dragon, end_triggers=[{'brick': 'end.duration', 'seconds': 3600}])
    pose(live, target=dragon, condition='condition/invisible', source=dragon, end_triggers=[{'brick': 'end.duration', 'seconds': 3600}])
    notified = clock(live, seconds=3600)
    due = tool(live, 'gm', 'list_due_conditions', {'session_id': live.session_id})
    items = {d['condition']: d['hidden'] for d in due['structuredContent']['items']}
    # A known condition on a GM-only token is as secret as a hidden one: the AI GM never tells the players.
    assert not due.get('isError') and items == {'condition/poisoned': False, 'condition/invisible': True}
    assert {d['condition']: d['hidden'] for d in notified['due']} == items
    assert tool(live, 'alice', 'list_due_conditions', {'session_id': live.session_id}).get('isError')
    ended = tool(live, 'gm', 'end_concentration', {'session_id': live.session_id, 'operation_id': str(uuid4()),
                 'expected_version': state(live)['version'], 'token_id': hero})
    assert not ended.get('isError') and ids(live, goblin) == ['condition/poisoned']


def test_a_replayed_condition_command_answers_its_receipt_after_the_version_changed(table):
    """Un tour du MJ IA rejoué relit la version : même opération, même commande, même reçu, aucune seconde pose."""
    live, rules, (hero, dragon, goblin) = table
    for manual, condition, other in ((False, 'condition/restrained', 'condition/poisoned'), (True, 'condition/invisible', 'condition/prone')):
        rules.down = manual  # by rpg-rules, then by hand when it does not answer
        command = {'operation_id': str(uuid4()), 'target': goblin, 'condition': condition, 'source': hero} | ({'manual': True} if manual else {})
        first = live.client.post(path(live, 'conditions'), headers=auth(live), json=command | {'expected_version': state(live)['version']})
        assert first.status_code == 200, first.text
        pose(live, target=hero, condition=other, source=dragon, **({'manual': True} if manual else {}))  # someone else changed the table
        version = state(live)['version']
        again = live.client.post(path(live, 'conditions'), headers=auth(live), json=command | {'expected_version': version})
        assert again.status_code == 200 and again.json() == first.json() and state(live)['version'] == version
        changed = command | {'condition': other, 'expected_version': version}
        assert live.client.post(path(live, 'conditions'), headers=auth(live), json=changed).status_code == 409
        assert ids(live, goblin).count(condition) == 1
