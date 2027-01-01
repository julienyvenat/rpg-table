"""YVE-546 : sur un téléphone large (440 à 767 px), la barre du haut du joueur débordait à droite et élargissait toute la page
(bande noire, onglet « Carnet » coupé). Le correctif de YVE-327 ne la faisait passer à la ligne que jusqu'à 420 px.

Balayage de 320 à 1100 px, dans les trois modes (et en combat Starfinder 2e), avec l'horloge et le voyant de la plateforme affichés.
YVE-552 : la barre n'a plus que trois éléments (☰, la partie, la carte X) ; le balayage garde ce contrat, et vérifie aussi le champ du bas."""
import json

import pytest

from tests.support.rules_module import SF2E, table_view
from tests.test_modes_browser import ALICE, COMBAT, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

WIDTHS = sorted({*range(320, 1101, 20), 390, 412, 430, 440, 767, 768, 793, 820})
ORANGE = {'level': 'orange', 'message': {'fr': 'La table de jeu est lente en ce moment.', 'en': 'The game table is slow right now.'},
          'notice': None}


# Starfinder 2e : quatre pips d'économie d'action (3 actions et une réaction) au lieu de trois.
@pytest.mark.parametrize('mode,facets', [('narration', None), ('exploration', None), ('combat', None), ('combat', SF2E)],
                         ids=['narration', 'exploration', 'combat', 'combat-sf2e'])
def test_player_top_bar_never_widens_the_page_from_320_to_1100(server, browser, mode, facets):
    page = browser.new_page(viewport={'width': 320, 'height': 800}, is_mobile=True, has_touch=True)
    snapshot = state(mode, combat=COMBAT if mode == 'combat' else None) | {'clock': {'seconds': 93784, 'visible': True}}
    table = Table(page, 'player', ALICE, snapshot, voice_enabled=True)
    if facets:
        page.route('**/rules/module**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                    body=json.dumps(table_view('fr', facets))))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    table.push('health.status', ORANGE, 6)
    page.locator('.health-orange').wait_for()
    overflowing = []
    for width in WIDTHS:
        page.set_viewport_size({'width': width, 'height': 800})
        # innerWidth suit le contenu qui déborde sur mobile : attendre deux images, pas innerWidth.
        page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
        found = page.evaluate("""() => ({page: document.documentElement.scrollWidth,
            bar: Math.max(...[...document.querySelectorAll('.bar > *')].map(n => n.getBoundingClientRect().right)),
            composer: Math.max(...[...document.querySelectorAll('.composer, .composer button, .composer textarea')].map(n => n.getBoundingClientRect().right))})""")
        if width in (440, 767):
            table.shot(f'barre-{mode}{"-sf2e" if facets else ""}-{width}')
        if max(found.values()) > width:
            overflowing.append((width, found))
        assert page.locator('.bar > *').count() == 3
    assert not overflowing, overflowing
    assert not table.errors, table.errors
    page.close()


def test_tv_action_pips_keep_their_height_on_a_small_table_screen(server, browser):
    """Relecture de YVE-546 : sur la TV, les pips empilés en colonne prenaient la hauteur de deux lignes entre 900 et 1200 px
    quand ils pouvaient passer à la ligne."""
    page = browser.new_page(viewport={'width': 1400, 'height': 768})
    table = Table(page, 'gm', GM, state('combat', combat=COMBAT))
    page.goto(f'{server}/sessions/{SESSION}/tv')
    pip = page.locator('.tv-side .economy .resource').first
    pip.wait_for()
    wide = pip.bounding_box()['height']
    page.set_viewport_size({'width': 1024, 'height': 768})
    page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
    assert pip.bounding_box()['height'] < wide * 1.3, (pip.bounding_box(), wide)
    assert not table.errors, table.errors
    page.close()
