"""CDC Hauteur et altitude, lot 3 (HA-12, HA-6, HA-7 côté table ; Murs, portes, vision, MV-30, MV-31) : la vision avec
la hauteur des murs et l'altitude prise sur le terrain.

Carte 20 x 12 : une estrade de 2 m sur les quatre premières colonnes, une palissade de 1 m en x = 6, un mur sans hauteur
propre en x = 12 (la hauteur par défaut de la carte du codex, 3 m). Alice part du sol en (5, 3), un gobelin attend entre
la palissade et le mur, un orque derrière le mur. Le double de rpg-rules est celui du lot 1 (test_altitude.py).
"""
import json
import random
from statistics import median
from time import perf_counter
from uuid import uuid4

from rpg_table.vision import Walls, sight
from tests.test_altitude import Heights, move, patch, token_of
from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_rules_engine import Sources, resolve, state
from tests.test_vision import cells, wall
from tests.test_vision_roles import character, token


def see(walls, viewer, width=10, height=10):
    return cells(sight(Walls(walls, width, height), viewer).tolist())


def viewer(x, y, altitude=None):
    return {'x': x, 'y': y, 'size': 1} | ({'altitude_m': altitude} if altitude is not None else {})


def test_an_observer_higher_than_a_wall_sees_over_it_never_over_a_higher_one():
    low, high, plain = (wall('w', .5, 0, .5, 1, height=1), wall('w', .5, 0, .5, 1, height=3), wall('w', .5, 0, .5, 1))
    assert (8, 4) not in see([low], viewer(1, 4))
    assert (8, 4) not in see([low], viewer(1, 4, 1))  # level with its top: still behind it
    assert (8, 4) in see([low], viewer(1, 4, 1.5))
    assert (8, 4) not in see([high], viewer(1, 4, 2))
    assert (8, 4) in see([high], viewer(1, 4, 9))
    # A wall without height (drawn by the GM at the table, or before HA-7) hides as before, at any altitude.
    assert (8, 4) not in see([plain], viewer(1, 4, 9))
    # Only the walls lower than the observer are looked over: the high one behind the low one still hides.
    both = [wall('low', .5, 0, .5, 1, height=1), wall('high', .7, 0, .7, 1, height=3)]
    seen = see(both, viewer(1, 4, 2))
    assert (6, 4) in seen and (8, 4) not in seen


def test_a_wall_standing_on_a_zone_rises_from_its_ground():
    """A wall's height counts from the ground under it: a 3 m house wall on a 4.5 m plateau hides from whoever stands
    on the plateau, and is seen over from 9 m only."""
    from rpg_table.vision_store import ground_cells
    plateau = ground_cells([{'id': 'plateau', 'c': [0, 0, 1, 0, 1, 1, 0, 1], 'height': 4.5}], 10, 10)
    house = [wall('w', .5, 0, .5, 1, height=3)]
    assert (8, 4) not in cells(sight(Walls(house, 10, 10, plateau), viewer(1, 4, 4.5)).tolist())
    assert (8, 4) not in cells(sight(Walls(house, 10, 10, plateau), viewer(1, 4, 7.5)).tolist())
    assert (8, 4) in cells(sight(Walls(house, 10, 10, plateau), viewer(1, 4, 9)).tolist())
    # On the edge of a zone, the wall stands on it whichever side the zone lies (a rampart along a hill's east side).
    for hill in ([0, 0, .5, 0, .5, 1, 0, 1], [.5, 0, 1, 0, 1, 1, .5, 1]):
        ground = ground_cells([{'id': 'hill', 'c': hill, 'height': 4.5}], 10, 10)
        assert list(Walls(house, 10, 10, ground).heights) == [7.5], hill


def test_ground_of_the_cells_is_the_highest_zone_over_them():
    from rpg_table.vision_store import ground_cells
    zones = [{'id': 'stage', 'c': [0, 0, .5, 0, .5, 1, 0, 1], 'height': 2},
             {'id': 'tower', 'c': [0, 0, .2, 0, .2, .2, 0, .2], 'height': 9}]
    ground = ground_cells(zones, 10, 10)
    assert ground[0, 0] == 9 and ground[5, 2] == 2 and ground[5, 7] == 0
    assert not ground_cells([], 10, 10).any()


