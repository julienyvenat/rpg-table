"""CDC Parcours et démo (P9), lot 5 : aide de la première séance (PRS-8) et lien « Comment jouer » (PRS-9).

YVE-552 : les bulles d'aide éparses ont laissé la place au tutoriel de 3 cartes (joué dans test_ecran_joueur_browser.py). Ici, ce
qui reste de la mémoire des bulles : « Couper l'aide » d'avant vaut « tutoriel déjà vu », le guide complet « Comment jouer » du hub
reste à un toucher dans ☰ Réglages, et l'écran du MJ n'a ni bulle ni tutoriel. Table scriptée comme dans test_modes_browser."""
import pytest

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, open_entry, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PHONE = {'viewport': {'width': 390, 'height': 844}, 'is_mobile': True, 'has_touch': True}


def test_a_player_who_had_turned_the_old_bubbles_off_does_not_get_the_tutorial(server, browser):
    page = browser.new_page(**PHONE)
    Table(page, 'player', ALICE, state())
    page.add_init_script("localStorage.setItem('rpg-table.help:user/alice', JSON.stringify({on: false, seen: []}))")
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0
    assert page.locator('.help-tip').count() == 0
    page.close()


def test_the_full_how_to_play_guide_is_linked_from_the_settings(server, browser):
    page = browser.new_page(**PHONE)
    Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    open_entry(page, 'Réglages')
    assert page.get_by_role('link', name='Comment jouer').get_attribute('href') == 'https://hub.example/comment-jouer'
    page.close()


def test_gm_screen_has_no_tips(server, browser):
    page = browser.new_page(viewport={'width': 820, 'height': 1180})
    Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.gm-bar .mode-button.current', has_text='Narration').wait_for()
    page.wait_for_timeout(200)
    assert page.get_by_role('dialog', name='Tutoriel').count() == 0 and page.locator('.help-tip').count() == 0
    page.close()
