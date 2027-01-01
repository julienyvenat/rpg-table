"""Browser proof of the drawing and pointer tools (CDC Dessin et pointeur partagé, lot 0) on a 390 px phone and on the TV.

Same scripted harness as test_measures_browser.py (built bundle, scripted API and WebSocket): what the screen sends, and
how it draws what the table relays. The table side (relay in under 150 ms, colours, pinned drawings, privacy by role) is
covered by test_drawings.py.
"""
import json

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)
from tests.test_zones_browser import cell_point

MAP = '.map-screen rpg-battlemap'
TV = '.tv-map rpg-battlemap'
ORANGE = '#ff9a1f'


def seen():
    value = state('exploration')
    value['fog']['revealed'] = [{'x': 0, 'y': 0, 'w': 12, 'h': 8}]
    return value


def drawing(ident, shape='arrow', points=((2, 3), (6, 3)), **extra):
    return {'drawing_id': ident, 'session_id': SESSION, 'author_sub': ALICE, 'color': ORANGE, 'shape': shape,
            'points': [{'x': x, 'y': y} for x, y in points], 'pinned': False, 'visibility': 'shared',
            'created_at': '2026-12-19T20:00:00Z', **extra}


def send(table, kind, payload):
    table.socket.send(json.dumps({'v': 1, 'type': kind, 'payload': payload}))


def layer(page, host, selector):
    return page.evaluate('''([host, selector]) => [...document.querySelector(host).shadowRoot.querySelectorAll('.draw-layer ' + selector)]
        .map(node => ({id: node.dataset.drawing, shape: node.dataset.shape, cls: node.getAttribute('class'),
                       ink: node.querySelector('.ink')?.style.stroke || node.querySelector('.dot')?.style.fill || ''}))''', [host, selector])


def slide(page, host, start, end, release=True):
    page.mouse.move(*cell_point(page, host, *start))
    page.mouse.down()
    for step in range(1, 6):
        x = start[0] + (end[0] - start[0]) * step / 5
        y = start[1] + (end[1] - start[1]) * step / 5
        page.mouse.move(*cell_point(page, host, x, y), steps=2)
        page.wait_for_timeout(60)
    if release:
        page.mouse.up()


def near(point, x, y):
    return abs(point['x'] - x) < .05 and abs(point['y'] - y) < .05


def sent(table, kind):
    return [c for c in table.sent if c['type'] == kind]


def open_map(page, table):
    page.goto(f'{table.server}/sessions/{SESSION}')
    page.get_by_role('button', name='🗺 Voir la carte').click()
    page.locator(MAP).wait_for()


