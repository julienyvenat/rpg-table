"""Independent security regression: real hub authorization across expiry."""
import asyncio
from time import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization

from rpg_table.errors import TableError
from tests.test_rooms import live


def test_expiration_during_real_hub_call_is_rechecked(live):
    async def scenario():
        key = serialization.load_pem_private_key(next(live.issuer.key_dir.glob('*.pem')).read_bytes(), password=None)
        claims = jwt.decode(live.tokens['gm'], options={'verify_signature': False})
        claims['exp'] = int(time()) + 2
        token = jwt.encode(claims, key, algorithm='RS256', headers=jwt.get_unverified_header(live.tokens['gm']))
        actor = await live.app.state.identity.verify(token)
        hub = live.app.state.hub
        original = hub.request

        async def delayed(method, path, rid, **kwargs):
            result = await original(method, path, rid, **kwargs)
            if path == '/api/v1/identity/check':
                await asyncio.sleep(max(0, actor['exp'] - time()) + 0.05)
            return result

        hub.request = delayed
        try:
            with pytest.raises(TableError) as error:
                await hub.authorize(actor, live.session_id, 'ecb6ab2e-a1dd-4193-9b93-a3eb65583cd9')
            assert error.value.status == 401
        finally:
            hub.request = original
    live.client.portal.call(scenario)
