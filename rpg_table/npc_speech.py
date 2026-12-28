"""Un PNJ parle à la table (CDC « Identité visuelle et sonore des PNJ », lot 5 : S-1 à S-6).

Le MJ (humain, ou MJ IA par l'outil `say_npc_line`) fait parler un PNJ (`npc/<slug>`) ou un type de créature
(`monster/<slug>`). La table lit son bloc identité dans le codex (vue MJ) et diffuse la réplique tout de suite :

- S-2 : une réplique fétiche (`key`) enregistrée avec la voix actuelle du PNJ est jouée telle quelle, sans délai ;
- S-3 : une réplique improvisée (`text`) d'un PNJ qui a une voix attend, quelques secondes au plus, la voix clonée que
  gm-agents fait synthétiser par rpg-media puis rattache (`attach_npc_voice`) ;
- S-4 : sans voix à temps (ou sans voix du tout), l'écran garde texte et portrait et lit la réplique avec la voix du
  narrateur (`/voice`, puis la voix du navigateur) ; le tour n'attend jamais ;
- S-5 : une créature muette joue son cri confirmé ;
- S-6 : `to` en fait un message privé (COM-4) : texte et audio pour son seul destinataire, jamais la TV.

Les fichiers viennent du codex (relais de rpg-media) ou de rpg-media (voix improvisée de la campagne) et suivent les
mêmes règles que la voix du MJ : une réplique publique ne se lit que sur la TV, une réplique privée que sur l'audio
privé de son destinataire, avec le consentement de l'appareil. Le portrait n'est montré à un joueur que si la présence
du PNJ lui est révélée dans la campagne (ID-2) ; jamais pour un type de créature (CB-DA-4). Rien de « MJ seul » du bloc
identité (prompts, description de voix, répliques non jouées) ne sort vers un joueur : seule la réplique dite.
"""
import asyncio
import os
import re
from collections import OrderedDict
from contextlib import suppress
from time import monotonic, time
from typing import Literal
from uuid import UUID, uuid5, NAMESPACE_URL

import httpx
from fastapi import Request
from fastapi.responses import Response
from pydantic import Field, model_validator
from sqlmodel import Field as Column_, Session, SQLModel

from rpg_table.actions import Activity, Operation
from rpg_table.errors import TableError
from rpg_table.scenes import LOCAL, SLUG, pick
from rpg_table.store import ChatEvent

MAXIMUM = 8 * 1024 * 1024
AUDIO = ('audio/wav', 'audio/mpeg')
IMAGE = ('image/png', 'image/jpeg')
VIDEO = ('video/webm',)
VIDEO_MAXIMUM = 20 * 1024 * 1024  # portrait animé (ID-14) : plafond des assets de rpg-media
OWNER = rf'^(npc|monster)/{SLUG}$'
CACHE_SECONDS = 60


class NpcSpeech(SQLModel, table=True):
    """Réplique d'un PNJ diffusée : d'où vient son audio, et si son portrait peut être montré aux joueurs."""
    event_id: str = Column_(primary_key=True)
    session_id: str = Column_(index=True)
    owner_id: str
    source: str  # line | cry | live | narrator | none
    line_key: str | None = None
    # Audio de la réplique : celui de la réplique fétiche ou du cri au moment où elle est dite (clé du cache des fichiers),
    # ou la voix improvisée rattachée par le MJ IA (media:asset/<uuid>).
    asset_ref: str | None = None
    portrait: bool = False
    deadline: float = 0.0  # epoch : au-delà, la voix improvisée n'est plus attendue (S-4)


class Say(Operation):
    npc_id: str = Field(pattern=OWNER, max_length=200)
    key: str | None = Field(default=None, pattern=rf'^{SLUG}$', max_length=60)
    text: str | None = Field(default=None, min_length=1, max_length=4000, strict=True)
    to: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    lang: Literal['en', 'fr'] = 'fr'

    @model_validator(mode='after')
    def one_line(self):
        if self.key is not None and self.text is not None:
            raise ValueError('key or text')
        return self


class AttachVoice(Operation):
    asset_ref: str = Field(pattern=r'^media:asset/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')


def wait_seconds():
    return float(os.environ.get('TABLE_NPC_VOICE_WAIT', '8'))


