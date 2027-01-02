"""CDC Messages d'erreur guidés, lot 0 (§13) : pannes simulées sur la table scriptée de test_modes_browser.

Par rôle : le joueur voit un message seul (ME-4), l'hôte le message et ses boutons (ME-5), aucun des deux ne voit
de code, de trace ni de jargon (ME-3). Registre dans l'univers en police de narration (ME-1), ton de l'univers (ME-7),
message de coupure affiché en moins d'une seconde (exigence de performance).
"""
import json
import re
import time

import pytest

from tests.test_console_browser import Console, console_state, host
from tests.test_modes_browser import open_tool, ALICE, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

SECRET = 'Traceback (most recent call last): ProviderTimeout HTTP 503 sk-test-secret'
TECHNICAL = re.compile(r'Traceback|ProviderTimeout|HTTP|503|sk-test|internal_error|provider_timeout|rate_limited|service_unavailable|request_failed', re.I)


def scripted(table):
    """La table scriptée répond {} à la reprise d'action du joueur : une vraie page vide, pour qu'aucun autre message ne s'affiche."""
    table.page.route('**/api/v1/sessions/*/actions?**', lambda route: route.fulfill(
        status=200, content_type='application/json', body=json.dumps({'items': [], 'total': 0, 'limit': 200, 'offset': 0})))
    return table


def error_frame(table, code):
    table.socket.send(json.dumps({'v': 1, 'type': 'error', 'request_id': 'r-1', 'payload': {'error': {'code': code, 'message': SECRET}}}))


def agent_error(table, seq):
    table.push('agent.error', {'data': {'code': 'provider_timeout', 'message': SECRET}, 'error': SECRET}, seq)


def nothing_technical(page):
    text = page.locator('body').inner_text()
    assert not TECHNICAL.search(text), TECHNICAL.search(text).group(0)


def test_player_sees_messages_only_never_technical_details(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = scripted(Table(page, 'player', ALICE, state()))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()

    # Code inconnu avec une trace : message clair générique (ME-2), rien de technique.
    error_frame(table, 'internal_error')
    notice = page.locator('.notice[data-case="action_unavailable"]')
    notice.get_by_text('Cette action n’a pas abouti. Réessaie dans un instant.').wait_for()
    assert notice.get_attribute('role') == 'alert'
    nothing_technical(page)
    notice.get_by_role('button', name='Fermer').click()

    # Petit souci passager : dans l'univers, police de narration de la charte (ME-1).
    error_frame(table, 'rate_limited')
    calm = page.locator('.notice[data-case="table_busy"]')
    calm.get_by_text('La table reprend son souffle… patiente un instant.').wait_for()
    assert calm.get_attribute('role') == 'status'
    assert calm.locator('p').evaluate('p => getComputedStyle(p).fontFamily').startswith("Spectral")
    calm.get_by_role('button', name='Fermer').click()

    # MJ IA muet : le joueur apprend que l'hôte s'en occupe, sans bouton d'action (ME-4).
    agent_error(table, 4)
    page.get_by_text('Le MJ IA ne répond plus. L’hôte s’en occupe : ton message et la table sont gardés.').wait_for()
    for name in ('Réessayer', 'Passer à la relève', 'Reprendre en MJ humain', 'Continuer sans l’image'):
        assert page.get_by_role('button', name=name, exact=True).count() == 0, name
    nothing_technical(page)

    # Coupure : message en moins d'une seconde, puis reconnexion automatique qui le retire (ME-13).
    started = time.monotonic()
    table.socket.close()
    lost = page.locator('.connection-lost[data-case="connection_lost"]')
    lost.get_by_text('Ta connexion est coupée. On te reconnecte… Si ça dure, recharge la page.').wait_for(timeout=1000)
    assert time.monotonic() - started < 1
    lost.wait_for(state='detached', timeout=5000)
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()


def test_host_sees_message_and_action_buttons_never_technical_details(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = scripted(host(page))
    console = Console(page, console_state())
    prepared = []
    page.route('**/api/v1/sessions/*/prepare', lambda route: (prepared.append(route.request.url), route.fulfill(
        status=200, content_type='application/json', body='{}')))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    root = page.get_by_role('region', name='Alertes du MJ IA')  # YVE-554 : sur l'écran, sans ouvrir ☰ Outils

    agent_error(table, 4)
    guided = root.locator('.guided[data-case="gm_silent"]')
    guided.get_by_text('Le MJ IA ne répond plus. Choisis comment la partie continue.').wait_for()
    assert guided.get_attribute('role') == 'alert'
    # ME-5 : un bouton par action que la console sait exécuter ; « Réessayer » relance le tour (lot 1), pas le lancement.
    assert [b.text_content() for b in guided.get_by_role('button').all()] == ['Réessayer', 'Passer à la relève', 'Reprendre en MJ humain']
    nothing_technical(page)
    guided.get_by_role('button', name='Réessayer').click()
    console.last(page, '/ai/retry')
    assert not prepared
    guided.get_by_role('button', name='Reprendre en MJ humain').click()
    console.last(page, '/ai/take-over')
    # Le MJ IA reparle : le message disparaît.
    table.push('agent.narration', {'data': {'text': 'La porte grince.'}}, 5)
    guided.wait_for(state='detached')

    error_frame(table, 'internal_error')
    page.locator('.notice[data-case="action_unavailable"]').wait_for()
    nothing_technical(page)
    # Une commande de la console refusée avec un code inconnu et une trace : message clair, rien de technique.
    page.route('**/api/v1/sessions/*/console/ai/suspend', lambda route: route.fulfill(status=500, content_type='application/json',
        body=json.dumps({'error': {'code': 'internal_error', 'message': SECRET}})))
    open_tool(page, 'Console de l’hôte et MJ IA')
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_role('button', name='⏸ Suspendre le MJ IA').click()
    root.get_by_role('alert').filter(has_text='Cette action n’a pas abouti. Réessaie dans un instant.').first.wait_for()
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()


def test_signed_out_screen_gives_a_clear_message_without_technical_details(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    scripted(Table(page, 'player', ALICE, state()))
    page.route('**/auth/me', lambda route: route.fulfill(status=401, content_type='application/json',
        body=json.dumps({'error': {'code': 'unauthorized', 'message': SECRET}})))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Tu as été déconnecté de ton compte. Reconnecte-toi pour reprendre là où tu en étais.').wait_for()
    nothing_technical(page)
    page.close()


def test_in_universe_messages_follow_the_universe_tone_clear_ones_never_do(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    tone = {'table_busy': {'fr': 'Les dieux retiennent leur souffle…'}, 'not_allowed': {'fr': 'Les astres refusent.'}}
    table = scripted(Table(page, 'player', ALICE, state(), guided_tone=tone))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    error_frame(table, 'rate_limited')
    page.locator('.notice[data-case="table_busy"]').get_by_text('Les dieux retiennent leur souffle…').wait_for()
    page.locator('.notice').get_by_role('button', name='Fermer').click()
    error_frame(table, 'forbidden')
    page.locator('.notice[data-case="not_allowed"]').get_by_text('Cette action n’est pas possible depuis ton écran.').wait_for()
    assert page.get_by_text('Les astres refusent.').count() == 0
    assert not table.errors, table.errors
    page.close()
