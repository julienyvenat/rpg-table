"""« Prépare-toi » (lot 3, OT-1 à OT-3) face au VRAI service gm-agents en mémoire, et télé rattachée par code (P-5).

Côté gm-agents : app FastAPI, `TableBridge` et receipts réels (fournisseur `fake`), reliés par un transport ASGI.
Remplacés : le hub (contexte de session et appartenance, modifiables pour simuler un retardataire), la lecture de
fiche côté table et l'identité machine. Nécessite rpg-gm-agents installé, sinon ignoré.
"""
import asyncio
from copy import deepcopy
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from rpg_table.agents import Agents
from rpg_table.auth import scope
from rpg_table.errors import TableError
from rpg_table.hub import AuthorizedContext
from rpg_table.browser import ALPHABET, normalize_code
from rpg_table.preparation import Preparation, PrepareCommand
from rpg_table.realtime import Rooms
from rpg_table.store import Store

CAMPAIGN, UNIVERSE, EDITION = 'campaign/demo', 'codex:universe/aria', 'dnd5e-srd-5.2.1'
RID = str(uuid.uuid4())


class Hub:
    """Hub double : un seul contexte de session, partagé avec le hub vu par gm-agents."""

    def __init__(self, state, roles):
        self.state, self.roles = state, roles
        self.context_reads = 0

    async def authorize(self, actor, session, rid, *, permission='state', gm=False, running=True):
        scope(actor, permission)
        role = actor['campaigns'].get(CAMPAIGN)
        if role is None or self.roles.get(actor['sub']) != role:
            raise TableError(404)
        if gm and role != 'gm':
            raise TableError(403)
        if running and self.state['session']['state'] != 'running':
            raise TableError(409)
        return AuthorizedContext(deepcopy(self.state) | {'role': role}, actor)

    async def owners(self, context, session, rid):
        return {p['character_ref']: p['user_id'] for p in self.state['participants'] if p.get('character_ref')}

    async def request(self, method, path, rid, *, params=None, json=None):
        self.context_reads += 1
        return deepcopy(self.state)

    async def membership(self, subject, campaign, rid):
        return SimpleNamespace(active=subject in self.roles, role=self.roles.get(subject))


class Sources:
    def __init__(self, names):
        self.names = names

    async def _token(self, service, rid, scopes=None, min_validity=0):
        return 'machine-token'

    async def character(self, ref, context, rid, *, owners=None):
        return {'name': self.names[ref], 'owner_sub': owners[ref]}


class Counting(httpx.ASGITransport):
    def __init__(self, app):
        super().__init__(app=app)
        self.calls, self.down = [], False

    async def handle_async_request(self, request):
        if self.down:
            raise httpx.ConnectError('gm-agents down')
        self.calls.append((request.method, request.url.path))
        return await super().handle_async_request(request)


