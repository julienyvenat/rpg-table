"""Onglet caché (YVE-539), dans un vrai navigateur : le MJ et la télé restent à la table onglet caché ; personne ne voit
« l'hôte s'est déconnecté » parce que le MJ a changé d'onglet ; au retour, l'écran se remet à jour seul.

Vraie table (uvicorn, bundle construit, cookies de session navigateur et de télé, WebSocket) ; seuls le hub (contexte,
appartenance, présence) et la vérification des jetons sont remplacés. TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
from time import monotonic, time
from types import SimpleNamespace
from uuid import uuid4

from rpg_table.browser import digest
from tests.test_modes_browser import open_tool
from tests.test_ambiance_browser import LIBRARY, STUBS, library, probe
from tests.test_tv_browser import CAMPAIGN, HOST, browser, shot, table  # noqa: F401 (fixtures)

PLAYER = 'user/' + str(uuid4())
BRUNHILD = 'characters:character/' + str(uuid4())

HIDE = '''() => {
  Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => 'hidden'});
  Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});
  document.dispatchEvent(new Event('visibilitychange'));
}'''
SHOW = '''() => {
  delete document.visibilityState; delete document.hidden;
  document.dispatchEvent(new Event('visibilitychange'));
}'''


def seat(table):
    """Le MJ (hôte) et Brunhild (joueuse) ont chacun une session navigateur et leur présence accordée par le hub."""
    app = table.app
    verify, membership = app.state.identity.verify, app.state.hub.membership
    table.names[BRUNHILD] = 'Brunhild'
    table.context['participants'] = [{'user_id': HOST, 'role': 'gm', 'character_ref': None},
                                     {'user_id': PLAYER, 'role': 'player', 'character_ref': BRUNHILD}]
    table.context['total'] = 2

    async def identity(token, audience='rpg-table'):
        if token == 'player-token':
            return {'sub': PLAYER, 'token_use': 'user', 'exp': time() + 900, 'campaigns': {CAMPAIGN: 'player'},
                    'scope': ['table:read', 'table:state', 'table:write']}
        return await verify(token, audience)

    async def member(subject, campaign, rid):
        if subject == PLAYER:
            return SimpleNamespace(active=True, role='player')
        return await membership(subject, campaign, rid)
    beats = []

    async def presence(method, path, rid, *, token=None, body=None):
        beats.append(token)
        return {'status': 'present', 'expires_in': 90}
    read = app.state.sources.read

    async def sources(service, path, rid, **options):
        if service == 'codex' and path.endswith('/entities'):  # les créatures de l'univers, pour la liste du MJ
            return {'items': [{'id': 'npc/gobelin', 'name': 'Gobelin'}], 'total': 1}
        return await read(service, path, rid, **options)
    app.state.identity.verify, app.state.hub.membership, app.state.browser.request = identity, member, presence
    app.state.sources.read = sources
    cookies = {}
    with app.state.browser.db() as db:
        for name, token, subject, ref in (('gm', 'host-token', HOST, None), ('player', 'player-token', PLAYER, BRUNHILD)):
            value = name + '-cookie-' + str(uuid4())
            db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest(value), token, subject, time() + 900))
            db.execute('INSERT INTO browser_presence VALUES (?,?,?,?,?,?,0)',
                       (digest(value), 'session/' + table.session, name + '-presence', subject, ref, time() + 900))
            cookies[name] = {'name': app.state.browser.cookie, 'value': value, 'url': table.origin}
    return cookies, beats


def open_as(table, browser, cookie, path='', viewport=(1280, 900), init=None):
    context = browser.new_context(viewport={'width': viewport[0], 'height': viewport[1]})
    if init:
        context.add_init_script(init)
    context.add_cookies([cookie])
    page = context.new_page()
    page.errors = []
    page.on('pageerror', lambda error: page.errors.append(str(error)))
    page.goto(f'{table.origin}/sessions/{table.session}{path}')
    return context, page


def present(table):
    room = table.app.state.rooms.rooms.get(table.session)
    return sorted(peer.actor['sub'] for peer in room.peers) if room else []


def test_hidden_tv_plays_the_mode_and_the_music_the_gm_chooses(table, browser):
    """Critère 1 : télé en onglet caché, le MJ change de mode et de musique, la télé les joue (sans rafraîchir)."""
    cookies, _ = seat(table)
    catalog = dict(LIBRARY, items=LIBRARY['items'] + [{'id': 'track/tavern-brawl', 'kind': 'music', 'ambiances': ['taverne'],
        'style': 'medieval', 'title': 'Tavern Brawl', 'author': 'x', 'license': 'CC0-1.0', 'attribution': {'fr': 'x', 'en': 'x'}}])
    tv_context = browser.new_context(viewport={'width': 1280, 'height': 720})
    tv = tv_context.new_page()
    tv.errors = []
    tv.on('pageerror', lambda error: tv.errors.append(str(error)))
    tv.add_init_script(STUBS)
    library(tv, catalog=catalog)
    tv.goto(table.origin + '/tv')
    assert table.host.post('/tv-pairings', json={'code': tv.locator('.tv-code').inner_text()}).status_code == 201
    tv.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    tv.get_by_role('button', name='Activer le son').click()
    tv.evaluate(HIDE)
    gm_context, gm = open_as(table, browser, cookies['gm'])
    library(gm, catalog=catalog)
    gm.locator('.mode-button[data-mode=combat]').click()
    gm.locator('.mode-button.current[data-mode=combat]').wait_for(timeout=15000)
    open_tool(gm, 'Pupitre d’ambiance et musique')  # YVE-554 : ☰ Outils
    gm.locator('.ambiance-console').get_by_role('button', name='♪ Taverne animée').click()
    tv.locator('.tv-bar .mode-pill', has_text='Combat').wait_for(timeout=15000)
    deadline = monotonic() + 15  # pas de wait_for_function : la CSP de la table refuse l'évaluation d'une chaîne
    while 'tavern-brawl' not in (probe(tv)['music'] or '') and monotonic() < deadline:
        tv.wait_for_timeout(100)
    assert 'tavern-brawl' in probe(tv)['music']
    assert probe(tv)['state'] == 'running'
    assert tv.evaluate('document.visibilityState') == 'hidden'
    shot(tv, 'tv-hidden-follows')
    assert not tv.errors and not gm.errors, (tv.errors, gm.errors)
    tv_context.close()
    gm_context.close()


def test_the_gm_away_for_a_minute_is_never_announced_gone_and_comes_back_up_to_date(table, browser):
    """Critère 2 : le MJ change d'onglet une minute, aucun joueur ne voit « l'hôte s'est déconnecté » ; au retour, la
    liste des personnages du MJ a Brunhild, arrivée pendant son absence, sans rafraîchir."""
    cookies, beats = seat(table)
    participants = table.context['participants']
    table.context['participants'], table.context['total'] = participants[:1], 1  # Brunhild pas encore dans la partie
    table.host.post('/mode', json={'operation_id': str(uuid4()), 'expected_version': table.host.get('/state').json()['version'],
                                   'mode': 'exploration'})  # le panneau des pions
    gm_context = browser.new_context(viewport={'width': 1280, 'height': 900})
    gm_context.add_cookies([cookies['gm']])
    gm = gm_context.new_page()
    gm.errors = []
    gm.on('pageerror', lambda error: gm.errors.append(str(error)))
    gm.clock.install()
    gm.goto(f'{table.origin}/sessions/{table.session}')
    gm.locator('.mode-switch').wait_for(timeout=15000)
    open_tool(gm, 'Pions')  # YVE-555 : le panneau des pions est dans ☰ Préparation
    choices = gm.get_by_label('Personnage ou créature')
    choices.locator('option', has_text='Gobelin').wait_for(state='attached', timeout=15000)
    assert 'Brunhild' not in choices.inner_text()
    table.context['participants'], table.context['total'] = participants, 2
    player_context, player = open_as(table, browser, cookies['player'], viewport=(390, 844))
    player.locator('.mode-pill').first.wait_for(timeout=15000)
    player.evaluate("""() => { window.sawHostAway = false;
      new MutationObserver(() => { if (document.querySelector('.host-stand-in')) window.sawHostAway = true; })
        .observe(document.body, {childList: true, subtree: true}); }""")
    assert present(table) == sorted([HOST, PLAYER])
    gm.evaluate(HIDE)
    started = monotonic()
    for _ in range(13):  # une minute d'onglet caché pour la page du MJ (horloge simulée : minuteries, pings)
        gm.clock.run_for(5000)
        player.wait_for_timeout(250)
        assert present(table) == sorted([HOST, PLAYER])
    player.wait_for_timeout(max(0, 3000 - (monotonic() - started) * 1000))
    assert not player.evaluate('window.sawHostAway')
    assert player.locator('.host-stand-in').count() == 0
    beats_before = len(beats)
    gm.evaluate(SHOW)
    gm.clock.run_for(1000)
    choices.locator('option', has_text='Brunhild').wait_for(state='attached', timeout=15000)
    shot(gm, 'gm-back')
    assert len(beats) >= beats_before
    assert not gm.errors and not player.errors, (gm.errors, player.errors)
    gm_context.close()
    player_context.close()


def test_a_sleeping_phone_keeps_its_place_for_a_grace_delay_then_comes_back_alone(table, browser):
    """Téléphone en veille : la connexion tient un délai de grâce (pas de départ annoncé tout de suite), puis se ferme
    pour économiser la batterie ; au réveil, l'écran revient seul sur la partie."""
    cookies, _ = seat(table)
    context = browser.new_context(viewport={'width': 390, 'height': 844})
    context.add_cookies([cookies['player']])
    page = context.new_page()
    page.clock.install()
    page.goto(f'{table.origin}/sessions/{table.session}')
    page.locator('.mode-pill').first.wait_for(timeout=15000)
    assert present(table) == [PLAYER]
    page.evaluate(HIDE)
    page.clock.run_for(60000)
    page.wait_for_timeout(500)
    assert present(table) == [PLAYER]  # encore là après une minute
    page.clock.run_for(65000)
    deadline = monotonic() + 15
    while present(table) and monotonic() < deadline:
        page.wait_for_timeout(100)
    assert present(table) == []  # parti après le délai de grâce : économie d'énergie
    table.host.post('/mode', json={'operation_id': str(uuid4()), 'expected_version': table.host.get('/state').json()['version'],
                                   'mode': 'exploration'})
    page.evaluate(SHOW)
    page.clock.run_for(1000)
    page.locator('.mode-pill', has_text='Exploration').first.wait_for(timeout=15000)
    deadline = monotonic() + 15
    while present(table) != [PLAYER] and monotonic() < deadline:
        page.wait_for_timeout(100)
    assert present(table) == [PLAYER]
    context.close()


