"""Navigateur : contenu préparé de la scène (préparation du scénario, lots 4 et 6) sur la table scénarisée.

Vue MJ : lancer la scène, diffuser une réplique, hors scénario avec les éléments inutilisés, improviser un PNJ.
TV : image et musique de la scène préparée, textes d'attente pendant la réflexion du MJ IA, effacés à la réponse.
Les règles serveur (MJ seul, diffusion, idempotence) sont couvertes par tests/test_scenes.py.
"""
import json

import pytest

from tests.test_gm_views_v12_browser import gm_state
from tests.test_modes_browser import open_tool, GM, SESSION, Table, browser, server, state  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')

CATALOG = {'scenario_id': 'scenario/light', 'current': None,
           'scenes': [{'id': 'scene/dock', 'title': 'Le quai', 'state': 'ready'}, {'id': 'scene/cliff', 'title': 'La falaise', 'state': 'todo'}],
           'off_script': {'active': False, 'since': None, 'minutes': 0, 'return_delay_minutes': 15, 'due': False}}
CONTENT = {'scene_id': 'scene/dock', 'title': 'Le quai', 'waiting_texts': 2, 'elements': [
    {'id': 'prepared/dock-narration', 'kind': 'narration', 'key': 'main', 'npc_id': None, 'text': 'Le bac accoste.', 'media': 1,
     'improvised': False, 'played': False},
    {'id': 'prepared/dock-line', 'kind': 'npc_line', 'key': 'npc/mara#1', 'npc_id': 'npc/mara', 'text': 'Restez près de moi.',
     'media': 0, 'improvised': False, 'played': False}]}
SUGGESTIONS = {'scenario_id': 'scenario/light', 'npc': [{'id': 'npc/brom', 'name': 'Brom', 'in_scenario': True, 'improvised': False}],
               'location': [], 'scene': [{'id': 'scene/cliff', 'name': 'La falaise', 'in_scenario': True, 'improvised': False}]}


class Scenes:
    """Routes /scenes scriptées ; garde les corps envoyés par la vue."""

    def __init__(self, page, catalog):
        self.catalog, self.posts = catalog, []

        def answer(route):
            url, method = route.request.url.split('?')[0], route.request.method
            if method == 'POST':
                self.posts.append((url.rsplit('/scenes', 1)[1], route.request.post_data_json))
                if url.endswith('/launch'):
                    self.catalog['current'] = {'scene_id': 'scene/dock', 'title': 'Le quai'}
                body = {'operation_id': 'x', 'resource_id': 'npc/le-passeur-abc123'}
            elif url.endswith('/scenes'):
                body = self.catalog
            elif url.endswith('/scenes/suggestions'):
                body = SUGGESTIONS
            elif url.endswith('/scenes/stage'):
                body = {'version': 1, 'scene': {'id': 'scene/dock', 'title': 'Le quai'},
                        'image': {'element_id': 'prepared/dock-image', 'url': 'scenes/files/dock-image/0'},
                        'music': {'element_id': 'prepared/dock-music', 'url': 'scenes/files/dock-music/0',
                                  'license': {'source': 'freesound', 'license': 'CC0', 'attribution': 'Harbor by X'}}}
            else:
                body = CONTENT
            route.fulfill(status=200, content_type='application/json', body=json.dumps(body))
        page.route('**/api/v1/sessions/*/scenes**', answer)

    def last(self, page, suffix):
        for _ in range(60):
            found = [body for path, body in self.posts if path == suffix]
            if found:
                return found[-1]
            page.wait_for_timeout(50)
        raise AssertionError(f'{suffix} not posted: {self.posts}')


