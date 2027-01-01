"""Opaque browser sessions and two backend-only PKCE grants; never expose a JWT."""
import asyncio
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import tempfile
from datetime import datetime, timezone
from time import time
from urllib.parse import urlencode
from uuid import UUID, uuid4

import httpx
from sqlalchemy.engine import make_url

from rpg_table.config import trusted_url
from rpg_table.errors import TableError, request_id


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


# Sans 0/O ni 1/I/L : le code s'affiche sur la télé et se tape sur le téléphone de l'hôte.
ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'
CODE_LENGTH = 6  # ES-5 (CDC Écran salle) : code à six caractères


def normalize_code(value):
    """Majuscules, espaces et tirets retirés ; None si ce ne peut pas être un code de télé."""
    code = ''.join(ch for ch in str(value or '').upper() if ch.isalnum())
    return code if len(code) == CODE_LENGTH and all(ch in ALPHABET for ch in code) else None


def iso(value):
    return None if value is None else datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')


def canonical(value):
    if value == '/':
        return value
    match = re.fullmatch(r'/sessions/([0-9a-f-]{36})(?:/tv|/screen)?', value or '')
    try:
        if not match or str(UUID(match[1])) != match[1]:
            raise ValueError()
    except ValueError:
        raise TableError(422) from None
    return value


