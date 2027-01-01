"""Carnet du joueur, lot 1 (CJ-4, CJ-10, CJ-11) : le serveur de la table relaie le carnet de rpg-characters au nom du joueur
connecté (X-Acting-Sub) et dépose les documents que le MJ humain remet ; aucune entrée ne passe par la salle.

Vrai hub, double HTTP de rpg-characters qui applique le contrat du lot 0 (docs/notebook.md, « Relais de la table »).
"""
import json
import re
from uuid import uuid4

import httpx
import pytest
from sqlmodel import Session

from tests.support.real_hub import StateReferences
from tests.test_battlemap import owned
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_zones import socket, wait


PDF = b'%PDF-1.7\n' + bytes(range(256)) * 4 + b'\n%%EOF\n'  # des octets quelconques : le relais ne doit rien décoder


class Characters:
    """rpg-characters double: private entries are served to their owner's relayed call only, 404 to anyone else."""

    def __init__(self, owners, gm):
        self.owners, self.gm = owners, gm  # character uuid -> subject; the human GM's subject
        self.entries, self.drafts, self.requests = {}, {}, []

    def __call__(self, request):
        headers = request.headers
        acting = headers.get('x-acting-sub')
        self.requests.append((request.method, request.url.path, dict(request.url.params), acting, headers.get('authorization')))
        if acting is None:
            return httpx.Response(404, json={})
        body = json.loads(request.content) if request.content else None
        found = re.fullmatch(r'/api/v1/characters/([0-9a-f-]{36})/notebook/pdf', request.url.path)
        if found:  # CDC Exports PDF, lot 1 : le propriétaire seul, 403 pour tout autre appelant
            if self.owners.get(found.group(1)) != acting:
                return httpx.Response(403, json={})
            return httpx.Response(200, content=PDF, headers={
                'content-type': 'application/pdf', 'cache-control': 'no-store',
                'content-disposition': 'attachment; filename="Alice-carnet.pdf"'})
        found = re.fullmatch(r'/api/v1/characters/([0-9a-f-]{36})/notebook(/drafts)?', request.url.path)
        if found:
            ident, drafts = found.groups()
            mine = self.owners.get(ident) == acting
            if request.method == 'GET' and not drafts:
                return self.listing(mine, ident, acting, request.url.params, personal=True)
            if request.method == 'POST' and not drafts:
                return self.create(mine, ident, acting, body)
            if drafts and mine:
                return self.draft(request.method, ident, body, request.url.params)
            return httpx.Response(404, json={})
        found = re.fullmatch(r'/api/v1/campaigns/([0-9a-f-]{36})/notebook', request.url.path)
        if found:
            if acting not in self.owners.values():
                return httpx.Response(404, json={})
            return self.listing(True, None, acting, request.url.params, personal=False)
        found = re.fullmatch(r'/api/v1/notebook/([0-9a-f-]{36})', request.url.path)
        if found:
            entry = self.entries.get('notebook-entry/' + found.group(1))
            if entry is None or entry['owner_sub'] != acting:
                return httpx.Response(404, json={})
            if request.method == 'PATCH':
                if body['expected_version'] != entry['version']:
                    return httpx.Response(409, json={})
                entry.update({key: value for key, value in body.items() if key not in ('expected_version', 'from_draft')})
                entry['version'] += 1
                return httpx.Response(200, json=self.view(entry, acting))
            if request.method == 'DELETE':
                del self.entries[entry['id']]
                return httpx.Response(200, json={'id': entry['id'], 'deleted': True})
        return httpx.Response(404, json={})

    @staticmethod
    def view(entry, acting):
        return {key: value for key, value in entry.items() if key not in ('owner_sub', 'operation_id')} | {'mine': entry['owner_sub'] == acting}

    def listing(self, mine, ident, acting, params, *, personal):
        if personal and not mine:
            return httpx.Response(404, json={})
        words = (params.get('q') or '').casefold().split()
        items = [self.view(entry, acting) for entry in self.entries.values()
                 if (entry['character_id'] == 'character/' + ident and entry['owner_sub'] == acting if personal
                     else entry['visibility'] == 'group')
                 and (not params.get('kind') or entry['kind'] == params['kind'])
                 and (not params.get('map') or (entry.get('pin') or {}).get('map') == params['map'])
                 and all(word in (entry['title'] + ' ' + entry['content']).casefold() for word in words)]
        return httpx.Response(200, json={'items': items, 'total': len(items), 'limit': 50, 'offset': 0})

    def create(self, mine, ident, acting, body):
        if mine:
            owner, source = acting, 'player'
        elif acting == self.gm and body['kind'] == 'document' and body['visibility'] == 'private' and ident in self.owners:
            owner, source = self.owners[ident], 'gm'
        else:
            return httpx.Response(404, json={})
        for entry in self.entries.values():
            if entry['operation_id'] == body['operation_id'] and entry['author_sub'] == acting:
                return httpx.Response(201, json=self.view(entry, acting))
        entry = {'id': 'notebook-entry/' + str(uuid4()), 'character_id': 'character/' + ident, 'owner_sub': owner, 'author_sub': acting,
                 'kind': body['kind'], 'title': body['title'], 'content': body.get('content', ''), 'source': source,
                 'visibility': body.get('visibility', 'private'), 'version': 1, 'operation_id': body['operation_id']}
        if body.get('pin'):
            entry['pin'] = body['pin']
        self.entries[entry['id']] = entry
        if source == 'gm':  # the GM gets a receipt, never the book
            return httpx.Response(201, json={'id': entry['id'], 'character_id': entry['character_id'], 'kind': 'document',
                                             'source': 'gm', 'version': 1})
        return httpx.Response(201, json=self.view(entry, acting))

    def draft(self, method, ident, body, params):
        key = (ident, (body or {}).get('entry_id') or params.get('entry_id'))
        if method == 'PUT':
            self.drafts[key] = body
            return httpx.Response(200, json=body)
        if method == 'DELETE':
            self.drafts.pop(key, None)
            return httpx.Response(200, json={'entry_id': key[1], 'deleted': True})
        return httpx.Response(200, json={'items': [value for (character, _), value in self.drafts.items() if character == ident]})


