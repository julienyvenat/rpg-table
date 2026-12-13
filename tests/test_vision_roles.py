"""Vision by role on a map with walls (CDC Murs, portes, vision et éclairage, lot 3, §13 tests par rôle).

Map 20 x 12 cut in two by a wall at x = 10 with a closed door: Alice stands on the left, Bob on the right. Nothing a
character does not see may reach its player, over REST, WebSocket or history; the TV gets the party; the GM all."""
import json
from uuid import uuid4

from sqlmodel import Session

from rpg_table.logging_utils import JOURNAL
from tests.test_rooms import live, auth, path, until
from tests.test_battlemap import operation


def character(live, who):
    from rpg_hub.core.campaigns import Membership
    user = {'alice': live.alice, 'bob': live.bob}[who]
    with Session(live.accounts.engine) as db:
        return db.get(Membership, (live.campaign.id, user.id)).character_ref


def token(source, name, x, y, visibility='public', **extra):
    return {'id': 'token/' + str(uuid4()), 'source_ref': source, 'name': {'en': name}, 'x': x, 'y': y,
            'visibility': visibility} | extra


WALLS = [
    {'id': 'north', 'kind': 'wall', 'c': [.5, 0, .5, 5 / 12]},
    {'id': 'secret-door', 'kind': 'door', 'c': [.5, 5 / 12, .5, 7 / 12], 'door': 'closed', 'secret': True, 'dc': 17},
    {'id': 'south', 'kind': 'wall', 'c': [.5, 7 / 12, .5, 1]},
]


def scene(live):
    """Alice (2, 3) left, Bob (15, 3) right; a goblin left, an orc and a lurker right, a GM-only dragon."""
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', 2, 3),
        'bob': token(character(live, 'bob'), 'BOB_HERO', 15, 3),
        'goblin': token('codex:npc/goblin', 'LEFT_GOBLIN', 4, 8, identified=True),
        'orc': token('codex:npc/orc', 'RIGHT_ORC', 17, 8, identified=True),
        'lurker': token('codex:npc/lurker', 'RIGHT_LURKER', 18, 10, identified=True),
        'dragon': token('codex:monster/dragon', 'GM_DRAGON', 6, 6, visibility='gm'),
    }
    state = {'map': {'width': 20, 'height': 12}, 'tokens': list(tokens.values()), 'phase': 'narrative',
             'elements': [{'id': 'element/' + str(uuid4()), 'kind': 'place', 'label': {'en': 'RIGHT_SHRINE'},
                           'x': 18, 'y': 1, 'visibility': 'public'}]}
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(1) | {'state': state})
    assert response.status_code == 200, response.text
    walls = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(2) | {'walls': WALLS})
    assert walls.status_code == 200, walls.text
    return {key: value['id'] for key, value in tokens.items()}


def state(live, who):
    response = live.client.get(path(live, 'state'), headers=auth(live, who))
    assert response.status_code == 200, response.text
    return response.json()


def names(snapshot):
    return {t['name'].get('en') for t in snapshot['tokens']}


def cell(snapshot, x, y):
    return snapshot['vision']['cells'][y * snapshot['map']['width'] + x]


def latest(socket, version):
    """The state.updated of this version, after the history replayed on resume."""
    for _ in range(40):
        event = socket.receive_json()
        if event['type'] == 'state.updated' and event['payload']['version'] == version:
            return event
    raise AssertionError('Expected version ' + str(version))


def move(live, ident, x, y, who='gm'):
    version = state(live, 'gm')['version']
    response = live.client.post(path(live, 'tokens/' + ident[6:] + '/move'), headers=auth(live, who),
                                json=operation(version) | {'x': x, 'y': y})
    assert response.status_code == 200, response.text


def put_walls(live, walls):
    version = state(live, 'gm')['version']
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version) | {'walls': walls})
    assert response.status_code == 200, response.text


