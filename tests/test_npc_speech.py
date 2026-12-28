"""Identité des PNJ, lot 5 (CDC « Identité visuelle et sonore des PNJ », S-1 à S-6 ; §13 « tests par rôle »,
« lecture d'une réplique en session ») : un PNJ parle avec son portrait et sa voix, sans jamais bloquer le tour.

Table réelle (vrai hub), codex et rpg-media simulés au contrat de rpg-codex `docs/npc-identity.md` (bloc identité en
vue MJ, fichiers relayés) et de rpg-media (`GET /assets/{id}`, `/file`).
"""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_rooms import auth, live, path  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, post, table  # noqa: F401 - fixture partagée (codex simulé)
from tests.test_voice_private import declare, gm_agents_token, voice_enabled, wav

VOICE = 'media:asset/' + str(uuid4())
LIVE_VOICE = str(uuid4())
OTHER_CAMPAIGN_VOICE = str(uuid4())


def identity(owner, *, speaks=True, portrait=True, voice=True, cry=None, lines=()):
    confirmed = lambda **v: {'asset_ref': 'media:asset/' + str(uuid4()), **v}
    effective = {'portrait': confirmed(prompt='PROMPT_SECRET', from_=owner) if portrait else None,
                 'voice': {'asset_ref': VOICE, 'transcript': 'TRANSCRIPTION_SECRETE', 'from': owner} if voice else None,
                 'cry': confirmed(title={'fr': 'Grognement de sanglier'}, from_=owner) if cry else None}
    return {'owner_id': owner, 'speaks': speaks, 'effective': effective, 'lines': list(lines), 'scenario_lines': [],
            'voice': {'description': 'DESCRIPTION_DE_VOIX_SECRETE', 'candidates': [], 'confirmed': effective['voice']},
            'portrait': {'description': 'DESCRIPTION_PORTRAIT', 'candidates': [], 'confirmed': effective['portrait']}}


class IdentityCodex(FakeCodex):
    """Codex de la table plus le bloc identité, les révélations de la campagne et les fichiers de rpg-media."""

    def __init__(self):
        super().__init__()
        self.entities['npc/ivo'] = {'id': 'npc/ivo', 'type': 'npc', 'name': {'text': 'Ivo'}}
        self.identities = {
            'npc/mara': identity('npc/mara', lines=[
                {'key': 'greeting', 'text': {'fr': 'Bienvenue au port, étrangers.'}, 'asset_ref': 'media:asset/1',
                 'voice_asset_ref': VOICE, 'status': 'ready'},
                {'key': 'threat', 'text': {'fr': 'REPLIQUE_NON_JOUEE'}, 'asset_ref': 'media:asset/2',
                 'voice_asset_ref': VOICE, 'status': 'ready'},
                {'key': 'rumor', 'text': {'fr': 'On dit que le phare est hanté.'}, 'status': 'text_only'},
                # Portrait animé pré-généré (ID-14) : le codex dit `animated` pour le portrait et l'audio actuels.
                {'key': 'farewell', 'text': {'fr': 'Bon vent.'}, 'asset_ref': 'media:asset/3', 'voice_asset_ref': VOICE,
                 'status': 'ready', 'animated': True}]),
            'npc/ivo': identity('npc/ivo', portrait=False, voice=False),
            'monster/boar': identity('monster/boar', speaks=False, voice=False, cry=True),
        }
        self.revealed = ['npc/mara']
        self.down = False
        self.campaign = None
        self.files_version = 1

    def __call__(self, request):
        route = request.url.path
        if route.startswith('/api/v1/assets/'):  # rpg-media
            ident = route.split('/')[4]
            if route.endswith('/file'):
                return httpx.Response(200, content=wav(), headers={'content-type': 'audio/wav'})
            campaign = self.campaign if ident == LIVE_VOICE else 'campaign/other'
            return httpx.Response(200, json={'id': 'asset/' + ident, 'campaign_ref': campaign, 'type': 'voice',
                                             'mime': 'audio/wav', 'url': f'/api/v1/assets/{ident}/file'})
        local = route.removeprefix(self.base)
        if local.startswith('/identities/') or local == '/revelations':
            self.calls.append((request.method, local, dict(request.url.params), None))
            if self.down:
                return httpx.Response(503, json={})
            if local == '/revelations':
                return httpx.Response(200, json={'items': [{'resource_id': ident, 'scope': 'presence'} for ident in self.revealed],
                                                 'total': len(self.revealed)})
            parts = local.split('/')
            owner = parts[2] + '/' + parts[3]
            if len(parts) == 4 and owner in self.identities:
                return httpx.Response(200, json=self.identities[owner])
            if len(parts) == 7 and parts[4] == 'media' and owner in self.identities:
                if parts[6] == 'confirmed' and not self.identities[owner]['effective'][parts[5]]:
                    return httpx.Response(404, json={})  # aucun choix confirmé
                if parts[5] == 'animation':
                    lines = {line['key']: line for line in self.identities[owner]['lines']}
                    if not (lines.get(parts[6]) or {}).get('animated'):
                        return httpx.Response(404, json={})
                    return httpx.Response(200, content=f'animation:{owner}:{parts[6]}'.encode(), headers={'content-type': 'video/webm'})
                mime = 'image/png' if parts[5] == 'portrait' else 'audio/mpeg'
                version = f':v{self.files_version}' if self.files_version > 1 else ''
                return httpx.Response(200, content=f'{parts[5]}:{owner}:{parts[6]}{version}'.encode(), headers={'content-type': mime})
            return httpx.Response(404, json={})
        return super().__call__(request)


