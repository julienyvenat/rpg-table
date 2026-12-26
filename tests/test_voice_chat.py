"""Chat vocal, lot 0 (CV-1, CV-2, CV-11) : signalisation WebRTC par la WebSocket de la table, relais TURN.

Vrai hub. La table ne fait que passer les offres, réponses et candidats ICE d'un écran à un autre : une trame ne va qu'à
son destinataire, jamais à un tiers ni à la télé quand elle ne lui est pas adressée ; rien n'est enregistré. Les
identifiants du relais TURN sont signés par la table, expirent et ne contiennent jamais le secret partagé.
"""
import base64
import hashlib
import hmac
import json
import logging
from contextlib import ExitStack
from dataclasses import replace
from time import monotonic, time
from uuid import uuid4

import pytest

from rpg_table.config import Settings
from rpg_table import voice_chat
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_tv_pairing import Tv, attach
from tests.test_zones import socket, wait

SECRET = 'turn-shared-secret-for-tests-0123456789'  # gitleaks:allow
SDP = 'v=0\r\no=- 4242 2 IN IP4 127.0.0.1\r\ns=-\r\nt=0 0\r\na=VOICE_MARKER\r\n'


def command(name, /, **payload):
    return {'v': 1, 'type': name, 'request_id': str(uuid4()), 'payload': payload}


def ask(ws, name, /, **payload):
    """The table's answer (ack or error) to one command."""
    sent = command(name, **payload)
    ws.send_json(sent)
    for _ in range(50):
        event = ws.receive_json()
        if event.get('request_id') == sent['request_id']:
            return event
    raise AssertionError('No answer')


def join(ws):
    """`voice.joined` (pair, relais, présents) arrive avant l'ack de `voice.join`."""
    sent = command('voice.join')
    ws.send_json(sent)
    joined = None
    for _ in range(50):
        event = ws.receive_json()
        if event['type'] == 'voice.joined':
            joined = event['payload']
        if event.get('request_id') == sent['request_id']:
            assert event['type'] == 'ack' and joined is not None, event
            assert joined['peer_id'] == event['payload']['peer_id']
            return joined
    raise AssertionError('No answer')


def drain(ws):
    """Every voice frame this screen received up to the pong of a ping."""
    ws.send_json(command('ping'))
    seen = []
    while (event := ws.receive_json())['type'] != 'pong':
        seen.append(event)
    return [e for e in seen if e['type'].startswith('voice.')]


def paired_tv(live):
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    return tv


def tv_socket(stack, tv):
    ws = stack.enter_context(tv.ws())
    ws.send_json(command('resume', after_seq=0))
    wait(ws, 'session.ready'); wait(ws, 'state.snapshot')
    return ws


def events(live):
    return live.client.get(path(live, 'events'), headers=auth(live)).json()


