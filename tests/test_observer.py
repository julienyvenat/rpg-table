"""Rôle observateur, lot 1 (CDC Rôle observateur, OB-1, OB-2, OB-11, §7 ; rpg-hub docs/observers.md) : vrai hub, vrais
jetons, vrai contrôle `GET /sessions/{id}/observer` lu à chaque autorisation.

L'observateur reçoit exactement le flux public de la télé, rien d'antérieur à son admission ; il ne fait rien (REST,
WebSocket, MCP) ; retiré, sa socket se ferme. Le MJ, un joueur et la télé gardent leurs droits.
"""
from time import sleep
from uuid import uuid4

import jwt
import pytest
from starlette.websockets import WebSocketDisconnect

from rpg_table.browser import digest
from rpg_table.hub import observer_read
from rpg_table.realtime import Command
from tests.test_measures import points
from tests.test_rooms import auth, live, path, until  # noqa: F401 (fixture)
from tests.test_skeleton import MCP_HEADERS
from tests.test_table_modes import command
from tests.test_tv_pairing import SECRETS, Tv, attach, secrets_at_the_table

SESSION = '/api/v1/sessions/' + str(uuid4())
ASSET = str(uuid4())
COMMANDS = [kind for kind in Command.model_fields['type'].annotation.__args__ if kind not in ('resume', 'ping', 'timing', 'observer_chat.send')]


class Watcher:
    """Un compte du hub admis observateur de la campagne : ni membre, ni présence, ni rôle dans son jeton."""

    def __init__(self, live, name='watcher'):
        from sqlmodel import Session
        from rpg_hub.core.accounts import User, now
        from rpg_hub.core.observers import Observer, new_code
        self.live, self.browser = live, live.app.state.browser
        with Session(live.accounts.engine, expire_on_commit=False) as db:
            user = User(username=name, password_hash=live.accounts.hash_password('Correct-Horse-Watch-29!'))
            db.add(user)
            db.commit()
            db.refresh(user)
            row = Observer(campaign_id=live.campaign.id, session_id='session/' + live.session_id, code=new_code(),
                           user_id=user.id, status='admitted', invited_at=now(), accepted_at=now(), admitted_at=now())
            db.add(row)
            db.commit()
            db.refresh(row)
        self.user, self.row_id = user, row.id
        _, hub_cookie = live.accounts.login(name, 'Correct-Horse-Watch-29!', '127.0.0.1')
        self.token = live.issuer.user_token(hub_cookie, 'rpg-table')['access_token']
        claims = jwt.decode(self.token, options={'verify_signature': False})
        assert live.campaign.id not in claims.get('campaigns', {})
        # Session navigateur de la table (après le SSO), sans présence : un observateur n'en prend jamais.
        self.cookie = 'observer-' + name
        with self.browser.db() as db:
            db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest(self.cookie), self.token, claims['sub'], claims['exp']))

    def headers(self, **extra):
        return {'Cookie': f'{self.browser.cookie}={self.cookie}', 'Origin': self.browser.origin} | extra

    def get(self, suffix, **kwargs):
        return self.live.client.get(path(self.live, suffix), headers=self.headers(), **kwargs)

    def write(self, method, suffix, body=None):
        headers = self.headers(**{'X-CSRF-Token': self.browser.csrf(self.cookie)})
        return self.live.client.request(method, path(self.live, suffix), headers=headers, json=body)

    def ws(self):
        return self.live.client.websocket_connect(path(self.live), headers=self.headers(), subprotocols=['rpg-table.v1'])

    def status(self, value):
        from sqlmodel import Session
        from rpg_hub.core.observers import Observer
        with Session(self.live.accounts.engine) as db:
            row = db.get(Observer, self.row_id)
            row.status = value
            db.add(row)
            db.commit()


def frames(socket, last):
    received = []
    for _ in range(40):
        received.append(socket.receive_json())
        if last in str(received[-1]):
            return received
    raise AssertionError('Expected ' + last)


