"""Mémoire de campagne, vue du MJ (lot 3, MC-5 et MC-6) face à un FAUX hub (rpg-hub#10 n'est pas fusionnée).

Le faux hub rejoue le contrat de `rpg_hub/api/memory.py` : liste filtrée, ajout idempotent, correction avec
`expected_version` (409 sur version périmée), retrait / restauration, entrée « corrigée par le MJ », 404 pour un non-MJ.
La vraie `Console.host` (autorité) et les vraies routes `attach_memory` sont utilisées ; seuls le hub et l'identité
sont remplacés. Hors sujet ici : la confidentialité par canal côté vrai hub, vérifiée par rôle ci-dessous.
"""
import copy
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from rpg_table.api.app import create_app
from rpg_table.auth import scope
from rpg_table.console import Console
from rpg_table.errors import TableError, envelope
from rpg_table.hub import AuthorizedContext, Hub
from rpg_table.memory import attach_memory

CAMPAIGN = 'campaign/' + str(uuid4())
OTHER = 'campaign/' + str(uuid4())
SESSION = str(uuid4())
GM, ALICE = 'user/' + str(uuid4()), 'user/' + str(uuid4())
ROLES = {GM: 'gm', ALICE: 'player'}
SERVICE = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['table:read', 'table:write'], 'campaigns': {CAMPAIGN: 'gm'}, 'exp': 9e9}
PRINCIPALS = {
    'gm': {'sub': GM, 'token_use': 'user', 'scope': ['table:read', 'table:write'], 'campaigns': {CAMPAIGN: 'gm'}, 'exp': 9e9},
    'alice': {'sub': ALICE, 'token_use': 'user', 'scope': ['table:read', 'table:write'], 'campaigns': {CAMPAIGN: 'player'}, 'exp': 9e9},
    'tv': {'sub': 'tv/x', 'token_use': 'tv', 'scope': ['table:read'], 'campaigns': {}, '_tv_session': SESSION, 'exp': 9e9},
    'ai': SERVICE,
    'outsider': {'sub': 'user/' + str(uuid4()), 'token_use': 'user', 'scope': ['table:read', 'table:write'], 'campaigns': {}, 'exp': 9e9},
}


def entry(kind='fact', title='Le pont est piégé', **extra):
    return {'id': 'memory/' + str(uuid4()), 'campaign_ref': CAMPAIGN, 'session_ref': None, 'scene_ref': None, 'kind': kind,
            'title': title, 'text': '', 'attitude': None, 'subject_ref': None, 'status': 'open', 'lang': 'fr', 'key': None,
            'source': 'ai', 'gm_corrected': False, 'removed': False, 'ai_pending': None, 'created_by': 'service/gm-agents',
            'updated_by': 'service/gm-agents', 'created_at': '2026-11-27T10:00:00Z', 'updated_at': '2026-11-27T10:00:00Z',
            'version': 1} | extra


class FakeHub:
    """Hub double : autorité de session (comme `Hub.authorize`) et mémoire en mémoire, avec ses erreurs."""

    def __init__(self):
        self.entries, self.calls, self.down, self.operations = {}, [], False, {}
        self.rooms_events = []

    def put(self, row):
        self.entries[row['id']] = row
        return row

    async def authorize(self, actor, session, rid, *, permission='state', gm=False, running=True):
        scope(actor, permission)
        if actor.get('token_use') == 'tv':
            raise TableError(403)
        role = actor['campaigns'].get(CAMPAIGN)
        if role not in ('gm', 'player'):
            raise TableError(404)
        if gm and role != 'gm' or actor['token_use'] == 'service' and role != 'gm':
            raise TableError(403)
        return AuthorizedContext({'campaign_ref': CAMPAIGN, 'session': {'id': 'session/' + session, 'state': 'running'}, 'role': role}, actor)

    async def request(self, method, path, rid, *, params=None, json=None, keep=()):
        self.calls.append((method, path, params, copy.deepcopy(json)))
        try:
            if self.down:
                raise TableError(503)
            return self.route(method, path, params or {}, json)
        except TableError as error:
            if error.status in keep:
                raise
            raise TableError(503) from None

    def route(self, method, path, params, body):
        parts = path.removeprefix('/api/v1/').split('/')
        if parts[0] == 'campaigns':
            if 'campaign/' + parts[1] != CAMPAIGN:
                raise TableError(404)
            if method == 'GET' and parts[3:] == ['overview']:
                return {'campaign_ref': CAMPAIGN, 'counts': {}}
            if method == 'GET':
                rows = [r for r in self.entries.values() if params.get('include_removed') == 'true' or not r['removed']]
                for name in ('kind', 'status'):
                    rows = [r for r in rows if name not in params or r[name] == params[name]]
                if 'corrected' in params:
                    rows = [r for r in rows if r['gm_corrected'] == (params['corrected'] == 'true')]
                if 'q' in params:
                    rows = [r for r in rows if params['q'].lower() in (r['title'] + r['text']).lower()]
                window = rows[int(params.get('offset', 0)):][:int(params.get('limit', 50))]
                return {'items': copy.deepcopy(window), 'total': len(rows), 'limit': int(params.get('limit', 50)), 'offset': int(params.get('offset', 0))}
            if body['acting_sub'] != GM:
                raise TableError(404)
            if body['operation_id'] in self.operations:
                return self.operations[body['operation_id']]
            row = entry(body['kind'], body['title'], text=body.get('text', ''), source='gm', gm_corrected=True,
                        created_by=GM, updated_by=GM, status=body.get('status', 'open'), attitude=body.get('attitude'),
                        session_ref=('session/' + body['session_id']) if body.get('session_id') else None)
            self.operations[body['operation_id']] = self.put(row)
            return copy.deepcopy(row)
        row = self.entries.get('memory/' + parts[1])
        if row is None:
            raise TableError(404)
        if method == 'GET':
            return copy.deepcopy(row)
        if body.pop('acting_sub') != GM:
            raise TableError(404)
        if body.pop('expected_version') != row['version']:
            raise TableError(409)
        row.update(body, gm_corrected=True, version=row['version'] + 1, updated_by=GM)
        return copy.deepcopy(row)


