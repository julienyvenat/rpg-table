"""EV-2b (CDC Effets visuels v1.1, lot 0) : prototype JB2A / Effekseer / particules seules sur la vraie battlemap.

Trois effets (boule de feu, soin, coup critique), planifiés par le vrai serveur (`rpg_table.visual_effects.plan`), joués
sur la battlemap de la table en vue télé, 1920 × 1080, par le moteur d'effets de la table (`/static/play/effects.js`) :

- `jb2a` : le moteur tel qu'il est livré (clips JB2A et particules) ;
- `effekseer` : les mêmes particules, et Effekseer à la place des clips JB2A (`layer.js`) ;
- `particules` : les particules seules (le repli d'EV-2).

Mesure, par bibliothèque et par effet : images par seconde pendant l'effet, intervalle au 95e centile et pire intervalle
entre deux images, poids téléchargé ; captures de la battlemap dans `out/`. Résultats : docs/effets-comparaison.md.

    .venv/bin/python scripts/proto-effekseer/proto.py [--headed] [--repeat 3]
"""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import statistics
import sys
import threading
import urllib.request
from urllib.parse import urlsplit
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from playwright.sync_api import Error as PlaywrightError, sync_playwright  # noqa: E402

from rpg_table.api.browser import CSP as TABLE_CSP  # noqa: E402
from rpg_table.visual_effects import plan  # noqa: E402
from tests.test_visual_effects import CODEX, CURE, arrow, fireball  # noqa: E402

HERE = Path(__file__).resolve().parent
STATIC = ROOT / 'rpg_table' / 'static'
OUT = HERE / 'out'
RUNTIME = HERE / 'runtime'
# EffekseerForWebGL 1.80.8 (MIT), from the Effekseer release of 30/10/2026; checked, never committed.
RUNTIME_URL = 'https://github.com/effekseer/Effekseer/releases/download/1808/EffekseerForWebGL1.80.8.zip'
RUNTIME_SHA256 = 'cf52e634f7db0c46d925561341170b0c44cfb33b3299c852ee72018e18fce57e'
# WebAssembly needs 'wasm-unsafe-eval' (CSP Level 3): the table's policy would have to allow it for Effekseer.
WASM = " 'wasm-unsafe-eval'"
TYPES = {'.js': 'text/javascript', '.webm': 'video/webm', '.wasm': 'application/wasm', '.png': 'image/png',
         '.efkefc': 'application/octet-stream', '.txt': 'text/plain; charset=utf-8'}
LIBRARIES = ('jb2a', 'effekseer', 'particules')
HERO, GOBLIN, OTHER = (f'token/00000000-0000-4000-8000-00000000000{i}' for i in range(3))


def cues():
    """The three effects of EV-2b, as the server plans them (same events as the tests of lots 1 and 2)."""
    return {
        'boule de feu': plan(fireball(HERO, [GOBLIN, OTHER]), CODEX),
        'soin': plan([{'type': 'healing', 'source': HERO, 'target': HERO, 'total': 8, 'element': CURE}], CODEX),
        'coup critique': plan(arrow(HERO, GOBLIN, critical=True), CODEX),
    }


