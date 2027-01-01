"""Carnet du joueur (CDC « Carnet du joueur », lot 1) : l'écran du carnet de la table.

Le navigateur n'a qu'un jeton d'audience `rpg-table` : la table relaie le carnet de rpg-characters au nom du joueur connecté
(`Sources.notebook`, en-tête `X-Acting-Sub`). Le sujet est celui du jeton vérifié, le personnage celui que le hub lui donne
dans cette partie : le client n'envoie jamais ni l'un ni l'autre. Les entrées ne passent que par la réponse REST adressée
au demandeur, jamais par l'état ni par un événement diffusé ; la seule trace dans la salle est l'avis `notebook.document`
(titre et identifiant) que reçoit le destinataire d'un document remis par le MJ humain (CJ-4).
"""
from typing import Literal
from uuid import UUID

from fastapi import Query, Request, Response
from pydantic import Field

from rpg_table.errors import TableError
from rpg_table.schemas import Strict
from rpg_table.sources import Sources

KINDS = Literal['note', 'npc', 'place', 'quest', 'item', 'document']
CHARACTER = r'^character/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
MAP = r'^codex:map/[a-z0-9]+(?:[-_][a-z0-9]+)*$'


class Pin(Strict):
    """Épingle posée sur une carte du codex (CDC Carte du monde MO-14) : la carte et la position en fractions de l'image."""
    map: str = Field(pattern=MAP, max_length=200)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)


class NewNote(Strict):
    operation_id: UUID
    kind: KINDS = 'note'
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default='', max_length=20000)
    visibility: Literal['private', 'group', 'player'] = 'private'
    shared_with: str | None = Field(default=None, pattern=CHARACTER)
    pin: Pin | None = None
    from_draft: bool = False


class NoteChange(Strict):
    expected_version: int = Field(ge=1)
    kind: KINDS | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=20000)
    visibility: Literal['private', 'group', 'player'] | None = None
    shared_with: str | None = Field(default=None, pattern=CHARACTER)
    from_draft: bool = False


class NoteDraft(Strict):
    entry_id: str | None = Field(default=None, pattern=r'^notebook-entry/[0-9a-f-]{36}$')
    kind: KINDS = 'note'
    title: str = Field(default='', max_length=200)
    content: str = Field(default='', max_length=20000)


class Notebook:
    def __init__(self, rooms):
        self.rooms = rooms

    async def seat(self, actor, session_id, rid, *, permission, ended=False):
        """Le joueur connecté et son personnage dans cette partie : ni le MJ, ni la télé, ni un compte sans personnage.
        `ended` (lecture seule, YVE-544) : la séance peut être close ; le personnage est alors celui du membre au hub, les
        présents de la séance n'étant plus listés."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission=permission, running=not ended)
        if actor.get('token_use') != 'user' or context['role'] != 'player':
            raise TableError(403)
        if ended:
            ref = (await self.rooms.hub.members(context['campaign_ref'], rid)).get(actor['sub'], {}).get('character_ref')
            mine = [ref] if isinstance(ref, str) and ref.startswith('characters:character/') else []
        else:
            owners = await self.rooms.hub.owners(context, session_id, rid)
            mine = sorted(ref for ref, subject in owners.items() if subject == actor['sub'])
        if not mine:
            raise TableError(403)
        return context, Sources._uuid(mine[0], 'characters:character/')

    async def call(self, actor, session_id, rid, method, suffix, *, permission='state', where='book', params=None, body=None):
        context, character = await self.seat(actor, session_id, rid, permission=permission)
        path = {'book': f'/api/v1/characters/{character}/notebook',
                'group': '/api/v1/campaigns/' + context['campaign_ref'].removeprefix('campaign/') + '/notebook',
                'entry': '/api/v1/notebook'}[where] + suffix
        return await self.rooms.sources.notebook(method, path, actor['sub'], rid, params=params, body=body)

    async def pdf(self, actor, session_id, rid, *, lang, ink):
        """Le carnet entier du joueur en PDF, relayé tel quel : même résolution du joueur et du personnage que les autres
        routes, rien n'est écrit sur disque."""
        _, character = await self.seat(actor, session_id, rid, permission='read', ended=True)  # aussi après la fin
        return await self.rooms.sources.notebook_pdf(f'/api/v1/characters/{character}/notebook/pdf', actor['sub'], rid,
                                                      params={'lang': lang, 'ink': ink})

    async def document(self, actor, character_ref, operation_id, title, text, rid):
        """Le MJ humain remet un document : déposé dans le carnet privé de son destinataire, au nom du MJ. La réponse de
        rpg-characters n'est qu'un reçu ; un renvoi de la même opération ne crée pas de doublon."""
        character = Sources._uuid(character_ref, 'characters:character/')
        receipt = await self.rooms.sources.notebook('POST', f'/api/v1/characters/{character}/notebook', actor['sub'], rid,
            body={'operation_id': str(operation_id), 'kind': 'document', 'visibility': 'private', 'title': title, 'content': text})
        entry = receipt.get('id')
        if not isinstance(entry, str) or not entry.startswith('notebook-entry/'):
            raise TableError(503)
        return entry


