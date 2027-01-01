"""Rôle observateur, lot 2, dans un vrai navigateur (CDC Rôle observateur, OB-8, OB-9) : l'observateur écrit à ses pairs sous la
télé (jamais à la table), et un joueur relit ce chat une fois la séance terminée, avec le bouton du récapitulatif.

Première partie : vraie table (uvicorn, bundle construit, WebSocket) ; seuls le hub et la vérification des jetons sont
remplacés. Seconde : l'écran du joueur contre des doubles HTTP/WS explicites, comme tests/test_party_chat_browser.py.
"""
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.sync_api import expect

from tests.test_observer_browser import watch
from tests.test_modes_browser import HELP_SEEN_ANY
from tests.test_party_chat_browser import SOCKET, emit  # noqa: F401
from tests.test_presence_transient_browser import Authority, playwright
from tests.test_tv_browser import browser, shot, table  # noqa: F401 (fixtures)


def watcher_page(table, browser, lang='fr'):
    context = browser.new_context(viewport={'width': 1280, 'height': 900})
    context.add_cookies([watch(table)])
    page = context.new_page()
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(f'{table.origin}/sessions/{table.session}/tv?lang={lang}')
    page.locator('.observer-chat').wait_for(timeout=15000)
    return context, page, errors


def test_observer_writes_to_the_other_observers_and_never_to_the_table(table, browser):
    context, page, errors = watcher_page(table, browser)
    chat = page.locator('.observer-chat')
    assert chat.get_by_role('heading', name='Chat des observateurs').is_visible()
    assert 'Les joueurs pourront le lire' in chat.inner_text()
    field = chat.get_by_label('Écrire aux autres observateurs')
    field.fill('Le dragon est derrière la porte')
    chat.get_by_role('button', name='Envoyer').click()
    chat.locator('li', has_text='Le dragon est derrière la porte').wait_for(timeout=10000)
    assert chat.locator('li.mine b').inner_text() == 'Vous' and field.input_value() == ''
    shot(page, 'observer-chat')
    # Le texte est rangé dans le chat des observateurs seulement : ni événement de la table, ni historique du MJ.
    assert 'Le dragon' not in table.host.get('/events').text and 'Le dragon' not in table.host.get('/chat').text
    assert table.host.get('/observer-chat').status_code == 403  # le MJ ne le voit pas pendant la séance
    # Une reprise de la page rejoue l'historique ; une ligne injectée en HTML reste du texte.
    field.fill('<img src=x onerror="window.watcherXss=1">')
    chat.get_by_role('button', name='Envoyer').click()
    chat.locator('li', has_text='<img src=x').wait_for(timeout=10000)
    page.reload()
    page.locator('.observer-chat li', has_text='Le dragon').wait_for(timeout=15000)
    assert page.locator('.observer-chat img').count() == 0 and not page.evaluate('Boolean(window.watcherXss)')
    page.goto(f'{table.origin}/sessions/{table.session}/tv?lang=en')
    english = page.locator('.observer-chat')
    english.wait_for(timeout=15000)
    assert english.get_by_role('heading', name='Observers’ chat').is_visible()
    assert english.get_by_role('button', name='Send').is_visible() and 'Players will be able to read it' in english.inner_text()
    assert not errors, errors
    context.close()


class Ended(Authority):
    """Un joueur, séance terminée : le contexte dit que le chat des observateurs est lisible."""

    def __init__(self, readable=True):
        super().__init__()
        self.context['observer_chat_readable'] = readable
        if readable:  # comme la vraie table : lisible seulement une fois la table finie (écran de fin, YVE-544)
            self.context.update(table_ended=True, session_state='closed')
        self.reads = []

    def serve(self, route):
        path = urlsplit(route.request.url).path
        if path.endswith('/observer-chat'):
            self.reads.append(route.request.url)
            return route.fulfill(json={'readable': True, 'next_before_seq': None, 'items': [
                {'event_id': str(uuid4()), 'seq': 3, 'created_at': '2026-12-21T20:00:00Z', 'actor_sub': 'user/ghost',
                 'text': 'Le garde dort <b>vraiment</b>', 'author_role': 'observer'}]})
        return super().serve(route)


def test_player_reads_the_observers_chat_from_the_session_recap_after_the_end():
    authority = Ended()
    with playwright.sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True)
        page = chromium.new_page(viewport={'width': 1280, 'height': 900})
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.clock.install()
        page.add_init_script(HELP_SEEN_ANY)
        page.add_init_script(SOCKET)
        page.route('**/*', authority.serve)
        page.goto(authority.url)
        button = page.get_by_role('button', name='Lire le chat des observateurs')
        expect(button).to_be_visible()
        assert authority.reads == []  # rien n'est lu avant l'ouverture
        button.click()
        line = page.locator('.observer-archive li', has_text='Le garde dort')
        expect(line).to_be_visible()
        assert 'Le garde dort <b>vraiment</b>' in line.inner_text() and page.locator('.observer-archive b:has-text("vraiment")').count() == 0
        assert page.locator('.observer-archive input, .observer-archive textarea').count() == 0  # lecture seule
        page.get_by_role('button', name='Masquer le chat des observateurs').click()
        expect(page.locator('.observer-archive li')).to_have_count(0)
        assert not errors, errors
        chromium.close()


def test_no_button_while_the_session_runs_or_when_nobody_wrote():
    authority = Ended(readable=False)
    with playwright.sync_playwright() as pw:
        chromium = pw.chromium.launch(headless=True)
        page = chromium.new_page(viewport={'width': 1280, 'height': 900})
        page.clock.install()
        page.add_init_script(HELP_SEEN_ANY)
        page.add_init_script(SOCKET)
        page.route('**/*', authority.serve)
        page.goto(authority.url)
        expect(page.get_by_role('heading', name='Transient adventure', exact=True)).to_be_visible()
        assert page.get_by_role('button', name='Lire le chat des observateurs').count() == 0 and authority.reads == []
        chromium.close()
