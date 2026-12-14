"""Optional real PostgreSQL: replicas, migrations and durable projections.

Only an explicitly marked disposable loopback database is accepted. Each test
owns one fresh schema; the fixture never drops databases or foreign schemas.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import os
from threading import Barrier
from time import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlmodel import Session, select

from rpg_table.actions import ActionCommand, Activity, AgentAction, AgentLink, AgentCancellation, AgentControl
from rpg_table.dice import RollCommand
from rpg_table.errors import TableError
from rpg_table.migrations import LATEST, VERSION
from rpg_table.preparation import TablePreparation
from rpg_table.state import State, Update
from rpg_table.store import (ChatEvent, ChatDetails, JournalDelivery, PersistentState, RollRecord,
    RoomRecord, SessionLifecycle, SessionSnapshot, StateEvent, Store, TokenIdentity)

MARKER='rpg-table disposable PostgreSQL integration tests'
BASE=(RoomRecord,ChatEvent,JournalDelivery,PersistentState,StateEvent,TokenIdentity,RollRecord)
ACTIVITY=(AgentLink,AgentAction,Activity,AgentCancellation,AgentControl)
LIFECYCLE=(SessionLifecycle,SessionSnapshot)


@dataclass
class Database:
    url: str = field(repr=False)
    stores: list = field(default_factory=list,repr=False)

    def store(self):
        store=Store(self.url)
        self.stores.append(store)
        return store


@pytest.fixture
def postgres():
    configured=os.environ.get('TABLE_TEST_POSTGRES_URL')
    if not configured:
        pytest.skip('TABLE_TEST_POSTGRES_URL requires a marked disposable PostgreSQL database')
    url=make_url(configured)
    if (url.drivername!='postgresql+psycopg' or url.host not in ('127.0.0.1','localhost','::1')
            or not url.database or not url.database.startswith('rpg_table_test_') or url.query):
        raise ValueError('Disposable loopback PostgreSQL URL with rpg_table_test_ database required')
    admin=create_engine(url)
    schema='table_test_'+uuid4().hex
    created=False
    database=None
    try:
        with admin.begin() as db:
            actual,marker=db.execute(text("SELECT current_database(),shobj_description(oid,'pg_database') FROM pg_database WHERE datname=current_database()" )).one()
            if actual!=url.database or marker!=MARKER:
                raise ValueError('Disposable PostgreSQL database marker required before schema creation')
            db.execute(text('CREATE SCHEMA '+schema))
            created=True
        scoped=url.update_query_dict({'options':'-csearch_path='+schema})
        database=Database(scoped.render_as_string(hide_password=False))
        yield database
    finally:
        if database:
            for store in database.stores:
                store.engine.dispose()
        if created:
            with admin.begin() as db:
                db.execute(text('DROP SCHEMA '+schema+' CASCADE'))
        admin.dispose()


def race(functions):
    barrier=Barrier(len(functions))
    def call(fn):
        barrier.wait(timeout=15)
        try:return fn()
        except TableError as exc:return exc.status
    with ThreadPoolExecutor(max_workers=len(functions)) as pool:
        return list(pool.map(call,functions))


def room(store):
    session,campaign=str(uuid4()),'campaign/'+str(uuid4())
    store.create(session,campaign)
    return session,campaign


def command(version=1):
    return Update(operation_id=uuid4(),expected_version=version,state=State.model_validate({'tokens':[
        {'id':'token/'+str(uuid4()),'source_ref':'codex:npc/public','name':{'fr':'Public'},'x':1,'y':1,'visibility':'public'},
        {'id':'token/'+str(uuid4()),'source_ref':'codex:monster/hidden','name':{'fr':'PRIVATE_GM_TOKEN'},'x':2,'y':2,'visibility':'gm'}]}))


def test_postgres_fresh_migrations_are_serialized_across_store_instances(postgres):
    # Two independent pools migrate the same empty schema simultaneously.
    stores=race([postgres.store,postgres.store])
    assert all(isinstance(store,Store) for store in stores)
    with stores[0].engine.connect() as db:
        assert db.execute(select(VERSION.c.version)).one()==(14,)
    names=set(inspect(stores[0].engine).get_table_names())
    assert names=={model.__tablename__ for model in (*BASE,*ACTIVITY,*LIFECYCLE)}|{'table_schema_version', ChatDetails.__tablename__, TablePreparation.__tablename__}
    session,campaign=room(stores[0])
    assert stores[1].snapshot(session,campaign)['version']==1


def test_postgres_migration_5_to_6_preserves_rows_and_json(postgres):
    engine=create_engine(postgres.url)
    session,campaign=str(uuid4()),'campaign/'+str(uuid4())
    previous=command().state.model_dump(mode='json')
    try:
        with engine.begin() as db:
            for model in BASE:model.__table__.create(db)
            VERSION.create(db)
            db.execute(VERSION.insert().values(id=1,version=5))
            db.execute(RoomRecord.__table__.insert().values(id=session,campaign_ref=campaign,version=8,seq=2))
            db.execute(PersistentState.__table__.insert().values(session_id=session,data=previous))
            db.execute(ChatEvent.__table__.insert().values(id=str(uuid4()),session_id=session,seq=1,
                actor_sub='user/alice',operation_id=str(uuid4()),text='Before upgrade',created_at='2026-10-18T00:00:00Z'))
            db.execute(JournalDelivery.__table__.insert().values(event_id='old-event',session_id=session,
                entry={'text':'Before upgrade','data':{'nested':[1,True,None]}},status='pending',attempts=3,next_attempt=42))
        upgraded=postgres.store()
        assert upgraded.snapshot(session,campaign,'gm')==previous|{'version':8,'last_seq':2}
        assert upgraded.messages(session)[0][0]['payload']['text']=='Before upgrade'
        assert upgraded.pending(41)==[]
        pending=upgraded.pending(42)
        assert len(pending)==1 and pending[0].attempts==3 and pending[0].entry['data']['nested']==[1,True,None]
        with upgraded.engine.connect() as db:assert db.execute(select(VERSION.c.version)).scalar()==LATEST
        assert {model.__tablename__ for model in ACTIVITY}<=set(inspect(upgraded.engine).get_table_names())
    finally:engine.dispose()


def test_postgres_cas_idempotence_namespace_and_outbox_survive_restart(postgres):
    first,second=postgres.store(),postgres.store()
    session,campaign=room(first)
    choices=[command(),command()]
    outcomes=race([lambda:first.update_state(session,campaign,'user/gm',choices[0],{}),
                   lambda:second.update_state(session,campaign,'user/gm',choices[1],{})])
    assert outcomes.count(409)==1
    winner=next(result for result in outcomes if isinstance(result,tuple))[0]
    original=next(item for item in choices if str(item.operation_id)==winner['payload']['operation_id'])
    assert second.update_state(session,campaign,'user/gm',original,{})==(winner,False)
    assert first.snapshot(session,campaign,'gm')['version']==2
    assert len(second.snapshot(session,campaign)['tokens'])==1
    assert 'PRIVATE_GM_TOKEN' not in str(second.messages(session))
    collision=RollCommand(operation_id=original.operation_id,expression='1d20')
    with pytest.raises(TableError) as error:second.roll(session,campaign,'user/gm',collision)
    assert error.value.status==409
    roll=RollCommand(operation_id=uuid4(),expression='2d6+3',visibility='gm',reason='PRIVATE_GM_ROLL')
    rolls=race([lambda:first.roll(session,campaign,'user/gm',roll),lambda:second.roll(session,campaign,'user/gm',roll)])
    assert sorted(result[1] for result in rolls)==[False,True]
    assert rolls[0][0]==rolls[1][0]
    receipt=rolls[0][0]
    with pytest.raises(TableError) as error:
        second.roll(session,campaign,'user/gm',roll.model_copy(update={'expression':'3d6+3'}))
    assert error.value.status==409
    # A token id already adopted in this room cannot become another room's token.
    another,other_campaign=room(first)
    with pytest.raises(TableError) as error:second.update_state(another,other_campaign,'user/gm',original,{})
    assert error.value.status==409 and second.snapshot(another,other_campaign)['version']==1
    for store in (first,second):store.engine.dispose()
    restarted=postgres.store()
    assert restarted.roll(session,campaign,'user/gm',roll)==(receipt,False)
    assert restarted.rolls(session)==([],0)
    assert restarted.rolls(session,'gm')[1]==1
    events,total=restarted.messages(session,role='gm')
    assert total==2 and [event['seq'] for event in events]==[1,2]
    assert restarted.messages(session,role='player')[1]==1
    assert 'PRIVATE_GM_' not in str(restarted.messages(session,role='player'))
    pending=restarted.pending(0)
    assert len(pending)==1 and pending[0].event_id==receipt['event_id']
    assert pending[0].entry['data']['roll_id']==receipt['payload']['roll_id']
    restarted.delivery(receipt['event_id'],now=10)
    assert restarted.pending(11)==[] and len(restarted.pending(12))==1
    restarted.delivery(receipt['event_id'],sent=True,now=12)
    assert postgres.store().delivery_status(receipt['event_id'])=='sent'
    assert restarted.pending(10000)==[]


def test_postgres_fifo_claim_is_exclusive_and_recovery_blocks_next_action(postgres):
    first,second=postgres.store(),postgres.store()
    session,campaign=room(first)
    actor={'sub':'user/alice'}
    action=ActionCommand(operation_id=uuid4(),character_ref='characters:character/'+str(uuid4()),text='First')
    submitted=race([lambda:first.enqueue_action(session,campaign,actor,action),
                    lambda:second.enqueue_action(session,campaign,actor,action)])
    assert submitted[0][0].id==submitted[1][0].id
    assert sum(event is not None for row,event in submitted)==1
    one=submitted[0][0]
    two,_=second.enqueue_action(session,campaign,{'sub':'user/bob'},
        action.model_copy(update={'operation_id':uuid4(),'text':'PRIVATE_GM_ACTION'}),visibility='gm')
    claimed=race([lambda:first.claim_action(session),lambda:second.claim_action(session)])
    assert sum(row is None for row in claimed)==1
    assert next(row.id for row in claimed if row is not None)==one.id
    assert first.claim_action(session) is None
    first.update_action(one.id,status='completed')
    assert second.claim_action(session).id==two.id
    frame={'turn_id':str(uuid4()),'seq':1,'event':'narration','visibility':'gm','data':{'text':'PRIVATE_GM_NARRATION'}}
    appended=race([lambda:first.append_agent_event(two.id,frame),lambda:second.append_agent_event(two.id,frame)])
    assert sum(event is None for event in appended)==1
    with pytest.raises(TableError) as error:
        second.roll(session,campaign,'user/alice',RollCommand(operation_id=action.operation_id,expression='1d6'))
    assert error.value.status==409
    for store in (first,second):store.engine.dispose()
    restarted=postgres.store()
    restarted.recover_actions()
    assert restarted.get_action(session,two.id).status=='uncertain'
    assert restarted.claim_action(session) is None
    assert restarted.append_agent_event(two.id,frame) is None
    player,total=restarted.messages(session,role='player')
    assert total==2 and 'PRIVATE_GM' not in str(player)
    gm,total_gm=restarted.messages(session,role='gm')
    assert total_gm==4 and [event['seq'] for event in gm]==[1,2,3,4]
    assert len(restarted.pending(0))==1 and restarted.pending(0)[0].entry['visibility']=='gm'
    assert restarted.list_actions(session,role='player')[1]==1


def test_postgres_control_narration_media_receipts_and_json_filter_after_restart(postgres):
    from rpg_table.actions import RosterSync
    from rpg_table.human import Narration, publish
    from rpg_table.media_events import MediaEvents, Publication
    from rpg_table.realtime import Rooms
    first,second=postgres.store(),postgres.store()
    session,campaign=room(first)
    actor={'sub':'user/gm','scope':['table:write'],'exp':time()+900}
    roster=RosterSync(operation_id=uuid4(),expected_roster_revision=1)
    assert first.reserve_control(session,actor['sub'],roster) is None
    response={'operation_id':str(roster.operation_id),'roster_revision':2,'characters':['characters:character/'+str(uuid4())]}
    first.complete_control(session,actor['sub'],str(roster.operation_id),response)
    assert second.reserve_control(session,actor['sub'],roster)==response
    changed=roster.model_copy(update={'expected_roster_revision':2})
    with pytest.raises(TableError) as error:second.reserve_control(session,actor['sub'],changed)
    assert error.value.status==409
    narration=Narration(operation_id=uuid4(),text='Public durable narration')
    published=race([lambda:publish(first,session,campaign,actor['sub'],narration),
                    lambda:publish(second,session,campaign,actor['sub'],narration)])
    assert published[0][0]==published[1][0]
    assert sum(event is not None for receipt,event in published)==1
    media=MediaEvents(Rooms(None,None,first))
    asset='media:asset/'+str(uuid4())
    publication=Publication(operation_id=uuid4(),asset_ref=asset,kind='scene',visibility='gm')
    metadata={'asset_ref':asset,'kind':'scene','mime':'image/png','size_bytes':1024,
        'license':{'attribution':'PG integration fixture'},'text':'PRIVATE_GM_MEDIA'}
    receipt,event=media.persist(session,campaign,actor,publication,metadata)
    assert event['seq']==2
    # Failure must roll back all sequence, receipt and outbox mutations.
    with pytest.raises(TableError) as error:
        media.persist(session,campaign,actor,publication.model_copy(update={'kind':'token'}),metadata)
    assert error.value.status==409
    assert second.snapshot(session,campaign,'gm')['last_seq']==2
    for store in (first,second):store.engine.dispose()
    restarted=postgres.store()
    assert restarted.reserve_control(session,actor['sub'],roster)==response
    assert publish(restarted,session,campaign,actor['sub'],narration)==(published[0][0],None)
    media=MediaEvents(Rooms(None,None,restarted))
    assert media.persist(session,campaign,actor,publication,metadata)==(receipt,None)
    # Exercise the production JSON ->> lookup, visibility filter and SQL count.
    rows,total=media.publications(session,'gm',asset_ref=asset)
    assert total==1 and rows[0].payload==metadata
    assert media.publications(session,'player',asset_ref=asset)==([],0)
    assert media.publications(session,'gm',asset_ref='media:asset/'+str(uuid4()))==([],0)
    assert restarted.messages(session,role='player')[1]==1
    assert 'PRIVATE_GM' not in str(restarted.messages(session,role='player'))
    pending=restarted.pending(0)
    assert len(pending)==2 and {row.entry['type'] for row in pending}=={'message','narration'}


def test_postgres_unversioned_initial_schema_is_adopted_without_losing_chat(postgres):
    engine=create_engine(postgres.url)
    session,campaign,ident=str(uuid4()),'campaign/'+str(uuid4()),str(uuid4())
    try:
        with engine.begin() as db:
            for model in (RoomRecord,ChatEvent,JournalDelivery):model.__table__.create(db)
            db.execute(RoomRecord.__table__.insert().values(id=session,campaign_ref=campaign,version=1,seq=1))
            db.execute(ChatEvent.__table__.insert().values(id=ident,session_id=session,seq=1,
                actor_sub='user/alice',operation_id=str(uuid4()),text='Legacy chat',created_at='2026-10-18T00:00:00Z'))
            db.execute(JournalDelivery.__table__.insert().values(event_id=ident,session_id=session,
                entry={'text':'Legacy chat'},status='sent',attempts=1,next_attempt=0))
        adopted=postgres.store()
        assert adopted.messages(session)[0][0]['payload']['text']=='Legacy chat'
        assert adopted.snapshot(session,campaign)['last_seq']==1
        assert adopted.delivery_status(ident)=='sent' and adopted.pending(0)==[]
        with adopted.engine.connect() as db:assert db.execute(select(VERSION.c.version)).scalar()==LATEST
    finally:engine.dispose()


def test_postgres_chat_channels_keep_legacy_and_off_topic_separate(postgres):
    first, second = postgres.store(), postgres.store()
    session, campaign = room(first)
    operation = str(uuid4())
    public, created = first.chat(session, campaign, 'user/alice', operation, 'The door opens', author_role='player')
    assert created and public['payload']['channel'] == 'adventure'
    assert second.chat(session, campaign, 'user/alice', operation, 'The door opens') == (public, False)
    with pytest.raises(TableError) as error:
        second.chat(session, campaign, 'user/alice', operation, 'The door opens', channel='ooc')
    assert error.value.status == 409
    off_topic, created = second.chat(session, campaign, 'user/gm', str(uuid4()), 'Pause for tea', channel='ooc', author_role='gm')
    assert created and off_topic['payload']['author_role'] == 'gm'
    assert first.delivery_status(off_topic['event_id']) == 'not_applicable'
    assert [r.entry['text'] for r in first.pending(0)] == ['The door opens']
    assert first.chat_history(session, 'ooc')['items'] == [off_topic]
    assert first.chat_history(session, 'adventure')['items'] == [public]
    assert first.chat_history(session, 'adventure', before_seq=public['seq'])['items'] == []
