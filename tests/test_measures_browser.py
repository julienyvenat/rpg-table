"""Browser proof of the « Mesurer » tool (CDC Mesure des distances, lot 1) on a 390 px phone and on the TV.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket). The ruler follows the finger
in less than 150 ms with no table call, the rules engine is asked once when the finger lifts (« 9 m (6 cases) » from
Lyra's token), a new touch adds a waypoint, the measure is private until « Partager sur la télé », an approximate
distance says so, and the TV draws a shared measure then removes it. The server side (privacy by role, engine, flat
fallback) is covered by test_measures.py and test_measures_real.py.
"""
import json

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_zones_browser import cell_point

MAP = '.map-screen rpg-battlemap'


def seen():
    """The exploration scene with the whole map revealed: Lyra knows every cell, so the ruler may go anywhere (MD-10)."""
    value = state('exploration')
    value['fog']['revealed'] = [{'x': 0, 'y': 0, 'w': 12, 'h': 8}]
    return value


def measures_api(page, *, down=False):
    """Scripted `POST /measures`: one cell per step, 1.5 m per cell, or the table's approximate answer."""
    calls = []

    def route(route):
        if route.request.method == 'POST':
            body = route.request.post_data_json
            calls.append(body)
            cells = sum(max(abs(b['x'] - a['x']), abs(b['y'] - a['y'])) for a, b in zip(body['points'], body['points'][1:]))
            answer = {'measure_id': body['measure_id'], 'actor_sub': ALICE, 'points': body['points'], 'shared': body['shared'],
                      'distance': {'cells': cells, 'feet': cells * 5, 'meters': cells * 1.5}, 'approximate': down,
                      'diagonal_method': None if down else 'equal', 'notes': ['rules_unavailable'] if down else []}
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(answer))
        if route.request.method == 'DELETE':
            calls.append({'delete': route.request.url.rsplit('/', 1)[-1]})
            return route.fulfill(status=204, body='')
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': []}))
    page.route('**/measures**', route)
    return calls


def labels(page, host):
    return page.evaluate('''host => [...document.querySelector(host).shadowRoot.querySelectorAll('.measure-layer text')]
        .map(t => t.textContent)''', host)


def press(page, host, start, *moves, release=True):
    """A touch on the cell `start` (its centre), then a slide through `moves`, each shorter than the 350 ms rest."""
    page.mouse.move(*cell_point(page, host, start[0] + .5, start[1] + .5))
    page.mouse.down()
    for x, y in moves:
        page.mouse.move(*cell_point(page, host, x + .5, y + .5), steps=3)
        page.wait_for_timeout(60)
    if release:
        page.mouse.up()


