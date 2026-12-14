"""Carte X par le vrai gestionnaire WebSocket (`Rooms.connect`), sans hub réel : ni journal ni appel au hub ne relient
la carte à son auteur, joueur ou hôte (garde-fous GF-10, CDC §13, tests par rôle)."""
import asyncio
import io
import json
import logging
from uuid import uuid4

import pytest

from rpg_table.console import Console
from rpg_table.guard import TableGuard
from rpg_table.logging_utils import LOGGER_NAME, log_event
from tests.test_agents import bridge  # noqa: F401  (fixture)
from tests.test_table_guard import Sheets


class Socket:
    def __init__(self):
        self.inbox, self.sent, self.closed = asyncio.Queue(), [], None
        self.headers, self.query_params, self.scope = {'authorization': 'Bearer token'}, {}, {'subprotocols': ['rpg-table.v1']}

    async def accept(self, subprotocol=None):
        pass

    async def receive(self):
        return await self.inbox.get()

    async def send_json(self, message):
        self.sent.append(message)

    async def close(self, code=None):
        self.closed = code

    def push(self, kind, payload=None, rid=None):
        rid = rid or str(uuid4())
        self.inbox.put_nowait({'type': 'websocket.receive',
                               'text': json.dumps({'v': 1, 'type': kind, 'request_id': rid, 'payload': payload or {}})})
        return rid

    async def until(self, predicate):
        for _ in range(400):
            found = [m for m in self.sent if predicate(m)]
            if found:
                return found[-1]
            await asyncio.sleep(.005)
        raise AssertionError(self.sent)


class Identity:
    def __init__(self, actor):
        self.actor = actor

    async def verify(self, token):
        return self.actor


@pytest.mark.parametrize('who', ['alice', 'gm'])
def test_x_card_over_the_websocket_leaves_no_trace_of_its_author(bridge, who):
    b = bridge
    rooms = b.agents.rooms
    rooms.agents, rooms.console = b.agents, Console(rooms)
    rooms.guard = TableGuard(rooms, sheets=Sheets(b.ref))
    play = rooms.guard.x_card

    async def probed(*args):
        # Sonde : toute ligne écrite pendant la carte X (avertissement d'une bibliothèque, par exemple) prend ce contexte.
        log_event('test.probe', 'Probe line inside the X card command')
        return await play(*args)
    rooms.guard.x_card = probed
    actor = getattr(b, who)
    rooms.identity = Identity(actor)
    calls, authorize = [], b.hub.authorize

    async def recorded(principal, session, rid, **kwargs):
        calls.append(rid)
        return await authorize(principal, session, rid, **kwargs)
    b.hub.authorize = recorded
    stream, logger = io.StringIO(), logging.getLogger(LOGGER_NAME)
    handler = logging.StreamHandler(stream)

    async def run():
        socket = Socket()
        task = asyncio.create_task(rooms.connect(socket, b.session))
        socket.push('resume', {'after_seq': 0, 'lang': 'fr', 'view': 'default'})
        await socket.until(lambda m: m.get('type') == 'state.snapshot')
        level = logger.level
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
        try:
            # Commande journalisée (chat invalide) : elle revérifie la connexion et sert de contrôle positif.
            ping = socket.push('chat.send', {'text': ''})
            await socket.until(lambda m: m.get('type') == 'error' and m.get('request_id') == ping)
            mark = len(stream.getvalue())
            played = socket.push('x_card.play')
            await socket.until(lambda m: m.get('type') == 'ack' and m.get('request_id') == played)
            await socket.until(lambda m: m.get('type') == 'x_card.played')
        finally:
            logger.removeHandler(handler)
            logger.setLevel(level)
        socket.inbox.put_nowait({'type': 'websocket.disconnect'})
        await asyncio.wait_for(task, 5)
        return ping, played, socket, mark

    ping, played, socket, mark = asyncio.run(run())
    before = [json.loads(line) for line in stream.getvalue()[:mark].splitlines() if line.startswith('{')]
    # Contrôle positif : la capture marche, la commande d'avant porte bien son auteur.
    assert any(line.get('event') == 'ws.command' and line.get('request_id') == ping and line.get('user_id') == actor['sub']
               for line in before), before
    # Aucun appel au hub sous l'identifiant de la commande : la connexion venait d'être revérifiée.
    assert played not in calls
    lines = [json.loads(line) for line in stream.getvalue()[mark:].splitlines() if line.startswith('{')]
    probe = [line for line in lines if line.get('event') == 'test.probe']
    assert len(probe) == 1 and probe[0]['session_id'] == b.session and probe[0].get('request_id')
    assert all(line.get('user_id') != actor['sub'] and line.get('request_id') != played for line in lines), lines
    assert not any(line.get('event') == 'ws.command' and line.get('type') == 'x_card.play' for line in lines)
    seen = [m for m in socket.sent if m.get('type') == 'x_card.played']
    assert seen and all(m['payload'] == {} for m in seen) and actor['sub'] not in json.dumps(seen)
