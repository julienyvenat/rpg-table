"""Browser proof of the distances lot 2 (CDC Mesure des distances, MD-4, MD-6, MD-7, MD-12, MD-13) on a 390 px phone.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket). While Lyra's token is dragged
the map says « 3 m / reste 3 m » and, beyond the movement left, refuses the move before sending it; with a spell whose
range is too short the goblin is greyed but still selectable, « Demander au MJ » sends the request, and the GM's
acceptance launches the roll with the exception. The GM accepts or refuses in one click. The server side (bands by role,
long range disadvantage, refusal, journal, AI GM) is covered by test_ranges.py.
"""
import json

from tests.test_one_click_browser import CATALOG
from tests.test_modes_browser import open_tool, see_map, ALICE, COMBAT, GM, GOBLIN, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401
from tests.test_zones_browser import cell_point

MAP = '.map-screen rpg-battlemap'
# Lyra's sheet: a spell attack for Fire Bolt (YVE-553 : l'attaque de sort est choisie dans « Autre… », plus dans un jet libre).
OPTIONS = {'available': True, 'token': HERO_TOKEN['id'], 'character_version': 3, 'checks': [],
           'attacks': [{'id': 'spell_attack:class/wizard', 'kind': 'spell', 'class': 'class/wizard', 'attack_bonus': 5}]}


def sheet(page):
    page.route('**/conditions**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(CATALOG)))
    page.route('**/roll-options**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(OPTIONS)))
    page.route('**/dice-mode', lambda route: route.fulfill(status=200, content_type='application/json',
                                                           body=json.dumps({'campaign': 'server', 'mine': None, 'effective': 'server'})))
    page.route('**/zones/template', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                body=json.dumps({'spell': 'spell/fire-bolt', 'available': True, 'area': None})))


def fire_bolt(page):
    mine = page.get_by_role('region', name='C’est ton tour')
    mine.wait_for()
    mine.get_by_role('button', name='Autre…').click()
    mine.get_by_role('group', name='Sorts').get_by_role('button', name='fire bolt').click()
    return mine
REQUEST = 'range-request/00000000-0000-4000-8000-0000000000a1'


def metric(snapshot):
    """1,5 m per cell: Lyra walks 9 m (30 ft) and already used 3 m (10 ft) this turn."""
    snapshot['map'].update(distance_per_cell=1.5, unit='m')
    return snapshot


def drag(page, start, end, release=True):
    page.mouse.move(*cell_point(page, MAP, start[0] + .5, start[1] + .5))
    page.mouse.down()
    page.mouse.move(*cell_point(page, MAP, end[0] + .5, end[1] + .5), steps=6)
    text = page.evaluate('host => document.querySelector(host).shadowRoot.querySelector(".move-label").textContent', MAP)
    if release:
        page.mouse.up()
    return text


def test_player_drags_their_token_and_sees_the_movement_left(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, metric(state('combat', combat=COMBAT)))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('region', name='C’est ton tour').wait_for()
    see_map(page)
    page.locator(MAP).wait_for()
    # MD-4: two cells of 1,5 m from (2, 3): 3 m moved, 3 m left of the 6 m Lyra still has.
    assert drag(page, (2, 3), (4, 3), release=False) == '3 m (2 cases) / reste 3 m'
    table.shot('ranges-move-390')
    page.mouse.up()
    sent = table.command('token.move')['payload']
    assert (sent['x'], sent['y']) == (4, 3) and 'override_speed' not in sent
    # MD-6: six cells (9 m) is beyond what is left: said in red, and nothing goes to the table.
    page.wait_for_timeout(300)  # a new touch, as a finger does: the first gesture has ended
    count = len(table.sent)
    label = drag(page, (2, 3), (8, 3), release=False)
    assert label == '9 m (6 cases) / reste 0 m — au-delà du déplacement (6 m)'
    assert page.evaluate('host => document.querySelector(host).shadowRoot.querySelector(".move-label").classList.contains("over")', MAP)
    page.mouse.up()
    page.wait_for_timeout(200)
    assert len(table.sent) == count
    assert 'Seul le MJ peut vous déplacer plus loin' in page.evaluate(
        'host => document.querySelector(host).shadowRoot.querySelector(".status").textContent', MAP)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()


def test_out_of_range_target_is_greyed_and_the_gm_grants_an_exception(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, metric(state('combat', combat=COMBAT)))
    calls = []

    def ranges(route):
        body = route.request.post_data_json
        calls.append(('ranges', body))
        band = {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_feet': 20, 'distance_meters': 6, 'distance_cells': 4,
                'normal_feet': 5, 'normal_meters': 1.5, 'long_feet': None, 'long_meters': None}
        route.fulfill(status=200, content_type='application/json', body=json.dumps(
            {'user': body['user'], 'source': body['source'], 'approximate': False, 'targets': [band], 'notes': []}))

    def requests(route):
        if route.request.method == 'POST':
            calls.append(('ask', route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(pending()))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': []}))

    def resolve(route):
        calls.append(('resolve', route.request.post_data_json))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'outcome': 'effects', 'rules': {'effects': [
            {'brick': 'outcome.d20_test', 'total': 17, 'success': True}]}, 'notices': [], 'server_rolls': []}))
    sheet(page)
    page.route('**/ranges', ranges)
    page.route('**/range-requests**', requests)
    page.route('**/resolve', resolve)
    page.goto(f'{server}/sessions/{SESSION}')

    # MD-7: with Fire Bolt (as Lyra's sheet says), the goblin is greyed, out of range, still selectable (MD-12).
    mine = fire_bolt(page)
    mine.locator('.target.out-of-range', has_text='Gobelin').wait_for()
    assert '6 m (4 cases) · hors de portée (1,5 m)' in mine.locator('.target', has_text='Gobelin').inner_text().replace('\n', ' ')
    assert ('ranges', {'user': HERO_TOKEN['id'], 'source': {'spell': 'spell/fire-bolt'}, 'lang': 'fr'}) in calls
    mine.get_by_role('radio', name='Gobelin').click()
    assert mine.get_by_role('button', name='Attaquer Gobelin').is_disabled()
    mine.get_by_role('button', name='Demander au MJ').click()
    for _ in range(40):
        if any(kind == 'ask' for kind, _ in calls):
            break
        page.wait_for_timeout(50)
    # The table tells the author (and the GM) through `range_request.updated`.
    table.socket.send(json.dumps({'v': 1, 'type': 'range_request.updated', 'payload': pending()}))
    page.get_by_text('Demande envoyée au MJ').first.wait_for()
    ask = next(body for kind, body in calls if kind == 'ask')
    assert {k: ask[k] for k in ('user', 'target', 'source', 'label')} == {
        'user': HERO_TOKEN['id'], 'target': GOBLIN['id'], 'source': {'spell': 'spell/fire-bolt'}, 'label': 'fire bolt'}
    table.shot('ranges-ask-390')

    # MD-13: the GM accepts; the roll goes at once with the exception, as if « Attaquer » had been pressed.
    table.socket.send(json.dumps({'v': 1, 'type': 'range_request.updated', 'payload': pending() | {'status': 'accepted', 'decided_by': 'gm'}}))
    page.get_by_role('region', name='Résultat de l’attaque').get_by_text('Touché').wait_for()
    sent = next(body for kind, body in calls if kind == 'resolve')
    assert sent['range'] == {'spell': 'spell/fire-bolt'} and sent['range_exception'] == REQUEST
    assert sent['action']['target'] == GOBLIN['id'] and sent['action']['kind'] == 'attack_roll'
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()


