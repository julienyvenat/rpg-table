"""Fixed-origin, bounded reference validation against authoritative services."""
import asyncio
import re
from time import monotonic
from uuid import UUID

import httpx

from rpg_table.auth import bounded_json, hub_secret
from rpg_table.config import trusted_url
from rpg_table.errors import TableError
from rpg_table.hub import Hub
from rpg_table.keep_alive import KeepAlive

PDF_MAXIMUM = 16 * 1048576  # un carnet entier ; au-delà, la table refuse plutôt que de tout garder en mémoire
SLUG = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'
# Thème de la partie (CDC Direction artistique par univers, lot 6) : gardé 5 minutes, 1 minute après un échec du codex.
THEME_SECONDS, THEME_RETRY_SECONDS = 300, 60
THEME_COLORS = {'accent': r'#[0-9a-f]{6}', 'accent_strong': r'#[0-9a-f]{6}', 'accent_soft': r'#[0-9a-f]{8}',
                'on_accent': r'#[0-9a-f]{6}'}


def clean_theme(value):
    """Thème rendu par le codex, réduit à ce que le client pose sur ses variables ; None s'il ne change rien à la charte."""
    if not isinstance(value, dict):
        return None
    theme = {key: value.get(key) if isinstance(value.get(key), str) and re.fullmatch(pattern, value[key]) else None
             for key, pattern in THEME_COLORS.items()}
    if None in theme.values():
        theme = dict.fromkeys(THEME_COLORS)  # un accent va avec ses variantes, jamais à moitié
    font = value.get('title_font')
    theme['title_font'] = font if isinstance(font, str) and re.fullmatch(r'[A-Za-z0-9]+(?: [A-Za-z0-9]+){0,5}', font) \
        and len(font) <= 60 else None
    return theme if any(theme.values()) else None


