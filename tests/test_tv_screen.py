"""Écran salle, lot 1 : suivi automatique et pilotage par le MJ (ES-7, ES-8) ; vrai hub, vraie télé par cookie.

L'état d'affichage de l'écran (`state.screen`) est dans l'état de la séance : public, relu à la reconnexion, le même pour
tous les écrans. Seul le MJ le change ; un document privé n'atteint la télé que pendant que le MJ l'y montre.
"""
from time import monotonic
from uuid import uuid4

import httpx
import pytest

from rpg_table.sources import Sources
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import command
from tests.test_tv_pairing import Tv, attach


@pytest.fixture
def screen(live):
    """Une télé rattachée et deux images publiées : une carte publique et une lettre privée du MJ."""
    assets = {}

    def asset(kind):
        ident = str(uuid4())
        assets[ident] = {'id': 'asset/' + ident, 'type': 'scene', 'mime': 'image/png', 'size_bytes': 4,
            'campaign_ref': live.campaign.id, 'universe_ref': 'codex:universe/aria', 'url': '/api/v1/assets/' + ident + '/file',
            'revealed': kind == 'public', 'provenance': {'license': 'CC0'}}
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
    public, letter = asset('public'), asset('gm')
    for ident, visibility, kind in ((public, 'public', 'scene'), (letter, 'gm', 'scene')):
        published = live.client.post(path(live, 'media'), headers=auth(live), json={'operation_id': str(uuid4()),
            'asset_ref': 'media:asset/' + ident, 'kind': kind, 'visibility': visibility})
        assert published.status_code == 200, published.text
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    return live, tv, public, letter


def version(live):
    return live.client.get(path(live, 'state'), headers=auth(live)).json()['version']


def pilot(live, who='gm', **screen):
    return live.client.put(path(live, 'screen'), headers=auth(live, who),
                           json={'operation_id': str(uuid4()), 'expected_version': version(live)} | screen)


def changed(socket, kind):
    for _ in range(50):
        event = until(socket, 'state.updated')
        if (event['payload'].get('change') or {}).get('type') == kind:
            return event['payload']['state']
    raise AssertionError('No ' + kind)


def shown(ident, kind='document', title=''):
    return {'kind': kind, 'asset_ref': 'media:asset/' + ident, 'title': title}


def connected(tv):
    socket = tv.ws().__enter__()
    socket.send_json(command('resume', {'after_seq': 0}))
    until(socket, 'session.ready')
    return socket, until(socket, 'state.snapshot')['payload']


