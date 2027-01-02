"""YVE-553 (écrans simplifiés, lot 2) : le combat sur téléphone et les jets de la fiche, 390 × 844, contre la table scriptée de
test_modes_browser (la fiche, le mode de dés et le moteur répondent par des routes).

Une seule carte « C'est ton tour » (qui ? avec quoi ? un seul bouton doré « Attaquer X »), l'économie du tour sur une ligne, une
rangée d'hexagones pour l'initiative ; hors de son tour, qui joue et dans combien de tours ; dans ☰ Ma fiche, une ligne = un jet,
le sélecteur Normal / Avantage / Désavantage et le reste replié. Les vraies piles sont dans test_pregen_attack_browser_real.py.
"""
import json
import re

import pytest

from tests.test_conditions_browser import wait
from tests.test_hidden_rolls_browser import listing
from tests.test_modes_browser import ALICE, COMBAT, GOBLIN, HERO_TOKEN, SESSION, Table, browser, open_entry, server, state  # noqa: F401 (fixtures)
from tests.test_one_click_browser import CATALOG
from tests.test_one_click_requests_browser import answers, request

pytest.importorskip('playwright.sync_api')

ATTACK = 'attack_roll:' + GOBLIN['id']
HIT = 'resolution/00000000-0000-4000-8000-0000000000a1'
DAMAGE = 'damage:' + GOBLIN['id'] + ':0'
ROLL = 'ability_check:' + HERO_TOKEN['id']
LONGSWORD = {'id': 'weapon:equipment/longsword', 'kind': 'weapon', 'ref': 'equipment/longsword', 'name': 'Épée longue', 'equipped': True,
             'attack_bonus': 5, 'damage': [{'dice': '1d8', 'bonus': 3, 'damage_type': 'slashing'}]}
SPELL = {'id': 'spell_attack:class/wizard', 'kind': 'spell', 'class': 'class/wizard', 'attack_bonus': 5}
ABILITIES = [('strength', 'FOR', 3), ('dexterity', 'DEX', 1), ('constitution', 'CON', 2), ('intelligence', 'INT', 0), ('wisdom', 'SAG', 1),
             ('charisma', 'CHA', -1)]
CHECKS = ([{'check': 'ability/' + name, 'ability': name, 'bonus': bonus, 'unavailable': None} for name, _, bonus in ABILITIES]
          + [{'check': 'skill/perception', 'ability': 'wisdom', 'bonus': 3, 'unavailable': None},       # maîtrisée : +1 de SAG, +2 de maîtrise
             {'check': 'skill/athletics', 'ability': 'strength', 'bonus': 5, 'unavailable': None},
             {'check': 'skill/stealth', 'ability': 'dexterity', 'bonus': 1, 'unavailable': None},       # non maîtrisée
             {'check': 'skill/arcana', 'ability': 'intelligence', 'bonus': 0, 'unavailable': None},
             {'check': 'save/dexterity', 'ability': 'dexterity', 'bonus': 1, 'unavailable': None}])
OPTIONS = {'available': True, 'token': HERO_TOKEN['id'], 'character_version': 3, 'checks': CHECKS, 'attacks': [LONGSWORD, SPELL]}
ASK = {'outcome': 'roll_required', 'version': 7, 'server_rolls': [], 'notices': [],
       'rules': {'outcome': 'roll_required', 'rolls': [{'id': ATTACK, 'creature': HERO_TOKEN['id'], 'mode': 'normal', 'target': {'kind': 'ac'},
                 'dice': {'count': 1, 'faces': 20, 'keep': 'single'}, 'modifier': 5}]}}
DAMAGE_ASK = {'outcome': 'roll_required', 'version': 7, 'server_rolls': [], 'notices': [],
              'rules': {'outcome': 'roll_required', 'rolls': [{'id': DAMAGE, 'dice': {'count': 1, 'faces': 8, 'keep': 'sum'}}]}}
