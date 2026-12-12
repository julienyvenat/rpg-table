"""Queue, crash recovery and authorization barriers with explicit upstream doubles."""
import asyncio
from copy import deepcopy
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session, select

from rpg_table.actions import ActionCommand, AgentSetup, AgentAction, Operation, Activity
from rpg_table.agents import Agents
from rpg_table.auth import scope
from rpg_table.dice import RollCommand
from rpg_table.errors import TableError
from rpg_table.realtime import Rooms
from rpg_table.store import Store, JournalDelivery


class Hub:
    def __init__(self, session, campaign, owners):
        self.context = {'campaign_ref': campaign, 'universe_ref': 'codex:universe/aria',
            'edition_id': 'dnd5e-srd-5.2.1', 'gm_type': 'ai', 'session': {'id': 'session/'+session,'state':'running'}}
        self.current_owners = owners
        self.revoked = set()

    async def authorize(self, actor, session, rid, *, permission='state', gm=False, running=True):
        scope(actor, permission)
        if actor['sub'] in self.revoked:
            raise TableError(404)
        role = actor['campaigns'].get(self.context['campaign_ref'])
        if gm and role != 'gm':
            raise TableError(403)
        return deepcopy(self.context) | {'role': role}

    async def owners(self, context, session, rid):
        return self.current_owners.copy()


class Sheets:
    def __init__(self):
        self.on_read = None

    async def character(self, ref, context, rid, *, owners=None):
        if self.on_read:
            self.on_read()
        return {'name': 'SERVER_NAME', 'owner_sub': owners[ref]}


class Remote:
    def __init__(self):
        self.calls, self.posts, self.lookups = [], [], []
        self.frames = []
        self.status = 'completed'
        self.lost = False
        self.missing = False
        self.wait = None
        self.cancelled = False

    async def request(self, method, path, rid, *, body=None, subject=None):
        self.calls.append((method,path,body,subject))
        if path == '/sessions':
            return dict(body, id=str(uuid4()))
        if path.endswith('/cancel'):
            self.cancelled = True
            self.status = 'cancelled'
            if self.wait:
                self.wait.set()
            return {'rollback':False}
        raise AssertionError(path)

    async def stream(self, session, body, rid):
        self.posts.append(deepcopy(body))
        for frame in self.frames:
            yield deepcopy(frame)
            if self.lost:
                raise TableError(503)
        if self.wait:
            await self.wait.wait()
        if self.missing:
            raise TableError(503)

    async def lookup_turn(self, session, operation, subject, rid):
        self.lookups.append((session,operation,subject))
        if self.missing:
            raise TableError(503)
        return self.status, self.frames[0]['turn_id'] if self.frames else str(uuid4()), deepcopy(self.frames)


@pytest.fixture
def bridge(tmp_path):
    session, campaign = str(uuid4()), 'campaign/'+str(uuid4())
    ref = 'characters:character/'+str(uuid4())
    def actor(sub, role):
        return {'sub':sub,'exp':time()+900,'token_use':'user','scope':['table:read','table:state','table:write'],
            'campaigns':{campaign:role}}
    alice, bob, gm = actor('alice','player'), actor('bob','player'), actor('gm','gm')
    store = Store('sqlite:///'+str(tmp_path/'table.sqlite'))
    store.create(session,campaign)
    hub, sheets, remote = Hub(session,campaign,{ref:'alice'}), Sheets(), Remote()
    rooms = Rooms(None,hub,store,sheets)
    agents = Agents(rooms,remote)
    value = SimpleNamespace(session=session,campaign=campaign,ref=ref,alice=alice,bob=bob,gm=gm,
        store=store,hub=hub,sheets=sheets,remote=remote,agents=agents)
    async def bind():
        return await agents.setup(gm,session,AgentSetup(operation_id=uuid4()),'rid')
    asyncio.run(bind())
    yield value
    store.engine.dispose()


def command(b, **changes):
    return ActionCommand(operation_id=uuid4(),character_ref=b.ref,text='I investigate.',**changes)


def frame(turn, seq, event='narration', visibility='public', **data):
    return {'turn_id':turn,'seq':seq,'event':event,'visibility':visibility,'data':data}


