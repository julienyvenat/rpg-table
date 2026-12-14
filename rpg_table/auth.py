"""Identité : vérification des JWT, cache JWKS et lecture des secrets via rpg-kit.

La vérification RS256, le cache JWKS (TTL strict de 300 s, rafraîchissement sur `kid` inconnu seul, 1 / 30 s, 64 Kio,
1 à 8 clés) et la lecture stricte des fichiers privés viennent de rpg-kit (`rpg_kit.jwks`, `rpg_kit.secrets`) ;
restent ici les erreurs, les scopes et l'extraction du Bearer du service.
"""
import json
from time import monotonic, time

from rpg_kit.identity import InvalidIdentity
from rpg_kit.jwks import AsyncJwksCache
from rpg_kit.secrets import PrivateFileError, read_private_file

from rpg_table.errors import TableError


def hub_secret(path):
    """Secret machine du client table (fichier privé 600, 128 octets au plus) ; toute anomalie est un 503 générique."""
    if path is None:
        raise TableError(503)
    try:
        return read_private_file(path, 128).decode().strip()
    except (PrivateFileError, UnicodeError):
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
    """Jeton Bearer -> claims vérifiés. Toute anomalie, y compris l'absence de clé utilisable (source JWKS en panne,
    cache expiré), est un 401 (contrat identity-v1)."""

    def __init__(self, settings, *, transport=None, clock=monotonic):
        self.settings = settings
        self.cache = AsyncJwksCache(settings.jwks_url, development=settings.development,
            transport=transport, clock=clock)

    async def verify(self, token, audience='rpg-table'):
        try:
            claims = await self.cache.verify(token, issuer=self.settings.issuer, audience=audience)
        except InvalidIdentity:
            raise TableError(401) from None
        from rpg_table.logging_utils import bind
        bind(user_id=claims.get('sub'))
        return claims


def unverified_campaigns(token):
    """Campagnes d'un jeton machine que la table a elle-même obtenu du hub (décision de cache seulement)."""
    import base64
    try:
        payload = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        return claims.get('campaigns') or {}
    except (IndexError, ValueError, TypeError, AttributeError):
        return {}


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