@pytest.fixture
def world(tmp_path, monkeypatch):
    gm_agents = pytest.importorskip('rpg_gm_agents')
    from rpg_gm_agents.api.app import create_app
    from rpg_gm_agents.auth import Authenticator, Principal, StaticMembership
    from rpg_gm_agents.config import Limits, Settings
    from rpg_gm_agents.db import make_engine
    from rpg_gm_agents.llm.client import LLMClient
    from rpg_gm_agents.llm.fake import FakeProvider
    from rpg_gm_agents.mcp_clients.backend import CallableBackend
    from rpg_gm_agents.mcp_clients.tokens import StaticTokenProvider
    from rpg_gm_agents.services import build_services
    from rpg_gm_agents.testing.world import World
    assert gm_agents

    class MachineAuth(Authenticator):
        def __init__(self):
            super().__init__(None, issuer='x')

        async def principal(self, request):
            return Principal({'sub': 'service/table', 'token_use': 'service', 'scope': ['gm-agents:run'],
                'exp': int(time.time()) + 900, 'campaigns': {CAMPAIGN: 'gm'}})

    monkeypatch.setenv('GM_AGENTS_ALLOWED_HOSTS', 'testserver,testserver:*')
    table_id, host = str(uuid.uuid4()), 'user/' + str(uuid.uuid4())
    alice, bob = 'user/' + str(uuid.uuid4()), 'user/' + str(uuid.uuid4())
    sheets = World()
    ids = [sheets.characters.add_pc(name='Elarion'), sheets.characters.add_pc(name='Borin')]
    refs = ['characters:character/' + i for i in ids]
    for ident, owner in zip(ids, (alice, bob)):
        sheets.characters.sheets[ident].update(owner_sub=owner, universe_ref=UNIVERSE, edition_id=EDITION)
    state = {'session': {'id': 'session/' + table_id, 'state': 'open'}, 'campaign_ref': CAMPAIGN,
        'universe_ref': UNIVERSE, 'edition_id': EDITION, 'gm_type': 'ai', 'total': 0, 'participants': []}
    roles = {host: 'gm', alice: 'player', bob: 'player'}
    hub_http = httpx.MockTransport(lambda request: httpx.Response(200, json=state))
    membership = StaticMembership({(host, CAMPAIGN): 'gm', (alice, CAMPAIGN): 'player', (bob, CAMPAIGN): 'player',
        ('service/table', CAMPAIGN): 'gm'})
    membership._url, membership._transport = 'http://localhost:9', hub_http
    membership._tokens = StaticTokenProvider({'rpg-hub': 'hub-token'})
    settings = Settings(provider='fake', env='dev', limits=Limits(max_tokens_per_turn=100_000,
        max_tokens_per_session=1_000_000, max_eur_per_turn=1.0, max_eur_per_session=10.0))
    table_mcp = CallableBackend(lambda tool, args, token: {'session_id': table_id, 'campaign_ref': CAMPAIGN,
        'universe_ref': UNIVERSE, 'edition_id': EDITION, 'session_state': 'running'})
    services = build_services(settings=settings, llm=LLMClient(FakeProvider([]), settings),
        backends={'rules': sheets.rules, 'characters': sheets.chars, 'codex': sheets.codex, 'media': sheets.media,
            'table': table_mcp},
        tokens=StaticTokenProvider({a: 'T' for a in ('rpg-rules', 'rpg-characters', 'rpg-codex', 'rpg-media',
            'rpg-table')}), membership=membership, auth=MachineAuth(), engine=make_engine('sqlite://'),
        enable_planned=False)
    transport = Counting(create_app(services))
    from rpg_table.agent_client import AgentClient
    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))
    hub = Hub(state, roles)
    names = {refs[0]: 'Elarion', refs[1]: 'Borin'}
    rooms = Rooms(None, hub, store, Sources(names))
    agents = Agents(rooms, AgentClient(SimpleNamespace(gm_agents_origin='http://testserver'), Sources(names),
        transport=transport))
    preparation = Preparation(agents, 'http://table.test/tv')
    rooms.preparation = preparation

    def actor(sub, role):
        return {'sub': sub, 'exp': time.time() + 900, 'token_use': 'user', 'campaigns': {CAMPAIGN: role},
            'scope': ['table:read', 'table:state', 'table:write']}

    def join(index):
        user = (alice, bob)[index]
        state['participants'].append({'role': 'player', 'user_id': user, 'character_ref': refs[index]})
        state['total'] = len(state['participants'])

    value = SimpleNamespace(table=table_id, state=state, refs=refs, store=store, hub=hub, agents=agents,
        preparation=preparation, transport=transport, host=actor(host, 'gm'), alice=actor(alice, 'player'),
        join=join, services=services, rooms=rooms)
    yield value
    store.engine.dispose()


def prepare(w, who=None):
    return asyncio.run(w.preparation.prepare(who or w.host, w.table, PrepareCommand(), RID))


def creations(w):
    return [c for c in w.transport.calls if c == ('POST', '/api/v1/sessions')]


def test_prepare_in_lobby_creates_room_then_waits_for_start(world):
    result = prepare(world)
    assert result['table_ready'] and result['status'] == 'pending' and result['ai_gm'] == 'waiting_start'
    # P-5 : plus de code à saisir sur la télé ; le salon donne seulement l'adresse à ouvrir sur elle.
    assert 'tv_code' not in result and result['tv_url'] == 'http://table.test/tv' and not world.transport.calls
    world.state['session']['state'] = 'running'
    assert prepare(world)['ai_gm'] == 'waiting_players'  # P-4 : il faut au moins un joueur prêt
    assert not world.transport.calls