class Browser:
    def __init__(self, settings, identity, *, transport=None):
        self.settings, self.identity, self.transport = settings, identity, transport
        self.origin = os.environ.get('TABLE_UI_ORIGIN', settings.allowed_origins[0]).rstrip('/')
        trusted_url(self.origin, settings.development, origin=True)
        self.cookie = 'rpg-table-dev-session' if settings.development else '__Host-rpg-session'
        self.login_cookie = 'rpg-table-dev-login' if settings.development else '__Host-rpg-login'
        # Télé (P-5) : cookie opaque ; elle affiche un code, l'hôte la rattache à SA session (lecture seule, vue publique).
        self.tv_cookie = 'rpg-table-dev-tv' if settings.development else '__Host-rpg-tv'
        self.pair_attempts, self.tv_failures = {}, {}  # créations de télé par adresse ; échecs de code par clé
        database = make_url(settings.database_url)
        self.temporary = None
        if os.environ.get('TABLE_BROWSER_DATA_DIR'):
            directory = Path(os.environ['TABLE_BROWSER_DATA_DIR'])
        elif database.drivername.startswith('sqlite') and database.database not in (None, '', ':memory:'):
            directory = Path(database.database).parent
        else:
            self.temporary = tempfile.TemporaryDirectory(prefix='table-browser-')
            directory = Path(self.temporary.name)
        directory.mkdir(parents=True, exist_ok=True)
        self.database = directory / 'browser.sqlite'
        fd = os.open(self.database, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            metadata = os.fstat(fd)
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_uid != os.getuid():
                raise ValueError('Invalid private browser database')
        finally:
            os.close(fd)
        with self.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS browser_session (key TEXT PRIMARY KEY, token TEXT NOT NULL, subject TEXT NOT NULL, expires REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS browser_pending (state TEXT PRIMARY KEY, browser TEXT NOT NULL, verifier TEXT NOT NULL, kind TEXT NOT NULL, main_key TEXT, destination TEXT NOT NULL, session_ref TEXT, expires REAL NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS browser_presence (main_key TEXT NOT NULL, session_ref TEXT NOT NULL, token TEXT NOT NULL, subject TEXT NOT NULL, character_ref TEXT, expires REAL NOT NULL, last_heartbeat REAL NOT NULL DEFAULT 0, PRIMARY KEY(main_key,session_ref))')
            # P-5 remplace l'appairage inverse du lot 3 (browser_tv) : une télé en attente (session_id NULL) porte un code.
            db.execute('DROP TABLE IF EXISTS browser_tv')
            db.execute('CREATE TABLE IF NOT EXISTS browser_tv_device (key TEXT PRIMARY KEY, code TEXT UNIQUE, session_id TEXT, pairing_id TEXT UNIQUE, paired_at REAL, last_seen REAL, expires REAL NOT NULL, code_at REAL)')
            if 'code_at' not in {row['name'] for row in db.execute('PRAGMA table_info(browser_tv_device)')}:
                db.execute('ALTER TABLE browser_tv_device ADD COLUMN code_at REAL')
        self.locks = {}

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def csrf(cookie):
        return digest('rpg-table-csrf:' + cookie)

    def check_csrf(self, request, cookie, supplied=None):
        if request.headers.get('origin') != self.origin or not cookie:
            raise TableError(403)
        actual = supplied if supplied is not None else request.headers.get('x-csrf-token', '')
        if not secrets.compare_digest(self.csrf(cookie), actual):
            raise TableError(403)

    def begin(self, destination, *, main_cookie=None, presence=False):
        destination = canonical(destination)
        if presence and destination == '/':
            raise TableError(422)
        browser, state, verifier = [secrets.token_urlsafe(32) for _ in range(3)]
        session_ref = 'session/' + destination.split('/')[2] if presence else None
        with self.db() as db:
            db.execute('DELETE FROM browser_pending WHERE expires<=?', (time(),))
            db.execute('DELETE FROM browser_session WHERE expires<=?', (time(),))
            db.execute('DELETE FROM browser_presence WHERE expires<=? OR main_key NOT IN (SELECT key FROM browser_session)', (time(),))
            if db.execute('SELECT COUNT(*) FROM browser_pending').fetchone()[0] >= 1000:
                raise TableError(503)
            db.execute('INSERT INTO browser_pending VALUES (?,?,?,?,?,?,?,?)',
                (digest(state), digest(browser), verifier, 'presence' if presence else 'main',
                 digest(main_cookie) if main_cookie else None, destination, session_ref, time() + 300))
        client = 'table-presence' if presence else 'table'
        callback = self.origin + ('/auth/presence/callback' if presence else '/auth/callback')
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        args = {'client_id': client, 'redirect_uri': callback, 'state': state,
                'code_challenge': challenge, 'code_challenge_method': 'S256'}
        if presence:
            args['session_ref'] = session_ref
        return browser, self.settings.hub_origin + '/oauth/authorize?' + urlencode(args)

    async def request(self, method, path, rid, *, token=None, body=None):
        headers = {'X-Request-ID': rid}
        if token:
            headers['Authorization'] = 'Bearer ' + token
        try:
            async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False, transport=self.transport) as client:
                async with client.stream(method, self.settings.hub_origin + path, json=body, headers=headers) as response:
                    if response.status_code >= 300:
                        raise TableError(response.status_code if response.status_code in (401,403,404,409,422,429) else 503)
                    data = bytearray()
                    async for part in response.aiter_bytes():
                        data.extend(part)
                        if len(data) > 32768:
                            raise TableError(503)
            result = json.loads(data)
            if not isinstance(result, dict):
                raise ValueError()
            return result
        except TableError:
            raise
        except (httpx.HTTPError, ValueError, TypeError):
            raise TableError(503) from None

    async def principal(self, cookie):
        if not cookie or len(cookie) > 128:
            raise TableError(401)
        return await self.principal_key(digest(cookie))

    async def principal_key(self, key):
        with self.db() as db:
            row = db.execute('SELECT * FROM browser_session WHERE key=?', (key,)).fetchone()
        if row is None or row['expires'] <= time():
            raise TableError(401)
        actor = await self.identity.verify(row['token'])
        if actor['token_use'] != 'user' or actor['sub'] != row['subject']:
            raise TableError(401)
        # Recheck after a possible JWKS fetch: logout must win over in-flight verification.
        with self.db() as db:
            current = db.execute('SELECT expires FROM browser_session WHERE key=?', (key,)).fetchone()
        if current is None or current['expires'] <= time():
            raise TableError(401)
        return actor | {'_browser_key': key}

    async def callback(self, pending_cookie, state, code, rid, *, main_cookie=None, presence=False):
        if (not pending_cookie or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', state or '')
                or not re.fullmatch(r'[A-Za-z0-9_-]{32,128}', code or '')):
            raise TableError(403)
        with self.db() as db:
            row = db.execute('SELECT * FROM browser_pending WHERE state=?', (digest(state),)).fetchone()
            if (row is None or row['expires'] <= time() or row['kind'] != ('presence' if presence else 'main')
                    or not secrets.compare_digest(row['browser'], digest(pending_cookie))
                    or presence and (not main_cookie or row['main_key'] != digest(main_cookie))):
                raise TableError(403)
            db.execute('DELETE FROM browser_pending WHERE state=?', (digest(state),))
        callback = self.origin + ('/auth/presence/callback' if presence else '/auth/callback')
        body = {'client_id': 'table-presence' if presence else 'table', 'redirect_uri': callback,
                'code': code, 'code_verifier': row['verifier']}
        if presence:
            body['session_ref'] = row['session_ref']
        result = await self.request('POST', '/oauth/token', rid, body=body)
        token = result.get('access_token')
        if result.get('token_type') != 'Bearer':
            raise TableError(503)
        if not presence:
            actor = await self.identity.verify(token)
            if actor['token_use'] != 'user':
                raise TableError(403)
            cookie = secrets.token_urlsafe(32)
            with self.db() as db:
                db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest(cookie), token, actor['sub'], actor['exp']))
            return cookie, row['destination']
        actor = await self.principal(main_cookie)
        try:
            granted = await self.identity.verify(token, audience='rpg-hub')
            if (granted['token_use'] != 'user' or granted['sub'] != actor['sub']
                    or granted.get('purpose') != 'table_presence' or granted.get('scope') != ['hub:state']
                    or granted.get('session_ref') != row['session_ref']
                    or not re.fullmatch(r'[0-9a-f]{64}', granted.get('browser_ref', ''))
                    or granted.get('character_ref') is not None and not re.fullmatch(
                        r'characters:character/[0-9a-f-]{36}', granted['character_ref'])):
                raise ValueError()
        except (TableError, ValueError, TypeError):
            raise TableError(403) from None
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO browser_presence VALUES (?,?,?,?,?,?,0)',
                (digest(main_cookie), row['session_ref'], token, actor['sub'], granted.get('character_ref'), granted['exp']))
        return None, row['destination']

    def presence_ready(self, cookie, session_id):
        with self.db() as db:
            row = db.execute('SELECT expires FROM browser_presence WHERE main_key=? AND session_ref=?',
                             (digest(cookie), 'session/' + session_id)).fetchone()
        return row is not None and row['expires'] > time()

    async def close_session(self, cookie, session_id, version, rid):
        """« Terminer la séance » (YVE-544) : le MJ clôt SA séance au hub avec sa présence dans ce navigateur, seul autre usage
        que rpg-hub accepte de ce jeton. Le hub refuse tout autre acteur ou état (403, 404, 409)."""
        with self.db() as db:
            row = db.execute('SELECT token, expires FROM browser_presence WHERE main_key=? AND session_ref=?',
                             (digest(cookie), 'session/' + session_id)).fetchone()
        if row is None or row['expires'] <= time():
            raise TableError(401, code='presence_authorization_required')
        if type(version) is not int:
            raise TableError(503)
        await self.request('PATCH', '/api/v1/sessions/' + session_id, rid, token=row['token'],
                           body={'expected_version': version, 'state': 'closed'})

    async def heartbeat(self, cookie, session_id, rid):
        actor = await self.principal(cookie)
        key = (actor['_browser_key'], session_id)
        if key not in self.locks and len(self.locks) >= 1000:
            self.locks = {k: value for k, value in self.locks.items() if value.locked()}
            if len(self.locks) >= 1000:
                raise TableError(429)
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            # Another heartbeat may have held the lock past local logout/expiry.
            await self.validate_actor(actor)
            with self.db() as db:
                row = db.execute('SELECT * FROM browser_presence WHERE main_key=? AND session_ref=?',
                    (key[0], 'session/' + session_id)).fetchone()
            if row is None or row['expires'] <= time() or row['subject'] != actor['sub']:
                raise TableError(401, code='presence_authorization_required')
            if row['last_heartbeat'] > time() - 20:
                return {'status': 'present', 'expires_in': 90}
            try:
                value = await self.request('PUT', '/api/v1/sessions/' + session_id + '/presence', rid,
                    token=row['token'], body={'character_ref': row['character_ref']})
            except TableError as error:
                # A transport outage is not a withdrawal of the user's grant.
                # Keep its original expiry and heartbeat; still fail this request.
                if error.status in (401, 403, 404, 409, 422):
                    with self.db() as db:
                        db.execute('DELETE FROM browser_presence WHERE main_key=? AND session_ref=? AND token=?',
                                   (key[0], row['session_ref'], row['token']))
                raise
            await self.validate_actor(actor)
            with self.db() as db:
                updated = db.execute('UPDATE browser_presence SET last_heartbeat=? WHERE main_key=? AND session_ref=? AND token=? AND expires>?',
                           (time(), key[0], row['session_ref'], row['token'], time()))
                if updated.rowcount != 1:
                    raise TableError(401, code='presence_authorization_required')
            return {'status': 'present', 'expires_in': value.get('expires_in', 90)}

    tv_lifetime = 12 * 3600
    tv_code_lifetime = 300  # ES-4 : un code non utilisé expire après quelques minutes
    max_pending_tvs = 1000
    # Échecs de code tolérés par minute : par session, par hôte (sujet) et pour tout le processus.
    tv_failure_limits = {'session': 10, 'host': 10, 'all': 100}

    def pair_allowed(self, client):
        """Au plus 10 nouvelles télés par minute et par adresse (adresse réelle du client : voir docs/modes.md)."""
        now = time()
        if len(self.pair_attempts) > 4096:
            self.pair_attempts = {k: v for k, v in self.pair_attempts.items() if v and v[-1] > now - 60}
        recent = [t for t in self.pair_attempts.get(client, []) if t > now - 60]
        if len(recent) >= 10:
            self.pair_attempts[client] = recent
            raise TableError(429)
        self.pair_attempts[client] = recent + [now]

    @staticmethod
    def fresh_code(db):
        while True:
            code = ''.join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
            if db.execute('SELECT 1 FROM browser_tv_device WHERE code=?', (code,)).fetchone() is None:
                return code

    def tv_device(self, cookie, client):
        """GET /tv : la télé rattachée ou en attente de ce cookie ; sinon une nouvelle, avec un code unique.
        Une télé en attente vit 5 minutes, prolongées à chaque rafraîchissement ; son code, lui, change toutes les
        5 minutes même si la page reste ouverte. Au-delà de max_pending_tvs, les télés en attente les moins récemment
        rafraîchies sont oubliées (jamais une télé rattachée)."""
        now = time()
        with self.db() as db:
            db.execute('DELETE FROM browser_tv_device WHERE expires<=?', (now,))
            row = db.execute('SELECT * FROM browser_tv_device WHERE key=?', (digest(cookie),)).fetchone() if cookie and len(cookie) <= 128 else None
            if row is not None and row['session_id']:
                return cookie, dict(row)
            if row is None:
                self.pair_allowed(client)
                pending = db.execute('SELECT COUNT(*) FROM browser_tv_device WHERE session_id IS NULL').fetchone()[0]
                if pending >= self.max_pending_tvs:
                    db.execute('DELETE FROM browser_tv_device WHERE key IN (SELECT key FROM browser_tv_device WHERE session_id IS NULL '
                               'ORDER BY expires LIMIT ?)', (pending - self.max_pending_tvs + 1,))
                cookie = secrets.token_urlsafe(32)
                db.execute('INSERT INTO browser_tv_device (key, code, code_at, expires) VALUES (?,?,?,?)',
                           (digest(cookie), self.fresh_code(db), now, now + self.tv_code_lifetime))
            elif not row['code'] or (row['code_at'] or 0) <= now - self.tv_code_lifetime:
                db.execute('UPDATE browser_tv_device SET code=NULL WHERE key=?', (row['key'],))
                db.execute('UPDATE browser_tv_device SET code=?, code_at=? WHERE key=?', (self.fresh_code(db), now, row['key']))
            db.execute('UPDATE browser_tv_device SET expires=? WHERE key=?', (now + self.tv_code_lifetime, digest(cookie)))
            return cookie, dict(db.execute('SELECT * FROM browser_tv_device WHERE key=?', (digest(cookie),)).fetchone())

    @staticmethod
    def pairing_view(row):
        return {'id': row['pairing_id'], 'paired_at': iso(row['paired_at']), 'last_seen_at': iso(row['last_seen'])}

    def attach_tv(self, session_id, value, host='?'):
        """L'hôte saisit le code affiché par la télé. Échecs bornés par minute par session, par hôte et en tout
        (tv_failure_limits), puis 429 même pour le bon code : 31⁶ codes ne se devinent pas en une heure."""
        now = time()
        if len(self.tv_failures) > 8192:
            self.tv_failures = {k: v for k, v in self.tv_failures.items() if v and v[-1] > now - 60}
        keys = {('session', session_id): self.tv_failure_limits['session'], ('host', host): self.tv_failure_limits['host'],
                ('all',): self.tv_failure_limits['all']}
        recent = {key: [t for t in self.tv_failures.get(key, []) if t > now - 60] for key in keys}
        self.tv_failures.update(recent)
        if any(len(recent[key]) >= limit for key, limit in keys.items()):
            raise TableError(429)
        code = normalize_code(value)
        with self.db() as db:
            row = db.execute('SELECT * FROM browser_tv_device WHERE code=? AND session_id IS NULL AND expires>? AND code_at>?',
                             (code, now, now - self.tv_code_lifetime)).fetchone() if code else None
            if row is not None:
                db.execute('UPDATE browser_tv_device SET code=NULL, session_id=?, pairing_id=?, paired_at=?, last_seen=NULL, expires=? WHERE key=?',
                           (session_id, str(uuid4()), now, now + self.tv_lifetime, row['key']))
                return self.pairing_view(db.execute('SELECT * FROM browser_tv_device WHERE key=?', (row['key'],)).fetchone())
        for key in keys:
            self.tv_failures[key] = recent[key] + [now]
        raise TableError(404, code='tv_code_unknown')

    def tv_pairings(self, session_id):
        with self.db() as db:
            rows = db.execute('SELECT * FROM browser_tv_device WHERE session_id=? AND expires>? ORDER BY paired_at',
                              (session_id, time())).fetchall()
        return [self.pairing_view(row) for row in rows]

    def release_tv(self, key, db=None):
        """Remet une télé en attente (même cookie) ; /tv lui donnera un nouveau code."""
        if db is None:
            with self.db() as db:
                return self.release_tv(key, db)
        db.execute('UPDATE browser_tv_device SET code=NULL, session_id=NULL, pairing_id=NULL, paired_at=NULL, last_seen=NULL, expires=? WHERE key=?',
                   (time() + self.tv_code_lifetime, key))

    def release_session_tvs(self, session_id):
        """Fin de partie : toutes les télés de la session redeviennent en attente. Rend leurs clés."""
        with self.db() as db:
            keys = [row['key'] for row in db.execute('SELECT key FROM browser_tv_device WHERE session_id=?', (session_id,))]
            for key in keys:
                self.release_tv(key, db)
        return keys

    def detach_tv(self, session_id, pairing_id):
        """Révocation immédiate : la télé redevient en attente (même cookie, nouveau code sur /tv). Rend sa clé."""
        with self.db() as db:
            row = db.execute('SELECT key FROM browser_tv_device WHERE session_id=? AND pairing_id=?', (session_id, pairing_id)).fetchone()
            if row is None:
                raise TableError(404)
            self.release_tv(row['key'], db)
        return row['key']

    def tv_principal(self, cookie):
        if not cookie or len(cookie) > 128:
            raise TableError(401)
        key, now = digest(cookie), time()
        with self.db() as db:
            row = db.execute('SELECT * FROM browser_tv_device WHERE key=?', (key,)).fetchone()
            if row is None or row['expires'] <= now or not row['session_id']:
                raise TableError(401)
            if row['last_seen'] is None or row['last_seen'] < now - 30:
                db.execute('UPDATE browser_tv_device SET last_seen=? WHERE key=?', (now, key))
        return {'sub': 'tv/' + key[:32], 'token_use': 'tv', 'scope': ['table:read'], 'campaigns': {},
                'exp': row['expires'], '_tv_key': key, '_tv_session': row['session_id']}

    def tv_session(self, request):
        """Session de la TV si la requête ne porte que le cookie TV (jamais en plus d'une identité)."""
        if request.cookies.get(self.cookie) or request.headers.get('authorization') is not None:
            return None
        cookie = request.cookies.get(self.tv_cookie)
        if not cookie:
            return None
        try:
            return self.tv_principal(cookie)['_tv_session']
        except TableError:
            return None

    async def actor(self, request):
        # La requête (méthode, chemin, vue) suit l'acteur : un observateur n'a que les lectures de la télé (hub.OBSERVER_READS).
        route = (request.method, request.scope.get('path'), request.query_params.get('view'))
        if request.headers.get('authorization') is not None:
            if request.headers.get('origin') is not None or request.headers.get('cookie'):
                raise TableError(401)
            from rpg_table.auth import bearer
            # Jeton Bearer (API, MCP rejoué en REST) : jamais de route d'observateur, qui ne lit que par son navigateur.
            return await self.identity.verify(bearer(request.headers))
        if not request.cookies.get(self.cookie) and request.cookies.get(self.tv_cookie):
            tv = request.cookies[self.tv_cookie]
            actor = self.tv_principal(tv)
            if request.method not in ('GET', 'HEAD', 'OPTIONS'):
                self.check_csrf(request, tv)
            return actor
        cookie = request.cookies.get(self.cookie)
        actor = await self.principal(cookie)
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            self.check_csrf(request, cookie)
        return actor | {'_route': route}

    async def websocket_actor(self, socket, session_id):
        if (socket.headers.get('origin') == self.origin and socket.headers.get('authorization') is None
                and not socket.cookies.get(self.cookie) and socket.cookies.get(self.tv_cookie)):
            return self.tv_principal(socket.cookies[self.tv_cookie])
        if (socket.headers.get('origin') != self.origin or socket.headers.get('authorization') is not None
                or not socket.cookies.get(self.cookie)):
            raise TableError(401)
        cookie = socket.cookies[self.cookie]
        actor = await self.principal(cookie)
        route = ('WS', f'/api/v1/sessions/{session_id}/ws', None)
        if not self.presence_ready(cookie, session_id):
            # Un observateur (CDC Rôle observateur) n'a ni place ni présence ; un membre sans présence est refusé par
            # hub.authorize (401 presence_authorization_required), comme avant.
            return actor | {'_presence': False, '_route': route}
        await self.heartbeat(cookie, session_id, request_id())
        return actor | {'_browser_session_id': session_id, '_route': route}

    async def validate_actor(self, actor):
        if actor.get('_tv_key'):
            with self.db() as db:
                row = db.execute('SELECT expires, session_id FROM browser_tv_device WHERE key=?', (actor['_tv_key'],)).fetchone()
            # Détachée par l'hôte (ou rattachée ailleurs) : plus rien à lire, tout de suite.
            if row is None or row['expires'] <= time() or row['session_id'] != actor['_tv_session']:
                raise TableError(401)
        if actor.get('_browser_key'):
            current = await self.principal_key(actor['_browser_key'])
            if current['sub'] != actor['sub']:
                raise TableError(401)
            if actor.get('_browser_session_id'):
                with self.db() as db:
                    presence = db.execute('SELECT expires FROM browser_presence WHERE main_key=? AND session_ref=?',
                        (actor['_browser_key'], 'session/' + actor['_browser_session_id'])).fetchone()
                if presence is None or presence['expires'] <= time():
                    raise TableError(401)

    def logout(self, cookie):
        with self.db() as db:
            key = digest(cookie or '')
            db.execute('DELETE FROM browser_session WHERE key=?', (key,))
            db.execute('DELETE FROM browser_presence WHERE main_key=?', (key,))
            db.execute('DELETE FROM browser_pending WHERE main_key=?', (key,))

