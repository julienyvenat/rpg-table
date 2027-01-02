"""Jets en un clic, lot 3 — parcours navigateur : le MJ demande « Perception pour tout le monde », le bouton s'allume sur la
fiche du joueur (390 px), qui répond au vrai dé avec l'avantage proposé ; demande secrète : le joueur touche sans rien voir,
ou, au vrai dé, le MJ tape son propre dé (JU-2, JU-3, JU-7).

Harnais scripté de test_modes_browser : la liste des jets cachés, la fiche, le mode de dés et le moteur répondent par des routes.
"""
import json
import re

import pytest

from tests.test_conditions_browser import wait
from tests.test_hidden_rolls_browser import at, gm_roll, listing
from tests.test_modes_browser import open_tool, open_entry, ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_one_click_browser import ASK, routes

pytest.importorskip('playwright.sync_api')

ASKED = 'hidden-roll/00000000-0000-4000-8000-0000000000b1'


def request(**extra):
    """What a player receives of the GM's request for the Perception of their sheet."""
    return {'hidden_roll_id': ASKED, 'kind': 'requested', 'status': 'requested', 'label': 'Perception', 'expression': '1d20+5',
        'target_sub': ALICE, 'character_ref': HERO, 'check': 'skill/perception', 'secret': False, 'author_kind': 'human',
        'roll_id': None, 'replaces': None, 'replaced_by': None, 'group_id': None, 'lang': 'fr', 'created_at': at(2),
        'updated_at': at(2), 'rolled_at': None} | extra


def answers(page, replies, result):
    """POST …/hidden-rolls/{id}/roll: the player's answer, and what the table sends back."""
    def answer(route):
        replies.append((route.request.url, route.request.post_data_json))
        route.fulfill(status=200, content_type='application/json', body=json.dumps(request(status='rolled') | result))
    page.route('**/hidden-rolls/*/roll', answer)


def fiche(page):
    open_entry(page, 'Ma fiche')
    return page.locator('section.one-click')


def test_requested_perception_lights_the_sheet_button_and_takes_the_real_dice(server, browser):
    """Acceptation : bouton allumé chez le joueur, réponse au vrai dé avec l'avantage proposé, bonus de la fiche, 390 px."""
    modes, resolved, replies = {'campaign': 'manual', 'mine': None, 'effective': 'manual'}, [], []
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state('narration'))
    routes(page, modes, resolved)
    listing(page, [request()])
    answers(page, replies, {'result': {'expression': '1d20+5 adv', 'dice': [14, 7], 'kept': [14], 'modifier': 5, 'total': 19,
        'mode': 'adv', 'natural': 14, 'crit': None}})
    page.goto(f'{server}/sessions/{SESSION}')
    # The card in the story says where else to answer (YVE-552: its own button rolls it at once); in real-die mode it also takes the die.
    page.get_by_role('region', name='Jets du MJ').get_by_text('ou touche le bouton allumé de ta fiche', exact=False).wait_for()
    panel = fiche(page)
    panel.get_by_role('status').filter(has_text='Le MJ demande : Perception').wait_for()
    # The request comes with the hidden rolls, the sheet's buttons with /roll-options: wait for the button, not the notice.
    lit = panel.locator('button.roll-line.requested')
    lit.wait_for()
    assert lit.count() == 1 and 'Perception' in lit.inner_text()
    table.shot('one-click-request-lit')
    lit.click()
    wait(page, resolved)
    assert resolved[0]['apply'] is False and resolved[0]['action']['skill'] == 'perception'  # the engine proposes the mode
    panel.get_by_role('button', name='Avantage (proposé)', pressed=True).wait_for()
    panel.get_by_label('Premier d20').fill('14')
    panel.get_by_label('Second d20').fill('7')
    panel.get_by_role('button', name='Valider').click()
    wait(page, replies)
    url, body = replies[0]
    assert url.endswith('/hidden-rolls/00000000-0000-4000-8000-0000000000b1/roll')
    assert body['mode'] == 'advantage' and body['entered'] == [14, 7] and body['operation_id']
    assert len(resolved) == 1  # answered through the request, never as a free roll of its own
    panel.locator('[data-field="total"]').get_by_text('19').wait_for()
    panel.get_by_text('Le MJ tranche').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    assert not table.errors, table.errors
    page.close()


