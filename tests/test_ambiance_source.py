"""Pupitre d'ambiance, lot 4 : style selon l'univers (PA-4) et source musicale choisie par l'hôte (PA-11 à PA-13).

Vrai hub ; rpg-media simulé au contrat de sa bibliothèque (`docs/library.md` de rpg-media) et Music Assistant simulé
au contrat de son API HTTP (`POST /api`, jeton Bearer). Tests §13 : sans l'infrastructure de Julien et sans Deezer, la
partie a du son ; source indisponible → repli sur la bibliothèque. Tests par rôle : seul l'hôte change la source.
"""
import asyncio
import json
import time

import httpx
import pytest

from tests.test_ambiance import TRACKS, FakeMedia, ambiance
from tests.test_combat import snapshot
from tests.test_console import ai_campaign
from tests.test_rooms import auth, live, path, until  # noqa: F401 (fixture)
from tests.test_table_modes import command, set_mode, tv_resume, ws
from tests.test_battlemap import operation
from tests.test_voice_private import gm_agents_token

ORIGIN = 'https://incompetech.com/music/royalty-free/mp3-royaltyfree/'
STYLED = [dict(TRACKS[0], source_url=ORIGIN + 'Heroic%20Age.mp3'),
          # Sans adresse publique (rpg-media antérieur au lot 4) : l'enceinte ne peut pas la jouer.
          {**TRACKS[0], 'id': 'track/final-battle', 'style': 'sombre', 'title': 'Final Battle'},
          *TRACKS[1:]]


class StyledMedia(FakeMedia):
    def __call__(self, request):
        if request.url.path == '/api/v1/library' and not self.down:
            self.calls.append(request.url.path)
            return httpx.Response(200, json={'ambiances': [], 'styles': [], 'default_style': 'medieval', 'items': STYLED})
        return super().__call__(request)


class FakeMusicAssistant:
    """`POST /api` de Music Assistant : `players/all`, `players/cmd/volume_set`, `player_queues/play_media`,
    `players/cmd/stop`. `down` simule un serveur injoignable."""
    def __init__(self):
        self.down, self.delay, self.commands, self.tokens = False, 0, [], set()

    async def __call__(self, request):
        await asyncio.sleep(self.delay)
        if self.down:
            raise httpx.ConnectError('injoignable', request=request)
        assert request.url.path == '/api' and request.method == 'POST'
        self.tokens.add(request.headers.get('authorization'))
        message = json.loads(request.content)
        self.commands.append((message['command'], message.get('args', {})))
        if message['command'] == 'players/all':
            return httpx.Response(200, json=[{'player_id': 'media_player.salon', 'name': 'Salon', 'available': True},
                                              {'player_id': 'media_player.cuisine', 'name': 'Cuisine', 'available': False}])
        return httpx.Response(200, json=None)


@pytest.fixture
def table(live, tmp_path):
    from rpg_table.music_assistant import MusicAssistant
    from rpg_table.sources import Sources
    media = StyledMedia()
    sources = Sources(live.settings, hub=live.app.state.hub, transport=httpx.MockTransport(media))

    async def token(service, rid, **kwargs):
        return 'media-token'
    sources._token = token
    service = live.app.state.rooms.ambiance
    service.sources = sources
    live.media, live.assistant = media, FakeMusicAssistant()
    token = tmp_path / 'ma-token'
    token.write_text('ma-secret\n')
    token.chmod(0o600)
    live.token_file = token
    live.connect = lambda: setattr(service, 'music_assistant', MusicAssistant(
        'http://ma.local:8095', token, transport=httpx.MockTransport(live.assistant)))
    return live


def source(live, who='gm', view=''):
    return live.client.get(path(live, 'ambiance/source') + view, headers=auth(live, who))


def eventually(check, timeout=5):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, 'condition jamais remplie'
        time.sleep(0.05)


def played(live):
    return [args['media'] for name, args in live.assistant.commands if name == 'player_queues/play_media']