DEALT = {'outcome': 'effects', 'version': 8, 'server_rolls': [], 'resolution_id': 'resolution/x', 'notices': [],
         'applied': [{'brick': 'outcome.damage', 'creature': GOBLIN['id'], 'total': 9}],
         'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.damage', 'creature': GOBLIN['id'], 'total': 9}]}}
# Un jet de caractéristique : la fiche lance, les règles proposent (ou non) un mode.
CHECK_ASK = {'outcome': 'roll_required', 'version': 5, 'server_rolls': [], 'notices': [],
             'rules': {'outcome': 'roll_required', 'rolls': [{'id': ROLL, 'creature': HERO_TOKEN['id'], 'mode': 'normal', 'target': None,
                       'dice': {'count': 1, 'faces': 20, 'keep': 'single'}, 'modifier': 3}]}}


def hit(kept, second=7):
    return {'outcome': 'effects', 'version': 7, 'server_rolls': [], 'resolution_id': HIT, 'notices': [],
            'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ATTACK, 'test': 'attack_roll', 'dice': [kept],
                      'kept': kept, 'modifier': 5, 'total': kept + 5, 'success': True, 'critical': False,
                      'target': {'kind': 'ac', 'creature': GOBLIN['id']}}]}}


def checked(kept, dice):
    return {'outcome': 'effects', 'version': 5, 'server_rolls': [], 'notices': [],
            'rules': {'outcome': 'effects', 'effects': [{'brick': 'outcome.d20_test', 'roll_id': ROLL, 'dice': dice, 'kept': kept, 'modifier': 3,
                      'total': kept + 3, 'success': None, 'critical': False, 'target': None}]}}


def routes(page, resolved, mode='server', options=OPTIONS):
    """La fiche, le catalogue, le mode de dés et le moteur : chaque jet est suivi dans `resolved`."""
    page.route('**/conditions**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(CATALOG)))
    page.route('**/roll-options**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(options)))
    modes = {'campaign': mode, 'mine': None, 'effective': mode}
    page.route('**/dice-mode', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(modes)))

    def resolve(route):
        body = route.request.post_data_json
        resolved.append(body)
        action = body['action']
        if action['kind'] == 'damage':
            reply = DAMAGE_ASK if body.get('apply') is False else DEALT
        elif action['kind'] == 'attack_roll':
            reply = ASK if body.get('apply') is False else hit(14)
        else:
            rollers = action['rollers'][0]
            mode_ = rollers.get('roll_mode', 'normal')
            reply = CHECK_ASK if body.get('apply') is False else checked(*((14, [14, 7]) if mode_ == 'advantage' else (12, [12])))
        route.fulfill(status=200, content_type='application/json', body=json.dumps(reply))
    page.route('**/resolve', resolve)


def arrive(browser, server, *, combat=COMBAT, mode='server', snapshot=None, options=OPTIONS):
    resolved = []
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, snapshot or state('combat', combat=combat))
    routes(page, resolved, mode, options)
    listing(page, [])
    return page, table, resolved


def go(page, server):
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.composer').wait_for()


def overflow(page):
    """Les éléments qui dépassent à droite de l'écran de 390 px (vide si tout tient)."""
    return page.evaluate("""() => [...document.querySelectorAll('body *')].filter(n => n.offsetParent && n.getBoundingClientRect().right > 391)
        .map(n => n.tagName + '.' + n.className + ' ' + Math.round(n.getBoundingClientRect().right)).slice(0, 6)""")


def card(page):
    return page.get_by_role('region', name='C’est ton tour')


# ─── Combat : ma carte de tour ────────────────────────────────────────────────