def test_a_tv_tab_in_the_gm_browser_keeps_working_after_a_new_sign_in(table, browser):
    """Critère 3 : télé ouverte dans le navigateur du MJ. Le MJ se reconnecte (nouvelle session navigateur) : l'onglet de
    la télé reprend sa place avec le jeton à jour, jamais un `forbidden` brut."""
    cookies, _ = seat(table)
    gm_context, gm = open_as(table, browser, cookies['gm'])
    gm.locator('.mode-switch').wait_for(timeout=15000)
    tv = gm_context.new_page()
    tv.clock.install()
    tv.goto(f'{table.origin}/sessions/{table.session}/tv')
    tv.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    starts = []
    tv.on('response', lambda response: starts.append((response.status, response.headers.get('location', '')))
          if response.url.endswith('/auth/presence/start') else None)
    # Nouvelle connexion au hub depuis un autre onglet : nouveau cookie, présence pas encore accordée.
    fresh = 'gm-cookie-' + str(uuid4())
    with table.app.state.browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest(fresh), 'host-token', HOST, time() + 900))
    gm_context.add_cookies([dict(cookies['gm'], value=fresh)])
    gm.close()
    # L'onglet, jamais rechargé, entretient sa présence avec son ancien jeton : refusé, il relit identité et contexte
    # (avant : bouton « Rejoindre la session », puis `forbidden` brut à chaque clic).
    tv.clock.run_for(31000)
    deadline = monotonic() + 15
    while not starts and monotonic() < deadline:
        tv.wait_for_timeout(100)
    # La télé redemande la présence du MJ au hub (port 9 du hub simulé : Chromium n'y va pas), avec le jeton à jour.
    assert [status for status, _ in starts] == [303] and starts[0][1].startswith('http://127.0.0.1:9/'), starts
    gm_context.close()


