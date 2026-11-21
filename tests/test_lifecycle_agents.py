"""Actions MJ IA face à la pause et à la fin : claim, worker, reprise. Fournisseur LLM : double Remote (aucun appel réel)."""
import asyncio
from uuid import uuid4

import pytest
from sqlmodel import Session

from rpg_table.store import SessionLifecycle
from tests.test_agents import bridge, command, frame  # noqa: F401  (fixture + helpers)


def set_status(b, status):
    with Session(b.store.engine) as db:
        row = db.get(SessionLifecycle, b.session)
        if row is None:
            row = SessionLifecycle(session_id=b.session, status=status, updated_at='2026-11-21T00:00:00Z')
        row.status = status
        db.add(row); db.commit()


def status_of(b, view):
    return b.store.get_action(b.session, view['action_id'][7:]).status


def test_claim_allowed_while_running(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        assert b.store.claim_action(b.session).id == one['action_id'][7:]
    asyncio.run(run())


@pytest.mark.parametrize('state', ['paused', 'ended'])
def test_claim_refused_when_not_running_and_action_stays_queued(bridge, state):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        set_status(b, state)
        assert b.store.claim_action(b.session) is None
        assert status_of(b, one) == 'queued'
        assert b.store.pending_action_sessions() == []
    asyncio.run(run())


@pytest.mark.parametrize('state', ['paused', 'ended'])
def test_worker_executes_nothing_when_not_running(bridge, state):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        set_status(b, state)
        b.remote.frames = [frame(str(uuid4()), 1, 'turn.completed')]
        await b.agents.drain(b.session)
        assert not b.remote.posts and not b.remote.calls[1:]  # aucun appel fournisseur (1 = création de session MJ)
        assert status_of(b, one) == 'queued'
    asyncio.run(run())


def test_dispatcher_does_not_start_workers_when_paused(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        set_status(b, 'paused')
        b.agents.start()
        await asyncio.sleep(.4)
        assert not b.remote.posts and status_of(b, one) == 'queued'
        await b.agents.close()
    asyncio.run(run())


def test_resume_runs_queued_actions_in_fifo_order(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        two = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        set_status(b, 'paused')
        await b.agents.drain(b.session)
        assert not b.remote.posts
        set_status(b, 'running')
        async def stream(session, body, rid):  # un tour distinct par action
            b.remote.posts.append(body)
            yield frame(str(uuid4()), 1, 'turn.completed')
        b.remote.stream = stream
        await b.agents.drain(b.session)
        assert [status_of(b, one), status_of(b, two)] == ['completed', 'completed']
        assert len(b.remote.posts) == 2
    asyncio.run(run())


def test_dispatcher_picks_up_queued_actions_after_resume(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        set_status(b, 'paused')
        b.remote.frames = [frame(str(uuid4()), 1, 'turn.completed')]
        b.agents.start()
        await asyncio.sleep(.3)
        assert not b.remote.posts
        set_status(b, 'running')
        for _ in range(40):
            if status_of(b, one) == 'completed':
                break
            await asyncio.sleep(.1)
        assert status_of(b, one) == 'completed' and len(b.remote.posts) == 1
        await b.agents.close()
    asyncio.run(run())


def test_pause_between_claim_and_start_requeues_without_upstream_call(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        claimed = b.store.claim_action(b.session)
        set_status(b, 'paused')
        await b.agents.execute(claimed)
        assert not b.remote.posts
        assert status_of(b, one) == 'queued'
        # la reprise est correcte : l'action est reprise puis menée à terme
        set_status(b, 'running')
        b.remote.frames = [frame(str(uuid4()), 1, 'turn.completed')]
        await b.agents.drain(b.session)
        assert status_of(b, one) == 'completed' and len(b.remote.posts) == 1
    asyncio.run(run())


def test_end_between_claim_and_start_requeues_and_never_runs(bridge):
    b = bridge
    async def run():
        one = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        claimed = b.store.claim_action(b.session)
        set_status(b, 'ended')
        await b.agents.execute(claimed)
        await b.agents.drain(b.session)
        assert not b.remote.posts and status_of(b, one) == 'queued'
    asyncio.run(run())
