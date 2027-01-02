"""Pupitre d'ambiance, lots 1 et 3, dans Chromium (CDC §13) : fondus, ducking, trois curseurs, joueur à distance, pupitre.

Même harnais scripté que test_modes_browser.py (bundle construit, API et WebSocket scriptés). La lecture des éléments
audio est simulée ; les gains Web Audio du mixeur (`window.rpgAmbiance.probe()`) sont les vrais. Le serveur (ambiance,
verrou, droits par rôle) est couvert par test_ambiance.py.
"""
import json

import pytest

from tests.test_modes_browser import back_to_table, open_tool, ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_voice_browser import Voice, wav

STUBS = '''
window.__played = []; window.__spoken = [];
window.SpeechSynthesisUtterance = function (text) { this.text = text; };
Object.defineProperty(window, 'speechSynthesis', {configurable: true, value: {
  speak(u) { window.__spoken.push(u.text); setTimeout(() => u.onend && u.onend(), 600); }, cancel() {} }});
HTMLMediaElement.prototype.play = function () {
  window.__played.push({src: this.src, volume: this.volume});
  // Une voix dure 600 ms ; une musique ou un bruitage ne finit pas pendant le test.
  if (this.src.startsWith('blob:')) setTimeout(() => this.onended && this.onended(), 600);
  setTimeout(() => this.dispatchEvent(new Event('playing')), 10);
  return Promise.resolve(); };
HTMLMediaElement.prototype.pause = function () {};
'''

LIBRARY = {'ambiances': [], 'styles': [], 'items': [
    {'id': 'track/teller-of-the-tales', 'kind': 'music', 'ambiances': ['narration', 'calme'], 'style': 'medieval',
     'title': 'Teller of the Tales', 'author': 'Kevin MacLeod', 'license': 'CC-BY-4.0',
     'attribution': {'fr': '« Teller of the Tales », Kevin MacLeod (incompetech.com), CC BY 4.0', 'en': 'x'}},
    {'id': 'track/heroic-age', 'kind': 'music', 'ambiances': ['combat', 'victoire'], 'style': 'epique', 'title': 'Heroic Age',
     'author': 'Kevin MacLeod', 'license': 'CC-BY-4.0', 'attribution': {'fr': '« Heroic Age », Kevin MacLeod', 'en': 'x'}},
    {'id': 'track/sword-against-sword', 'kind': 'sfx', 'ambiances': ['combat'], 'style': 'medieval', 'title': 'Épées',
     'author': 'Fenodyrie', 'license': 'CC0-1.0', 'attribution': {'fr': 'Fenodyrie, CC0', 'en': 'x'}}]}


def ambiance(**values):
    return {'ambiance': 'narration', 'track': None, 'manual': False, 'music': 'playing', 'locked': False,
            'tv': {'music': 70, 'sfx': 80, 'voice': 100}} | values


def library(page, down=False, catalog=LIBRARY, sources=None):
    def route(route):
        url = route.request.url.split('?')[0]
        if url.endswith('/ambiance/library'):
            if down:
                return route.fulfill(status=503, content_type='application/json', body='{"error":{"code":"service_unavailable"}}')
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(catalog))
        if url.endswith('/ambiance/source'):
            return route.fulfill(status=200, content_type='application/json', body='{"source":"library","status":"ok"}')
        if url.endswith('/ambiance/sources'):
            body = sources or {'sources': [{'id': 'library', 'available': True}], 'players': []}
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(body))
        route.fulfill(status=200, content_type='audio/mpeg', body=wav())
    page.route('**/ambiance/**', route)


def probe(page):
    return page.evaluate('window.rpgAmbiance.probe()')


def wait(page, expression, timeout=5000):
    page.wait_for_function(expression, timeout=timeout)


def updated(table, snapshot, seq):
    table.push('state.updated', {'state': snapshot, 'version': snapshot['version'], 'change': {'type': 'ambiance.audio'}}, seq)


