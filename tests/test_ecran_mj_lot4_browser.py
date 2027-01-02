"""YVE-555 (écrans simplifiés, lot 4), écran du MJ en exploration et en combat, 1280 × 800 et 390 × 844, contre la table scriptée
de test_modes_browser (et la vraie table pour la fuite : test_a_hidden_element_reaches_no_player_before_reveal).

Exploration : la carte avec ses outils ; à droite « Caché ici » (éléments, pièges, pions, lieux non visités, zones cachées, un
« Révéler » chacun), les joueurs et le dernier message. Combat : la carte ; à droite l'initiative avec les PV, l'économie du tour,
« Tour suivant » (doré) et « Fin du combat », puis une carte « Refuser / Accorder » par demande de portée. Ce qui a quitté l'écran
est dans ☰ Outils (Préparation, Règles, Table)."""
import json
import re

import pytest

from tests.test_ecran_mj_browser import SCENES, gm_state, open_tools
from tests.test_hidden_rolls_browser import listing
from tests.test_modes_browser import COMBAT, GM, GOBLIN, HERO_TOKEN, PARTY, SESSION, Table, back_to_table, open_tool, browser, server  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PLACE = {'id': 'element/00000000-0000-4000-8000-0000000000e3', 'kind': 'place', 'label': {'fr': 'Crique des épaves'}, 'detail': '', 'x': 9, 'y': 6, 'visibility': 'gm'}
ZONE = {'x': 1, 'y': 5, 'w': 2, 'h': 2}
REQUEST = 'range-request/00000000-0000-4000-8000-0000000000f1'


def pending(status='pending'):
    return {'id': REQUEST, 'user': HERO_TOKEN['id'], 'target': GOBLIN['id'], 'source': {'spell': 'spell/fire-bolt'}, 'label': 'fire bolt', 'status': status,
            'range': {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_feet': 20, 'distance_meters': 6, 'distance_cells': 4,
                      'normal_feet': 5, 'normal_meters': 1.5, 'long_feet': None, 'long_meters': None}}


def arrive(browser, server, mode, *, wide=True, requests=(), lang='fr', unidentified=False):
    page = browser.new_page(viewport={'width': 1280, 'height': 800} if wide else {'width': 390, 'height': 844}, is_mobile=not wide, has_touch=not wide)
    value = gm_state(mode, combat=COMBAT if mode == 'combat' else None)
    value['elements'] = value['elements'] + [PLACE]
    if unidentified:
        value['tokens'] = [t | ({'identified': False} if t['id'] == GOBLIN['id'] else {}) for t in value['tokens']]
    value['fog'] = value['fog'] | {'hidden': [ZONE]}
    table = Table(page, 'gm', GM, value)
    decisions = []

    def ranges(route):
        if route.request.method == 'POST':
            decisions.append((route.request.url.rsplit('/', 2)[-2], route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(pending('accepted')))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': list(requests)}))
    page.route('**/range-requests**', ranges)
    page.route('**/tv-pairings', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': []})))
    page.route('**/recording', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'state': 'off', 'mine': None, 'accepted': 0, 'expected': 2, 'role': 'gm'})))
    page.route('**/scenes?*', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(SCENES)))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}' + ('?lang=en' if lang == 'en' else ''))
    page.locator('.gm-bar').wait_for()
    return page, table, decisions


def headings(page):
    return [h.strip() for h in page.locator('main.gm-main:not([hidden]) h2').all_text_contents()]


@pytest.mark.parametrize('wide', [True, False], ids=['pc-1280', 'phone-390'])
def test_exploration_has_the_map_with_its_tools_and_hidden_here_on_the_right(server, browser, wide):
    page, table, _ = arrive(browser, server, 'exploration', wide=wide)
    hidden = page.get_by_role('region', name='Caché ici')
    hidden.wait_for()
    rows = [r.replace('\n', ' ') for r in hidden.locator('li').all_inner_texts()]
    assert [r.split(' · ')[-1].replace(' Révéler', '').strip() for r in rows] == ['piège', 'lieu non visité', 'pion', 'zone cachée'], rows
    assert 'Dalle piégée' in rows[0] and 'Crique des épaves' in rows[1] and 'Zone 1,5 · 2×2' in rows[3]
    assert hidden.get_by_role('button', name='Révéler').count() == 4
    assert 'Ajouter un élément ou un pion' in hidden.inner_text() and 'Préparation' in hidden.inner_text()
    assert 'Traces de griffes' not in hidden.inner_text()  # déjà public : rien à révéler
    assert page.get_by_role('region', name='Joueurs').get_by_text('PV 9 / 24').is_visible()
    assert page.get_by_role('region', name='Dernier message').is_visible()
    # La carte et ses outils : mesurer, dessiner, brouillard, zone cachée ; les formulaires ont quitté l'écran.
    assert page.locator('.map-panel canvas, .map-panel .battlemap').first.is_visible()
    shown = headings(page)
    for gone in ('Éléments préparés', 'Éléments cachés', 'Lieux non visités', 'Pions', 'Brouillard de guerre', 'Image et ambiance du lieu', 'Dés', 'Jet caché rapide'):
        assert gone not in shown, (gone, shown)
    assert page.get_by_role('form', name='Raconter').is_visible()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot(f'mj-exploration-lot4-{"1280" if wide else "390"}')
    assert not table.errors, table.errors
    page.close()


