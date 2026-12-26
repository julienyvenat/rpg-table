"""Chat vocal, lot 3 (CV-10, CV-12) : l'échange privé dit au MJ IA devient un message privé écrit.

Le joueur maintient « Parler au MJ » avec un MJ IA : son navigateur enregistre l'extrait (lot 2), puis l'envoie ici une
seule fois. La table le relaie à la transcription de rpg-media (identité de service, `media:generate`) avec les noms que
ce joueur connaît, puis enregistre le texte comme son message privé au MJ (`to: gm`, COM-2), marqué `spoken`. Le MJ IA
le lit comme une réponse écrite (`list_private_messages`) ; les autres joueurs et la télé ne le reçoivent jamais
(projection de `chat_visible`).

Rien n'est conservé (CV-12, SV-9) : l'audio ne vit qu'en mémoire le temps de l'appel, n'est écrit ni sur disque, ni en
base, ni dans un journal ; rpg-media fait de même. Transcription en panne : `transcription_unavailable`, le navigateur
affiche un message guidé et le joueur écrit.
"""
import asyncio
import base64
import binascii
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from pydantic import Field

from rpg_table.errors import TableError
from rpg_table.realtime import Chat
from rpg_table.schemas import Strict

AUDIO_MAXIMUM = 2 * 1024 * 1024  # contrat de rpg-media : 2 Mio et 30 s au plus
VOCABULARY = 100
NAME = 80
TEXT = 2000
REJECTED = {'audio_too_large', 'audio_too_long', 'audio_invalid'}
TIMEOUT = 5  # rpg-media répond en 4 s au plus (SV-11) ; un peu de marge pour le réseau


class SpokenClip(Strict):
    operation_id: UUID
    lang: Literal['fr', 'en'] = 'fr'
    # Base64 d'un extrait WebM/Opus, Ogg, MP4/AAC ou WAV ; la taille décodée est revérifiée.
    audio: str = Field(min_length=1, max_length=(AUDIO_MAXIMUM + 2) // 3 * 4)


def known_names(characters, entries):
    """Noms connus du joueur pour Whisper : bornés, sans doublon ; les plus utiles (son carnet) en dernier."""
    names, seen = [], set()
    for name in [*characters, *entries]:
        name = name.strip()[:NAME] if isinstance(name, str) else ''
        if name and name.casefold() not in seen:
            seen.add(name.casefold())
            names.append(name)
    return names[-VOCABULARY:]


class VoiceTranscription:
    def __init__(self, rooms, *, timeout=None, transport=None):
        self.rooms, self.store, self.hub, self.sources = rooms, rooms.store, rooms.hub, rooms.sources
        self.timeout = timeout if timeout is not None else TIMEOUT
        self.transport = transport

    async def seat(self, actor, session, rid):
        """Un joueur de la partie, avec son compte, et un MJ IA : avec un MJ humain, l'échange privé reste à la voix."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='state')
        if context['role'] != 'player' or context.get('gm_type') != 'ai':
            raise TableError(403)
        return context

    async def submit(self, actor, session, body, rid):
        context = await self.seat(actor, session, rid)
        # Un renvoi de la même opération (réponse perdue) ne retranscrit rien et rend le même message.
        old = self.store.chat_by_operation(session, actor['sub'], str(body.operation_id))
        if old is not None:
            return receipt(old)
        self.rooms.rate(actor['sub'])
        try:
            audio = base64.b64decode(body.audio, validate=True)
        except (binascii.Error, ValueError):
            raise TableError(422, code='transcription_rejected') from None
        if not audio or len(audio) > AUDIO_MAXIMUM:
            raise TableError(422, code='transcription_rejected')
        vocabulary = await self.vocabulary(actor, session, context, rid)
        text = await self.transcribe(context['campaign_ref'], actor['sub'], body.lang, vocabulary, body.audio, rid)
        del audio  # CV-12 : l'extrait ne vit que le temps de l'appel, jamais écrit nulle part
        text = ' '.join(text.split())[:TEXT]
        if not text:
            raise TableError(422, code='transcription_empty')
        result = await self.rooms.chat(actor, session, Chat(operation_id=body.operation_id, text=text, to='gm'), rid,
                                       check_rate=False, spoken=True)
        return result | {'text': text}

    async def vocabulary(self, actor, session, context, rid):
        """SV-8 : noms des personnages de la partie et entrées PNJ et lieux du carnet de ce joueur (sa projection, jamais
        la vue MJ). Au mieux : une source lente ou en panne donne moins de noms, jamais un refus."""
        async def characters():
            owners = await self.hub.owners(context, session, rid)
            bodies = await asyncio.gather(*(self.sources.character(ref, context, rid, owners=owners) for ref in sorted(owners)[:12]),
                                          return_exceptions=True)
            return [body.get('name') for body in bodies if isinstance(body, dict)]

        async def entries(kind):
            page = await self.rooms.notebook.call(actor, session, rid, 'GET', '', params={'kind': kind, 'limit': 50})
            return [item.get('title') for item in (page or {}).get('items', []) if isinstance(item, dict)]

        parts = await asyncio.gather(*(asyncio.wait_for(part, 1.5) for part in (characters(), entries('place'), entries('npc'))),
                                     return_exceptions=True)
        names = [part if isinstance(part, list) else [] for part in parts]
        return known_names(names[0], names[1] + names[2])

    async def transcribe(self, campaign, player, lang, vocabulary, audio, rid):
        """POST rpg-media `/api/v1/transcriptions` (contrat du lot 1 de la saisie vocale). Toute panne est un 503
        `transcription_unavailable` ; un extrait refusé (trop long, trop lourd, illisible) un 422 `transcription_rejected`."""
        try:
            token = await self.sources._token('media', rid, scopes=['media:generate'])
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False,
                    transport=self.transport or self.sources.transports.get('media', self.sources.transport)) as client:
                response = await client.post(self.sources.origins['media'] + '/api/v1/transcriptions',
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid},
                    json={'campaign_ref': campaign, 'player_sub': player, 'lang': lang, 'vocabulary': vocabulary, 'audio': audio})
            if response.status_code in (413, 422):
                details = (response.json().get('error') or {}).get('details') or [{}]
                if details[0].get('code') in REJECTED:
                    raise TableError(422, code='transcription_rejected')
            if response.status_code != 200:
                raise TableError(503, code='transcription_unavailable')
            text = response.json().get('text')
            if not isinstance(text, str):
                raise TableError(503, code='transcription_unavailable')
            return text
        except TableError as error:
            if error.code == 'transcription_rejected':
                raise
            raise TableError(503, code='transcription_unavailable') from None
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            raise TableError(503, code='transcription_unavailable') from None


def receipt(event):
    return {'operation_id': event['payload']['operation_id'], 'event_id': event['event_id'], 'seq': event['seq'],
            'text': event['payload']['text']}


def attach_voice_transcription(app, rooms, actor, query):
    service = app.state.voice_transcription = VoiceTranscription(rooms)

    @app.post('/api/v1/sessions/{ident}/voice/transcriptions')
    async def transcription(ident: UUID, body: SpokenClip, request: Request):
        query(request, set())
        return await service.submit(await actor(request), str(ident), body, request.state.request_id)