def test_a_voice_already_speaking_ducks_the_music_as_soon_as_the_sound_is_enabled(server, browser):
    """CV-5, PA-7 : le salon active son son alors qu'un joueur parle déjà dans le chat vocal : la musique entre baissée,
    puis remonte quand il se tait (trouvé par la recette du chat vocal, YVE-439)."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    Table(page, 'gm', GM, state() | {'ambiance': ambiance()}, voice_enabled=True)
    library(page)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    enable = page.get_by_role('button', name='Activer le son et la voix')
    enable.wait_for()
    page.evaluate('window.rpgAmbiance.voiceStart()')  # le chat vocal entend quelqu'un, son encore coupé
    enable.click()
    wait(page, 'window.rpgAmbiance.probe().gains.duck < 0.27', timeout=1000)
    page.evaluate('window.rpgAmbiance.voiceEnd()')
    wait(page, 'window.rpgAmbiance.probe().gains.duck > 0.9', timeout=3000)
    page.close()


def test_tv_plays_the_server_ambiance_with_fades_ducking_and_its_sliders(server, browser):
    """§13 : narration → combat en fondu ; la musique baisse dès qu'une voix parle (< 200 ms) et remonte ; les trois
    curseurs de la TV agissent séparément ; un bruitage du MJ est joué une fois."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    first = state() | {'ambiance': ambiance()}
    table = Table(page, 'gm', GM, first, voice_enabled=True)
    Voice(page, {'event-5': [('Le vent se lève.', 200)], 'event-9': [('Le vent se lève.', 200)]})
    library(page)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son et la voix').click()
    wait(page, "(window.rpgAmbiance.probe().music || '').endsWith('/ambiance/tracks/teller-of-the-tales?view=tv')")
    page.locator('.credit', has_text='Teller of the Tales').wait_for()  # crédit CC BY exigé par l'auteur
    assert probe(page)['state'] == 'running'
    wait(page, 'window.rpgAmbiance.probe().gains.track > 0.95', timeout=6000)
    # PA-1, PA-3 : le MJ passe en combat ; la musique de combat entre en fondu, jamais d'un coup.
    combat = dict(first, version=6, mode='combat', ambiance=ambiance(ambiance='combat'))
    updated(table, combat, 4)
    wait(page, "window.rpgAmbiance.probe().music.includes('heroic-age')")
    entering = probe(page)['gains']['track']
    assert entering < 0.5, entering
    page.wait_for_timeout(1500)
    assert 0.2 < probe(page)['gains']['track'] < 0.95
    wait(page, 'window.rpgAmbiance.probe().gains.track > 0.95', timeout=4000)
    assert probe(page)['gains']['duck'] == pytest.approx(1, abs=0.01)
    # PA-7 : une voix commence, la musique baisse en moins de 200 ms ; elle remonte après la fin de la voix.
    table.push('narration.published', {'text': 'Le vent se lève.'}, 5)
    wait(page, 'window.rpgAmbiance.probe().ducking.voices === 1')
    wait(page, 'window.rpgAmbiance.probe().gains.duck < 0.3', timeout=1000)
    elapsed = page.evaluate('performance.now() - window.rpgAmbiance.probe().ducking.started')
    assert elapsed < 200, elapsed
    wait(page, 'window.rpgAmbiance.probe().ducking.voices === 0', timeout=3000)
    wait(page, 'window.rpgAmbiance.probe().gains.duck > 0.9', timeout=3000)
    voice = [p for p in page.evaluate('window.__played') if p['src'].startswith('blob:')]
    assert voice and voice[0]['volume'] == 1
    # PA-5, PA-6 : le MJ règle les curseurs de la TV ; chacun n'agit que sur son bus.
    updated(table, dict(combat, version=7, ambiance=ambiance(ambiance='combat', tv={'music': 20, 'sfx': 80, 'voice': 40})), 6)
    wait(page, 'Math.abs(window.rpgAmbiance.probe().gains.music - 0.2) < 0.02')
    gains = probe(page)
    assert gains['gains']['sfx'] == pytest.approx(0.8, abs=0.02) and gains['levels'] == {'music': 20, 'sfx': 80, 'voice': 40}
    table.push('narration.published', {'text': 'Le vent se lève.'}, 9)  # même plan de voix scripté
    wait(page, "window.__played.filter(p => p.src.startsWith('blob:')).length === 2")
    assert [p for p in page.evaluate('window.__played') if p['src'].startswith('blob:')][1]['volume'] == pytest.approx(0.4)
    # PA-8 : un bruitage du MJ (éphémère) est joué une fois.
    table.socket.send(json.dumps({'v': 1, 'type': 'ambiance.sfx', 'event_id': 'sfx-1', 'created_at': '2026-12-03T10:00:00Z',
                                  'payload': {'track': 'track/sword-against-sword'}}))
    wait(page, "window.__played.filter(p => p.src.endsWith('/ambiance/tracks/sword-against-sword?view=tv')).length === 1")
    # Musique coupée au pupitre : fondu de sortie, plus de musique.
    updated(table, dict(combat, version=8, ambiance=ambiance(ambiance='combat', music='stopped')), 7)
    wait(page, 'window.rpgAmbiance.probe().music === null')
    assert page.locator('.ambiance-console').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_remote_player_sliders_stay_on_the_device_and_never_reach_the_tv(server, browser):
    """PA-6 : un joueur à distance active le son et baisse sa musique ; aucune commande ne part vers la table."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.add_init_script(STUBS)
    table = Table(page, 'player', ALICE, state() | {'ambiance': ambiance(tv={'music': 90, 'sfx': 90, 'voice': 90})})
    library(page)
    page.goto(f'{server}/sessions/{SESSION}')
    sound = page.get_by_label('Ambiance sur cet appareil (jeu à distance)')
    assert page.locator('.ambiance-console').count() == 0  # pas de pupitre pour un joueur
    sound.check()
    wait(page, "(window.rpgAmbiance.probe().music || '').endsWith('/ambiance/tracks/teller-of-the-tales')")
    assert probe(page)['levels'] == {'music': 70, 'sfx': 80, 'voice': 100}  # curseurs de l'appareil, pas ceux de la TV
    page.get_by_label('Musique (Cet appareil)').fill('30')
    wait(page, 'window.rpgAmbiance.probe().levels.music === 30')
    levels = probe(page)['levels']
    assert levels == {'music': 30, 'sfx': 80, 'voice': 100}
    wait(page, 'Math.abs(window.rpgAmbiance.probe().gains.music - 0.3) < 0.02')
    assert probe(page)['gains']['sfx'] == pytest.approx(0.8, abs=0.02)
    stored = json.loads(page.evaluate(f"localStorage.getItem('rpg-table:ambiance:{SESSION}')"))
    assert stored == {'enabled': True, 'levels': {'music': 30, 'sfx': 80, 'voice': 100}}
    assert not [c for c in table.sent if c['type'].startswith('ambiance.')]
    # Rechargée, la page garde les réglages de cet appareil.
    page.reload()
    wait(page, 'window.rpgAmbiance.probe().levels.music === 30')
    # Le navigateur exige un nouveau geste : l'écran le demande au lieu de rester muet sans le dire.
    page.get_by_role('button', name='▶ Activer le son').click()
    wait(page, 'window.rpgAmbiance.probe().primed === true')
    page.get_by_role('button', name='▶ Activer le son').wait_for(state='detached')
    assert not table.errors, table.errors
    page.close()


def test_gm_console_drives_the_ambiance_and_the_tv_sliders(server, browser):
    """PA-8, PA-9 : choisir une ambiance, verrouiller, couper la musique, bruitage, curseurs de la TV."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(gm=True) | {'ambiance': ambiance()})
    library(page)
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Pupitre d’ambiance et musique')  # YVE-554 : ☰ Outils
    console = page.locator('.ambiance-console')
    console.get_by_role('button', name='♪ Taverne animée').click()
    assert table.command('ambiance.audio')['payload'] | {'operation_id': None} == {
        'operation_id': None, 'expected_version': 5, 'ambiance': 'taverne'}
    console.get_by_role('button', name='Verrouiller l’ambiance').click()
    assert table.command('ambiance.audio')['payload']['locked'] is True
    console.get_by_role('button', name='Couper la musique').click()
    assert table.command('ambiance.audio')['payload']['music'] == 'stopped'
    console.get_by_role('button', name='🔊 Épées').click()
    assert table.command('ambiance.sfx')['payload']['track'] == 'track/sword-against-sword'
    console.get_by_label('Musique (Télé)').fill('25')
    page.wait_for_timeout(400)
    assert table.command('ambiance.audio')['payload']['tv'] == {'music': 25, 'sfx': 80, 'voice': 100}
    # L'état verrouillé revient du serveur : le pupitre le montre et propose de libérer.
    updated(table, state(gm=True, version=6) | {'ambiance': ambiance(ambiance='taverne', manual=True, locked=True)}, 4)
    console.get_by_text('🔒 verrouillée').wait_for()
    console.get_by_role('button', name='Libérer l’ambiance').wait_for()
    # La GM tablet ne joue pas le son : c'est la TV qui l'entend.
    assert probe(page)['music'] is None
    assert not table.errors, table.errors
    page.close()


