"""Lot 5 browser proof: GM voice sentence by sentence with browser fallback, private whispers, host console.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket). Audio playback and
the browser voice are observed through stubs; server-side routing is covered by test_voice_private.py.
"""
import io
import json
import math
import struct
import wave

import pytest

from tests.test_modes_browser import back_to_table, open_tool, back_to_story, open_entry, ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

STUBS = '''
window.__spoken = []; window.__played = [];
window.SpeechSynthesisUtterance = function (text) { this.text = text; };
Object.defineProperty(window, 'speechSynthesis', {configurable: true, value: {
  speak(u) { window.__spoken.push(u.text); setTimeout(() => u.onend && u.onend(), 20); }, cancel() {} }});
HTMLMediaElement.prototype.play = function () {
  if (this.src.startsWith('data:')) return Promise.resolve();  // déblocage muet du mixeur d'ambiance
  window.__played.push(this.src); setTimeout(() => this.onended && this.onended(), 20); return Promise.resolve(); };
'''


def wav():
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(22050)
        audio.writeframes(b''.join(struct.pack('<h', int(500 * math.sin(n / 5))) for n in range(2000)))
    return output.getvalue()


class Voice:
    """Scripted table voice routes: sentence plans and per-sentence audio (status per sentence)."""
    def __init__(self, page, plans):
        self.requests, self.plans, self.declared = [], plans, []

        def route(route):
            request = route.request
            path = request.url.split('/api/v1/sessions/' + SESSION)[1]
            if path.startswith('/private-audio'):
                if request.method == 'PUT':
                    self.declared.append(json.loads(request.post_data)['enabled'])
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({'subjects': []}))
            self.requests.append((path, request.headers.get('x-voice-consent')))
            parts = path.split('?')[0].split('/')[2:]
            event, plan = parts[0], self.plans.get(parts[0])
            if plan is None or plan == 503:
                return route.fulfill(status=503 if plan == 503 else 404, content_type='application/json',
                    body=json.dumps({'error': {'code': 'voice_unavailable' if plan == 503 else 'not_found'}}))
            if len(parts) == 1:
                return route.fulfill(status=200, content_type='application/json',
                    body=json.dumps({'event_id': event, 'audience': 'public', 'sentences': [s for s, _ in plan]}))
            status = plan[int(parts[1])][1]
            if status == 200:
                return route.fulfill(status=200, content_type='audio/wav', body=wav())
            route.fulfill(status=status, content_type='application/json', body=json.dumps({'error': {'code': 'voice_unavailable'}}))
        page.route('**/voice/**', route)
        page.route('**/private-audio', route)

    def audio(self):
        return [path for path, _ in self.requests if path.count('/') == 3]


def wait(page, expression):
    page.wait_for_function(expression, timeout=5000)


def test_tv_reads_gm_lines_with_piper_then_browser_fallback(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=True)
    voice = Voice(page, {'event-4': [('Avant le son.', 200)], 'event-5': [('La porte grince.', 200), ('Un souffle glacé passe.', 503)],
                         'event-6': 503})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    # Nothing is voiced before the local consent ("Activer le son et la voix").
    table.push('narration.published', {'text': 'Avant le son.'}, 4)
    page.locator('.subtitle', has_text='Avant le son.').wait_for()
    page.get_by_role('button', name='Activer le son et la voix').click()
    text = 'La porte grince. Un souffle glacé passe.'
    table.push('narration.published', {'text': text}, 5)
    # VOX-3: the subtitle is on screen at once; the first sentence comes from Piper, the failed one from the browser.
    page.locator('.subtitle', has_text='souffle glacé').wait_for()
    wait(page, 'window.__spoken.length === 1')
    assert page.evaluate('window.__played.length') == 1
    assert page.evaluate('window.__spoken') == ['Un souffle glacé passe.']
    assert voice.audio() == ['/voice/event-5/0?view=tv', '/voice/event-5/1?view=tv']
    assert all(consent == 'true' for path, consent in voice.requests if path.count('/') == 3)
    page.get_by_text('Voix du navigateur (secours)').wait_for()
    # VOX-2: rpg-media unreachable even for the plan → the whole line in the browser voice, sentence by sentence.
    table.push('agent.narration', {'data': {'text': 'Le dragon ouvre un œil. Il vous a vus !'}}, 6)
    wait(page, 'window.__spoken.length === 3')
    assert page.evaluate('window.__spoken').count('Il vous a vus !') == 1
    assert all('event-4' not in path for path, _ in voice.requests)
    assert not table.errors, table.errors
    page.close()


def test_tv_stays_silent_when_the_session_voice_is_off(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=False)
    voice = Voice(page, {'event-4': [('Silence.', 200)]})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son').click()
    table.push('narration.published', {'text': 'Silence.'}, 4)
    page.locator('.subtitle', has_text='Silence.').wait_for()
    page.wait_for_timeout(300)
    assert voice.requests == [] and page.evaluate('window.__spoken') == []
    page.close()


