"""Écran salle, lot 1 dans un navigateur : le téléphone du MJ (390 px) pilote la télé (1920 px).

Même banc scripté que test_modes_browser.py (bundle construit, API et WebSocket scriptés) : ce que le téléphone du MJ
envoie, relayé tel quel à la télé, et ce que la télé affiche. Le serveur (droits, publication, fichier privé) est
couvert par test_tv_screen.py ; TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
import json
import struct
import zlib

from tests.test_modes_browser import open_tool, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)

LETTER = 'media:asset/00000000-0000-4000-8000-00000000a001'
TAVERN = 'media:asset/00000000-0000-4000-8000-00000000a002'


def png(width, height, paper, ink):
    """PNG sans dépendance : une feuille unie barrée de lignes d'écriture, assez grande pour les captures."""
    rows = b''.join(b'\x00' + bytes(ink if y % 40 in range(20, 24) and 60 < y < height - 60 else paper) * width
                    for y in range(height))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


LETTER_PNG = png(600, 800, (232, 220, 190), (90, 70, 50))
TAVERN_PNG = png(1600, 900, (60, 40, 30), (200, 140, 60))
MEDIA = {'items': [
    {'event_id': 'event-a1', 'seq': 2, 'visibility': 'gm', 'media': {'asset_ref': LETTER, 'kind': 'scene', 'mime': 'image/png', 'sources': []}},
    {'event_id': 'event-a2', 'seq': 1, 'visibility': 'public', 'media': {'asset_ref': TAVERN, 'kind': 'scene', 'mime': 'image/png', 'sources': []}},
], 'total': 2, 'limit': 50, 'offset': 0, 'voice_enabled': False}


def screens(browser, server):
    phone = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    gm = Table(phone, 'gm', GM, state('exploration', gm=True))
    sent = []

    def media(route):
        route.fulfill(status=200, content_type='application/json', body=json.dumps(MEDIA))

    def image(route):
        route.fulfill(status=200, content_type='image/png', body=LETTER_PNG if LETTER.split('/')[1] in route.request.url else TAVERN_PNG)

    def screen(route):
        sent.append(route.request.post_data_json | {'method': route.request.method})
        route.fulfill(status=200, content_type='application/json', body='{}')
    phone.route(lambda url: '/media' in url and '/file' not in url, media)
    phone.route('**/file*', image)
    phone.route('**/screen', screen)
    phone.goto(f'{server}/sessions/{SESSION}')
    open_tool(phone, 'Relier une télé')  # YVE-554 : la console de l'écran de la télé est dans ☰ Outils
    tvpage = browser.new_page(viewport={'width': 1920, 'height': 1080})
    tv = Table(tvpage, 'player', GM, state('exploration'))
    tvpage.route('**/file*', image)
    tvpage.goto(f'{server}/sessions/{SESSION}/tv')
    tvpage.locator('.tv-stage[data-screen=follow]').wait_for()
    # Une télé allumée depuis un moment : la mesure ne compte pas le premier chargement (carte, moteur d'effets).
    tvpage.wait_for_load_state('networkidle')
    phone.wait_for_load_state('networkidle')
    return phone, gm, sent, tvpage, tv


def shown_within(tv, push, check):
    """Millisecondes, horloge du navigateur, entre l'envoi de l'événement et l'écran qui l'affiche (`check` : JS vrai)."""
    tv.page.evaluate('window.__sent = performance.now()')
    push()
    handle = tv.page.wait_for_function(f'({check}) && performance.now() - window.__sent', polling='raf', timeout=5000)
    return handle.json_value()


def relay(tv, body, seq, check):
    """La table diffuse à la télé l'état d'affichage voulu par le MJ ; la télé l'affiche en moins d'une seconde."""
    screen = {k: body.get(k) for k in ('mode', 'content', 'zoom')}
    took = shown_within(tv, lambda: tv.push('state.updated', {'state': state('exploration') | {'screen': screen},
        'version': 5 + seq, 'change': {'type': 'screen.set'}}, 3 + seq), check)
    assert took < 1000, took
    return screen


