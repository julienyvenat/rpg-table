import asyncio
import re
from datetime import datetime
from time import monotonic
from uuid import UUID

import httpx
from rpg_kit.hub import AsyncHubClient, HubUnavailable

from rpg_table.auth import bounded_json, hub_secret, scope
from rpg_table.errors import SessionClosed, TableError
from rpg_table.keep_alive import KeepAlive


# Rôle observateur (CDC Rôle observateur, OB-1, OB-2 ; rpg-hub docs/observers.md) : liste blanche des lectures d'un
# observateur admis, celles de la télé, toujours en vue publique (`view=tv`) quand la route a une vue. Rien d'autre :
# une route absente d'ici, une écriture, le MCP ou une commande WebSocket hors `OBSERVER_COMMANDS` lui sont refusés.
# Seule exception (lot 2, OB-8) : le chat des observateurs, un canal à part que lui seul écrit (`OBSERVER_WRITES`).
OBSERVER_READS = re.compile(r'/api/v1/sessions/[0-9a-f-]{36}(?P<path>/ws|/browser-context|/observer-chat|/conditions/catalog|/rules/module|/zones/catalog'
    r'|/travel|/scenes/files/[^/]+/\d+|/assets/[0-9a-f-]{36}/file|(?P<public>/party|/media|/media/[0-9a-f-]{36}/file'
    r'|/hidden-rolls|/zones|/measures|/scenes/stage|/world-map|/world-map/[^/]+/image|/voice/[0-9a-f-]{36}'
    r'|/voice/[0-9a-f-]{36}/\d+|/npc/[0-9a-f-]{36}/(?:audio|portrait)|/ambiance/source|/ambiance/library'
    r'|/ambiance/tracks/[^/]+|/ambiance/universe-music/[0-9a-f]{12}))')
OBSERVER_COMMANDS = ('ping', 'timing', 'observer_chat.send')
OBSERVER_WRITES = ('/observer-chat',)


def public_screen(actor):
    """La télé appairée ou un observateur admis : vue publique de la télé, vision du groupe, aucune action."""
    return actor.get('token_use') == 'tv' or '_observer' in actor


def observer_read(route):
    """`route` : (méthode, chemin, valeur de `view`) posé par la table sur l'acteur d'une requête navigateur."""
    if not isinstance(route, tuple) or len(route) != 3 or route[0] not in ('GET', 'HEAD', 'WS', 'POST'):
        return False
    match = OBSERVER_READS.fullmatch(route[1])
    if match is not None and route[0] == 'POST':
        return match['path'] in OBSERVER_WRITES
    return match is not None and (match['public'] is None or route[2] == 'tv') and (route[0] == 'WS') == (match['path'] == '/ws')


def witnessed(actor, created_at):
    """Faux pour un observateur et un événement antérieur à son admission (OB-11 : ni chat, ni journal, ni événement
    d'avant) ; une date illisible compte comme antérieure. Vrai pour tous les autres écrans."""
    if '_observer' not in actor:
        return True
    try:
        return (datetime.fromisoformat(created_at.replace('Z', '+00:00'))
                >= datetime.fromisoformat(actor['_observer'].replace('Z', '+00:00')))
    except (AttributeError, TypeError, ValueError):
        return False


class AuthorizedContext(dict):
    """Request-local authority attached outside the serializable Hub DTO."""

    def __init__(self, value, actor):
        super().__init__(value)
        self.actor = actor