def test_without_julien_infrastructure_the_library_plays_and_only_the_host_changes_the_source(table):
    """§13 et tests par rôle : par défaut la bibliothèque libre (sans Music Assistant ni Deezer) ; joueur, TV et MJ IA ne
    changent pas la source ; Deezer n'est pas une source (vérification défavorable du lot 0)."""
    live = table
    state = snapshot(live)['ambiance']
    assert state['source'] == 'library' and state['player'] is None and state['style'] is None
    assert source(live, 'alice').json() == {'source': 'library', 'status': 'ok'}
    assert source(live, 'bob', '?view=tv').json() == {'source': 'library', 'status': 'ok'}
    library = live.client.get(path(live, 'ambiance/library'), headers=auth(live, 'alice')).json()
    assert library['default_style'] == 'medieval' and library['items'][0]['id'] == 'track/heroic-age'
    # Sans Music Assistant configuré, seule la bibliothèque est proposée à l'hôte.
    sources = live.client.get(path(live, 'ambiance/sources'), headers=auth(live)).json()
    assert sources == {'sources': [{'id': 'library', 'available': True}], 'players': []}
    refused = ambiance(live, {'source': 'music_assistant', 'player': 'media_player.salon'})
    assert refused.status_code == 422 and refused.json()['error']['code'] == 'source_unavailable'
    assert ambiance(live, {'source': 'deezer'}).status_code == 422
    live.connect()
    for body in ({'source': 'music_assistant', 'player': 'media_player.salon'}, {'source': 'library'}):
        assert ambiance(live, body, 'alice').status_code == 403
    assert live.client.get(path(live, 'ambiance/sources'), headers=auth(live, 'alice')).status_code == 403
    with ws(live) as tv:
        tv_resume(tv)
        tv.send_json(command('ambiance.audio', operation(1) | {'source': 'music_assistant', 'player': 'media_player.salon'}))
        assert until(tv, 'error')['payload']['error']['code'] == 'forbidden'
    ai_campaign(live)
    ai = ambiance(live, {'source': 'music_assistant', 'player': 'media_player.salon'}, token=gm_agents_token(live))
    assert ai.status_code == 403 and ai.json()['error']['code'] == 'human_gm_required'
    assert snapshot(live)['ambiance']['source'] == 'library' and live.assistant.commands == []


def test_music_assistant_plays_in_the_host_room_and_the_tv_takes_over_when_it_fails(table):
    """PA-12 : l'hôte choisit Music Assistant et un lecteur ; la musique de l'ambiance y joue (adresse d'origine de la
    piste, volume musique de la TV) et la TV se tait. Serveur injoignable → la TV joue la bibliothèque (repli)."""
    live = table
    live.connect()
    sources = live.client.get(path(live, 'ambiance/sources'), headers=auth(live)).json()
    assert sources == {'sources': [{'id': 'library', 'available': True}, {'id': 'music_assistant', 'available': True}],
                       'players': [{'id': 'media_player.salon', 'name': 'Salon', 'available': True},
                                   {'id': 'media_player.cuisine', 'name': 'Cuisine', 'available': False}]}
    assert ambiance(live, {'source': 'music_assistant'}).json()['error']['code'] == 'player_required'
    with ws(live, 'bob') as tv:
        tv_resume(tv)
        chosen = ambiance(live, {'source': 'music_assistant', 'player': 'media_player.salon', 'ambiance': 'combat'})
        assert chosen.status_code == 200, chosen.text
        assert until(tv, 'ambiance.source')['payload'] == {'source': 'music_assistant', 'status': 'ok'}
        assert played(live) == [[ORIGIN + 'Heroic%20Age.mp3']]
        assert ('players/cmd/volume_set', {'player_id': 'media_player.salon', 'volume_level': 70}) in live.assistant.commands
        assert live.assistant.tokens == {'Bearer ma-secret'}
        assert source(live, 'bob', '?view=tv').json() == {'source': 'music_assistant', 'status': 'ok'}
        # Un changement sans effet sur l'enceinte (curseur des bruitages de la TV) ne lui envoie rien.
        sent = len(live.assistant.commands)
        assert ambiance(live, {'tv': {'music': 70, 'sfx': 20, 'voice': 100}}).status_code == 200
        until(tv, 'state.updated')
        assert len(live.assistant.commands) == sent
        live.assistant.down = True
        assert set_mode(live, 'exploration').status_code == 200
        assert until(tv, 'ambiance.source')['payload'] == {'source': 'music_assistant', 'status': 'unavailable'}
        assert source(live, 'alice').json()['status'] == 'unavailable'
        # Le serveur revient : le prochain changement repart sur l'enceinte ; la musique coupée l'arrête.
        live.assistant.down = False
        assert ambiance(live, {'music': 'stopped'}).status_code == 200
        assert until(tv, 'ambiance.source')['payload']['status'] == 'ok'
        assert live.assistant.commands[-1] == ('players/cmd/stop', {'player_id': 'media_player.salon'})
        # Retour à la bibliothèque : l'enceinte s'arrête, la TV rejoue.
        assert ambiance(live, {'music': 'playing'}).status_code == 200
        # Aucune musique d'exploration jouable sur l'enceinte : la TV reprend.
        assert until(tv, 'ambiance.source')['payload']['status'] == 'unavailable'
        assert ambiance(live, {'source': 'library'}).status_code == 200
        assert until(tv, 'ambiance.source')['payload'] == {'source': 'library', 'status': 'ok'}
        assert live.assistant.commands[-1] == ('players/cmd/stop', {'player_id': 'media_player.salon'})