def test_gm_launches_the_prepared_scene_and_improvises_off_script(server, browser):
    page = browser.new_page(viewport={'width': 1180, 'height': 820})
    table = Table(page, 'gm', GM, gm_state())
    scenes = Scenes(page, json.loads(json.dumps(CATALOG)))
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Contenu préparé et à venir')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('region', name='Contenu préparé')
    panel.get_by_text('Restez près de moi.').wait_for()
    assert panel.get_by_label('Scène du scénario').input_value() == 'scene/dock'
    panel.get_by_role('button', name='Lancer la scène').click()
    assert scenes.last(page, '/dock/launch')['lang'] == 'fr'
    table.push('scene.stage', {'version': 1}, 6)
    panel.get_by_role('button', name='Relancer la scène').wait_for()
    panel.get_by_role('button', name='Diffuser').nth(1).click()
    assert scenes.last(page, '/play')['element_id'] == 'prepared/dock-line'
    panel.get_by_label('Ajouter en direct').fill('Le vent tourne.')
    panel.get_by_label('Voix').select_option('npc/mara')
    panel.get_by_role('button', name='Diffuser et garder dans l’univers').click()
    assert scenes.last(page, '/live') | {'operation_id': None} == {'operation_id': None, 'kind': 'npc_line', 'npc_id': 'npc/mara',
                                                                 'text': 'Le vent tourne.', 'lang': 'fr'}
    # PS-15 : la partie sort du scénario (bouton du MJ ou outil du MJ IA) : alerte et éléments inutilisés.
    off = gm_state()
    off['notes']['off_script'] = True
    table.push('state.updated', {'state': off, 'version': 6}, 7)
    alert = panel.get_by_role('alert')
    alert.get_by_text('Brom').wait_for()
    alert.get_by_text('La falaise').wait_for()
    panel.get_by_label('Nom').fill('Le Passeur')
    panel.get_by_label('Description (MJ seul)').fill('Un vieil homme au chapeau.')
    panel.get_by_role('button', name='Ajouter à l’univers').click()
    assert scenes.last(page, '/improvise') | {'operation_id': None} == {'operation_id': None, 'type': 'npc', 'name': 'Le Passeur',
                                                                     'description': 'Un vieil homme au chapeau.', 'lang': 'fr'}
    panel.get_by_text('Le Passeur : ajouté à l’univers, marqué « improvisé ».').wait_for()
    assert not table.errors, table.errors
    page.close()


def test_tv_plays_the_prepared_scene_and_waiting_texts_until_the_answer(server, browser):
    page = browser.new_page(viewport={'width': 1920, 'height': 1080})
    # Pupitre d'ambiance (lot 2) : la scène lancée a mis son ambiance (`scene_id`), sa musique préparée joue.
    table = Table(page, 'gm', GM, state() | {'ambiance': {'ambiance': 'narration', 'scene_id': 'scene/dock'}})
    Scenes(page, json.loads(json.dumps(CATALOG)))
    # Une vraie image : un fichier illisible afficherait le visuel de remplacement (messages guidés, lot 2).
    from tests.test_guided_lot2_browser import PNG
    page.route('**/scenes/files/dock-image/**', lambda route: route.fulfill(status=200, content_type='image/png', body=PNG))
    page.goto(f'{server}/sessions/{SESSION}/tv')
    page.locator('.tv-scene img[src*="scenes/files/dock-image/0?view=tv"]').wait_for()
    # Pupitre d'ambiance (lot 1) : la musique préparée passe par le mixeur de la TV, une fois le son activé.
    page.get_by_role('button', name='Activer le son').click()
    page.wait_for_function("(window.rpgAmbiance.probe().music || '').endsWith('scenes/files/dock-music/0?view=tv')")
    assert 'CC0' in page.locator('.credit').inner_text()
    # Réflexion du MJ IA : indicateur, puis textes d'attente ; la réponse les efface.
    table.socket.send(json.dumps({'v': 1, 'type': 'waiting.started', 'payload': {'at': 1}}))
    page.locator('.subtitle.waiting', has_text='Le MJ réfléchit…').wait_for()
    table.socket.send(json.dumps({'v': 1, 'type': 'waiting.text', 'payload': {'element_id': 'prepared/w1', 'text': 'La brume s’épaissit…',
                                                                             'duration_ms': 3000, 'at': 2}}))
    page.locator('.subtitle.waiting', has_text='La brume s’épaissit…').wait_for()
    table.socket.send(json.dumps({'v': 1, 'type': 'waiting.stopped', 'payload': {'at': 3}}))
    table.push('agent.narration', {'data': {'text': 'La porte cède sous vos coups.'}}, 8)
    page.locator('.subtitle', has_text='La porte cède').wait_for()
    assert page.locator('.subtitle.waiting').count() == 0
    assert not table.errors, table.errors
    page.close()
