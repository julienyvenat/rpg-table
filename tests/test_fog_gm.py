"""What the GM's clouds are drawn from (CDC Murs, portes, vision et éclairage, lot 7, MV-9, MV-11, MV-13).

The GM sees everything, under semi-transparent clouds that show what the party sees: their state gets the party's
cell states (the TV's) and the real light of the whole map. Players keep receiving only their own vision."""
from tests.test_light_roles import TORCH, ambiance, scene as corridor, walls
from tests.test_rooms import live  # noqa: F401
from tests.test_vision_roles import scene, state


def screen(live):
    """The GM's state as their screen gets it (WebSocket snapshot); REST, read by the AI GM, leaves the drawing out."""
    rest = state(live, 'gm')
    assert 'cells' not in rest['vision'] and 'light' not in rest['vision']
    return live.app.state.rooms.store.snapshot(live.session_id, rest['campaign_ref'], role='gm', drawing=True)


def test_the_gm_gets_the_party_cells_to_draw_the_clouds(live):
    scene(live)
    gm, alice = screen(live), state(live, 'alice')
    width, height = gm['map']['width'], gm['map']['height']
    cells = gm['vision']['cells']
    assert len(cells) == width * height and set(cells) <= set('012')
    # The party: Alice left of the wall, Bob right of it; the GM's clouds are the union, never one player's view.
    assert cells.count('2') > alice['vision']['cells'].count('2')
    assert gm['vision']['status'] == 'ok' and gm['vision']['walls'] == 3
    assert 'light' not in gm['vision']  # no lighting on this map: lit everywhere


def test_the_gm_gets_the_real_light_of_the_whole_map(live):
    corridor(live, light=TORCH | {'on': True})
    walls(live, [])
    assert ambiance(live, 'night').status_code == 200
    gm, alice = screen(live), state(live, 'alice')
    light = gm['vision']['light']
    assert len(light) == 20 * 3
    assert light[1] == '2' and light[20 * 1 + 18] == '0'  # the torch near Alice, darkness far away
    # Players only get the light of what they see; the GM's light is the map's, seen or not.
    assert alice['vision']['light'][20 * 1 + 18] == '0' and alice['vision']['cells'][20 * 1 + 18] != '2'
    assert 'lights' not in str(alice['vision']) and 'light' in alice['vision']


def test_the_gm_screen_gets_the_clouds_live(live):
    from uuid import uuid4
    from tests.test_rooms import auth, path, until
    from tests.test_vision_roles import latest, move
    ids = scene(live)
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm_ws:
        gm_ws.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        snapshot = until(gm_ws, 'state.snapshot')['payload']
        assert len(snapshot['vision']['cells']) == 20 * 12
        move(live, ids['alice'], 3, 3)
        updated = latest(gm_ws, state(live, 'gm')['version'])['payload']['state']
        assert len(updated['vision']['cells']) == 20 * 12 and updated['vision']['status'] == 'ok'
