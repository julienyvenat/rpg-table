"""YVE-546 : sur un téléphone large (440 à 767 px), la barre du haut du joueur débordait à droite et élargissait toute la page
(bande noire, onglet « Carnet » coupé). Le correctif de YVE-327 ne la faisait passer à la ligne que jusqu'à 420 px.

Balayage de 320 à 1100 px, dans les trois modes (et en combat Starfinder 2e), avec l'horloge, « Texte seul » et le voyant de la plateforme affichés."""
import json

import pytest

from tests.support.rules_module import SF2E, table_view
from tests.test_modes_browser import ALICE, COMBAT, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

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
    page.get_by_role('button', name='Non, texte seulement').click()
    page.get_by_role('button', name='🔇 Texte seul').wait_for()
    page.locator('.bar .game-clock').wait_for()
    table.push('health.status', ORANGE, 6)
    page.locator('.bar .health-orange').wait_for()
    overflowing = []
    for width in WIDTHS:
        page.set_viewport_size({'width': width, 'height': 800})
        # innerWidth suit le contenu qui déborde sur mobile : attendre deux images, pas innerWidth.
        page.evaluate('new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))')
        found = page.evaluate("""() => ({page: document.documentElement.scrollWidth,
            bar: Math.max(...[...document.querySelectorAll('.bar > *')].map(n => n.getBoundingClientRect().right)),
            tab: Math.max(0, ...[...document.querySelectorAll('nav.tabs button')].map(n => n.getBoundingClientRect().right))})""")
        if width in (440, 767):
            table.shot(f'barre-{mode}{"-sf2e" if facets else ""}-{width}')
        if max(found.values()) > width:
            overflowing.append((width, found))
    assert not overflowing, overflowing
    assert not table.errors, table.errors
    page.close()
