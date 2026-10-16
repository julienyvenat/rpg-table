"""Hub JWTs and production source clients against five real sibling services.

The only fake provider generates image bytes; authority is never mocked.
See battlemap_seed for the historical character campaign association limitation.
"""
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.battlemap_stack import Stack, battlemap_seed, missing_reason
from tests.test_rooms import resume, until


def test_battlemap_real_services_authority_persistence_and_secrets(tmp_path):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    stack = Stack(tmp_path).start()
    try:
        battlemap_seed(stack)
        secret = tmp_path / 'table.secret'
        secret.touch(mode=0o600)
        secret.write_text(stack.seed['table_secret'])
        settings = Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
            issuer=stack.urls['hub'], jwks_url=stack.urls['hub'] + '/.well-known/jwks.json',
            hub_origin=stack.urls['hub'], hub_secret_file=secret,
            **{name + '_origin': stack.urls[name] for name in ('characters', 'codex', 'media', 'rules')})
        gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
        player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
        base = '/api/v1/sessions/' + stack.seed['session_id']
        app = create_app(settings)
        with TestClient(app) as client:
            assert client.post(base + '/table', headers=gm).status_code == 201

            def version():
                return client.get(base + '/state', headers=gm).json()['version']

            def cmd(**values):
                return {'operation_id': str(uuid4()), 'expected_version': version(), **values}

            def checked(method, suffix, data, auth=gm):
                response = client.request(method, base + suffix, headers=auth, json=data)
                assert response.status_code == 200, response.text
                return response.json()

            map_values = {'asset_ref': stack.seed['map'], 'width': 15, 'height': 15,
                          'cell_size': 32, 'distance_per_cell': 5, 'unit': 'ft'}
            for invalid in ('concealed', 'wrong_universe', 'portrait'):
                response = client.patch(base + '/map', headers=gm,
                    json=cmd(map={**map_values, 'asset_ref': stack.seed[invalid]}))
                assert response.status_code == 422, (invalid, response.text)
                assert version() == 1
            checked('PATCH', '/map', cmd(map=map_values))
            ref = 'characters:character/' + stack.seed['character_id']
            character = {'source_ref': ref, 'name': {'en': 'Elarion'}, 'x': 1, 'y': 1, 'visibility': 'public'}
            checked('POST', '/tokens', cmd(**character))
            for npc, visibility, name in [('innkeeper', 'public', 'Innkeeper'), ('secret-spy', 'gm', 'GM_SECRET_SPY')]:
                checked('POST', '/tokens', cmd(source_ref='codex:npc/' + npc, name={'en': name},
                                              x=3, y=3, visibility=visibility))
            state = client.get(base + '/state', headers=gm).json()
            assert len(state['tokens']) == 3
            own = next(t for t in state['tokens'] if t['source_ref'] == ref)['id'].removeprefix('token/')
            npc = next(t for t in state['tokens'] if t['source_ref'] == 'codex:npc/innkeeper')['id'].removeprefix('token/')
            hidden = next(t for t in state['tokens'] if t['visibility'] == 'gm')['id'].removeprefix('token/')
            public = client.get(base + '/state', headers=player)
            assert public.status_code == 200 and len(public.json()['tokens']) == 2
            assert 'GM_SECRET' not in public.text and 'secret-spy' not in public.text
            asset = stack.seed['map'].split('/')[-1]
            raw = client.get(base + '/assets/' + asset + '/file', headers=player)
            assert raw.status_code == 200 and raw.headers['content-type'].startswith('image/png')
            assert raw.content.startswith(b'\x89PNG')
            concealed = stack.seed['concealed'].split('/')[-1]
            assert client.get(base + '/assets/' + concealed + '/file', headers=player).status_code == 404
            for ident, status in [(npc, 403), (hidden, 404)]:
                denied = client.post(base + '/tokens/' + ident + '/move', headers=player, json=cmd(x=2, y=2))
                assert denied.status_code == status, denied.text
            assert client.post(base + '/tokens', headers=player, json=cmd(**character)).status_code == 403
            with client.websocket_connect(base + '/ws', headers=player, subprotocols=['rpg-table.v1']) as ws:
                resume(ws)
                until(ws, 'presence.updated')
                move = cmd(x=2, y=2)
                receipt = checked('POST', '/tokens/' + own + '/move', move, player)
                broadcast = until(ws, 'state.updated')
                assert 'GM_SECRET' not in str(broadcast) and 'secret-spy' not in str(broadcast)
                assert checked('POST', '/tokens/' + own + '/move', move, player) == receipt
                collision = dict(move, x=4)
                assert client.post(base + '/tokens/' + own + '/move', headers=player, json=collision).status_code == 409
            # Concurrent commands use one real persisted version and one must lose.
            concurrent_version = version()
            commands = [{'operation_id': str(uuid4()), 'expected_version': concurrent_version, 'x': x, 'y': 2} for x in (4, 5)]
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda body: client.post(base + '/tokens/' + own + '/move', headers=player, json=body), commands))
            assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
            final_state = client.get(base + '/state', headers=gm).json()
            winner = commands[next(i for i, r in enumerate(results) if r.status_code == 200)]
            winning_receipt = next(r.json() for r in results if r.status_code == 200)
        with TestClient(create_app(settings)) as restarted:
            assert restarted.get(base + '/state', headers=gm).json() == final_state
            assert restarted.post(base + '/tokens/' + own + '/move', headers=player, json=winner).json() == winning_receipt
            journal = restarted.get(base + '/events', headers=player)
            assert journal.status_code == 200 and 'GM_SECRET' not in journal.text and 'secret-spy' not in journal.text
            # Revocation is read from media again; the already displayed map is
            # neither a reusable authorization nor permission for a new move.
            media_token = stack.user_token('admin', 'media')
            metadata = stack.api('media', 'GET', '/api/v1/assets/' + asset, media_token).json()
            stack.api('media', 'PATCH', '/api/v1/assets/' + asset + '/visibility', media_token,
                json={'revealed': False, 'operation_id': str(uuid4()),
                      'expected_version': metadata['visibility_version']})
            assert restarted.get(base + '/assets/' + asset + '/file', headers=player).status_code == 404
            unpublished_move = {'operation_id': str(uuid4()), 'expected_version': final_state['version'], 'x': 6, 'y': 2}
            refused = restarted.post(base + '/tokens/' + own + '/move', headers=player, json=unpublished_move)
            assert refused.status_code == 422, refused.text
            assert restarted.get(base + '/state', headers=gm).json() == final_state
            # An old valid JWT cannot move after actual hub roster removal.
            assert stack.hub_cmd(op='leave_roster', session_id=stack.seed['session_id']) == {'ok': True}
            stale = {'operation_id': str(uuid4()), 'expected_version': final_state['version'], 'x': 6, 'y': 2}
            denied = restarted.post(base + '/tokens/' + own + '/move', headers=player, json=stale)
            assert denied.status_code == 404, denied.text
            assert restarted.get(base + '/state', headers=gm).json() == final_state
    finally:
        stack.stop()