def test_two_remote_players_and_the_tv_join_and_a_signal_reaches_only_its_addressee(live, caplog):
    """CV-1, CV-2 : deux joueurs à distance et la télé du salon (un participant) ; une trame, son seul destinataire."""
    caplog.set_level(logging.DEBUG)
    before = events(live)
    tv = paired_tv(live)
    with ExitStack() as stack:
        alice, bob, gm = (stack.enter_context(socket(live, who)) for who in ('alice', 'bob', 'gm'))
        room = tv_socket(stack, tv)
        a, b, t = join(alice), join(bob), join(room)
        assert t['ice_servers'] == []  # sans relais configuré : connexions directes seulement
        assert [(p['kind'], p['subject']) for p in t['peers']] == [('player', live.alice.id), ('player', live.bob.id), ('tv', None)]
        for screen in (alice, bob, gm):  # tout écran sait qui est dans le chat vocal (la télé, par `voice.joined`)
            last = [e for e in drain(screen) if e['type'] == 'voice.peers'][-1]
            assert {p['peer_id'] for p in last['payload']['peers']} == {a['peer_id'], b['peer_id'], t['peer_id']}
            assert 'seq' not in last and 'transient' not in last

        alice.send_json(command('voice.signal', to=b['peer_id'], kind='offer', sdp=SDP))
        got = wait(bob, 'voice.signal')
        assert got['payload'] == {'from': a['peer_id'], 'kind': 'offer', 'sdp': SDP}
        assert 'seq' not in got and 'transient' not in got
        bob.send_json(command('voice.signal', to=a['peer_id'], kind='answer', sdp=SDP))
        assert wait(alice, 'voice.signal')['payload'] == {'from': b['peer_id'], 'kind': 'answer', 'sdp': SDP}
        # Tel que le navigateur l'envoie (`RTCIceCandidate.toJSON()`), fragment d'identifiant ICE compris.
        candidate = {'candidate': 'candidate:1 1 udp 2122260223 192.0.2.7 50000 typ host', 'sdpMid': '0', 'sdpMLineIndex': 0,
                     'usernameFragment': 'OG96'}
        room.send_json(command('voice.signal', to=a['peer_id'], kind='candidate', candidate=candidate))
        assert wait(alice, 'voice.signal')['payload'] == {'from': t['peer_id'], 'kind': 'candidate', 'candidate': candidate}
        # Ni le MJ, ni la télé, ni l'autre joueur ne voient passer une trame qui ne leur est pas adressée ; jamais d'ack.
        for screen in (gm, room, bob, alice):
            assert [e for e in drain(screen) if e['type'] == 'voice.signal' or e['type'] == 'ack'] == []
    assert events(live) == before  # rien n'est enregistré
    assert 'VOICE_MARKER' not in caplog.text and '192.0.2.7' not in caplog.text  # ni SDP ni adresse dans les journaux


def test_spectator_other_game_and_unjoined_screens_cannot_reach_anyone(live):
    """Un spectateur (vue publique sans télé appairée) ne rejoint pas ; un écran d'une autre partie ne joint personne."""
    with ExitStack() as stack:
        alice, bob = stack.enter_context(socket(live, 'alice')), stack.enter_context(socket(live, 'bob'))
        spectator = stack.enter_context(socket(live, 'gm', view='tv'))
        a = join(alice)
        assert ask(spectator, 'voice.join')['payload']['error']['code'] == 'forbidden'
        # Pas encore dans le chat vocal : aucune trame ne part, même vers un participant connu.
        refused = ask(bob, 'voice.signal', to=a['peer_id'], kind='offer', sdp=SDP)
        assert refused['payload']['error']['code'] == 'forbidden'
        assert ask(spectator, 'voice.signal', to=a['peer_id'], kind='offer', sdp=SDP)['payload']['error']['code'] == 'forbidden'
        # Le MJ d'une autre partie, dans son propre chat vocal, vise l'identifiant d'Alice : la trame ne va nulle part.
        assert live.client.post(path(live, 'table', live.other_id), headers=auth(live)).status_code == 201
        with live.client.websocket_connect(path(live, ident=live.other_id), headers=auth(live), subprotocols=['rpg-table.v1']) as other:
            other.send_json(command('resume', after_seq=0))
            wait(other, 'session.ready')
            join(other)
            other.send_json(command('voice.signal', to=a['peer_id'], kind='offer', sdp=SDP))
            assert [e for e in drain(other) if e['type'] == 'error'] == []  # pas d'indice sur l'existence du pair
        assert [e for e in drain(alice) if e['type'] == 'voice.signal'] == []
        # Joueur hors de la campagne : aucune connexion à cette partie.
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with live.client.websocket_connect(path(live), headers=auth(live, 'outsider'), subprotocols=['rpg-table.v1']) as ws:
                ws.send_json(command('resume', after_seq=0))
                ws.receive_json()


