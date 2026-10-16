import asyncio
from dataclasses import replace
import json
import os
import socket
import sys
from threading import Thread
from time import monotonic, sleep

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client
import uvicorn
from websockets.asyncio.client import connect

from rpg_table.api.app import create_app
from tests.test_rooms import live


def start(app):
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0)); listener.listen()
    port = listener.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='critical', access_log=False))
    thread = Thread(target=server.run, kwargs={'sockets':[listener]}, daemon=True)
    thread.start()
    deadline = monotonic() + 10
    while not server.started and monotonic() < deadline:
        sleep(0.02)
    assert server.started
    return server, thread, listener, port


def test_real_stdio_reloads_private_token_and_broadcasts_to_http_room(live, tmp_path):
    hub_server = start(live.hub)
    origin = f'http://127.0.0.1:{hub_server[3]}'
    settings = replace(live.settings, development=True, hub_origin=origin, jwks_url=origin+'/.well-known/jwks.json')
    table_server = start(create_app(settings))
    token_file = tmp_path / 'stdio.token'
    token_file.write_text(live.tokens['gm']); token_file.chmod(0o600)
    env = dict(os.environ, TABLE_DEVELOPMENT='true', TABLE_SERVICE_ORIGIN=f'http://127.0.0.1:{table_server[3]}',
        RPG_TOKEN_FILE=str(token_file), TABLE_DATABASE_URL='sqlite:////NO_LOCAL_DB_SHOULD_OPEN/table.sqlite')
    args = {'session_id':live.session_id, 'operation_id':'22310d35-319b-4e85-b986-14d34ac9b164', 'expression':'1d20+3 dis'}
    async def scenario(error_log):
        params = StdioServerParameters(command=sys.executable, args=['-m','rpg_table.cli','mcp'], env=env)
        async with connect(f'ws://127.0.0.1:{table_server[3]}/api/v1/sessions/{live.session_id}/ws',
                additional_headers={'Authorization':'Bearer '+live.tokens['alice']}, subprotocols=['rpg-table.v1']) as socket:
            await socket.send(json.dumps({'v':1,'type':'resume','request_id':'ebd9b30f-8c83-458a-a5b0-6d5fcc720915','payload':{}}))
            for _ in range(3):
                await asyncio.wait_for(socket.recv(), timeout=5)
            async with Client(stdio_client(params, errlog=error_log)) as client:
                first = await client.call_tool('roll', args)
                assert not first.is_error, first
                assert len(first.structured_content['dice']) == 2
                event = json.loads(await asyncio.wait_for(socket.recv(), timeout=5))
                assert event['type'] == 'roll.result' and event['payload']['roll_id'] == first.structured_content['roll_id']
                token_file.write_text('INVALID_RELOADED_TOKEN')
                denied = await client.call_tool('roll', args)
                assert denied.is_error and denied.structured_content['error']['code'] == 'unauthorized'
                token_file.write_text(live.tokens['gm'])
                repeated = await client.call_tool('roll', args)
                assert repeated.structured_content['roll_id'] == first.structured_content['roll_id']
                state = await client.call_tool('get_table_state', {'session_id':live.session_id})
                assert state.structured_content['campaign_ref'] == live.campaign.id
    try:
        with (tmp_path / 'stdio.stderr').open('w+') as errors:
            asyncio.run(scenario(errors))
            errors.seek(0); logs = errors.read()
            assert live.tokens['gm'] not in logs and 'INVALID_RELOADED_TOKEN' not in logs
    finally:
        for server, thread, listener, _ in (table_server, hub_server):
            server.should_exit = True
            thread.join(timeout=10); listener.close()
            assert not thread.is_alive()
