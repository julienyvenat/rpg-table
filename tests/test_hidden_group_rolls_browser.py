"""Browser journeys of the group roll (CDC « Jets cachés », lot 4) against the scripted table of test_modes_browser.

GM: group roll with the players asked and an expression of their own, detail per player, group outcome with the
rule cited from rpg-rules, « avancer sans les absents », reveal, cancel. Host console of an AI GM: same detail, reveal
only. Player phone: their own request, who else is expected, never a difficulty nor an outcome, then the reveal.
The leak tests of the real server live in test_hidden_group_rolls.py.
"""
import pytest

from tests.test_hidden_rolls_browser import at, listing
from tests.test_modes_browser import open_tool, ALICE, GM, HERO, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

BOB, BRAM = 'user/bob', 'characters:character/bram'
GROUP = 'hidden-roll/00000000-0000-4000-8000-0000000000b0'
LYRA_ROLL = 'hidden-roll/00000000-0000-4000-8000-0000000000b1'
BRAM_ROLL = 'hidden-roll/00000000-0000-4000-8000-0000000000b2'
RULE = {'rule': 'at_least_fraction', 'numerator': 1, 'denominator': 2, 'ref': 'rule:group_check',
    'citation': {'ref': 'rule:group_check', 'title': 'Jet de groupe', 'source': 'SRD 5.1 (CC-BY-4.0)'}, 'catalog_version': '1.3.0'}


def die(total, modifier):
    return {'expression': f'1d20+{modifier}', 'dice': [total - modifier], 'kept': [total - modifier], 'modifier': modifier,
        'total': total, 'mode': 'normal', 'natural': total - modifier, 'crit': None}


def gm_group(status='requested', minute=1, summary=None, outcome=None, **extra):
    return {'hidden_roll_id': GROUP, 'kind': 'group', 'status': status, 'expression': '1d20+1', 'difficulty': 15,
        'label': 'Discrétion', 'reason': 'La patrouille approche', 'rule_ref': None, 'author_sub': GM, 'author_kind': 'human',
        'target_sub': None, 'character_ref': None, 'roll_id': None, 'result': {'rule': RULE, 'summary': summary},
        'bonus': None, 'outcome': outcome, 'replaces': None, 'replaced_by': None, 'group_id': None, 'cancel_reason': None,
        'lang': 'fr', 'created_at': at(1), 'updated_at': at(minute), 'rolled_at': at(minute) if status != 'requested' else None,
        'resolved_at': None, 'revealed_at': None, 'cancelled_at': None} | extra


def gm_member(ident, subject, character, expression, total=None, outcome=None, status=None, minute=1):
    modifier = int(expression.split('+')[1])
    status = status or ('rolled' if total is not None else 'requested')
    return {'hidden_roll_id': ident, 'kind': 'requested', 'status': status, 'expression': expression, 'difficulty': 15,
        'label': 'Discrétion', 'reason': 'La patrouille approche', 'rule_ref': None, 'author_sub': GM, 'author_kind': 'human',
        'target_sub': subject, 'character_ref': character, 'roll_id': None,
        'result': die(total, modifier) if total is not None else None, 'bonus': modifier if total is not None else None,
        'outcome': outcome, 'replaces': None, 'replaced_by': None, 'group_id': GROUP, 'cancel_reason': None, 'lang': 'fr',
        'created_at': at(1), 'updated_at': at(minute), 'rolled_at': at(minute) if total is not None else None,
        'resolved_at': None, 'revealed_at': None, 'cancelled_at': None}