class NpcVoices:
    def __init__(self, rooms, scenes, voice):
        self.rooms, self.store, self.scenes, self.voice = rooms, rooms.store, scenes, voice
        self.cache = {}  # (universe, campaign, clé) -> (expire, valeur)
        self.files = OrderedDict()  # (universe, chemin) -> (bytes, mime)
        self.attached = {}  # event_id -> asyncio.Event : voix improvisée arrivée

    # ---- codex ----
    async def cached(self, context, key, read):
        slot = (context['universe_ref'], context['campaign_ref'], key)
        hit = self.cache.get(slot)
        if hit and hit[0] > monotonic():
            return hit[1]
        value = await read()
        self.cache[slot] = (monotonic() + CACHE_SECONDS, value)
        while len(self.cache) > 512:
            self.cache.pop(next(iter(self.cache)))
        return value

    async def identity(self, context, owner, rid):
        """Bloc identité (vue MJ), ou None : un codex indisponible ne bloque jamais la réplique (texte seul). Un échec
        n'est pas gardé : la réplique suivante redemande."""
        async def read():
            return await self.scenes.codex('/identities/' + owner, context, rid)
        with suppress(TableError):
            return await self.cached(context, 'identity:' + owner, read)
        return None

    async def revealed(self, context, owner, rid):
        """Présence du PNJ révélée aux joueurs dans cette campagne (ID-2). Dans le doute, non."""
        if not owner.startswith('npc/'):
            return False

        async def read():
            found = set()
            with suppress(TableError):
                for offset in range(0, 2000, 200):
                    page = await self.scenes.codex('/revelations', context, rid, limit=200, offset=offset)
                    items = page.get('items') or []
                    found |= {item.get('resource_id') for item in items if isinstance(item, dict) and item.get('scope') == 'presence'}
                    if len(items) < 200:
                        break
            return found
        return owner in await self.cached(context, 'revelations', read)

    async def name(self, context, owner, lang, rid):
        if owner.startswith('npc/'):
            with suppress(TableError):
                return pick((await self.scenes.entities(context, rid, 'npc', lang)).get(owner, {}).get('name'), lang) or None
            return None
        return owner.split('/', 1)[1].replace('-', ' ').replace('_', ' ').capitalize()

    # ---- parole ----
    async def say(self, actor, session, command, rid):
        context = await self.scenes.gm(actor, session, rid, write=True)
        old = self.scenes.replay(session, actor, 'npc.say', command)
        if old is not None:  # même opération rejouée : même réplique, rien de diffusé deux fois
            return self.receipt(command, self.speech(session, old['event_ids'][0]))
        identity = await self.identity(context, command.npc_id, rid)
        speaker = await self.name(context, command.npc_id, command.lang, rid)
        if command.npc_id.startswith('npc/') and not speaker:
            raise TableError(422)  # PNJ inconnu de l'univers
        effective = (identity or {}).get('effective') or {}
        speaks = (identity or {}).get('speaks', command.npc_id.startswith('npc/'))
        lines = {line.get('key'): line for line in (identity or {}).get('lines') or [] if isinstance(line, dict)}
        text, key = command.text, command.key
        if key is not None:
            if not pick((lines.get(key) or {}).get('text'), command.lang):
                raise TableError(404)
            text = pick(lines[key]['text'], command.lang)
        elif text:
            # Réplique dite mot pour mot comme une réplique fétiche prête : son audio enregistré suffit.
            key = next((k for k, line in lines.items() if line.get('status') == 'ready'
                        and pick(line.get('text'), command.lang).strip() == text.strip()), None)
        if not speaks:  # S-5 : créature muette, son cri ; le texte affiché est celui du MJ, sinon le titre du cri
            source = 'cry' if effective.get('cry') else 'none'
            text = text or pick((effective.get('cry') or {}).get('title'), command.lang) or None
        elif key is not None and (lines.get(key) or {}).get('status') == 'ready':
            source = 'line'  # S-2
        elif text and effective.get('voice') and actor.get('token_use') == 'service':
            source = 'live'  # S-3 : le MJ IA (gm-agents) rattache la voix clonée ; un MJ humain n'a pas cette chaîne
        else:
            source = 'narrator'  # S-4
        if not text:
            raise TableError(422)
        portrait = bool(effective.get('portrait')) and await self.revealed(context, command.npc_id, rid)
        # ID-14 : seule une réplique fétiche pré-générée a un portrait animé (pour le portrait et l'audio actuels, dit le
        # codex) ; improvisée, cri ou voix du narrateur : portrait fixe.
        animated = source == 'line' and portrait and (lines.get(key) or {}).get('animated') is True
        wait = wait_seconds() if source == 'live' else 0
        if command.to is not None:
            event_id = await self.whisper(actor, session, command, speaker, text, rid)
        else:
            event_id = await self.publish(actor, session, context, command, speaker, text, source, portrait, wait, animated)
        played = (lines[key].get('asset_ref') if source == 'line' else
                  (effective.get('cry') or {}).get('asset_ref') if source == 'cry' else None)
        row = self.record(session, event_id, command.npc_id, source, portrait, key if source == 'line' else None, wait,
                          played)
        return self.receipt(command, row) | ({'text': text} if source == 'live' else {})

    def record(self, session, event_id, owner, source, portrait, key=None, wait=0.0, played=None):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(NpcSpeech, event_id)
            if row is None:
                row = NpcSpeech(event_id=event_id, session_id=session, owner_id=owner, source=source, line_key=key,
                                portrait=portrait, deadline=time() + wait, asset_ref=played)
                db.add(row)
                db.commit()
                db.refresh(row)
            return row

    async def card(self, context, owner, rid, voice='scenario'):
        """Réplique préparée ou ajoutée en direct (son audio est celui de l'élément, ou la voix du narrateur) : le
        portrait du PNJ qui la dit."""
        effective = ((await self.identity(context, owner, rid)) or {}).get('effective') or {}
        return {'id': owner, 'portrait': bool(effective.get('portrait')) and await self.revealed(context, owner, rid),
                'voice': voice}

    async def lines(self, actor, session, owner, lang, rid):
        """Vue MJ : répliques fétiches d'un PNJ à faire dire (texte, prête ou non) et s'il a un cri."""
        context = await self.scenes.gm(actor, session, rid)
        identity = await self.identity(context, owner, rid)
        if identity is None:
            raise TableError(404)
        effective = identity.get('effective') or {}
        return {'npc_id': owner, 'speaks': identity.get('speaks', owner.startswith('npc/')),
                'voice': bool(effective.get('voice')), 'cry': bool(effective.get('cry')),
                'lines': [{'key': line.get('key'), 'text': pick(line.get('text'), lang), 'ready': line.get('status') == 'ready'}
                          for line in identity.get('lines') or [] if isinstance(line, dict) and pick(line.get('text'), lang)]}

    @staticmethod
    def receipt(command, row):
        return {'operation_id': str(command.operation_id), 'event_id': row.event_id, 'voice': row.source,
                'wait_ms': max(0, int((row.deadline - time()) * 1000)) if row.source == 'live' else 0,
                'private': command.to is not None}

    async def publish(self, actor, session, context, command, speaker, text, source, portrait, wait, animated=False):
        npc = ({'id': command.npc_id, 'portrait': portrait, 'voice': source} | ({'wait_ms': int(wait * 1000)} if wait else {})
               | ({'animated': True} if animated else {}))

        def events(data):
            return [('narration.published', {'actor_sub': None, 'text': (text or '')[:16000], 'lang': command.lang,
                                             'speaker': speaker, 'prepared': None, 'npc': npc})]
        response = await self.scenes.publish(session, context, actor, 'npc.say', command, events, lambda data: data)
        return response['event_ids'][0]

    async def whisper(self, actor, session, command, speaker, text, rid):
        """S-6 : comme un chuchotement du MJ (COM-4), préfixé du nom du PNJ."""
        from rpg_table.realtime import Chat
        body = Chat.model_validate({'operation_id': str(uuid5(NAMESPACE_URL, 'rpg-table:npc-say:' + str(command.operation_id))),
                                    'text': f'{speaker} : « {text} »'[:2000], 'to': command.to})
        response = await self.rooms.chat(actor, session, body, rid, check_rate=False)
        return response['event_id']

    async def attach(self, actor, session, event_id, command, rid):
        """S-3 : la voix clonée d'une réplique improvisée, synthétisée par gm-agents dans la campagne."""
        context = await self.scenes.gm(actor, session, rid, write=True)
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(NpcSpeech, event_id)
            if row is None or row.session_id != session or row.source != 'live':
                raise TableError(404)
            if row.asset_ref == command.asset_ref and row.asset_ref is not None:
                return {'event_id': event_id, 'asset_ref': row.asset_ref, 'in_time': row.deadline >= time()}
            if row.asset_ref is not None:
                raise TableError(409)
        await self.asset(command.asset_ref, context, rid)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(NpcSpeech, event_id)
            if row.asset_ref is None:
                row.asset_ref = command.asset_ref
                db.add(row)
                db.commit()
            in_time = row.deadline >= time()
        waiting = self.attached.get(event_id)  # un écran attend cette voix : il la reçoit tout de suite
        if waiting is not None:
            waiting.set()
        return {'event_id': event_id, 'asset_ref': command.asset_ref, 'in_time': in_time}

    async def asset(self, ref, context, rid):
        """Une voix de rpg-media appartenant à cette campagne (jamais un fichier d'une autre campagne)."""
        ident = ref.removeprefix('media:asset/')
        body = await self.scenes.sources.read('media', '/api/v1/assets/' + ident, rid)
        if (body.get('id') != 'asset/' + ident or body.get('campaign_ref') != context['campaign_ref']
                or body.get('type') != 'voice' or body.get('mime') not in AUDIO):
            raise TableError(422)
        return body

    # ---- fichiers ----
    def speech(self, session, event_id):
        with Session(self.store.engine) as db:
            row = db.get(NpcSpeech, event_id)
            if row is None or row.session_id != session:
                raise TableError(404)
            return row

    def seen(self, session, event_id, context, actor, view):
        """Portrait : la réplique est publique (narration non retirée), ou privée pour cet appareil (ou un MJ)."""
        with Session(self.store.engine) as db:
            chat = db.get(ChatEvent, event_id)
            activity = None if chat else db.get(Activity, event_id)
        if chat is not None and chat.session_id == session:
            if context['role'] == 'gm' and view != 'tv' and actor.get('token_use') != 'tv':
                return 'private'
            if view == 'tv' or chat.recipient != actor['sub']:
                raise TableError(404)
            return 'private'
        if activity is not None and activity.session_id == session and activity.type == 'narration.published':
            if (activity.payload or {}).get('retracted'):
                raise TableError(404)
            return 'public'
        raise TableError(404)

    async def audio(self, actor, session, event_id, view, rid, *, consent):
        """Audio de la réplique, aux règles de la voix du MJ ; 404 quand il faut retomber sur la voix du narrateur (S-4)."""
        from rpg_table.media_events import MediaEvents
        self.rooms.rate(actor['sub'])

        async def check():
            context = await self.voice.context(actor, session, rid)
            MediaEvents.voice(context, consent)
            _, audience = self.voice.line(session, event_id, context, view)  # même audience que la voix du MJ
            self.voice.route(session, audience, actor['sub'], view)
            return context
        context = await check()
        row = self.speech(session, event_id)
        if row.source == 'live' and row.asset_ref is None:
            remaining = row.deadline - time()
            if remaining > 0:
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(self.attached.setdefault(event_id, asyncio.Event()).wait(), remaining)
            row = self.speech(session, event_id)
        kind, name = row.owner_id.split('/', 1)
        self.attached.pop(event_id, None)
        if row.source == 'line' and row.line_key:
            raw, mime = await self.codex_file(context, f'/identities/{kind}/{name}/media/line/{row.line_key}', rid, AUDIO,
                                              row.asset_ref)
        elif row.source == 'cry':
            raw, mime = await self.codex_file(context, f'/identities/{kind}/{name}/media/cry/confirmed', rid, AUDIO,
                                              row.asset_ref)
        elif row.source == 'live' and row.asset_ref:
            raw, mime = await self.media_file(context, row.asset_ref, rid)
        else:
            raise TableError(404)
        await check()  # droits relus après le téléchargement
        return raw, mime

    async def portrait(self, actor, session, event_id, view, rid):
        context = await self.scenes.member(actor, session, rid)
        self.seen(session, event_id, context, actor, view)
        row = self.speech(session, event_id)
        gm = context['role'] == 'gm' and actor.get('token_use') != 'tv' and view != 'tv'
        if not row.portrait and not gm:
            raise TableError(404)
        kind, name = row.owner_id.split('/', 1)
        raw, mime = await self.codex_file(context, f'/identities/{kind}/{name}/media/portrait/confirmed', rid, IMAGE, None)
        context = await self.scenes.member(actor, session, rid)
        self.seen(session, event_id, context, actor, view)
        return raw, mime

    async def animation(self, actor, session, event_id, view, rid):
        """Portrait animé d'une réplique pré-générée (ID-14), aux règles du portrait ; 404 : la TV garde le portrait fixe."""
        context = await self.scenes.member(actor, session, rid)
        self.seen(session, event_id, context, actor, view)
        row = self.speech(session, event_id)
        gm = context['role'] == 'gm' and actor.get('token_use') != 'tv' and view != 'tv'
        if row.source != 'line' or not row.line_key or not row.portrait and not gm:
            raise TableError(404)
        kind, name = row.owner_id.split('/', 1)
        raw, mime = await self.codex_file(context, f'/identities/{kind}/{name}/media/animation/{row.line_key}', rid, VIDEO,
                                          None, maximum=VIDEO_MAXIMUM)
        context = await self.scenes.member(actor, session, rid)
        self.seen(session, event_id, context, actor, view)
        return raw, mime

    async def codex_file(self, context, route, rid, mimes, asset, maximum=MAXIMUM):
        """Fichier relayé par le codex. Gardé par asset : une réplique réenregistrée ou un nouveau cri ne rejoue jamais
        l'ancien fichier ; sans asset connu (portrait, qui peut changer à tout moment), jamais gardé."""
        key = (context['universe_ref'], route, asset)
        if asset is not None and key in self.files:
            self.files.move_to_end(key)
            return self.files[key]
        token = await self.scenes.sources._token('codex', rid)
        url = self.scenes.sources.origins['codex'] + '/api/v1/universes/' + self.scenes.universe(context) + route
        value = await self.download(url, token, rid, mimes, 'codex', {'campaign_ref': context['campaign_ref']}, maximum)
        if asset is None:
            return value
        self.files[key] = value
        while len(self.files) > 32:
            self.files.popitem(last=False)
        return value

    async def media_file(self, context, ref, rid):
        await self.asset(ref, context, rid)
        token = await self.scenes.sources._token('media', rid)
        url = self.scenes.sources.origins['media'] + '/api/v1/assets/' + ref.removeprefix('media:asset/') + '/file'
        return await self.download(url, token, rid, AUDIO, 'media', None)

    async def download(self, url, token, rid, mimes, service, params, maximum=MAXIMUM):
        sources = self.scenes.sources
        try:
            async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False,
                                         transport=sources.transports.get(service, sources.transport)) as client:
                async with client.stream('GET', url, params=params,
                                         headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}) as response:
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if response.status_code != 200 or mime not in mimes:
                        raise TableError(404)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > maximum:
                            raise TableError(404)
        except (httpx.HTTPError, OSError):
            raise TableError(404) from None
        if not raw:
            raise TableError(404)
        return bytes(raw), mime


