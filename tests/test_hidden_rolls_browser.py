"""Browser journeys of the hidden rolls (CDC « Jets cachés », lots 1-3) against the scripted table of test_modes_browser.

GM: secret roll, roll requested against a hidden difficulty, full detail, « issue narrée », reveal, cancel and redo.
Player phone: « Le MJ lance les dés… », the request and its roll button, the « en attente de la décision du MJ »
reminder (also after a reconnection), then the reveal. TV: the indicator and the public REST projection (view=tv).
The scripted server sends each screen what the real one projects for it; the leak tests live in test_hidden_rolls.py.
"""
import json

import pytest

from tests.test_modes_browser import back_to_table, open_tool, ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

SECRET = 'hidden-roll/00000000-0000-4000-8000-0000000000a1'
ASKED = 'hidden-roll/00000000-0000-4000-8000-0000000000a2'
REDO = 'hidden-roll/00000000-0000-4000-8000-0000000000a3'
RESULT = {'expression': '1d20+2', 'dice': [15], 'kept': [15], 'modifier': 2, 'total': 17, 'mode': 'normal', 'natural': 15, 'crit': None}


def at(minute):
    return f'2026-11-28T20:{minute:02d}:00Z'


def gm_roll(ident=SECRET, kind='secret', status='rolled', minute=1, **extra):
    """The GM's full view (JC-4)."""
    value = {'hidden_roll_id': ident, 'kind': kind, 'status': status, 'expression': '1d20+2', 'difficulty': 15,
        'label': 'Discrétion du gobelin' if kind == 'secret' else 'Perception', 'reason': 'Le gobelin se cache',
        'rule_ref': None, 'author_sub': GM, 'author_kind': 'human', 'target_sub': ALICE if kind == 'requested' else None,
        'character_ref': HERO if kind == 'requested' else None, 'roll_id': None, 'result': None, 'bonus': None, 'outcome': None,
        'replaces': None, 'replaced_by': None, 'cancel_reason': None, 'lang': 'fr', 'created_at': at(minute),
        'updated_at': at(minute), 'rolled_at': None, 'resolved_at': None, 'revealed_at': None, 'cancelled_at': None}
    if status != 'requested':
        value |= {'result': RESULT, 'bonus': 2, 'outcome': 'success', 'rolled_at': at(minute)}
    return value | extra


def player_roll(status='requested', minute=2, **extra):
    """What the server sends a player of a requested roll: die and total, never difficulty, outcome or reason."""
    value = {'hidden_roll_id': ASKED, 'kind': 'requested', 'status': status, 'label': 'Perception', 'expression': '1d20+2',
        'target_sub': ALICE, 'character_ref': HERO, 'author_kind': 'human', 'roll_id': None, 'replaces': None,
        'replaced_by': None, 'lang': 'fr', 'created_at': at(2), 'updated_at': at(minute), 'rolled_at': None}
    if status != 'requested':
        value |= {'result': {key: RESULT[key] for key in RESULT}, 'rolled_at': at(3)}
    if status == 'revealed':
        value |= {'difficulty': 15, 'outcome': 'success', 'revealed_at': at(minute)}
    return value | extra


def listing(page, items, bodies=None):
    """Scripted GET /hidden-rolls (registered after Table, so it takes precedence)."""
    def answer(route):
        if bodies is not None:
            bodies.append(route.request.url)
        route.fulfill(status=200, content_type='application/json',
            body=json.dumps({'items': items, 'total': len(items), 'limit': 200, 'offset': 0}))
    page.route('**/api/v1/sessions/*/hidden-rolls*', answer)