def test_malformed_signals_are_refused_before_anything_is_relayed(live):
    with ExitStack() as stack:
        alice, bob = stack.enter_context(socket(live, 'alice')), stack.enter_context(socket(live, 'bob'))
        a, _ = join(alice), join(bob)
        for payload in ({'to': a['peer_id'], 'kind': 'offer'}, {'to': a['peer_id'], 'kind': 'candidate', 'sdp': SDP},
                        {'to': a['peer_id'], 'kind': 'offer', 'sdp': SDP, 'extra': 1}, {'to': 'nobody', 'kind': 'offer', 'sdp': SDP},
                        {'to': a['peer_id'], 'kind': 'offer', 'sdp': 'x' * 40000}, {'to': a['peer_id'], 'kind': 'bye'}):
            assert ask(bob, 'voice.signal', **payload)['payload']['error']['code'] == 'validation_error', payload
        assert [e for e in drain(alice) if e['type'] == 'voice.signal'] == []


def test_a_burst_of_signals_beyond_the_limit_is_dropped_and_the_game_goes_on(live):
    """Chat vocal en panne, partie qui continue : une trame de trop est perdue, la WebSocket reste ouverte."""
    with ExitStack() as stack:
        alice, bob = stack.enter_context(socket(live, 'alice')), stack.enter_context(socket(live, 'bob'))
        a, _ = join(alice), join(bob)
        candidate = {'candidate': 'candidate:1 1 udp 1 192.0.2.8 50000 typ host', 'sdpMid': '0', 'sdpMLineIndex': 0}
        started = monotonic()
        for _ in range(300):
            bob.send_json(command('voice.signal', to=a['peer_id'], kind='candidate', candidate=candidate))
        assert [e['type'] for e in drain(bob)] == []  # ni erreur ni fermeture : le pong arrive
        allowed = 240 + 60 * (monotonic() - started)  # la rafale, plus ce que le seau a regagné pendant l'envoi
        received = [e for e in drain(alice) if e['type'] == 'voice.signal']
        assert 240 <= len(received) <= min(300, allowed)
        if allowed < 299:
            assert len(received) < 300
        chat = ask(bob, 'chat.send', operation_id=str(uuid4()), text='La partie continue')
        assert chat['type'] == 'ack', chat


def test_leaving_or_disconnecting_updates_the_peers_and_eight_is_the_limit(live):
    """Jusqu'à 8 participants audio par partie (salon compté pour un) ; un départ libère sa place."""
    with ExitStack() as stack:
        alice = stack.enter_context(socket(live, 'alice'))
        a = join(alice)
        with ExitStack() as others:
            tabs = [others.enter_context(socket(live, ('bob', 'gm')[i % 2])) for i in range(8)]
            for tab in tabs[:7]:
                join(tab)
            full = ask(tabs[7], 'voice.join')
            assert full['type'] == 'error' and full['payload']['error']['code'] == 'voice_full'
            assert ask(alice, 'voice.leave')['type'] == 'ack'
            assert a['peer_id'] not in [p['peer_id'] for p in last_peers(tabs[0])]
            join(tabs[7])
        # Les huit onglets fermés : le chat vocal est vide, Alice le voit.
        for _ in range(20):
            if last_peers(alice) == []:
                break
        else:
            raise AssertionError('Closed tabs still in the voice chat')


def quality_of(peers, ident):
    return next(p['quality'] for p in peers if p['peer_id'] == ident)


