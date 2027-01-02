"""CDC Messages d'erreur guidés, lots 3 et 4 (§13), sur la table scriptée de test_modes_browser.

Lot 3 : l'hôte est déconnecté, la partie continue ; le remplaçant (désigné, sinon premier arrivé) reçoit ses boutons,
les autres joueurs le message seul ; les boutons disparaissent au retour de l'hôte.
Lot 4 : « Signaler un problème » sur l'écran du joueur et sur celui de l'hôte, phrase facultative, « Merci, c'est transmis. »
"""
import json

import pytest

from tests.test_guided_messages_browser import agent_error, nothing_technical, scripted
from tests.test_modes_browser import open_tool, ALICE, GM, SESSION, Table, browser, open_entry, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

BOB = 'user/bob'


def presence(table, stand_in, subjects=(ALICE, BOB)):
    table.socket.send(json.dumps({'v': 1, 'type': 'presence.updated', 'payload': {'subjects': list(subjects), 'stand_in': stand_in}}))


def posts(page):
    sent = []
    page.on('request', lambda request: sent.append((request.url.split(SESSION)[-1], request.post_data_json))
            if request.method == 'POST' else None)
    return sent


def open_player(server, browser, subject, csp=False):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    if csp:
        real_csp(page)
    table = scripted(Table(page, 'player', subject, state(), gm_type='ai'))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    return page, table


def test_the_stand_in_gets_the_host_buttons_until_the_host_comes_back(server, browser):
    page, table = open_player(server, browser, ALICE)
    other, other_table = open_player(server, browser, BOB)
    sent = posts(page)
    for screen in (table, other_table):
        presence(screen, ALICE)
        agent_error(screen, 4)
    # Le remplaçant lit qu'il tient les boutons, et reçoit ceux de « Le MJ IA ne répond plus ».
    page.get_by_text('L’hôte s’est déconnecté. La partie continue : tu tiens ses boutons jusqu’à son retour.').wait_for()
    silent = page.locator('[data-case="gm_silent"]')
    silent.get_by_text('Le MJ IA ne répond plus. Choisis comment la partie continue.').wait_for()
    assert silent.get_by_role('button', name='Reprendre en MJ humain').count() == 0  # réservé à un MJ
    silent.get_by_role('button', name='Passer à la relève').click()
    silent.get_by_role('button', name='Réessayer').click()
    page.wait_for_function('true')
    for _ in range(40):
        if {path for path, _ in sent} >= {'/console/relief/announce', '/prepare'}:
            break
        page.wait_for_timeout(50)
    assert {path for path, _ in sent} >= {'/console/relief/announce', '/prepare'}, sent
    nothing_technical(page)
    # Les autres joueurs : le message seul, aucun bouton (ME-4).
    other.get_by_text('L’hôte s’est déconnecté. La partie continue : son remplaçant a les commandes en attendant.').wait_for()
    for name in ('Réessayer', 'Passer à la relève', 'Reprendre en MJ humain'):
        assert other.get_by_role('button', name=name, exact=True).count() == 0, name
    # L'hôte revient : la table ne nomme plus de remplaçant, les boutons repartent.
    presence(table, None, (ALICE, BOB, GM))
    page.locator('[data-case="host_away"]').wait_for(state='detached')
    assert page.get_by_role('button', name='Passer à la relève').count() == 0
    assert not table.errors and not other_table.errors, table.errors + other_table.errors
    page.close(); other.close()


def real_csp(page):
    """Sert l'écran avec la vraie politique de sécurité de la table : la capture doit y passer (revue YVE-465)."""
    from rpg_table.api.browser import CSP

    def handle(route):
        response = route.fetch()
        route.fulfill(response=response, headers=response.headers | {'content-security-policy': CSP + 'http://hub.test'})
    page.route(f'**/sessions/{SESSION}', handle)


def numbered(page, number):
    """La table rend le numéro du hub (v1.1, ME-19)."""
    page.route('**/api/v1/sessions/*/reports', lambda route: route.fulfill(
        status=202, content_type='application/json', body=json.dumps({'status': 'sent', 'number': number})))


def test_report_a_problem_from_the_player_and_the_host_screens(server, browser):
    page, table = open_player(server, browser, ALICE, csp=True)
    violations = []
    page.on('console', lambda message: violations.append(message.text) if 'Content Security Policy' in message.text else None)
    numbered(page, 42)
    sent = posts(page)
    table.push('roll.result', {'total': 17}, 2)
    open_entry(page, 'Signaler un problème')  # YVE-552 : entrée ☰
    # v1.1 (ME-17, ME-18) : la capture de l'écran est prise à l'ouverture, montrée, cochée par défaut.
    page.get_by_role('img', name='Capture qui sera jointe').wait_for()
    assert page.get_by_role('checkbox', name='Joindre une capture de mon écran').is_checked()
    page.get_by_label('Que s’est-il passé ? (facultatif)').fill('Le dé ne roule pas.')
    page.get_by_role('button', name='Envoyer', exact=True).click()
    page.locator('[data-case="report_sent"]').get_by_text('Merci, c’est transmis.').wait_for()
    page.get_by_text('Signalement n° 42').wait_for()
    report = next(body for path, body in sent if path == '/reports')
    assert report['screen'] == 'player' and report['text'] == 'Le dé ne roule pas.'
    assert report['capture'].startswith('data:image/jpeg;base64,') and len(report['capture']) < 2_700_000
    screen = report['state']
    assert screen['viewport']['width'] == 390 and screen['browser'] and 'version' not in screen
    assert 'roll.result' in [event['text'] for event in screen['events']]
    # Le type de l'événement, jamais son contenu (l'heure seule peut contenir « 17 »).
    assert all(set(event) == {'at', 'text'} and '17' not in event['text'] for event in screen['events'])
    assert not violations, violations
    page.close()

    host = browser.new_page(viewport={'width': 1024, 'height': 768})
    gm = scripted(Table(host, 'gm', GM, state(gm=True), gm_type='ai'))
    sent = posts(host)
    numbered(host, 43)
    real_csp(host)
    host.goto(f'{server}/sessions/{SESSION}')
    open_tool(host, 'Signaler un problème')  # YVE-554 : ☰ Outils
    host.get_by_role('checkbox', name='Joindre une capture de mon écran').uncheck()  # ME-18
    assert host.get_by_role('img', name='Capture qui sera jointe').count() == 0
    host.get_by_role('button', name='Envoyer', exact=True).click()  # sans phrase
    host.locator('[data-case="report_sent"]').wait_for()
    host.get_by_text('Signalement n° 43').wait_for()
    report = next(body for path, body in sent if path == '/reports')
    assert report['screen'] == 'host' and report['text'] == ''
    assert 'capture' not in report and report['state']['viewport']['width'] == 1024
    assert not gm.errors, gm.errors
    host.close()
