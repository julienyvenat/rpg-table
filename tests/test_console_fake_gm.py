"""Console de l'hôte face au vrai MJ IA interne (rpg-gm-agents) branché sur le faux fournisseur réactif.

Code réel des deux côtés, comme `test_multiplayer_fake_gm` : file durable de la table, client gm-agents, routes et
`TurnService` de gm-agents. L'hôte suspend le MJ IA : l'action d'un joueur reste en file et gm-agents refuse lui-même
tout tour ; il reprend : l'action est jouée et le journal de la console retrace le tour (action, narration, commandes).
"""
import asyncio
import uuid

import pytest

pytest.importorskip('rpg_gm_agents')

from rpg_gm_agents.llm.reactive import ReactiveFakeProvider  # noqa: E402

from rpg_table.console import Console, Operation, Suspend  # noqa: E402
from rpg_table.errors import TableError  # noqa: E402
from tests.test_multiplayer_fake_gm import RID, duo, narrations, say  # noqa: E402,F401 (fixture)


def test_host_suspends_then_resumes_the_internal_ai_gm(duo):
    d = duo
    d.services.llm.provider = ReactiveFakeProvider()
    d.agents.rooms.agents = d.agents
    console = Console(d.agents.rooms)
    link = d.store.agent_link(d.table)

    async def play():
        suspended = await console.ai_command(d.gm, d.table, Suspend(operation_id=uuid.uuid4(), reason='pause'), RID, action='suspend')
        assert suspended['ai']['suspended'] is True and suspended['agents_synced'] is True
        session = await d.client.request('GET', '/sessions/' + link.gm_session_id, RID, subject=d.gm['sub'])
        assert session['suspended'] is True
        queued = await d.agents.enqueue(d.alice, d.table, say(d.refs[0], 'J’ouvre la porte de la crypte.'), RID)
        await d.agents.drain(d.table)  # suspended: nothing is claimed
        assert d.store.get_action(d.table, queued['action_id'][7:]).status == 'queued'
        # gm-agents refuses a turn on its own while suspended (defence in depth).
        body = {'subject_sub': d.bob['sub'], 'operation_id': str(uuid.uuid4()), 'text': 'Je parle.', 'lang': 'fr',
                'actor': {'character_ref': d.refs[1], 'name': 'Borin'}, 'mode': 'ai_gm'}
        with pytest.raises(TableError) as refused:
            [frame async for frame in d.client.stream(link.gm_session_id, body, RID)]
        assert refused.value.status == 409
        # Players never suspend nor resume the AI GM.
        with pytest.raises(TableError) as player:
            await console.ai_command(d.alice, d.table, Operation(operation_id=uuid.uuid4()), RID, action='resume')
        assert player.value.status == 403
        resumed = await console.ai_command(d.gm, d.table, Operation(operation_id=uuid.uuid4()), RID, action='resume')
        assert resumed['ai']['suspended'] is False
        assert (await d.client.request('GET', '/sessions/' + link.gm_session_id, RID, subject=d.gm['sub']))['suspended'] is False
        await d.agents.drain(d.table)
        return queued

    queued = asyncio.run(play())
    action = d.store.get_action(d.table, queued['action_id'][7:])
    assert action.status == 'completed'
    told = narrations(d, action)
    assert told and told[0].strip()
    entries = console.entries(d.table, 50)
    types = [entry['type'] for entry in entries]
    for expected in ('console.suspended', 'console.resumed', 'action.queued', 'action.running', 'agent.narration', 'action.completed'):
        assert expected in types, (expected, types)
    narration = next(entry for entry in entries if entry['type'] == 'agent.narration')
    assert narration['actor'] == 'ai' and told[0][:40] in narration['summary']
    # Order: the suspension precedes the action, the resumption precedes its narration.
    order = list(reversed(types))
    assert order.index('console.suspended') < order.index('action.queued') < order.index('console.resumed') < order.index('agent.narration')