def test_a_weak_connection_is_told_to_everyone_without_leaving_and_resets_on_rejoin(live):
    """CV-13 : l'écran dont la connexion est trop faible le dit ; les autres (MJ, télé, joueurs) voient son état."""
    before = events(live)
    tv = paired_tv(live)
    with ExitStack() as stack:
        alice, bob, gm = (stack.enter_context(socket(live, who)) for who in ('alice', 'bob', 'gm'))
        room = tv_socket(stack, tv)
        a, b = join(alice), join(bob)
        assert all(p['quality'] == 'ok' for p in b['peers'])
        # Pas encore dans le chat vocal : refusé.
        assert ask(gm, 'voice.quality', state='weak')['payload']['error']['code'] == 'forbidden'
        for state in ('', 'bad', None, 1):
            assert ask(alice, 'voice.quality', state=state)['payload']['error']['code'] == 'validation_error'
        assert ask(alice, 'voice.quality', state='weak', extra=1)['payload']['error']['code'] == 'validation_error'
        assert ask(alice, 'voice.quality', state='weak')['type'] == 'ack'
        for screen in (bob, gm, room):
            assert quality_of(last_peers(screen), a['peer_id']) == 'weak'
        # Elle reste dans le chat vocal (reconnexion manuelle possible) et un rejeu identique n'annonce rien de plus.
        assert ask(alice, 'voice.quality', state='weak')['type'] == 'ack'
        assert last_peers(bob) is None
        assert ask(alice, 'voice.quality', state='lost')['type'] == 'ack'
        assert quality_of(last_peers(bob), a['peer_id']) == 'lost'
        # Quitter puis rejoindre (reconnexion manuelle) : l'état repart à « ok ».
        assert ask(alice, 'voice.leave')['type'] == 'ack'
        again = join(alice)
        assert quality_of(again['peers'], again['peer_id']) == 'ok'
        assert quality_of(last_peers(bob), again['peer_id']) == 'ok'
        assert b['peer_id'] != again['peer_id']
    assert events(live) == before  # rien n'est enregistré


def test_a_spectator_or_a_service_cannot_report_a_quality(live):
    with ExitStack() as stack:
        spectator = stack.enter_context(socket(live, 'gm', view='tv'))
        assert ask(spectator, 'voice.quality', state='weak')['payload']['error']['code'] == 'forbidden'


def last_peers(ws):
    frames = [e for e in drain(ws) if e['type'] == 'voice.peers']
    return frames[-1]['payload']['peers'] if frames else None


def test_turn_credentials_are_signed_expiring_and_never_carry_the_secret(live):
    """CV-11 : relais hébergé ; identifiants éphémères à la façon de coturn (use-auth-secret), jamais le secret."""
    settings = replace(live.app.state.settings, turn_urls=('turn:turn.jdr.example:3478?transport=udp', 'turn:turn.jdr.example:3478?transport=tcp'),
                       turn_secret=SECRET, turn_ttl_s=3600)
    assert SECRET not in repr(settings)
    live.app.state.rooms.voice_chat.settings = settings
    with socket(live, 'alice') as alice:
        started = int(time())
        joined = join(alice)
        assert SECRET not in json.dumps(joined)
        [server] = joined['ice_servers']
        assert server['urls'] == ['turn:turn.jdr.example:3478?transport=udp', 'turn:turn.jdr.example:3478?transport=tcp']
        expires, label = server['username'].split(':')
        assert label == joined['peer_id'] and started + 3600 <= int(expires) <= int(time()) + 3600
        expected = base64.b64encode(hmac.new(SECRET.encode(), server['username'].encode(), hashlib.sha1).digest()).decode()
        assert server['credential'] == expected
        assert voice_chat.ice_servers(settings, 'x', now=0)[0]['username'] == '3600:x'  # expire au bout du délai


@pytest.mark.parametrize('values', [
    {'turn_urls': ('turn:relay.example:3478',)},  # URL sans secret
    {'turn_urls': ('turn:relay.example:3478',), 'turn_secret': 'short'},
    {'turn_urls': ('https://relay.example',), 'turn_secret': SECRET},
    {'turn_urls': ('turn:relay.example:3478',), 'turn_secret': SECRET, 'turn_ttl_s': 30},
    {'turn_urls': ('turn:user@relay.example:3478',), 'turn_secret': SECRET},
    {'turn_urls': ('turns:relay.example:5349',), 'turn_secret': SECRET},  # le relais tourne sans TLS
])
def test_turn_settings_are_checked(values):
    with pytest.raises(ValueError):
        Settings(**values)


