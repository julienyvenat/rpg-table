"""Accès rapide, lot 0 (ART-1, ART-2, ART-3) sur la vraie pile : hub réel (SSO, présence), table réelle, vrai navigateur.

Seule la connexion au hub est provisionnée par son API (mot de passe réel, cookie HttpOnly du hub), comme dans
test_play_browser_real.py. Ignoré sans les dépôts voisins (CI) : la preuve est locale.
"""
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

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