class Sources(StateReferences):
    """The real `Sources.notebook` against the characters double; the hub token is fixed."""

    def __init__(self, characters):
        from rpg_table.sources import Sources as Real
        self.real = Real.__new__(Real)
        self.real.settings = None
        self.real.origins = {'characters': 'https://characters.test'}
        self.real.transports, self.real.transport = {'characters': httpx.MockTransport(characters)}, None
        self.scopes = []

        async def token(service, rid, *, scopes=None, min_validity=0):
            self.scopes.append((service, tuple(scopes or [])))
            return 'service-token'
        self.real._token = token

    async def notebook(self, *args, **kwargs):
        return await self.real.notebook(*args, **kwargs)

    async def notebook_pdf(self, *args, **kwargs):
        return await self.real.notebook_pdf(*args, **kwargs)


@pytest.fixture
def book(live):
    from rpg_hub.core.campaigns import Membership
    with Session(live.accounts.engine) as db:
        refs = {name: db.get(Membership, (live.campaign.id, user.id)).character_ref
                for name, user in (('alice', live.alice), ('bob', live.bob))}
    owners = {refs['alice'].split('/')[-1]: live.alice.id, refs['bob'].split('/')[-1]: live.bob.id}
    characters = Characters(owners, live.gm.id)
    sources = Sources(characters)
    live.app.state.rooms.sources = sources
    live.refs, live.characters, live.sources = refs, characters, sources
    return live


def url(live, suffix=''):
    return path(live, 'notebook' + suffix)


def note(title='Le marchand balafré', content='Il vend des cartes.', **more):
    return {'operation_id': str(uuid4()), 'kind': 'note', 'title': title, 'content': content, **more}


def write(live, who, **more):
    response = live.client.post(url(live), headers=auth(live, who), json=note(**more))
    assert response.status_code == 201, response.text
    return response.json()


