"""Parcours navigateur de l'écran du butin (CDC Butin, lot 1) contre la table scriptée de test_modes_browser.

Joueur (téléphone 390 px) : le butin s'affiche, un objet inconnu par sa seule description, « Je le veux », parts
égales, « J'ai fini », puis le résultat avec les dés du conflit. MJ : ouvrir un butin de la campagne, attribuer un
objet à la main. Le serveur scripté envoie ce que la vraie table projette ; les tests de fuite sont dans test_loot.py.
"""
import json

import pytest

from tests.test_modes_browser import open_tool, ALICE, GM, HERO, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401

pytest.importorskip('playwright.sync_api')

BRAM = 'characters:character/bram'
SHARE = 'loot-share/00000000-0000-4000-8000-0000000000b1'
SWORD = 'party-item/00000000-0000-4000-8000-0000000000c1'
RING = 'party-item/00000000-0000-4000-8000-0000000000c2'


def share(status='open', minute=1, **extra):
    return {'share_id': SHARE, 'loot_id': 'loot/00000000-0000-4000-8000-0000000000d1', 'title': 'Gobelins du pont',
            'status': status, 'coins': {'gp': 45}, 'coin_mode': 'purse',
            'items': [{'item_id': SWORD, 'name': 'Épée longue', 'description': '', 'quantity': 1, 'weight_lb': 3,
                       'identified': True, 'assigned_to': None},
                      {'item_id': RING, 'name': 'Anneau étrange', 'description': 'Un anneau froid gravé de runes.',
                       'quantity': 1, 'weight_lb': 0, 'identified': False, 'assigned_to': None}],
            'claims': {}, 'ready': [], 'outcome': None, 'split': None, 'lang': 'fr',
            'created_at': '2026-12-12T20:00:00Z', 'updated_at': f'2026-12-12T20:{minute:02d}:00Z', 'shared_at': None} | extra


def listing(page, items):
    page.route('**/api/v1/sessions/*/loot-shares', lambda route: route.fulfill(status=200,
        content_type='application/json', body=json.dumps({'items': items, 'total': len(items)})))


def test_player_claims_chooses_equal_shares_and_sees_the_die(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state())
    listing(page, [share()])
    page.goto(f'{server}/sessions/{SESSION}')
    panel = page.get_by_role('region', name='Butin')
    ring = panel.locator('li', has_text='Anneau étrange')
    ring.get_by_text('Objet inconnu').wait_for()
    ring.get_by_text('Un anneau froid gravé de runes.').wait_for()
    ring.get_by_role('button', name='Je le veux').click()
    assert table.command('loot.claim')['payload'] == {'share_id': SHARE, 'item_id': RING, 'claimed': True}
    table.push('loot.updated', share(minute=2, claims={RING: [BRAM, HERO]}), 10)
    ring.get_by_text('Bram, vous · 🎲 Dé en cas de conflit').wait_for()
    ring.get_by_role('button', name='Je n’en veux plus').wait_for()
    panel.get_by_label('Parts égales').click()  # le choix du groupe s'affiche quand le serveur l'a pris
    assert table.command('loot.coins')['payload'] == {'share_id': SHARE, 'mode': 'split'}
    table.push('loot.updated', share(minute=3, claims={RING: [BRAM, HERO]}, coin_mode='split'), 11)
    page.wait_for_function("document.querySelector('.loot-coins input:checked')?.parentElement.textContent==='Parts égales'")
    panel.get_by_role('button', name='J’ai fini').click()
    assert table.command('loot.ready')['payload'] == {'share_id': SHARE, 'ready': True}
    assert touch_targets_ok(page, '.loot button, .loot-coins label')
    table.push('loot.updated', share('shared', 4, coin_mode='split', claims={RING: [BRAM, HERO]}, ready=[BRAM, HERO],
        outcome={SWORD: {'to': 'party', 'rounds': [], 'status': 'done'},
                 RING: {'to': BRAM, 'rounds': [[{'character_ref': BRAM, 'total': 15}, {'character_ref': HERO, 'total': 7}]],
                        'status': 'done'}},
        split={'gp': {'each': 22, 'to': [BRAM, HERO], 'paid': [BRAM, HERO]}}, shared_at='2026-12-12T20:04:00Z'), 12)
    result = panel.locator('article', has_text='Butin partagé')
    result.get_by_text('Anneau étrange → Bram').wait_for()
    result.get_by_text('🎲 Bram 15 · vous 7').wait_for()
    result.get_by_text('Épée longue → sac commun').wait_for()
    result.get_by_text('22 po chacun').wait_for()
    assert panel.get_by_role('button', name='Je le veux').count() == 0
    table.shot('player-loot')
    assert not table.errors, table.errors
    page.close()


def test_gm_opens_a_loot_and_assigns_by_hand(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [])
    opened = []

    def candidates(route):
        route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': [
            {'loot_id': 'loot/00000000-0000-4000-8000-0000000000d1', 'title': 'Gobelins du pont', 'status': 'prepared',
             'coins': {'gp': 45}, 'items': 2}]}))

    def create(route):
        opened.append(route.request.post_data_json)
        route.fulfill(status=200, content_type='application/json', body=json.dumps(share()))
    page.route('**/api/v1/sessions/*/loot-shares/candidates', candidates)
    page.route('**/api/v1/sessions/*/loot-shares', lambda route: create(route) if route.request.method == 'POST'
               else route.fulfill(status=200, content_type='application/json', body='{"items":[],"total":0}'))
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Butin')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Butin')
    panel.get_by_text('Ouvrir un butin').click()
    entry = panel.locator('li', has_text='Gobelins du pont')
    entry.get_by_text('préparé').wait_for()
    entry.get_by_role('button', name='Ouvrir un butin').click()
    panel.locator('article', has_text='Anneau étrange').wait_for()
    assert opened[0]['loot_id'] == 'loot/00000000-0000-4000-8000-0000000000d1' and opened[0]['lang'] == 'fr'
    ring = panel.locator('article li', has_text='Anneau étrange')
    ring.locator('select').select_option(label='Lyra')
    ring.get_by_role('button', name='Attribuer').click()
    assigned = table.command('loot.assign')['payload']
    assert (assigned['item_id'], assigned['to'], assigned['share_id']) == (RING, HERO, SHARE)
    panel.get_by_role('button', name='Partager maintenant').click()
    assert table.command('loot.resolve')['payload'] == {'share_id': SHARE}
    table.shot('gm-loot')
    assert not table.errors, table.errors
    page.close()
