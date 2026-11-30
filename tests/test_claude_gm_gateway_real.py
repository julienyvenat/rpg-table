"""Acceptation YVE-71 de bout en bout : client MCP de test → vraie passerelle « Claude comme MJ » de rpg-gm-agents
(/claude/mcp) → vraie table (MCP, jeton de service gm-agents émis par le vrai hub) → vrai hub (appartenance du membre).

Le client MCP joue le Claude du MJ : il enchaîne trois tours action → jet → narration par l'outil d'attente ; l'hôte voit
chaque action, suspend et reprend la main ; une coupure en plein tour alerte l'hôte et rien n'est appliqué deux fois.
"""
import asyncio
import time
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from tests.test_claude_gm import action_row, act, own, player_roll, table  # noqa: F401 (fixture)
from tests.test_console import call, journal, state
from tests.test_gm_views_v12 import MCP_HEADERS
from tests.test_rooms import auth, live, path  # noqa: F401 (fixture)

gateway_module = pytest.importorskip('rpg_gm_agents.claude_gateway', reason='Sibling rpg-gm-agents required')
from rpg_gm_agents.claude_play import ClaudeTable  # noqa: E402
from rpg_gm_agents.mcp_clients.backend import CallableBackend, parse_call_result  # noqa: E402

PUBLIC = 'https://gm-agents.test'
CLAUDE = 'rpgca_' + 'C' * 43


class Tokens:
    """Jeton de service de gm-agents pour rpg-table, émis par le vrai hub (MJ de la campagne)."""
    def __init__(self, live):
        self.live = live

    async def token(self, audience, scopes, *, view='gm'):
        assert audience == 'rpg-table' and view == 'gm'
        return self.live.tokens['ai']


@pytest.fixture
def claude(table, monkeypatch):
    live = table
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
    introspector = gateway_module.StaticIntrospector({CLAUDE: {
        'active': True, 'sub': live.gm.id, 'username': 'gamemaster', 'grant_id': 'claude-grant/e2e', 'exp': 4102444800,
        'campaigns': {live.campaign.id: {'profile': 'gm', 'names': {'fr': 'Aria'}, 'universe_ref': 'codex:universe/aria',
                                         'edition_id': 'dnd5e-srd-5.2.1', 'characters': characters}}}})
    gateway = gateway_module.ClaudeGateway(None, introspector, public_url=PUBLIC, authorization_server='https://hub.test',
                                           play=ClaudeTable(Tokens(live), CallableBackend(relay)))

    @asynccontextmanager
    async def lifespan(app):
        async with gateway.manager.run():
            yield
    app = Starlette(lifespan=lifespan)
    gateway_module.mount(app, gateway)
    with TestClient(app, base_url=PUBLIC) as client:
        yield live, Mcp(client)


class Mcp:
    """Client MCP de test : ce que l'application Claude envoie au connecteur."""
    def __init__(self, client):
        self.client, self.n = client, 0

    def call(self, name, **arguments):
        self.n += 1
        response = self.client.post('/claude/mcp', headers={'Accept': 'application/json, text/event-stream',
            'Content-Type': 'application/json', 'Host': 'gm-agents.test', 'Authorization': 'Bearer ' + CLAUDE},
            json={'jsonrpc': '2.0', 'id': self.n, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}})
        assert response.status_code == 200, response.text
        result = response.json()['result']
        return result['isError'], result['structuredContent']

    def ok(self, name, **arguments):
        failed, body = self.call(name, **arguments)
        assert not failed, (name, body)
        return body


