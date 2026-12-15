"""CDC Direction artistique, lot 4: clouds instead of a black mask (EX-DA-3, EX-DA-3b, EX-DA-5, CB-DA-1, §13).

Rendering only: the snapshots are the ones the real store projects for each screen, so nothing hidden reaches a
player (the orc stands in the unexplored part of a region map). The PixiJS layer draws volumetric clouds over what the
party has not discovered, a ring of fine hexagons along the edge of the discovered area and, on a map with walls, a
light line around what the characters see. Players: opaque, still on a phone; TV: drifting, dissipating as the party
advances; GM: semi-transparent, switched off for the session. Set TABLE_SCREENSHOTS=<dir> to keep the captures.
"""
import io
from uuid import uuid4

import pytest
from PIL import Image

from tests.test_fog_browser import views  # noqa: F401 (fixture: a map with walls, lot 7)
from tests.test_fog_browser import blueness, board_of, first, shade
from tests.test_modes_browser import ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

BOB, BRAM = 'user/bob', 'characters:character/bram'
LAYER = "document.querySelector('rpg-battlemap').shadowRoot.querySelector('canvas.vision-layer')"


def piece(ident, ref, name, x, y, **extra):
    return {'id': f'token/00000000-0000-4000-8000-00000000030{ident}', 'source_ref': ref, 'name': {'fr': name},
            'x': x, 'y': y, 'visibility': 'public'} | extra


@pytest.fixture(scope='module')
def region(tmp_path_factory):
    """A region map without walls (lot 1 fog): the party discovered the six west columns, then nine."""
    from rpg_table.battlemap import Versioned
    from rpg_table.state import State
    from rpg_table.store import Store
    store = Store('sqlite:///' + str(tmp_path_factory.mktemp('da4') / 'table.sqlite'))
    campaign = 'campaign/' + str(uuid4())
    store.create(SESSION, campaign)
    table = {k: v for k, v in state('exploration').items() if k in State.model_fields}
    table['map'] = table['map'] | {'kind': 'region', 'path': ['Ombreterre', 'Val de Brume']}
    table['tokens'] = [piece(1, HERO, 'Lyra', 2, 3), piece(2, BRAM, 'Bram', 1, 5),
                       piece(3, 'codex:npc/orc', 'Orque', 10, 3, identified=True)]
    table['elements'] = []
    owners = {HERO: ALICE, BRAM: BOB}
    views = {}
    for version, width in ((1, 6), (2, 9)):
        table['fog'] = {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': width, 'h': 8}], 'hidden': []}
        store.update_state(SESSION, campaign, 'gm', Versioned(operation_id=uuid4(), expected_version=version), owners,
                           transform=lambda _: State.model_validate(table), action='test')
        for who, role, subject in (('alice', 'player', ALICE), ('tv', 'player', None), ('gm', 'gm', GM)):
            views[who + ('2' if version == 2 else '')] = store.snapshot(SESSION, campaign, role=role, subject=subject, drawing=True)
    return views


def dataset(page, key):
    return page.evaluate(f"{LAYER}.dataset.{key}")


def hide_layer(page, hidden):
    page.evaluate(f"{LAYER}.style.display = '{'none' if hidden else ''}'")


def frames_in_a_second(page):
    return page.evaluate("""() => new Promise(done => { let count = 0; const original = window.requestAnimationFrame;
        window.requestAnimationFrame = callback => { count++; return original(callback); };
        setTimeout(() => { window.requestAnimationFrame = original; done(count); }, 1000); })""")


def test_player_phone_sees_still_opaque_clouds_instead_of_a_black_mask(server, browser, region):
    alice = region['alice']
    assert 'Orque' not in str(alice)  # filtered by the server: the clouds only draw over it
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, alice)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').click()
    board = board_of(page)
    # The clouds replace the flat black mask of the lot 1 fog (EX-DA-3).
    assert page.evaluate("""getComputedStyle(document.querySelector('rpg-battlemap').shadowRoot
        .querySelector('.reveal-fog')).display""") == 'none'
    # On a phone the clouds stand still by default (EX-DA-5): nothing is drawn while nothing changes.
    assert dataset(page, 'tier') == 'fixed'
    assert frames_in_a_second(page) < 5
    # A ring of fine hexagons borders the discovered area (EX-DA-3).
    assert int(dataset(page, 'hexes')) > 0
    width, height = alice['map']['width'], alice['map']['height']
    hide_layer(page, True)
    bare_clear, bare_blue, bare_dark = shade(page, board, width, height, (1, 7)), blueness(page, board, width, (10, 6)), shade(page, board, width, height, (10, 6))
    hide_layer(page, False)
    assert abs(shade(page, board, width, height, (1, 7)) - bare_clear) < 2
    # Unexplored: under opaque clouds (blue-grey night, lit wisps), not the bare board.
    assert blueness(page, board, width, (10, 6)) > bare_blue + 3
    assert abs(shade(page, board, width, height, (10, 6)) - bare_dark) > 3
    close = page.get_by_role('button', name='Fermer la carte').bounding_box()
    assert close['height'] >= 44, close
    assert 'Orque' not in page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.innerHTML + document.body.innerHTML")
    table.shot('da4-nuages-joueur-390')
    assert not table.errors, table.errors
    page.close()


