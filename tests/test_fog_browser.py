"""Browser rendering of the vision (CDC Murs, portes, vision et éclairage, lot 7, MV-11, MV-13, MV-28, §13).

The screens are scripted (test_modes_browser) with the snapshots the real store projects on a map with walls: Lyra
(Alice) first stood in the west room, then stepped behind its wall, so some cells are explored out of sight. The
PixiJS layer draws exactly `vision.cells`: opaque clouds on the unexplored cells for the player and the TV, grey on the
explored ones, nothing on the visible ones; the GM's clouds are semi-transparent and can be switched off. Pixels are
read from screenshots; the frame rate of the drifting clouds is measured (§7: 30 i/s on a phone, 60 on TV and PC)."""
import io
from uuid import uuid4

import pytest
from PIL import Image

from tests.test_modes_browser import ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

BOB, BRAM = 'user/bob', 'characters:character/bram'


def piece(ident, ref, name, x, y, **extra):
    return {'id': f'token/00000000-0000-4000-8000-00000000020{ident}', 'source_ref': ref, 'name': {'fr': name},
            'x': x, 'y': y, 'visibility': 'public'} | extra


@pytest.fixture(scope='module')
def views(tmp_path_factory):
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State
    from rpg_table.store import Store
    store = Store('sqlite:///' + str(tmp_path_factory.mktemp('fog') / 'table.sqlite'))
    campaign = 'campaign/' + str(uuid4())
    store.create(SESSION, campaign)
    table = {k: v for k, v in state('exploration').items() if k in State.model_fields}
    table['fog'] = {'enabled': False, 'revealed': [], 'hidden': []}
    table['tokens'] = [piece(1, HERO, 'Lyra', 2, 3), piece(2, BRAM, 'Bram', 10, 1),
                       piece(3, 'codex:npc/orc', 'Orque', 11, 6, identified=True)]
    # 12 x 8: a wall at x = 8 (the east room), and a short wall at x = 4 on the top rows (a nook).
    walls = [{'id': 'east', 'kind': 'wall', 'c': [8 / 12, 0, 8 / 12, 1]},
             {'id': 'nook', 'kind': 'wall', 'c': [4 / 12, 0, 4 / 12, 3 / 8]}]
    owners = {HERO: ALICE, BRAM: BOB}
    write = lambda db, room, row, current: store.write_walls(db, campaign, current, walls)  # noqa: E731
    for version, finish in ((1, None), (2, write)):
        store.update_state(SESSION, campaign, 'gm', Versioned(operation_id=uuid4(), expected_version=version), owners,
                           transform=lambda _: State.model_validate(table), finish=finish, action='test')
    # Lyra steps into the nook's shadow: part of the west room is now explored, out of sight.
    table['tokens'][0] = piece(1, HERO, 'Lyra', 3, 0)
    store.update_state(SESSION, campaign, 'gm', Versioned(operation_id=uuid4(), expected_version=3), owners,
                       transform=lambda _: State.model_validate(table), action='test')
    return {who: store.snapshot(SESSION, campaign, role=role, subject=subject, drawing=True)
            for who, role, subject in (('alice', 'player', ALICE), ('tv', 'player', None), ('gm', 'gm', GM))}


def first(cells, state, width):
    """A cell in this state whose eight neighbours share it: the soft edges between states never reach its centre."""
    height = len(cells) // width
    at = lambda x, y: cells[y * width + x] if 0 <= x < width and 0 <= y < height else state  # noqa: E731
    return next((x, y) for y in range(height) for x in range(width)
                if all(at(x + dx, y + dy) == state for dx in (-1, 0, 1) for dy in (-1, 0, 1)))


def board_of(page):
    page.wait_for_function("document.querySelector('rpg-battlemap')?.shadowRoot.querySelector('canvas.vision-layer')")
    page.wait_for_timeout(400)  # the first frame
    return page.evaluate("""() => { const r = document.querySelector('rpg-battlemap').shadowRoot.querySelector('.board')
        .getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; }""")


def shade(page, board, width, height, cell):
    """Mean brightness (0-255) around the centre of a cell, on screen."""
    size = board['w'] / width
    x, y = board['x'] + (cell[0] + .5) * size, board['y'] + (cell[1] + .5) * size
    image = Image.open(io.BytesIO(page.screenshot(clip={'x': x - 3, 'y': y - 3, 'width': 6, 'height': 6})))
    pixels = list(image.convert('L').getdata())
    return sum(pixels) / len(pixels)


def blueness(page, board, width, cell):
    """Blue minus red around the centre of a cell: the clouds are night blue and their wisps blue-grey, the board grey."""
    size = board['w'] / width
    x, y = board['x'] + (cell[0] + .5) * size, board['y'] + (cell[1] + .5) * size
    pixels = list(Image.open(io.BytesIO(page.screenshot(clip={'x': x - 3, 'y': y - 3, 'width': 6, 'height': 6}))).convert('RGB').getdata())
    return sum(b - r for r, _, b in pixels) / len(pixels)