def test_player_points_draws_an_arrow_in_their_colour_and_pins_it(server, browser):
    """DP-1 à DP-4 au doigt sur 390 px : le pointage part vers la table et revient animé en moins de 150 ms ; la flèche
    est tracée en direct puis envoyée finie ; éphémère, elle part au bout de 8 s ; épinglée, elle reste."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    table.server = server
    open_map(page, table)
    page.get_by_role('button', name='✏️ Dessiner').click()
    page.get_by_text('Touchez la carte : un signal apparaît chez tout le monde.').wait_for()
    assert touch_targets_ok(page, '.draw-bar')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')

    # DP-1: a touch with « Pointer » sends the point; the table's relay is drawn at once, in the author's colour.
    # (Away from Lyra's token, whose altitude arrows stand next to it.)
    page.mouse.click(*cell_point(page, MAP, 9.5, 5.5))
    pointer = table.command('pointer.show')['payload']
    assert set(pointer) == {'x', 'y'} and near(pointer, 9.5, 5.5)
    page.evaluate('''host => { const layer = document.querySelector(host).shadowRoot.querySelector('.draw-layer');
        window.__drawn = null; window.__sent = performance.now();
        new MutationObserver((_, observer) => { window.__drawn = performance.now(); observer.disconnect(); })
          .observe(layer, {childList: true, subtree: true}); }''', MAP)
    send(table, 'pointer.shown', {'author_sub': ALICE, 'color': ORANGE, **pointer})
    page.wait_for_function('window.__drawn !== null')
    assert page.evaluate('window.__drawn - window.__sent') < 150
    assert layer(page, MAP, '.pointer') == [{'id': None, 'shape': None, 'cls': 'pointer', 'ink': 'rgb(255, 154, 31)'}]
    page.wait_for_function(f'''document.querySelector('{MAP}').shadowRoot.querySelectorAll('.draw-layer .pointer').length === 0''')

    # DP-2: the arrow follows the finger on this screen, live frames go to the table, the finished arrow once.
    page.get_by_role('button', name='➡️ Flèche').click()
    slide(page, MAP, (2.5, 3.5), (6.5, 3.5), release=False)
    assert [d['shape'] for d in layer(page, MAP, '.drawing.live')] == ['arrow']
    frames = sent(table, 'drawing.stroke')
    assert frames and all(f['payload']['shape'] == 'arrow' for f in frames)
    page.mouse.up()
    done = table.command('drawing.create')['payload']
    assert done['shape'] == 'arrow' and done['visibility'] == 'shared' and len(done['points']) == 2
    assert near(done['points'][0], 2.5, 3.5) and near(done['points'][1], 6.5, 3.5)
    assert all(f['payload']['drawing_id'] == done['drawing_id'] for f in frames)
    assert sent(table, 'token.move') == []  # DP-5: the arrow started on Lyra's token, the token stays
    assert page.evaluate(f'''getComputedStyle(document.querySelector('{MAP}').shadowRoot.querySelector('.lift')).display''') == 'none'

    # DP-3, DP-4: the table's relay, in the author's colour, fades after 8 s.
    send(table, 'drawing.created', drawing(done['drawing_id'], points=((2.5, 3.5), (6.5, 3.5)), expires_in_ms=8000))
    page.wait_for_function(f'''document.querySelector('{MAP}').shadowRoot.querySelector('.draw-layer .drawing.ephemeral')''')
    [arrow] = layer(page, MAP, '.drawing')
    assert arrow['id'] == done['drawing_id'] and arrow['ink'] == 'rgb(255, 154, 31)'
    table.shot('drawing-390-arrow')
    page.wait_for_timeout(8300)
    assert layer(page, MAP, '.drawing') == []

    # DP-4: a new arrow, pinned by « Épingler le dernier dessin »; it stays past 8 s.
    slide(page, MAP, (3.5, 5.5), (7.5, 5.5))
    second = table.command('drawing.create')['payload']
    send(table, 'drawing.created', drawing(second['drawing_id'], points=((3.5, 5.5), (7.5, 5.5)), expires_in_ms=8000))
    page.get_by_role('button', name='📌 Épingler le dernier dessin').click()
    assert table.command('drawing.pin')['payload'] == {'drawing_id': second['drawing_id']}
    send(table, 'drawing.pinned', drawing(second['drawing_id'], points=((3.5, 5.5), (7.5, 5.5)), pinned=True))
    page.get_by_role('button', name='Retirer mon dernier dessin épinglé').wait_for()
    page.wait_for_timeout(8300)
    assert [d['cls'] for d in layer(page, MAP, '.drawing')] == ['drawing pinned']
    assert not table.errors, table.errors
    page.close()


def test_moving_a_token_draws_nothing_and_a_long_touch_points(server, browser):
    """DP-5 : sans outil choisi, glisser son jeton le déplace et ne dessine rien ; un appui long sur la carte pointe."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    table.server = server
    open_map(page, table)
    slide(page, MAP, (2.5, 3.5), (4.5, 3.5))
    table.command('token.move')
    assert [c['type'] for c in table.sent if c['type'].startswith(('drawing', 'pointer'))] == []
    page.mouse.move(*cell_point(page, MAP, 8.5, 6.5))
    page.mouse.down()
    page.wait_for_timeout(800)
    page.mouse.up()
    assert near(table.command('pointer.show')['payload'], 8.5, 6.5)
    assert not table.errors, table.errors
    page.close()


def test_pinned_drawings_come_back_on_reconnection_and_the_tv_shows_the_group(server, browser):
    """DP-4, DP-6 : la télé reçoit les dessins épinglés dans l'instantané (reconnexion) et suit pointeurs, tracés et
    dessins du groupe ; la fin de la partie les efface."""
    tv = browser.new_page(viewport={'width': 1920, 'height': 1080})
    snapshot = state('exploration') | {'drawings': [drawing('7a1d1c1e-0000-4000-8000-0000000000d1', 'circle', ((5, 4), (7, 4)), pinned=True)]}
    table = Table(tv, 'gm', GM, snapshot)
    tv.goto(f'{server}/sessions/{SESSION}/tv')
    tv.locator(TV).wait_for()
    tv.wait_for_function(f'''document.querySelector('{TV}').shadowRoot.querySelectorAll('.draw-layer .drawing.pinned').length === 1''')
    assert layer(tv, TV, '.drawing')[0]['shape'] == 'circle'
    send(table, 'drawing.stroke', drawing('7a1d1c1e-0000-4000-8000-0000000000d2', 'freehand', ((1, 1), (1.5, 1.2), (2, 2))))
    send(table, 'pointer.shown', {'author_sub': ALICE, 'color': ORANGE, 'x': 3.5, 'y': 2.5})
    tv.wait_for_function(f'''document.querySelector('{TV}').shadowRoot.querySelectorAll('.draw-layer .drawing.live, .draw-layer .pointer').length === 2''')
    table.shot('drawing-tv')
    assert tv.locator('.draw-bar, .draw-open').count() == 0  # the TV shows, it never draws
    send(table, 'drawings.cleared', {})
    tv.wait_for_function(f'''document.querySelector('{TV}').shadowRoot.querySelectorAll('.draw-layer .drawing').length === 0''')
    assert not table.errors, table.errors
    tv.close()


