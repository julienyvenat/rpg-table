"""Navigateur : panneau « À venir » du MJ (accès rapide aux tables, lot 6, ART-16). Les règles serveur (rôles, statuts, codex)
sont couvertes par tests/test_upcoming.py ; ici, ce que voit et envoie le MJ, et que la TV n'en demande rien."""
import json

import pytest

from tests.test_gm_views_v12_browser import gm_state
from tests.test_modes_browser import open_tool, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)
from tests.test_scenes_browser import CATALOG, Scenes

pytest.importorskip('playwright.sync_api')

LINE = {'id': 'prepared/cliff-line', 'scene_id': 'scene/cliff', 'scene_title': 'La falaise', 'distance': 1, 'kind': 'npc_line', 'key': 'npc/mara#1',
        'npc_id': 'npc/mara', 'ready': True, 'improvised': False, 'media': 0, 'status': 'prepared', 'text': 'Mara guette sur la falaise.',
        'can_correct': True, 'proposed_by': 'ai_gm', 'note': 'à jouer en premier'}
MAP = LINE | {'id': 'prepared/cliff-map', 'kind': 'image', 'key': 'encounter/gulls', 'npc_id': None, 'text': '', 'can_correct': False,
              'proposed_by': None, 'note': None}


class Panel:
    def __init__(self, page, items):
        self.items, self.posts, self.reads = items, [], 0

        def answer(route):
            if route.request.method == 'POST':
                body = route.request.post_data_json
                self.posts.append((route.request.url.rsplit('/upcoming/', 1)[1], body))
                target = next(item for item in self.items if item['id'] == body['element_id'])
                target['status'] = 'validated' if route.request.url.endswith('/validate') else 'corrected'
                target['text'] = body.get('text', target['text'])
                payload = {'operation_id': 'x'}
            else:
                self.reads += 1
                payload = {'scene_id': 'scene/dock', 'items': self.items, 'history': [], 'unavailable': False}
            route.fulfill(status=200, content_type='application/json', body=json.dumps(payload))
        page.route('**/scenes/upcoming**', answer)


def test_gm_validates_and_corrects_what_is_coming_and_the_panel_follows_the_server(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, gm_state())
    Scenes(page, json.loads(json.dumps(CATALOG)))
    panel = Panel(page, [json.loads(json.dumps(LINE)), json.loads(json.dumps(MAP))])
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Contenu préparé et à venir')  # YVE-554 : ☰ Outils
    region = page.get_by_role('region', name='À venir')
    region.get_by_text('Mara guette sur la falaise.').wait_for()
    region.get_by_text('Proposé par le MJ IA : à jouer en premier').wait_for()
    assert region.get_by_role('button', name='Corriger').count() == 1  # la carte ne se corrige pas ici
    region.get_by_role('button', name='Valider').first.click()
    assert next(body for path, body in panel.posts if path == 'validate')['element_id'] == 'prepared/cliff-line'
    region.locator('[data-status="validated"]').first.wait_for()
    region.get_by_role('button', name='Corriger').click()
    region.get_by_label('Texte corrigé').fill('Mara souffle : « Silence. »')
    region.get_by_role('button', name='Enregistrer la correction').click()
    sent = next(body for path, body in panel.posts if path == 'correct')
    assert sent['element_id'] == 'prepared/cliff-line' and sent['text'] == 'Mara souffle : « Silence. »' and sent['lang'] == 'fr'
    region.get_by_text('Mara souffle : « Silence. »').wait_for()
    region.locator('[data-status="corrected"]').wait_for()
    # Le serveur prévient le MJ seul d'un changement (proposition du MJ IA) : le panneau relit.
    before = panel.reads
    table.push('upcoming.changed', {}, 6)
    for _ in range(60):
        if panel.reads > before:
            break
        page.wait_for_timeout(50)
    assert panel.reads > before
    assert not table.errors, table.errors
    page.close()


def test_the_tv_never_asks_for_the_panel(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    Table(page, 'gm', GM, state())
    Scenes(page, json.loads(json.dumps(CATALOG)))
    asked = []
    page.on('request', lambda request: asked.append(request.url) if '/scenes/upcoming' in request.url else None)
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.wait_for_timeout(800)
    assert not asked, asked
    page.close()