def test_the_music_follows_the_style_of_the_universe():
    """PA-4 : première musique de l'ambiance dans le style de l'univers, sinon dans le style par défaut de la
    bibliothèque, sinon la première de l'ambiance (même règle que les écrans, useAmbiance.ts)."""
    from rpg_table.ambiance import pick_music
    catalog = {'default_style': 'medieval', 'items': STYLED}
    assert pick_music(catalog, 'combat', 'sombre')['id'] == 'track/final-battle'
    assert pick_music(catalog, 'combat', None)['id'] == 'track/heroic-age'
    assert pick_music(catalog, 'combat', 'celtique')['id'] == 'track/heroic-age'
    assert pick_music(catalog, 'taverne', 'sombre') is None


def test_music_assistant_is_a_deployment_option_with_a_token_file(tmp_path):
    """PA-12, PA-13 : option jamais obligatoire ; adresse simple (souvent http sur le réseau local) et jeton en fichier."""
    from rpg_table.config import Settings
    assert Settings().music_assistant_url is None
    token = tmp_path / 'ma-token'
    token.write_text('ma-secret\n')
    assert Settings(music_assistant_url='http://192.168.1.10:8095', music_assistant_token_file=token).music_assistant_url
    for url, file in (('http://ma.local:8095', None), (None, token), ('http://user:pw@ma.local', token),
                      ('http://ma.local/api?x=1', token), ('ftp://ma.local', token)):
        with pytest.raises(ValueError):
            Settings(music_assistant_url=url, music_assistant_token_file=file)


def test_music_assistant_switches_speakers_loops_and_falls_back_without_a_public_address(table):
    """Revue : une autre enceinte arrête la précédente ; la piste boucle comme sur la TV ; une piste sans adresse
    publique n'est pas jouable sur l'enceinte → la TV reprend (repli) ; une source encore inconnue est `pending`."""
    live = table
    live.connect()
    with ws(live, 'bob') as tv:
        tv_resume(tv)
        assert ambiance(live, {'source': 'music_assistant', 'player': 'media_player.salon', 'ambiance': 'combat'}).status_code == 200
        assert until(tv, 'ambiance.source')['payload']['status'] == 'ok'
        assert ('player_queues/repeat', {'queue_id': 'media_player.salon', 'repeat_mode': 'one'}) in live.assistant.commands
        assert ambiance(live, {'player': 'media_player.cuisine'}).status_code == 200
        eventually(lambda: played(live) == [[ORIGIN + 'Heroic%20Age.mp3']] * 2)
        names = [(name, args.get('player_id') or args.get('queue_id')) for name, args in live.assistant.commands]
        stop, play = names.index(('players/cmd/stop', 'media_player.salon')), names.index(('player_queues/play_media', 'media_player.cuisine'))
        assert stop < play
        assert ambiance(live, {'track': 'track/final-battle'}).status_code == 200
        assert until(tv, 'ambiance.source')['payload'] == {'source': 'music_assistant', 'status': 'unavailable'}
        assert live.assistant.commands[-1] == ('players/cmd/stop', {'player_id': 'media_player.cuisine'})
    # La table redémarre : l'état de l'enceinte est inconnu, la TV joue la bibliothèque le temps de le savoir.
    live.app.state.rooms.ambiance.status.clear()
    assert source(live, 'bob', '?view=tv').json() == {'source': 'music_assistant', 'status': 'pending'}


def test_an_unreachable_music_assistant_never_piles_up_commands(table):
    """Revue : pendant une panne lente, seul le dernier état part (un envoi à la fois par partie)."""
    live = table
    live.connect()
    assert ambiance(live, {'source': 'music_assistant', 'player': 'media_player.salon', 'ambiance': 'combat'}).status_code == 200
    eventually(lambda: played(live))
    live.assistant.delay = 0.3
    for music in range(10, 60, 10):
        assert ambiance(live, {'tv': {'music': music, 'sfx': 80, 'voice': 100}}).status_code == 200
    service = live.app.state.rooms.ambiance
    eventually(lambda: not service.workers)
    volumes = [args['volume_level'] for name, args in live.assistant.commands if name == 'players/cmd/volume_set']
    assert volumes[-1] == 50 and len(volumes) <= 4, volumes


def test_a_missing_or_open_token_file_only_disables_the_option(tmp_path):
    """Revue : jeton relu au besoin, fichier mode 600 ; absent, vide ou lisible par tous → option indisponible
    (repli), jamais une table qui refuse de démarrer."""
    from rpg_table.errors import TableError
    from rpg_table.music_assistant import MusicAssistant
    assistant = FakeMusicAssistant()
    opened, empty = tmp_path / 'open', tmp_path / 'empty'
    opened.write_text('ma-secret'); opened.chmod(0o644)
    empty.write_text(''); empty.chmod(0o600)
    for path in (tmp_path / 'absent', opened, empty):
        with pytest.raises(TableError):
            asyncio.run(MusicAssistant('http://ma.local', path, transport=httpx.MockTransport(assistant)).players())
    assert assistant.commands == []