def test_player_measures_from_the_token_to_the_door_and_shares_it(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    calls = measures_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.locator(MAP).wait_for()
    page.get_by_role('button', name='📏 Mesurer').click()
    page.get_by_text('chaque nouvel appui ajoute un point de passage').wait_for()

    # MD-1: from Lyra's token (2, 3) to the door (8, 3). The ruler follows the finger, nothing reaches the table yet.
    press(page, MAP, (2, 3), (4, 3), (6, 3), release=False)
    page.evaluate('''host => { const layer = document.querySelector(host).shadowRoot.querySelector('.measure-layer');
        window.__drawn = null; window.__sent = performance.now();
        new MutationObserver((_, observer) => { window.__drawn = performance.now(); observer.disconnect(); })
          .observe(layer, {childList: true, subtree: true, characterData: true}); }''', MAP)
    page.mouse.move(*cell_point(page, MAP, 8.5, 3.5))
    page.wait_for_function('window.__drawn !== null')
    assert page.evaluate('window.__drawn - window.__sent') < 150
    assert labels(page, MAP) == ['9 m (6 cases)'] and calls == []
    page.mouse.up()
    page.locator('.measure-value', has_text='9 m (6 cases)').wait_for()
    page.get_by_text('Visible par vous seul.').wait_for()
    assert calls == [{'measure_id': calls[0]['measure_id'], 'points': [{'x': 2, 'y': 3}, {'x': 8, 'y': 3}], 'shared': False, 'lang': 'fr'}]
    page.wait_for_timeout(500)
    assert len(calls) == 1  # the finger rested, then lifted: asked once

    # MD-2: a new touch adds a waypoint; the ruler turns at the door.
    press(page, MAP, (8, 3), (8, 5), (8, 7))
    page.locator('.measure-value', has_text='15 m (10 cases)').wait_for()
    assert calls[-1]['points'] == [{'x': 2, 'y': 3}, {'x': 8, 'y': 3}, {'x': 8, 'y': 7}]
    assert calls[-1]['measure_id'] == calls[0]['measure_id']
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('measure-390-private')

    # MD-9: shared in one gesture, with the same points (the table reuses the engine's answer).
    page.get_by_role('button', name='Partager sur la télé').click()
    page.get_by_role('button', name='Ne plus partager').wait_for()
    page.get_by_text('Visible sur la télé et les écrans du groupe.').wait_for()
    assert calls[-1]['shared'] is True and calls[-1]['points'] == calls[-2]['points']
    # « Effacer » takes it off the TV and starts a new ruler.
    page.get_by_role('button', name='Effacer').click()
    page.wait_for_function('document.querySelector(".map-screen rpg-battlemap").shadowRoot.querySelectorAll(".measure-layer g").length === 0')
    assert calls[-1] == {'delete': calls[0]['measure_id']}
    assert not table.errors, table.errors
    page.close()


def test_engine_down_the_distance_is_marked_approximate(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    measures_api(page, down=True)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (8, 3))
    page.locator('.measure-value', has_text='≈ 9 m (6 cases)').wait_for()
    page.get_by_text('Distance approximative : le moteur de règles ne répond pas.').wait_for()
    assert labels(page, MAP) == ['≈ 9 m (6 cases)']
    assert not table.errors, table.errors
    page.close()


def test_tv_draws_a_shared_measure_and_removes_it(server, browser):
    """MD-9, MD-11 : une mesure partagée (ici par le MJ) arrive sur la télé, puis la quitte."""
    tv = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(tv, 'gm', GM, state('exploration'))
    measures_api(tv)
    tv.goto(f'{server}/sessions/{SESSION}/tv')
    host = '.tv-map rpg-battlemap'
    tv.locator(host).wait_for()
    shared = {'measure_id': '7a1d1c1e-0000-4000-8000-0000000000a1', 'actor_sub': GM, 'shared': True,
              'points': [{'x': 2, 'y': 3}, {'x': 8, 'y': 3}], 'distance': {'cells': 6, 'feet': 30, 'meters': 9},
              'approximate': False, 'diagonal_method': 'equal', 'notes': []}
    table.socket.send(json.dumps({'v': 1, 'type': 'measure.shared', 'payload': shared}))
    tv.wait_for_function(f'''document.querySelector('{host}').shadowRoot.querySelectorAll('.measure-layer g.shared').length === 1''')
    assert labels(tv, host) == ['9 m (6 cases)']
    table.shot('tv-shared-measure')
    table.socket.send(json.dumps({'v': 1, 'type': 'measure.cleared', 'payload': {'measure_id': shared['measure_id']}}))
    tv.wait_for_function(f'''document.querySelector('{host}').shadowRoot.querySelectorAll('.measure-layer g').length === 0''')
    assert not table.errors, table.errors
    tv.close()


def test_back_on_the_same_cell_the_answer_shows_again(server, browser):
    """Le doigt se repose (réponse du moteur), part vers une autre case, revient, se lève : même trajet, la réponse déjà
    reçue s'affiche et « Partager » reste possible, sans nouvel appel."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    calls = measures_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (8, 3), release=False)
    page.wait_for_timeout(600)  # rest: the table answers for (2, 3) → (8, 3)
    page.locator('.measure-value', has_text='9 m (6 cases)').wait_for()
    page.mouse.move(*cell_point(page, MAP, 9.5, 3.5), steps=2)
    page.mouse.move(*cell_point(page, MAP, 8.5, 3.5), steps=2)
    page.mouse.up()
    page.locator('.measure-value', has_text='9 m (6 cases)').wait_for()
    assert page.get_by_role('button', name='Partager sur la télé').is_enabled()
    page.wait_for_timeout(500)
    # A slow runner may rest on (9, 3) long enough to ask for it, and then the way back is a new rest that asks again.
    asked = [c['points'][-1] for c in calls]
    assert asked.count({'x': 8, 'y': 3}) == 1 + asked.count({'x': 9, 'y': 3}), asked
    assert not table.errors, table.errors
    page.close()


def test_closed_while_the_engine_answers_the_ruler_does_not_stay_on_the_tv(server, browser):
    """« Fermer la règle » pendant que le moteur répond : la réponse arrivée après coup (qui a remis la mesure partagée
    sur la télé) est retirée aussitôt par son auteur."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    calls = measures_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (8, 3))
    page.get_by_role('button', name='Partager sur la télé').click()
    page.get_by_role('button', name='Ne plus partager').wait_for()
    held = []
    page.route('**/measures', lambda route: held.append(route) if route.request.method == 'POST' else route.fallback())
    press(page, MAP, (8, 3), (8, 5))
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(100)
    assert held, 'the waypoint was not sent'
    page.get_by_role('button', name='Fermer la règle').click()
    page.unroute('**/measures')
    ident = calls[0]['measure_id']
    held[0].fallback()  # the engine answers now: the table has put the ruler back on the TV
    page.wait_for_timeout(500)
    deletes = [c for c in calls if c == {'delete': ident}]
    assert len(deletes) == 2, calls  # the close, then the late answer taken back
    assert not table.errors, table.errors
    page.close()


def test_the_gm_takes_a_shared_ruler_off_the_tv_and_the_author_sees_it_private(server, browser):
    """MD-11 : le MJ retire de la télé la mesure partagée d'un joueur ; la règle du joueur redevient privée et ne
    revient pas sur la télé au prochain arrêt du doigt."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    calls = measures_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (8, 3))
    page.get_by_role('button', name='Partager sur la télé').click()
    page.get_by_role('button', name='Ne plus partager').wait_for()
    table.socket.send(json.dumps({'v': 1, 'type': 'measure.cleared', 'payload': {'measure_id': calls[0]['measure_id']}}))
    page.get_by_role('button', name='Partager sur la télé').wait_for()
    page.get_by_text('Visible par vous seul.').wait_for()
    sent = len(calls)
    press(page, MAP, (8, 3), (8, 5))
    page.wait_for_function(f'() => document.querySelector(".measure-value").textContent.endsWith("cases)")')
    assert len(calls) > sent and calls[-1]['shared'] is False, calls
    page.get_by_text('Visible par vous seul.').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_the_ruler_stops_where_the_characters_have_never_been(server, browser):
    """MD-10 (lot 3) : sur une carte avec murs, la règle du joueur reste sur les cases que ses personnages connaissent
    (`vision.cells`) ; un appui ou un glissement vers l'inexploré ne pose rien et le dit. La table refuse de même."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    snapshot = state('exploration') | {'fog': {'enabled': False, 'revealed': [], 'hidden': []}}
    snapshot['vision'] = {'cells': ('2' * 6 + '1' * 2 + '0' * 4) * 8}  # seen, explored, never seen
    snapshot['tokens'] = snapshot['tokens'] + [{'id': 'token/00000000-0000-4000-8000-0000000000c9', 'source_ref': 'codex:npc/unknown',
        'name': {'fr': 'Créature inconnue', 'en': 'Unknown creature'}, 'x': 10, 'y': 1, 'size': 1, 'visibility': 'public',
        'asset_ref': None, 'identified': False, 'perception': 'spotted'}]  # a silhouette in the unexplored
    table = Table(page, 'player', ALICE, snapshot)
    calls = measures_api(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (5, 3), (7, 3), (10, 3), release=False)
    page.get_by_text('On ne mesure que ce que vos personnages connaissent.').wait_for()
    assert labels(page, MAP) == ['7,5 m (5 cases)']  # held on the last explored cell
    page.mouse.up()
    page.locator('.measure-value', has_text='7,5 m (5 cases)').wait_for()
    assert calls[-1]['points'] == [{'x': 2, 'y': 3}, {'x': 7, 'y': 3}]
    # A new touch in the unexplored adds no waypoint; back on a known cell, the message goes.
    press(page, MAP, (10, 5))
    page.wait_for_timeout(500)
    assert labels(page, MAP) == ['7,5 m (5 cases)'] and len(calls) == 1
    press(page, MAP, (7, 6))
    page.locator('.measure-value', has_text='12 m (8 cases)').wait_for()
    assert not page.get_by_text('On ne mesure que ce que vos personnages connaissent.').is_visible()
    # The silhouette is on the screen already: the ruler reaches it.
    press(page, MAP, (10, 1))
    page.locator('.measure-value', has_text='19,5 m (13 cases)').wait_for()
    table.shot('ruler-out-of-sight')
    # Closing the ruler takes its message away with it.
    press(page, MAP, (11, 1))
    page.get_by_text('On ne mesure que ce que vos personnages connaissent.').wait_for()
    page.get_by_role('button', name='Fermer la règle').click()
    page.wait_for_function(f'''!document.querySelector('{MAP}').shadowRoot.querySelector('.status').textContent''')
    assert not table.errors, table.errors
    page.close()


def test_a_refusal_of_the_table_says_why(server, browser):
    """MD-10 : si la table refuse un point (vue de l'écran en retard sur le brouillard du MJ), la barre dit pourquoi."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    page.route('**/measures**', lambda route: route.fulfill(status=422, content_type='application/json', body=json.dumps(
        {'error': {'code': 'measure_out_of_sight', 'message': 'Unprocessable'}}))
        if route.request.method == 'POST' else route.fulfill(status=200, content_type='application/json', body='{"items": []}'))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.get_by_role('button', name='📏 Mesurer').click()
    press(page, MAP, (2, 3), (8, 3))
    page.get_by_role('alert').filter(has_text='On ne mesure que ce que vos personnages connaissent.').wait_for()
    assert not table.errors, table.errors
    page.close()
