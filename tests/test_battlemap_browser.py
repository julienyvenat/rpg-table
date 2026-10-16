"""Browser proof for the reusable map component; full SSO/game screens are task10."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright

MODULE = Path(__file__).resolve().parents[1] / 'rpg_table' / 'static' / 'battlemap.js'


def test_mobile_map_zoom_pan_drag_keyboard_and_safe_labels():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/favicon.ico':
                self.send_response(204); self.end_headers(); return
            raw = MODULE.read_bytes() if self.path == '/battlemap.js' else b'''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><script type="module" src="/battlemap.js"></script><rpg-battlemap></rpg-battlemap>'''
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript' if self.path.endswith('.js') else 'text/html')
            self.end_headers(); self.wfile.write(raw)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':390,'height':844}, is_mobile=True, has_touch=True)
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('console', lambda e: errors.append(e.text) if e.type == 'error' else None)
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.wait_for_function("Boolean(customElements.get('rpg-battlemap'))")
            page.evaluate('''() => {
                window.map = document.querySelector('rpg-battlemap'); window.moves=[];
                map.role='player'; map.subject='user/alice';
                map.addEventListener('token-move', e => moves.push(e.detail));
                map.snapshot={version:7,phase:'narrative',map:{width:12,height:8,cell_size:32,asset_ref:null},tokens:[
                  {id:'token/00000000-0000-4000-8000-000000000001',source_ref:'characters:character/alice',owner_sub:'user/alice',visibility:'public',name:{en:'<img onerror="throw 1">'},x:1,y:1,size:1},
                  {id:'token/00000000-0000-4000-8000-000000000002',source_ref:'codex:npc/spy',visibility:'gm',name:{en:'SECRET'},x:4,y:2,size:1},
                  {id:'token/00000000-0000-4000-8000-000000000003',source_ref:'characters:character/bob',owner_sub:'user/bob',visibility:'public',name:{en:'Bob'},x:3,y:2,size:1}]};
            }''')
            assert page.locator('.token').count() == 2
            assert page.locator('.token img').count() == 0
            assert page.locator('body').evaluate('(e) => e.scrollWidth <= innerWidth')
            assert page.locator('.token').filter(has_text='Bob').is_disabled()
            page.get_by_role('button', name='Zoom in', exact=True).click()
            assert page.locator('output').inner_text() == '125%'
            page.get_by_role('button', name='Pan right', exact=True).click()
            assert page.evaluate('map.pan.x') < 0
            page.get_by_role('button', name='Fit map', exact=True).click()
            player = page.locator('.token').filter(has_text='<img')
            player.focus(); player.press('ArrowRight')
            assert page.evaluate('moves[0].x') == 2
            assert page.evaluate('moves[0].expected_version') == 7
            assert page.evaluate('map.snapshot.tokens[0].x') == 1  # no optimistic state mutation
            box = player.bounding_box()
            zoom = page.evaluate('map.zoom')
            page.mouse.move(box['x']+box['width']/2,box['y']+box['height']/2)
            page.mouse.down(); page.mouse.move(box['x']+box['width']/2+32*zoom,box['y']+box['height']/2+32*zoom,steps=4); page.mouse.up()
            assert page.evaluate('moves.length') == 2
            assert page.evaluate('[moves[1].x,moves[1].y]') == [2,2]
            assert page.locator('.status').inner_text().startswith('Waiting')
            page.evaluate("map.confirm('Confirmed')")
            assert page.locator('.status').inner_text() == 'Confirmed'
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5)
