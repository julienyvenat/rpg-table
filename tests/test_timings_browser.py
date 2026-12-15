"""Accès rapide aux tables, lot 1 (ART-6, page santé SA-10b) : le navigateur envoie le temps d'ouverture de la table et
de changement de vue, sorte et durée seulement. Contre la table scriptée de test_modes_browser ; la collecte côté serveur
est couverte par test_sante.py."""
import pytest

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')


def timings(table, count):
    for _ in range(100):
        found = [c for c in table.sent if c['type'] == 'timing']
        if len(found) >= count:
            return [c['payload'] for c in found]
        table.page.wait_for_timeout(50)
    raise AssertionError(f'timing not sent: {table.sent}')


def test_player_sends_open_time_then_view_switch_time(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    [opened] = timings(table, 1)
    assert set(opened) == {'kind', 'duration_ms'} and opened['kind'] == 'table_open'
    assert 0 < opened['duration_ms'] < 30000
    table.push('state.updated', {'state': state('exploration'), 'version': 6}, 4)
    page.locator('.mode-pill', has_text='Exploration').wait_for()
    switched = timings(table, 2)[1]
    assert set(switched) == {'kind', 'duration_ms'} and switched['kind'] == 'view_switch'
    assert 0 <= switched['duration_ms'] < 5000
    # A reconnection or a state that keeps the mode never counts again.
    table.push('state.updated', {'state': state('exploration'), 'version': 7}, 5)
    page.wait_for_timeout(300)
    assert len(timings(table, 2)) == 2
    assert not table.errors, table.errors
    page.close()


def test_gm_switch_is_timed_from_the_click(server, browser):
    page = browser.new_page(viewport={'width': 1024, 'height': 768})
    table = Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    timings(table, 1)
    page.locator('.mode-button[data-mode="exploration"]').click()
    assert table.command('mode.set')['payload']['mode'] == 'exploration'
    page.wait_for_timeout(400)  # the table answers late: the wait belongs to the switch
    table.push('state.updated', {'state': state('exploration', gm=True), 'version': 6}, 4)
    switched = timings(table, 2)[1]
    assert switched['kind'] == 'view_switch' and switched['duration_ms'] >= 400
    assert not table.errors, table.errors
    page.close()


def test_no_open_time_when_the_player_waited_for_the_host(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), table_ready=False)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('L’hôte prépare la table.').wait_for()
    page.wait_for_timeout(300)
    assert not [c for c in table.sent if c['type'] == 'timing']
    page.close()
