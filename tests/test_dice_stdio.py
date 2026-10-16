import asyncio
import os
import socket
import sys
from threading import Thread
from time import monotonic, sleep

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
import uvicorn

from tests.test_rooms import live


def test_real_stdio_reloads_private_token_and_keeps_protocol_stdout(live, tmp_path):
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0)); listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(live.hub, log_level='critical', access_log=False))
    thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
    thread.start()
    deadline = monotonic() + 10
    while not server.started and monotonic() < deadline:
        sleep(0.02)
    assert server.started
    token_file = tmp_path / 'stdio.token'
    token_file.write_text(live.tokens['gm']); token_file.chmod(0o600)
    env = dict(os.environ, TABLE_DEVELOPMENT='true', TABLE_DATABASE_URL=live.settings.database_url,
        TABLE_ISSUER='https://hub.jdr.yvenat.eu', TABLE_JWKS_URL=f'http://127.0.0.1:{port}/.well-known/jwks.json',
        TABLE_HUB_ORIGIN=f'http://127.0.0.1:{port}', TABLE_HUB_SECRET_FILE=str(live.settings.hub_secret_file),
        RPG_TOKEN_FILE=str(token_file))
    args = {'session_id': live.session_id, 'operation_id': '22310d35-319b-4e85-b986-14d34ac9b164', 'expression': '1d20+3 dis'}
    async def scenario(error_log):
        params = StdioServerParameters(command=sys.executable, args=['-m', 'rpg_table.cli', 'mcp'], env=env)
        async with Client(stdio_client(params, errlog=error_log)) as client:
            first = await client.call_tool('roll', args)
            assert not first.is_error, first
            assert len(first.structured_content['dice']) == 2
            token_file.write_text('INVALID_RELOADED_TOKEN')
            denied = await client.call_tool('roll', args)
            assert denied.is_error and denied.structured_content['error']['code'] == 'unauthorized'
            token_file.write_text(live.tokens['gm'])
            repeated = await client.call_tool('roll', args)
            assert repeated.structured_content['roll_id'] == first.structured_content['roll_id']
            state = await client.call_tool('get_table_state', {'session_id': live.session_id})
            assert state.structured_content['campaign_ref'] == live.campaign.id
    try:
        with (tmp_path / 'stdio.stderr').open('w+') as errors:
            asyncio.run(scenario(errors))
            errors.seek(0); logs = errors.read()
            assert live.tokens['gm'] not in logs and 'INVALID_RELOADED_TOKEN' not in logs
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
    assert not thread.is_alive()
