"""CDC Messages d'erreur guidés, lot 1 (§13) : fournisseur coupé, attente, essai, relève, puis MJ humain, sans blocage.

Table scriptée de test_modes_browser ; le flux en direct porte les signaux de gm-agents (`agent.provider.*`) et la relève
annoncée (`ai.provider_relief`). Par rôle : le joueur et la TV voient le message seul (ME-4), dans l'univers puis clair
après le délai ; l'hôte (tout MJ humain de la campagne) voit aussi « Réessayer », « Passer à la relève » et « Reprendre
en MJ humain » (ME-5). Jamais de code, de trace ni de jargon (ME-3)."""
import pytest

from tests.test_console_browser import Console, console_state, host
from tests.test_guided_messages_browser import nothing_technical, scripted
from tests.test_modes_browser import ALICE, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

BUTTONS = ('Réessayer', 'Passer à la relève', 'Reprendre en MJ humain')
RELIEF = {'outcome': 'key', 'member': 'lea', 'mode': 'openrouter', 'model': 'anthropic/claude-haiku-5.5',
          'model_name': 'Claude Haiku 5.5', 'recipient': 'OpenRouter'}


def signal(table, kind, seq):
    table.push(kind, {'action_id': 'action/a1', 'turn_id': 't1', 'upstream_seq': seq, 'data': {}}, seq)


def no_buttons(page):
    for name in BUTTONS:
        assert page.get_by_role('button', name=name, exact=True).count() == 0, name