class Hub:
    def __init__(self, settings, *, transport=None):
        self.settings, self.transport = settings, transport if transport is not None else KeepAlive()
        self.token, self.expires = None, 0
        self.lock = asyncio.Lock()
        self.browser = None
        # Console de l'hôte : refuse les écritures d'un MJ IA suspendu (H-5), quel que soit le canal (REST, MCP, WebSocket).
        self.gate = None

    async def service_token(self, rid):
        """Jeton machine du hub (audience rpg-hub), mis en cache jusqu'à 15 s avant son expiration."""
        async with self.lock:
            if self.expires <= monotonic():
                async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False, transport=self.transport) as client:
                    data = await bounded_json(client, 'POST', self.settings.hub_origin + '/api/v1/auth/service-token',
                        headers={'X-Request-ID': rid}, json={'service': 'table', 'secret': hub_secret(self.settings.hub_secret_file),
                            'audience': 'rpg-hub', 'scopes': ['hub:read', 'hub:membership', 'hub:append']})
                if not isinstance(data.get('access_token'), str) or type(data.get('expires_in')) is not int or not 1 <= data['expires_in'] <= 300:
                    raise TableError(503)
                self.token, self.expires = data['access_token'], monotonic() + max(0, data['expires_in'] - 15)
            return self.token

    def forget_without(self, campaign):
        """Une campagne créée après l'émission du jeton n'y figure pas : le prochain appel en redemande un."""
        from rpg_table.auth import unverified_campaigns
        if self.token and campaign not in unverified_campaigns(self.token):
            self.token, self.expires = None, 0

    async def request(self, method, path, rid, *, params=None, json=None, keep=()):
        """`keep` : statuts du hub rendus tels quels (404, 409, 422) au lieu d'un 503 générique."""
        try:
            token = await self.service_token(rid)
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False, transport=self.transport) as client:
                return await bounded_json(client, method, self.settings.hub_origin + path,
                    headers={'Authorization': 'Bearer ' + token, 'X-Request-ID': rid}, params=params, json=json)
        except TableError as error:
            if method == 'POST' and path.endswith('/journal') and error.status == 409:
                raise TableError(409) from None
            if error.status in keep:
                raise TableError(error.status) from None
            raise TableError(503) from None
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError):
            # Upstream credentials, errors and payloads never become caller-visible details.
            raise TableError(503) from None

    async def lines(self, campaign, rid):
        """Thèmes sur la ligne d'un joueur de la campagne (tables aléatoires, TA-9) : identifiants seuls, lus avec le
        jeton machine de la table (rpg-hub `docs/campaigns.md`). Toute réponse inattendue est un 503."""
        data = await self.request('GET', f"/api/v1/campaigns/{campaign.removeprefix('campaign/')}/limits/lines", rid)
        lines = data.get('lines') if isinstance(data, dict) else None
        if not isinstance(lines, list) or len(lines) > 30 or not all(isinstance(t, str) and 0 < len(t) <= 64 for t in lines):
            raise TableError(503)
        return lines

    async def games(self, subject, rid):
        """Sélecteur de parties (ART-7) : les parties en cours du compte, lues avec le jeton machine (rpg-hub
        `docs/sessions.md`, lot 4). `subject` vient toujours de la session navigateur, jamais du client."""
        data = await self.request('GET', '/api/v1/games/current', rid, params={'subject': subject})
        items = data.get('items') if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise TableError(503)
        return [item for item in items if isinstance(item, dict)]

    async def membership(self, subject, campaign, rid):
        """Appartenance courante (hub identity/check) via rpg_kit.hub.AsyncHubClient : réponse bornée et validée,
        X-Request-ID transmis. Toute défaillance (hub, jeton, réponse) est un 503 générique."""
        try:
            client = AsyncHubClient(self.settings.hub_origin, lambda: self.service_token(rid),
                development=self.settings.development, transport=self.transport)
            return await client.check(subject, campaign, request_id=rid)
        except (HubUnavailable, ValueError):
            raise TableError(503) from None

    async def validate_local(self, actor):
        if self.browser is not None:
            await self.browser.validate_actor(actor)

    async def authorize(self, actor, session_id, rid, *, permission='state', gm=False, running=True, lang=None):
        scope(actor, permission)
        if actor.get('token_use') == 'tv':
            return await self.authorize_tv(actor, session_id, rid, permission=permission, gm=gm, running=running, lang=lang)
        # YVE-568 : le hub nomme la séance dans la langue demandée (anglais sans `lang`).
        context = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid,
                                     params={'limit': 200, 'offset': 0} | ({'lang': lang} if lang else {}))
        try:
            campaign = context['campaign_ref']
            UUID(campaign.removeprefix('campaign/'))
            if not campaign.startswith('campaign/') or context['session']['id'] != 'session/' + session_id:
                raise ValueError()
            claimed = actor['campaigns'].get(campaign)
            if claimed is None and actor['token_use'] == 'user':
                return await self.authorize_observer(actor, session_id, context, rid, permission=permission, gm=gm,
                                                     running=running)
            if claimed not in ('gm', 'player'):
                raise TableError(404)
            if actor.get('_presence') is False:
                # Socket ouverte sans présence autorisée (websocket_actor) : seul un observateur entre sans place.
                raise TableError(401, code='presence_authorization_required')
            membership = await self.membership(actor['sub'], campaign, rid)
            if not membership.active or membership.role != claimed:
                raise TableError(404)
            if gm and claimed != 'gm' or actor['token_use'] == 'service' and claimed != 'gm':
                raise TableError(403)
            if running and context['session']['state'] == 'closed':
                raise SessionClosed()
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
            if self.gate is not None:
                self.gate(actor, session_id, permission)
            return AuthorizedContext(context | {'role': claimed}, actor)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise TableError(503) from None

    async def authorize_observer(self, actor, session_id, context, rid, *, permission, gm, running):
        """Observateur admis par le hub (rpg-hub docs/observers.md, lu à chaque autorisation : un retrait vaut à la lecture
        suivante). Il n'est pas membre : audience et vue de la télé, lectures de `OBSERVER_READS` seules, rien d'antérieur
        à son admission (`actor['_observer']`, date de l'admission). Le sujet vient toujours de la session navigateur."""
        data = await self.request('GET', f'/api/v1/sessions/{session_id}/observer', rid, params={'subject': actor['sub']},
                                  keep=(404,))
        try:
            admitted = data['admitted_at']
            if (data['role'] != 'observer' or data['subject'] != actor['sub'] or data['session_ref'] != 'session/' + session_id
                    or data['campaign_ref'] != context['campaign_ref'] or not isinstance(admitted, str)):
                raise ValueError()
            datetime.fromisoformat(admitted.replace('Z', '+00:00'))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise TableError(503) from None
        if permission != 'read' or gm or not observer_read(actor.get('_route')):
            raise TableError(403)
        if context['session']['state'] == 'closed':
            # Une séance close est le passé de la campagne (OB-11) : le contrôle du hub vaut pour toute la campagne.
            raise TableError(404)
        if running and context['session']['state'] != 'running':
            raise TableError(409)
        await self.validate_local(actor)
        actor['_observer'] = admitted
        return AuthorizedContext(context | {'role': 'player', 'observer': True}, actor)

    async def authorize_tv(self, actor, session_id, rid, *, permission, gm, running, lang=None):
        """TV appairée par le code de l'hôte : lecture seule de la vue publique de SA session, sans appartenance."""
        if permission != 'read' or gm or actor.get('_tv_session') != session_id:
            raise TableError(403)
        context = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid,
                                     params={'limit': 200, 'offset': 0} | ({'lang': lang} if lang else {}))
        try:
            campaign = context['campaign_ref']
            if not campaign.startswith('campaign/') or context['session']['id'] != 'session/' + session_id:
                raise ValueError()
            closed = context['session']['state'] == 'closed'
            if running and not closed and context['session']['state'] != 'running':
                raise TableError(409)
        except (ValueError, TypeError, KeyError, AttributeError):
            raise TableError(503) from None
        if closed:
            # Partie close sur le hub : la télé est détachée dès sa première lecture (CDC Écran salle, fin de partie).
            if self.browser is not None and actor.get('_tv_key'):
                self.browser.release_tv(actor['_tv_key'])
            raise TableError(404)
        await self.validate_local(actor)
        return AuthorizedContext(context | {'role': 'player'}, actor)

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

    async def seated(self, campaign, subject, rid):
        """Accès rapide (ART-1, ART-2) : le membre a-t-il une fiche dans la campagne ? Lue dans les membres du hub, et non
        dans les participants du contexte, qui ne gardent que les présences des 90 dernières secondes."""
        offset = 0
        try:
            while True:
                page = await self.request('GET', f"/api/v1/campaigns/{campaign.removeprefix('campaign/')}/members", rid,
                                          params={'limit': 200, 'offset': offset})
                for member in page['items']:
                    if member['user_id'] == subject:
                        return isinstance(member.get('character_ref'), str)
                offset += len(page['items'])
                if not page['items'] or offset >= page['total'] or offset > 10000:
                    return False
        except (KeyError, TypeError, AttributeError):
            raise TableError(503) from None

    async def members(self, campaign, rid):
        """Les membres de la campagne au hub, toutes les pages : {user_id: {user_id, role, character_ref}}. Un joueur
        absent depuis plus de 90 s n'est plus dans les participants du contexte, il reste membre."""
        result, offset = {}, 0
        try:
            while True:
                page = await self.request('GET', f"/api/v1/campaigns/{campaign.removeprefix('campaign/')}/members", rid,
                                          params={'limit': 200, 'offset': offset})
                result |= {member['user_id']: member for member in page['items']}
                offset += len(page['items'])
                if not page['items'] or offset >= page['total'] or offset > 10000:
                    return result
        except (KeyError, TypeError, AttributeError):
            raise TableError(503) from None

    async def roster(self, context, session_id, rid):
        """Current session participants (all pages), reduced to user, role and character for the save."""
        result, page, offset = [], context, 0
        try:
            while True:
                result.extend({'user_id': p['user_id'], 'role': p['role'], 'character_ref': p.get('character_ref')}
                    for p in page['participants'])
                offset += len(page['participants'])
                if offset >= page['total']:
                    return result
                if not page['participants'] or offset > 10000:
                    raise TableError(503)
                page = await self.request('GET', f'/api/v1/sessions/{session_id}/context', rid, params={'limit': 200, 'offset': offset})
                if page.get('campaign_ref') != context['campaign_ref'] or page.get('session', {}).get('id') != 'session/' + session_id:
                    raise TableError(503)
        except (KeyError, TypeError):
            raise TableError(503) from None
