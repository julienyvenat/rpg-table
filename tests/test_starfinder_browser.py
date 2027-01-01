"""Systèmes de règles multiples, lot 4 — une campagne Starfinder 2e au navigateur, à 390 px : trois actions et une réaction,
aucun avantage proposé, quatre degrés de réussite nommés par le module (test du CDC, §13 ; SR-12, SR-13).

Le module est celui que sert rpg-rules (tests/support/rules_module_sf2e.json) ; la fiche et le moteur répondent par des
routes, comme dans test_one_click_browser.py.
"""
import json
import re

from tests.support.rules_module import SF2E, table_view
from tests.test_conditions_browser import wait
from tests.test_modes_browser import open_entry, ALICE, COMBAT, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401
from tests.test_one_click_browser import OPTIONS, routes

ROLL = 'ability_check:' + HERO_TOKEN['id']
ASK = {'outcome': 'roll_required', 'version': 5, 'server_rolls': [], 'notices': [],
       'rules': {'outcome': 'roll_required', 'rolls': [{'id': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'normal', 'target': None,
                 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}, 'modifier': 5}]}}
DONE = {'outcome': 'effects', 'version': 5, 'server_rolls': [], 'notices': [],
        'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ROLL, 'dice': [20], 'kept': 20, 'modifier': 5,
                                                     'total': 25, 'success': True, 'degree': 'critical_success', 'critical': True,
                                                     'natural': 'degree_up', 'target': {'kind': 'dc', 'value': 20}}]}}


def starfinder(page):
    page.route('**/rules/module**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        table_view('en' if 'lang=en' in route.request.url else 'fr', SF2E))))


def test_starfinder_turn_shows_three_actions_and_a_reaction(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('combat', combat=COMBAT))
    starfinder(page)
    page.goto(f'{server}/sessions/{SESSION}')
    economy = page.get_by_role('group', name='Économie d’action')
    for name in ('Action 1 disponible', 'Action 2 disponible', 'Action 3 disponible', 'Réaction disponible'):
        economy.get_by_role('button', name=name).wait_for()
    assert economy.get_by_role('button').count() == 4 and 'bonus' not in economy.inner_text().lower()
    # YVE-553 : le nom du déplacement donné par le module est celui du compteur de la ligne d'économie (une seule ligne)
    page.get_by_role('meter', name='Marcher rapidement (1 action)').wait_for()
    table.shot('starfinder-three-actions')
    assert not table.errors, table.errors
    page.close()


def test_starfinder_roll_offers_no_advantage_and_names_the_degree(server, browser):
    modes, resolved = {'campaign': 'manual', 'mine': None, 'effective': 'manual'}, []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('narration'))
    routes(page, modes, resolved)
    starfinder(page)
    page.route('**/resolve', lambda route: (resolved.append(route.request.post_data_json), route.fulfill(
        status=200, content_type='application/json', body=json.dumps(ASK if len(resolved) == 1 else DONE))))
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Ma fiche')
    panel = page.locator('section.one-click')
    panel.get_by_role('button', name=re.compile('^Perception')).click()
    wait(page, resolved)
    die = panel.get_by_label('Votre d20')
    die.wait_for()
    # No advantage nor disadvantage in this system: no mode to choose at all.
    assert panel.get_by_role('button', name='Avantage').count() == 0 and panel.get_by_role('button', name='Désavantage').count() == 0
    assert die.get_attribute('max') == '20'
    die.fill('20')
    panel.get_by_role('button', name='Valider').click()
    wait(page, resolved, 2)
    assert resolved[1]['rolls'] == [{'id': ROLL, 'dice': [20]}]
    assert resolved[1]['action']['rollers'] == [{'creature': HERO_TOKEN['id'], 'modifier': 5, 'roll_mode': 'normal'}]
    verdict = panel.locator('.verdict')
    verdict.get_by_text('Succès critique').wait_for()
    assert 'critique !' not in verdict.inner_text()  # the module's degree says it, once
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    table.shot('starfinder-critical-success')
    assert not table.errors, table.errors
    page.close()
