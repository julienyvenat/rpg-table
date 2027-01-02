"""Parcours navigateur des garde-fous de table (lots 2 et 3, CDC §13) : carte X et « Corriger » sur le téléphone d'un
joueur, « Annuler le dernier tour » et « Appliquer quand même » dans la console de l'hôte. Le serveur est couvert par
test_table_guard.py."""
import json

import pytest

from tests.test_console_browser import Console, console_state, host
from tests.test_modes_browser import open_tool, ALICE, HERO, SESSION, Table, back_to_story, browser, open_entry, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')


def test_player_plays_the_x_card_and_corrects_then_sees_the_undone_turn(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    table = Table(page, 'player', ALICE, state(), gm_type='ai', agents_ready=True)
    corrections = []
    page.route('**/api/v1/sessions/*/corrections', lambda route: (corrections.append(route.request.post_data_json), route.fulfill(
        status=202, content_type='application/json', body=json.dumps({'action_id': 'action/x', 'status': 'queued'}))))
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_role('button', name='Carte X : écarter ce passage, sans avoir à dire pourquoi').click()  # la carte X, en haut de l'écran
    assert table.command('x_card.play')['payload'] == {}  # rien qui désigne le joueur
    page.get_by_text('Carte X jouée, anonymement').wait_for()
    table.push('x_card.played', {}, 3)
    page.get_by_text('Une carte X a été jouée : la scène change de direction.').wait_for()

    open_entry(page, 'Corriger le MJ')  # YVE-552 : « Corriger » est l'entrée ☰ Corriger le MJ
    page.get_by_label('Quelle erreur dans le dernier récit ? (une phrase)').fill('Garrick est mort au chapitre 2.')
    page.get_by_role('button', name='Envoyer la correction').click()
    page.get_by_text('Correction envoyée').wait_for()
    back_to_story(page)
    assert corrections and corrections[0]['text'] == 'Garrick est mort au chapitre 2.'
    assert corrections[0]['character_ref'] == HERO and corrections[0]['lang'] == 'fr'

    # L'hôte annule le dernier tour : ce qui l'a suivi reste lisible, barré, et l'annonce est faite à la table.
    table.push('agent.narration', {'data': {'text': 'Des araignées descendent du plafond.'}}, 4)
    page.locator('.story-stage .typed', has_text='Des araignées descendent du plafond.').wait_for()  # YVE-569 : le récit n'est plus répété dans le fil
    table.push('turn.undone', {'since_seq': 3, 'unrestored': 0}, 6)
    page.get_by_text('L’hôte a annulé le dernier tour').first.wait_for()
    page.locator('article.undone', has_text='Des araignées descendent du plafond.').first.wait_for()
    table.shot('table-guard-player')
    assert not table.errors


def test_host_undoes_the_last_turn_and_applies_a_refused_correction(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 900})
    table = host(page)
    console = Console(page, console_state() | {'undo_turn': True})
    page.goto(f'{server}/sessions/{SESSION}')
    page.get_by_text('Console de l’hôte · lecture seule').wait_for()
    open_tool(page, 'Console de l’hôte et MJ IA')  # YVE-554 : ☰ Outils
    root = page.get_by_role('region', name='Console de l’hôte')
    guard = root.get_by_label('Garde-fous de table')
    guard.get_by_role('button', name='↶ Annuler le dernier tour').click()
    _, _, body = console.last(page, '/undo-turn')
    assert body['operation_id']
    table.push('agent.correction.refused', {'action_id': 'action/00000000-0000-4000-8000-0000000000c1',
                                            'data': {'reason': 'Garrick est vivant.'}}, 7)
    guard.get_by_text('Correction refusée par le MJ IA : Garrick est vivant.').wait_for()
    guard.get_by_role('button', name='Appliquer quand même').click()
    console.last(page, '/corrections/00000000-0000-4000-8000-0000000000c1/force')
    table.shot('table-guard-host')
    assert not table.errors
