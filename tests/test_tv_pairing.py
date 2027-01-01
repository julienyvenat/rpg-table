"""P-5 : la télé affiche un code, l'hôte la rattache (et la détache) ; vrai hub, vrais jetons, vraie télé par cookie.

Une télé rattachée ne reçoit que la projection publique de SA session, en REST, en WebSocket et via MCP (refus),
jamais ce qui est réservé au MJ : brouillard, éléments cachés, messages privés, jets secrets, notes.
"""
import re
from uuid import uuid4

import pytest
from starlette.websockets import WebSocketDisconnect

from tests.test_battlemap import operation
from tests.test_rooms import auth, live, path, until  # noqa: F401 (fixture)
from tests.test_skeleton import MCP_HEADERS
from tests.test_table_modes import SECRET, command, prepared, until_text

# FAR_BANDIT est public mais dans le brouillard : absent de l'état courant (il a été vu avant le brouillard).
SECRETS = ('GM_SECRET', SECRET, 'HIDDEN_TRAP', 'WHISPER_ALICE', 'PRIVATE_TO_GM', 'SECRET_ROLL')


class Tv:
    """Une télé : son cookie opaque seul, jamais dans le pot du client partagé avec les jetons Bearer."""

    def __init__(self, live):
        self.live, self.browser = live, live.app.state.browser
        self.cookie = None
        self.code = self.open()

    def open(self):
        headers = {'Cookie': f'{self.browser.tv_cookie}={self.cookie}'} if self.cookie else {}
        page = self.live.client.get('/tv', headers=headers, follow_redirects=False)
        self.live.client.cookies.clear()
        if page.status_code == 303:
            return page.headers['location']
        assert page.status_code == 200, page.text
        self.cookie = page.cookies.get(self.browser.tv_cookie) or self.cookie
        return re.search(r'class="tv-code"[^>]*>([A-Z0-9]{6})<', page.text)[1]

    def headers(self, **extra):
        return {'Cookie': f'{self.browser.tv_cookie}={self.cookie}', 'Origin': self.browser.origin} | extra

    def get(self, suffix, **kwargs):
        return self.live.client.get(path(self.live, suffix), headers=self.headers(), **kwargs)

    def ws(self):
        return self.live.client.websocket_connect(path(self.live), headers=self.headers(), subprotocols=['rpg-table.v1'])


def pairings(live, who='gm', suffix=''):
    return path(live, 'tv-pairings' + suffix)


def attach(live, code, who='gm'):
    return live.client.post(pairings(live), headers=auth(live, who), json={'code': code})


def test_host_attaches_lists_and_detaches_a_tv(live):
    tv = Tv(live)
    assert tv.get('state').status_code == 401  # en attente : rien à lire
    created = attach(live, ' ' + tv.code.lower()[:3] + '-' + tv.code.lower()[3:])  # casse et espaces indifférents
    assert created.status_code == 201, created.text
    body = created.json()
    assert set(body) == {'id', 'paired_at', 'last_seen_at'} and body['paired_at'].endswith('Z') and body['last_seen_at'] is None
    assert tv.open() == f'/sessions/{live.session_id}/tv'  # la page /tv rafraîchie part sur la partie
    assert tv.get('state').status_code == 200
    listed = live.client.get(pairings(live), headers=auth(live)).json()['items']
    assert [item['id'] for item in listed] == [body['id']] and listed[0]['last_seen_at'].endswith('Z')
    assert attach(live, tv.code).json()['error']['code'] == 'tv_code_unknown'  # un code ne sert qu'une fois
    assert live.client.delete(pairings(live, suffix='/' + body['id']), headers=auth(live)).status_code == 204
    assert live.client.get(pairings(live), headers=auth(live)).json() == {'items': []}
    assert live.client.delete(pairings(live, suffix='/' + body['id']), headers=auth(live)).status_code == 404
    # Révoquée tout de suite : 401 en REST ; même cookie, de nouveau en attente avec un NOUVEAU code.
    assert tv.get('state').status_code == 401
    assert tv.get('browser-context').status_code == 401
    old, tv.code = tv.code, tv.open()
    assert re.fullmatch('[A-Z0-9]{6}', tv.code) and tv.code != old
    assert attach(live, tv.code).status_code == 201 and tv.get('state').status_code == 200


