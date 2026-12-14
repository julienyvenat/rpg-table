"""Lot 5: GM voice routing (public → TV, private → the recipient's own audio), AI GM whispers, browser fallback."""
import asyncio
import io
import json
import math
import struct
from types import SimpleNamespace
from uuid import uuid4
import wave

import httpx
import pytest
from sqlmodel import Session, select

from rpg_table.config import Settings
from rpg_table.errors import TableError
from rpg_table.sources import Sources
from rpg_table.voice import Voice, sentences
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_skeleton import MCP_HEADERS
from tests.test_table_modes import command, tv_resume, until_text, ws


def wav():
    output = io.BytesIO()
    with wave.open(output, 'wb') as audio:
        audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(22050)
        audio.writeframes(b''.join(struct.pack('<h', int(500 * math.sin(n / 5))) for n in range(2000)))
    return output.getvalue()


def voice_enabled(live, enabled=True):
    from rpg_hub.core.sessions import GameSession
    with Session(live.accounts.engine) as db:
        game = db.get(GameSession, 'session/' + live.session_id)
        game.voice_enabled = enabled
        db.add(game); db.commit()


def character(live, user):
    from rpg_hub.core.sessions import SessionParticipant
    with Session(live.accounts.engine) as db:
        return db.exec(select(SessionParticipant).where(SessionParticipant.user_id == user.id)).first().character_ref


def gm_agents_token(live, scopes=('table:read', 'table:state', 'table:write')):
    """The AI GM's real hub service identity: GM of the campaign, no browser, no user account."""
    secret = live.issuer.register_service(live.gm.id, live.cookies['gm'], 'gm-agents',
        {'rpg-table': ['table:read', 'table:state', 'table:write']}, {live.campaign.id: 'gm'})
    return live.issuer.service_token('gm-agents', secret, 'rpg-table', list(scopes))['access_token']


def chat(live, text, who='gm', to=None):
    body = {'operation_id': str(uuid4()), 'text': text} | ({'to': to} if to else {})
    response = live.client.post(path(live, 'chat'), headers=auth(live, who), json=body)
    assert response.status_code == 200, response.text
    return response.json()['event_id']


def plan(live, event, who, view='default'):
    return live.client.get(path(live, f'voice/{event}'), headers=auth(live, who), params={'view': view})


def audio(live, event, who, index=0, view='default', consent=True):
    return live.client.get(path(live, f'voice/{event}/{index}'), headers=auth(live, who) | ({'X-Voice-Consent': 'true'} if consent else {}),
        params={'view': view})


def declare(live, who, enabled=True):
    response = live.client.put(path(live, 'private-audio'), headers=auth(live, who), json={'enabled': enabled})
    assert response.status_code == 200, response.text


@pytest.fixture
def media(live):
    """rpg-media's live speech, observed: every synthesised sentence is recorded."""
    calls = []
    async def synthesize(text, campaign, lang, rid):
        calls.append(text)
        return wav(), 'audio/wav'
    live.app.state.voice.synthesize = synthesize
    voice_enabled(live)
    return calls


def test_sentences_follow_reading_order_and_bounds():
    assert sentences('Bonjour. Où est le dragon ? Il dort… « Silence ! » dit-il') == [
        'Bonjour.', 'Où est le dragon ?', 'Il dort…', '« Silence ! »', 'dit-il']
    long = sentences('mot ' * 400)
    assert all(len(part) <= 600 for part in long) and ' '.join(long) == ('mot ' * 400).strip()
    assert len(sentences('Oui. ' * 200)) == 64 and sentences('   ') == []


def test_private_voice_reaches_only_the_recipient_with_private_audio(live, media):
    event = chat(live, 'Tu sens un regard. Ne te retourne pas.', to=live.alice.id)
    # COM-4: without a declared private audio, the private line stays text only.
    refused = plan(live, event, 'alice')
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'private_audio_required'
    declare(live, 'alice')
    assert plan(live, event, 'alice').json() == {'event_id': event, 'audience': 'private',
        'sentences': ['Tu sens un regard.', 'Ne te retourne pas.']}
    first = audio(live, event, 'alice')
    assert first.status_code == 200 and first.headers['content-type'] == 'audio/wav' and first.content.startswith(b'RIFF')
    assert first.headers['cache-control'] == 'no-store'
    # Nobody else learns anything: other player (even with a private audio), the TV, the GM's own tablet.
    declare(live, 'bob')
    for who, view in (('bob', 'default'), ('alice', 'tv'), ('bob', 'tv'), ('gm', 'default'), ('gm', 'tv')):
        assert plan(live, event, who, view).status_code == 404
        assert audio(live, event, who, view=view).status_code == 404
    assert media == ['Tu sens un regard.']
    # A cached sentence still goes through the checks: withdrawing the declaration closes it.
    declare(live, 'alice', False)
    assert audio(live, event, 'alice').status_code == 403
    assert media == ['Tu sens un regard.']