def test_a_player_writes_searches_and_shares_a_note_through_the_table(book):
    """Écrire une note, la retrouver par la recherche, la partager au groupe : au nom du joueur, jamais du service."""
    live = book
    created = write(live, 'alice')
    assert created['mine'] and created['visibility'] == 'private'
    found = live.client.get(url(live), headers=auth(live, 'alice'), params={'q': 'BALAFRÉ cartes'}).json()
    assert [item['id'] for item in found['items']] == [created['id']]
    assert live.client.get(url(live), headers=auth(live, 'alice'), params={'kind': 'place'}).json()['items'] == []
    entry = created['id'].removeprefix('notebook-entry/')
    shared = live.client.patch(url(live, '/' + entry), headers=auth(live, 'alice'),
                               json={'expected_version': 1, 'visibility': 'group'})
    assert shared.status_code == 200 and shared.json()['visibility'] == 'group'
    group = live.client.get(url(live), headers=auth(live, 'bob'), params={'scope': 'group'}).json()
    assert [item['title'] for item in group['items']] == ['Le marchand balafré'] and group['items'][0]['mine'] is False
    assert live.client.get(url(live), headers=auth(live, 'bob')).json()['items'] == []  # not in bob's own book
    alice = live.alice.id
    assert {acting for _, _, _, acting, _ in live.characters.requests if acting} == {alice, live.bob.id}
    assert all(scope == ('characters', ('characters:read', 'characters:state')) for scope in live.sources.scopes)
    assert live.client.delete(url(live, '/' + entry), headers=auth(live, 'alice'), params={'expected_version': 2}).status_code == 200


def test_the_character_and_the_subject_are_the_connected_players_never_the_clients(book):
    """Le relais a élargi ce que la table peut faire : le sujet vient du jeton, le personnage de la partie."""
    live = book
    bob_entry = write(live, 'bob')['id'].removeprefix('notebook-entry/')
    # An extra subject or character in the body, or an injected header, changes nothing or is refused.
    assert live.client.post(url(live), headers=auth(live, 'alice'), json=note(character_id=live.refs['bob'])).status_code == 422
    assert live.client.post(url(live), headers=auth(live, 'alice'), json=note(owner_sub=live.bob.id)).status_code == 422
    assert live.client.get(url(live), headers=auth(live, 'alice') | {'X-Acting-Sub': live.bob.id}).json()['items'] == []
    assert live.client.get(url(live) + '?character=' + live.refs['bob'], headers=auth(live, 'alice')).status_code == 422
    # Another player's entry: the same answer as an entry that does not exist.
    missing = str(uuid4())
    for suffix in (bob_entry, missing):
        assert live.client.patch(url(live, '/' + suffix), headers=auth(live, 'alice'), json={'expected_version': 1, 'title': 'x'}).status_code == 404
        assert live.client.delete(url(live, '/' + suffix), headers=auth(live, 'alice'), params={'expected_version': 1}).status_code == 404
    assert {acting for _, _, _, acting, _ in live.characters.requests} == {live.alice.id, live.bob.id}


def test_the_gm_the_tv_and_strangers_have_no_notebook_here(book):
    """Le carnet est celui d'un joueur : le MJ, la télé et un compte hors partie n'ont ni lecture ni écriture."""
    live = book
    write(live, 'alice')
    before = len(live.characters.requests)
    for who in ('gm', 'outsider'):
        assert live.client.get(url(live), headers=auth(live, who)).status_code in (403, 404)
        assert live.client.post(url(live), headers=auth(live, who), json=note()).status_code in (403, 404)
        assert live.client.get(url(live), headers=auth(live, who), params={'scope': 'group'}).status_code in (403, 404)
    assert len(live.characters.requests) == before