def test_gm_group_roll_detail_per_player_outcome_and_rule(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Jets cachés')
    panel.get_by_text('Aucun jet caché pour l’instant.').wait_for()
    panel.get_by_label('Jet de groupe').check()
    submit = panel.get_by_role('button', name='Demander le jet de groupe')
    panel.get_by_label('Type de jet').fill('Discrétion')
    panel.get_by_label('Expression', exact=True).fill('1d20+1')
    panel.get_by_label('Difficulté cachée (option)').fill('15')
    members = panel.locator('fieldset', has_text='Joueurs concernés')
    members.get_by_label('Lyra', exact=True).check()
    # At least two players: one is not a group.
    assert submit.is_disabled()
    members.get_by_label('Bram', exact=True).check()
    members.get_by_label('Expression de Lyra').fill('1d20+4')
    panel.get_by_label('Raison (MJ seul, jamais révélée)').fill('La patrouille approche')
    submit.click()
    command = table.command('hidden_roll.create')['payload']
    assert command | {'operation_id': None} == {'operation_id': None, 'kind': 'group', 'expression': '1d20+1', 'label': 'Discrétion',
        'reason': 'La patrouille approche', 'difficulty': 15, 'lang': 'fr',
        'members': [{'target': ALICE, 'expression': '1d20+4'}, {'target': BOB}]}
    table.push('hidden_roll.updated', gm_group(), 10)
    table.push('hidden_roll.updated', gm_member(LYRA_ROLL, ALICE, HERO, '1d20+4'), 11)
    table.push('hidden_roll.updated', gm_member(BRAM_ROLL, BOB, BRAM, '1d20+1'), 12)
    entry = panel.locator('li.hidden-roll-entry', has_text='Jet de groupe · Discrétion')
    entry.get_by_text('0/2 jets').wait_for()
    assert entry.get_by_role('button', name='Révéler à la table').count() == 0
    # Members appear under their group only.
    assert panel.locator('li.hidden-roll-entry').count() == 1
    assert 'Règle : Jet de groupe (SRD 5.1 (CC-BY-4.0))' in entry.inner_text()
    table.push('hidden_roll.updated', gm_member(LYRA_ROLL, ALICE, HERO, '1d20+4', 18, 'success', minute=2), 13)
    table.push('hidden_roll.updated', gm_member(BRAM_ROLL, BOB, BRAM, '1d20+1', 6, 'failure', minute=3), 14)
    table.push('hidden_roll.updated', gm_group('rolled', 3, {'members': 2, 'successes': 1, 'required': 1}, 'success'), 15)
    # JC-10: die, total and outcome per player, then the group outcome (host console and GM view alike).
    lyra = entry.locator('li.group-member', has_text='Lyra')
    lyra.get_by_text('1d20+4 → [14] +4 = 18').wait_for()
    assert 'réussite' in lyra.inner_text()
    assert 'échec' in entry.locator('li.group-member', has_text='Bram').inner_text()
    entry.get_by_text('1/2 réussites (requis 1)').wait_for()
    assert 'réussite du groupe' in entry.inner_text() and 'DD 15' in entry.inner_text()
    # A single member's roll may be redone alone.
    entry.locator('li.group-member', has_text='Bram').get_by_role('button', name='Refaire ce jet').click()
    entry.get_by_text('Le joueur reçoit une nouvelle demande de jet.').wait_for()
    entry.get_by_role('button', name='Garder ce jet').click()
    entry.get_by_role('button', name='Issue narrée').first.wait_for()
    entry.locator('.controls').last.get_by_role('button', name='Issue narrée').click()
    assert table.command('hidden_roll.resolve')['payload']['hidden_roll_id'] == GROUP
    entry.locator('.controls').last.get_by_role('button', name='Révéler à la table').click()
    assert table.command('hidden_roll.reveal')['payload']['hidden_roll_id'] == GROUP
    entry.locator('.controls').last.get_by_role('button', name='Annuler et refaire').click()
    entry.get_by_text('Chaque joueur reçoit une nouvelle demande de jet.').wait_for()
    entry.get_by_label('Pourquoi l’annuler ? (MJ seul)').fill('Mauvais DD')
    entry.get_by_role('button', name='Confirmer l’annulation').click()
    assert table.command('hidden_roll.cancel')['payload'] | {'operation_id': None} == {
        'operation_id': None, 'hidden_roll_id': GROUP, 'reason': 'Mauvais DD'}
    table.shot('gm-group-roll')
    assert not table.errors, table.errors
    page.close()


def test_gm_goes_on_without_an_absent_player(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True))
    listing(page, [gm_group(), gm_member(LYRA_ROLL, ALICE, HERO, '1d20+4', 18, 'success'),
        gm_member(BRAM_ROLL, BOB, BRAM, '1d20+1')])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    entry = page.get_by_role('region', name='Jets cachés').locator('li.hidden-roll-entry', has_text='Jet de groupe')
    entry.get_by_text('1/2 jets').wait_for()
    entry.get_by_role('button', name='Avancer sans les absents').click()
    assert table.command('hidden_roll.resolve')['payload']['hidden_roll_id'] == GROUP
    assert not table.errors, table.errors
    page.close()