def test_the_screen_follows_a_mode_change_within_a_second(screen):
    """ES-7 : la télé reçoit la bascule de mode de la table en moins d'une seconde, sans rien demander."""
    live, tv, _, _ = screen
    socket, first = connected(tv)
    try:
        assert first['screen'] == {'mode': 'follow', 'content': None, 'zoom': None}
        started = monotonic()
        response = live.client.post(path(live, 'mode'), headers=auth(live),
                                    json={'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'combat'})
        assert response.status_code == 200, response.text
        assert changed(socket, 'mode.set')['mode'] == 'combat'
        assert monotonic() - started < 1
    finally:
        socket.__exit__(None, None, None)


def test_gm_shows_a_letter_zooms_pauses_then_returns_to_following(screen):
    """ES-8 : lettre en plein écran, zoom sur une zone, pause sur une image d'ambiance, retour au suivi ; chaque geste
    atteint la télé en moins d'une seconde et une télé qui se reconnecte relit l'état courant."""
    live, tv, public, letter = screen
    socket, _ = connected(tv)
    try:
        steps = [
            {'mode': 'show', 'content': shown(letter, title='La lettre du baron')},
            {'mode': 'show', 'content': shown(letter, title='La lettre du baron'), 'zoom': {'x': .25, 'y': .7, 'scale': 2.5}},
            {'mode': 'follow', 'zoom': {'x': .5, 'y': .5, 'scale': 2}},
            {'mode': 'pause', 'content': shown(public, kind='image')},
            {'mode': 'follow'},
        ]
        for step in steps:
            started = monotonic()
            response = pilot(live, **step)
            assert response.status_code == 200, response.text
            state = changed(socket, 'screen.set')
            assert monotonic() - started < 1
            assert state['screen'] == {'content': None, 'zoom': None} | step
            assert tv.get('state').json()['screen'] == state['screen']
        pilot(live, mode='show', content=shown(public, kind='map'))
    finally:
        socket.__exit__(None, None, None)
    socket, again = connected(tv)  # reconnexion : l'écran reprend sur l'image imposée
    socket.__exit__(None, None, None)
    assert again['screen']['content']['asset_ref'] == 'media:asset/' + public


def test_only_the_gm_pilots_the_screen(screen):
    """Un joueur ou la télé ne pilotent pas l'écran : refus serveur en REST et en WebSocket."""
    live, tv, public, _ = screen
    assert pilot(live, 'alice', mode='show', content=shown(public)).status_code == 403
    response = live.client.put(path(live, 'screen'), headers=tv.headers(),
                               json={'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'pause'})
    assert response.status_code in (401, 403)
    with live.client.websocket_connect(path(live), headers=auth(live, 'alice'), subprotocols=['rpg-table.v1']) as ws:
        resume(ws)
        ws.send_json(command('screen.set', {'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'pause'}))
        assert until(ws, 'error')['payload']['error']['code'] == 'forbidden'
    socket, _ = connected(tv)
    try:
        socket.send_json(command('screen.set', {'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'pause'}))
        assert until(socket, 'error')['payload']['error']['code'] == 'forbidden'
    finally:
        socket.__exit__(None, None, None)
    assert tv.get('state').json()['screen']['mode'] == 'follow'
    # Le MJ pilote aussi par WebSocket.
    with live.client.websocket_connect(path(live), headers=auth(live), subprotocols=['rpg-table.v1']) as ws:
        resume(ws)
        ws.send_json(command('screen.set', {'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'pause'}))
        assert until(ws, 'ack')['payload']['version'] == version(live)
    assert tv.get('state').json()['screen']['mode'] == 'pause'


def test_a_private_document_reaches_the_screen_only_while_the_gm_shows_it(screen):
    live, tv, _, letter = screen
    file = f'media/{letter}/file?view=tv'
    assert tv.get(file).status_code == 404
    assert pilot(live, mode='show', content=shown(letter)).status_code == 200
    assert tv.get(file).content == b'data'
    # Jamais un joueur, même en demandant la vue de la télé.
    for suffix in (file, f'media/{letter}/file'):
        assert live.client.get(path(live, suffix), headers=auth(live, 'alice')).status_code == 404
    assert letter not in tv.get('media?view=tv').text
    # En pause sur la lettre aussi, puis plus rien une fois le suivi rendu.
    assert pilot(live, mode='pause', content=shown(letter)).status_code == 200
    assert tv.get(file).content == b'data'
    assert live.client.get(path(live, file), headers=auth(live, 'alice')).status_code == 404
    assert pilot(live, mode='follow').status_code == 200
    assert tv.get(file).status_code == 404


def test_the_ai_gm_does_not_pilot_the_screen(screen):
    """ES-8 : l'écran se pilote depuis le téléphone du MJ ; une identité de service (MJ IA) est refusée."""
    import asyncio
    from rpg_table.errors import TableError
    from rpg_table.table_modes import ScreenSet
    live, tv, public, _ = screen
    service = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['table:read', 'table:write'], 'exp': 9e9}
    command = ScreenSet.model_validate({'operation_id': str(uuid4()), 'expected_version': version(live), 'mode': 'show',
                                        'content': shown(public)})
    with pytest.raises(TableError) as refused:
        asyncio.run(live.app.state.rooms.display(service, live.session_id, command, 'rid', action='screen.set'))
    assert refused.value.status == 403
    assert tv.get('state').json()['screen']['mode'] == 'follow'


@pytest.mark.parametrize('body', [
    {'mode': 'show'},
    {'mode': 'follow', 'content': {'kind': 'image', 'asset_ref': 'media:asset/' + str(uuid4())}},
    {'mode': 'pause', 'zoom': {'x': .5, 'y': .5, 'scale': 2}},
    {'mode': 'follow', 'zoom': {'x': .5, 'y': .5, 'scale': 9}},
    {'mode': 'follow', 'zoom': {'x': 1.5, 'y': .5, 'scale': 2}},
    {'mode': 'show', 'content': {'kind': 'video', 'asset_ref': 'media:asset/' + str(uuid4())}},
])
def test_incoherent_screen_states_are_refused(screen, body):
    live, *_ = screen
    assert pilot(live, **body).status_code == 422


def test_only_an_image_published_in_the_session_can_be_shown(screen):
    live, tv, _, _ = screen
    response = pilot(live, mode='show', content=shown(str(uuid4())))
    assert response.status_code == 422 and response.json()['error']['code'] == 'screen_media_unknown'
    assert tv.get('state').json()['screen']['mode'] == 'follow'


def test_a_full_state_replacement_keeps_the_screen(screen):
    """Le MJ IA ou l'éditeur de carte remplacent l'état entier : l'écran reste tel que le MJ l'a mis."""
    live, tv, public, _ = screen
    assert pilot(live, mode='show', content=shown(public, kind='map')).status_code == 200
    state = live.client.get(path(live, 'state'), headers=auth(live)).json()
    body = {k: v for k, v in state.items() if k in ('map', 'tokens', 'phase', 'combat')}
    response = live.client.put(path(live, 'state'), headers=auth(live),
                               json={'operation_id': str(uuid4()), 'expected_version': state['version'], 'state': body})
    assert response.status_code == 200, response.text
    assert tv.get('state').json()['screen']['mode'] == 'show'
