"""Browser, 390 px (CDC Mesure des distances, lot 4, MD-15): the difficult cells are hatched on the map for the player and
the GM; the GM draws a zone of difficult terrain with a finger and removes it from the list. The screens are scripted
(test_modes_browser) with the snapshots the store projects (`difficult_terrain`, tested by role in test_difficult_terrain)."""
from tests.test_modes_browser import open_tool, see_map, ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

WIDTH, HEIGHT = 12, 8
MUD = {(5, 2), (6, 2), (5, 3), (6, 3)}


def mask(cells):
    return ''.join('1' if (i % WIDTH, i // WIDTH) in cells else '0' for i in range(WIDTH * HEIGHT))


def hatched(page):
    """Cells drawn by the terrain layer of the map, as (x, y)."""
    page.wait_for_function("document.querySelector('rpg-battlemap')?.shadowRoot.querySelector('.terrain-layer path')")
    d = page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.terrain-layer path').getAttribute('d')")
    return {tuple(int(v) for v in part.split('h')[0].split()) for part in d.split('M') if part}


def test_the_player_sees_the_mud_and_has_no_drawing_tool(server, browser):
    snapshot = state('exploration') | {'difficult_terrain': {'cells': mask(MUD)}}
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, snapshot)
    page.goto(f'{server}/sessions/{SESSION}')
    see_map(page)
    assert hatched(page) == MUD
    assert not page.get_by_role('button', name='Terrain difficile').is_visible()
    assert table.errors == []
    page.close()


def test_the_gm_draws_difficult_terrain_and_removes_it(server, browser):
    zone = {'id': 'boue', 'c': [5 / 12, 2 / 8, 7 / 12, 2 / 8, 7 / 12, 4 / 8, 5 / 12, 4 / 8]}
    snapshot = state('exploration', gm=True) | {'difficult_terrain': {'zones': [zone], 'cells': mask(MUD)}}
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'gm', GM, snapshot)
    page.goto(f'{server}/sessions/{SESSION}')
    assert hatched(page) == MUD
    page.get_by_role('button', name='Terrain difficile', exact=True).click()
    board = page.evaluate("""() => { const r = document.querySelector('rpg-battlemap').shadowRoot.querySelector('.board')
        .getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; }""")
    cell = board['w'] / WIDTH
    at = lambda x, y: (board['x'] + (x + .5) * cell, board['y'] + (y + .5) * cell)  # noqa: E731
    page.mouse.move(*at(1, 5))
    page.mouse.down()
    page.mouse.move(*at(3, 6), steps=5)
    page.mouse.up()
    page.wait_for_function("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.status').textContent.includes('Terrain difficile envoyé')")
    [drawn] = [c for c in table.sent if c['type'] == 'terrain.update']
    zones = drawn['payload']['difficult_terrain']
    assert zones[0] == zone and len(zones) == 2 and drawn['payload']['expected_version'] == snapshot['version']
    assert zones[1]['c'] == [1 / 12, 5 / 8, 4 / 12, 5 / 8, 4 / 12, 7 / 8, 1 / 12, 7 / 8]
    # The GM panel lists the zones; « Retirer » sends the list without it.
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')  # YVE-555 : la liste des zones est dans ☰ Règles
    page.get_by_role('heading', name='Terrain difficile').scroll_into_view_if_needed()
    page.get_by_role('button', name='Retirer', exact=True).click()
    removed = [c for c in table.sent if c['type'] == 'terrain.update'][-1]
    assert removed['payload']['difficult_terrain'] == []
    assert table.errors == []
    page.close()
