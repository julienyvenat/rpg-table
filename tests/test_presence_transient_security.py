"""Independent outage/race checks; cached presence never replaces live authority."""
import asyncio
import json
from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlmodel import Session

from rpg_table.browser import digest
from rpg_table.errors import TableError
from rpg_table.realtime import Peer
from tests.test_browser import browser_app
from tests.test_browser_revocation import signed_browser
from tests.test_rooms import live,path


def seeded(browser_app):
    app,_,_=browser_app;browser=app.state.browser
    cookie='security-presence';ident=str(uuid4());expires=time()+300
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),'secret-server-token','user/alice',expires))
        db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',(digest(cookie),'session/'+ident,'old-presence-token','user/alice',None,expires))
    return app,browser,cookie,ident,expires


@pytest.mark.parametrize('status',[429,500,503])
def test_preserved_grant_still_expires_without_successful_heartbeat(browser_app,status):
    _,browser,cookie,ident,expires=seeded(browser_app)
    async def unavailable(*args,**kwargs):raise TableError(status)
    browser.request=unavailable
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==status
    with browser.db() as db:
        row=db.execute('SELECT expires,last_heartbeat FROM browser_presence').fetchone()
        assert row['expires']==expires and row['last_heartbeat']==0
        db.execute('UPDATE browser_presence SET expires=?',(time()-1,))
    assert not browser.presence_ready(cookie,ident)
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==401


def test_old_success_cannot_update_replaced_presence_grant(browser_app):
    _,browser,cookie,ident,expires=seeded(browser_app)
    async def replacement(*args,**kwargs):
        with browser.db() as db:db.execute("UPDATE browser_presence SET token='new-grant',last_heartbeat=0")
        return {'expires_in':90}
    browser.request=replacement
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==401
    with browser.db() as db:
        row=db.execute('SELECT token,expires,last_heartbeat FROM browser_presence').fetchone()
        assert row['token']=='new-grant' and row['expires']==expires and row['last_heartbeat']==0


def test_logout_wins_over_transient_heartbeat_without_resurrection(browser_app):
    _,browser,cookie,ident,_=seeded(browser_app)
    async def logged_out(*args,**kwargs):browser.logout(cookie);raise TableError(503)
    browser.request=logged_out
    with pytest.raises(TableError):asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert not browser.presence_ready(cookie,ident)
    with pytest.raises(TableError) as error:asyncio.run(browser.principal(cookie))
    assert error.value.status==401


def test_main_session_expiry_during_ack_still_blocks_success(browser_app):
    _,browser,cookie,ident,_=seeded(browser_app)
    async def expired(*args,**kwargs):
        with browser.db() as db:db.execute('UPDATE browser_session SET expires=?',(time()-1,))
        return {'expires_in':90}
    browser.request=expired
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==401
    with browser.db() as db:assert db.execute('SELECT last_heartbeat FROM browser_presence').fetchone()[0]==0


def test_preserved_browser_presence_does_not_bypass_revoked_real_hub_membership(live):
    from rpg_hub.core.campaigns import Membership
    browser,cookie=signed_browser(live)
    with browser.db() as db:
        db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',(digest(cookie),'session/'+live.session_id,'presence-grant',live.gm.id,None,time()+300))
    async def unavailable(*args,**kwargs):raise TableError(503)
    browser.request=unavailable
    with pytest.raises(TableError):asyncio.run(browser.heartbeat(cookie,live.session_id,'rid'))
    assert browser.presence_ready(cookie,live.session_id)
    with Session(live.accounts.engine) as db:
        row=db.get(Membership,(live.campaign.id,live.gm.id));row.active=False;db.add(row);db.commit()
    live.client.cookies.set(browser.cookie,cookie)
    response=live.client.get(path(live,'state'))
    assert response.status_code==404


@pytest.mark.parametrize('mode,expected',[('temporary',1013),('revoked',1008)])
def test_sender_never_delivers_cached_data_without_current_authority(live,mode,expected):
    from rpg_hub.core.campaigns import Membership
    browser,cookie=signed_browser(live);sent=[];closed=[]
    if mode=='revoked':
        with Session(live.accounts.engine) as db:
            row=db.get(Membership,(live.campaign.id,live.gm.id));row.active=False;db.add(row);db.commit()
    else:
        async def down(*args,**kwargs):raise TableError(503)
        live.app.state.hub.membership=down
    async def send_json(value):sent.append(value)
    async def close(*,code):closed.append(code)
    async def run():
        actor=await browser.principal(cookie)
        peer=Peer(SimpleNamespace(send_json=send_json,close=close),actor,live.session_id,role='gm')
        peer.queue.put_nowait({'v':1,'type':'chat.message','payload':{'text':'Must not be delivered'}})
        await asyncio.wait_for(live.app.state.rooms.sender(peer),timeout=5)
    asyncio.run(run())
    assert sent==[] and closed==[expected]


@pytest.mark.parametrize('mode,expected',[('idle_timeout',1013),('invalid_resume',1008)])
def test_connection_classifies_temporary_wait_separately_from_invalid_input(live,mode,expected):
    closed=[]
    async def accept(**kwargs):pass
    async def close(*,code):closed.append(code)
    async def receive():
        if mode=='idle_timeout':raise asyncio.TimeoutError()
        return {'type':'websocket.receive','text':json.dumps({'v':1,'type':'resume','request_id':str(uuid4()),'payload':{'after_seq':-1}})}
    socket=SimpleNamespace(headers={'authorization':'Bearer '+live.tokens['gm']},query_params={},
        scope={'subprotocols':['rpg-table.v1']},accept=accept,close=close,receive=receive)
    asyncio.run(live.app.state.rooms.connect(socket,live.session_id))
    assert closed==[expected]


def test_main_expiry_while_waiting_for_heartbeat_lock_cannot_use_throttled_success(browser_app):
    _,browser,cookie,ident,_=seeded(browser_app)
    async def run():
        lock=asyncio.Lock();await lock.acquire();browser.locks[(digest(cookie),ident)]=lock
        pending=asyncio.create_task(browser.heartbeat(cookie,ident,'rid'))
        await asyncio.sleep(0)
        with browser.db() as db:
            db.execute('UPDATE browser_session SET expires=?',(time()-1,))
            db.execute('UPDATE browser_presence SET last_heartbeat=?',(time(),))
        lock.release()
        with pytest.raises(TableError) as error:await pending
        assert error.value.status==401
    asyncio.run(run())
