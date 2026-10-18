"""Player -> real table HTTP/WS -> real gm SSE -> real MCP dice/effects.

Only the gm language model and image byte generation are scripted. Table HTTP,
WS and MCP deliberately share one app/runtime; shared storage alone is not proof.
"""
import json
import os
import subprocess
import threading
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest
import uvicorn
from websockets.sync.client import connect

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.battlemap_stack import ROOT, Stack, battlemap_seed, free_port, missing_reason


def test_agents_real_actions_sse_dice_journal_cancel_and_replay(tmp_path):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    gm_python = ROOT / 'rpg-gm-agents' / '.venv' / 'bin' / 'python'
    if not gm_python.exists():
        pytest.skip('rpg-gm-agents runtime absent')
    stack = Stack(tmp_path).start()
    server = None
    gm_process = None
    try:
        battlemap_seed(stack)
        credentials = stack.hub_cmd(op='agents_setup')
        secret = tmp_path / 'table.secret'
        secret.touch(mode=0o600)
        secret.write_text(credentials['table_secret'])
        table_port, gm_port = free_port(), free_port()
        table_url, gm_url = f'http://127.0.0.1:{table_port}', f'http://127.0.0.1:{gm_port}'
        settings = Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
            issuer=stack.urls['hub'], jwks_url=stack.urls['hub'] + '/.well-known/jwks.json',
            hub_origin=stack.urls['hub'], hub_secret_file=secret, gm_agents_origin=gm_url,
            allowed_origins=(table_url,),
            **{name + '_origin': stack.urls[name] for name in ('characters', 'codex', 'media', 'rules')})
        app = create_app(settings)
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=table_port, log_level='error', access_log=False))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = monotonic() + 10
        while not server.started and monotonic() < deadline:
            sleep(.02)
        assert server.started
        ref = 'characters:character/' + stack.seed['character_id']
        env = {name.upper() + '_MCP_URL': stack.urls[name] + '/mcp' for name in ('rules', 'characters', 'codex', 'media')}
        env.update(TABLE_MCP_URL=table_url + '/mcp', GM_AGENTS_HUB_URL=stack.urls['hub'],
            GM_AGENTS_HUB_SECRET=credentials['gm_secret'], LLM_PROVIDER='fake', GM_AGENTS_ENV='dev',
            GM_AGENTS_MEDIA='off', GM_AGENTS_DATABASE_URL='sqlite:///' + str(tmp_path / 'gm.sqlite'))
        gm_log = tmp_path / 'agents-gm.log'
        gm_process = subprocess.Popen([str(gm_python), str(ROOT / 'rpg-table' / 'tests' / 'support' / 'agents_gm.py')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=gm_log.open('w'), text=True,
            cwd=tmp_path, env=dict(os.environ, PYTHONPATH=str(ROOT / 'rpg-gm-agents')))
        gm_process.stdin.write(json.dumps({'env': env, 'port': gm_port, 'character_ref': ref}) + '\n')
        gm_process.stdin.flush()
        line = gm_process.stdout.readline()
        assert line, gm_log.read_text()[-2000:]
        assert json.loads(line) == {'ready': True}

        def llm(**command):
            gm_process.stdin.write(json.dumps(command) + '\n')
            gm_process.stdin.flush()
            line = gm_process.stdout.readline()
            assert line, gm_log.read_text()[-2000:]
            return json.loads(line)

        gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
        player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
        base = '/api/v1/sessions/' + stack.seed['session_id']
        with httpx.Client(base_url=table_url, timeout=20, trust_env=False) as client:
            assert client.post(base + '/table', headers=gm).status_code == 201
            bind_command = {'operation_id': str(uuid4())}
            bound = client.post(base + '/agent-session', headers=gm, json=bind_command)
            assert bound.status_code in (200, 201), bound.text
            retry = client.post(base + '/agent-session', headers=gm, json=bind_command)
            assert retry.status_code in (200, 201) and retry.json() == bound.json(), retry.text
            assert client.get(base + '/agent-session', headers=gm).json() == bound.json()
            roster_path = base + '/agent-session/roster'
            roster = client.get(roster_path, headers=gm)
            assert roster.status_code == 200, roster.text
            assert roster.json()['table_session_id'] == stack.seed['session_id']
            assert roster.json()['character_refs'] == [ref]
            assert roster.json()['roster_revision'] == 1
            assert client.get(roster_path, headers=player).status_code == 403
            sync = {'operation_id': str(uuid4()), 'expected_roster_revision': roster.json()['roster_revision']}
            assert client.post(roster_path, headers=player, json=sync).status_code == 403
            synchronized = client.post(roster_path, headers=gm, json=sync)
            assert synchronized.status_code == 200, synchronized.text
            assert synchronized.json()['character_refs'] == [ref]
            assert synchronized.json()['operation_id'] == sync['operation_id']
            assert synchronized.json()['roster_revision'] == 2
            retried_sync = client.post(roster_path, headers=gm, json=sync)
            assert retried_sync.status_code == 200 and retried_sync.json() == synchronized.json(), retried_sync.text
            assert client.get(roster_path, headers=gm).json()['roster_revision'] == 2
            assert llm(op='script', cut_sse=True) == {'ok': True}
            action_command = {'operation_id': str(uuid4()), 'character_ref': ref, 'text': 'I cast Burning Hands.'}

            def action_view(action_id):
                response = client.get(base + '/actions/' + action_id.removeprefix('action/'), headers=player)
                assert response.status_code == 200, response.text
                assert 'GM_SECRET' not in response.text and 'stolen crown' not in response.text
                return response.json()

            def terminal(action_id, expected):
                deadline = monotonic() + 90
                while monotonic() < deadline:
                    value = action_view(action_id)
                    if value['status'] in ('completed', 'failed', 'cancelled'):
                        assert value['status'] == expected, value
                        return value
                    sleep(.04)
                pytest.fail('action did not terminate: ' + str(value))

            # Disconnect the player while the server continues the real gm SSE.
            with connect(table_url.replace('http:', 'ws:') + base + '/ws', additional_headers=player,
                         subprotocols=['rpg-table.v1']) as ws:
                ws.send(json.dumps({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}}))
                response = client.post(base + '/actions', headers=player, json=action_command)
                assert response.status_code == 202, response.text
                action_id = response.json()['action_id']
                live_events = []
                for _ in range(40):
                    event = json.loads(ws.recv(timeout=15))
                    live_events.append(event)
                    if event['type'] in ('action.running', 'agent.turn.started'):
                        break
                else:
                    pytest.fail('No live action event: ' + str(live_events))
            completed = terminal(action_id, 'completed')
            assert llm(op='calls')['sse_cuts'] == 1
            assert llm(op='calls')['turn_posts'] == 1
            calls = llm(op='calls')['calls']
            repeated = client.post(base + '/actions', headers=player, json=action_command)
            assert repeated.status_code in (200, 202) and repeated.json()['action_id'] == action_id
            assert terminal(action_id, 'completed') == completed
            assert llm(op='calls')['calls'] == calls
            assert llm(op='calls')['turn_posts'] == 1
            public = client.get(base + '/events', headers=player)
            assert public.status_code == 200, public.text
            assert 'PUBLIC_NARRATION' in public.text
            assert 'GM_SECRET' not in public.text and 'stolen crown' not in public.text
            events = public.json()['items']
            assert len({event['event_id'] for event in events}) == len(events)
            rolls = client.get(base + '/rolls', headers=gm).json()['items']
            assert len(rolls) == 1
            roll_id = rolls[0]['payload']['roll_id']
            with connect(table_url.replace('http:', 'ws:') + base + '/ws', additional_headers=player,
                         subprotocols=['rpg-table.v1']) as ws:
                ws.send(json.dumps({'v': 1, 'type': 'resume', 'request_id': str(uuid4()), 'payload': {'after_seq': 0}}))
                replayed = []
                for _ in range(80):
                    event = json.loads(ws.recv(timeout=15))
                    assert 'GM_SECRET' not in str(event) and 'stolen crown' not in str(event)
                    replayed.append(event)
                    if event['type'] == 'action.completed' and event['payload']['action_id'] == action_id:
                        break
                else:
                    pytest.fail('Missing replayed terminal')
                assert any('PUBLIC_NARRATION' in str(event) for event in replayed)
            assert llm(op='calls')['calls'] == calls

            # Cancellation waits for the already committed real character heal.
            assert llm(op='script', heal=True) == {'ok': True}
            cancel_command = dict(action_command, operation_id=str(uuid4()), text='I drink a healing potion.')
            response = client.post(base + '/actions', headers=player, json=cancel_command)
            assert response.status_code == 202, response.text
            cancel_id = response.json()['action_id']
            character_token = stack.user_token('alice', 'characters')
            deadline = monotonic() + 25
            while monotonic() < deadline:
                sheet = stack.api('characters', 'GET', '/api/v1/characters/' + stack.seed['character_id'], character_token).json()
                if sheet['state']['hp_current'] > stack.seed['hp_after_seed']:
                    break
                assert action_view(cancel_id)['status'] not in ('failed', 'cancelled')
                sleep(.04)
            assert sheet['state']['hp_current'] > stack.seed['hp_after_seed']
            cancel = {'operation_id': str(uuid4())}
            response = client.request('DELETE', base + '/actions/' + cancel_id.removeprefix('action/'), headers=player, json=cancel)
            assert response.status_code in (200, 202), response.text
            cancelled = terminal(cancel_id, 'cancelled')
            repeated = client.request('DELETE', base + '/actions/' + cancel_id.removeprefix('action/'), headers=player, json=cancel)
            assert repeated.status_code in (200, 202), repeated.text
            after = stack.api('characters', 'GET', '/api/v1/characters/' + stack.seed['character_id'], character_token).json()
            assert after['state']['hp_current'] == sheet['state']['hp_current']
            assert after['version'] == sheet['version']
            public = client.get(base + '/events', headers=player)
            assert 'NEVER_NARRATE_CANCELLED' not in public.text and 'GM_SECRET' not in public.text
            calls = llm(op='calls')['calls']
            assert client.post(base + '/actions', headers=player, json=cancel_command).json()['action_id'] == cancel_id
            assert action_view(cancel_id) == cancelled and llm(op='calls')['calls'] == calls
            hub_token = stack.user_token('admin', 'hub')
            deadline = monotonic() + 10
            while monotonic() < deadline:
                journal = stack.api('hub', 'GET', base + '/journal', hub_token).json()['items']
                if any('PUBLIC_NARRATION' in str(row) for row in journal):
                    break
                sleep(.05)
            assert any('PUBLIC_NARRATION' in str(row) for row in journal)
            assert len({row['event_id'] for row in journal}) == len(journal)
            assert sum(row.get('data', {}).get('roll_id') == roll_id for row in journal) == 1
    finally:
        if gm_process is not None:
            gm_process.terminate()
            gm_process.wait(timeout=10)
        if server is not None:
            server.should_exit = True
            thread.join(timeout=10)
        stack.stop()
