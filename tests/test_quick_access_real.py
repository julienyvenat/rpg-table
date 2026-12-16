"""Accès rapide, lot 0 (ART-1, ART-2, ART-3) sur la vraie pile : hub réel (SSO, présence), table réelle, vrai navigateur.

Seule la connexion au hub est provisionnée par son API (mot de passe réel, cookie HttpOnly du hub), comme dans
test_play_browser_real.py. Ignoré sans les dépôts voisins (CI) : la preuve est locale.
"""
from urllib.parse import parse_qs, urlsplit

import httpx
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

from tests.support.creation_choices import valid_choices
from tests.support.human_stack import human_world

PASSWORD = 'A-private-long-password'


def sign_in(context, hub, user):
    response = context.request.post(hub + '/api/v1/auth/login', headers={'Origin': hub},
                                    data={'username': user, 'password': PASSWORD})
    assert response.status == 200, response.text()


def test_resume_and_direct_link_reach_the_table_without_a_new_sign_in(tmp_path):
    with human_world(tmp_path) as world:
        hub = world.stack.urls['hub']
        world.stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
        session = world.base.split('/')[-1]
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)

            # ART-1, ART-2 : Alice est connectée au hub ; « Reprendre » l'amène à sa place, sans connexion ni clic.
            alice = browser.new_context(viewport={'width': 390, 'height': 844})
            sign_in(alice, hub, 'alice')
            games = alice.request.get(hub + '/api/v1/games/current')
            assert games.status == 200, games.text()
            game = next(item for item in games.json()['items'] if item['session_id'] == 'session/' + session)
            assert game['state'] == 'running' and game['character_ref'] and game['resume_url'] == game['table_url']
            # L'origine publique de la table est un réglage du déploiement ; seul le chemin compte ici.
            path = urlsplit(game['resume_url']).path
            assert path == '/sessions/' + session
            page = alice.new_page()
            visited = []
            page.on('request', lambda request: visited.append((request.method, request.url)))
            page.goto(world.table_url + path)
            expect(page.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible()
            assert not [url for method, url in visited if urlsplit(url).path in ('/login', '/api/v1/auth/login')]
            assert ('POST', world.table_url + '/auth/presence/start') in visited  # la place, rejointe par la page seule
            assert page.evaluate('Object.keys(localStorage).length+Object.keys(sessionStorage).length') == 0

            # Retour après une pause : Bob a sa fiche dans la campagne mais aucune présence récente dans la partie (le
            # contexte du hub ne garde que les 90 dernières secondes) ; il arrive quand même à sa place sans clic.
            stack = world.stack
            catalog = httpx.get(stack.urls['rules'] + '/api/v1/editions/dnd5e-srd-5.2.1/character-mechanics',
                                params={'version': '1.2.0', 'lang': 'en'}, timeout=30).json()
            character = stack.api('characters', 'POST', '/api/v1/characters', stack.user_token('bob', 'characters'), json={
                'name': 'Liora', 'universe_ref': 'codex:universe/aria', 'campaign_ref': stack.hub['campaign_id'],
                'expected_version': 0, 'operation_id': str(uuid4()),
                'choices': valid_choices(catalog, 'wizard', 'human', 'sage')}).json()
            stack.hub_cmd(op='assign_bob', character_ref='characters:' + character['id'])
            bob = browser.new_context(viewport={'width': 390, 'height': 844})
            sign_in(bob, hub, 'bob')
            page = bob.new_page()
            visited = []
            page.on('request', lambda request: visited.append((request.method, request.url)))
            page.goto(world.table_url + path)
            expect(page.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible()
            assert ('POST', world.table_url + '/auth/presence/start') in visited

            # ART-3 : le lien direct, ouvert sans session, passe par la connexion du hub puis revient à la partie.
            admin = browser.new_context(viewport={'width': 390, 'height': 844})
            page = admin.new_page()
            page.goto(world.table_url + path)
            page.wait_for_url(hub + '/login?**')
            follow = parse_qs(urlsplit(page.url).query)['next'][0]
            assert follow.startswith('/oauth/authorize?') and 'client_id=table&' in follow + '&'
            sign_in(admin, hub, 'admin')
            page.goto(hub + follow)
            page.wait_for_url(world.table_url + path)
            expect(page.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible()

            # Un compte qui n'a plus de rôle dans la partie est refusé, lien direct ou non.
            assert world.stack.hub_cmd(op='exclude_alice') == {'ok': True}
            page = alice.new_page()
            page.goto(world.table_url + path)
            expect(page.get_by_role('heading', name='Retrouver votre aventure', exact=True)).to_be_visible()
            expect(page.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_have_count(0)
            refused = page.request.get(world.table_url + world.base + '/browser-context')
            assert refused.status == 404, refused.text()  # la table ne confirme pas l'existence de la partie
            browser.close()


def test_switcher_list_and_human_gm_pause_cross_the_real_hub_and_table(tmp_path):
    """Lot 4 sur la vraie pile : la table lit les parties du compte au hub avec son jeton machine (ART-7, ART-9) ; le hub
    met en pause puis reprend la table au nom du MJ humain, par les commandes versionnées de la table (ART-10)."""
    with human_world(tmp_path) as world:
        hub = world.stack.urls['hub']
        world.stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
        assert world.stack.hub_cmd(op='table_origin', origin=world.table_url) == {'ok': True}
        session = world.base.split('/')[-1]
        assert world.client.post(world.base + '/table', headers=world.gm).status_code == 201  # table préparée
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            alice = browser.new_context(viewport={'width': 390, 'height': 844})
            sign_in(alice, hub, 'alice')
            page = alice.new_page()
            page.goto(world.table_url + '/sessions/' + session)
            page.locator('.mode-pill').wait_for()
            mine = page.request.get(world.table_url + '/api/v1/me/games')
            assert mine.status == 200, mine.text()
            [game] = [g for g in mine.json()['items'] if g['session_id'] == 'session/' + session]
            assert game == {'session_id': 'session/' + session, 'name': 'Authoritative table', 'gm_type': 'human',
                            'role': 'player', 'host': False, 'url': '/sessions/' + session, 'your_turn': False}
            assert world.ref not in mine.text()  # ni fiche ni pion : un booléen par partie

            # ART-10 : le MJ humain met sa partie en pause depuis le hub ; la table est bien en pause, puis reprend.
            admin = browser.new_context()
            sign_in(admin, hub, 'admin')
            csrf = admin.request.post(hub + '/api/v1/auth/login', headers={'Origin': hub},
                                      data={'username': 'admin', 'password': PASSWORD}).json()['csrf_token']
            headers = {'Origin': hub, 'X-CSRF-Token': csrf}
            ident = session
            paused = admin.request.post(hub + f'/api/v1/games/{ident}/pause', headers=headers)
            assert paused.status == 200, paused.text()
            status = world.client.get(world.base + '/lifecycle', headers=world.gm).json()['status']
            assert status == 'paused'
            again = admin.request.post(hub + f'/api/v1/games/{ident}/pause', headers=headers)
            assert again.status == 200, again.text()  # déjà en pause : rien de plus
            assert world.client.get(world.base + '/lifecycle', headers=world.gm).json()['snapshot']['kind'] == 'pause'
            current = admin.request.get(hub + '/api/v1/games/current').json()['items']
            assert [g['paused'] for g in current if g['session_id'] == 'session/' + session] == [True]
            resumed = admin.request.post(hub + f'/api/v1/games/{ident}/resume', headers=headers)
            assert resumed.status == 200, resumed.text()
            assert world.client.get(world.base + '/lifecycle', headers=world.gm).json()['status'] == 'running'
            # Un joueur ne met pas la partie en pause : refusé par son rôle dans la partie (404), CSRF valide.
            token = alice.request.post(hub + '/api/v1/auth/login', headers={'Origin': hub},
                                       data={'username': 'alice', 'password': PASSWORD}).json()['csrf_token']
            refused = alice.request.post(hub + f'/api/v1/games/{ident}/pause',
                                         headers={'Origin': hub, 'X-CSRF-Token': token})
            assert refused.status == 404, refused.text()
            browser.close()
