"""Pupitre d'ambiance, lots 1 et 3 (CDC « Pupitre d'ambiance » v1.0, PA-1, PA-3, PA-5 à PA-9, PA-13).

L'ambiance vit dans l'état versionné de la table (`state.ambiance`) : chaque écran la reçoit par `state.updated`, et une
reconnexion la retrouve dans son snapshot. Le serveur décide de l'ambiance ; les écrans font les fondus, les curseurs et
le ducking (`frontend/src/audio/mixer.ts`).

- Automatique par défaut (PA-1) : un changement de mode change l'ambiance, sauf si le MJ l'a verrouillée (PA-9).
- `ambiance.set` : le MJ IA ne choisit que l'ambiance ou la piste, et jamais une ambiance verrouillée (409
  `ambiance_locked`). Le pupitre (PA-8) est réservé au MJ humain : choix manuel, musique coupée ou relancée, verrou,
  curseurs de la TV. Un joueur et la TV n'y ont pas accès.
- `ambiance.sfx` : un bruitage joué une fois, événement éphémère sans `seq` (jamais rejoué à la reconnexion).
- La bibliothèque libre de rpg-media (lot 0) est relayée par la table ; si rpg-media manque, la partie continue sans son.
"""
import time
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID, uuid4

import httpx
from fastapi import Request
from fastapi.responses import Response
from pydantic import Field, StrictBool, model_validator

from rpg_table.battlemap import Versioned
from rpg_table.errors import TableError
from rpg_table.realtime import Room
from rpg_table.schemas import Strict
from rpg_table.state import AMBIANCES, TRACK, Ambiance, Volumes

SLUG = r'^[a-z0-9]+(?:-[a-z0-9]+)*$'
LIBRARY_TTL = 300
AUDIO_MAXIMUM = 16 * 1024 * 1024


class AmbianceSet(Versioned):
    ambiance: Literal[AMBIANCES] | None = None
    track: str | None = Field(default=None, pattern=TRACK, max_length=120)
    music: Literal['playing', 'stopped'] | None = None
    locked: StrictBool | None = None
    tv: Volumes | None = None

    @model_validator(mode='after')
    def not_empty(self):
        if not self.model_fields_set - {'operation_id', 'expected_version'}:
            raise ValueError('Empty ambiance change')
        return self


class Sfx(Strict):
    track: str = Field(pattern=TRACK, max_length=120)


def human(actor) -> bool:
    return actor.get('token_use') == 'user'


def follow_mode(previous, state: dict) -> dict:
    """PA-1 : nouveau mode, nouvelle ambiance (en fondu côté écrans) ; une ambiance verrouillée ne bouge pas (PA-9)."""
    before = (previous or {}).get('mode', 'narration')
    ambiance = state.get('ambiance')
    if ambiance is None or state.get('mode') == before or ambiance.get('locked'):
        return state
    return dict(state, ambiance=dict(ambiance, ambiance=state['mode'], track=None, manual=False))


def apply(current: dict, command: AmbianceSet, actor) -> tuple[dict, dict]:
    """The new ambiance and the public `change`; the AI GM never overrides the human GM's lock or console."""
    from rpg_table.state import State
    fields = command.model_fields_set - {'operation_id', 'expected_version'}
    ambiance = Ambiance.model_validate(current.get('ambiance') or {}).model_dump(mode='json')
    if not human(actor):
        if fields - {'ambiance', 'track'}:
            raise TableError(403, code='human_gm_required')
        if ambiance['locked']:
            raise TableError(409, code='ambiance_locked')
    if 'ambiance' in fields and command.ambiance is not None:
        ambiance.update(ambiance=command.ambiance, track=None)
    if 'track' in fields:
        ambiance['track'] = command.track
    if fields & {'ambiance', 'track'}:
        ambiance['manual'] = human(actor)
        ambiance['music'] = 'playing' if command.music is None else command.music
    if command.music is not None:
        ambiance['music'] = command.music
    if command.locked is not None:
        ambiance['locked'] = command.locked
    if command.tv is not None:
        ambiance['tv'] = command.tv.model_dump(mode='json')
    state = {k: v for k, v in current.items() if k in State.model_fields}
    state['tokens'] = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]
    candidate = State.model_validate(dict(state, ambiance=ambiance))
    change = {'type': 'ambiance.set', 'fields': sorted(fields)}
    return candidate, change