def test_prepare_is_idempotent_and_only_redoes_what_is_missing(world):
    world.state['session']['state'] = 'running'
    world.join(0)
    first = prepare(world)
    assert first['status'] == 'ready' and first['ai_gm'] == 'connected' and first['roster'] == [world.refs[0]]
    link = world.store.agent_link(world.table)
    assert link.status == 'ready' and len(creations(world)) == 1
    for _ in range(3):
        again = prepare(world)
        assert again['status'] == 'ready' and again['roster'] == first['roster']
    assert len(creations(world)) == 1  # jamais de seconde session MJ
    assert world.store.agent_link(world.table).gm_session_id == link.gm_session_id


def test_player_connection_finishes_preparation_without_host(world):
    """OT-3 : l'hôte a demandé la préparation avant le démarrage ; la connexion du joueur branche le MJ IA."""
    prepare(world)
    world.state['session']['state'] = 'running'
    world.join(0)
    asyncio.run(world.rooms.resume_preparation(world.alice, world.table, {}))
    row = world.preparation.get(world.table)
    assert row.status == 'ready' and row.ai_gm == 'connected' and len(creations(world)) == 1
    # Le MJ IA a été créé au nom de l'hôte mémorisé, jamais du joueur.
    assert world.store.agent_link(world.table).actor_sub == world.host['sub']
    asyncio.run(world.rooms.resume_preparation(world.alice, world.table, {}))
    assert len(creations(world)) == 1


def test_resume_does_nothing_if_the_host_never_asked(world):
    world.state['session']['state'] = 'running'
    world.join(0)
    assert asyncio.run(world.preparation.resume(world.table, RID, world.refs[0])) is None
    assert world.preparation.get(world.table) is None and not world.transport.calls


def test_late_joiner_is_added_to_the_ai_gm_roster(world):
    world.state['session']['state'] = 'running'
    world.join(0)
    prepare(world)
    world.join(1)  # P-4 : retardataire
    view = asyncio.run(world.preparation.resume(world.table, RID, world.refs[1]))
    assert view['status'] == 'ready' and view['roster'] == sorted(world.refs)
    assert len(creations(world)) == 1
    assert ('POST', f'/api/v1/sessions/{world.store.agent_link(world.table).gm_session_id}/roster/sync') in world.transport.calls
    syncs = len(world.transport.calls)
    assert asyncio.run(world.preparation.resume(world.table, RID, world.refs[1])) is None  # déjà connu : rien
    assert len(world.transport.calls) == syncs


def test_unavailable_gm_agents_is_reported_then_retry_succeeds(world):
    world.state['session']['state'] = 'running'
    world.join(0)
    world.transport.down = True
    failed = prepare(world)
    assert failed['status'] == 'failed' and failed['ai_gm'] == 'failed' and failed['error_code'] == 'service_unavailable'
    assert failed['table_ready']  # la salle, elle, est prête
    world.transport.down = False
    retried = prepare(world)  # bouton « Réessayer » du salon
    assert retried['status'] == 'ready' and retried['ai_gm'] == 'connected' and len(creations(world)) == 1


def test_lost_creation_response_is_recovered_without_second_session(world):
    world.state['session']['state'] = 'running'
    world.join(0)
    prepare(world)
    gm_session = world.store.agent_link(world.table).gm_session_id
    # Simule une réponse perdue : le lien local est resté « pending » alors que gm-agents a créé la session.
    from sqlmodel import Session
    from rpg_table.actions import AgentLink
    with Session(world.store.engine) as db:
        row = db.get(AgentLink, world.table)
        row.status, row.gm_session_id = 'pending', None
        db.add(row); db.commit()
    world.preparation.save(world.table, status='pending')
    assert prepare(world)['status'] == 'ready'
    assert world.store.agent_link(world.table).gm_session_id == gm_session and len(creations(world)) == 1


def test_only_the_host_gm_user_may_prepare(world):
    with pytest.raises(TableError) as error:
        prepare(world, world.alice)
    assert error.value.status == 403
    machine = world.host | {'token_use': 'service'}
    with pytest.raises(TableError) as error:
        prepare(world, machine)
    assert error.value.status == 403
    assert world.preparation.get(world.table) is None


