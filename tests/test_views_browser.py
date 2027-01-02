"""ART-11 à ART-13 (CDC Accès rapide aux tables, lot 3) : les vues d'une même table se suivent sans rechargement
et la vue suivante probable est préparée à l'avance, sans jamais toucher à un élément caché.

Même banc que test_modes_browser.py : bundle et carte servis comme en production, API et WebSocket scriptés.
"""
import base64

import pytest

from tests.test_modes_browser import ALICE, COMBAT, GM, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

MAP = '9a9a9a9a-9a9a-49a9-89a9-9a9a9a9a9a9a'
SPY_FACE = '5e5e5e5e-5e5e-45e5-85e5-5e5e5e5e5e5e'
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')


def with_map(value, *, spy_face=False):
    value['map'] = value['map'] | {'asset_ref': f'media:asset/{MAP}'}
    if spy_face:
        for item in value['tokens']:
            if item['visibility'] == 'gm':
                item['asset_ref'] = f'media:asset/{SPY_FACE}'
    return value


def watch(page):
    """Fichiers d'images demandés au serveur (comme la carte, en no-store) et connexions WebSocket ouvertes."""
    seen = {'files': []}
    page.add_init_script("window.__sockets = 0; const Native = window.WebSocket; window.WebSocket = class extends Native { constructor(...a) { super(...a); window.__sockets++; } };")

    def asset(route):
        seen['files'].append(route.request.url.split('/assets/')[1].split('/file')[0])
        route.fulfill(status=200, content_type='image/png', headers={'Cache-Control': 'no-store'}, body=PNG)
    # Appelé après Table : Playwright sert d'abord la dernière route déclarée, celle des images doit passer avant le « tout API » scripté.
    page.route('**/api/v1/sessions/*/assets/*/file*', asset)
    return seen


def sockets(page):
    """Connexions WebSocket ouvertes par la page (le faux serveur de Table n'émet pas l'évènement `websocket` de Playwright)."""
    return page.evaluate('window.__sockets')


def switch(table, page, mode, version, **kw):
    """Pousse le changement de mode et mesure, dans le navigateur, le temps jusqu'à l'écran du nouveau mode."""
    page.evaluate('''mode => { window.__switch = new Promise(done => {
        const start = performance.now(), look = () => document.querySelector('.mode-pill, .gm-bar .mode-button.current')?.textContent.toLowerCase().includes(mode) ? done(performance.now() - start) : requestAnimationFrame(look);
        window.__start = start; requestAnimationFrame(look); }); }''', {'narration': 'narration', 'exploration': 'exploration', 'combat': 'combat'}[mode])
    table.push('state.updated', {'state': with_map(state(mode, **kw)), 'version': version, 'change': {'type': 'mode.set', 'mode': mode}}, version)
    return page.evaluate('window.__switch')


def test_gm_views_follow_one_another_without_reload_or_new_connection(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, with_map(state(gm=True)))
    seen = watch(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('region', name='Scène en cours').wait_for()
    page.evaluate('window.__same_page = true')
    opened = sockets(page)
    assert opened == 1
    for mode, version, kw in [('exploration', 6, {'gm': True}), ('combat', 7, {'gm': True, 'combat': COMBAT}), ('narration', 8, {'gm': True})]:
        took = switch(table, page, mode, version, **kw)
        assert took < 1000, (mode, took)
        assert page.evaluate('window.__same_page') is True, 'la page a été rechargée'
        assert page.locator('.loading, [aria-busy="true"]').count() == 0
    assert sockets(page) == opened, 'une nouvelle connexion WebSocket a été ouverte'
    assert not table.errors, table.errors
    page.close()


def test_gm_next_view_map_is_prepared_before_the_switch(server, browser):
    """ART-13 : pendant la narration, la carte de l'exploration et du combat est déjà demandée au serveur."""
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, with_map(state(gm=True), spy_face=True))
    seen = watch(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('region', name='Scène en cours').wait_for()
    assert page.locator('rpg-battlemap').count() == 0, 'la narration du MJ n\'affiche pas la carte'
    page.wait_for_function('true')
    for _ in range(40):
        if MAP in seen['files']:
            break
        page.wait_for_timeout(50)
    assert MAP in seen['files'], seen['files']
    assert switch(table, page, 'exploration', 6, gm=True) < 1000
    page.locator('rpg-battlemap').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_the_prepared_view_never_fetches_a_hidden_element(server, browser):
    """ART-17 : TV (vue publique) et téléphone n'appellent jamais l'image d'un pion caché, même présent dans l'état reçu."""
    for role, subject, viewport, url in [('gm', GM, {'width': 1280, 'height': 720}, f'{SESSION}/tv'),
                                         ('player', ALICE, {'width': 390, 'height': 844}, SESSION)]:
        page = browser.new_page(viewport=viewport)
        table = Table(page, role, subject, with_map(state(gm=True), spy_face=True))
        seen = watch(page)
        page.goto(f'{server}/sessions/{url}')
        page.locator('.mode-pill', has_text='Narration').wait_for()
        for mode, version, kw in [('exploration', 6, {'gm': True}), ('combat', 7, {'gm': True, 'combat': COMBAT})]:
            assert switch(table, page, mode, version, **kw) < 1000
        page.wait_for_timeout(300)
        assert SPY_FACE not in seen['files'], seen['files']
        assert (MAP in seen['files']) == (role == 'gm'), seen['files']  # la TV prépare la carte publique ; le téléphone ne prépare rien
        assert not table.errors, table.errors
        page.close()
