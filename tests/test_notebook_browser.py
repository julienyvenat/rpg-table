"""Parcours navigateur de l'écran « Carnet » (☰) (CDC Carnet du joueur, lot 1), téléphone 390 px, contre la table scriptée de
test_modes_browser : écrire ou dicter une note (brouillon enregistré au fil de l'eau), la retrouver par la recherche, la
partager au groupe ou à un joueur, lire le carnet de groupe, et le document que le MJ remet. Le serveur scripté tient le carnet
en mémoire ; les garanties par rôle (jamais chez un autre joueur ni sur la télé) sont dans test_notebook.py.
"""
import json
import unicodedata

import pytest

from tests.test_modes_browser import open_tool, back_to_story, open_entry, ALICE, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401

pytest.importorskip('playwright.sync_api')
from playwright.sync_api import expect  # noqa: E402



def fold(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.combining(c)).casefold()


class Book:
    """The notebook REST of the table, in memory: what the real relay answers to this player."""

    def __init__(self, page):
        self.entries, self.drafts, self.calls, self.pdfs, self.refuse = [], [], [], [], False
        page.route(f'**/api/v1/sessions/{SESSION}/notebook**', self.handle)

    def handle(self, route):
        request = route.request
        path = request.url.split('?')[0].removeprefix(request.url.split('/api/')[0])
        self.calls.append((request.method, request.url.split('/notebook')[1], request.post_data_json if request.post_data else None))
        if path.endswith('/notebook/pdf'):  # le relais renvoie le PDF tel quel, avec son nom de fichier
            self.pdfs.append(request.url.split('?')[1])
            if self.refuse:
                return route.fulfill(status=403, content_type='application/json', body=json.dumps({'error': {'code': 'forbidden'}}))
            return route.fulfill(status=200, body=b'%PDF-1.7\n%%EOF\n', headers={
                'content-type': 'application/pdf', 'cache-control': 'no-store',
                'content-disposition': 'attachment; filename="Alice-carnet-encre-legere.pdf"'})
        answer = lambda body, status=200: route.fulfill(status=status, content_type='application/json', body=json.dumps(body))
        if path.endswith('/drafts'):
            if request.method == 'PUT':
                self.drafts.append(request.post_data_json)
            return answer({'items': [], 'deleted': True} if request.method != 'PUT' else request.post_data_json)
        if request.method == 'GET':
            from urllib.parse import parse_qs, urlparse
            params = {key: value[0] for key, value in parse_qs(urlparse(request.url).query).items()}
            words = fold(params.get('q', '')).split()
            items = [e for e in self.entries if (e['visibility'] == 'group' if params['scope'] == 'group' else True)
                     and (not params.get('kind') or e['kind'] == params['kind'])
                     and all(w in fold(e['title'] + ' ' + e['content']) for w in words)]
            return answer({'items': items, 'total': len(items), 'limit': 30, 'offset': 0})
        if request.method == 'POST':
            body = request.post_data_json
            entry = {'id': 'notebook-entry/00000000-0000-4000-8000-%012d' % (len(self.entries) + 1), 'kind': body['kind'], 'title': body['title'],
                     'content': body['content'], 'visibility': 'private', 'source': 'player', 'version': 1, 'mine': True,
                     'updated_at': '2026-12-17T12:00:00Z'}
            self.entries.insert(0, entry)
            return answer(entry, 201)
        if request.method == 'PATCH':
            body = request.post_data_json
            entry = next(e for e in self.entries if e['id'].endswith(path.rsplit('/', 1)[1]))
            entry.update({k: v for k, v in body.items() if k not in ('expected_version', 'from_draft')})
            entry['version'] += 1
            return answer(entry)
        return answer({})


NOTE = {'id': 'notebook-entry/00000000-0000-4000-8000-0000000000a1', 'kind': 'note', 'title': 'Le puits', 'content': 'Une corde pend dedans.',
        'visibility': 'private', 'source': 'player', 'version': 1, 'mine': True, 'updated_at': '2026-12-17T12:00:00Z'}


def open_notebook(page):
    open_entry(page, 'Carnet')  # YVE-552 : le carnet s'ouvre depuis ☰
    return page.get_by_role('region', name='Carnet')


