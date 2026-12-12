"""Light, darkvision and ambiance by role (CDC Murs, portes, vision et éclairage, lot 4, MV-14 to MV-17, §13).

Corridor 20 x 3 closed at x = 19 by a wall: Alice at (1, 1), a goblin at (4, 1), an orc at (14, 1), Bob at (16, 1). Lighting is
on as soon as the map has lights or an ambiance; the players never receive the lights, the senses nor the ambiance
setting, only what their characters perceive."""
from uuid import uuid4

from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, until  # noqa: F401
from tests.test_vision_roles import character, names, state, token

WALLS = [{'id': 'end', 'kind': 'wall', 'c': [.95, 0, .95, 1]}]
TORCH = {'bright': 20, 'dim': 40}


def scene(live, clock=0, **alice):
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', 1, 1, **alice),
        'bob': token(character(live, 'bob'), 'BOB_HERO', 16, 1),
        'goblin': token('codex:npc/goblin', 'NEAR_GOBLIN', 4, 1, identified=True),
        'orc': token('codex:npc/orc', 'FAR_ORC', 14, 1, identified=True),
    }
    body = {'map': {'width': 20, 'height': 3}, 'tokens': list(tokens.values()), 'phase': 'narrative',
            'clock': {'seconds': clock, 'visible': True}}
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(1) | {'state': body})
    assert response.status_code == 200, response.text
    return {key: value['id'] for key, value in tokens.items()}


def walls(live, lights=None):
    body = {'walls': WALLS} | ({'lights': lights} if lights is not None else {})
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | body)
    assert response.status_code == 200, response.text


def version(live):
    return state(live, 'gm')['version']


def ambiance(live, value, who='gm'):
    return live.client.post(path(live, 'ambiance'), headers=auth(live, who), json=operation(version(live)) | {'ambiance': value})


def toggle(live, who='gm', **body):
    return live.client.post(path(live, 'lights/toggle'), headers=auth(live, who), json=operation(version(live)) | body)


def patch(live, ident, **body):
    response = live.client.patch(path(live, 'tokens/' + ident[6:]), headers=auth(live), json=operation(version(live)) | body)
    assert response.status_code == 200, response.text


def perception(snapshot, name):
    return next((t.get('perception') for t in snapshot['tokens'] if t['name'].get('en') == name
                 or t['id'] == name), None)


def test_without_darkvision_a_character_in_the_dark_sees_only_its_light(live):
    ids = scene(live)
    walls(live)
    assert ambiance(live, 'underground').status_code == 200
    alice = state(live, 'alice')
    assert names(alice) == {'ALICE_HERO', 'BOB_HERO'} and alice['vision']['cells'][20 + 2] != '2'
    assert alice['vision']['ambiance'] == 'underground'
    patch(live, ids['alice'], light=TORCH)  # a torch: 20 ft bright, 40 ft dim
    alice = state(live, 'alice')
    assert perception(alice, 'NEAR_GOBLIN') == 'seen' and 'FAR_ORC' not in str(alice)
    assert alice['vision']['light'][20 + 1:20 + 10] == '222221111'


def test_with_darkvision_a_character_sees_within_its_range(live):
    ids = scene(live)
    walls(live)
    ambiance(live, 'night')
    patch(live, ids['alice'], senses={'darkvision_ft': 30})
    alice = state(live, 'alice')
    assert perception(alice, 'NEAR_GOBLIN') == 'seen' and 'FAR_ORC' not in str(alice)
    assert alice['vision']['light'][20 + 4] == '1'  # darkness seen as dim light
    assert 'senses' not in str(alice) and 'darkvision' not in str(alice)
    assert state(live, 'gm')['tokens'][0]['senses'] == {'darkvision_ft': 30, 'passive_perception': None}


def test_in_dim_light_without_darkvision_a_creature_is_a_silhouette(live):
    ids = scene(live)
    walls(live)
    ambiance(live, 'dusk')
    alice = state(live, 'alice')
    goblin = next(t for t in alice['tokens'] if t['id'] == ids['goblin'])
    assert goblin['perception'] == 'spotted' and 'NEAR_GOBLIN' not in str(alice)
    patch(live, ids['alice'], senses={'darkvision_ft': 60})
    assert perception(state(live, 'alice'), 'NEAR_GOBLIN') == 'seen'


def test_ambiance_follows_the_clock_and_the_gm_can_force_it(live):
    scene(live, clock=12 * 3600)  # noon
    walls(live, lights=[])
    ambiance(live, 'clock')
    alice = state(live, 'alice')
    assert alice['vision']['ambiance'] == 'day' and perception(alice, 'FAR_ORC') == 'seen'
    assert ambiance(live, 'night').status_code == 200
    alice = state(live, 'alice')
    assert alice['vision']['ambiance'] == 'night' and 'FAR_ORC' not in str(alice)
    gm = state(live, 'gm')
    assert gm['vision']['ambiance'] == 'night' and gm['vision']['ambiance_setting'] == 'night'
    assert ambiance(live, 'night', who='alice').status_code == 403
    assert ambiance(live, None).status_code == 200  # lighting off: lit everywhere as before
    assert perception(state(live, 'alice'), 'FAR_ORC') == 'seen' and 'ambiance' not in state(live, 'alice')['vision']


