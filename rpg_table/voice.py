"""GM voice, sentence by sentence (lot 5): public lines on the TV, private lines on the recipient's own audio only.

Text is already on every screen through the usual events; this module only adds audio. rpg-media synthesises
each sentence (Piper by default). Any failure is a 503 the browser answers with its own voice (VOX-2).
Routing is decided here, on the server, for every request:
- a public GM line (official narration, AI narration, GM chat to the table) is voiced only for `view=tv`;
- a private GM message is voiced only for its recipient, outside the TV, once they declared a private audio
  (earpiece, remote play); otherwise it stays text (COM-4). Nobody else can even learn its sentences."""
from collections import OrderedDict
import os
import re
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from fastapi.responses import Response
from pydantic import StrictBool
from sqlmodel import Session

from rpg_table.actions import Activity
from rpg_table.errors import TableError
from rpg_table.media_events import MediaEvents
from rpg_table.realtime import Room
from rpg_table.schemas import Strict
from rpg_table.store import ChatEvent

NARRATIONS = ('narration.published', 'agent.narration', 'recap.published')  # recap : « Précédemment… » (mémoire, lot 2)
AUDIO = ('audio/wav', 'audio/mpeg')
MAXIMUM = 8 * 1024 * 1024
LIMIT = 600
# French typography: a (non-breaking) space may precede the closing quote.
SENTENCE = re.compile(r'.+?(?:[.!?…]+(?:[ \u00a0\u202f]?["\'»”)])*(?=\s|$)|$)', re.S)


def sentences(text: str, limit: int = LIMIT) -> list[str]:
    """Sentences in reading order (each ≤ limit, at most 64), so the first one plays while the next is synthesised."""
    result = []
    for match in SENTENCE.finditer(text):
        part = match.group().strip()
        while len(part) > limit:
            cut = part.rfind(' ', 0, limit)
            cut = cut if cut > 0 else limit
            result.append(part[:cut].strip())
            part = part[cut:].strip()
        if part:
            result.append(part)
    return result[:64]


class PrivateAudio(Strict):
    enabled: StrictBool