def test_human_gm_table_needs_no_ai(world):
    world.state['gm_type'] = 'human'
    world.state['session']['state'] = 'running'
    result = prepare(world)
    assert result['status'] == 'ready' and result['ai_gm'] == 'not_needed' and not world.transport.calls


@pytest.mark.parametrize('raw,expected', [('4f7k2m', '4F7K2M'), (' k7 m9 x3 ', 'K7M9X3'), ('ab-c2-de', 'ABC2DE')])
def test_code_normalization(raw, expected):
    assert normalize_code(raw) == expected


@pytest.mark.parametrize('raw', ['', 'ABCD', 'ABCDE', 'ABCDE23', 'ABCD10', 'ABCDEO', None])
def test_code_rejects_ambiguous_or_wrong_length(raw):
    assert normalize_code(raw) is None


# ---- télé rattachée par l'hôte (P-5), au niveau HTTP ; l'API hôte est dans test_tv_pairing.py ----

@pytest.fixture
def tv_app(tmp_path):
    from rpg_table.api.app import create_app
    from rpg_table.config import Settings
    origin = 'http://127.0.0.1:8090'
    session = str(uuid.uuid4())
    context = {'session': {'id': 'session/' + session, 'state': 'running', 'name': 'Le phare'},
        'campaign_ref': CAMPAIGN, 'universe_ref': UNIVERSE, 'edition_id': EDITION, 'gm_type': 'ai',
        'total': 0, 'participants': []}
    app = create_app(Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'), development=True,
        allowed_origins=(origin,), hub_origin='http://127.0.0.1:8091'))

    async def request(method, path, rid, *, params=None, json=None):
        return deepcopy(context)
    app.state.hub.request = request
    app.state.preparation.reserve(session, CAMPAIGN, 'user/' + str(uuid.uuid4()), 'fr')
    app.state.store.create(session, CAMPAIGN)
    return app, origin, session, context


def shown_code(page):
    import re
    found = re.search(r'class="tv-code"[^>]*>([A-Z0-9]{6})<', page.text)
    assert found, page.text
    return found[1]


def test_tv_shows_a_code_then_only_reads_the_public_view_of_its_session(tv_app):
    app, origin, session, context = tv_app
    browser = app.state.browser
    with TestClient(app, base_url=origin) as client:
        assert client.get('/sessions/' + session + '/tv', follow_redirects=False).headers['location'].startswith('/auth/login')
        page = client.get('/tv')
        code = shown_code(page)
        assert set(code) <= set(ALPHABET) and 'httponly' in page.headers['set-cookie'].lower()
        assert '<svg' in page.text and 'http-equiv="refresh"' in page.text and 'saisissez <strong>' + code in page.text
        assert shown_code(client.get('/tv')) == code  # rafraîchissement : même télé, même code
        # En attente : aucune lecture possible.
        assert client.get('/auth/me').status_code == 401
        assert client.get(f'/api/v1/sessions/{session}/state').status_code == 401
        assert client.get('/sessions/' + session + '/tv', follow_redirects=False).headers['location'] == '/tv'
        assert browser.attach_tv(session, code.lower(), 'user/host')['id']
        result = client.get('/tv', follow_redirects=False)
        assert result.status_code == 303 and result.headers['location'] == '/sessions/' + session + '/tv'
        assert client.get('/sessions/' + session + '/tv').status_code == 200
        me = client.get('/auth/me').json()
        assert me['tv'] is True and me['subject'].startswith('tv/')
        ctx = client.get(f'/api/v1/sessions/{session}/browser-context').json()
        assert ctx['tv'] and ctx['presence_ready'] and ctx['table_ready'] and ctx['role'] == 'player'
        assert client.get(f'/api/v1/sessions/{session}/state').status_code == 200
        assert browser.tv_pairings(session)[0]['last_seen_at'] is not None
        assert client.post(f'/api/v1/sessions/{session}/heartbeat', json={},
            headers={'Origin': origin, 'X-CSRF-Token': me['csrf_token']}).json()['status'] == 'present'
        # Lecture seule : aucune écriture, aucun point MJ ni hôte, aucune autre session.
        headers = {'Origin': origin, 'X-CSRF-Token': me['csrf_token']}
        assert client.post(f'/api/v1/sessions/{session}/chat', json={'operation_id': str(uuid.uuid4()), 'text': 'x'},
            headers=headers).status_code == 403
        assert client.post(f'/api/v1/sessions/{session}/prepare', json={}, headers=headers).status_code == 403
        assert client.get(f'/api/v1/sessions/{session}/prepare').status_code == 403
        assert client.get(f'/api/v1/sessions/{session}/tv-pairings').status_code == 403
        assert client.post(f'/api/v1/sessions/{session}/tv-pairings', json={'code': 'ABCDEF'}, headers=headers).status_code == 403
        other = str(uuid.uuid4())
        assert client.get(f'/api/v1/sessions/{other}/state').status_code == 403
        assert client.get('/sessions/' + other + '/tv', follow_redirects=False).status_code == 303
        # Partie close : la TV n'a plus rien à afficher.
        context['session']['state'] = 'closed'
        assert client.get(f'/api/v1/sessions/{session}/state').status_code == 404


