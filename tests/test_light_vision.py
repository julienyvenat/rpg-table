"""Light and darkvision (CDC Murs, portes, vision et éclairage, lot 4, MV-14, MV-15, MV-17): what a token sees."""
from rpg_table.vision import BRIGHT, DARK, DIM, Walls, ambiance_of, lighting, perceive


def wall(ident, x0, y0, x1, y1, kind='wall', **extra):
    return {'id': ident, 'kind': kind, 'c': [x0, y0, x1, y1]} | extra


def cells(mask):
    return {(x, y) for y, row in enumerate(mask.tolist()) for x, value in enumerate(row) if value}


def hero(x, y, size=1):
    return {'x': x, 'y': y, 'size': size}


def torch(x, y, bright=20, dim=40):
    """A light at the centre of the cell (x, y), radii in feet."""
    return {'x': x + .5, 'y': y + .5, 'bright': bright, 'dim': dim}


def test_ambiance_follows_the_clock_unless_forced():
    hour = 3600
    assert ambiance_of(None, 12 * hour) == 'day'
    assert ambiance_of(None, 6 * hour + 1800) == 'dusk' and ambiance_of(None, 19 * hour) == 'dusk'
    assert ambiance_of(None, 0) == 'night' and ambiance_of(None, 23 * hour) == 'night'
    assert ambiance_of(None, 86400 + 12 * hour) == 'day'  # day 2, noon
    assert ambiance_of('underground', 12 * hour) == 'underground'
    assert ambiance_of('night', 12 * hour) == 'night'


def test_ambient_light_by_ambiance():
    index = Walls([], 10, 10)
    assert (lighting(index, [], 'day', 5) == BRIGHT).all()
    assert (lighting(index, [], 'dusk', 5) == DIM).all()
    assert (lighting(index, [], 'night', 5) == DARK).all()
    assert (lighting(index, [], 'underground', 5) == DARK).all()


def test_a_light_gives_bright_then_dim_light_and_stops_at_walls():
    # Torch at (2, 5): 20 ft bright (4 cells), 40 ft dim (8 cells); a wall at x = 5 hides the right side.
    levels = lighting(Walls([wall('w', .5, 0, .5, 1)], 10, 10), [torch(2, 5)], 'night', 5)
    assert levels[5, 2] == BRIGHT and levels[5, 4] == BRIGHT
    assert levels[0, 2] == DIM  # 25 ft away
    assert levels[5, 6] == DARK  # behind the wall
    open_levels = lighting(Walls([], 20, 10), [torch(2, 5)], 'night', 5)
    assert open_levels[5, 9] == DIM and open_levels[5, 11] == DARK


def test_without_darkvision_a_character_in_the_dark_sees_only_its_light():
    index = Walls([], 20, 1)
    dark = lighting(index, [], 'night', 5)
    visible, level, _ = perceive(index, hero(0, 0), dark, 5, None)
    assert cells(visible) == {(0, 0)}  # its own cell only
    lit = lighting(index, [torch(0, 0)], 'night', 5)
    visible, level, _ = perceive(index, hero(0, 0), lit, 5, None)
    assert cells(visible) == {(x, 0) for x in range(9)}  # 40 ft of light: cells 0 to 8
    assert level[0, 3] == BRIGHT and level[0, 6] == DIM


def test_with_darkvision_a_character_sees_in_the_dark_within_its_range_as_dim_light():
    index = Walls([], 20, 1)
    dark = lighting(index, [], 'night', 5)
    visible, level, _ = perceive(index, hero(0, 0), dark, 5, 60)
    assert cells(visible) == {(x, 0) for x in range(13)}  # 60 ft: centres up to 12.5 cells
    assert level[0, 5] == DIM
    dusk = lighting(index, [], 'dusk', 5)
    visible, level, _ = perceive(index, hero(0, 0), dusk, 5, 60)
    assert level[0, 5] == BRIGHT and level[0, 15] == DIM  # dim light seen as bright within range only
    assert len(cells(visible)) == 20


def test_darkvision_does_not_see_through_walls():
    index = Walls([wall('w', .5, 0, .5, 1)], 10, 10)
    visible, _, _ = perceive(index, hero(1, 5), lighting(index, [], 'night', 5), 5, 120)
    assert not any(x >= 5 for x, _ in cells(visible))


def test_a_light_seen_from_afar_shows_its_lit_area():
    # A brazier lights the far end of a dark corridor: the character sees that area, not the dark cells between.
    index = Walls([], 30, 1)
    levels = lighting(index, [torch(25, 0, 5, 10)], 'night', 5)
    visible, _, _ = perceive(index, hero(0, 0), levels, 5, None)
    assert cells(visible) == {(0, 0)} | {(x, 0) for x in range(23, 28)}


def test_a_creature_is_seen_clearly_in_bright_light_or_within_darkvision_else_as_a_silhouette():
    index = Walls([], 20, 1)
    dusk = lighting(index, [], 'dusk', 5)
    _, _, clear = perceive(index, hero(0, 0), dusk, 5, None)
    assert cells(clear) == set()  # dim light everywhere: silhouettes only
    _, _, clear = perceive(index, hero(0, 0), lighting(index, [], 'night', 5), 5, 30)
    assert cells(clear) == {(x, 0) for x in range(7)}  # darkness seen as dim within 30 ft: clear enough
