"""Parcours navigateur, page santé lot 3 (SA-1 à SA-3), contre la table scriptée de test_modes_browser : le voyant de la
plateforme est discret en vert, passe à l'orange avec sa phrase sur lenteur simulée, affiche le message manuel de l'admin,
et « état inconnu » quand la collecte tombe. Le serveur est couvert par test_health_light.py."""
import pytest

from tests.test_modes_browser import ALICE, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

GREEN = {'level': 'green', 'message': {'fr': 'Tout fonctionne normalement.', 'en': 'Everything is working normally.'}, 'notice': None}


def test_player_sees_the_light_turn_orange_with_the_admin_notice_then_unknown(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.bar .connection.live').wait_for()
    light = page.locator('.bar .health')
    table.push('health.status', GREEN, 6)
    light.and_(page.locator('.health-green')).wait_for()
    assert light.inner_text().strip() == ''  # vert : une pastille seule
    assert 'Tout fonctionne normalement.' in light.get_attribute('aria-label')
    table.push('health.status', {'level': 'orange', 'message': {'fr': 'La table de jeu est lente en ce moment.',
                                                                'en': 'The game table is slow right now.'},
                                 'notice': {'text': 'Maintenance ce soir à 22 h.', 'ends_at': '2100-01-01T00:00:00.000Z'}}, 7)
    page.locator('.bar .health-orange').filter(has_text='La table de jeu est lente en ce moment.').wait_for()
    page.get_by_text('Maintenance ce soir à 22 h.').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('voyant-orange-390')
    table.push('health.status', {'level': 'unknown', 'message': {'fr': 'État de la plateforme inconnu pour le moment.',
                                                                 'en': 'Platform status is unknown right now.'}, 'notice': None}, 8)
    page.locator('.bar .health-unknown').filter(has_text='État de la plateforme inconnu pour le moment.').wait_for()
    assert page.get_by_text('Maintenance ce soir à 22 h.').count() == 0
    assert page.locator('.health-green').count() == 0
    assert not table.errors, table.errors
    page.close()
