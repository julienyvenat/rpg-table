"""Page santé, lot 3 (SA-1 à SA-3) : voyant des membres envoyé aux écrans de la table par WebSocket."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import httpx

from rpg_table.errors import TableError
from rpg_table.health_light import UNKNOWN, HealthLight, readable
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)

ORANGE = {'level': 'orange', 'message': {'fr': 'La table de jeu est lente en ce moment.', 'en': 'The game table is slow right now.'},
          'notice': {'text': 'Maintenance ce soir.', 'ends_at': '2026-12-06T22:00:00.000Z'}, 'computed_at': '2026-12-06T10:00:00.000Z'}


class FakeRooms:
    def __init__(self, answer):
        self.answer, self.sent = answer, []
        self.rooms = {'session/a': 'room-a', 'session/b': 'room-b'}
        self.hub = SimpleNamespace(request=self.request)

    async def request(self, method, path, rid, **kwargs):
        assert (method, path) == ('GET', '/api/v1/health/status')
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    async def broadcast(self, room, event):
        self.sent.append((room, event))


def test_readable_keeps_only_the_light_and_never_turns_garbage_into_green():
    assert readable(ORANGE) == {k: ORANGE[k] for k in ('level', 'message', 'notice')}
    assert readable({**ORANGE, 'services': {'rpg-table': 'détail admin'}, 'notice': None})['notice'] is None
    for broken in ({}, {**ORANGE, 'level': 'blue'}, {**ORANGE, 'message': {'fr': 'x'}}, {**ORANGE, 'message': 'x'},
                   {**ORANGE, 'message': {'fr': 'x' * 301, 'en': 'y'}}):
        assert readable(broken) == UNKNOWN
    assert readable({**ORANGE, 'notice': {'text': 'x' * 501, 'ends_at': 'z'}})['notice'] is None


def test_poll_broadcasts_changes_to_every_game_once_and_falls_back_to_unknown():
    rooms = FakeRooms(ORANGE)
    light = HealthLight(rooms)
    assert light.payload == UNKNOWN
    assert asyncio.run(light.poll()) is True
    assert [room for room, _ in rooms.sent] == ['room-a', 'room-b']
    event = rooms.sent[0][1]
    assert event['type'] == 'health.status' and event['payload']['level'] == 'orange'
    assert event['payload']['notice']['text'] == 'Maintenance ce soir.'
    assert asyncio.run(light.poll()) is False and len(rooms.sent) == 2  # inchangé : rien de renvoyé
    rooms.answer = TableError(503)  # hub injoignable : état inconnu, pas le dernier orange connu
    assert asyncio.run(light.poll()) is True and light.payload == UNKNOWN


def test_real_hub_light_reaches_players_on_connect_and_on_change(live):
    # Bout en bout : faux collecteur → vrai hub (voyant des membres) → table (jeton de service hub:read) → WebSocket.
    state = {'level': 'green', 'message': {'fr': 'Tout fonctionne normalement.', 'en': 'Everything is working normally.'}}

    def collector(request):
        now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')
        return httpx.Response(200, json=state | {'computed_at': now, 'services': {'rpg-table': {'level': state['level'], 'reason': 'x'}}})
    health = live.hub.state.health
    health.url, health.token, health.transport = 'http://rpg-sante:8000', 'jeton', httpx.MockTransport(collector)
    health.forget()  # le premier relevé de la table, au démarrage, a gardé « inconnu » 10 s dans le hub
    light = live.app.state.light
    assert live.client.portal.call(light.poll) is True
    assert light.payload['level'] == 'green'
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        # Premier événement de la connexion, avant session.ready : le voyant est là dès l'ouverture de l'écran.
        alice.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        first = alice.receive_json()
        assert first['type'] == 'health.status' and first['payload']['level'] == 'green'
        until(alice, 'presence.updated')
        # Lenteur simulée de la table et message manuel de l'admin : le voyant passe à l'orange avec le message.
        state.update(level='orange', message=ORANGE['message'])
        health.set_notice(live.gm.id, 'Maintenance ce soir.', datetime.now(timezone.utc) + timedelta(hours=1))
        health.forget()
        assert live.client.portal.call(light.poll) is True
        event = until(alice, 'health.status')
        assert set(event['payload']) == {'level', 'message', 'notice'}
        assert event['payload']['level'] == 'orange'
        assert event['payload']['message']['en'] == 'The game table is slow right now.'
        assert event['payload']['notice']['text'] == 'Maintenance ce soir.'