def test_heights_keep_one_viewer_under_100_ms_on_the_reference_map():
    """500 walls of four heights, 20 viewers at five altitudes on a 60 x 60 map: the first view from a new altitude
    builds the index of the walls it cannot look over (once per set), every view stays under 100 ms."""
    rng = random.Random(7)
    walls = []
    for index in range(500):
        x, y = rng.random(), rng.random()
        walls.append(wall(f'w{index}', x, y, min(1, x + rng.uniform(-.08, .08) + .001), min(1, y + rng.uniform(-.08, .08)))
                     | ({'height': h} if (h := rng.choice([1, 2, 3, None])) else {}))
    index = Walls(walls, 60, 60)
    timings = []
    for altitude in (0, 1.5, 2, 4.5, 9):
        start = perf_counter()
        sight(index, viewer(30, 31, altitude))
        timings.append(perf_counter() - start)
    tokens = [viewer(rng.randrange(60), rng.randrange(60), rng.choice([0, 1.5, 2, 4.5, 9])) for _ in range(20)]
    start = perf_counter()
    for one in tokens:
        sight(index, one)
    every = perf_counter() - start
    print(f'first view per altitude {max(timings) * 1000:.1f} ms at most, twenty viewers {every * 1000:.1f} ms')
    assert max(timings) < .1, timings


def test_a_move_with_heights_is_recomputed_for_every_audience_in_less_than_100_ms(tmp_path):
    """Same measure as the lot 3 vision (test_vision.py), with heights: walls of 1 to 3 m or none, an estrade, the
    moved hero climbing on and off it, heroes and goblins at several altitudes."""
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State, project_state
    from rpg_table.store import Store
    rng = random.Random(5)
    walls = [wall(f'w{i}', x / 60, y / 60, (x + dx) / 60, (y + dy) / 60) | ({'height': h} if (h := rng.choice([1, 2, 3, None])) else {})
             for i, (x, y, dx, dy) in enumerate((rng.randrange(59), rng.randrange(59), *rng.choice([(1, 0), (0, 1), (2, 0), (0, 2)]))
                                                for _ in range(500))]
    zones = [{'id': 'stage', 'c': [20 / 60, 0, 24 / 60, 0, 24 / 60, 1, 20 / 60, 1], 'height': 2}]
    players = [f'player-{n}' for n in range(4)]
    heroes = [{'id': 'token/' + str(uuid4()), 'source_ref': f'characters:character/hero-{n}', 'name': {'en': f'Hero {n}'},
               'x': 10 + n, 'y': 10, 'visibility': 'public', 'altitude_m': [0, 1.5, 4.5, 9][n] or None} for n in range(4)]
    goblins = [{'id': 'token/' + str(uuid4()), 'source_ref': 'codex:npc/goblin', 'name': {'en': 'Goblin'},
                'x': rng.randrange(60), 'y': rng.randrange(60), 'visibility': 'public', 'altitude_m': rng.choice([None, 3])}
               for _ in range(16)]
    owners = {t['source_ref']: players[n] for n, t in enumerate(heroes)}
    store = Store('sqlite:///' + str(tmp_path / 'heights.sqlite'))
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    store.create(session, campaign)
    tokens = [{k: v for k, v in t.items() if v is not None} for t in heroes + goblins]
    current = {'map': {'width': 60, 'height': 60}, 'tokens': tokens}

    def write(version, finish=None):
        command = Versioned(operation_id=uuid4(), expected_version=version)
        store.update_state(session, campaign, 'gm', command, owners, finish=finish, action='test',
                           transform=lambda _: State.model_validate(current))
    write(1)
    write(2, lambda db, room, row, now: (store.write_walls(db, campaign, now, walls), store.write_elevation(db, campaign, now, zones)))
    timings = []
    for step in range(8):
        tokens[0]['x'] = 18 + step  # on and off the estrade
        tokens[0]['altitude_m'] = 2 if 20 <= tokens[0]['x'] < 24 else 0
        start = perf_counter()
        write(3 + step)
        now = store.current_state(session)
        for subject in players + [None]:
            project_state(now, 'player', store.vision_view(now, campaign, 'player', subject))
        timings.append(perf_counter() - start)
    print(f'move and five audiences with heights: {median(timings) * 1000:.1f} ms')
    assert median(timings) < .1, timings


STAGE = {'id': 'stage', 'c': [0, 0, .2, 0, .2, 1, 0, 1], 'height': 2}
WALLS = [{'id': 'palisade', 'kind': 'wall', 'c': [.3, 0, .3, 1], 'height': 1},
         {'id': 'rampart', 'kind': 'wall', 'c': [.6, 0, .6, 1], 'height': None}]


