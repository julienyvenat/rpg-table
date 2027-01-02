"""Browser proof of the three screens (player 390 px, GM tablet, TV) against a scripted table.

The built bundle and map component are served as in production; HTTP API and the
table WebSocket are scripted, so the test checks what each screen shows and which
commands it sends. Server-side filtering itself is covered by test_table_modes.py.
Set TABLE_SCREENSHOTS=<dir> to keep the captures.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import os
from pathlib import Path
import threading

import pytest

sync_api = pytest.importorskip('playwright.sync_api')

from tests.support.rules_module import table_view  # noqa: E402

STATIC = Path(__file__).resolve().parents[1] / 'rpg_table' / 'static'
SESSION = '11111111-1111-4111-8111-111111111111'
ALICE, GM = 'user/alice', 'user/gm'
HERO = 'characters:character/hero'
PAGE = (b'<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
    b'<link rel="stylesheet" href="/static/play/app.css"></head><body><div id="root"></div>'
    b'<script type="module" src="/static/play/app.js"></script></body></html>')


def token(ident, ref, name, x, y, visibility='public', owner=None):
    return {'id': f'token/00000000-0000-4000-8000-00000000000{ident}', 'source_ref': ref, 'name': {'fr': name},
        'x': x, 'y': y, 'size': 1, 'visibility': visibility, 'asset_ref': None, 'owner_sub': owner}


HERO_TOKEN = token(1, HERO, 'Lyra', 2, 3, owner=ALICE)
GOBLIN = token(2, 'codex:npc/goblin', 'Gobelin', 6, 3)
SPY = token(3, 'codex:npc/spy', 'Espion caché', 9, 6, 'gm')


def state(mode='narration', *, gm=False, combat=None, version=5):
    value = {'version': version, 'last_seq': 3, 'phase': 'combat' if combat else 'narrative', 'mode': mode,
        'map': {'width': 12, 'height': 8, 'cell_size': 40, 'asset_ref': None, 'distance_per_cell': 5, 'unit': 'ft'},
        'tokens': [HERO_TOKEN, GOBLIN] + ([SPY] if gm else []), 'combat': combat,
        'fog': {'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 8, 'h': 8}]},
        'elements': [{'id': 'element/00000000-0000-4000-8000-0000000000e1', 'kind': 'clue', 'label': {'fr': 'Traces de griffes'},
            'detail': 'Elles mènent vers le nord.', 'x': 4, 'y': 2, 'visibility': 'public'}]
            + ([{'id': 'element/00000000-0000-4000-8000-0000000000e2', 'kind': 'trap', 'label': {'fr': 'Dalle piégée'},
                'detail': '', 'x': 7, 'y': 4, 'visibility': 'gm'}] if gm else []),
        'scene': {'title': 'La crypte oubliée'}}
    if gm:
        value['notes'] = {'scenario': 'Le nécromancien attend au fond.', 'next_step': 'La salle des urnes', 'goal': 'Récupérer la relique'}
    return value


COMBAT = {'round': 2, 'active_token_id': HERO_TOKEN['id'], 'moved_ft': 10, 'order': [
    {'token_id': HERO_TOKEN['id'], 'initiative': 17, 'bonus': 3, 'walk_speed_ft': 30, 'source_ref': HERO},
    {'token_id': GOBLIN['id'], 'initiative': 12, 'bonus': 2, 'walk_speed_ft': 30, 'source_ref': GOBLIN['source_ref']}]}

PARTY = {'characters': [{'ref': HERO, 'name': 'Lyra', 'owner_sub': ALICE, 'hp': {'current': 9, 'max': 24, 'temp': 0}, 'ac': 15,
    'speed_ft': 30, 'conditions': [], 'level': 3, 'detail': {'spell_slots': [{'level': 1, 'remaining': 2, 'max': 3}],
        'class_resources': {}, 'hit_dice': {'d8': 3}, 'inventory': [{'ref': 'rules:item/rope', 'quantity': 1, 'equipped': False}],
        'spells': ['rules:spell/fire-bolt'], 'initiative_bonus': 3, 'spell_attack': 5, 'spell_save_dc': 13}},
    {'ref': 'characters:character/bram', 'name': 'Bram', 'owner_sub': 'user/bob', 'hp': {'current': 20, 'max': 22, 'temp': 0},
        'ac': 17, 'speed_ft': 25, 'conditions': [], 'level': 3}], 'npcs': []}


@pytest.fixture(scope='module')
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split('?')[0]
            if path.startswith('/static/'):
                file = STATIC / path.removeprefix('/static/')
                kind = 'text/javascript' if path.endswith('.js') else 'text/css' if path.endswith('.css') else 'text/html' if path.endswith('.html') else 'text/plain'
                raw = file.read_bytes() if file.is_file() else b''
            else:
                kind, raw = 'text/html', PAGE
            self.send_response(200 if raw else 404)
            self.send_header('Content-Type', kind)
            self.end_headers(); self.wfile.write(raw)

        def log_message(self, *args):
            pass
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True); thread.start()
    yield f'http://127.0.0.1:{httpd.server_port}'
    httpd.shutdown(); httpd.server_close()


@pytest.fixture(scope='module')
def browser():
    with sync_api.sync_playwright() as p:
        try:
            instance = p.chromium.launch(headless=True)
        except Exception as error:  # Missing system libraries or browser download.
            pytest.skip(f'Chromium unavailable: {error}')
        yield instance
        instance.close()


class Table:
    """Scripted HTTP API and WebSocket for one screen."""

    def __init__(self, page, role, subject, snapshot, **overrides):
        self.page, self.sent, self.socket, self.resume = page, [], None, None
        self.errors = []
        page.on('pageerror', lambda e: self.errors.append(str(e)))
        if role == 'player':  # YVE-552 : le joueur a déjà vu le tutoriel de 3 cartes, qui couvrirait l'écran (test_ecran_joueur_browser.py le joue)
            page.add_init_script(f"localStorage.setItem('rpg-table.help:{subject}', JSON.stringify({{tutorial: true}}))")
        context = {'table_ready': True, 'agents_ready': False, 'agents_pending': False, 'session_id': SESSION, 'role': role,
            'subject': subject, 'session_state': 'running', 'gm_type': 'human', 'voice_enabled': False, 'name': 'Tonight',
            'character_ref': HERO if subject == ALICE else None, 'presence_ready': True,
            'participants': [{'subject': GM, 'role': 'gm', 'character_ref': None}, {'subject': ALICE, 'role': 'player', 'character_ref': HERO},
                {'subject': 'user/bob', 'role': 'player', 'character_ref': 'characters:character/bram'}]} | overrides

        def api(route):
            url = route.request.url
            if url.split('?')[0].endswith('/chat'):
                # The merged feed posts chat lines over REST (retry-safe receipt); keep asserting the command sent.
                if route.request.method == 'POST':
                    self.sent.append({'type': 'chat.send', 'payload': route.request.post_data_json})
                    return route.fulfill(status=201, content_type='application/json', body='{}')
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': [], 'next_before_seq': None}))
            body = ({'subject': subject, 'expires_at': 4102444800, 'csrf_token': 'csrf', 'hub_origin': 'https://hub.example'} if url.endswith('/auth/me')
                else context if 'browser-context' in url else PARTY if '/party' in url
                else table_view('en' if 'lang=en' in url else 'fr') if '/rules/module' in url
                else {'items': [], 'total': 0, 'limit': 50, 'offset': 0, 'voice_enabled': False} if '/media' in url else {})
            route.fulfill(status=200, content_type='application/json', body=json.dumps(body))
        page.route('**/auth/me', api)
        page.route('**/api/v1/**', api)

        def socket(ws):
            self.socket = ws

            def message(raw):
                command = json.loads(raw)
                if command['type'] == 'resume':
                    self.resume = command['payload']
                    ws.send(json.dumps({'v': 1, 'type': 'session.ready', 'request_id': command['request_id'], 'payload': {'role': role}}))
                    ws.send(json.dumps({'v': 1, 'type': 'state.snapshot', 'payload': snapshot}))
                elif command['type'] != 'ping':
                    self.sent.append(command)
            ws.on_message(message)
        page.route_web_socket('**/ws', socket)

    def push(self, kind, payload, seq):
        self.socket.send(json.dumps({'v': 1, 'type': kind, 'event_id': f'event-{seq}', 'seq': seq, 'created_at': '2026-11-23T20:00:00Z', 'payload': payload}))

    def command(self, kind):
        self.page.wait_for_function('true')
        for _ in range(50):
            found = [c for c in self.sent if c['type'] == kind]
            if found:
                return found[-1]
            self.page.wait_for_timeout(50)
        raise AssertionError(f'{kind} not sent: {self.sent}')

    def shot(self, name):
        target = os.environ.get('TABLE_SCREENSHOTS')
        if target:
            Path(target).mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(Path(target) / f'{name}.png'))


def open_entry(page, name):
    """YVE-552 : un écran du joueur s'ouvre depuis ☰ (il n'y a plus d'onglets)."""
    page.get_by_role('button', name='Menu', exact=True).click()
    page.get_by_role('dialog', name='Menu').get_by_role('button', name=name).click()


