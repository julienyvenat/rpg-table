"""Parcours navigateur de la console de l'hôte v1.2 (H-4 à H-7), tablette et téléphone 390 px, contre la table scriptée
de test_modes_browser. Journal filtrable et annulation, suspension, reprise en main puis retour au MJ IA, « Réessayer »
le lancement, ordre de relève et relève annoncée, réglages ; côté joueur, l'indicateur public. Le filtrage serveur et
les droits par rôle sont couverts par test_console.py.
"""
import json

import pytest

from tests.test_modes_browser import back_to_table, open_tool, ALICE, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

BOB = 'user/bob'
JOURNAL = [
    {'id': 'state/00000000-0000-4000-8000-0000000000a1', 'at': '2026-11-28T20:03:00Z', 'actor': 'ai', 'kind': 'state',
     'type': 'mode.set', 'summary': 'Mode : Combat', 'hidden': False, 'undone': False, 'undoable': True,
     'undo_target': 'state/00000000-0000-4000-8000-0000000000a1'},
    {'id': 'roll/00000000-0000-4000-8000-0000000000a2', 'at': '2026-11-28T20:02:00Z', 'actor': 'ai', 'kind': 'roll',
     'type': 'roll.hidden', 'summary': 'Jet caché 1d20+3 = 17 · Perception passive', 'hidden': True, 'undone': False,
     'undoable': False, 'undo_target': None},
    {'id': 'referral/00000000-0000-4000-8000-0000000000a3', 'at': '2026-11-28T20:01:00Z', 'actor': 'ai', 'kind': 'referral',
     'type': 'rules.referral', 'summary': 'Renvoyé au MJ : Alarme (à trancher)', 'hidden': True, 'undone': False,
     'undoable': False, 'undo_target': None},
    {'id': 'activity/00000000-0000-4000-8000-0000000000a4', 'at': '2026-11-28T20:00:00Z', 'actor': 'ai', 'kind': 'turn',
     'type': 'agent.narration', 'summary': 'Narration : La porte grince.', 'hidden': False, 'undone': False,
     'undoable': False, 'undo_target': None},
]


def console_state(**ai):
    return {'revision': 3, 'agents_ready': True,
            'ai': {'suspended': False, 'controller': 'ai', 'updated_by': None, 'updated_at': None, 'reason': None} | ai,
            'relief': {'order': [{'kind': 'ai', 'subject': None}], 'pending': None},
            'settings': {'return_delay_minutes': 15, 'assistance': {'all': True, 'players': {}}}}


class Console:
    """Scripted /console routes; records every command the host sends."""

    def __init__(self, page, value):
        self.value, self.sent = value, []

        def answer(route):
            url, method = route.request.url.split('?')[0], route.request.method
            if url.endswith('/console/journal'):
                return route.fulfill(status=200, content_type='application/json', body=json.dumps({'items': JOURNAL, 'limit': 60}))
            if method != 'GET':
                self.sent.append((method, url.split('/console', 1)[1], route.request.post_data_json))
            route.fulfill(status=200, content_type='application/json', body=json.dumps(self.value))
        page.route('**/api/v1/sessions/*/console**', answer)

    def last(self, page, path, since=0):
        """Newest `path` command sent after the first `since` ones (a repeated path must wait for the new one)."""
        for _ in range(60):
            found = [s for s in self.sent[since:] if s[1] == path]
            if found:
                return found[-1]
            page.wait_for_timeout(50)
        raise AssertionError(f'{path} not sent: {self.sent}')


def host(page, **context):
    table = Table(page, 'gm', GM, state(gm=True), gm_type='ai', agents_ready=True, **context)
    page.on('dialog', lambda dialog: dialog.accept())
    return table


