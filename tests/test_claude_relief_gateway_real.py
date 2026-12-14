"""Acceptation YVE-72 de bout en bout : deux Claude MJ (clients MCP de test) → vraie passerelle de rpg-gm-agents → vraie
table → vrai hub. §14 : un MJ assistant joue un PNJ sans jamais narrer à la place du principal ; une coupure simulée du
MJ actif déclenche la relève vers le suivant de l'ordre, annoncée sur la table ; le script local du Claude de relève voit
la table confiée et lance Claude Code avec la consigne, le résumé et l'état courant.
"""
import asyncio
import importlib.util
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from rpg_table import claude_gm, console as console_module
from tests.test_claude_gm import act, action_row, own, table  # noqa: F401 (fixture)
from tests.test_claude_gm_gateway_real import PUBLIC, Tokens
from tests.test_claude_relief import co_gm
from tests.test_console import call, journal, state
from tests.test_gm_views_v12 import MCP_HEADERS
from tests.test_rooms import auth, live, path, resume, until  # noqa: F401 (fixture)
from tests.test_table_modes import ws

gateway_module = pytest.importorskip('rpg_gm_agents.claude_gateway', reason='Sibling rpg-gm-agents required')
from rpg_gm_agents.claude_play import ClaudeTable  # noqa: E402
from rpg_gm_agents.mcp_clients.backend import CallableBackend, parse_call_result  # noqa: E402

GINA, CAROL = 'rpgca_' + 'G' * 43, 'rpgca_' + 'K' * 43
SCRIPT = Path(__import__('rpg_gm_agents').__file__).resolve().parents[1] / 'scripts' / 'claude_releve.py'


class Mcp:
    def __init__(self, client, token):
        self.client, self.token, self.n = client, token, 0

    def post(self, method, params):
        self.n += 1
        response = self.client.post('/claude/mcp', headers={'Accept': 'application/json, text/event-stream',
            'Content-Type': 'application/json', 'Host': 'gm-agents.test', 'Authorization': 'Bearer ' + self.token},
            json={'jsonrpc': '2.0', 'id': self.n, 'method': method, 'params': params})
        assert response.status_code == 200, response.text
        return response.json()

    def call(self, name, **arguments):
        result = self.post('tools/call', {'name': name, 'arguments': arguments})['result']
        return result['isError'], result['structuredContent']

    def ok(self, name, **arguments):
        failed, body = self.call(name, **arguments)
        assert not failed, (name, body)
        return body