def test_player_follows_the_silent_gm_in_the_universe_then_clearly_without_buttons(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.clock.install()
    table = scripted(Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()

    table.push('action.running', {'action_id': 'action/a1'}, 4)
    signal(table, 'agent.provider.waiting', 5)
    waiting = page.locator('.guided[data-case="gm_waiting"]')
    waiting.get_by_text('Le narrateur reprend son souffle…').wait_for()
    assert waiting.get_attribute('role') == 'status'
    assert waiting.locator('p').evaluate('p => getComputedStyle(p).fontFamily').startswith('Spectral')  # ME-1
    signal(table, 'agent.provider.retrying', 6)
    page.locator('.guided[data-case="gm_retrying"]').get_by_text('Le narrateur cherche ses mots… encore un instant.').wait_for()
    table.push('ai.provider_relief', RELIEF, 7)
    page.locator('.guided[data-case="gm_relief"]').get_by_text('Une autre voix reprend le fil du récit.').wait_for()
    no_buttons(page)
    nothing_technical(page)
    # Le message dans l'univers ne cache pas un vrai problème : passé le délai, message clair (risque du CDC §11).
    page.clock.fast_forward(46_000)
    clear = page.locator('.guided[data-case="gm_silent"]')
    clear.get_by_text('Le MJ IA ne répond plus. L’hôte s’en occupe : ton message et la table sont gardés.').wait_for()
    assert clear.get_attribute('role') == 'alert'
    no_buttons(page)
    # Le récit reprend : plus aucun message.
    table.push('agent.narration', {'action_id': 'action/a1', 'data': {'text': 'La porte grince.'}}, 8)
    clear.wait_for(state='detached')
    assert page.locator('.guided[data-case^="gm_"]').count() == 0
    assert not table.errors, table.errors
    page.close()


def test_signals_every_few_seconds_do_not_delay_the_clear_message(server, browser):
    """gm-agents traverse sa chaîne (attente, essai, relève…) en signalant toutes les ~15 s : le délai court depuis le
    premier signal du tour, sinon le message clair et les boutons de l'hôte n'arriveraient qu'à la passation."""
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    page.clock.install()
    table = scripted(host(page))
    Console(page, console_state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    root = page.get_by_role('region', name='Alertes du MJ IA')  # YVE-554 : sur l'écran, sans ouvrir ☰ Outils

    table.push('action.running', {'action_id': 'action/a1'}, 4)
    signal(table, 'agent.provider.waiting', 5)
    root.locator('.guided[data-case="gm_waiting"]').wait_for()
    for seq, kind in ((6, 'agent.provider.retrying'), (7, 'agent.provider.waiting'), (8, 'agent.provider.retrying')):
        page.clock.fast_forward(15_000)
        signal(table, kind, seq)
    page.clock.fast_forward(2_000)
    guided = root.locator('.guided[data-case="gm_silent"]')
    guided.get_by_text('Le MJ IA ne répond plus. Choisis comment la partie continue.').wait_for()
    assert [b.text_content() for b in guided.get_by_role('button').all()] == list(BUTTONS)
    # Tour suivant : le délai repart de zéro.
    table.push('action.completed', {'action_id': 'action/a1'}, 9)
    table.push('action.running', {'action_id': 'action/a2'}, 10)
    table.push('agent.provider.waiting', {'action_id': 'action/a2', 'turn_id': 't2', 'upstream_seq': 11, 'data': {}}, 11)
    root.locator('.guided[data-case="gm_waiting"]').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_tv_shows_the_waiting_message_alone(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state(), gm_type='ai', agents_ready=True)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    table.push('action.running', {'action_id': 'action/a1'}, 4)
    signal(table, 'agent.provider.waiting', 5)
    page.locator('.tv-ai .guided[data-case="gm_waiting"]').get_by_text('Le narrateur reprend son souffle…').wait_for()
    no_buttons(page)
    nothing_technical(page)
    table.push('action.completed', {'action_id': 'action/a1'}, 6)
    page.locator('.guided[data-case="gm_waiting"]').wait_for(state='detached')
    page.close()


def test_host_gets_the_three_buttons_once_the_gm_stays_silent(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    page.clock.install()
    table = scripted(host(page))
    console = Console(page, console_state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    root = page.get_by_role('region', name='Alertes du MJ IA')  # YVE-554 : sur l'écran, sans ouvrir ☰ Outils

    table.push('action.running', {'action_id': 'action/a1'}, 4)
    signal(table, 'agent.provider.waiting', 5)
    # Petit souci passager : l'hôte le voit aussi, sans bouton tant que le MJ IA peut encore répondre.
    root.locator('.guided[data-case="gm_waiting"]').get_by_text('Le narrateur reprend son souffle…').wait_for()
    assert root.locator('.guided button').count() == 0
    page.clock.fast_forward(46_000)
    guided = root.locator('.guided[data-case="gm_silent"]')
    guided.get_by_text('Le MJ IA ne répond plus. Choisis comment la partie continue.').wait_for()
    assert [b.text_content() for b in guided.get_by_role('button').all()] == list(BUTTONS)
    nothing_technical(page)
    guided.get_by_role('button', name='Passer à la relève').click()
    console.last(page, '/ai/relieve')
    guided.get_by_role('button', name='Réessayer').click()
    console.last(page, '/ai/retry')
    guided.get_by_role('button', name='Reprendre en MJ humain').click()
    console.last(page, '/ai/take-over')
    # Un refus de la relève (plus personne) : message clair du catalogue, jamais le code.
    page.route('**/api/v1/sessions/*/console/ai/relieve', lambda route: route.fulfill(status=409, content_type='application/json',
        body='{"error": {"code": "relief_unavailable", "message": "No provider relief for this game", "details": []}}'))
    guided.get_by_role('button', name='Passer à la relève').click()
    root.get_by_role('alert').filter(has_text='Personne d’autre ne peut prendre la relève du MJ IA.').first.wait_for()
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()


def test_stand_in_gets_one_clear_message_with_its_buttons_once_the_gm_stays_silent(server, browser):
    # Lots 1 et 3 : l'hôte est parti, son remplaçant lit le message clair une seule fois, avec ses boutons à lui.
    import json
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    page.clock.install()
    table = scripted(Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=True))
    page.goto(f'{server}/sessions/{SESSION}')
    page.locator('.mode-pill', has_text='Narration').wait_for()
    table.socket.send(json.dumps({'v': 1, 'type': 'presence.updated', 'payload': {'subjects': [ALICE], 'stand_in': ALICE}}))
    page.locator('[data-case="host_away"]').wait_for()

    table.push('action.running', {'action_id': 'action/a1'}, 4)
    signal(table, 'agent.provider.waiting', 5)
    page.locator('.guided[data-case="gm_waiting"]').wait_for()
    page.clock.fast_forward(46_000)
    clear = page.locator('.guided[data-case="gm_silent"]')
    clear.get_by_text('Le MJ IA ne répond plus. Choisis comment la partie continue.').wait_for()
    assert clear.count() == 1
    assert clear.get_by_role('button', name='Réessayer').count() == 1
    assert clear.get_by_role('button', name='Reprendre en MJ humain').count() == 0  # réservé à un MJ
    nothing_technical(page)
    assert not table.errors, table.errors
    page.close()