def test_sound_outage_never_blocks_the_screen(server, browser):
    """Robustesse : bibliothèque indisponible → pas de musique, la TV et la partie continuent."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS + 'window.AudioContext = undefined;')
    table = Table(page, 'gm', GM, state() | {'ambiance': ambiance()})
    library(page, down=True)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    table.push('narration.published', {'text': 'La partie continue.'}, 4)
    page.locator('.subtitle', has_text='La partie continue.').wait_for()
    assert probe(page)['music'] is None
    assert not table.errors, table.errors
    page.close()


STAGE = {'version': 1, 'scene': {'id': 'scene/dock', 'title': 'Le quai'}, 'image': None,
         'music': {'element_id': 'prepared/dock-music', 'url': 'scenes/files/dock-music/0',
                   'license': {'source': 'freesound', 'license': 'CC0', 'attribution': 'Port dans la brume, X'}}}


def stage(page, held=None):
    """`held` : liste où garder la réponse de la scène diffusée, rendue plus tard par le test (scène lente à venir)."""
    def route(route):
        if route.request.url.split('?')[0].endswith('/scenes/stage'):
            if held is not None:
                return held.append(route)
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(STAGE))
        route.fulfill(status=200, content_type='audio/mpeg', body=wav())
    page.route('**/scenes/**', route)


def test_tv_plays_the_prepared_scene_then_the_combat_music_then_leaves_the_scene_music(server, browser):
    """Lot 2 (PA-1, PA-2) : la scène lancée joue sa musique préparée ; le combat prend le relais en fondu ; après le
    combat, l'ambiance d'exploration ne revient jamais à la musique de la scène."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    first = state() | {'ambiance': ambiance(ambiance='calme', scene_id='scene/dock')}
    table = Table(page, 'gm', GM, first)
    library(page)
    held = []
    stage(page, held)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    # La scène diffusée arrive après l'état : l'écran l'attend, sans jouer un instant la musique « calme » de la bibliothèque.
    for _ in range(50):
        if held:
            break
        page.wait_for_timeout(50)
    page.wait_for_timeout(500)
    assert probe(page)['music'] is None
    for route in held:
        route.fulfill(status=200, content_type='application/json', body=json.dumps(STAGE))
    wait(page, "(window.rpgAmbiance.probe().music || '').includes('/scenes/files/dock-music/0')")
    assert not [p for p in page.evaluate('window.__played') if 'teller-of-the-tales' in p['src']]
    page.locator('.credit', has_text='Port dans la brume').wait_for()
    wait(page, 'window.rpgAmbiance.probe().gains.track > 0.95', timeout=6000)
    combat = dict(first, version=6, mode='combat', phase='combat', ambiance=ambiance(ambiance='combat'))
    updated(table, combat, 4)
    wait(page, "window.rpgAmbiance.probe().music.includes('heroic-age')")
    assert probe(page)['gains']['track'] < 0.5  # fondu, jamais une coupure sèche (PA-3)
    updated(table, dict(combat, version=7, phase='narrative', ambiance=ambiance(ambiance='exploration')), 5)
    wait(page, "!(window.rpgAmbiance.probe().music || '').includes('heroic-age')")
    assert 'scenes/files' not in (probe(page)['music'] or '')
    assert not table.errors, table.errors
    page.close()