GM_MAP = '.map-panel rpg-battlemap'


def test_gm_draws_privately_shows_it_clears_all_and_switches_players_off(server, browser):
    """Lot 1 (DP-7, DP-9) : le MJ trace en privé (en pointillés chez lui), le montre au groupe, efface tout d'un geste et
    coupe le dessin des joueurs pour la séance."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, state('exploration', gm=True))
    table.server = server
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator(GM_MAP).wait_for()
    page.get_by_role('button', name='✏️ Dessiner').click()
    page.get_by_label('Dessin privé (vous seul)').check()
    page.get_by_role('button', name='➡️ Flèche').click()
    show = page.get_by_role('button', name='👁️ Montrer au groupe')
    assert show.is_disabled()
    slide(page, GM_MAP, (8.5, 6.5), (11.5, 6.5))
    done = table.command('drawing.create')['payload']
    assert done['visibility'] == 'private'
    assert all(f['payload']['visibility'] == 'private' for f in sent(table, 'drawing.stroke'))
    send(table, 'drawing.created', drawing(done['drawing_id'], points=((8.5, 6.5), (11.5, 6.5)), author_sub=GM,
                                           visibility='private', expires_in_ms=8000))
    page.wait_for_function(f'''document.querySelector('{GM_MAP}').shadowRoot.querySelector('.draw-layer .drawing.private')''')
    table.shot('drawing-gm-private')
    show.click()
    assert table.command('drawing.show')['payload'] == {'drawing_id': done['drawing_id']}
    send(table, 'drawing.created', drawing(done['drawing_id'], points=((8.5, 6.5), (11.5, 6.5)), author_sub=GM, expires_in_ms=8000))
    page.wait_for_function(f'''!document.querySelector('{GM_MAP}').shadowRoot.querySelector('.draw-layer .drawing.private')''')

    page.get_by_role('button', name='🧽 Tout effacer').click()
    assert table.command('drawing.clear')['payload'] == {}

    players = page.get_by_label('Les joueurs peuvent dessiner et pointer (séance)')
    assert players.is_checked()
    with page.expect_request(lambda r: r.url.endswith('/player-drawing') and r.method == 'PATCH') as request:
        players.click()  # controlled by the table: it changes with the next state
    body = request.value.post_data_json
    assert body['enabled'] is False and body['expected_version'] == 5
    assert not table.errors, table.errors
    page.close()


def test_player_tool_is_greyed_while_the_gm_switched_drawing_off(server, browser):
    """DP-9 côté joueur, 390 px : outil grisé et appui long sans effet tant que le dessin est coupé ; rouvert, il revient."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen() | {'player_drawing': False})
    table.server = server
    open_map(page, table)
    page.get_by_text('Le MJ a coupé le dessin pour les joueurs.').wait_for()
    assert page.get_by_role('button', name='✏️ Dessiner').is_disabled()
    page.mouse.move(*cell_point(page, MAP, 8.5, 6.5))
    page.mouse.down()
    page.wait_for_timeout(800)
    page.mouse.up()
    assert sent(table, 'pointer.show') == []
    table.shot('drawing-390-off')
    table.push('state.updated', {'state': seen() | {'player_drawing': True}, 'version': 6, 'change': {'type': 'player_drawing.set'}}, 4)
    page.get_by_role('button', name='✏️ Dessiner').click()
    page.get_by_text('Touchez la carte : un signal apparaît chez tout le monde.').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_a_stroke_survives_the_updates_that_arrive_while_drawing(server, browser):
    """YVE-545 : pendant un tracé au doigt, l'écho de la table, le trait d'un autre joueur et un nouvel état arrivent ;
    le trait suit toujours le doigt, la page ne défile pas, et le dessin fini part entier vers les autres écrans.
    Même chose avec la ligne."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    table.server = server
    open_map(page, table)
    page.get_by_role('button', name='✏️ Dessiner').click()
    page.get_by_role('button', name='〰️ Main levée').click()
    scroll = page.evaluate('scrollY')
    touch = page.context.new_cdp_session(page)

    def finger(kind, x, y):
        points = [] if kind == 'touchEnd' else [{'x': x, 'y': y}]
        touch.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': points})

    def updates(step):
        # What the table sends to every screen while this one draws: its echo of this stroke, a stroke of Bob, a new
        # state of the game (a token moved elsewhere).
        [frame, *_] = sent(table, 'drawing.stroke')[-1:] or [None]
        if frame:
            send(table, 'drawing.stroke', {**frame['payload'], 'author_sub': ALICE, 'color': ORANGE})
        send(table, 'drawing.stroke', drawing('7a1d1c1e-0000-4000-8000-0000000000b0', 'freehand', ((9, 1), (9.5, 1.5 + step / 10)),
                                              author_sub='user/bob', color='#3fa7ff'))
        table.push('state.updated', {'state': seen() | {'version': 6 + step}, 'version': 6 + step, 'change': {'type': 'token.moved'}}, 10 + step)

    def tip(ident):
        return page.evaluate('''([host, ident]) => { const line = document.querySelector(host).shadowRoot
            .querySelector(`.draw-layer [data-drawing="${ident}"] .ink`); return line && line.getAttribute('points').split(' ').at(-1); }''',
                             [MAP, ident])

    start, end = (1.5, 6.5), (7.5, 2.5)
    finger('touchStart', *cell_point(page, MAP, *start))
    for step in range(1, 11):
        x, y = start[0] + (end[0] - start[0]) * step / 10, start[1] + (end[1] - start[1]) * step / 10
        finger('touchMove', *cell_point(page, MAP, x, y))
        page.wait_for_timeout(60)
        updates(step)
        page.wait_for_timeout(40)
        ident = sent(table, 'drawing.stroke')[-1]['payload']['drawing_id']
        # The stroke under the finger is still this device's own, and it reaches the finger.
        assert tip(ident) is not None, f'stroke lost at step {step}'
        tx, ty = map(float, tip(ident).split(','))
        assert abs(tx - x) < .3 and abs(ty - y) < .3, (step, tip(ident))
    finger('touchEnd', 0, 0)
    done = table.command('drawing.create')['payload']
    assert done['shape'] == 'freehand' and done['drawing_id'] == ident
    assert near(done['points'][0], *start) and abs(done['points'][-1]['x'] - end[0]) < .3 and abs(done['points'][-1]['y'] - end[1]) < .3
    assert len(done['points']) >= 10
    assert all(f['payload']['drawing_id'] == ident for f in sent(table, 'drawing.stroke'))
    assert page.evaluate('scrollY') == scroll  # DP-5: the finger draws, the page does not scroll
    assert sent(table, 'token.move') == []

    # The line too: updates in the middle of the gesture, the finished line still goes out.
    page.get_by_role('button', name='➖ Ligne').click()
    page.mouse.move(*cell_point(page, MAP, 2.5, 1.5))
    page.mouse.down()
    for step in range(1, 6):
        page.mouse.move(*cell_point(page, MAP, 2.5 + step, 1.5), steps=2)
        page.wait_for_timeout(60)
        updates(20 + step)
    page.mouse.up()
    line = table.command('drawing.create')['payload']
    assert line['shape'] == 'line' and line['drawing_id'] != ident
    assert near(line['points'][0], 2.5, 1.5) and near(line['points'][1], 7.5, 1.5)
    assert not table.errors, table.errors
    page.close()


def test_the_gm_switching_drawing_off_mid_stroke_still_drops_it(server, browser):
    """YVE-545, l'inverse : un vrai changement d'outil (le MJ coupe le dessin des joueurs) annule le geste en cours."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, seen())
    table.server = server
    open_map(page, table)
    page.get_by_role('button', name='✏️ Dessiner').click()
    page.get_by_role('button', name='➖ Ligne').click()
    slide(page, MAP, (2.5, 1.5), (6.5, 1.5), release=False)
    assert [d['shape'] for d in layer(page, MAP, '.drawing.live')] == ['line']
    table.push('state.updated', {'state': seen() | {'player_drawing': False}, 'version': 6, 'change': {'type': 'player_drawing.set'}}, 4)
    page.get_by_text('Le MJ a coupé le dessin pour les joueurs.').wait_for()
    page.mouse.up()
    page.wait_for_timeout(200)
    assert sent(table, 'drawing.create') == [] and layer(page, MAP, '.drawing.mine') == []
    assert not table.errors, table.errors
    page.close()
