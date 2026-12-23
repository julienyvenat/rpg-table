"""Rôle observateur, lot 1, dans un vrai navigateur (CDC Rôle observateur, OB-1, OB-2) : l'observateur ouvre le lien de la
partie (celui que lui donne le hub) et arrive sur la vue de la télé, avec son bandeau, sans aucun bouton d'action.

Vraie table (uvicorn, bundle construit, cookie de session navigateur sans présence) ; seuls le hub (contexte, contrôle
de l'observateur) et la vérification des jetons sont remplacés. TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
from time import time
from uuid import uuid4

from rpg_table.browser import digest
from tests.test_tv_browser import CAMPAIGN, browser, shot, table  # noqa: F401 (fixtures)

WATCHER = 'user/' + str(uuid4())


def watch(table):
    """Un observateur admis : son jeton ne porte aucune campagne ; le hub (simulé) l'admet à chaque contrôle."""
    app = table.app
    verify, request = app.state.identity.verify, app.state.hub.request

    async def identity(token, audience='rpg-table'):
        if token == 'watcher-token':
            return {'sub': WATCHER, 'token_use': 'user', 'exp': time() + 900, 'campaigns': {},
                    'scope': ['table:read', 'table:state', 'table:write']}
        return await verify(token, audience)

    async def hub(method, route, rid, *, params=None, json=None, keep=()):
        if route.endswith('/observer'):
            assert params == {'subject': WATCHER}
            return {'session_ref': 'session/' + table.session, 'campaign_ref': CAMPAIGN, 'subject': WATCHER,
                    'role': 'observer', 'state': 'running', 'admitted_at': '2026-01-01T00:00:00Z', 'summary_access': False}
        return await request(method, route, rid, params=params, json=json)
    app.state.identity.verify, app.state.hub.request = identity, hub
    with app.state.browser.db() as db:
        db.execute('INSERT INTO browser_session VALUES (?,?,?,?)', (digest('watcher-cookie'), 'watcher-token', WATCHER, time() + 900))
    return {'name': app.state.browser.cookie, 'value': 'watcher-cookie', 'url': table.origin}


def test_observer_lands_on_the_tv_view_with_a_banner_and_no_controls(table, browser):
    context = browser.new_context(viewport={'width': 1280, 'height': 720})
    context.add_cookies([watch(table)])
    page = context.new_page()
    errors, beats = [], []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.on('request', lambda request: beats.append(request.url) if request.url.endswith('/heartbeat') else None)
    page.clock.install()
    page.goto(f'{table.origin}/sessions/{table.session}')
    page.wait_for_url(f'{table.origin}/sessions/{table.session}/tv', timeout=15000)
    page.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    assert page.locator('.observer-badge').inner_text() == 'Vous observez la partie'
    # Ni chat de la table, ni dés, ni carte X, ni « Corriger », ni chat vocal : l'écran de la télé, plus le seul champ du
    # chat des observateurs (lot 2), qui n'écrit jamais à la table.
    assert page.locator('textarea, input:not(.observer-chat input), .x-card, .voice-chat').count() == 0
    assert page.locator('.observer-chat input').count() == 1
    shot(page, 'observer-tv')
    # Pas de présence à entretenir : après plus de 30 s, aucun heartbeat, et l'écran reste sur la partie.
    page.clock.run_for(65000)
    page.wait_for_timeout(500)
    assert beats == [] and page.locator('.observer-badge').is_visible()
    page.goto(f'{table.origin}/sessions/{table.session}/tv?lang=en')
    page.locator('.observer-badge').wait_for(timeout=15000)
    assert page.locator('.observer-badge').inner_text() == 'You are watching this game'
    assert not errors, errors
    context.close()