class Voice:
    def __init__(self, rooms, *, timeout=None, transport=None):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.timeout = timeout if timeout is not None else float(os.environ.get('TABLE_VOICE_TIMEOUT', '6'))
        self.transport = transport
        self.cache = OrderedDict()

    def room(self, session) -> Room:
        return self.rooms.rooms.setdefault(session, Room())

    async def context(self, actor, session, rid, *, tv=False):
        # La télé rattachée (P-5) a sa propre identité ; elle ne fait que lire (`tv`) : `line` et `route` ne lui
        # ouvrent que les lignes publiques de sa session, et elle ne déclare jamais d'audio privé.
        if actor['token_use'] != 'user' and not (tv and actor['token_use'] == 'tv'):
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='read')
        self.store.snapshot(session, context['campaign_ref'], role=context['role'])
        return context

    async def declare(self, actor, session, body, rid):
        """COM-5: a player says on joining whether they have a private audio. Memory only; the client re-sends it."""
        await self.context(actor, session, rid)
        audio = self.room(session).private_audio
        (audio.add if body.enabled else audio.discard)(actor['sub'])
        return {'private_audio': body.enabled}

    async def declared(self, actor, session, rid):
        context = await self.context(actor, session, rid)
        if context['role'] != 'gm':
            raise TableError(403)
        return {'subjects': sorted(self.room(session).private_audio)}

    def line(self, session, event_id, context, view):
        """The voiced text and its audience, or a non-disclosing 404 for anything this device must not hear."""
        subject = context.actor['sub']
        gms = {p.get('user_id') for p in context.get('participants', []) if p.get('role') == 'gm'}
        with Session(self.store.engine) as db:
            chat = db.get(ChatEvent, event_id)
            activity = None if chat else db.get(Activity, event_id)
        if chat is not None and chat.session_id == session:
            if chat.recipient is not None:
                # Only a GM addresses a participant; a line to the GM role or from the recipient is never voiced.
                if view == 'tv' or chat.recipient != subject or chat.actor_sub == subject:
                    raise TableError(404)
                return chat.text, 'private'
            if chat.actor_sub in gms:
                return chat.text, 'public'
        elif activity is not None and activity.session_id == session and activity.type in NARRATIONS and activity.visibility == 'public':
            payload = activity.payload or {}
            if payload.get('retracted'):
                raise TableError(404)  # narration retirée par l'hôte (CM-13) : plus jamais lue
            text = (payload.get('data') or {}).get('text') if activity.type == 'agent.narration' else payload.get('text')
            if isinstance(text, str) and text.strip():
                return text, 'public'
        raise TableError(404)

    def route(self, session, audience, subject, view):
        if audience == 'public' and view != 'tv':
            raise TableError(403, code='public_voice_on_tv')
        if audience == 'private' and subject not in self.room(session).private_audio:
            raise TableError(403, code='private_audio_required')

    async def plan(self, actor, session, event_id, view, rid):
        context = await self.context(actor, session, rid, tv=True)
        MediaEvents.voice(context)
        text, audience = self.line(session, event_id, context, view)
        self.route(session, audience, actor['sub'], view)
        return {'event_id': event_id, 'audience': audience, 'sentences': sentences(text)}

    async def audio(self, actor, session, event_id, index, view, lang, rid, *, consent):
        self.rooms.rate(actor['sub'])
        context = await self.context(actor, session, rid, tv=True)
        MediaEvents.voice(context, consent)
        text, audience = self.line(session, event_id, context, view)
        self.route(session, audience, actor['sub'], view)
        parts = sentences(text)
        if not 0 <= index < len(parts):
            raise TableError(404)
        key = (session, event_id, index, lang)
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        result = await self.synthesize(parts[index], context['campaign_ref'], lang, rid)
        # Rights may change while media works: check again before handing over the audio.
        context = await self.context(actor, session, rid, tv=True)
        MediaEvents.voice(context, consent)
        self.line(session, event_id, context, view)
        self.route(session, audience, actor['sub'], view)
        self.cache[key] = result
        while len(self.cache) > 128:
            self.cache.popitem(last=False)
        return result

    async def synthesize(self, text, campaign, lang, rid):
        try:
            token = await self.sources._token('media', rid, scopes=['media:generate'])
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False,
                    transport=self.transport or self.sources.transports.get('media', self.sources.transport)) as client:
                async with client.stream('POST', self.sources.origins['media'] + '/api/v1/speech/live',
                        headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid},
                        json={'campaign_ref': campaign, 'text': text, 'lang': lang}) as response:
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if response.status_code != 200 or mime not in AUDIO:
                        raise TableError(503, code='voice_unavailable')
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > MAXIMUM:
                            raise TableError(503, code='voice_unavailable')
            if not raw:
                raise TableError(503, code='voice_unavailable')
            return bytes(raw), mime
        except TableError:
            raise TableError(503, code='voice_unavailable') from None
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503, code='voice_unavailable') from None


def attach_voice(app, rooms, actor, query):
    service = Voice(rooms)
    app.state.voice = service

    def canonical(value):
        if str(UUID(str(value))) != str(value):
            raise TableError(422)
        return str(value)

    @app.put('/api/v1/sessions/{ident}/private-audio')
    async def private_audio(ident: UUID, body: PrivateAudio, request: Request):
        query(request, set())
        return await service.declare(await actor(request), str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/private-audio')
    async def private_audio_list(ident: UUID, request: Request):
        query(request, set())
        return await service.declared(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/voice/{event}')
    async def plan(ident: UUID, event: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        return await service.plan(await actor(request), str(ident), canonical(event), view, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/voice/{event}/{index}')
    async def audio(ident: UUID, event: UUID, index: int, request: Request,
                    view: Literal['default', 'tv'] = 'default', lang: Literal['fr', 'en'] = 'fr'):
        query(request, {'view', 'lang'})
        raw, mime = await service.audio(await actor(request), str(ident), canonical(event), index, view, lang,
            request.state.request_id, consent=request.headers.get('X-Voice-Consent') == 'true')
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    return service