class Sources:
    def __init__(self, settings, *, hub=None, transport=None, transports=None):
        self.settings = settings
        self.transports = transports or {}
        self.transport = transport if transport is not None else KeepAlive()
        self.hub = hub or Hub(settings, transport=self.transports.get('hub', transport))
        self.origins = {}
        for service in ('media', 'characters', 'codex', 'rules'):
            origin = getattr(settings, service + '_origin', 'https://' + service + '.jdr.yvenat.eu')
            trusted_url(origin, settings.development, origin=True)
            self.origins[service] = origin.rstrip('/')
        self.tokens = {}
        self.lock = asyncio.Lock()
        self.themes = {}

    def forget_without(self, campaign):
        """Jetons machine émis avant la création de la campagne : redemandés au prochain appel."""
        from rpg_table.auth import unverified_campaigns
        self.tokens = {key: value for key, value in self.tokens.items() if campaign in unverified_campaigns(value[0])}
        self.hub.forget_without(campaign)

    async def _token(self, service, rid, *, scopes=None, min_validity=0):
        scopes = scopes or [service + ':read']
        cache_key = (service, tuple(sorted(scopes)))
        async with self.lock:
            cached = self.tokens.get(cache_key)
            if cached and cached[1] > monotonic() + min_validity:
                return cached[0]
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.transports.get('hub', self.transport)) as client:
                body = await bounded_json(client, 'POST', self.settings.hub_origin.rstrip('/') + '/api/v1/auth/service-token',
                    headers={'X-Request-ID': rid}, json={'service': 'table',
                        'secret': hub_secret(self.settings.hub_secret_file),
                        'audience': 'rpg-' + service, 'scopes': scopes})
            token, ttl = body.get('access_token'), body.get('expires_in')
            if not isinstance(token, str) or not token or len(token) > 16384 or type(ttl) is not int or not 1 <= ttl <= 300:
                raise TableError(503)
            self.tokens[cache_key] = token, monotonic() + max(0, ttl - 15)
            if min_validity and ttl - 15 <= min_validity:
                # A stream may outlive a valid but short-lived machine token.
                # Fail before its POST, never extend or ignore JWT expiration.
                raise TableError(503)
            return token

    async def theme(self, context, rid):
        """Accent et police de titres de l'univers de la partie (lot 6, DAU-17), lus au codex par sa route qui ne rend que
        le thème (service/table, sans grant). None : la charte, aussi quand le codex ne répond pas."""
        ref, campaign = context.get('universe_ref') or '', context.get('campaign_ref')
        if not re.fullmatch('codex:universe/' + SLUG, ref):
            return None
        key = (ref, campaign)
        cached = self.themes.get(key)
        if cached and cached[0] > monotonic():
            return cached[1]
        try:
            body = await self.read('codex', '/api/v1/universes/' + ref.split('/')[-1] + '/art-direction/theme', rid,
                                   params={'campaign_ref': campaign} if campaign else None, maximum=4096)
            value, seconds = clean_theme(body.get('theme')), THEME_SECONDS
        except TableError:
            value, seconds = None, THEME_RETRY_SECONDS
        self.themes[key] = monotonic() + seconds, value
        while len(self.themes) > 256:
            self.themes.pop(next(iter(self.themes)))
        return value

    async def read(self, service, path, rid, *, params=None, maximum=262144, body=None):
        """No caller-controlled origins, redirects, ambient proxies or cross-audience JWTs. `body`: a read-only POST."""
        if service not in self.origins or not path.startswith('/api/v1/') or '?' in path or '#' in path or '..' in path:
            raise TableError(422)
        try:
            headers = {'X-Request-ID': rid, 'Accept': 'application/json'}
            if service != 'rules':
                headers['Authorization'] = 'Bearer ' + await self._token(service, rid)
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.transports.get(service, self.transport)) as client:
                return await bounded_json(client, 'GET' if body is None else 'POST', self.origins[service] + path,
                    maximum=maximum, headers=headers, params=params, **({} if body is None else {'json': body}))
        except TableError as error:
            # Hidden, missing and invalid references share one non-disclosing error.
            raise TableError(422 if error.status in (404, 422) else 503) from None
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    async def notebook(self, method, path, acting_sub, rid, *, params=None, body=None):
        """Carnet du joueur (CDC Carnet du joueur, lot 1) : rpg-characters traite l'appel du service `table` (jeton muni de
        `characters:state`) comme venant de l'humain `acting_sub`, rôle relu au hub. Ce sujet est celui du jeton vérifié de
        la connexion, jamais une valeur du client. Les refus de rpg-characters passent tels quels (404 = introuvable)."""
        if (not path.startswith('/api/v1/') or '?' in path or '#' in path or '..' in path
                or not re.fullmatch(r'user/[A-Za-z0-9_-]{1,64}', acting_sub or '')):
            raise TableError(422)
        try:
            headers = {'X-Request-ID': rid, 'Accept': 'application/json', 'X-Acting-Sub': acting_sub,
                       'Authorization': 'Bearer ' + await self._token('characters', rid, scopes=['characters:read', 'characters:state'])}
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.transports.get('characters', self.transport)) as client:
                return await bounded_json(client, method, self.origins['characters'] + path, maximum=1048576,
                                          headers=headers, params=params, **({} if body is None else {'json': body}))
        except TableError as error:
            # 401 would read as an expired table session: the table's own token is what failed.
            raise TableError(error.status if error.status in (403, 404, 409, 422, 429) else 503) from None
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    async def notebook_pdf(self, path, acting_sub, rid, *, params):
        """Export PDF du carnet (CDC Exports PDF, lot 1) : même relais que `notebook`, mais la réponse est un PDF que la table
        renvoie tel quel, en mémoire, sans rien écrire. Retourne (octets, en-tête Content-Disposition)."""
        if (not re.fullmatch(r'/api/v1/characters/[0-9a-f-]{36}/notebook/pdf', path)
                or not re.fullmatch(r'user/[A-Za-z0-9_-]{1,64}', acting_sub or '')):
            raise TableError(422)
        try:
            headers = {'X-Request-ID': rid, 'Accept': 'application/pdf', 'X-Acting-Sub': acting_sub,
                       'Authorization': 'Bearer ' + await self._token('characters', rid, scopes=['characters:read', 'characters:state'])}
            async with httpx.AsyncClient(timeout=30, trust_env=False, follow_redirects=False,
                    transport=self.transports.get('characters', self.transport)) as client:
                async with client.stream('GET', self.origins['characters'] + path, headers=headers, params=params) as response:
                    if response.status_code != 200:
                        raise TableError(response.status_code if response.status_code in (403, 404, 422, 429) else 503)
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > PDF_MAXIMUM:
                            raise TableError(503)
                    if response.headers.get('content-type', '').split(';')[0].strip() != 'application/pdf' or not data.startswith(b'%PDF'):
                        raise TableError(503)
                    disposition = response.headers.get('content-disposition', '')
                    if not re.fullmatch(r'attachment; filename="[^"\\\r\n]{1,200}"', disposition):
                        disposition = 'attachment; filename="notebook.pdf"'
                    return bytes(data), disposition
        except TableError as error:
            raise TableError(error.status if error.status in (403, 404, 422, 429) else 503) from None
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    @staticmethod
    def _uuid(ref, prefix):
        if not isinstance(ref, str) or not ref.startswith(prefix):
            raise TableError(422)
        ident = ref.removeprefix(prefix)
        try:
            if str(UUID(ident)) != ident:
                raise ValueError()
        except ValueError:
            raise TableError(422) from None
        return ident

    async def media(self, ref, context, rid, *, public=False, battlemap=False):
        ident = self._uuid(ref, 'media:asset/')
        body = await self.read('media', '/api/v1/assets/' + ident, rid)
        if (body.get('id') != 'asset/' + ident or body.get('campaign_ref') != context['campaign_ref']
                or body.get('universe_ref') != context['universe_ref']
                or body.get('mime') not in ('image/png', 'image/jpeg')
                or body.get('type') not in (('battlemap',) if battlemap else ('portrait', 'scene', 'battlemap', 'cover'))
                or public and body.get('revealed') is not True
                or body.get('url') != '/api/v1/assets/' + ident + '/file'):
            raise TableError(422)
        return body

    async def asset(self, ref, context, rid, *, public=False, kind='token'):
        if kind not in ('battlemap', 'token'):
            raise TableError(422)
        return await self.media(ref, context, rid, public=public, battlemap=kind == 'battlemap')

    async def file(self, ref, context, rid, *, public=False, kind='token'):
        asset = await self.asset(ref, context, rid, public=public, kind=kind)
        ident = self._uuid(ref, 'media:asset/')
        try:
            headers = {'Authorization': 'Bearer ' + await self._token('media', rid), 'X-Request-ID': rid}
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.transports.get('media', self.transport)) as client:
                async with client.stream('GET', self.origins['media'] + '/api/v1/assets/' + ident + '/file',
                        headers=headers) as response:
                    if response.status_code != 200:
                        raise TableError(422 if response.status_code == 404 else 503)
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime != asset['mime'] or mime not in ('image/png', 'image/jpeg'):
                        raise TableError(503)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 8 * 1024 * 1024:
                            raise TableError(503)
            if not raw:
                raise TableError(503)
            return bytes(raw), mime
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    async def character(self, ref, context, rid, *, owners=None):
        ident = self._uuid(ref, 'characters:character/')
        body = await self.read('characters', '/api/v1/characters/' + ident, rid)
        if (body.get('id') != 'character/' + ident or body.get('campaign_ref') != context['campaign_ref']
                or body.get('universe_ref') != context['universe_ref']
                or body.get('edition_id') != context['edition_id']
                or owners is not None and body.get('owner_sub') != owners.get(ref)):
            raise TableError(422)
        return body

    async def rules_notice(self, context, rid):
        """Système de règles de la partie pour l'affichage : absent (univers en texte seul) et nommé par le créateur."""
        from rpg_table.rules import TEXT_ONLY
        if context.get('edition_id') != TEXT_ONLY:
            return {'absent': False, 'system': None}
        system = None
        universe = context.get('universe_ref') or ''
        if re.fullmatch('codex:universe/' + SLUG, universe):
            try:
                body = await self.read('codex', '/api/v1/universes/' + universe.split('/')[-1], rid,
                                       params={'campaign_ref': context['campaign_ref'], 'lang': 'fr'})
                value = body.get('rules_system')
                system = value[:100] if isinstance(value, str) and value.strip() else None
            except TableError:
                system = None  # le signalement ne dépend pas du codex : seul le nom manque
        return {'absent': True, 'system': system}

    async def npc(self, ref, context, rid, *, resolve_rules=False, lang='en'):
        if not re.fullmatch('codex:npc/' + SLUG, ref):
            raise TableError(422)
        universe = context['universe_ref']
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            raise TableError(503)
        path = '/api/v1/universes/' + universe.split('/')[-1] + '/entities/npc/' + ref.split('/')[-1]
        body = await self.read('codex', path, rid, params={'campaign_ref': context['campaign_ref'], 'lang': lang, 'resolve_rules': str(resolve_rules).lower()})
        if (body.get('id') != ref.removeprefix('codex:') or body.get('type') != 'npc'
                or body.get('universe_id') != universe.removeprefix('codex:')):
            raise TableError(422)
        # An NPC may be narrative-only; combat resolves its optional stat block separately.
        block = (body.get('data') or {}).get('stat_block')
        if block is not None and (not isinstance(block, dict) or not isinstance(block.get('base'), dict)
                or block['base'].get('edition_id') != context['edition_id']):
            raise TableError(422)
        return body

    async def visual_effects(self, context, elements, rid):
        """Codex association of each element of a resolved action (CDC Effets visuels, lot 1, EV-8), in order."""
        universe = context['universe_ref']
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            raise TableError(422)
        body = await self.read('codex', '/api/v1/universes/' + universe.split('/')[-1] + '/visual-effects/resolve', rid,
                               params={'campaign_ref': context['campaign_ref']}, body={'elements': elements})
        associations = body.get('associations')
        if not isinstance(associations, list) or len(associations) != len(elements):
            raise TableError(503)
        return associations

    async def map_walls(self, ref, context, rid):
        """Walls of a codex map of the campaign's universe (CDC Murs, portes, vision, lot 3)."""
        return (await self.map_layout(ref, context, rid))['walls']

    async def map_layout(self, ref, context, rid):
        """Walls, lights (lot 4), difficult terrain (distances, lot 4) and altitude zones (heights, lot 2) of a codex map of the campaign's universe: the
        table reads them in full with its
        delegated service token; players never get them from the codex either."""
        if not re.fullmatch('codex:map/' + SLUG, ref):
            raise TableError(422)
        universe = context['universe_ref']
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            raise TableError(503)
        path = '/api/v1/universes/' + universe.split('/')[-1] + '/maps/' + ref.split('/')[-1]
        # Up to 5 000 walls and 500 lights with the map's places: larger than an NPC.
        body = await self.read('codex', path, rid, params={'campaign_ref': context['campaign_ref']}, maximum=4 * 1024 * 1024)
        if body.get('id') != ref.removeprefix('codex:') or body.get('universe_id') != universe.removeprefix('codex:'):
            raise TableError(422)
        if not isinstance(body.get('walls'), list) or not isinstance(body.get('lights', []), list):
            raise TableError(503)  # the codex did not give the full map: the table is not delegated on it
        # CDC Hauteur et altitude (lot 2 of the codex): altitude zones and the map's default wall height.
        return {'walls': body['walls'], 'lights': body.get('lights', []), 'difficult_terrain': body.get('difficult_terrain', []),
                'elevation_zones': body.get('elevation_zones', []), 'wall_height': body.get('wall_height'),
                # CDC Décors et cartes de combat en 3D, lot 2: the 3D scene of the map (ambiances, layers), None for a 2D map.
                'scene3d': body.get('scene3d') if isinstance(body.get('scene3d'), dict) else None}

    async def map_file(self, ref, file, context, rid, *, maximum=16 * 1048576):
        """A picture of a 3D codex map of the campaign's universe (an ambiance or a layer), read with the table's delegated
        service token. Which audience may have it is the caller's decision, never the codex's."""
        from rpg_table.scene3d import PATH
        if not re.fullmatch('codex:map/' + SLUG, ref) or not re.fullmatch(PATH, file) or '..' in file:
            raise TableError(422)
        universe = context['universe_ref']
        if not re.fullmatch('codex:universe/' + SLUG, universe):
            raise TableError(503)
        url = (self.origins['codex'] + '/api/v1/universes/' + universe.split('/')[-1] + '/maps/' + ref.split('/')[-1]
               + '/files/' + file)
        try:
            headers = {'Authorization': 'Bearer ' + await self._token('codex', rid), 'X-Request-ID': rid}
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                    transport=self.transports.get('codex', self.transport)) as client:
                async with client.stream('GET', url, headers=headers, params={'campaign_ref': context['campaign_ref']}) as response:
                    if response.status_code != 200:
                        raise TableError(422 if response.status_code == 404 else 503)
                    mime = response.headers.get('content-type', '').split(';')[0].strip().lower()
                    if mime not in ('image/png', 'image/webp'):
                        raise TableError(503)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > maximum:
                            raise TableError(503)
            if not raw:
                raise TableError(503)
            return bytes(raw), mime
        except (httpx.HTTPError, ValueError, TypeError, KeyError):
            raise TableError(503) from None

    async def combat_mechanics(self, token, context, rid, *, owners=None):
        from rpg_table.combat import mechanics
        if token['source_ref'].startswith('characters:'):
            body = await self.character(token['source_ref'], context, rid, owners=owners)
            return mechanics(body, context['edition_id'])
        body = await self.npc(token['source_ref'], context, rid, resolve_rules=True)
        return mechanics(body, context['edition_id'], npc=True)

    async def validate_state(self, state, context, rid, *, existing_tokens=()):
        """Validate before persistence; return metadata only to the server caller."""
        try:
            result = {}
            if state.map.asset_ref:
                result[state.map.asset_ref] = await self.media(state.map.asset_ref, context, rid, public=True, battlemap=True)
            owners = None
            if any(token.source_ref.startswith('characters:') for token in state.tokens):
                session_id = context['session']['id'].removeprefix('session/')
                owners = await self.hub.owners(context, session_id, rid)
                # Absence from the live roster removes movement rights, not the
                # persisted identity of an existing token. Its real sheet is read below.
                for previous in existing_tokens:
                    ref = previous['source_ref']
                    if previous.get('owner_sub') and any(t.id == previous['id'] and t.source_ref == ref for t in state.tokens):
                        owners.setdefault(ref, previous['owner_sub'])
            for token in state.tokens:
                if token.source_ref not in result:
                    if token.source_ref.startswith('characters:'):
                        if token.source_ref not in owners:
                            raise TableError(422)
                        result[token.source_ref] = await self.character(token.source_ref, context, rid, owners=owners)
                    else:
                        result[token.source_ref] = await self.npc(token.source_ref, context, rid)
                if token.asset_ref:
                    # Each usage is checked: a previously secret usage must not bypass public revelation.
                    result[token.asset_ref] = await self.media(token.asset_ref, context, rid, public=token.visibility == 'public')
            return result
        except (KeyError, TypeError, AttributeError, ValueError):
            raise TableError(503) from None