def test_wrong_code_expired_code_and_rate_limit(live, monkeypatch):
    tv = Tv(live)
    wrong = next(c * 6 for c in 'ABCDEFGH' if c * 6 != tv.code)
    refused = attach(live, wrong)
    assert refused.status_code == 404 and refused.json()['error']['code'] == 'tv_code_unknown'
    assert attach(live, '').status_code == 422 and attach(live, 'X' * 17).status_code == 422
    assert live.client.post(pairings(live), headers=auth(live), json={'code': tv.code, 'extra': 1}).status_code == 422
    import time
    later = time.time() + tv.browser.tv_code_lifetime + 1
    monkeypatch.setattr('rpg_table.browser.time', lambda: later)
    assert attach(live, tv.code).json()['error']['code'] == 'tv_code_unknown'  # expiré
    monkeypatch.setattr('rpg_table.browser.time', time.time)
    tv.code = tv.open()
    statuses = [attach(live, wrong).status_code for _ in range(10)]
    assert statuses.count(404) == 9 and statuses[-1] == 429  # 10 échecs par minute et par session
    limited = attach(live, tv.code)
    assert limited.status_code == 429 and limited.headers['retry-after'] == '1'


def test_only_the_host_manages_tvs(live):
    tv = Tv(live)
    created = attach(live, tv.code).json()
    for who, status in (('alice', 403), ('bob', 403), ('outsider', 404)):
        assert attach(live, tv.code, who).status_code == status
        assert live.client.get(pairings(live), headers=auth(live, who)).status_code == status
        assert live.client.delete(pairings(live, suffix='/' + created['id']), headers=auth(live, who)).status_code == status
    # Le MJ d'une autre partie ne détache pas cette télé ; la télé elle-même ne gère rien.
    assert live.client.delete(path(live, 'tv-pairings/' + created['id'], live.other_id), headers=auth(live)).status_code == 404
    assert tv.get('tv-pairings').status_code == 403
    assert live.client.delete(pairings(live, suffix='/' + created['id']), headers=tv.headers(**{
        'X-CSRF-Token': tv.browser.csrf(tv.cookie)})).status_code == 403
    assert live.client.get(pairings(live), headers=auth(live)).json()['items'][0]['id'] == created['id']
    assert tv.get('state').status_code == 200


def test_detach_closes_the_tv_websocket_at_once(live):
    tv = Tv(live)
    created = attach(live, tv.code).json()
    with tv.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        assert until(socket, 'session.ready')['payload']['role'] == 'player'
        until(socket, 'state.snapshot')
        assert live.client.delete(pairings(live, suffix='/' + created['id']), headers=auth(live)).status_code == 204
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                socket.receive_json()
        assert closed.value.code == 4401
    with pytest.raises(WebSocketDisconnect):
        with tv.ws() as socket:
            socket.send_json(command('resume', {'after_seq': 0}))
            socket.receive_json()


def test_two_tvs_get_the_same_public_view_and_detaching_one_keeps_the_other(live):
    """ES-10 : plusieurs écrans pour une même partie ; chacun a son cookie et son rattachement."""
    first, second = Tv(live), Tv(live)
    assert first.code != second.code
    one, two = attach(live, first.code).json(), attach(live, second.code).json()
    listed = live.client.get(pairings(live), headers=auth(live)).json()['items']
    assert {item['id'] for item in listed} == {one['id'], two['id']}
    with first.ws() as left, second.ws() as right:
        views = []
        for socket in (left, right):
            socket.send_json(command('resume', {'after_seq': 0}))
            assert until(socket, 'session.ready')['payload']['role'] == 'player'
            views.append(until(socket, 'state.snapshot')['payload'])
        assert views[0] == views[1]
        assert live.client.delete(pairings(live, suffix='/' + one['id']), headers=auth(live)).status_code == 204
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                left.receive_json()
        assert closed.value.code == 4401
        right.send_json(command('ping', {}))
        assert until(right, 'pong')
    assert second.get('state').status_code == 200 and first.get('state').status_code == 401
    assert [item['id'] for item in live.client.get(pairings(live), headers=auth(live)).json()['items']] == [two['id']]