@pytest.fixture
def npc(table):
    codex = IdentityCodex()
    codex.campaign = table.live.campaign.id
    table.scenes.sources.transport = httpx.MockTransport(codex)
    table.codex = codex
    voice_enabled(table.live)
    return table


def say(live, body, who='gm', token=None):
    headers = {'Authorization': 'Bearer ' + token} if token else auth(live, who)
    return live.client.post(path(live, 'npc/say'), headers=headers, json={'operation_id': str(uuid4())} | body)


def events(live, who='alice'):
    return live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, who)).json()['items']


def heard(live, event, who='alice', view='tv'):
    return live.client.get(path(live, f'npc/{event}/audio'), headers=auth(live, who) | {'X-Voice-Consent': 'true'},
                           params={'view': view})


def portrait(live, event, who='alice', view='default'):
    return live.client.get(path(live, f'npc/{event}/portrait'), headers=auth(live, who), params={'view': view})


def test_a_signature_line_plays_its_recorded_audio_with_the_npc_portrait_and_leaks_nothing(npc):
    live = npc.live
    said = say(live, {'npc_id': 'npc/mara', 'key': 'greeting'})
    assert said.status_code == 200, said.text
    receipt = said.json()
    assert receipt['voice'] == 'line' and receipt['wait_ms'] == 0 and not receipt['private']
    line = next(e for e in events(live) if e['event_id'] == receipt['event_id'])
    assert line['type'] == 'narration.published' and line['payload']['speaker'] == 'Mara'
    assert line['payload']['text'] == 'Bienvenue au port, étrangers.'
    assert line['payload']['npc'] == {'id': 'npc/mara', 'portrait': True, 'voice': 'line'}
    # S-2 : l'audio pré-généré, relayé du codex, est lu sur la TV, sans synthèse
    played = heard(live, receipt['event_id'])
    assert played.status_code == 200 and played.content == b'line:npc/mara:greeting'
    assert heard(live, receipt['event_id'], view='default').status_code == 403  # voix publique : la TV seulement
    assert portrait(live, receipt['event_id']).content == b'portrait:npc/mara:confirmed'
    # §13 tests par rôle : rien du bloc identité « MJ seul » ne sort vers un joueur
    seen = json.dumps(events(live)) + json.dumps(receipt)
    for secret in ('PROMPT_SECRET', 'DESCRIPTION_DE_VOIX_SECRETE', 'TRANSCRIPTION_SECRETE', 'REPLIQUE_NON_JOUEE', VOICE):
        assert secret not in seen
    assert say(live, {'npc_id': 'npc/mara', 'key': 'greeting'}, who='alice').status_code == 403
    assert say(live, {'npc_id': 'npc/mara', 'key': 'unknown'}).status_code == 404
    # même opération rejouée : même reçu, rien de diffusé deux fois
    body = {'operation_id': str(uuid4()), 'npc_id': 'npc/mara', 'key': 'greeting'}
    first = live.client.post(path(live, 'npc/say'), headers=auth(live), json=body).json()
    count = len(events(live))
    assert live.client.post(path(live, 'npc/say'), headers=auth(live), json=body).json() == first
    assert len(events(live)) == count