class Quiet:
    """Salle double : toute diffusion ou écriture d'événement serait enregistrée (la mémoire n'en fait aucune)."""

    def __init__(self, hub):
        self.hub, self.store, self.events, self.limited = hub, SimpleNamespace(snapshot=lambda *args, **kwargs: None), [], []

    def rate(self, sub):
        self.limited.append(sub)

    def broadcast(self, *args, **kwargs):
        self.events.append(args)


@pytest.fixture
def world():
    hub = FakeHub()
    rooms = Quiet(hub)
    app = FastAPI()

    @app.exception_handler(TableError)
    async def failed(request, error):
        return JSONResponse(envelope(error, 'rid'), status_code=error.status)

    async def actor(request):
        who = request.headers.get('x-test-actor')
        if who is None:
            raise TableError(401)
        return copy.deepcopy(PRINCIPALS[who])

    def query(request, allowed):
        if any(key not in allowed or len(request.query_params.getlist(key)) != 1 for key in request.query_params):
            raise TableError(422)

    @app.middleware('http')
    async def rid(request: Request, call_next):
        request.state.request_id = 'rid'
        return await call_next(request)

    attach_memory(app, rooms, actor, query, Console(rooms))
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, hub=hub, rooms=rooms)


def url(suffix=''):
    return f'/api/v1/sessions/{SESSION}/console/memory{suffix}'


def gm(world, method, suffix='', who='gm', **kwargs):
    return world.client.request(method, url(suffix), headers={'x-test-actor': who}, **kwargs)


def add_body(**extra):
    return {'operation_id': str(uuid4()), 'kind': 'promise', 'title': 'Rendre l’amulette au prêtre', 'text': 'Avant la fin du mois.'} | extra


# ---- lecture ----

def test_liste_par_type_filtres_et_pagination(world):
    for kind, title in (('fact', 'Le pont est piégé'), ('npc', 'Maëlle la forgeronne'), ('lead', 'La crypte sous l’église'),
                        ('place_missed', 'Le phare'), ('summary', 'Séance 1')):
        world.hub.put(entry(kind, title))
    world.hub.put(entry('fact', 'Ancien fait retiré', removed=True))
    page = gm(world, 'GET').json()
    assert page['total'] == 5 and {row['kind'] for row in page['items']} == {'fact', 'npc', 'lead', 'place_missed', 'summary'}
    assert [r['title'] for r in gm(world, 'GET', params={'kind': 'npc'}).json()['items']] == ['Maëlle la forgeronne']
    assert gm(world, 'GET', params={'q': 'crypte'}).json()['total'] == 1
    assert gm(world, 'GET', params={'include_removed': 'true'}).json()['total'] == 6
    assert gm(world, 'GET', params={'limit': 2, 'offset': 4}).json()['items'][0]['kind'] == 'summary'
    # Les filtres sont relayés tels quels au hub, sous le jeton de service.
    method, path, params, _ = world.hub.calls[-1]
    assert (method, path) == ('GET', '/api/v1/campaigns/' + CAMPAIGN.removeprefix('campaign/') + '/memory') and params == {'include_removed': 'false', 'limit': '2', 'offset': '4'}