def test_my_turn_is_one_card_and_attack_is_one_gold_button_that_rolls_and_applies_the_damage(server, browser):
    """Critères 1, 2, 3, 5 et 6, dés de la table : le toucher lance, le résultat s'affiche en grand, les dégâts partent seuls."""
    page, table, resolved = arrive(browser, server)
    go(page, server)
    mine = card(page)
    mine.wait_for()
    assert mine.get_by_text('CA 15').is_visible() and mine.get_by_text('9 / 24 PV').is_visible()
    mine.get_by_text('1 · Qui vises-tu ?').wait_for()
    mine.get_by_text('2 · Avec quoi ?').wait_for()
    assert mine.get_by_role('radio', name='Gobelin').get_attribute('aria-checked') == 'true'  # le seul ennemi visible est déjà visé
    assert mine.get_by_role('radio', name='Épée longue').get_attribute('aria-checked') == 'true'
    assert [b.text_content() for b in mine.get_by_role('button', name=re.compile('^Attaquer')).all()] == ['Attaquer Gobelin']
    # Un seul chemin : ni liste « Action » et cases « Cible », ni bloc « Jet d'attaque », ni « Jets en un clic », ni « Derniers jets ».
    assert page.locator('.attack-panel, .target input, .one-click, .other-attack, .tell-gm').count() == 0
    for gone in ('Derniers jets', 'Jet d’attaque', 'Jets en un clic', 'Décrire mon action au MJ', 'Autre jet d’attaque'):
        assert page.get_by_text(gone).count() == 0, gone
    assert page.get_by_role('heading', name='Initiative', exact=True).count() == 0
    assert page.get_by_role('textbox', name='Que fais-tu ?').get_attribute('placeholder').startswith('Autre chose ?')  # le champ du bas sert à « autre chose »
    # L'économie du tour tient sur une ligne, « Fin du tour » discret à côté.
    line = mine.locator('.turn-economy.compact')
    assert line.bounding_box()['height'] < 70
    centres = line.evaluate("node => [...node.querySelectorAll('.resource, .move-left, .end-turn')].map(n => { const r = n.getBoundingClientRect(); return Math.round(r.top + r.height / 2); })")
    assert len(centres) == 5 and max(centres) - min(centres) <= 6, centres  # Action, Bonus, Réaction, mètres, Fin du tour : une ligne
    for name in ('Action disponible', 'Action bonus disponible', 'Réaction disponible'):
        assert line.get_by_role('button', name=name, exact=True).is_visible()
    assert line.get_by_text('6 m').is_visible()  # mètres restants
    assert line.get_by_role('button', name='Fin du tour').is_visible()
    table.shot('lot2-mon-tour')
    mine.get_by_role('button', name='Attaquer Gobelin').click()
    wait(page, resolved, 3)  # un coup d'œil sans rien appliquer, le jet, puis les dégâts, sans autre toucher
    assert resolved[0]['apply'] is False and resolved[0]['action']['target'] == GOBLIN['id'] and resolved[0]['range'] == {'item': 'equipment/longsword'}
    assert resolved[1]['dice'] == 'server' and resolved[1]['action']['rollers'][0]['modifier'] == 5
    assert resolved[2]['action']['kind'] == 'damage' and resolved[2]['attack'] == HIT and resolved[2]['dice'] == 'server'
    result = page.get_by_role('region', name='Résultat de l’attaque')
    result.get_by_text('Touché').wait_for()
    assert result.locator('[data-field="total"]').inner_text() == '19' and result.locator('.roll-sum').inner_text().replace('\n', ' ') == '14 +5 = 19'
    result.get_by_text('Dégâts infligés :').wait_for()
    assert result.locator('[data-field="damage"]').inner_text() == '9'
    assert result.locator('.roll-sum').evaluate('n => parseFloat(getComputedStyle(n).fontSize)') >= 32  # « en grand »
    table.shot('lot2-apres-attaquer')
    assert page.evaluate('document.documentElement.scrollWidth') <= 390, overflow(page)
    assert not table.errors, table.errors
    page.close()