def animation(live, event, who='alice', view='tv'):
    return live.client.get(path(live, f'npc/{event}/animation'), headers=auth(live, who), params={'view': view})


def test_a_pre_generated_line_plays_its_animated_portrait_and_an_improvised_line_keeps_the_still_one(npc):
    """ID-14, §13 : une réplique pré-générée joue son portrait animé, une réplique improvisée garde le portrait fixe."""
    live, codex = npc.live, npc.codex
    said = say(live, {'npc_id': 'npc/mara', 'key': 'farewell'}).json()
    payload = next(e for e in events(live) if e['event_id'] == said['event_id'])['payload']
    assert payload['npc'] == {'id': 'npc/mara', 'portrait': True, 'voice': 'line', 'animated': True}
    video = animation(live, said['event_id'])
    assert video.status_code == 200 and video.headers['content-type'] == 'video/webm'
    assert video.content == b'animation:npc/mara:farewell'
    assert ('GET', '/identities/npc/mara/media/animation/farewell') in [call[:2] for call in codex.calls]
    # Réplique pré-générée sans animation (pas encore faite) : portrait fixe.
    plain = say(live, {'npc_id': 'npc/mara', 'key': 'greeting'}).json()
    assert 'animated' not in next(e for e in events(live) if e['event_id'] == plain['event_id'])['payload']['npc']
    assert animation(live, plain['event_id']).status_code == 404
    # Réplique improvisée : jamais animée, même dite par le MJ IA avec la voix du PNJ.
    improvised = say(live, {'npc_id': 'npc/mara', 'text': 'Je ne vous connais pas.'}, token=gm_agents_token(live)).json()
    assert improvised['voice'] == 'live'
    assert 'animated' not in next(e for e in events(live) if e['event_id'] == improvised['event_id'])['payload']['npc']
    assert animation(live, improvised['event_id']).status_code == 404
    # Présence non révélée : ni portrait ni animation pour la salle (ID-2).
    codex.revealed = []
    live.app.state.rooms.npc_voices.cache.clear()
    hidden = say(live, {'npc_id': 'npc/mara', 'key': 'farewell'}).json()
    assert next(e for e in events(live) if e['event_id'] == hidden['event_id'])['payload']['npc'] == {
        'id': 'npc/mara', 'portrait': False, 'voice': 'line'}
    assert animation(live, hidden['event_id']).status_code == 404


def test_portraits_follow_the_campaign_revelation_and_types_never_show_to_players(npc):
    live, codex = npc.live, npc.codex
    ivo = say(live, {'npc_id': 'npc/ivo', 'text': 'Le phare ? Personne n’y va plus.'}).json()
    assert ivo['voice'] == 'narrator'  # ni voix ni portrait confirmés : texte et voix du narrateur (S-4)
    assert portrait(live, ivo['event_id']).status_code == 404 and portrait(live, ivo['event_id'], 'gm').status_code == 404
    codex.revealed = []
    npc.live.app.state.rooms.npc_voices.cache.clear()
    hidden = say(live, {'npc_id': 'npc/mara', 'text': 'Je ne vous connais pas.'}).json()
    assert next(e for e in events(live) if e['event_id'] == hidden['event_id'])['payload']['npc']['portrait'] is False
    assert portrait(live, hidden['event_id']).status_code == 404  # présence non révélée : pas de portrait (ID-2)
    assert portrait(live, hidden['event_id'], 'gm').status_code == 200  # le MJ le voit toujours
    assert portrait(live, hidden['event_id'], 'gm', view='tv').status_code == 404


