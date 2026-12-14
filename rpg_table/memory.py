"""Mémoire de campagne, vue du MJ (lot 3, MC-5 et MC-6) : la table relaie l'API REST mémoire du hub (rpg-hub#10).

Le hub reste la seule source de vérité : la table ne stocke rien, ne diffuse rien (ni WebSocket, ni événement de la
salle, ni outil MCP) et ne répond qu'à l'hôte, un MJ humain de la campagne (`Console.host`). Les joueurs, la TV et le MJ
IA n'y ont aucun accès. Le hub est appelé en service avec `acting_sub` = sujet du MJ ; un non-MJ y reçoit 404.
Hub indisponible : 503 générique, la partie continue (aucune autre route n'en dépend).
"""
from typing import Literal
from uuid import UUID

from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool, StrictInt

from rpg_table.errors import TableError, envelope
from rpg_table.schemas import Strict

Kind = Literal['fact', 'npc', 'promise', 'lead', 'place_visited', 'place_missed', 'summary']
Attitude = Literal['hostile', 'indifferent', 'friendly']
SUBJECT = r'^[a-z][a-z-]*:[a-z_]+/[A-Za-z0-9][A-Za-z0-9_.:-]{0,150}$'


class MemoryFields(Strict):
    kind: Kind
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(default='', max_length=4000)
    attitude: Attitude | None = None
    subject_ref: str | None = Field(default=None, pattern=SUBJECT, max_length=200)
    scene_ref: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal['open', 'closed'] = 'open'
    lang: Literal['en', 'fr'] = 'fr'


class MemoryAdd(MemoryFields):
    operation_id: UUID
    session_id: UUID | None = None


class MemoryCorrection(Strict):
    """Seuls les champs envoyés changent ; `removed` retire ou restaure ; l'entrée est ensuite protégée de l'IA (MC-6)."""
    expected_version: StrictInt = Field(ge=1)
    kind: Kind | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    text: str | None = Field(default=None, max_length=4000)
    attitude: Attitude | None = None
    subject_ref: str | None = Field(default=None, pattern=SUBJECT, max_length=200)
    scene_ref: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal['open', 'closed'] | None = None
    lang: Literal['en', 'fr'] | None = None
    removed: StrictBool | None = None


LIST_FILTERS = {'kind', 'status', 'session', 'q', 'corrected', 'include_removed', 'limit', 'offset'}


class CampaignMemory:
    def __init__(self, console):
        self.console, self.hub = console, console.hub

    @staticmethod
    def base(context):
        ref = context['campaign_ref']
        UUID(ref.removeprefix('campaign/'))
        return '/api/v1/campaigns/' + ref.removeprefix('campaign/')

    @staticmethod
    def own(context, entry):
        """Une entrée d'une autre campagne que celle de la partie n'est jamais rendue."""
        if not isinstance(entry, dict) or entry.get('campaign_ref') != context['campaign_ref']:
            raise TableError(503)
        return entry

    async def authorize(self, actor, session, rid, *, write=False):
        context = await self.console.host(actor, session, rid, write=write)
        if write:
            self.console.rooms.rate(actor['sub'])
        return context

    async def listing(self, actor, session, rid, params):
        context = await self.authorize(actor, session, rid)
        page = await self.hub.request('GET', self.base(context) + '/memory', rid, params=params, keep=(404, 422))
        try:
            for entry in page['items']:
                self.own(context, entry)
        except (KeyError, TypeError):
            raise TableError(503) from None
        return page

    async def overview(self, actor, session, rid):
        context = await self.authorize(actor, session, rid)
        return await self.hub.request('GET', self.base(context) + '/memory/overview', rid, keep=(404,))

    async def add(self, actor, session, body, rid):
        context = await self.authorize(actor, session, rid, write=True)
        payload = body.model_dump(mode='json', exclude={'operation_id', 'session_id'}) | {
            'acting_sub': actor['sub'], 'operation_id': str(body.operation_id)}
        if body.session_id:
            payload['session_id'] = str(body.session_id)
        return self.own(context, await self.hub.request('POST', self.base(context) + '/memory', rid, json=payload, keep=(404, 409, 422)))

    async def correct(self, actor, session, ident, body, rid):
        context = await self.authorize(actor, session, rid, write=True)
        payload = body.model_dump(mode='json', exclude_unset=True) | {'acting_sub': actor['sub']}
        # Rien ne part au hub pour une entrée d'une autre campagne que celle de la partie : le MJ de deux campagnes n'écrit pas
        # de l'une dans l'autre.
        found = await self.hub.request('GET', f'/api/v1/memory/{ident}', rid, keep=(404,))
        if not isinstance(found, dict) or found.get('campaign_ref') != context['campaign_ref']:
            raise TableError(404)
        try:
            entry = await self.hub.request('PATCH', f'/api/v1/memory/{ident}', rid, json=payload, keep=(404, 409, 422))
        except TableError as error:
            if error.status != 409:
                raise
            # Version périmée : l'entrée à jour accompagne le refus, pour que l'interface la recharge sans perdre la saisie.
            conflict = TableError(409, code='memory_version_conflict')
            try:
                conflict.current = self.own(context, await self.hub.request('GET', f'/api/v1/memory/{ident}', rid, keep=(404,)))
            except TableError:
                conflict.current = None
            raise conflict from None
        return self.own(context, entry)


def attach_memory(app, rooms, actor, query, console):
    from fastapi import Query, Request
    memory = CampaignMemory(console)
    app.state.memory = memory
    prefix = '/api/v1/sessions/{ident}/console/memory'

    @app.get(prefix)
    async def memory_list(ident: UUID, request: Request, kind: Kind | None = None, status: Literal['open', 'closed'] | None = None,
            session: UUID | None = None, q: str | None = Query(None, min_length=1, max_length=200), corrected: bool | None = None,
            include_removed: bool = False, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        query(request, LIST_FILTERS)
        params = {key: (str(value).lower() if isinstance(value, bool) else str(value)) for key, value in
            dict(kind=kind, status=status, session=session, q=q, corrected=corrected, include_removed=include_removed,
                 limit=limit, offset=offset).items() if value is not None}
        return await memory.listing(await actor(request), str(ident), request.state.request_id, params)

    @app.get(prefix + '/overview')
    async def memory_overview(ident: UUID, request: Request):
        query(request, set())
        return await memory.overview(await actor(request), str(ident), request.state.request_id)

    @app.post(prefix, status_code=201)
    async def memory_add(ident: UUID, body: MemoryAdd, request: Request):
        query(request, set())
        return await memory.add(await actor(request), str(ident), body, request.state.request_id)

    @app.patch(prefix + '/{entry}')
    async def memory_correct(ident: UUID, entry: UUID, body: MemoryCorrection, request: Request):
        query(request, set())
        try:
            return await memory.correct(await actor(request), str(ident), entry, body, request.state.request_id)
        except TableError as error:
            if error.status == 409 and hasattr(error, 'current'):
                return JSONResponse(envelope(error, request.state.request_id) | {'current': error.current}, status_code=409)
            raise
