"""Reprise à 0 d'une partie longue (accès rapide, YVE-500) : un écran qui rouvre la table reçoit tout l'historique, dans
l'ordre, sans retenir la table pendant ce temps. Le hub est ralenti comme sur un NAS chargé : un contrôle d'accès par
trame rejouée (plus de 100 trames, la file d'un écran) tenait la partie plusieurs secondes."""
import asyncio
from time import monotonic
from uuid import uuid4

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.test_rooms import auth, live, path, until  # noqa: F401

HISTORY = 250


def chat(live, text, who='gm'):
    response = live.client.post(path(live, 'chat'), headers=auth(live, who), json={'operation_id': str(uuid4()), 'text': text})
    assert response.status_code == 200, response.text
    return response


def slow_hub(live, delay=0.03):
    hub = live.app.state.hub
    request = hub.request

    async def slow(*args, **kwargs):
        await asyncio.sleep(delay)
        return await request(*args, **kwargs)
    hub.request = slow


def test_resume_from_zero_on_a_long_game_does_not_hold_the_table(live):
    for index in range(HISTORY):
        chat(live, f'LIGNE_{index}')
    slow_hub(live)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        alice.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        assert until(alice, 'session.ready')
        until(alice, 'state.snapshot')
        # Pendant le rejeu de cet écran, le MJ écrit : sa ligne passe aussitôt.
        started = monotonic()
        chat(live, 'PENDANT_LA_REPRISE')
        waited = monotonic() - started
        ping = str(uuid4())
        alice.send_json({'v': 1, 'type': 'ping', 'request_id': ping, 'payload': {}})
        lines = []
        while True:
            event = alice.receive_json()
            if event['type'] == 'pong' and event.get('request_id') == ping:
                break
            if event['type'] == 'chat.message':
                lines.append((event['seq'], event['payload']['text']))
    assert waited < 1.5, f'écriture du MJ retenue {waited:.2f} s par la reprise'
    # Tout l'historique, dans l'ordre, puis la ligne écrite pendant la reprise, une seule fois.
    assert [text for _, text in lines] == [f'LIGNE_{index}' for index in range(HISTORY)] + ['PENDANT_LA_REPRISE']
    assert [seq for seq, _ in lines] == sorted(seq for seq, _ in lines)


def test_a_frame_produced_during_the_check_is_checked_again(live):
    """Un contrôle ne couvre que les trames déjà en file quand il commence : une ligne produite pendant ses allers-retours
    au hub, après l'exclusion d'alice, ne lui est jamais livrée."""
    from rpg_hub.core.campaigns import Membership
    from sqlmodel import Session
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        alice.send_json({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}})
        until(alice, 'presence.updated')
        hub, rooms = live.app.state.hub, live.app.state.rooms
        authorize, armed = hub.authorize, [True]

        async def excluded_meanwhile(*args, **kwargs):
            context = await authorize(*args, **kwargs)
            if armed and kwargs.get('permission') == 'read':
                armed.clear()
                with Session(live.accounts.engine) as db:
                    member = db.get(Membership, (live.campaign.id, live.alice.id))
                    member.active = False; db.add(member); db.commit()
                await rooms.broadcast(rooms.rooms[live.session_id], {'v': 1, 'type': 'chat.message', 'event_id': str(uuid4()),
                    'seq': 10_000, 'created_at': '2026-12-28T00:00:00Z', 'payload': {'actor_sub': 'user/mj', 'text': 'APRES_EXCLUSION'}})
            return context
        hub.authorize = excluded_meanwhile
        chat(live, 'AVANT_EXCLUSION')
        received = []
        with pytest.raises(WebSocketDisconnect):
            while True:
                received.append(alice.receive_json())
    texts = [e['payload'].get('text') for e in received if e['type'] == 'chat.message']
    assert 'AVANT_EXCLUSION' in texts and 'APRES_EXCLUSION' not in texts