def test_tv_code_unknown_expired_and_brute_force(tv_app, monkeypatch):
    app, origin, session, context = tv_app
    browser = app.state.browser
    with TestClient(app, base_url=origin) as client:
        code = shown_code(client.get('/tv'))
        wrong = next(c * 6 for c in ALPHABET if c * 6 != code)
        for value in (wrong, code[:4], 'nope', ''):  # ES-5 : quatre caractères ne suffisent plus
            with pytest.raises(TableError) as error:
                browser.attach_tv(session, value, 'user/host')
            assert (error.value.status, error.value.code) == (404, 'tv_code_unknown')
        # Code expiré : 5 minutes sans rafraîchissement de la page (ES-4 : « quelques minutes »).
        assert browser.tv_code_lifetime == 300 and len(code) == 6
        now = time.time()
        monkeypatch.setattr('rpg_table.browser.time', lambda: now + browser.tv_code_lifetime + 1)
        with pytest.raises(TableError) as error:
            browser.attach_tv(session, code, 'user/host')
        assert error.value.code == 'tv_code_unknown'
        monkeypatch.setattr('rpg_table.browser.time', time.time)
        fresh = shown_code(client.get('/tv'))
        # 10 échecs par minute et par session, puis 429 même pour le bon code ; une autre session n'est pas gênée.
        for _ in range(9):  # l'échec du code expiré compte aussi (les plus anciens ont « vieilli » d'une minute)
            with pytest.raises(TableError):
                browser.attach_tv(session, wrong, 'user/host')
        with pytest.raises(TableError) as error:
            browser.attach_tv(session, fresh, 'user/host')
        assert error.value.status == 429
        assert browser.attach_tv(str(uuid.uuid4()), fresh, 'user/other-host')['id']


def test_code_guessing_is_also_bounded_per_host_and_globally(tv_app):
    app, origin, session, context = tv_app
    browser = app.state.browser
    with TestClient(app, base_url=origin) as client:
        code = shown_code(client.get('/tv'))
        wrong = next(c * 6 for c in ALPHABET if c * 6 != code)
        # Un même hôte qui change de session à chaque essai reste borné à 10 échecs par minute.
        for _ in range(10):
            with pytest.raises(TableError) as error:
                browser.attach_tv(str(uuid.uuid4()), wrong, 'user/greedy')
            assert error.value.status == 404
        with pytest.raises(TableError) as error:
            browser.attach_tv(str(uuid.uuid4()), code, 'user/greedy')
        assert error.value.status == 429
        # Beaucoup d'hôtes et de sessions : 100 échecs par minute pour tout le service.
        for index in range(90):
            with pytest.raises(TableError) as error:
                browser.attach_tv(str(uuid.uuid4()), wrong, f'user/{index % 9}')
            assert error.value.status == 404
        with pytest.raises(TableError) as error:
            browser.attach_tv(session, code, 'user/honest')
        assert error.value.status == 429