def test_gm_phone_shows_a_letter_zooms_pauses_and_returns_the_tv_to_following(server, browser):
    phone, gm, sent, tvpage, tv = screens(browser, server)
    console = phone.locator('.screen-console')
    console.wait_for()
    assert console.get_by_role('status').text_content() == 'Suit la table'
    assert touch_targets_ok(phone, '.screen-console button, .screen-console select, .screen-console input')
    assert 'privée' in console.get_by_role('combobox').first.inner_text()
    # Rien n'est choisi d'office : une pause sans choix laisse l'écran sombre, jamais la lettre privée.
    console.get_by_role('button', name='Mettre en pause', exact=True).click()
    for _ in range(40):
        if sent:
            break
        phone.wait_for_timeout(50)
    assert sent.pop() | {'operation_id': None} == {'operation_id': None, 'method': 'PUT', 'expected_version': 5, 'mode': 'pause',
                                                   'content': None, 'zoom': None}
    console.get_by_role('combobox').first.select_option(LETTER)
    console.get_by_label('Légende (facultatif)').fill('La lettre du baron')
    console.get_by_role('button', name='Montrer à l’écran').click()
    phone.wait_for_function('true')
    for _ in range(40):
        if sent:
            break
        phone.wait_for_timeout(50)
    body = sent[-1]
    assert body['method'] == 'PUT' and body['expected_version'] == 5
    assert body['mode'] == 'show' and body['zoom'] is None
    assert body['content'] == {'kind': 'document', 'asset_ref': LETTER, 'title': 'La lettre du baron'}
    screen = relay(tv, body, 1, "document.querySelector('.tv-shown.kind-document img')")
    tvpage.get_by_text('La lettre du baron').wait_for()
    assert 'view=tv' in tvpage.locator('.tv-shown img').get_attribute('src')
    tv.shot('screen-tv-letter-1920')

    # Le téléphone voit l'état relayé, puis le MJ touche l'aperçu pour zoomer sur un coin de la lettre.
    gm.push('state.updated', {'state': state('exploration', gm=True) | {'screen': screen}, 'version': 6,
                              'change': {'type': 'screen.set'}}, 4)
    console.get_by_role('status').filter(has_text='Image imposée').wait_for()
    console.get_by_role('button', name='×3').click()
    preview = console.locator('.screen-preview')
    preview.scroll_into_view_if_needed()
    phone.wait_for_timeout(200)
    box = preview.bounding_box()
    # Le toucher arrive au pixel entier : on vise le pixel du quart gauche, trois quarts bas, moins une demi-case pour que l'arrondi de l'écran tombe sur 25 % / 75 %.
    preview.click(position={'x': round(box['x'] + box['width'] * .25) - box['x'], 'y': round(box['y'] + box['height'] * .75) - box['y'] + (-0.5)})
    phone.wait_for_timeout(200)
    body = sent[-1]
    assert body['mode'] == 'show' and body['content']['asset_ref'] == LETTER
    assert body['zoom'] == {'x': .25, 'y': .75, 'scale': 3}
    screen = relay(tv, body, 2, "document.querySelector('.tv-shown .tv-zoom')?.style.transform === 'scale(3)'")
    zoomed = tvpage.locator('.tv-shown .tv-zoom')
    assert zoomed.evaluate('n => n.style.transformOrigin') == '25% 75%'
    gm.shot('screen-phone-zoom-390')

    # Pause sur une image d'ambiance (la taverne, publique), puis retour au suivi.
    console.get_by_role('combobox').first.select_option(TAVERN)
    console.get_by_role('button', name='Mettre en pause (avec l’image choisie)').click()
    phone.wait_for_timeout(200)
    body = sent[-1]
    assert body['mode'] == 'pause' and body['content']['asset_ref'] == TAVERN and body['zoom'] is None
    screen = relay(tv, body, 3, "document.querySelector('.tv-pause img')")
    tvpage.get_by_text('Pause', exact=True).wait_for()
    assert tvpage.locator('rpg-battlemap').count() == 0
    tv.shot('screen-tv-pause-1920')

    gm.push('state.updated', {'state': state('exploration', gm=True) | {'screen': screen}, 'version': 8,
                              'change': {'type': 'screen.set'}}, 5)
    console.get_by_role('status').filter(has_text='En pause').wait_for()
    console.get_by_role('button', name='Revenir au suivi').click()
    phone.wait_for_timeout(200)
    body = sent[-1]
    assert body['mode'] == 'follow' and body['content'] is None and body['zoom'] is None
    relay(tv, body, 4, "document.querySelector('.tv-stage[data-screen=follow] rpg-battlemap')")
    assert not gm.errors and not tv.errors


def test_the_tv_switches_with_the_table_mode(server, browser):
    """ES-7 : la télé suit seule la bascule de mode, en moins d'une seconde, sans geste du MJ."""
    phone, gm, sent, tvpage, tv = screens(browser, server)
    # Régime établi : chaque vue a déjà été montée une fois. Le tout premier rendu du combat (plateau, initiative) prend
    # de 0,3 à 1,6 s de CPU sur le NAS chargé ; il précède ce lot et ne dépend pas de l'écran salle.
    for seq, mode in enumerate(('combat', 'narration', 'exploration'), 4):
        tv.push('state.updated', {'state': state(mode), 'version': seq + 2, 'change': {'type': 'mode.set', 'mode': mode}}, seq)
        tvpage.locator(f'.tv-stage .tv-{mode}').wait_for()
    for seq, mode in enumerate(('combat', 'narration', 'exploration'), 7):
        took = shown_within(tv, lambda: tv.push('state.updated', {'state': state(mode), 'version': seq + 2,
            'change': {'type': 'mode.set', 'mode': mode}}, seq), f"document.querySelector('.tv-stage .tv-{mode}')")
        assert took < 1000, (mode, took)
    assert not sent
