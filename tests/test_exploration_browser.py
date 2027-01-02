"""CDC Direction artistique, lot 2: exploration map on the TV and the GM tablet (EX-DA-1, EX-DA-2, EX-DA-4).

Same scripted table as test_modes_browser.py. Checks the very discreet hexagonal grid on a region map, the square
grid back in combat, places as diamonds, the gold party pin, the breadcrumb and the fallback when the image is missing.
Set TABLE_SCREENSHOTS=<dir> to keep the captures (docs/proofs/da-lot2/).
"""
import pytest

from tests.test_modes_browser import back_to_table, open_tool, see_map, COMBAT, GM, SESSION, Table, browser, server, state, token  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PATH = ['Ombreterre', 'Val de Brume', 'Auberge du Gué']
PAINTED = 'media:asset/22222222-2222-4222-8222-222222222222'
BRAM = token(4, 'characters:character/bram', 'Bram', 4, 5, owner='user/bob')


def region(mode='exploration', *, gm=False, kind='region', asset_ref=None, version=6, **extra):
    value = state(mode, gm=gm, version=version, **extra)
    value['map'] |= {'kind': kind, 'path': PATH, 'asset_ref': asset_ref}
    value['tokens'] = value['tokens'] + [BRAM]
    value['elements'] = value['elements'] + [
        {'id': 'element/00000000-0000-4000-8000-0000000000e3', 'kind': 'place', 'label': {'fr': 'Le moulin'}, 'detail': '',
         'x': 9, 'y': 2, 'visibility': 'public'}] + ([
        {'id': 'element/00000000-0000-4000-8000-0000000000e4', 'kind': 'place', 'label': {'fr': 'Ruines cachées'}, 'detail': '',
         'x': 10, 'y': 6, 'visibility': 'gm', 'visited': False}] if gm else [])
    return value


def painted_png():
    """Synthetic stand-in for a painted region map (no real image in the repos; never fetched from the Internet)."""
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFilter
    image = Image.new('RGB', (480, 320), (58, 74, 52))
    draw = ImageDraw.Draw(image)
    for box, colour in (((-60, 180, 260, 420), (92, 104, 70)), ((300, -40, 560, 150), (112, 98, 78)), ((180, 60, 330, 200), (70, 92, 60))):
        draw.ellipse(box, fill=colour)
    draw.line([(0, 120), (120, 150), (220, 230), (480, 260)], fill=(64, 96, 120), width=14)
    out = BytesIO(); image.filter(ImageFilter.GaussianBlur(6)).save(out, 'PNG')
    return out.getvalue()


def board(page):
    return page.evaluate("""() => { const map = document.querySelector('rpg-battlemap'), root = map.shadowRoot;
        const b = root.querySelector('.board'), grid = root.querySelector('.grid'), pin = root.querySelector('.party-pin');
        const look = getComputedStyle(b), lines = getComputedStyle(grid);
        return {exploration: map.hasAttribute('exploration'), hex: map.hasAttribute('hexgrid'), image: look.backgroundImage,
          color: look.backgroundColor, grid: lines.display === 'none' ? 'none' : lines.backgroundImage,
          places: [...root.querySelectorAll('.element.place')].map(n => n.textContent),
          pin: pin && {left: pin.style.left, top: pin.style.top, color: getComputedStyle(pin).color, label: pin.getAttribute('aria-label')}}; }""")