def test_a_mute_creature_plays_its_cry(npc):
    live = npc.live
    boar = say(live, {'npc_id': 'monster/boar'})
    assert boar.status_code == 200, boar.text
    event = next(e for e in events(live) if e['event_id'] == boar.json()['event_id'])
    assert event['payload']['text'] == 'Grognement de sanglier' and event['payload']['npc']['voice'] == 'cry'
    assert event['payload']['npc']['portrait'] is False  # un type de créature ne se révèle pas
    assert heard(live, boar.json()['event_id']).content == b'cry:monster/boar:confirmed'
    # même une réplique écrite pour lui reste un cri
    assert say(live, {'npc_id': 'monster/boar', 'text': 'Le sanglier gratte le sol.'}).json()['voice'] == 'cry'


def test_an_improvised_line_waits_briefly_for_its_cloned_voice_then_falls_back(npc, monkeypatch):
    live = npc.live
    monkeypatch.setenv('TABLE_NPC_VOICE_WAIT', '5')
    token = gm_agents_token(live)
    said = say(live, {'npc_id': 'npc/mara', 'text': 'Vous cherchez un passeur ?'}, token=token)
    assert said.status_code == 200, said.text
    receipt = said.json()
    assert receipt['voice'] == 'live' and 0 < receipt['wait_ms'] <= 5000 and receipt['text'] == 'Vous cherchez un passeur ?'
    event = next(e for e in events(live) if e['event_id'] == receipt['event_id'])
    assert event['payload']['npc'] == {'id': 'npc/mara', 'portrait': True, 'voice': 'live', 'wait_ms': 5000}
    attach = lambda ident, who_token=token: live.client.post(
        path(live, f'npc/{receipt["event_id"]}/voice'), headers={'Authorization': 'Bearer ' + who_token},
        json={'operation_id': str(uuid4()), 'asset_ref': 'media:asset/' + ident})
    assert attach(OTHER_CAMPAIGN_VOICE).status_code == 422  # jamais la voix d'une autre campagne
    assert attach(LIVE_VOICE, live.tokens['alice']).status_code == 403
    attached = attach(LIVE_VOICE)
    assert attached.status_code == 200 and attached.json()['in_time'] is True
    assert attach(OTHER_CAMPAIGN_VOICE).status_code in (409, 422)
    played = heard(live, receipt['event_id'])
    assert played.status_code == 200 and played.content == wav()
    # S-4 : sans voix à temps, 404, et la voix du narrateur lit la même réplique
    monkeypatch.setenv('TABLE_NPC_VOICE_WAIT', '0.2')
    late = say(live, {'npc_id': 'npc/mara', 'text': 'Trop tard pour reculer.'}, token=token).json()
    assert heard(live, late['event_id']).status_code == 404
    narrator = live.client.get(path(live, f'voice/{late["event_id"]}'), headers=auth(live, 'alice'), params={'view': 'tv'})
    assert narrator.status_code == 200 and narrator.json()['sentences'] == ['Trop tard pour reculer.']
    # mot pour mot une réplique fétiche prête : son audio enregistré, sans attente
    assert say(live, {'npc_id': 'npc/mara', 'text': 'Bienvenue au port, étrangers.'}, token=token).json()['voice'] == 'line'
    rumor = say(live, {'npc_id': 'npc/mara', 'key': 'rumor'}, token=token).json()
    assert rumor['voice'] == 'live' and rumor['text'] == 'On dit que le phare est hanté.'  # pas encore enregistrée : clonage


def test_a_private_npc_line_is_heard_only_by_its_recipient(npc):
    live = npc.live
    declare(live, 'alice')
    declare(live, 'bob')
    said = say(live, {'npc_id': 'npc/mara', 'key': 'greeting', 'to': live.alice.id})
    assert said.status_code == 200, said.text
    receipt = said.json()
    assert receipt['private'] and receipt['voice'] == 'line'
    mine = next(e for e in events(live, 'alice') if e['event_id'] == receipt['event_id'])
    assert mine['type'] == 'chat.message' and mine['payload']['to'] == live.alice.id
    assert mine['payload']['text'] == 'Mara : « Bienvenue au port, étrangers. »'
    assert receipt['event_id'] not in {e['event_id'] for e in events(live, 'bob')}
    assert heard(live, receipt['event_id'], view='default').content == b'line:npc/mara:greeting'
    assert heard(live, receipt['event_id'], 'bob', view='default').status_code == 404
    assert heard(live, receipt['event_id'], view='tv').status_code == 404  # jamais sur la TV
    assert heard(live, receipt['event_id'], 'gm', view='default').status_code == 404
    assert portrait(live, receipt['event_id'], 'bob').status_code == 404
    assert portrait(live, receipt['event_id']).status_code == 200