class AmbianceService:
    def __init__(self, rooms, *, transport=None):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.transport = transport
        self.catalog = None  # (expiry, body)

    def room(self, session) -> Room:
        return self.rooms.rooms.setdefault(session, Room())

    async def change(self, actor, session, command: AmbianceSet, rid, *, view='default'):
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)  # la TV affiche, elle ne pilote rien, même ouverte avec un compte de MJ
        room = self.room(session)
        async with room.lock:
            context = await self.hub.authorize(actor, session, rid, permission='write', gm=True)
            scope(actor, 'write')
            old = self.store.state_operation(session, context['campaign_ref'], actor['sub'], command, action='ambiance.set')
            if old:
                event, created = old, False
            else:
                current = self.store.snapshot(session, context['campaign_ref'], role='gm')
                candidate, change = apply(current, command, actor)
                owners = await self.hub.owners(context, session, rid)
                event, created = self.store.update_state(session, context['campaign_ref'], actor['sub'], command, owners,
                    action='ambiance.set', transform=lambda state: candidate, change=change)
            if created:
                await self.rooms.broadcast(room, event)
        return {'operation_id': str(command.operation_id), 'event_id': event['event_id'],
            'version': event['payload']['version'], 'seq': event['seq'], 'ambiance': event['payload']['state']['ambiance']}

    async def sfx(self, actor, session, body: Sfx, rid, *, view='default'):
        """PA-8 : un bruitage du MJ, joué une fois sur la TV et chez les joueurs à distance qui ont activé le son."""
        from rpg_table.auth import scope
        if view == 'tv':
            raise TableError(403)
        await self.hub.authorize(actor, session, rid, permission='write', gm=True)
        scope(actor, 'write')
        item = next((t for t in (await self.library(actor, session, rid))['items'] if t['id'] == body.track), None)
        if item is None or item.get('kind') != 'sfx':
            raise TableError(422)
        event = {'v': 1, 'type': 'ambiance.sfx', 'event_id': str(uuid4()),
            'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z', 'payload': {'track': body.track}}
        await self.rooms.broadcast(self.room(session), event)
        return {'event_id': event['event_id'], 'track': body.track}

    async def library(self, actor, session, rid):
        """Catalogue de la bibliothèque libre (lot 0), relu au plus toutes les 5 min ; 503 si rpg-media manque."""
        await self.hub.authorize(actor, session, rid, permission='read')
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

    async def audio(self, actor, session, slug, rid):
        """Fichier MP3 d'une piste de la bibliothèque, relayé avec l'identité de service de la table."""
        await self.hub.authorize(actor, session, rid, permission='read')
        if not any(t['id'] == 'track/' + slug for t in (await self.library(actor, session, rid))['items']):
            raise TableError(404)
        try:
            token = await self.sources._token('media', rid)
            async with httpx.AsyncClient(timeout=20, trust_env=False, follow_redirects=False,
                    transport=self.transport or self.sources.transports.get('media', self.sources.transport)) as client:
                async with client.stream('GET', f"{self.sources.origins['media']}/api/v1/library/tracks/{slug}/audio",
                        headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}) as response:
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if response.status_code != 200 or mime != 'audio/mpeg':
                        raise TableError(404 if response.status_code == 404 else 503)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > AUDIO_MAXIMUM:
                            raise TableError(503)
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503) from None
        if not raw:
            raise TableError(503)
        return bytes(raw)


def attach_ambiance(app, rooms, actor, query):
    import re
    service = AmbianceService(rooms)
    rooms.ambiance = service

    @app.post('/api/v1/sessions/{ident}/ambiance')
    async def ambiance_set(ident: UUID, body: AmbianceSet, request: Request):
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
        raw = await service.audio(principal, str(ident), slug, request.state.request_id)
        return Response(raw, media_type='audio/mpeg',
            headers={'Cache-Control': 'private, max-age=86400', 'X-Content-Type-Options': 'nosniff'})

    return service