def secrets_at_the_table(live):
    """Brouillard, jeton et élément cachés, notes, jets secrets et messages privés, plus un peu de public."""
    prepared(live)
    version = lambda: live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    assert live.client.patch(path(live, 'fog'), headers=auth(live), json=operation(version()) | {
        'enabled': True, 'revealed': [{'x': 0, 'y': 0, 'w': 4, 'h': 4}]}).status_code == 200
    assert live.client.patch(path(live, 'notes'), headers=auth(live), json=operation(version()) | {
        'notes': {'scenario': SECRET, 'next_step': 'x', 'goal': 'y'}}).status_code == 200
    assert live.client.post(path(live, 'elements'), headers=auth(live), json=operation(version()) | {
        'kind': 'trap', 'label': {'fr': 'HIDDEN_TRAP'}, 'detail': 'HIDDEN_TRAP', 'x': 3, 'y': 3}).status_code == 200
    roll = {'operation_id': str(uuid4()), 'expression': '1d20', 'visibility': 'gm', 'reason': 'SECRET_ROLL'}
    assert live.client.post(path(live, 'rolls'), headers=auth(live), json=roll).status_code == 200
    for who, text, to in (('gm', 'WHISPER_ALICE', live.alice.id), ('alice', 'PRIVATE_TO_GM', 'gm'), ('alice', 'PUBLIC_HELLO', None)):
        body = {'operation_id': str(uuid4()), 'text': text} | ({'to': to} if to else {})
        assert live.client.post(path(live, 'chat'), headers=auth(live, who), json=body).status_code == 200


def test_paired_tv_gets_only_the_public_projection_over_rest_websocket_and_mcp(live):
    secrets_at_the_table(live)
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    # REST : la projection joueur, sans sujet ; les points MJ sont refusés.
    for suffix in ('state', 'events', 'chat', 'rolls', 'lifecycle', 'media?view=tv'):
        response = tv.get(suffix)
        assert response.status_code == 200, (suffix, response.text)
        assert not [s for s in SECRETS if s in response.text], suffix
    assert 'PUBLIC_HELLO' in tv.get('chat').text and 'notes' not in tv.get('state').json()
    assert tv.get('state').json()['fog']['enabled'] is True and 'FAR_BANDIT' not in tv.get('state').text
    for suffix in ('private-messages', 'referrals', 'prepare', 'tv-pairings'):
        assert tv.get(suffix).status_code == 403, suffix
    assert tv.get('state', params={'view': 'default'}).status_code == 422
    # WebSocket : même demandant la vue normale, la télé reçoit la vue publique ; rien de secret, ni en reprise ni en direct.
    with tv.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0, 'view': 'default'}))
        received = [until(socket, 'session.ready'), until(socket, 'state.snapshot')]
        assert received[0]['payload']['role'] == 'player' and 'FAR_BANDIT' not in str(received[1])
        received.append(until_text(socket, 'PUBLIC_HELLO'))
        live.client.post(path(live, 'rolls'), headers=auth(live), json={'operation_id': str(uuid4()), 'expression': '1d20',
            'visibility': 'gm', 'reason': 'SECRET_ROLL'})
        live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'WHISPER_ALICE',
            'to': live.alice.id})
        live.client.post(path(live, 'chat'), headers=auth(live), json={'operation_id': str(uuid4()), 'text': 'TOUS_ENSEMBLE'})
        received.append(until_text(socket, 'TOUS_ENSEMBLE'))
        # La télé ne parle pas : aucune commande d'écriture n'est acceptée.
        socket.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'TV_WRITES'}))
        received.append(until(socket, 'error'))
        assert received[-1]['payload']['error']['code'] == 'forbidden'
    assert not [s for s in SECRETS if s in str(received)]
    assert 'TV_WRITES' not in live.client.get(path(live, 'events'), headers=auth(live)).text
    # MCP : une identité de télé ne passe pas (ni cookie, ni cookie présenté en Bearer).
    call = {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'get_table_state',
        'arguments': {'session_id': live.session_id}}}
    for headers in ({'Cookie': f'{tv.browser.tv_cookie}={tv.cookie}'}, {'Authorization': 'Bearer ' + tv.cookie}):
        response = live.client.post('/mcp', headers=MCP_HEADERS | headers | {'Host': '127.0.0.1'}, json=call)
        assert response.status_code == 200, response.text
        result = response.json()['result']
        assert result['isError'] and result['structuredContent']['error']['code'] == 'unauthorized'
        assert not [s for s in SECRETS if s in response.text]