def runtime():
    if (RUNTIME / 'effekseer.wasm').is_file():
        return
    data = urllib.request.urlopen(RUNTIME_URL, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != RUNTIME_SHA256:
        sys.exit(f'{RUNTIME_URL} : empreinte SHA-256 inattendue')
    RUNTIME.mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in ('effekseer.min.js', 'effekseer.wasm'):
            (RUNTIME / name).write_bytes(archive.read(name))


def page(library):
    script = b'<script src="/proto/runtime/effekseer.min.js"></script>' if library == 'effekseer' else b''
    return (b'<!doctype html><html lang="fr"><head><meta charset="utf-8"><script type="module" src="/static/battlemap.js">'
            b'</script>' + script + b'</head><body style="margin:0;background:#16161a"><rpg-battlemap readonly></rpg-battlemap>'
            b'</body></html>')


def serve(library, wasm):
    """The table's static files under its own CSP; without JB2A for the other two libraries."""
    csp = TABLE_CSP.replace("script-src 'self'", "script-src 'self'" + (WASM if wasm else '')) + 'https://hub.jdr.yvenat.eu'

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split('?')[0]
            if path == '/':
                body, kind = page(library), 'text/html'
            else:
                if path.startswith('/static/') and not (library != 'jb2a' and path.startswith('/static/fx/jb2a/')):
                    base, file = STATIC, (STATIC / path.removeprefix('/static/')).resolve()
                elif path.startswith('/proto/'):
                    base, file = HERE, (HERE / path.removeprefix('/proto/')).resolve()
                else:
                    base = file = None
                if not file or not file.is_file() or base not in file.parents:
                    self.send_response(404); self.end_headers(); return
                body, kind = file.read_bytes(), TYPES.get(file.suffix, 'application/octet-stream')
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Security-Policy', csp)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers(); self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


SETUP = '''async ([ids, library, sizes]) => {
  await customElements.whenDefined('rpg-battlemap');
  window.map = document.querySelector('rpg-battlemap');
  map.role = 'player'; map.subject = 'user/alice'; map.view = 'tv'; map.lang = 'fr'; map.fx = true;
  map.style.setProperty('--map-height', '96vh');
  map.snapshot = {version: 1, phase: 'combat', map: {width: 16, height: 10, cell_size: 64, asset_ref: null}, combat: null,
    tokens: ids.map((id, i) => ({id, source_ref: i ? 'codex:monster/goblin' : 'characters:character/alice', visibility: 'public',
      name: {fr: i ? 'Gobelin ' + i : 'Alice'}, x: i ? 7 + (i % 3) : 2, y: i ? 2 + i : 4, size: 1}))};
  const fx = await import('/static/play/effects.js');
  window.engine = await fx.createEngine(map.fxHost(), {tier: 'full', target: 60});
  window.layer = null;
  if (library !== 'jb2a') engine.video = () => null;  // no JB2A clip: Effekseer, or the particles alone
  if (library === 'effekseer') window.layer = await (await import('/proto/layer.js')).createLayer(engine, '/proto/', sizes);
  return {ready_ms: layer?.stats.ready_ms ?? null};
}'''

PLAY = '''cues => {
  window.gaps = []; let last = null; const until = performance.now() + 2300;
  const tick = now => { if (last !== null) gaps.push(now - last); last = now; if (now < until) requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
  // Each effect is measured at full quality: a slow effect before must not have lightened this one (§7).
  engine.stats.tier = 'full'; engine.low = 0;
  engine.play(cues); layer?.play(cues);
}'''


def measure(page_, items):
    page_.evaluate(PLAY, items)
    page_.wait_for_timeout(2600)
    ordered = sorted(page_.evaluate('gaps'))
    span = sum(ordered)
    return {'fps': round(len(ordered) * 1000 / span, 1) if span else None,
            'p95_ms': round(ordered[int(len(ordered) * .95) - 1], 1) if ordered else None,
            'max_ms': round(ordered[-1], 1) if ordered else None}


def shoot(page_, items, at):
    """The whole TV screen, one capture per play: under SwiftShader (no GPU) a capture of the board alone, or a second
    capture of the same play, can miss a slow WebGL frame (Effekseer's fireball at 2 to 9 i/s)."""
    page_.evaluate(PLAY, items)
    page_.wait_for_timeout(at)
    shot = page_.screenshot()
    page_.wait_for_timeout(2600 - at)
    return shot


def run(library, args):
    server = serve(library, wasm=not args.table_csp)
    assets = set()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.headed)
            context = browser.new_context(viewport={'width': 1920, 'height': 1080})
            page_ = context.new_page()
            page_.add_init_script("Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', {get: () => 8})")
            errors = []
            page_.on('pageerror', lambda e: errors.append(str(e)))
            # Without JB2A, the engine's clips are refused (404) by the server: expected.
            page_.on('console', lambda m: errors.append(m.text) if m.type == 'error' and not (
                library != 'jb2a' and m.text.startswith('Failed to load resource')) else None)
            # What each library downloads of its own (clips, or runtime and effects), each file once.
            page_.on('response', lambda r: assets.add(urlsplit(r.url).path) if r.ok else None)
            page_.goto(f'http://127.0.0.1:{server.server_port}/')
            try:
                setup = page_.evaluate(SETUP, [[HERO, GOBLIN, OTHER], library, args.sizes])
            except PlaywrightError as error:
                sys.exit(f'{library} : {error.message.splitlines()[0]} {errors[-1:]}')
            page_.wait_for_timeout(300)
            results = {}
            for name, items in cues().items():
                for j, at in enumerate((400, 900, 1400)):
                    (OUT / f'{library}-{name.replace(" ", "-")}-{j + 1}.png').write_bytes(shoot(page_, items, at))
                runs = [measure(page_, items) for _ in range(args.repeat)]
                results[name] = {key: statistics.median(r[key] for r in runs if r[key] is not None) for key in runs[0]}
            weight = sum((STATIC / path.removeprefix('/static/')).stat().st_size if path.startswith('/static/fx/')
                         else (HERE / path.removeprefix('/proto/')).stat().st_size for path in assets
                         if path.startswith(('/static/fx/', '/proto/runtime/', '/proto/effets/')))
            stats = page_.evaluate('({engine: engine.stats, layer: layer?.stats ?? null})')
            browser.close()
    finally:
        server.shutdown()
    return {'setup': setup, 'results': results, 'weight_kb': round(weight / 1024), 'stats': stats, 'errors': errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--headed', action='store_true', help='fenêtre visible (avec le GPU de la machine)')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--table-csp', action='store_true', help="sans 'wasm-unsafe-eval' : la politique actuelle de la table")
    parser.add_argument('--sizes', type=json.loads, default={}, help='échelle Effekseer par famille, JSON')
    parser.add_argument('--library', choices=LIBRARIES, action='append')
    args = parser.parse_args()
    runtime()
    OUT.mkdir(exist_ok=True)
    report = {library: run(library, args) for library in args.library or LIBRARIES}
    (OUT / 'resultats.json').write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print('| bibliothèque | effet | images/s | 95e centile | pire image | poids |')
    print('|---|---|---|---|---|---|')
    for library, data in report.items():
        for name, r in data['results'].items():
            print(f"| {library} | {name} | {r['fps']} | {r['p95_ms']} ms | {r['max_ms']} ms | {data['weight_kb']} Ko |")
        if data['errors']:
            print(f'{library} : erreurs {data["errors"][:3]}', file=sys.stderr)


if __name__ == '__main__':
    main()
