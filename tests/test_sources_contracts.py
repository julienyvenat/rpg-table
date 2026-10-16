"""Unit contract failures; real service integration is exercised separately."""
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from rpg_table.errors import TableError
from rpg_table.sources import Sources


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
async def test_audience_bound_media_and_public_visibility(tmp_path):
    secret = tmp_path / 'secret'
    secret.write_text('x' * 64)
    secret.chmod(0o600)
    ident = str(uuid4())
    context = {'campaign_ref': 'campaign/example', 'universe_ref': 'codex:universe/example', 'edition_id': 'srd-5.2.1'}
    revealed = False
    issued = []

    def upstream(request):
        if request.url.host == 'hub.example':
            import json
            body = json.loads(request.content)
            issued.append(body)
            assert body['service'] == 'table'
            assert body['audience'] == 'rpg-media'
            assert body['scopes'] == ['media:read']
            return httpx.Response(200, json={'access_token': 'media-token', 'expires_in': 300})
        assert request.headers['authorization'] == 'Bearer media-token'
        if request.url.path.endswith('/file'):
            return httpx.Response(200, content=b'image', headers={'content-type': 'image/png'})
        return httpx.Response(200, json={'id': 'asset/' + ident, 'type': 'battlemap', 'mime': 'image/png',
            'universe_ref': context['universe_ref'], 'campaign_ref': context['campaign_ref'],
            'revealed': revealed, 'url': '/api/v1/assets/' + ident + '/file'})

    settings = SimpleNamespace(hub_origin='https://hub.example', hub_secret_file=secret,
        development=False, media_origin='https://media.example')
    sources = Sources(settings, transport=httpx.MockTransport(upstream))
    ref = 'media:asset/' + ident
    with pytest.raises(TableError) as failure:
        await sources.asset(ref, context, 'request', public=True, kind='battlemap')
    assert failure.value.status == 422
    revealed = True
    assert await sources.file(ref, context, 'request', public=True, kind='battlemap') == (b'image', 'image/png')
    assert len(issued) == 1
    with pytest.raises(TableError) as failure:
        await sources.asset('media:asset/not-a-uuid', context, 'request')
    assert failure.value.status == 422


@pytest.mark.anyio
async def test_npc_rejects_nonexistent_codex_monster_contract():
    settings = SimpleNamespace(hub_origin='https://hub.example', hub_secret_file=None, development=False)
    sources = Sources(settings)
    with pytest.raises(TableError) as failure:
        await sources.npc('codex:monster/goblin', {}, 'request')
    assert failure.value.status == 422