def test_presence_start_refused_answers_a_french_page_not_raw_json(table):
    import httpx
    cookies, _ = seat(table)
    with httpx.Client(base_url=table.origin, trust_env=False, cookies={cookies['gm']['name']: cookies['gm']['value']}) as client:
        refused = client.post('/auth/presence/start', data={'csrf_token': 'stale', 'return_to': f'/sessions/{table.session}/tv'},
                              headers={'Origin': table.origin, 'Accept': 'text/html'})
    assert refused.status_code == 403
    assert refused.headers['content-type'].startswith('text/html')
    assert 'forbidden' not in refused.text and 'Rechargez' in refused.text
    assert f'href="/sessions/{table.session}/tv"' in refused.text


def test_the_gm_attaches_and_detaches_a_tv_from_the_table(table, browser):
    """Critère 4 : relier une télé depuis la table du MJ (panneau « Télé »), pas seulement depuis le salon du hub."""
    cookies, _ = seat(table)
    tv_context = browser.new_context(viewport={'width': 1280, 'height': 720})
    tv = tv_context.new_page()
    tv.goto(table.origin + '/tv')
    code = tv.locator('.tv-code').inner_text()
    gm_context, gm = open_as(table, browser, cookies['gm'])
    open_tool(gm, 'Relier une télé')  # YVE-554 : ☰ Outils
    panel = gm.locator('.tv-link')
    panel.get_by_label('Code affiché sur la télé').fill('zzzzzz')
    panel.get_by_role('button', name='Rattacher la télé').click()
    panel.get_by_role('alert').wait_for(timeout=15000)
    assert 'Code inconnu' in panel.get_by_role('alert').inner_text()
    panel.get_by_label('Code affiché sur la télé').fill(code.lower())
    panel.get_by_role('button', name='Rattacher la télé').click()
    tv.wait_for_url(f'{table.origin}/sessions/{table.session}/tv', timeout=15000)
    tv.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    assert panel.get_by_role('listitem').count() == 1
    panel.scroll_into_view_if_needed()
    shot(gm, 'gm-tv-link')
    panel.get_by_role('button', name='Détacher').click()
    tv.wait_for_url(table.origin + '/tv', timeout=15000)
    panel.get_by_text('Aucune télé rattachée').wait_for(timeout=15000)
    assert not gm.errors, gm.errors
    tv_context.close()
    gm_context.close()
