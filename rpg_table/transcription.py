"""Saisie vocale (CDC « Saisie vocale avec Whisper », lot 2, SV-1, SV-2, SV-8, SV-9, SV-11) : la table relaie la phrase dite
par un joueur à rpg-media (`docs/transcription.md` du lot 1) avec le jeton de service, et rend le texte au navigateur.

- Le navigateur n'envoie que l'audio et sa langue ; les noms connus (SV-8) sont calculés ici, jamais par lui : titres des
  entrées `npc` et `place` du carnet du joueur (projection joueur, jamais la vue MJ) puis noms des personnages de la séance.
- L'audio ne vit qu'en mémoire le temps de l'appel ; ni lui ni le texte rendu ne sont écrits ni journalisés (SV-9).
- Toute panne devient un code que le navigateur sait traiter (SV-11) : bascule vers sa propre reconnaissance, sinon clavier."""
import base64
import binascii
import re
from typing import Literal
from uuid import UUID

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import Field

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

MAX_AUDIO = 2 * 1024 * 1024
MAX_NAMES, MAX_NAME = 100, 80
# Codes de rpg-media rendus tels quels au navigateur, avec leur statut.
RELAYED = {('413', 'audio_too_large'): 413, ('422', 'audio_invalid'): 422, ('422', 'audio_too_long'): 422,
           ('429', 'transcription_quota_exceeded'): 429, ('503', 'transcription_saturated'): 503,
           ('503', 'transcription_unavailable'): 503, ('503', 'hub_unavailable'): 503}
UNAVAILABLE = TableError(503, code='transcription_unavailable')


class Dictation(Strict):
    lang: Literal['fr', 'en'] = 'fr'
    audio: str = Field(min_length=1, max_length=(MAX_AUDIO + 2) // 3 * 4 + 4)  # base64 de 2 Mio au plus


def known_names(*groups):
    """Noms sans doublon ni vide, ≤ 80 caractères, 100 au plus ; les derniers groupes passent en dernier (les plus utiles :
    Whisper ne garde que la fin d'une invite trop longue) et, en cas de dépassement, ce sont les premiers qui sautent."""
    seen, result = set(), []
    for group in groups:
        for name in group:
            name = re.sub(r'\s+', ' ', name).strip()[:MAX_NAME].strip() if isinstance(name, str) else ''
            if name and name.casefold() not in seen:
                seen.add(name.casefold())
                result.append(name)
    return result[-MAX_NAMES:]


class Transcription:
    def __init__(self, rooms, *, timeout=5.0, transport=None):
        self.rooms, self.timeout, self.transport = rooms, timeout, transport

    @property
    def sources(self):
        return self.rooms.sources

    async def names(self, actor, context, session_id, rid):
        """SV-8 : ce que CE joueur connaît. Un carnet ou un personnage illisible n'empêche jamais la dictée."""
        from rpg_table.party import party_summary
        notebook, characters = [], []
        if context['role'] == 'player':
            for kind in ('npc', 'place'):
                try:
                    page = await self.rooms.notebook.call(actor, session_id, rid, 'GET', '', permission='read',
                                                          params={'kind': kind, 'limit': 200})
                    notebook += [item.get('title') for item in page.get('items') or [] if isinstance(item, dict)]
                except (TableError, AttributeError, TypeError):
                    pass
        try:
            party = await party_summary(self.sources, self.rooms.hub, context, session_id, {'tokens': []}, 'player', None, rid)
            characters = [item.get('name') for item in party['characters']]
        except (TableError, KeyError, TypeError):
            pass
        return known_names(notebook, characters)

    async def transcribe(self, actor, session_id, body, rid):
        if actor.get('token_use') != 'user':
            raise TableError(403)
        try:
            if len(base64.b64decode(body.audio, validate=True)) > MAX_AUDIO:
                raise TableError(413, code='audio_too_large')
        except (binascii.Error, ValueError):
            raise TableError(422, code='audio_invalid') from None
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        payload = {'campaign_ref': context['campaign_ref'], 'player_sub': actor['sub'], 'lang': body.lang,
                   'vocabulary': await self.names(actor, context, session_id, rid), 'audio': body.audio}
        try:
            token = await self.sources._token('media', rid, scopes=['media:generate'])
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False,
                    transport=self.transport or self.sources.transports.get('media', self.sources.transport)) as client:
                response = await client.post(self.sources.origins['media'] + '/api/v1/transcriptions', json=payload,
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid, 'Accept': 'application/json'})
            answer = response.json()
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, TableError):
            raise UNAVAILABLE from None
        if response.status_code == 200 and isinstance(answer, dict) and isinstance(answer.get('text'), str):
            return {'text': answer['text'], 'lang': answer.get('lang') if answer.get('lang') in ('fr', 'en') else body.lang,
                    'provider': str(answer.get('provider') or '')[:80], 'model': str(answer.get('model') or '')[:80],
                    'external': answer.get('external') is True}
        try:
            code = answer['error']['details'][0]['code']
        except (KeyError, IndexError, TypeError):
            code = None
        status = RELAYED.get((str(response.status_code), code))
        raise TableError(status, code=code) if status else UNAVAILABLE


def attach_transcription(app, rooms, actor, query):
    service = app.state.transcription = Transcription(rooms)

    @app.post('/api/v1/sessions/{ident}/transcription')
    async def transcription(ident: UUID, body: Dictation, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        result = await service.transcribe(principal, str(ident), body, request.state.request_id)
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
