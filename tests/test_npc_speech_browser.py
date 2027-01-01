"""Identité des PNJ, lot 5 (§13 « lecture d'une réplique en session ») : dans le navigateur, la TV montre le portrait du
PNJ et lit sa réplique enregistrée sans synthèse ; sans voix du PNJ, la voix du narrateur prend le relais (S-4).

Même harnais scripté que test_voice_browser.py ; le routage côté serveur est couvert par test_npc_speech.py.
"""
import base64
import json

from tests.test_modes_browser import ALICE, GM, SESSION, Table, back_to_story, browser, open_entry, server, state  # noqa: F401 (fixtures)
from tests.test_voice_browser import STUBS, Voice, wait, wav

# 0,6 s de VP9 (32 px), comme la vidéo du portrait animé que rpg-media fait la nuit (ID-14).
WEBM = base64.b64decode(
    'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAJnEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZU'
    'rmtTrIHWTbuMU6uEElTDZ1OsggEyTbuMU6uEHFO7a1OsggJR7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
    'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxM'
    'YXZmNjMuMS4xMDJXQYxMYXZmNjMuMS4xMDJEiYhAgsAAAAAAABZUrmvXrgEAAAAAAABO14EBc8WI7bUtsfSjKKecgQAitZyDdW5k'
    'iIEAhoVWX1ZQOYOBASPjg4QF9eEA4JCwgSC6gSCagQJVsIRVuYEBVe6BAOwBAAAAAAAAAgAAElTDZ/5zc59jwIBnyJlFo4dFTkNP'
    'REVSRIeMTGF2ZjYzLjEuMTAyc3PZY8CLY8WI7bUtsfSjKKdnyKRFo4dFTkNPREVSRIeXTGF2YzYzLjEuMTAyIGxpYnZweC12cDln'
    'yKFFo4hEVVJBVElPTkSHkzAwOjAwOjAwLjYwMDAwMDAwMAAfQ7Z1QJbngQCjqIEAAICCSYNCAAHwAfYAOCQcGU4AADBgAAAYv/y2'
    'n///8LL///3jgACjk4EAZACGAECSHABeAAADIAAAQ0Cjk4EAyACGAECSHABdAAADIAAAQ0Cjk4EBLACGAECSHABeAAADIAAAQ0Cj'
    'k4EBkACGAECSHABbwAADIAAAQ0Cjk4EB9ACGAECSHABeAAADIAAAQ0AcU7trkbuPs4EAt4r3gQHxggG18IED')
PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')


class Npc:
    """Routes scriptées des paroles de PNJ : `audio` donne le statut de l'audio de chaque réplique, `animation` celui de
    son portrait animé (absent : 404)."""
    def __init__(self, page, audio, animation=None):
        self.requests, self.audio, self.animation = [], audio, animation or {}

        def route(route):
            path = route.request.url.split('/api/v1/sessions/' + SESSION)[1]
            self.requests.append(path)
            event = path.split('/')[2]
            if '/portrait' in path:
                return route.fulfill(status=200, content_type='image/png', body=PNG)
            if '/animation' in path and self.animation.get(event) == 200:
                return route.fulfill(status=200, content_type='video/webm', body=WEBM)
            if self.audio.get(event) == 200:
                return route.fulfill(status=200, content_type='audio/wav', body=wav())
            route.fulfill(status=404, content_type='application/json', body=json.dumps({'error': {'code': 'not_found'}}))
        page.route('**/npc/**', route)