def test_tv_clouds_drift_and_dissipate_as_the_party_advances(server, browser, region):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script("Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8})")
    table = Table(page, 'gm', GM, region['tv'])
    page.goto(f'{server}/sessions/{SESSION}/tv')
    board = board_of(page)
    # The clouds drift on the TV; without a GPU (CI, NAS) it may already have judged itself too slow (still clouds).
    assert dataset(page, 'tier') == 'full' or dataset(page, 'downgrades') == '1'
    page.wait_for_function(f"{LAYER}.dataset.fps")
    table.shot('da4-nuages-tv')
    width, height = region['tv']['map']['width'], region['tv']['map']['height']
    target = (7, 6)
    # The cover's night blue, not the brightness: the drifting wisps leave darker gaps as dark as the bare board.
    before = blueness(page, board, width, target)
    table.push('state.updated', {'state': region['tv2'], 'version': region['tv2']['version']}, 4)
    # The clouds over the newly discovered cells thin out over a moment instead of vanishing at once (EX-DA-3).
    page.wait_for_function(f"{LAYER}.dataset.fading === '1'", timeout=2000)
    page.wait_for_function(f"{LAYER}.dataset.fading === '0'", timeout=5000)
    after = shade(page, board, width, height, target), blueness(page, board, width, target)
    hide_layer(page, True)
    bare = shade(page, board, width, height, target), blueness(page, board, width, target)
    hide_layer(page, False)
    assert abs(after[0] - bare[0]) < 2 and abs(after[1] - bare[1]) < 2, (after, bare)
    assert before > bare[1] + 3, (before, bare)
    table.shot('da4-nuages-tv-dissipes')
    assert not table.errors, table.errors
    page.close()