@pytest.mark.parametrize('route, allowed', [
    (('WS', SESSION + '/ws', None), True),
    (('GET', SESSION + '/browser-context', None), True),
    (('GET', SESSION + '/media', 'tv'), True),
    (('GET', SESSION + f'/media/{ASSET}/file', 'tv'), True),
    (('GET', SESSION + f'/assets/{ASSET}/file', None), True),
    (('GET', SESSION + '/hidden-rolls', 'tv'), True),
    (('GET', SESSION + '/media', None), False),  # une route qui a une vue : la vue de la télé seulement
    (('GET', SESSION + '/media', 'default'), False),
    (('GET', SESSION + '/hidden-rolls', None), False),
    (('GET', SESSION + '/ws', None), False),
    (('WS', SESSION + '/browser-context', None), False),
    (('POST', SESSION + '/media', 'tv'), False),
    (('GET', SESSION + '/state', None), False),
    (('GET', SESSION + '/events', None), False),
    (('GET', SESSION + '/chat', None), False),
    (('GET', SESSION + '/private-messages', None), False),
    (('GET', SESSION + '/notebook', None), False),
    (('GET', SESSION + '/tv-lobby', None), False),  # lien du salon et joueurs connectés : ralliement de la télé seule
    (('GET', SESSION + '/console', None), False),
    (('GET', SESSION + '/media/x/../../state', 'tv'), False),
    (None, False),
])
def test_observer_whitelist_is_the_tv_reads_only(route, allowed):
    assert observer_read(route) is allowed


def test_observer_gets_the_tv_stream_without_anything_before_admission(live):
    """OB-1, OB-11 : même instantané que la télé, mêmes événements en direct ; rien d'avant l'admission, rien de secret."""
    secrets_at_the_table(live)  # PUBLIC_HELLO et les secrets datent d'avant l'admission
    tv, watcher = Tv(live), Watcher(live)
    assert attach(live, tv.code).status_code == 201
    with tv.ws() as screen, watcher.ws() as eyes:
        views = []
        for socket in (screen, eyes):
            socket.send_json(command('resume', {'after_seq': 0, 'view': 'default'}))
            ready = until(socket, 'session.ready')['payload']
            assert ready['role'] == 'player' and ready['view'] == 'tv'
            views.append((ready, until(socket, 'state.snapshot')['payload']))
        assert views[1][0]['observer'] is True and 'observer' not in views[0][0]
        assert views[0][1] == views[1][1]  # OB-1 : l'instantané de la télé, brouillard du groupe compris
        before = frames(screen, 'PUBLIC_HELLO')  # la télé a l'historique de la partie
        live.client.post(path(live, 'rolls'), headers=auth(live), json={'operation_id': str(uuid4()), 'expression': '1d20',
            'visibility': 'gm', 'reason': 'SECRET_ROLL'})
        live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'WHISPER_ALICE',
            'to': live.alice.id})
        live.client.post(path(live, 'chat'), headers=auth(live, 'alice'), json={'operation_id': str(uuid4()), 'text': 'APRES'})
        seen = frames(eyes, 'APRES')
        shown = frames(screen, 'APRES')
    assert not [s for s in SECRETS if s in str(seen)] and 'PUBLIC_HELLO' not in str(seen)
    assert 'PUBLIC_HELLO' in str(before)
    # En direct : les mêmes trames que la télé (le jet du MJ n'est qu'un « le MJ lance les dés »).
    assert [f for f in seen if f['type'] != 'presence.updated'] == [f for f in shown if f['type'] != 'presence.updated']
    assert 'gm.rolling' in [f['type'] for f in seen]


