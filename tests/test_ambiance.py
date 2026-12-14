"""Pupitre d'ambiance, lots 1 et 3 : ambiance pilotée par le serveur, curseurs de la TV, verrou et bruitages du MJ.

Vrai hub ; rpg-media simulé au contrat de sa bibliothèque libre (lot 0, `docs/library.md` de rpg-media).
Les fondus, les curseurs d'un joueur à distance et le ducking sont prouvés dans le navigateur (test_ambiance_browser.py).
"""
from uuid import uuid4

import httpx
import pytest

from tests.test_battlemap import operation
from tests.test_combat import snapshot
from tests.test_console import ai_campaign
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import command, set_mode, tv_resume, ws
from tests.test_state import body as state_body
from tests.test_voice_private import gm_agents_token

# Lot 4 : sans réglage de l'hôte, la bibliothèque libre, dans le style par défaut.
LIBRARY = {'style': None, 'source': 'library', 'player': None}

TRACKS = [
    {'id': 'track/heroic-age', 'kind': 'music', 'ambiances': ['combat', 'victoire'], 'style': 'epique', 'title': 'Heroic Age',
     'author': 'Kevin MacLeod', 'duration_seconds': 97, 'license': 'CC-BY-4.0', 'available': True,
     'attribution': {'fr': '« Heroic Age », Kevin MacLeod', 'en': '"Heroic Age" Kevin MacLeod'}, 'page_url': 'https://x'},
    {'id': 'track/sword-against-sword', 'kind': 'sfx', 'ambiances': ['combat'], 'style': 'medieval', 'title': 'Swords',
     'author': 'Fenodyrie', 'duration_seconds': 79, 'license': 'CC0-1.0', 'available': True, 'attribution': {'fr': 'x', 'en': 'x'},
     'cues': ['hit']},
    {'id': 'track/not-fetched', 'kind': 'sfx', 'ambiances': ['combat'], 'style': 'medieval', 'title': 'Absent',
     'author': 'x', 'duration_seconds': 1, 'license': 'CC0-1.0', 'available': False, 'attribution': {'fr': 'x', 'en': 'x'}},
]


class FakeMedia:
    """`GET /api/v1/library` et `/library/tracks/{slug}/audio` de rpg-media ; `down` simule une panne."""
    def __init__(self):
        self.down, self.calls, self.ranges = False, [], []

    def __call__(self, request):
        self.calls.append(request.url.path)
        if self.down:
            return httpx.Response(503, json={})
        if request.url.path == '/api/v1/library':
            return httpx.Response(200, json={'ambiances': [{'id': 'combat', 'label': {'fr': 'Combat', 'en': 'Combat'}}],
                                             'styles': [], 'items': TRACKS})
        if request.url.path == '/api/v1/library/tracks/heroic-age/audio':
            self.ranges.append(request.headers.get('range'))
            if request.headers.get('range') == 'bytes=0-1':
                return httpx.Response(206, content=b'ID', headers={'content-type': 'audio/mpeg', 'content-range': 'bytes 0-1/7',
                                                                    'accept-ranges': 'bytes', 'content-length': '2'})
            return httpx.Response(200, content=b'ID3-mp3', headers={'content-type': 'audio/mpeg', 'accept-ranges': 'bytes'})
        return httpx.Response(404, json={})


@pytest.fixture
def table(live):
    from rpg_table.sources import Sources
    media = FakeMedia()
    sources = Sources(live.settings, hub=live.app.state.hub, transport=httpx.MockTransport(media))

    async def token(service, rid, **kwargs):
        return 'media-token'
    sources._token = token
    live.app.state.rooms.ambiance.sources = sources
    live.media = media
    return live


def ambiance(live, body, who='gm', token=None):
    headers = {'Authorization': 'Bearer ' + token} if token else auth(live, who)
    return live.client.post(path(live, 'ambiance/audio'), headers=headers, json=operation(snapshot(live)['version']) | body)


def sfx(live, track, who='gm', operation=None):
    return live.client.post(path(live, 'ambiance/sfx'), headers=auth(live, who),
                            json={'operation_id': operation or str(uuid4()), 'track': track})