class Codex(Sources):
    """The rules double of the lot 1, and a codex map drawn in the Studio (lot 2: zones and wall heights)."""

    def __init__(self, rules, zones=(STAGE,), walls=WALLS, wall_height=3):
        super().__init__(rules)
        self.layout = {'walls': list(walls), 'lights': [], 'difficult_terrain': [], 'elevation_zones': list(zones),
                       'wall_height': wall_height}

    async def map_layout(self, ref, context, rid):
        return json.loads(json.dumps(self.layout))


def scene(live, **codex):
    rules = Heights()
    live.app.state.rooms.sources = Codex(rules, **codex)
    tokens = {
        'alice': token(character(live, 'alice'), 'ALICE_HERO', 5, 3),
        'bob': token(character(live, 'bob'), 'BOB_HERO', 5, 8),
        'goblin': token('codex:npc/goblin', 'MID_GOBLIN', 8, 3, identified=True),
        'orc': token('codex:npc/orc', 'FAR_ORC', 15, 3, identified=True),
        'dragon': token('codex:monster/dragon', 'GM_DRAGON', 2, 6, visibility='gm'),
    }
    command = operation(1) | {'state': {'map': {'width': 20, 'height': 12, 'cell_size': 32, 'distance_per_cell': 5,
                                                'unit': 'ft'}, 'tokens': list(tokens.values()), 'phase': 'narrative'}}
    assert live.client.put(path(live, 'state'), headers=auth(live), json=command).status_code == 200
    response = live.client.put(path(live, 'walls'), headers=auth(live),
                               json=operation(state(live)['version']) | {'source': 'codex:map/fort'})
    assert response.status_code == 200, response.text
    return rules, {key: value['id'] for key, value in tokens.items()}


def names(who_state):
    return {t['name'].get('en') for t in who_state['tokens']}


def test_climbing_on_the_estrade_takes_its_altitude_and_sees_over_the_palisade_only(live):
    rules, ids = scene(live)
    assert 'MID_GOBLIN' not in names(state(live, 'alice'))
    # HA-6: on the estrade, the token takes its altitude; climbing it is the engine's (lot 1).
    move(live, ids['alice'], 3, 3)
    assert token_of(live, ids['alice'], 'alice')['altitude_m'] == 2
    climb = rules.requests[-1]['action']
    assert climb['movement_mode'] == 'walk' and climb['path'][-1] == {'x': 3, 'y': 3, 'altitude_m': 2}
    # HA-12: 2 m up, she looks over the 1 m palisade, not over the 3 m rampart; Bob, on the ground, still does not.
    alice = state(live, 'alice')
    assert 'MID_GOBLIN' in names(alice) and 'FAR_ORC' not in names(alice)
    assert 'MID_GOBLIN' not in names(state(live, 'bob'))
    # Walking on the estrade keeps its altitude without asking the engine; stepping off comes back to the ground.
    count = len(rules.requests)
    move(live, ids['alice'], 2, 4)
    assert len(rules.requests) == count and token_of(live, ids['alice'])['altitude_m'] == 2
    move(live, ids['alice'], 5, 4)
    assert 'altitude_m' not in token_of(live, ids['alice']) and 'MID_GOBLIN' not in names(state(live, 'alice'))


def test_players_learn_nothing_of_the_zones_nor_the_wall_heights(live):
    rules, ids = scene(live)
    move(live, ids['alice'], 3, 3)
    for who in ('alice', 'bob'):
        text = json.dumps(state(live, who))
        for secret in ('stage', 'elevation', 'palisade', 'rampart', 'GM_DRAGON', 'FAR_ORC'):
            assert secret not in text, (who, secret)
        assert live.client.get(path(live, 'walls'), headers=auth(live, who)).status_code == 403
    # HA-7: the GM reads the heights as the codex gave them, the map's default filling the walls without one.
    walls = live.client.get(path(live, 'walls'), headers=auth(live)).json()
    assert [(w['id'], w['height']) for w in walls['walls']] == [('palisade', 1), ('rampart', 3)]
    assert walls['elevation_zones'] == [STAGE]
    # The GM-only dragon on the estrade is never seen by anyone but the GM, altitude included.
    patch(live, ids['dragon'], {'altitude_m': 9})
    assert 'GM_DRAGON' not in json.dumps(state(live, 'alice')) and 'altitude_m": 9' not in json.dumps(state(live, 'alice'))