def test_secret_request_the_player_taps_or_the_gm_rolls_the_real_die(server, browser):
    """JU-3 : le joueur touche (mode proposé par le moteur gardé), rien ne s'affiche que « envoyé au MJ » ; JU-7 : au vrai dé, c'est le MJ qui lance."""
    modes, replies = {'campaign': 'server', 'mine': None, 'effective': 'server'}, []
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state('narration'))
    routes(page, modes, [])
    listing(page, [request(secret=True)])
    answers(page, replies, {'secret': True})
    page.goto(f'{server}/sessions/{SESSION}')
    panel = fiche(page)
    panel.get_by_role('status').filter(has_text='Jet secret').wait_for()
    panel.locator('button.roll-line.requested').click()
    wait(page, replies)
    # The engine's proposal still applies (advantage from Inspiration here); nothing is shown but « sent to the GM ».
    assert replies[0][1]['mode'] == 'advantage' and 'entered' not in replies[0][1]
    panel.get_by_text('Jet secret envoyé au MJ : lui seul voit le résultat.').wait_for()
    assert not table.errors, table.errors
    page.close()

    modes = {'campaign': 'manual', 'mine': None, 'effective': 'manual'}
    real = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    other = Table(real, 'player', ALICE, state('narration'))
    routes(real, modes, [])
    listing(real, [request(secret=True)])
    real.goto(f'{server}/sessions/{SESSION}')
    rolls = real.get_by_role('region', name='Jets du MJ')
    rolls.get_by_text('Le MJ lance ton dé (jet secret au vrai dé).').wait_for()
    assert rolls.get_by_role('button', name=re.compile('^Lancer')).count() == 0
    sheet = fiche(real)
    sheet.get_by_text('Jet secret au vrai dé : le MJ lance ton dé.', exact=False).wait_for()
    sheet.locator('button.roll-line', has_text='Perception').wait_for()  # the sheet's buttons are there, none lit
    assert sheet.locator('button.roll-line.requested').count() == 0
    assert not other.errors, other.errors
    real.close()


def test_gm_asks_everyone_for_the_sheet_roll_and_types_a_secret_die(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Jets cachés')
    panel.get_by_label('Jet de groupe').check()
    panel.get_by_label('Jet de la fiche').select_option('skill/perception')
    assert panel.get_by_label('Type de jet').input_value() == 'Perception'
    panel.get_by_role('button', name='Tous les joueurs').click()
    panel.get_by_label('Jet secret : le joueur touche', exact=False).check()
    panel.get_by_role('button', name='Demander le jet de groupe').click()
    command = table.command('hidden_roll.create')['payload']
    assert command['kind'] == 'group' and command['check'] == 'skill/perception' and command['secret'] is True
    assert 'difficulty' not in command and [m['target'] for m in command['members']] == [ALICE, 'user/bob']
    # JU-7: a player's secret request with a real die; the GM types their own die.
    table.push('hidden_roll.updated', gm_roll(ASKED, 'requested', 'requested', 2, secret=True, check='skill/perception',
        expression='1d20+5', difficulty=None), 10)
    entry = panel.locator('li', has_text='Jet de')
    field = entry.get_by_label('Ton vrai dé pour ce jet secret (d20)')
    field.fill('23')
    entry.get_by_role('alert').get_by_text('23 est impossible ici : de 1 à 20.').wait_for()
    field.fill('13')
    entry.get_by_role('button', name='Taper le dé').click()
    typed = table.command('hidden_roll.roll')['payload']
    assert typed['hidden_roll_id'] == ASKED and typed['entered'] == [13]
    # JU-7 for the GM's own secret roll.
    panel.get_by_label('Jet secret du MJ').check()
    panel.get_by_label('Ton vrai dé (option)').fill('17')
    panel.get_by_role('button', name='Lancer en secret').click()
    own = [c for c in table.sent if c['type'] == 'hidden_roll.create'][-1]['payload']
    assert own['kind'] == 'secret' and own['entered'] == [17] and 'check' not in own and 'secret' not in own
    table.shot('gm-one-click-requests')
    assert not table.errors, table.errors
    page.close()
