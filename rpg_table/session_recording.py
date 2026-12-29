"""Transcription de la séance après coup (CDC Saisie vocale avec Whisper, lot 5, SV-12 à SV-14) : côté table.

Désactivée par défaut (SV-13). Le MJ la propose ; chaque joueur présent répond sur son écran. L'enregistrement ne tourne
que si **tous les joueurs présents** ont accepté : un joueur qui arrive ensuite le suspend tant qu'il n'a pas répondu, et
**un seul refus** l'arrête pour toute la séance, avec effacement de tout ce qui a été enregistré. Les accords vivent en
mémoire, par séance : un redémarrage de la table arrête l'enregistrement, rien ne repart sans un nouvel accord.

Les écrans qui ont un micro ouvert dans le chat vocal (la télé du salon, les joueurs à distance, le MJ) envoient leur
audio par morceaux d'une minute ; la table les relaie à rpg-media avec qui parle (`docs/session-transcription.md` de
rpg-media), sans rien garder. En fin de séance, elle ferme l'enregistrement : rpg-media le transcrit la nuit et efface
l'audio (SV-14, SV-15). Le texte n'est lisible que du MJ (`GET …/recording/transcripts`).
"""
import asyncio
import base64
import binascii
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

import httpx
from fastapi import Request
from pydantic import Field, StrictBool

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

AUDIO_MAXIMUM = 2 * 1024 * 1024  # contrat de rpg-media : 2 Mio et 90 s par morceau
TIMEOUT = 10
SALON = 'Salon'
RETRIES = 12  # effacement après un refus : 30 s, 1 min, 2 min… puis toutes les heures


class Answer(Strict):
    accept: StrictBool