def test_ambiance_follows_the_mode_until_the_gm_locks_it(table):
    """PA-1 : narration → combat → exploration change l'ambiance ; PA-9 : verrouillée, elle ne bouge plus."""
    live = table
    assert snapshot(live, 'alice')['ambiance'] == {'ambiance': 'narration', 'track': None, 'manual': False,
        'music': 'playing', 'locked': False, 'tv': {'music': 70, 'sfx': 80, 'voice': 100}, 'scene_id': None, **LIBRARY}
    with ws(live, 'alice') as alice, ws(live, 'bob') as tv:
        resume(alice); tv_resume(tv)
        assert set_mode(live, 'combat').status_code == 200
        for socket in (alice, tv):
            assert until(socket, 'state.updated')['payload']['state']['ambiance']['ambiance'] == 'combat'
        assert set_mode(live, 'exploration').status_code == 200
        assert until(tv, 'state.updated')['payload']['state']['ambiance']['ambiance'] == 'exploration'
        # Le MJ humain choisit « taverne animée » au pupitre puis la verrouille.
        response = ambiance(live, {'ambiance': 'taverne', 'locked': True})
        assert response.status_code == 200, response.text
        assert response.json()['ambiance'] | {'tv': None} == {'ambiance': 'taverne', 'track': None, 'manual': True,
            'music': 'playing', 'locked': True, 'tv': None, 'scene_id': None, **LIBRARY}
        event = until(tv, 'state.updated')
        assert event['payload']['change'] == {'type': 'ambiance.audio', 'fields': ['ambiance', 'locked']}
        assert set_mode(live, 'combat').status_code == 200
        assert until(tv, 'state.updated')['payload']['state']['ambiance']['ambiance'] == 'taverne'
        # Libérée : le prochain changement de mode reprend la main.
        assert ambiance(live, {'locked': False}).status_code == 200
        assert set_mode(live, 'narration').status_code == 200
    state = snapshot(live)['ambiance']
    assert state['ambiance'] == 'narration' and not state['manual'] and not state['locked']


def test_ai_gm_chooses_ambiances_but_never_overrides_the_console(table):
    """Le MJ IA déclenche une ambiance ; il ne verrouille rien, ne règle pas la TV et respecte le verrou du MJ."""
    live = table
    ai_campaign(live)  # partie menée par le MJ IA (devant un MJ humain, il ne fait que suggérer : test_ambiance_auto.py)
    token = gm_agents_token(live)
    response = ambiance(live, {'ambiance': 'tension'}, token=token)
    assert response.status_code == 200, response.text
    assert response.json()['ambiance']['ambiance'] == 'tension' and response.json()['ambiance']['manual'] is False
    for body in ({'locked': True}, {'tv': {'music': 10, 'sfx': 10, 'voice': 10}}, {'music': 'stopped'}):
        refused = ambiance(live, body, token=token)
        assert refused.status_code == 403 and refused.json()['error']['code'] == 'human_gm_required'
    assert ambiance(live, {'locked': True}).status_code == 200
    locked = ambiance(live, {'ambiance': 'combat'}, token=token)
    assert locked.status_code == 409 and locked.json()['error']['code'] == 'ambiance_locked'
    assert snapshot(live)['ambiance']['ambiance'] == 'tension'
    # Musique coupée par le MJ humain : le choix d'ambiance du MJ IA ne la relance pas.
    assert ambiance(live, {'locked': False, 'music': 'stopped'}).status_code == 200
    assert ambiance(live, {'ambiance': 'combat'}, token=token).json()['ambiance']['music'] == 'stopped'
    # Un remplacement complet de l'état par le MJ IA ne contourne ni le verrou ni les curseurs de la TV.
    assert ambiance(live, {'locked': True, 'tv': {'music': 10, 'sfx': 20, 'voice': 30}}).status_code == 200
    replace = state_body(snapshot(live)['version'])
    replace['state']['ambiance'] = dict(snapshot(live)['ambiance'], locked=False, ambiance='victoire',
                                        tv={'music': 100, 'sfx': 100, 'voice': 100})
    replaced = live.client.put(path(live, 'state'), headers={'Authorization': 'Bearer ' + token}, json=replace)
    assert replaced.status_code == 200, replaced.text
    kept = snapshot(live)['ambiance']
    assert kept['locked'] and kept['tv'] == {'music': 10, 'sfx': 20, 'voice': 30} and kept['ambiance'] == 'combat'