@pytest.fixture
def crew(table, monkeypatch):
    live = table
    co_gm(live)
    from mcp.types import CallToolResult
    from starlette.applications import Starlette

    def post(tool, arguments, token):
        response = live.client.post('/mcp', headers=MCP_HEADERS | {'Authorization': 'Bearer ' + token, 'Host': '127.0.0.1'},
            json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': tool, 'arguments': arguments}})
        assert response.status_code == 200, response.text
        return parse_call_result(CallToolResult.model_validate(response.json()['result']))

    async def relay(tool, arguments, token):
        return await asyncio.to_thread(post, tool, arguments, token)

    monkeypatch.setenv('GM_AGENTS_ALLOWED_HOSTS', 'gm-agents.test')
    characters = [own(live, live.alice), own(live, live.bob)]
    grant = {live.campaign.id: {'profile': 'gm', 'names': {'fr': 'Aria'}, 'universe_ref': 'codex:universe/aria',
                                'edition_id': 'dnd5e-srd-5.2.1', 'characters': characters}}
    introspector = gateway_module.StaticIntrospector({
        GINA: {'active': True, 'sub': live.gm.id, 'username': 'gamemaster', 'grant_id': 'claude-grant/g', 'exp': 4102444800,
               'campaigns': grant},
        CAROL: {'active': True, 'sub': live.carol.id, 'username': 'carol', 'grant_id': 'claude-grant/k', 'exp': 4102444800,
                'campaigns': grant}})
    gateway = gateway_module.ClaudeGateway(None, introspector, public_url=PUBLIC, authorization_server='https://hub.test',
                                           play=ClaudeTable(Tokens(live), CallableBackend(relay)))

    @asynccontextmanager
    async def lifespan(app):
        async with gateway.manager.run():
            yield
    app = Starlette(lifespan=lifespan)
    gateway_module.mount(app, gateway)
    with TestClient(app, base_url=PUBLIC) as client:
        yield live, Mcp(client, GINA), Mcp(client, CAROL), gateway


def releve():
    spec = importlib.util.spec_from_file_location('claude_releve', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules['claude_releve'] = module
    spec.loader.exec_module(module)
    return module


def test_an_assistant_plays_an_npc_and_a_cut_hands_the_game_to_the_next_gm_end_to_end(crew):
    live, gina, carol, gateway = crew
    campaign = live.campaign.id
    call(live, 'POST', '/ai/driver', driver='claude', operator=live.gm.id)
    call(live, 'POST', '/ai/assistants', assistants=[live.carol.id])
    call(live, 'PUT', '/relief', order=[{'kind': 'claude', 'subject': live.carol.id}, {'kind': 'ai'},
                                        {'kind': 'human', 'subject': live.gm.id}])
    assert gina.ok('gm_my_tables', campaign_ref=campaign)['tables'][0]['role'] == 'principal'
    assert carol.ok('gm_my_tables', campaign_ref=campaign)['tables'][0]['role'] == 'assistant'
    # Chacun lit sa consigne de démarrage (CM-17).
    for mcp, version in ((gina, 'mj-principal'), (carol, 'mj-assistant')):
        text = mcp.post('resources/read', {'uri': f'rpg://consignes/{version}/fr'})['result']['contents'][0]['text']
        assert 'jamais de dés' in text.lower()

    # §14, critère 6 : l'assistant joue le tavernier sans jamais narrer à la place du principal.
    action = act(live, 'alice', 'Je demande au tavernier ce qu’il sait du phare')
    seen = carol.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=2)
    assert seen['status'] == 'assistant' and [a['action_id'] for a in seen['pending']['actions']] == [action]
    for name, arguments in (('gm_narrate', {'text': '« Le phare ? Maudit. »', 'speaker': 'Tavernier'}),
                            ('gm_request_roll', {'expression': '1d20', 'label': 'Perspicacité', 'secret': True})):
        failed, body = carol.call(name, campaign_ref=campaign, **arguments)
        assert failed and body['error']['code'] == 'claude_assistant_only' and body['error']['hint'], name
    carol.ok('gm_send_note', campaign_ref=campaign, kind='npc', speaker='Tavernier',
             text='« Le phare ? Personne n’y monte plus depuis la tempête. »')
    got = gina.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)
    note = next(e for e in got['events'] if e['type'] == 'gm_note')
    assert note['role'] == 'assistant' and note['speaker'] == 'Tavernier'
    gina.ok('gm_narrate', campaign_ref=campaign, text=note['text'], speaker='Tavernier', in_reply_to=[action])
    narrations = [e for e in live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
                  if e['type'] == 'narration.published']
    assert [(n['payload']['speaker'], n['payload']['operator_sub']) for n in narrations] == [('Tavernier', live.gm.id)]
    assert not [e for e in live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
                if e['type'] == 'ai.note']

    # Le membre de relève a lancé son script : tant qu'il est assistant, il ne lance rien.
    module = releve()
    texts = []

    def post(url, headers, body):
        return carol.client.post('/claude/mcp', headers=headers | {'Host': 'gm-agents.test'}, json=body).json()
    watcher = module.Watcher(module.Gateway(PUBLIC + '/claude/mcp', CAROL, post), campaign,
                             lambda text: texts.append(text) or type('Child', (), {'poll': lambda self: None})(),
                             log=lambda line: None)
    assert watcher.step() is False

    # §14, critère 5 : coupure simulée du principal en plein tour → relève annoncée vers le suivant de l'ordre.
    second = act(live, 'bob', 'Je monte l’escalier du phare')
    gina.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)  # il prend l'action… puis se tait
    vigil = live.app.state.claude
    at = time.time() + claude_gm.SILENCE_S + 1
    with ws(live, 'bob') as bob:
        resume(bob, state(live)['last_seq'])
        assert live.client.portal.call(vigil.check, at) == [live.session_id]
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'announced', 'to': 'claude'}
        live.client.portal.call(vigil.check, at + console_module.RELIEF_GRACE_S + 1)
        assert until(bob, 'ai.handover')['payload'] == {'phase': 'applied', 'to': 'claude'}
    # Le script local du membre de relève, qui surveillait, voit la table confiée et lance Claude Code (simulé ici).
    gateway.play.sessions.clear()  # cache de 10 s de la passerelle : la relève vient d'avoir lieu
    assert watcher.step() is True
    assert 'Vous prenez la relève comme MJ principal' in texts[0] and 'Le phare' in texts[0]
    # Le Claude de relève reprend : l'action en cours lui revient, une seule fois ; l'ancien principal est écarté.
    got = carol.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)
    assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [second]
    failed, body = gina.call('gm_narrate', campaign_ref=campaign, text='Je suis revenu.')
    assert failed and body['error']['code'] in ('claude_not_designated', 'no_table_session')
    carol.ok('gm_narrate', campaign_ref=campaign, text='Les marches grincent sous vos pas.', in_reply_to=[second])
    assert action_row(live, second).status == 'completed'
    kinds = {e['type'] for e in journal(live)['items']}
    assert {'ai.note', 'ai.alert', 'console.relief_announced', 'console.relief_applied'} <= kinds