def test_tv_routes_refuse_query_parameters(live):
    tv = Tv(live)
    assert live.client.post(pairings(live) + '?x=1', headers=auth(live), json={'code': tv.code}).status_code == 422
    assert live.client.get(pairings(live) + '?limit=5', headers=auth(live)).status_code == 422
    created = attach(live, tv.code).json()
    assert live.client.delete(pairings(live, suffix='/' + created['id']) + '?force=1', headers=auth(live)).status_code == 422
    assert live.client.get(pairings(live), headers=auth(live)).json()['items'][0]['id'] == created['id']


def test_tv_lists_only_public_media_and_cannot_fetch_the_gm_one(live):
    import httpx
    from rpg_table.sources import Sources
    assets = {}

    def asset(kind):
        ident = str(uuid4())
        assets[ident] = {'id': 'asset/' + ident, 'type': 'scene', 'mime': 'image/png', 'size_bytes': 4,
            'campaign_ref': live.campaign.id, 'universe_ref': 'codex:universe/aria', 'url': '/api/v1/assets/' + ident + '/file',
            'revealed': kind == 'public', 'provenance': {'license': 'CC0', 'prompt': kind.upper() + '_PROMPT'}}
        return ident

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
    public, secret = asset('public'), asset('gm')
    for ident, visibility in ((public, 'public'), (secret, 'gm')):
        published = live.client.post(path(live, 'media'), headers=auth(live), json={'operation_id': str(uuid4()),
            'asset_ref': 'media:asset/' + ident, 'kind': 'scene', 'visibility': visibility})
        assert published.status_code == 200, published.text
    assert live.client.get(path(live, 'media'), headers=auth(live)).json()['total'] == 2
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    listed = tv.get('media?view=tv')
    assert listed.status_code == 200 and listed.json()['total'] == 1
    assert [item['media']['asset_ref'] for item in listed.json()['items']] == ['media:asset/' + public]
    assert secret not in listed.text and 'GM_PROMPT' not in listed.text
    assert tv.get(f'media/{public}/file?view=tv').content == b'data'
    for suffix in (f'media/{secret}/file?view=tv', f'media/{secret}/file'):
        assert tv.get(suffix).status_code == 404


def hub_session(live, **changes):
    """Modifie la partie côté VRAI hub (état, présences) comme le ferait le salon."""
    from datetime import timedelta
    from sqlmodel import Session, select
    from rpg_hub.core.accounts import now
    from rpg_hub.core.sessions import GameSession, SessionParticipant
    with Session(live.accounts.engine) as db:
        if 'state' in changes:
            game = db.get(GameSession, 'session/' + live.session_id)
            game.state = changes['state']
            db.add(game)
        for user, seconds in changes.get('seen', ()):
            row = db.exec(select(SessionParticipant).where(SessionParticipant.session_id == 'session/' + live.session_id,
                                                           SessionParticipant.user_id == user.id)).one()
            row.last_seen = now() - timedelta(seconds=seconds)
            db.add(row)
        db.commit()