def test_console_is_reserved_to_the_gm(table):
    """Tests par rôle : un joueur ne change ni l'ambiance ni les curseurs de la TV, ne déclenche aucun bruitage ;
    la TV, même ouverte avec le compte du MJ, ne pilote rien."""
    live = table
    for body in ({'ambiance': 'combat'}, {'tv': {'music': 0, 'sfx': 0, 'voice': 0}}, {'music': 'stopped'}, {'locked': True}):
        assert ambiance(live, body, 'alice').status_code == 403
    assert sfx(live, 'track/sword-against-sword', 'alice').status_code == 403
    with ws(live, 'alice') as alice:
        resume(alice)
        alice.send_json(command('ambiance.audio', operation(1) | {'music': 'stopped'}))
        assert until(alice, 'error')['payload']['error']['code'] == 'forbidden'
    with ws(live) as tv:
        tv_resume(tv)
        tv.send_json(command('ambiance.audio', operation(1) | {'tv': {'music': 0, 'sfx': 0, 'voice': 0}}))
        assert until(tv, 'error')['payload']['error']['code'] == 'forbidden'
        tv.send_json(command('ambiance.sfx', {'operation_id': str(uuid4()), 'track': 'track/sword-against-sword'}))
        assert until(tv, 'error')['payload']['error']['code'] == 'forbidden'
    assert snapshot(live)['version'] == 1
    # Un changement vide ou hors vocabulaire est refusé avant tout effet.
    assert ambiance(live, {}).status_code == 422
    assert ambiance(live, {'ambiance': 'disco'}).status_code == 422
    assert ambiance(live, {'tv': {'music': 101, 'sfx': 0, 'voice': 0}}).status_code == 422
    assert ambiance(live, {'track': '../secret'}).status_code == 422
    assert ambiance(live, {'ambiance': None}).status_code == 422
    assert ambiance(live, {'music': None}).status_code == 422
    # Une piste doit être une musique de la bibliothèque.
    assert ambiance(live, {'track': 'track/sword-against-sword'}).status_code == 422
    assert ambiance(live, {'track': 'track/unknown'}).status_code == 422


def test_gm_sets_the_tv_sliders_and_stops_the_music_over_websocket(table):
    """PA-5, PA-6, PA-8 : trois curseurs séparés pour la TV ; musique coupée puis relancée ; reçu idempotent."""
    live = table
    with ws(live) as gm, ws(live, 'bob') as tv:
        resume(gm); tv_resume(tv)
        cmd = command('ambiance.audio', operation(1) | {'tv': {'music': 20, 'sfx': 80, 'voice': 100}})
        gm.send_json(cmd)
        ack = until(gm, 'ack')
        assert ack['payload']['ambiance']['tv'] == {'music': 20, 'sfx': 80, 'voice': 100}
        assert until(tv, 'state.updated')['payload']['state']['ambiance']['tv'] == {'music': 20, 'sfx': 80, 'voice': 100}
        gm.send_json(dict(cmd, request_id=str(uuid4())))
        assert until(gm, 'ack')['payload']['version'] == ack['payload']['version']
        gm.send_json(command('ambiance.audio', operation(2) | {'music': 'stopped'}))
        assert until(tv, 'state.updated')['payload']['state']['ambiance']['music'] == 'stopped'
    assert ambiance(live, {'track': 'track/heroic-age'}).json()['ambiance'] | {'tv': None} == {'ambiance': 'narration',
        'track': 'track/heroic-age', 'manual': True, 'music': 'playing', 'locked': False, 'tv': None, 'scene_id': None, **LIBRARY}


