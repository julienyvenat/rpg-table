"""Pupitre d'ambiance, lots 1 à 3 (CDC « Pupitre d'ambiance » v1.0, PA-1 à PA-3, PA-5 à PA-9, PA-13).

L'ambiance vit dans l'état versionné de la table (`state.ambiance`) : chaque écran la reçoit par `state.updated`, et une
reconnexion la retrouve dans son snapshot. Le serveur décide de l'ambiance ; les écrans font les fondus, les curseurs et
le ducking (`frontend/src/audio/mixer.ts`).

- Automatique par défaut (PA-1) : un changement de mode ou de phase de combat change l'ambiance (la fin d'un combat
  ramène l'exploration), et une scène lancée met son ambiance préparée (PA-2, lot 2) ; jamais une ambiance verrouillée
  par le MJ (PA-9).
- `ambiance.audio` : le MJ IA ne choisit que l'ambiance ou la piste, et jamais une ambiance verrouillée (409
  `ambiance_locked`) ; dans une campagne à MJ humain, il ne fait que suggérer (409 `human_gm_present`) ; l'hôte qui
  reprend la main suspend le MJ IA (409 `ai_gm_suspended`). Le pupitre (PA-8) est réservé au MJ humain : choix manuel, musique coupée ou relancée, verrou,
  curseurs de la TV. Un joueur et la TV n'y ont pas accès.
- `ambiance.sfx` : un bruitage joué une fois, événement éphémère sans `seq` (jamais rejoué à la reconnexion).
- La bibliothèque libre de rpg-media (lot 0) est relayée par la table ; si rpg-media manque, la partie continue sans son.
"""
from collections import OrderedDict
import re
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from pydantic import Field, StrictBool, model_validator

from rpg_table.battlemap import Versioned
from rpg_table.errors import TableError
from rpg_table.realtime import Room
from rpg_table.schemas import Strict
from rpg_table.state import AMBIANCES, TRACK, Ambiance, Volumes

SLUG = r'^[a-z0-9]+(?:-[a-z0-9]+)*$'
LIBRARY_TTL = 300
AUDIO_MAXIMUM = 16 * 1024 * 1024
RANGE = re.compile(r'^bytes=\d{0,12}-\d{0,12}$')


class AmbianceSet(Versioned):
    ambiance: Literal[AMBIANCES] | None = None
    track: str | None = Field(default=None, pattern=TRACK, max_length=120)
    music: Literal['playing', 'stopped'] | None = None
    locked: StrictBool | None = None
    tv: Volumes | None = None

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields:
            raise ValueError('Empty ambiance change')
        # Seule `track: null` a un sens (retour au choix selon l'ambiance) ; un autre champ nul ne change rien.
        if any(getattr(self, name) is None for name in fields - {'track'}):
            raise ValueError('Null ambiance field')
        return self


class Sfx(Strict):
    # Une commande renvoyée après une reconnexion garde son operation_id : le bruitage n'est joué qu'une fois.
    operation_id: UUID
    track: str = Field(pattern=TRACK, max_length=120)


def human(actor) -> bool:
    return actor.get('token_use') == 'user'


def follow_mode(previous, state: dict) -> dict:
    """PA-1 : nouveau mode, nouvelle ambiance (en fondu côté écrans) ; un combat qui commence joue l'ambiance de combat,
    sa fin ramène l'exploration (lot 2). Une ambiance verrouillée ne bouge pas (PA-9)."""
    before = previous or {}
    ambiance = state.get('ambiance')
    if ambiance is None or ambiance.get('locked'):
        return state
    fighting, fought = state.get('phase') == 'combat', before.get('phase') == 'combat'
    if state.get('mode') != before.get('mode', 'narration'):
        target = state['mode']
    elif fighting != fought:
        target = 'combat' if fighting else 'exploration'
    else:
        return state
    return dict(state, ambiance=dict(ambiance, ambiance=target, track=None, manual=False, scene_id=None))


def candidate_of(current: dict, ambiance: dict):
    from rpg_table.state import State
    state = {k: v for k, v in current.items() if k in State.model_fields}
    state['tokens'] = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]
    return State.model_validate(dict(state, ambiance=ambiance))


