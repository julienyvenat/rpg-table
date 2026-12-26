"""Saisie vocale, lot 2 (SV-1, SV-2, SV-8, SV-9, SV-11) : la table relaie l'audio à rpg-media (contrat du lot 1,
`docs/transcription.md` de rpg-media) avec le jeton de service et des noms connus calculés côté serveur.

Vrai hub, doubles de rpg-characters (carnet, personnages) et de rpg-media (transcriptions)."""
import base64
import json
import logging
from uuid import uuid4

import httpx
import pytest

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
        return httpx.Response(200, json={'text': f"Je m'approche et je parle à {names[-1] if names else 'personne'}.",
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


def consent(live, external, who='alice'):
    return live.client.put(path(live, 'transcription/consent'), headers=auth(live, who), json={'external': external})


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
    assert sent['vocabulary'][-2:] == ['Port-Brume', 'Ysolde la forgeronne']
    assert sorted(sent['vocabulary'][:2]) == ['Aelwyn', 'Brann']  # le carnet en dernier (calcul du chat vocal), rien du carnet de Bob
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
    """SV-11 : le navigateur choisit lui-même sa bascule d'après le code (ici, secours extérieur déjà refusé)."""
    assert consent(voice, False).status_code == 200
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


# Lot 3 (SV-5, SV-11) : secours payant à l'extérieur, seulement avec l'accord du joueur, gardé par la table pour la séance.

def test_a_busy_card_asks_the_player_before_anything_leaves(voice):
    """Premier envoi externe de la séance : la table demande l'accord ; rpg-media n'a jamais reçu `external_consent`."""
    live = voice
    for failure in ((503, 'transcription_saturated'), (503, 'transcription_unavailable')):
        live.media.failure = failure
        response = dictate(live)
        assert response.status_code == 503 and response.json()['error']['code'] == 'external_consent_needed'
    assert [sent['external_consent'] for _, _, sent, _ in live.media.requests] == [False, False]


def test_with_consent_the_sentence_may_leave_and_the_choice_holds_for_the_session(voice):
    live = voice
    assert consent(live, True).json() == {'external': True}
    live.media.failure = (503, 'transcription_saturated')  # le double ne fait pas de secours : il dit seulement ce qu'il a reçu
    dictate(live)
    dictate(live)
    assert [sent['external_consent'] for _, _, sent, _ in live.media.requests] == [True, True]
    # L'accord est celui de ce joueur : Bob n'a rien accepté.
    assert dictate(live, 'bob').json()['error']['code'] == 'external_consent_needed'
    assert live.media.requests[-1][2]['external_consent'] is False
    # Retiré : plus rien ne part, le navigateur prend le relais sans redemander.
    assert consent(live, False).json() == {'external': False}
    assert dictate(live).json()['error']['code'] == 'transcription_saturated'
    assert live.media.requests[-1][2]['external_consent'] is False


def test_the_screen_cannot_be_bypassed(voice):
    """Le navigateur n'envoie jamais l'accord lui-même : seul celui que la table a gardé ouvre le secours."""
    live = voice
    assert dictate(live, external_consent=True).status_code == 422
    assert not live.media.requests
    assert consent(live, 'oui').status_code == 422 and consent(live, None).status_code == 422
    assert live.client.put(path(live, 'transcription/consent'), json={'external': True}).status_code in (401, 403)
    assert consent(live, True, 'outsider').status_code in (403, 404)
    live.media.failure = (503, 'transcription_saturated')
    assert dictate(live, 'outsider').status_code in (403, 404)
    assert dictate(live).json()['error']['code'] == 'external_consent_needed'
    assert live.media.requests[-1][2]['external_consent'] is False


def test_the_consent_is_for_this_session_only(voice):
    live = voice
    consent(live, True)
    assert live.app.state.transcription.consent(live.alice.id, str(uuid4())) is None


@pytest.mark.parametrize('code', ['external_key_missing', 'external_cap_reached', 'external_unavailable'])
def test_no_key_or_cap_reached_falls_back_to_the_browser(voice, code):
    """Pas de clé, plafond atteint, OpenRouter en échec : le code arrive au navigateur, qui bascule (navigateur, clavier)."""
    consent(voice, True)
    voice.media.failure = (503, code)
    response = dictate(voice)
    assert response.status_code == 503 and response.json()['error']['code'] == code


def test_an_external_transcription_is_relayed_as_such(voice):
    live = voice
    consent(live, True)

    def external(request):
        return httpx.Response(200, json={'text': 'Bonjour.', 'lang': 'fr', 'provider': 'openrouter-transcription',
                                         'model': 'openai/whisper-large-v3-turbo', 'external': True})
    live.sources.real.transports['media'] = httpx.MockTransport(external)
    assert dictate(live).json() == {'text': 'Bonjour.', 'lang': 'fr', 'provider': 'openrouter-transcription',
                                    'model': 'openai/whisper-large-v3-turbo', 'external': True}


def test_the_table_waits_for_the_fallback_only_with_consent(voice):
    """Sans accord, le navigateur bascule vite (5 s) ; avec, la table attend le secours, qui peut avoir été payé (25 s)."""
    live, waited = voice, []

    def media(request):
        waited.append(request.extensions['timeout']['read'])
        return live.media(request)
    live.sources.real.transports['media'] = httpx.MockTransport(media)
    dictate(live)
    consent(live, True)
    dictate(live)
    assert waited == [5.0, 25.0]