def attach_notebook(app, rooms, actor, query):
    book = rooms.notebook = Notebook(rooms)

    @app.get('/api/v1/sessions/{ident}/notebook')
    async def notebook_list(ident: UUID, request: Request, scope: Literal['mine', 'group'] = 'mine',
                            q: str | None = Query(None, max_length=200), kind: KINDS | None = None,
                            pin_map: str | None = Query(None, alias='map', pattern=MAP, max_length=200), limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        """Mes entrées (et celles qu'on m'a partagées) ou le carnet de groupe ; `q` cherche sans casse ni accents ; `map`
        ne garde que les épingles d'une carte (codex:map/<slug>)."""
        query(request, {'scope', 'q', 'kind', 'map', 'limit', 'offset'})
        params = {key: value for key, value in (('q', q), ('kind', kind), ('map', pin_map), ('limit', limit), ('offset', offset))
                  if value not in (None, '')}
        return await book.call(await actor(request), str(ident), request.state.request_id, 'GET', '',
                               permission='read', where='book' if scope == 'mine' else 'group', params=params)

    @app.get('/api/v1/sessions/{ident}/notebook/pdf')
    async def notebook_pdf(ident: UUID, request: Request, lang: Literal['fr', 'en'] = 'fr',
                           ink: Literal['normal', 'light'] = 'normal'):
        """Exporter le carnet en PDF (CDC Exports PDF, PDF-3, PDF-4) : seul le joueur connecté obtient le sien."""
        query(request, {'lang', 'ink'})
        principal = await actor(request)
        rooms.rate(principal['sub'])
        content, disposition = await book.pdf(principal, str(ident), request.state.request_id, lang=lang, ink=ink)
        return Response(content, media_type='application/pdf', headers={
            'Content-Disposition': disposition, 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    async def run(ident, request, method, suffix, where, *, body=None, params=None):
        query(request, set(params or ()))
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await book.call(principal, str(ident), request.state.request_id, method, suffix, where=where,
                               body=None if body is None else body.model_dump(mode='json', exclude_unset=True), params=params)

    @app.post('/api/v1/sessions/{ident}/notebook', status_code=201)
    async def notebook_write(ident: UUID, body: NewNote, request: Request):
        return await run(ident, request, 'POST', '', 'book', body=body)

    @app.get('/api/v1/sessions/{ident}/notebook/drafts')
    async def draft_list(ident: UUID, request: Request):
        query(request, set())
        return await book.call(await actor(request), str(ident), request.state.request_id, 'GET', '/drafts', permission='read')

    @app.put('/api/v1/sessions/{ident}/notebook/drafts')
    async def draft_save(ident: UUID, body: NoteDraft, request: Request):
        return await run(ident, request, 'PUT', '/drafts', 'book', body=body)

    @app.delete('/api/v1/sessions/{ident}/notebook/drafts')
    async def draft_drop(ident: UUID, request: Request, entry_id: str | None = Query(None, pattern=r'^notebook-entry/[0-9a-f-]{36}$')):
        return await run(ident, request, 'DELETE', '/drafts', 'book', params={'entry_id': entry_id} if entry_id else {})

    @app.patch('/api/v1/sessions/{ident}/notebook/{entry}')
    async def notebook_change(ident: UUID, entry: UUID, body: NoteChange, request: Request):
        return await run(ident, request, 'PATCH', '/' + str(entry), 'entry', body=body)

    @app.delete('/api/v1/sessions/{ident}/notebook/{entry}')
    async def notebook_delete(ident: UUID, entry: UUID, request: Request, expected_version: int = Query(ge=1)):
        return await run(ident, request, 'DELETE', '/' + str(entry), 'entry', params={'expected_version': expected_version})

    return book