def test_each_player_gets_only_what_their_character_sees(live):
    scene(live)
    alice, bob, gm = state(live, 'alice'), state(live, 'bob'), state(live, 'gm')
    assert names(alice) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN'}
    assert names(bob) == {'ALICE_HERO', 'BOB_HERO', 'RIGHT_ORC', 'RIGHT_LURKER'}
    assert names(gm) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN', 'RIGHT_ORC', 'RIGHT_LURKER', 'GM_DRAGON'}
    # Zone states for the renderer (MV-11, MV-13): one character per cell.
    assert len(alice['vision']['cells']) == 240 and set(alice['vision']['cells']) == {'0', '2'}
    assert cell(alice, 2, 3) == '2' and cell(alice, 15, 3) == '0'
    assert cell(bob, 2, 3) == '0' and cell(bob, 15, 3) == '2'
    assert next(t for t in alice['tokens'] if t['name']['en'] == 'LEFT_GOBLIN')['perception'] == 'seen'
    # The content of unexplored areas, walls, the secret door and its difficulty never leave the server.
    for secret in ('RIGHT_ORC', 'RIGHT_LURKER', 'RIGHT_SHRINE', 'GM_DRAGON', 'secret-door', 'north', '"dc"', 'walls'):
        assert secret not in str(alice).replace("'", '"'), secret
    assert 'RIGHT_SHRINE' in str(bob)
    # The GM sees everything and is told the vision works (MV-9).
    # Lot 7: the GM's screen also gets the party's cells to draw its clouds (WebSocket); REST, read by the AI GM, not.
    assert gm['vision'] == {'walls': 3, 'status': 'ok'}
    walls = live.client.get(path(live, 'walls'), headers=auth(live)).json()
    assert walls['walls'][1] == WALLS[1] | {'discovered': False} and walls['revision'] == 1
    assert live.client.get(path(live, 'walls'), headers=auth(live, 'alice')).status_code == 403


def test_tv_shows_the_whole_party_and_websocket_messages_are_filtered_per_player(live):
    ids = scene(live)
    seen = {'alice': [], 'bob': [], 'tv': []}
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice_ws, \
            live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as tv_ws, \
            live.client.websocket_connect(path(live), headers=auth(live, 'bob'), subprotocols=['rpg-table.v1']) as bob_tv:
        alice_ws.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        tv_ws.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        seen['alice'].append(until(alice_ws, 'state.snapshot'))
        seen['tv'].append(until(tv_ws, 'state.snapshot'))
        # A player asking for the TV view keeps their own characters' vision: it never adds what they do not see.
        bob_tv.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0, 'view': 'tv'}})
        assert names(until(bob_tv, 'state.snapshot')['payload']) == {'ALICE_HERO', 'BOB_HERO', 'RIGHT_ORC', 'RIGHT_LURKER'}
        assert names(seen['tv'][0]['payload']) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN', 'RIGHT_ORC', 'RIGHT_LURKER'}
        assert names(seen['alice'][0]['payload']) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN'}
        # The orc walks around on Bob's side: Alice learns nothing, the TV follows it.
        move(live, ids['orc'], 16, 9)
        version = state(live, 'gm')['version']
        seen['alice'].append(latest(alice_ws, version))
        seen['tv'].append(latest(tv_ws, version))
        orc_tv = next(t for t in seen['tv'][-1]['payload']['state']['tokens'] if t['name']['en'] == 'RIGHT_ORC')
        assert (orc_tv['x'], orc_tv['y']) == (16, 9)
        assert set(seen['tv'][-1]['payload']['state']['vision']['cells']) == {'2'}  # both halves are watched
    for message in seen['alice']:
        for secret in ('RIGHT_ORC', 'RIGHT_LURKER', ids['orc'], ids['lurker'], 'RIGHT_SHRINE', 'secret-door'):
            assert secret not in str(message), secret
    # History replayed over REST is projected with the same vision.
    history = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    assert history and ids['orc'] not in str(history) and 'RIGHT_ORC' not in str(history)


def test_windows_and_open_doors_let_the_view_through(live):
    scene(live)
    put_walls(live, [dict(WALLS[0], kind='window'), dict(WALLS[1], door='open'), dict(WALLS[2], kind='window')])
    assert {'RIGHT_ORC', 'RIGHT_LURKER'} <= names(state(live, 'alice'))
    put_walls(live, [WALLS[0], dict(WALLS[1], door='open', secret=False), WALLS[2]])
    alice = state(live, 'alice')
    # Through the open door Alice sees a cone of the right side, not the corners hidden by the walls.
    assert cell(alice, 15, 6) == '2' and cell(alice, 15, 0) == '1'  # seen through the windows, now only remembered
    put_walls(live, [dict(WALLS[1], door='locked')] + WALLS[::2])
    assert names(state(live, 'alice')) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN'}