def test_sfx_is_played_once_live_and_never_replayed(table):
    """PA-8 : bruitage éphémère (sans seq) pour la TV et les joueurs ; seulement un bruitage de la bibliothèque."""
    live = table
    with ws(live, 'alice') as alice, ws(live, 'bob') as tv:
        resume(alice); tv_resume(tv)
        response = sfx(live, 'track/sword-against-sword')
        assert response.status_code == 200, response.text
        for socket in (alice, tv):
            event = until(socket, 'ambiance.sfx')
            assert event['payload'] == {'track': 'track/sword-against-sword'} and 'seq' not in event
        # Renvoyée après une reconnexion (même operation_id) : même reçu, aucun second bruitage.
        operation = response.json()['operation_id']
        again = sfx(live, 'track/sword-against-sword', operation=operation)
        assert again.json() == response.json()
        assert sfx(live, 'track/sword-against-sword').status_code == 200
        second = until(tv, 'ambiance.sfx')
        assert second['event_id'] != event['event_id']
    assert sfx(live, 'track/heroic-age').status_code == 422  # une musique n'est pas un bruitage
    assert sfx(live, 'track/not-fetched').status_code == 422  # pas encore téléchargé par rpg-media
    with ws(live, 'alice') as alice:
        resume(alice)
        alice.send_json(command('ping', {}))
        assert until(alice, 'pong')  # aucun bruitage rejoué à la reconnexion
    assert all(e['type'] != 'ambiance.sfx' for e in live.client.get(path(live, 'events'), headers=auth(live)).json()['items'])


def test_library_and_audio_are_relayed_and_a_media_outage_never_blocks_the_game(table):
    """PA-10, PA-13 : bibliothèque libre de rpg-media relayée (joueurs et TV) ; son en panne → la partie continue."""
    live = table
    library = live.client.get(path(live, 'ambiance/library'), headers=auth(live, 'alice'))
    assert library.status_code == 200, library.text
    assert [t['id'] for t in library.json()['items']] == ['track/heroic-age', 'track/sword-against-sword']
    assert 'page_url' not in library.json()['items'][0] and library.json()['items'][0]['attribution']['fr']
    assert library.json()['items'][1]['cues'] == ['hit']  # §5.3 : famille de coup du bruitage, choisie par chaque écran
    audio = live.client.get(path(live, 'ambiance/tracks/heroic-age') + '?view=tv', headers=auth(live, 'bob'))
    assert audio.status_code == 200 and audio.content == b'ID3-mp3' and audio.headers['content-type'] == 'audio/mpeg'
    # Safari et iOS lisent l'audio par plages : la plage est transmise et la réponse 206 relayée.
    partial = live.client.get(path(live, 'ambiance/tracks/heroic-age'), headers=auth(live, 'bob') | {'Range': 'bytes=0-1'})
    assert partial.status_code == 206 and partial.content == b'ID' and partial.headers['content-range'] == 'bytes 0-1/7'
    assert partial.headers['accept-ranges'] == 'bytes'
    assert live.client.get(path(live, 'ambiance/tracks/heroic-age'), headers=auth(live, 'bob') | {'Range': 'x;y'}).status_code == 200
    assert live.media.ranges == [None, 'bytes=0-1', None]
    assert live.client.get(path(live, 'ambiance/tracks/not-fetched'), headers=auth(live, 'bob')).status_code == 404
    assert live.client.get(path(live, 'ambiance/tracks/..%2Fx'), headers=auth(live, 'bob')).status_code == 404
    assert live.client.get(path(live, 'ambiance/library'), headers=auth(live, 'outsider')).status_code == 404
    live.app.state.rooms.ambiance.catalog = None
    live.media.down = True
    assert live.client.get(path(live, 'ambiance/library'), headers=auth(live, 'alice')).status_code == 503
    assert sfx(live, 'track/sword-against-sword').status_code == 503
    # La partie continue : modes, ambiance et curseurs ne dépendent pas de rpg-media.
    assert set_mode(live, 'combat').status_code == 200
    assert ambiance(live, {'ambiance': 'victoire'}).status_code == 200