def test_fifo_stable_retry_conflict_budget_and_cross_namespace(bridge):
    b=bridge
    async def run():
        first=command(b)
        one=await b.agents.enqueue(b.alice,b.session,first,'rid')
        assert (await b.agents.enqueue(b.alice,b.session,first,'rid')) == one
        with pytest.raises(TableError) as conflict:
            await b.agents.enqueue(b.alice,b.session,first.model_copy(update={'text':'changed'}),'rid')
        assert conflict.value.status==409
        two=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        with pytest.raises(TableError) as limit:
            await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        assert limit.value.status==429
        with pytest.raises(TableError):
            b.store.roll(b.session,b.campaign,'alice',RollCommand(operation_id=first.operation_id,expression='1d6'))
        assert b.store.claim_action(b.session).id == one['action_id'][7:]
        assert b.store.claim_action(b.session) is None
        b.store.update_action(one['action_id'][7:],status='completed')
        assert b.store.claim_action(b.session).id == two['action_id'][7:]
    asyncio.run(run())


def test_action_ownership_expiration_services_and_stale_roster_rejected(bridge):
    b=bridge
    async def run():
        for actor in (b.bob,b.alice|{'exp':0},b.alice|{'token_use':'service'}):
            with pytest.raises(TableError):
                await b.agents.enqueue(actor,b.session,command(b),'rid')
        b.sheets.on_read=lambda:b.hub.current_owners.update({b.ref:'bob'})
        with pytest.raises(TableError) as stale:
            await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        assert stale.value.status==403
        assert b.store.list_actions(b.session)[1]==0
    asyncio.run(run())


def test_revocation_checked_before_action_and_cancel_receipt_replay(bridge):
    b=bridge
    async def run():
        cmd=command(b)
        queued=await b.agents.enqueue(b.alice,b.session,cmd,'rid')
        ident=queued['action_id'][7:]
        op=Operation(operation_id=uuid4())
        with pytest.raises(TableError):
            await b.agents.cancel(b.bob,b.session,ident,op,'rid')
        receipt=await b.agents.cancel(b.alice,b.session,ident,op,'rid')
        assert receipt['status']=='cancelled' and receipt['rollback'] is False
        assert await b.agents.cancel(b.alice,b.session,ident,op,'rid')==receipt
        b.hub.revoked.add('alice')
        for operation in (b.agents.cancel(b.alice,b.session,ident,op,'rid'),b.agents.enqueue(b.alice,b.session,cmd,'rid')):
            with pytest.raises(TableError):
                await operation
        assert not b.remote.posts
    asyncio.run(run())


def test_stream_disconnect_reconciles_without_replaying_or_reapplying(bridge):
    b=bridge
    turn=str(uuid4())
    b.remote.frames=[frame(turn,1,'turn.started'),frame(turn,2,text='PUBLIC'),
        frame(turn,3,'effect.applied',effect_id='e',kind='heal',target='pc',receipt={'PRIVATE_HP':11}),
        frame(turn,4,'intent','gm',text='GM_SECRET'),frame(turn,5,'roll',roll_id='already-table-owned'),
        frame(turn,6,'turn.completed')]
    b.remote.lost=True
    async def run():
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
        result=await b.agents.read(b.alice,b.session,row['action_id'][7:],'rid')
        assert result['status']=='completed' and result['last_upstream_seq']==6
        assert len(b.remote.posts)==1 and len(b.remote.lookups)==1
        assert b.remote.posts[0]['actor']['name']=='SERVER_NAME'
        public,total=b.store.messages(b.session,role='player')
        assert 'PUBLIC' in str(public) and 'PRIVATE_HP' not in str(public) and 'GM_SECRET' not in str(public)
        assert 'already-table-owned' not in str(public)
        assert len({e['event_id'] for e in public})==total
        assert any(e['type']=='action.running' for e in public)
        with Session(b.store.engine) as db:
            deliveries=db.exec(select(JournalDelivery)).all()
            assert len(deliveries)==2 and 'PRIVATE_HP' not in str([d.entry for d in deliveries])
            assert len(db.exec(select(Activity).where(Activity.type=='agent.narration')).all())==1
    asyncio.run(run())