def test_the_player_sees_clouds_grey_and_clear_cells(server, browser, views):
    alice = views['alice']
    cells, width, height = alice['vision']['cells'], alice['map']['width'], alice['map']['height']
    assert {'0', '1', '2'} <= set(cells), cells
    assert 'Orque' not in str(alice)  # nothing hidden reaches the page (MV-27, MV-28)
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, alice)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').click()
    board = board_of(page)
    picks = [first(cells, state, width) for state in '210']
    layer = "document.querySelector('rpg-battlemap').shadowRoot.querySelector('canvas.vision-layer').style.display="
    page.evaluate(layer + "'none'")
    bare = [shade(page, board, width, height, cell) for cell in picks]
    page.evaluate(layer + "''")
    visible, explored = (shade(page, board, width, height, cell) for cell in picks[:2])
    # Each cell against the same cell without the layer: the visible one is untouched, the explored one greyed (darker),
    # the unexplored one under the night clouds (their wisps drift: brightness varies, their blue does not).
    assert abs(visible - bare[0]) < 2, (visible, bare)
    assert explored < bare[1] - 5, (explored, bare)
    page.evaluate(layer + "'none'")
    board_blue = blueness(page, board, width, picks[2])
    page.evaluate(layer + "''")
    assert blueness(page, board, width, picks[2]) > board_blue + 3, board_blue
    # Nothing hidden in the page either: no name, no position of the orc, in the map or anywhere else.
    assert 'Orque' not in page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.innerHTML + document.body.innerHTML")
    # Over the map and the grid, under the tokens: Lyra stays on top of her own clouds.
    order = page.evaluate("""() => { const b = document.querySelector('rpg-battlemap').shadowRoot.querySelector('.board');
        const kids = [...b.children]; return [kids.findIndex(k => k.classList.contains('vision-layer')),
        kids.findIndex(k => k.classList.contains('token'))]; }""")
    assert 0 <= order[0] < order[1], order
    table.shot('nuages-joueur-390')
    # Closing the map gives the layer back: no canvas, no frame drawn any more (a phone's battery, §7).
    page.get_by_role('button', name='Fermer la carte').click()
    page.wait_for_timeout(300)
    frames = page.evaluate("""() => new Promise(done => { let count = 0; const original = window.requestAnimationFrame;
        window.requestAnimationFrame = callback => { count++; return original(callback); };
        setTimeout(() => { window.requestAnimationFrame = original; done(count); }, 1000); })""")
    assert frames < 5, frames
    # Opened again, it is drawn again.
    page.get_by_role('button', name='Voir la carte').click()
    board_of(page)
    assert not table.errors, table.errors
    page.close()


def test_the_gm_clouds_are_semi_transparent_and_can_be_switched_off(server, browser, views):
    gm = views['gm']
    cells, width, height = gm['vision']['cells'], gm['map']['width'], gm['map']['height']
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, gm)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('rpg-battlemap .token', has_text='Orque').wait_for()
    page.evaluate("document.querySelector('rpg-battlemap').scrollIntoView()")
    board = board_of(page)
    target = first(cells, '0', width)
    clouded = shade(page, board, width, height, target)
    toggle = page.get_by_label('Nuages des joueurs (ce que voit le groupe)')
    assert toggle.is_checked()
    toggle.uncheck()
    page.wait_for_timeout(300)
    clear = shade(page, board, width, height, target)
    layer = "document.querySelector('rpg-battlemap').shadowRoot.querySelector('canvas.vision-layer').style.display="
    page.evaluate(layer + "'none'")
    bare = shade(page, board, width, height, target)
    page.evaluate(layer + "''")
    assert abs(clear - bare) < 2, (clear, bare)  # switched off: the GM sees the bare map
    assert abs(clouded - bare) > 3, (clouded, bare)
    assert page.evaluate(f"localStorage.getItem('rpg-table.vision.clouds.{SESSION}')") == '0'  # this session (DA lot 4)
    toggle.check()
    page.wait_for_timeout(300)
    table.shot('nuages-mj')
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('screen', ['tv', 'phone'])
def test_the_drifting_clouds_keep_their_frame_rate(server, browser, views, screen):
    """§7: measured frames per second of the cloud layer. Without a GPU (CI, NAS) the device may be judged too slow:
    the clouds then stand still (tier `fixed`), which is the expected fallback, never a frozen page. On a phone the
    clouds stand still from the start (CDC Direction artistique, lot 4, EX-DA-5): no frame to measure."""
    phone = screen == 'phone'
    page = browser.new_page(viewport={'width': 390, 'height': 844} if phone else {'width': 1920, 'height': 1080},
                            is_mobile=phone, has_touch=phone)
    page.add_init_script("Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8})")
    table = Table(page, 'gm' if not phone else 'player', GM if not phone else ALICE, views['tv' if not phone else 'alice'])
    page.goto(f'{server}/sessions/{SESSION}' + ('/tv' if not phone else ''))
    if phone:
        page.get_by_role('button', name='Voir la carte').click()
    board_of(page)
    page.wait_for_timeout(3500)
    layer = page.evaluate("Object.assign({}, document.querySelector('rpg-battlemap').shadowRoot.querySelector('canvas.vision-layer').dataset)")
    if phone:
        assert layer['tier'] == 'fixed' and 'fps' not in layer, layer
        assert not table.errors, table.errors
        page.close()
        return
    fps = layer.get('fps')
    assert fps is not None
    print(f'\n{screen}: {fps} i/s')
    assert int(fps) > 0
    assert not table.errors, table.errors
    page.close()