def test_rally_screen_shows_the_join_qr_and_the_connected_players(live, monkeypatch):
    """ES-3 : avant la partie, l'écran montre un QR pour rejoindre (salon du hub, sans jeton d'invitation) et les
    joueurs connectés, qui apparaissent dès que leur présence arrive au hub."""
    hub_session(live, state='open', seen=[(live.bob, 600)])
    names = {}

    async def character(ref, context, rid, *, owners=None):
        return {'name': names.setdefault(ref, 'Elarion' if not names else 'Brunhild')}
    monkeypatch.setattr(live.app.state.sources, 'character', character, raising=False)
    tv = Tv(live)
    assert tv.get('tv-lobby').status_code == 401  # en attente : rien
    assert attach(live, tv.code).status_code == 201
    lobby = tv.get('tv-lobby')
    assert lobby.status_code == 200, lobby.text
    body = lobby.json()
    assert set(body) == {'join_url', 'players'}
    assert body['join_url'] == live.settings.hub_origin + '/games/' + live.session_id + '/seat'
    assert sorted(body['players'], key=lambda p: p['role']) == [{'name': None, 'role': 'gm'}, {'name': 'Elarion', 'role': 'player'}]
    # Bob se connecte : la liste suivante le montre.
    hub_session(live, seen=[(live.bob, 0)])
    players = tv.get('tv-lobby').json()['players']
    assert sorted(p['name'] or '' for p in players) == ['', 'Brunhild', 'Elarion']
    # Rien qui identifie un compte ni un jeton : ni sujet, ni référence de fiche, ni lien d'invitation.
    text = tv.get('tv-lobby').text
    for leak in (live.alice.id, live.bob.id, live.gm.id, 'characters:character/', '/join/', tv.cookie, *live.tokens.values()):
        assert leak not in text
    qr = tv.get('tv-lobby/qr.svg')
    assert qr.status_code == 200 and qr.headers['content-type'].startswith('image/svg+xml') and '<svg' in qr.text
    # Réservé à la télé de cette partie : ni le MJ, ni un joueur, ni la télé d'une autre partie.
    for who in ('gm', 'alice'):
        assert live.client.get(path(live, 'tv-lobby'), headers=auth(live, who)).status_code == 403
    assert live.client.get(path(live, 'tv-lobby', live.other_id), headers=tv.headers()).status_code == 403
    assert tv.get('tv-lobby?x=1').status_code == 422


def test_game_end_detaches_the_tv_at_once(live):
    """Fin de partie (ES-6, risque « écran laissé appairé ») : la télé est détachée, sa WebSocket fermée en 4410 (partie
    terminée : la télé affiche la fin au lieu de revenir sur /tv, YVE-544), et /tv lui redonne un code à six caractères."""
    tv = Tv(live)
    attach(live, tv.code)
    version = live.client.get(path(live, 'state'), headers=auth(live)).json()['version']
    with tv.ws() as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        assert live.client.post(path(live, 'end'), headers=auth(live), json=operation(version)).status_code == 200
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                socket.receive_json()
        assert closed.value.code == 4410
    assert live.client.get(pairings(live), headers=auth(live)).json() == {'items': []}
    assert tv.get('state').status_code == 401
    assert re.fullmatch('[A-Z0-9]{6}', tv.open())


def test_a_game_closed_on_the_hub_closes_the_player_socket_as_ended(live):
    """Séance close au hub avant la fin de la table (YVE-544) : le contrôle suivant ferme la WebSocket du joueur en 4410
    (partie terminée), pas en 1008 : son écran affiche la fin, pas « Ta connexion est coupée »."""
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as socket:
        socket.send_json(command('resume', {'after_seq': 0}))
        until(socket, 'state.snapshot')
        hub_session(live, state='closed')
        socket.send_json(command('ping', {}))
        with pytest.raises(WebSocketDisconnect) as closed:
            for _ in range(20):
                socket.receive_json()
        assert closed.value.code == 4410


def test_a_game_closed_on_the_hub_detaches_the_tv(live):
    tv = Tv(live)
    attach(live, tv.code)
    assert tv.get('state').status_code == 200
    hub_session(live, state='closed')
    assert tv.get('state').status_code == 404
    assert tv.get('state').status_code == 401  # détachée dès la première lecture refusée
    assert live.app.state.browser.tv_pairings(live.session_id) == []
    assert re.fullmatch('[A-Z0-9]{6}', tv.open())