def apply(current: dict, command: AmbianceSet, actor, *, human_present=False) -> tuple[dict, dict]:
    """The new ambiance and the public `change`; the AI GM never overrides the human GM's lock or console, and only
    suggests when a human GM is present (lot 2)."""
    fields = command.model_fields_set - {'operation_id', 'expected_version'}
    ambiance = Ambiance.model_validate(current.get('ambiance') or {}).model_dump(mode='json')
    if not human(actor):
        if fields - {'ambiance', 'track'}:
            raise TableError(403, code='human_gm_required')
        if human_present:
            raise TableError(409, code='human_gm_present')
        if ambiance['locked']:
            raise TableError(409, code='ambiance_locked')
    if 'ambiance' in fields:
        ambiance.update(ambiance=command.ambiance, track=None)
    if 'track' in fields:
        ambiance['track'] = command.track
    if fields & {'ambiance', 'track'}:
        ambiance['manual'] = human(actor)
        ambiance['scene_id'] = None
        if human(actor):
            # Le MJ humain qui choisit une ambiance veut l'entendre ; le MJ IA ne relance jamais une musique coupée.
            ambiance['music'] = 'playing'
    if command.music is not None:
        ambiance['music'] = command.music
    if command.locked is not None:
        ambiance['locked'] = command.locked
    if command.tv is not None:
        ambiance['tv'] = command.tv.model_dump(mode='json')
    return candidate_of(current, ambiance), {'type': 'ambiance.audio', 'fields': sorted(fields)}


