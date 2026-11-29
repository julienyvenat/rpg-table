"""Browser proof of the v1.2 GM views (MJ-6 to MJ-8, PI-9) against the scripted table of test_modes_browser.

Narration: current scene, prepared content and campaign memory slots, "hors scénario", ellipse and rest with the
expired states; exploration: unvisited places, hidden zones, hidden roll; mode switch and clock on top in all three
modes; the GM view and the player phone at 390 px. Server-side filtering is covered by test_gm_views_v12.py.
"""
import json

import pytest

from tests.test_modes_browser import ALICE, COMBAT, GM, GOBLIN, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

PLACE = {'id': 'element/00000000-0000-4000-8000-0000000000e3', 'kind': 'place', 'label': {'fr': 'Tour du guet'},
         'detail': '', 'x': 10, 'y': 1, 'visibility': 'gm', 'visited': False}
TAVERN = {'id': 'element/00000000-0000-4000-8000-0000000000e4', 'kind': 'place', 'label': {'fr': 'Taverne'},
          'detail': '', 'x': None, 'y': None, 'visibility': 'public', 'visited': True}


def gm_state(mode='narration', **extra):
    value = state(mode, gm=True, **extra)
    value['notes'] |= {'current_scene': 'Acte 2 · La salle des urnes', 'off_script': False}
    value['clock'] = {'seconds': 8 * 3600, 'visible': False}
    value['fog']['hidden'] = [{'x': 9, 'y': 5, 'w': 2, 'h': 2}]
    value['elements'] += [PLACE, TAVERN]
    return value


class Clock:
    """Scripted /clock answers; records the bodies the GM view posts."""

    def __init__(self, page):
        self.bodies, self.answers = [], []

        def answer(route):
            self.bodies.append(route.request.post_data_json)
            route.fulfill(status=200, content_type='application/json', body=json.dumps(self.answers.pop(0)))
        page.route('**/api/v1/sessions/*/clock', answer)

    def last(self, page):
        for _ in range(50):
            if self.bodies:
                return self.bodies[-1]
            page.wait_for_timeout(50)
        raise AssertionError('no /clock request')


def top_bar_ok(page, mode):
    bar = page.locator('.gm-bar')
    assert bar.get_by_role('button', name=mode, exact=True).get_attribute('aria-pressed') == 'true'
    assert bar.get_by_role('group', name='Mode de la table').get_by_role('button').count() == 3
    assert 'cachée aux joueurs' in bar.locator('.game-clock').inner_text()