def test_gm_clouds_are_switched_off_for_the_session_and_unseen_creatures_marked(server, browser, region):
    gm = region['gm']
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, gm)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('rpg-battlemap .token', has_text='Orque').wait_for()
    page.evaluate("document.querySelector('rpg-battlemap').scrollIntoView()")
    board = board_of(page)
    width, height = gm['map']['width'], gm['map']['height']
    # MJ-7: what the party cannot see is marked on the GM's map, in words too.
    orc = page.locator('rpg-battlemap .token', has_text='Orque')
    assert 'unseen' in orc.get_attribute('class') and 'caché aux joueurs' in orc.get_attribute('aria-label')
    assert 'unseen' not in page.locator('rpg-battlemap .token', has_text='Lyra').get_attribute('class')
    # Same rules as the server: a big creature partly in a revealed area reaches the players; touching an area the GM
    # always hides, it does not.
    unseen = "document.querySelector('rpg-battlemap').shadowRoot.querySelector('.token[aria-label^=\"Orque\"]').classList.contains('unseen')"
    move = "(fog) => { const map = document.querySelector('rpg-battlemap'); map.snapshot = {...map.snapshot, fog: {...map.snapshot.fog, ...fog}, tokens: map.snapshot.tokens.map(t => t.name.fr === 'Orque' ? {...t, x: 5, size: 2} : t)}; }"
    page.evaluate("window.scripted = document.querySelector('rpg-battlemap').snapshot")
    page.evaluate(move, {})
    assert not page.evaluate(unseen)
    page.evaluate(move, {'hidden': [{'x': 6, 'y': 0, 'w': 1, 'h': 1}]})
    assert not page.evaluate(unseen)  # not on the creature's footprint (rows 3 and 4)
    page.evaluate(move, {'hidden': [{'x': 6, 'y': 4, 'w': 1, 'h': 1}]})
    assert page.evaluate(unseen)
    page.evaluate("document.querySelector('rpg-battlemap').snapshot = window.scripted")
    # Semi-transparent by default: the GM still reads the map under the clouds.
    clouded = shade(page, board, width, height, (10, 6))
    toggle = page.get_by_label('Nuages des joueurs (ce que voit le groupe)')
    assert toggle.is_checked()
    toggle.uncheck()
    page.wait_for_timeout(300)
    clear = shade(page, board, width, height, (10, 6))
    hide_layer(page, True)
    bare = shade(page, board, width, height, (10, 6))
    hide_layer(page, False)
    assert abs(clear - bare) < 2 and abs(clouded - bare) > 3, (clouded, clear, bare)
    # The SVG mask of lot 1 does not come back either: switched off means the bare map.
    assert page.evaluate("""getComputedStyle(document.querySelector('rpg-battlemap').shadowRoot
        .querySelector('.reveal-fog')).display""") == 'none'
    # Kept for this session only (a reload does not bring them back; another session starts with them).
    assert page.evaluate(f"localStorage.getItem('rpg-table.vision.clouds.{SESSION}')") == '0'
    assert page.evaluate("localStorage.getItem('rpg-table.vision.clouds')") is None
    page.reload()
    page.locator('rpg-battlemap .token', has_text='Orque').wait_for()
    assert not page.get_by_label('Nuages des joueurs (ce que voit le groupe)').is_checked()
    page.get_by_label('Nuages des joueurs (ce que voit le groupe)').check()
    page.evaluate("document.querySelector('rpg-battlemap').scrollIntoView()")
    board_of(page)
    table.shot('da4-nuages-mj')
    assert not table.errors, table.errors
    page.close()


def test_battlemap_outlines_what_the_characters_see(server, browser, views):  # noqa: F811
    """CB-DA-1: clouds over what the characters do not see, the visible area bordered by a light line."""
    alice = views['alice']
    cells, width, height = alice['vision']['cells'], alice['map']['width'], alice['map']['height']
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'player', ALICE, alice)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Voir la carte').click()
    board = board_of(page)
    assert int(dataset(page, 'sight')) > 0 and int(dataset(page, 'hexes')) > 0
    # An edge between a visible cell and an explored one, out of sight: the line is brighter than the bare grid there.
    x, y = next((x, y) for y in range(1, height - 1) for x in range(width - 1)
                if cells[y * width + x] == '2' and cells[y * width + x + 1] == '1'
                and cells[(y - 1) * width + x] == cells[(y + 1) * width + x] == '2')
    size = board['w'] / width
    clip = {'x': board['x'] + (x + 1) * size - 3, 'y': board['y'] + (y + .5) * size - 3, 'width': 6, 'height': 6}
    peak = lambda: max(Image.open(io.BytesIO(page.screenshot(clip=clip))).convert('L').getdata())  # noqa: E731
    lined = peak()
    hide_layer(page, True)
    bare = peak()
    hide_layer(page, False)
    assert lined > bare + 30, (lined, bare)
    page.close()
    # MJ-7 on the GM's map: Bram sees the orc; out of the party's sight it is marked, until a character spots it
    # (players then get its silhouette: not hidden any more).
    gm = views['gm']
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, gm)
    page.goto(f'{server}/sessions/{SESSION}')
    orc = page.locator('rpg-battlemap .token', has_text='Orque')
    orc.wait_for()
    assert 'unseen' not in orc.get_attribute('class')
    hidden = first(gm['vision']['cells'], '0', width)
    change = """(change) => { const map = document.querySelector('rpg-battlemap');
        map.snapshot = {...map.snapshot, tokens: map.snapshot.tokens.map(t => t.name.fr === 'Orque' ? {...t, ...change} : t)}; }"""
    page.evaluate(change, {'x': hidden[0], 'y': hidden[1]})
    assert 'unseen' in orc.get_attribute('class') and 'caché aux joueurs' in orc.get_attribute('aria-label')
    page.evaluate(change, {'spotted_by': [HERO]})
    assert 'unseen' not in orc.get_attribute('class') and 'caché' not in orc.get_attribute('aria-label')
    assert first(cells, '0', width)  # some clouds too
    table.shot('da4-ligne-de-vue')
    assert not table.errors, table.errors
    page.close()
