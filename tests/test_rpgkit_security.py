"""Sécurité d'identité portée par rpg-kit : JWKS, secret machine, contrôle d'appartenance, jeton stdio.

Chaque test échoue sur l'ancienne copie locale (0a33740) et passe avec rpg-kit.
"""
import json
import os
from time import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from rpg_table.auth import IdentityVerifier
from rpg_table.config import Settings
from rpg_table.errors import TableError
from rpg_table.hub import Hub
from rpg_table.mcp.server import create_mcp

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return 'asyncio'


def make_key(kid):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid=kid, alg='RS256', use='sig')
    return key, jwk


def user_token(key, kid, settings, audience='rpg-table'):
    now = int(time())
    claims = {'iss': settings.issuer, 'aud': audience, 'sub': 'user/alice', 'token_use': 'user', 'roles': ['user'],
        'campaigns': {}, 'scope': [audience.removeprefix('rpg-') + ':read'], 'iat': now, 'nbf': now,
        'exp': now + 600, 'jti': str(uuid4())}
    return jwt.encode(claims, key, algorithm='RS256', headers={'typ': 'at+jwt', 'kid': kid})


def jwks_transport(document):
    return httpx.MockTransport(lambda request: httpx.Response(200, json=document))


async def test_jwks_with_private_key_material_is_refused_as_a_whole():
    # Un JWKS qui contient du matériel privé (même sur une autre clé) n'est pas une source de confiance.
    settings = Settings()
    key, jwk = make_key('good')
    _, other = make_key('leaky')
    other['d'] = 'AQAB'
    token = user_token(key, 'good', settings)
    clean = IdentityVerifier(settings, transport=jwks_transport({'keys': [jwk]}))
    assert (await clean.verify(token))['sub'] == 'user/alice'
    leaky = IdentityVerifier(settings, transport=jwks_transport({'keys': [jwk, other]}))
    with pytest.raises(TableError) as error:
        await leaky.verify(token)
    assert error.value.status == 401


async def test_jwks_with_duplicate_kid_or_non_object_entries_is_refused():
    settings = Settings()
    key, jwk = make_key('good')
    token = user_token(key, 'good', settings)
    for keys in ([jwk, 'junk'], [jwk, dict(jwk, n='AQAB')]):
        verifier = IdentityVerifier(settings, transport=jwks_transport({'keys': keys}))
        with pytest.raises(TableError) as error:
            await verifier.verify(token)
        assert error.value.status == 401


async def test_oversized_jwks_is_refused():
    settings = Settings()
    key, jwk = make_key('good')
    padded = dict(jwk, padding='x' * 70000)
    verifier = IdentityVerifier(settings, transport=jwks_transport({'keys': [padded]}))
    with pytest.raises(TableError) as error:
        await verifier.verify(user_token(key, 'good', settings))
    assert error.value.status == 401


def secret_in(directory, mode, content='x' * 64):
    directory.mkdir(exist_ok=True)
    directory.chmod(mode)
    path = directory / 'table-hub.secret'
    path.write_text(content)
    path.chmod(0o600)
    return path


async def test_hub_secret_in_group_writable_directory_is_refused(tmp_path):
    issued = []

    def upstream(request):
        issued.append(json.loads(request.content))
        return httpx.Response(200, json={'access_token': 'machine-token', 'expires_in': 300})

    from rpg_table.sources import Sources

    def sources_for(secret):
        settings = SimpleNamespace(hub_origin='https://hub.example', hub_secret_file=secret, development=False,
            media_origin='https://media.example')
        return Sources(settings, transport=httpx.MockTransport(upstream))

    ok = secret_in(tmp_path / 'private', 0o700)
    assert await sources_for(ok)._token('media', 'rid') == 'machine-token'
    assert issued[0]['secret'] == 'x' * 64
    unsafe = secret_in(tmp_path / 'shared', 0o770)
    with pytest.raises(TableError) as error:
        await sources_for(unsafe)._token('media', 'rid')
    assert error.value.status == 503
    assert len(issued) == 1  # le secret n'est jamais envoyé


ACTOR = {'sub': 'user/gm', 'token_use': 'user', 'scope': ['table:read', 'table:state', 'table:write'],
    'campaigns': {}, 'exp': int(time()) + 600}


