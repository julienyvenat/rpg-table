"""CDC Messages d'erreur guidés, lot 2 (§13) : images, reconnexion des joueurs et pause du tour, par rôle.

Image en échec : visuel de remplacement de la charte, puis la vraie image dès qu'elle est prête (ME-12) ; reconnexion
automatique lancée en moins de 3 secondes (ME-13) ; tour d'un joueur déconnecté en pause, délai réglé par l'hôte seul
(ME-14) ; jamais de code, de trace ni de jargon (ME-3).
"""
import base64
import json
import time

import pytest

from tests.test_console_browser import Console, console_state, host
from tests.test_guided_messages_browser import nothing_technical, scripted
from tests.test_modes_browser import back_to_table, open_tool, ALICE, COMBAT, HERO_TOKEN, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')
ASSET = '22222222-2222-4222-8222-222222222222'
PENDING = 'pending/33333333-3333-4333-8333-333333333333'


class Media:
    """Liste des médias et fichier de l'image ; le fichier peut d'abord manquer (503) avant d'arriver."""

    def __init__(self, page, pending=(), items=()):
        self.pending, self.items, self.missing, self.files, self.sent = list(pending), list(items), 0, 0, []

        def listing(route):
            if route.request.method == 'POST':
                self.sent.append(route.request.url)
                if route.request.url.endswith('/drop'):
                    self.pending = []
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({'status': 'dropped'}))
            route.fulfill(status=200, content_type='application/json', body=json.dumps(
                {'items': self.items, 'total': len(self.items), 'limit': 50, 'offset': 0, 'voice_enabled': False,
                 'pending': self.pending}))

        def file(route):
            self.files += 1
            if self.missing:
                self.missing -= 1
                return route.fulfill(status=503, content_type='application/json', body=json.dumps(
                    {'error': {'code': 'service_unavailable', 'message': 'Traceback HTTP 503'}}))
            route.fulfill(status=200, content_type='image/png', body=PNG)
        page.route('**/api/v1/sessions/*/media', listing)
        page.route('**/api/v1/sessions/*/media?**', listing)
        page.route('**/api/v1/sessions/*/media/pending/**', listing)
        page.route(f'**/api/v1/sessions/*/media/{ASSET}/file**', file)

    def publish(self, seq):
        self.pending = []
        self.items = [{'event_id': f'event-{seq}', 'seq': seq, 'visibility': 'public',
                       'media': {'asset_ref': 'media:asset/' + ASSET, 'kind': 'scene', 'mime': 'image/png', 'sources': []}}]


def waiting(seq=4):
    return {'pending_id': PENDING, 'kind': 'scene', 'visibility': 'public', 'status': 'waiting', 'event_id': f'event-{seq}', 'seq': seq}


def shown(page):
    return page.locator('.stage-backdrop img').evaluate('img => img.complete && img.naturalWidth > 0')


