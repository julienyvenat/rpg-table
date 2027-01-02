"""Parcours navigateur de la mémoire de campagne du MJ (MC-5, MC-6) à 390 px, contre la table scriptée de test_modes_browser.
Le faux hub est une réponse scriptée de `/console/memory` : liste filtrée, correction, conflit de version (la saisie du
MJ reste), hub en panne. Côté joueur : ni volet ni requête. Les droits par rôle sont couverts par test_memoire.py.
"""
import json

import pytest

from tests.test_modes_browser import open_tool, ALICE, GM, SESSION, Table, browser, server, state, touch_targets_ok  # noqa: F401 (fixtures)

pytest.importorskip('playwright.sync_api')


def row(ident, kind, title, **extra):
    return {'id': 'memory/00000000-0000-4000-8000-00000000000' + ident, 'campaign_ref': 'campaign/x', 'session_ref': 'session/' + SESSION,
            'scene_ref': None, 'kind': kind, 'title': title, 'text': '', 'attitude': None, 'subject_ref': None, 'status': 'open',
            'lang': 'fr', 'key': None, 'source': 'ai', 'gm_corrected': False, 'removed': False, 'ai_pending': None,
            'created_by': 'service/gm-agents', 'updated_by': 'service/gm-agents', 'created_at': '2026-11-27T10:00:00Z',
            'updated_at': '2026-11-27T10:00:00Z', 'version': 1} | extra


class Memory:
    """Scripted /console/memory routes; records every write and can fail like the hub does."""

    def __init__(self, page):
        self.rows = [row('1', 'lead', 'La crypte sous l’église', text='Une clé manque.'), row('2', 'npc', 'Maëlle', attitude='hostile'),
                     row('3', 'fact', 'Le pont est piégé', gm_corrected=True, source='gm')]
        self.sent, self.down, self.conflict, self.queries = [], False, False, []
        page.route('**/api/v1/sessions/*/console/memory**', self.answer)

    def reply(self, route, status, body):
        route.fulfill(status=status, content_type='application/json', body=json.dumps(body))

    def answer(self, route):
        request = route.request
        if self.down:
            return self.reply(route, 503, {'error': {'code': 'service_unavailable'}})
        if request.method == 'GET':
            query = dict(item.split('=', 1) for item in request.url.split('?', 1)[1].split('&')) if '?' in request.url else {}
            self.queries.append(query)
            rows = [r for r in self.rows if 'kind' not in query or r['kind'] == query['kind']]
            return self.reply(route, 200, {'items': rows, 'total': len(rows), 'limit': 50, 'offset': 0})
        body = request.post_data_json
        self.sent.append((request.method, request.url.rsplit('/', 1)[1], body))
        if self.conflict:
            self.conflict = False
            self.rows[0] = row('1', 'lead', 'La crypte sous l’église', text='Une clé manque. (modifié ailleurs)', version=2, gm_corrected=True)
            return self.reply(route, 409, {'error': {'code': 'memory_version_conflict'}, 'current': self.rows[0]})
        target = next((r for r in self.rows if r['id'].endswith(request.url.rsplit('/', 1)[1])), None)
        if target is not None:
            target.update({k: v for k, v in body.items() if k not in ('expected_version', 'removed')}, gm_corrected=True, version=target['version'] + 1)
            if 'removed' in body:
                target['removed'] = body['removed']
        return self.reply(route, 200, target or row('9', body['kind'], body['title'], source='gm', gm_corrected=True))


