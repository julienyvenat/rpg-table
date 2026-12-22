"""Rôle observateur, lot 2 (CDC Rôle observateur, OB-8, OB-9, §9 ; docs/observers.md) : le chat des observateurs.

Un canal à part, dans sa propre table : jamais un message de la table, ni dans le journal, ni chez le MJ, ni chez les
joueurs, ni sur la télé pendant la séance ; seuls les observateurs admis l'écrivent et le lisent. Une fois la séance
terminée, les membres de la campagne peuvent le lire. Vrai hub, vrais jetons (comme tests/test_observer.py).
"""
from uuid import uuid4

import pytest

from rpg_table.hub import OBSERVER_COMMANDS, observer_read
from rpg_table.realtime import Command
from tests.test_observer import SESSION, Watcher, frames
from tests.test_rooms import auth, live, path, until  # noqa: F401 (fixture)
from tests.test_table_modes import command
from tests.test_tv_pairing import Tv, attach

SECRET = 'OBSERVER_ONLY_WORDS'


def say(watcher, text=SECRET, **extra):
    return watcher.write('POST', 'observer-chat', {'operation_id': str(uuid4()), 'text': text} | extra)


def end_session(live):
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    response = live.client.post(path(live, 'end'), headers=auth(live), json={'operation_id': str(uuid4()), 'expected_version': version})
    assert response.status_code == 200, response.text


@pytest.mark.parametrize('route, allowed', [
    (('GET', SESSION + '/observer-chat', None), True),
    (('POST', SESSION + '/observer-chat', None), True),
    (('POST', SESSION + '/observer-chat', 'tv'), True),
    (('DELETE', SESSION + '/observer-chat', None), False),
    (('PUT', SESSION + '/observer-chat', None), False),
    (('POST', SESSION + '/chat', None), False),  # jamais le chat de la table
    (('POST', SESSION + '/observer-chat/x', None), False),
    (('POST', SESSION + '/media', 'tv'), False),  # la seule écriture admise est celle du chat des observateurs
])
def test_observer_chat_is_the_only_write_in_the_whitelist(route, allowed):
    assert observer_read(route) is allowed
    assert 'observer_chat.send' in OBSERVER_COMMANDS and 'chat.send' not in OBSERVER_COMMANDS
    assert 'observer_chat.send' in Command.model_fields['type'].annotation.__args__


def test_observer_message_reaches_the_observers_alone_over_websocket_and_rest(live):
    """OB-8 : visible des seuls observateurs (WS + REST) ; joueur, MJ et télé n'en reçoivent rien pendant la séance."""
    first, second = Watcher(live, 'first'), Watcher(live, 'second')
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    sockets = {'gm': live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']),
               'alice': live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']),
               'tv': tv.ws(), 'first': first.ws(), 'second': second.ws()}
    opened = {name: socket.__enter__() for name, socket in sockets.items()}
    try:
        for socket in opened.values():
            socket.send_json(command('resume', {'after_seq': 0}))
            until(socket, 'state.snapshot')
        posted = say(first)
        assert posted.status_code == 200, posted.text
        # Les deux observateurs le reçoivent en direct, avec l'auteur et la séance.
        for name in ('first', 'second'):
            event = until(opened[name], 'observer_chat.message')
            assert event['payload']['text'] == SECRET and event['payload']['actor_sub'] == first.user.id, name
            assert event['payload']['session_id'] == live.session_id
        # Un message de la table ensuite : tout le monde le reçoit, preuve que rien n'a été retenu en route.
        live.client.post(path(live, 'chat'), headers=auth(live, 'alice'), json={'operation_id': str(uuid4()), 'text': 'APRES'})
        for name in ('gm', 'alice', 'tv'):
            assert SECRET not in str(frames(opened[name], 'APRES')), name
    finally:
        for socket in sockets.values():
            socket.__exit__(None, None, None)
    # REST : les observateurs le lisent ; ni le MJ ni un joueur ni la télé pendant la séance.
    for watcher in (first, second):
        items = watcher.get('observer-chat').json()['items']
        assert [item['text'] for item in items] == [SECRET]
    for who in ('gm', 'alice', 'bob'):
        denied = live.client.get(path(live, 'observer-chat'), headers=auth(live, who))
        assert denied.status_code == 403 and SECRET not in denied.text, who
    assert tv.get('observer-chat').status_code in (401, 403, 404)
    # Et jamais par les chemins de la table : événements, historiques de chat, messages privés, journal.
    for who in ('gm', 'alice'):
        for suffix in ('events', 'chat', 'chat?channel=ooc', 'private-messages'):
            body = live.client.get(path(live, suffix), headers=auth(live, who)).text
            assert SECRET not in body, (who, suffix)


def test_observer_chat_is_replayed_to_observers_only_and_never_from_before_admission(live):
    first = Watcher(live, 'first')
    assert say(first).status_code == 200
    late = Watcher(live, 'late')  # admis après : ne voit rien d'antérieur (OB-11)
    with late.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        assert say(late, 'APRES_ADMISSION').status_code == 200
        assert until(socket, 'observer_chat.message')['payload']['text'] == 'APRES_ADMISSION'
    assert [m['text'] for m in late.get('observer-chat').json()['items']] == ['APRES_ADMISSION']
    # Une reprise de l'observateur de départ rejoue tout le chat des observateurs, dans l'ordre.
    with first.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        replay = [until(socket, 'observer_chat.message')['payload']['text'] for _ in range(2)]
    assert replay == [SECRET, 'APRES_ADMISSION']
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        alice.send_json(command('resume', {'after_seq': 0}))
        until(alice, 'state.snapshot')
        alice.send_json(command('ping', {}))
        assert SECRET not in str(frames(alice, 'pong'))


