"""Accès rapide aux tables, lot 6 (ART-16) : panneau « À venir » du MJ. Les éléments préparés de la scène en cours et de ses
suites sont validés ou corrigés avant d'apparaître ; sans validation ils apparaissent tels que préparés ; les propositions
du MJ IA y passent quand un MJ humain est présent ; le panneau n'est jamais transmis à un joueur (test par rôle)."""
import json
from uuid import uuid4

import httpx
import pytest

from tests.test_agents import bridge  # noqa: F401 - fixture partagée (file des tours)
from tests.test_rooms import auth, live, path  # noqa: F401 - fixture partagée (vrai hub)
from tests.test_scenes import FakeCodex, post, table  # noqa: F401 - fixture partagée (codex simulé)

NEXT_LINE = 'prepared/cliff-line'


@pytest.fixture
def upcoming(table, monkeypatch):
    """Le codex simulé du lot 4 + la suite de la scène (« cliff ») et les routes du lot 5 (« upcoming ») et de la correction."""
    codex = table.codex
    codex.elements += [
        {'id': NEXT_LINE, 'owner_id': 'scene/cliff', 'kind': 'npc_line', 'key': 'npc/mara#1', 'npc_id': 'npc/mara',
         'text': {'fr': 'Mara guette sur la falaise.'}, 'media': None, 'status': 'ready', 'revision': 3, 'corrected': False},
        {'id': 'prepared/cliff-map', 'owner_id': 'scene/cliff', 'kind': 'image', 'key': 'encounter/gulls',
         'text': None, 'media': {'assets': ['media:asset/' + str(uuid4())]}, 'status': 'ready', 'revision': 1, 'corrected': False}]
    codex.entities['scene/cliff'] = {'id': 'scene/cliff', 'type': 'scene', 'name': {'text': 'La falaise'}, 'data': {}}
    codex.down = False
    handle = FakeCodex.__call__

    def route(self, request):
        url = request.url.path.removeprefix(self.base)
        if request.method == 'GET' and url == '/upcoming':
            self.calls.append(('GET', url, dict(request.url.params), None))
            if getattr(self, 'down', False):
                return httpx.Response(503, json={})
            scenes = []
            follows = {'scene/dock': ('scene/dock', 'scene/cliff'), 'scene/cliff': ('scene/cliff',)}
            for distance, scene in enumerate(follows.get(request.url.params['scene_id'], ())):
                scenes.append({'id': scene, 'distance': distance, 'secret': distance > 0, 'prepared': [
                    {'id': e['id'], 'kind': e['kind'], 'key': e['key'], 'npc_id': e.get('npc_id'), 'status': e['status'],
                     'ready': e.get('ready', True), 'media': (e.get('media') or {}).get('assets', []), 'corrected': bool(e.get('corrected')),
                     'improvised': False} for e in self.elements if e['owner_id'] == scene]})
            return httpx.Response(200, json={'universe_id': 'aria', 'scene_id': request.url.params['scene_id'], 'depth': 1,
                                             'scenes': scenes})
        if url.startswith('/prepared/') and '/media/' not in url and request.method in ('GET', 'PATCH'):
            element = next((e for e in self.elements if e['id'] == url.removeprefix('')[1:]), None)
            if element is None:
                return httpx.Response(404, json={})
            if request.method == 'PATCH':
                body = json.loads(request.content)
                self.calls.append(('PATCH', url, dict(request.url.params), body))
                if getattr(self, 'stale', False) or body['expected_revision'] != element.get('revision', 1):
                    return httpx.Response(409, json={})
                element['text'] = body['text']
                element['corrected'] = True
                element['revision'] = element.get('revision', 1) + 1
            return httpx.Response(200, json=element | {'revision': element.get('revision', 1)})
        return handle(self, request)
    monkeypatch.setattr(FakeCodex, '__call__', route)
    assert post(table.live, '/dock/launch').status_code == 200
    return table


def listing(live, who='gm'):
    return live.client.get(path(live, 'scenes/upcoming'), headers=auth(live, who))


def act(live, action, body, who='gm'):
    return live.client.post(path(live, f'scenes/upcoming/{action}'), headers=auth(live, who),
                            json={'operation_id': str(uuid4())} | body)


def item(live, ident, who='gm'):
    return next(i for i in listing(live, who).json()['items'] if i['id'] == ident)


def test_the_gm_sees_what_is_prepared_for_the_current_scene_and_its_next_ones_untouched_until_it_appears(upcoming):
    live = upcoming.live
    body = listing(live).json()
    assert body['scene_id'] == 'scene/dock' and not body['unavailable']
    assert {i['scene_id'] for i in body['items']} == {'scene/dock', 'scene/cliff'}
    line = item(live, NEXT_LINE)
    assert line['status'] == 'prepared' and line['text'] == 'Mara guette sur la falaise.' and line['scene_title'] == 'La falaise'
    assert line['can_correct'] and not item(live, 'prepared/cliff-map')['can_correct']  # une carte ne se corrige pas ici
    assert not any(i['kind'] == 'waiting_text' for i in body['items'])
    # Sans validation, l'élément apparaît tel que préparé.
    assert post(live, '/play', {'element_id': 'prepared/dock-line'}).status_code == 200
    assert item(live, 'prepared/dock-line')['status'] == 'appeared'
    codex_reads = [c for c in upcoming.codex.calls if c[1] == '/upcoming']
    assert codex_reads[0][2]['scene_id'] == 'scene/dock' and codex_reads[0][2]['depth'] == '1'


