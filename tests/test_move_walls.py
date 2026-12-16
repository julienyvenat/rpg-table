"""Walls block the moves, by role (CDC Murs, portes, vision et éclairage, lot 6, MV-24 to MV-26, §13).

Same map as the doors (20 x 12, a wall at x = 10 with the door `gate` on rows 5 and 6 and a secret door on row 9):
Alice stands left of the door, an orc waits on the right. A wall, a window and a closed door stop a move with a clear
refusal; an open door does not; the GM may let a creature through walls (passe-muraille); the proposed path goes
around the walls, and a player's path only crosses the cells their character knows."""
from uuid import uuid4

from tests.test_battlemap import operation
from tests.test_door_roles import WALLS, scene, update, version
from tests.test_rooms import auth, live, path  # noqa: F401
from tests.test_vision_mcp import tool
from tests.test_vision_roles import names, state


def move(live, who, ident, x, y, **extra):
    return live.client.post(path(live, 'tokens/' + ident[6:] + '/move'), headers=auth(live, who),
                            json=operation(version(live)) | {'x': x, 'y': y} | extra)


def plan(live, who, ident, x, y):
    return live.client.get(path(live, 'tokens/' + ident[6:] + '/path'), headers=auth(live, who), params={'x': x, 'y': y})


def position(live, ident):
    token = next(t for t in state(live, 'gm')['tokens'] if t['id'] == ident)
    return token['x'], token['y']


def blocked(response):
    return response.status_code == 409 and response.json()['error']['code'] == 'move_blocked'


def test_a_closed_door_blocks_a_player_an_open_one_does_not(live):
    ids = scene(live)
    assert blocked(move(live, 'alice', ids['alice'], 11, 5))  # MV-24: through the closed door
    assert position(live, ids['alice']) == (8, 5)
    assert blocked(move(live, 'alice', ids['alice'], 11, 2))  # through the wall
    assert update(live, door='open').status_code == 200
    moved = move(live, 'alice', ids['alice'], 11, 5)
    assert moved.status_code == 200, moved.text
    assert position(live, ids['alice']) == (11, 5)


def test_a_window_blocks_the_passage_but_not_the_view(live):
    ids = scene(live)
    walls = [dict(w, kind='window') if w['id'] == 'gate' else w for w in WALLS]
    walls[1].pop('door'), walls[1].pop('dc')
    response = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | {'walls': walls})
    assert response.status_code == 200, response.text
    assert 'RIGHT_ORC' in names(state(live, 'alice'))  # seen through the window
    assert blocked(move(live, 'alice', ids['alice'], 11, 5))
    assert blocked(move(live, 'gm', ids['orc'], 9, 5))


def test_the_gm_is_blocked_too_unless_placing_freely_or_letting_a_creature_through(live):
    ids = scene(live)
    assert blocked(move(live, 'gm', ids['orc'], 8, 6))
    placed = move(live, 'gm', ids['orc'], 12, 6, override_speed=True)  # free placement ignores walls, as speed
    assert placed.status_code == 200, placed.text
    through = live.client.patch(path(live, 'tokens/' + ids['orc'][6:]), headers=auth(live),
                                json=operation(version(live)) | {'through_walls': True})
    assert through.status_code == 200, through.text
    assert move(live, 'gm', ids['orc'], 8, 6).status_code == 200  # MV-25: passe-muraille
    assert next(t for t in state(live, 'gm')['tokens'] if t['id'] == ids['orc'])['through_walls'] is True
    alice = state(live, 'alice')
    assert 'RIGHT_ORC' in names(alice) and 'through_walls' not in str(alice)  # GM data
    assert live.client.patch(path(live, 'tokens/' + ids['orc'][6:]), headers=auth(live, 'alice'),
                             json=operation(version(live)) | {'through_walls': True}).status_code in (403, 404)
    stopped = live.client.patch(path(live, 'tokens/' + ids['orc'][6:]), headers=auth(live),
                                json=operation(version(live)) | {'through_walls': False})
    assert stopped.status_code == 200 and 'through_walls' not in str(state(live, 'gm'))
    assert blocked(move(live, 'gm', ids['orc'], 12, 6))


