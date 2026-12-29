"""Transcription de la séance après coup (CDC Saisie vocale avec Whisper, lot 5, SV-12 à SV-14), côté table : désactivée
par défaut, accord de tous les joueurs présents avant tout enregistrement, un refus efface tout, qui parle, fermeture en
fin de séance, texte lisible du MJ seul."""
import base64
import time
from contextlib import ExitStack
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from rpg_table.errors import TableError

from tests.test_battlemap import operation
from tests.test_rules_engine import state as table_state
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws
from tests.test_voice_chat import paired_tv, tv_socket

PIECE = b'\x1aE\xdf\xa3' + b'SALLE-AUDIO-91c' * 40


@pytest.fixture
def media(live):
    """rpg-media observée : chaque appel noté, un enregistrement ouvert rend son identifiant."""
    calls = []

    async def call(method, path_, rid, *, json=None, params=None, read=False):
        calls.append((method, path_, json, params, read))
        if method == 'POST' and path_ == '/api/v1/session-recordings':
            return {'recording_id': 'rec-1'}
        if method == 'GET' and path_ == '/api/v1/session-recordings':
            return {'items': [{'recording_id': 'rec-1', 'status': 'pending'}]}
        return {}

    live.app.state.session_recording.media = call
    return calls


def state(live, who='alice'):
    response = live.client.get(path(live, 'recording'), headers=auth(live, who))
    assert response.status_code == 200, response.text
    return response.json()


def ask(live, who='gm'):
    return live.client.post(path(live, 'recording/request'), headers=auth(live, who))


def answer(live, who, accept):
    return live.client.put(path(live, 'recording/consent'), headers=auth(live, who), json={'accept': accept})


def piece(live, who='alice', headers=None):
    body = {'started_at': datetime.now(timezone.utc).isoformat(), 'audio': base64.b64encode(PIECE).decode()}
    return live.client.post(path(live, 'recording/pieces'), headers=headers or auth(live, who), json=body)


def segments(media):
    return [(json['speaker_sub'], json['speaker']) for method, p, json, _, _ in media if p.endswith('/segments')]


def test_nothing_is_recorded_without_the_consent_of_every_present_player(live, media):
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        assert state(live)['state'] == 'off'  # SV-13 : désactivée par défaut
        assert piece(live).status_code == 409
        assert ask(live, 'alice').status_code == 403  # le MJ propose, pas un joueur
        assert ask(live).status_code == 200
        assert until(alice, 'recording.updated')['payload'] == {'state': 'asking'}
        assert state(live) == {'state': 'asking', 'mine': None, 'accepted': 0, 'expected': 2, 'role': 'player'}
        assert answer(live, 'alice', True).status_code == 200
        assert state(live, 'bob')['accepted'] == 1 and piece(live).status_code == 409
        assert not any(call[0] == 'POST' for call in media)  # rien d'ouvert chez rpg-media avant l'accord de tous
        assert answer(live, 'gm', True).status_code == 403  # le MJ n'est pas un des joueurs qui consentent
        assert answer(live, 'bob', True).json()['state'] == 'on'
    assert media[0][:3] == ('POST', '/api/v1/session-recordings', {
        'campaign_ref': media[0][2]['campaign_ref'], 'session_ref': 'hub:session/' + live.session_id, 'lang': 'fr',
        'vocabulary': []})


def test_who_speaks_comes_from_the_microphone(live, media, tmp_path, caplog):
    tv = paired_tv(live)
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        tv_socket(stack, tv)
        ask(live); answer(live, 'alice', True); answer(live, 'bob', True)
        assert piece(live, 'alice').status_code == 200, piece(live, 'alice').text
        assert piece(live, 'gm').status_code == 200
        response = piece(live, headers=tv.headers(**{'X-CSRF-Token': tv.browser.csrf(tv.cookie)}))
        assert response.status_code == 200, response.text
    said = segments(media)
    assert said[0][0] == live.alice.id and said[0][1] not in ('MJ', 'Salon')
    assert said[-2][1] == 'MJ'
    assert said[-1][1] == 'Salon' and said[-1][0] == said[-2][0]  # la télé est rattachée au MJ de la campagne
    sent = next(json for method, p, json, _, _ in media if p.endswith('/segments'))
    assert base64.b64decode(sent['audio']) == PIECE and sent['started_at']
    # La table relaie sans rien garder : aucun octet du morceau dans ses fichiers (base comprise) ni ses journaux.
    for file in tmp_path.rglob('*'):
        if file.is_file():
            assert b'SALLE-AUDIO-91c' not in file.read_bytes(), file
    assert 'SALLE-AUDIO' not in caplog.text and sent['audio'][:40] not in caplog.text