def test_the_human_gm_applies_the_ambiance_suggested_by_the_ai_gm(server, browser):
    """Tests par rôle : devant un MJ humain, le MJ IA suggère (consultation « scène ») ; rien n'est appliqué sans le MJ."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(gm=True) | {'ambiance': ambiance()}, agents_ready=True)
    library(page)

    def consult(route):
        url = route.request.url.split('?')[0]
        if url.endswith('/consult/scene'):
            return route.fulfill(status=202, content_type='application/json', body=json.dumps({'action_id': 'action/a1'}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'status': 'completed', 'result': {
            'kind': 'scene', 'applied': False, 'visibility': 'gm',
            'suggestion': {'ambiance': 'Brume épaisse, cordages qui grincent.', 'gm_tip': 'Laissez planer le doute.',
                           'image_worthy': False, 'image_prompt': None, 'music': 'tension'}}}))
    page.route('**/consult/scene', consult)
    page.route('**/actions/a1', consult)
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Demander conseil')  # YVE-554 : ☰ Outils
    page.get_by_label('Conseil privé').select_option('scene')
    page.get_by_label('Votre question').fill('Comment rendre le quai inquiétant ?')
    page.get_by_role('button', name='Demander', exact=True).click()
    back_to_table(page)  # la réponse est une carte du conseil, à droite de l'écran
    page.get_by_text('Ambiance suggérée : ♪ Tension').wait_for()
    assert not [c for c in table.sent if c['type'] == 'ambiance.audio']  # suggestion seulement
    page.get_by_role('button', name='Appliquer l’ambiance suggérée').click()
    assert table.command('ambiance.audio')['payload'] | {'operation_id': None} == {
        'operation_id': None, 'expected_version': 5, 'ambiance': 'tension'}
    page.get_by_role('button', name='Appliquer l’ambiance suggérée').wait_for(state='detached')
    assert not table.errors, table.errors
    page.close()


def test_stopping_the_music_is_never_held_by_a_missing_scene(server, browser):
    """PA-8 : la scène diffusée ne vient pas (panne) ; la musique coupée au pupitre se coupe quand même."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    first = state() | {'ambiance': ambiance(ambiance='calme')}
    table = Table(page, 'gm', GM, first)
    library(page)
    stage(page, held=[])  # jamais rendue
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    wait(page, "(window.rpgAmbiance.probe().music || '').includes('teller-of-the-tales')")
    updated(table, dict(first, version=6, ambiance=ambiance(ambiance='calme', scene_id='scene/dock')), 4)
    page.wait_for_timeout(300)
    updated(table, dict(first, version=7, ambiance=ambiance(ambiance='calme', scene_id='scene/dock', music='stopped')), 5)
    wait(page, 'window.rpgAmbiance.probe().music === null')
    assert not table.errors, table.errors
    page.close()


