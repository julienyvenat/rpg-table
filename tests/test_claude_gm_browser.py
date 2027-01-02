"""Parcours navigateur « Claude comme MJ IA » (YVE-71, CM-12 à CM-14) contre la table scriptée de test_modes_browser :
l'hôte confie la partie au Claude d'un MJ, suit « réfléchit / ne répond plus » et retire une narration ; le joueur à
390 px est informé, voit « Le MJ réfléchit… » puis une narration de PNJ retirée. Le serveur est couvert par
test_claude_gm.py et test_claude_gm_gateway_real.py."""
import json

import pytest

from tests.test_console_browser import Console, JOURNAL, console_state, host
from tests.test_modes_browser import back_to_table, open_tool, ALICE, GM, SESSION, Table, back_to_story, browser, open_entry, server, state, touch_targets_ok  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

NARRATION = {'id': 'activity/00000000-0000-4000-8000-0000000000b1', 'at': '2026-11-28T20:05:00Z', 'actor': 'ai', 'kind': 'turn',
             'type': 'narration.published', 'summary': 'Narration de Claude (Le gardien) : Le coupable est…', 'hidden': False,
             'undone': False, 'undoable': True, 'undo_target': 'narration/00000000-0000-4000-8000-0000000000b1'}
CLAUDE = {'suspended': False, 'controller': 'ai', 'driver': 'claude', 'operator': GM}


def test_host_hands_the_game_to_claude_and_follows_it(server, browser, monkeypatch):
    import tests.test_console_browser as scripted
    monkeypatch.setattr(scripted, 'JOURNAL', [NARRATION, *JOURNAL])
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = host(page)
    console = Console(page, console_state())
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_text('MJ IA actif').wait_for()
    commands = root.get_by_label('Commandes')
    commands.get_by_label('MJ IA qui mène').select_option(label='Claude de vous (hôte)')
    commands.get_by_role('button', name='Confier la partie').click()
    assert console.last(page, '/ai/driver')[2] | {'operation_id': None} == {'operation_id': None, 'driver': 'claude', 'operator': GM}
    console.value = console_state(driver='claude', claude={'operator_sub': GM, 'since': '2026-11-28T20:00:00Z'})
    table.push('console.driver', CLAUDE, 6)
    root.get_by_text('Claude de vous (hôte) attend la table').wait_for()
    root.get_by_text('Claude (connecteur du membre)').wait_for()
    # CM-14 : l'hôte voit lui aussi que Claude travaille.
    table.push('ai.status', {'thinking': True, 'unresponsive': False}, 7)
    root.get_by_text('Claude de vous (hôte) réfléchit').wait_for()
    back_to_table(page)
    page.get_by_text('Le MJ réfléchit…').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')
    # CM-15 : Claude se tait en plein tour → alerte à l'hôte, qui garde la main sur la suite.
    table.push('ai.status', {'thinking': True, 'unresponsive': True}, 8)
    root.get_by_role('alert').filter(has_text='Claude ne répond plus').wait_for()
    # CM-13 : retirer une narration de Claude depuis le journal (confirmée).
    journal = root.get_by_label('Journal du MJ IA')
    journal.get_by_text('Narration de Claude (Le gardien)').wait_for()
    journal.locator('li', has_text='Narration de Claude').get_by_role('button', name='Annuler').click()
    assert console.last(page, '/undo')[2]['entry_id'] == NARRATION['undo_target']
    # Retour au MJ IA interne : un choix de la même liste.
    commands.get_by_label('MJ IA qui mène').select_option(label='MJ IA interne')
    commands.get_by_role('button', name='Confier la partie').click()
    assert console.last(page, '/ai/driver')[2]['driver'] == 'internal'
    table.shot('claude-host-console')
    assert not table.errors, table.errors
    page.close()


