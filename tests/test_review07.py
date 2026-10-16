"""Independent integration boundaries for the persistent action bridge."""
import asyncio
from copy import deepcopy
from uuid import uuid4

from rpg_table.actions import ActionCommand
from rpg_table.errors import TableError
from tests.test_agents import bridge, frame


def test_human_scoped_operation_ids_do_not_collide_in_upstream_session(bridge):
    b = bridge
    other_ref = 'characters:character/' + str(uuid4())
    b.hub.current_owners[other_ref] = b.bob['sub']
    operation = uuid4()
    seen = {}

    async def stream(session, body, rid):
        b.remote.posts.append(deepcopy(body))
        key = body['operation_id']
        if key in seen:
            raise TableError(409)
        seen[key] = [frame(str(uuid4()), 1, 'turn.completed')]
        for item in seen[key]:
            yield item

    async def lookup(session, op, subject, rid):
        frames = seen[op]
        return 'completed', frames[0]['turn_id'], frames

    b.remote.stream = stream
    b.remote.lookup_turn = lookup

    async def run():
        first = await b.agents.enqueue(b.alice, b.session, ActionCommand(
            operation_id=operation, character_ref=b.ref, text='Alice action'), 'rid')
        second = await b.agents.enqueue(b.bob, b.session, ActionCommand(
            operation_id=operation, character_ref=other_ref, text='Bob action'), 'rid')
        await b.agents.drain(b.session)
        statuses = [b.store.get_action(b.session, value['action_id'][7:]).status for value in (first, second)]
        assert statuses == ['completed', 'completed']
        assert len({body['operation_id'] for body in b.remote.posts}) == 2

    asyncio.run(run())


def test_setup_operations_are_namespaced_across_table_sessions(bridge):
    from rpg_table.actions import AgentSetup
    b = bridge
    # gm17's creation receipt key is globally operation_id, without table UUID.
    original = b.store.agent_link(b.session)
    original_request = deepcopy(original.request)
    second_session = str(uuid4())
    b.store.create(second_session, b.campaign)

    async def create(method, path, rid, *, body=None, subject=None):
        assert path == '/sessions'
        if body['operation_id'] == original_request['operation_id']:
            raise TableError(409)
        return dict(body, id=str(uuid4()))

    b.remote.request = create

    async def run():
        await b.agents.setup(b.gm, second_session,
            AgentSetup(operation_id=original.operation_id), 'rid')
        assert b.store.agent_link(second_session).status == 'ready'

    asyncio.run(run())


def test_cancel_uses_lookup_turn_id_even_before_first_upstream_event(bridge):
    from rpg_table.actions import Operation
    b = bridge
    b.remote.missing = True  # SSE failed before turn.started reached this client.
    b.remote.status = 'running'
    b.agents.turn_timeout = .5
    turn_id = str(uuid4())

    async def run():
        looked_up = asyncio.Event()

        async def lookup(session, op, subject, rid):
            looked_up.set()
            return b.remote.status, turn_id, []

        b.remote.lookup_turn = lookup
        action = await b.agents.enqueue(b.alice, b.session, ActionCommand(
            operation_id=uuid4(), character_ref=b.ref, text='Action without first frame'), 'rid')
        ident = action['action_id'][7:]
        worker = asyncio.create_task(b.agents.drain(b.session))
        await looked_up.wait()
        await b.agents.cancel(b.alice, b.session, ident, Operation(operation_id=uuid4()), 'rid')
        await asyncio.wait_for(worker, 2)
        assert b.remote.cancelled, 'Known turn UUID from lookup must be used for remote cancellation'
        assert b.store.get_action(b.session, ident).status == 'cancelled'

    asyncio.run(run())
