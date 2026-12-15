"""Effets visuels de combat, lots 2 et 4, dans un vrai navigateur (CDC §13) : chaque famille se joue sur la battlemap,
un effet manquant est ignoré, le mouvement réduit est respecté, le style de l'univers change le rendu et les images/s
sont mesurées sur télé et téléphone.

La page est servie avec la politique de sécurité de la table (pas d'`unsafe-eval`) : PixiJS doit s'en passer. Les
indices viennent du vrai plan du serveur (`rpg_table.visual_effects.plan`), sur les événements des tests du lot.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import threading

from playwright.sync_api import sync_playwright
import pytest

from rpg_table.api.browser import CSP as BROWSER_CSP
from rpg_table.visual_effects import plan
from tests.test_visual_effects import CODEX, CURE, POISON, arrow, fireball

STATIC = Path(__file__).resolve().parents[1] / 'rpg_table' / 'static'
CSP = BROWSER_CSP + 'https://hub.jdr.yvenat.eu'  # the play pages' policy, as served
PAGE = (b'<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
        b'initial-scale=1"><script type="module" src="/static/battlemap.js"></script></head><body style="margin:0;background:#16161a">'
        b'<rpg-battlemap readonly></rpg-battlemap></body></html>')
TYPES = {'.js': 'text/javascript', '.webm': 'video/webm', '.txt': 'text/plain; charset=utf-8'}
IDS = [f'token/00000000-0000-4000-8000-00000000000{i}' for i in range(8)]
HERO, *FOES = IDS


def serve(blocked=()):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split('?')[0]
            file = (STATIC / path.removeprefix('/static/')).resolve() if path.startswith('/static/') else None
            if path == '/':
                body, kind = PAGE, 'text/html'
            elif file and file.is_file() and STATIC in file.parents and not any(path.startswith(b) for b in blocked):
                body, kind = file.read_bytes(), TYPES.get(file.suffix, 'application/octet-stream')
            else:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Security-Policy', CSP)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers(); self.wfile.write(body)

        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


SETUP = '''async ([ids, options]) => {
  await customElements.whenDefined('rpg-battlemap');
  window.map = document.querySelector('rpg-battlemap');
  map.role = 'player'; map.subject = 'user/alice'; map.view = 'tv'; map.lang = 'fr'; map.fx = true;
  map.style.setProperty('--map-height', '90vh');
  map.snapshot = {version: 1, phase: 'combat', map: {width: 16, height: 10, cell_size: 64, asset_ref: null}, combat: null,
    tokens: ids.map((id, i) => ({id, source_ref: i ? 'codex:monster/goblin' : 'characters:character/alice', visibility: 'public',
      name: {fr: i ? 'Gobelin ' + i : 'Alice'}, x: i ? 7 + (i % 3) : 2, y: i ? 2 + i : 4, size: 1}))};
  window.marks = [];
  new MutationObserver(list => { for (const m of list) if (m.target.classList?.contains('hit') || m.target.classList?.contains('quake'))
    marks.push(m.target.classList.contains('quake') ? 'quake' : 'shake'); }).observe(map.shadowRoot, {subtree: true, attributeFilter: ['class']});
  window.fx = await import('/static/play/effects.js');
  window.engine = await fx.createEngine(map.fxHost(), options);
  return {tier: engine.stats.tier, target: engine.stats.target, device: fx.deviceTier(), fps: fx.targetFps()};
}'''


def cues():
    """One resolution per family of EV-3, as the server plans them."""
    hero, goblin, other = HERO, FOES[0], FOES[1]
    bolt = {**CODEX, 'spell/lightning-bolt': {'effect': 'ray', 'params': {'theme': 'lightning', 'color': '#8fd0ff', 'size': 'large'}},
            'spell/aura': {'effect': 'aura', 'params': {'theme': 'radiant', 'color': '#ffe08a', 'size': 'large'}}}
    ray = {'kind': 'spell', 'ref': 'spell/lightning-bolt', 'shape': 'line', 'range': 'feet', 'damage_types': ['lightning']}
    zone = {'size_feet': 30, 'width_feet': 5, 'origin': {'x': 2.5, 'y': 4.5}, 'direction': {'x': 1, 'y': 0}, 'feet_per_cell': 5}
    return {
        'zone': plan(fireball(hero, [goblin, other], dropped=[other]), CODEX),
        'critical': plan(arrow(hero, goblin, critical=True), CODEX),
        'miss': plan(arrow(goblin, hero, hit=False), CODEX),
        'ray': plan([{'type': 'zone_placed', 'source': hero, 'targets': [], 'element': ray, 'shape': 'line', **zone}], bolt),
        'aura': plan([{'type': 'spell_cast', 'source': hero, 'targets': [], 'element': {'kind': 'spell', 'ref': 'spell/aura'}}], bolt),
        'healing': plan([{'type': 'healing', 'source': hero, 'target': hero, 'total': 8, 'element': CURE}], CODEX),
        'condition': plan([{'type': 'condition_applied', 'source': None, 'target': goblin, 'condition': 'condition/poisoned',
                            'element': POISON}], CODEX),
    }


def launch(p, **context):
    browser = p.chromium.launch(headless=True)
    page = browser.new_context(**context).new_page()
    # A TV box or a PC, not the CI runner (2 cores would count as a slow device and lighten the effects).
    page.add_init_script("Object.defineProperty(Navigator.prototype, 'hardwareConcurrency', {get: () => 8})")
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: errors.append(m.text) if m.type == 'error' else None)
    return browser, page, errors


def board_shot(page):
    return page.locator('rpg-battlemap .board').screenshot()


def test_each_family_plays_on_the_map_under_the_table_csp():
    server = serve()
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1920, 'height': 1080})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            info = page.evaluate(SETUP, [IDS, {'tier': 'full', 'target': 60}])
            assert info['device'] == 'full' and info['fps'] == 60  # a TV or a PC
            before = board_shot(page)
            played = 0
            for family, items in cues().items():
                assert items, family
                page.evaluate('cues => engine.play(cues)', items)
                page.wait_for_timeout(500)
                if family == 'zone':
                    # Mid-effect the board shows something: the explosion over the fireball's zone.
                    assert board_shot(page) != before
                page.wait_for_timeout(1700)  # every effect is over within 2 s (§7)
                played += len(items)
                stats = page.evaluate('engine.stats')
                assert stats['played'] == played and stats['errors'] == 0, (family, stats)
            assert stats['videos'] >= 3  # JB2A clips on the TV (EV-1), not only particles
            assert page.evaluate('engine.live.length') == 0 and page.evaluate('engine.app.ticker.started') is False
            # EV-4: the impacted tokens and the screen shook.
            marks = page.evaluate('marks')
            assert 'shake' in marks and 'quake' in marks
            assert page.locator('rpg-battlemap canvas.fx-layer').count() == 1
            assert page.locator('rpg-battlemap canvas.fx-layer').evaluate('c => getComputedStyle(c).pointerEvents') == 'none'
            assert not [e for e in errors if 'Content Security Policy' in e or 'unsafe-eval' in e], errors
            browser.close()
    finally:
        server.shutdown()


def test_missing_clips_and_broken_cues_are_skipped_and_reduced_motion_is_still():
    """§7 : un effet manquant ou en erreur est ignoré ; accessibilité : mouvement réduit, aucun tremblement."""
    server = serve(blocked=('/static/fx/jb2a/',))
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.evaluate(SETUP, [IDS, {'tier': 'full', 'target': 60}])
            broken = [{'family': 'unknown', 'start_ms': 0, 'duration_ms': 500}, {'family': 'impact', 'target': 'token/nobody', 'start_ms': 0},
                      {'family': 'projectile', 'start_ms': 'soon', 'duration_ms': 1e9}]
            page.evaluate('cues => { engine.play("garbage"); engine.play(cues); }', broken + cues()['critical'])
            page.wait_for_timeout(2300)
            stats = page.evaluate('engine.stats')
            assert stats['played'] == len(cues()['critical']) and stats['skipped'] == 3 and stats['videos'] == 0
            assert stats['errors'] == 0 and page.evaluate('engine.live.length') == 0
            browser.close()
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800}, reduced_motion='reduce')
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            info = page.evaluate(SETUP, [IDS, {}])
            assert info['tier'] == 'fixed' and page.evaluate("map.hasAttribute('effects')") is False
            page.evaluate('cues => engine.play(cues)', cues()['zone'])
            page.wait_for_timeout(2300)
            stats = page.evaluate('engine.stats')
            assert stats['played'] == len(cues()['zone']) and stats['videos'] == 0 and page.evaluate('marks') == []
            browser.close()
    finally:
        server.shutdown()


# PixiJS probes once per page how the GPU takes a video's alpha, with a tiny data: clip; it is slow on a machine
# without a GPU (CI, NAS). Held here for 3 s, longer than the first effects.
SLOW_ALPHA_PROBE = """{const src = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'src');
  Object.defineProperty(HTMLMediaElement.prototype, 'src', {...src, set(value) {
    if (String(value).startsWith('data:video/')) setTimeout(() => src.set.call(this, value), 3000); else src.set.call(this, value); }});}"""


def test_a_clip_over_before_the_alpha_probe_ends_raises_nothing():
    """YVE-355 : un clip JB2A fini (ou abandonné) avant la sonde alpha de PixiJS ne lève aucune erreur JavaScript."""
    server = serve()
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800})
            page.add_init_script(SLOW_ALPHA_PROBE)
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.evaluate(SETUP, [IDS, {'tier': 'full', 'target': 60}])
            page.evaluate('cues => engine.play(cues)', cues()['zone'] + cues()['critical'])
            page.wait_for_timeout(4500)  # the effects are over, then the probe ends
            assert page.evaluate('engine.live.length') == 0 and page.evaluate('engine.stats.errors') == 0
            assert not errors, errors
            # Once the probe is known (once per page), the clips play again (EV-1): a fresh engine, since a machine
            # without a GPU lightens this one in a few seconds.
            page.evaluate('''async options => { engine.destroy(); window.engine = await fx.createEngine(map.fxHost(), options); }''',
                          {'tier': 'full', 'target': 60})
            assert page.evaluate('engine.alphaKnown') is True
            page.evaluate('cues => engine.play(cues)', cues()['zone'])
            page.wait_for_timeout(1000)
            assert page.evaluate('engine.stats.videos') > 0, page.evaluate('engine.stats')
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown()


@pytest.mark.parametrize('tier', ['full', 'fixed'])
def test_a_blast_seen_in_part_is_drawn_only_on_the_cells_seen(tier):
    """EV-11 (lot 3) : le serveur envoie `clip`, les cases vues d'une zone ; rien n'est dessiné en dehors."""
    from rpg_table.visual_effects import footprint, runs
    blast = next(c for c in cues()['zone'] if c['family'] == 'zone_burst')
    area = footprint(blast['zone'], 16, 10)
    area[:, 8:] = False  # this screen sees the left half of the map only
    clipped = dict(blast, clip=runs(area), start_ms=0)
    server = serve()
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            page.evaluate(SETUP, [IDS, {'tier': tier, 'target': 60, 'feel': False}])
            box = page.locator('rpg-battlemap .board').bounding_box()
            half = box['width'] / 2

            def shot(left):
                return page.screenshot(clip={'x': box['x'] + (0 if left else half + 4), 'y': box['y'],
                                             'width': half - 4, 'height': box['height']})
            before = shot(True), shot(False)
            page.evaluate('cues => engine.play(cues)', [clipped])
            page.wait_for_timeout(300)
            during = shot(True), shot(False)
            assert during[0] != before[0]  # the blast shows on the cells seen
            assert during[1] == before[1]  # and nothing past them, not a particle
            page.wait_for_timeout(2000)
            # A clip that cannot be read hides the effect rather than show it whole.
            page.evaluate('cues => engine.play(cues)', [dict(blast, clip='all', start_ms=0), dict(blast, clip=[[1, 2]], start_ms=0)])
            page.wait_for_timeout(300)
            stats = page.evaluate('engine.stats')
            assert stats['played'] == 1 and stats['skipped'] == 2 and stats['errors'] == 0
            page.wait_for_timeout(2000)
            assert page.evaluate('engine.live.length') == 0 and page.evaluate('engine.layer.children.length') == 0
            browser.close()
    finally:
        server.shutdown()


def test_the_universe_style_changes_how_the_effects_look():
    """Lot 4 (EV-10, §14 critère 1) : le même sort, dans un univers glacé et cristallin puis sombre et fumeux, se joue avec
    d'autres particules (éclats scintillants ajoutés à la lumière, fumée qui couvre) ; sans style, le rendu du lot 2."""
    server = serve()
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, viewport={'width': 1280, 'height': 800})
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            # A low target: without a GPU (CI, NAS) the engine would lighten itself to `fixed` (no particles) midway.
            page.evaluate(SETUP, [IDS, {'tier': 'lite', 'target': 10}])
            looks = {}
            for style in (None, 'crystalline', 'smoky'):
                styled = {k: {**v, 'params': {**v['params'], 'style': style}} for k, v in CODEX.items()}
                zone = [{**c, 'start_ms': 0} for c in plan(fireball(HERO, [FOES[0]]), styled) if c['family'] == 'zone_burst']
                assert [c['style'] for c in zone] == [style]
                page.wait_for_function('() => engine.layer.children.length === 0', timeout=5000)  # the previous style is gone
                page.evaluate('cues => engine.play(cues)', zone)
                page.wait_for_function('() => engine.layer.children.length > 0', timeout=2000)
                looks[style] = page.evaluate("engine.layer.children.map(c => [c.label, c.blendMode])")
            assert looks == {None: [['fx:zone_burst:default', 'add']], 'crystalline': [['fx:zone_burst:crystalline', 'add']],
                             'smoky': [['fx:zone_burst:smoky', 'normal']]}
            stats = page.evaluate('engine.stats')
            assert stats['played'] == 3 and stats['errors'] == 0 and not errors
            browser.close()
    finally:
        server.shutdown()


