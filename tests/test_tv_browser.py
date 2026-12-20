"""P-5 dans un vrai navigateur : la page /tv montre un code et son QR ; rattachée par l'API hôte, elle part sur la partie ;
détachée, elle revient sur /tv avec un nouveau code.

Vraie table (uvicorn, bundle construit, cookie de télé, WebSocket) ; seuls le hub (contexte, appartenance) et la
vérification du jeton de l'hôte sont remplacés. TABLE_SCREENSHOTS=<dossier> garde les captures.
"""
import os
from pathlib import Path
import socket
import threading
from time import monotonic, sleep, time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

sync_api = pytest.importorskip('playwright.sync_api')
uvicorn = pytest.importorskip('uvicorn')

from rpg_table.api.app import create_app  # noqa: E402
from rpg_table.config import Settings  # noqa: E402
from rpg_table.errors import TableError  # noqa: E402

CAMPAIGN = 'campaign/' + str(uuid4())
HOST = 'user/' + str(uuid4())


@pytest.fixture
def table(tmp_path):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    origin = f'http://127.0.0.1:{port}'
    session = str(uuid4())
    app = create_app(Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
        allowed_origins=(origin,), hub_origin='http://127.0.0.1:9'))
    context = {'session': {'id': 'session/' + session, 'state': 'running', 'name': 'La nuit du phare'},
        'campaign_ref': CAMPAIGN, 'universe_ref': 'codex:universe/aria', 'edition_id': 'dnd5e-srd-5.2.1',
        'gm_type': 'human', 'total': 0, 'participants': []}

    async def request(method, route, rid, *, params=None, json=None):
        return context

    async def membership(subject, campaign, rid):
        return SimpleNamespace(active=subject == HOST, role='gm')

    async def verify(token, audience='rpg-table'):
        if token != 'host-token':
            raise TableError(401)
        return {'sub': HOST, 'token_use': 'user', 'exp': time() + 900, 'campaigns': {CAMPAIGN: 'gm'},
            'scope': ['table:read', 'table:state', 'table:write']}
    app.state.hub.request, app.state.hub.membership, app.state.identity.verify = request, membership, verify
    names = {}

    async def character(ref, context, rid, *, owners=None):
        return {'name': names[ref]}
    app.state.sources.character = character
    app.state.store.create(session, CAMPAIGN)
    run = SimpleNamespace(server=None, thread=None)

    def start(application):
        run.server = uvicorn.Server(uvicorn.Config(application, host='127.0.0.1', port=port, log_level='error', access_log=False))
        run.thread = threading.Thread(target=run.server.run, daemon=True)
        run.thread.start()
        deadline = monotonic() + 10
        while not run.server.started and monotonic() < deadline:
            sleep(.02)
        assert run.server.started

    def stop():
        run.server.should_exit = True
        run.thread.join(10)

    def restart():
        """Redémarrage du service (ES-11) : même base, même port ; les WebSocket ouvertes sont coupées."""
        stop()
        fresh = create_app(Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
            allowed_origins=(origin,), hub_origin='http://127.0.0.1:9'))
        fresh.state.hub.request, fresh.state.hub.membership, fresh.state.identity.verify = request, membership, verify
        fresh.state.sources.character = character
        start(fresh)
    start(app)
    host = httpx.Client(base_url=origin + f'/api/v1/sessions/{session}', headers={'Authorization': 'Bearer host-token'}, trust_env=False)
    yield SimpleNamespace(origin=origin, session=session, host=host, context=context, names=names, stop=stop, restart=restart)
    host.close()
    stop()


@pytest.fixture
def browser():
    with sync_api.sync_playwright() as p:
        try:
            instance = p.chromium.launch(headless=True)
        except Exception as error:  # Missing system libraries or browser download.
            pytest.skip(f'Chromium unavailable: {error}')
        yield instance
        instance.close()