def test_observer_chat_over_websocket_is_idempotent_and_players_cannot_use_it(live):
    first = Watcher(live, 'first')
    operation = str(uuid4())
    with first.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        for _ in range(2):  # même opération : un seul message
            socket.send_json(command('observer_chat.send', {'operation_id': operation, 'text': SECRET}))
            assert until(socket, 'ack')['payload']['operation_id'] == operation
        socket.send_json(command('observer_chat.send', {'operation_id': operation, 'text': 'AUTRE'}))
        assert until(socket, 'error')['payload']['error']['code'] == 'conflict'
        socket.send_json(command('observer_chat.send', {'operation_id': str(uuid4()), 'text': '   '}))
        assert until(socket, 'error')
    assert [m['text'] for m in first.get('observer-chat').json()['items']] == [SECRET]
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as alice:
        alice.send_json(command('resume', {'after_seq': 0}))
        until(alice, 'state.snapshot')
        alice.send_json(command('observer_chat.send', {'operation_id': str(uuid4()), 'text': 'FROM_PLAYER'}))
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'
    for who in ('gm', 'alice'):
        sent = live.client.post(path(live, 'observer-chat'), headers=auth(live, who),
                                json={'operation_id': str(uuid4()), 'text': 'FROM_MEMBER'})
        assert sent.status_code == 403, who
    assert 'FROM_' not in first.get('observer-chat').text


def test_observer_still_cannot_talk_to_the_table(live):
    """OB-8 : l'observateur ne parle pas à la table, ni en public, ni en privé, ni par le canal du chat de la table."""
    watcher = Watcher(live)
    for extra in ({}, {'to': 'gm'}, {'to': live.alice.id}, {'channel': 'ooc'}):
        response = watcher.write('POST', 'chat', {'operation_id': str(uuid4()), 'text': 'TO_THE_TABLE'} | extra)
        assert response.status_code == 403, extra
    # Le canal « observers » n'existe pas dans le chat de la table, et le chat des observateurs refuse un destinataire.
    assert watcher.write('POST', 'chat', {'operation_id': str(uuid4()), 'text': 'X', 'channel': 'observers'}).status_code in (403, 422)
    assert say(watcher, to='gm').status_code == 422
    assert say(watcher, 'x' * 2001).status_code == 422
    assert live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
                            json={'operation_id': str(uuid4()), 'text': 'X', 'channel': 'observers'}).status_code == 422
    with watcher.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        socket.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'TO_THE_TABLE'}))
        assert until(socket, 'error')['payload']['error']['code'] == 'forbidden'
    assert 'TO_THE_TABLE' not in live.client.get(path(live, 'events'), headers=auth(live)).text
    # Bearer : jamais de route d'observateur.
    assert live.client.post(path(live, 'observer-chat'), headers={'Authorization': 'Bearer ' + watcher.token},
                            json={'operation_id': str(uuid4()), 'text': 'X'}).status_code == 403


def test_after_the_session_ended_members_can_read_it_and_nobody_writes_any_more(live, monkeypatch):
    """OB-9 : les joueurs (et le MJ) le lisent après la séance ; l'écrire n'est plus possible, ni à personne."""
    async def rules_notice(context, rid):
        return None
    monkeypatch.setattr(live.app.state.sources, 'rules_notice', rules_notice, raising=False)
    watcher = Watcher(live)
    assert say(watcher).status_code == 200
    for who in ('gm', 'alice'):
        assert live.client.get(path(live, 'observer-chat'), headers=auth(live, who)).status_code == 403
    live.client.post(path(live, 'chat'), headers=auth(live, 'alice'), json={'operation_id': str(uuid4()), 'text': 'TABLE_TALK'})
    store = live.app.state.store
    assert store.observer_chat_readable(live.session_id) is False  # la séance court : pas de bouton de lecture
    assert watcher.get('browser-context').json()['observer_chat_readable'] is False
    end_session(live)
    assert store.observer_chat_readable(live.session_id) is True
    for who in ('gm', 'alice', 'bob'):
        response = live.client.get(path(live, 'observer-chat'), headers=auth(live, who))
        assert response.status_code == 200, (who, response.text)
        body = response.json()
        assert [m['text'] for m in body['items']] == [SECRET] and body['readable'] is True
        assert body['items'][0]['author_role'] == 'observer' and 'TABLE_TALK' not in response.text
        assert 'actor_sub' not in body['items'][0] and watcher.user.id not in response.text, who  # ni compte ni sujet
    refused = say(watcher, 'TROP_TARD')
    assert refused.status_code == 409 and refused.json()['error']['code'] == 'session_ended'
    # Sur la télé, toujours rien, même après la séance.
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    assert tv.get('observer-chat').status_code in (401, 403, 404)
    # Les récapitulatifs et le journal de la table n'en contiennent rien.
    assert SECRET not in live.client.get(path(live, 'recap'), headers=auth(live, 'alice')).text
    assert SECRET not in live.client.get(path(live, 'lifecycle'), headers=auth(live)).text


def test_observer_chat_pagination_and_stranger(live):
    watcher = Watcher(live)
    for number in range(5):
        assert say(watcher, f'LINE_{number}').status_code == 200
    page = watcher.get('observer-chat?limit=2').json()
    assert [m['text'] for m in page['items']] == ['LINE_3', 'LINE_4'] and page['next_before_seq'] == page['items'][0]['seq']
    older = watcher.get(f"observer-chat?limit=2&before_seq={page['next_before_seq']}").json()
    assert [m['text'] for m in older['items']] == ['LINE_1', 'LINE_2']
    # Retiré par l'hôte : plus rien, ni en lecture ni en écriture.
    watcher.status('removed')
    assert watcher.get('observer-chat').status_code == 404
    assert say(watcher).status_code == 404