def test_overview(world):
    assert gm(world, 'GET', '/overview').json()['campaign_ref'] == CAMPAIGN


def test_filtre_inconnu_ou_invalide_refuse(world):
    assert gm(world, 'GET', params={'kind': 'secret'}).status_code == 422
    assert gm(world, 'GET', params={'inconnu': '1'}).status_code == 422
    assert not world.hub.calls


def test_entree_d_une_autre_campagne_jamais_rendue(world):
    world.hub.put(entry() | {'campaign_ref': OTHER})
    assert gm(world, 'GET').status_code == 503


# ---- écriture ----

def test_ajout_par_le_mj_et_reessai_idempotent(world):
    body = add_body(attitude='friendly', kind='npc', title='Maëlle', session_id=str(uuid4()))
    first = gm(world, 'POST', json=body)
    assert first.status_code == 201 and first.json()['source'] == 'gm' and first.json()['gm_corrected'] is True
    # Le MJ est relayé au hub par `acting_sub`, l'opération rend un nouvel essai idempotent.
    sent = world.hub.calls[-1][3]
    assert sent['acting_sub'] == GM and sent['operation_id'] == body['operation_id'] and sent['attitude'] == 'friendly'
    again = gm(world, 'POST', json=body)
    assert again.json()['id'] == first.json()['id'] and len(world.hub.entries) == 1
    assert world.rooms.limited == [GM, GM]


def test_ajout_invalide_refuse_avant_le_hub(world):
    assert gm(world, 'POST', json=add_body(kind='secret')).status_code == 422
    assert gm(world, 'POST', json=add_body(title='')).status_code == 422
    assert gm(world, 'POST', json={'kind': 'fact', 'title': 'x'}).status_code == 422
    assert gm(world, 'POST', json=add_body(acting_sub=ALICE)).status_code == 422  # l'identité vient du jeton, jamais du corps
    assert not world.hub.calls


def test_correction_avec_version_et_protection(world):
    row = world.hub.put(entry('lead', 'La crypte'))
    done = gm(world, 'PATCH', '/' + row['id'].removeprefix('memory/'), json={'expected_version': 1, 'title': 'La crypte sous l’église', 'status': 'closed'})
    assert done.status_code == 200
    assert done.json()['title'] == 'La crypte sous l’église' and done.json()['status'] == 'closed'
    assert done.json()['gm_corrected'] is True and done.json()['version'] == 2
    # Seuls les champs envoyés changent, l'identité est ajoutée côté serveur.
    assert world.hub.calls[-1][3] == {'expected_version': 1, 'title': 'La crypte sous l’église', 'status': 'closed', 'acting_sub': GM}
    assert row['text'] == ''


def test_clore_rouvrir_retirer_restaurer(world):
    row = world.hub.put(entry('promise', 'Rendre l’amulette'))
    ident = '/' + row['id'].removeprefix('memory/')
    version = 1
    for change in ({'status': 'closed'}, {'status': 'open'}, {'removed': True}, {'removed': False}):
        done = gm(world, 'PATCH', ident, json={'expected_version': version} | change)
        assert done.status_code == 200, change
        version = done.json()['version']
        assert all(done.json()[key] == value for key, value in change.items())
    assert version == 5


def test_conflit_de_version_rend_l_entree_a_jour(world):
    row = world.hub.put(entry('npc', 'Maëlle'))
    ident = '/' + row['id'].removeprefix('memory/')
    assert gm(world, 'PATCH', ident, json={'expected_version': 1, 'text': 'Elle ment.'}).status_code == 200
    stale = gm(world, 'PATCH', ident, json={'expected_version': 1, 'title': 'Maëlle la forgeronne'})
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'memory_version_conflict'
    assert stale.json()['current']['version'] == 2 and stale.json()['current']['text'] == 'Elle ment.'
    assert row['title'] == 'Maëlle'
    # Le MJ rejoue avec la version rechargée.
    assert gm(world, 'PATCH', ident, json={'expected_version': 2, 'title': 'Maëlle la forgeronne'}).status_code == 200


def test_correction_d_une_entree_d_une_autre_campagne_refusee_sans_ecriture(world):
    row = world.hub.put(entry() | {'campaign_ref': OTHER})
    ident = '/' + row['id'].removeprefix('memory/')
    for body in ({'expected_version': 1, 'title': 'Piraté'}, {'expected_version': 1, 'removed': True}):
        response = gm(world, 'PATCH', ident, json=body)
        assert response.status_code == 404 and 'current' not in response.json()
    assert not [call for call in world.hub.calls if call[0] == 'PATCH']
    assert row['title'] == 'Le pont est piégé' and row['version'] == 1 and not row['removed']


