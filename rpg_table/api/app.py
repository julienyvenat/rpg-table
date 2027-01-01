from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager, suppress
import hmac
import os
import re
from pathlib import Path
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Request, Query, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import text
from sqlalchemy.engine import make_url
from starlette.exceptions import HTTPException
from starlette.concurrency import run_in_threadpool
from starlette.requests import HTTPConnection
from starlette.routing import Route

from rpg_table.auth import IdentityVerifier, bearer
from rpg_table.config import Settings
from rpg_table.errors import TableError, envelope, request_id
from rpg_table.logging_utils import CONTEXT, JOURNAL, STARTED_AT, begin, bind, log_event, propagate_request_id
from rpg_table.hub import Hub, witnessed
from rpg_table.mcp.server import create_mcp
from rpg_table.realtime import Rooms, Chat, ObserverSay, deliver_outbox
from rpg_table.store import Store
from rpg_table.state import Update
from rpg_table.dice import RollCommand, RollCorrection
from rpg_table.drawings import GmPointer
from rpg_table.battlemap import MapPatch, FogPatch, TokenCreate, TokenPatch, Versioned, Move
from rpg_table.combat import Start, Spend
from rpg_table.scene3d import AMBIANCE as scene3d_names, ELEMENT as scene3d_element, STATE as scene3d_state
from rpg_table.vision_store import map_key, AmbianceSet, LightToggle, PropSet, TerrainUpdate, WallsUpdate, ExplorationEdit
from rpg_table.doors import DoorUpdate, DoorUse
from rpg_table.table_modes import ModeSet, FogUpdate, NotesUpdate, ElementCreate, ElementPatch, EffectsSet
from rpg_table.actions import AgentSetup, ActionCommand, Operation, RosterSync
from rpg_table.guard import Correction
from rpg_table.keep_alive import KeepAlive
from rpg_table.preparation import Preparation, PrepareCommand
from rpg_table.health_light import ReportCommand, report
from rpg_table.rules import RulesCommand, ReferralDecision, ClockCommand, ConditionCommand, ConditionChange, ConcentrationEnd
from rpg_table.measures import Measure
from rpg_table.ranges import RangeAsk, RangeCheck, RangeDecision
from rpg_table.one_click import DiceModeUpdate
from rpg_table.table_modes import PlayerDrawingSet, RangeRequestsSet, ScreenSet
from rpg_table.zones import Apply, Cancel, MoveZone, Placement, Reveal, Submit, TemplateQuery

