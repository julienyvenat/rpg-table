"""Pupitre d'ambiance et musique générée (CDC « Musique générée en local » v1.1, lot 2 : MG-4, MG-10, §13) : le pupitre
propose les morceaux de la bibliothèque musicale de l'univers (rpg-codex) à côté de la bibliothèque libre ; un morceau
gardé ou « à écouter » se joue, un rejeté jamais. Revue de fuite : un joueur ne lit pas la bibliothèque du MJ et n'entend
que le morceau en cours. Vrai hub, codex simulé (tests/test_scenes.py, FakeCodex)."""
from rpg_table.ambiance import sliced
from rpg_table.errors import TableError
from rpg_table.hub import observer_read
from tests.test_ambiance import ambiance
from tests.test_combat import snapshot
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)
from tests.test_random_tables import limits, tables  # noqa: F401 (fixture)
from tests.test_scenes import table, table as scenes  # noqa: F401 (fixture)

KEPT = {'id': 'music/0123456789ab', 'title': 'Chant elfique — version 2', 'description': 'SCENE_SECRET', 'status': 'kept',
        'duration_seconds': 150.0, 'scene_id': 'scene/crypt', 'model': 'ace-step-1.5-turbo', 'license': {'license': 'MIT'}}
TO_REVIEW = KEPT | {'id': 'music/abcdefabcdef', 'title': 'Taverne — version 1', 'status': 'to_review'}
REJECTED = KEPT | {'id': 'music/fedcba987654', 'title': 'Rejeté', 'status': 'rejected'}


def library(live):
    return live.client.get(path(live, 'ambiance/universe-music'), headers=auth(live))


def audio(live, ident, who='gm', headers=None):
    return live.client.get(path(live, 'ambiance/universe-music/' + ident), headers=auth(live, who) | (headers or {}))


def test_the_console_lists_kept_and_to_review_tracks_never_rejected_ones(scenes):
    live, codex = scenes.live, scenes.codex
    codex.music = [KEPT, TO_REVIEW, REJECTED]
    listed = library(live)
    assert listed.status_code == 200, listed.text
    assert [(t['id'], t['status']) for t in listed.json()['items']] == [(KEPT['id'], 'kept'), (TO_REVIEW['id'], 'to_review')]
    assert 'description' not in listed.json()['items'][0]
    # Un joueur ne lit pas la bibliothèque du MJ.
    assert live.client.get(path(live, 'ambiance/universe-music'), headers=auth(live, 'alice')).status_code == 403
    # Garder ou « à écouter » : joué au pupitre ; rejeté ou inconnu : refusé.
    assert ambiance(live, {'track': TO_REVIEW['id']}).status_code == 200
    current = snapshot(live)['ambiance']
    assert (current['track'], current['manual'], current['music']) == (TO_REVIEW['id'], True, 'playing')
    for refused in (REJECTED['id'], 'music/000000000000'):
        assert ambiance(live, {'track': refused}).status_code == 422
    assert ambiance(live, {'track': 'music/NOT-HEX'}).status_code == 422
    assert ambiance(live, {'track': KEPT['id']}, who='alice').status_code == 403


def test_a_player_only_hears_the_track_being_played(scenes):
    live, codex = scenes.live, scenes.codex
    codex.music = [KEPT, TO_REVIEW]
    ident = KEPT['id'].removeprefix('music/')
    # Le MJ écoute tout morceau proposé ; un joueur rien tant qu'il ne joue pas.
    assert audio(live, ident).status_code == 200 and audio(live, ident).content == b'RIFF-music'
    assert audio(live, ident, 'alice').status_code == 404
    assert ambiance(live, {'track': KEPT['id']}).status_code == 200
    heard = audio(live, ident, 'alice')
    assert heard.status_code == 200 and heard.headers['content-type'] == 'audio/wav'
    assert heard.headers['accept-ranges'] == 'bytes' and heard.headers['cache-control'] == 'no-store'
    part = audio(live, ident, 'alice', {'Range': 'bytes=0-3'})
    assert part.status_code == 206 and part.content == b'RIFF' and part.headers['content-range'] == 'bytes 0-3/10'
    assert audio(live, TO_REVIEW['id'].removeprefix('music/'), 'alice').status_code == 404  # pas un autre morceau
    assert ambiance(live, {'music': 'stopped'}).status_code == 200
    assert audio(live, ident, 'alice').status_code == 404  # musique coupée
    # Rejeté depuis : le codex ne le relaie plus, même au MJ.
    codex.music = [KEPT | {'status': 'rejected'}]
    assert audio(live, ident).status_code == 200  # encore en mémoire, une minute au plus
    service = live.app.state.rooms.ambiance
    for key, (_, value) in list(service.universe_files.items()):
        service.universe_files[key] = (0, value)  # la minute est passée : le codex est relu
    assert audio(live, ident).status_code == 404
    assert audio(live, 'not-a-track').status_code == 404


