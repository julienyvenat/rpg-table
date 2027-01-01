"""Jets en un clic, lot 2 — parcours navigateur à 390 px : épée longue au vrai dé (14 et 7, avantage proposé), « Touché »,
bouton des dégâts allumé, « Lance 1d8 », total tapé, dégâts appliqués ; sur un 20 naturel, « lance 2d8 » (JU-9, JU-10, JU-14).

Même harnais scripté que test_one_click_browser.py : la fiche, le mode de dés et le moteur répondent par des routes.
"""
import json

from tests.test_conditions_browser import wait
from tests.test_modes_browser import ALICE, COMBAT, GOBLIN, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401
from tests.test_one_click_browser import CATALOG

ATTACK = 'attack_roll:' + GOBLIN['id']
HIT = 'resolution/00000000-0000-4000-8000-0000000000a1'
DAMAGE = 'damage:' + GOBLIN['id'] + ':0'
OPTIONS = {'available': True, 'token': HERO_TOKEN['id'], 'character_version': 3, 'checks': [],
           'attacks': [{'id': 'weapon:equipment/longsword', 'kind': 'weapon', 'ref': 'equipment/longsword', 'name': 'Épée longue',
                        'attack_bonus': 5, 'damage': [{'dice': '1d8', 'bonus': 3, 'damage_type': 'slashing'}]}]}


def answers(kept, critical=False):
    ask = {'outcome': 'roll_required', 'version': 7, 'server_rolls': [],
           'rules': {'outcome': 'roll_required', 'rolls': [{'id': ATTACK, 'creature': HERO_TOKEN['id'], 'mode': 'advantage',
                     'target': {'kind': 'ac'}, 'advantage_sources': ['condition/prone'], 'dice': {'count': 2, 'faces': 20, 'keep': 'highest'},
                     'modifier': 5}]},
           'notices': [{'roll': ATTACK, 'creature': HERO_TOKEN['id'], 'mode': 'advantage', 'reroll': False,
                        'dice': {'count': 2, 'keep': 'highest'}, 'message': 'Avantage appliqué : À terre'}]}
    hit = {'outcome': 'effects', 'version': 7, 'server_rolls': [], 'resolution_id': HIT, 'notices': [],
           'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ATTACK, 'test': 'attack_roll',
                     'dice': [kept, 7], 'kept': kept, 'modifier': 5, 'total': kept + 5, 'success': True, 'critical': critical,
                     'target': {'kind': 'ac', 'creature': GOBLIN['id']}}]}}
    count = 2 if critical else 1
    damage = {'outcome': 'roll_required', 'version': 7, 'server_rolls': [], 'notices': [],
              'rules': {'outcome': 'roll_required', 'rolls': [{'id': DAMAGE, 'dice': {'count': count, 'faces': 8, 'keep': 'sum'}}]}}
    dealt = {'outcome': 'effects', 'version': 8, 'server_rolls': [], 'resolution_id': 'resolution/x', 'notices': [],
             'applied': [{'brick': 'outcome.damage', 'creature': GOBLIN['id'], 'total': 9}],
             'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.damage', 'creature': GOBLIN['id'], 'total': 9}]}}
    return [ask, hit, damage, dealt]


def routes(page, resolved, replies):
    page.route('**/conditions**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(CATALOG)))
    page.route('**/roll-options**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(OPTIONS)))
    modes = {'campaign': 'manual', 'mine': None, 'effective': 'manual'}
    page.route('**/dice-mode', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(modes)))

    def resolve(route):
        resolved.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps(replies[len(resolved) - 1]))
    page.route('**/resolve', resolve)


def start(browser, server, kept, critical=False):
    resolved = []
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('combat', combat=COMBAT))
    routes(page, resolved, answers(kept, critical))
    page.goto(f'{server}/sessions/{SESSION}')
    panel = page.locator('section.one-click')
    # YVE-537 : une seule façon d'attaquer — la cible dans la liste du combat, puis l'arme ; plus de bouton « Attaquer ».
    assert page.get_by_role('button', name='Attaquer', exact=True).count() == 0
    page.get_by_role('region', name='Attaquer').get_by_role('radio', name='Gobelin').check()
    panel.get_by_role('button', name='Épée longue +5').click()
    wait(page, resolved)
    panel.get_by_text('Avantage appliqué : À terre').wait_for()
    panel.get_by_label('Premier d20').fill(str(kept))
    panel.get_by_label('Second d20').fill('7')
    panel.get_by_role('button', name='Valider').click()
    wait(page, resolved, 2)
    panel.get_by_text('Touché').wait_for()
    return page, table, panel, resolved