def test_a_player_who_arrives_suspends_the_recording_until_they_answer(live, media):
    with ExitStack() as stack:
        alice = stack.enter_context(ws(live, 'alice'))
        resume(alice)
        ask(live)
        # Bob n'était pas encore participant de la séance au hub au moment de la proposition : il arrive ensuite.
        live.app.state.session_recording.sessions[live.session_id].seen.discard(live.bob.id)
        assert answer(live, 'alice', True).json()['state'] == 'on'
        assert piece(live).status_code == 200
        bob = stack.enter_context(ws(live, 'bob'))
        resume(bob)
        assert state(live)['state'] == 'waiting' and piece(live).status_code == 409
        assert answer(live, 'bob', True).json()['state'] == 'on'
        assert piece(live).status_code == 200
    assert [call[1] for call in media if call[0] == 'POST'].count('/api/v1/session-recordings') == 1


def test_one_refusal_stops_it_for_the_session_and_erases_everything(live, media):
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        ask(live); answer(live, 'alice', True); answer(live, 'bob', True)
        assert piece(live).status_code == 200
        assert answer(live, 'bob', False).json()['state'] == 'refused'
        assert ('DELETE', '/api/v1/session-recordings/rec-1') in [call[:2] for call in media]
        assert piece(live).status_code == 409
        assert answer(live, 'alice', True).json()['state'] == 'refused'
        refused = ask(live)
        assert refused.status_code == 409 and refused.json()['error']['code'] == 'recording_refused'


def test_the_end_of_the_session_closes_the_recording(live, media):
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        ask(live); answer(live, 'alice', True); answer(live, 'bob', True)
        assert piece(live).status_code == 200
        response = live.client.post(path(live, 'end'), headers=auth(live), json=operation(table_state(live)['version']))
        assert response.status_code == 200, response.text
    assert ('POST', '/api/v1/session-recordings/rec-1/close') in [call[:2] for call in media]
    assert state(live, 'gm')['state'] == 'closed'


def test_the_transcript_is_for_the_gm_only(live, media):
    assert live.client.get(path(live, 'recording/transcripts'), headers=auth(live, 'alice')).status_code == 403
    listing = live.client.get(path(live, 'recording/transcripts'), headers=auth(live))
    assert listing.status_code == 200 and listing.json()['items'][0]['recording_id'] == 'rec-1'
    assert media[-1][1:] == ('/api/v1/session-recordings', None, {'campaign_ref': media[-1][3]['campaign_ref']}, True)
    other = str(uuid4())

    async def elsewhere(method, path_, rid, **kwargs):
        return {'recording_id': other, 'campaign_ref': 'campaign/other', 'transcript': {'lines': []}}
    live.app.state.session_recording.media = elsewhere
    assert live.client.get(path(live, 'recording/transcripts/' + other), headers=auth(live)).status_code == 404



def test_a_player_who_leaves_without_answering_still_holds_it(live, media):
    """SV-13 : un téléphone qui se verrouille pendant la question ne sort pas de la liste de ceux qui doivent accepter."""
    with ExitStack() as stack:
        alice = stack.enter_context(ws(live, 'alice'))
        resume(alice)
        with ws(live, 'bob') as bob:
            resume(bob)
            ask(live)
            assert state(live)['expected'] == 2
        assert answer(live, 'alice', True).json()['state'] == 'asking'
        assert piece(live).status_code == 409
    assert not any(call[0] == 'POST' for call in media)


