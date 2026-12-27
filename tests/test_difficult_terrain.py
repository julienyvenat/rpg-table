"""Difficult terrain (CDC Mesure des distances, lot 4, MD-15, MD-16), tests by role.

The GM draws mud in game, or loads it with the walls of a codex map (drawn in the Studio). A move into it costs the
rules' multiplier (twice by default, the universe's house rule otherwise); the proposed path goes around it when
that is cheaper. Players and the TV only get the difficult cells their characters know, never a zone id, and a
player's path cost never tells where unknown mud lies."""
from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_vision_roles import WALLS, character, scene, state, token


def zone(ident, x0, y0, x1, y1, width, height):
    """Rectangle of cells [x0, x1) x [y0, y1) as a contour in fractions of the map."""
    return {'id': ident, 'c': [x0 / width, y0 / height, x1 / width, y0 / height, x1 / width, y1 / height,
                               x0 / width, y1 / height]}


def put_terrain(live, zones, who='gm'):
    version = state(live, 'gm')['version']
    return live.client.put(path(live, 'terrain'), headers=auth(live, who), json=operation(version) | {'difficult_terrain': zones})


def cells(snapshot):
    """Difficult cells of a snapshot, as (x, y)."""
    mask, width = snapshot['difficult_terrain']['cells'], snapshot['map']['width']
    return {(i % width, i // width) for i, value in enumerate(mask) if value == '1'}


LEFT = zone('mud-left', 3, 2, 6, 5, 20, 12)     # beside Alice, left of the wall
RIGHT = zone('scree-right', 14, 6, 17, 9, 20, 12)  # beyond the secret door: Alice has not seen it


def test_gm_draws_terrain_and_each_player_gets_only_the_cells_they_know(live):
    scene(live)
    assert put_terrain(live, [LEFT, RIGHT], 'alice').status_code == 403
    response = put_terrain(live, [LEFT, RIGHT])
    assert response.status_code == 200, response.text
    gm, alice, bob = state(live, 'gm'), state(live, 'alice'), state(live, 'bob')
    assert [z['id'] for z in gm['difficult_terrain']['zones']] == ['mud-left', 'scree-right']
    assert (4, 3) in cells(gm) and (15, 7) in cells(gm) and len(cells(gm)) == 18
    # Alice sees the left room only; Bob the right one. Never a zone id nor its contour.
    assert cells(alice) == {(x, y) for x in range(3, 6) for y in range(2, 5)}
    assert cells(bob) == {(x, y) for x in range(14, 17) for y in range(6, 9)}
    assert 'zones' not in alice['difficult_terrain'] and 'scree-right' not in str(alice) and 'mud-left' not in str(alice)
    read = live.client.get(path(live, 'walls'), headers=auth(live)).json()
    assert [z['id'] for z in read['difficult_terrain']] == ['mud-left', 'scree-right']
    # The GM removes the mud: an empty list clears the map.
    assert put_terrain(live, []).status_code == 200
    assert 'difficult_terrain' not in state(live, 'alice') and 'difficult_terrain' not in state(live, 'gm')


def test_invalid_terrain_is_refused(live):
    scene(live)
    version = state(live, 'gm')['version']
    for zones in ([{'id': 'flat', 'c': [0, 0, .5, .5, 1, 1]}], [{'id': 'two', 'c': [0, 0, 1, 0]}],
                  [LEFT, LEFT], [{'id': 'Bad Id', 'c': LEFT['c']}], [{'id': 'out', 'c': [0, 0, 1.5, 0, 1, 1]}]):
        response = live.client.put(path(live, 'terrain'), headers=auth(live), json=operation(version) | {'difficult_terrain': zones})
        assert response.status_code == 422, zones
    assert state(live, 'gm')['version'] == version


def plain(live, fog=None):
    """A 10 x 3 map without walls, Alice's character at (2, 0)."""
    hero = token(character(live, 'alice'), 'ALICE_HERO', 2, 0)
    current = {'map': {'width': 10, 'height': 3}, 'tokens': [hero], 'phase': 'narrative'} | (
        {'fog': fog} if fog else {})
    response = live.client.put(path(live, 'state'), headers=auth(live), json=operation(1) | {'state': current})
    assert response.status_code == 200, response.text
    return hero['id']


def proposed(live, ident, x, y, who='gm'):
    response = live.client.get(path(live, f'tokens/{ident[6:]}/path'), headers=auth(live, who), params={'x': x, 'y': y})
    assert response.status_code == 200, response.text
    return response.json()


def test_mud_counts_double_and_the_path_goes_around_it(live):
    hero = plain(live)
    assert put_terrain(live, [zone('mud', 5, 0, 6, 2, 10, 3)]).status_code == 200  # x = 5, rows 0 and 1
    around = proposed(live, hero, 8, 0)
    assert [5, 0] not in around['path'] and [5, 1] not in around['path'] and around['movement_cells'] == 6
    assert put_terrain(live, [zone('mud', 5, 0, 6, 3, 10, 3)]).status_code == 200  # the whole column
    through = proposed(live, hero, 8, 0)
    assert through['cells'] == 6 and through['movement_cells'] == 7
    assert proposed(live, hero, 8, 0, 'alice')['movement_cells'] == 7  # her character sees the mud
    # The universe's house rule sets the cost (rpg-rules parameter, MD-16): three times here.
    async def house_rules(context, rid, prefix=None):
        return [{'target': 'parameter/distances-difficult-terrain-multiplier', 'recipe': {'value': 3}}], None
    live.app.state.rooms.zones.house_rules = house_rules
    assert proposed(live, hero, 8, 0)['movement_cells'] == 8


def test_a_player_never_pays_for_mud_hidden_from_them(live):
    hero = plain(live, fog={'enabled': False, 'revealed': [], 'hidden': [{'x': 5, 'y': 0, 'w': 1, 'h': 3}]})
    assert put_terrain(live, [zone('mud', 5, 0, 6, 3, 10, 3)]).status_code == 200
    assert proposed(live, hero, 8, 0)['movement_cells'] == 7  # the GM knows
    assert proposed(live, hero, 8, 0, 'alice')['movement_cells'] == 6  # nothing tells Alice there is mud
    assert 'difficult_terrain' not in state(live, 'alice')
    assert len(cells(state(live, 'gm'))) == 3


def test_the_mud_of_a_codex_map_comes_with_its_walls(live):
    """MD-15: the zone drawn in the Studio reaches the game with the walls of the codex map."""
    scene(live)

    class Codex:
        async def validate_state(self, *args, **kwargs):
            return {}

        async def map_layout(self, ref, context, rid):
            return {'walls': WALLS, 'lights': [], 'difficult_terrain': [LEFT]}
    live.app.state.rooms.sources = Codex()
    version = state(live, 'gm')['version']
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version) | {'source': 'codex:map/donjon'})
    assert response.status_code == 200, response.text
    assert [z['id'] for z in state(live, 'gm')['difficult_terrain']['zones']] == ['mud-left']
    assert (4, 3) in cells(state(live, 'alice'))


def test_the_gm_draws_over_websocket_and_players_learn_nothing_of_the_zones(live):
    """The GM's map tool sends `terrain.update` over the WebSocket; a player's event never counts the zones."""
    from uuid import uuid4
    scene(live)
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm, \
            live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        for socket in (gm, alice):
            socket.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        version = state(live, 'gm')['version']
        rid = str(uuid4())
        gm.send_json({'v': 1, 'type': 'terrain.update', 'request_id': rid,
                      'payload': operation(version) | {'difficult_terrain': [LEFT, RIGHT]}})
        for _ in range(60):
            event = gm.receive_json()
            if event['type'] == 'ack' and event['request_id'] == rid:
                break
        else:
            raise AssertionError('No ack')
        assert event['payload']['version'] == version + 1
        for _ in range(60):
            event = alice.receive_json()
            if event['type'] == 'state.updated' and event['payload']['version'] == version + 1:
                break
        else:
            raise AssertionError('No update for Alice')
        assert event['payload']['change'] == {'type': 'terrain.update'}
        assert cells(event['payload']['state']) == {(x, y) for x in range(3, 6) for y in range(2, 5)}