def test_real_dice_make_the_button_tap_my_result_then_the_damage_is_typed(server, browser):
    """Critère 2, vrais dés : « Taper mon résultat », « Tape ton résultat », puis le total des dégâts tapé ; rien n'est lancé sans moi."""
    page, table, resolved = arrive(browser, server, mode='manual')
    go(page, server)
    mine = card(page)
    mine.get_by_role('button', name='Taper mon résultat').wait_for()
    assert mine.get_by_role('button', name=re.compile('^Attaquer')).count() == 0
    mine.get_by_role('button', name='Taper mon résultat').click()
    wait(page, resolved)
    assert resolved[0]['apply'] is False and resolved[0]['dice'] == 'manual' and len(resolved) == 1
    result = page.get_by_role('region', name='Résultat de l’attaque')
    result.get_by_text('Tape ton résultat', exact=False).wait_for()
    result.get_by_label('Votre d20').fill('14')
    table.shot('lot2-taper-mon-resultat')
    result.get_by_role('button', name='Valider').click()
    wait(page, resolved, 2)
    assert resolved[1]['rolls'] == [{'id': ATTACK, 'dice': [14]}] and resolved[1]['dice'] == 'manual'
    result.get_by_text('Touché').wait_for()
    result.get_by_role('button', name='Dégâts 1d8').click()  # aux vrais dés, le joueur lance lui-même
    wait(page, resolved, 3)
    result.get_by_label('Total de vos dés').fill('6')
    result.get_by_role('button', name='Valider').click()
    wait(page, resolved, 4)
    assert resolved[3]['rolls'] == [{'id': DAMAGE, 'total': 6}] and resolved[3]['attack'] == HIT
    result.locator('[data-field="damage"]').get_by_text('9').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_a_target_out_of_range_is_greyed_and_a_touch_offers_to_ask_the_gm(server, browser):
    """Critère 1 : distance de chaque ennemi visible ; hors de portée = grisé, un toucher propose « Demander au MJ » (Ranges.tsx)."""
    page, table, resolved = arrive(browser, server)
    asked = []
    band = {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_meters': 6, 'distance_cells': 4,
            'normal_meters': 1.5, 'long_meters': None}
    page.route('**/ranges', lambda route: (asked.append(route.request.post_data_json['source']),
                                           route.fulfill(status=200, content_type='application/json', body=json.dumps({'approximate': False, 'targets': [band]})))[1])
    page.route('**/range-requests**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': []})))
    go(page, server)
    mine = card(page)
    far = mine.get_by_role('radio', name=re.compile('Gobelin'))
    mine.locator('.target.out-of-range', has_text='Gobelin').wait_for()  # grisé dès l'arrivée, avec sa distance
    assert '6 m (4 cases) · hors de portée (1,5 m)' in far.inner_text().replace('\n', ' ')
    assert asked[0] == {'item': 'equipment/longsword'}
    far.click()
    mine.get_by_role('button', name='Demander au MJ').wait_for()
    assert mine.get_by_role('button', name='Attaquer Gobelin').is_disabled()
    table.shot('lot2-hors-de-portee')
    assert not table.errors, table.errors
    page.close()