def test_an_exception_found_after_a_reload_waits_for_the_player(server, browser):
    """Une exception accordée avant le rechargement ne lance rien toute seule : « Lancer » revient, le joueur décide."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, metric(state('combat', combat=COMBAT)))
    sent = []
    band = {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_meters': 6, 'distance_cells': 4,
            'normal_meters': 1.5, 'long_meters': None}
    page.route('**/ranges', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'approximate': False, 'targets': [band], 'notes': []})))
    page.route('**/range-requests**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'items': [pending() | {'status': 'accepted', 'decided_by': 'gm'}]})))
    page.route('**/resolve', lambda route: (sent.append(route.request.post_data_json), route.fulfill(
        status=200, content_type='application/json', body=json.dumps({'outcome': 'effects', 'rules': {'effects': []}, 'notices': []}))))
    sheet(page)
    page.goto(f'{server}/sessions/{SESSION}')
    mine = fire_bolt(page)
    mine.get_by_role('radio', name='Gobelin').click()
    mine.get_by_role('button', name='Attaquer Gobelin').wait_for()
    page.wait_for_timeout(500)
    assert sent == []
    assert mine.get_by_role('button', name='Attaquer Gobelin').is_enabled()  # accordée : le bouton doré est libre, le joueur décide
    mine.get_by_role('button', name='Attaquer Gobelin').click()
    for _ in range(40):
        if sent:
            break
        page.wait_for_timeout(50)
    assert sent[0]['range_exception'] == REQUEST
    assert not table.errors, table.errors
    page.close()


def test_gm_accepts_or_refuses_in_one_click(server, browser):
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, state('combat', gm=True, combat=COMBAT))
    decisions = []

    def requests(route):
        if route.request.method == 'POST':
            decisions.append((route.request.url.rsplit('/', 2)[-2], route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(pending() | {'status': 'refused'}))
        if route.request.method == 'PATCH':
            decisions.append(('switch', route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body='{}')
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': [pending()]}))
    page.route('**/range-requests**', requests)
    page.goto(f'{server}/sessions/{SESSION}')
    # YVE-555 : la demande arrive en carte « Demande de Lyra » avec Refuser / Accorder ; le réglage de séance est dans ☰ Règles.
    panel = page.get_by_role('region', name='Demande de Lyra')
    panel.get_by_text('fire bolt contre Gobelin : 6 m (4 cases) · hors de portée (1,5 m)').wait_for()
    panel.get_by_label('Raison (facultatif)').fill('Trop loin pour ce sort.')
    panel.get_by_role('button', name='Refuser').click()
    page.wait_for_function('true')
    for _ in range(40):
        if decisions:
            break
        page.wait_for_timeout(50)
    assert decisions[0][0] == REQUEST.removeprefix('range-request/')
    assert decisions[0][1]['accepted'] is False and decisions[0][1]['reason'] == 'Trop loin pour ce sort.'
    open_tool(page, 'Demandes d’exception de portée')
    page.get_by_label('Les joueurs peuvent demander une exception (séance)').click()  # the table's state decides the box
    for _ in range(40):
        if len(decisions) > 1:
            break
        page.wait_for_timeout(50)
    assert decisions[1] == ('switch', decisions[1][1]) and decisions[1][1]['enabled'] is False
    assert not table.errors, table.errors
    page.close()


def pending():
    return {'id': REQUEST, 'seq': 1, 'status': 'pending', 'actor_sub': ALICE, 'user': HERO_TOKEN['id'], 'target': GOBLIN['id'],
            'source': {'spell': 'spell/fire-bolt'}, 'label': 'fire bolt', 'decided_by': None, 'reason': None,
            'range': {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_meters': 6, 'distance_cells': 4,
                      'normal_meters': 1.5, 'long_meters': None, 'approximate': False}}
