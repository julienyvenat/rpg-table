"""Appels aux autres services sur des connexions gardées (YVE-377) : pas de nouvelle connexion chiffrée par appel."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import httpx
import pytest

from rpg_table.hub import Hub
from rpg_table.keep_alive import KeepAlive
from rpg_table.sources import Sources


@pytest.fixture
def server():
    """Vrai serveur HTTP/1.1 : relève le port client (une valeur par connexion) et les en-têtes de chaque appel."""
    calls = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def do_GET(self):
            calls.append((self.client_address[1], dict(self.headers)))
            body = json.dumps({'ok': True}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Set-Cookie', 'secret=1; Path=/')
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    http.daemon_threads = True
    threading.Thread(target=http.serve_forever, daemon=True).start()
    yield SimpleNamespace(origin=f'http://127.0.0.1:{http.server_port}', calls=calls)
    http.shutdown()
    http.server_close()


async def get(transport, origin, **headers):
    async with httpx.AsyncClient(timeout=5, trust_env=False, transport=transport) as client:
        return (await client.get(origin + '/x', headers=headers)).status_code


def test_successive_clients_share_one_connection_but_no_header_or_cookie(server):
    async def scenario():
        transport = KeepAlive()
        assert await get(transport, server.origin, Authorization='Bearer a') == 200
        assert await get(transport, server.origin) == 200
        await transport.shut()

    asyncio.run(scenario())
    assert len({port for port, _ in server.calls}) == 1
    assert 'Authorization' not in server.calls[1][1] and 'Cookie' not in server.calls[1][1]


def test_simultaneous_calls_and_a_new_event_loop_both_work(server):
    transport = KeepAlive()

    async def scenario():
        assert await asyncio.gather(*(get(transport, server.origin) for _ in range(8))) == [200] * 8

    asyncio.run(scenario())
    asyncio.run(scenario())
    asyncio.run(transport.shut())


def test_calls_after_shut_open_a_fresh_connection(server):
    async def scenario():
        transport = KeepAlive()
        await get(transport, server.origin)
        await transport.shut()
        await get(transport, server.origin)
        await transport.shut()

    asyncio.run(scenario())
    assert len({port for port, _ in server.calls}) == 2


def test_hub_and_sources_keep_their_connections_unless_a_transport_is_given(server):
    settings = SimpleNamespace(development=True, hub_origin=server.origin, media_origin=server.origin,
        characters_origin=server.origin, codex_origin=server.origin, rules_origin=server.origin)
    sources = Sources(settings)
    assert isinstance(sources.transport, KeepAlive) and isinstance(sources.hub.transport, KeepAlive)
    mock = httpx.MockTransport(lambda request: httpx.Response(200))
    assert Sources(settings, transport=mock).transport is mock and Hub(settings, transport=mock).transport is mock

    async def scenario():
        sources.hub.token, sources.hub.expires = 'jeton', float('inf')
        for _ in range(3):
            assert await sources.hub.request('GET', '/x', 'rid') == {'ok': True}
        await sources.hub.transport.shut()

    asyncio.run(scenario())
    assert len({port for port, _ in server.calls}) == 1
