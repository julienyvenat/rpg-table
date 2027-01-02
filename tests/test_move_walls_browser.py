"""Browser path of lot 6 (CDC Murs, portes, vision et éclairage, MV-24, MV-26, §13): while a token is dragged on a
map with walls, the screen draws the path the table proposes around them, or says clearly that no way goes through.
The table is scripted (test_modes_browser); the path itself is computed by the server (tests/test_move_walls.py)."""
import json

from tests.test_modes_browser import open_tool, GM, SESSION, Table, browser, server  # noqa: F401 (fixtures)
from tests.test_vision_browser import views  # noqa: F401 (fixture)

LYRA = 'token/00000000-0000-4000-8000-000000000101'


def test_the_gm_sees_the_proposed_path_and_the_refusal(server, browser, views):
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    table = Table(page, 'gm', GM, views['gm'])
    asked = []

    def path(route):
        query = dict(part.split('=') for part in route.request.url.split('?')[1].split('&'))
        x, y = int(query['x']), int(query['y'])
        asked.append((x, y))
        if x >= 8:  # beyond the wall: no way through
            return route.fulfill(status=409, content_type='application/json',
                                 body=json.dumps({'error': {'code': 'move_blocked', 'message': 'Conflict', 'details': []}}))
        body = {'token_id': LYRA, 'path': [[2, 3], [3, 4], [x, y]], 'cells': 2}
        route.fulfill(status=200, content_type='application/json', body=json.dumps(body))
    page.route('**/tokens/*/path*', path)
    page.goto(f'{server}/sessions/{SESSION}')
    lyra = page.locator('rpg-battlemap .token', has_text='Lyra')
    lyra.wait_for()
    lyra.scroll_into_view_if_needed()
    box = home = lyra.bounding_box()
    cell = box['width']
    start = (box['x'] + cell / 2, box['y'] + cell / 2)
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(start[0] + cell, start[1] + cell / 2, steps=4)
    page.mouse.move(start[0] + 2 * cell, start[1] + cell, steps=4)
    page.wait_for_function("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.path-layer polyline')")
    points = page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.path-layer polyline').getAttribute('points')")
    assert points == '2.5,3.5 3.5,4.5 4.5,4.5'
    assert asked[-1] == (4, 4)
    page.mouse.move(start[0] + 7 * cell, start[1] + cell, steps=6)
    status = page.locator('rpg-battlemap .status')
    status.filter(has_text='Aucun passage').wait_for()
    assert not page.evaluate("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.path-layer polyline')")
    page.mouse.up()
    page.wait_for_function("document.querySelector('rpg-battlemap').shadowRoot.querySelector('.status').textContent.includes('Waiting')")
    moves = [c for c in table.sent if c['type'] == 'token.move']
    assert moves and moves[-1]['payload']['x'] == 9 and moves[-1]['payload']['y'] == 4  # the table decides
    # Shift: the GM places freely, through walls (override_speed), with no path asked.
    asked.clear()
    before = len(table.sent)
    # The table did not apply the drag: wait for Lyra to be drawn back on her square before grabbing her again.
    page.wait_for_function("([x, y]) => { const r = document.querySelector('rpg-battlemap').shadowRoot"
                           ".querySelector('.token[aria-label^=\"Lyra\"]').getBoundingClientRect();"
                           " return Math.abs(r.x - x) < 1 && Math.abs(r.y - y) < 1; }", arg=[home['x'], home['y']])
    box = lyra.bounding_box()
    start = (box['x'] + cell / 2, box['y'] + cell / 2)
    page.keyboard.down('Shift')
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(start[0] + 7 * cell, start[1], steps=6)
    page.mouse.up()
    page.keyboard.up('Shift')
    for _ in range(50):
        if len(table.sent) > before:
            break
        page.wait_for_timeout(100)
    moves = [c for c in table.sent if c['type'] == 'token.move']
    assert moves[-1]['payload']['override_speed'] is True and moves[-1]['payload']['x'] == 9 and asked == []
    # MV-25: the GM lets a creature through walls from the list of tokens.
    open_tool(page, 'Pions')  # YVE-555 : la liste des pions est dans ☰ Préparation
    page.get_by_role('button', name='Passe-muraille').first.click()
    updates = [c for c in table.sent if c['type'] == 'token.update']
    assert updates and updates[-1]['payload']['through_walls'] is True
    table.shot('trajet-mj')
    assert not table.errors, table.errors
    page.close()