def test_player_is_informed_sees_the_gm_thinking_and_a_retracted_line_disappears(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=False, ai_control=CLAUDE | {'thinking': False})
    page.route('**/api/v1/sessions/*/console**', lambda route: route.fulfill(status=403, content_type='application/json', body='{}'))
    page.route('**/api/v1/sessions/*/actions**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                          body=json.dumps({'items': [], 'total': 0, 'limit': 200, 'offset': 0})))
    page.goto(f'{server}/sessions/{SESSION}')
    # Décision du 25/11 : les joueurs sont informés qu'un Claude mène, sans demande d'accord.
    open_entry(page, 'À propos de cette partie')  # YVE-552 : l'information est dans ☰ À propos de cette partie
    page.get_by_text('Le MJ de cette partie est le Claude d’un MJ de la table').wait_for()
    back_to_story(page)
    assert page.locator('.ai-thinking').count() == 0
    table.push('ai.status', {'thinking': True, 'unresponsive': False}, 6)
    page.get_by_text('Le MJ réfléchit…').wait_for()
    table.push('narration.published', {'text': 'Le coupable est le meunier.', 'by': 'claude', 'speaker': 'Le gardien', 'lang': 'fr'}, 7)
    table.push('ai.status', {'thinking': False, 'unresponsive': False}, 8)
    page.locator('.ai-thinking').wait_for(state='detached')
    page.get_by_text('Le gardien').first.wait_for()
    page.get_by_text('Le coupable est le meunier.').first.wait_for()
    assert page.locator('.notice').count() == 0
    page.wait_for_timeout(1500)  # la boîte de dialogue finit d'écrire la réplique
    table.shot('claude-player-390')
    table.push('narration.retracted', {'event_id': 'event-7'}, 9)
    page.get_by_text('Le coupable est le meunier.').first.wait_for(state='detached')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.push('ai.status', {'thinking': True, 'unresponsive': True}, 10)
    page.get_by_text('Le MJ ne répond plus. L’hôte est prévenu : la partie continue.').wait_for()
    assert not table.errors, table.errors
    page.close()


CAROL = 'user/carol'
PARTICIPANTS = [{'subject': GM, 'role': 'gm', 'character_ref': None}, {'subject': CAROL, 'role': 'gm', 'character_ref': None},
                {'subject': ALICE, 'role': 'player', 'character_ref': 'characters:character/hero'},
                {'subject': 'user/bob', 'role': 'player', 'character_ref': 'characters:character/bram'}]


def test_host_names_an_assistant_and_follows_an_automatic_relief(server, browser):
    """YVE-72 (CM-19, CM-21) : l'hôte nomme le Claude d'un autre MJ assistant ; une relève automatique annoncée s'affiche
    avec son heure d'application, annulable."""
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    host(page, participants=PARTICIPANTS, ai_control=CLAUDE)
    value = console_state(driver='claude', claude={'operator_sub': GM, 'since': '2026-11-30T20:00:00Z'}, assistants=[])
    console = Console(page, value)
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    assistants = root.get_by_role('group', name='MJ assistants (Claude)')
    assistants.get_by_label('Claude de MJ 2').click()  # case contrôlée : l'état vient du serveur scripté
    assert console.last(page, '/ai/assistants')[2]['assistants'] == [CAROL]
    assert assistants.get_by_label('Claude de vous (hôte)').count() == 0  # le principal n'est jamais assistant
    console.value = value | {'relief': {'order': [{'kind': 'claude', 'subject': CAROL}, {'kind': 'ai', 'subject': None}],
        'pending': {'to': {'kind': 'claude', 'subject': CAROL}, 'announced_by': 'service/table', 'chosen': False,
                    'announced_at': '2026-11-30T20:10:00Z', 'auto': True, 'apply_at': 1_900_000_000}}}
    root.get_by_role('button', name='Actualiser l’état').click()
    relief = root.get_by_label('Relève des MJ')
    relief.get_by_text('Changement de MJ annoncé (le MJ actif ne répond plus)').wait_for()
    relief.get_by_text('sauf si vous l’annulez').wait_for()
    relief.get_by_role('button', name='Annuler la relève').click()
    assert console.last(page, '/relief/decision')[2]['decision'] == 'cancel'
    page.close()


def test_player_sees_the_change_of_gm_until_the_new_gm_speaks(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=False, ai_control=CLAUDE | {'handover': 'claude'})
    page.route('**/api/v1/sessions/*/console**', lambda route: route.fulfill(status=403, content_type='application/json', body='{}'))
    page.route('**/api/v1/sessions/*/actions**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                          body=json.dumps({'items': [], 'total': 0, 'limit': 200, 'offset': 0})))
    page.goto(f'{server}/sessions/{SESSION}')
    # Arrivé pendant l'annonce : il la voit aussi.
    page.get_by_text('Changement de MJ : le Claude d’un autre MJ va reprendre la partie.').wait_for()
    table.push('ai.handover', {'phase': 'cancelled', 'to': None}, 6)
    page.locator('.handover').wait_for(state='detached')
    table.push('ai.handover', {'phase': 'announced', 'to': 'ai'}, 7)
    page.get_by_text('Changement de MJ : le MJ IA de la plateforme va reprendre la partie.').wait_for()
    table.push('console.driver', {'suspended': False, 'controller': 'ai'}, 8)
    table.push('ai.handover', {'phase': 'applied', 'to': 'ai'}, 9)
    page.get_by_text('Changement de MJ : le MJ IA de la plateforme reprend la partie là où elle en était.').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('claude-handover-390')
    table.push('narration.published', {'text': 'La brume se lève sur le phare.', 'lang': 'fr'}, 10)
    page.locator('.handover').wait_for(state='detached')
    assert not table.errors, table.errors
    page.close()
