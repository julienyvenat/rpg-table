"""Navigateur : tables aléatoires (lot 3, TA-5, TA-10, TA-11, TA-12). Les règles serveur (rôles, rpg-rules, journal) sont
couvertes par tests/test_random_tables.py ; ici, ce que voit et envoie le MJ sur un téléphone de 390 px, et la TV qui
montre un tirage avec son dé sans jamais demander les tables."""
import json

import pytest

from tests.test_gm_views_v12_browser import gm_state
from tests.test_modes_browser import open_tool, ALICE, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

TABLES = [{'id': 'codex:random-table/port-rumors', 'name': 'Rumeurs du port', 'category': 'rumor', 'origin': 'ai', 'status': 'corrected', 'rows': 2},
          {'id': 'rules:random_table/encounters-forest', 'name': 'Rencontres en forêt', 'category': 'encounter', 'origin': 'rules',
           'status': 'proposed', 'rows': 3},
          {'id': 'rules:random_table/empty', 'name': 'Table vide', 'category': 'other', 'origin': 'rules', 'status': 'proposed', 'rows': 0}]
ROWS = [{'id': 'wolves', 'label': '3 loups affamés'}, {'id': 'owlbear', 'label': 'Un ours-hibou'}]


def made(n, label, mode='roll', die=None, **extra):
    return {'id': f'draw/0000000{n}-0000-4000-8000-000000000000', 'table': 'rules:random_table/encounters-forest',
            'name': 'Rencontres en forêt', 'category': 'encounter', 'mode': mode, 'reroll_of': None,
            'result': {'row': 'x', 'label': label}, 'steps': [{'name': 'Rencontres en forêt', 'die': die, 'row': label, 'eligible': 2,
                                                                'filtered': 1}],
            'context': {'party': {'level': 3, 'size': 2}}, 'proposed': True, 'used': False, 'shown': False,
            'created_at': '2026-12-17T10:00:00Z'} | extra


class Panel:
    def __init__(self, page):
        self.posts, self.draws = [], []

        def answer(route):
            url = route.request.url.split('?')[0]
            if route.request.method == 'POST':
                body = route.request.post_data_json
                action = url.rsplit('/', 1)[1]
                self.posts.append((action, body))
                if action == 'draws':
                    if body.get('table') == 'rules:random_table/empty':
                        payload = {'draw': None, 'referral': {'reason': 'table_empty', 'table': body['table'], 'missing': None}}
                    else:
                        n = len(self.draws) + 1
                        draw = (made(n, 'Un ours-hibou', 'choice') if body.get('choose') else
                                made(n, '3 loups affamés', 'reroll', {'faces': 2, 'value': 1}) if body.get('reroll_of') else
                                made(n, 'Un ours-hibou', 'roll', {'faces': 2, 'value': 2}))
                        self.draws.append(draw)
                        payload = {'draw': draw, 'referral': None}
                else:
                    draw = next(d for d in self.draws if d['id'] == body['draw_id'])
                    draw['used' if action == 'use' else 'shown'] = True
                    payload = {'draw': draw}
            elif url.endswith('/rows'):
                payload = {'table': 'rules:random_table/encounters-forest', 'name': 'Rencontres en forêt', 'rows': ROWS}
            else:
                payload = {'tables': TABLES, 'party': {'level': 3, 'size': 2}, 'unavailable': [], 'draws': list(reversed(self.draws))}
            route.fulfill(status=200, content_type='application/json', body=json.dumps(payload))
        page.route('**/random-tables**', answer)


def test_gm_draws_rerolls_chooses_and_shows_from_a_390px_phone(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'gm', GM, gm_state())
    panel = Panel(page)
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Tables aléatoires')  # YVE-554 : ☰ Outils
    region = page.get_by_role('region', name='Tables aléatoires')
    region.get_by_text('Groupe niveau 3 · 2 personnages').wait_for()
    region.get_by_text('Privé MJ').wait_for()
    # Une table d'un clic : le résultat, le dé et la note « proposée » restent dans le panneau du MJ.
    region.get_by_role('button', name='Rencontres en forêt').click()
    region.locator('.random-result', has_text='Un ours-hibou').wait_for()
    region.get_by_text('Rencontres en forêt · tirage · d2 → 2').wait_for()
    assert panel.posts[0] == ('draws', panel.posts[0][1]) and panel.posts[0][1]['table'] == 'rules:random_table/encounters-forest'
    region.get_by_role('button', name='Relancer').click()
    region.locator('.random-result', has_text='3 loups affamés').wait_for()
    assert panel.posts[-1][1]['reroll_of'] == panel.draws[0]['id']
    region.get_by_role('button', name='Choisir une ligne').click()
    region.get_by_label('Choisir une ligne').select_option('owlbear')
    region.get_by_role('button', name='Prendre cette ligne').click()
    region.get_by_text('Rencontres en forêt · choix du MJ · ligne choisie').wait_for()
    assert panel.posts[-1][1] | {'operation_id': None} == {'operation_id': None, 'lang': 'fr', 'table': 'rules:random_table/encounters-forest',
                                                            'choose': 'owlbear'}
    region.get_by_role('button', name='Utiliser').click()
    region.get_by_role('button', name='Utilisé').wait_for()
    region.get_by_role('button', name='Montrer sur la télé').click()
    region.get_by_role('button', name='Montré sur la télé').wait_for()
    assert [p[0] for p in panel.posts[-2:]] == ['use', 'show']
    # Table vide : le MJ est prévenu, rien n'est tiré.
    region.get_by_role('button', name='Table vide').click()
    region.get_by_role('alert').get_by_text('Cette table est vide').wait_for()
    # Lisible à 390 px : rien ne déborde, cibles tactiles de 44 px.
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert touch_targets_ok(page, '.random-tables button, .random-tables select, .random-tables input')
    table.shot('random-tables-gm-390')
    assert not table.errors, table.errors
    page.close()


def test_the_tv_rolls_a_die_then_shows_the_draw_and_never_asks_for_the_tables(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    asked = []
    page.on('request', lambda request: asked.append(request.url) if '/random-tables' in request.url else None)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.wait_for_function('true')
    for _ in range(60):
        if table.socket:
            break
        page.wait_for_timeout(50)
    page.wait_for_timeout(300)
    table.push('random_table.shown', {'draw_id': 'draw/x', 'name': 'Rumeurs du port', 'category': 'rumor',
                                      'label': 'Le phare est hanté', 'count': None, 'die': {'faces': 6, 'value': 4}, 'lang': 'fr'}, 9)
    shown = page.locator('.tv-random-draw')
    shown.wait_for()
    assert 'rolling' in shown.get_attribute('class')  # le dé roule d'abord
    shown.get_by_text('Le phare est hanté').wait_for()
    assert shown.locator('.die').inner_text() == '4' and 'Rumeurs du port' in shown.inner_text()
    table.shot('random-tables-tv')
    assert not asked, asked
    assert not table.errors, table.errors
    page.close()


def test_a_player_phone_never_asks_for_the_tables(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    Table(page, 'player', ALICE, state())
    asked = []
    page.on('request', lambda request: asked.append(request.url) if '/random-tables' in request.url else None)
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    page.wait_for_timeout(500)
    assert not asked and page.locator('.random-tables').count() == 0
    page.close()