def create_app(settings: Settings | None = None, *, hub_transport=None, identity_transport=None, sources=None, bridge_transport=None) -> FastAPI:
    settings = settings or Settings.from_env()
    database = make_url(settings.database_url)
    if database.drivername.startswith('sqlite') and database.database not in (None, '', ':memory:'):
        Path(database.database).parent.mkdir(parents=True, exist_ok=True)
    store = Store(settings.database_url)
    hub = Hub(settings, transport=hub_transport)
    identity = IdentityVerifier(settings, transport=identity_transport)
    from rpg_table.sources import Sources
    sources = sources or Sources(settings, hub=hub)
    rooms = Rooms(identity, hub, store, sources)
    from rpg_table.browser import Browser
    browser = Browser(settings, identity, transport=hub.transport)
    rooms.browser = hub.browser = browser
    from rpg_table.agent_client import AgentClient
    from rpg_table.agents import Agents
    agents = Agents(rooms, AgentClient(settings, sources, transport=bridge_transport))
    rooms.agents = agents
    from rpg_table.human import Human
    human = Human(agents)
    agents.human_controller = rooms.human = human
    preparation = Preparation(agents, browser.origin + '/tv')
    rooms.preparation = preparation
    from rpg_table.rules import Resolver, RulesGateway
    resolver = Resolver(rooms, RulesGateway(rooms))
    rooms.resolver = resolver
    from rpg_table.zones import Zones
    zones = Zones(rooms, resolver)
    rooms.zones = zones
    from rpg_table.measures import Measures
    measures = Measures(rooms, zones)
    rooms.measures = measures
    from rpg_table.drawings import Drawings
    drawings = Drawings(rooms)
    rooms.drawings = drawings
    from rpg_table.voice_chat import VoiceChat
    rooms.voice_chat = VoiceChat(rooms, settings)  # Chat vocal, lot 0 : signalisation WebRTC et identifiants TURN
    from rpg_table.ranges import Ranges
    ranges = Ranges(rooms)
    rooms.ranges = ranges
    from rpg_table.one_click import OneClick
    one_click = rooms.one_click = OneClick(rooms)  # jets en un clic, lot 1 : jets de la fiche, mode de dés mémorisé
    from rpg_table.console import Console
    console = Console(rooms)
    rooms.console = preparation.console = console
    from rpg_table.guard import TableGuard
    rooms.guard = TableGuard(rooms)  # carte X, « Corriger », « Annuler le dernier tour » (garde-fous lots 2 et 3)
    hub.gate = console.gate
    from rpg_table.scenes import Scenes
    scenes = Scenes(rooms)
    rooms.scenes = scenes
    from rpg_table.claude_gm import ClaudeGm
    claude = rooms.claude = ClaudeGm(rooms, console)
    from rpg_table.turn_pause import TurnPauses
    rooms.turn_pauses = TurnPauses(rooms)  # pause du tour d'un joueur déconnecté (messages guidés, lot 2)
    from rpg_table.health_light import HealthLight
    light = rooms.light = HealthLight(rooms)
    mcp = create_mcp(lambda: app)
    # Page santé lot 1 : version déployée et jeton du collecteur (vide = ni métriques ni journaux).
    version = os.environ.get('RPG_VERSION') or None
    sante_token = os.environ.get('RPG_SANTE_TOKEN', '').encode()
    allowed_hosts = ['localhost', 'localhost:*', '127.0.0.1', '127.0.0.1:*', '[::1]', '[::1]:*']
    allowed_hosts.extend(h.strip() for h in os.environ.get('TABLE_ALLOWED_HOSTS', '').split(',') if h.strip())
    mcp_app = mcp.streamable_http_app(json_response=True, stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts, allowed_origins=list(settings.allowed_origins)))

    @asynccontextmanager
    async def lifespan(app):
        worker = asyncio.create_task(deliver_outbox(hub, store))
        agents.start()
        claude.start()
        light.start()
        recovery.start()
        try:
            async with mcp_app.router.lifespan_context(mcp_app):
                yield
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker
            await agents.close()
            await claude.close()
            await light.close()
            await recovery.close()
            await scenes.close()  # préchargements et suivi d'usage en cours
            await rooms.close()
            for transport in (hub.transport, getattr(sources, 'transport', None)):
                if isinstance(transport, KeepAlive):
                    await transport.shut()
            store.engine.dispose()

    async def session_context(request: HTTPConnection):
        # Every /sessions/{…}/… route tags its log lines with the game it acts on.
        found = re.search(r'/sessions/\{(\w+)\}', getattr(request.scope.get('route'), 'path', ''))
        if found:
            bind(session_id=request.path_params.get(found.group(1)))

    propagate_request_id()
    app = FastAPI(title='rpg-table', version='0.1.0', docs_url='/api/docs', redoc_url=None,
                  openapi_url='/api/openapi.json', lifespan=lifespan, dependencies=[Depends(session_context)])
    app.state.mcp, app.state.store, app.state.hub = mcp, store, hub
    app.state.identity, app.state.rooms, app.state.settings = identity, rooms, settings
    app.state.sources, app.state.agents, app.state.human = sources, agents, human
    app.state.browser, app.state.preparation = browser, preparation
    app.state.resolver = resolver
    app.state.zones = zones
    app.state.measures = measures
    app.state.drawings = drawings
    app.state.console = console
    app.state.claude = claude
    app.state.light = light
    app.state.health = {}

    def response(error, rid, headers=None):
        return JSONResponse(envelope(error, rid), status_code=error.status, headers=headers)

    @app.middleware('http')
    async def correlation(request, call_next):
        rid = request_id(request.headers.get('x-request-id'))
        request.state.request_id = rid
        started = monotonic()
        token = begin(rid)
        try:
            try:
                result = await call_next(request)
            except Exception:
                result = response(TableError(500), rid)
            result.headers['X-Request-ID'] = rid
            if request.url.path.startswith(('/api/v1/', '/auth/', '/sessions/')) or request.url.path == '/mcp':
                result.headers['Cache-Control'] = 'no-store'
            elif request.url.path.startswith('/static/') and result.status_code == 200:
                # ART-4 : bundle et feuilles publics, sans donnée de compte ; un préchargement depuis le hub sert la table ensuite.
                result.headers['Cache-Control'] = 'public, max-age=300'
            # Fixed field allowlist: never serialize URLs, exceptions, bodies or headers.
            log_event('http.completed', 'Request completed', request_id=rid, method=request.method,
                route=getattr(request.scope.get('route'), 'path', 'unmatched'),
                status=result.status_code, duration_ms=round((monotonic() - started) * 1000, 2))
        finally:
            CONTEXT.reset(token)
        return result

    @app.exception_handler(TableError)
    async def table_error(request, error):
        headers = {'WWW-Authenticate': 'Bearer'} if error.status == 401 else {'Retry-After': '1'} if error.status == 429 else None
        return response(error, request.state.request_id, headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        return response(TableError(422), request.state.request_id)

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        return response(TableError(error.status_code), request.state.request_id, error.headers)

    async def actor(request):
        return await browser.actor(request)

    def viewer(principal, role='player'):
        """Whose vision applies on a map with walls: the party (None) for a paired TV or a GM, else the player's own,
        even when they ask for the TV view (it never adds what their characters do not see)."""
        from rpg_table.hub import public_screen
        return None if public_screen(principal) or role == 'gm' else principal['sub']

    def query(request, allowed):
        if any(key not in allowed or len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise TableError(422)

    from rpg_table.api.browser import attach_browser
    attach_browser(app, browser)

    from rpg_table.media_events import attach_media
    from rpg_table.media_recovery import attach_pending
    recovery = attach_pending(app, rooms, actor, query, attach_media(app, rooms, actor, query))
    from rpg_table.presentation import attach_presentation
    attach_presentation(app,rooms,actor,query)

    from rpg_table.voice import attach_voice
    attach_voice(app, rooms, actor, query)
    from rpg_table.voice_transcription import attach_voice_transcription
    attach_voice_transcription(app, rooms, actor, query)  # Chat vocal, lot 3 : échange privé dit au MJ IA, retranscrit

    from rpg_table.transcription import attach_transcription
    attach_transcription(app, rooms, actor, query)  # saisie vocale (CDC Saisie vocale avec Whisper, lot 2)
    from rpg_table.session_recording import attach_session_recording
    attach_session_recording(app, rooms, actor, query)  # saisie vocale, lot 5 : transcription de la séance après coup

    from rpg_table.ambiance import attach_ambiance
    attach_ambiance(app, rooms, actor, query, settings)

    from rpg_table.api.human import attach_human
    attach_human(app, rooms, actor, query, human)

    from rpg_table.console import attach_console
    attach_console(app, rooms, actor, query, console)

    from rpg_table.memory import attach_memory
    attach_memory(app, rooms, actor, query, console)

    from rpg_table.claude_gm import attach_claude
    attach_claude(app, rooms, actor, query, claude)

    from rpg_table.hidden_rolls import attach_hidden_rolls
    attach_hidden_rolls(app, rooms, actor, query)
    from rpg_table.loot import attach_loot
    attach_loot(app, rooms, actor, query)  # écran du butin (CDC Butin, lot 1)
    from rpg_table.market import attach_market
    attach_market(app, rooms, actor, query)  # étal du marchand (CDC Butin, lot 4)

    from rpg_table.notebook import attach_notebook
    attach_notebook(app, rooms, actor, query)  # carnet du joueur (CDC Carnet du joueur, lot 1)

    from rpg_table.recap import attach_recap
    attach_recap(app, rooms, actor, query)

    from rpg_table.scenes import attach_scenes
    attach_scenes(app, rooms, actor, query, scenes)
    from rpg_table.random_tables import attach_random_tables
    attach_random_tables(app, rooms, actor, query, scenes)  # bouton de tirage du MJ (CDC Tables aléatoires, lot 3)

    from rpg_table.world_map import attach_world_map
    attach_world_map(app, rooms, actor, query)  # mappemonde et cartes du codex (CDC Carte du monde, lot 1)

    from rpg_table.npc_speech import NpcVoices, attach_npc_speech
    rooms.npc_voices = NpcVoices(rooms, scenes, app.state.voice)
    attach_npc_speech(app, rooms, actor, query, rooms.npc_voices)

    def sante(request):
        """Jeton du collecteur comparé à temps constant ; un jeton serveur vide n'ouvre jamais rien."""
        given = request.headers.get('x-sante-token', '').encode()
        return bool(sante_token) and hmac.compare_digest(given, sante_token)

    def database_check():
        started = monotonic()
        try:
            with app.state.store.engine.connect() as connection:
                connection.execute(text('SELECT 1'))
            status = 'ok'
        except Exception:
            # Aucun texte d'exception dans la réponse : l'état et la latence suffisent.
            status = 'down'
        return {'status': status, 'latency_ms': round((monotonic() - started) * 1000)}

    @app.get('/healthz', include_in_schema=False)
    async def healthz(request: Request):
        health = app.state.health
        # Résultat gardé 10 s : les sondes rapprochées (Docker, collecteur) ne touchent la base qu'une fois.
        if not health or monotonic() - health['at'] >= 10:
            health.update(at=monotonic(), dependencies={'database': await run_in_threadpool(database_check)})
        dependencies = health['dependencies']
        body = {'status': 'ok' if all(d['status'] == 'ok' for d in dependencies.values()) else 'degraded',
                'service': 'rpg-table', 'version': version, 'started_at': STARTED_AT, 'dependencies': dependencies}
        if sante(request):
            # Lu sur la boucle d'événements, comme les salles elles-mêmes.
            body['metrics'] = {'connections': rooms.connections(), 'timings': rooms.timings.summary()}
        return body

    @app.get('/healthz/journaux', include_in_schema=False)
    def journaux(request: Request):
        # Sans le bon jeton, la même réponse qu'une route inconnue, avant toute validation des paramètres.
        if not sante(request):
            raise TableError(404)
        query(request, {'after', 'limit'})
        try:
            after, limit = int(request.query_params.get('after', 0)), int(request.query_params.get('limit', 1000))
        except ValueError:
            raise TableError(422) from None
        if after < 0 or not 1 <= limit <= 5000:
            raise TableError(422)
        return Response(content=JOURNAL.read(after, limit), media_type='application/json')

    @app.post('/api/v1/sessions/{ident}/table', status_code=201)
    async def create_table(ident: UUID, request: Request):
        query(request, set())
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='write', gm=True)
        return store.create(str(ident), context['campaign_ref'])

    @app.post('/api/v1/sessions/{ident}/prepare')
    async def prepare(ident: UUID, request: Request, body: PrepareCommand | None = None):
        """« Prépare-toi » (OT-1/OT-2) : idempotent, ne refait que ce qui manque. Appelé par le hub pour l'hôte."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await preparation.prepare(principal, str(ident), body or PrepareCommand(), request.state.request_id,
                                         stand_in=rooms.stand_in(str(ident)) == principal['sub'])

    @app.post('/api/v1/sessions/{ident}/reports', status_code=202)
    async def report_problem(ident: UUID, body: ReportCommand, request: Request):
        """« Signaler un problème » (messages d'erreur guidés, lot 4) : transmis au hub, lu par l'admin seul."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await report(hub, principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/prepare')
    async def preparation_status(ident: UUID, request: Request):
        query(request, set())
        return await preparation.status(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/state')
    async def state(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en'):
        query(request, {'lang'})
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        # Read by the AI GM (MCP `get_table_state`): no drawing of the GM's clouds, the screens get it over the WebSocket.
        snapshot = store.snapshot(str(ident), context['campaign_ref'], role=context['role'], subject=viewer(principal))
        return snapshot | {
            'lang': lang, 'session_id': str(ident), 'campaign_ref': context['campaign_ref'],
            'universe_ref': context['universe_ref'], 'edition_id': context['edition_id'],
            'session_state': context['session']['state'], 'gm_type': context['gm_type']}

    @app.put('/api/v1/sessions/{ident}/state')
    async def replace_state(ident: UUID, body: Update, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.replace_state(principal, str(ident), body, request.state.request_id)

    async def map_command(ident, body, request, action, token=None):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.battlemap(principal, str(ident), body, request.state.request_id,
            action=action, token_id='token/' + str(token) if token else None)

    @app.patch('/api/v1/sessions/{ident}/map')
    async def map_update(ident: UUID, body: MapPatch, request: Request):
        return await map_command(ident, body, request, 'map')

    # PUT replaces the NAS always-hidden areas; PATCH (lot 1, below) toggles the fog and its revealed areas.
    @app.put('/api/v1/sessions/{ident}/fog')
    async def fog_hidden_replace(ident: UUID, body: FogPatch, request: Request):
        return await map_command(ident, body, request, 'fog')

    @app.post('/api/v1/sessions/{ident}/tokens')
    async def token_create(ident: UUID, body: TokenCreate, request: Request):
        return await map_command(ident, body, request, 'create')

    @app.patch('/api/v1/sessions/{ident}/tokens/{token}')
    async def token_update(ident: UUID, token: UUID, body: TokenPatch, request: Request):
        return await map_command(ident, body, request, 'patch', token)

    @app.delete('/api/v1/sessions/{ident}/tokens/{token}')
    async def token_delete(ident: UUID, token: UUID, body: Versioned, request: Request):
        return await map_command(ident, body, request, 'delete', token)

    @app.post('/api/v1/sessions/{ident}/tokens/{token}/move')
    async def token_move(ident: UUID, token: UUID, body: Move, request: Request):
        return await map_command(ident, body, request, 'move', token)

    @app.get('/api/v1/sessions/{ident}/tokens/{token}/path')
    async def token_path(ident: UUID, token: UUID, x: int, y: int, request: Request):
        """Lot 6 (MV-26) : trajet proposé pour un déplacement, qui contourne les murs (A*)."""
        query(request, {'x', 'y'})
        principal = await actor(request)
        rooms.rate_preview(principal['sub'])  # asked while a token is dragged: the moves keep their own bucket
        return await rooms.path(principal, str(ident), 'token/' + str(token), x, y, request.state.request_id)

    async def vision_command(ident, body, request, action):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.vision_command(principal, str(ident), body, request.state.request_id, action=action)

    # Murs, portes, vision (lot 3) : murs de la carte courante et mémoire d'exploration, MJ seulement.
    @app.put('/api/v1/sessions/{ident}/walls')
    async def walls_replace(ident: UUID, body: WallsUpdate, request: Request):
        return await vision_command(ident, body, request, 'walls.update')

    # Mesure des distances, lot 4 (MD-15) : terrain difficile de la carte courante, dessiné par le MJ en partie.
    @app.put('/api/v1/sessions/{ident}/terrain')
    async def terrain_replace(ident: UUID, body: TerrainUpdate, request: Request):
        return await vision_command(ident, body, request, 'terrain.update')

    @app.get('/api/v1/sessions/{ident}/walls')
    async def walls_read(ident: UUID, request: Request):
        query(request, set())
        # A GM read (role checked by gm=True): the AI GM reads it with its table:read token.
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read', gm=True, running=False)
        return store.walls_view(str(ident), context['campaign_ref'])

    @app.get('/api/v1/sessions/{ident}/vision/party')
    async def vision_party(ident: UUID, request: Request):
        """MV-29 : ce que perçoit chaque personnage (lumière, créatures vues ou en silhouette, portes connues), pour le
        MJ IA qui voit tout mais ne raconte que cela. MJ courant."""
        query(request, set())
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read', gm=True, running=False)
        return store.party_vision(str(ident), context['campaign_ref'])

    @app.post('/api/v1/sessions/{ident}/vision/explored')
    async def vision_explored(ident: UUID, body: ExplorationEdit, request: Request):
        return await vision_command(ident, body, request, 'vision.explore')

    # Éclairage (lot 4) : ambiance de la carte courante (MJ), lumières allumées ou éteintes (MJ, joueur pour la sienne).
    @app.post('/api/v1/sessions/{ident}/ambiance')
    async def ambiance_set(ident: UUID, body: AmbianceSet, request: Request):
        return await vision_command(ident, body, request, 'ambiance.set')

    @app.post('/api/v1/sessions/{ident}/lights/toggle')
    async def light_toggle(ident: UUID, body: LightToggle, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.light_command(principal, str(ident), body, request.state.request_id)

    # Portes (lot 5) : le MJ ouvre, ferme, verrouille ou révèle ; un joueur ouvre d'un clic, crochète ou force.
    @app.post('/api/v1/sessions/{ident}/doors')
    async def door_update(ident: UUID, body: DoorUpdate, request: Request):
        return await vision_command(ident, body, request, 'door.update')

    @app.post('/api/v1/sessions/{ident}/doors/use')
    async def door_use(ident: UUID, body: DoorUse, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.door_command(principal, str(ident), body, request.state.request_id)

    # Cartes en 3D (lot 2) : le MJ donne un état à un élément mobile (coffre, rocher) ; les images passent par la table,
    # rôle par rôle : l'ambiance en cours et les calques que l'écran a le droit de recevoir, rien d'autre.
    @app.post('/api/v1/sessions/{ident}/scene3d/props')
    async def scene3d_prop(ident: UUID, body: PropSet, request: Request):
        return await vision_command(ident, body, request, 'scene3d.prop')

    async def scene3d_snapshot(ident, request, view):
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        role = 'player' if view == 'tv' else context['role']
        snapshot = store.snapshot(str(ident), context['campaign_ref'], role=role, subject=viewer(principal, context['role']))
        found = store.map_scene(context['campaign_ref'], map_key(snapshot))
        if not snapshot.get('scene3d') or found is None:
            raise TableError(404)
        return principal, context, role, snapshot, found[1]

    async def scene3d_bytes(ident, request, context, scene, picture):
        import hashlib
        cached = store.scene_files.get(picture['sha256'])
        if cached is None:
            raw, mime = await rooms.sources.map_file(scene['source'], picture['file'], context, request.state.request_id)
            if hashlib.sha256(raw).hexdigest() != picture['sha256']:
                raise TableError(503)  # the codex gave another file than the one this map was described with
            if len(raw) <= 2 * 1048576:
                store.scene_files[picture['sha256']] = raw, mime
                while len(store.scene_files) > 32:
                    store.scene_files.popitem(last=False)
        else:
            raw, mime = cached
        return raw, mime

    @app.get('/api/v1/sessions/{ident}/scene3d/base')
    async def scene3d_base(ident: UUID, request: Request, ambiance: str = Query(pattern=scene3d_names), view: Literal['default', 'tv'] = 'default'):
        query(request, {'ambiance', 'view'})
        principal, context, role, snapshot, scene = await scene3d_snapshot(ident, request, view)
        picture = next((item for item in scene['ambiances'] if item['name'] == ambiance), None)
        if picture is None:
            raise TableError(404)
        raw, mime = await scene3d_bytes(ident, request, context, scene, picture)
        from rpg_table.fog import mask, needed
        if role != 'gm' and (needed(snapshot['fog']) or 'vision' in snapshot):
            # Like a 2D map: fogged and unexplored cells are erased from the bytes themselves.
            raw, mime = mask(raw, snapshot['map'], snapshot['fog'], (snapshot.get('vision') or {}).get('cells'))
        await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get('/api/v1/sessions/{ident}/scene3d/layer')
    async def scene3d_layer(ident: UUID, request: Request, ambiance: str = Query(pattern=scene3d_names),
                            element: str = Query(pattern=scene3d_element), state: str | None = Query(default=None, pattern=scene3d_state),
                            view: Literal['default', 'tv'] = 'default'):
        query(request, {'ambiance', 'element', 'state', 'view'})
        principal, context, role, snapshot, scene = await scene3d_snapshot(ident, request, view)
        # Only a layer the audience's own view holds, in the ambiance it shows: the view is the permission.
        shown = snapshot['scene3d']
        if ambiance != shown['ambiance'] or not any(item['element'] == element and item['state'] == state for item in shown['layers']):
            raise TableError(404)
        layer = next(item for item in scene['layers'] if item['element'] == element and item['state'] == state)
        picture = layer['files'].get(ambiance)
        if picture is None:
            raise TableError(404)
        raw, mime = await scene3d_bytes(ident, request, context, scene, picture)
        await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    async def combat_command(ident, body, request, action):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.combat(principal, str(ident), body, request.state.request_id, action=action)

    @app.post('/api/v1/sessions/{ident}/combat/start')
    async def combat_start(ident: UUID, body: Start, request: Request):
        return await combat_command(ident, body, request, 'combat.start')

    @app.get('/api/v1/sessions/{ident}/combat/readiness')
    async def combat_readiness(ident: UUID, request: Request):
        """YVE-543 : pions prêts à combattre, signalés au MJ avant « Lancer l'initiative »."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.combat_readiness(principal, str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/combat/next')
    async def combat_next(ident: UUID, body: Versioned, request: Request):
        return await combat_command(ident, body, request, 'combat.next')

    @app.post('/api/v1/sessions/{ident}/combat/end')
    async def combat_end(ident: UUID, body: Versioned, request: Request):
        return await combat_command(ident, body, request, 'combat.end')

    @app.post('/api/v1/sessions/{ident}/combat/end-turn')
    async def combat_end_turn(ident: UUID, body: Versioned, request: Request):
        return await combat_command(ident, body, request, 'combat.end_turn')

    @app.post('/api/v1/sessions/{ident}/combat/spend')
    async def combat_spend(ident: UUID, body: Spend, request: Request):
        return await combat_command(ident, body, request, 'combat.spend')

    async def display_command(ident, body, request, action, element=None):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.display(principal, str(ident), body, request.state.request_id,
            action=action, element_id='element/' + str(element) if element else None)

    @app.post('/api/v1/sessions/{ident}/mode')
    async def mode_set(ident: UUID, body: ModeSet, request: Request):
        return await display_command(ident, body, request, 'mode.set')

    @app.patch('/api/v1/sessions/{ident}/fog')
    async def fog_update(ident: UUID, body: FogUpdate, request: Request):
        return await display_command(ident, body, request, 'fog.update')

    @app.patch('/api/v1/sessions/{ident}/notes')
    async def notes_update(ident: UUID, body: NotesUpdate, request: Request):
        return await display_command(ident, body, request, 'notes.update')

    # Effets visuels de combat (lot 5, EV-7) : effets de la séance activés ou coupés, animations réduites, rejeu.
    @app.patch('/api/v1/sessions/{ident}/effects')
    async def effects_set(ident: UUID, body: EffectsSet, request: Request):
        return await display_command(ident, body, request, 'effects.set')

    # Écran salle (lot 1, ES-8) : le MJ impose une image, une carte ou un document, zoome, met en pause ou rend le suivi.
    @app.put('/api/v1/sessions/{ident}/screen')
    async def screen_set(ident: UUID, body: ScreenSet, request: Request):
        return await display_command(ident, body, request, 'screen.set')

    @app.post('/api/v1/sessions/{ident}/effects/replay')
    async def effects_replay(ident: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.replay(principal, str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/elements')
    async def element_create(ident: UUID, body: ElementCreate, request: Request):
        return await display_command(ident, body, request, 'element.create')

    @app.patch('/api/v1/sessions/{ident}/elements/{element}')
    async def element_update(ident: UUID, element: UUID, body: ElementPatch, request: Request):
        return await display_command(ident, body, request, 'element.update', element)

    @app.delete('/api/v1/sessions/{ident}/elements/{element}')
    async def element_delete(ident: UUID, element: UUID, body: Versioned, request: Request):
        return await display_command(ident, body, request, 'element.delete', element)

    @app.post('/api/v1/sessions/{ident}/resolve')
    async def rules_resolve(ident: UUID, body: RulesCommand, request: Request):
        """Moteur de règles (lot 9) : contexte complet envoyé à rpg-rules, dés de la table ou vrais dés, effets appliqués."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.resolve(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/referrals')
    async def rules_referrals(ident: UUID, request: Request, status: Literal['open', 'decided', 'dismissed'] | None = None,
                              limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        """Effets renvoyés au MJ pendant la partie (RM-31) : MJ et console de l'hôte seulement."""
        query(request, {'status', 'limit', 'offset'})
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read',
                                      gm=True, running=False)
        store.snapshot(str(ident), context['campaign_ref'], role='gm')
        items, total = resolver.referrals(str(ident), status, limit, offset)
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}

    @app.post('/api/v1/sessions/{ident}/referrals/{referral}/decision')
    async def rules_referral_decision(ident: UUID, referral: UUID, body: ReferralDecision, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.decide(principal, str(ident), str(referral), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/clock')
    async def rules_clock(ident: UUID, body: ClockCommand, request: Request):
        """Horloge de jeu en secondes (RM-21 à RM-23) : avance, ellipse, repos, affichage."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.clock(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/zones/catalog')
    async def zones_catalog(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en'):
        """Formes de zone du système de règles et grille de la carte (CDC Zones d'effet, ZE-5, ZE-6)."""
        query(request, {'lang'})
        return await zones.catalog(await actor(request), str(ident), request.state.request_id, lang)

    @app.post('/api/v1/sessions/{ident}/zones/template')
    async def zones_template(ident: UUID, body: TemplateQuery, request: Request):
        """Forme, taille et portée d'un sort pour son lanceur, lues dans la recette par rpg-rules."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.spell_template(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones/check')
    async def zones_check(ident: UUID, body: Placement, request: Request):
        """Arrêt du doigt (ZE-5b) : un appel à rpg-rules, portée et créatures touchées montrées à toute la salle."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.check(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones', status_code=201)
    async def zones_submit(ident: UUID, body: Submit, request: Request):
        """« Valider » (ZE-9) : refusé hors de portée ; le gabarit attend la liste confirmée par le MJ."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.submit(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/zones')
    async def zones_list(ident: UUID, request: Request, status: Literal['pending', 'applied', 'cancelled', 'active', 'ended'] | None = None,
                         limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                         view: Literal['default', 'tv'] = 'default'):
        """Gabarits validés : tous pour le MJ, les siens pour un joueur ; les zones actives visibles pour tous (ZE-12).
        `view=tv` : vue publique, même pour la télé ouverte avec le compte du MJ."""
        query(request, {'status', 'limit', 'offset', 'view'})
        items = await zones.list(await actor(request), str(ident), request.state.request_id, status, limit, offset, view)
        return {'items': items, 'limit': limit, 'offset': offset}

    @app.post('/api/v1/sessions/{ident}/measures')
    async def measures_put(ident: UUID, body: Measure, request: Request):
        """Arrêt du doigt sur la règle (CDC Mesure des distances, MD-1, MD-2) : un appel à rpg-rules ; privée par défaut,
        diffusée à la télé et à la salle seulement si elle est partagée (MD-8, MD-9)."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await measures.put(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/measures')
    async def measures_list(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        """Mesures partagées et les siennes ; `view=tv` : les partagées seulement."""
        query(request, {'view'})
        return {'items': await measures.list(await actor(request), str(ident), request.state.request_id, view)}

    @app.delete('/api/v1/sessions/{ident}/measures/{measure}', status_code=204)
    async def measures_delete(ident: UUID, measure: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        await measures.remove(principal, str(ident), str(measure), request.state.request_id)
        return Response(status_code=204)

    @app.get('/api/v1/sessions/{ident}/drawings')
    async def drawings_list(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        """Dessins épinglés (CDC Dessin et pointeur, DP-4) : ceux du groupe et ses dessins privés ; `view=tv` : ceux du groupe."""
        query(request, {'view'})
        return {'items': await drawings.list(await actor(request), str(ident), request.state.request_id, view)}

    @app.get('/api/v1/sessions/{ident}/drawings/plan')
    async def drawings_plan(ident: UUID, request: Request):
        """Lot 3 (DP-11) : le plan des joueurs pour le MJ IA, dessins épinglés partagés avec auteur et cases. MJ."""
        query(request, set())
        return {'items': await drawings.plan(await actor(request), str(ident), request.state.request_id)}

    @app.post('/api/v1/sessions/{ident}/pointer')
    async def pointer_show(ident: UUID, body: GmPointer, request: Request):
        """Lot 3 (DP-10) : le MJ IA pointe un point ou une porte de la carte, le signal de `pointer.show`. MJ."""
        query(request, set())
        return await drawings.point(await actor(request), str(ident), request.state.request_id, body)

    @app.post('/api/v1/sessions/{ident}/ranges')
    async def ranges_check(ident: UUID, body: RangeCheck, request: Request):
        """Portée quand on vise (CDC Mesure des distances, MD-7) : bande de chaque créature que l'appelant voit."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await ranges.check(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/roll-options')
    async def roll_options(ident: UUID, request: Request, token: str = Query(pattern=r'^token/[0-9a-f-]{36}$'),
                           lang: Literal['en', 'fr'] = 'en'):
        """Jets en un clic (JU-1) : jets de la fiche d'un personnage, pour son joueur ou le MJ."""
        query(request, {'token', 'lang'})
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await one_click.roll_options(principal, str(ident), token, lang, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/dice-mode')
    async def dice_mode_get(ident: UUID, request: Request):
        """JU-6 : mode de dés de la campagne, celui du joueur, et celui qui s'applique."""
        query(request, set())
        return await one_click.dice_mode(await actor(request), str(ident), request.state.request_id)

    @app.put('/api/v1/sessions/{ident}/dice-mode')
    async def dice_mode_put(ident: UUID, body: DiceModeUpdate, request: Request):
        """JU-6 : le MJ règle la campagne (`scope: campaign`), chaque joueur le sien (`scope: me`, `null` = celui de la campagne)."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await one_click.set_dice_mode(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/range-requests')
    async def range_request_ask(ident: UUID, body: RangeAsk, request: Request):
        """« Demander au MJ » (MD-12) : exception de portée pour une cible grisée."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await ranges.ask(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/range-requests')
    async def range_request_list(ident: UUID, request: Request,
                                 status: Literal['pending', 'accepted', 'refused', 'used'] | None = None):
        query(request, {'status'})
        return {'items': await ranges.list(await actor(request), str(ident), status, request.state.request_id)}

    @app.post('/api/v1/sessions/{ident}/range-requests/{item}/decision')
    async def range_request_decide(ident: UUID, item: UUID, body: RangeDecision, request: Request):
        """MD-13, MD-14 : le MJ accepte ou refuse d'un clic ; accordée, l'exception est notée au journal."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await ranges.decide(principal, str(ident), str(item), body, request.state.request_id)

    @app.patch('/api/v1/sessions/{ident}/range-requests')
    async def range_requests_set(ident: UUID, body: RangeRequestsSet, request: Request):
        """Le MJ ouvre ou coupe les demandes d'exception de portée pour la séance."""
        return await display_command(ident, body, request, 'range_requests.set')

    @app.patch('/api/v1/sessions/{ident}/player-drawing')
    async def player_drawing_set(ident: UUID, body: PlayerDrawingSet, request: Request):
        """Le MJ ouvre ou coupe le dessin et le pointage des joueurs pour la séance (CDC Dessin et pointeur, DP-9)."""
        return await display_command(ident, body, request, 'player_drawing.set')

    @app.post('/api/v1/sessions/{ident}/zones/{zone}/apply')
    async def zones_apply(ident: UUID, zone: UUID, body: Apply, request: Request):
        """Le MJ applique la liste corrigée (ZE-10) ; l'effet est résolu par le moteur de règles (ZE-11)."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.apply(principal, str(ident), str(zone), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones/{zone}/cancel')
    async def zones_cancel(ident: UUID, zone: UUID, body: Cancel, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.cancel(principal, str(ident), str(zone), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones/{zone}/move')
    async def zones_move(ident: UUID, zone: UUID, body: MoveZone, request: Request):
        """Le lanceur déplace une zone durable que les règles laissent déplacer (ZE-15), avec la même portée."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.move(principal, str(ident), str(zone), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones/{zone}/end')
    async def zones_end(ident: UUID, zone: UUID, body: Cancel, request: Request):
        """Le MJ, ou le joueur du lanceur, met fin à une zone durable (ZE-14)."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.end(principal, str(ident), str(zone), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/zones/{zone}/reveal')
    async def zones_reveal(ident: UUID, zone: UUID, body: Reveal, request: Request):
        """Le MJ révèle une zone cachée, ou la déclare découverte (ZE-17)."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await zones.reveal(principal, str(ident), str(zone), body, request.state.request_id)
    @app.get('/api/v1/sessions/{ident}/conditions/catalog')
    async def conditions_catalog(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en'):
        """États du système de règles de la partie (ET-0) : nom, texte, effets et fins décrits par rpg-rules."""
        query(request, {'lang'})
        return await resolver.condition_catalog(await actor(request), str(ident), lang, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/rules/module')
    async def rules_module(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en'):
        """Module de règles de la campagne (SR-3) : pastilles d'action, repos, dés, caractéristiques, compétences, pièces."""
        query(request, {'lang'})
        return await resolver.module(await actor(request), str(ident), lang, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/conditions')
    async def conditions_pose(ident: UUID, body: ConditionCommand, request: Request):
        """Poser un état (ET-1 à ET-3) : MJ, ou joueur depuis son personnage ; sauvegarde et immunités par rpg-rules."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.pose(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/conditions/reveal')
    async def conditions_reveal(ident: UUID, body: ConditionChange, request: Request):
        """Révéler un état caché aux joueurs (ET-11). MJ seulement."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.reveal(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/conditions/remove')
    async def conditions_remove(ident: UUID, body: ConditionChange, request: Request):
        """Retirer un état : par rpg-rules (états inclus), ou à la main si rpg-rules ne répond pas. MJ seulement."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.remove(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/conditions/due')
    async def conditions_due(ident: UUID, request: Request):
        """États d'une heure ou plus dont la durée est écoulée (ET-9) : le MJ décide de les retirer. MJ seulement."""
        query(request, set())
        return await resolver.due(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/concentration/end')
    async def concentration_end(ident: UUID, body: ConcentrationEnd, request: Request):
        """Concentration rompue (ET-7) : rpg-rules retire les états qui en dépendent. MJ, ou joueur du lanceur."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await resolver.end_concentration(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/party')
    async def party(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        from rpg_table.party import party_summary
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        role, subject = ('player', None) if view == 'tv' else (context['role'], principal['sub'])
        snapshot = store.snapshot(str(ident), context['campaign_ref'], role=role, subject=viewer(principal, context['role']))
        result = await party_summary(sources, hub, context, str(ident), snapshot, role, subject, request.state.request_id)
        await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        return result

    async def lifecycle_command(ident, body, request, action):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.lifecycle(principal, str(ident), body, request.state.request_id, action=action)

    @app.post('/api/v1/sessions/{ident}/pause')
    async def session_pause(ident: UUID, body: Versioned, request: Request):
        return await lifecycle_command(ident, body, request, 'session.pause')

    @app.post('/api/v1/sessions/{ident}/resume')
    async def session_resume(ident: UUID, body: Versioned, request: Request):
        return await lifecycle_command(ident, body, request, 'session.resume')

    @app.post('/api/v1/sessions/{ident}/end')
    async def session_end(ident: UUID, body: Versioned, request: Request):
        return await lifecycle_command(ident, body, request, 'session.end')

    @app.get('/api/v1/sessions/{ident}/lifecycle')
    async def session_lifecycle(ident: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        return store.lifecycle(str(ident), context['campaign_ref'], role=context['role'], subject=viewer(principal))

    @app.post('/api/v1/sessions/{ident}/agent-session')
    async def agent_setup(ident: UUID, body: AgentSetup, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.setup(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/agent-session/reconcile')
    async def agent_setup_reconcile(ident: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.reconcile_setup(principal, str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/agent-session')
    async def agent_binding(ident: UUID, request: Request):
        query(request, set())
        return await agents.binding(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/agent-session/roster')
    async def agent_roster(ident: UUID, request: Request):
        query(request, set())
        return await agents.roster(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/agent-session/roster')
    async def agent_roster_sync(ident: UUID, body: RosterSync, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.roster(principal, str(ident), request.state.request_id, body)

    @app.post('/api/v1/sessions/{ident}/actions', status_code=202)
    async def action_enqueue(ident: UUID, body: ActionCommand, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.enqueue(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/corrections', status_code=202)
    async def correction_enqueue(ident: UUID, body: Correction, request: Request):
        """« Corriger » (garde-fous GF-12) : un joueur signale une erreur du MJ IA en une phrase."""
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await rooms.guard.correct(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/actions')
    async def action_list(ident: UUID, request: Request,
            limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        query(request, {'limit', 'offset'})
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read', running=False)
        store.snapshot(str(ident), context['campaign_ref'])
        items, total = store.list_actions(str(ident), context['role'], limit, offset)
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}

    @app.get('/api/v1/sessions/{ident}/actions/{action}')
    async def action_read(ident: UUID, action: UUID, request: Request):
        query(request, set())
        return await agents.read(await actor(request), str(ident), str(action), request.state.request_id)

    @app.delete('/api/v1/sessions/{ident}/actions/{action}')
    async def action_cancel(ident: UUID, action: UUID, body: Operation, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.cancel(principal, str(ident), str(action), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/actions/{action}/events/refresh')
    async def action_events_refresh(ident: UUID, action: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.refresh_events(principal, str(ident), str(action), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/actions/{action}/reconcile')
    async def action_reconcile(ident: UUID, action: UUID, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await agents.reconcile(principal, str(ident), str(action), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/assets/{asset}/file')
    async def asset_file(ident: UUID, asset: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        role = 'player' if view == 'tv' else context['role']
        snapshot = store.snapshot(str(ident), context['campaign_ref'], role=role, subject=viewer(principal, context['role']))
        ref = 'media:asset/' + str(asset)
        is_map = snapshot['map']['asset_ref'] == ref
        if not is_map and not any(t['asset_ref'] == ref for t in snapshot['tokens']):
            raise TableError(404)
        try:
            raw, mime = await sources.file(ref, context, request.state.request_id,
                public=role != 'gm', kind='battlemap' if is_map else 'token')
        except TableError as error:
            if error.status == 422:
                raise TableError(404) from None
            raise
        from rpg_table.fog import mask, needed
        if is_map and role != 'gm' and (needed(snapshot['fog']) or 'vision' in snapshot):
            # Fogged and unexplored cells are erased from the bytes themselves, not just hidden by the client.
            raw, mime = mask(raw, snapshot['map'], snapshot['fog'], (snapshot.get('vision') or {}).get('cells'))
        await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get('/api/v1/sessions/{ident}/events')
    async def events(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en',
                     limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), after_seq: int = Query(0, ge=0)):
        query(request, {'lang', 'limit', 'offset', 'after_seq'})
        principal = await actor(request)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        store.snapshot(str(ident), context['campaign_ref'])
        items, total = store.messages(str(ident), after_seq, limit, offset, role=context['role'], subject=principal['sub'],
                                      seer=viewer(principal))
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'lang': lang}

    @app.get('/api/v1/sessions/{ident}/presence')
    async def presence(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en',
                       limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        query(request, {'lang', 'limit', 'offset'})
        await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read')
        room = rooms.rooms.get(str(ident))
        subjects = await rooms.subjects(room) if room else []
        return {'items': [{'subject': sub} for sub in subjects[offset:offset + limit]], 'total': len(subjects),
            'limit': limit, 'offset': offset, 'lang': lang}

    @app.get('/api/v1/sessions/{ident}/private-messages')
    async def private_messages(ident: UUID, request: Request, after_seq: int = Query(0, ge=0),
                               limit: int = Query(50, ge=1, le=200)):
        query(request, {'after_seq', 'limit'})
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read',
                                      gm=True, running=False)
        store.snapshot(str(ident), context['campaign_ref'], role='gm')
        return {'items': store.private_messages(str(ident), after_seq, limit), 'after_seq': after_seq, 'limit': limit}

    @app.get('/api/v1/sessions/{ident}/chat')
    async def chat_history(ident: UUID, request: Request, channel: Literal['adventure', 'ooc'] = 'adventure',
                           before_seq: int | None = Query(default=None, ge=1), limit: int = Query(default=50, ge=1, le=200)):
        query(request, {'channel', 'before_seq', 'limit'})
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read', running=False)
        store.snapshot(str(ident), context['campaign_ref'])
        # Private messages (lot 5) stay visible only to their author, their recipient and the GMs.
        return store.chat_history(str(ident), channel, before_seq=before_seq, limit=limit,
            role=context['role'], subject=context.actor['sub'])

    @app.post('/api/v1/sessions/{ident}/chat')
    async def chat(ident: UUID, body: Chat, request: Request):
        query(request, set())
        return await rooms.chat(await actor(request), str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/observer-chat')
    async def observer_chat_history(ident: UUID, request: Request, before_seq: int | None = Query(default=None, ge=1),
                                    limit: int = Query(default=50, ge=1, le=200)):
        """Chat des observateurs (OB-8, OB-9) : lu par les observateurs admis ; par les membres de la campagne une fois la
        séance terminée ; jamais par la télé, un jeton de service ni pendant la séance."""
        query(request, {'before_seq', 'limit'})
        principal = await actor(request)
        if principal.get('token_use') != 'user':
            raise TableError(403)
        context = await hub.authorize(principal, str(ident), request.state.request_id, permission='read', running=False)
        ended = store.session_ended(str(ident))
        if not context.get('observer') and not ended:
            raise TableError(403, code='observer_chat_closed')
        keep = (lambda at: witnessed(principal, at)) if context.get('observer') else None
        page = store.observer_history(str(ident), before_seq=before_seq, limit=limit, keep=keep)
        if not context.get('observer'):
            # Les membres lisent « un observateur » : le compte du hub d'un observateur ne leur est jamais donné.
            page['items'] = [{key: value for key, value in item.items() if key != 'actor_sub'} for item in page['items']]
        return page | {'readable': ended}

    @app.post('/api/v1/sessions/{ident}/observer-chat')
    async def observer_chat(ident: UUID, body: ObserverSay, request: Request):
        query(request, set())
        return await rooms.observer_chat(await actor(request), str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/rolls')
    async def roll(ident: UUID, body: RollCommand, request: Request):
        query(request, set())
        return await rooms.roll(await actor(request), str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/rolls/{roll}/correction')
    async def roll_correction(ident: UUID, roll: UUID, body: RollCorrection, request: Request):
        query(request, set())
        return await rooms.correct_roll(await actor(request), str(ident), str(roll), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/rolls')
    async def rolls(ident: UUID, request: Request, lang: Literal['en', 'fr'] = 'en',
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        query(request, {'lang', 'limit', 'offset'})
        context = await hub.authorize(await actor(request), str(ident), request.state.request_id, permission='read', running=False)
        store.snapshot(str(ident), context['campaign_ref'])
        items, total = store.rolls(str(ident), role=context['role'], limit=limit, offset=offset)
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset, 'lang': lang}

    @app.websocket('/api/v1/sessions/{ident}/ws')
    async def websocket(socket: WebSocket, ident: str):
        try:
            if str(UUID(ident)) != ident:
                raise ValueError()
        except ValueError:
            await socket.close(code=1008)
            return
        await rooms.connect(socket, ident)

    app.mount('/static', StaticFiles(directory=str(Path(__file__).resolve().parents[1] / 'static')), name='static')
    app.router.routes.append(Route('/mcp', endpoint=mcp_app, methods=['GET', 'POST', 'DELETE']))
    return app