class Piece(Strict):
    started_at: datetime
    audio: str = Field(min_length=1, max_length=(AUDIO_MAXIMUM + 2) // 3 * 4)


@dataclass
class Recording:
    requested: bool = False
    refused: bool = False
    closed: bool = False
    answers: dict = field(default_factory=dict)  # sub du joueur -> bool
    media_id: str | None = None
    # Tous les joueurs vus dans la partie depuis la proposition : un téléphone qui se verrouille ne sort pas de la liste.
    seen: set = field(default_factory=set)
    labels: dict = field(default_factory=dict)  # sub -> libellé lu par le MJ


class SessionRecording:
    def __init__(self, rooms, *, transport=None, timeout=TIMEOUT):
        self.rooms, self.hub, self.sources = rooms, rooms.hub, rooms.sources
        self.transport, self.timeout = transport, timeout
        self.sessions: dict[str, Recording] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        self.retries: set = set()
        self.retry_wait = 30.0

    def lock(self, session):
        return self.locks.setdefault(session, asyncio.Lock())

    # --- État ------------------------------------------------------------------------------------------------------

    def present_players(self, session):
        """Joueurs connectés avec leur compte (ni télé, ni observateur, ni MJ)."""
        room = self.rooms.rooms.get(session)
        if room is None:
            return set()
        return {peer.actor['sub'] for peer in tuple(room.peers)
                if peer.actor.get('token_use') == 'user' and peer.role == 'player' and '_observer' not in peer.actor
                and peer.view != 'tv'}

    def expected(self, session, current):
        """Qui doit avoir accepté : tous les joueurs vus depuis la proposition, présents ou partis entre-temps."""
        current.seen |= self.present_players(session)
        return set(current.seen)

    def state(self, session):
        current = self.sessions.get(session)
        if current is None or not current.requested:
            return 'off'
        if current.refused:
            return 'refused'
        if current.closed:
            return 'closed'
        expected = self.expected(session, current)
        if not expected or any(current.answers.get(sub) is not True for sub in expected):
            return 'asking' if current.media_id is None else 'waiting'
        return 'on'

    def view(self, session, sub):
        current = self.sessions.get(session) or Recording()
        state = self.state(session)
        expected = current.seen if current.requested else set()
        return {'state': state, 'mine': current.answers.get(sub),
                'accepted': sum(1 for player in expected if current.answers.get(player) is True),
                'expected': len(expected)}

    async def announce(self, session):
        """À tous les écrans de la partie : chacun relit son état (indicateur, question, micro qui enregistre ou non)."""
        room = self.rooms.rooms.get(session)
        if room is not None:
            await self.rooms.broadcast(room, {'v': 1, 'type': 'recording.updated', 'transient': True,
                                              'payload': {'state': self.state(session)}})

    # --- Routes ----------------------------------------------------------------------------------------------------

    async def read(self, actor, session, rid):
        context = await self.hub.authorize(actor, session, rid, permission='read', running=False)
        return self.view(session, None if actor.get('token_use') == 'tv' else actor['sub']) | {'role': context['role']}

    async def request(self, actor, session, rid):
        """Le MJ (humain ou hôte d'une table au MJ IA) propose ; personne n'est enregistré avant l'accord de tous."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='state', gm=True)
        async with self.lock(session):
            current = self.sessions.setdefault(session, Recording())
            if current.refused or current.closed:
                raise TableError(409, code='recording_refused' if current.refused else 'recording_closed')
            current.requested = True
            # Tous les joueurs de la campagne au hub, connectés ou non (téléphone verrouillé depuis longtemps) : chacun doit
            # répondre. Un joueur absent ce soir empêche donc l'enregistrement, jamais l'inverse.
            members = await self.hub.members(context['campaign_ref'], rid)
            current.seen |= {sub for sub, member in members.items() if member.get('role') == 'player'}
        await self.announce(session)
        return self.view(session, actor['sub'])

    async def answer(self, actor, session, body, rid):
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='state')
        if context['role'] != 'player' or context.get('observer'):
            raise TableError(403)
        async with self.lock(session):
            current = self.sessions.get(session)
            if current is None or not current.requested or current.closed:
                raise TableError(409, code='recording_not_requested')
            if current.refused:
                return self.view(session, actor['sub'])
            current.answers[actor['sub']] = body.accept
            current.seen.add(actor['sub'])
            try:
                if not body.accept:
                    # SV-13 : un refus suffit ; ce qui a déjà été enregistré part avec lui.
                    current.refused = True
                    await self.erase(session, current, rid)
                else:
                    await self.opened(session, context, current, rid)
            finally:
                await self.announce(session)
        return self.view(session, actor['sub'])

    async def erase(self, session, current, rid):
        """Effacement chez rpg-media après un refus ; s'il échoue, réessayé en tâche de fond, de plus en plus espacé
        (jusqu'à ~1 h) : un enregistrement refusé n'est jamais fermé (donc jamais transcrit) par la table."""
        if current.media_id is None or await self.delete_once(current, rid):
            return
        task = asyncio.create_task(self.erase_later(current, rid))
        self.retries.add(task)
        task.add_done_callback(self.retries.discard)

    async def erase_later(self, current, rid):
        wait = self.retry_wait
        for _ in range(RETRIES):
            await asyncio.sleep(wait)
            if current.media_id is None or await self.delete_once(current, rid):
                return
            wait = min(wait * 2, 3600)

    async def delete_once(self, current, rid):
        try:
            await self.media('DELETE', f'/api/v1/session-recordings/{current.media_id}', rid)
        except TableError as error:
            if error.status != 404:  # 404 : déjà effacé
                return False
        current.media_id = None
        return True

    async def opened(self, session, context, current, rid):
        """Ouvert chez rpg-media au premier moment où tous les joueurs présents ont accepté, jamais avant."""
        if self.state(session) == 'on' and current.media_id is None:
            created = await self.media('POST', '/api/v1/session-recordings', rid, json={
                'campaign_ref': context['campaign_ref'], 'session_ref': 'hub:session/' + session, 'lang': 'fr',
                'vocabulary': []})
            if not isinstance(created.get('recording_id'), str):
                raise TableError(503, code='recording_unavailable')
            current.media_id = created['recording_id']
        return current.media_id

    async def piece(self, actor, session, body, rid):
        """Un morceau d'une minute du micro de cet écran. Hors état « on » : refusé, l'écran arrête d'enregistrer."""
        tv = actor.get('token_use') == 'tv'
        if not tv and actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='read' if tv else 'state')
        if context.get('observer'):
            raise TableError(403)
        current = self.sessions.get(session)
        if self.state(session) != 'on' or current is None:
            raise TableError(409, code='recording_off')
        try:
            audio = base64.b64decode(body.audio, validate=True)
        except (binascii.Error, ValueError):
            raise TableError(422, code='recording_rejected') from None
        if not audio or len(audio) > AUDIO_MAXIMUM:
            raise TableError(422, code='recording_rejected')
        del audio
        speaker_sub, speaker = await self.speaker(actor, session, context, current, rid)
        # Sous le verrou de la séance, revérifié : un refus ou une arrivée passés pendant ce temps arrêtent le morceau.
        async with self.lock(session):
            if self.state(session) != 'on':
                raise TableError(409, code='recording_off')
            media_id = await self.opened(session, context, current, rid)
            await self.media('POST', f'/api/v1/session-recordings/{media_id}/segments', rid, json={
                'speaker_sub': speaker_sub, 'speaker': speaker, 'started_at': body.started_at.isoformat(),
                'audio': body.audio})
        return {}

    async def speaker(self, actor, session, context, current, rid):
        """Qui parle (SV-12) : le joueur et son personnage, le MJ, ou « Salon » pour la télé (le micro du salon compte pour
        une personne). La télé n'a pas de compte : ses morceaux sont rattachés au MJ de la campagne, membre au hub."""
        if actor.get('token_use') == 'tv':
            if 'tv' not in current.labels:
                members = await self.hub.members(context['campaign_ref'], rid)
                gm = next((sub for sub, member in sorted(members.items()) if member.get('role') == 'gm'), None)
                if gm is None:
                    raise TableError(409, code='recording_off')
                current.labels['tv'] = gm
            return current.labels['tv'], SALON
        sub = actor['sub']
        if sub not in current.labels:
            label = 'MJ'
            if context['role'] == 'player':
                label = 'Joueur'
                try:
                    owners = await self.hub.owners(context, session, rid)
                    refs = sorted(ref for ref, owner in owners.items() if owner == sub)
                    body = await asyncio.wait_for(self.sources.character(refs[0], context, rid, owners=owners), 2) if refs else None
                    if isinstance(body, dict) and isinstance(body.get('name'), str) and body['name'].strip():
                        label = body['name'].strip()[:120]
                except Exception:
                    pass  # au mieux : le compte reste dans speaker_sub, le MJ voit « Joueur »
            current.labels[sub] = label
        return sub, current.labels[sub]

    async def close(self, session, rid):
        """Fin de séance : rpg-media transcrit la nuit. Appelé par la fin de partie ; jamais d'erreur vers l'appelant."""
        current = self.sessions.get(session)
        if current is None:
            return
        current.closed = True
        if current.refused:
            await self.erase(session, current, rid)  # refusé : effacé, jamais fermé pour la nuit
        elif current.media_id is not None:
            try:
                await self.media('POST', f'/api/v1/session-recordings/{current.media_id}/close', rid)
            except TableError:
                pass  # rpg-media ferme d'elle-même un enregistrement sans morceau depuis 6 h
        await self.announce(session)

    async def transcripts(self, actor, session, rid, ident=None):
        """SV-14 : le texte, pour le MJ seul ; rpg-media revérifie que la table est MJ de la campagne."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='read', gm=True, running=False)
        if ident is not None:
            found = await self.media('GET', f'/api/v1/session-recordings/{ident}', rid, read=True)
            if found.get('campaign_ref') != context['campaign_ref']:
                raise TableError(404)
            return found
        return await self.media('GET', '/api/v1/session-recordings', rid, read=True,
                                params={'campaign_ref': context['campaign_ref']})

    # --- rpg-media -------------------------------------------------------------------------------------------------

    async def media(self, method, path, rid, *, json=None, params=None, read=False):
        try:
            token = await self.sources._token('media', rid, scopes=['media:read' if read else 'media:generate'])
            async with httpx.AsyncClient(timeout=self.timeout, trust_env=False, follow_redirects=False,
                    transport=self.transport or self.sources.transports.get('media', self.sources.transport)) as client:
                response = await client.request(method, self.sources.origins['media'] + path, json=json, params=params,
                                                headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid})
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError, AttributeError):
            raise TableError(503, code='recording_unavailable') from None
        if response.status_code == 404:
            raise TableError(404)
        if response.status_code == 409:
            raise TableError(409, code='recording_off')
        if response.status_code in (413, 422):
            raise TableError(422, code='recording_rejected')
        if response.status_code >= 300:
            raise TableError(503, code='recording_unavailable')
        if response.status_code == 204:
            return {}
        try:
            data = response.json()
        except ValueError:
            raise TableError(503, code='recording_unavailable') from None
        if not isinstance(data, dict):
            raise TableError(503, code='recording_unavailable')
        return data


def attach_session_recording(app, rooms, actor, query):
    service = app.state.session_recording = rooms.session_recording = SessionRecording(rooms)

    @app.get('/api/v1/sessions/{ident}/recording')
    async def read(ident: UUID, request: Request):
        query(request, set())
        return await service.read(await actor(request), str(ident), request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/recording/request')
    async def ask(ident: UUID, request: Request):
        query(request, set())
        return await service.request(await actor(request), str(ident), request.state.request_id)

    @app.put('/api/v1/sessions/{ident}/recording/consent')
    async def consent(ident: UUID, body: Answer, request: Request):
        query(request, set())
        return await service.answer(await actor(request), str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/recording/pieces')
    async def piece(ident: UUID, body: Piece, request: Request):
        query(request, set())
        return await service.piece(await actor(request), str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/recording/transcripts')
    async def transcripts(ident: UUID, request: Request):
        query(request, set())
        return await service.transcripts(await actor(request), str(ident), request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/recording/transcripts/{recording}')
    async def transcript(ident: UUID, recording: UUID, request: Request):
        query(request, set())
        return await service.transcripts(await actor(request), str(ident), request.state.request_id, str(recording))
