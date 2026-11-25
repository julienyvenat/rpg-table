"""Local browser invariants; real signed Hub exchanges are covered separately."""
import asyncio
import base64
import hashlib
import json
from time import time
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.browser import canonical, digest
from rpg_table.config import Settings
from rpg_table.errors import TableError


@pytest.fixture
def browser_app(tmp_path):
    origin='http://127.0.0.1:8090'
    app=create_app(Settings(database_url='sqlite:///'+str(tmp_path/'table.sqlite'),development=True,
        allowed_origins=(origin,),hub_origin='http://127.0.0.1:8091'))
    tokens={'secret-server-token':{'sub':'user/alice','token_use':'user','scope':['table:read','table:state','table:write'],
        'campaigns':{},'exp':int(time())+900}}
    async def verify(token):
        if token not in tokens or tokens[token]['exp']<=time():
            raise TableError(401)
        return tokens[token]
    app.state.identity.verify=verify
    return app,origin,tokens


def test_pkce_browser_binding_consumed_callback_and_no_jwt_leak(browser_app):
    app,origin,tokens=browser_app
    browser=app.state.browser
    exchanges=[]
    def transport(request):
        body=json.loads(request.content); exchanges.append(body)
        assert request.url.path=='/oauth/token' and 'origin' not in request.headers
        challenge=base64.urlsafe_b64encode(hashlib.sha256(body['code_verifier'].encode()).digest()).decode().rstrip('=')
        assert challenge==expected_challenge
        assert body['redirect_uri']==origin+'/auth/callback' and body['client_id']=='table'
        return httpx.Response(200,json={'access_token':'secret-server-token','token_type':'Bearer','expires_in':900})
    browser.transport=httpx.MockTransport(transport)
    with TestClient(app,base_url=origin) as client:
        path='/sessions/'+str(uuid4())
        assert client.get('/auth/manual',params={'return_to':'https://evil.invalid'}).status_code==422
        login=client.get('/auth/manual',params={'return_to':path})
        nonce=client.cookies.get(browser.login_cookie)
        fields={'csrf_token':browser.csrf(nonce),'return_to':path}
        assert client.post('/auth/start',data=fields,headers={'Origin':'https://evil.invalid'}).status_code==403
        start=client.post('/auth/start',data=fields,headers={'Origin':origin},follow_redirects=False)
        assert start.status_code==303
        args=parse_qs(urlsplit(start.headers['location']).query)
        expected_challenge=args['code_challenge'][0]
        assert args['code_challenge_method']==['S256'] and len(expected_challenge)==43
        callback={'code':'C'*43,'state':args['state'][0]}
        # Another browser cannot exchange this pending authorization.
        other=TestClient(app,base_url=origin)
        assert other.get('/auth/callback',params=callback).status_code==403
        assert not exchanges
        assert client.get('/auth/callback',params={**callback,'state':'X'*43}).status_code==403
        result=client.get('/auth/callback',params=callback,follow_redirects=False)
        assert result.status_code==303 and result.headers['location']==path
        assert len(exchanges)==1 and 'secret-server-token' not in result.text+str(result.headers)
        assert 'httponly' in result.headers['set-cookie'].lower()
        me=client.get('/auth/me')
        assert me.status_code==200 and me.headers['cache-control']=='no-store'
        assert 'secret-server-token' not in me.text and set(me.json())=={'subject','expires_at','csrf_token','hub_origin'}
        assert client.get('/auth/callback',params=callback).status_code==403
        assert len(exchanges)==1
        # Main cookie alone cannot perform state changes; both CSRF and exact Origin.
        assert client.post('/api/v1/sessions/'+str(uuid4())+'/table',json={}).status_code==403
        assert client.post('/auth/logout',data={'csrf_token':me.json()['csrf_token']},headers={'Origin':'https://evil.invalid'}).status_code==403
        actor=asyncio.run(browser.principal(client.cookies.get(browser.cookie)))
        assert actor['_browser_key']==digest(client.cookies.get(browser.cookie))
        assert 'secret-server-token' not in json.dumps(actor)
        result=client.post('/auth/logout',data={'csrf_token':me.json()['csrf_token']},headers={'Origin':origin},follow_redirects=False)
        assert result.status_code==303 and client.get('/auth/me').status_code==401
        with pytest.raises(TableError):
            asyncio.run(browser.validate_actor(actor))


def test_expiration_cookie_security_origin_and_backend_bearer(browser_app):
    app,origin,tokens=browser_app
    b=app.state.browser
    value='opaque-session'
    with b.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(value),'secret-server-token','user/alice',time()+900))
    with TestClient(app,base_url=origin) as client:
        client.cookies.set(b.cookie,value)
        assert client.get('/auth/me').status_code==200
        tokens['secret-server-token']['exp']=int(time())-1
        assert client.get('/auth/me').status_code==401
        assert client.get('/sessions/'+str(uuid4()),follow_redirects=False).status_code==303
        tokens['secret-server-token']['exp']=int(time())+900
        # Mixing browser cookies or an Origin with a bearer is forbidden.
        headers={'Authorization':'Bearer secret-server-token'}
        assert client.get('/api/v1/sessions/'+str(uuid4())+'/state',headers=headers).status_code==401
        client.cookies.clear()
        assert client.get('/api/v1/sessions/'+str(uuid4())+'/state',headers=headers|{'Origin':origin}).status_code==401
        async def authorize(*args,**kwargs):
            raise TableError(404)
        app.state.hub.authorize=authorize
        assert client.get('/api/v1/sessions/'+str(uuid4())+'/state',headers=headers).status_code==404
    prod=create_app(Settings(database_url='sqlite:///:memory:'))
    with TestClient(prod,base_url='https://table.jdr.yvenat.eu') as client:
        response=client.get('/auth/login',follow_redirects=False)
        assert response.status_code==303 and 'code_challenge_method=S256' in response.headers['location']
        assert '__Host-rpg-login=' in response.headers['set-cookie']
        assert 'Secure' in response.headers['set-cookie'] and 'Domain=' not in response.headers['set-cookie']
    for bad in ('//evil.invalid','/sessions/../','/sessions/'+str(uuid4())+'?next=/','/sessions/00000000-0000-0000-0000-00000000000z'):
        with pytest.raises((TableError,ValueError)):
            canonical(bad)

