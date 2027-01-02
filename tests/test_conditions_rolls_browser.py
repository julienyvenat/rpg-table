"""États sur les jetons, lots 3 et 4 — parcours navigateur (CDC §13) : vrai dé avec relance demandée, durées écoulées
notifiées au MJ, concentration rompue.

Same scripted harness as test_conditions_browser.py: the messages come from the server (`notices`), the page shows them.
"""
import json

from tests.test_conditions_browser import CATALOG, conditions_api, wait, with_conditions
from tests.test_modes_browser import ALICE, COMBAT, GM, GOBLIN, HERO_TOKEN, SESSION, Table, browser, open_entry, server, state  # noqa: F401

ROLL = 'attack_roll:' + HERO_TOKEN['id']
ASK = {'outcome': 'roll_required', 'version': 5, 'server_rolls': [],
       'rules': {'outcome': 'roll_required', 'rolls': [{'id': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'disadvantage',
                 'disadvantage_sources': ['condition/prone'], 'dice': {'count': 2, 'faces': 20, 'keep': 'lowest'}}]},
       'notices': [{'roll': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'disadvantage', 'reroll': True, 'dice': {'count': 2, 'keep': 'lowest'},
                    'message': 'Désavantage appliqué : À terre ; relance ton dé et saisis le second résultat'}]}
DONE = {'outcome': 'effects', 'version': 6, 'server_rolls': [],
        'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ROLL, 'dice': [15, 4], 'kept': 4, 'total': 9,
                                                     'success': False, 'critical': False, 'automatic': None}]},
        'notices': [{'roll': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'disadvantage', 'reroll': False, 'kept': 4, 'dice': {'count': 2, 'keep': 'lowest'},
                     'message': 'Désavantage appliqué : À terre ; dés 15 et 4 : 4 gardé (le plus bas)'}]}


def test_a_player_attacks_with_real_dice_and_is_asked_for_the_second_die(server, browser):
    """Acceptation 2 : « Désavantage appliqué : À terre ; relance ton dé et saisis le second résultat »."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, with_conditions(state('combat', combat=COMBAT), gm=False))
    posted, resolved = [], []
    conditions_api(page, posted)

    def resolve(route):
        resolved.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps(ASK if len(resolved) == 1 else DONE))
    page.route('**/resolve', resolve)
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Ma fiche')  # YVE-553 : le jet libre (bonus à saisir) est replié dans ☰ Ma fiche, plus dans la carte de tour
    page.get_by_text('Jet libre : bonus à saisir').click()
    form = page.get_by_role('region', name='Jet avec les règles')
    form.get_by_label('Cible').select_option(label='Gobelin')
    form.get_by_label('Bonus d’attaque').fill('5')
    form.get_by_label('Vrais dés').check()
    form.get_by_role('button', name='Lancer').click()
    wait(page, resolved)
    action = resolved[0]['action']
    assert resolved[0]['dice'] == 'manual' and action['kind'] == 'attack_roll' and action['target'] == GOBLIN['id']
    assert action['rollers'] == [{'creature': HERO_TOKEN['id'], 'modifier': 5}] and action['user'] == HERO_TOKEN['id']
    form.get_by_text('Désavantage appliqué : À terre ; relance ton dé et saisis le second résultat').wait_for()
    form.get_by_label('Premier résultat').fill('15')
    form.get_by_label('Second résultat').fill('4')
    form.scroll_into_view_if_needed()
    table.shot('rolls-real-dice-second-die')
    form.get_by_role('button', name='Valider les dés').click()
    wait(page, resolved, 2)
    assert resolved[1]['rolls'] == [{'id': ROLL, 'dice': [15, 4]}] and resolved[1]['dice'] == 'manual'
    form.get_by_text('Désavantage appliqué : À terre ; dés 15 et 4 : 4 gardé (le plus bas)').wait_for()
    form.get_by_text('Total 9 : raté.').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_the_gm_is_told_of_a_due_duration_and_breaks_a_concentration(server, browser):
    """Acceptation 4 et ET-9 : la durée en heures écoulée est signalée, le MJ décide ; concentration rompue (ET-7)."""
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    snapshot = with_conditions(state('combat', gm=True, combat=COMBAT), gm=True)
    next(t for t in snapshot['tokens'] if t['id'] == HERO_TOKEN['id'])['rules']['concentrating_on'] = 'spell/hold-person'
    table = Table(page, 'gm', GM, snapshot)
    posted, sent = [], []
    conditions_api(page, posted)
    due = {'items': [{'creature': GOBLIN['id'], 'condition': 'condition/poisoned', 'instance': 'condition/poisoned@' + HERO_TOKEN['id'],
                      'expires_at': 3600, 'due': 3600, 'hidden': False}], 'clock': 3600, 'version': 5}
    page.route('**/conditions/due', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(due)))

    def concentration(route):
        sent.append((route.request.url.split('?')[0], route.request.post_data_json))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'outcome': 'effects', 'rules': {}, 'notices': [], 'version': 6}))
    page.route('**/concentration/end', concentration)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = page.get_by_role('region', name='Durées écoulées')
    panel.get_by_text('sur Gobelin : durée écoulée. À vous de décider.').wait_for()
    panel.get_by_text('Empoisonné sur Gobelin').wait_for()  # libellé du catalogue, chargé en parallèle de l'échéance
    assert 'Empoisonné' in panel.inner_text() and 'Concentration : hold-person' in panel.inner_text()
    panel.scroll_into_view_if_needed()
    table.shot('rolls-gm-due-conditions')
    panel.get_by_role('button', name='Retirer').click()
    wait(page, posted)
    url, body = posted[0]
    assert url.endswith(f'/sessions/{SESSION}/conditions/remove')
    assert body['token_id'] == GOBLIN['id'] and body['instance'] == 'condition/poisoned@' + HERO_TOKEN['id']
    panel.get_by_role('button', name='Rompre la concentration').click()
    wait(page, sent)
    url, body = sent[0]
    assert url.endswith(f'/sessions/{SESSION}/concentration/end') and body['token_id'] == HERO_TOKEN['id']
    assert not table.errors, table.errors
    page.close()