def test_three_turns_supervision_and_a_cut_mid_turn_end_to_end(claude):
    live, mcp = claude
    campaign = live.campaign.id
    # Sans désignation par l'hôte, le Claude du MJ ne mène rien.
    failed, body = mcp.call('gm_wait_for_event', campaign_ref=campaign, timeout_s=1)
    assert failed and body['error']['code'] == 'no_table_session' and body['error']['hint']
    call(live, 'POST', '/ai/driver', driver='claude', operator=live.gm.id)
    assert mcp.ok('gm_current_state', campaign_ref=campaign)['status'] == 'active'

    # Trois tours enchaînés : action du joueur → jet demandé → narration, par l'outil d'attente (§13 « Boucle »).
    for turn in range(3):
        action = act(live, 'alice', f'Tour {turn} : je cherche un passage secret')
        got = mcp.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)
        assert [e['action_id'] for e in got['events'] if e['type'] == 'player_action'] == [action]
        requested = mcp.ok('gm_request_roll', campaign_ref=campaign, character_ref=own(live, live.alice),
                           expression='1d20+2', label='Investigation', difficulty=13, reason=f'Passage {turn}')
        roll = requested['hidden_roll']['hidden_roll_id']
        player_roll(live, roll)
        got = mcp.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)
        done = next(e for e in got['events'] if e['type'] == 'roll_completed')
        assert done['hidden_roll_id'] == roll and done['outcome'] in ('success', 'failure')
        # CM-8 : citer la difficulté est refusé, avec la consigne ; Claude reformule.
        failed, body = mcp.call('gm_narrate', campaign_ref=campaign, text='Il fallait un DD 13.', in_reply_to=[action],
                                resolves=[roll])
        assert failed and body['error']['code'] == 'hidden_difficulty_cited' and 'difficulté' in body['error']['hint']
        mcp.ok('gm_narrate', campaign_ref=campaign, text=f'Tour {turn} : un déclic, la bibliothèque pivote.',
               in_reply_to=[action], resolves=[roll])
        assert action_row(live, action).status == 'completed'
    events = live.client.get(path(live, 'events'), headers=auth(live, 'alice')).json()['items']
    assert sum(e['type'] == 'narration.published' for e in events) == 3
    assert not [e for e in events if 'DD 13' in str(e)]
    assert mcp.ok('gm_set_mode', campaign_ref=campaign, mode='exploration')['applied'] is True
    assert state(live, 'alice')['mode'] == 'exploration'

    # L'hôte voit chaque action de Claude (CM-12), le suspend puis reprend la main (CM-13).
    entries = journal(live)['items']
    assert sum(e['type'] == 'narration.published' for e in entries) == 3
    assert any(e['type'] == 'mode.set' and e['actor'] == 'ai' for e in entries)
    asked = [e for e in entries if e['type'] == 'hidden_roll.requested']
    assert len(asked) == 3 and all(e['hidden'] and 'Investigation' in e['summary'] and 'issue narrée' in e['summary'] for e in asked)
    call(live, 'POST', '/ai/suspend', reason='pause')
    failed, body = mcp.call('gm_narrate', campaign_ref=campaign, text='Je continue.')
    assert failed and body['error']['code'] == 'ai_gm_suspended' and body['error']['hint']
    assert mcp.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=1)['status'] == 'suspended'
    call(live, 'POST', '/ai/take-over')
    assert mcp.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=1)['status'] == 'human'
    call(live, 'POST', '/ai/resume')

    # Coupure en plein tour : Claude prend l'action, fait lancer le jet, puis se tait (§13 « Coupure »).
    action = act(live, 'bob', 'Je crochète la serrure')
    mcp.ok('gm_wait_for_event', campaign_ref=campaign, timeout_s=5)
    first = mcp.ok('gm_request_roll', campaign_ref=campaign, character_ref=own(live, live.bob), expression='1d20+5',
                   label='Crochetage', difficulty=15)
    again = mcp.ok('gm_request_roll', campaign_ref=campaign, character_ref=own(live, live.bob), expression='1d20+5',
                   label='Crochetage', difficulty=15)  # réponse perdue puis relance : la demande n'est pas doublée
    assert again['already_requested'] and again['hidden_roll']['hidden_roll_id'] == first['hidden_roll']['hidden_roll_id']
    roll = first['hidden_roll']['hidden_roll_id']
    player_roll(live, roll, 'bob')
    vigil = live.app.state.claude
    from rpg_table import claude_gm
    assert live.client.portal.call(vigil.check, time.time() + claude_gm.SILENCE_S + 1) == [live.session_id]
    assert any(e['type'] == 'ai.alert' for e in journal(live)['items'])  # l'hôte est alerté
    # Claude revient dans une nouvelle conversation : il relit l'état, l'action et le jet l'attendent.
    pending = mcp.ok('gm_current_state', campaign_ref=campaign)['pending']
    assert [a['action_id'] for a in pending['actions']] == [action]
    assert [r['hidden_roll_id'] for r in pending['rolls_to_narrate']] == [roll]
    for _ in range(2):  # la narration est renvoyée deux fois (réponse perdue) : publiée et appliquée une seule fois
        mcp.ok('gm_narrate', campaign_ref=campaign, text='Clic : la serrure cède.', in_reply_to=[action], resolves=[roll])
    events = live.client.get(path(live, 'events'), headers=auth(live)).json()['items']
    assert sum(e['type'] == 'narration.published' and 'serrure' in e['payload']['text'] for e in events) == 1
    assert sum(e['type'] == 'action.completed' and e['payload']['action_id'] == action for e in events) == 1
    hidden = live.client.get(path(live, 'hidden-rolls'), headers=auth(live)).json()['items']
    assert sum(item['label'] == 'Crochetage' for item in hidden) == 1
    assert next(item for item in hidden if item['label'] == 'Crochetage')['status'] == 'resolved'
    summary = mcp.ok('gm_session_summary', campaign_ref=campaign)
    assert summary['recent_narrations'][-1]['text'] == 'Clic : la serrure cède.'
    mcp.ok('gm_write_summary', campaign_ref=campaign, text='Le groupe a franchi la bibliothèque et la porte.')
    assert mcp.ok('gm_session_summary', campaign_ref=campaign)['saved_summaries'][0]['text'].startswith('Le groupe')