def test_player_sees_the_replacement_then_the_real_image(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = scripted(Table(page, 'player', ALICE, state()))
    media = Media(page, pending=[waiting()])
    page.goto(f'{server}/sessions/{SESSION}')
    replacement = page.locator('.stage-backdrop .scene-replacement')
    replacement.get_by_text('La scène se dessine encore dans la brume…').wait_for()
    assert replacement.locator('p').evaluate('p => getComputedStyle(p).fontFamily').startswith('Spectral')
    # Joueur : le message seul, aucun bouton d'hôte (ME-4).
    assert replacement.get_by_role('button').count() == 0
    # Image prête : la table publie, l'écran la montre aussitôt.
    media.publish(5)
    table.push('media.published', {'asset_ref': 'media:asset/' + ASSET, 'kind': 'scene', 'pending_id': PENDING}, 5)
    page.locator('.stage-backdrop img').wait_for()
    page.wait_for_function("() => { const img = document.querySelector('.stage-backdrop img'); return img && img.naturalWidth > 0; }")
    assert replacement.count() == 0
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()


def test_unavailable_image_file_comes_back_by_itself(server, browser):
    page = browser.new_page(viewport={'width': 1024, 'height': 768})
    table = scripted(Table(page, 'player', ALICE, state()))
    media = Media(page)
    media.publish(4)
    media.missing = 2  # rpg-media injoignable un moment
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.stage-backdrop .scene-replacement').get_by_text('La scène se dessine encore dans la brume…').wait_for()
    nothing_technical(page)
    page.wait_for_function("() => { const img = document.querySelector('.stage-backdrop img'); return img && img.naturalWidth > 0; }",
                           timeout=15000)
    assert media.files >= 3 and page.locator('.scene-replacement').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_host_can_continue_without_the_image(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = scripted(host(page))
    Console(page, console_state())
    media = Media(page, pending=[waiting()])
    page.goto(f'{server}/sessions/{SESSION}')
    guided = page.locator('.guided[data-case="image_pending"]').filter(has=page.get_by_role('button'))
    guided.get_by_role('button', name='Continuer sans l’image').wait_for()
    assert [b.text_content() for b in guided.get_by_role('button').all()] == ['Réessayer', 'Continuer sans l’image']
    guided.get_by_role('button', name='Réessayer').click()
    for _ in range(40):
        if media.sent:
            break
        page.wait_for_timeout(50)
    assert media.sent[-1].endswith(f'/media/pending/{PENDING.split("/")[1]}/retry')
    guided.get_by_role('button', name='Continuer sans l’image').click()
    guided.wait_for(state='detached')
    assert media.sent[-1].endswith('/drop')
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()


def test_turn_pause_by_role_and_the_host_alone_sets_the_delay(server, browser):
    player = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = scripted(Table(player, 'player', ALICE, state('combat', combat=COMBAT)))
    Media(player)
    player.goto(f'{server}/sessions/{SESSION}')
    player.locator('.mode-pill', has_text='Combat').wait_for()
    table.socket.send(json.dumps({'v': 1, 'type': 'turn.paused', 'payload': {'token_id': HERO_TOKEN['id'], 'seconds': 60, 'remaining': 60}}))
    banner = player.locator('.turn-pause')
    banner.get_by_text('Le temps se suspend, le temps qu’un héros revienne parmi nous.').wait_for()
    banner.get_by_text('Le tour passe dans', exact=False).wait_for()
    assert banner.get_by_role('button').count() == 0
    nothing_technical(player)
    table.socket.send(json.dumps({'v': 1, 'type': 'turn.resumed', 'payload': {'token_id': HERO_TOKEN['id'], 'reason': 'back'}}))
    banner.wait_for(state='detached')
    player.close()

    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    gm = scripted(host(page))
    console = Console(page, console_state() | {'settings': console_state()['settings'] | {'turn_pause_seconds': 60}})
    Media(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_text('MJ IA actif').wait_for()
    gm.push('state.updated', {'state': state('combat', gm=True, combat=COMBAT), 'version': 7, 'change': {'type': 'combat.start'}}, 5)
    gm.socket.send(json.dumps({'v': 1, 'type': 'turn.paused', 'payload': {'token_id': HERO_TOKEN['id'], 'seconds': 60, 'remaining': 42}}))
    back_to_table(page)
    page.locator('.turn-pause').get_by_text('Un joueur s’est déconnecté pendant son tour : le tour attend son retour, puis passe tout seul.').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')
    delay = root.get_by_label('Tour d’un joueur déconnecté : passé après (secondes)')
    delay.fill('90')
    root.get_by_role('button', name='Enregistrer le délai du tour').click()
    assert console.last(page, '/settings')[2]['turn_pause_seconds'] == 90
    nothing_technical(page)
    assert not gm.errors, gm.errors
    page.close()


def test_player_reconnection_starts_in_under_three_seconds(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = scripted(Table(page, 'player', ALICE, state()))
    Media(page)
    opened = []

    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    page.route_web_socket('**/ws', lambda ws: (opened.append(time.monotonic()), ws.close()))
    # Plusieurs coupures de suite : chaque nouvel essai part toujours en moins de 3 secondes.
    started = time.monotonic()
    table.socket.close()
    page.locator('.connection-lost').get_by_text('Ta connexion est coupée. On te reconnecte… Si ça dure, recharge la page.').wait_for(timeout=1000)
    for _ in range(80):
        if len(opened) >= 3:
            break
        page.wait_for_timeout(100)
    moments = [started] + opened[:3]
    assert len(opened) >= 3 and all(b - a < 3 for a, b in zip(moments, moments[1:])), moments
    nothing_technical(page)
    page.close()