def test_explored_areas_stay_grey_without_their_creatures_and_survive_a_restart(live):
    ids = scene(live)
    put_walls(live, [WALLS[0], dict(WALLS[1], door='open'), WALLS[2]])
    move(live, ids['alice'], 12, 6)  # through the door: the whole right side is in sight
    assert {'RIGHT_ORC', 'RIGHT_SHRINE'} <= set(names(state(live, 'alice'))) | {'RIGHT_SHRINE'}
    assert 'RIGHT_SHRINE' in str(state(live, 'alice'))
    move(live, ids['alice'], 2, 3)
    put_walls(live, WALLS)  # door closed again
    alice = state(live, 'alice')
    assert cell(alice, 17, 8) == '1'  # explored, out of sight (MV-7)
    assert 'RIGHT_ORC' not in names(alice)  # without the creatures that stand there now
    assert 'RIGHT_SHRINE' in str(alice)  # the map's places stay on the explored map
    # Bob never went to the left side: his memory is his own.
    assert cell(state(live, 'bob'), 2, 3) == '0'
    # Kept from one session to the next: a new store on the same database remembers.
    from rpg_table.store import Store
    other = Store(live.settings.database_url)
    snapshot = other.snapshot(live.session_id, 'campaign/' + live.campaign.id.removeprefix('campaign/'),
                              role='player', subject=live.alice.id)
    assert cell(snapshot, 17, 8) == '1'


def test_gm_reveals_or_resets_the_exploration_of_an_area(live):
    scene(live)
    route, area = path(live, 'vision/explored'), {'x': 12, 'y': 0, 'w': 8, 'h': 4}
    version = state(live, 'gm')['version']
    reveal = operation(version) | {'action': 'reveal', 'area': area}
    assert live.client.post(route, headers=auth(live, 'alice'), json=reveal).status_code == 403
    response = live.client.post(route, headers=auth(live), json=reveal)
    assert response.status_code == 200, response.text
    assert live.client.post(route, headers=auth(live), json=reveal).json() == response.json()  # retry
    alice = state(live, 'alice')
    assert cell(alice, 18, 1) == '1' and cell(alice, 18, 5) == '0'
    assert 'RIGHT_SHRINE' in str(alice) and 'RIGHT_ORC' not in str(alice)
    reset = operation(version + 1) | {'action': 'reset'}
    assert live.client.post(route, headers=auth(live), json=reset).status_code == 200
    assert cell(state(live, 'alice'), 18, 1) == '0'
    assert cell(state(live, 'alice'), 2, 3) == '2'  # what is in sight stays visible


def test_spotted_creature_reaches_only_its_spotter_as_a_silhouette(live):
    ids = scene(live)
    version = state(live, 'gm')['version']
    spot = operation(version) | {'spotted_by': [character(live, 'alice')]}
    response = live.client.patch(path(live, 'tokens/' + ids['lurker'][6:]), headers=auth(live), json=spot)
    assert response.status_code == 200, response.text
    alice = state(live, 'alice')
    silhouette = next(t for t in alice['tokens'] if t['id'] == ids['lurker'])
    assert silhouette == {'id': ids['lurker'], 'source_ref': 'codex:npc/unknown',
                          'name': {'en': 'Unknown creature', 'fr': 'Créature inconnue'}, 'x': 18, 'y': 10, 'size': 1,
                          'visibility': 'public', 'asset_ref': None, 'identified': False, 'perception': 'spotted'}
    assert 'RIGHT_LURKER' not in str(alice) and 'spotted_by' not in str(alice)
    assert 'spotted_by' not in str(state(live, 'bob'))
    assert next(t for t in state(live, 'bob')['tokens'] if t['id'] == ids['lurker'])['perception'] == 'seen'