def test_a_refusal_whose_erasure_fails_is_retried_and_never_closed_for_the_night(live, media):
    service = live.app.state.session_recording
    service.retry_wait = 0.05
    original, deletes = service.media, []

    async def failing(method, path_, rid, **kwargs):
        if method == 'DELETE':
            deletes.append(path_)
            if len(deletes) < 3:  # rpg-media injoignable deux fois, puis revenue
                raise TableError(503, code='recording_unavailable')
        return await original(method, path_, rid, **kwargs)
    service.media = failing
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        ask(live); answer(live, 'alice', True); answer(live, 'bob', True)
        assert answer(live, 'alice', False).json()['state'] == 'refused'
        current = service.sessions[live.session_id]
        assert current.media_id == 'rec-1'  # pas encore effacé
        response = live.client.post(path(live, 'end'), headers=auth(live), json=operation(table_state(live)['version']))
        assert response.status_code == 200, response.text
        for _ in range(100):
            if current.media_id is None:
                break
            live.client.get(path(live, 'recording'), headers=auth(live))  # laisse tourner la boucle de l'application
            time.sleep(0.05)
    assert current.media_id is None and len(deletes) == 3
    assert not any(call[1].endswith('/close') for call in media)


def test_a_player_of_the_campaign_offline_at_the_proposal_must_answer_too(live, media):
    with ExitStack() as stack:
        alice = stack.enter_context(ws(live, 'alice'))
        resume(alice)
        ask(live)  # bob est joueur de la campagne au hub, mais pas connecté à la table
        assert state(live)['expected'] == 2
        assert answer(live, 'alice', True).json()['state'] == 'asking'
        assert piece(live).status_code == 409


def test_the_tv_neither_offers_nor_answers(live, media):
    tv = paired_tv(live)
    csrf = {'X-CSRF-Token': tv.browser.csrf(tv.cookie)}
    assert live.client.post(path(live, 'recording/request'), headers=tv.headers(**csrf)).status_code == 403
    assert live.client.put(path(live, 'recording/consent'), headers=tv.headers(**csrf), json={'accept': True}).status_code == 403
    assert live.client.get(path(live, 'recording/transcripts'), headers=tv.headers()).status_code == 403


def test_media_answers_become_guided_codes():
    """Le relais vers rpg-media : 404 reste 404, 409 arrête l'écran, 413/422 refusent le morceau, le reste est une panne."""
    import asyncio
    from types import SimpleNamespace

    import httpx
    from rpg_table.session_recording import SessionRecording

    async def token(*args, **kwargs):
        return 'service-token'
    sources = SimpleNamespace(_token=token, transports={}, transport=None, origins={'media': 'http://media'})
    for status, expected in ((404, (404, 'not_found')), (409, (409, 'recording_off')), (413, (422, 'recording_rejected')),
                             (422, (422, 'recording_rejected')), (500, (503, 'recording_unavailable'))):
        service = SessionRecording(SimpleNamespace(hub=None, sources=sources),
                                   transport=httpx.MockTransport(lambda request, status=status: httpx.Response(status, json={})))
        try:
            asyncio.run(service.media('POST', '/api/v1/session-recordings', 'rid', json={}))
        except TableError as error:
            assert (error.status, error.code) == expected, status
        else:
            raise AssertionError(status)
    ok = SessionRecording(SimpleNamespace(hub=None, sources=sources),
                          transport=httpx.MockTransport(lambda request: httpx.Response(201, json={'recording_id': 'r'})))
    assert asyncio.run(ok.media('POST', '/x', 'rid', json={})) == {'recording_id': 'r'}


def test_a_campaign_player_missing_from_the_session_participants_counts_too(live, media, monkeypatch):
    """Absent depuis plus de 90 s, un joueur sort des participants de la séance au hub, pas de la campagne."""
    hub = live.app.state.session_recording.hub
    real = hub.members

    async def members(campaign, rid):
        return await real(campaign, rid) | {'user/carol': {'user_id': 'user/carol', 'role': 'player', 'character_ref': None}}
    monkeypatch.setattr(hub, 'members', members)
    with ExitStack() as stack:
        alice, bob = stack.enter_context(ws(live, 'alice')), stack.enter_context(ws(live, 'bob'))
        resume(alice); resume(bob)
        ask(live)
        answer(live, 'alice', True)
        assert answer(live, 'bob', True).json() | {'mine': None} == {'state': 'asking', 'mine': None, 'accepted': 2, 'expected': 3}
        assert piece(live).status_code == 409