@pytest.mark.parametrize('screen', ['tv', 'phone'])
def test_frames_per_second_on_the_tv_and_a_phone(screen):
    """§7 et §13 : 60 i/s sur la télé, 30 sur téléphone, pendant un combat chargé ; un appareil qui ne suit pas passe
    aux effets allégés puis fixes plutôt que de saccader. Les mesures sont imprimées (pytest -s) pour le rapport."""
    server = serve()
    context = ({'viewport': {'width': 1920, 'height': 1080}} if screen == 'tv' else
               {'viewport': {'width': 390, 'height': 844}, 'device_scale_factor': 3, 'is_mobile': True, 'has_touch': True})
    try:
        with sync_playwright() as p:
            browser, page, errors = launch(p, **context)
            page.goto(f'http://127.0.0.1:{server.server_port}/')
            info = page.evaluate(SETUP, [IDS, {}])
            assert (info['tier'], info['target']) == (('full', 60) if screen == 'tv' else ('lite', 30))
            heavy = cues()['zone'] + cues()['critical'] + cues()['condition']
            # Eight seconds of fighting: a fireball, an arrow and a poison every 600 ms, overlapping.
            stats = page.evaluate('''async cues => { for (let i = 0; i < 14; i++) { engine.play(cues); await new Promise(r => setTimeout(r, 600)); }
                return {...engine.stats}; }''', heavy)
            print(f"\n[fps] {screen}: {json.dumps(stats)}")
            if os.environ.get('GITHUB_STEP_SUMMARY'):  # the measure of §13, kept with the CI run
                with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as summary:
                    summary.write(f"- Effets visuels, {screen} : {stats['fps']} i/s (cible {stats['target']}), niveau {stats['tier']}, "
                                  f"plus bas {stats['lowest']} i/s, {stats['downgrades']} allègement(s)\n")
            assert stats['errors'] == 0 and stats['played'] >= 12 * len(heavy)
            # The last measured second, once the engine settled on what this device can hold (CI has no GPU).
            assert stats['fps'] is not None and stats['fps'] >= 0.75 * stats['target'], stats
            browser.close()
    finally:
        server.shutdown()