def test_observer_rest_reads_are_the_tv_ones_and_never_the_past(live, monkeypatch):
    secrets_at_the_table(live)
    watcher = Watcher(live)

    async def rules_notice(context, rid):
        return None
    monkeypatch.setattr(live.app.state.sources, 'rules_notice', rules_notice, raising=False)
    context = watcher.get('browser-context')
    assert context.status_code == 200, context.text
    body = context.json()
    assert body['observer'] is True and body['presence_ready'] is True and body['tv'] is False and body['role'] == 'player'
    assert body['character_ref'] is None and body['seated'] is False
    assert watcher.get('media?view=tv').status_code == 200
    rolls = watcher.get('hidden-rolls?recent=true&view=tv')
    assert rolls.status_code == 200 and rolls.json()['items'] == []
    for suffix in ('state', 'events', 'chat', 'rolls', 'lifecycle', 'private-messages', 'notebook', 'tv-lobby', 'media',
                   'hidden-rolls?recent=true', 'referrals', 'presence', 'console', 'recap', 'party'):
        response = watcher.get(suffix)
        assert response.status_code == 403, (suffix, response.status_code)
        assert not [s for s in (*SECRETS, 'PUBLIC_HELLO') if s in response.text], suffix
    # Avec son jeton du hub en Bearer (API, MCP rejoué en REST) : rien, l'observateur ne lit que par son navigateur.
    bearer = {'Authorization': 'Bearer ' + watcher.token}
    for suffix in ('events', 'media?view=tv', 'travel', 'conditions/catalog'):
        assert live.client.get(path(live, suffix), headers=bearer).status_code == 403, suffix


def test_observer_does_nothing_over_rest_websocket_and_mcp(live):
    """OB-2 : ni jet, ni chat, ni dessin, ni mesure, ni carte X, ni « Corriger » ; la socket reste ouverte."""
    watcher = Watcher(live)
    character = 'characters:character/' + str(uuid4())
    for method, suffix, body in (
            ('POST', 'chat', {'operation_id': str(uuid4()), 'text': 'OBSERVER_WRITES'}),
            ('POST', 'rolls', {'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'public'}),
            ('POST', 'measures', {'measure_id': str(uuid4()), 'points': points((0, 0), (1, 1))}),
            ('POST', 'corrections', {'operation_id': str(uuid4()), 'character_ref': character, 'text': 'OBSERVER_WRITES'})):
        response = watcher.write(method, suffix, body)
        assert response.status_code == 403, (suffix, response.text)
    with watcher.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        # Toutes les commandes de la table hors liste blanche (resume, ping, timing) : refusées avant tout traitement.
        for kind in COMMANDS:
            payload = {'operation_id': str(uuid4()), 'text': 'OBSERVER_WRITES'} if kind == 'chat.send' else {}
            socket.send_json(command(kind, payload))
            assert until(socket, 'error')['payload']['error']['code'] == 'forbidden', kind
            sleep(0.11)  # sous la limite de débit de la table (10 commandes par seconde)
        socket.send_json(command('ping', {}))
        assert until(socket, 'pong')
    assert 'OBSERVER_WRITES' not in live.client.get(path(live, 'events'), headers=auth(live)).text
    for tool in ('get_table_state', 'get_travel'):
        call = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool,
            'arguments': {'session_id': live.session_id}}}
        response = live.client.post('/mcp', headers=MCP_HEADERS | {'Authorization': 'Bearer ' + watcher.token,
                                                                   'Host': '127.0.0.1'}, json=call)
        assert response.status_code == 200 and response.json()['result']['isError'], (tool, response.text)
    assert live.client.post(path(live, 'chat'), headers={'Authorization': 'Bearer ' + watcher.token},
                            json={'operation_id': str(uuid4()), 'text': 'OBSERVER_WRITES'}).status_code == 403


def test_removed_observer_is_closed_out_and_strangers_never_get_in(live):
    watcher = Watcher(live)
    with watcher.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        watcher.status('removed')  # l'hôte le retire au hub : la lecture suivante le refuse
        socket.send_json(command('ping', {}))
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                socket.receive_json()
        assert closed.value.code == 1008
    assert watcher.get('media?view=tv').status_code == 404
    # Un compte ni membre ni observateur, ou un observateur refusé : rien.
    stranger = Watcher(live, 'stranger')
    stranger.status('refused')
    assert stranger.get('media?view=tv').status_code == 404
    with pytest.raises(WebSocketDisconnect):
        with stranger.ws() as socket:
            socket.send_json(command('resume', {'after_seq': 0}))
            socket.receive_json()