def test_placed_lights_are_switched_by_the_gm_and_never_sent_to_players(live):
    scene(live)
    walls(live, lights=[{'id': 'brazier', 'x': .725, 'y': .5, 'bright': 10, 'dim': 20}])
    ambiance(live, 'night')
    alice = state(live, 'alice')
    assert perception(alice, 'FAR_ORC') == 'seen' and 'brazier' not in str(alice)  # lit from afar
    assert toggle(live, 'alice', light_id='brazier', on=False).status_code == 403
    assert toggle(live, light_id='brazier', on=False).status_code == 200
    assert 'FAR_ORC' not in str(state(live, 'alice'))
    assert toggle(live, light_id='nope', on=True).status_code == 404
    lights = live.client.get(path(live, 'walls'), headers=auth(live)).json()['lights']
    assert lights == [{'id': 'brazier', 'x': .725, 'y': .5, 'bright': 10.0, 'dim': 20.0, 'color': None, 'on': False}]


def test_players_switch_only_their_own_carried_light(live):
    ids = scene(live, light=TORCH)
    patch(live, ids['bob'], light=TORCH)
    walls(live)
    ambiance(live, 'underground')
    assert perception(state(live, 'alice'), 'NEAR_GOBLIN') == 'seen'
    assert toggle(live, 'alice', token_id=ids['bob'], on=False).status_code == 403
    assert toggle(live, 'alice', token_id=ids['goblin'], on=False).status_code in (403, 404)
    response = toggle(live, 'alice', token_id=ids['alice'], on=False)
    assert response.status_code == 200, response.text
    assert 'NEAR_GOBLIN' not in str(state(live, 'alice'))
    assert toggle(live, 'alice', token_id=ids['alice'], on=True).status_code == 200
    assert perception(state(live, 'alice'), 'NEAR_GOBLIN') == 'seen'


def test_the_tv_sees_the_party_lights(live):
    ids = scene(live)
    walls(live)
    ambiance(live, 'underground')
    patch(live, ids['bob'], light=TORCH)  # Bob's torch lights the far end of the corridor
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as tv_ws:
        tv_ws.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        tv = until(tv_ws, 'state.snapshot')['payload']
    assert perception(tv, 'FAR_ORC') == 'seen' and 'NEAR_GOBLIN' not in str(tv)
    # Alice, in the dark, also sees the orc lit from afar by Bob's torch, never the goblin next to her.
    alice = state(live, 'alice')
    assert perception(alice, 'FAR_ORC') == 'seen' and 'NEAR_GOBLIN' not in str(alice)


def test_senses_come_from_the_sheet_or_stat_block_when_a_token_is_placed_or_the_walls_loaded(live):
    """MV-15, MV-23: the table fills `senses` from rpg-characters (sheet) or rpg-rules (stat block); GM data only."""
    asked = []

    async def senses(token, context, rid):
        asked.append(token['source_ref'])
        return {'darkvision_ft': 60, 'passive_perception': 14} if token['source_ref'].startswith('characters:') else None
    live.app.state.rooms.resolver.senses = senses
    ids = scene(live)  # placed by a full state: no senses yet
    walls(live)
    gm = {t['id']: t for t in state(live, 'gm')['tokens']}
    assert gm[ids['alice']]['senses'] == {'darkvision_ft': 60, 'passive_perception': 14}
    assert 'senses' not in gm[ids['goblin']]
    create = operation(version(live)) | {'source_ref': 'codex:npc/rat', 'name': {'en': 'RAT'}, 'x': 2, 'y': 2}
    response = live.client.post(path(live, 'tokens'), headers=auth(live), json=create)
    assert response.status_code == 200, response.text
    assert asked[-1] == 'codex:npc/rat'
    assert 'passive_perception' not in str(state(live, 'alice'))


def test_a_hidden_creature_light_neither_lights_the_map_nor_is_named_to_players(live):
    """Review of YVE-195: a GM-only creature carrying a torch would show where it stands, and its toggle would name it."""
    ids = scene(live)
    secret = token('codex:npc/cultist', 'GM_CULTIST', 9, 1, visibility='gm', light=TORCH)
    body = {'map': {'width': 20, 'height': 3}, 'phase': 'narrative', 'clock': {'seconds': 0, 'visible': True},
            'tokens': [t for t in state(live, 'gm')['tokens']] + [secret]}
    body['tokens'] = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in body['tokens']]
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(version(live)) | {'state': body})
    assert response.status_code == 200, response.text
    walls(live)
    ambiance(live, 'underground')
    assert set(state(live, 'alice')['vision']['light']) == {'0'} or state(live, 'alice')['vision']['light'][20 + 9] == '0'
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()),
                          'payload': {'after_seq': state(live, 'gm')['last_seq']}})
        until(socket, 'state.snapshot')
        assert toggle(live, token_id=secret['id'], on=False).status_code == 200
        event = until(socket, 'state.updated')
        assert secret['id'] not in str(event) and event['payload']['change'] == {'type': 'light.toggle', 'on': False}
    history = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()
    assert secret['id'] not in str(history) and 'GM_CULTIST' not in str(history)
    assert ids['alice']


def test_senses_set_to_null_are_read_again_from_the_sources(live):
    async def senses(token, context, rid):
        return {'darkvision_ft': 90}
    live.app.state.rooms.resolver.senses = senses
    ids = scene(live)
    patch(live, ids['goblin'], senses={'darkvision_ft': 10})
    patch(live, ids['goblin'], senses=None)
    gm = {t['id']: t for t in state(live, 'gm')['tokens']}
    assert gm[ids['goblin']]['senses'] == {'darkvision_ft': 90, 'passive_perception': None}
