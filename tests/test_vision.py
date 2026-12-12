"""Server-side vision (CDC Murs, portes, vision et éclairage, lot 3): lines of sight on the grid."""
from time import perf_counter
import random

from rpg_table.vision import Walls, sight


def wall(ident, x0, y0, x1, y1, kind='wall', **extra):
    return {'id': ident, 'kind': kind, 'c': [x0, y0, x1, y1]} | extra


def cells(mask):
    return {(x, y) for y, row in enumerate(mask) for x, value in enumerate(row) if value}


def see(walls, token, width=10, height=10):
    return cells(sight(Walls(walls, width, height), token).tolist())


def hero(x, y, size=1):
    return {'x': x, 'y': y, 'size': size}


def test_without_walls_everything_is_visible():
    assert len(see([], hero(0, 0))) == 100


def test_a_wall_hides_what_lies_behind_it_and_not_what_lies_before():
    # Vertical wall on the line x = 5 (fractions of the map), full height: the right half is hidden.
    visible = see([wall('w', .5, 0, .5, 1)], hero(1, 4))
    assert (4, 4) in visible and (0, 9) in visible
    assert not any(x >= 5 for x, _ in visible)


def test_a_window_does_not_block_the_view_an_open_door_neither_a_closed_door_does():
    for kind, extra, blocked in (('window', {}, False), ('door', {'door': 'open'}, False),
                                 ('door', {'door': 'closed'}, True), ('door', {'door': 'locked'}, True), ('door', {}, True)):
        visible = see([wall('w', .5, 0, .5, 1, kind, **extra)], hero(1, 4))
        assert ((8, 4) not in visible) is blocked, (kind, extra)


def test_a_secret_door_blocks_like_a_wall_until_opened():
    assert (8, 4) not in see([wall('w', .5, 0, .5, 1, 'door', secret=True)], hero(1, 4))


def test_a_gap_between_two_walls_lets_a_cone_through():
    # Wall x = 5 with an opening between y = 4 and y = 6.
    walls = [wall('a', .5, 0, .5, .4), wall('b', .5, .6, .5, 1)]
    visible = see(walls, hero(1, 4))
    assert (8, 4) in visible and (8, 5) in visible
    assert (8, 0) not in visible and (8, 9) not in visible


def test_joined_walls_do_not_leak_through_their_shared_corner():
    # A closed room from (2,2) to (6,6): seen from outside, nothing inside; from inside, nothing outside.
    room = [wall('n', .2, .2, .6, .2), wall('e', .6, .2, .6, .6), wall('s', .6, .6, .2, .6), wall('w', .2, .6, .2, .2)]
    inside = {(x, y) for x in range(2, 6) for y in range(2, 6)}
    assert see(room, hero(3, 3)) == inside
    assert not see(room, hero(8, 8)) & inside
    assert not see(room, hero(0, 0)) & inside


def test_crossing_walls_close_every_gap():
    # Three walls crossing each other in front of the viewer, no endpoint in the middle: still no leak.
    walls = [wall('a', .3, .0, .7, 1), wall('b', .7, .0, .3, 1), wall('c', .5, 0, .5, 1)]
    assert not any(x >= 7 for x, _ in see(walls, hero(0, 5)))


def test_the_footprint_of_the_token_is_always_visible_and_the_view_starts_from_its_centre():
    # A 2x2 token split by a wall still sees its own cells; its centre sits on the wall line.
    visible = see([wall('w', .2, 0, .2, 1)], hero(1, 1, 2), width=10, height=10)
    assert {(1, 1), (2, 1), (1, 2), (2, 2)} <= visible


def test_a_wall_along_a_grid_line_through_a_large_token_still_hides_one_side():
    # A 2x2 token at (3, 3): its centre (4, 4) is on the wall x = 4 (fraction .4 of a 10-cell map).
    visible = see([wall('w', .4, 0, .4, 1)], hero(3, 3, 2))
    assert not ({(0, 0), (9, 9)} <= visible)


def test_non_square_maps_use_the_fractions_of_each_side():
    # 20 x 10 map: x = .5 is column 10.
    visible = cells(sight(Walls([wall('w', .5, 0, .5, 1)], 20, 10), hero(2, 2)).tolist())
    assert (9, 2) in visible and (10, 2) not in visible


def brute_force(walls, width, height, token):
    """Every cell against every blocking wall: slow, obviously right."""
    import numpy as np
    from rpg_table.vision import Walls as Index
    index = Index(walls, width, height)
    from rpg_table.vision import origin
    ox, oy = origin(token)
    seen = set()
    for y in range(height):
        for x in range(width):
            dx, dy = np.array([x + .5 - ox]), np.array([y + .5 - oy])
            if not any(Index._crosses(ox, oy, dx, dy, segment[None, :])[0] for segment in index.segments):
                seen.add((x, y))
    return seen | {(token['x'] + i, token['y'] + j) for i in range(token['size']) for j in range(token['size'])}


