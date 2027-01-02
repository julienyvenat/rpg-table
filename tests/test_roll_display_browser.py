"""Jets en un clic, lot 4 — parcours navigateur : jet public sur la télé (dé, bonus, total), faute de frappe corrigée
au téléphone à 390 px, refus après le tour, correction du MJ (JU-15, JU-16, JU-17).

Même harnais scripté que test_one_click_browser.py : la table envoie les événements, les routes répondent à la correction.
"""
import json

from tests.test_conditions_browser import wait
from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401

ROLL = {'roll_id': 'roll/22222222-2222-4222-8222-222222222222', 'expression': '1d20+5 adv', 'source': 'manual', 'visibility': 'public',
        'actor_sub': ALICE, 'reason': 'Perception · ability_check:token/1', 'terms': [{'sign': 1, 'count': 1, 'sides': 20, 'dice': [14, 7], 'kept': [14]},
                                                                                   {'modifier': 5}],
        'dice': [14, 7], 'kept': [14], 'modifier': 5, 'total': 19, 'mode': 'adv', 'natural': 14, 'crit': None}
FIXED = ROLL | {'dice': [3, 9], 'kept': [9], 'total': 14, 'natural': 9, 'rolled_seq': 4,
                'corrections': [{'operation_id': 'x', 'by': 'player', 'previous_total': 19, 'previous_dice': [14, 7], 'entered': [3, 9]}]}


