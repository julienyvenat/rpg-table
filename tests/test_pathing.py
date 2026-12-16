"""Movement through walls (CDC Murs, portes, vision et éclairage, lot 6, MV-24 to MV-26, §13): a wall blocks the
passage, a window too, an open door does not; the proposed path goes around the walls (A*)."""
import time

import numpy as np

from rpg_table.pathing import Moves, blocks_move

# 10 x 6 map cut by a vertical line at x = 5: wall above, door (y 2 to 3), wall below.
def cut(door_kind='door', door='closed'):
    return [
        {'id': 'north', 'kind': 'wall', 'c': [.5, 0, .5, 2 / 6]},
        {'id': 'gate', 'kind': door_kind, 'c': [.5, 2 / 6, .5, 3 / 6]} | ({'door': door} if door_kind == 'door' else {}),
        {'id': 'south', 'kind': 'wall', 'c': [.5, 3 / 6, .5, 1]},
    ]


def test_what_blocks_the_passage():
    assert blocks_move({'kind': 'wall'})
    assert blocks_move({'kind': 'window'})  # MV-4: a window lets the view through, not the body
    assert blocks_move({'kind': 'door', 'door': 'closed'}) and blocks_move({'kind': 'door', 'door': 'locked'})
    assert blocks_move({'kind': 'door'})  # a door is closed by default
    assert not blocks_move({'kind': 'door', 'door': 'open'})


def test_a_wall_a_window_and_a_closed_door_block_an_open_door_does_not():
    for kind, door in (('wall', None), ('window', None), ('door', 'closed'), ('door', 'locked')):
        moves = Moves(cut(kind, door or 'closed'), 10, 6)
        assert moves.route((4, 2), (5, 2)) is None, kind
        assert moves.route((1, 1), (8, 4)) is None, kind
    moves = Moves(cut('door', 'open'), 10, 6)
    assert moves.route((4, 2), (5, 2)) == [[4, 2], [5, 2]]


def test_the_path_goes_around_the_wall_through_the_open_door():
    moves = Moves(cut('door', 'open'), 10, 6)
    path = moves.route((4, 0), (5, 0))
    assert path[0] == [4, 0] and path[-1] == [5, 0]
    # Down to the door row, through it, and back up: never across the wall.
    assert [4, 2] in path and [5, 2] in path
    # (4,0) (4,1) (4,2) (5,2) (5,1) (5,0): a diagonal past the end of a wall is no shortcut.
    assert len(path) - 1 == 5
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        assert max(abs(ax - bx), abs(ay - by)) == 1
        if (ax < 5) != (bx < 5):
            assert ay == by == 2


def test_no_wall_means_a_straight_path():
    moves = Moves([], 10, 6)
    path = moves.route((0, 0), (6, 3))
    assert len(path) - 1 == 6 and path[0] == [0, 0] and path[-1] == [6, 3]
    assert moves.route((0, 0), (0, 0)) == [[0, 0]]
    assert moves.route((0, 0), (10, 0)) is None  # off the map


def test_a_wall_through_the_cell_centres_cannot_be_walked_through():
    moves = Moves([{'id': 'mid', 'kind': 'wall', 'c': [0, 5.5 / 20, 1, 5.5 / 20]}], 20, 20)
    assert moves.route((3, 2), (3, 9)) is None
    assert moves.route((3, 5), (3, 2)) is not None  # standing on the line, a token may still step off it


def test_no_diagonal_squeeze_between_two_walls_meeting_at_a_corner():
    walls = [{'id': 'a', 'kind': 'wall', 'c': [.2, 0, .2, .2]}, {'id': 'b', 'kind': 'wall', 'c': [0, .2, .2, .2]}]
    moves = Moves(walls, 10, 10)  # a closed 2 x 2 corner room
    assert moves.route((1, 1), (2, 2)) is None
    assert moves.route((0, 0), (1, 1)) == [[0, 0], [1, 1]]


def test_a_large_token_needs_room_for_its_whole_footprint():
    # A corridor one cell wide (y = 2) between two long walls: a 1-cell token passes, a 2 x 2 one does not.
    walls = [{'id': 'top', 'kind': 'wall', 'c': [.2, .2, .8, .2]}, {'id': 'bottom', 'kind': 'wall', 'c': [.2, .3, .8, .3]}]
    moves = Moves(walls, 10, 10)
    assert moves.route((0, 2), (9, 2)) is not None
    big = moves.route((0, 2), (8, 2), size=2)
    assert big is not None and len(big) - 1 > 8  # around the corridor, never through it
    assert moves.route((0, 1), (4, 1), size=2) is None  # straddling the wall is no place to stand


def test_a_player_plans_only_through_the_cells_they_know():
    moves = Moves(cut('door', 'open'), 10, 6)
    known = np.zeros((6, 10), dtype=bool)
    known[:, :5] = True
    assert moves.route((4, 2), (5, 2), known=known) == [[4, 2], [5, 2]]  # one step into the unknown
    assert moves.route((4, 2), (7, 2), known=known) is None  # no path through unexplored cells
    known[2, :] = True
    assert moves.route((4, 2), (7, 2), known=known) is not None


