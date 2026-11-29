"""« Précédemment dans la campagne… » à l'écran (mémoire de campagne, lot 2 : MC-9 à MC-11).

Même harnais scripté que test_voice_browser.py (bundle construit, API et WebSocket scriptées). La publication, son
unicité et la voix côté serveur sont couvertes par test_recap.py."""
import json

from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_voice_browser import STUBS, Voice, wait

TEXT = 'Précédemment dans la campagne : vous avez débarqué sur le quai et êtes montés au phare.'


class Recap:
    """Routes `/recap` scriptées : le résumé de la séance, pas encore lu ; `/recap/read` le publie."""
    def __init__(self, page):
        self.reads, self.event_id = [], None

        def route(route):
            if route.request.url.split('?')[0].endswith('/recap/read'):
                self.reads.append(route.request.headers.get('x-csrf-token'))
                self.event_id = 'event-9'
            route.fulfill(status=200, content_type='application/json',
                          body=json.dumps({'text': TEXT, 'lang': 'fr', 'session_ref': 'session/x', 'event_id': self.event_id}))
        page.route('**/recap', route)
        page.route('**/recap/read', route)


def test_player_consults_the_recap_during_the_session(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), gm_type='ai')
    Recap(page)
    page.goto(f'{server}/sessions/{SESSION}')
    summary = page.get_by_text('Précédemment dans la campagne…', exact=True)
    summary.wait_for()
    summary.click()  # replié par défaut, relisible à tout moment (MC-11)
    page.locator('.recap p', has_text='montés au phare').wait_for()
    assert page.get_by_role('button', name='Lire aux joueurs sur la télé').count() == 0  # jamais pour un joueur
    table.shot('player-recap-390')
    assert not table.errors, table.errors
    page.close()


def test_human_gm_chooses_to_read_the_recap_once(server, browser):
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    recap = Recap(page)
    page.goto(f'{server}/sessions/{SESSION}')
    button = page.get_by_role('button', name='Lire aux joueurs sur la télé')
    button.wait_for()  # MC-10 : au choix du MJ humain, rien n'est lu sans lui
    page.locator('.recap p', has_text='montés au phare').wait_for()
    button.click()
    button.wait_for(state='detached')
    assert recap.reads == ['csrf']
    assert not table.errors, table.errors
    page.close()


def test_tv_voices_the_recap_like_a_public_narration(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    page.add_init_script(STUBS)
    table = Table(page, 'gm', GM, state(), voice_enabled=True, gm_type='ai')
    voice = Voice(page, {'event-7': [('Précédemment dans la campagne : vous avez débarqué sur le quai et êtes montés au phare.', 200)]})
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.get_by_role('button', name='Activer le son et la voix').click()
    table.push('recap.published', {'text': TEXT, 'lang': 'fr'}, 7)
    page.locator('.subtitle', has_text='montés au phare').wait_for()
    wait(page, 'window.__played.length === 1')
    assert voice.audio() == ['/voice/event-7/0?view=tv']
    assert not table.errors, table.errors
    page.close()