def test_gm_secret_roll_request_reveal_and_cancel(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Jets cachés')
    panel.get_by_text('Aucun jet caché pour l’instant.').wait_for()
    # Lot 1 — JC-1: secret roll with its type, hidden difficulty and reason.
    panel.get_by_label('Type de jet').fill('Discrétion du gobelin')
    panel.get_by_label('Difficulté cachée (option)').fill('15')
    panel.get_by_label('Raison (MJ seul, jamais révélée)').fill('Le gobelin se cache')
    panel.get_by_role('button', name='Lancer en secret').click()
    command = table.command('hidden_roll.create')['payload']
    assert command | {'operation_id': None} == {'operation_id': None, 'kind': 'secret', 'expression': '1d20', 'label': 'Discrétion du gobelin',
        'reason': 'Le gobelin se cache', 'difficulty': 15, 'lang': 'fr'}
    table.push('hidden_roll.updated', gm_roll(), 10)
    entry = panel.locator('li', has_text='Discrétion du gobelin')
    # JC-4: die, bonus, total, difficulty, outcome, time and reason.
    entry.get_by_text('1d20+2 → [15] +2 = 17').wait_for()
    detail = entry.inner_text()
    assert 'DD 15' in detail and 'réussite' in detail and 'Le gobelin se cache' in detail and 'À trancher' in detail
    # Lot 2 — JC-2: roll requested from a player against a hidden difficulty (required).
    panel.get_by_label('Jet demandé à un joueur').check()
    panel.get_by_label('Type de jet').fill('Perception')
    panel.get_by_label('Expression').fill('1d20+2')
    # Jets en un clic, lot 3: the difficulty is optional (without it, the GM decides with the total).
    assert panel.get_by_label('Difficulté cachée (option)').get_attribute('required') is None
    panel.get_by_label('Difficulté cachée (option)').fill('15')
    panel.locator('select:has(option:text-is("Lyra"))').select_option(label='Lyra')
    panel.get_by_role('button', name='Demander le jet').click()
    asked = [c for c in table.sent if c['type'] == 'hidden_roll.create'][-1]['payload']
    assert asked['kind'] == 'requested' and asked['target'] == ALICE and asked['difficulty'] == 15 and asked['label'] == 'Perception'
    table.push('hidden_roll.updated', gm_roll(ASKED, 'requested', 'requested', 2), 11)
    request = panel.locator('li', has_text='Jet de Lyra')
    request.get_by_text('en attente du dé').wait_for()
    assert request.get_by_role('button', name='Révéler à la table').count() == 0
    table.push('hidden_roll.updated', gm_roll(ASKED, 'requested', 'rolled', 2, updated_at=at(3)), 12)
    request.get_by_text('1d20+2 → [15] +2 = 17').wait_for()
    # JC-9: the GM narrated the outcome, the player's reminder goes away.
    request.get_by_role('button', name='Issue narrée').click()
    assert table.command('hidden_roll.resolve')['payload']['hidden_roll_id'] == ASKED
    table.push('hidden_roll.updated', gm_roll(ASKED, 'requested', 'resolved', 2, updated_at=at(4)), 13)
    request.get_by_text('Issue narrée', exact=True).wait_for()
    # Lot 3 — JC-5: reveal; JC-8: cancel with a mandatory redo, the cancelled roll stays in the log.
    request.get_by_role('button', name='Révéler à la table').click()
    assert table.command('hidden_roll.reveal')['payload']['hidden_roll_id'] == ASKED
    entry.get_by_role('button', name='Annuler et refaire').click()
    entry.get_by_label('Pourquoi l’annuler ? (MJ seul)').fill('Mauvais dé')
    entry.get_by_text('Le serveur relance aussitôt le jet secret.').wait_for()
    entry.get_by_role('button', name='Confirmer l’annulation').click()
    cancel = table.command('hidden_roll.cancel')['payload']
    assert cancel['hidden_roll_id'] == SECRET and cancel['reason'] == 'Mauvais dé'
    table.push('hidden_roll.updated', gm_roll(status='cancelled', updated_at=at(5), cancel_reason='Mauvais dé', replaced_by=REDO), 14)
    table.push('hidden_roll.updated', gm_roll(REDO, minute=5, replaces=SECRET), 15)
    cancelled = panel.locator('li.cancelled')
    cancelled.get_by_text('Annulé : Mauvais dé · à refaire (nouveau jet ci-dessus)').wait_for()
    assert panel.locator('li', has_text='Remplace un jet annulé.').count() == 1
    assert cancelled.get_by_role('button').count() == 0
    # JC-7: the public roll stays available, the secret option of the dice panel goes through the hidden flow.
    back_to_table(page)
    page.get_by_role('button', name='Combat', exact=True).click()
    table.push('state.updated', {'state': state('combat', gm=True, version=6), 'version': 6}, 16)
    open_tool(page, 'Dés et jets de règles')  # YVE-555 : le bloc « Dés » du combat est dans ☰ Règles
    dice = page.locator('section', has=page.get_by_role('heading', name='Dés', exact=True))
    dice.get_by_label('Jet secret').uncheck()
    dice.get_by_role('button', name='Lancer').click()
    assert table.command('roll.request')['payload']['visibility'] == 'public'
    dice.get_by_label('Jet secret').check()
    dice.get_by_role('button', name='Lancer').click()
    page.wait_for_function('true')
    assert [c for c in table.sent if c['type'] == 'hidden_roll.create'][-1]['payload']['kind'] == 'secret'
    table.shot('gm-hidden-rolls')
    assert not table.errors, table.errors
    page.close()


def test_host_console_sees_the_detail_and_may_only_reveal(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True), gm_type='ai')
    listing(page, [gm_roll(author_kind='ai', rule_ref='rules:rule/hiding')])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Jets cachés')
    entry = panel.locator('li', has_text='Discrétion du gobelin')
    entry.get_by_text('Règle : rules:rule/hiding', exact=False).wait_for()
    assert 'MJ IA' in entry.inner_text() and 'DD 15' in entry.inner_text()
    assert panel.get_by_role('button', name='Lancer en secret').count() == 0
    assert entry.get_by_role('button', name='Annuler et refaire').count() == 0
    entry.get_by_role('button', name='Révéler à la table').click()
    assert table.command('hidden_roll.reveal')['payload']['hidden_roll_id'] == SECRET
    assert not table.errors, table.errors
    page.close()