STYLED = LIBRARY | {'default_style': 'medieval', 'items': [*LIBRARY['items'], {
    'id': 'track/final-battle', 'kind': 'music', 'ambiances': ['combat'], 'style': 'sombre', 'title': 'Final Battle',
    'author': 'Kevin MacLeod', 'license': 'CC-BY-4.0', 'attribution': {'fr': '« Final Battle », Kevin MacLeod', 'en': 'x'}}]}


def source_event(table, source, status):
    table.socket.send(json.dumps({'v': 1, 'type': 'ambiance.source', 'event_id': f'source-{status}',
                                  'created_at': '2026-12-14T10:00:00Z', 'payload': {'source': source, 'status': status}}))


def test_tv_follows_the_universe_style_and_leaves_the_music_to_music_assistant(server, browser):
    """Lot 4 : la TV joue la musique de combat du style de l'univers (PA-4) ; quand Music Assistant joue dans la pièce
    de l'hôte, la TV se tait ; quand il ne répond plus, elle reprend la bibliothèque (repli)."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    first = state() | {'mode': 'combat', 'ambiance': ambiance(ambiance='combat', style='sombre')}
    table = Table(page, 'gm', GM, first)
    library(page, catalog=STYLED)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    wait(page, "(window.rpgAmbiance.probe().music || '').endsWith('/ambiance/tracks/final-battle?view=tv')")
    # Style sans musique de narration : la musique du style par défaut de la bibliothèque.
    updated(table, dict(first, version=6, ambiance=ambiance(style='sombre')), 4)
    wait(page, "window.rpgAmbiance.probe().music.includes('teller-of-the-tales')")
    music = ambiance(style='sombre', source='music_assistant', player='media_player.salon')
    updated(table, dict(first, version=7, ambiance=music), 5)
    source_event(table, 'music_assistant', 'ok')
    wait(page, 'window.rpgAmbiance.probe().music === null')
    page.locator('.credit', has_text='Teller of the Tales').wait_for()  # crédit CC BY de la piste jouée sur l'enceinte
    source_event(table, 'music_assistant', 'unavailable')
    wait(page, "(window.rpgAmbiance.probe().music || '').includes('teller-of-the-tales')")
    assert not table.errors, table.errors
    page.close()


def test_only_the_host_console_offers_the_music_source(server, browser):
    """PA-11, PA-12 : l'hôte choisit Music Assistant et son enceinte ; Deezer n'est jamais proposé."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(gm=True) | {'ambiance': ambiance()})
    library(page, sources={'sources': [{'id': 'library', 'available': True}, {'id': 'music_assistant', 'available': True}],
                           'players': [{'id': 'media_player.salon', 'name': 'Salon', 'available': True}]})
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Pupitre d’ambiance et musique')  # YVE-554 : ☰ Outils
    select = page.locator('.ambiance-console').get_by_label('Source musicale')
    select.wait_for()
    assert 'Deezer' not in select.inner_text()
    select.select_option(label='Music Assistant · Salon')
    assert table.command('ambiance.audio')['payload'] | {'operation_id': None} == {
        'operation_id': None, 'expected_version': 5, 'source': 'music_assistant', 'player': 'media_player.salon'}
    assert not table.errors, table.errors
    page.close()