def test_other_shows_the_spells_and_their_slots_and_an_area_spell_opens_its_template_at_once(server, browser):
    """Critère 5 : « Autre… » montre les sorts avec leurs emplacements restants ; un sort de zone ouvre directement le gabarit."""
    page, table, resolved = arrive(browser, server)
    templates = []

    def template(route):
        templates.append(route.request.post_data_json['spell'])
        area = {'shape': 'sphere', 'size_feet': 20} if templates[-1] == 'spell/fire-bolt' else None
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'spell': templates[-1], 'available': True, 'area': area,
                                                                                    'range': {'kind': 'feet', 'feet': 120}}))
    page.route('**/zones/template', template)
    page.route('**/zones/catalog**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'available': True, 'shapes': {'sphere': {'geometry': 'circle', 'label': 'Sphère'}}, 'grid': {'snap': True, 'distance_per_cell': 5, 'unit': 'ft'}})))
    go(page, server)
    mine = card(page)
    assert mine.get_by_role('group', name='Sorts').count() == 0  # repliés tant qu'on ne touche pas « Autre… »
    mine.get_by_role('button', name='Autre…').click()
    mine.get_by_text('Niv. 1 : 2 / 3').wait_for()
    mine.get_by_role('group', name='Sorts').get_by_role('button', name=re.compile('fire.?bolt', re.I)).click()
    page.get_by_role('dialog', name='Placer une zone').wait_for()
    assert set(templates) == {'spell/fire-bolt'}  # la carte sonde le sort, puis le gabarit relit son propre modèle
    table.shot('lot2-sort-de-zone')
    assert not table.errors, table.errors
    page.close()


def test_a_spell_that_is_not_an_area_becomes_the_attack_with_its_own_range(server, browser):
    page, table, resolved = arrive(browser, server)
    page.route('**/zones/template', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'spell': 'spell/fire-bolt', 'available': True, 'area': None})))
    go(page, server)
    mine = card(page)
    mine.get_by_role('button', name='Autre…').click()
    mine.get_by_role('group', name='Sorts').get_by_role('button', name=re.compile('fire.?bolt', re.I)).click()
    mine.get_by_role('button', name='Attaquer Gobelin').click()
    wait(page, resolved)
    assert resolved[0]['range'] == {'spell': 'spell/fire-bolt'} and resolved[0]['action']['rollers'][0]['modifier'] == 5
    assert not table.errors, table.errors
    page.close()


def test_a_damage_request_that_fails_after_a_hit_can_be_sent_again(server, browser):
    """Revue : dés de la table, si la requête des dégâts échoue après « Touché », le bouton « Dégâts » revient."""
    page, table, resolved = arrive(browser, server)
    failed = []

    def resolve(route):
        body = route.request.post_data_json
        if body['action']['kind'] == 'damage' and not failed:
            failed.append(body)
            return route.fulfill(status=500, content_type='application/json', body=json.dumps({'error': 'boom'}))
        return route.fallback()
    page.route('**/resolve', resolve)
    go(page, server)
    mine = card(page)
    mine.get_by_role('button', name='Attaquer Gobelin').click()
    result = page.get_by_role('region', name='Résultat de l’attaque')
    result.get_by_text('Touché').wait_for()
    result.get_by_role('button', name=re.compile('^Dégâts')).click()
    result.get_by_text('Dégâts infligés :').wait_for()
    assert result.locator('[data-field="damage"]').inner_text() == '9'
    page.close()


