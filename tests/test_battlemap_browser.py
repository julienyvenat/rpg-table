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
            raw = (MODULE.parent / self.path[1:]).read_bytes() if self.path in ('/battlemap.js', '/drawing.js') else b'''<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1"><script type="module" src="/battlemap.js"></script><rpg-battlemap></rpg-battlemap>'''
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


def test_lot3_round_tokens_rings_initials_hit_points_and_silhouette():
    """CDC Direction artistique, lot 3: CB-DA-1 (fine square grid), CB-DA-2 (tokens) and CB-DA-4 (silhouette), per role."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            raw = (MODULE.parent / self.path[1:]).read_bytes() if self.path in ('/battlemap.js', '/drawing.js') else (b'<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
                b'<style>:root{--da-gold:#d4af64;--da-danger:#e5675a;--da-move:#5fc98a}</style><script type="module" src="/battlemap.js"></script><rpg-battlemap></rpg-battlemap>')
            self.send_response(200)
            self.send_header('Content-Type', 'text/javascript' if self.path.endswith('.js') else 'text/html')
            self.end_headers(); self.wfile.write(raw)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    snapshot = '''{version:3,phase:'combat',map:{width:12,height:8,cell_size:40,asset_ref:null,distance_per_cell:5,unit:'ft'},
        combat:{round:1,active_token_id:'token/00000000-0000-4000-8000-000000000001',order:[],moved_ft:0},tokens:[
        {id:'token/00000000-0000-4000-8000-000000000001',source_ref:'characters:character/alice',owner_sub:'user/alice',visibility:'public',
         name:{fr:'Lyra Ventvif'},x:1,y:1,size:1,rules:{conditions:[],hit_points:{current:6,max:24,temp:0}}},
        {id:'token/00000000-0000-4000-8000-000000000002',source_ref:'codex:npc/ogre',visibility:'public',name:{fr:'Ogre des collines'},x:4,y:2,size:2},
        {id:'token/00000000-0000-4000-8000-000000000003',source_ref:'codex:npc/unknown',visibility:'public',name:{fr:'Créature inconnue'},x:8,y:2,size:1,identified:false}]}'''
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
            errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{server.server_port}')
            page.wait_for_function("Boolean(customElements.get('rpg-battlemap'))")
            page.evaluate("() => { window.map = document.querySelector('rpg-battlemap'); map.role = 'player'; map.subject = 'user/alice'; map.lang = 'fr'; map.snapshot = %s; }" % snapshot)
            hero, ogre, shade = (page.locator('.token').nth(i) for i in range(3))
            look = "e => { const s = getComputedStyle(e); return [s.borderTopColor, s.borderRadius, e.getBoundingClientRect().width]; }"
            assert hero.evaluate(look)[:2] == ['rgb(212, 175, 100)', '50%']  # gold ring: the party
            assert ogre.evaluate(look)[0] == 'rgb(229, 103, 90)'  # red ring: an enemy
            assert ogre.evaluate(look)[2] == 2 * hero.evaluate(look)[2]  # size follows the creature's size
            # Initials without a portrait; the full name stays for screen readers only.
            assert hero.locator('.initials').inner_text() == 'LV' and ogre.locator('.initials').inner_text() == 'OD'
            assert hero.get_attribute('aria-label').startswith('Lyra Ventvif') and '6 PV sur 24' in hero.get_attribute('aria-label')
            # Mini hit-point bar, red under a quarter; none when the table did not send hit points (creatures, for players).
            assert hero.locator('.hp i').evaluate('e => e.style.width') == '25%' and 'low' in hero.locator('.hp').get_attribute('class')
            assert ogre.locator('.hp').is_hidden()
            # Silhouette: drawn shape, no initials nor portrait, nothing but « Créature inconnue » in the page.
            assert 'silhouette' in shade.get_attribute('class') and shade.locator('svg.shade').is_visible()
            assert shade.locator('.initials').is_hidden() and shade.locator('img').count() == 0
            assert shade.get_attribute('aria-label').startswith('Créature inconnue') and not shade.get_attribute('title')
            # A fine square grid: one cell per 5 ft (1,5 m), thin translucent lines.
            grid = page.evaluate("getComputedStyle(map.shadowRoot.querySelector('.grid')).backgroundSize")
            assert grid == '40px 40px'
            # The GM always sees the real creature, marked as not identified yet.
            page.evaluate("() => { map.role = 'gm'; map.snapshot = {...map.snapshot, tokens: map.snapshot.tokens.map(t => t.identified === false ? {...t, source_ref: 'codex:npc/goblin-boss', name: {fr: 'Chef gobelin'}} : t)}; }")
            assert page.locator('.token').nth(2).get_attribute('aria-label').startswith('Chef gobelin') and 'non identifié' in page.locator('.token').nth(2).get_attribute('aria-label')
            assert page.locator('body').evaluate('(e) => e.scrollWidth <= innerWidth')
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()