def test_drafts_are_kept_for_the_player_and_survive_a_reload(book):
    live = book
    draft = {'kind': 'note', 'title': 'Brouillon', 'content': 'à moitié écrit'}
    assert live.client.put(url(live, '/drafts'), headers=auth(live, 'alice'), json=draft).status_code == 200
    items = live.client.get(url(live, '/drafts'), headers=auth(live, 'alice')).json()['items']
    assert [item['content'] for item in items] == ['à moitié écrit']
    assert live.client.get(url(live, '/drafts'), headers=auth(live, 'bob')).json()['items'] == []
    assert live.client.delete(url(live, '/drafts'), headers=auth(live, 'alice')).status_code == 200


def private(ws, kind='chat.send', **payload):
    ws.send_json({'v': 1, 'type': kind, 'request_id': str(uuid4()), 'payload': payload})


def drain(ws):
    """Everything the socket received so far: the room is quiet once its own presence update comes back."""
    seen = []
    private(ws, 'ping')
    for _ in range(40):
        event = ws.receive_json()
        seen.append(event)
        if event['type'] == 'pong':
            return seen
    return seen


def test_a_document_handed_by_the_gm_reaches_only_its_recipient(book):
    """CJ-4 : le MJ remet un document ; seul son destinataire est prévenu (titre et id, jamais le texte), ni l'autre joueur ni la télé."""
    live = book
    secret = 'Le coffre est sous le puits.'
    with socket(live, 'gm') as gm, socket(live, 'alice') as alice, socket(live, 'bob') as bob, socket(live, 'gm', view='tv') as tv:
        operation = str(uuid4())
        private(gm, to=live.alice.id, operation_id=operation, text=secret, document_title='Carte du puits')
        first = wait(alice, 'notebook.document', limit=200)  # the deposit is asynchronous: wait for the notice itself
        assert first['payload']['title'] == 'Carte du puits'
        assert first['payload']['entry_id'].startswith('notebook-entry/') and secret not in json.dumps(first)
        for other in (bob, tv, gm):
            assert not [event for event in drain(other) if event['type'] == 'notebook.document']
        # The same operation again: no second document, no second notice.
        private(gm, to=live.alice.id, operation_id=operation, text=secret, document_title='Carte du puits')
        assert not [event for event in drain(alice) if event['type'] == 'notebook.document']
    documents = [entry for entry in live.characters.entries.values() if entry['kind'] == 'document']
    assert len(documents) == 1 and documents[0]['owner_sub'] == live.alice.id and documents[0]['visibility'] == 'private'
    assert documents[0]['author_sub'] == live.gm.id and documents[0]['content'] == secret
    mine = live.client.get(url(live), headers=auth(live, 'alice'), params={'kind': 'document'}).json()['items']
    assert [item['title'] for item in mine] == ['Carte du puits']
    assert live.client.get(url(live), headers=auth(live, 'bob'), params={'kind': 'document'}).json()['items'] == []


def test_only_the_human_gm_hands_documents_and_only_to_a_player(book):
    live = book
    with socket(live, 'alice') as alice, socket(live, 'gm') as gm:
        private(alice, to='gm', operation_id=str(uuid4()), text='Pour toi', document_title='Document')
        assert any(event['type'] == 'error' for event in drain(alice))
        private(gm, to='gm', operation_id=str(uuid4()), text='Pour moi', document_title='Document')
        assert any(event['type'] == 'error' for event in drain(gm))
        private(gm, operation_id=str(uuid4()), text='Pour tous', document_title='Document')
        assert any(event['type'] == 'error' for event in drain(gm))
    assert not live.characters.entries


def test_nothing_of_a_notebook_travels_in_the_room(book):
    """Aucune entrée n'entre dans l'état ni dans un événement : la salle ne voit que l'avis de remise, à son destinataire."""
    live = book
    entry = write(live, 'alice', title='Secret de Alice', content='mot de passe: tulipe')
    live.client.patch(url(live, '/' + entry['id'].removeprefix('notebook-entry/')), headers=auth(live, 'alice'),
                      json={'expected_version': 1, 'visibility': 'group'})
    events = live.client.get(path(live, 'events'), headers=auth(live, 'gm')).json()
    state = live.client.get(path(live, 'state'), headers=auth(live, 'bob')).text
    assert 'tulipe' not in json.dumps(events) + state and 'Secret de Alice' not in json.dumps(events) + state


