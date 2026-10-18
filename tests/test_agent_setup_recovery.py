"""A browser reload must recover the durable upstream creation receipt."""
import asyncio
from copy import deepcopy
from uuid import uuid4

import pytest
from sqlmodel import Session

from rpg_table.actions import AgentLink
from rpg_table.agents import Agents
from rpg_table.errors import TableError
from tests.test_agents import bridge


def pending(b):
    # Simulate a process that died before the POST response was recorded locally.
    with Session(b.store.engine) as db:
        row=db.get(AgentLink,b.session)
        row.status='pending';row.gm_session_id=None
        db.add(row);db.commit()
    return b.store.agent_link(b.session)


def test_reload_and_current_replacement_gm_adopt_existing_without_another_post(bridge):
    b=bridge;link=pending(b);remote_id=str(uuid4());calls=[]
    async def request(method,path,rid,*,body=None,subject=None):
        calls.append((method,path,subject))
        assert method=='GET' and path=='/table-sessions/'+b.session
        return dict(link.request,id=remote_id)
    b.remote.request=request
    replacement=b.gm|{'sub':'replacement-gm'}
    async def run():
        # A new controller represents the browser/server having discarded all local UI state.
        agents=Agents(b.agents.rooms,b.remote)
        value=await agents.reconcile_setup(replacement,b.session,'rid')
        assert value['status']=='ready' and value['gm_session_id']==remote_id
        assert await agents.reconcile_setup(replacement,b.session,'rid')==value
        assert calls==[('GET','/table-sessions/'+b.session,'replacement-gm')]
        assert b.store.agent_link(b.session).request==link.request
    asyncio.run(run())


def test_missing_remote_retries_only_original_creation_body_and_actor(bridge):
    b=bridge;link=pending(b);bodies=[];remote_id=str(uuid4())
    async def request(method,path,rid,*,body=None,subject=None):
        if method=='GET':raise TableError(404)
        bodies.append(deepcopy(body))
        return dict(body,id=remote_id)
    b.remote.request=request
    async def run():
        with pytest.raises(TableError) as error:
            await b.agents.reconcile_setup(b.gm|{'sub':'replacement-gm'},b.session,'rid')
        assert error.value.status==409 and not bodies
        await b.agents.reconcile_setup(b.gm,b.session,'rid')
        assert bodies==[link.request]
    asyncio.run(run())


@pytest.mark.parametrize('failure',['player','service','revoked','changed_context','bad_binding','late_revocation','late_context','unavailable'])
def test_recovery_never_bypasses_authorization_or_adopts_invalid_binding(bridge,failure):
    b=bridge;link=pending(b);actor=b.gm;calls=[]
    async def request(method,path,rid,*,body=None,subject=None):
        calls.append(method)
        if failure=='unavailable':raise TableError(503)
        value=dict(link.request,id=str(uuid4()))
        if failure=='bad_binding':value['table_session_id']=str(uuid4())
        if failure=='late_revocation':b.hub.revoked.add(actor['sub'])
        if failure=='late_context':b.hub.context['edition_id']='other-edition'
        return value
    b.remote.request=request
    if failure=='player':actor=b.alice
    if failure=='service':actor=b.gm|{'token_use':'service'}
    if failure=='revoked':b.hub.revoked.add(actor['sub'])
    if failure=='changed_context':b.hub.context['universe_ref']='codex:universe/other'
    async def run():
        with pytest.raises(TableError):await b.agents.reconcile_setup(actor,b.session,'rid')
        assert b.store.agent_link(b.session).status=='pending'
        assert 'POST' not in calls
    asyncio.run(run())


from tests.test_rooms import live, auth, path

def test_rest_recovery_is_a_gm_command_and_reuses_the_durable_receipt(live):
    app=live.app;session=live.session_id
    ref='characters:character/'+str(uuid4())
    body={'table_session_id':session,'operation_id':str(uuid4()),'subject_sub':'original',
        'campaign_ref':'unused','universe_ref':'unused','edition_id':'unused','character_refs':[ref],'lang':'fr'}
    # Obtain the actual authority context, never fabricate a campaign binding.
    async def context():
        actor=await app.state.identity.verify(live.tokens['gm'])
        value=await app.state.hub.authorize(actor,session,'rid',permission='write',gm=True)
        return actor,value
    actor,value=asyncio.run(context())
    body.update({k:value[k] for k in ('campaign_ref','universe_ref','edition_id')})
    body['subject_sub']=actor['sub']
    app.state.store.reserve_link(session,actor['sub'],str(uuid4()),body)
    calls=[];remote_id=str(uuid4())
    async def request(method,route,rid,*,body=None,subject=None):
        calls.append((method,route))
        return dict(app.state.store.agent_link(session).request,id=remote_id)
    app.state.agents.client.request=request
    endpoint=path(live,'agent-session/reconcile')
    assert live.client.post(endpoint,headers=auth(live,'alice'),json={}).status_code==403
    assert live.client.post(endpoint,headers=auth(live)|{'Origin':'https://evil.invalid'},json={}).status_code==401
    result=live.client.post(endpoint,headers=auth(live),json={})
    assert result.status_code==200 and result.json()['gm_session_id']==remote_id
    assert live.client.post(endpoint,headers=auth(live),json={}).json()==result.json()
    assert calls==[('GET','/table-sessions/'+session)]


@pytest.mark.parametrize('change',['logout','context'])
def test_not_found_lookup_revalidates_authority_before_retry_post(bridge,change):
    b=bridge;pending(b);calls=[]
    async def request(method,path,rid,*,body=None,subject=None):
        calls.append(method)
        if method=='GET':
            if change=='logout':b.hub.revoked.add(b.gm['sub'])
            else:b.hub.context['edition_id']='changed'
            raise TableError(404)
        pytest.fail('Creation must not run after authority changed during lookup')
    b.remote.request=request
    async def run():
        with pytest.raises(TableError):await b.agents.reconcile_setup(b.gm,b.session,'rid')
        assert calls==['GET'] and b.store.agent_link(b.session).status=='pending'
    asyncio.run(run())