@pytest.mark.parametrize('status',[503,429])
def test_transient_lookup_failure_after_stream_loss_keeps_reconciling(bridge,status):
    """YVE-301 : flux SSE coupé puis une relecture du tour en échec passager (délai dépassé, 5xx, 429) : la table relit
    jusqu'à l'échéance du tour au lieu de le laisser incertain après deux relectures en échec (préprod : 15 s + 5 s + 5 s), ce qui bloquait toute la séance (409)."""
    b=bridge
    turn=str(uuid4())
    b.remote.frames=[frame(turn,1,'turn.started'),frame(turn,2,text='PUBLIC'),frame(turn,3,'turn.completed')]
    b.remote.lost=True
    failures=[TableError(status),TableError(status)]  # la boucle de relecture puis la relecture finale
    original=b.remote.lookup_turn
    async def flaky(*args):
        if failures:
            b.remote.lookups.append(args[:3])
            raise failures.pop()
        return await original(*args)
    b.remote.lookup_turn=flaky
    async def run():
        first=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
        result=await b.agents.read(b.alice,b.session,first['action_id'][7:],'rid')
        assert result['status']=='completed' and result['last_upstream_seq']==3
        assert len(b.remote.posts)==1 and len(b.remote.lookups)==3
        b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
        b.remote.lost=False
        second=await b.agents.enqueue(b.alice,b.session,command(b),'rid')  # la séance n'est pas bloquée
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,second['action_id'][7:]).status=='completed'
    asyncio.run(run())


def test_upstream_error_frame_ends_the_turn_as_failed_with_its_code(bridge):
    """YVE-167 : gm-agents termine le flux par une trame `error` (garde échouée en cours de tour) et refuse la relecture ;
    l'action est en échec avec le code amont, pas incertaine, et la file continue."""
    b=bridge
    turn=str(uuid4())
    b.remote.frames=[frame(turn,1,'turn.started'),
        frame(turn,2,'error',error={'code':'not_found','message':'Not found','details':[]},request_id='rid')]
    b.remote.missing=True  # turn-operations : 404 par la même garde
    async def run():
        first=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
        result=await b.agents.read(b.alice,b.session,first['action_id'][7:],'rid')
        assert result['status']=='failed' and result['error_code']=='not_found' and result['last_upstream_seq']==2
        assert not b.remote.lookups
        b.remote.missing=False
        b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
        second=await b.agents.enqueue(b.alice,b.session,command(b),'rid')  # la file n'est pas bloquée
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,second['action_id'][7:]).status=='completed'
    asyncio.run(run())


def test_a_turn_refused_upstream_before_it_starts_fails_without_blocking_the_session(bridge):
    """YVE-198 : gm-agents refuse le tour avant de le créer (HTTP 409 ou 429) ; rien n'existe en amont, la relecture
    répondrait 404. L'action est en échec avec ce code, jamais incertaine : avant, la séance refusait tout en 409."""
    b=bridge
    from rpg_table.agent_client import TurnRefused
    refused=[TurnRefused(409)]
    original=b.remote.stream
    async def stream(*args):
        if refused:
            b.remote.posts.append(args[1])
            raise refused.pop()
        async for item in original(*args):
            yield item
    b.remote.stream=stream
    async def lookup(*args):
        b.remote.lookups.append(args[:3])
        raise TableError(404)
    b.remote.lookup_turn=lookup
    async def run():
        first=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
        result=b.store.get_action(b.session,first['action_id'][7:])
        assert (result.status,result.error_code)==('failed','conflict') and not b.remote.lookups
        b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
        second=await b.agents.enqueue(b.alice,b.session,command(b),'rid')  # la séance n'est pas bloquée
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,second['action_id'][7:]).status=='completed'
    asyncio.run(run())


@pytest.mark.parametrize('error',[None,'x',{'code':'Not Found'},{'code':'a'*65},{'code':7}])
def test_malformed_upstream_error_code_is_replaced(bridge,error):
    b=bridge
    turn=str(uuid4())
    b.remote.frames=[frame(turn,1,'error',error=error)]
    async def run():
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
        result=b.store.get_action(b.session,row['action_id'][7:])
        assert result.status=='failed' and result.error_code=='service_unavailable'
    asyncio.run(run())


