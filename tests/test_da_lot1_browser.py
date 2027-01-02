"""CDC Direction artistique, lot 1 (DA-6, DA-7, §13) : parcours navigateur à 390 px.

Écran joueur (narration, exploration, combat, éléments privés violets), vue MJ et console de l'hôte : pas de
défilement horizontal, zones tactiles de 44 px, contraste du texte de 4,5:1. L'audit est tests/audit_390.js, le
même fichier que dans rpg-hub et rpg-characters. Table et console scriptées comme dans test_modes_browser et
test_console_browser. La carte (<rpg-battlemap>) dessine dans son shadow DOM, que l'audit ne traverse pas : son
rendu relève des lots 2 à 4, les commandes autour d'elle sont auditées.
"""
from pathlib import Path

import pytest

from tests.test_console_browser import Console, console_state, host
from tests.test_modes_browser import back_to_story, back_to_table, open_entry, open_tool, ALICE, COMBAT, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

AUDIT = Path(__file__).with_name('audit_390.js').read_text(encoding='utf-8')
PHONE = {'viewport': {'width': 390, 'height': 844}, 'is_mobile': True, 'has_touch': True}
TABLET = {'viewport': {'width': 820, 'height': 1180}, 'is_mobile': True, 'has_touch': True}


def audit(page, where, found, table=None):
    page.wait_for_timeout(150)  # transitions de mode et polices
    if table:  # TABLE_SCREENSHOTS=<dir> garde les captures
        table.shot('table-' + where.replace(' ', '-'))
    found.extend(f'{where} : {problem}' for problem in page.evaluate(AUDIT))


def overflow(page, where, found):
    width = page.evaluate('[document.documentElement.scrollWidth, innerWidth]')
    if width[0] > width[1] + 1:
        found.append(f'{where} : défilement horizontal {width[0]} px pour {width[1]} px')


def current(page, gm, name):
    """Le mode affiché : la pastille du joueur, ou (YVE-554) le mode en cours des trois boutons du haut de l'écran du MJ."""
    page.locator('.gm-bar .mode-button.current' if gm else '.mode-pill', has_text=name).wait_for()


def modes(table, page, gm=False):
    """Passe la table en exploration puis en combat ; rend la main après chaque mode."""
    table.push('state.updated', {'state': state('exploration', gm=gm), 'version': 6, 'change': {'type': 'mode.set', 'mode': 'exploration'}}, 10)
    current(page, gm, 'Exploration')
    yield 'exploration'
    table.push('state.updated', {'state': state('combat', gm=gm, combat=COMBAT), 'version': 7, 'change': {'type': 'mode.set', 'mode': 'combat'}}, 11)
    current(page, gm, 'Combat')
    yield 'combat'


def test_player_phone_390_every_mode(server, browser):
    page = browser.new_page(**PHONE)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    found = []
    audit(page, 'joueur narration', found)
    audit(page, 'joueur narration champ du bas', found, table)
    page.get_by_role('button', name='Menu', exact=True).click()
    audit(page, 'joueur narration menu', found, table)
    page.keyboard.press('Escape')
    open_entry(page, 'Réglages')  # réglages des effets, ouverts
    audit(page, 'joueur narration réglages', found, table)
    back_to_story(page)
    page.get_by_role('button', name='Au MJ seulement').click()  # formulaire privé (violet)
    audit(page, 'joueur narration privé', found, table)
    # Fil du récit : narration, message privé envoyé au MJ et réponse privée du MJ (violet).
    table.push('narration.published', {'text': 'La porte de la crypte grince.'}, 4)
    table.push('chat.message', {'channel': 'adventure', 'to': 'gm', 'actor_sub': ALICE, 'text': 'Je cache la clé.'}, 5)
    table.push('chat.message', {'channel': 'adventure', 'to': ALICE, 'actor_sub': GM, 'text': 'Tu sens un courant d’air.'}, 6)
    page.get_by_text('Tu sens un courant d’air.').wait_for()
    audit(page, 'joueur narration récit', found, table)
    for entry in ('Ma fiche', 'Inventaire', 'Sorts et zones', 'Découvertes et lore'):
        open_entry(page, entry)
        audit(page, f'joueur narration écran {entry}', found, table)
        back_to_story(page)
    for mode in modes(table, page):
        audit(page, f'joueur {mode}', found, table)
        if mode == 'exploration':
            open_entry(page, 'Découvertes et lore')
            page.get_by_text('Traces de griffes').wait_for()
            audit(page, 'joueur exploration découvertes', found)
            back_to_story(page)
        else:
            page.get_by_role('region', name='C’est ton tour').wait_for()
            page.get_by_role('radio', name='Gobelin').click()
            audit(page, 'joueur combat cible choisie', found, table)
    assert not found, '\n'.join(found)
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('size', [PHONE, TABLET], ids=['390', 'tablette'])
def test_gm_view_every_mode(server, browser, size):
    page = browser.new_page(**size)
    table = Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Ensuite : La salle des urnes').wait_for()
    check = audit if size is PHONE else overflow
    found = []
    check(page, 'MJ narration', found)
    for mode in modes(table, page, gm=True):
        check(page, f'MJ {mode}', found)
    if size is PHONE:
        table.shot('table-MJ-combat')
    assert not found, '\n'.join(found)
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('size', [PHONE, TABLET], ids=['390', 'tablette'])
def test_host_console(server, browser, size):
    page = browser.new_page(**size)
    table = host(page)
    Console(page, console_state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : la console est dans ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_text('Mode : Combat').wait_for()
    check = audit if size is PHONE else overflow
    found = []
    check(page, 'console', found)
    if size is PHONE:
        table.shot('table-console')
    table.push('console.taken_over', {'suspended': True, 'controller': 'human'}, 6)
    back_to_table(page)
    page.get_by_text('Console de l’hôte · vous menez la partie').wait_for()
    check(page, 'console reprise en main', found)
    for mode in modes(table, page, gm=True):
        check(page, f'console reprise en main {mode}', found)
    assert not found, '\n'.join(found)
    assert not table.errors, table.errors
    page.close()


@pytest.mark.parametrize('role', ['player', 'gm'])
def test_combat_with_conditions_390(server, browser, role):
    """États posés (ET-13) : la liste et son détail au toucher, côté joueur et côté MJ."""
    from tests.test_conditions_browser import conditions_api, with_conditions
    page = browser.new_page(**PHONE)
    gm = role == 'gm'
    table = Table(page, role, GM if gm else ALICE, with_conditions(state('combat', gm=gm, combat=COMBAT), gm=gm))
    conditions_api(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    found = []
    if gm:  # badges d'état des combattants, détail en fenêtre
        badge = page.get_by_role('button', name='État Empoisonné sur Gobelin')
        badge.wait_for()
        audit(page, 'MJ combat états', found, table)
        badge.click()
        page.get_by_role('dialog', name='Détail de l’état Empoisonné').wait_for()
        audit(page, 'MJ combat détail d’état', found, table)
    else:
        page.locator('.conditions-list summary').first.click()
        audit(page, 'joueur combat états', found, table)
    assert not found, '\n'.join(found)
    assert not table.errors, table.errors
    page.close()
