"""Dessin pendant les mises à jour (YVE-545), sur la vraie table : la joueuse trace au doigt sur son téléphone pendant que
le MJ change l'état de la partie ; le trait suit le doigt et arrive entier sur l'écran du MJ.

Vraie table (uvicorn, bundle construit, cookies de session navigateur, WebSocket) ; seuls le hub et la vérification des
jetons sont remplacés (voir test_hidden_tab_browser.py). TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
from time import monotonic
from uuid import uuid4

from tests.test_hidden_tab_browser import BRUNHILD, open_as, seat
from tests.test_modes_browser import HELP_SEEN_ANY, see_map
from tests.test_tv_browser import browser, shot, table  # noqa: F401 (fixtures)
from tests.test_zones_browser import cell_point

PHONE = '.map-screen rpg-battlemap'
GM_MAP = '.map-panel rpg-battlemap'

INK = '''([host, ident]) => { const line = document.querySelector(host)?.shadowRoot
  .querySelector(ident ? `.draw-layer [data-drawing="${ident}"] .ink` : '.draw-layer .drawing.mine .ink');
  return line ? {id: line.closest('[data-drawing]').dataset.drawing, cls: line.closest('[data-drawing]').getAttribute('class'),
                 points: line.getAttribute('points').split(' ').map(p => p.split(',').map(Number))} : null; }'''


def until(page, check, seconds=10):
    """Pas de wait_for_function : la CSP de la table refuse l'évaluation d'une chaîne."""
    deadline = monotonic() + seconds
    while not (found := check()) and monotonic() < deadline:
        page.wait_for_timeout(50)
    return found


def test_a_stroke_drawn_while_the_gm_updates_the_game_reaches_the_gm_whole(table, browser):
    cookies, _ = seat(table)
    version = table.host.get('/state').json()['version']
    assert table.host.post('/mode', json={'operation_id': str(uuid4()), 'expected_version': version, 'mode': 'exploration'}).status_code == 200
    # YVE-569 : une carte sans rien dessus n'est plus montrée aux joueurs ; le MJ pose un jeton visible.
    version = table.host.get('/state').json()['version']
    assert table.host.post('/tokens', json={'operation_id': str(uuid4()), 'expected_version': version, 'source_ref': BRUNHILD,
                                            'name': {'fr': 'Brunhild'}, 'x': 2, 'y': 2, 'visibility': 'public'}).status_code == 200
    gm_context, gm = open_as(table, browser, cookies['gm'])
    gm.locator(GM_MAP).wait_for(timeout=15000)
    phone_context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    phone_context.add_cookies([cookies['player']])
    phone_context.add_init_script(HELP_SEEN_ANY)  # YVE-552 : tutoriel déjà vu
    phone = phone_context.new_page()
    phone.errors = []
    phone.on('pageerror', lambda error: phone.errors.append(str(error)))
    phone.goto(f'{table.origin}/sessions/{table.session}')
    see_map(phone)
    phone.locator(PHONE).wait_for(timeout=15000)
    phone.get_by_role('button', name='✏️ Dessiner').click()
    phone.get_by_role('button', name='〰️ Main levée').click()
    scroll = phone.evaluate('scrollY')
    touch = phone_context.new_cdp_session(phone)

    def finger(kind, x=0, y=0):
        touch.send('Input.dispatchTouchEvent', {'type': kind, 'touchPoints': [] if kind == 'touchEnd' else [{'x': x, 'y': y}]})

    def update():
        # Le MJ change l'état de la partie : chaque écran reçoit `state.updated` pendant le tracé.
        version = table.host.get('/state').json()['version']
        assert table.host.patch('/player-drawing', json={'operation_id': str(uuid4()), 'expected_version': version, 'enabled': True}).status_code == 200
        return version + 1

    start, end, steps = (1.5, 6.5), (7.5, 2.5), 12
    finger('touchStart', *cell_point(phone, PHONE, *start))
    ident, versions = None, []
    for step in range(1, steps + 1):
        x, y = start[0] + (end[0] - start[0]) * step / steps, start[1] + (end[1] - start[1]) * step / steps
        finger('touchMove', *cell_point(phone, PHONE, x, y))
        phone.wait_for_timeout(60)
        if step % 3 == 0:
            versions.append(update())
            until(phone, lambda: phone.evaluate(f"document.querySelector('{PHONE}').snapshot.version") >= versions[-1])
        mine = phone.evaluate(INK, [PHONE, ident])
        assert mine, f'le trait a disparu au pas {step}'
        ident = mine['id']
        assert abs(mine['points'][-1][0] - x) < .3 and abs(mine['points'][-1][1] - y) < .3, (step, mine['points'][-1])
    # Le MJ voit le trait en direct, avant la fin du geste.
    assert until(gm, lambda: (gm.evaluate(INK, [GM_MAP, ident]) or {}).get('cls', '').startswith('drawing live'))
    finger('touchEnd')
    done = until(gm, lambda: (found := gm.evaluate(INK, [GM_MAP, ident])) and 'ephemeral' in found['cls'] and found)
    assert done, gm.evaluate(INK, [GM_MAP, ident])
    mine = phone.evaluate(INK, [PHONE, ident])
    # Entier : le dessin fini du MJ a les points du trait de la joueuse, du premier au dernier.
    assert done['points'] == mine['points'] and len(done['points']) >= steps
    assert abs(done['points'][0][0] - start[0]) < .05 and abs(done['points'][0][1] - start[1]) < .05
    assert abs(done['points'][-1][0] - end[0]) < .3 and abs(done['points'][-1][1] - end[1]) < .3
    assert phone.evaluate('scrollY') == scroll
    assert len(versions) == steps // 3 and table.host.get('/state').json()['version'] == versions[-1]
    gm.locator(GM_MAP).scroll_into_view_if_needed()
    shot(gm, 'drawing-live-gm')
    shot(phone, 'drawing-live-phone')
    assert not phone.errors and not gm.errors, (phone.errors, gm.errors)
    phone_context.close()
    gm_context.close()