def test_reference_map_is_fast():
    rng = np.random.default_rng(7)
    walls = []
    for i in range(500):
        x, y = rng.uniform(0, 1, 2)
        dx, dy = rng.uniform(-.05, .05, 2)
        walls.append({'id': f'w{i}', 'kind': 'wall', 'c': [x, y, min(max(x + dx, 0), 1), min(max(y + dy, 0), 1)]})
    started = time.perf_counter()
    moves = Moves(walls, 60, 60)
    moves.route((0, 0), (59, 59))
    assert time.perf_counter() - started < .5


def test_in_combat_a_move_costs_its_path_around_the_walls():
    import pytest
    from types import SimpleNamespace
    from rpg_table.combat import move_in_combat
    from rpg_table.errors import TableError
    def fight():
        token = {'id': 'token/a', 'x': 4, 'y': 0}
        state = {'map': {'distance_per_cell': 5, 'unit': 'ft'}, 'combat': {'active_token_id': 'token/a', 'moved_ft': 0,
                 'order': [{'token_id': 'token/a', 'walk_speed_ft': 20}]}}
        return state, token
    state, token = fight()
    move_in_combat(state, token, SimpleNamespace(x=5, y=0, override_speed=False), 'player')
    assert state['combat']['moved_ft'] == 5  # no walls: the straight distance
    state, token = fight()
    with pytest.raises(TableError) as refused:  # around the wall: 5 cells, 25 ft for a speed of 20 ft
        move_in_combat(state, token, SimpleNamespace(x=5, y=0, override_speed=False), 'player', cells=5)
    assert refused.value.code == 'movement_exceeded'


def test_a_search_too_long_gives_no_verdict(monkeypatch):
    import pytest
    from rpg_table import pathing
    monkeypatch.setattr(pathing, 'LIMIT', 50)
    # The far corner is walled in: proving it unreachable would explore the whole map.
    moves = Moves([{'id': 'a', 'kind': 'wall', 'c': [.95, .95, .95, 1]}, {'id': 'b', 'kind': 'wall', 'c': [.95, .95, 1, .95]}], 40, 40)
    with pytest.raises(pathing.TooLong):
        moves.route((0, 0), (39, 39))
    assert moves.route((0, 0), (3, 3)) == [[0, 0], [1, 1], [2, 2], [3, 3]]


def test_difficult_terrain_costs_double_and_the_path_avoids_it_when_cheaper():
    """CDC Mesure des distances, lot 4 (MD-16): entering a cell of difficult terrain costs the rules' multiplier (twice in
    the SRD); the proposed path goes around the mud when that is shorter, and the move costs what it really spends."""
    from rpg_table.pathing import step_cost
    mud = np.zeros((3, 10), dtype=bool)
    mud[0:2, 5] = True  # mud on x = 5, rows 0 and 1; row 2 is firm ground
    moves = Moves([], 10, 3)
    path = moves.route((2, 0), (8, 0), difficult=mud, multiplier=2)
    assert [5, 0] not in path and [5, 1] not in path and step_cost(path, 1, mud, 2) == 6
    mud[2, 5] = True  # the whole column: the token has to cross it
    path = moves.route((2, 0), (8, 0), difficult=mud, multiplier=2)
    assert path == [[2, 0], [3, 0], [4, 0], [5, 0], [6, 0], [7, 0], [8, 0]] and step_cost(path, 1, mud, 2) == 7
    assert step_cost(path, 1, mud, 3) == 8 and step_cost(path, 1, None, 2) == 6
    # Leaving the mud costs nothing more: only the cells entered count.
    assert step_cost([[5, 0], [6, 0]], 1, mud, 2) == 1
    # A large token pays for the step when any cell of its footprint enters the mud.
    assert step_cost([[3, 0], [4, 0]], 2, mud, 2) == 2 and step_cost([[2, 0], [3, 0]], 2, mud, 2) == 1


def test_in_combat_difficult_terrain_spends_more_movement():
    import pytest
    from types import SimpleNamespace
    from rpg_table.combat import move_in_combat
    from rpg_table.errors import TableError
    token = {'id': 'token/a', 'x': 4, 'y': 0}
    state = {'map': {'distance_per_cell': 5, 'unit': 'ft'}, 'combat': {'active_token_id': 'token/a', 'moved_ft': 0,
             'order': [{'token_id': 'token/a', 'walk_speed_ft': 30}]}}
    move_in_combat(state, token, SimpleNamespace(x=7, y=0, override_speed=False), 'player', cells=5)  # 3 cells, 2 in mud
    assert state['combat']['moved_ft'] == 25
    with pytest.raises(TableError) as refused:
        move_in_combat(state, token, SimpleNamespace(x=8, y=0, override_speed=False), 'player', cells=2)
    assert refused.value.code == 'movement_exceeded'


def test_a_cheap_house_rule_still_finds_the_cheapest_path():
    """A house rule may set difficult terrain below one cell (0 < multiplier <= 10): the A* estimate stays admissible."""
    from rpg_table.pathing import step_cost
    road = np.zeros((3, 10), dtype=bool)
    road[2, :] = True  # a 'difficult' row that costs half a step
    path = Moves([], 10, 3).route((0, 1), (9, 1), difficult=road, multiplier=.5)
    assert [5, 2] in path and step_cost(path, 1, road, .5) == 8 * .5 + 1  # along the road: cheaper than 9 steps