def open_tool(page, name):
    """YVE-554 : tout ce qui a quitté l'écran du MJ s'ouvre depuis ☰ Outils ; « Retour à la table » revient au récit."""
    page.get_by_role('button', name='Outils', exact=True).click()
    menu = page.get_by_role('dialog', name='Outils')
    menu.get_by_role('button').filter(has=page.locator('.menu-label', has_text=re.compile(f'^{re.escape(name)}$'))).click()


def back_to_table(page):
    page.get_by_role('button', name='Retour à la table').click()


def see_map(page):
    """YVE-552 : « Voir la carte » est l'entrée ☰ Carte (et la pastille « ◈ Carte » en exploration et en combat)."""
    page.get_by_role('button', name='Menu', exact=True).click()
    page.get_by_role('dialog', name='Menu').get_by_role('button', name='Carte', exact=True).click()


def assert_live(page):
    """YVE-552 : « En direct » n'existe plus côté joueur ; la connexion est bonne quand le bandeau « Connexion perdue » est absent
    et que l'écran est là (barre du haut, champ de saisie monté)."""
    assert page.locator('.connection-lost').count() == 0
    assert page.locator('.bar').is_visible() and page.locator('.composer').count() == 1
    return True


def back_to_story(page):
    page.get_by_role('button', name='Retour au récit').click()