def test_unknown_remote_outcome_blocks_fifo_and_requires_authorized_reconciliation(bridge):
    b=bridge
    b.agents.turn_timeout=1  # relectures en échec passager retentées jusqu'à l'échéance du tour (YVE-301)
    async def run():
        first=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        second=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        b.remote.missing=True
        await b.agents.drain(b.session)
        ident=first['action_id'][7:]
        assert b.store.get_action(b.session,ident).status=='uncertain'
        assert b.store.get_action(b.session,second['action_id'][7:]).status=='queued'
        assert b.store.claim_action(b.session) is None
        with pytest.raises(TableError):
            await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        b.remote.missing=False
        b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
        assert (await b.agents.reconcile(b.gm,b.session,ident,'rid'))['status']=='completed'
        b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,second['action_id'][7:]).status=='completed'
        assert len(b.remote.posts)==2
    asyncio.run(run())


def test_restart_recovers_running_as_uncertain_without_new_post(bridge):
    b=bridge
    async def run():
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        b.store.claim_action(b.session)
        b.store.recover_actions()
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,row['action_id'][7:]).status=='uncertain'
        assert not b.remote.posts
    asyncio.run(run())


def test_queue_timeout_and_expired_actor_fail_before_remote_post(bridge):
    b=bridge
    async def run():
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        with Session(b.store.engine) as db:
            action=db.get(AgentAction,row['action_id'][7:]);action.created_at=time()-61;db.add(action);db.commit()
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,row['action_id'][7:]).error_code=='queue_timeout'
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        with Session(b.store.engine) as db:
            action=db.get(AgentAction,row['action_id'][7:]);action.actor=action.actor|{'exp':0};db.add(action);db.commit()
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,row['action_id'][7:]).status=='failed'
        assert not b.remote.posts
    asyncio.run(run())


def test_cancel_running_preserves_effect_receipt_and_sends_one_upstream_operation(bridge):
    b=bridge
    async def run():
        turn=str(uuid4());b.remote.wait=asyncio.Event()
        b.remote.frames=[frame(turn,1,'effect.applied',effect_id='e',kind='heal',receipt={'version':12})]
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid');ident=row['action_id'][7:]
        worker=asyncio.create_task(b.agents.drain(b.session))
        for _ in range(100):
            if b.store.get_action(b.session,ident).gm_turn_id:break
            await asyncio.sleep(.01)
        op=Operation(operation_id=uuid4())
        await b.agents.cancel(b.alice,b.session,ident,op,'rid')
        await asyncio.wait_for(worker,2)
        assert b.store.get_action(b.session,ident).status=='cancelled'
        calls=[c for c in b.remote.calls if c[1].endswith('/cancel')]
        assert len(calls)==1
        assert not (await b.agents.cancel(b.alice,b.session,ident,op,'rid'))['rollback']
        events,_=b.store.messages(b.session,role='gm')
        assert [e for e in events if e['type']=='agent.effect.applied'][0]['payload']['data']['receipt']['version']==12
        assert len(b.remote.posts)==1
    asyncio.run(run())


def test_deadline_requests_cancel_and_never_reposts(bridge):
    b=bridge
    async def run():
        b.agents.turn_timeout=.02
        b.remote.wait=asyncio.Event()
        b.remote.frames=[frame(str(uuid4()),1,'turn.started')]
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await asyncio.wait_for(b.agents.drain(b.session),2)
        assert b.remote.cancelled and len(b.remote.posts)==1
        assert b.store.get_action(b.session,row['action_id'][7:]).status=='cancelled'
    asyncio.run(run())


def test_cancel_uncertain_by_current_gm_uses_current_subject(bridge):
    b=bridge
    b.agents.turn_timeout=1  # relectures en échec passager retentées jusqu'à l'échéance du tour (YVE-301)
    async def run():
        b.remote.frames=[frame(str(uuid4()),1,'turn.started')]
        b.remote.lost=True;b.remote.missing=True
        row=await b.agents.enqueue(b.alice,b.session,command(b),'rid');ident=row['action_id'][7:]
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,ident).status=='uncertain'
        b.remote.missing=False
        b.hub.revoked.add('alice')
        await b.agents.cancel(b.gm,b.session,ident,Operation(operation_id=uuid4()),'rid')
        assert b.store.get_action(b.session,ident).status=='cancelled'
        calls=[c for c in b.remote.calls if c[1].endswith('/cancel')]
        assert calls[-1][2]['subject_sub']=='gm'
        assert len(b.remote.posts)==1
    asyncio.run(run())