def hub_world(check_body):
    campaign, session = 'campaign/' + str(uuid4()), str(uuid4())
    # Fresh expiry per test: the module constant is computed at collection, and a long suite outlives it.
    actor = dict(ACTOR, campaigns={campaign: 'gm'}, exp=int(time()) + 600)
    seen = []

    def upstream(request):
        seen.append(request)
        if request.url.path == '/api/v1/auth/service-token':
            return httpx.Response(200, json={'access_token': 'machine-token', 'expires_in': 300})
        if request.url.path.endswith('/context'):
            return httpx.Response(200, json={'campaign_ref': campaign, 'session': {'id': 'session/' + session, 'state': 'running'},
                'participants': [], 'total': 0})
        assert request.url.path == '/api/v1/identity/check'
        return httpx.Response(200, json=check_body(campaign), headers={'content-type': 'application/json'})
    return campaign, session, actor, seen, httpx.MockTransport(upstream)


def make_hub(tmp_path, transport):
    return Hub(Settings(hub_secret_file=secret_in(tmp_path / 'p', 0o700)), transport=transport)


async def test_hub_membership_is_checked_and_request_id_forwarded(tmp_path):
    rid = str(uuid4())
    campaign, session, actor, seen, transport = hub_world(
        lambda c: {'subject': 'user/gm', 'campaign_ref': c, 'active': True, 'role': 'gm'})
    context = await make_hub(tmp_path, transport).authorize(actor, session, rid)
    assert context['role'] == 'gm'
    check = [r for r in seen if r.url.path == '/api/v1/identity/check'][0]
    assert check.headers['authorization'] == 'Bearer machine-token' and check.headers['x-request-id'] == rid
    assert dict(check.url.params) == {'subject': 'user/gm', 'campaign_ref': campaign}


async def test_oversized_hub_membership_answer_is_refused(tmp_path):
    campaign, session, actor, seen, transport = hub_world(
        lambda c: {'subject': 'user/gm', 'campaign_ref': c, 'active': True, 'role': 'gm', 'padding': 'x' * 40000})
    with pytest.raises(TableError) as error:
        await make_hub(tmp_path, transport).authorize(actor, session, str(uuid4()))
    assert error.value.status == 503


async def test_inconsistent_hub_membership_answer_is_unavailable_not_membership(tmp_path):
    # Un rôle sans appartenance active est une réponse invalide (503), pas un simple refus.
    campaign, session, actor, seen, transport = hub_world(
        lambda c: {'subject': 'user/gm', 'campaign_ref': c, 'active': False, 'role': 'gm'})
    with pytest.raises(TableError) as error:
        await make_hub(tmp_path, transport).authorize(actor, session, str(uuid4()))
    assert error.value.status == 503


async def test_inactive_member_is_not_found(tmp_path):
    campaign, session, actor, seen, transport = hub_world(
        lambda c: {'subject': 'user/gm', 'campaign_ref': c, 'active': False, 'role': None})
    with pytest.raises(TableError) as error:
        await make_hub(tmp_path, transport).authorize(actor, session, str(uuid4()))
    assert error.value.status == 404


async def test_stdio_token_in_group_writable_directory_is_refused(tmp_path, monkeypatch):
    server = create_mcp(transport='stdio')
    args = {'session_id': str(uuid4())}
    for mode, status in ((0o700, None), (0o770, 'unauthorized')):
        directory = tmp_path / oct(mode)
        directory.mkdir()
        directory.chmod(mode)
        token = directory / 'stdio.token'
        token.write_text('A' * 40)
        token.chmod(0o600)
        monkeypatch.setenv('RPG_TOKEN_FILE', str(token))
        monkeypatch.setenv('TABLE_SERVICE_ORIGIN', 'http://127.0.0.1:9')  # rien n'écoute : refus réseau = 500
        monkeypatch.setenv('TABLE_DEVELOPMENT', 'true')
        result = await server.call_tool('get_table_state', args)
        code = result.structured_content['error']['code'] if result.structured_content else None
        if status:
            assert code == status
        else:
            assert code != 'unauthorized'  # le fichier sûr est lu : l'échec vient du réseau, pas du jeton