def test_observer_is_not_counted_present_and_a_member_still_needs_presence(live):
    watcher = Watcher(live)
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as gm:
        gm.send_json(command('resume', {'after_seq': 0}))
        until(gm, 'state.snapshot')
        until(gm, 'presence.updated')  # sa propre arrivée
        with watcher.ws() as socket:
            socket.send_json(command('resume', {'after_seq': 0}))
            until(socket, 'state.snapshot')
            presence = until(gm, 'presence.updated')['payload']
            assert watcher.user.id not in presence['subjects'] and presence['stand_in'] is None
    # Un joueur de la campagne sans présence autorisée n'entre toujours pas par le cookie (avant : 401 au handshake).
    browser = live.app.state.browser
    claims = jwt.decode(live.tokens['alice'], options={'verify_signature': False})
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest('alice-no-presence'), live.tokens['alice'],
                                                                     claims['sub'], claims['exp']))
    headers = {'Cookie': f'{browser.cookie}=alice-no-presence', 'Origin': browser.origin}
    with pytest.raises(WebSocketDisconnect) as closed:
        with live.client.websocket_connect(path(live), headers=headers, subprotocols=['rpg-table.v1']) as socket:
            socket.send_json(command('resume', {'after_seq': 0}))
            socket.receive_json()
    assert closed.value.code == 1008


def test_observer_media_list_has_what_the_tv_shows_and_no_earlier_history(live):
    """OB-11 sur les médias : des publications d'avant l'admission, seule reste la dernière de chaque sorte (l'image que
    la télé montre encore) ; les plus anciennes ne sont ni listées ni lisibles."""
    import httpx
    from rpg_table.sources import Sources
    assets = {}

    def remote(request):
        ident = request.url.path.split('/')[4]
        if request.url.path.endswith('/file'):
            return httpx.Response(200, content=b'data', headers={'content-type': 'image/png'})
        return httpx.Response(200, json=assets[ident])
    sources = Sources(live.settings, transport=httpx.MockTransport(remote))

    async def token(*args, **kwargs):
        return 'UNIT_MACHINE_TOKEN'
    sources._token = token
    live.app.state.media_events.sources = sources

    def publish(visibility='public'):
        ident = str(uuid4())
        assets[ident] = {'id': 'asset/' + ident, 'type': 'scene', 'mime': 'image/png', 'size_bytes': 4,
            'campaign_ref': live.campaign.id, 'universe_ref': 'codex:universe/aria', 'url': '/api/v1/assets/' + ident + '/file',
            'revealed': visibility == 'public', 'provenance': {'license': 'CC0'}}
        published = live.client.post(path(live, 'media'), headers=auth(live), json={'operation_id': str(uuid4()),
            'asset_ref': 'media:asset/' + ident, 'kind': 'scene', 'visibility': visibility})
        assert published.status_code == 200, published.text
        return ident
    old, current, secret = publish(), publish(), publish('gm')
    watcher = Watcher(live)
    listed = lambda: [item['media']['asset_ref'] for item in watcher.get('media?view=tv').json()['items']]  # noqa: E731
    assert listed() == ['media:asset/' + current]
    assert watcher.get(f'media/{current}/file?view=tv').content == b'data'
    for ident in (old, secret):
        assert watcher.get(f'media/{ident}/file?view=tv').status_code == 404
    later = publish()
    assert listed() == ['media:asset/' + later]
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    assert tv.get('media?view=tv').json()['total'] == 3  # la télé garde l'historique public de la partie


def test_observer_never_opens_a_closed_session_and_sees_shared_measures(live):
    """OB-11 : le contrôle du hub vaut pour la campagne ; une séance close (le passé) reste fermée. OB-1 : les règles
    partagées, comme sur la télé, jamais les mesures privées."""
    from tests.test_tv_pairing import hub_session
    watcher = Watcher(live)
    for shared, who in ((True, 'alice'), (False, 'bob')):
        response = live.client.post(path(live, 'measures'), headers=auth(live, who), json={'measure_id': str(uuid4()),
                                    'points': points((0, 0), (2, 2)), 'shared': shared, 'lang': 'fr'})
        assert response.status_code == 200, response.text
    listed = watcher.get('measures?view=tv')
    assert listed.status_code == 200, listed.text
    assert [m['shared'] for m in listed.json()['items']] == [True]
    hub_session(live, state='closed')
    for suffix in ('browser-context', 'media?view=tv', 'measures?view=tv'):
        assert watcher.get(suffix).status_code == 404, suffix