def test_correction_invalide_ou_inconnue(world):
    row = world.hub.put(entry())
    ident = '/' + row['id'].removeprefix('memory/')
    assert gm(world, 'PATCH', ident, json={'title': 'x'}).status_code == 422  # expected_version obligatoire
    assert gm(world, 'PATCH', ident, json={'expected_version': 1, 'removed': 'oui'}).status_code == 422
    assert gm(world, 'PATCH', ident, json={'expected_version': 1, 'acting_sub': ALICE}).status_code == 422
    assert gm(world, 'PATCH', '/' + str(uuid4()), json={'expected_version': 1, 'text': 'x'}).status_code == 404


# ---- hub indisponible ----

def test_hub_en_panne_message_sobre_et_rien_ne_plante(world):
    row = world.hub.put(entry())
    world.hub.down = True
    ident = '/' + row['id'].removeprefix('memory/')
    for response in (gm(world, 'GET'), gm(world, 'GET', '/overview'), gm(world, 'POST', json=add_body()),
                     gm(world, 'PATCH', ident, json={'expected_version': 1, 'text': 'x'})):
        assert response.status_code == 503 and response.json()['error']['code'] == 'service_unavailable'
        assert 'hub' not in response.text.lower() and 'current' not in response.json()
    world.hub.down = False
    assert gm(world, 'GET').status_code == 200


# ---- confidentialité par rôle ----

@pytest.mark.parametrize('who,status', [('alice', 403), ('tv', 403), ('ai', 403), ('outsider', 403)])
def test_seul_le_mj_obtient_la_memoire_en_rest(world, who, status):
    row = world.hub.put(entry())
    ident = '/' + row['id'].removeprefix('memory/')
    for method, suffix, kwargs in (('GET', '', {}), ('GET', '/overview', {}), ('POST', '', {'json': add_body()}),
                                   ('PATCH', ident, {'json': {'expected_version': 1, 'text': 'x'}})):
        response = gm(world, method, suffix, who=who, **kwargs)
        assert response.status_code in (status, 404), (who, method, suffix)
        assert 'Le pont' not in response.text and 'items' not in response.json()
    assert world.hub.calls == [] and row['version'] == 1


def test_sans_jeton_401(world):
    assert world.client.get(url()).status_code == 401


def test_la_memoire_n_est_jamais_diffusee(world):
    row = world.hub.put(entry())
    gm(world, 'GET')
    gm(world, 'POST', json=add_body())
    gm(world, 'PATCH', '/' + row['id'].removeprefix('memory/'), json={'expected_version': 1, 'text': 'secret MJ'})
    assert world.rooms.events == []


def test_vraie_appli_routes_et_aucun_outil_mcp_memoire():
    """Les routes sont montées dans l'application ; aucun outil MCP ne l'expose (MCP = joueurs et MJ IA)."""
    app = create_app()
    paths = {route.path for route in app.routes}
    assert url('').replace(SESSION, '{ident}') in paths and url('/{entry}').replace(SESSION, '{ident}') in paths
    with TestClient(app, base_url='http://127.0.0.1') as client:
        headers = {'Accept': 'application/json, text/event-stream', 'Content-Type': 'application/json'}
        init = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18', 'capabilities': {},
                                                                           'clientInfo': {'name': 'test', 'version': '0'}}}
        assert client.post('/mcp', json=init, headers=headers).status_code == 200
        tools = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}, headers=headers).json()['result']['tools']
        assert not [tool['name'] for tool in tools if 'memor' in tool['name'] or 'memoire' in tool['name']]
        assert client.get(url(), headers={'Authorization': 'Bearer faux'}).status_code == 401


# ---- client hub réel : statuts conservés ou 503 ----

@pytest.mark.parametrize('status,keep,expected', [(409, (409,), 409), (404, (409,), 503), (422, (404, 422), 422), (500, (409,), 503)])
def test_hub_request_garde_les_statuts_demandes(status, keep, expected):
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json={'detail': 'secret du hub'}))
    hub = Hub(SimpleNamespace(hub_origin='https://hub.example', development=True), transport=transport)

    async def token(rid):
        return 'jeton'
    hub.service_token = token
    import asyncio
    with pytest.raises(TableError) as error:
        asyncio.run(hub.request('PATCH', '/api/v1/memory/x', 'rid', json={}, keep=keep))
    assert error.value.status == expected
