"""Lancement LC-2 : table + MJ IA d'une session de campagne existante, joueurs humains, LLM fake (doubles upstream).

Réutilise les doubles de tests/test_agents.py ; la file Agents.enqueue/drain réelle sert à prouver que les joueurs
peuvent agir juste après le lancement. Aucun appel réseau, aucun vrai LLM.
"""
import asyncio
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from rpg_table.actions import ActionCommand, Launch
from rpg_table.agents import Agents
from rpg_table.errors import TableError
from rpg_table.realtime import Rooms
from rpg_table.store import Store
from tests.test_agents import Hub, Remote, Sheets, frame


@pytest.fixture
def lc2(tmp_path):
    session, campaign = str(uuid4()), 'campaign/' + str(uuid4())
    refs = ['characters:character/' + str(uuid4()) for _ in range(2)]

    def actor(sub, role):
        return {'sub': sub, 'exp': time() + 900, 'token_use': 'user', 'campaigns': {campaign: role},
            'scope': ['table:read', 'table:state', 'table:write']}
    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))  # PAS de store.create : le lancement s'en charge
    hub, remote = Hub(session, campaign, {refs[0]: 'alice', refs[1]: 'bob'}), Remote()
    agents = Agents(Rooms(None, hub, store, Sheets()), remote)
    yield SimpleNamespace(session=session, campaign=campaign, refs=refs, store=store, hub=hub, remote=remote,
        agents=agents, gm=actor('gm', 'gm'), alice=actor('alice', 'player'), bob=actor('bob', 'player'))
    store.engine.dispose()


def launch(d, who=None, op=None):
    return asyncio.run(d.agents.launch(who or d.gm, d.session, Launch(operation_id=op or uuid4()), 'rid'))


def test_launch_creates_table_and_binds_ai_gm_for_both_players(lc2):
    d = lc2
    with pytest.raises(TableError) as missing:  # avant lancement : pas de table
        d.store.snapshot(d.session, d.campaign)
    assert missing.value.status == 404
    result = launch(d)
    assert result['ready'] and result['players'] == 2 and result['character_refs'] == sorted(d.refs)
    assert result['table']['id'] == 'table/' + d.session and result['campaign_ref'] == d.campaign
    assert result['agent_session']['status'] == 'ready' and result['agent_session']['table_session_id'] == d.session
    assert d.store.snapshot(d.session, d.campaign)['version'] >= 0
    setups = [c for c in d.remote.calls if c[1] == '/sessions']
    assert len(setups) == 1 and set(setups[0][2]['character_refs']) == set(d.refs)


def test_launch_is_idempotent_and_conflicts_on_other_operation(lc2):
    d, op = lc2, uuid4()
    first = launch(d, op=op)
    assert launch(d, op=op) == first
    assert len([c for c in d.remote.calls if c[1] == '/sessions']) == 1
    with pytest.raises(TableError) as other:
        launch(d, op=uuid4())
    assert other.value.status == 409


def test_launch_refuses_players_and_human_gm_sessions_and_empty_roster(lc2):
    d = lc2
    with pytest.raises(TableError) as player:
        launch(d, who=d.alice)
    assert player.value.status == 403
    d.hub.context['gm_type'] = 'human'
    with pytest.raises(TableError) as human:
        launch(d)
    assert human.value.status == 409
    d.hub.context['gm_type'] = 'ai'
    d.hub.current_owners = {}
    with pytest.raises(TableError) as empty:
        launch(d)
    assert empty.value.status == 422
    assert not d.remote.calls  # aucun effet distant sur refus


def test_players_act_through_existing_queue_after_launch(lc2):
    d = lc2
    launch(d)
    turn = str(uuid4())
    d.remote.frames = [frame(turn, 1, text='Le MJ IA (fake) répond.')]

    async def play():
        a = await d.agents.enqueue(d.alice, d.session,
            ActionCommand(operation_id=uuid4(), character_ref=d.refs[0], text='Bonjour.'), 'rid')
        await d.agents.drain(d.session)
        return a
    action = asyncio.run(play())
    assert d.store.get_action(d.session, action['action_id'][7:]).status == 'completed'
    assert len(d.remote.posts) == 1  # un seul tour, via la file existante


def test_launch_http_route_rejects_unknown_fields():
    with pytest.raises(Exception):
        Launch(operation_id=uuid4(), campaign_ref='campaign/x')