def shot(page, name):
    target = os.environ.get('TABLE_SCREENSHOTS')
    if target:
        Path(target).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(target) / f'{name}.png'))


def test_tv_page_shows_code_and_qr_follows_attach_and_detach(table, browser):
    page = browser.new_page(viewport={'width': 1280, 'height': 720})
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(table.origin + '/tv')
    code = page.locator('.tv-code').inner_text()
    assert len(code) == 6 and page.locator('.tv-qr svg').is_visible()
    assert page.get_by_text(f'saisissez {code} dans le salon').is_visible()
    shot(page, 'tv-code')
    assert table.host.get('/tv-pairings').json() == {'items': []}
    attached = table.host.post('/tv-pairings', json={'code': code.lower()})
    assert attached.status_code == 201, attached.text
    # La page se recharge seule : elle part sur la partie et affiche l'écran public.
    page.wait_for_url(f'{table.origin}/sessions/{table.session}/tv', timeout=15000)
    page.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    shot(page, 'tv-attached')
    assert table.host.get('/tv-pairings').json()['items'][0]['last_seen_at']
    assert table.host.delete('/tv-pairings/' + attached.json()['id']).status_code == 204
    # Révoquée : socket fermée, retour sur /tv avec un nouveau code.
    page.wait_for_url(table.origin + '/tv', timeout=15000)
    fresh = page.locator('.tv-code').inner_text()
    assert len(fresh) == 6 and fresh != code and page.locator('.tv-qr svg').is_visible()
    shot(page, 'tv-detached')
    assert not errors, errors


def test_waiting_tv_goes_back_to_a_new_code_when_the_game_is_closed(table, browser):
    table.context['session']['state'] = 'open'  # salon d'attente : pas encore de WebSocket
    page = browser.new_page(viewport={'width': 1280, 'height': 720})
    page.goto(table.origin + '/tv')
    code = page.locator('.tv-code').inner_text()
    assert table.host.post('/tv-pairings', json={'code': code}).status_code == 201
    page.wait_for_url(f'{table.origin}/sessions/{table.session}/tv', timeout=15000)
    # Écran de ralliement (ES-3) : QR pour rejoindre et joueurs connectés, mis à jour quand quelqu'un arrive.
    page.get_by_text('La partie va commencer').wait_for(timeout=15000)
    page.locator('.tv-rally img.tv-qr').wait_for(timeout=10000)  # hauteur nulle tant que le SVG n’est pas chargé
    assert page.get_by_text('Personne n’est encore connecté.').is_visible()
    shot(page, 'tv-rally-empty')
    ref = 'characters:character/' + str(uuid4())
    table.names[ref] = 'Elarion'
    table.context['participants'] = [{'user_id': HOST, 'role': 'gm', 'character_ref': None},
                                     {'user_id': 'user/' + str(uuid4()), 'role': 'player', 'character_ref': ref}]
    page.locator('.tv-rally li', has_text='Elarion').wait_for(timeout=10000)
    assert page.locator('.tv-rally li', has_text='MJ').is_visible()
    html = page.content()
    assert 'Bearer' not in html and '/join/' not in html and ref not in html and HOST not in html
    shot(page, 'tv-rally')
    table.context['session']['state'] = 'closed'
    # Sans WebSocket, la télé revérifie toutes les 3 s : 404 sur sa session, retour sur /tv avec un nouveau code.
    page.wait_for_url(table.origin + '/tv', timeout=10000)
    fresh = page.locator('.tv-code').inner_text()
    assert len(fresh) == 6 and fresh != code
    assert table.host.get('/tv-pairings').json() == {'items': []}


