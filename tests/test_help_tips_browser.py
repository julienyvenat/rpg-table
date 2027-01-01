"""CDC Parcours et démo (P9), lot 5 : bulles d'aide de la première séance (PRS-8) et lien « Comment jouer » (PRS-9).

Une bulle à la fois, au moment où son bouton devient utile ; « Compris » la range pour de bon (même après un rechargement),
« Couper l'aide » les coupe toutes, et la case « Bulles d'aide » des réglages les rallume. Table scriptée comme dans
test_modes_browser, écran joueur à 390 px.
"""
import pytest

from tests.test_modes_browser import ALICE, COMBAT, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PHONE = {'viewport': {'width': 390, 'height': 844}, 'is_mobile': True, 'has_touch': True}


def tip(page):
    return page.get_by_role('note', name='Bulle d’aide')


def switch(table, page, mode, seq, **extra):
    table.push('state.updated', {'state': state(mode, **extra), 'version': 5 + seq, 'change': {'type': 'mode.set', 'mode': mode}}, seq)
    page.locator('.mode-pill', has_text=mode.capitalize()).wait_for()


def test_tips_show_one_at_a_time_when_useful_and_never_come_back(server, browser):
    page = browser.new_page(**PHONE)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    assert tip(page).count() == 1
    assert 'ce que fait votre personnage' in tip(page).inner_text()
    assert touch_targets_ok(page, '.help-tip button')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    tip(page).get_by_role('button', name='Compris').click()
    assert tip(page).count() == 0

    # La fiche rend le jet utile : sa bulle vient avec l'onglet.
    page.locator('.tabs button', has_text='Fiche').click()
    assert '« Lancer »' in tip(page).inner_text()
    tip(page).get_by_role('button', name='Compris').click()

    switch(table, page, 'exploration', 4)
    assert 'action rapide' in tip(page).inner_text()
    tip(page).get_by_role('button', name='Compris').click()
    assert 'Voir la carte' in tip(page).inner_text()  # la suivante, une seule à la fois
    tip(page).get_by_role('button', name='Compris').click()

    # Les bulles vues ne reviennent pas, même après un rechargement.
    page.reload()
    page.locator('.mode-pill', has_text='Narration').wait_for()
    page.locator('.tabs button', has_text='Fiche').click()
    assert tip(page).count() == 0

    switch(table, page, 'combat', 5, combat=COMBAT)
    page.get_by_text('C’est votre tour').wait_for()
    assert 'touchez votre arme, puis « Dégâts »' in tip(page).inner_text()
    assert not table.errors, table.errors
    page.close()


def test_help_can_be_turned_off_and_on_and_links_to_how_to_play(server, browser):
    page = browser.new_page(**PHONE)
    Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    tip(page).get_by_role('button', name='Couper l’aide').click()
    assert tip(page).count() == 0
    page.locator('.tabs button', has_text='Fiche').click()
    assert tip(page).count() == 0
    page.locator('.fx-settings summary').click()
    assert page.get_by_role('link', name='Comment jouer').get_attribute('href') == 'https://hub.example/comment-jouer'
    toggle = page.get_by_label('Bulles d’aide')
    assert not toggle.is_checked()
    toggle.check()
    assert '« Lancer »' in tip(page).inner_text()
    page.reload()
    page.locator('.mode-pill', has_text='Narration').wait_for()
    assert tip(page).count() == 1  # rallumée, l'aide le reste
    page.close()


def test_gm_screen_has_no_tips(server, browser):
    page = browser.new_page(viewport={'width': 820, 'height': 1180})
    Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    page.wait_for_timeout(200)
    assert tip(page).count() == 0
    page.close()
