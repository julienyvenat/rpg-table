import asyncio
import json
import os
import stat
from time import monotonic, time

import httpx
import jwt

from rpg_table.errors import TableError
from rpg_table.security import InvalidIdentity, verify_token


def private_text(path, maximum=16384):
    if path is None:
        raise TableError(503)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid() or info.st_size > maximum:
                raise ValueError()
            return os.read(fd, maximum + 1).decode().strip()
        finally:
            os.close(fd)
    except (OSError, ValueError, UnicodeError):
        raise TableError(503) from None


async def bounded_json(client, method, url, *, maximum=262144, **kwargs):
    async with client.stream(method, url, **kwargs) as response:
        if response.status_code >= 300:
            raise TableError(response.status_code if response.status_code in (401,403,404,409,422,429) else 503)
        data = bytearray()
        async for chunk in response.aiter_bytes():
            data.extend(chunk)
            if len(data) > maximum:
                raise TableError(503)
        try:
            result = json.loads(data)
        except (ValueError, UnicodeError):
            raise TableError(503) from None
        if not isinstance(result, dict):
            raise TableError(503)
        return result


class IdentityVerifier:
    def __init__(self, settings, *, transport=None, clock=monotonic):
        self.settings, self.transport, self.clock = settings, transport, clock
        self.keys, self.expires, self.last_fetch = None, 0, float('-inf')
        self.lock = asyncio.Lock()

    async def fetch(self):
        self.last_fetch = self.clock()
        try:
            async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False, transport=self.transport) as client:
                keys = await bounded_json(client, 'GET', self.settings.jwks_url, maximum=65536)
            if not isinstance(keys.get('keys'), list) or not 1 <= len(keys['keys']) <= 8:
                raise ValueError()
            self.keys, self.expires = keys, self.clock() + 300
        except (httpx.HTTPError, ValueError, TableError):
            raise TableError(401) from None

    async def verify(self, token):
        # Reject malformed headers before any bounded network refresh.
        try:
            if not isinstance(token, str) or len(token) > 16384:
                raise ValueError()
            header = jwt.get_unverified_header(token)
            if header.get('alg') != 'RS256' or header.get('typ') != 'at+jwt' or not isinstance(header.get('kid'), str):
                raise ValueError()
        except (ValueError, jwt.PyJWTError):
            raise TableError(401) from None
        async with self.lock:
            if self.clock() >= self.expires:
                if self.clock() - self.last_fetch < 30:
                    raise TableError(401)
                await self.fetch()
            if not any(isinstance(k, dict) and k.get('kid') == header['kid'] for k in self.keys['keys']):
                if self.clock() - self.last_fetch >= 30:
                    await self.fetch()
            try:
                return verify_token(token, self.keys, issuer=self.settings.issuer,
                    audience='rpg-table', development=self.settings.development)
            except InvalidIdentity:
                raise TableError(401) from None


def bearer(headers):
    scheme, _, token = headers.get('authorization', '').partition(' ')
    if scheme.lower() != 'bearer' or not token or headers.get('cookie'):
        raise TableError(401)
    return token


def scope(actor, name):
    if actor['exp'] <= time():
        raise TableError(401)
    if 'table:' + name not in actor['scope']:
        raise TableError(403)