# Pour les bancs qui n'ont pas de `Table` (vraie pile, WebSocket simulée à la main) : le tutoriel de 3 cartes est toujours « déjà vu ».
HELP_SEEN_ANY = ("const kept = Storage.prototype.getItem; Storage.prototype.getItem = function (key) "
                 "{ return String(key).startsWith('rpg-table.help:') ? '{\"tutorial\": true}' : kept.call(this, key); };")


def touch_targets_ok(page, selector):
    # Checkboxes and radios are reached through their 44 px label.
    small = page.eval_on_selector_all(selector, '''nodes => nodes.filter(n => n.offsetParent)
        .map(n => n.matches('input[type=checkbox],input[type=radio]') ? n.closest('label') : n)
        .filter(n => n.getBoundingClientRect().height < 44).map(n => n.outerHTML.slice(0, 80))''')
    assert not small, small
    return True


def test_player_phone_follows_gm_modes_without_big_map(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    assert table.resume['view'] == 'default'
    assert page.locator('rpg-battlemap').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert page.get_by_role('tab').count() == 0 and page.locator('nav.tabs').count() == 0  # YVE-552 : le récit est l'écran
    assert touch_targets_ok(page, 'button, input, select, textarea')
    page.get_by_role('button', name='Au MJ seulement').click()
    page.get_by_role('textbox', name='Que fais-tu ?').fill('Je cache la clé.')
    page.locator('.composer button.primary').click()
    assert table.command('chat.send')['payload'] | {'operation_id': None} == {'operation_id': None, 'text': 'Je cache la clé.', 'channel': 'adventure', 'to': 'gm'}
    table.shot('player-narration-390')

    table.push('state.updated', {'state': state('exploration'), 'version': 6, 'change': {'type': 'mode.set', 'mode': 'exploration'}}, 4)
    page.locator('.mode-pill', has_text='Exploration').wait_for()
    assert page.locator('rpg-battlemap').count() == 0
    page.get_by_role('button', name='Observer').click()
    assert table.command('chat.send')['payload']['text'] == 'J’observe attentivement les environs.'
    page.get_by_role('button', name='Menu', exact=True).click()
    page.get_by_role('button', name='Découvertes et lore').click()
    page.get_by_text('Traces de griffes').wait_for()
    assert touch_targets_ok(page, '.composer-chips button, .menu-button')
    page.get_by_role('button', name='Retour au récit').click()
    table.shot('player-exploration-390')

    table.push('state.updated', {'state': state('combat', combat=COMBAT), 'version': 7, 'change': {'type': 'mode.set', 'mode': 'combat'}}, 5)
    mine = page.get_by_role('region', name='C’est ton tour')
    mine.wait_for()
    # CB-DA-5 : mètres restants (30 ft = 9 m, 10 ft utilisés), trois losanges d'action, « Fin du tour » (CB-DA-6), sur une ligne (YVE-553).
    assert '6 m' in mine.locator('.turn-economy').inner_text()
    assert page.get_by_role('group', name='Économie d’action').get_by_role('button').count() == 3
    assert mine.get_by_role('radio', name='Gobelin').get_attribute('aria-checked') == 'true'
    # YVE-537 : pas de faux bouton « Attaquer » sans cible ; YVE-553 : l'action libre passe par le champ du bas, « Autre chose ? ».
    assert page.get_by_role('button', name='Attaquer', exact=True).count() == 0
    page.get_by_role('textbox', name='Que fais-tu ?').fill('Je renverse la table sur le gobelin.')
    page.get_by_role('button', name='Agir', exact=True).click()
    assert table.command('chat.send')['payload']['text'] == 'Je renverse la table sur le gobelin.'
    page.get_by_role('button', name='Fin du tour').click()
    assert table.command('combat.end_turn')['payload']['expected_version'] == 7
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('player-combat-390')
    assert not table.errors, table.errors
    page.close()


GOLD = 'rgb(212, 175, 100)'


def charte_of(page):
    return page.evaluate("""() => { const pill = document.querySelector('.mode-pill'), name = pill.querySelector('.da-mode-name'), look = getComputedStyle(pill);
        return {pill: look.color, box: [look.borderLeft, look.borderBottom, look.padding, look.background].join(' | '), name: getComputedStyle(name).fontFamily, body: getComputedStyle(document.body).fontFamily,
                background: getComputedStyle(document.documentElement).backgroundColor, fonts: document.fonts.check('16px Geist') && document.fonts.check('16px Cinzel')}; }""")


def test_charte_keeps_gold_in_every_mode(server, browser):
    """CDC Direction artistique, critère 1 : la charte partout, aucune couleur propre à un mode (DA-2b)."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    seen = [charte_of(page)]
    table.push('state.updated', {'state': state('exploration'), 'version': 6, 'change': {'type': 'mode.set', 'mode': 'exploration'}}, 4)
    page.locator('.mode-pill', has_text='Exploration').wait_for()
    seen.append(charte_of(page))
    table.push('state.updated', {'state': state('combat', combat=COMBAT), 'version': 7, 'change': {'type': 'mode.set', 'mode': 'combat'}}, 5)
    page.locator('.mode-pill', has_text='Combat').wait_for()
    seen.append(charte_of(page))
    assert len({charte['box'] for charte in seen}) == 1, [charte['box'] for charte in seen]
    for charte in seen:
        assert charte['pill'] == GOLD and charte['background'] == 'rgb(22, 22, 26)' and charte['fonts']
        assert charte['body'].startswith('Geist') and charte['name'].startswith('Cinzel')
    page.goto(f'{server}/static/charte.html')
    page.locator('.da-button.da-hex', has_text='Fin du tour').first.wait_for()
    loaded = page.evaluate("document.fonts.ready.then(() => [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family + ' ' + f.style))")
    assert {'Cinzel normal', 'Spectral italic', 'Geist normal'} <= set(loaded), loaded
    assert not table.errors, table.errors
    page.close()


def test_gm_tablet_switches_modes_and_reveals_hidden_elements(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Ensuite : La salle des urnes').wait_for()
    page.get_by_role('region', name='Joueurs').get_by_text('Lyra').wait_for()
    table.shot('gm-narration')
    page.get_by_role('button', name='Exploration', exact=True).click()
    assert table.command('mode.set')['payload'] | {'operation_id': None} == {'operation_id': None, 'expected_version': 5, 'mode': 'exploration'}
    table.push('state.updated', {'state': state('exploration', gm=True), 'version': 6}, 4)
    page.get_by_role('region', name='Caché ici').wait_for()
    # Omniscient map: the GM-only spy token is drawn for the GM.
    assert page.locator('rpg-battlemap .token', has_text='Espion caché').count() == 1
    page.get_by_role('region', name='Caché ici').get_by_role('button', name='Révéler Dalle piégée').click()
    reveal = table.command('element.update')['payload']
    assert reveal['visibility'] == 'public' and reveal['element_id'].endswith('e2')
    open_tool(page, 'Carte : brouillard, niveau, vision et zones')  # YVE-555 : le brouillard fin est dans ☰ Règles
    page.get_by_role('button', name='Révéler autour du groupe').click()
    assert table.command('fog.update')['payload']['revealed'][-1] == {'x': 0, 'y': 0, 'w': 6, 'h': 7}
    back_to_table(page)
    # CB-DA-4: the GM masks or reveals a creature's identity; players then get a silhouette or its name and portrait.
    open_tool(page, 'Pions')  # YVE-555 : les réglages d'un pion sont dans ☰ Préparation
    page.locator('.list li', has_text='Gobelin').get_by_role('button', name='Masquer l’identité').click()
    change = table.command('token.update')['payload']
    assert change['identified'] is False and change['token_id'] == GOBLIN['id'][6:]
    back_to_table(page)
    table.shot('gm-exploration')
    table.push('state.updated', {'state': state('combat', gm=True, combat=COMBAT), 'version': 7}, 5)
    page.get_by_role('button', name='Tour suivant').wait_for()
    table.shot('gm-combat')
    assert not table.errors, table.errors
    page.close()


def test_tv_shows_public_view_subtitles_map_and_initiative(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    # The TV always asks for the public projection, even when the GM signed in on it.
    assert table.resume['view'] == 'tv'
    table.push('narration.published', {'text': 'La porte de la crypte grince et un souffle glacé vous enveloppe.'}, 4)
    page.locator('.subtitle', has_text='souffle glacé').wait_for()
    assert page.locator('.minimap .pc').count() == 1
    assert page.locator('.tv-party .hp').count() == 2
    table.shot('tv-narration')
    table.push('state.updated', {'state': state('exploration'), 'version': 6}, 5)
    page.locator('.tv-map rpg-battlemap').wait_for()
    assert page.locator('rpg-battlemap[readonly]').count() == 1
    assert page.locator('rpg-battlemap .token', has_text='Espion').count() == 0
    table.shot('tv-exploration')
    table.push('state.updated', {'state': state('combat', combat=COMBAT), 'version': 7}, 6)
    # CB-DA-3: the turn order runs across the top of the TV, the active hero in the gold hexagon.
    page.locator('.tv-initiative .combatant.active .da-hex-frame').wait_for()
    assert 'Lyra' in page.locator('.tv-initiative .combatant.active').inner_text()
    assert page.locator('.tv-initiative .combatant.foe', has_text='Gobelin').count() == 1
    assert '6 m / 9 m' in page.locator('.tv-side .turn-economy').inner_text()
    table.shot('tv-combat')
    assert not table.errors, table.errors
    page.close()


def test_a_replayed_older_state_does_not_take_the_screen_back(server, browser):
    """On a first connection the table sends the current snapshot, then replays the history from the start: its older
    states must not take the screen back (recette des murs, YVE-199 : la télé repassait en narration)."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state('exploration', version=6))
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-map rpg-battlemap').wait_for()
    table.push('state.updated', {'state': state('narration', version=3), 'version': 3}, 1)
    table.push('narration.published', {'text': 'Un récit déjà ancien.'}, 2)
    page.wait_for_timeout(300)
    assert page.locator('.tv-bar .mode-pill', has_text='Exploration').count() == 1
    assert page.locator('.tv-map rpg-battlemap').count() == 1
    table.push('state.updated', {'state': state('combat', combat=COMBAT, version=7), 'version': 7}, 3)
    page.locator('.tv-initiative').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_text_only_universe_banner_on_gm_and_player_screens(server, browser):
    """Lot 8 (univers par chat) : règles absentes signalées, renvoi au MJ annoncé, sur la tablette MJ et le téléphone."""
    rules = {'rules': {'absent': True, 'system': 'Starfinder'}}
    page = browser.new_page(viewport={'width': 1024, 'height': 768})
    table = Table(page, 'gm', GM, state(gm=True), **rules)
    page.goto(f'{server}/sessions/{SESSION}/gm')
    banner = page.locator('.rules-absent')
    banner.wait_for()
    assert 'Règles absentes' in banner.inner_text() and '« Starfinder »' in banner.inner_text()
    assert '« Renvoyé au MJ »' in banner.inner_text() and banner.get_attribute('role') == 'status'
    table.shot('gm-text-only')
    phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    Table(phone, 'player', ALICE, state(), **rules)
    phone.goto(f'{server}/sessions/{SESSION}')
    phone.locator('.rules-absent').wait_for()
    assert 'Le MJ tranche chaque action.' in phone.locator('.rules-absent').inner_text()
    assert phone.evaluate('document.documentElement.scrollWidth <= innerWidth')
    # Univers avec règles : aucun bandeau.
    other = browser.new_page(viewport={'width': 390, 'height': 844})
    Table(other, 'player', ALICE, state(), rules={'absent': False, 'system': None})
    other.goto(f'{server}/sessions/{SESSION}')
    other.get_by_text('Narration', exact=True).wait_for()
    assert other.locator('.rules-absent').count() == 0
    assert table.errors == []