def test_a_validated_element_is_marked_and_a_corrected_one_appears_corrected(upcoming):
    live, codex = upcoming.live, upcoming.codex
    listing(live)  # le panneau liste avant que le MJ agisse : seuls les éléments vus se valident
    assert act(live, 'validate', {'element_id': 'prepared/dock-line'}).status_code == 200
    assert item(live, 'prepared/dock-line')['status'] == 'validated'
    # Le MJ corrige la réplique de la scène en cours : le codex reçoit la correction (révision attendue), pas un jeu de dés.
    done = act(live, 'correct', {'element_id': 'prepared/dock-line', 'text': 'Mara souffle : « Ne bougez plus. »', 'lang': 'fr'})
    assert done.status_code == 200, done.text
    patch = next(c for c in codex.calls if c[0] == 'PATCH')
    assert patch[1] == '/prepared/dock-line' and patch[3]['expected_revision'] == 1
    assert patch[3]['text'] == {'fr': 'Mara souffle : « Ne bougez plus. »'}
    corrected = item(live, 'prepared/dock-line')
    assert corrected['status'] == 'corrected' and corrected['text'] == 'Mara souffle : « Ne bougez plus. »'
    # Il apparaît corrigé, puis passe « apparu ».
    assert post(live, '/play', {'element_id': 'prepared/dock-line'}).status_code == 200
    stage = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    lines = [e['payload']['text'] for e in stage if e['type'] == 'narration.published']
    assert lines[-1] == 'Mara souffle : « Ne bougez plus. »'
    assert item(live, 'prepared/dock-line')['status'] == 'appeared'


def test_a_corrected_narration_without_voice_is_ready_and_read_live_at_launch(upcoming):
    """YVE-516 : le codex dit prête une narration corrigée sans voix enregistrée (la voix ne disait plus ce texte) ; le
    panneau la montre prête, et le lancement de la scène la publie sans voix enregistrée : les écrans la lisent en direct.
    Une réplique non corrigée dont la voix n'est pas encore là reste « non prête »."""
    live, codex = upcoming.live, upcoming.codex
    codex.elements.append({'id': 'prepared/cliff-narration', 'owner_id': 'scene/cliff', 'kind': 'narration', 'key': 'main',
                           'text': {'fr': 'Le vent tourne. (Corrigé à la table.)'}, 'media': None, 'status': 'ready',
                           'revision': 2, 'corrected': True, 'ready': True})
    next(e for e in codex.elements if e['id'] == 'prepared/dock-line')['ready'] = False
    narration = item(live, 'prepared/cliff-narration')
    assert narration['ready'] and narration['status'] == 'corrected' and narration['media'] == 0
    assert item(live, 'prepared/dock-line')['ready'] is False
    assert post(live, '/cliff/launch').status_code == 200
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    [read] = [e['payload'] for e in events if e['type'] == 'narration.published'
              and e['payload']['prepared']['element_id'] == 'prepared/cliff-narration']
    assert read['text'] == 'Le vent tourne. (Corrigé à la table.)' and read['prepared']['voice'] is None


def test_an_unknown_or_uncorrectable_element_is_refused_and_a_stale_correction_does_not_block_the_table(upcoming):
    live = upcoming.live
    assert act(live, 'validate', {'element_id': 'prepared/ghost'}).status_code == 404
    assert act(live, 'correct', {'element_id': 'prepared/ghost', 'text': 'x', 'lang': 'fr'}).status_code == 404
    listing(live)
    assert act(live, 'correct', {'element_id': 'prepared/cliff-map', 'text': 'x', 'lang': 'fr'}).status_code == 422
    upcoming.codex.stale = True  # corrigé ailleurs (Studio) entre la lecture et l'écriture
    assert act(live, 'correct', {'element_id': NEXT_LINE, 'text': 'Autre', 'lang': 'fr'}).status_code in (409, 503)
    assert listing(live).status_code == 200


def test_elements_not_played_when_the_group_moves_on_become_unused_and_stay_in_the_list(upcoming):
    live = upcoming.live
    listing(live)  # le panneau a vu le quai : ce qui n'y sera pas joué devient « non utilisé » au départ
    assert post(live, '/cliff/launch').status_code == 200
    body = listing(live).json()
    assert body['scene_id'] == 'scene/cliff'
    assert not any(i['scene_id'] == 'scene/dock' for i in body['items'])
    unused = {h['id']: h['status'] for h in body['history']}
    assert unused.get('prepared/dock-line') == 'unused'
    assert act(live, 'validate', {'element_id': 'prepared/dock-line'}).status_code == 404
    assert act(live, 'correct', {'element_id': 'prepared/dock-line', 'text': 'x', 'lang': 'fr'}).status_code == 404