def test_longsword_with_real_dice_hits_then_damage_typed_and_applied(server, browser):
    """Acceptation au vrai dé : 14 et 7 → « Touché » ; bouton des dégâts ; « Lance 1d8 » ; total tapé ; dégâts appliqués."""
    page, table, panel, resolved = start(browser, server, 14)
    assert resolved[1]['rolls'] == [{'id': ATTACK, 'dice': [14, 7]}]
    panel.get_by_role('button', name='Dégâts 1d8').click()
    wait(page, resolved, 3)
    assert resolved[0]['range'] == {'item': 'equipment/longsword'} and 'range_exception' not in resolved[0]
    asked = resolved[2]
    assert asked['attack'] == HIT and asked['apply'] is False and asked['dice'] == 'manual'
    assert asked['action'] == {'kind': 'damage', 'user': HERO_TOKEN['id'], 'label': 'Épée longue', 'damage': OPTIONS['attacks'][0]['damage']}
    panel.get_by_text('Lance 1d8').wait_for()
    panel.get_by_label('Total de vos dés').fill('9')
    panel.get_by_role('alert').get_by_text('9 est impossible ici : de 1 à 8.').wait_for()
    panel.get_by_label('Total de vos dés').fill('6')
    table.shot('one-click-damage-real-dice')
    panel.get_by_role('button', name='Valider').click()
    wait(page, resolved, 4)
    assert resolved[3]['rolls'] == [{'id': DAMAGE, 'total': 6}] and resolved[3]['attack'] == HIT and 'apply' not in resolved[3]
    panel.locator('[data-field="damage"]').get_by_text('9').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    assert not table.errors, table.errors
    page.close()


def test_natural_20_says_how_many_dice_to_roll(server, browser):
    """JU-14 : sur un 20 naturel, l'application dit de lancer deux d8 (nombre donné par le moteur)."""
    page, table, panel, resolved = start(browser, server, 20, critical=True)
    panel.get_by_text('critique !').wait_for()
    panel.get_by_role('button', name='Dégâts 1d8').click()
    wait(page, resolved, 3)
    panel.get_by_text('Critique : lance 2d8.').wait_for()
    table.shot('one-click-damage-critical')
    assert not table.errors, table.errors
    page.close()


def test_engine_down_at_damage_each_real_die_goes_to_the_gm(server, browser):
    """Moteur injoignable aux dégâts : chaque vrai dé tapé part à la table (`/rolls`, journal, MJ) ; le MJ les applique."""
    page, table, panel, resolved = start(browser, server, 14)
    rolled = []
    down = {'outcome': 'gm_referral', 'version': 7, 'server_rolls': [], 'notices': [],
            'rules': {'outcome': 'gm_referral', 'referral': {'reason': 'rules_unavailable'}}}
    page.unroute('**/resolve')
    page.route('**/resolve', lambda route: (resolved.append(route.request.post_data_json),
                                             route.fulfill(status=200, content_type='application/json', body=json.dumps(down))))

    def rolls(route):
        rolled.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'total': 8, 'dice': [5], 'kept': [5]}))
    page.route('**/rolls', rolls)
    panel.get_by_role('button', name='Dégâts 1d8').click()
    wait(page, resolved, 3)
    panel.get_by_label('Votre d8').fill('5')
    panel.get_by_role('button', name='Valider').click()
    wait(page, rolled)
    assert rolled[0]['expression'] == '1d8+3' and rolled[0]['entered'] == [5]
    panel.get_by_text('Dégâts bruts, le MJ les applique : 8.').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_the_first_weapon_greys_an_out_of_range_target_before_any_tap(server, browser):
    """YVE-537 : la portée de la première arme de la fiche s'affiche dès l'arrivée ; hors de portée, « Demander au MJ »."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('combat', combat=COMBAT))
    routes(page, [], answers(14))
    asked = []

    def ranges(route):
        asked.append(route.request.post_data_json['source'])
        band = {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_meters': 6, 'distance_cells': 4,
                'normal_meters': 1.5, 'long_meters': None}
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'approximate': False, 'targets': [band]}))
    page.route('**/ranges', ranges)
    page.route('**/range-requests**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                  body=json.dumps({'items': []})))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.target.out-of-range', has_text='Gobelin').wait_for()
    assert asked[0] == {'item': 'equipment/longsword'}
    page.get_by_role('region', name='Attaquer').get_by_role('radio', name='Gobelin').check()
    page.get_by_role('button', name='Demander au MJ').wait_for()
    # « Autre jet d'attaque » part sans portée ; refermé, la portée de la première arme revient.
    other = page.get_by_text('Autre jet d’attaque (bonus à saisir)')
    other.click()
    page.locator('.target.out-of-range').wait_for(state='detached')
    other.click()
    page.locator('.target.out-of-range', has_text='Gobelin').wait_for()
    # Après une touche d'arme : ouvrir puis refermer « Autre jet d'attaque » rend la portée de cette arme.
    page.get_by_role('button', name='Épée longue +5').click()
    page.get_by_role('button', name='Demander au MJ').wait_for()
    other.click()
    page.locator('.target.out-of-range').wait_for(state='detached')
    other.click()
    page.locator('.target.out-of-range', has_text='Gobelin').wait_for()
    page.get_by_role('button', name='Demander au MJ').wait_for()
    assert not table.errors, table.errors
    page.close()
