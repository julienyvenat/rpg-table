"""Chat vocal, lot 3 (CV-10, CV-12) : l'échange privé dit au MJ IA devient un message privé du joueur, marqué « dit à la
voix », lu par le MJ IA comme un message écrit ; jamais montré aux autres joueurs ni à la télé ; l'audio n'est gardé nulle part."""
import asyncio
import base64
import json
import logging
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from rpg_table.config import Settings
from rpg_table.errors import TableError
from rpg_table.sources import Sources
from rpg_table.voice_transcription import VoiceTranscription, known_names
from tests.test_hidden_rolls import ai_gm
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_skeleton import MCP_HEADERS
from tests.test_table_modes import tv_resume, ws
from tests.test_voice_private import gm_agents_token

CLIP = b'\x1aE\xdf\xa3' + b'OPUS-CLIP-7f3a' * 40  # en-tête WebM puis un motif reconnaissable
SAID = 'Je fouille discrètement la poche du garde.'


def submit(live, who='alice', operation=None, audio=CLIP, **extra):
    body = {'operation_id': operation or str(uuid4()), 'lang': 'fr', 'audio': base64.b64encode(audio).decode()} | extra
    return live.client.post(path(live, 'voice/transcriptions'), headers=auth(live, who), json=body)


@pytest.fixture
def whisper(live):
    """La transcription de rpg-media, observée : chaque appel est noté, l'audio décodé vérifié."""
    calls = []
    async def transcribe(campaign, player, lang, vocabulary, audio, rid):
        calls.append({'campaign': campaign, 'player': player, 'lang': lang, 'vocabulary': vocabulary,
                      'audio': base64.b64decode(audio)})
        return '  ' + SAID + '\n'
    live.app.state.voice_transcription.transcribe = transcribe
    return calls


def inbox(live):
    """Ce que lit le MJ IA : `list_private_messages` sur le MCP de la table, avec son identité de service."""
    headers = MCP_HEADERS | {'Authorization': 'Bearer ' + gm_agents_token(live), 'Host': '127.0.0.1'}
    response = live.client.post('/mcp', headers=headers, json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
        'params': {'name': 'list_private_messages', 'arguments': {'session_id': live.session_id}}})
    assert response.status_code == 200, response.text
    return response.json()['result']['structuredContent']['items']