def test_roster_sync_explicit_mj_persistent_receipt_and_operation_namespace(bridge):
    from rpg_table.actions import RosterSync
    b=bridge
    async def run():
        cmd=RosterSync(operation_id=uuid4(),expected_roster_revision=1)
        link=b.store.agent_link(b.session)
        calls=[]
        async def request(method,path,rid,*,body=None,subject=None):
            calls.append((method,path,body,subject))
            return {'session_id':link.gm_session_id,'table_session_id':b.session,
                'operation_id':body['operation_id'],'roster_revision':2,'character_refs':[b.ref]}
        b.remote.request=request
        with pytest.raises(TableError):
            await b.agents.roster(b.alice,b.session,'rid',cmd)
        receipt=await b.agents.roster(b.gm,b.session,'rid',cmd)
        assert receipt['roster_revision']==2 and calls[0][2]['subject_sub']=='gm'
        assert 'character_refs' not in calls[0][2] and len(calls)==1
        assert await b.agents.roster(b.gm,b.session,'rid',cmd)==receipt and len(calls)==1
        with pytest.raises(TableError):
            await b.agents.roster(b.gm,b.session,'rid',cmd.model_copy(update={'expected_roster_revision':2}))
        with pytest.raises(TableError):
            b.store.chat(b.session,b.campaign,'gm',str(cmd.operation_id),'reused')
        b.hub.revoked.add('gm')
        with pytest.raises(TableError):
            await b.agents.roster(b.gm,b.session,'rid',cmd)
        assert len(calls)==1
    asyncio.run(run())


def test_roster_lost_response_retries_same_remote_operation_and_rechecks_rights(bridge):
    from rpg_table.actions import RosterSync
    b=bridge
    async def run():
        cmd=RosterSync(operation_id=uuid4(),expected_roster_revision=1)
        calls=[]
        async def request(method,path,rid,*,body=None,subject=None):
            calls.append(body)
            if len(calls)==1:
                raise TableError(503)
            return {'session_id':b.store.agent_link(b.session).gm_session_id,'table_session_id':b.session,
                'operation_id':body['operation_id'],'roster_revision':2,'character_refs':[b.ref]}
        b.remote.request=request
        with pytest.raises(TableError):
            await b.agents.roster(b.gm,b.session,'rid',cmd)
        assert (await b.agents.roster(b.gm,b.session,'rid',cmd))['roster_revision']==2
        assert len(calls)==2 and calls[0]==calls[1]
    asyncio.run(run())


def test_concurrent_enqueue_global_limit_unique_order_and_private_pagination(bridge):
    b=bridge
    async def run():
        calls=[]
        for index in range(10):
            actor=b.alice|{'sub':'player-'+str(index)}
            ref='characters:character/'+str(uuid4())
            b.hub.current_owners[ref]=actor['sub']
            for _ in range(2):
                cmd=ActionCommand(operation_id=uuid4(),character_ref=ref,text='Intent')
                calls.append(b.agents.enqueue(actor,b.session,cmd,'rid'))
        receipts=await asyncio.gather(*calls)
        assert len({r['action_id'] for r in receipts})==20
        fresh=b.alice|{'sub':'new-player'}
        ref='characters:character/'+str(uuid4());b.hub.current_owners[ref]=fresh['sub']
        with pytest.raises(TableError) as limit:
            await b.agents.enqueue(fresh,b.session,ActionCommand(operation_id=uuid4(),character_ref=ref,text='Extra'),'rid')
        assert limit.value.status==429
        with Session(b.store.engine) as db:
            rows=db.exec(select(AgentAction).order_by(AgentAction.seq)).all()
            assert [a.seq for a in rows]==list(range(1,21))
        with Session(b.store.engine) as db:
            row=db.get(AgentAction,receipts[0]['action_id'][7:]);row.visibility='gm';db.add(row)
            event=db.exec(select(Activity).where(Activity.seq==1)).one();event.visibility='gm';db.add(event);db.commit()
        assert b.store.list_actions(b.session,'player',limit=1)[1]==19
        events,total=b.store.messages(b.session,role='player',limit=1)
        assert total==19 and events[0]['seq']==2
        assert b.store.list_actions(b.session,'gm',limit=1)[1]==20
    asyncio.run(run())