def test_what_was_played_before_the_group_moves_on_is_not_marked_unused(upcoming):
    live = upcoming.live
    listing(live)
    assert post(live, '/play', {'element_id': 'prepared/dock-line'}).status_code == 200
    assert post(live, '/cliff/launch').status_code == 200
    assert 'prepared/dock-line' not in {h['id'] for h in listing(live).json()['history']}


def test_the_panel_is_never_sent_to_a_player(upcoming):
    live = upcoming.live
    secret = 'Mara guette sur la falaise.'
    for who in ('alice', 'bob'):
        assert listing(live, who).status_code == 403
        assert act(live, 'validate', {'element_id': NEXT_LINE}, who).status_code == 403
        assert act(live, 'correct', {'element_id': NEXT_LINE, 'text': 'x', 'lang': 'fr'}, who).status_code == 403
        assert act(live, 'propose', {'element_id': NEXT_LINE, 'note': 'x'}, who).status_code == 403
    listing(live)
    assert act(live, 'validate', {'element_id': NEXT_LINE}).status_code == 200
    assert act(live, 'correct', {'element_id': NEXT_LINE, 'text': 'CORRECTION_SECRETE', 'lang': 'fr'}).status_code == 200
    events = live.client.get(path(live, 'events') + '?limit=200', headers=auth(live, 'alice')).json()['items']
    text = json.dumps(events) + json.dumps(live.client.get(path(live, 'scenes/stage'), headers=auth(live, 'alice')).json())
    assert 'upcoming' not in text and secret not in text and 'CORRECTION_SECRETE' not in text
    assert live.client.get(path(live, 'scenes/files/cliff-map/0'), headers=auth(live, 'alice')).status_code == 404


def test_the_ai_gm_proposes_through_the_panel_when_a_human_gm_is_present(upcoming):
    from tests.test_voice_private import gm_agents_token
    live = upcoming.live
    live.tokens['ai'] = gm_agents_token(live)
    sent = act(live, 'propose', {'element_id': NEXT_LINE, 'note': 'Mara pourrait parler dès l’arrivée'}, 'ai')
    assert sent.status_code == 200, sent.text
    proposed = item(live, NEXT_LINE)
    assert proposed['proposed_by'] == 'ai_gm' and proposed['note'] == 'Mara pourrait parler dès l’arrivée'
    assert proposed['status'] == 'prepared'  # une proposition ne vaut pas validation
    assert act(live, 'propose', {'element_id': NEXT_LINE, 'note': 'x'}).status_code == 403  # le MJ humain valide, il ne propose pas
    assert act(live, 'validate', {'element_id': NEXT_LINE}).status_code == 200
    assert item(live, NEXT_LINE)['status'] == 'validated' and item(live, NEXT_LINE)['proposed_by'] == 'ai_gm'


def test_the_ai_gm_cannot_propose_when_it_leads_the_table_itself(upcoming):
    from tests.test_voice_private import gm_agents_token
    from rpg_hub.core.campaigns import Campaign
    from sqlmodel import Session
    live = upcoming.live
    with Session(live.accounts.engine) as db:
        campaign = db.get(Campaign, live.campaign.id)
        campaign.gm_type = 'ai'
        db.add(campaign)
        db.commit()
    live.tokens['ai'] = gm_agents_token(live)
    refused = act(live, 'propose', {'element_id': NEXT_LINE, 'note': 'x'}, 'ai')
    assert refused.status_code == 409 and 'no_human_gm' in refused.text
    assert item(live, NEXT_LINE).get('proposed_by') is None


def test_a_codex_outage_never_blocks_the_table(upcoming):
    live = upcoming.live
    upcoming.codex.down = True
    body = listing(live)
    assert body.status_code == 200 and body.json()['unavailable'] and body.json()['items'] == []
    assert post(live, '/play', {'element_id': 'prepared/dock-line'}).status_code == 200


def test_the_ai_gm_proposes_through_mcp_and_a_player_cannot(upcoming):
    from tests.test_gm_views_v12 import tool
    from tests.test_voice_private import gm_agents_token
    live = upcoming.live
    live.tokens['ai'] = gm_agents_token(live)
    args = {'session_id': live.session_id, 'operation_id': str(uuid4()), 'element_id': NEXT_LINE, 'note': 'à jouer en premier'}
    sent = tool(live, 'ai', 'propose_upcoming_element', args)
    assert not sent.get('isError'), sent
    assert item(live, NEXT_LINE)['proposed_by'] == 'ai_gm'
    assert tool(live, 'alice', 'propose_upcoming_element', args | {'operation_id': str(uuid4())})['isError']