def test_failed_vision_warns_the_gm_keeps_the_last_vision_and_never_blocks_the_turn(live, monkeypatch):
    ids = scene(live)
    before = state(live, 'alice')
    import rpg_table.vision_store as module

    def broken(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(module, 'eyes', broken)
    after = JOURNAL.seq
    move(live, ids['goblin'], 5, 8)  # the turn goes on
    # Named in the service journal, with the error type only (recette of lot 9: it was an anonymous library event).
    failed = [json.loads(text) for seq, text in JOURNAL.lines if seq > after and '"vision_failed"' in text]
    assert failed and failed[0]['level'] == 'ERROR' and failed[0]['error_type'] == 'RuntimeError', failed
    assert 'boom' not in str(failed)
    gm = state(live, 'gm')
    assert gm['vision']['status'] == 'failed'
    alice = state(live, 'alice')
    assert names(alice) == names(before) and alice['vision'] == before['vision']
    assert 'RIGHT_ORC' not in str(alice)
    monkeypatch.undo()
    move(live, ids['goblin'], 6, 8)
    assert state(live, 'gm')['vision']['status'] == 'ok'


def test_map_without_walls_shows_everything_as_before(live):
    scene(live)
    put_walls(live, [])
    alice = state(live, 'alice')
    assert names(alice) == {'ALICE_HERO', 'BOB_HERO', 'LEFT_GOBLIN', 'RIGHT_ORC', 'RIGHT_LURKER'}
    assert 'vision' not in alice and 'vision' not in state(live, 'gm')
    assert all('perception' not in t for t in alice['tokens'])


def test_invalid_walls_are_refused_without_a_new_version(live):
    scene(live)
    version = state(live, 'gm')['version']
    for walls in ([{'id': 'a', 'c': [0, 0, 0, 0]}], [{'id': 'a', 'c': [0, 0, 1, 2]}],
                  [{'id': 'a', 'c': [0, 0, 1, 1], 'door': 'open'}], [{'id': 'a', 'c': [0, 0, 1, 1]}] * 2,
                  [{'id': 'A B', 'c': [0, 0, 1, 1]}]):
        response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version) | {'walls': walls})
        assert response.status_code == 422, walls
    assert live.client.put(path(live, 'walls'), headers=auth(live, 'alice'),
                           json=operation(version) | {'walls': []}).status_code == 403
    assert state(live, 'gm')['version'] == version


def test_gm_loads_the_walls_of_a_codex_map(live):
    """Walls imported, detected or drawn in the Studio reach the table from the codex map (rpg-codex lots 0 and 1)."""
    scene(live)
    calls = []

    class Codex:
        async def validate_state(self, *args, **kwargs):
            return {}

        async def map_layout(self, ref, context, rid):
            calls.append((ref, context['campaign_ref']))
            return {'walls': [dict(WALLS[0], kind='window'), dict(WALLS[1], door='open'), dict(WALLS[2], kind='window')],
                    'lights': [{'id': 'torch', 'x': .1, 'y': .1, 'bright': 20, 'dim': 40, 'on': True}]}
    live.app.state.rooms.sources = Codex()
    version = state(live, 'gm')['version']
    command = operation(version) | {'source': 'codex:map/donjon'}
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=command)
    assert response.status_code == 200, response.text
    assert live.client.put(path(live, 'walls'), headers=auth(live), json=command).json() == response.json()
    assert len(calls) == 1 and calls[0][0] == 'codex:map/donjon'
    read = live.client.get(path(live, 'walls'), headers=auth(live)).json()
    assert read['walls'][1]['door'] == 'open' and [light['id'] for light in read['lights']] == ['torch']  # lot 4
    # The codex lights turn lighting on (midnight on the game clock): the GM forces daylight.
    day = live.client.post(path(live, 'ambiance'), headers=auth(live), json=operation(version + 1) | {'ambiance': 'day'})
    assert day.status_code == 200, day.text
    assert 'RIGHT_ORC' in str(state(live, 'alice'))  # windows and an open door: the view goes through
    version += 1
    for bad in ({'source': 'codex:npc/donjon'}, {'source': 'codex:map/donjon', 'walls': []}, {}):
        assert live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version + 1) | bad).status_code == 422
