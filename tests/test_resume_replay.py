"""Reprise à 0 d'une partie longue (accès rapide, YVE-500) : un écran qui rouvre la table reçoit tout l'historique, dans
l'ordre, sans retenir la table pendant ce temps. Le hub est ralenti comme sur un NAS chargé : un contrôle d'accès par
trame rejouée (plus de 100 trames, la file d'un écran) tenait la partie plusieurs secondes."""
import asyncio
from time import monotonic
from uuid import uuid4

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