def test_public_gm_voice_only_on_the_tv(live, media):
    event = chat(live, 'Bienvenue, aventuriers. La nuit tombe.')
    on_tv = plan(live, event, 'alice', 'tv')
    assert on_tv.status_code == 200 and on_tv.json()['audience'] == 'public'
    phone = plan(live, event, 'alice')
    assert phone.status_code == 403 and phone.json()['error']['code'] == 'public_voice_on_tv'
    assert audio(live, event, 'alice', 1, 'tv').status_code == 200 and media == ['La nuit tombe.']
    assert audio(live, event, 'alice', 2, 'tv').status_code == 404
    # A player's own line is never voiced, nor is a player's whisper to the GM.
    for event in (chat(live, 'Je fouille la pièce.', 'alice'), chat(live, 'Psst, MJ.', 'alice', 'gm')):
        assert plan(live, event, 'bob', 'tv').status_code == 404 and plan(live, event, 'gm', 'tv').status_code == 404
    assert plan(live, str(uuid4()), 'alice', 'tv').status_code == 404


def test_paired_tv_voices_public_lines_and_nothing_else(live, media):
    """P-5 : la télé rattachée par son code (identité de télé, plus le compte du MJ) lit toujours le MJ à voix haute."""
    from tests.test_tv_pairing import Tv, attach
    tv = Tv(live)
    assert attach(live, tv.code).status_code == 201
    public = chat(live, 'Bienvenue, aventuriers. La nuit tombe.')
    on_tv = tv.get(f'voice/{public}', params={'view': 'tv'})
    assert on_tv.status_code == 200, on_tv.text
    assert on_tv.json() == {'event_id': public, 'audience': 'public', 'sentences': ['Bienvenue, aventuriers.', 'La nuit tombe.']}
    spoken = live.client.get(path(live, f'voice/{public}/1'), headers=tv.headers(**{'X-Voice-Consent': 'true'}),
                             params={'view': 'tv'})
    live.client.cookies.clear()
    assert spoken.status_code == 200 and spoken.content.startswith(b'RIFF') and media == ['La nuit tombe.']
    # Une ligne privée n'a jamais de voix sur la télé, même déclarée par son destinataire ; la vue normale reste fermée.
    declare(live, 'alice')
    private = chat(live, 'Tu sens un regard.', to=live.alice.id)
    assert tv.get(f'voice/{private}', params={'view': 'tv'}).status_code == 404
    assert tv.get(f'voice/{public}').status_code == 403
    # Elle ne lit que sa session, et n'écrit rien : pas de déclaration d'audio privé.
    other = live.client.get(path(live, f'voice/{public}', live.other_id), headers=tv.headers(), params={'view': 'tv'})
    live.client.cookies.clear()
    assert other.status_code in (403, 404)
    declared = live.client.put(path(live, 'private-audio'), json={'enabled': True},
                               headers=tv.headers(**{'X-CSRF-Token': tv.browser.csrf(tv.cookie)}))
    live.client.cookies.clear()
    assert declared.status_code == 403
    assert live.client.get(path(live, 'private-audio'), headers=auth(live)).json()['subjects'] == [live.alice.id]


def test_consent_session_voice_and_media_outage(live, media):
    event = chat(live, 'Le pont s’effondre.')
    assert audio(live, event, 'alice', view='tv', consent=False).json()['error']['code'] == 'voice_consent_required'
    voice_enabled(live, False)
    disabled = audio(live, event, 'alice', view='tv')
    assert disabled.status_code == 409 and disabled.json()['error']['code'] == 'voice_disabled'
    assert plan(live, event, 'alice', 'tv').status_code == 409
    voice_enabled(live)
    async def down(text, campaign, lang, rid):
        raise TableError(503, code='voice_unavailable')
    live.app.state.voice.synthesize = down
    # The browser answers a 503 with its own voice (VOX-2); the text was already displayed.
    outage = audio(live, event, 'alice', view='tv')
    assert outage.status_code == 503 and outage.json()['error']['code'] == 'voice_unavailable'
    assert 'effondre' not in outage.text
    assert audio(live, str(uuid4()) + 'x', 'alice', view='tv').status_code == 422


def test_media_live_speech_contract_and_failures(monkeypatch):
    """Table → rpg-media: service token for media:generate, one sentence, audio only, any failure is a 503."""
    seen = []
    def hub(request):
        seen.append(('hub', json.loads(request.content)['scopes']))
        return httpx.Response(200, json={'access_token': 'media-token', 'expires_in': 300})
    responses = iter([httpx.Response(200, headers={'content-type': 'audio/wav'}, content=wav()),
        httpx.Response(503, json={'error': {'code': 'service_unavailable'}}),
        httpx.Response(200, headers={'content-type': 'text/html'}, content=b'<html>'),
        httpx.Response(200, headers={'content-type': 'audio/wav'}, content=b'')])
    def media(request):
        seen.append(('media', request.url.path, request.headers['authorization'], json.loads(request.content)))
        return next(responses)
    monkeypatch.setattr('rpg_table.sources.hub_secret', lambda path: 'table-secret')
    settings = Settings(development=True, issuer='urn:rpg:dev:local', jwks_url='http://localhost/jwks')
    sources = Sources(settings, transports={'hub': httpx.MockTransport(hub), 'media': httpx.MockTransport(media)})
    voice = Voice(SimpleNamespace(store=None, hub=None, sources=sources, rooms={}), timeout=2)
    raw, mime = asyncio.run(voice.synthesize('Bonjour.', 'campaign/x', 'fr', str(uuid4())))
    assert mime == 'audio/wav' and raw.startswith(b'RIFF')
    assert seen[0] == ('hub', ['media:generate'])
    assert seen[1][:3] == ('media', '/api/v1/speech/live', 'Bearer media-token')
    assert seen[1][3] == {'campaign_ref': 'campaign/x', 'text': 'Bonjour.', 'lang': 'fr'}
    for _ in range(3):
        with pytest.raises(TableError) as error:
            asyncio.run(voice.synthesize('Bonjour.', 'campaign/x', 'fr', str(uuid4())))
        assert (error.value.status, error.value.code) == (503, 'voice_unavailable')