def test_tv_code_rotates_every_five_minutes_even_while_refreshed(tv_app, monkeypatch):
    app, origin, session, context = tv_app
    browser = app.state.browser
    start = time.time()
    with TestClient(app, base_url=origin) as client:
        code = shown_code(client.get('/tv'))
        monkeypatch.setattr('rpg_table.browser.time', lambda: start + 150)
        assert shown_code(client.get('/tv')) == code  # rafraîchie : la télé vit, même code
        monkeypatch.setattr('rpg_table.browser.time', lambda: start + browser.tv_code_lifetime + 1)
        rotated = shown_code(client.get('/tv'))
        assert rotated != code
        with pytest.raises(TableError) as error:
            browser.attach_tv(session, code, 'user/host')
        assert error.value.code == 'tv_code_unknown'
        assert browser.attach_tv(session, rotated, 'user/host')['id']


def test_pending_tvs_are_evicted_oldest_first_never_attached_ones(tv_app, monkeypatch):
    app, origin, session, context = tv_app
    browser = app.state.browser
    monkeypatch.setattr(browser, 'max_pending_tvs', 3)
    attached = TestClient(app, base_url=origin)  # second navigateur, sans relancer le cycle de vie de l'app
    with TestClient(app, base_url=origin) as client:
        assert browser.attach_tv(session, shown_code(attached.get('/tv')), 'user/host')['id']
        codes = []
        for _ in range(5):
            client.cookies.clear()
            response = client.get('/tv')
            assert response.status_code == 200  # jamais 503 : la plus ancienne en attente laisse sa place
            codes.append(shown_code(response))
        with browser.db() as db:
            rows = db.execute('SELECT code, session_id FROM browser_tv_device').fetchall()
        assert sorted(r['code'] for r in rows if r['session_id'] is None) == sorted(codes[-3:])
        assert [r['session_id'] for r in rows if r['session_id']] == [session]
        assert attached.get('/tv', follow_redirects=False).headers['location'] == f'/sessions/{session}/tv'


def test_closed_session_sends_the_tv_back_to_a_new_code(tv_app):
    app, origin, session, context = tv_app
    browser = app.state.browser
    with TestClient(app, base_url=origin) as client:
        code = shown_code(client.get('/tv'))
        browser.attach_tv(session, code, 'user/host')
        assert client.get('/tv', follow_redirects=False).status_code == 303
        context['session']['state'] = 'closed'
        assert client.get(f'/api/v1/sessions/{session}/browser-context').status_code == 404  # le front revient sur /tv
        page = client.get('/tv', follow_redirects=False)
        assert page.status_code == 200 and shown_code(page) != code
        assert browser.tv_pairings(session) == []
        assert client.get(f'/api/v1/sessions/{session}/state').status_code == 401


def test_new_tvs_are_bounded_per_address(tv_app):
    app, origin, session, context = tv_app
    with TestClient(app, base_url=origin) as client:
        statuses = []
        for _ in range(12):
            client.cookies.clear()
            statuses.append(client.get('/tv').status_code)
        assert statuses[:10] == [200] * 10 and statuses[-1] == 429