def test_the_proposed_path_goes_around_the_walls(live):
    ids = scene(live)
    assert update(live, door='open').status_code == 200
    planned = plan(live, 'gm', ids['bob'], 12, 1)
    assert planned.status_code == 200, planned.text
    route = planned.json()['path']
    assert route[0] == [2, 1] and route[-1] == [12, 1]
    crossing = [(a, b) for a, b in zip(route, route[1:]) if (a[0] < 10) != (b[0] < 10)]
    assert crossing and all(a[1] in (5, 6) and b[1] in (5, 6) for a, b in crossing)  # through the door
    assert planned.json()['cells'] == len(route) - 1 > 10
    moved = move(live, 'gm', ids['bob'], 12, 1)
    assert moved.status_code == 200, moved.text
    assert update(live, door='closed').status_code == 200
    assert blocked(plan(live, 'gm', ids['bob'], 2, 1))  # MV-26: no way back through the closed door
    assert plan(live, 'bob', ids['alice'], 9, 5).status_code == 403  # not Bob's character
    assert plan(live, 'alice', ids['orc'], 9, 5).status_code in (403, 404)


def test_a_player_moves_only_through_the_cells_their_character_knows(live):
    ids = scene(live)  # Alice has seen the left half only: the door was closed
    dark = live.client.post(path(live, 'ambiance'), headers=auth(live),
                            json=operation(version(live)) | {'ambiance': 'underground'})
    assert dark.status_code == 200, dark.text
    # In the dark, without light nor darkvision, the far side stays unexplored: whether a way exists there or not
    # (the closed door, the undiscovered secret door), a player probing it gets the same answer (MV-22, MV-27).
    closed = [blocked(move(live, 'alice', ids['alice'], x, y)) for x, y in ((12, 5), (15, 9), (12, 2))]
    assert update(live, door='open').status_code == 200
    assert update(live, wall='hidden-passage', door='open').status_code == 200
    opened = [blocked(move(live, 'alice', ids['alice'], x, y)) for x, y in ((12, 5), (15, 9), (12, 2))]
    assert closed == opened == [True, True, True]
    assert blocked(plan(live, 'alice', ids['alice'], 12, 5))  # the preview says the same
    known = plan(live, 'alice', ids['alice'], 6, 3)
    assert known.json()['path'][-1] == [6, 3] and known.json()['cells'] == 2
    gm = plan(live, 'gm', ids['alice'], 12, 5)
    assert gm.status_code == 200 and gm.json()['cells'] == 4  # the GM knows the whole map
    # Step by step into the dark: each step ends on one unknown cell.
    for x in (9, 10, 11, 12):
        assert move(live, 'alice', ids['alice'], x, 5).status_code == 200, x
    assert position(live, ids['alice']) == (12, 5)


def test_a_move_off_the_map_is_invalid_not_blocked(live):
    ids = scene(live)
    off = move(live, 'alice', ids['alice'], 25, 5)
    assert off.status_code == 422, off.text
    assert plan(live, 'alice', ids['alice'], 25, 5).status_code == 422


def test_without_walls_nothing_changes(live):
    ids = scene(live)
    cleared = live.client.put(path(live, 'walls'), headers=auth(live), json=operation(version(live)) | {'walls': []})
    assert cleared.status_code == 200, cleared.text
    planned = plan(live, 'alice', ids['alice'], 14, 5)
    assert planned.json() == {'token_id': ids['alice'], 'path': [[8, 5], [14, 5]], 'cells': 6, 'movement_cells': 6}
    assert move(live, 'alice', ids['alice'], 14, 5).status_code == 200


def test_the_ai_gm_finds_a_path_and_is_refused_through_a_wall(live):
    ids = scene(live)
    found = tool(live, 'find_path', {'session_id': live.session_id, 'token_id': ids['orc'][6:], 'x': 8, 'y': 5})
    assert found['isError'] is True and 'move_blocked' in str(found)
    refused = tool(live, 'move_token', {'session_id': live.session_id, 'token_id': ids['orc'][6:], 'operation_id': str(uuid4()),
                                        'expected_version': version(live), 'x': 8, 'y': 6})
    assert refused['isError'] is True and 'move_blocked' in str(refused)
    assert update(live, door='open').status_code == 200
    found = tool(live, 'find_path', {'session_id': live.session_id, 'token_id': ids['orc'][6:], 'x': 8, 'y': 5})
    assert not found['isError'] and found['structuredContent']['path'][-1] == [8, 5]
