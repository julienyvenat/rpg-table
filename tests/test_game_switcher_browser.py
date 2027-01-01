"""ART-7 à ART-9 (CDC Accès rapide aux tables, lot 4) : sélecteur de parties dans le coin de la table, pastille
« C'est ton tour dans l'autre partie », changement de partie en moins de 2 s et état retrouvé au retour.

Même banc que test_modes_browser.py : vrai bundle, API et WebSocket scriptés ; deux parties servies par la même page.
"""
import json

import pytest

from tests.test_modes_browser import ALICE, COMBAT, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

OTHER = '22222222-2222-4222-8222-222222222222'
NAMES = {SESSION: 'Tonight', OTHER: 'Le phare'}


def games(page, *, your_turn):
    """Ce que la table renvoie au sélecteur : les deux parties, rien d'autre (voir tests/test_browser.py)."""
    def serve(route):
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': [
            {'session_id': 'session/' + s, 'name': NAMES[s], 'gm_type': 'ai', 'role': 'player', 'host': False,
             'url': '/sessions/' + s, 'your_turn': s == OTHER and your_turn} for s in (SESSION, OTHER)]}))
    page.route('**/api/v1/me/games', serve)


def named(page, table_context):
    """Le contexte de chaque partie porte son nom : on sait à quelle table on est."""
    def serve(route):
        ident = route.request.url.split('/sessions/')[1].split('/')[0]
        route.fulfill(status=200, content_type='application/json', body=json.dumps(table_context | {
            'session_id': ident, 'name': NAMES[ident]}))
    page.route('**/api/v1/sessions/*/browser-context', serve)


CONTEXT = {'table_ready': True, 'agents_ready': False, 'agents_pending': False, 'role': 'player', 'subject': ALICE,
           'session_state': 'running', 'gm_type': 'human', 'voice_enabled': False,
           'character_ref': 'characters:character/hero', 'presence_ready': True,
           'participants': [{'subject': GM, 'role': 'gm', 'character_ref': None},
                            {'subject': ALICE, 'role': 'player', 'character_ref': 'characters:character/hero'}]}


def test_player_switches_game_in_one_gesture_and_finds_the_table_as_left(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, "player", ALICE, state("exploration"))
    games(page, your_turn=True)
    named(page, CONTEXT)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('h1.table-name', has_text='Tonight').wait_for()
    # ART-9 : la pastille dit seulement que c'est son tour là-bas.
    badge = page.get_by_role('link', name='C’est ton tour dans « Le phare »')
    badge.wait_for()
    # ART-8 : onglet, brouillon et position de cette table.
    page.get_by_role('button', name='Récit').click()
    page.get_by_role('textbox', name='Votre message').fill('Je garde ce brouillon')
    page.get_by_role('button', name='Découvertes').click()
    page.evaluate('document.body.style.minHeight = "3000px"; window.scrollTo(0, 400)')
    # ART-7 : le sélecteur, dans le coin, ouvre l'autre partie d'un geste.
    page.get_by_role('button', name='Mes parties').click()
    nav = page.get_by_role('navigation', name='Changer de partie')
    assert nav.get_by_text('Vous êtes ici').is_visible()
    page.evaluate('window.__left = performance.timeOrigin + performance.now()')
    left = page.evaluate('window.__left')
    nav.get_by_role('link', name='Le phare').click()
    page.wait_for_url(f'**/sessions/{OTHER}')
    page.locator('h1.table-name', has_text='Le phare').wait_for()
    page.locator('.mode-pill').wait_for()
    took = page.evaluate('performance.timeOrigin + performance.now()') - left
    assert took < 2000, took
    # L'autre table démarre de son propre état (rien n'est mélangé entre parties).
    assert page.get_by_role('button', name='Découvertes').get_attribute('aria-current') is None
    # Retour : la première table est exactement comme on l'a laissée.
    page.get_by_role('button', name='Mes parties').click()
    page.get_by_role('navigation', name='Changer de partie').get_by_role('link', name='Tonight').click()
    page.wait_for_url(f'**/sessions/{SESSION}')
    page.locator('h1.table-name', has_text='Tonight').wait_for()
    expect_current = page.get_by_role('button', name='Découvertes')
    expect_current.wait_for()
    assert expect_current.get_attribute('aria-current') == 'page'
    page.evaluate('document.body.style.minHeight = "3000px"')
    page.wait_for_function('window.scrollY > 300')
    page.get_by_role('button', name='Récit').click()
    assert page.get_by_role('textbox', name='Votre message').input_value() == 'Je garde ce brouillon'
    assert not table.errors, table.errors
    page.close()


def test_no_badge_without_a_turn_and_no_switcher_with_a_single_game(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    games(page, your_turn=False)
    named(page, CONTEXT)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Mes parties').wait_for()
    assert page.get_by_text('C’est ton tour', exact=False).count() == 0
    page.close()
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    page.route('**/api/v1/me/games', lambda route: route.fulfill(status=503, content_type='application/json', body='{}'))
    named(page, CONTEXT)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill').wait_for()
    page.wait_for_timeout(300)
    assert page.get_by_role('button', name='Mes parties').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_gm_screen_has_the_switcher_and_keeps_its_narration_draft(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state(gm=True))
    games(page, your_turn=False)
    named(page, CONTEXT | {'role': 'gm', 'subject': GM, 'character_ref': None})
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Le nécromancien attend au fond.').wait_for()
    page.get_by_label('Récit officiel', exact=False).first.fill('La porte grince…')
    page.get_by_role('button', name='Mes parties').click()
    page.get_by_role('navigation', name='Changer de partie').get_by_role('link', name='Le phare').click()
    page.wait_for_url(f'**/sessions/{OTHER}')
    page.get_by_role('button', name='Mes parties').click()
    page.get_by_role('navigation', name='Changer de partie').get_by_role('link', name='Tonight').click()
    page.wait_for_url(f'**/sessions/{SESSION}')
    page.get_by_text('Le nécromancien attend au fond.').wait_for()
    assert page.get_by_label('Récit officiel', exact=False).first.input_value() == 'La porte grince…'
    assert not table.errors, table.errors
    page.close()
