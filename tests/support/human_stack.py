"""Actual human-GM table runtime and sibling HTTP/MCP services.

This helper only controls the LLM script; JWTs, authority, state and dice are real.
"""
from contextlib import contextmanager
import json
import os
import subprocess
import threading
from time import monotonic, sleep
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from rpg_table.api.app import create_app
from rpg_table.config import Settings
from tests.support.battlemap_stack import ROOT, Stack, free_port, missing_reason


@contextmanager
def human_world(folder):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    stack = Stack(folder).start()
    server = process = thread = None
    try:
        assert stack.hub_cmd(op='configure_services', origins=stack.urls) == {'ok': True}
        setup = stack.hub_cmd(op='table_setup')
        stack.seed.update(setup)
        ref = 'characters:character/' + stack.seed['character_id']
        assert stack.hub_cmd(op='assign_character', session_id=setup['session_id'], character_ref=ref) == {'ok': True}
        credentials = stack.hub_cmd(op='agents_setup')
        codex_token = stack.user_token('admin', 'codex')
        stack.api('codex', 'POST', '/api/v1/universes/aria/service-grants', codex_token,
            json={'service_sub': 'service/table', 'campaign_ref': stack.hub['campaign_id'], 'operations': ['read']})
        hub_token = stack.user_token('admin', 'hub')
        campaign_path = '/api/v1/campaigns/' + stack.hub['campaign_id'].removeprefix('campaign/')
        campaign = stack.api('hub', 'GET', campaign_path, hub_token).json()
        switched = stack.api('hub', 'PATCH', campaign_path, hub_token,
            json={'names': campaign['names'], 'gm_type': 'human', 'expected_version': campaign['version']})
        assert switched.json()['gm_type'] == 'human'
        secret = folder / 'table.secret'
        secret.touch(mode=0o600)
        secret.write_text(credentials['table_secret'])
        table_port, gm_port = free_port(), free_port()
        table_url, gm_url = f'http://127.0.0.1:{table_port}', f'http://127.0.0.1:{gm_port}'
        settings = Settings(database_url='sqlite:///' + str(folder / 'table.sqlite'), development=True,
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
        env = {name.upper() + '_MCP_URL': stack.urls[name] + '/mcp' for name in ('rules', 'characters', 'codex', 'media')}
        env.update(TABLE_MCP_URL=table_url + '/mcp', GM_AGENTS_HUB_URL=stack.urls['hub'],
            GM_AGENTS_HUB_SECRET=credentials['gm_secret'], LLM_PROVIDER='fake', GM_AGENTS_ENV='dev',
            GM_AGENTS_MEDIA='off', GM_AGENTS_DATABASE_URL='sqlite:///' + str(folder / 'gm.sqlite'))
        log = folder / 'human-gm.log'
        process = subprocess.Popen([str(ROOT / 'rpg-gm-agents' / '.venv' / 'bin' / 'python'),
            str(ROOT / 'rpg-table' / 'tests' / 'support' / 'agents_gm.py')],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log.open('w'), text=True,
            cwd=folder, env=dict(os.environ, PYTHONPATH=str(ROOT / 'rpg-gm-agents')))

        def send(values):
            process.stdin.write(json.dumps(values) + '\n')
            process.stdin.flush()
            line = process.stdout.readline()
            assert line, log.read_text()[-2000:]
            return json.loads(line)

        assert send({'env': env, 'port': gm_port, 'character_ref': ref}) == {'ready': True}
        gm = {'Authorization': 'Bearer ' + stack.user_token('admin', 'table')}
        player = {'Authorization': 'Bearer ' + stack.user_token('alice', 'table')}
        with httpx.Client(base_url=table_url, timeout=20, trust_env=False) as client:
            yield SimpleNamespace(stack=stack, app=app, settings=settings, client=client, gm=gm, player=player,
                base='/api/v1/sessions/' + setup['session_id'], table_url=table_url,
                gm_url=gm_url, ref=ref, llm=lambda **command: send(command), hub_token=hub_token)
    finally:
        if process is not None:
            process.terminate()
            process.wait(timeout=10)
        if server is not None:
            server.should_exit = True
            thread.join(timeout=10)
        stack.stop()