def attach_npc_speech(app, rooms, actor, query, voices):
    def path(suffix):
        return '/api/v1/sessions/{ident}/npc' + suffix

    def canonical(value):
        if str(UUID(str(value))) != str(value):
            raise TableError(422)
        return str(value)

    @app.post(path('/say'))
    async def npc_say(ident: UUID, body: Say, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await voices.say(principal, str(ident), body, request.state.request_id)

    @app.get(path('/lines'))
    async def npc_lines(ident: UUID, request: Request, npc_id: str, lang: Literal['en', 'fr'] = 'fr'):
        query(request, {'npc_id', 'lang'})
        if not re.fullmatch(OWNER, npc_id) or len(npc_id) > 200:
            raise TableError(422)
        return await voices.lines(await actor(request), str(ident), npc_id, lang, request.state.request_id)

    @app.post(path('/{event}/voice'))
    async def npc_attach_voice(ident: UUID, event: UUID, body: AttachVoice, request: Request):
        query(request, set())
        return await voices.attach(await actor(request), str(ident), canonical(event), body, request.state.request_id)

    @app.get(path('/{event}/audio'))
    async def npc_audio(ident: UUID, event: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        raw, mime = await voices.audio(await actor(request), str(ident), canonical(event), view, request.state.request_id,
                                       consent=request.headers.get('X-Voice-Consent') == 'true')
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get(path('/{event}/animation'))
    async def npc_animation(ident: UUID, event: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        raw, mime = await voices.animation(await actor(request), str(ident), canonical(event), view, request.state.request_id)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    @app.get(path('/{event}/portrait'))
    async def npc_portrait(ident: UUID, event: UUID, request: Request, view: Literal['default', 'tv'] = 'default'):
        query(request, {'view'})
        raw, mime = await voices.portrait(await actor(request), str(ident), canonical(event), view, request.state.request_id)
        return Response(raw, media_type=mime, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})