COUPS = [('track/sword-hits-the-body', 'hit', 'medieval'), ('track/sword-swing-whoosh', 'miss', 'medieval'),
         ('track/samurai-slash', 'critical', 'medieval'), ('track/healing-spell-chime', 'heal', 'medieval'),
         ('track/magic-spell', 'spell', 'medieval'), ('track/dark-hit', 'hit', 'sombre')]
COMBAT_LIBRARY = LIBRARY | {'default_style': 'medieval', 'items': LIBRARY['items'] + [
    {'id': ident, 'kind': 'sfx', 'ambiances': ['combat'], 'style': style, 'title': ident, 'author': 'x', 'license': 'CC0-1.0',
     'attribution': {'fr': 'x', 'en': 'x'}, 'cues': [cue]} for ident, cue, style in COUPS]}
HERO_ID, GOBLIN_ID = 'token/00000000-0000-4000-8000-000000000001', 'token/00000000-0000-4000-8000-000000000002'


def coup(table, ident, *families, **extra):
    """`fx.played` éphémère (sans `seq`), tel que la table l'envoie à un écran après une résolution."""
    cues = [{'family': f, 'target': GOBLIN_ID, 'start_ms': 0, 'duration_ms': 700} for f in families]
    table.socket.send(json.dumps({'v': 1, 'type': 'fx.played', 'event_id': ident, 'created_at': '2026-12-14T10:00:00Z',
                                  'payload': {'resolution_id': 'resolution/' + ident, 'cues': cues, **extra}}))