def test_reveal_sends_the_right_command_for_an_element_a_place_a_token_and_a_zone(server, browser):
    page, table, _ = arrive(browser, server, 'exploration')
    hidden = page.get_by_role('region', name='Caché ici')
    hidden.get_by_role('button', name='Révéler Dalle piégée').click()
    sent = table.command('element.update')['payload']
    assert sent['element_id'].endswith('e2') and sent['visibility'] == 'public'
    hidden.get_by_role('button', name='Révéler Crique des épaves').click()
    assert [c for c in table.sent if c['type'] == 'element.update'][-1]['payload']['element_id'].endswith('e3')
    hidden.get_by_role('button', name=re.compile('^Révéler (?!Dalle|Crique|Zone)')).click()
    token = table.command('token.update')['payload']
    assert token['visibility'] == 'public' and token['token_id'].endswith('3')
    hidden.get_by_role('button', name='Révéler Zone 1,5 · 2×2').click()
    assert table.command('fog.update')['payload']['fog'] == []
    page.close()


def test_the_forms_left_the_screen_and_each_one_is_in_its_tool(server, browser):
    page, table, _ = arrive(browser, server, 'exploration')
    open_tool(page, 'Éléments et lieux')
    assert {'Éléments préparés', 'Lieux non visités'} <= set(headings(page))
    page.get_by_role('button', name='Ajouter (caché)').wait_for()
    page.get_by_label('Nom').fill('Levier <b>rouillé</b> "A\'"')
    page.get_by_role('button', name='Ajouter (caché)').click()
    created = table.command('element.create')['payload']
    assert created['label'] == {'fr': 'Levier <b>rouillé</b> "A\'"'} and created['visibility'] == 'gm'
    back_to_table(page)
    open_tool(page, 'Pions')
    assert 'Pions' in headings(page) and page.get_by_role('button', name='Ajouter le pion').is_visible()
    back_to_table(page)
    open_tool(page, 'Image et ambiance du lieu')
    assert 'Image et ambiance du lieu' in headings(page) and page.get_by_role('button', name='Diffuser').is_visible()
    back_to_table(page)
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')
    shown = headings(page)
    assert 'Brouillard de guerre' in shown and 'Zones cachées' in shown and 'Terrain difficile' in shown, shown
    assert page.get_by_role('button', name='Révéler la zone').is_visible()
    back_to_table(page)
    assert page.get_by_role('region', name='Caché ici').is_visible()  # l'écran d'exploration est intact au retour
    page.close()


@pytest.mark.parametrize('wide', [True, False], ids=['pc-1280', 'phone-390'])
def test_combat_has_the_initiative_with_hit_points_the_economy_and_the_two_buttons(server, browser, wide):
    page, table, _ = arrive(browser, server, 'combat', wide=wide)
    card = page.get_by_role('region', name='Combat en cours')
    card.wait_for()
    order = [r.replace('\n', ' ') for r in card.locator('.gm-initiative li').all_inner_texts()]
    assert 'Lyra' in order[0] and 'joue' in order[0] and 'PV 9 / 24' in order[0], order
    assert 'Gobelin' in order[1]
    assert card.get_by_text('Round 2').is_visible()
    assert card.get_by_role('group', name='Économie d’action').is_visible()  # l'économie du tour en cours
    card.get_by_role('button', name=re.compile('Gobelin.*détail')).click()  # toucher ▾
    assert card.get_by_role('group', name='Détail du combattant').is_visible()
    next_turn = card.get_by_role('button', name='Tour suivant')
    assert next_turn.evaluate('e => getComputedStyle(e).backgroundColor') != 'rgba(0, 0, 0, 0)' and next_turn.is_visible()
    next_turn.click()
    assert table.command('combat.next')
    card.get_by_role('button', name='Fin du combat').click()
    assert table.command('combat.end')
    assert 'Dés' not in headings(page) and 'Points de vie' not in headings(page)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot(f'mj-combat-lot4-{"1280" if wide else "390"}')
    assert not table.errors, table.errors
    page.close()


