"""Independent channel/authority probes with real disposable Hub and issuer."""
from uuid import uuid4
import pytest
from sqlalchemy import text
from sqlmodel import Session, select
from starlette.websockets import WebSocketDisconnect
from rpg_table.migrations import LATEST
from rpg_table.actions import AgentAction
from rpg_table.store import ChatDetails, ChatEvent, JournalDelivery, Store
from tests.test_rooms import live, auth, path, resume, until


def send(live,who='alice',channel='adventure',value='A message',operation=None,**extra):
    return live.client.post(path(live,'chat'),headers=auth(live,who),json={'operation_id':operation or str(uuid4()),'text':value,'channel':channel,**extra})


def test_retry_binds_channel_and_text_but_is_author_scoped(live):
    op=str(uuid4());first=send(live,channel='ooc',operation=op)
    assert first.status_code==200,first.text
    assert first.json()['journal_status']=='not_applicable'
    assert send(live,channel='ooc',operation=op).json()==first.json()
    assert send(live,operation=op).status_code==409
    assert send(live,channel='ooc',value='changed',operation=op).status_code==409
    with Session(live.app.state.store.engine) as db:
        assert len(db.exec(select(ChatEvent)).all())==1
        assert len(db.exec(select(ChatDetails)).all())==1
        assert not db.exec(select(JournalDelivery)).all()
    assert send(live,who='bob',channel='ooc',operation=op).status_code==200


@pytest.mark.parametrize('extra',[{'actor_sub':'user/forged'},{'author_role':'gm'},{'character_ref':'characters:character/'+str(uuid4())},{'visibility':'gm'},{'channel':'private'}])
def test_cannot_forge_author_or_private_channel(live,extra):
    assert send(live,**extra).status_code==422
    assert live.client.get(path(live,'chat'),headers=auth(live)).json()['items']==[]


def test_two_players_gm_channels_replay_and_no_ai(live,monkeypatch):
    async def forbidden(*args,**kwargs):pytest.fail('Chat enqueued an AI action')
    monkeypatch.setattr(live.app.state.agents,'enqueue',forbidden)
    with live.client.websocket_connect(path(live),headers=auth(live,'bob'),subprotocols=['rpg-table.v1']) as bob:
        resume(bob)
        with live.client.websocket_connect(path(live),headers=auth(live),subprotocols=['rpg-table.v1']) as gm:
            resume(gm)
            first=send(live,channel='ooc',value='OUT_OF_CHARACTER');assert first.status_code==200
            b=until(bob,'chat.message');g=until(gm,'chat.message')
            assert b==g and b['payload']['channel']=='ooc'
            assert b['payload']['actor_sub']==live.alice.id and b['payload']['author_role']=='player'
            second=send(live,who='gm',value='GM roleplay');assert second.status_code==200
            assert until(bob,'chat.message')['payload']['author_role']=='gm'
    with live.client.websocket_connect(path(live),headers=auth(live,'alice'),subprotocols=['rpg-table.v1']) as alice:
        resume(alice);events=[until(alice,'chat.message'),until(alice,'chat.message')]
        assert [e['payload']['channel'] for e in events]==['ooc','adventure']
        assert [e['event_id'] for e in events]==[first.json()['event_id'],second.json()['event_id']]
    with Session(live.app.state.store.engine) as db:
        assert not db.exec(select(AgentAction)).all()
        rows=db.exec(select(JournalDelivery)).all()
        assert len(rows)==1 and rows[0].entry['text']=='GM roleplay'
        assert rows[0].entry['data']['channel']=='adventure'


def test_filter_before_pagination_and_strict_cursor(live):
    expected=[]
    for i in range(9):
        channel='ooc' if i%3 else 'adventure';result=send(live,channel=channel,value=str(i));assert result.status_code==200
        if channel=='ooc':expected.append(result.json()['event_id'])
    cursor=None;pages=[]
    while True:
        query={'channel':'ooc','limit':2}
        if cursor:query['before_seq']=cursor
        response=live.client.get(path(live,'chat'),headers=auth(live,'bob'),params=query);assert response.status_code==200,response.text
        page=response.json();assert all(e['payload']['channel']=='ooc' for e in page['items'])
        assert [e['seq'] for e in page['items']]==sorted(e['seq'] for e in page['items'])
        pages.append([e['event_id'] for e in page['items']]);cursor=page['next_before_seq']
        if cursor is None:break
        assert len(pages)<10
    assert [ident for page in reversed(pages) for ident in page]==expected
    assert live.client.get(path(live,'chat',live.other_id),headers=auth(live,'alice')).status_code==404
    assert live.client.get(path(live,'chat'),headers=auth(live,'outsider')).status_code==404


def test_revocation_blocks_read_write_and_delivery(live):
    from rpg_hub.core.campaigns import Membership
    with live.client.websocket_connect(path(live),headers=auth(live,'alice'),subprotocols=['rpg-table.v1']) as alice:
        resume(alice);until(alice,'presence.updated')
        with Session(live.accounts.engine) as db:
            row=db.get(Membership,(live.campaign.id,live.alice.id));row.active=False;db.add(row);db.commit()
        assert live.client.get(path(live,'chat'),headers=auth(live,'alice')).status_code==404
        assert send(live,channel='ooc').status_code==404
        assert send(live,who='gm',channel='ooc').status_code==200
        with pytest.raises(WebSocketDisconnect):alice.receive_json()


def test_legacy_upgrade_preserves_messages_and_retries(tmp_path):
    database='sqlite:///'+str(tmp_path/'old.sqlite');store=Store(database)
    sid=str(uuid4());campaign='campaign/'+str(uuid4());store.create(sid,campaign)
    op=str(uuid4());event,_=store.chat(sid,campaign,'user/legacy',op,'Old text')
    with store.engine.begin() as c:
        c.execute(text('DROP TABLE chatdetails'));c.execute(text('UPDATE table_schema_version SET version=6'))
    store.engine.dispose();upgraded=Store(database)
    items=upgraded.chat_history(sid,'adventure')['items']
    assert len(items)==1 and items[0]['event_id']==event['event_id']
    assert items[0]['payload']['text']=='Old text' and items[0]['payload']['channel']=='adventure'
    assert upgraded.chat_history(sid,'ooc')['items']==[]
    retried,created=upgraded.chat(sid,campaign,'user/legacy',op,'Old text')
    assert not created and retried['event_id']==event['event_id']
    with upgraded.engine.connect() as c:assert c.execute(text('SELECT version FROM table_schema_version')).scalar()==LATEST
    upgraded.engine.dispose()