class AmbianceService:
    def __init__(self, rooms, *, transport=None):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.transport = transport
        self.catalog = None  # (expiry, body)
        self.played = OrderedDict()  # (session, sujet, operation_id) des bruitages déjà diffusés

    def room(self, session) -> Room:
        return self.rooms.rooms.setdefault(session, Room())

    async def change(self, actor, session, command: AmbianceSet, rid, *, view='default'):
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)  # la TV affiche, elle ne pilote rien, même ouverte avec un compte de MJ
        if command.track is not None:
            await self.check_track(command.track, 'music', rid)  # hors du verrou : rpg-media peut être lent
        room = self.room(session)
        async with room.lock:
            context = await self.hub.authorize(actor, session, rid, permission='write', gm=True)
            scope(actor, 'write')
            old = self.store.state_operation(session, context['campaign_ref'], actor['sub'], command, action='ambiance.audio')
            if old:
                event, created = old, False
            else:
                current = self.store.snapshot(session, context['campaign_ref'], role='gm')
                # L'hôte qui reprend la main suspend le MJ IA : la table le refuse déjà (`ai_gm_suspended`).
                candidate, change = apply(current, command, actor, human_present=context['gm_type'] != 'ai')
                owners = await self.hub.owners(context, session, rid)
                event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                    action='ambiance.audio', transform=lambda state: candidate, change=change)
            if created:
                await self.rooms.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'], 'ambiance': event['payload']['state']['ambiance']}

    async def follow_scene(self, actor, session, context, scene_id, music, operation_id, rid):
        """PA-2 : la scène lancée (ou sa musique jouée) met son ambiance préparée : son ton (`data.ambiance` de la
        musique) et sa musique sur les écrans (`scene_id`). Ni ton ni fichier : l'ambiance reste, mais ne suit plus la
        scène précédente (`scene_id` à null). Verrouillée : rien ne change."""
        from rpg_table.scenes import assets
        data = (music or {}).get('data')
        tone = data.get('ambiance') if isinstance(data, dict) else None
        tone = tone if tone in AMBIANCES else None
        prepared = music is not None and (tone is not None or bool(assets(music)))
        room = self.room(session)
        async with room.lock:
            current = self.store.snapshot(session, context['campaign_ref'], role='gm')
            ambiance = Ambiance.model_validate(current.get('ambiance') or {}).model_dump(mode='json')
            wanted = (dict(ambiance, scene_id=scene_id, track=None, manual=False, ambiance=tone or ambiance['ambiance'])
                      if prepared else dict(ambiance, scene_id=None))
            if ambiance['locked'] or wanted == ambiance:
                return
            # Opération dérivée du lancement : un lancement rejoué ne change rien une seconde fois.
            command = Versioned(operation_id=uuid5(operation_id, 'ambiance'), expected_version=current['version'])
            candidate = candidate_of(current, wanted)
            owners = await self.hub.owners(context, session, rid)
            event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                action='ambiance.scene', transform=lambda state: candidate, change={'type': 'ambiance.scene', 'scene_id': scene_id})
            if created:
                await self.rooms.broadcast(room, event)

    async def check_track(self, track, kind, rid):
        """Une piste doit exister dans la bibliothèque, du bon type ; rpg-media absent : acceptée (le son suivra)."""
        try:
            items = (await self.load(rid))['items']
        except TableError:
            return
        item = next((t for t in items if t['id'] == track), None)
        if item is None or item.get('kind') != kind:
            raise TableError(422)

    async def sfx(self, actor, session, body: Sfx, rid, *, view='default'):
        """PA-8 : un bruitage du MJ, joué une fois sur la TV et chez les joueurs à distance qui ont activé le son."""
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)
        await self.hub.authorize(actor, session, rid, permission='write', gm=True)
        scope(actor, 'write')
        item = next((t for t in (await self.load(rid))['items'] if t['id'] == body.track), None)
        if item is None or item.get('kind') != 'sfx':
            raise TableError(422)
        key = (session, actor['sub'], str(body.operation_id))
        if key in self.played:
            return self.played[key]
        event = {'v': 1, 'type': 'ambiance.sfx', 'event_id': str(uuid4()),
            'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z', 'payload': {'track': body.track}}
        result = {'operation_id': str(body.operation_id), 'event_id': event['event_id'], 'track': body.track}
        self.played[key] = result
        while len(self.played) > 500:
            self.played.popitem(last=False)
        await self.rooms.broadcast(self.room(session), event)
        return result

    async def library(self, actor, session, rid):
        """Catalogue de la bibliothèque libre (lot 0), relu au plus toutes les 5 min ; 503 si rpg-media manque."""
        await self.hub.authorize(actor, session, rid, permission='read')
        return await self.load(rid)

    async def load(self, rid):
        if self.catalog and self.catalog[0] > time.monotonic():
            return self.catalog[1]
        body = await self.sources.read('media', '/api/v1/library', rid)
        try:
            items = [{key: item[key] for key in ('id', 'kind', 'ambiances', 'style', 'title', 'author', 'duration_seconds',
                    'license', 'attribution') if key in item}
                for item in body['items'] if item.get('available') and isinstance(item.get('id'), str)
                and item['id'].startswith('track/')]
            result = {'ambiances': body.get('ambiances', []), 'styles': body.get('styles', []), 'items': items}
        except (KeyError, TypeError, AttributeError):
            raise TableError(503) from None
        self.catalog = time.monotonic() + LIBRARY_TTL, result
        return result

    async def audio(self, actor, session, slug, rid, byte_range=None):
        """MP3 d'une piste, relayé en flux avec l'identité de service de la table. `Range` est transmis : Safari et
        iOS demandent les fichiers audio par morceaux (206)."""
        await self.hub.authorize(actor, session, rid, permission='read')
        if not any(t['id'] == 'track/' + slug for t in (await self.load(rid))['items']):
            raise TableError(404)
        headers = {'X-Request-ID': rid}
        if byte_range is not None and RANGE.match(byte_range):
            headers['Range'] = byte_range  # une plage mal formée est ignorée : fichier entier
        client = httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False,
            transport=self.transport or self.sources.transports.get('media', self.sources.transport))
        try:
            headers['Authorization'] = 'Bearer ' + await self.sources._token('media', rid)
            request = client.build_request('GET', f"{self.sources.origins['media']}/api/v1/library/tracks/{slug}/audio",
                headers=headers)
            response = await client.send(request, stream=True)
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, TableError):
            await client.aclose()
            raise TableError(503) from None
        mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if response.status_code not in (200, 206) or mime != 'audio/mpeg':
            status = response.status_code
            await response.aclose(); await client.aclose()
            raise TableError(404 if status == 404 else 422 if status == 416 else 503)
        kept = {key: response.headers[key] for key in ('content-length', 'content-range', 'accept-ranges')
                if key in response.headers}
        if 'content-encoding' in response.headers:
            kept.pop('content-length', None)  # le flux est décompressé : la longueur annoncée ne vaut plus
        closed = False

        async def close():
            nonlocal closed
            if not closed:
                closed = True
                await response.aclose(); await client.aclose()

        async def body():
            sent = 0
            try:
                async for chunk in response.aiter_bytes():
                    sent += len(chunk)
                    if sent > AUDIO_MAXIMUM:
                        break
                    yield chunk
            except (httpx.HTTPError, OSError):
                pass  # flux coupé : l'écran reste muet, la partie continue
            finally:
                await close()
        # Fermé aussi si le navigateur abandonne avant la lecture du corps (Safari annule souvent une plage).
        return response.status_code, kept, body(), close


def attach_ambiance(app, rooms, actor, query):
    service = AmbianceService(rooms)
    rooms.ambiance = service

    @app.post('/api/v1/sessions/{ident}/ambiance/audio')
    async def ambiance_audio(ident: UUID, body: AmbianceSet, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await service.change(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ambiance/sfx')
    async def ambiance_sfx(ident: UUID, body: Sfx, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await service.sfx(principal, str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/library')
    async def ambiance_library(ident: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        return await service.library(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ambiance/tracks/{slug}')
    async def ambiance_track(ident: UUID, slug: str, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        if not re.match(SLUG, slug) or len(slug) > 100:
            raise TableError(404)
        principal = await actor(request)
        status, headers, body, close = await service.audio(principal, str(ident), slug, request.state.request_id,
            request.headers.get('range'))
        return StreamingResponse(body, status_code=status, media_type='audio/mpeg', background=BackgroundTask(close),
            headers=headers | {'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff'})

    return service
