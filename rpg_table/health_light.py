"""Page santé, lot 3 (SA-1 à SA-3) : voyant des membres sur les écrans de la table.

Toutes les 30 s, la table lit le voyant du hub (`GET /api/v1/health/status`, jeton de service `hub:read`) et, s'il a
changé, l'envoie à toutes les connexions en événement `health.status` ; chaque nouvelle connexion le reçoit en
premier, avant `session.ready`. Le hub ne donne que le niveau, la phrase FR + EN et le message manuel : aucun détail
de la page admin.
Hub injoignable ou réponse illisible : « état inconnu », jamais un faux vert."""
import asyncio
import os
import re
from contextlib import suppress
from copy import deepcopy
from typing import Literal
from uuid import UUID

from pydantic import Field

from rpg_table.errors import TableError, request_id
from rpg_table.schemas import Strict

INTERVAL_S = 30
LEVELS = ('green', 'orange', 'red', 'unknown')
UNKNOWN = {'level': 'unknown', 'message': {'fr': 'État de la plateforme inconnu pour le moment.',
                                           'en': 'Platform status is unknown right now.'}, 'notice': None}


def _text(value, limit):
    return value if isinstance(value, str) and 0 < len(value) <= limit else None


def readable(body):
    """Ne garde que les champs du voyant, bornés ; tout écart donne « état inconnu »."""
    message = body.get('message') if isinstance(body.get('message'), dict) else {}
    fr, en = _text(message.get('fr'), 300), _text(message.get('en'), 300)
    if body.get('level') not in LEVELS or fr is None or en is None:
        return deepcopy(UNKNOWN)
    notice = body.get('notice') if isinstance(body.get('notice'), dict) else {}
    text, ends_at = _text(notice.get('text'), 500), _text(notice.get('ends_at'), 40)
    return {'level': body['level'], 'message': {'fr': fr, 'en': en},
            'notice': {'text': text, 'ends_at': ends_at} if text and ends_at else None}


class HealthLight:
    def __init__(self, rooms):
        self.rooms = rooms
        self.payload = deepcopy(UNKNOWN)
        self.task = None

    def event(self):
        return {'v': 1, 'type': 'health.status', 'payload': deepcopy(self.payload)}

    async def poll(self):
        try:
            payload = readable(await self.rooms.hub.request('GET', '/api/v1/health/status', request_id()))
        except TableError:
            payload = deepcopy(UNKNOWN)
        if payload == self.payload:
            return False
        self.payload = payload
        for room in list(self.rooms.rooms.values()):
            await self.rooms.broadcast(room, self.event())
        return True

    async def watch(self):
        while True:
            with suppress(Exception):
                await self.poll()
            await asyncio.sleep(INTERVAL_S)

    def start(self):
        self.task = asyncio.create_task(self.watch())

    async def close(self):
        if self.task is not None:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task


# ---- « Signaler un problème » (CDC Messages d'erreur guidés, lot 4 : ME-8 à ME-10) ----
SAFE = r'^[A-Za-z0-9_.:/+@-]{1,100}$'


class Viewport(Strict):
    width: int = Field(ge=0, le=20000)
    height: int = Field(ge=0, le=20000)
    ratio: float = Field(ge=0, le=16)


class Entry(Strict):
    at: str = Field(pattern=r'^[0-9T:.+Z-]{10,40}$')
    text: str = Field(max_length=300)


class ScreenState(Strict):
    """État technique de l'écran (v1.1, ME-17) : taille, navigateur, dernières erreurs (codes) et derniers événements
    (types, jamais leur contenu). La version n'en fait pas partie : la table donne la sienne."""
    viewport: Viewport | None = None
    browser: str = Field(default='', max_length=300)
    errors: list[Entry] = Field(default_factory=list, max_length=20)
    events: list[Entry] = Field(default_factory=list, max_length=30)


class ReportCommand(Strict):
    """Envoyé par l'écran : quel écran, une phrase facultative, l'identifiant de sa dernière requête en échec ; v1.1 :
    la capture de l'écran (absente si décochée, ME-18) et son état technique."""
    screen: Literal['player', 'gm', 'host']
    text: str = Field(default='', max_length=1000)
    request_id: str | None = Field(default=None, pattern=SAFE)
    capture: str | None = Field(default=None, max_length=2_800_000, pattern=r'^data:image/(png|jpeg|webp);base64,')
    state: ScreenState | None = None
    operation_id: UUID | None = None  # toute mutation de l'interface en porte un ; inutile ici


async def report(hub, actor, session, command, rid):
    """La table authentifie le joueur (membre de la partie) puis transmet au hub avec son jeton de service ; le hub
    ajoute l'heure et le garde pour la seule page admin. Rien d'autre que ces champs ne part."""
    if actor.get('token_use') != 'user':
        raise TableError(403)
    await hub.authorize(actor, session, rid, permission='read', running=False)
    body = {'screen': command.screen, 'text': command.text, 'session_id': 'session/' + session,
            'user_id': actor['sub']} | ({'request_id': command.request_id} if command.request_id else {})
    if command.capture is not None:
        body['capture'] = command.capture  # le hub vérifie que c'est bien l'image annoncée
    if command.state is not None:
        version = os.environ.get('RPG_VERSION') or ''
        body['state'] = command.state.model_dump() | ({'version': version} if re.fullmatch(SAFE, version) else {})
    sent = await hub.request('POST', '/api/v1/reports', rid, json=body, keep=(404, 422, 429))
    number = sent.get('number') if isinstance(sent, dict) else None
    return {'status': 'sent'} | ({'number': number} if isinstance(number, int) else {})