def test_gm_narration_and_exploration_views_follow_the_validated_mockups(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, gm_state())
    clock = Clock(page)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_label('Scène en cours').wait_for()
    top_bar_ok(page, 'Narration')
    assert page.locator('.gm-bar .game-clock').inner_text().startswith('🕰 Jour 1 · 08:00:00')
    # MJ-6: scenario with the current scene and next step, prepared content and campaign memory slots.
    assert page.get_by_label('Scène en cours').input_value() == 'Acte 2 · La salle des urnes'
    assert page.get_by_label('Prochaine étape').input_value() == 'La salle des urnes'
    page.get_by_role('region', name='Contenu préparé').get_by_text('Aucun contenu préparé').wait_for()
    memory = page.get_by_role('region', name='Mémoire de campagne')
    memory.get_by_text('Pistes ouvertes').wait_for(); memory.get_by_text('Lieux ratés').wait_for()
    page.locator('.hp', has_text='Lyra').first.wait_for()
    page.get_by_role('button', name='Hors scénario').click()
    notes = table.command('notes.update')['payload']['notes']
    assert notes['off_script'] is True and notes['current_scene'] == 'Acte 2 · La salle des urnes'
    # PI-9: ellipse and rest are GM actions in narration; the view lists the expired states.
    time = page.get_by_role('region', name='Repos et ellipse')
    clock.answers.append({'outcome': 'effects', 'expired': [{'brick': 'effect.remove_condition', 'creature': GOBLIN['id'],
        'condition': 'condition/prone'}], 'ended': [], 'ask_rest': True, 'clock': {'seconds': 16 * 3600, 'visible': False}, 'version': 6})
    time.get_by_role('button', name='+ 8 heures').click()
    assert clock.last(page) | {'operation_id': None} == {'operation_id': None, 'expected_version': 5, 'lang': 'fr',
                                                         'duration': {'amount': 8, 'unit': 'hour'}}
    time.get_by_text('Gobelin : prone').wait_for()
    assert time.get_by_text('Jour 1 · 08:00:00 → Jour 1 · 16:00:00').count() == 1
    # The rest offered after the ellipse is taken in the time already passed.
    clock.answers.append({'outcome': 'effects', 'expired': [], 'ended': [], 'ask_rest': False, 'clock': {'seconds': 16 * 3600, 'visible': False}, 'version': 7})
    time.locator('aside').get_by_role('button', name='Repos court').click()
    assert clock.last(page)['rest'] == 'short' and clock.last(page)['seconds'] == 0
    time.get_by_text('Aucun état n’a expiré.').wait_for()
    clock.answers.append({'outcome': 'effects', 'expired': [], 'ended': [], 'ask_rest': False, 'clock': {'seconds': 24 * 3600, 'visible': False}, 'version': 8})
    time.get_by_role('button', name='Repos long').click()
    page.wait_for_function('true')
    assert clock.last(page) | {'operation_id': None} == {'operation_id': None, 'expected_version': 5, 'lang': 'fr', 'rest': 'long'}
    table.shot('gm-narration-v12')

    # MJ-7: whole map, hidden elements and zones, unvisited places, quick actions.
    page.get_by_role('button', name='Exploration', exact=True).click()
    table.push('state.updated', {'state': gm_state('exploration', version=6), 'version': 6}, 4)
    page.get_by_role('heading', name='Lieux non visités').wait_for()
    top_bar_ok(page, 'Exploration')
    assert page.locator('rpg-battlemap .token', has_text='Espion caché').count() == 1
    places = page.locator('section', has=page.get_by_role('heading', name='Lieux non visités'))
    assert places.locator('ul.list').first.locator('li').count() == 1 and places.get_by_text('1 / 2 visités').count() == 1
    places.locator('li', has_text='Tour du guet').get_by_role('button', name='Visité').click()
    visit = table.command('element.update')['payload']
    assert visit['visited'] is True and visit['element_id'].endswith('e3') and visit['expected_version'] == 6
    hidden = page.locator('section', has=page.get_by_role('heading', name='Éléments cachés'))
    assert hidden.locator('li').first.inner_text().startswith('Dalle piégée')  # traps first
    hidden.locator('li', has_text='Zone cachée').get_by_role('button', name='Révéler').click()
    assert table.command('fog.update')['payload']['fog'] == []
    quick = page.get_by_role('region', name='Actions rapides du MJ')
    quick.get_by_label('Raison').fill('Perception passive')
    quick.get_by_role('button', name='Lancer en secret').click()
    # Jets cachés: the quick secret roll goes through the hidden-roll flow (indicator for the table, GM journal).
    roll = table.command('hidden_roll.create')['payload']
    assert roll['kind'] == 'secret' and roll['expression'] == '1d20' and roll['reason'] == 'Perception passive'
    assert quick.get_by_label('🔒 Message privé').count() == 1 and quick.get_by_role('button', name='Révéler').count() == 1
    table.shot('gm-exploration-v12')

    table.push('state.updated', {'state': gm_state('combat', combat=COMBAT, version=7), 'version': 7}, 5)
    page.get_by_role('button', name='Tour suivant').wait_for()
    top_bar_ok(page, 'Combat')
    assert not table.errors, table.errors
    page.close()


def test_gm_view_and_player_phone_at_390_px(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'gm', GM, gm_state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('region', name='Repos et ellipse').wait_for()
    top_bar_ok(page, 'Narration')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('gm-narration-390')
    assert not table.errors, table.errors
    page.close()
    # The player phone in narration gets none of the GM panels (its snapshot has no notes or hidden places).
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    player = state()
    player['clock'] = {'seconds': None, 'visible': False}
    table = Table(page, 'player', ALICE, player)
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').first.wait_for()
    for text in ('Le temps passe', 'Mémoire de campagne', 'Contenu préparé', 'Hors scénario', 'Lieux non visités'):
        assert page.get_by_text(text).count() == 0, text
    assert page.locator('.game-clock').count() == 0 and page.locator('.mode-switch').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()


def with_clock(value):
    return value | {'clock': {'seconds': 8 * 3600, 'visible': True}}


def test_player_and_gm_headers_fit_at_390_px_with_everything_shown(server, browser):
    """YVE-145: long table name, visible clock, effects and live pill must wrap, never push the page sideways."""
    name = 'La table des chroniques oubliées du Val-de-Brume'
    for role, subject, snapshot, bar in (('player', ALICE, with_clock(state('narration')), '.bar'),
                                         ('gm', GM, gm_state(), '.gm-bar')):
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        table = Table(page, role, subject, snapshot, name=name)
        page.goto(f'{server}/sessions/{SESSION}')
        page.locator(bar).locator('.mode-pill').wait_for()
        page.locator(bar).locator('.connection.live').wait_for()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), role
        for selector in ('.mode-pill', '.game-clock', '.connection', '.fx-settings'):
            box = page.locator(bar).locator(selector).first.bounding_box()
            assert box and box['width'] > 0 and 0 <= box['x'] and box['x'] + box['width'] <= 390, (role, selector, box)
        assert not table.errors, table.errors
        page.close()
