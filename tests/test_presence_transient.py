"""Presence authority survives outages without minting leases or bypassing guards."""
import asyncio
from time import time
from uuid import uuid4
import pytest
from rpg_table.browser import digest
from rpg_table.errors import TableError
from tests.test_browser import browser_app


def seeded(browser_app):
    app,origin,tokens=browser_app
    browser=app.state.browser;cookie='transient-presence';ident=str(uuid4());expiry=time()+500
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),'secret-server-token','user/alice',expiry))
        db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',(digest(cookie),'session/'+ident,'presence-token','user/alice',None,expiry))
    return browser,cookie,ident,expiry


@pytest.mark.parametrize('status',[429,500,503])
def test_transient_heartbeat_preserves_grant_and_original_deadlines_then_recovers(browser_app,status):
    browser,cookie,ident,expiry=seeded(browser_app)
    async def unavailable(*args,**kwargs):raise TableError(status)
    browser.request=unavailable
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==status and browser.presence_ready(cookie,ident)
    with browser.db() as db:
        row=db.execute('SELECT expires,last_heartbeat FROM browser_presence').fetchone()
        assert row['expires']==expiry and row['last_heartbeat']==0
    async def available(*args,**kwargs):return {'expires_in':90}
    browser.request=available
    assert asyncio.run(browser.heartbeat(cookie,ident,'rid'))['status']=='present'
    with browser.db() as db:
        row=db.execute('SELECT expires,last_heartbeat FROM browser_presence').fetchone()
        assert row['expires']==expiry and row['last_heartbeat']>0


@pytest.mark.parametrize('status',[401,403,404,409,422])
def test_definitive_refusal_revokes_only_presence(browser_app,status):
    browser,cookie,ident,_=seeded(browser_app)
    async def refused(*args,**kwargs):raise TableError(status)
    browser.request=refused
    with pytest.raises(TableError):asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert not browser.presence_ready(cookie,ident)
    assert asyncio.run(browser.principal(cookie))['sub']=='user/alice'


def test_expiration_while_hub_heartbeat_is_in_flight_is_not_a_success(browser_app):
    browser,cookie,ident,_=seeded(browser_app)
    async def expires(*args,**kwargs):
        with browser.db() as db:db.execute('UPDATE browser_presence SET expires=?',(time()-1,))
        return {'expires_in':90}
    browser.request=expires
    with pytest.raises(TableError) as error:asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert error.value.status==401 and not browser.presence_ready(cookie,ident)


def test_old_inflight_refusal_does_not_delete_a_new_presence_grant(browser_app):
    browser,cookie,ident,_=seeded(browser_app)
    async def renew(*args,**kwargs):
        with browser.db() as db:db.execute("UPDATE browser_presence SET token='new-presence-token'")
        raise TableError(401)
    browser.request=renew
    with pytest.raises(TableError):asyncio.run(browser.heartbeat(cookie,ident,'rid'))
    assert browser.presence_ready(cookie,ident)
    with browser.db() as db:assert db.execute('SELECT token FROM browser_presence').fetchone()['token']=='new-presence-token'