def coups(page):
    return [p['src'].split('/ambiance/tracks/')[1] for p in page.evaluate('window.__played') if '/ambiance/tracks/' in p['src']
            and 'teller' not in p['src'] and 'heroic' not in p['src']]


def test_tv_plays_one_library_sfx_per_resolved_hit_on_its_sfx_slider(server, browser):
    """§5.3 : « les coups ont leurs bruitages ». Chaque coup résolu (`fx.played`) joue une fois un bruitage de la
    bibliothèque de sa famille, sur le bus « bruitages » de la TV (curseur PA-5) ; rien au rejeu du MJ ; le style de
    l'univers choisit le bruitage quand la bibliothèque en a un."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    first = state(combat={'round': 1, 'active_token_id': HERO_ID, 'order': []}) | {
        'mode': 'combat', 'ambiance': ambiance(ambiance='combat', tv={'music': 70, 'sfx': 30, 'voice': 100})}
    table = Table(page, 'gm', GM, first)
    library(page, catalog=COMBAT_LIBRARY)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    wait(page, "(window.rpgAmbiance.probe().music || '').includes('heroic-age')")
    wait(page, 'Math.abs(window.rpgAmbiance.probe().gains.sfx - 0.3) < 0.02')  # curseur « bruitages » de la TV
    page.wait_for_timeout(1400)  # seuls les événements en direct jouent (useFreshEvents s'arme 1,2 s après la connexion)
    # Jet caché (EV-12) : un plan vidé n'est jamais envoyé (test_visual_effects_vision.py) ; vide, il ne joue rien.
    coup(table, 'fx-0')
    coup(table, 'fx-1', 'impact')
    wait(page, "window.__played.some(p => p.src.endsWith('/ambiance/tracks/sword-hits-the-body?view=tv'))")
    # Une flèche critique : trajet, coup critique et impact ; un seul bruitage, celui du critique.
    coup(table, 'fx-2', 'projectile', 'critical', 'impact')
    coup(table, 'fx-3', 'miss')
    coup(table, 'fx-4', 'healing')
    coup(table, 'fx-5', 'zone_burst')  # pas d'explosion dans cette bibliothèque : le bruitage du sort
    coup(table, 'fx-6', 'impact', replay=True)  # le MJ rejoue le dernier effet : l'image seulement
    # Le MJ IA applique ses effets sans passer par la résolution de la table : son coup a aussi son bruitage, sauf sur
    # une créature que cet écran ne voit pas (l'espion caché n'est pas dans ses jetons).
    table.push('agent.effect.applied', {'data': {'effect_id': 'effect/1', 'kind': 'damage', 'target': 'spy'}}, 4)
    table.push('agent.effect.applied', {'data': {'effect_id': 'effect/2', 'kind': 'damage', 'target': 'goblin'}}, 5)
    wait(page, "window.__played.filter(p => p.src.includes('sword-hits-the-body')).length >= 2")
    page.wait_for_timeout(600)
    assert coups(page) == ['sword-hits-the-body?view=tv', 'samurai-slash?view=tv', 'sword-swing-whoosh?view=tv',
                           'healing-spell-chime?view=tv', 'magic-spell?view=tv', 'sword-hits-the-body?view=tv']
    # L'univers est « sombre » : le coup porté prend le bruitage de son style.
    table.push('state.updated', {'state': first | {'version': 6, 'ambiance': first['ambiance'] | {'style': 'sombre'}},
                                 'version': 6, 'change': {'type': 'ambiance.style'}}, 6)
    page.wait_for_timeout(300)
    coup(table, 'fx-7', 'impact')
    wait(page, "window.__played.some(p => p.src.includes('dark-hit'))")
    assert probe(page)['gains']['sfx'] == pytest.approx(0.3, abs=0.02)
    assert not table.errors, table.errors
    page.close()


def test_remote_player_hears_the_hit_after_the_dice_and_only_with_the_device_sound(server, browser):
    """§5.3 chez un joueur à distance qui a activé le son : le bruitage suit les dés (EV-6, jamais avant), une fois ;
    sans le son de l'appareil, rien."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.add_init_script(STUBS)
    table = Table(page, 'player', ALICE, state() | {'ambiance': ambiance(ambiance='combat')})
    library(page, catalog=COMBAT_LIBRARY)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_label('Ambiance sur cet appareil (jeu à distance)').check()
    wait(page, "(window.rpgAmbiance.probe().music || '').includes('heroic-age')")
    page.wait_for_timeout(1400)  # seuls les événements en direct jouent
    table.push('roll.result', {'expression': '1d20+5', 'total': 19, 'terms': [{'sides': 20}], 'actor_sub': ALICE,
                               'reason': 'Attaque'}, 4)
    coup(table, 'fx-1', 'impact')
    page.wait_for_timeout(400)
    assert coups(page) == []  # les dés roulent encore : le coup ne dit pas son résultat avant eux
    wait(page, "window.__played.some(p => p.src.endsWith('/ambiance/tracks/sword-hits-the-body'))", timeout=8000)
    page.wait_for_timeout(500)
    assert coups(page) == ['sword-hits-the-body']
    page.get_by_label('Ambiance sur cet appareil (jeu à distance)').uncheck()
    coup(table, 'fx-2', 'impact')
    page.wait_for_timeout(1500)
    assert coups(page) == ['sword-hits-the-body']
    assert not table.errors, table.errors
    page.close()