def test_tv_shows_a_public_roll_with_die_bonus_and_total_then_its_correction(server, browser):
    """JU-16 : le jet public s'affiche avec le chiffre du dé, le bonus et le total ; corrigé, le résultat est remplacé."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('roll.result', ROLL, 4)
    shown = page.locator('.tv-roll')
    shown.wait_for()
    text = shown.inner_text()
    assert '14' in text and '14, 7' in text and '+ 5' in text and '= 19' in text
    assert shown.get_by_role('img', name='Vrai dé').count() == 1
    table.shot('tv-roll')
    table.socket.send(json.dumps({'v': 1, 'type': 'roll.corrected', 'event_id': 'event-fix', 'seq': 5, 'payload': FIXED}))
    page.locator('.tv-roll [data-field="total"]', has_text='= 14').wait_for()
    assert page.locator('.tv-roll').count() == 1
    assert not table.errors, table.errors
    page.close()


def test_the_gm_sees_a_player_roll_at_once_with_its_detail(server, browser):
    """YVE-542 : le jet d'un joueur arrive aussitôt en haut de l'écran du MJ (« Derniers jets ») et quelques secondes en
    bas de l'écran, avec le même détail que la télé ; un jet secret y est marqué 🔒."""
    page = browser.new_page(viewport={'width': 1440, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.gm-bar .mode-button.current', has_text='Narration').wait_for()
    assert page.get_by_role('region', name='Derniers jets').count() == 0
    save = ROLL | {'reason': 'Sauvegarde de Force · Brunhild', 'expression': '1d20+5', 'source': 'server', 'dice': [14], 'kept': [14],
                   'terms': [{'sign': 1, 'count': 1, 'sides': 20, 'dice': [14], 'kept': [14]}, {'modifier': 5}], 'mode': 'normal'}
    table.push('roll.result', save, 4)
    toast = page.locator('.gm-roll-toast')
    toast.wait_for()
    assert 'Sauvegarde de Force · Brunhild' in toast.inner_text() and '14 + 5 = 19' in toast.inner_text()
    latest = page.get_by_role('region', name='Derniers jets')
    assert latest.locator('[data-field="detail"]').inner_text() == '14 + 5 = 19'
    table.push('roll.result', save | {'roll_id': 'roll/44444444-4444-4444-8444-444444444444', 'visibility': 'gm',
                                      'reason': 'Test de Discrétion · Brunhild', 'total': 9, 'dice': [4], 'kept': [4]}, 5)
    secret = latest.locator('li.secret', has_text='Test de Discrétion · Brunhild')
    secret.wait_for()
    assert '🔒' in secret.inner_text() and '4 + 5 = 9' in secret.inner_text()
    assert latest.locator('li').count() == 2 and 'token/' not in latest.inner_text()
    table.shot('gm-derniers-jets')
    assert not table.errors, table.errors
    page.close()


def test_tv_ignores_the_history_replayed_on_connection(server, browser):
    """Un jet déjà au journal à l'arrivée de la télé (rang avant le dernier du plateau) ne s'affiche pas à nouveau."""
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('roll.result', ROLL, 2)  # the snapshot's last_seq is 3: history
    table.push('roll.result', ROLL | {'source': 'server', 'roll_id': 'roll/33333333-3333-4333-8333-333333333333'}, 4)
    page.locator('.tv-roll').get_by_role('img', name='Dé virtuel').wait_for()
    assert page.locator('.tv-roll').count() == 1
    page.close()


def test_player_corrects_a_typo_and_is_refused_after_the_turn(server, browser):
    """JU-15 à 390 px : le joueur retape ses dés ; la table remplace le résultat ; après le tour, le refus est expliqué."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('narration'))
    sent, answers = [], [(200, FIXED), (403, {'error': {'code': 'turn_passed'}})]

    def correction(route):
        sent.append(route.request.post_data_json)
        status, body = answers.pop(0)
        route.fulfill(status=status, content_type='application/json', body=json.dumps(body))
    page.route('**/rolls/*/correction', correction)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    table.push('roll.result', ROLL, 4)
    line = page.locator('.roll-line')
    line.wait_for()
    assert '= 19' in line.inner_text() and line.get_by_role('img', name='Vrai dé').count() == 1
    line.get_by_role('button', name='Corriger').click()
    line.get_by_label('Dé tapé 1').fill('23')
    line.get_by_role('alert').get_by_text('23 est impossible ici : de 1 à 20.').wait_for()
    assert line.get_by_role('button', name='Remplacer le résultat').is_disabled()
    line.get_by_label('Dé tapé 1').fill('3')
    line.get_by_label('Dé tapé 2').fill('9')
    table.shot('roll-correction')
    line.get_by_role('button', name='Remplacer le résultat').click()
    wait(page, sent)
    assert sent[0]['entered'] == [3, 9] and sent[0]['operation_id']
    table.socket.send(json.dumps({'v': 1, 'type': 'roll.corrected', 'event_id': 'event-fix', 'seq': 5, 'payload': FIXED}))
    line.get_by_text('= 14').wait_for()
    line.get_by_text('corrigé par le joueur').wait_for()
    assert page.locator('.roll-line').count() == 1
    # The turn passes: the table refuses and says why.
    line.get_by_role('button', name='Corriger').click()
    line.get_by_label('Dé tapé 1').fill('4')
    line.get_by_label('Dé tapé 2').fill('9')
    line.get_by_role('button', name='Remplacer le résultat').click()
    line.get_by_role('alert').get_by_text('Le tour est passé : seul le MJ peut corriger ce jet.').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth') <= 390
    assert not table.errors, table.errors
    page.close()


def test_a_player_cannot_correct_another_players_roll(server, browser):
    """Le bouton n'est offert qu'à l'auteur du jet (et au MJ) ; un jet de la table n'a pas de correction."""
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state('narration'))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    table.push('roll.result', ROLL | {'actor_sub': 'user/bob'}, 4)
    table.push('roll.result', ROLL | {'source': 'server', 'roll_id': 'roll/44444444-4444-4444-8444-444444444444'}, 5)
    page.locator('.roll-line').nth(1).wait_for()
    assert page.get_by_role('button', name='Corriger').count() == 0
    assert page.locator('.roll-line').first.get_by_role('img', name='Vrai dé').count() == 1
    assert page.locator('.roll-line').nth(1).get_by_role('img', name='Dé virtuel').count() == 1
    page.close()
