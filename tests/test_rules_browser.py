"""Lot 9 browser proof: effects referred to the GM in the GM view and in the host console (RM-31), game clock.

Same scripted harness as test_modes_browser.py (built bundle, scripted API and WebSocket); the server side is
covered by test_rules_engine_real.py against the real services.
"""
import json

from tests.test_modes_browser import open_tool, ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

REFERRAL = {'id': 'referral/7c3f2a8e-6a51-4b0e-9a4f-1f0b9c2d4e11', 'seq': 1, 'status': 'open', 'reason': 'recipe_not_validated',
            'label': 'Sort non traduit', 'subject': 'alarm', 'action_kind': 'cast_spell', 'catalog': {'version': '1.3.0'},
            'referral': {'rules': [{'ref': 'recipe:spell/alarm', 'title': 'Alarme', 'page': 107,
                                    'text_md': 'Vous mettez en place une alarme contre les intrusions.'}]},
            'resolution_id': 'resolution/1', 'actor_sub': ALICE, 'created_at': '2026-11-25T20:00:00Z',
            'decided_by': None, 'decision': None, 'decided_at': None}


def referrals(page, items, posted):
    def route(route):
        if route.request.method == 'POST':
            posted.append((route.request.url, route.request.post_data_json))
            return route.fulfill(status=200, content_type='application/json', body=json.dumps(items[0] | {'status': 'decided'}))
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': items, 'total': len(items)}))
    page.route('**/referrals**', route)


def test_host_console_lists_referrals_read_only(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    snapshot = state(gm=True) | {'clock': {'seconds': 3725, 'visible': True}}
    table = Table(page, 'gm', GM, snapshot, gm_type='ai', agents_ready=True)
    posted = []
    referrals(page, [REFERRAL], posted)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    page.get_by_role('button', name='Outils', exact=True).click()  # YVE-554 : l'horloge est dans ☰ Outils, sous « Temps et repos »
    assert page.get_by_role('dialog', name='Outils').locator('.game-clock').first.inner_text().endswith('Jour 1 · 01:02:05')
    page.get_by_role('button', name='Fermer le menu').click()
    open_tool(page, 'Temps et repos')
    panel = page.locator('.rules-panel')
    panel.get_by_text('Règle pas encore traduite').wait_for()
    panel.get_by_text('Sort non traduit').wait_for()
    panel.locator('summary', has_text='Alarme').click()
    panel.get_by_text('Vous mettez en place une alarme').wait_for()
    assert panel.get_by_role('button', name='Tranché').count() == 0 and panel.locator('input').count() == 0
    table.push('rules.referral', REFERRAL | {'status': 'decided', 'decision': 'Une clochette tinte.'}, 4)
    table.shot('host-console-referrals')
    assert not table.errors, table.errors
    page.close()


def test_gm_decides_a_referral_and_hides_the_clock(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, state(gm=True) | {'clock': {'seconds': 0, 'visible': True}})
    posted, clocks = [], []
    referrals(page, [REFERRAL], posted)
    page.route('**/clock', lambda route: (clocks.append(route.request.post_data_json), route.fulfill(
        status=200, content_type='application/json', body=json.dumps({'ask_rest': True, 'expired': [], 'clock': {'seconds': 3600, 'visible': True}}))))
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Temps et repos')  # YVE-554 : ☰ Outils
    panel = page.locator('.rules-panel')
    panel.get_by_label('Décision du MJ').fill('Une clochette tinte.')
    panel.get_by_role('button', name='Tranché').click()
    for _ in range(40):
        if posted:
            break
        page.wait_for_timeout(50)
    url, body = posted[0]
    assert url.endswith('/referrals/7c3f2a8e-6a51-4b0e-9a4f-1f0b9c2d4e11/decision')
    assert body['decision'] == 'Une clochette tinte.' and body['status'] == 'decided' and body['operation_id']
    # Refonte v1.2 (PI-9): in narration, ellipse and rest live in the « Le temps passe » panel.
    time = page.get_by_role('region', name='Repos et ellipse')
    time.get_by_role('button', name='+ 1 heure').click()
    time.get_by_text('Du temps a passé : proposer un repos ?').wait_for()
    assert clocks[0]['duration'] == {'amount': 1, 'unit': 'hour'} and clocks[0]['expected_version'] == 5
    time.locator('aside').get_by_role('button', name='Repos long').click()
    for _ in range(40):
        if len(clocks) > 1:
            break
        page.wait_for_timeout(50)
    assert clocks[1]['rest'] == 'long' and clocks[1]['seconds'] == 0  # taken in the hour already passed
    panel.get_by_role('button', name='Cacher l’horloge').click()
    for _ in range(40):
        if len(clocks) > 2:
            break
        page.wait_for_timeout(50)
    assert clocks[2]['visible'] is False
    assert not table.errors, table.errors
    page.close()


def test_player_sees_the_clock_unless_hidden(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state() | {'clock': {'seconds': 90000, 'visible': True}})
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Menu', exact=True).click()  # YVE-552 : l'heure du jeu est le sous-titre de ☰ Ma fiche et mes jets
    page.locator('.game-clock', has_text='Jour 2 · 01:00:00').wait_for()
    table.push('state.updated', {'state': state() | {'clock': {'seconds': None, 'visible': False}}, 'version': 6}, 4)
    page.locator('.game-clock').wait_for(state='detached')
    assert page.locator('.rules-panel').count() == 0
    assert not table.errors, table.errors
    page.close()
