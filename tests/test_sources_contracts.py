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


@pytest.mark.anyio
async def test_codex_map_walls_are_read_in_full_with_the_table_service_token(tmp_path):
    """CDC Murs, portes, vision (lot 3): the walls of a codex map, secrets and difficulties included, for the GM's table."""
    secret = tmp_path / 'secret'
    secret.write_text('x' * 64)
    secret.chmod(0o600)
    context = {'campaign_ref': 'campaign/example', 'universe_ref': 'codex:universe/aria', 'edition_id': 'srd-5.2.1'}
    walls = [{'id': f'w{n}', 'kind': 'wall', 'c': [0, 0, 1, 1], 'door': None, 'secret': False, 'dc': None,
              'discovered': False} for n in range(4000)]
    answers = {'map/donjon': {'id': 'map/donjon', 'universe_id': 'universe/aria', 'walls': walls},
               'map/autre': {'id': 'map/autre', 'universe_id': 'universe/other', 'walls': walls},
               'map/joueurs': {'id': 'map/joueurs', 'universe_id': 'universe/aria'}}
    seen = []

    def upstream(request):
        if request.url.host == 'hub.example':
            return httpx.Response(200, json={'access_token': 'codex-token', 'expires_in': 300})
        seen.append((request.url.path, dict(request.url.params), request.headers['authorization']))
        return httpx.Response(200, json=answers['map/' + request.url.path.rsplit('/', 1)[1]])
    settings = SimpleNamespace(development=False, hub_origin='https://hub.example', hub_secret_file=secret,
        media_origin='https://media.example', characters_origin='https://characters.example', codex_origin='https://codex.example',
        rules_origin='https://rules.example')
    sources = Sources(settings, transport=httpx.MockTransport(upstream))
    assert await sources.map_walls('codex:map/donjon', context, 'rid') == walls  # about 450 KB: above the NPC bound
    assert seen[0] == ('/api/v1/universes/aria/maps/donjon', {'campaign_ref': 'campaign/example'}, 'Bearer codex-token')
    for ref, status in (('codex:map/autre', 422), ('codex:map/joueurs', 503), ('codex:npc/donjon', 422), ('map/donjon', 422)):
        with pytest.raises(TableError) as error:
            await sources.map_walls(ref, context, 'rid')
        assert error.value.status == status, ref
