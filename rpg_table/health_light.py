"""Page santé, lot 3 (SA-1 à SA-3) : voyant des membres sur les écrans de la table.

Toutes les 30 s, la table lit le voyant du hub (`GET /api/v1/health/status`, jeton de service `hub:read`) et, s'il a
changé, l'envoie à toutes les connexions en événement `health.status` ; chaque nouvelle connexion le reçoit en
premier, avant `session.ready`. Le hub ne donne que le niveau, la phrase FR + EN et le message manuel : aucun détail
de la page admin.
Hub injoignable ou réponse illisible : « état inconnu », jamais un faux vert."""
import asyncio
from contextlib import suppress
from copy import deepcopy

from rpg_table.errors import TableError, request_id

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