def test_turn_settings_from_env(monkeypatch):
    monkeypatch.setenv('TABLE_TURN_URLS', 'turn:relay.example:3478?transport=udp, turn:relay.example:3478?transport=tcp')
    monkeypatch.setenv('TABLE_TURN_SECRET', SECRET)
    settings = Settings.from_env()
    assert settings.turn_urls == ('turn:relay.example:3478?transport=udp', 'turn:relay.example:3478?transport=tcp')
    assert settings.turn_secret == SECRET and settings.turn_ttl_s == voice_chat.DEFAULT_TTL_S
    # Relais coupé (profil compose `turn` absent) : le secret seul ne fait rien, la table démarre sans relais.
    monkeypatch.setenv('TABLE_TURN_URLS', '')
    assert Settings.from_env().turn_urls == ()


def find(peers, ident):
    return next(p for p in peers if p['peer_id'] == ident)


def test_only_the_gm_mutes_a_player_and_it_holds_until_the_gm_lifts_it(live):
    """CV-3 : le MJ coupe le micro d'un joueur ; un joueur ne coupe personne ; la coupure survit à un retour dans le chat."""
    before = events(live)
    with ExitStack() as stack:
        alice, bob, gm = (stack.enter_context(socket(live, who)) for who in ('alice', 'bob', 'gm'))
        room = tv_socket(stack, paired_tv(live))
        a, b, g, t = join(alice), join(bob), join(gm), join(room)
        assert all(p['muted'] is False for p in g['peers'])
        # Un joueur ne coupe ni un autre joueur, ni lui-même (ni la télé) : rien ne change pour personne.
        for who, target in ((alice, b), (alice, a), (bob, a), (bob, t)):
            answer = ask(who, 'voice.mute', peer_id=target['peer_id'], muted=True)
            assert answer['type'] == 'error' and answer['payload']['error']['code'] == 'forbidden', answer
        for screen in (alice, bob, gm, room):
            assert all(p['muted'] is False for p in (last_peers(screen) or []))
        # La télé ne coupe pas non plus ; le MJ ne coupe ni la télé, ni un MJ, ni un inconnu.
        assert ask(room, 'voice.mute', peer_id=a['peer_id'], muted=True)['payload']['error']['code'] == 'forbidden'
        assert ask(gm, 'voice.mute', peer_id=t['peer_id'], muted=True)['payload']['error']['code'] == 'validation_error'
        assert ask(gm, 'voice.mute', peer_id=g['peer_id'], muted=True)['payload']['error']['code'] == 'validation_error'
        assert ask(gm, 'voice.mute', peer_id=str(uuid4()), muted=True)['payload']['error']['code'] == 'validation_error'
        assert ask(gm, 'voice.mute', peer_id=a['peer_id'], muted='yes')['payload']['error']['code'] == 'validation_error'
        # Le MJ coupe Alice : tous les écrans, la télé comprise, le savent ; seule Alice est concernée.
        assert ask(gm, 'voice.mute', peer_id=a['peer_id'], muted=True)['type'] == 'ack'
        for screen in (alice, bob, room):  # (le MJ, lui, a lu ces trames en attendant son ack)
            peers = last_peers(screen)
            assert [(p['peer_id'] == a['peer_id'], p['muted']) for p in peers if p['muted']] == [(True, True)]
        # Elle quitte puis revient (nouveau pair, ou rechargement de la page) : toujours coupée, tant que le MJ n'a rien levé.
        assert ask(alice, 'voice.leave')['type'] == 'ack'
        again = join(alice)
        assert find(again['peers'], again['peer_id'])['muted'] is True
        assert ask(gm, 'voice.mute', peer_id=again['peer_id'], muted=False)['type'] == 'ack'
        assert find(last_peers(bob), again['peer_id'])['muted'] is False
        # Rien n'est enregistré : la coupure est éphémère, sans événement de la partie.
        assert ask(gm, 'voice.mute', peer_id=b['peer_id'], muted=True)['type'] == 'ack'
        assert find(last_peers(alice), b['peer_id'])['muted'] is True
    assert events(live) == before