UNIVERSE = {'items': [{'id': 'music/0123456789ab', 'title': 'Chant elfique — version 2', 'status': 'kept', 'duration_seconds': 150},
                      {'id': 'music/abcdefabcdef', 'title': 'Taverne — version 1', 'status': 'to_review', 'duration_seconds': 140}]}


def test_the_console_offers_the_universe_music_and_the_tv_plays_it(server, browser):
    """Musique générée, lot 2 (MG-4, MG-10) : le pupitre propose les morceaux de l'univers à côté de la bibliothèque libre,
    « à écouter » marqué ; la TV joue le morceau choisi, relayé par la table, avec un crédit sans titre ni scène."""
    page = browser.new_page(viewport={'width': 1280, 'height': 900})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(gm=True) | {'ambiance': ambiance()})
    library(page)
    page.route('**/ambiance/universe-music', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                         body=json.dumps(UNIVERSE)))
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Pupitre d’ambiance et musique')  # YVE-554 : ☰ Outils
    console = page.locator('.ambiance-console')
    piste = console.get_by_label('Piste')
    piste.locator('option', has_text='Taverne — version 1 · à écouter').wait_for(state='attached')
    assert piste.locator('optgroup').evaluate_all('groups => groups.map(g => g.label)') == ['Musique de l’univers', 'Bibliothèque libre']
    console.get_by_text('« À écouter » : morceau généré pas encore validé dans le Studio, jouable quand même.').wait_for()
    piste.select_option('music/0123456789ab')
    assert table.command('ambiance.audio')['payload']['track'] == 'music/0123456789ab'
    updated(table, state(gm=True, version=6) | {'ambiance': ambiance(track='music/0123456789ab', manual=True)}, 4)
    console.get_by_text('♪ Chant elfique — version 2').wait_for()
    assert not table.errors, table.errors
    page.close()
    # La TV : jamais la liste du MJ, seulement le morceau en cours.
    tv = browser.new_page(viewport={'width': 1920, 'height': 1080})
    tv.add_init_script(STUBS)
    screen = Table(tv, 'gm', GM, state() | {'ambiance': ambiance(track='music/0123456789ab', manual=True)})
    library(tv)
    asked = []
    tv.on('request', lambda request: asked.append(request.url))
    tv.goto(f'{server}/sessions/{SESSION}/tv')
    tv.get_by_role('button', name='Activer le son').click()
    wait(tv, "(window.rpgAmbiance.probe().music || '').includes('/ambiance/universe-music/0123456789ab?view=tv')")
    tv.locator('.credit', has_text='Musique de l’univers').wait_for()
    assert not [url for url in asked if url.split('?')[0].endswith('/ambiance/universe-music')]
    assert not screen.errors, screen.errors
    tv.close()