def test_a_clip_said_to_the_ai_gm_becomes_a_spoken_private_message(live, whisper, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    ai_gm(live)
    with ws(live, 'alice') as alice, ws(live, 'bob') as bob, ws(live, 'bob') as tv:
        resume(alice); resume(bob); tv_resume(tv)
        operation = str(uuid4())
        response = submit(live, operation=operation)
        assert response.status_code == 200, response.text
        assert response.json()['text'] == SAID
        mine = until(alice, 'chat.message')['payload']
        assert mine['text'] == SAID and mine['to'] == 'gm' and mine['spoken'] is True and mine['actor_sub'] == live.alice.id
        # Jamais diffusé à un autre joueur ni à la télé : le message public suivant est le premier qu'ils reçoivent.
        public = live.client.post(path(live, 'chat'), headers=auth(live, 'bob'), json={'operation_id': str(uuid4()), 'text': 'À voix haute.'})
        assert public.status_code == 200, public.text
        assert until(bob, 'chat.message')['payload']['text'] == 'À voix haute.'
        assert until(tv, 'chat.message')['payload']['text'] == 'À voix haute.'
    assert [(c['player'], c['lang'], c['audio']) for c in whisper] == [(live.alice.id, 'fr', CLIP)]
    assert whisper[0]['campaign'].startswith('campaign/') and isinstance(whisper[0]['vocabulary'], list)
    # Le MJ IA le lit comme un message privé écrit, marqué « dit à la voix ».
    items = inbox(live)
    assert [(m['payload']['text'], m['payload']['to'], m['payload'].get('spoken')) for m in items] == [(SAID, 'gm', True)]
    # L'historique : Alice le retrouve, Bob jamais.
    for who, seen in (('alice', True), ('bob', False)):
        history = live.client.get(path(live, 'chat'), headers=auth(live, who)).json()['items']
        assert any(e['payload']['text'] == SAID for e in history) is seen
    # Une réponse perdue : la même opération rend le même message, sans nouvelle transcription.
    again = submit(live, operation=operation)
    assert again.status_code == 200 and again.json()['event_id'] == response.json()['event_id'] and len(whisper) == 1
    # CV-12 : aucun octet de l'extrait dans les fichiers de la table (base comprise) ni dans les journaux.
    encoded = base64.b64encode(CLIP).decode()
    for file in tmp_path.rglob('*'):
        if file.is_file():
            raw = file.read_bytes()
            assert b'OPUS-CLIP-7f3a' not in raw and encoded[:40].encode() not in raw, file
    assert 'OPUS-CLIP' not in caplog.text and encoded[:40] not in caplog.text


def test_only_a_player_of_an_ai_gm_game_sends_a_clip(live, whisper):
    # Avec un MJ humain, l'échange privé reste à la voix (lot 2) : rien à retranscrire.
    assert submit(live).status_code == 403
    ai_gm(live)
    assert submit(live, 'gm').status_code == 403  # l'hôte d'un MJ IA n'est pas un joueur
    service = live.client.post(path(live, 'voice/transcriptions'), headers={'Authorization': 'Bearer ' + gm_agents_token(live)},
        json={'operation_id': str(uuid4()), 'audio': base64.b64encode(CLIP).decode()})
    assert service.status_code == 403
    assert whisper == []
    # Extrait vide, illisible ou trop lourd : refusé avant tout appel à rpg-media.
    assert submit(live, audio=b'').status_code == 422
    bad = live.client.post(path(live, 'voice/transcriptions'), headers=auth(live, 'alice'),
        json={'operation_id': str(uuid4()), 'audio': '***'})
    assert bad.status_code == 422 and bad.json()['error']['code'] == 'transcription_rejected'
    assert submit(live, audio=b'x' * (2 * 1024 * 1024 + 1)).status_code == 422
    assert submit(live, extra_field=1).status_code == 422
    assert whisper == []


def test_transcription_down_leaves_nothing_and_lets_the_player_write(live):
    ai_gm(live)
    async def down(*args):
        raise TableError(503, code='transcription_unavailable')
    live.app.state.voice_transcription.transcribe = down
    response = submit(live)
    assert response.status_code == 503 and response.json()['error']['code'] == 'transcription_unavailable'
    async def silent(*args):
        return '   '
    live.app.state.voice_transcription.transcribe = silent
    empty = submit(live)
    assert empty.status_code == 422 and empty.json()['error']['code'] == 'transcription_empty'
    assert inbox(live) == []
    # Le joueur écrit : le message privé écrit passe comme avant.
    written = live.client.post(path(live, 'chat'), headers=auth(live, 'alice'),
        json={'operation_id': str(uuid4()), 'text': SAID, 'to': 'gm'})
    assert written.status_code == 200
    assert [(m['payload']['text'], m['payload'].get('spoken')) for m in inbox(live)] == [(SAID, None)]


def test_known_names_are_bounded_deduplicated_and_the_notebook_last():
    names = known_names(['Brann', None, ' brann ', 'x' * 120], ['Port-Brume', '', 'Ysolde'])
    assert names == ['Brann', 'x' * 80, 'Port-Brume', 'Ysolde']
    assert known_names([f'perso {n}' for n in range(30)], [f'pnj {n}' for n in range(90)])[-1] == 'pnj 89'
    assert len(known_names([f'perso {n}' for n in range(30)], [f'pnj {n}' for n in range(90)])) == 100


def test_vocabulary_is_the_players_own_projection_and_never_blocks():
    """Noms des personnages de la partie et entrées PNJ / lieux du carnet du joueur ; une source en panne n'en retire
    que ses noms."""
    seen = []
    async def owners(context, session, rid):
        return {'characters:character/a': 'user/alice', 'characters:character/b': 'user/bob'}
    async def character(ref, context, rid, owners):
        if ref.endswith('/b'):
            raise TableError(503)
        return {'name': 'Brann'}
    async def call(actor, session, rid, method, suffix, params):
        seen.append((actor['sub'], method, suffix, params))
        return {'items': [{'title': 'Ysolde' if params['kind'] == 'npc' else 'Port-Brume'}]}
    rooms = SimpleNamespace(store=None, hub=SimpleNamespace(owners=owners), sources=SimpleNamespace(character=character),
                            notebook=SimpleNamespace(call=call))
    service = VoiceTranscription(rooms)
    names = asyncio.run(service.vocabulary({'sub': 'user/alice'}, 's', {'campaign_ref': 'campaign/x'}, 'rid'))
    assert names == ['Brann', 'Port-Brume', 'Ysolde']
    assert sorted(p['kind'] for *_, p in seen) == ['npc', 'place'] and all(s[0] == 'user/alice' for s in seen)
    async def broken(*args, **kwargs):
        raise TableError(503)
    rooms.notebook = SimpleNamespace(call=broken)
    assert asyncio.run(service.vocabulary({'sub': 'user/alice'}, 's', {}, 'rid')) == ['Brann']


def test_media_transcription_contract_and_failures(monkeypatch):
    """Table → rpg-media : jeton de service `media:generate`, contrat du lot 1 de la saisie vocale ; toute panne est
    `transcription_unavailable`, un extrait refusé `transcription_rejected`."""
    seen = []
    def hub(request):
        seen.append(('hub', json.loads(request.content)['scopes']))
        return httpx.Response(200, json={'access_token': 'media-token', 'expires_in': 300})
    def refused(code, status=422):
        return httpx.Response(status, json={'error': {'code': 'validation_error', 'details': [{'code': code}]}})
    responses = iter([
        httpx.Response(200, json={'text': SAID, 'lang': 'fr', 'provider': 'local-whisper', 'model': 'large-v3-turbo', 'external': False}),
        refused('transcription_saturated', 503), refused('transcription_unavailable', 503), refused('hub_unavailable', 503),
        refused('transcription_quota_exceeded', 429), refused('forbidden', 403), httpx.Response(200, json={'text': None}),
        httpx.Response(200, content=b'<html>'), refused('audio_too_long'), refused('audio_too_large', 413), refused('audio_invalid'),
        refused('validation_error')])
    def media(request):
        seen.append(('media', request.url.path, request.headers['authorization'], json.loads(request.content)))
        return next(responses)
    monkeypatch.setattr('rpg_table.sources.hub_secret', lambda path: 'table-secret')
    settings = Settings(development=True, issuer='urn:rpg:dev:local', jwks_url='http://localhost/jwks')
    sources = Sources(settings, transports={'hub': httpx.MockTransport(hub), 'media': httpx.MockTransport(media)})
    service = VoiceTranscription(SimpleNamespace(store=None, hub=None, sources=sources), timeout=2)
    audio = base64.b64encode(CLIP).decode()
    run = lambda: asyncio.run(service.transcribe('campaign/x', 'user/alice', 'fr', ['Brann'], audio, str(uuid4())))
    assert run() == SAID
    assert seen[0] == ('hub', ['media:generate'])
    assert seen[1][:3] == ('media', '/api/v1/transcriptions', 'Bearer media-token')
    assert seen[1][3] == {'campaign_ref': 'campaign/x', 'player_sub': 'user/alice', 'lang': 'fr', 'vocabulary': ['Brann'], 'audio': audio}
    for expected in ['transcription_unavailable'] * 7 + ['transcription_rejected'] * 3 + ['transcription_unavailable']:
        with pytest.raises(TableError) as error:
            run()
        assert error.value.code == expected and error.value.status == (422 if expected == 'transcription_rejected' else 503)
    service.transport = httpx.MockTransport(lambda request: (_ for _ in ()).throw(httpx.ConnectError('down')))
    with pytest.raises(TableError) as error:
        run()
    assert (error.value.status, error.value.code) == (503, 'transcription_unavailable')