@pytest.mark.parametrize('override',[None,{'sub':'user/bob'},{'aud':'rpg-table'}, {'purpose':'other'},
    {'session_ref':'session/00000000-0000-4000-8000-000000000000'}, {'scope':['hub:read']},
    {'browser_ref':'invalid'}, {'character_ref':'characters:character/not-a-uuid'}])
def test_presence_signed_user_grant_is_bound_to_main_subject_session_and_scope(browser_app,override,tmp_path):
    import jwt
    from rpg_kit.jwks import AsyncJwksCache
    from cryptography.hazmat.primitives.asymmetric import rsa
    app,origin,tokens=browser_app
    b=app.state.browser
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    public=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    public.update(kid='browser-test',alg='RS256',use='sig')
    (tmp_path/'jwks.json').write_text(json.dumps({'keys':[public]}))
    app.state.identity.cache=AsyncJwksCache(file=tmp_path/'jwks.json',development=True)
    fake_verify=app.state.identity.verify
    del app.state.identity.verify
    real_verify=app.state.identity.verify  # RS256 réel contre le JWKS ci-dessus pour l'audience rpg-hub
    async def verify(token,audience='rpg-table'):
        return await (real_verify(token,audience) if audience=='rpg-hub' else fake_verify(token))
    app.state.identity.verify=verify
    cookie='local-main-cookie'
    session=str(uuid4())
    with b.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),'secret-server-token','user/alice',time()+900))
    pending,url=b.begin('/sessions/'+session,main_cookie=cookie,presence=True)
    args=parse_qs(urlsplit(url).query)
    claims={'iss':b.settings.issuer,'aud':'rpg-hub','sub':'user/alice','token_use':'user','scope':['hub:state'],
        'roles':['user'],'campaigns':{},'iat':int(time()),'nbf':int(time()),'exp':int(time())+900,'jti':str(uuid4()),
        'purpose':'table_presence','session_ref':'session/'+session,'browser_ref':'a'*64,
        'character_ref':'characters:character/'+str(uuid4())}
    claims.update(override or {})
    token=jwt.encode(claims,key,algorithm='RS256',headers={'typ':'at+jwt','kid':'browser-test'})
    calls=[]
    async def exchange(method,path,rid,*,token=None,body=None):
        calls.append((method,path,token,body))
        if path=='/oauth/token':
            assert body['client_id']=='table-presence' and body['session_ref']=='session/'+session
            assert body['redirect_uri']==origin+'/auth/presence/callback'
            return {'access_token':signed_token,'token_type':'Bearer'}
        assert method=='PUT' and path=='/api/v1/sessions/'+session+'/presence'
        assert token==signed_token and body=={'character_ref':claims['character_ref']}
        return {'expires_in':90}
    signed_token=token
    b.request=exchange
    async def run():
        if override:
            with pytest.raises(TableError):
                await b.callback(pending,args['state'][0],'C'*43,'rid',main_cookie=cookie,presence=True)
            assert not b.presence_ready(cookie,session)
        else:
            assert await b.callback(pending,args['state'][0],'C'*43,'rid',main_cookie=cookie,presence=True)==(None,'/sessions/'+session)
            assert b.presence_ready(cookie,session)
            await asyncio.gather(*[b.heartbeat(cookie,session,'rid') for _ in range(5)])
            assert len(calls)==2  # One exchange, one throttled current-browser heartbeat.
            actor=await b.principal(cookie)
            actor['_browser_session_id']=session
            await b.validate_actor(actor)
            b.logout(cookie)
            with pytest.raises(TableError):
                await b.validate_actor(actor)
    asyncio.run(run())


def test_logout_wins_during_verification_and_websocket_rejects_foreign_origin(browser_app):
    from starlette.websockets import WebSocketDisconnect
    app,origin,tokens=browser_app
    b=app.state.browser
    cookie='session-in-flight'
    with b.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),'secret-server-token','user/alice',time()+900))
    async def verify(token):
        b.logout(cookie)
        return tokens[token]
    app.state.identity.verify=verify
    with pytest.raises(TableError):
        asyncio.run(b.principal(cookie))
    with TestClient(app,base_url=origin) as client:
        client.cookies.set(b.cookie,cookie)
        for headers in ({'Origin':'https://foreign.invalid'}, {'Origin':origin,'Authorization':'Bearer secret-server-token'}):
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect('/api/v1/sessions/'+str(uuid4())+'/ws',headers=headers,subprotocols=['rpg-table.v1']):
                    pass


def test_heartbeat_does_not_report_success_after_inflight_logout(browser_app):
    app,origin,tokens=browser_app
    b=app.state.browser
    cookie='inflight-heartbeat'
    session=str(uuid4())
    with b.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)',(digest(cookie),'secret-server-token','user/alice',time()+900))
        db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',
            (digest(cookie),'session/'+session,'server-presence-token','user/alice',None,time()+900))
    async def request(*args,**kwargs):
        b.logout(cookie)
        return {'expires_in':90}
    b.request=request
    with pytest.raises(TableError) as error:
        asyncio.run(b.heartbeat(cookie,session,'rid'))
    assert error.value.status==401 and not b.presence_ready(cookie,session)
