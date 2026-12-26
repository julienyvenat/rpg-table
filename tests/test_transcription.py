"""Saisie vocale, lot 2 (SV-1, SV-2, SV-8, SV-9, SV-11) : la table relaie l'audio à rpg-media (contrat du lot 1,
`docs/transcription.md` de rpg-media) avec le jeton de service et des noms connus calculés côté serveur.

Vrai hub, doubles de rpg-characters (carnet, personnages) et de rpg-media (transcriptions)."""
import base64
import json
import logging
from uuid import uuid4

import httpx
import pytest

from rpg_table.transcription import known_names
from tests.test_notebook import Characters, Sources as NotebookSources, book, note, write  # noqa: F401 (fixture)
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)

AUDIO = base64.b64encode(b'RIFF-pas-du-vrai-audio-' * 40).decode()


class Media:
    """rpg-media double: answers like the real service or fails with the contract's error codes."""

    def __init__(self):
        self.requests, self.failure = [], None

    def __call__(self, request):
        self.requests.append((request.method, request.url.path, json.loads(request.content), request.headers.get('authorization')))
        if self.failure:
            status, code = self.failure
            return httpx.Response(status, json={'error': {'code': 'x', 'message': 'x', 'details': [{'code': code}]}})
        names = self.requests[-1][2]['vocabulary']
        return httpx.Response(200, json={'text': f"Je m'approche et je parle à {names[0] if names else 'personne'}.",
                                         'lang': 'fr', 'provider': 'local-whisper', 'model': 'large-v3-turbo', 'external': False})


class Sources(NotebookSources):
    def __init__(self, characters, media, names):
        super().__init__(characters)
        self.real.origins['media'] = 'https://media.test'
        self.real.transports['media'] = httpx.MockTransport(media)
        self.transport, self.origins, self.transports, self.names = None, self.real.origins, self.real.transports, names

    async def _token(self, service, rid, *, scopes=None, min_validity=0):
        return await self.real._token(service, rid, scopes=scopes)

    async def character(self, ref, context, rid, *, owners=None):
        return {'id': 'character/' + ref.split('/')[-1], 'name': self.names[ref]}


@pytest.fixture
def voice(book):
    live = book
    live.media = Media()
    live.sources = Sources(live.characters, live.media, {live.refs['alice']: 'Aelwyn', live.refs['bob']: 'Brann'})
    live.app.state.rooms.sources = live.sources
    return live


def dictate(live, who='alice', **more):
    return live.client.post(path(live, 'transcription'), headers=auth(live, who), json={'lang': 'fr', 'audio': AUDIO} | more)


def test_the_sentence_is_relayed_with_the_service_token_and_the_names_the_player_knows(voice):
    """SV-8 : titres des PNJ et lieux du carnet du joueur, puis noms des personnages ; jamais ce que le client dit."""
    live = voice
    write(live, 'alice', kind='npc', title='Ysolde la forgeronne')
    write(live, 'alice', kind='place', title='Port-Brume')
    write(live, 'alice', kind='note', title='Une note à ne pas dicter')
    write(live, 'bob', kind='npc', title="Le secret de Bob")
    response = dictate(live)
    assert response.status_code == 200, response.text
    assert response.headers['cache-control'] == 'no-store'
    assert response.json() == {'text': "Je m'approche et je parle à Ysolde la forgeronne.", 'lang': 'fr',
                               'provider': 'local-whisper', 'model': 'large-v3-turbo', 'external': False}
    method, url, sent, token = live.media.requests[-1]
    assert (method, url, token) == ('POST', '/api/v1/transcriptions', 'Bearer service-token')
    assert sent['campaign_ref'] == live.campaign.id
    assert sent['player_sub'] == live.alice.id and sent['lang'] == 'fr' and sent['audio'] == AUDIO
    assert sent['vocabulary'][:2] == ['Ysolde la forgeronne', 'Port-Brume']
    assert sorted(sent['vocabulary'][2:]) == ['Aelwyn', 'Brann']  # les personnages en dernier, rien du carnet de Bob
    assert ('media', ('media:generate',)) in live.sources.scopes