def test_a_generated_scene_music_larger_than_8_mib_is_relayed(scenes):
    """La musique préparée d'une scène peut être une boucle générée de 20 Mo : relayée sans être gardée en mémoire."""
    live, codex = scenes.live, scenes.codex
    codex.big_music = b'R' * (12 * 1024 * 1024)
    relayed = live.client.get(path(live, 'scenes/files/dock-music/0'), headers=auth(live))
    assert relayed.status_code == 200 and len(relayed.content) == 12 * 1024 * 1024
    assert not any(len(raw) > 8 * 1024 * 1024 for raw, _ in live.app.state.rooms.scenes.files.values())


def test_ranges_and_observers():
    raw = b'0123456789'
    assert sliced(raw, None) == (200, raw, {}) and sliced(raw, 'bytes=x') == (200, raw, {})
    assert sliced(raw, 'bytes=2-4') == (206, b'234', {'content-range': 'bytes 2-4/10'})
    assert sliced(raw, 'bytes=8-') == (206, b'89', {'content-range': 'bytes 8-9/10'})
    assert sliced(raw, 'bytes=-3') == (206, b'789', {'content-range': 'bytes 7-9/10'})
    assert sliced(raw, 'bytes=5-2') == (200, raw, {})
    try:
        sliced(raw, 'bytes=20-30')
        raise AssertionError('416 attendu')
    except TableError as error:
        assert error.status == 416
    # Un observateur (vue de la TV) entend le morceau en cours, comme la TV ; jamais la liste du MJ.
    session = '/api/v1/sessions/' + '0' * 8 + '-0000-4000-8000-' + '0' * 12
    assert observer_read(('GET', session + '/ambiance/universe-music/0123456789ab', 'tv'))
    assert not observer_read(('GET', session + '/ambiance/universe-music/0123456789ab', 'default'))
    assert not observer_read(('GET', session + '/ambiance/universe-music', 'tv'))


SONG = KEPT | {'id': 'music/5050505050ab', 'title': 'Chant de taverne — version 1', 'status': 'to_review',
               'song': {'id': 'song/5050505050ab', 'lang': 'fr', 'lyrics': 'Levez vos chopes', 'themes': ['addiction']}}


def test_a_song_touching_a_line_is_no_longer_offered(tables):  # noqa: F811
    """Lot 5 (MG-14) : une chanson dont un thème est sur la ligne d'un joueur, ou retiré du scénario, n'est plus
    proposée au pupitre ni jouable, même si la ligne est posée après que le créateur l'a gardée ; les morceaux
    instrumentaux restent. Limites illisibles : aucune chanson proposée."""
    live, codex = tables.live, tables.codex
    codex.music = [KEPT, SONG]
    listed = library(live).json()['items']
    assert [t['id'] for t in listed] == [KEPT['id'], SONG['id']]
    assert listed[1]['song'] == {'lang': 'fr', 'lyrics': 'Levez vos chopes'} and 'song' not in listed[0]
    assert ambiance(live, {'track': SONG['id']}).status_code == 200
    ident = SONG['id'].removeprefix('music/')
    assert audio(live, ident, 'alice').status_code == 200
    limits(live, 'alice', [{'type': 'line', 'theme': 'addiction'}])  # ligne posée après coup
    assert [t['id'] for t in library(live).json()['items']] == [KEPT['id']]
    service = live.app.state.rooms.ambiance
    for key, (_, value) in list(service.offered.items()):
        service.offered[key] = (0, value)  # 30 s plus tard : la chanson en cours n'est plus relayée, même au MJ
    assert audio(live, ident, 'alice').status_code == 404 and audio(live, ident).status_code == 404
    assert ambiance(live, {'track': SONG['id']}).status_code == 422
    assert 'addiction' not in library(live).text  # les thèmes ne sortent jamais de la table
    limits(live, 'alice', [])
    codex.themes = [{'theme': 'addiction', 'treatment': 'removed'}]  # retiré du scénario par le créateur
    assert [t['id'] for t in library(live).json()['items']] == [KEPT['id']]
    codex.themes = []
    assert [t['id'] for t in library(live).json()['items']] == [KEPT['id'], SONG['id']]
    original = live.app.state.hub.request

    async def no_limits(method, path_, rid, **kwargs):
        if path_.endswith('/limits/lines'):
            raise TableError(503)
        return await original(method, path_, rid, **kwargs)
    live.app.state.hub.request = no_limits
    assert [t['id'] for t in library(live).json()['items']] == [KEPT['id']]