def test_tv_region_map_has_hex_grid_places_pin_and_breadcrumb(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    image = painted_png()
    page.route('**/assets/*/file*', lambda route: route.fulfill(status=200, content_type='image/png', body=image))
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('state.updated', {'state': region(asset_ref=PAINTED), 'version': 6}, 4)
    crumbs = page.locator('nav.breadcrumb')
    crumbs.wait_for()
    assert crumbs.get_attribute('aria-label') == "Fil d'Ariane"
    assert [item.inner_text() for item in crumbs.locator('li').all()] == PATH
    assert crumbs.locator('[aria-current="location"]').inner_text() == 'Auberge du Gué'
    seen = board(page)
    # EX-DA-1: the painted image; EX-DA-2: a very discreet hexagonal grid over the region.
    assert seen['exploration'] and seen['hex'] and PAINTED.split('/')[1] in seen['image']
    assert 'data:image/svg+xml' in seen['grid'] and 'linear-gradient' not in seen['grid']
    # EX-DA-4: public places in diamonds with their name; the gold party pin between Lyra (2,3) and Bram (4,5), above Lyra.
    assert seen['places'] == ['Le moulin']
    assert seen['pin'] == {'left': '140px', 'top': '120px', 'color': 'rgb(212, 175, 100)', 'label': 'Position du groupe'}
    table.shot('tv-exploration-region')
    # Combat keeps the square grid, even on the same map (Julien, 01/12/2026).
    table.push('state.updated', {'state': region('combat', combat=COMBAT, version=7), 'version': 7}, 5)
    page.locator('.initiative-list li.active', has_text='Lyra').wait_for()
    seen = board(page)
    assert not seen['hex'] and 'linear-gradient' in seen['grid'] and seen['pin'] is None
    assert page.locator('nav.breadcrumb').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_missing_image_falls_back_to_neutral_background_and_grid(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('state.updated', {'state': region(), 'version': 6}, 4)
    page.locator('nav.breadcrumb').wait_for()
    seen = board(page)
    # Repli : fond neutre de la charte et grille seule.
    assert seen['image'] == 'none' and seen['color'] == 'rgb(31, 31, 37)' and 'svg' in seen['grid']
    table.shot('tv-exploration-sans-image')
    # A place map (top view) keeps a square grid; a world map has none.
    table.push('state.updated', {'state': region(kind='place', version=7), 'version': 7}, 5)
    page.wait_for_function("!document.querySelector('rpg-battlemap').hasAttribute('hexgrid')")
    assert 'linear-gradient' in board(page)['grid']
    table.push('state.updated', {'state': region(kind='world', version=8), 'version': 8}, 6)
    page.wait_for_function("document.querySelector('rpg-battlemap').hasAttribute('gridless')")
    assert board(page)['grid'] == 'none' and board(page)['pin']
    assert not table.errors, table.errors
    page.close()


def test_gm_sets_map_level_and_breadcrumb_and_sees_hidden_places(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, region(gm=True, kind=None, version=5) | {'map': state()['map']})
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.gm-bar .mode-button.current', has_text='Exploration').wait_for()
    assert page.locator('nav.breadcrumb').count() == 0
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')  # YVE-555 : le niveau de carte est dans ☰ Règles
    settings = page.locator('.map-level')
    settings.get_by_label('Type de carte').select_option('region')
    settings.get_by_label('Monde', exact=True).fill('Ombreterre')
    settings.get_by_label('Région', exact=True).fill(' Val de Brume ')
    settings.get_by_label('Lieu', exact=True).fill('')
    settings.get_by_role('button', name='Appliquer').click()
    sent = table.command('map.update')['payload']
    assert sent['expected_version'] == 5
    assert sent['map'] == state()['map'] | {'kind': 'region', 'path': ['Ombreterre', 'Val de Brume']}
    table.push('state.updated', {'state': region(gm=True), 'version': 6}, 4)
    back_to_table(page)
    page.locator('nav.breadcrumb li', has_text='Auberge du Gué').wait_for()
    seen = board(page)
    assert seen['hex'] and seen['places'] == ['Le moulin', 'Ruines cachées']
    assert page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.element.place.hidden').textContent") == 'Ruines cachées'
    table.shot('gm-exploration-region')
    assert not table.errors, table.errors
    page.close()


def test_player_phone_map_shows_breadcrumb_without_overflow(server, browser):
    from tests.test_modes_browser import ALICE
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, region(version=5))
    page.goto(f'{server}/sessions/{SESSION}')
    see_map(page)
    crumbs = page.locator('.map-screen nav.breadcrumb')
    crumbs.wait_for()
    assert [item.inner_text() for item in crumbs.locator('li').all()] == PATH
    assert board(page)['hex'] and page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('player-carte-390')
    assert not table.errors, table.errors
    page.close()


def test_player_phone_visible_clock_keeps_top_bar_inside_screen(server, browser):
    """YVE-327: with the game clock shown, the top bar ran past 390 px and widened the layout viewport (innerWidth follows it, so
    the screen width is the literal 390)."""
    from tests.test_modes_browser import ALICE, touch_targets_ok
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, region(version=5) | {'clock': {'seconds': 93784, 'visible': True}})
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Menu', exact=True).click()  # YVE-552 : l'heure du jeu est le sous-titre de ☰ Ma fiche et mes jets
    page.locator('.game-clock').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= 390'), page.evaluate('document.documentElement.scrollWidth')
    assert touch_targets_ok(page, '.bar button, .fx-settings summary')
    page.keyboard.press('Escape')
    see_map(page)
    page.get_by_role('button', name='Fermer la carte').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= 390'), page.evaluate('document.documentElement.scrollWidth')
    assert page.evaluate("""() => document.querySelector('.map-screen .bar button').getBoundingClientRect().right <= 390""")
    assert not table.errors, table.errors
    page.close()
