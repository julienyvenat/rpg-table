"""Human narration and private advice: explicit commands, no automatic effects."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlmodel import Session, select

from rpg_table.actions import Operation
from rpg_table.errors import TableError
from rpg_table.human import Human, Narration, Consultation, result
from rpg_table.store import JournalDelivery
from tests.test_agents import bridge


@pytest.fixture
def human(bridge):
    b=bridge
    b.hub.context['gm_type']='human'
    b.human=Human(b.agents)
    b.agents.human_controller=b.human
    b.consult_calls=[]
    b.proposals={}
    async def request(method,path,rid,*,body=None,subject=None,timeout=5):
        assert path.startswith('/consult/')
        b.consult_calls.append(deepcopy(body))
        kind=path.rsplit('/',1)[-1]
        if body['operation_id'] not in b.proposals:
            b.proposals[body['operation_id']]={'kind':kind,'applied':False,'visibility':'gm','text':'GM_SECRET_ADVICE'}
        return b.proposals[body['operation_id']]
    b.remote.request=request
    return b


def narration(**extra):
    return Narration(operation_id=uuid4(),text='Official GM narration',**extra)


def consultation(b,kind='narrator',**extra):
    return Consultation(operation_id=uuid4(),text='Suggest an approach',
        **({'character_ref':b.ref} if kind=='arbiter' else {}),**extra)


def test_official_narration_and_secrets_durable_replay_unique_journal_no_agent(human):
    b=human
    async def run():
        cmd=narration()
        receipt=await b.human.narrate(b.gm,b.session,cmd,'rid')
        assert await b.human.narrate(b.gm,b.session,cmd,'rid')==receipt
        with pytest.raises(TableError):
            await b.human.narrate(b.gm,b.session,cmd.model_copy(update={'text':'Changed'}),'rid')
        secret=narration(visibility='gm')
        secret=secret.model_copy(update={'text':'GM_SECRET_NARRATION'})
        await b.human.narrate(b.gm,b.session,secret,'rid')
        public,total=b.store.messages(b.session,role='player',limit=1)
        assert total==1 and public[0]['type']=='narration.published' and public[0]['event_id']==receipt['event_id']
        assert 'GM_SECRET' not in str(public)
        assert b.store.messages(b.session,role='gm')[1]==2
        with Session(b.store.engine) as db:
            journal=db.exec(select(JournalDelivery)).all()
            assert len(journal)==2 and sum(r.entry['visibility']=='gm' for r in journal)==1
        assert not b.remote.posts and not b.consult_calls
        with pytest.raises(TableError):
            b.store.chat(b.session,b.campaign,b.gm['sub'],str(cmd.operation_id),'Reuse')
        b.hub.revoked.add(b.gm['sub'])
        with pytest.raises(TableError):
            await b.human.narrate(b.gm,b.session,cmd,'rid')
    asyncio.run(run())


def test_only_human_current_gm_can_publish_or_consult(human):
    b=human
    async def run():
        for actor in (b.alice,b.gm|{'token_use':'service'},b.gm|{'exp':0}):
            for attempt in (b.human.narrate(actor,b.session,narration(),'rid'),
                    b.human.consult(actor,b.session,'narrator',consultation(b),'rid')):
                with pytest.raises(TableError):
                    await attempt
        b.hub.context['gm_type']='ai'
        with pytest.raises(TableError):
            await b.human.narrate(b.gm,b.session,narration(),'rid')
        assert not b.consult_calls
    asyncio.run(run())


@pytest.mark.parametrize('kind',['narrator','scene','arbiter'])
def test_consult_result_stays_private_unapplied_and_idempotent(human,kind):
    b=human
    async def run():
        cmd=consultation(b,kind)
        row=await b.human.consult(b.gm,b.session,kind,cmd,'rid');ident=row['action_id'][7:]
        action=b.store.claim_action(b.session)
        await b.human.execute(action)
        assert b.store.get_action(b.session,ident).status=='completed'
        proposal=result(b.store,ident)
        assert proposal['applied'] is False and proposal['kind']==kind
        assert await b.human.consult(b.gm,b.session,kind,cmd,'rid')==row|{'status':'completed'}
        assert len(b.consult_calls)==1 and b.consult_calls[0]['subject_sub']==b.gm['sub']
        assert b.consult_calls[0]['operation_id']!=str(cmd.operation_id)
        assert b.store.messages(b.session,role='player')[1]==0
        assert b.store.list_actions(b.session,'player')[1]==0
        assert 'GM_SECRET_ADVICE' in str(b.store.messages(b.session,role='gm')[0])
        with Session(b.store.engine) as db:
            assert db.exec(select(JournalDelivery)).all()==[]
        with pytest.raises(TableError):
            b.store.get_action(b.session,ident,role='player')
        official=await b.human.narrate(b.gm,b.session,Narration(operation_id=uuid4(),text=proposal['text']),'rid')
        assert b.store.messages(b.session,role='player')[1]==1
        assert b.store.messages(b.session,role='player')[0][0]['event_id']==official['event_id']
    asyncio.run(run())


def test_arbiter_requires_real_roster_and_refreshes_after_sheet(human):
    b=human
    async def run():
        for kind,cmd in [('arbiter',consultation(b)),('scene',consultation(b,'arbiter')),
                ('scene',consultation(b,scene_context='unsupported'))]:
            with pytest.raises(TableError):
                await b.human.consult(b.gm,b.session,kind,cmd,'rid')
        b.sheets.on_read=lambda:b.hub.current_owners.pop(b.ref,None)
        with pytest.raises(TableError):
            await b.human.consult(b.gm,b.session,'arbiter',consultation(b,'arbiter'),'rid')
        assert b.store.list_actions(b.session)[1]==0
    asyncio.run(run())


def test_client_cannot_declare_identity_applied_result_or_mode():
    for cls in (Narration,Consultation):
        for field,value in [('actor_sub','gm'),('applied',True),('mode','ai_gm'),('result',{})]:
            with pytest.raises(ValidationError):
                cls.model_validate({'operation_id':str(uuid4()),'text':'Test',field:value})


def test_disconnect_is_uncertain_and_reconcile_uses_same_remote_receipt(human):
    b=human
    original=b.remote.request
    async def request(*args,**kwargs):
        value=await original(*args,**kwargs)
        if len(b.consult_calls)==1:
            raise TableError(503)
        return value
    b.remote.request=request
    async def run():
        row=await b.human.consult(b.gm,b.session,'narrator',consultation(b),'rid');ident=row['action_id'][7:]
        await b.human.execute(b.store.claim_action(b.session))
        assert b.store.get_action(b.session,ident).status=='uncertain'
        assert result(b.store,ident) is None
        assert (await b.human.reconcile(b.gm,b.session,b.store.get_action(b.session,ident),'rid'))['status']=='completed'
        assert len(b.consult_calls)==2 and b.consult_calls[0]==b.consult_calls[1]
        assert len(b.proposals)==1
        assert b.store.messages(b.session,role='player')[1]==0
    asyncio.run(run())


def test_cancelled_consult_never_publishes_late_proposal(human):
    b=human
    original=b.remote.request
    async def request(*args,**kwargs):
        value=await original(*args,**kwargs)
        row=b.store.list_actions(b.session)[0][0]
        await b.agents.cancel(b.gm,b.session,row['action_id'][7:],Operation(operation_id=uuid4()),'rid')
        return value
    b.remote.request=request
    async def run():
        row=await b.human.consult(b.gm,b.session,'narrator',consultation(b),'rid');ident=row['action_id'][7:]
        await b.human.execute(b.store.claim_action(b.session))
        assert b.store.get_action(b.session,ident).status=='cancelled'
        assert result(b.store,ident) is None
        assert b.store.messages(b.session,role='player')[1]==0
    asyncio.run(run())


def test_shared_worker_executes_private_consults_and_read_returns_result(human):
    b=human
    async def run():
        row=await b.human.consult(b.gm,b.session,'scene',consultation(b),'rid')
        await b.agents.drain(b.session)
        view=await b.agents.read(b.gm,b.session,row['action_id'][7:],'rid')
        assert view['status']=='completed' and view['result']['visibility']=='gm'
        assert len(b.consult_calls)==1 and not b.remote.posts
    asyncio.run(run())


def test_cancellation_during_final_authorization_does_not_leave_running(human):
    b=human
    original=b.human.validate_consult
    count=0
    async def validate(*args):
        nonlocal count
        value=await original(*args)
        count+=1
        if count==5:
            # enqueue, preflight, before/after HTTP, then final commit authorization.
            row=b.store.list_actions(b.session)[0][0]
            b.store.request_cancel(b.session,row['action_id'][7:],b.gm['sub'],str(uuid4()))
        return value
    b.human.validate_consult=validate
    async def run():
        row=await b.human.consult(b.gm,b.session,'scene',consultation(b),'rid');ident=row['action_id'][7:]
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session,ident).status=='cancelled'
        assert result(b.store,ident) is None
    asyncio.run(run())


def test_revoked_during_final_commit_authorization_never_saves_proposal(human):
    b=human
    original=b.human.validate_consult
    count=0
    async def validate(*args):
        nonlocal count
        count+=1
        if count==5:
            b.hub.revoked.add(b.gm['sub'])
        return await original(*args)
    b.human.validate_consult=validate
    async def run():
        row=await b.human.consult(b.gm,b.session,'scene',consultation(b),'rid');ident=row['action_id'][7:]
        await b.agents.drain(b.session)
        assert result(b.store,ident) is None
        assert b.store.get_action(b.session,ident).status!='completed'
        assert b.store.messages(b.session,role='player')[1]==0
    asyncio.run(run())


def test_consult_absolute_deadline_leaves_unknown_receipt_uncertain(human):
    b=human
    b.human.timeout=.01
    async def slow(*args,**kwargs):
        await asyncio.sleep(.1)
        raise AssertionError('The total request deadline should cancel this body')
    b.remote.request=slow
    async def run():
        row=await b.human.consult(b.gm,b.session,'scene',consultation(b),'rid');ident=row['action_id'][7:]
        await asyncio.wait_for(b.agents.drain(b.session),1)
        assert b.store.get_action(b.session,ident).status=='uncertain'
        assert result(b.store,ident) is None
    asyncio.run(run())