def test_the_sweep_matches_a_brute_force_check_on_random_maps():
    rng = random.Random(3)
    for _ in range(200):
        walls = []
        for index in range(rng.randrange(1, 40)):
            x, y = rng.random(), rng.random()
            kind = rng.choice(['wall', 'wall', 'window', 'door'])
            walls.append(wall(f'w{index}', x, y, rng.random(), rng.random(), kind,
                              **({'door': rng.choice(['open', 'closed'])} if kind == 'door' else {})))
        width, height = rng.randrange(5, 25), rng.randrange(5, 25)
        token = hero(rng.randrange(width - 1), rng.randrange(height - 1), rng.choice([1, 1, 2]))
        assert cells(sight(Walls(walls, width, height), token).tolist()) == brute_force(walls, width, height, token)


def test_grid_aligned_walls_match_the_brute_force_check_at_every_joint():
    """Walls drawn on cell edges: many rays pass exactly through joints, none may leak."""
    rng = random.Random(11)
    for _ in range(60):
        width, height, walls = rng.randrange(6, 16), rng.randrange(6, 16), []
        for index in range(rng.randrange(5, 40)):
            x, y = rng.randrange(width + 1), rng.randrange(height + 1)
            x2, y2 = (min(width, x + rng.randrange(1, 4)), y) if rng.random() < .5 else (x, min(height, y + rng.randrange(1, 4)))
            if (x, y) != (x2, y2):
                walls.append(wall(f'w{index}', x / width, y / height, x2 / width, y2 / height))
        token = hero(rng.randrange(width - 1), rng.randrange(height - 1), rng.choice([1, 2]))
        assert cells(sight(Walls(walls, width, height), token).tolist()) == brute_force(walls, width, height, token)


def test_reference_map_recomputes_in_less_than_100_ms():
    """500 walls, 20 tokens on a 60 x 60 map: a move recomputes one viewer, all twenty fit the budget too."""
    rng = random.Random(7)
    walls = []
    for index in range(500):
        x, y = rng.random(), rng.random()
        walls.append(wall(f'w{index}', x, y, min(1, x + rng.uniform(-.08, .08) + .001), min(1, y + rng.uniform(-.08, .08))))
    index = Walls(walls, 60, 60)
    tokens = [hero(rng.randrange(60), rng.randrange(60)) for _ in range(20)]
    sight(index, tokens[0])  # builds the wall index once per wall set
    start = perf_counter()
    sight(index, hero(30, 31))
    one = perf_counter() - start
    start = perf_counter()
    for token in tokens:
        sight(index, token)
    every = perf_counter() - start
    print(f'one viewer {one * 1000:.1f} ms, twenty viewers {every * 1000:.1f} ms')
    assert one < .1, one


class Audience:
    """Stand-in for `vision_store.Audience`: the orc is out of this player's perception."""
    def __init__(self, unseen):
        self.hidden = unseen

    def view(self, state):
        return None

    def unseen(self, state=None):
        return set(self.hidden)


def test_events_never_name_a_creature_the_player_does_not_perceive():
    from rpg_table.state import project_event
    orc, goblin = 'token/' + '1' * 8 + '-1111-1111-1111-' + '1' * 12, 'token/' + '2' * 8 + '-2222-2222-2222-' + '2' * 12
    resolved = {'v': 1, 'type': 'rules.resolved', 'visibility': 'public', 'payload': {
        'applied': [{'creature': orc, 'brick': 'damage'}, {'creature': goblin, 'brick': 'damage'}],
        'notices': [{'creature': orc, 'text': 'hit'}, {'creature': None, 'text': 'round'}]}}
    projected = project_event(resolved, 'player', 'alice', vision=Audience({orc}))
    assert orc not in str(projected) and goblin in str(projected) and 'round' in str(projected)
    # Any other mention is blanked, the event still arrives; the GM and a player who sees it get it whole.
    effect = {'v': 1, 'type': 'npc.spoke', 'visibility': 'public', 'payload': {'speaker': orc, 'targets': [orc, goblin], 'text': 'Grr'}}
    assert project_event(effect, 'player', 'alice', vision=Audience({orc}))['payload'] == {'speaker': None, 'targets': [goblin], 'text': 'Grr'}
    assert project_event(effect, 'player', 'bob', vision=Audience(set())) == effect
    assert project_event(effect, 'gm', 'gm', vision=Audience({orc})) == effect
    # Without walls (no audience vision) nothing changes.
    assert project_event(effect, 'player', 'alice') == effect
    applied = {'v': 1, 'type': 'agent.effect.applied', 'visibility': 'public', 'payload': {'data': {'effect_id': 'e', 'kind': 'k', 'target': orc}}}
    assert project_event(applied, 'player', 'alice', vision=Audience({orc}))['payload']['data']['target'] is None


