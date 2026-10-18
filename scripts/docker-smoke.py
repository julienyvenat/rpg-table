#!/usr/bin/env python3
"""Smoke a built image on a fresh private Compose project; clean only that project."""
import argparse
import http.client
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--image', default='rpg-table:task12-local')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    project = 'table-task12-' + uuid4().hex[:16]
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('TABLE_', 'TRAEFIK_', 'COMPOSE_')) and key != 'WEB_CONCURRENCY'}
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    env.update(TABLE_IMAGE=args.image, TABLE_LOCAL_PORT=str(port), TABLE_UID='10001', TABLE_GID='10001',
               TABLE_DEVELOPMENT='false')
    with tempfile.TemporaryDirectory(prefix='table-docker-smoke-') as directory:
        empty_env = Path(directory) / 'empty.env'
        empty_env.touch(mode=0o600)
        compose = ['docker', 'compose', '--project-name', project, '--env-file', str(empty_env),
                   '--file', str(root / 'compose.yaml')]
        def command(arguments):
            return subprocess.check_output(arguments, env=env, text=True).strip()
        config = json.loads(command(compose + ['config', '--format', 'json']))
        service = config['services']['table']
        assert service['read_only'] and 'ALL' in service['cap_drop']
        assert service['ports'][0]['host_ip'] == '127.0.0.1'
        assert service['labels']['traefik.enable'] == 'false'
        assert not config['networks']['default'].get('external', False)
        assert service['environment']['TABLE_DEVELOPMENT'] == 'false'
        assert service['environment']['WEB_CONCURRENCY'] == '1'
        assert service['environment']['TABLE_HUB_SECRET_FILE'] == ''
        base = 'http://127.0.0.1:' + str(port)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def ready(container):
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                inspection = json.loads(command(['docker', 'inspect', container]))[0]
                if inspection['State']['Status'] in ('exited', 'dead'):
                    raise RuntimeError('Smoke container exited')
                try:
                    with opener.open(base + '/healthz', timeout=2) as response:
                        if json.loads(response.read()) == {'status': 'ok', 'service': 'rpg-table'}:
                            return
                except (urllib.error.URLError, OSError, http.client.HTTPException):
                    pass
                time.sleep(.2)
            raise RuntimeError('Health readiness timeout')
        def rpc(name, arguments=None):
            body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                               'params': {'name': name, 'arguments': arguments or {}}}).encode()
            request = urllib.request.Request(base + '/mcp', data=body, headers={
                'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'})
            with opener.open(request, timeout=5) as response:
                data = json.loads(response.read())
            assert 'error' not in data, data
            return data['result']
        try:
            subprocess.run(compose + ['up', '--detach', '--no-build'], env=env, check=True)
            container = command(compose + ['ps', '--quiet', 'table'])
            assert container
            ready(container)
            inspection = json.loads(command(['docker', 'inspect', container]))[0]
            assert inspection['HostConfig']['ReadonlyRootfs']
            assert inspection['Config']['User'] == 'table'
            assert inspection['NetworkSettings']['Ports']['8000/tcp'][0]['HostIp'] == '127.0.0.1'
            print('PASS: isolated local Compose, loopback, no Traefik exposure, readonly rootfs, healthz', flush=True)
            probe = '''import errno, json, os
from pathlib import Path
import importlib.util
import rpg_table
import websockets
import psycopg
import hashlib
assert os.getuid() == 10001 and os.getgid() == 10001
assert importlib.util.find_spec('pytest') is None
root = Path('/var/lib/table')
assert root.stat().st_uid == 10001 and root.stat().st_mode & 0o777 == 0o700
assert (root/'table.sqlite').stat().st_mode & 0o777 == 0o600
assert (root/'browser.sqlite').stat().st_mode & 0o777 == 0o600
fd = os.open(root/'.docker-smoke-persist', os.O_CREAT|os.O_WRONLY, 0o600)
os.write(fd, b'task12-persistent'); os.close(fd)
try: Path('/app/.readonly-probe').write_text('must fail')
except OSError as error: assert error.errno == errno.EROFS
else: raise AssertionError('Writable rootfs')
Path('/tmp/.docker-smoke-temporary').write_text('allowed tmpfs')
assets = Path(rpg_table.__file__).parent/'static'
files = sorted(str(path.relative_to(assets)) for path in assets.rglob('*') if path.is_file())
assert {'battlemap.js','play/app.js','play/app.css','play/react.LICENSE.txt','play/react-dom.LICENSE.txt','play/app.js.LEGAL.txt'}.issubset(files)
print(json.dumps({name:hashlib.sha256((assets/name).read_bytes()).hexdigest() for name in files}))
'''
            assets = json.loads(command(['docker', 'exec', container, 'python', '-c', probe]))
            for asset in assets:
                with opener.open(base + '/static/' + asset, timeout=5) as response:
                    payload = response.read()
                    assert response.status == 200 and payload
                    assert hashlib.sha256(payload).hexdigest() == assets[asset]
                    assert hashlib.sha256((root/'rpg_table'/'static'/asset).read_bytes()).hexdigest() == assets[asset]
            print('PASS: nonroot UID/GID10001, private data0700/SQLite0600, packaged assets, runtime WebSocket dependency', flush=True)
            ident = '00000000-0000-0000-0000-000000000012'
            try:
                opener.open(base + '/api/v1/sessions/' + ident + '/state', timeout=5)
                raise AssertionError('Anonymous private route accepted')
            except urllib.error.HTTPError as error:
                assert error.code == 401
            info = rpc('service_info')
            info_payload = info.get('structuredContent') or json.loads(info['content'][0]['text'])
            assert info_payload['service'] == 'rpg-table'
            rejected = rpc('get_table_state', {'session_id': ident})
            assert rejected['isError'] and rejected['structuredContent']['error']['code'] == 'unauthorized'
            with socket.create_connection(('127.0.0.1', port), timeout=5) as connection:
                connection.sendall(('GET /api/v1/sessions/' + ident + '/ws HTTP/1.1\r\nHost: 127.0.0.1:' + str(port)
                    + '\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\n'
                    + 'Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Protocol: rpg-table.v1\r\n\r\n').encode())
                assert b' 403 ' in connection.recv(1024).split(b'\r\n', 1)[0]
            print('PASS: REST/MCP/real WebSocket handshake reject missing identity', flush=True)
            subprocess.run(compose + ['restart', 'table'], env=env, check=True)
            ready(container)
            assert command(['docker', 'exec', container, 'cat', '/var/lib/table/.docker-smoke-persist']) == 'task12-persistent'
            deadline = time.monotonic() + 65
            while time.monotonic() < deadline:
                state = json.loads(command(['docker', 'inspect', container]))[0]['State']['Health']['Status']
                if state == 'healthy':
                    break
                if state == 'unhealthy':
                    raise RuntimeError('Image HEALTHCHECK failed')
                time.sleep(.5)
            else:
                raise RuntimeError('Image HEALTHCHECK did not become healthy')
            print('PASS: volume persists across restart and image HEALTHCHECK is healthy', flush=True)
            print('IMAGE: ' + inspection['Image'], flush=True)
        finally:
            subprocess.run(compose + ['down', '--volumes', '--remove-orphans'], env=env, check=True)


if __name__ == '__main__':
    main()
