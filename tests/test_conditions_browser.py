"""États sur les jetons, lot 2 — parcours navigateur (CDC §13) : icône sur le jeton, détail au toucher, fiche.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket). The filtering of hidden
conditions is done by the server (tests/test_conditions_tokens.py); here the GM receives everything, the player
only what the server let through.
"""
import json
from copy import deepcopy

from tests.test_modes_browser import back_to_story, open_entry, open_tool, ALICE, COMBAT, GM, GOBLIN, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401

CATALOG = {'available': True, 'round_seconds': 6, 'catalog': {'version': '1.3.0'},
           'abilities': [{'id': 'dex', 'name': 'Dextérité'}, {'id': 'con', 'name': 'Constitution'}],
           'conditions': [
               {'id': 'condition/poisoned', 'name': 'Empoisonné', 'text_md': 'Désavantage aux jets d’attaque.', 'executable': True,
                'effects': ['Désavantage aux jets d’attaque et de caractéristique'], 'end_triggers': []},
               {'id': 'condition/invisible', 'name': 'Invisible', 'text_md': 'Impossible à voir.', 'executable': True,
                'effects': ['Avantage à l’attaque'], 'end_triggers': []},
               {'id': 'condition/prone', 'name': 'À terre', 'text_md': 'Au sol.', 'executable': True,
                'effects': ['Désavantage aux jets d’attaque'], 'end_triggers': ['Se relever met fin à l’état']}]}


def with_conditions(snapshot, gm):
    snapshot = deepcopy(snapshot) | {'clock': {'seconds': 6, 'visible': True}}
    goblin = next(t for t in snapshot['tokens'] if t['id'] == GOBLIN['id'])
    poisoned = {'id': 'condition/poisoned', 'instance': 'condition/poisoned@' + HERO_TOKEN['id'], 'source': HERO_TOKEN['id'],
                'parent': None, 'expires_at': 18}
    invisible = {'id': 'condition/invisible', 'instance': 'condition/invisible', 'source': None, 'parent': None, 'expires_at': None}
    meta = {poisoned['instance']: {'condition': poisoned['id'], 'source': HERO_TOKEN['id'], 'visibility': 'known', 'posed_by': 'player', 'clock': 0},
            invisible['instance']: {'condition': invisible['id'], 'source': None, 'visibility': 'hidden', 'posed_by': 'gm', 'clock': 0}}
    goblin['rules'] = {'conditions': [poisoned] + ([invisible] if gm else []),
                       'condition_meta': {k: v for k, v in meta.items() if gm or v['visibility'] != 'hidden'}, 'concentrating_on': None}
    hero = next(t for t in snapshot['tokens'] if t['id'] == HERO_TOKEN['id'])
    hero['rules'] = {'conditions': [{'id': 'condition/prone', 'instance': 'condition/prone', 'source': None, 'parent': None, 'expires_at': None}],
                     'condition_meta': {'condition/prone': {'condition': 'condition/prone', 'visibility': 'known', 'posed_by': 'gm', 'clock': 0}}}
    return snapshot


def conditions_api(page, posted):
    def route(route):
        if route.request.method == 'POST':
            posted.append((route.request.url.split('?')[0], route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json',
                                 body=json.dumps({'outcome': 'effects', 'rules': {'effects': [], 'notes': [{'code': 'saved'}]}, 'version': 5}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps(CATALOG))
    page.route('**/conditions**', route)


def wait(page, items, count=1):
    for _ in range(60):
        if len(items) >= count:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f'nothing posted: {items}')


def test_gm_sees_every_condition_on_the_token_and_reveals_a_hidden_one(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, with_conditions(state('combat', gm=True, combat=COMBAT), gm=True))
    posted = []
    conditions_api(page, posted)
    page.goto(f'{server}/sessions/{SESSION}')
    badge = page.get_by_role('button', name='État Empoisonné sur Gobelin')
    badge.wait_for()
    hidden = page.get_by_role('button', name='État Invisible sur Gobelin (caché aux joueurs)')
    assert hidden.inner_text() == 'In' and badge.inner_text() == 'Em'
    badge.click()
    detail = page.get_by_role('dialog', name='Détail de l’état Empoisonné')
    detail.get_by_text('Désavantage aux jets d’attaque et de caractéristique').wait_for()
    assert detail.locator('.duration').inner_text() == 'Durée : 2 rounds restants'
    assert detail.locator('.source').inner_text() == 'Source : Lyra'
    assert detail.locator('.visibility').inner_text() == 'Connu des joueurs'
    table.shot('conditions-token-detail')
    detail.get_by_role('button', name='Fermer').click()
    hidden.click()
    secret = page.get_by_role('dialog', name='Détail de l’état Invisible')
    assert secret.locator('.visibility').inner_text() == 'Caché aux joueurs'
    secret.get_by_role('button', name='Révéler').click()
    wait(page, posted)
    url, body = posted[0]
    assert url.endswith(f'/sessions/{SESSION}/conditions/reveal')
    assert body['token_id'] == GOBLIN['id'] and body['instance'] == 'condition/invisible' and body['expected_version'] == 5
    # The pose form: names and saves come from the rules catalog, the GM may hide the condition.
    open_tool(page, 'Poser un état')  # YVE-555 : ☰ Règles
    form = page.get_by_role('region', name='Poser un état')
    form.get_by_label('Cible').select_option(label='Gobelin')
    form.get_by_label('État').select_option(label='Empoisonné')
    form.get_by_label('Sauvegarde').select_option(label='Constitution')
    form.get_by_label('DD').fill('13')
    form.get_by_label('Caché aux joueurs').check()
    form.get_by_role('button', name='Poser').click()
    wait(page, posted, 2)
    url, body = posted[1]
    assert url.endswith(f'/sessions/{SESSION}/conditions')
    assert body['target'] == GOBLIN['id'] and body['condition'] == 'condition/poisoned' and body['visibility'] == 'hidden'
    assert body['save'] == {'ability': 'con', 'dc': 13} and 'source' not in body
    form.get_by_text('Sauvegarde réussie : l’état n’est pas posé.').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_player_sees_their_conditions_on_the_sheet_and_poses_from_their_character(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, with_conditions(state('combat', combat=COMBAT), gm=False))
    posted = []
    conditions_api(page, posted)
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Ma fiche')
    page.get_by_text('États · Ressources · Initiative').click()  # YVE-553 : repliés en bas de « Ma fiche »
    own = page.get_by_role('list', name='États de Lyra')
    own.locator('summary', has_text='À terre').click()
    own.get_by_text('Durée : Se relever met fin à l’état').wait_for()
    own.scroll_into_view_if_needed()
    table.shot('conditions-player-sheet')
    form = page.get_by_role('region', name='Poser un état')
    assert form.get_by_label('Caché aux joueurs').count() == 0 and form.get_by_label('Source').count() == 0
    form.get_by_label('Cible').select_option(label='Gobelin')
    form.get_by_label('État').select_option(label='À terre')
    form.get_by_role('button', name='Poser').click()
    wait(page, posted)
    _, body = posted[0]
    assert body['source'] == HERO_TOKEN['id'] and body['visibility'] == 'known' and 'save' not in body
    back_to_story(page)
    # Le combat montre les états de l'ennemi, sans ceux que le MJ garde cachés.
    target = page.get_by_role('list', name='États de Gobelin')
    assert target.locator('summary').all_inner_texts() == ['Empoisonné']
    assert 'Invisible' not in target.inner_text() and 'caché' not in target.inner_text()
    assert not table.errors, table.errors
    page.close()
