"""Jets en un clic, lot 1 — parcours navigateur à 390 px : Perception au vrai dé avec avantage proposé, 23 refusé, mode de
dés gardé au serveur et retrouvé sur un autre appareil (JU-1, JU-4 à JU-6, JU-8, JU-11).

Même harnais scripté que test_conditions_rolls_browser.py : la fiche, le mode de dés et le moteur répondent par des routes.
"""
import json

from tests.test_conditions_browser import wait
from tests.test_modes_browser import ALICE, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401

ROLL = 'ability_check:' + HERO_TOKEN['id']
CATALOG = {'available': True, 'round_seconds': 6, 'catalog': {'version': '1.11.0'}, 'conditions': [],
           'abilities': [{'id': 'dex', 'name': 'Dextérité'}, {'id': 'wis', 'name': 'Sagesse'}]}
OPTIONS = {'available': True, 'token': HERO_TOKEN['id'], 'character_version': 3,
           'checks': [{'check': 'skill/perception', 'ability': 'wisdom', 'bonus': 5, 'unavailable': None},
                      {'check': 'save/dexterity', 'ability': 'dexterity', 'bonus': 2, 'unavailable': None},
                      {'check': 'initiative', 'ability': None, 'bonus': 2, 'unavailable': None}],
           'attacks': []}
ASK = {'outcome': 'roll_required', 'version': 5, 'server_rolls': [],
       'rules': {'outcome': 'roll_required', 'rolls': [{'id': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'advantage', 'target': None,
                 'advantage_sources': ['Inspiration'], 'dice': {'count': 2, 'faces': 20, 'keep': 'highest'}, 'modifier': 5}]},
       'notices': [{'roll': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'advantage', 'reroll': False, 'dice': {'count': 2, 'keep': 'highest'},
                    'message': 'Avantage appliqué : Inspiration'}]}
DONE = {'outcome': 'effects', 'version': 5, 'server_rolls': [],
        'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ROLL, 'dice': [14, 7], 'kept': 14, 'modifier': 5,
                                                     'total': 19, 'success': None, 'critical': False, 'target': None}]}, 'notices': []}


def routes(page, modes, resolved):
    """Fiche, catalogue, mode de dés (gardé au « serveur » : `modes`, partagé par les deux pages) et moteur."""
    page.route('**/conditions**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(CATALOG)))
    page.route('**/roll-options**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(OPTIONS)))

    def dice_mode(route):
        if route.request.method == 'PUT':
            body = route.request.post_data_json
            assert body['scope'] == 'me'
            modes['mine'] = body['mode']
        modes['effective'] = modes['mine'] or modes['campaign']
        route.fulfill(status=200, content_type='application/json', body=json.dumps(modes))
    page.route('**/dice-mode', dice_mode)

    def resolve(route):
        resolved.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps(ASK if len(resolved) == 1 else DONE))
    page.route('**/resolve', resolve)


def test_perception_with_real_dice_and_proposed_advantage(server, browser):
    """Acceptation : Perception au vrai dé avec avantage → deux chiffres tapés, bonne valeur gardée ; 23 refusé ; 390 px."""
    modes, resolved = {'campaign': 'server', 'mine': None, 'effective': 'server'}, []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('narration'))
    routes(page, modes, resolved)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('navigation', name='Sections').get_by_role('button', name='Fiche').click()
    panel = page.locator('section.one-click')
    panel.get_by_role('button', name='Vrai dé').click()
    panel.get_by_role('button', name='Vrai dé', pressed=True).wait_for()
    assert modes['mine'] == 'manual'
    panel.get_by_role('button', name='Perception +5').click()
    wait(page, resolved)
    action = resolved[0]['action']
    assert resolved[0]['dice'] == 'manual' and 'rolls' not in resolved[0]
    assert action['kind'] == 'ability_check' and action['ability'] == 'wis' and action['skill'] == 'perception' and 'dc' not in action
    assert action['rollers'] == [{'creature': HERO_TOKEN['id'], 'modifier': 5}] and action['user'] == HERO_TOKEN['id']
    assert resolved[0]['apply'] is False  # a look at the proposal: nothing applied, nothing queued for the GM
    # The engine's proposal and its reason, before any die; kept in one tap (already chosen).
    panel.get_by_text('Avantage appliqué : Inspiration').wait_for()
    panel.get_by_role('button', name='Avantage (proposé)', pressed=True).wait_for()
    panel.get_by_label('Premier d20').fill('23')
    panel.get_by_role('alert').get_by_text('23 est impossible ici : de 1 à 20.').wait_for()
    assert panel.get_by_role('button', name='Valider').is_disabled() and len(resolved) == 1
    panel.get_by_label('Premier d20').fill('14')
    panel.get_by_label('Second d20').fill('7')
    table.shot('one-click-perception-real-dice')
    panel.get_by_role('button', name='Valider').click()
    wait(page, resolved, 2)
    assert resolved[1]['rolls'] == [{'id': ROLL, 'dice': [14, 7]}] and resolved[1]['dice'] == 'manual'
    assert resolved[1]['action']['rollers'] == [{'creature': HERO_TOKEN['id'], 'modifier': 5, 'roll_mode': 'advantage'}]
    panel.locator('[data-field="total"]').get_by_text('19').wait_for()
    panel.get_by_text('Le MJ tranche').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    table.shot('one-click-perception-result')
    assert not table.errors, table.errors
    page.close()

    # Another device of Alice: the server gives back her choice.
    other = browser.new_page(viewport={'width': 390, 'height': 844})
    Table(other, 'player', ALICE, state('narration'))
    routes(other, modes, [])
    other.goto(f'{server}/sessions/{SESSION}')
    other.get_by_role('navigation', name='Sections').get_by_role('button', name='Fiche').click()
    other.locator('section.one-click').get_by_role('button', name='Vrai dé', pressed=True).wait_for()
    other.close()