def test_a_prepared_scenario_line_shows_its_npc_portrait_and_an_unavailable_codex_never_blocks(npc):
    live, codex = npc.live, npc.codex
    assert post(live, '/dock/launch').status_code == 200
    played = post(live, '/play', {'element_id': 'prepared/dock-line'})
    assert played.status_code == 200, played.text
    line = next(e for e in events(live) if e['event_id'] == played.json()['event_ids'][0])
    assert line['payload']['npc'] == {'id': 'npc/mara', 'portrait': True, 'voice': 'scenario'}
    assert portrait(live, line['event_id']).status_code == 200
    codex.down = True
    live.app.state.rooms.npc_voices.cache.clear()
    said = say(live, {'npc_id': 'npc/mara', 'text': 'La brume se lève.'})
    assert said.status_code == 200 and said.json()['voice'] == 'narrator'  # S-4 : texte, voix du narrateur


def test_the_human_gm_lists_signature_lines_and_makes_the_npc_speak(npc):
    live = npc.live
    listed = live.client.get(path(live, 'npc/lines'), headers=auth(live), params={'npc_id': 'npc/mara'})
    assert listed.status_code == 200, listed.text
    assert listed.json()['lines'][0] == {'key': 'greeting', 'text': 'Bienvenue au port, étrangers.', 'ready': True}
    assert listed.json()['voice'] is True and listed.json()['speaks'] is True
    assert live.client.get(path(live, 'npc/lines'), headers=auth(live, 'alice'), params={'npc_id': 'npc/mara'}).status_code == 403
    assert live.client.get(path(live, 'npc/lines'), headers=auth(live), params={'npc_id': 'mara'}).status_code == 422
    # Un MJ humain qui improvise : pas de clonage à attendre, voix du narrateur tout de suite (S-4)
    assert say(live, {'npc_id': 'npc/mara', 'text': 'Asseyez-vous donc.'}).json() == {
        'operation_id': ANY, 'event_id': ANY, 'voice': 'narrator', 'wait_ms': 0, 'private': False}
    # Une réplique ajoutée en direct (PS-12) montre aussi le portrait du PNJ
    assert post(live, '/dock/launch').status_code == 200
    added = post(live, '/live', {'kind': 'npc_line', 'npc_id': 'npc/mara', 'text': 'Pas un pas de plus.'})
    assert added.status_code == 200, added.text
    line = [e for e in events(live) if e['type'] == 'narration.published'][-1]
    assert line['payload']['npc'] == {'id': 'npc/mara', 'portrait': True, 'voice': 'narrator'}
    assert portrait(live, line['event_id']).status_code == 200


class _Any:
    def __eq__(self, other):
        return True


ANY = _Any()


def test_a_re_recorded_line_never_replays_the_old_file_and_a_codex_blip_is_not_remembered(npc):
    live, codex = npc.live, npc.codex
    first = say(live, {'npc_id': 'npc/mara', 'key': 'greeting'}).json()
    assert heard(live, first['event_id']).content == b'line:npc/mara:greeting'
    codex.down = True
    voices = live.app.state.rooms.npc_voices
    voices.cache.clear()
    assert say(live, {'npc_id': 'npc/mara', 'text': 'Un instant.'}).json()['voice'] == 'narrator'
    codex.down = False  # le codex revient : la réplique suivante retrouve la voix du PNJ, sans attendre 60 s
    # nouvelle voix confirmée, répliques réenregistrées : nouvel asset, nouveau fichier
    line = codex.identities['npc/mara']['lines'][0]
    line['asset_ref'] = 'media:asset/3'
    codex.files_version = 2
    second = say(live, {'npc_id': 'npc/mara', 'key': 'greeting'}).json()
    assert second['voice'] == 'line'
    assert heard(live, second['event_id']).content == b'line:npc/mara:greeting:v2'
    assert heard(live, first['event_id']).content == b'line:npc/mara:greeting'  # la réplique d'avant garde son fichier