def test_memoire_du_mj_a_390_px(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'gm', GM, state(gm=True), gm_type='human')
    memory = Memory(page)
    page.on('dialog', lambda dialog: dialog.accept())
    page.goto(f'{server}/sessions/{SESSION}')
    open_tool(page, 'Mémoire de campagne')  # YVE-554 : ☰ Outils
    panel = page.get_by_role('group', name='Mémoire de campagne').or_(page.locator('details.memory'))
    panel.get_by_text('Privé MJ').wait_for()
    assert not memory.queries  # rien n'est lu tant que le volet est fermé
    panel.locator('summary').click()
    panel.get_by_text('La crypte sous l’église').wait_for()
    assert panel.get_by_text('corrigé par le MJ').count() == 1 and panel.get_by_text('Hostile').count() == 1
    assert panel.get_by_text('Séance ' + SESSION[:8]).count() >= 1
    # Filtre par type : relayé au serveur.
    panel.get_by_role('button', name='PNJ et attitude').click()
    panel.get_by_text('La crypte sous l’église').wait_for(state='detached')
    assert panel.get_by_text('Maëlle').count() == 1 and memory.queries[-1]['kind'] == 'npc'
    panel.get_by_role('button', name='Tout').click()
    panel.get_by_text('La crypte sous l’église').wait_for()
    # Clore puis retirer, sans interrompre la partie.
    crypte = panel.locator('li', has_text='La crypte sous l’église')
    crypte.get_by_role('button', name='Clore').click()
    crypte.get_by_text('Clos').wait_for()
    assert memory.sent[-1][2] == {'expected_version': 1, 'status': 'closed'}
    # Conflit de version : la saisie reste, l'entrée est rechargée, le MJ est prévenu.
    crypte.get_by_role('button', name='Modifier').click()
    form = panel.get_by_role('form', name='Modifier')
    form.get_by_label('Titre').fill('La crypte oubliée')
    memory.conflict = True
    form.get_by_role('button', name='Enregistrer').click()
    form.get_by_role('alert').wait_for()
    assert 'a changé' in form.get_by_role('alert').inner_text()
    assert form.get_by_label('Titre').input_value() == 'La crypte oubliée'
    panel.get_by_text('modifié ailleurs').wait_for()
    form.get_by_role('button', name='Enregistrer').click()
    form.wait_for(state='detached')
    assert memory.sent[-1][2]['expected_version'] == 2 and memory.sent[-1][2]['title'] == 'La crypte oubliée'
    assert not [query for query in memory.queries if query.get('limit') == '200']  # la version vient du corps du 409
    # Ajout.
    panel.get_by_role('button', name='Ajouter une entrée').click()
    add = panel.get_by_role('form', name='Ajouter une entrée')
    add.get_by_label('Type').select_option('promise')
    add.get_by_label('Titre').fill('Rendre l’amulette')
    add.get_by_role('button', name='Enregistrer').click()
    add.wait_for(state='detached')
    sent = memory.sent[-1][2]
    assert sent['kind'] == 'promise' and sent['title'] == 'Rendre l’amulette' and len(sent['operation_id']) == 36 and 'acting_sub' not in sent
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert touch_targets_ok(page, 'details.memory button, details.memory select, details.memory input, details.memory textarea, details.memory summary')
    table.shot('memoire-mj-390')
    # Hub indisponible : message sobre, la partie continue.
    memory.down = True
    panel.get_by_role('button', name='Faits').click()
    panel.get_by_role('alert').get_by_text('momentanément indisponible').wait_for()
    assert page.locator('.gm-main:visible').is_visible()  # la partie continue (le récit reste monté sous l'outil)
    memory.down = False
    panel.get_by_role('button', name='Réessayer').click()
    panel.get_by_text('Le pont est piégé').wait_for()
    assert not [e for e in table.errors if '503' not in e], table.errors
    page.close()


def test_le_joueur_n_a_ni_volet_ni_requete_memoire(server, browser):
    page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
    table = Table(page, 'player', ALICE, state())
    asked = []
    page.on('request', lambda request: asked.append(request.url) if '/memory' in request.url else None)
    page.goto(f'{server}/sessions/{SESSION}')
    page.wait_for_load_state('networkidle')
    assert page.locator('details.memory').count() == 0 and 'Mémoire de campagne' not in page.content()
    assert not asked
    page.close()