def test_host_console_of_an_ai_gm_sees_the_group_and_may_only_reveal(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = Table(page, 'gm', GM, state(gm=True), gm_type='ai')
    listing(page, [gm_group('rolled', 3, {'members': 2, 'successes': 1, 'required': 1}, 'success', author_kind='ai',
            rule_ref='rules:section/playing-the-game/d20-tests/ability-checks'),
        gm_member(LYRA_ROLL, ALICE, HERO, '1d20+4', 18, 'success'), gm_member(BRAM_ROLL, BOB, BRAM, '1d20+1', 6, 'failure')])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Jets cachés et demandes de jet')  # YVE-554 : ☰ Outils
    entry = page.get_by_role('region', name='Jets cachés').locator('li.hidden-roll-entry', has_text='Jet de groupe')
    entry.get_by_text('1/2 réussites (requis 1)').wait_for()
    text = entry.inner_text()
    assert 'MJ IA' in text and 'DD 15' in text and 'Lyra' in text and 'Bram' in text and '= 18' in text
    assert 'DD : rules:section/playing-the-game/d20-tests/ability-checks' in text
    assert page.get_by_role('button', name='Demander le jet de groupe').count() == 0
    assert entry.get_by_role('button', name='Annuler et refaire').count() == 0
    assert entry.get_by_role('button', name='Refaire ce jet').count() == 0
    assert entry.get_by_role('button', name='Issue narrée').count() == 0
    entry.get_by_role('button', name='Révéler à la table').click()
    assert table.command('hidden_roll.reveal')['payload']['hidden_roll_id'] == GROUP
    table.shot('host-group-roll')
    assert not table.errors, table.errors
    page.close()


def player_group(status='requested', **extra):
    """What the server sends a player of a group: never its difficulty, outcome nor counts before a reveal."""
    return {'hidden_roll_id': GROUP, 'kind': 'group', 'status': status, 'label': 'Discrétion', 'expression': '1d20+1',
        'author_kind': 'ai', 'replaces': None, 'replaced_by': None, 'lang': 'fr', 'created_at': at(1), 'updated_at': at(1),
        'rolled_at': None} | extra


def player_member(ident, subject, character, total=None, status=None, **extra):
    status = status or ('rolled' if total is not None else 'requested')
    value = {'hidden_roll_id': ident, 'kind': 'requested', 'status': status, 'label': 'Discrétion', 'expression': '1d20+4',
        'target_sub': subject, 'character_ref': character, 'author_kind': 'ai', 'roll_id': None, 'replaces': None,
        'replaced_by': None, 'group_id': GROUP, 'lang': 'fr', 'created_at': at(1), 'updated_at': at(2), 'rolled_at': None}
    if total is not None:
        value |= {'result': die(total, 4), 'rolled_at': at(2)}
    return value | extra


def test_player_rolls_their_part_of_the_group_and_sees_the_reveal(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    listing(page, [])
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Narration', exact=True).wait_for()
    table.push('hidden_roll.updated', player_group(), 10)
    table.push('hidden_roll.updated', player_member(LYRA_ROLL, ALICE, HERO), 11)
    table.push('hidden_roll.updated', player_member(BRAM_ROLL, BOB, BRAM), 12)
    rolls = page.get_by_role('region', name='Jets du MJ')
    rolls.get_by_text('Le MJ te demande un jet · Discrétion').wait_for()
    rolls.get_by_text('En attente du jet de Bram… · Discrétion').wait_for()
    rolls.get_by_role('button', name='Lancer Discrétion').click()
    assert table.command('hidden_roll.roll')['payload']['hidden_roll_id'] == LYRA_ROLL
    table.push('hidden_roll.updated', player_member(LYRA_ROLL, ALICE, HERO, 18), 13)
    table.push('hidden_roll.updated', player_member(BRAM_ROLL, BOB, BRAM, 6), 14)
    table.push('hidden_roll.updated', player_group('rolled', updated_at=at(3), rolled_at=at(3)), 15)
    rolls.get_by_text('Ton jet · Discrétion : 18').wait_for()
    rolls.get_by_text('En attente de la décision du MJ').wait_for()
    text = rolls.inner_text()
    assert 'DD' not in text and 'réussite' not in text and 'échec' not in text
    table.shot('player-group-roll-waiting')
    # Reveal: the group's difficulty, counts and outcome, and each member's outcome, for the whole table.
    table.push('hidden_roll.updated', player_group('revealed', updated_at=at(4), difficulty=15, outcome='success',
        revealed_at=at(4), result={'members': 2, 'successes': 1, 'required': 1}), 16)
    table.push('hidden_roll.updated', player_member(LYRA_ROLL, ALICE, HERO, 18, 'revealed', updated_at=at(4),
        difficulty=15, outcome='success', revealed_at=at(4)), 17)
    rolls.get_by_text('Jet révélé · Jet de groupe · Discrétion').wait_for()
    assert '1/2 réussites contre DD 15 · réussite' in rolls.inner_text()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not table.errors, table.errors
    page.close()