def test_ai_gm_reads_the_previous_recap_from_the_real_gm_agents(world):
    """Mémoire de campagne, lot 2 (MC-10) : le résumé joueurs de la séance précédente, gardé par rpg-gm-agents, est lu
    d'office dès que le MJ IA est branché, par la vraie route `/recap` (délégation de la table, scope gm-agents:run)."""
    from sqlmodel import Session, select
    from rpg_gm_agents.agents import recap
    from rpg_gm_agents.config import Limits
    from rpg_gm_agents.db import CampaignRecap, GameSession
    from rpg_gm_agents.llm.budget import SessionBudget
    from rpg_gm_agents.llm.client import LLMClient
    from rpg_gm_agents.llm.reactive import ReactiveFakeProvider
    from rpg_table.actions import Activity
    from rpg_table.recap import EVENT, Recaps
    secret = 'Le gardien est le chef du culte.'
    with Session(world.services.engine) as db:
        previous = GameSession(campaign_ref=CAMPAIGN, universe_ref=UNIVERSE, edition_id=EDITION, owner_sub=world.host['sub'],
                               status='closed', lang='fr')
        db.add(previous)
        db.commit()
        previous_id = previous.id
    world.services.memory.append(previous_id, 'gm', 'Vous quittez le port à l’aube.', visibility='all')
    world.services.memory.append(previous_id, 'gm', secret, visibility='gm')
    # Résumé joueurs rédigé par le faux fournisseur réactif sur la vue joueurs de la séance précédente (§13).
    llm = LLMClient(ReactiveFakeProvider(), world.services.settings)
    budget = SessionBudget(Limits(100_000, 100_000, 1.0, 1.0)).open_turn()
    text = asyncio.run(recap.player_recap(llm, world.services.memory.context(previous_id, 'player'), budget, lang='fr'))
    assert text.startswith('Précédemment dans la campagne') and secret not in text
    with Session(world.services.engine) as db:
        db.add(CampaignRecap(session_id=previous_id, campaign_ref=CAMPAIGN, hub_session_id=str(uuid.uuid4()), lang='fr',
                             text=text))
        db.commit()
    world.rooms.agents, world.rooms.recaps = world.agents, Recaps(world.rooms)
    world.state['session']['state'] = 'running'
    world.join(0)
    assert prepare(world)['ai_gm'] == 'connected'
    prepare(world)
    with Session(world.store.engine) as db:
        rows = db.exec(select(Activity).where(Activity.session_id == world.table, Activity.type == EVENT)).all()
    assert [(row.payload['text'], row.visibility) for row in rows] == [(text, 'public')]
    gm_session = world.store.agent_link(world.table).gm_session_id
    assert world.transport.calls.count(('GET', f'/api/v1/sessions/{gm_session}/recap')) == 1


def test_a_scene_change_reaches_the_real_gm_agents_memory(world):
    """Mémoire, lot 1 (MC-2) : le changement de titre de scène est une fin de scène pour l'IA de mémoire du MJ IA."""
    from rpg_table.memory_notices import MemoryNotices
    from rpg_table.table_modes import NotesUpdate
    world.rooms.agents, world.rooms.memory_notices = world.agents, MemoryNotices(world.rooms)
    world.state['session']['state'] = 'running'
    world.join(0)
    assert prepare(world)['ai_gm'] == 'connected'
    gm_session = world.store.agent_link(world.table).gm_session_id

    async def change(title):
        version = world.store.snapshot(world.table, CAMPAIGN, role='gm')['version']
        await world.rooms.display(world.host, world.table, NotesUpdate.model_validate({'operation_id': str(uuid.uuid4()),
            'expected_version': version, 'scene': {'title': title}}), RID, action='notes.update')
        await world.rooms.memory_notices.drain()
        await world.services.campaign_memory.drain()  # relevé de gm-agents en tâche de fond, dans la même boucle
    asyncio.run(change('Le quai'))
    asyncio.run(change('Le phare'))
    assert world.transport.calls.count(('POST', f'/api/v1/sessions/{gm_session}/memory/scene-end')) == 2
    assert world.services.campaign_memory.status(gm_session)['scene_ref'] == 'Le phare'


def test_the_host_stand_in_retries_for_the_remembered_host(world):
    """Messages d'erreur guidés, ME-16 : l'hôte est parti, son remplaçant appuie sur « Réessayer ». La préparation est
    rejouée au nom de l'hôte mémorisé, jamais du remplaçant ; un joueur qui n'est pas le remplaçant est refusé."""
    world.state['session']['state'] = 'running'
    world.join(0)
    world.transport.down = True
    assert prepare(world)['status'] == 'failed'
    world.transport.down = False
    with pytest.raises(TableError) as error:
        prepare(world, world.alice)
    assert error.value.status == 403
    retried = asyncio.run(world.preparation.prepare(world.alice, world.table, PrepareCommand(), RID, stand_in=True))
    assert retried == {'status': 'ready', 'ai_gm': 'connected', 'error_code': None}  # ni code TV ni personnages
    assert len(creations(world)) == 1
    assert world.store.agent_link(world.table).actor_sub == world.host['sub']
    assert world.preparation.get(world.table).host_sub == world.host['sub']


def test_a_stand_in_cannot_prepare_a_table_the_host_never_asked_for(world):
    with pytest.raises(TableError) as error:
        asyncio.run(world.preparation.prepare(world.alice, world.table, PrepareCommand(), RID, stand_in=True))
    assert error.value.status == 403 and world.preparation.get(world.table) is None