def test_player_writes_searches_and_shares_a_note(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    panel.get_by_text('Aucune entrée pour l’instant.').wait_for()
    panel.get_by_role('button', name='＋ Écrire une note').click()
    panel.get_by_label('Titre').fill('Le marchand balafré')
    panel.get_by_label('Texte').fill('Il vend des cartes du puits')  # la dictée a son test : test_dictation_browser
    panel.get_by_text('Brouillon enregistré').wait_for()
    assert book.drafts[-1] == {'kind': 'note', 'title': 'Le marchand balafré', 'content': 'Il vend des cartes du puits'}
    panel.get_by_role('button', name='Enregistrer').click()
    panel.get_by_role('button', name='Le marchand balafré').wait_for()
    post = next(body for method, _, body in book.calls if method == 'POST')
    assert post['from_draft'] is True and post['kind'] == 'note' and len(post['operation_id']) == 36
    # CJ-10 : sans casse ni accents ; un mot absent ne trouve rien.
    panel.get_by_label('Rechercher dans le carnet').fill('BALAFRE cartes')
    panel.get_by_role('button', name='Le marchand balafré').wait_for()
    panel.get_by_label('Rechercher dans le carnet').fill('dragon')
    panel.get_by_text('Aucune entrée ne correspond.').wait_for()
    panel.get_by_label('Rechercher dans le carnet').fill('')
    entry = panel.get_by_role('button', name='Le marchand balafré')
    entry.click()
    panel.get_by_text('Privé · vous seul').wait_for()
    panel.get_by_role('button', name='Partager au groupe').click()
    panel.get_by_text('Partagé avec le groupe').wait_for()
    patch = next(body for method, _, body in book.calls if method == 'PATCH')
    assert patch == {'expected_version': 1, 'visibility': 'group', 'shared_with': None}
    panel.get_by_role('button', name='Groupe', exact=True).click()
    panel.get_by_role('button', name='Le marchand balafré').wait_for()
    assert any('scope=group' in suffix for _, suffix, _ in book.calls)
    assert touch_targets_ok(page, '.notebook button, .notebook input, .notebook select, .menu-button')
    # CJ-11/CJ-3: nothing of the note went through the WebSocket.
    assert 'balafré' not in json.dumps(table.sent) and 'cartes' not in json.dumps(table.sent)
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    table.shot('player-notebook')
    assert not table.errors, table.errors
    page.close()


def test_player_exports_the_notebook_as_a_pdf(server, browser):
    """PDF-3, PDF-4 : bouton « Exporter en PDF » à 390 px, encre au choix, le fichier part sous le nom que donne le serveur.
    La table n'a pas encore de sélecteur de langue (useTable : « fr » fixe) : la langue envoyée est celle du joueur, l'anglais
    est couvert par test_notebook.py (lang=en relayé) ; les libellés EN sont dans Notebook.tsx."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    book.entries.append(NOTE)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    button = panel.get_by_role('button', name='Exporter en PDF')
    expect(button).to_be_visible()
    assert touch_targets_ok(page, '.notebook button, .notebook input, .notebook select, .menu-button')
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    with page.expect_download() as download:
        button.click()
    assert download.value.suggested_filename == 'Alice-carnet-encre-legere.pdf'
    assert book.pdfs == ['lang=fr&ink=normal']
    panel.get_by_label('Encre du PDF').select_option(label='Encre légère')
    with page.expect_download():
        button.click()
    assert book.pdfs[-1] == 'lang=fr&ink=light'
    table.shot('player-notebook-pdf')
    book.refuse = True
    button.click()
    panel.get_by_role('alert').get_by_text('L’export a échoué. Réessayez.').wait_for()
    assert not [error for error in table.errors if '403' not in error], table.errors
    page.close()


def test_player_shares_a_note_with_one_player(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    book.entries.append({'id': 'notebook-entry/00000000-0000-4000-8000-000000000001', 'kind': 'quest', 'title': 'Retrouver la clé', 'content': 'Chez le forgeron.',
                         'visibility': 'private', 'source': 'automatic', 'version': 3, 'mine': True, 'updated_at': '2026-12-17T12:00:00Z'})
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    panel.get_by_role('button', name='Retrouver la clé').click()
    panel.get_by_text('Ajouté pendant la partie').wait_for()
    panel.get_by_label('Partager avec…').select_option(label='Bram')
    panel.get_by_text('Partagé avec un joueur').wait_for()
    patch = next(body for method, _, body in book.calls if method == 'PATCH')
    assert patch == {'expected_version': 3, 'visibility': 'player', 'shared_with': 'character/bram'}
    assert not table.errors, table.errors
    page.close()


def test_a_document_handed_by_the_gm_is_announced_then_read_in_the_notebook(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()
    book.entries.append({'id': 'notebook-entry/00000000-0000-4000-8000-0000000000d1', 'kind': 'document', 'title': 'Carte du puits',
                         'content': 'Le coffre est sous le puits.', 'visibility': 'private', 'source': 'gm', 'version': 1, 'mine': True,
                         'updated_at': '2026-12-17T12:05:00Z'})
    table.socket.send(json.dumps({'v': 1, 'type': 'notebook.document', 'transient': True,
                                  'payload': {'entry_id': book.entries[0]['id'], 'title': 'Carte du puits', 'recipient_sub': ALICE}}))
    page.get_by_role('button', name='📜 Nouveau document : Carte du puits · Lire').click()
    panel = page.get_by_role('region', name='Carnet')
    panel.get_by_role('button', name='Carte du puits').click()
    panel.get_by_text('Remis par le MJ').wait_for()
    panel.get_by_text('Le coffre est sous le puits.').wait_for()
    assert panel.get_by_role('button', name='Modifier la note').count() == 0  # un document se partage, il ne se réécrit pas
    assert not table.errors, table.errors
    page.close()


def test_the_notebook_tab_is_one_tap_away_in_every_mode(server, browser):
    """Ergonomie : accessible d'un geste depuis l'écran du joueur, en narration, en exploration comme en combat."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    for mode in ('narration', 'exploration', 'combat'):
        extra = {'combat': {'round': 1, 'active_token_id': None, 'order': [], 'moved_ft': 0}} if mode == 'combat' else {}
        table = Table(page, 'player', ALICE, state(mode, **extra))
        Book(page)
        page.goto(f'{server}/sessions/{SESSION}')
        open_notebook(page).wait_for()
        back_to_story(page)
        assert not table.errors, table.errors
    page.close()


def test_the_human_gm_hands_a_private_message_over_as_a_document(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Remettre un document')  # YVE-554 : ☰ Outils
    form = page.get_by_role('region', name='Chat de la partie')
    form.get_by_label('Destinataire').select_option(index=1)
    assert form.get_by_label('Titre du document').count() == 0
    form.get_by_label('Message privé').fill('Le coffre est sous le puits.')
    form.get_by_label('Remettre comme document').check()
    send = form.get_by_role('button', name='Envoyer en privé')
    assert send.is_disabled()  # le titre est obligatoire
    form.get_by_label('Titre du document').fill('  Carte du puits ')
    send.click()
    payload = table.command('chat.send')['payload']
    assert payload['document_title'] == 'Carte du puits' and payload['text'] == 'Le coffre est sous le puits.' and payload['to'].startswith('user/')
    form.get_by_label('Titre du document').wait_for(state='detached')
    assert not table.errors, table.errors
    page.close()


def unsaved_note(panel, title='Le coffre', content='Il est sous le puits.'):
    panel.get_by_role('button', name='Écrire une note').click()
    panel.get_by_label('Titre', exact=True).fill(title)
    panel.get_by_label('Texte').fill(content)


def test_an_unsaved_note_warns_before_the_pdf_and_can_be_saved_then_exported(server, browser):
    """YVE-569 : l'export ne contient que les notes enregistrées ; le joueur le sait et choisit."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    book.entries.append(NOTE)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    unsaved_note(panel)
    panel.get_by_role('button', name='Exporter en PDF').click()
    panel.get_by_text('Cette note n’est pas encore enregistrée : le PDF ne contient que les notes enregistrées.').wait_for()
    assert book.pdfs == []
    table.shot('player-notebook-unsaved-warning')
    with page.expect_download():
        panel.get_by_role('button', name='Enregistrer puis exporter').click()
    methods = [(method, url.split('?')[0]) for method, url, _ in book.calls if method == 'POST' or url.startswith('/pdf')]
    assert methods == [('POST', ''), ('GET', '/pdf')], methods  # la note est enregistrée avant que le PDF soit demandé
    assert [e['content'] for e in book.entries] == ['Il est sous le puits.', 'Une corde pend dedans.']
    assert panel.get_by_label('Texte').count() == 0 and panel.get_by_text('Cette note n’est pas encore enregistrée').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_an_unsaved_note_can_be_left_out_of_the_pdf(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    book.entries.append(NOTE)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    unsaved_note(panel)
    panel.get_by_role('button', name='Exporter en PDF').click()
    with page.expect_download():
        panel.get_by_role('button', name='Exporter sans elle').click()
    assert len(book.pdfs) == 1 and not [c for c in book.calls if c[0] == 'POST']
    assert panel.get_by_label('Texte').input_value() == 'Il est sous le puits.'  # la note en cours d'écriture reste là
    assert not table.errors, table.errors
    page.close()


def test_an_empty_notebook_says_so_instead_of_exporting_an_empty_pdf(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    book = Book(page)
    page.goto(f'{server}/sessions/{SESSION}')
    panel = open_notebook(page)
    panel.get_by_role('button', name='Exporter en PDF').click()
    panel.get_by_text('Le carnet est vide : il n’y a rien à exporter.').wait_for()
    page.wait_for_timeout(300)
    assert book.pdfs == []
    assert not table.errors, table.errors
    page.close()
