"""Browser pages and narrow SSO/heartbeat facade over the existing room authority."""
from contextlib import suppress
from html import escape
import secrets
from urllib.parse import parse_qs, urlencode
from uuid import UUID

from fastapi import Request, Query
import re
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import Field

from rpg_table.browser import canonical, digest
from rpg_table.errors import TableError, request_id
from rpg_table.schemas import Strict


class TvPairing(Strict):
    """Code affiché par la télé, saisi par l'hôte (casse, espaces et tirets indifférents)."""
    code: str = Field(min_length=1, max_length=16)


HEADERS = {'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff'}
# Play pages. `media-src data:`: PixiJS probes how the browser uploads a transparent video with a tiny `data:` clip
# (combat visual effects, lot 2); a media URL runs no code. No `unsafe-eval`: PixiJS uses its static polyfills.
# `img-src data:`: the problem report's screen capture (guided messages v1.1, ME-17) draws the page through a
# `data:image/svg+xml` image and previews the JPEG it gets; an image runs no code.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob: data:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self' ")


def attach_browser(app, browser):
    def cookie(response, name, value, age):
        response.set_cookie(name, value, max_age=max(0, int(age)), secure=not browser.settings.development,
                            httponly=True, samesite='lax', path='/')

    def clear(response, name):
        response.delete_cookie(name, secure=not browser.settings.development, httponly=True, samesite='lax', path='/')

    def page(body, head=''):
        return HTMLResponse('<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Table de jeu RPG</title><link rel="stylesheet" href="/static/play/app.css">' + head + '</head><body>' + body + '</body></html>', headers=HEADERS | {
            'Referrer-Policy': 'same-origin', 'Content-Security-Policy': CSP + browser.settings.hub_origin})

    async def fields(request, allowed):
        raw = bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw) > 4096:
                raise TableError(422)
        if request.headers.get('content-type', '').split(';')[0] != 'application/x-www-form-urlencoded':
            raise TableError(422)
        try:
            data = parse_qs(raw.decode(), strict_parsing=True, keep_blank_values=True, max_num_fields=5)
            if set(data) - allowed or any(len(values) != 1 for values in data.values()):
                raise ValueError()
            return {key: values[0] for key, values in data.items()}
        except (ValueError, UnicodeError):
            raise TableError(422) from None

    @app.get('/favicon.ico', include_in_schema=False)
    async def favicon():
        return Response(status_code=204)

    @app.get('/', include_in_schema=False)
    async def home():
        return page('<main class="welcome"><h1>Votre table, votre aventure</h1><p>Ouvrez une session depuis RPG Hub pour retrouver votre groupe.</p><a class="button" href="' + escape(browser.settings.hub_origin, quote=True) + '">Ouvrir RPG Hub</a></main>')

    @app.get('/auth/login', include_in_schema=False)
    async def login(request: Request, return_to: str = '/'):
        if set(request.query_params) - {'return_to'} or len(request.query_params.getlist('return_to')) > 1:
            raise TableError(422)
        pending, url = browser.begin(canonical(return_to))
        response = RedirectResponse(url, 303, headers=HEADERS)
        cookie(response, browser.login_cookie, pending, 300)
        return response

    @app.get('/auth/manual', include_in_schema=False)
    async def manual(return_to: str = '/'):
        destination = canonical(return_to)
        nonce = secrets.token_urlsafe(32)
        response = page('<main class="welcome"><h1>Rejoindre votre table</h1><p>Connectez-vous avec votre compte RPG Hub. Vos identifiants restent sur le hub.</p><form method="post" action="/auth/start"><input type="hidden" name="csrf_token" value="' + browser.csrf(nonce) + '"><input type="hidden" name="return_to" value="' + escape(destination, quote=True) + '"><button>Se connecter avec RPG Hub</button></form></main>')
        cookie(response, browser.login_cookie, nonce, 300)
        return response

    @app.post('/auth/start', include_in_schema=False)
    async def start(request: Request):
        data = await fields(request, {'csrf_token', 'return_to'})
        browser.check_csrf(request, request.cookies.get(browser.login_cookie), data.get('csrf_token', ''))
        pending, url = browser.begin(data.get('return_to', '/'))
        response = RedirectResponse(url, 303, headers=HEADERS)
        cookie(response, browser.login_cookie, pending, 300)
        return response

    @app.get('/auth/callback', include_in_schema=False)
    async def callback(request: Request, state: str, code: str):
        if set(request.query_params) != {'state', 'code'} or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params):
            raise TableError(422)
        try:
            value, destination = await browser.callback(request.cookies.get(browser.login_cookie), state, code,
                                                         request_id(request.headers.get('x-request-id')))
            actor = await browser.principal(value)
        except TableError as error:
            if 'text/html' not in request.headers.get('accept', ''): raise
            response = page('<main class="welcome"><h1>Connexion interrompue</h1><p>Réessayez pour retrouver votre table.</p><a href="/auth/login">Réessayer la connexion</a></main>')
            response.status_code = error.status
            return response
        from time import time
        response = RedirectResponse(destination, 303, headers=HEADERS)
        cookie(response, browser.cookie, value, actor['exp'] - time())
        clear(response, browser.login_cookie)
        return response

    @app.get('/auth/me')
    async def me(request: Request):
        if browser.tv_session(request):
            actor = browser.tv_principal(request.cookies[browser.tv_cookie])
            return {'subject': actor['sub'], 'expires_at': actor['exp'], 'tv': True,
                    'csrf_token': browser.csrf(request.cookies[browser.tv_cookie]), 'hub_origin': browser.settings.hub_origin}
        actor = await browser.principal(request.cookies.get(browser.cookie))
        return {'subject': actor['sub'], 'expires_at': actor['exp'],
                'csrf_token': browser.csrf(request.cookies[browser.cookie]), 'hub_origin': browser.settings.hub_origin}

    @app.get('/tv', include_in_schema=False)
    async def tv_pairing(request: Request):
        """P-5 : la télé affiche un code (et son QR) ; l'hôte la rattache depuis son salon. Aucun compte sur la télé."""
        client = request.client.host if request.client else 'unknown'
        value, row = browser.tv_device(request.cookies.get(browser.tv_cookie), client)
        if row['session_id']:
            # Partie close : la télé redevient en attente avec un nouveau code (une panne du hub ne détache rien).
            try:
                context = await app.state.hub.request('GET', f'/api/v1/sessions/{row["session_id"]}/context', request_id(),
                                                      params={'limit': 200, 'offset': 0})
                closed = context['session']['state'] == 'closed'
            except (TableError, KeyError, TypeError):
                closed = False
            if closed:
                browser.release_tv(digest(value))
                value, row = browser.tv_device(value, client)
        if row['session_id']:
            response = RedirectResponse('/sessions/' + row['session_id'] + '/tv', 303, headers=HEADERS)
        else:
            code = row['code']
            # Sans JavaScript : la page se recharge seule jusqu'au rattachement (puis redirection vers la partie).
            response = page('<main class="welcome tv-pair"><h1>Connecter la télé</h1><p class="tv-code" aria-label="Code de la télé">' + code
                + '</p><figure class="tv-qr">' + qr_svg(browser.settings.hub_origin + '/tv/' + code, 'QR de rattachement de la télé') + '</figure><p>Sur le téléphone de l’hôte : scannez ce code ou saisissez <strong>'
                + code + '</strong> dans le salon d’attente, ou dans le panneau « Télé » de la table du MJ.</p><p class="muted small" role="status">Cet écran s’ouvrira tout seul sur la partie.</p></main>',
                '<meta http-equiv="refresh" content="3"><style>:root,body{background:#06090b}.tv-pair{text-align:center;max-width:900px;margin:3vh auto}'
                '.tv-pair .tv-code{font:700 clamp(4rem,min(16vw,22vh),10rem)/1 ui-monospace,monospace;letter-spacing:.2em;color:#f2e3c6;margin:.5rem 0}'
                '.tv-qr{margin:1rem auto;width:min(34vh,320px)}.tv-qr svg{width:100%;height:auto;display:block;border-radius:8px}'
                '.tv-pair p{font-size:clamp(1rem,2.2vw,1.5rem)}</style>')
        cookie(response, browser.tv_cookie, value, browser.tv_lifetime)
        return response

    def qr_svg(url, title):
        import io
        import segno
        buffer = io.BytesIO()
        segno.make(url, error='m').save(buffer, kind='svg', scale=8, border=2, dark='#0b1418', light='#ffffff',
                                        xmldecl=False, svgns=True, title=title)
        return buffer.getvalue().decode()

    async def tv_lobby_context(ident, request):
        """Écran de ralliement (ES-3) : réservé à la télé rattachée à CETTE partie, partie démarrée ou non."""
        if request.query_params:
            raise TableError(422)
        session = browser.tv_session(request)
        if session is None:
            raise TableError(403 if request.cookies.get(browser.cookie) or request.headers.get('authorization') is not None else 401)
        if session != str(ident):
            raise TableError(403)
        actor = await browser.actor(request)
        return await app.state.hub.authorize(actor, str(ident), request_id(), permission='read', running=False)

    lobby_names = {}  # (session, fiche) -> (nom affiché ou None, lu à) ; relu après 60 s, échecs compris

    @app.get('/api/v1/sessions/{ident}/tv-lobby')
    async def tv_lobby(ident: UUID, request: Request):
        """ES-3 : adresse pour rejoindre (le salon de la partie sur le hub, jamais le lien d'invitation) et joueurs
        connectés (présents depuis moins de 90 s d'après le hub) ; un nom de personnage et un rôle, rien d'autre."""
        value = await tv_lobby_context(ident, request)
        from time import time
        if len(lobby_names) > 4096:
            lobby_names.clear()
        players = []
        for participant in value['participants']:
            gm, ref = participant.get('role') == 'gm', participant.get('character_ref')
            key, name = (str(ident), ref), None
            if not gm and isinstance(ref, str):
                if key not in lobby_names or lobby_names[key][1] < time() - 60:
                    with suppress(TableError, AttributeError):
                        found = (await app.state.sources.character(ref, value, request_id())).get('name')
                        name = found.strip()[:80] if isinstance(found, str) and found.strip() else None
                    lobby_names[key] = (name, time())
                name = lobby_names[key][0]
            players.append({'name': name, 'role': 'gm' if gm else 'player'})
        return {'join_url': join_url(ident), 'players': players}

    def join_url(ident):
        # Page du siège : celle des joueurs membres (le salon /games/{id} est réservé à l’hôte).
        return browser.settings.hub_origin + '/games/' + str(ident) + '/seat'

    @app.get('/api/v1/sessions/{ident}/tv-lobby/qr.svg', include_in_schema=False)
    async def tv_lobby_qr(ident: UUID, request: Request):
        await tv_lobby_context(ident, request)
        return Response(qr_svg(join_url(ident), 'QR pour rejoindre la partie'),
                        media_type='image/svg+xml', headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'})

    async def host(ident, request, permission):
        """Même autorisation que « prépare-toi » : l'hôte (utilisateur MJ) de la session, partie démarrée ou non."""
        if request.query_params:
            raise TableError(422)
        actor = await browser.actor(request)
        if actor.get('token_use') != 'user':
            raise TableError(403)
        await app.state.hub.authorize(actor, str(ident), request.state.request_id, permission=permission, gm=True, running=False)
        return actor

    @app.post('/api/v1/sessions/{ident}/tv-pairings', status_code=201)
    async def tv_attach(ident: UUID, body: TvPairing, request: Request):
        actor = await host(ident, request, 'write')
        app.state.rooms.rate(actor['sub'])
        return browser.attach_tv(str(ident), body.code, actor['sub'])

    @app.get('/api/v1/sessions/{ident}/tv-pairings')
    async def tv_list(ident: UUID, request: Request):
        await host(ident, request, 'read')
        return {'items': browser.tv_pairings(str(ident))}

    @app.delete('/api/v1/sessions/{ident}/tv-pairings/{pairing}', status_code=204)
    async def tv_detach(ident: UUID, pairing: UUID, request: Request):
        actor = await host(ident, request, 'write')
        app.state.rooms.rate(actor['sub'])
        await app.state.rooms.drop_tvs([browser.detach_tv(str(ident), str(pairing))])
        return Response(status_code=204)

    @app.post('/auth/presence/start', include_in_schema=False)
    async def presence_start(request: Request):
        data = await fields(request, {'csrf_token', 'return_to'})
        main = request.cookies.get(browser.cookie)
        try:
            await browser.principal(main)
            browser.check_csrf(request, main, data.get('csrf_token', ''))
        except TableError as error:
            # YVE-539 : formulaire d'un onglet resté ouvert pendant une nouvelle connexion (jeton périmé) ; le navigateur
            # montrait le JSON brut (`forbidden`). Une page en français ramène à la partie.
            if 'text/html' not in request.headers.get('accept', ''):
                raise
            try:
                back = escape(canonical(data.get('return_to', '/')), quote=True)
            except TableError:
                back = '/'
            response = page('<main class="welcome"><h1>Votre session a changé</h1><p>Vous vous êtes reconnecté dans un autre '
                            'onglet, ou votre session a expiré. Rechargez la page pour reprendre votre place à la table.</p>'
                            '<a class="button" href="' + back + '">Recharger la partie</a></main>')
            response.status_code = error.status
            return response
        pending, url = browser.begin(data.get('return_to', '/'), main_cookie=main, presence=True)
        response = RedirectResponse(url, 303, headers=HEADERS)
        cookie(response, browser.login_cookie, pending, 300)
        return response

    @app.get('/auth/presence/callback', include_in_schema=False)
    async def presence_callback(request: Request, state: str, code: str):
        if set(request.query_params) != {'state', 'code'} or any(len(request.query_params.getlist(k)) != 1 for k in request.query_params):
            raise TableError(422)
        _, destination = await browser.callback(request.cookies.get(browser.login_cookie), state, code,
            request_id(request.headers.get('x-request-id')), main_cookie=request.cookies.get(browser.cookie), presence=True)
        session = destination.split('/')[2]
        await browser.heartbeat(request.cookies[browser.cookie], session, request_id())
        response = RedirectResponse(destination, 303, headers=HEADERS)
        clear(response, browser.login_cookie)
        return response

    @app.post('/auth/logout', include_in_schema=False)
    async def logout(request: Request):
        cookie_value = request.cookies.get(browser.cookie)
        if request.headers.get('content-type', '').split(';')[0] == 'application/x-www-form-urlencoded':
            data = await fields(request, {'csrf_token'})
            supplied = data.get('csrf_token', '')
        else:
            supplied = request.headers.get('x-csrf-token', '')
        await browser.principal(cookie_value)
        browser.check_csrf(request, cookie_value, supplied)
        browser.logout(cookie_value)
        for room in tuple(app.state.rooms.rooms.values()):
            for peer in tuple(room.peers):
                if peer.actor.get('_browser_key') == digest(cookie_value):
                    with suppress(RuntimeError):
                        await peer.socket.close(code=1008)
        response = RedirectResponse('/auth/manual', 303, headers=HEADERS)
        clear(response, browser.cookie)
        clear(response, browser.login_cookie)
        return response

    async def game_page(ident, request, suffix=''):
        if suffix == '/tv' and browser.tv_session(request) == str(ident):
            return page('<div id="root"></div><script type="module" src="/static/play/app.js"></script>')
        try:
            await browser.principal(request.cookies.get(browser.cookie))
        except TableError as error:
            if error.status != 401:
                raise
            if suffix == '/tv' and request.cookies.get(browser.tv_cookie):
                return RedirectResponse('/tv', 303, headers=HEADERS)
            # Hub SSO comes back to the requested page (game, TV or presentation screen).
            return RedirectResponse('/auth/login?' + urlencode({'return_to': '/sessions/' + str(ident) + suffix}), 303, headers=HEADERS)
        return page('<div id="root"></div><script type="module" src="/static/play/app.js"></script>')

    @app.get('/sessions/{ident}', include_in_schema=False)
    async def play(ident: UUID, request: Request):
        return await game_page(ident, request)

    @app.get('/sessions/{ident}/tv', include_in_schema=False)
    async def tv(ident: UUID, request: Request):
        # Same bundle; the client resumes with view=tv and the server projects publicly.
        return await game_page(ident, request, '/tv')

    @app.get('/sessions/{ident}/screen', include_in_schema=False)
    async def screen(ident: UUID, request: Request):
        # NAS public presentation screen (scene, music, NPC cards), opened by a signed-in participant.
        return await game_page(ident, request, '/screen')

    @app.get('/api/v1/me/games')
    async def my_games(request: Request):
        """Sélecteur de parties (ART-7, ART-9) : les parties en cours du compte connecté, chacune avec son adresse sur cette
        table et un seul booléen calculé ici, « c'est ton tour » (tour de combat de son personnage). Rien d'autre d'une
        partie ne part au navigateur ; l'ouvrir repasse par l'autorisation de cette partie, comme le lien direct."""
        if not request.cookies.get(browser.cookie):
            raise TableError(401)
        actor = await browser.principal(request.cookies.get(browser.cookie))
        items = []
        for game in await app.state.hub.games(actor['sub'], request_id()):
            try:
                ident = str(UUID(str(game.get('session_id', '')).removeprefix('session/')))
            except ValueError:
                continue
            if game.get('state') != 'running' or not isinstance(game.get('campaign_id'), str):
                continue
            items.append({'session_id': 'session/' + ident, 'name': game.get('name') if isinstance(game.get('name'), str) else None,
                          'gm_type': game.get('gm_type'), 'role': game.get('role'), 'host': game.get('host') is True,
                          'url': '/sessions/' + ident,
                          'your_turn': app.state.store.turn_owner(ident, game['campaign_id']) == actor['sub']})
        return {'items': items}

    @app.post('/api/v1/sessions/{ident}/close')
    async def session_close(ident: UUID, request: Request):
        """« Terminer la séance » du MJ (YVE-544) : la séance est d'abord close au hub, qui termine la table (chaque écran
        affiche la fin, les télés sont détachées). Un refus du hub (présence expirée…) ne termine rien. Rejouable : une
        séance déjà close dont la table tourne encore (fin de table en échec côté hub) est terminée ici."""
        if request.query_params:
            raise TableError(422)
        main = request.cookies.get(browser.cookie)
        if not main:
            raise TableError(401)
        actor = await browser.actor(request)
        app.state.rooms.rate(actor['sub'])
        rid, session = request_id(), str(ident)
        from uuid import uuid4
        from rpg_table.battlemap import Versioned
        for attempt in range(2):
            context = await app.state.hub.authorize(actor, session, rid, permission='write', gm=True, running=False)
            if context['session']['state'] == 'closed':
                break
            try:
                await browser.close_session(main, session, context['session'].get('version'), rid)
                break
            except TableError as error:
                if error.status != 409 or attempt:  # la séance a bougé entre la lecture et l'envoi
                    raise
        for attempt in range(2):
            try:
                current = app.state.store.lifecycle(session, context['campaign_ref'], role='gm')
            except TableError as error:
                if error.status != 404:
                    raise
                break  # table jamais préparée : rien à terminer ici
            if current['status'] == 'ended':
                break
            try:
                await app.state.rooms.lifecycle(actor, session, Versioned(operation_id=uuid4(),
                    expected_version=current['version']), rid, action='session.end')
                break
            except TableError as error:
                if error.status != 409 or attempt:  # terminée entre-temps par le hub : relue une fois
                    raise
        return {'status': 'closed'}

    @app.get('/api/v1/sessions/{ident}/browser-context')
    async def context(ident: UUID, request: Request, lang: str = Query('fr', pattern='^(fr|en)$')):
        if not request.cookies.get(browser.cookie) and not browser.tv_session(request):
            raise TableError(401)
        actor = await browser.actor(request)
        value = await app.state.hub.authorize(actor, str(ident), request_id(), permission='read', running=False, lang=lang)
        owners = await app.state.hub.owners(value, str(ident), request_id())
        own = next((ref for ref, subject in owners.items() if subject == actor['sub']), None)
        observer = value.get('observer') is True
        if actor.get('token_use') == 'user' and not observer:
            # OT-3 : l'ouverture de la page d'un joueur relance une préparation inachevée.
            with suppress(TableError):
                await app.state.preparation.resume(str(ident), request_id(), own)
        if (own is None and value['session']['state'] == 'closed' and value['role'] == 'player' and not observer
                and actor.get('token_use') == 'user'):
            # YVE-544 : séance close, ses présents ne sont plus listés ; l'écran de fin garde le carnet du joueur, avec son
            # personnage de membre au hub (comme la route du carnet).
            with suppress(TableError):
                ref = (await app.state.hub.members(value['campaign_ref'], request_id())).get(actor['sub'], {}).get('character_ref')
                own = ref if isinstance(ref, str) and ref.startswith('characters:character/') else None
        try:
            app.state.store.snapshot(str(ident), value['campaign_ref'], role=value['role'])
            table_ready = True
        except TableError as error:
            if error.status != 404:
                raise
            table_ready = False
        from sqlmodel import Session
        from rpg_table.actions import AgentLink
        with Session(app.state.store.engine) as db:
            link = db.get(AgentLink, str(ident))
            agents_ready = link is not None and link.status == 'ready'
        rules = await app.state.sources.rules_notice(value, request_id())
        tv = actor.get('token_use') == 'tv'
        # Un observateur (CDC Rôle observateur) n'a pas de place à prendre : il regarde la vue de la télé (/tv).
        presence = tv or observer or browser.presence_ready(request.cookies[browser.cookie], str(ident))
        # Accès rapide (ART-1, ART-2) : le MJ et le joueur qui a sa fiche dans la campagne rejoignent leur place sans clic.
        # Un hub injoignable laisse le bouton, sans bloquer.
        seated = False
        if not presence and actor.get('token_use') == 'user':
            seated = value['role'] == 'gm'
            if not seated:
                with suppress(TableError):
                    seated = await app.state.hub.seated(value['campaign_ref'], actor['sub'], request_id())
        return {'seated': seated,'table_ready': table_ready, 'agents_ready': agents_ready, 'rules': rules, 'agents_pending': link is not None and link.status != 'ready', 'session_id': str(ident), 'role': value['role'], 'subject': actor['sub'],
                'session_state': value['session']['state'], 'gm_type': value['gm_type'],
                # YVE-544 : table terminée (le hub a pu ne pas encore clore la séance) ; les écrans affichent la fin.
                'table_ended': app.state.store.session_ended(str(ident)),
                'voice_enabled': value['session'].get('voice_enabled') is True,
                'name': value['session'].get('name') or 'Table de jeu', 'character_ref': own,
                'presence_ready': presence, 'tv': tv, 'observer': observer,
                # Chat des observateurs (OB-9) : relisible par les joueurs et le MJ quand la séance est terminée.
                'observer_chat_readable': not tv and not observer and app.state.store.observer_chat_readable(str(ident)),
                # H-5 : MJ IA en pause ou hôte aux commandes, connu de tous les écrans dès l'ouverture.
                'ai_control': app.state.store.ai_control(str(ident)),
                # FIP-21, FIP-22 : fournisseur, modèle et membre du MJ IA, et à qui partent les échanges ; aucun montant.
                'ai_provider': app.state.store.ai_provider(str(ident), value),
                'ai_provider_chosen': value.get('ai_provider'),  # le choix du hub, quand le MJ IA interne reprend
                'participants': [{'subject': row['user_id'], 'role': row['role'], 'character_ref': row.get('character_ref')} for row in value['participants']]}

    @app.get('/api/v1/sessions/{ident}/form-choices')
    async def form_choices(ident: UUID, request: Request, lang: str = Query('fr', pattern='^(fr|en)$'),
                           limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
        actor = await browser.actor(request)
        value = await app.state.hub.authorize(actor,str(ident),request_id(),permission='read',running=False)
        owners = await app.state.hub.owners(value,str(ident),request_id())
        def name(row, fallback):
            item=row.get('name')
            if isinstance(item,str): return item
            if isinstance(item,dict):
                return next((item[k] for k in ('text',lang,'fr','en') if isinstance(item.get(k),str) and item[k]),fallback)
            return fallback
        items=[]
        if offset==0:
            for ref in owners:
                row=await app.state.sources.character(ref,value,request_id(),owners=owners)
                items.append({'ref':ref,'label':name(row,'Personnage'),'kind':'character'})
        next_offset=None
        if value['role']=='gm':
            slug=value['universe_ref'].removeprefix('codex:universe/')
            if not re.fullmatch('[a-z0-9]+(?:[_-][a-z0-9]+)*',slug): raise TableError(503)
            page=await app.state.sources.read('codex','/api/v1/universes/'+slug+'/entities',request_id(),
                params={'campaign_ref':value['campaign_ref'],'types':['npc'],'lang':lang,'limit':limit,'offset':offset})
            if (not isinstance(page,dict) or not isinstance(page.get('items'),list)
                    or type(page.get('total')) is not int or page['total']<0
                    or len(page['items'])>limit): raise TableError(503)
            for row in page['items']:
                if not isinstance(row,dict): raise TableError(503)
                ref=row.get('id')
                if not isinstance(ref,str) or not re.fullmatch('npc/[a-z0-9]+(?:[_-][a-z0-9]+)*',ref): raise TableError(503)
                items.append({'ref':'codex:'+ref,'label':name(row,'Créature'),'kind':'npc'})
            if offset+len(page['items'])<page['total']: next_offset=offset+limit
        latest=await app.state.hub.authorize(actor,str(ident),request_id(),permission='read',running=False)
        if latest['role']!=value['role'] or latest['campaign_ref']!=value['campaign_ref']: raise TableError(403)
        return {'items':items,'next_offset':next_offset}

    @app.post('/api/v1/sessions/{ident}/heartbeat')
    async def heartbeat(ident: UUID, request: Request):
        if browser.tv_session(request) == str(ident):
            await browser.actor(request)
            return {'status': 'present', 'expires_in': 90}
        if not request.cookies.get(browser.cookie):
            raise TableError(401)
        await browser.actor(request)
        return await browser.heartbeat(request.cookies[browser.cookie], str(ident), request_id())
