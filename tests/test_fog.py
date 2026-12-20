"""Fog of war: hidden areas are an MJ command and creatures under them never reach players."""
from uuid import uuid4

from rpg_table.state import State, clip_fog, project_state
from tests.test_rooms import live, auth, path, resume, until
from tests.test_battlemap import operation, setup


def fog(*rects):
    return [{'x': x, 'y': y, 'w': w, 'h': h} for x, y, w, h in rects]


def test_projection_hides_creatures_under_fog_but_never_the_party():
    state = State.model_validate({'map': {'width': 10, 'height': 10}, 'fog': fog((3, 3, 2, 2)), 'tokens': [
        {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/lurker', 'name': {'en': 'LURKER'}, 'x': 4, 'y': 4, 'visibility': 'public'},
        {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:monster/big', 'name': {'en': 'EDGE'}, 'x': 1, 'y': 1, 'size': 3, 'visibility': 'public'},
        {'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/guard', 'name': {'en': 'GUARD'}, 'x': 5, 'y': 3, 'visibility': 'public'},
        {'id': 'token/' + str(uuid4()), 'source_ref': 'characters:character/hero', 'name': {'en': 'HERO'}, 'x': 3, 'y': 3, 'visibility': 'public'},
    ]}).model_dump(mode='json')
    player = project_state(state, 'player')
    names = {t['name']['en'] for t in player['tokens']}
    assert names == {'GUARD', 'HERO'}  # EDGE overlaps the fog through its size
    assert player['fog'] == state['fog']  # the overlay shape is shared, not what it hides
    assert len(project_state(state, 'gm')['tokens']) == 4


def test_a_condition_never_names_a_creature_the_player_does_not_see():
    """YVE-433: without walls too, a condition posed during a GM-only creature's turn (`applied_turn`), or by a creature
    under the fog (`source`), does not give its id away to players."""
    hidden, fogged, hero = ('token/' + str(uuid4()) for _ in range(3))
    state = State.model_validate({'map': {'width': 10, 'height': 10}, 'fog': fog((3, 3, 2, 2)), 'tokens': [
        {'id': hidden, 'source_ref': 'codex:npc/wrecker', 'name': {'en': 'WRECKER'}, 'x': 8, 'y': 8, 'visibility': 'gm'},
        {'id': fogged, 'source_ref': 'codex:npc/lurker', 'name': {'en': 'LURKER'}, 'x': 4, 'y': 4, 'visibility': 'public'},
        {'id': hero, 'source_ref': 'characters:character/hero', 'name': {'en': 'HERO'}, 'x': 1, 'y': 1, 'visibility': 'public'},
    ]}).model_dump(mode='json')
    instance = f'condition/poisoned@{fogged}'
    state['tokens'][2]['rules'] = {'conditions': [{'id': 'condition/poisoned', 'instance': instance, 'source': fogged,
        'applied_round': 1, 'applied_turn': hidden}], 'condition_meta': {instance: {'condition': 'condition/poisoned',
        'source': fogged, 'visibility': 'known'}}, 'hit_points': None, 'usages': {}, 'concentrating_on': None}
    player = project_state(state, 'player')
    assert hidden not in str(player) and fogged not in str(player)
    assert [c['id'] for c in player['tokens'][0]['rules']['conditions']] == ['condition/poisoned']  # the condition stays
    assert hidden in str(project_state(state, 'gm'))


def test_a_hidden_condition_stays_hidden_once_its_source_is_blanked():
    """Two poisonings that differ only by their GM-only sources: blanking the sources must not merge the hidden one
    with the known one (ET-11)."""
    first, second, hero = ('token/' + str(uuid4()) for _ in range(3))
    state = State.model_validate({'map': {'width': 10, 'height': 10}, 'tokens': [
        {'id': first, 'source_ref': 'codex:npc/wrecker', 'name': {'en': 'ONE'}, 'x': 8, 'y': 8, 'visibility': 'gm'},
        {'id': second, 'source_ref': 'codex:npc/wrecker', 'name': {'en': 'TWO'}, 'x': 9, 'y': 8, 'visibility': 'gm'},
        {'id': hero, 'source_ref': 'characters:character/hero', 'name': {'en': 'HERO'}, 'x': 1, 'y': 1, 'visibility': 'public'},
    ]}).model_dump(mode='json')
    conditions = [{'id': 'condition/poisoned', 'instance': f'condition/poisoned@{source}', 'source': source}
                  for source in (first, second)]
    state['tokens'][2]['rules'] = {'conditions': conditions, 'condition_meta': {c['instance']: {
        'condition': 'condition/poisoned', 'source': c['source'], 'visibility': visibility}
        for c, visibility in zip(conditions, ('hidden', 'known'))}, 'hit_points': None, 'usages': {}, 'concentrating_on': None}
    for role in ('player', 'tv'):
        rules = project_state(state, role)['tokens'][0]['rules']
        assert len(rules['conditions']) == 1 and len(rules['condition_meta']) == 1
        assert first not in str(rules) and second not in str(rules)


def test_fog_must_fit_the_map_and_is_clipped_when_the_map_shrinks():
    import pytest
    with pytest.raises(ValueError):
        State.model_validate({'map': {'width': 5, 'height': 5}, 'fog': fog((4, 4, 2, 1))})
    assert clip_fog(fog((2, 2, 6, 6), (9, 0, 1, 1)), 5, 4)['hidden'] == fog((2, 2, 3, 2))  # the NAS list is now fog.hidden


def test_gm_only_fog_command_hides_creatures_and_retries(live):
    setup(live)
    create = operation(2) | {'source_ref': 'codex:npc/tavern-keeper', 'name': {'en': 'Keeper'}, 'x': 6, 'y': 6, 'visibility': 'public',
                             'identified': True}
    assert live.client.post(path(live, 'tokens'), headers=auth(live), json=create).status_code == 200
    snapshot = live.client.get(path(live, 'state'), headers=auth(live)).json()
    keeper = next(t for t in snapshot['tokens'] if t['source_ref'] == 'codex:npc/tavern-keeper')
    hero = next(t for t in snapshot['tokens'] if t['source_ref'].startswith('characters:'))
    route = path(live, 'fog')
    command = operation(snapshot['version']) | {'fog': fog((keeper['x'], keeper['y'], 1, 1), (hero['x'], hero['y'], 1, 1))}
    assert live.client.put(route, headers=auth(live, 'alice'), json=command).status_code == 403
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice); until(alice, 'presence.updated')
        response = live.client.put(route, headers=auth(live), json=command)
        assert response.status_code == 200, response.text
        event = until(alice, 'state.updated')
        assert 'tavern-keeper' not in str(event['payload']['state']['tokens'])
        assert hero['id'] in str(event['payload']['state']['tokens'])  # the party is never hidden
        assert event['payload']['state']['fog']['hidden'] == command['fog']
    assert live.client.put(route, headers=auth(live), json=command).json() == response.json()
    player = live.client.get(path(live, 'state'), headers=auth(live, 'alice')).json()
    assert all(t['source_ref'] != 'codex:npc/tavern-keeper' for t in player['tokens'])
    gm = live.client.get(path(live, 'state'), headers=auth(live)).json()
    assert any(t['source_ref'] == 'codex:npc/tavern-keeper' for t in gm['tokens'])
    # Out of the map or too many areas: refused without a new version.
    too_wide = operation(gm['version']) | {'fog': fog((19, 0, 2, 1))}
    assert live.client.put(route, headers=auth(live), json=too_wide).status_code == 422
    many = operation(gm['version']) | {'fog': fog(*[(0, 0, 1, 1)] * 101)}
    assert live.client.put(route, headers=auth(live), json=many).status_code == 422
    # A map change keeps the fog, trimmed to the new size.
    resize = operation(gm['version']) | {'map': gm['map'] | {'width': 20, 'height': 12}}
    assert live.client.patch(path(live, 'map'), headers=auth(live), json=resize).status_code == 200
    assert live.client.get(path(live, 'state'), headers=auth(live)).json()['fog']['hidden'] == command['fog']
    # Revealing everything brings the creature back.
    reveal = operation(gm['version'] + 1) | {'fog': []}
    assert live.client.put(route, headers=auth(live), json=reveal).status_code == 200
    player = live.client.get(path(live, 'state'), headers=auth(live, 'alice')).json()
    assert any(t['source_ref'] == 'codex:npc/tavern-keeper' for t in player['tokens'])


def test_fog_update_over_websocket_is_reserved_to_the_gm(live):
    setup(live)
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    payload = operation(version) | {'fog': fog((0, 0, 3, 3))}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        resume(alice)
        alice.send_json({'v': 1, 'type': 'fog.update', 'request_id': str(uuid4()), 'payload': payload})
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        resume(gm)
        gm.send_json({'v': 1, 'type': 'fog.update', 'request_id': str(uuid4()), 'payload': payload})
        assert until(gm, 'ack')['payload']['version'] == version + 1
    assert live.client.get(path(live, 'state'), headers=auth(live)).json()['fog']['hidden'] == payload['fog']


def test_a_rules_change_never_names_a_creature_the_player_does_not_see():
    """YVE-440: without walls, the `change` of a state update (`conditions.changed`, `conditions.revealed`) does not give
    away the id of a GM-only creature or of one under the fog, to players and the TV."""
    from rpg_table.state import audience_event
    hidden, fogged, hero = ('token/' + str(uuid4()) for _ in range(3))
    state = State.model_validate({'map': {'width': 10, 'height': 10}, 'fog': fog((3, 3, 2, 2)), 'tokens': [
        {'id': hidden, 'source_ref': 'codex:npc/wrecker', 'name': {'en': 'WRECKER'}, 'x': 8, 'y': 8, 'visibility': 'gm'},
        {'id': fogged, 'source_ref': 'codex:npc/lurker', 'name': {'en': 'LURKER'}, 'x': 4, 'y': 4, 'visibility': 'public'},
        {'id': hero, 'source_ref': 'characters:character/hero', 'name': {'en': 'HERO'}, 'x': 1, 'y': 1, 'visibility': 'public'},
    ]}).model_dump(mode='json')
    changes = [{'type': 'conditions.changed', 'token_id': hidden, 'posed': 'condition/poisoned', 'hidden': False},
               {'type': 'conditions.changed', 'token_id': hero, 'posed': f'condition/poisoned@{fogged}', 'hidden': False},
               {'type': 'conditions.revealed', 'token_id': fogged, 'instance': 'condition/poisoned'},
               {'type': 'conditions.changed', 'token_id': hero, 'removed': f'condition/poisoned@{hidden}', 'hidden': False}]
    for change in changes:
        event = {'v': 1, 'type': 'state.updated', 'visibility': 'public', 'payload': {'state': state, 'change': change}}
        for role in ('player', 'tv'):
            shown = audience_event(event, role)['payload']['change']
            assert hidden not in str(shown) and fogged not in str(shown), (role, change)
            assert shown['type'] == change['type']
        assert audience_event(event, 'gm')['payload']['change'] == change
    kept = {'type': 'conditions.changed', 'token_id': hero, 'posed': 'condition/poisoned', 'hidden': False}
    event = {'v': 1, 'type': 'state.updated', 'visibility': 'public', 'payload': {'state': state, 'change': kept}}
    assert audience_event(event, 'player')['payload']['change'] == kept  # a visible creature is still named