def test_player_declares_private_audio_and_hears_only_whispers(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.add_init_script(STUBS)
    table = Table(page, 'player', ALICE, state(), voice_enabled=True)
    voice = Voice(page, {'event-4': [('Ne te retourne pas.', 200)], 'event-6': [('Encore toi.', 200)]})
    page.goto(f'{server}/sessions/{SESSION}')
    # COM-5: asked once when joining. YVE-552 : une carte du récit ; le réglage est ensuite dans ☰ Réglages.
    page.get_by_text('Avez-vous un audio privé ?').wait_for()
    table.shot('player-private-audio-ask-390')
    page.get_by_role('button', name='Oui, j’ai un audio privé').click()
    page.get_by_role('region', name='Audio privé').wait_for(state='detached')
    open_entry(page, 'Réglages')
    private = page.get_by_role('checkbox', name='Audio privé', exact=False)
    assert private.is_checked()
    wait(page, 'true')
    assert voice.declared and voice.declared[-1] is True
    table.shot('player-private-audio-setting-390')
    back_to_story(page)
    open_entry(page, 'Ma fiche')
    table.push('chat.message', {'actor_sub': GM, 'text': 'Ne te retourne pas.', 'to': ALICE, 'operation_id': 'x'}, 4)
    # COM-3: violet banner outside the story screen; COM-4: read in the player's ear.
    banner = page.locator('.whisper-banner')
    banner.wait_for()
    assert 'Visible par toi seul' in banner.inner_text()
    table.shot('player-whisper-banner-390')
    wait(page, 'window.__played.length === 1')
    assert voice.audio() == ['/voice/event-4/0']
    # A public GM line is for the TV, never voiced on a phone.
    table.push('chat.message', {'actor_sub': GM, 'text': 'Tout le monde entend ça.', 'operation_id': 'y'}, 5)
    page.wait_for_timeout(300)
    assert all('event-5' not in path for path, _ in voice.requests)
    banner.click()
    whisper = page.locator('.event.private', has_text='Ne te retourne pas.')
    assert '🔒 Message privé du MJ · Visible par toi seul' in whisper.inner_text()
    table.shot('player-whisper-feed-390')
    # COM-6: answer privately in one tap.
    whisper.get_by_role('button', name='Répondre en privé').click()
    assert page.get_by_role('button', name='Au MJ seulement').get_attribute('aria-pressed') == 'true'
    page.get_by_role('textbox', name='Que fais-tu ?').fill('Compris.')
    page.locator('.composer button.primary').click()
    assert table.command('chat.send')['payload'] | {'operation_id': None} == {'operation_id': None, 'text': 'Compris.', 'channel': 'adventure', 'to': 'gm'}
    # Without a private audio, whispers stay text only.
    open_entry(page, 'Réglages')
    private.uncheck()
    back_to_story(page)
    table.push('chat.message', {'actor_sub': 'service/gm-agents', 'text': 'Encore toi.', 'to': ALICE, 'operation_id': 'z'}, 6)
    page.locator('.event.private', has_text='Encore toi.').wait_for()
    assert 'du MJ IA' in page.locator('.event.private', has_text='Encore toi.').inner_text()
    page.wait_for_timeout(300)
    assert voice.audio() == ['/voice/event-4/0'] and voice.declared[-1] is False
    assert not table.errors, table.errors
    page.close()


def test_host_console_is_the_gm_view_read_only_with_retry_and_forced_mode(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state(gm=True), gm_type='ai', agents_ready=False, agents_pending=True)
    posted = []
    page.route('**/prepare', lambda route: (posted.append(route.request.url), route.fulfill(
        status=200, content_type='application/json', body='{}')))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    # H-2: same omniscient content (GM notes, hidden elements), no editing tools.
    open_tool(page, 'Scénario')  # YVE-554 : ☰ Outils
    page.get_by_text('Le nécromancien attend au fond.').wait_for()
    assert page.locator('textarea').count() == 0 and page.locator('.quickbar').count() == 0
    assert page.get_by_role('button', name='Publier la narration').count() == 0
    back_to_table(page)
    assert page.get_by_role('form', name='Raconter').count() == 0
    open_tool(page, 'Console de l’hôte et MJ IA')
    page.locator('.host-console', has_text='Liaison en cours').wait_for()
    # H-3: unblock the AI GM (OT-4: the idempotent "prépare-toi" point), force a mode.
    page.get_by_role('button', name='↻ Réessayer le lancement de la partie').click()
    page.wait_for_function('true')
    for _ in range(40):
        if posted:
            break
        page.wait_for_timeout(50)
    assert posted and posted[0].endswith('/prepare')
    page.get_by_role('button', name='Forcer : Exploration').click()
    assert table.command('mode.set')['payload']['mode'] == 'exploration'
    table.push('state.updated', {'state': state('exploration', gm=True), 'version': 6}, 4)
    back_to_table(page)
    page.locator('.list li', has_text='Dalle piégée').wait_for()
    assert page.locator('.list li', has_text='Dalle piégée').get_by_role('button').count() == 0
    assert page.get_by_text('Brouillard de guerre').count() == 0
    table.push('agent.error', {'data': {'code': 'service_unavailable', 'message': 'Agent turn failed'}}, 5)
    open_tool(page, 'Console de l’hôte et MJ IA')
    page.locator('.host-console', has_text='Derniers blocages').wait_for()
    table.shot('host-console')
    assert not table.errors, table.errors
    page.close()