def test_ai_gm_whispers_through_mcp_and_reads_replies(live, media):
    token = gm_agents_token(live)
    headers = MCP_HEADERS | {'Authorization': 'Bearer ' + token, 'Host': '127.0.0.1'}

    def tool(name, arguments):
        response = live.client.post('/mcp', headers=headers,
            json={'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
        assert response.status_code == 200, response.text
        return response.json()['result']

    alice_ref = character(live, live.alice)
    with ws(live, 'alice') as alice, ws(live, 'bob') as bob, ws(live, 'bob') as tv:
        resume(alice); resume(bob); tv_resume(tv)
        arguments = {'session_id': live.session_id, 'operation_id': str(uuid4()), 'to': alice_ref,
                     'text': 'La statue t’a fait un clin d’œil. Toi seul l’as vu.'}
        sent = tool('send_private_message', arguments)
        assert not sent.get('isError'), sent
        whisper = until_text(alice, arguments['text'])
        assert whisper['to'] == live.alice.id and whisper['actor_sub'].startswith('service/')
        stable = lambda receipt: {k: receipt[k] for k in ('operation_id', 'event_id', 'seq')}
        assert stable(tool('send_private_message', arguments)['structuredContent']) == stable(sent['structuredContent'])
        # COM-6: the player answers privately; the AI GM reads it back.
        alice.send_json(command('chat.send', {'operation_id': str(uuid4()), 'text': 'Je fais semblant de rien.', 'to': 'gm'}))
        until_text(alice, 'Je fais semblant de rien.')
        chat(live, 'Tout le monde voit ça.')
        assert until(bob, 'chat.message')['payload']['text'] == 'Tout le monde voit ça.'
        assert until(tv, 'chat.message')['payload']['text'] == 'Tout le monde voit ça.'
    inbox = tool('list_private_messages', {'session_id': live.session_id})['structuredContent']['items']
    assert [m['payload']['text'] for m in inbox] == [arguments['text'], 'Je fais semblant de rien.']
    later = tool('list_private_messages', {'session_id': live.session_id, 'after_seq': inbox[0]['seq']})['structuredContent']
    assert [m['payload']['text'] for m in later['items']] == ['Je fais semblant de rien.']
    # The AI GM never speaks publicly through chat, never whispers to an unknown character, needs table:write.
    assert tool('send_private_message', arguments | {'operation_id': str(uuid4()), 'to': 'gm'})['isError']
    assert tool('send_private_message', arguments | {'operation_id': str(uuid4()), 'to': 'characters:character/' + str(uuid4())})['isError']
    reader = gm_agents_token(live, ('table:read', 'table:state'))
    denied = live.client.post(path(live, 'chat'), headers={'Authorization': 'Bearer ' + reader},
        json={'operation_id': str(uuid4()), 'text': 'x', 'to': live.alice.id})
    assert denied.status_code == 403
    # Players never read the GM inbox; the whisper is voiced for Alice once she declares an earpiece.
    assert live.client.get(path(live, 'private-messages'), headers=auth(live, 'alice')).status_code == 403
    declare(live, 'alice')
    assert audio(live, inbox[0]['event_id'], 'alice').status_code == 200
    assert audio(live, inbox[0]['event_id'], 'bob').status_code == 404


def test_gm_whispers_by_character_and_sees_declared_audio(live):
    alice_ref = character(live, live.alice)
    event = chat(live, 'Par ton personnage.', to=alice_ref)
    texts = [e['payload'] for e in live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
             if e['type'] == 'chat.message']
    assert texts[-1]['to'] == live.alice.id and event
    assert [e for e in live.client.get(path(live, 'events'), headers=auth(live, 'bob')).json()['items'] if e['type'] == 'chat.message'] == []
    declare(live, 'alice')
    assert live.client.get(path(live, 'private-audio'), headers=auth(live)).json() == {'subjects': [live.alice.id]}
    assert live.client.get(path(live, 'private-audio'), headers=auth(live, 'bob')).status_code == 403
    assert live.client.put(path(live, 'private-audio'), headers=auth(live, 'outsider'), json={'enabled': True}).status_code in (403, 404)
    assert live.client.put(path(live, 'private-audio'), headers=auth(live, 'alice'), json={'enabled': 'yes'}).status_code == 422