def test_engine_unreachable_gives_a_raw_total_and_the_sheet_down_never_blocks(server, browser):
    """Moteur injoignable : total brut tiré par la table (`/rolls`, avantage gardé), le MJ tranche ; fiche injoignable : jet brut."""
    modes, resolved, rolled = {'campaign': 'server', 'mine': None, 'effective': 'server'}, [], []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('narration'))
    routes(page, modes, resolved)
    down = {'outcome': 'gm_referral', 'version': 5, 'server_rolls': [], 'notices': [],
            'rules': {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}}
    page.route('**/resolve', lambda route: (resolved.append(route.request.post_data_json),
                                             route.fulfill(status=200, content_type='application/json', body=json.dumps(down))))

    def rolls(route):
        rolled.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'total': 17, 'dice': [12], 'kept': [12]}))
    page.route('**/rolls', rolls)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('navigation', name='Sections').get_by_role('button', name='Fiche').click()
    panel = page.locator('section.one-click')
    panel.get_by_role('button', name='Perception +5').click()
    wait(page, rolled)
    assert rolled[0]['expression'] == '1d20+5' and rolled[0]['reason'] == 'Perception' and 'entered' not in rolled[0]
    panel.get_by_text('Moteur de règles injoignable : total brut, le MJ tranche. 17').wait_for()
    assert not table.errors, table.errors
    page.close()

    sheet_down = browser.new_page(viewport={'width': 390, 'height': 844})
    other = Table(sheet_down, 'player', ALICE, state('narration'))
    routes(sheet_down, modes, [])
    sheet_down.route('**/roll-options**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'available': False, 'checks': [], 'attacks': []})))
    sheet_down.route('**/rolls', rolls)
    sheet_down.goto(f'{server}/sessions/{SESSION}')
    sheet_down.get_by_role('navigation', name='Sections').get_by_role('button', name='Fiche').click()
    raw = sheet_down.locator('section.one-click form.raw-roll')
    raw.get_by_label('Bonus').fill('3')
    raw.get_by_role('button', name='Jet brut').click()
    wait(sheet_down, rolled, 2)
    assert rolled[1]['expression'] == '1d20+3'
    raw.get_by_text('Jet brut : 17. Le MJ tranche avec ce total.').wait_for()
    assert not other.errors, other.errors
    sheet_down.close()


def test_the_sheet_rolls_in_exploration_and_combat_name_save_and_check_apart(server, browser):
    """YVE-542 : l'onglet « Fiche » et ses jets existent en exploration et en combat ; « Sauvegarde de Dextérité » ne se
    confond plus avec un test de Dextérité, sur le bouton, dans le jet en cours et dans le motif envoyé à la table."""
    modes, resolved = {'campaign': 'server', 'mine': None, 'effective': 'server'}, []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('exploration'))
    routes(page, modes, resolved)
    page.goto(f'{server}/sessions/{SESSION}')
    tabs = page.get_by_role('navigation', name='Sections')
    tabs.get_by_role('button', name='Actions').wait_for()
    assert [t.inner_text() for t in tabs.get_by_role('button').all()] == ['Actions', 'Fiche', 'Découvertes', 'Récit', 'Carnet']
    tabs.get_by_role('button', name='Fiche').click()
    panel = page.locator('section.one-click')
    panel.get_by_text('Sauvegardes').click()
    panel.get_by_role('button', name='Sauvegarde de Dextérité +2').click()
    wait(page, resolved)
    assert resolved[0]['action']['kind'] == 'saving_throw' and resolved[0]['action']['label'] == 'Sauvegarde de Dextérité'
    panel.locator('.proposal .eyebrow', has_text='Sauvegarde de Dextérité +2').wait_for()
    table.shot('fiche-exploration-390')
    table.push('state.updated', {'state': state('combat'), 'version': 7, 'change': {'type': 'mode.set', 'mode': 'combat'}}, 5)
    tabs.get_by_role('button', name='Combat').wait_for()
    assert [t.inner_text() for t in tabs.get_by_role('button').all()] == ['Combat', 'Fiche', 'Récit', 'Carnet']
    tabs.get_by_role('button', name='Fiche').click()
    page.locator('section.one-click').get_by_role('button', name='Perception +5').wait_for()
    page.get_by_role('heading', name='Inventaire').wait_for()  # hors narration, l'inventaire est dans la fiche
    assert not table.errors, table.errors
    page.close()