def test_host_console_journal_commands_relief_and_settings(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = host(page)
    console = Console(page, console_state())
    prepared = []
    page.route('**/api/v1/sessions/*/prepare', lambda route: (prepared.append(route.request.post_data_json), route.fulfill(
        status=200, content_type='application/json', body='{}')))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : la console est dans ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_text('MJ IA actif').wait_for()
    # H-4: every AI GM action, hidden roll and rules referral, newest first, with filters.
    journal = root.get_by_label('Journal du MJ IA')
    journal.get_by_text('Mode : Combat').wait_for()
    assert journal.locator('.journal-entry').count() == 4
    journal.get_by_role('button', name='Jets cachés').click()
    assert journal.locator('.journal-entry').count() == 1 and 'caché aux joueurs' in journal.locator('.journal-entry').inner_text()
    journal.get_by_role('button', name='Renvois au MJ').click()
    journal.get_by_text('Renvoyé au MJ : Alarme').wait_for()
    journal.get_by_role('button', name='Tout').click()
    # H-5: undo the AI GM's last change (confirmed), never the others.
    assert journal.get_by_role('button', name='Annuler').count() == 1
    journal.get_by_role('button', name='Annuler').click()
    method, _, body = console.last(page, '/undo')
    assert body['entry_id'] == JOURNAL[0]['id'] and body['expected_version'] == 5 and body['operation_id']
    table.shot('host-console-v12')

    commands = root.get_by_label('Commandes')
    commands.get_by_label('Motif (facultatif)').fill('Le MJ IA tourne en rond')
    commands.get_by_role('button', name='⏸ Suspendre le MJ IA').click()
    assert console.last(page, '/ai/suspend')[2]['reason'] == 'Le MJ IA tourne en rond'
    table.push('console.suspended', {'suspended': True, 'controller': 'ai'}, 6)
    root.get_by_text('MJ IA suspendu').wait_for()
    commands.get_by_role('button', name='▶ Reprendre le MJ IA').wait_for()
    commands.get_by_role('button', name='↻ Réessayer le lancement de la partie').click()
    for _ in range(40):
        if prepared:
            break
        page.wait_for_timeout(50)
    assert prepared and prepared[0]['lang'] == 'fr'  # OT-4: the idempotent "prépare-toi" point
    # Take over as human GM: the GM tools come back, the console stays to hand the game back.
    assert page.get_by_role('form', name='Raconter').count() == 0
    commands.get_by_role('button', name='✋ Reprendre la main (MJ humain)').click()
    console.last(page, '/ai/take-over')
    table.push('console.taken_over', {'suspended': True, 'controller': 'human'}, 7)
    back_to_table(page)
    page.get_by_text('Console de l’hôte · vous menez la partie').wait_for()
    page.get_by_role('form', name='Raconter').get_by_role('button', name='Publier').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')
    commands.get_by_role('button', name='▶ Rendre la main au MJ IA').click()
    console.last(page, '/ai/resume')
    table.push('console.resumed', {'suspended': False, 'controller': 'ai'}, 8)
    back_to_table(page)
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')

    # H-6: relief order chosen by the host.
    relief = root.get_by_label('Relève des MJ')
    relief.get_by_text('1. MJ IA interne').wait_for()
    relief.get_by_label('Ajouter').select_option(label='Claude de Lyra')
    relief.get_by_role('button', name='Ajouter', exact=True).click()
    relief.get_by_role('button', name='Monter').nth(0).wait_for()
    relief.locator('li', has_text='Claude de Lyra').get_by_role('button', name='Monter').click()
    relief.get_by_role('button', name='Enregistrer l’ordre').click()
    assert console.last(page, '/relief')[2]['order'] == [{'kind': 'claude', 'subject': ALICE}, {'kind': 'ai', 'subject': None}]
    # A pending relief (announced by YVE-72's automatic switch) is cancelled or redirected by the host.
    console.value = console_state() | {'relief': {'order': [{'kind': 'ai', 'subject': None}],
        'pending': {'to': {'kind': 'ai', 'subject': None}, 'announced_by': 'service/gm', 'announced_at': '2026-11-28T20:04:00Z', 'chosen': False}}}
    table.push('console.relief_announced', {}, 9)
    relief.get_by_text('Changement de MJ annoncé').wait_for()
    relief.get_by_label('Choisir quelqu’un d’autre').select_option(label='MJ humain : vous (hôte)')
    relief.get_by_role('button', name='Confirmer').click()
    assert console.last(page, '/relief/decision')[2] | {'operation_id': None} == {
        'operation_id': None, 'decision': 'choose', 'to': {'kind': 'human', 'subject': GM}}
    relief.get_by_role('button', name='Annuler la relève').click()
    assert console.last(page, '/relief/decision')[2]['decision'] == 'cancel'

    # H-7: return-to-scenario delay and player assistance, for everyone or per player.
    settings = root.get_by_label('Réglages de la partie')
    settings.get_by_label('Délai de retour au scénario (minutes de jeu)').fill('25')
    settings.get_by_role('button', name='Enregistrer', exact=True).click()
    assert console.last(page, '/settings')[2]['return_delay_minutes'] == 25
    sent = len(console.sent)
    settings.get_by_label('Aide du joueur pour Bram').select_option('off')
    assert console.last(page, '/settings', sent)[2]['assistance_players'] == {BOB: False}
    page.wait_for_timeout(200)  # the select command settles (inputs are disabled while it runs)
    sent = len(console.sent)
    settings.get_by_label('Aide du joueur (Claude) activée pour tous').click()
    assert console.last(page, '/settings', sent)[2]['assistance_all'] is False
    assert not table.errors, table.errors
    page.close()


def test_host_console_at_390_px_and_the_player_indicator(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = host(page)
    Console(page, console_state())
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    root.get_by_text('Mode : Combat').wait_for()
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert touch_targets_ok(page, '.host-console button, .host-console select, .host-console input')
    table.shot('host-console-390')
    assert not table.errors, table.errors
    page.close()
    # The player phone only learns that the AI GM is paused, then that the host leads the game.
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=True, ai_control={'suspended': True, 'controller': 'ai'})
    page.route('**/api/v1/sessions/*/console**', lambda route: route.fulfill(status=403, content_type='application/json', body='{}'))
    page.route('**/api/v1/sessions/*/actions**', lambda route: route.fulfill(status=200, content_type='application/json',
                                                                          body=json.dumps({'items': [], 'total': 0, 'limit': 200, 'offset': 0})))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Le MJ IA est en pause. Vos actions attendent sa reprise.').wait_for()
    assert page.locator('.host-console').count() == 0
    table.push('console.taken_over', {'suspended': True, 'controller': 'human'}, 6)
    page.get_by_text('L’hôte mène la partie : vos actions lui sont adressées.').wait_for()
    assert page.locator('.notice').count() == 0
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    table.shot('player-ai-paused-390')
    table.push('console.resumed', {'suspended': False, 'controller': 'ai'}, 7)
    page.locator('.ai-banner').wait_for(state='detached')
    assert not table.errors, table.errors
    page.close()
