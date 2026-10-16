"""Authoritative combat with real hub, character, codex and rules contracts.

No RNG/authority doubles. Only image generation uses the fake media provider;
campaign binding and assignment both use real HTTP routes.
"""
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.battlemap_stack import EDITION, Stack, battlemap_seed, missing_reason


def test_combat_real_initiative_speed_visibility_and_restart(tmp_path):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    stack = Stack(tmp_path).start()
    try:
        battlemap_seed(stack)
        owner_codex = stack.user_token('admin', 'codex')
        for name, visibility in [('battle-wolf', 'players'), ('secret-wolf', 'gm')]:
            stack.api('codex', 'POST', '/api/v1/universes/aria/entities', owner_codex, json={
                'id': 'npc/' + name, 'type': 'npc', 'universe_id': 'universe/aria',
                'visibility': visibility, 'name': {'en': name}, 'body': {'en': 'Combat wolf'},
                'data': {'stat_block': {'base': {'ref': 'rules:monster/wolf', 'edition_id': EDITION}}}})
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
        with TestClient(create_app(settings)) as client:
            assert client.post(base + '/table', headers=gm).status_code == 201

            def state(auth=gm):
                response = client.get(base + '/state', headers=auth)
                assert response.status_code == 200, response.text
                return response.json()

            def command(**values):
                return {'operation_id': str(uuid4()), 'expected_version': state()['version'], **values}

            def post(suffix, body, auth=gm, status=200):
                response = client.post(base + suffix, headers=auth, json=body)
                assert response.status_code == status, response.text
                return response.json()

            response = client.patch(base + '/map', headers=gm,
                json=command(map={'width': 40, 'height': 40, 'cell_size': 32, 'distance_per_cell': 1.5, 'unit': 'm'}))
            assert response.status_code == 200, response.text
            character_ref = 'characters:character/' + stack.seed['character_id']
            for ref, visibility, name in [(character_ref, 'public', 'Elarion'),
                    ('codex:npc/battle-wolf', 'public', 'Wolf'), ('codex:npc/secret-wolf', 'gm', 'GM_SECRET_WOLF')]:
                post('/tokens', command(source_ref=ref, name={'en': name}, x=1, y=1, visibility=visibility))
            tokens = state()['tokens']
            own = next(token['id'] for token in tokens if token['source_ref'] == character_ref)
            hidden = next(token['id'] for token in tokens if token['visibility'] == 'gm')
            ids = [token['id'] for token in tokens]
            start = command(token_ids=ids)
            post('/combat/start', start, player, 403)
            receipt = post('/combat/start', start)
            assert post('/combat/start', start) == receipt
            initial = state()
            assert initial['phase'] == 'combat' and initial['combat']['round'] == 1
            order = initial['combat']['order']
            assert {entry['token_id'] for entry in order} == set(ids)
            assert len({entry['roll_id'] for entry in order}) == len(ids)
            assert all(entry['walk_speed_ft'] > 0 and entry['provenance'] for entry in order)
            own_entry = next(entry for entry in order if entry['token_id'] == own)
            wolf_entry = next(entry for entry in order if entry['token_id'] == hidden)
            assert wolf_entry['source_ref'] == 'codex:npc/secret-wolf'
            assert own_entry['source_ref'] == character_ref
            for _ in range(len(ids) + 1):
                current = state()
                public = state(player)
                assert 'GM_SECRET_WOLF' not in str(public) and 'secret-wolf' not in str(public)
                assert hidden not in str(public)
                if current['combat']['active_token_id'] == hidden:
                    assert public['combat']['active_token_id'] is None
                if current['combat']['active_token_id'] == own:
                    break
                # Even the assigned PC cannot move outside its active turn.
                post('/tokens/' + own.removeprefix('token/') + '/move', command(x=2, y=2), player, 409)
                post('/combat/next', command())
            else:
                pytest.fail('PC never received initiative')
            move_path = '/tokens/' + own.removeprefix('token/') + '/move'
            for coordinate in (2, 3):
                post(move_path, command(x=coordinate, y=coordinate), player)
            before_over = state()
            assert before_over['combat']['moved_ft'] == pytest.approx(3 / .3048)
            max_cells = int(own_entry['walk_speed_ft'] * .3048 / 1.5)
            assert max_cells >= 2
            post(move_path, command(x=3 + max_cells, y=3), player, 409)
            assert state() == before_over
            # Full initiative cycle resets the PC's movement budget.
            for _ in ids:
                post('/combat/next', command())
                active = state()['combat']['active_token_id']
                if active == hidden:
                    assert state(player)['combat']['active_token_id'] is None
            assert state()['combat']['active_token_id'] == own
            assert state()['combat']['moved_ft'] == 0
            post(move_path, command(x=3 + max_cells, y=3), player)
            post(move_path, command(x=35, y=35, override_speed=True), player, 403)
            before_override = state()['combat']['moved_ft']
            post(move_path, command(x=35, y=35, override_speed=True))
            assert state()['combat']['moved_ft'] == before_override
            move_events = client.get(base + '/events', headers=gm).json()['items']
            assert any(event.get('payload', {}).get('change') == {
                'type': 'token.move', 'placement_gm': True} for event in move_events)
            saved = state()
            saved_version = saved['version']
            roll_ids = {entry['roll_id'] for entry in order}
            rolls = client.get(base + '/rolls', headers=gm).json()
            assert {event['payload']['roll_id'] for event in rolls['items']} == roll_ids
            public_rolls = client.get(base + '/rolls', headers=player)
            assert public_rolls.status_code == 200 and wolf_entry['roll_id'] not in public_rolls.text
            public_events = client.get(base + '/events', headers=player)
            assert public_events.status_code == 200 and 'secret-wolf' not in public_events.text
            # One logical roll reaches the real hub journal under the same UUID.
            hub_headers = {'Authorization': 'Bearer ' + stack.user_token('admin', 'hub')}
            journal = []
            for _ in range(50):
                response = httpx.get(stack.urls['hub'] + base + '/journal', headers=hub_headers, timeout=10, trust_env=False)
                assert response.status_code == 200, response.text
                journal = response.json()['items']
                if roll_ids <= {row.get('data', {}).get('roll_id') for row in journal}:
                    break
                time.sleep(.1)
            roll_rows = [row for row in journal if row.get('data', {}).get('roll_id') in roll_ids]
            assert len(roll_rows) == len(ids)
            assert all(row['sender_ref'] == 'service/table' and row['data']['roll_id'] == 'roll/' + row['event_id'] for row in roll_rows)
        with TestClient(create_app(settings)) as restarted:
            assert restarted.get(base + '/state', headers=gm).json() == saved
            assert restarted.post(base + '/combat/start', headers=gm, json=start).json() == receipt
            ending = {'operation_id': str(uuid4()), 'expected_version': saved_version}
            result = restarted.post(base + '/combat/end', headers=gm, json=ending)
            assert result.status_code == 200, result.text
            assert restarted.post(base + '/combat/end', headers=gm, json=ending).json() == result.json()
            final = restarted.get(base + '/state', headers=gm).json()
            assert final['phase'] == 'narrative' and final['combat'] is None
            assert restarted.get(base + '/rolls', headers=gm).json()['total'] == len(ids)
    finally:
        stack.stop()
