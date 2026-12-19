"""Browser proof for the map's game feel: active token, kept nodes, floating effects and MJ fog drawing."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright

MODULE = Path(__file__).resolve().parents[1] / 'rpg_table' / 'static' / 'battlemap.js'
HERO = 'token/00000000-0000-4000-8000-000000000001'
WOLF = 'token/00000000-0000-4000-8000-000000000002'


def serve():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/favicon.ico':
                self.send_response(204); self.end_headers(); return
            raw = (MODULE.parent / self.path[1:]).read_bytes() if self.path in ('/battlemap.js', '/drawing.js') else b'''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><script type="module" src="/battlemap.js"></script><rpg-battlemap></rpg-battlemap>'''
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript' if self.path.endswith('.js') else 'text/html')
            self.end_headers(); self.wfile.write(raw)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


STATE = '''([role, fog]) => {
  window.map = document.querySelector('rpg-battlemap'); window.moves = []; window.fogs = [];
  map.role = role; map.subject = 'user/alice';
  map.addEventListener('token-move', e => moves.push(e.detail));
  map.addEventListener('fog-change', e => fogs.push(e.detail));
  map.snapshot = {version: 4, phase: 'combat', map: {width: 10, height: 8, cell_size: 32, asset_ref: null}, fog,
    combat: {round: 1, active_token_id: '%s', moved_ft: 0, order: [{token_id: '%s', initiative: 15}, {token_id: '%s', initiative: 9}]},
    tokens: [
      {id: '%s', source_ref: 'characters:character/alice', owner_sub: 'user/alice', visibility: 'public', name: {en: 'Alice'}, x: 1, y: 1, size: 1},
      {id: '%s', source_ref: 'codex:monster/wolf', visibility: 'public', name: {en: 'Wolf'}, x: 5, y: 3, size: 1}]};
}''' % (WOLF, WOLF, HERO, HERO, WOLF)


def test_active_token_kept_nodes_effects_and_reduced_motion():
    server = serve()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 390, 'height': 844})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.wait_for_function("Boolean(customElements.get('rpg-battlemap'))")
            # React creates the element by script: the constructor must not set attributes.
            page.evaluate("document.body.append(document.createElement('rpg-battlemap'))")
            assert page.evaluate("document.querySelectorAll('rpg-battlemap')[1].hasAttribute('effects')")
            page.evaluate("document.querySelectorAll('rpg-battlemap')[1].remove()")
            page.evaluate(STATE, ['player', []])
            wolf = page.locator('.token').filter(has_text='Wolf')
            assert 'active' in wolf.get_attribute('class')
            assert wolf.get_attribute('aria-label').endswith('à son tour')
            assert page.evaluate("map.hasAttribute('effects')")
            # The same DOM node survives a confirmed move, so the browser can animate it.
            page.evaluate("window.before = map.shadowRoot.querySelector('[data-id=\"%s\"]')" % WOLF)
            page.evaluate("map.snapshot = {...map.snapshot, version: 5, tokens: map.snapshot.tokens.map(t => t.id === '%s' ? {...t, x: 6} : t)}" % WOLF)
            assert page.evaluate("window.before === map.shadowRoot.querySelector('[data-id=\"%s\"]')" % WOLF)
            assert page.evaluate("window.before.style.left") == '192px'
            # Effects float above a token and disappear; unknown tokens are ignored.
            assert page.evaluate("map.flash('%s', 'Touché !', 'damage')" % WOLF)
            assert page.locator('.float.damage').inner_text() == 'Touché !'
            assert not page.evaluate("map.flash('token/missing', 'x')")
            page.wait_for_function("!map.shadowRoot.querySelector('.float')", timeout=4000)
            # Fog tools are an MJ affordance only.
            assert not page.get_by_role('button', name='Cacher une zone').is_visible()
            # Visual effects can be switched off.
            page.evaluate('map.fx = false')
            assert not page.evaluate("map.hasAttribute('effects')")
            # Removed tokens are dropped.
            page.evaluate("map.snapshot = {...map.snapshot, combat: null, phase: 'narrative', tokens: map.snapshot.tokens.slice(0, 1)}")
            assert page.locator('.token').count() == 1
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()


def test_gm_draws_and_reveals_fog_as_intents_only():
    server = serve()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1000, 'height': 800})
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.wait_for_function("Boolean(customElements.get('rpg-battlemap'))")
            page.evaluate(STATE, ['gm', [{'x': 0, 'y': 0, 'w': 10, 'h': 8}]])
            assert page.locator('.fog').count() == 1
            page.get_by_role('button', name='Révéler une zone').click()
            assert page.get_by_role('button', name='Révéler une zone').get_attribute('aria-pressed') == 'true'
            board = page.evaluate("(() => { const b = map.shadowRoot.querySelector('.board').getBoundingClientRect(); return [b.left, b.top]; })()")
            cell = 32 * page.evaluate('map.zoom')
            # Drag from cell (2,2) to cell (4,3): reveal a 3x2 hole.
            page.mouse.move(board[0] + 2.5 * cell, board[1] + 2.5 * cell)
            page.mouse.down()
            page.mouse.move(board[0] + 4.5 * cell, board[1] + 3.5 * cell, steps=5)
            assert page.locator('.fog-draft.reveal').count() == 1
            page.mouse.up()
            fog = page.evaluate('fogs[0].fog')
            hidden = {(x, y) for r in fog for x in range(r['x'], r['x'] + r['w']) for y in range(r['y'], r['y'] + r['h'])}
            hole = {(x, y) for x in range(2, 5) for y in range(2, 4)}
            assert hidden == {(x, y) for x in range(10) for y in range(8)} - hole
            assert page.evaluate('fogs[0].expected_version') == 4
            assert page.locator('.fog').count() == 1  # nothing changes until the table confirms
            assert page.locator('.fog-draft').count() == 0
            # In fog mode, dragging never moves a token or the board.
            assert page.evaluate('moves.length') == 0
            page.get_by_role('button', name='Tout révéler').click()
            assert page.evaluate('fogs[1].fog') == []
            page.get_by_role('button', name='Tout cacher').click()
            assert page.evaluate('fogs[2].fog') == [{'x': 0, 'y': 0, 'w': 10, 'h': 8}]
            # A confirmed state redraws the overlay.
            page.evaluate("map.snapshot = {...map.snapshot, version: 5, fog: fogs[0].fog}")
            assert page.locator('.fog').count() == len(fog)
            # Losing the MJ role drops the tool.
            page.evaluate("map.role = 'player'; map.snapshot = {...map.snapshot}")
            assert page.evaluate('map.fogMode') is None
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()