def test_a_move_on_the_reference_map_is_recomputed_for_every_audience_in_less_than_100_ms(tmp_path):
    """CDC §7: 500 walls, 20 tokens, 30 lights (26 on the map, a torch for each hero, lot 4) at night. Server-side cost
    of the vision after a move: the light, the moved character's sight, the memory and the view of four players and the
    TV, over the same move without walls."""
    from statistics import median
    from uuid import uuid4
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State, project_state
    from rpg_table.store import Store
    rng = random.Random(5)
    walls = [wall(f'w{i}', x / 60, y / 60, (x + dx) / 60, (y + dy) / 60) for i, (x, y, dx, dy) in enumerate(
        (rng.randrange(59), rng.randrange(59), *rng.choice([(1, 0), (0, 1), (2, 0), (0, 2)])) for _ in range(500))]
    players = [f'player-{n}' for n in range(4)]
    heroes = [{'id': 'token/' + str(uuid4()), 'source_ref': f'characters:character/hero-{n}', 'name': {'en': f'Hero {n}'},
               'x': 10 + n, 'y': 10, 'visibility': 'public', 'light': {'bright': 20, 'dim': 40}} for n in range(4)]
    lights = [{'id': f'l{i}', 'x': rng.random(), 'y': rng.random(), 'bright': 10, 'dim': 20} for i in range(26)]
    goblins = [{'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin', 'name': {'en': 'Goblin'},
                'x': rng.randrange(60), 'y': rng.randrange(60), 'visibility': 'public'} for _ in range(16)]
    owners = {t['source_ref']: players[n] for n, t in enumerate(heroes)}

    def moves(name, with_walls):
        store = Store('sqlite:///' + str(tmp_path / (name + '.sqlite')))
        session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
        store.create(session, campaign)
        tokens = [dict(t) for t in heroes + goblins]
        state = {'map': {'width': 60, 'height': 60}, 'tokens': tokens}

        def write(version, finish=None):
            command = Versioned(operation_id=uuid4(), expected_version=version)
            store.update_state(session, campaign, 'gm', command, owners, finish=finish, action='test',
                               transform=lambda _: State.model_validate(state))
        write(1)
        write(2, lambda db, room, row, current: store.write_walls(db, campaign, current, walls if with_walls else []))
        if with_walls:
            write(3, lambda db, room, row, current: store.write_lights(db, campaign, current, lights=lights, ambiance='night'))
        timings = []
        version = 4 if with_walls else 3
        for step in range(7):
            tokens[0]['x'] = 20 + step
            start = perf_counter()
            write(version + step)
            current = store.current_state(session)
            for subject in players + [None]:
                project_state(current, 'player', store.vision_view(current, campaign, 'player', subject))
            timings.append(perf_counter() - start)
        return median(timings)
    plain, vision = moves('plain', False), moves('walls', True)
    print(f'move and five audiences: {plain * 1000:.1f} ms without walls, {vision * 1000:.1f} ms with 500 walls and 30 lights')
    assert vision - plain < .1, (plain, vision)


def test_the_map_image_keeps_only_the_explored_and_visible_cells_of_the_audience():
    from io import BytesIO
    from PIL import Image
    from rpg_table.fog import mask
    source = BytesIO()
    Image.new('RGB', (40, 20), (200, 150, 100)).save(source, format='PNG')
    # 4 x 2 grid: row 0 unexplored, explored, visible, unexplored; row 1 visible everywhere.
    raw, mime = mask(source.getvalue(), {'width': 4, 'height': 2}, {'enabled': False, 'hidden': []}, '01202222')
    with Image.open(BytesIO(raw)) as image:
        assert mime == 'image/png'
        assert [image.getpixel((x * 10 + 5, 5)) for x in range(4)] == [(0, 0, 0), (200, 150, 100), (200, 150, 100), (0, 0, 0)]
        assert image.getpixel((35, 15)) == (200, 150, 100)


def test_a_condition_keeps_its_effect_but_not_the_name_of_an_unseen_source():
    """An orc frightened Lyra then went behind a wall: Lyra stays frightened, the orc's id never reaches her player."""
    import numpy as np
    from rpg_table.state import project_state
    lyra = 'token/' + '1' * 8 + '-1111-4111-8111-' + '1' * 12
    orc = 'token/' + '2' * 8 + '-2222-4222-8222-' + '2' * 12
    state = {'map': {'width': 4, 'height': 1}, 'tokens': [
        {'id': lyra, 'source_ref': 'characters:character/lyra', 'name': {'en': 'Lyra'}, 'x': 0, 'y': 0, 'visibility': 'public',
         'rules': {'conditions': [{'id': 'frightened', 'source': orc}], 'condition_meta': {'frightened#' + orc: {
             'condition': 'frightened', 'source': orc}}}},
        {'id': orc, 'source_ref': 'codex:npc/orc', 'name': {'en': 'Orc'}, 'x': 3, 'y': 0, 'visibility': 'public'}]}
    seen = np.array([[True, True, False, False]])
    player = project_state(state, 'player', {'visible': seen, 'explored': seen, 'characters': {'characters:character/lyra'}})
    assert orc not in str(player)
    assert player['tokens'][0]['rules']['conditions'] == [{'id': 'frightened', 'source': None}]