def test_the_relay_has_no_origin_or_scope_of_its_own_choosing():
    """`Sources.notebook` n'appelle que rpg-characters sous /api/v1/, avec le sujet donné, et masque les pannes en 503."""
    import asyncio
    from rpg_table.errors import TableError
    characters = Characters({}, 'user/gm')
    sources = Sources(characters)
    for bad in ('/etc/passwd', '/api/v1/../x', '/api/v1/notebook/x?y=1'):
        with pytest.raises(TableError) as error:
            asyncio.run(sources.notebook('GET', bad, 'user/x', 'rid'))
        assert error.value.status == 422
    with pytest.raises(TableError) as error:
        asyncio.run(sources.notebook('GET', '/api/v1/notebook/' + str(uuid4()), 'service/table', 'rid'))  # not a human
    assert error.value.status == 422


def test_the_pdf_is_relayed_byte_for_byte_to_its_owner_only(book):
    """PDF-3, PDF-4 : le PDF du personnage assis du joueur passe tel quel ; le sujet est celui du jeton, jamais un paramètre."""
    live = book
    response = live.client.get(url(live, '/pdf'), headers=auth(live, 'alice'), params={'lang': 'en', 'ink': 'light'})
    assert response.status_code == 200 and response.content == PDF
    assert response.headers['content-type'] == 'application/pdf' and response.headers['cache-control'] == 'no-store'
    assert response.headers['content-disposition'] == 'attachment; filename="Alice-carnet.pdf"'
    method, called, params, acting, _ = live.characters.requests[-1]
    assert (method, called, params) == ('GET', f"/api/v1/characters/{live.refs['alice'].split('/')[-1]}/notebook/pdf",
                                        {'lang': 'en', 'ink': 'light'}) and acting == live.alice.id
    assert live.sources.scopes[-1] == ('characters', ('characters:read', 'characters:state'))
    # Par défaut : langue française, encre normale.
    live.client.get(url(live, '/pdf'), headers=auth(live, 'bob'))
    assert live.characters.requests[-1][2] == {'lang': 'fr', 'ink': 'normal'} and live.characters.requests[-1][3] == live.bob.id
    # Ni un autre sujet, ni un autre personnage, ni un paramètre inconnu ne se choisissent depuis le client.
    for extra in ({'character': live.refs['bob']}, {'sub': live.bob.id}, {'lang': 'de'}, {'ink': 'rouge'}):
        assert live.client.get(url(live, '/pdf'), headers=auth(live, 'alice'), params=extra).status_code == 422
    assert live.client.get(url(live, '/pdf'), headers=auth(live, 'alice') | {'X-Acting-Sub': live.bob.id}).status_code == 200
    assert live.characters.requests[-1][3] == live.alice.id


def test_the_player_still_gets_their_pdf_once_the_session_is_closed(book):
    """YVE-544 : l'écran « La partie est terminée » propose le carnet ; la séance close ne liste plus ses présents, le
    personnage est celui du membre au hub. Les autres restent refusés."""
    live = book
    from rpg_hub.core.sessions import GameSession
    with Session(live.accounts.engine) as db:
        game = db.get(GameSession, 'session/' + live.session_id)
        game.state = 'closed'
        db.add(game)
        db.commit()
    response = live.client.get(url(live, '/pdf'), headers=auth(live, 'alice'))
    assert response.status_code == 200 and response.content == PDF
    assert live.characters.requests[-1][1] == f"/api/v1/characters/{live.refs['alice'].split('/')[-1]}/notebook/pdf"
    for who in ('gm', 'outsider'):
        assert live.client.get(url(live, '/pdf'), headers=auth(live, who)).status_code in (403, 404)
    assert live.client.post(url(live), headers=auth(live, 'alice'), json=note()).status_code == 409  # plus d'écriture


