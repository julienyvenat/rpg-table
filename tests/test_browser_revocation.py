"""The local browser grant must remain current at the final Hub boundary."""
import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest

from rpg_table.browser import digest
from rpg_table.errors import TableError
from rpg_table.realtime import Peer
from tests.test_rooms import live, path


def signed_browser(live):
    """GM rights from the actual issuer; only the opaque local session is provisioned."""
    browser=live.app.state.browser
    cookie='revocation-test-browser'
    token=live.tokens['gm']
    claims=jwt.decode(token,options={'verify_signature':False})
    with browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',
            (digest(cookie),token,claims['sub'],claims['exp']))
    return browser,cookie


@pytest.mark.parametrize('suffix',['state','media','agent-session'])
def test_private_rest_reads_stop_when_local_logout_happens_during_hub_check(live,suffix):
    browser,cookie=signed_browser(live)
    live.client.cookies.set(browser.cookie,cookie)
    original=live.app.state.hub.request
    async def request(method,route,*args,**kwargs):
        value=await original(method,route,*args,**kwargs)
        if route=='/api/v1/identity/check':
            browser.logout(cookie)
        return value
    live.app.state.hub.request=request
    response=live.client.get(path(live,suffix))
    assert response.status_code==401
    assert live.app.state.store.messages(live.session_id)[1]==0


def test_roster_pagination_rechecks_local_session_without_serializing_actor(live):
    browser,cookie=signed_browser(live)
    hub=live.app.state.hub
    original=hub.request
    async def run():
        actor=await browser.principal(cookie)
        context=await hub.authorize(actor,live.session_id,'rid',permission='read')
        assert '_browser_key' not in json.dumps(context)
        # Force another real Hub page after the completed first authorization.
        context['total']=len(context['participants'])+1
        async def request(method,route,*args,**kwargs):
            value=await original(method,route,*args,**kwargs)
            browser.logout(cookie)
            return value
        hub.request=request
        with pytest.raises(TableError) as error:
            await hub.owners(context,live.session_id,'rid')
        assert error.value.status==401
    asyncio.run(run())


def test_sender_drops_event_if_browser_logout_occurs_during_hub_authorization(live):
    browser,cookie=signed_browser(live)
    hub=live.app.state.hub
    original=hub.request
    delivered,closed=[],[]
    async def request(method,route,*args,**kwargs):
        value=await original(method,route,*args,**kwargs)
        if route=='/api/v1/identity/check':
            browser.logout(cookie)
        return value
    async def send_json(value):
        delivered.append(value)
    async def close(*,code):
        closed.append(code)
    hub.request=request
    async def run():
        actor=await browser.principal(cookie)
        peer=Peer(SimpleNamespace(send_json=send_json,close=close),actor,live.session_id,role='gm')
        peer.queue.put_nowait({'v':1,'type':'chat.message','payload':{'text':'Do not deliver after logout'}})
        await asyncio.wait_for(live.app.state.rooms.sender(peer),timeout=5)
    asyncio.run(run())
    assert delivered==[] and closed==[1008]