def test_a_map_without_zones_nor_wall_heights_sees_as_before(live):
    plain = [{k: v for k, v in w.items() if k != 'height'} for w in WALLS]
    rules, ids = scene(live, zones=(), walls=plain, wall_height=None)
    patch(live, ids['alice'], {'altitude_m': 9})  # the GM lifts her: walls without height still hide
    assert 'MID_GOBLIN' not in names(state(live, 'alice'))
    move(live, ids['bob'], 3, 8, who='bob')  # no estrade: a move on the ground never asks the engine
    assert 'altitude_m' not in token_of(live, ids['bob']) and rules.requests == []
    assert 'height' not in json.dumps(live.client.get(path(live, 'walls'), headers=auth(live)).json()['walls'])


def test_the_gm_places_or_creates_a_token_on_the_estrade_without_rules(live):
    rules, ids = scene(live)
    move(live, ids['goblin'], 1, 3, who='gm', override_speed=True)
    assert token_of(live, ids['goblin'])['altitude_m'] == 2 and rules.requests == []
    move(live, ids['goblin'], 1, 4, who='gm', override_speed=True, altitude_m=6)  # the GM's own altitude wins
    assert token_of(live, ids['goblin'])['altitude_m'] == 6
    created = live.client.post(path(live, 'tokens'), headers=auth(live), json=operation(state(live)['version']) | {
        'source_ref': 'codex:npc/archer', 'name': {'en': 'Archer'}, 'x': 2, 'y': 9, 'visibility': 'gm'})
    assert created.status_code == 200, created.text
    archer = next(t for t in state(live)['tokens'] if t['name']['en'] == 'Archer')
    assert archer['altitude_m'] == 2


def test_a_wall_on_the_estrade_hides_from_those_standing_on_it(live):
    hut = {'id': 'hut', 'kind': 'wall', 'c': [.05, 0, .05, .5], 'height': 1}  # x = 1, on the estrade: its top at 3 m
    rules, ids = scene(live, walls=WALLS + [hut])
    move(live, ids['goblin'], 0, 3, who='gm', override_speed=True)
    move(live, ids['alice'], 3, 3)
    assert token_of(live, ids['alice'])['altitude_m'] == 2 and 'MID_GOBLIN' not in names(state(live, 'alice'))


def test_tokens_already_on_the_estrade_stand_on_it_when_the_map_is_copied(live):
    rules, ids = scene(live)
    assert token_of(live, ids['dragon'])['altitude_m'] == 2  # placed at (2, 6) before the walls came
    assert 'altitude_m' not in token_of(live, ids['alice'])


def test_a_player_never_stands_inside_the_estrade(live):
    rules, ids = scene(live)
    move(live, ids['alice'], 3, 3, altitude_m=0)  # an altitude under its floor is raised to it
    assert token_of(live, ids['alice'])['altitude_m'] == 2


def test_a_flyer_above_the_estrade_lands_on_it(live):
    rules, ids = scene(live)
    patch(live, ids['dragon'], {'altitude_m': 9, 'visibility': 'public'})
    resolve(live, {'kind': 'apply_condition', 'condition': 'condition/prone', 'target': ids['dragon']})
    falls = [r for r in rules.requests if r['action']['kind'] == 'fall']
    assert falls[-1]['action'] == {'kind': 'fall', 'user': ids['dragon'], 'landing_altitude_m': 2}
    assert token_of(live, ids['dragon'])['altitude_m'] == 2  # 7 m fall, on the estrade
    # Standing on the estrade is not flying: knocked prone there, nobody falls.
    count = len(falls)
    move(live, ids['alice'], 3, 3)
    resolve(live, {'kind': 'apply_condition', 'condition': 'condition/prone', 'target': ids['alice']})
    hero = next(c for c in rules.requests[-1]['context']['creatures'] if c['id'] == ids['alice'])
    assert hero['position']['altitude_m'] == 2 and not hero.get('flying')
    assert len([r for r in rules.requests if r['action']['kind'] == 'fall']) == count
    assert token_of(live, ids['alice'])['altitude_m'] == 2


def test_the_gm_drops_a_creature_on_the_estrade(live):
    rules, ids = scene(live)
    patch(live, ids['dragon'], {'altitude_m': 9})
    resolve(live, {'kind': 'fall', 'user': ids['dragon']}, visibility='gm')
    assert rules.requests[-1]['action']['landing_altitude_m'] == 2 and token_of(live, ids['dragon'])['altitude_m'] == 2