def test_late_media_events_are_recovered_once_and_only_for_current_gm(bridge):
    b=bridge
    async def run():
        queued=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        ident=queued['action_id'][7:]
        turn=str(uuid4())
        b.remote.frames=[frame(turn,1,'turn.completed')]
        await b.agents.drain(b.session)
        b.remote.frames.append(frame(turn,2,'media.failed',visibility='public',code='provider_unavailable'))
        with pytest.raises(TableError) as error:
            await b.agents.refresh_events(b.alice,b.session,ident,'rid')
        assert error.value.status==403
        await b.agents.refresh_events(b.gm,b.session,ident,'rid')
        await b.agents.refresh_events(b.gm,b.session,ident,'rid')
        assert b.remote.lookups[-1][2]==b.gm['sub']
        with Session(b.store.engine) as db:
            rows=db.exec(select(Activity).where(Activity.type=='agent.media.failed')).all()
            assert len(rows)==1 and rows[0].visibility=='gm'
        b.hub.revoked.add(b.gm['sub'])
        before=len(b.remote.lookups)
        with pytest.raises(TableError):await b.agents.refresh_events(b.gm,b.session,ident,'rid')
        assert len(b.remote.lookups)==before
    asyncio.run(run())


def test_late_event_recovery_rechecks_gm_after_the_remote_await(bridge):
    b=bridge
    async def run():
        queued=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        ident=queued['action_id'][7:]
        turn=str(uuid4())
        b.remote.frames=[frame(turn,1,'turn.completed')]
        await b.agents.drain(b.session)
        original=b.remote.lookup_turn
        async def revoked(*args):
            b.hub.revoked.add(b.gm['sub'])
            return await original(*args)
        b.remote.lookup_turn=revoked
        b.remote.frames.append(frame(turn,2,'media.failed',visibility='gm',code='no_model'))
        with pytest.raises(TableError):await b.agents.refresh_events(b.gm,b.session,ident,'rid')
        with Session(b.store.engine) as db:
            assert db.exec(select(Activity).where(Activity.type=='agent.media.failed')).all()==[]
    asyncio.run(run())


def test_configured_long_turn_still_stops_at_actor_expiration(bridge):
    b=bridge
    async def exercise():
        b.agents.turn_timeout=240
        b.remote.wait=asyncio.Event()
        b.remote.frames=[frame(str(uuid4()),1,'turn.started')]
        b.alice['exp']=time()+.6  # margin for a slow enqueue/claim; still well under the 2 s budget
        one=await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        action=b.store.claim_action(b.session)
        await asyncio.wait_for(b.agents.execute(action),timeout=2)
        assert b.remote.cancelled
        assert b.store.get_action(b.session,one['action_id'][7:]).status in ('cancelled','uncertain')
    asyncio.run(exercise())


def test_hidden_roll_turn_tells_gm_agents_to_narrate_the_outcome(bridge):
    """Jets cachés, lot 5: the turn queued after the player's roll carries the trigger; a player's action never does."""
    from rpg_table.actions import HiddenRollTurn
    b=bridge
    b.remote.frames=[frame(str(uuid4()),1,'turn.completed')]
    async def run():
        await b.agents.enqueue(b.alice,b.session,HiddenRollTurn(operation_id=uuid4(),character_ref=b.ref,text='Jet lancé · Perception : 17'),'rid')
        await b.agents.drain(b.session)
        await b.agents.enqueue(b.alice,b.session,command(b),'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    assert b.remote.posts[0]['trigger']=='hidden_roll' and b.remote.posts[0]['text']=='Jet lancé · Perception : 17'
    assert 'trigger' not in b.remote.posts[1]
    with pytest.raises(ValueError):
        ActionCommand(operation_id=uuid4(),character_ref=b.ref,text='x',trigger='hidden_roll')
