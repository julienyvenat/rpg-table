import asyncio
from time import monotonic
from uuid import UUID

import httpx

from rpg_table.auth import bounded_json, private_text, scope
from rpg_table.errors import TableError


class AuthorizedContext(dict):
    """Request-local authority attached outside the serializable Hub DTO."""

    def __init__(self, value, actor):
        super().__init__(value)
        self.actor = actor


class Hub:
    def __init__(self, settings, *, transport=None):
        self.settings, self.transport = settings, transport
        self.token, self.expires = None, 0
        self.lock = asyncio.Lock()
        self.browser = None

    async def request(self, method, path, rid, *, params=None, json=None):
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False, transport=self.transport) as client:
                async with self.lock:
                    if self.expires <= monotonic():
                        data = await bounded_json(client, 'POST', self.settings.hub_origin + '/api/v1/auth/service-token',
                            headers={'X-Request-ID': rid}, json={'service': 'table', 'secret': private_text(self.settings.hub_secret_file, 128),
                                'audience': 'rpg-hub', 'scopes': ['hub:read', 'hub:membership', 'hub:append']})
                        if not isinstance(data.get('access_token'), str) or type(data.get('expires_in')) is not int or not 1 <= data['expires_in'] <= 300:
                            raise TableError(503)
                        self.token, self.expires = data['access_token'], monotonic() + max(0, data['expires_in'] - 15)
                    token = self.token
                return await bounded_json(client, method, self.settings.hub_origin + path,
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}, params=params, json=json)
        except TableError as error:
            if method == 'POST' and path.endswith('/journal') and error.status == 409:
                raise TableError(409) from None
            raise TableError(503) from None
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            # Upstream credentials, errors and payloads never become caller-visible details.
            raise TableError(503) from None

    async def validate_local(self, actor):
        if self.browser is not None:
            await self.browser.validate_actor(actor)

    async def authorize(self, actor, session_id, rid, *, permission='state', gm=False, running=True):
        scope(actor, permission)
        context = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid, params={'limit': 200, 'offset': 0})
        try:
            campaign = context['campaign_ref']
            UUID(campaign.removeprefix('campaign/'))
            if not campaign.startswith('campaign/') or context['session']['id'] != 'session/' + session_id:
                raise ValueError()
            claimed = actor['campaigns'].get(campaign)
            if claimed not in ('gm', 'player'):
                raise TableError(404)
            membership = await self.request('GET', '/api/v1/identity/check', rid, params={'subject': actor['sub'], 'campaign_ref': campaign})
            if (membership.get('subject') != actor['sub'] or membership.get('campaign_ref') != campaign
                    or membership.get('active') is not True or membership.get('role') != claimed):
                raise TableError(404)
            if gm and claimed != 'gm' or actor['token_use'] == 'service' and claimed != 'gm':
                raise TableError(403)
            if running and context['session']['state'] != 'running':
                raise TableError(409)
            # The hub context exposes only current, active session participants.
            if running and actor['token_use'] == 'user' and claimed == 'player':
                offset = 0
                page = context
                while True:
                    if any(p.get('user_id') == actor['sub'] and p.get('role') == claimed
                           and isinstance(p.get('character_ref'), str)
                           and p['character_ref'].startswith('characters:character/') for p in page['participants']):
                        break
                    offset += len(page['participants'])
                    if offset >= page['total']:
                        raise TableError(404)
                    if not page['participants'] or offset > 10000:
                        raise TableError(503)
                    page = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid,
                        params={'limit': 200, 'offset': offset})
                    if page.get('campaign_ref') != campaign or page.get('session', {}).get('id') != 'session/' + session_id:
                        raise TableError(503)
            scope(actor, permission)
            await self.validate_local(actor)
            return AuthorizedContext(context | {'role': claimed}, actor)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise TableError(503) from None

    async def append(self, session_id, entry, rid):
        return await self.request('POST', f'/api/v1/sessions/{session_id}/journal', rid, json=entry)

    async def owners(self, context, session_id, rid):
        result = {}
        page, offset = context, 0
        try:
            while True:
                for participant in page['participants']:
                    ref = participant.get('character_ref')
                    if ref:
                        subject = participant['user_id']
                        if ref in result and result[ref] != subject:
                            raise TableError(503)
                        result[ref] = subject
                offset += len(page['participants'])
                if offset >= page['total']:
                    # Roster pagination is another network boundary after authorize.
                    await self.validate_local(getattr(context, 'actor', {}))
                    return result
                if not page['participants'] or offset > 10000:
                    raise TableError(503)
                page = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid, params={'limit': 200, 'offset': offset})
                if page.get('campaign_ref') != context['campaign_ref'] or page.get('session', {}).get('id') != 'session/' + session_id:
                    raise TableError(503)
        except (KeyError, TypeError):
            raise TableError(503) from None
