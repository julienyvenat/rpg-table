"""Parcours navigateur, Fournisseurs d'IA en production lots 4 et 5 (FIP-18, FIP-19, FIP-21, FIP-22) contre la table
scriptée de test_modes_browser : à 390 px, le joueur voit quel fournisseur fait tourner le MJ IA, avec la clé de qui et
à qui partent les échanges ; la relève est annoncée dans le récit, sans montant ; sans relève, l'hôte reprend la main,
sans erreur technique. Le serveur est couvert par test_provider_relief.py."""
import json

import pytest

from tests.test_modes_browser import ALICE, SESSION, Table, back_to_story, browser, open_entry, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

MARC = {'mode': 'claude_api', 'model': 'claude-sonnet-5-5', 'model_name': 'Claude Sonnet 5.5', 'member': 'marc',
        'user_id': 'user/marc', 'recipient': 'anthropic', 'accepted': True}


def test_player_sees_the_provider_then_the_announced_relief_then_the_host(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=False,
                  ai_control={'suspended': False, 'controller': 'ai'}, ai_provider=MARC, ai_provider_chosen=MARC)
    page.route('**/api/v1/sessions/*/console**', lambda route: route.fulfill(status=403, content_type='application/json', body='{}'))
    page.route('**/api/v1/sessions/*/actions**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                          body=json.dumps({'items': [], 'total': 0, 'limit': 200, 'offset': 0})))
    page.goto(f'{server}/sessions/{SESSION}')
    line = page.locator('.ai-provider')
    open_entry(page, 'À propos de cette partie')  # YVE-552 : la ligne du fournisseur est dans ☰ À propos ; l'annonce reste dans le récit
    line.filter(has_text='MJ IA : Claude Sonnet 5.5, clé de marc').wait_for()
    assert 'Les échanges de la partie sont envoyés à Anthropic.' in line.inner_text()
    # FIP-18 : la relève annoncée à tous dans le récit ; la ligne suit le nouveau fournisseur.
    table.push('ai.provider_relief', {'outcome': 'key', 'member': 'lea', 'mode': 'openrouter',
                                      'model': 'anthropic/claude-haiku-5.5', 'model_name': 'Claude Haiku 5.5 (OpenRouter)',
                                      'recipient': 'openrouter'}, 6)
    line.filter(has_text='MJ IA : Claude Haiku 5.5 (OpenRouter), clé de lea').wait_for()
    assert 'envoyés à OpenRouter' in line.inner_text()
    back_to_story(page)
    page.get_by_text('Le MJ IA continue avec la clé de lea.').wait_for()
    body = page.locator('body').inner_text()
    assert '$' not in body and '€' not in body  # FIP-23 : aucun montant
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('fournisseurs-releve-390')
    # FIP-19 : plus de relève ; l'hôte reprend la main, aucune erreur technique.
    table.push('ai.provider_relief', {'outcome': 'human'}, 7)
    table.push('console.taken_over', {'suspended': True, 'controller': 'human'}, 8)
    page.get_by_text('Le MJ IA s’arrête : l’hôte reprend la main.').wait_for()
    page.get_by_text('L’hôte mène la partie : vos actions lui sont adressées.').wait_for()
    open_entry(page, 'À propos de cette partie')
    line.wait_for(state='detached')
    assert page.get_by_text('Le MJ IA est indisponible').count() == 0
    # L'hôte relance le MJ IA interne : gm-agents repart du fournisseur choisi au hub, l'écran aussi.
    table.push('console.resumed', {'suspended': False, 'controller': 'ai'}, 9)
    line.filter(has_text='MJ IA : Claude Sonnet 5.5, clé de marc').wait_for()
    assert not table.errors, table.errors
    page.close()
