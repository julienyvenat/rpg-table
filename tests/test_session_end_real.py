"""Fin de séance (YVE-544) sur la vraie pile : hub réel (SSO, présence, clôture), table réelle, vrai navigateur, avec le
MJ, une joueuse (téléphone) et la télé. Démarrage puis clôture, sans jamais rafraîchir : chaque écran affiche « La partie
est terminée », sans « Ta connexion est coupée » ni « Votre place autour de la table », et aucune page ne montre de JSON.

Ignoré sans les dépôts voisins (CI) : la preuve est locale. TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
import os
from urllib.parse import urlencode

from playwright.sync_api import expect, sync_playwright

from tests.support.human_stack import human_world

PASSWORD = 'A-private-long-password'
ENDED = 'La partie est terminée'
WATCH = """() => { window.seen = {lost: false, seat: false};
  new MutationObserver(() => {
    if (document.querySelector('.connection-lost')) window.seen.lost = true;
    if (document.body.innerText.includes('Votre place autour de la table')) window.seen.seat = true;
  }).observe(document.body, {childList: true, subtree: true, characterData: true}); }"""


def sign_in(context, hub, user):
    response = context.request.post(hub + '/api/v1/auth/login', headers={'Origin': hub},
                                    data={'username': user, 'password': PASSWORD})
    assert response.status == 200, response.text()
    return {'Origin': hub, 'X-CSRF-Token': response.json()['csrf_token']}


def shot(page, name):
    folder = os.environ.get('TABLE_SCREENSHOTS')
    if folder:
        page.screenshot(path=os.path.join(folder, name + '.png'), full_page=True)


def screens(world, browser):
    """La joueuse et le MJ ouvrent la table avant qu'elle soit prête, la télé est rattachée ; puis la table démarre et
    chaque écran passe seul à la partie."""
    hub = world.stack.urls['hub']
    world.stack.hub_cmd(op='browser_setup', table_origin=world.table_url)
    assert world.stack.hub_cmd(op='table_origin', origin=world.table_url) == {'ok': True}
    session = world.base.split('/')[-1]
    alice = browser.new_context(viewport={'width': 390, 'height': 844})
    sign_in(alice, hub, 'alice')
    player = alice.new_page()
    player.goto(world.table_url + '/sessions/' + session)
    expect(player.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible(timeout=20000)
    player.evaluate(WATCH)
    admin = browser.new_context(viewport={'width': 1280, 'height': 900})
    headers = sign_in(admin, hub, 'admin')
    gm = admin.new_page()
    gm.goto(world.table_url + '/sessions/' + session)
    expect(gm.get_by_role('heading', name='Le décor attend votre groupe', exact=True)).to_be_visible(timeout=20000)
    tv_context = browser.new_context(viewport={'width': 1280, 'height': 720})
    tv = tv_context.new_page()
    tv.goto(world.table_url + '/tv')
    code = tv.locator('.tv-code').inner_text()
    assert world.client.post(world.base + '/tv-pairings', headers=world.gm, json={'code': code}).status_code == 201
    # Démarrage : la table est prête ; aucun écran n'est rafraîchi.
    assert world.client.post(world.base + '/table', headers=world.gm).status_code == 201
    for page in (player, gm):
        page.locator('.mode-pill').first.wait_for(timeout=20000)
    tv.locator('.tv-bar .mode-pill').wait_for(timeout=20000)
    shot(player, 'player-started')
    return hub, session, player, gm, tv, headers, admin


def ended(world, hub, session, player, gm, tv):
    for page in (player, gm, tv):
        expect(page.get_by_role('heading', name=ENDED, exact=True)).to_be_visible(timeout=20000)
        assert '"error"' not in page.content()
    assert player.evaluate('window.seen') == {'lost': False, 'seat': False}
    journal = hub + '/sessions/' + session + '/journal'
    expect(player.get_by_role('link', name='Lire le journal')).to_have_attribute('href', journal)
    expect(player.get_by_role('link', name='Retour à l’accueil')).to_have_attribute('href', hub + '/dashboard')
    expect(player.get_by_role('link', name='Mon carnet (PDF)')).to_have_attribute(
        'href', '/api/v1/sessions/' + session + '/notebook/pdf?lang=fr')
    expect(gm.get_by_role('link', name='Lire le journal')).to_have_attribute('href', journal)
    expect(gm.get_by_role('link', name='Mon carnet (PDF)')).to_have_count(0)  # le MJ n'a pas de carnet de personnage
    expect(tv.get_by_role('link', name='Lire le journal')).to_have_count(0)
    assert world.client.get(world.base + '/lifecycle', headers=world.gm).json()['status'] == 'ended'
    shot(player, 'player-ended'), shot(gm, 'gm-ended'), shot(tv, 'tv-ended')


def after(world, hub, session, player):
    """Après la fin : un rechargement garde l'écran de fin, et l'ancien chemin « Rejoindre » du hub montre une page."""
    player.reload()
    expect(player.get_by_role('heading', name=ENDED, exact=True)).to_be_visible(timeout=20000)
    expect(player.get_by_text('Votre place autour de la table')).to_have_count(0)
    expect(player.get_by_role('link', name='Mon carnet (PDF)')).to_have_attribute(  # séance close : carnet toujours là
        'href', '/api/v1/sessions/' + session + '/notebook/pdf?lang=fr')
    consent = hub + '/oauth/authorize?' + urlencode({
        'client_id': 'table-presence', 'redirect_uri': world.table_url + '/auth/presence/callback',
        'code_challenge': 'a' * 43, 'code_challenge_method': 'S256', 'state': 's' * 43, 'session_ref': 'session/' + session})
    response = player.goto(consent)
    assert response.status == 409
    expect(player.get_by_role('heading', name=ENDED, exact=True)).to_be_visible()
    assert '"error"' not in player.content() and 'lobby_closed' not in player.content()
    expect(player.get_by_role('link', name='Lire le journal')).to_have_attribute('href', '/sessions/' + session + '/journal')
    shot(player, 'player-old-join')


def test_the_gm_ends_the_session_from_the_table_and_every_screen_says_so(tmp_path):
    with human_world(tmp_path) as world, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        hub, session, player, gm, tv, headers, admin = screens(world, browser)
        me = player.request.get(world.table_url + '/auth/me').json()
        refused = player.request.post(world.table_url + world.base + '/close', data={},
                                      headers={'Origin': world.table_url, 'X-CSRF-Token': me['csrf_token']})
        assert refused.status in (403, 404), refused.text()  # une joueuse ne termine pas la séance
        gm.get_by_role('button', name='Terminer la séance').click()
        dialog = gm.get_by_role('alertdialog', name='Terminer la séance ?')
        dialog.get_by_role('button', name='Annuler').click()  # annuler ne termine rien
        expect(dialog).to_have_count(0)
        gm.wait_for_timeout(500)
        expect(player.get_by_role('heading', name=ENDED, exact=True)).to_have_count(0)
        gm.get_by_role('button', name='Terminer la séance').click()
        shot(gm, 'gm-confirm')
        dialog.get_by_role('button', name='Terminer pour tout le monde').dblclick()  # un double clic ne casse rien
        ended(world, hub, session, player, gm, tv)
        closed = admin.request.get(hub + '/api/v1/sessions/' + session + '/context')
        assert closed.status == 200 and closed.json()['session']['state'] == 'closed'
        after(world, hub, session, player)
        browser.close()


def test_the_host_ends_the_session_from_the_hub_and_every_screen_says_so(tmp_path):
    with human_world(tmp_path) as world, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        hub, session, player, gm, tv, headers, admin = screens(world, browser)
        version = admin.request.get(hub + '/api/v1/sessions/' + session + '/context').json()['session']['version']
        closed = admin.request.patch(hub + '/api/v1/sessions/' + session, headers=headers,
                                     data={'expected_version': version, 'state': 'closed'})
        assert closed.status == 200, closed.text()
        ended(world, hub, session, player, gm, tv)
        after(world, hub, session, player)
        browser.close()


def test_only_the_gm_present_at_the_table_ends_the_session(tmp_path):
    """La clôture depuis la table : un joueur, un appel sans navigateur ou sans jeton CSRF sont refusés, rien ne change."""
    with human_world(tmp_path) as world:
        assert world.client.post(world.base + '/table', headers=world.gm).status_code == 201
        for headers in (world.player, world.gm):  # API par jeton : pas de présence de navigateur, pas de clôture
            assert world.client.post(world.base + '/close', headers=headers, json={}).status_code == 401
        assert world.client.post(world.base + '/close?x=1', json={}).status_code == 422
        assert world.client.get(world.base + '/lifecycle', headers=world.gm).json()['status'] == 'running'