def test_player_sees_the_indicator_rolls_waits_and_sees_the_reveal(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    # JC-1 / JC-3: a secret GM roll reaches the phone as the bare indicator only.
    table.push('gm.rolling', {}, 10)
    table.push('hidden_roll.updated', {'hidden_roll_id': SECRET, 'kind': 'secret', 'status': 'rolled', 'author_kind': 'human',
        'created_at': at(1), 'updated_at': at(1)}, 11)
    page.get_by_role('status').filter(has_text='Le MJ lance les dés…').wait_for()
    assert page.get_by_text('Discrétion').count() == 0
    # JC-2: the request and its roll button; the server draws the die (SEC-3).
    table.push('hidden_roll.updated', player_roll(), 12)
    rolls = page.get_by_role('region', name='Jets du MJ')
    rolls.get_by_text('Le MJ te demande un jet · Perception').wait_for()
    rolls.get_by_role('button', name='Lancer Perception').click()
    command = table.command('hidden_roll.roll')['payload']
    assert command['hidden_roll_id'] == ASKED and set(command) == {'operation_id', 'hidden_roll_id'}
    table.push('hidden_roll.updated', player_roll('rolled', 3), 13)
    # JC-9: die and total, then « en attente de la décision du MJ »; never a difficulty nor an outcome.
    rolls.get_by_text('Ton jet · Perception : 17').wait_for()
    rolls.get_by_text('En attente de la décision du MJ').wait_for()
    text = rolls.inner_text()
    assert 'DD' not in text and 'réussite' not in text and 'échec' not in text
    table.shot('player-hidden-roll-waiting')
    table.push('hidden_roll.updated', player_roll('resolved', 4), 14)
    page.wait_for_function("!document.body.innerText.includes('En attente de la décision du MJ')")
    # JC-5: after a reveal, result, difficulty and outcome for the whole table.
    table.push('hidden_roll.updated', player_roll('revealed', 5), 15)
    rolls.get_by_text('Jet révélé · Perception').wait_for()
    assert 'vous : 17 contre DD 15 · réussite' in rolls.inner_text()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()


def test_a_degree_the_module_does_not_name_reads_success_or_failure_and_only_a_real_fallback_is_flagged(server, browser):
    """YVE-507: no « undefined » for a degree without label; « (repli) » only when rpg-rules was asked and did not answer."""
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Jets cachés')
    panel.get_by_text('Aucun jet caché pour l’instant.').wait_for()
    unnamed = gm_roll(outcome='critical_success', result=RESULT | {'outcome_source': 'rules'})
    table.push('hidden_roll.updated', unnamed, 10)
    table.push('hidden_roll.updated', gm_roll(REDO, minute=2, outcome='failure', label='Sans jugement',
        result=RESULT | {'outcome_source': 'not_judged'}), 11)
    table.push('hidden_roll.updated', gm_roll(ASKED, minute=3, outcome='success', label='Repli',
        result=RESULT | {'outcome_source': 'fallback'}), 12)
    panel.locator('li', has_text='Discrétion du gobelin').get_by_text('réussite', exact=True).wait_for()
    texts = {name: panel.locator('li', has_text=name).inner_text() for name in ('Discrétion du gobelin', 'Sans jugement', 'Repli')}
    assert 'undefined' not in ' '.join(texts.values())
    assert '(repli)' not in texts['Discrétion du gobelin'] and '(repli)' not in texts['Sans jugement']
    assert '(repli)' in texts['Repli']
    assert not table.errors, table.errors
    page.close()


def test_a_revealed_degree_without_label_reads_success_for_the_players(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    table.push('hidden_roll.updated', player_roll('revealed', 5, outcome='critical_failure'), 15)
    rolls = page.get_by_role('region', name='Jets du MJ')
    rolls.get_by_text('Jet révélé · Perception').wait_for()
    assert 'contre DD 15 · échec' in rolls.inner_text() and 'undefined' not in rolls.inner_text()
    assert not table.errors, table.errors
    page.close()


def test_player_finds_a_pending_request_after_reconnecting(server, browser):
    """JC-9 / robustness: the request is read again at connection, without any live event."""
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    listing(page, [player_roll(), player_roll('rolled', 3, hidden_roll_id=REDO, label='Athlétisme')])
    page.goto(f'{server}/sessions/{SESSION}')
    rolls = page.get_by_role('region', name='Jets du MJ')
    rolls.get_by_role('button', name='Lancer Perception').wait_for()
    rolls.get_by_text('Ton jet · Athlétisme : 17').wait_for()
    assert rolls.get_by_text('En attente de la décision du MJ').count() == 1
    assert not table.errors, table.errors
    page.close()


def test_other_players_and_tv_see_who_is_expected_and_the_indicator(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    table = Table(page, 'gm', GM, state())
    urls = []
    listing(page, [player_roll()], urls)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-bar .mode-pill', has_text='Narration').wait_for()
    rolls = page.get_by_role('region', name='Jets du MJ')
    # JC-3: the table sees who is expected; the TV never shows a roll button.
    rolls.get_by_text('En attente du jet de Lyra… · Perception').wait_for()
    assert rolls.get_by_role('button').count() == 0
    # The TV asks the public projection even with the GM account (SEC-1).
    assert urls and all('view=tv' in url for url in urls)
    table.push('gm.rolling', {}, 10)
    rolls.get_by_text('Le MJ lance les dés…').wait_for()
    table.shot('tv-hidden-roll')
    assert not table.errors, table.errors
    page.close()