def test_the_gm_and_strangers_get_no_pdf_and_a_refusal_is_relayed(book):
    live = book
    count = len(live.characters.requests)
    for who in ('gm', 'outsider'):
        assert live.client.get(url(live, '/pdf'), headers=auth(live, who)).status_code in (403, 404)
    assert len(live.characters.requests) == count  # refusé avant tout appel à rpg-characters
    live.characters.owners = {ident: 'user/other' for ident in live.characters.owners}  # le propriétaire a changé : 403 relayé
    refused = live.client.get(url(live, '/pdf'), headers=auth(live, 'alice'))
    assert refused.status_code == 403 and refused.headers['content-type'].startswith('application/json') and 'error' in refused.json()


def test_the_pdf_relay_rejects_what_is_not_a_pdf_and_keeps_nothing_on_disk(book, tmp_path_factory, monkeypatch):
    import asyncio
    from rpg_table.errors import TableError
    live = book
    work = tmp_path_factory.mktemp('cwd')
    monkeypatch.chdir(work)
    monkeypatch.setenv('TMPDIR', str(work))
    live.client.get(url(live, '/pdf'), headers=auth(live, 'alice'))
    assert list(work.iterdir()) == []
    sources = Sources(lambda request: httpx.Response(200, content=b'<html>', headers={'content-type': 'application/pdf'}))
    path = '/api/v1/characters/' + str(uuid4()) + '/notebook/pdf'
    with pytest.raises(TableError) as error:
        asyncio.run(sources.notebook_pdf(path, 'user/x', 'rid', params={}))
    assert error.value.status == 503
    with pytest.raises(TableError) as error:
        asyncio.run(sources.notebook_pdf('/api/v1/notebook/pdf', 'user/x', 'rid', params={}))
    assert error.value.status == 422


PIN = {'map': 'codex:map/monde', 'x': 0.42, 'y': 0.18}


def test_a_player_pins_a_rumour_on_the_world_map_private_then_shared(book):
    """CDC Carte du monde MO-14, MO-15 (CJ-5) : « Rumeur de dragon » posée sur la carte entre dans le carnet du joueur,
    invisible des autres ; partagée, elle rejoint le carnet de groupe. `map` ne garde que les épingles d'une carte."""
    live = book
    pinned = write(live, 'alice', kind='place', title='Rumeur de dragon', content='Vers les pics', pin=PIN)
    assert pinned['pin'] == PIN and pinned['visibility'] == 'private'
    write(live, 'alice', title='Sans épingle')
    mine = live.client.get(url(live), headers=auth(live, 'alice'), params={'map': PIN['map']}).json()['items']
    assert [e['title'] for e in mine] == ['Rumeur de dragon']
    assert ('GET', '/api/v1/characters/' + live.refs['alice'].split('/')[-1] + '/notebook') in \
        {(m, p) for m, p, params, _, _ in live.characters.requests if params.get('map') == PIN['map']}
    for who, scope in (('bob', 'mine'), ('bob', 'group')):
        seen = live.client.get(url(live), headers=auth(live, who), params={'scope': scope, 'map': PIN['map']}).json()
        assert 'dragon' not in json.dumps(seen, ensure_ascii=False)
    entry = pinned['id'].removeprefix('notebook-entry/')
    assert live.client.patch(url(live, '/' + entry), headers=auth(live, 'alice'),
                             json={'expected_version': 1, 'visibility': 'group'}).status_code == 200
    group = live.client.get(url(live), headers=auth(live, 'bob'), params={'scope': 'group', 'map': PIN['map']}).json()
    assert [(e['title'], e['pin']) for e in group['items']] == [('Rumeur de dragon', PIN)]


def test_a_bad_pin_or_map_filter_is_refused_by_the_table(book):
    live = book
    for pin in (PIN | {'x': 2}, PIN | {'map': 'map/monde'}, PIN | {'extra': 1}, {'map': PIN['map'], 'x': 0.1}):
        response = live.client.post(url(live), headers=auth(live, 'alice'), json=note(kind='place', pin=pin))
        assert response.status_code == 422, pin
    assert live.client.get(url(live), headers=auth(live, 'alice'), params={'map': 'map/monde'}).status_code == 422