def pair(table, browser):
    """Une télé de plus : nouvel appareil (contexte de navigateur, donc cookie propre), rattaché à la partie."""
    context = browser.new_context(viewport={'width': 1280, 'height': 720})
    page = context.new_page()
    page.goto(table.origin + '/tv')
    code = page.locator('.tv-code').inner_text()
    attached = table.host.post('/tv-pairings', json={'code': code})
    assert attached.status_code == 201, attached.text
    page.wait_for_url(f'{table.origin}/sessions/{table.session}/tv', timeout=15000)
    page.locator('.tv-bar .mode-pill').wait_for(timeout=15000)
    return context, page, attached.json()['id']


def switch(table, mode):
    version = table.host.get('/state').json()['version']
    done = table.host.post('/mode', json={'operation_id': str(uuid4()), 'expected_version': version, 'mode': mode})
    assert done.status_code == 200, done.text


def test_two_screens_show_the_same_view_and_detaching_one_keeps_the_other(table, browser):
    """ES-10 : télé et vidéoprojecteur affichent la même chose ; détacher l'un ne coupe pas l'autre."""
    first, tv, first_id = pair(table, browser)
    second, projector, second_id = pair(table, browser)
    assert {p['id'] for p in table.host.get('/tv-pairings').json()['items']} == {first_id, second_id}
    for mode, label in (('exploration', 'Exploration'), ('combat', 'Combat'), ('narration', 'Narration')):
        switch(table, mode)
        started = monotonic()
        tv.locator('.tv-bar .mode-pill', has_text=label).wait_for(timeout=5000)
        projector.locator('.tv-bar .mode-pill', has_text=label).wait_for(timeout=5000)
        assert monotonic() - started < 2
    switch(table, 'exploration')
    assert table.host.delete('/tv-pairings/' + first_id).status_code == 204
    tv.wait_for_url(table.origin + '/tv', timeout=15000)
    assert projector.url == f'{table.origin}/sessions/{table.session}/tv'
    switch(table, 'combat')
    projector.locator('.tv-bar .mode-pill', has_text='Combat').wait_for(timeout=5000)
    assert [p['id'] for p in table.host.get('/tv-pairings').json()['items']] == [second_id]
    first.close()
    second.close()


def test_screens_reconnect_alone_after_a_service_restart_without_new_code(table, browser):
    """ES-11 : coupure du service, les deux écrans reviennent seuls, avec l'état courant, sans nouveau code."""
    first, tv, first_id = pair(table, browser)
    second, projector, second_id = pair(table, browser)
    switch(table, 'exploration')
    tv.locator('.tv-bar .mode-pill', has_text='Exploration').wait_for(timeout=5000)
    table.stop()
    tv.locator('.connection-lost').wait_for(timeout=10000)
    table.restart()
    for page in (tv, projector):
        page.locator('.connection-lost').wait_for(state='detached', timeout=15000)
        page.locator('.tv-bar .mode-pill', has_text='Exploration').wait_for(timeout=5000)
        assert page.url == f'{table.origin}/sessions/{table.session}/tv' and not page.locator('.tv-code').count()
    switch(table, 'combat')  # et la table les pilote de nouveau
    for page in (tv, projector):
        page.locator('.tv-bar .mode-pill', has_text='Combat').wait_for(timeout=5000)
    assert {p['id'] for p in table.host.get('/tv-pairings').json()['items']} == {first_id, second_id}
    first.close()
    second.close()


def test_a_screen_reconnects_after_a_network_cut_without_pairing_again(table, browser):
    """ES-11 : coupure réseau du navigateur (hors ligne puis retour) ; l'état changé pendant la coupure est repris."""
    context, tv, _ = pair(table, browser)
    context.set_offline(True)
    tv.evaluate("window.dispatchEvent(new Event('offline'))")
    switch(table, 'exploration')
    context.set_offline(False)
    tv.evaluate("window.dispatchEvent(new Event('online'))")
    tv.locator('.tv-bar .mode-pill', has_text='Exploration').wait_for(timeout=15000)
    assert tv.url == f'{table.origin}/sessions/{table.session}/tv' and not tv.locator('.tv-code').count()
    context.close()