def test_tv_shows_the_npc_portrait_and_plays_its_recorded_line_then_falls_back_to_the_narrator(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=True)
    npc = Npc(page, {'event-5': 200})
    voice = Voice(page, {'event-6': [('Trop tard pour reculer.', 200)]})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son et la voix').click()
    table.push('narration.published', {'text': 'Bienvenue au port, étrangers.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'line'}}, 5)
    page.locator('.subtitle', has_text='Bienvenue au port').wait_for()
    portrait = page.locator('.tv-narration img.npc-portrait')
    portrait.wait_for()
    assert portrait.get_attribute('alt') == 'Portrait de Mara'
    assert portrait.get_attribute('src').endswith(f'/sessions/{SESSION}/npc/event-5/portrait?view=tv')
    wait(page, 'window.__played.length === 1')
    # S-2 : l'audio enregistré du PNJ, sans aucune synthèse ni voix du navigateur
    assert '/npc/event-5/audio?view=tv' in npc.requests and voice.requests == []
    assert page.evaluate('window.__spoken') == []
    # S-4 : une réplique improvisée sans voix clonée à temps est lue par la voix du narrateur
    table.push('narration.published', {'text': 'Trop tard pour reculer.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': False, 'voice': 'live', 'wait_ms': 100}}, 6)
    wait(page, 'window.__played.length === 2')
    assert '/npc/event-6/audio?view=tv' in npc.requests and voice.audio() == ['/voice/event-6/0?view=tv']
    page.locator('.tv-narration img.npc-portrait').wait_for(state='detached')  # présence non révélée : pas de portrait
    assert not table.errors, table.errors
    page.close()


def test_player_story_box_shows_the_portrait_only_when_revealed(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    page.add_init_script(STUBS)
    table = Table(page, 'player', ALICE, state())
    Npc(page, {})
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.story-stage').wait_for()
    wait(page, 'true')
    table.push('narration.published', {'text': 'On dit que le phare est hanté.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'line'}}, 5)
    page.locator('.dialogue .speaker', has_text='Mara').wait_for()
    page.locator('.dialogue img.npc-portrait').wait_for()
    table.push('narration.published', {'text': 'Un inconnu murmure.', 'speaker': 'Ivo',
                                       'npc': {'id': 'npc/ivo', 'portrait': False, 'voice': 'narrator'}}, 6)
    page.locator('.dialogue .speaker', has_text='Ivo').wait_for()
    assert page.locator('.dialogue img.npc-portrait').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_a_private_npc_line_plays_the_npc_voice_in_the_recipients_ear_only(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.add_init_script(STUBS)
    table = Table(page, 'player', ALICE, state(), voice_enabled=True)
    npc = Npc(page, {'event-4': 200})
    voice = Voice(page, {'event-5': [('Ne te retourne pas.', 200)]})
    page.goto(f'{server}/sessions/{SESSION}')
    open_entry(page, 'Réglages')  # YVE-552 : l'audio privé est un réglage de ☰ (le hub pose la question à « Rejoindre la partie »)
    page.get_by_label('Audio privé', exact=False).check()
    back_to_story(page)
    wait(page, 'true')
    # S-6 : chuchotement d'un PNJ, avec sa voix, chez son seul destinataire (vue par défaut, jamais la TV)
    table.push('chat.message', {'actor_sub': 'service/gm-agents', 'text': 'Mara : « Bienvenue au port. »', 'to': ALICE,
                                'operation_id': 'x'}, 4)
    wait(page, 'window.__played.length === 1')
    assert npc.requests == ['/npc/event-4/audio'] and voice.audio() == []
    # un chuchotement ordinaire du MJ ne demande jamais la voix d'un PNJ
    table.push('chat.message', {'actor_sub': GM, 'text': 'Ne te retourne pas.', 'to': ALICE, 'operation_id': 'y'}, 5)
    wait(page, 'window.__played.length === 2')
    assert npc.requests == ['/npc/event-4/audio'] and voice.audio() == ['/voice/event-5/0']
    assert not table.errors, table.errors
    page.close()


def test_tv_plays_the_animated_portrait_of_a_pre_generated_line_and_keeps_the_still_one_otherwise(server, browser):
    """ID-14, §13 : une réplique pré-générée joue son portrait animé, puis le portrait fixe revient ; une réplique
    improvisée, une animation absente ou un mouvement réduit gardent le portrait fixe."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=True)
    npc = Npc(page, {'event-5': 200, 'event-6': 200, 'event-7': 200}, {'event-5': 200})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son et la voix').click()
    table.push('narration.published', {'text': 'Bon vent.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'line', 'animated': True}}, 5)
    video = page.locator('.tv-narration video.npc-portrait')
    video.wait_for()
    assert video.get_attribute('src').endswith(f'/sessions/{SESSION}/npc/event-5/animation?view=tv')
    assert video.get_attribute('poster').endswith('/npc/event-5/portrait?view=tv')
    assert video.get_attribute('aria-label') == 'Portrait de Mara' and video.evaluate('v => v.muted')
    # La vidéo jouée jusqu'au bout, le portrait fixe revient ; l'audio reste celui de la réplique.
    page.locator('.tv-narration img.npc-portrait').wait_for()
    assert video.count() == 0 and '/npc/event-5/audio?view=tv' in npc.requests
    # Réplique improvisée (voix clonée en direct) : portrait fixe, aucune animation demandée.
    table.push('narration.published', {'text': 'Je ne vous connais pas.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'live', 'wait_ms': 100}}, 6)
    wait(page, "document.querySelector('.tv-narration img.npc-portrait')?.src.includes('event-6')")
    assert not any('event-6/animation' in request for request in npc.requests)
    # Animation annoncée mais introuvable : portrait fixe.
    table.push('narration.published', {'text': 'Adieu.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'line', 'animated': True}}, 7)
    wait(page, "document.querySelector('.tv-narration img.npc-portrait')?.src.includes('event-7')")
    assert '/npc/event-7/animation?view=tv' in npc.requests
    assert not table.errors, table.errors
    page.close()


def test_reduced_motion_keeps_the_still_portrait_on_the_tv(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080}, reduced_motion='reduce')
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=True)
    npc = Npc(page, {'event-5': 200}, {'event-5': 200})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son et la voix').click()
    table.push('narration.published', {'text': 'Bon vent.', 'speaker': 'Mara',
                                       'npc': {'id': 'npc/mara', 'portrait': True, 'voice': 'line', 'animated': True}}, 5)
    page.locator('.tv-narration img.npc-portrait').wait_for()
    assert not any('/animation' in request for request in npc.requests)
    assert not table.errors, table.errors
    page.close()