def test_a_spell_without_spell_attack_does_not_throw_the_weapon(server, browser):
    """Revue : un sort sans jet d'attaque sur la fiche désactive « Attaquer » au lieu de lancer l'épée."""
    page, table, resolved = arrive(browser, server, options={**OPTIONS, 'attacks': [LONGSWORD]})
    page.route('**/zones/template', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps(
        {'spell': 'spell/fire-bolt', 'available': True, 'area': None})))
    band = {'target': GOBLIN['id'], 'band': 'out_of_range', 'disadvantage': False, 'distance_meters': 6, 'distance_cells': 4,
            'normal_meters': 1.5, 'long_meters': None}
    page.route('**/ranges', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'approximate': False, 'targets': [band]})))
    page.route('**/range-requests**', lambda route: route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': []})))
    go(page, server)
    mine = card(page)
    mine.get_by_role('button', name='Autre…').click()
    mine.get_by_role('group', name='Sorts').get_by_role('button', name=re.compile('fire.?bolt', re.I)).click()
    mine.get_by_text('Ce sort ne demande pas de jet d’attaque').wait_for()
    assert mine.get_by_role('button', name='Attaquer Gobelin').is_disabled()
    # Rien de l'épée ne reste : ni sa portée ni la demande d'exception.
    assert mine.get_by_role('button', name='Demander au MJ').count() == 0
    assert 'Portée 1,5 m' not in mine.inner_text()
    assert resolved == []
    page.close()


def test_concentration_is_a_pill_in_the_turn_card_only_when_active(server, browser):
    for active in (False, True):
        snapshot = state('combat', combat=COMBAT)
        if active:
            snapshot['tokens'] = [{**HERO_TOKEN, 'rules': {'conditions': [], 'hit_points': None, 'usages': {}, 'concentrating_on': 'spell/bless'}}, GOBLIN]
        page, table, resolved = arrive(browser, server, snapshot=snapshot)
        go(page, server)
        mine = card(page)
        mine.wait_for()
        assert mine.locator('.concentration-pill').count() == int(active)
        if active:
            assert 'bless' in mine.locator('.concentration-pill').inner_text()
        assert not table.errors, table.errors
        page.close()


def test_the_initiative_is_a_row_of_hexagons_on_top_and_a_touch_gives_the_detail(server, browser):
    """Critère 5 : rangée d'hexagones en haut, « toucher = détail » ; plus de bloc « Initiative » en bas."""
    page, table, resolved = arrive(browser, server)
    go(page, server)
    row = page.get_by_role('region', name='Ordre d’initiative')
    hexes = row.get_by_role('button')
    assert hexes.count() == len(COMBAT['order'])
    assert row.bounding_box()['y'] < card(page).bounding_box()['y'] and row.bounding_box()['height'] < 140  # au-dessus de la carte, sur une rangée
    hexes.nth(1).click()
    row.get_by_role('status').get_by_text('Gobelin').wait_for()
    assert 'initiative 12' in row.get_by_role('status').inner_text()
    assert page.locator('ol.initiative:not(.initiative-list)').count() == 0
    table.shot('lot2-hexagones')
    assert not table.errors, table.errors
    page.close()


# ─── Combat : pas mon tour ────────────────────────────────────────────────────

def test_outside_my_turn_the_card_says_who_plays_when_mine_comes_my_states_and_my_reaction(server, browser):
    """Critère 4 : qui joue, dans combien de tours vient le sien, ses PV, ses états, sa réaction encore disponible."""
    combat = {**COMBAT, 'active_token_id': GOBLIN['id'], 'spent': {HERO_TOKEN['id']: ['action', 'bonus']}}
    snapshot = state('combat', combat=combat)
    snapshot['tokens'] = [{**HERO_TOKEN, 'rules': {'conditions': [{'id': 'condition/prone'}], 'hit_points': None, 'usages': {}, 'concentrating_on': None}}, GOBLIN]
    page, table, resolved = arrive(browser, server, snapshot=snapshot)
    go(page, server)
    waiting = page.get_by_role('region', name='Combat')
    waiting.get_by_role('heading', name='Au tour de Gobelin').wait_for()
    waiting.get_by_text('toi : dans 1 tour').wait_for()
    assert waiting.get_by_text('9 / 24 PV').is_visible()
    assert waiting.get_by_role('list', name='États de Lyra').is_visible()
    waiting.get_by_text('Réaction disponible', exact=True).wait_for()
    assert waiting.get_by_role('button', name='Action utilisée').is_disabled() and waiting.get_by_role('button', name='Réaction disponible').is_enabled()
    assert page.get_by_role('button', name=re.compile('^Attaquer|Taper mon résultat|Fin du tour')).count() == 0
    table.shot('lot2-pas-mon-tour')
    assert not table.errors, table.errors
    page.close()


# ─── ☰ Ma fiche et mes jets ───────────────────────────────────────────────────

def fiche(page, server):
    go(page, server)
    open_entry(page, 'Ma fiche')
    panel = page.get_by_role('region', name='Lancer un jet')
    panel.get_by_role('button', name=re.compile('Perception')).wait_for()
    return panel


def test_one_line_is_one_roll_trained_skills_first_and_the_rest_folded(server, browser):
    """Critère 7 : une ligne = un jet ; compétences maîtrisées en tête, les autres sous « Toutes les compétences » ; un toucher lance."""
    page, table, resolved = arrive(browser, server, snapshot=state('narration'))
    panel = fiche(page, server)
    lines = panel.locator('ul.roll-lines').first.get_by_role('button')
    assert [b.inner_text().split('\n')[0] for b in lines.all()][:2] == ['Perception SAG', 'Athlétisme FOR']
    assert panel.locator('details', has_text='Toutes les compétences').get_attribute('open') is None
    assert panel.get_by_text('Toutes les compétences (4)').is_visible()
    panel.get_by_text('Toutes les compétences (4)').click()
    assert panel.get_by_role('button', name=re.compile('Discrétion')).is_visible() and panel.get_by_role('button', name=re.compile('Arcanes')).is_visible()
    assert panel.get_by_role('list', name='Caractéristiques').get_by_role('button').count() == 6
    panel.get_by_role('button', name=re.compile('Athlétisme')).click()
    wait(page, resolved, 2)  # un coup d'œil, puis le jet : un seul toucher
    assert resolved[1]['dice'] == 'server' and resolved[1]['action']['skill'] == 'athletics'
    panel.locator('[data-field="total"]').get_by_text('15').wait_for()
    table.shot('lot2-fiche')
    assert page.evaluate('document.documentElement.scrollWidth') <= 390, overflow(page)
    assert not table.errors, table.errors
    page.close()


def test_advantage_keeps_the_best_of_two_d20_then_the_selector_goes_back_to_normal(server, browser):
    """Critère 7 : Perception avec Avantage = deux d20, le plus haut gardé ; le sélecteur revient à Normal."""
    page, table, resolved = arrive(browser, server, snapshot=state('narration'))
    panel = fiche(page, server)
    modes = panel.get_by_role('group', name='Mode du prochain jet')
    assert modes.get_by_role('button', name='Normal', exact=True).get_attribute('aria-pressed') == 'true'
    modes.get_by_role('button', name='Avantage', exact=True).click()
    assert modes.get_by_role('button', name='Avantage', exact=True).get_attribute('aria-pressed') == 'true'
    panel.get_by_role('button', name=re.compile('Perception')).click()
    wait(page, resolved, 2)
    assert resolved[1]['action']['rollers'][0]['roll_mode'] == 'advantage' and resolved[1]['action']['skill'] == 'perception'
    result = panel.locator('.roll-result')
    result.locator('[data-field="total"]').get_by_text('17').wait_for()
    assert result.locator('[data-field="die"]').inner_text() == '14' and '14 · 7' in result.inner_text()  # deux d20, le plus haut gardé
    assert modes.get_by_role('button', name='Normal', exact=True).get_attribute('aria-pressed') == 'true'  # de retour à Normal
    assert modes.get_by_role('button', name='Avantage', exact=True).get_attribute('aria-pressed') == 'false'
    table.shot('lot2-avantage')
    # Le jet suivant repart à Normal.
    panel.get_by_role('button', name=re.compile('Athlétisme')).click()
    wait(page, resolved, 4)
    assert resolved[3]['action']['rollers'][0].get('roll_mode', 'normal') == 'normal'
    assert not table.errors, table.errors
    page.close()


def test_real_dice_open_tape_ton_resultat_on_the_line(server, browser):
    """Critère 7, vrais dés : la ligne ouvre « Tape ton résultat » ; deux champs avec un avantage choisi d'avance."""
    page, table, resolved = arrive(browser, server, mode='manual', snapshot=state('narration'))
    panel = fiche(page, server)
    panel.get_by_role('group', name='Mode du prochain jet').get_by_role('button', name='Avantage', exact=True).click()
    panel.get_by_role('button', name=re.compile('Perception')).click()
    wait(page, resolved)
    panel.get_by_text('Tape ton résultat', exact=False).wait_for()
    assert len(resolved) == 1 and resolved[0]['apply'] is False
    panel.get_by_label('Premier d20').fill('14')
    panel.get_by_label('Second d20').fill('7')
    panel.get_by_role('button', name='Valider').click()
    wait(page, resolved, 2)
    assert resolved[1]['rolls'] == [{'id': ROLL, 'dice': [14, 7]}] and resolved[1]['action']['rollers'][0]['roll_mode'] == 'advantage'
    panel.locator('[data-field="total"]').get_by_text('17').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_states_slots_resources_hit_dice_and_initiative_are_folded_at_the_bottom_of_the_sheet(server, browser):
    """Critère 8 : une section repliée en bas de « Ma fiche »."""
    page, table, resolved = arrive(browser, server, snapshot=state('narration'))
    fiche(page, server)
    more = page.locator('details.sheet-more')
    assert more.get_attribute('open') is None
    assert more.evaluate('n => n.getBoundingClientRect().top') > page.get_by_role('region', name='Lancer un jet').evaluate('n => n.getBoundingClientRect().top')
    for text in ('Emplacements de sorts', 'Dés de vie', 'Aucun état.'):
        assert not more.get_by_text(text).first.is_visible(), text  # repliés : rien n'est affiché
    more.get_by_text('États · Ressources · Initiative').click()
    for text in ('Emplacements de sorts', 'Niv. 1 : 2 / 3', 'Dés de vie', 'd8 : 3', 'Initiative', 'Aucun état.'):
        more.get_by_text(text).first.wait_for()
    assert more.get_by_role('region', name='Poser un état').is_visible() or more.get_by_text('Poser un état').first.is_visible()
    assert not table.errors, table.errors
    page.close()


def test_class_resources_are_named_in_french_and_an_unknown_one_stays_readable(server, browser, monkeypatch):
    """YVE-568, critère 3 : « Second souffle : 1 » et non « second wind » ; une clé inconnue garde le repli lisible."""
    from tests.test_modes_browser import PARTY
    monkeypatch.setitem(PARTY['characters'][0]['detail'], 'class_resources', {
        'class/fighter/second_wind': 1, 'class/fighter/action_surge': 0, 'class/warlock/mystic_arcanum_6': 1, 'class/mage/new-trick': 2})
    page, table, resolved = arrive(browser, server, snapshot=state('narration'))
    fiche(page, server)
    more = page.locator('details.sheet-more')
    more.get_by_text('États · Ressources · Initiative').click()
    chips = more.get_by_role('heading', name='Ressources').locator('xpath=following-sibling::ul[1]/li')
    assert [c.inner_text() for c in chips.all()] == ['Second souffle : 1', 'Fougue : 0', 'Arcanum mystique (niveau 6) : 1', 'new trick : 2']
    assert 'second wind' not in more.inner_text()
    assert not table.errors, table.errors
    page.close()


def test_a_secret_request_sends_the_roll_to_the_gm_and_the_player_never_sees_the_result(server, browser):
    """Critère 9 : jet secret décidé par le MJ ; le joueur voit « Jet secret envoyé au MJ », jamais le résultat (jdr-revue-fuites)."""
    page, table, resolved = arrive(browser, server, snapshot=state('narration'))
    replies = []
    listing(page, [request(secret=True)])
    answers(page, replies, {'secret': True})
    go(page, server)
    open_entry(page, 'Ma fiche')
    panel = page.get_by_role('region', name='Lancer un jet')
    panel.get_by_role('status').filter(has_text='Jet secret').wait_for()
    panel.locator('.roll-line.requested').click()
    wait(page, replies)
    panel.get_by_text('Jet secret envoyé au MJ : lui seul voit le résultat.').wait_for()
    assert panel.locator('.roll-result, [data-field="total"], .roll-sum').count() == 0
    assert 'total' not in json.dumps(replies[0][1])
    assert not table.errors, table.errors
    page.close()