# YVE-567 : le bloc de statistiques d'un monstre SRD tel que rpg-rules le donne (et que la table le copie dans npc.stats).
SRD_STATS = {'hp': {'average': 32, 'formula': '5d8 + 10'}, 'ac': 12, 'speed': {'walk': 30, 'swim': 30}, 'initiative': {'mod': 1, 'score': 11}}


@pytest.mark.parametrize('lang, speed', [('fr', 'vitesse 9 m'), ('en', 'vitesse 30 ft')], ids=['fr', 'en'])
def test_the_creature_detail_reads_hit_points_armor_and_speed_not_raw_data(server, browser, monkeypatch, lang, speed):
    monkeypatch.setitem(PARTY, 'npcs', [{'token_id': GOBLIN['id'], 'ref': GOBLIN['source_ref'], 'visibility': 'public', 'stats': SRD_STATS}])
    page, table, _ = arrive(browser, server, 'combat', lang=lang)
    card = page.get_by_role('region', name='Combat en cours')
    card.wait_for()
    toggle = card.get_by_role('button', name=re.compile('Gobelin.*détail'))
    assert toggle.inner_text().startswith('PV 32'), toggle.inner_text()
    toggle.click()
    detail = card.get_by_role('group', name='Détail du combattant').inner_text()
    assert f'PV 32 · CA 12 · {speed}' in detail, detail
    assert not any(raw in detail for raw in ('{', '}', 'average', 'formula', '_')), detail
    table.shot(f'mj-combat-stats-{lang}')
    assert not table.errors, table.errors
    page.close()


def test_the_gm_is_told_what_players_see_of_an_unidentified_creature(server, browser):
    hint = 'Les joueurs voient « Créature inconnue » : identifiez-la pour leur révéler son nom'
    for unidentified in (False, True):
        page, table, _ = arrive(browser, server, 'combat', unidentified=unidentified)
        open_tool(page, 'Pions')
        assert page.get_by_role('button', name='Identifier' if unidentified else 'Masquer l’identité').first.is_visible()
        assert page.get_by_text(hint).count() == (1 if unidentified else 0), page.locator('main').inner_text()
        page.close()


def test_a_range_request_arrives_as_a_card_and_is_granted_in_one_click(server, browser):
    page, table, decisions = arrive(browser, server, 'combat', requests=[pending()])
    card = page.get_by_role('region', name='Demande de Lyra')
    card.wait_for()
    assert 'fire bolt' in card.inner_text() and 'Gobelin' in card.inner_text() and 'hors de portée' in card.inner_text()
    assert card.get_by_role('button', name='Refuser').is_visible()
    card.get_by_role('button', name='Accorder').click()
    for _ in range(40):
        if decisions:
            break
        page.wait_for_timeout(50)
    assert decisions[0][0] == REQUEST.removeprefix('range-request/') and decisions[0][1]['accepted'] is True
    page.close()


def test_the_dice_block_of_the_combat_moved_to_the_rules_tools(server, browser):
    page, table, _ = arrive(browser, server, 'combat')
    assert page.get_by_role('region', name='Demandes d’exception de portée').count() == 0
    open_tool(page, 'Dés et jets de règles')
    assert 'Dés' in headings(page)
    page.locator('section.panel', has=page.get_by_role('heading', name='Dés', exact=True)).get_by_role('button', name='Lancer', exact=True).click()
    assert table.command('hidden_roll.create')['payload']['expression'] == '1d20'
    back_to_table(page)
    open_tool(page, 'Demandes d’exception de portée')
    assert page.get_by_text('Les joueurs peuvent demander une exception').is_visible()
    page.close()


def test_the_tools_menu_lists_the_new_entries_in_their_groups(server, browser):
    page, table, _ = arrive(browser, server, 'exploration')
    menu = open_tools(page)
    text = menu.inner_text()
    for entry in ('Éléments et lieux', 'Pions', 'Image et ambiance du lieu', 'Carte : brouillard, niveau, vision et zones', 'Demandes d’exception de portée'):
        assert entry in text, entry
    page.close()
