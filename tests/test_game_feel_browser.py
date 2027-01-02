"""Browser proof for the game-feel components: initiative, banners, dice suspense and the visual-novel stage.

The harness bundles the real components with scripted table data; authority and transports are covered elsewhere.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import threading

import pytest
from playwright.sync_api import expect, sync_playwright

FRONTEND = Path(__file__).resolve().parents[1] / 'frontend'


@pytest.fixture(scope='module')
def harness(tmp_path_factory):
    if not shutil.which('node') or not (FRONTEND / 'node_modules' / 'esbuild').exists():
        pytest.skip('frontend toolchain not installed')
    out = tmp_path_factory.mktemp('fx')
    subprocess.run(['node', '-e', "require('esbuild').build({entryPoints:['test/fx-harness.tsx'],bundle:true,format:'esm',"
        "outdir:process.argv[1],loader:{'.woff2':'file'},define:{'process.env.NODE_ENV':'\"development\"'}})", str(out)], cwd=FRONTEND, check=True)
    (out / 'index.html').write_text('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<link rel="stylesheet" href="/fx-harness.css"><div id="root"></div><script type="module" src="/fx-harness.js"></script>')

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            name = 'index.html' if self.path == '/' else self.path.lstrip('/')
            file = out / name
            if '/' in name or not file.exists():
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header('Content-Type', {'.js': 'text/javascript', '.css': 'text/css'}.get(file.suffix, 'text/html'))
            self.end_headers(); self.wfile.write(file.read_bytes())
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}/'
    server.shutdown(); server.server_close()


COMBAT = '''(active) => harness.setSnapshot({...harness.base, version: 2, phase: 'combat', combat: {round: %s, active_token_id: active, moved_ft: 10,
  order: [{token_id: 'token/w', initiative: 17, walk_speed_ft: 40}, {token_id: 'token/a', initiative: 12, walk_speed_ft: 30}]}})'''


def open_page(p, url, **options):
    browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844}, **options)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_function('Boolean(window.harness)')
    page.wait_for_timeout(1300)  # live-event detection arms after the initial replay
    return browser, page, errors


def test_combat_flow_initiative_banners_and_your_turn(harness):
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness)
        assert page.locator('.initiative-bar').count() == 0
        page.evaluate(COMBAT % 1, 'token/w')
        expect(page.locator('.combat-banner')).to_contain_text('Combat !')
        expect(page.locator('.combat-banner')).to_contain_text('Loup ouvre le bal')
        bar = page.get_by_role('region', name='Ordre d’initiative')
        expect(bar.locator('.combatant')).to_have_count(2)
        expect(bar.locator('.combatant.active')).to_contain_text('Loup')
        expect(bar).to_contain_text('Loup joue')
        # CB-DA-5: movement left in metres (40 ft = 12 m, 10 ft used), beside the three action diamonds.
        turn = page.locator('.turn-economy')
        expect(turn).to_contain_text('9 m')  # YVE-553 : mètres restants sur la ligne de l'économie
        assert turn.get_by_role('meter').get_attribute('aria-valuenow') == '9'
        expect(bar.locator('.combatant.own')).to_contain_text('vous')
        expect(page.locator('.combat-banner')).to_have_count(0, timeout=4000)
        # The active token changes to the viewer's own character.
        page.evaluate(COMBAT % 1, 'token/a')
        expect(page.locator('.combat-banner.turn')).to_contain_text('À vous de jouer !')
        expect(bar.locator('.your-turn')).to_have_text('À vous de jouer !')
        # A new round is announced.
        page.evaluate(COMBAT % 2, 'token/w')
        expect(page.locator('.combat-banner.round')).to_contain_text('Round 2')
        # Back to exploration.
        page.evaluate("harness.setSnapshot({...harness.base, version: 4})")
        expect(page.locator('.combat-banner.end')).to_contain_text('Fin du combat')
        assert page.locator('.initiative-bar').count() == 0
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors, errors
        browser.close()


LOT3 = """() => harness.setSnapshot({...harness.base, version: 3, phase: 'combat',
  tokens: [harness.base.tokens[0], {...harness.base.tokens[1], name: {fr: 'Créature inconnue', en: 'Unknown creature'}, identified: false}],
  combat: {round: 3, active_token_id: 'token/a', moved_ft: 15, spent: {'token/a': ['action']},
    order: [{token_id: 'token/a', initiative: 18, walk_speed_ft: 30}, {token_id: 'token/w', initiative: 11, walk_speed_ft: 40}]}})"""


def test_lot3_initiative_hexagon_silhouette_and_action_diamonds(harness):
    """CDC Direction artistique, lot 3: CB-DA-3 (active in a gold hexagon), CB-DA-4 (silhouette), CB-DA-5 (diamonds, metres)."""
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness)
        page.evaluate(LOT3)
        bar = page.get_by_role('region', name='Ordre d’initiative')
        expect(bar).to_contain_text('Round 3')
        active = bar.locator('.combatant.active .avatar')
        assert 'da-hex-frame' in active.get_attribute('class')
        assert page.evaluate("getComputedStyle(document.querySelector('.combatant.active .avatar')).clipPath").startswith('polygon')
        # The unidentified wolf: a silhouette, no portrait, no name beyond what the server sent.
        unknown = bar.locator('.combatant.unknown')
        expect(unknown).to_contain_text('Créature inconnue')
        assert unknown.locator('svg.shade').count() == 1 and unknown.locator('img').count() == 0 and 'Loup' not in bar.inner_text()
        # The three diamonds of the 5e module (SR-12); the spent action is greyed and announced as used.
        economy = page.get_by_role('group', name='Économie d’action')
        assert [b.get_attribute('aria-label') for b in economy.get_by_role('button').all()] == [
            'Action utilisée', 'Action bonus disponible', 'Réaction disponible']
        assert 'da-used' in economy.locator('.da-diamond').first.get_attribute('class')
        assert [page.evaluate("e => getComputedStyle(e).clipPath", d) for d in economy.locator('.da-diamond').element_handles()] == [
            'polygon(50% 0px, 100% 50%, 50% 100%, 0px 50%)'] * 3
        expect(page.locator('.turn-economy')).to_contain_text('4,5 m')
        assert page.evaluate("[...document.querySelectorAll('.economy button')].every(b => b.getBoundingClientRect().height >= 44 && b.getBoundingClientRect().width >= 44)")
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors, errors
        browser.close()


ROLL = '''(crit) => harness.push({type: 'roll.result', event_id: crypto.randomUUID(), seq: Date.now(), payload: {
  expression: '1d20+3', total: crit === 'crit' ? 23 : 4, crit, reason: 'Attaque', actor_sub: 'user/alice', visibility: 'public',
  terms: [{sides: 20, count: 1}]}})'''


def test_dice_suspense_then_authoritative_total_and_criticals(harness):
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness)
        page.evaluate(ROLL, 'crit')
        tray = page.locator('.dice-tray')
        expect(tray).to_have_class('dice-tray rolling crit')
        expect(tray).to_contain_text('Vous lance 1d20+3')
        expect(page.locator('.dice-tray.revealed')).to_be_visible(timeout=3000)
        expect(tray.locator('strong')).to_have_text('23')
        expect(tray).to_contain_text('Réussite critique !')
        expect(tray).to_contain_text('Attaque')
        tray.click()
        expect(tray).to_have_count(0)
        # Without animations the result shows at once.
        page.evaluate('harness.setVisual(false)')
        page.evaluate(ROLL, 'fumble')
        expect(page.locator('.dice-tray.revealed.fumble')).to_contain_text('Échec critique !')
        assert not errors, errors
        browser.close()


def test_dice_call_nothing_critical_while_the_rules_module_is_not_read(harness):
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness)
        page.evaluate('harness.setModuleRead(false)')
        page.evaluate(ROLL, 'crit')
        tray = page.locator('.dice-tray.revealed')
        expect(tray).to_be_visible(timeout=3000)
        expect(tray.locator('strong')).to_have_text('23')
        assert 'crit' not in tray.get_attribute('class') and tray.locator('.crit-label').count() == 0
        assert 'critique' not in tray.inner_text()
        assert not errors, errors
        browser.close()


NARRATE = '''(text) => harness.push({type: 'narration.published', event_id: crypto.randomUUID(), seq: Date.now(), payload: {text, visibility: 'public'}})'''


def test_visual_novel_stage_types_skips_and_browses(harness):
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness)
        stage = page.get_by_role('region', name='Le récit')
        expect(stage).to_contain_text('L’histoire n’a pas encore commencé.')
        long = 'La brume se lève sur le port. ' * 12
        page.evaluate(NARRATE, long)
        typed = stage.locator('.dialogue .typed')
        expect(stage.locator('.speaker')).to_have_text('Le Maître de jeu')
        expect(stage.locator('.sr-only')).to_have_text(long)  # screen readers get the whole passage at once
        assert len(typed.inner_text()) < len(long)
        stage.locator('.dialogue').click()  # skip the typewriter
        expect(typed).to_have_text(long)
        page.evaluate(NARRATE, 'Une cloche sonne au loin.')
        expect(typed).to_have_text('Une cloche sonne au loin.', timeout=5000)
        expect(stage).to_contain_text('2 / 2')
        stage.get_by_role('button', name='Passage précédent').click()
        expect(typed).to_have_text(long, timeout=10000)
        expect(stage.get_by_role('button', name='Dernier passage')).to_be_visible()
        stage.get_by_role('button', name='Dernier passage').click()
        expect(typed).to_have_text('Une cloche sonne au loin.', timeout=5000)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not errors, errors
        browser.close()


def test_reduced_motion_shows_text_and_results_without_animation(harness):
    with sync_playwright() as p:
        browser, page, errors = open_page(p, harness, reduced_motion='reduce')
        page.evaluate(NARRATE, 'Tout apparaît d’un coup.')
        expect(page.locator('.dialogue .typed')).to_have_text('Tout apparaît d’un coup.')
        page.evaluate(ROLL, None)
        expect(page.locator('.dice-tray.revealed strong')).to_have_text('4')
        assert not errors, errors
        browser.close()