def test_the_client_cannot_add_names_or_change_who_speaks(voice):
    live = voice
    for extra in ({'vocabulary': ['Secret']}, {'player_sub': live.bob.id}, {'campaign_ref': 'campaign/x'}):
        assert dictate(live, **extra).status_code == 422
    assert not live.media.requests


def test_only_a_member_of_the_session_dictates(voice):
    live = voice
    assert live.client.post(path(live, 'transcription'), json={'lang': 'fr', 'audio': AUDIO}).status_code in (401, 403)
    assert dictate(live, 'outsider').status_code in (403, 404)
    assert not live.media.requests


@pytest.mark.parametrize('failure,status', [((503, 'transcription_saturated'), 503), ((503, 'transcription_unavailable'), 503),
    ((503, 'hub_unavailable'), 503), ((413, 'audio_too_large'), 413), ((422, 'audio_too_long'), 422), ((422, 'audio_invalid'), 422),
    ((429, 'transcription_quota_exceeded'), 429)])
def test_the_failures_of_the_service_reach_the_browser_with_their_code(voice, failure, status):
    """SV-11 : le navigateur choisit lui-même sa bascule d'après le code."""
    voice.media.failure = failure
    response = dictate(voice)
    assert response.status_code == status and response.json()['error']['code'] == failure[1]


def test_an_unreachable_or_odd_service_is_a_clean_unavailable(voice):
    live = voice
    for failure in ((401, 'unauthorized'), (500, 'boom'), (502, None)):
        live.media.failure = failure
        response = dictate(live)
        assert response.status_code == 503 and response.json()['error']['code'] == 'transcription_unavailable'

    def down(request):
        raise httpx.ConnectError('down')
    live.sources.real.transports['media'] = httpx.MockTransport(down)
    response = dictate(live)
    assert response.status_code == 503 and response.json()['error']['code'] == 'transcription_unavailable'


def test_the_audio_is_checked_before_leaving_the_table(voice):
    live = voice
    big = base64.b64encode(b'x' * (2 * 1024 * 1024 + 1)).decode()
    assert dictate(live, audio=big).json()['error']['code'] == 'audio_too_large'
    assert dictate(live, audio='pas du base64 !').json()['error']['code'] == 'audio_invalid'
    assert not live.media.requests


def test_a_notebook_that_does_not_answer_never_blocks_the_dictation(voice):
    live = voice
    live.characters.__class__.__call__, saved = (lambda self, request: httpx.Response(503, json={})), live.characters.__class__.__call__
    try:
        response = dictate(live)
    finally:
        live.characters.__class__.__call__ = saved
    assert response.status_code == 200
    assert sorted(live.media.requests[-1][2]['vocabulary']) == ['Aelwyn', 'Brann']


def test_neither_the_audio_nor_the_text_is_written_or_logged(voice, caplog, tmp_path):
    """SV-9."""
    live = voice
    caplog.set_level(logging.DEBUG)
    text = dictate(live).json()['text']
    assert AUDIO not in caplog.text and text not in caplog.text and 'RIFF' not in caplog.text
    for file in tmp_path.rglob('*'):
        if file.is_file():
            data = file.read_bytes()
            assert AUDIO.encode() not in data and text.encode() not in data and b'RIFF-pas-du-vrai' not in data


def test_known_names_are_trimmed_deduplicated_and_the_most_useful_stay_last():
    names = known_names(['  Port   Brume ', 'port brume', '', 'x' * 200], ['Brann'])
    assert names == ['Port Brume', 'x' * 80, 'Brann']
    many = known_names([f'Lieu {n}' for n in range(150)], ['Brann'])
    assert len(many) == 100 and many[-1] == 'Brann' and many[0] == 'Lieu 51'
