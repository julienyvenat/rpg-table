"""Deux joueurs humains simulés, un vrai MJ IA (rpg-gm-agents) branché sur le fournisseur `fake`.

Code réel des deux côtés : `rpg_table.agents.Agents` (file durable enqueue/drain), `rpg_table.agent_client.AgentClient`,
`rpg_table.store.Store` d'un côté ; app FastAPI, `TableBridge`, `TurnService`, `SessionMemory` de rpg-gm-agents de
l'autre, reliés par un transport ASGI en mémoire. Seuls sont remplacés : le hub (contexte de table et appartenance),
la lecture de fiche côté table, l'identité (jeton machine « service/table ») et le MCP de dés de la table (non appelé
ici : tours de jeu de rôle sans jet). Aucune file n'est recodée ici : on s'appuie sur celle de `Agents`.

Nécessite rpg-gm-agents installé (`pip install -e ../rpg-gm-agents`), sinon les tests sont ignorés.
"""
import asyncio
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest

pytest.importorskip('rpg_gm_agents')

from rpg_gm_agents.api.app import create_app  # noqa: E402
from rpg_gm_agents.auth import Authenticator, Principal, StaticMembership  # noqa: E402
from rpg_gm_agents.config import Limits, Settings  # noqa: E402
from rpg_gm_agents.db import make_engine  # noqa: E402
from rpg_gm_agents.llm.client import LLMClient  # noqa: E402
from rpg_gm_agents.llm.fake import FakeProvider  # noqa: E402
from rpg_gm_agents.mcp_clients.backend import CallableBackend  # noqa: E402
from rpg_gm_agents.mcp_clients.tokens import StaticTokenProvider  # noqa: E402
from rpg_gm_agents.services import build_services  # noqa: E402
from rpg_gm_agents.testing.world import World  # noqa: E402

from rpg_gm_agents.db import Turn  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from rpg_table.actions import Activity, ActionCommand, AgentAction, AgentSetup  # noqa: E402
from rpg_table.agent_client import AgentClient  # noqa: E402
from rpg_table.agents import Agents  # noqa: E402
from rpg_table.errors import TableError  # noqa: E402
from rpg_table.realtime import Rooms  # noqa: E402
from rpg_table.store import Store  # noqa: E402
from tests.test_agents import Hub  # noqa: E402  (double du hub déjà utilisé par les tests de file)

CAMPAIGN, UNIVERSE, EDITION = 'campaign/demo', 'codex:universe/aria', 'dnd5e-srd-5.2.1'
RID = str(uuid.uuid4())
ROLEPLAY = {'intent': 'roleplay', 'summary': 'dialogue', 'target': None, 'action_type': 'dialogue'}


class MachineAuth(Authenticator):
    """Identité : tout porteur est le client machine de la table (jeton long, scope gm-agents:run)."""

    def __init__(self):
        super().__init__(None, issuer='x')

    async def principal(self, request):
        return Principal({'sub': 'service/table', 'token_use': 'service', 'scope': ['gm-agents:run'],
            'exp': int(time.time()) + 900, 'campaigns': {CAMPAIGN: 'gm'}})


class Sheets:
    async def character(self, ref, context, rid, *, owners=None):
        return {'name': self.names[ref], 'owner_sub': owners[ref]}


class Sources(Sheets):
    """Côté table : `_token` (jeton machine pour gm-agents) et lecture de fiche."""

    def __init__(self, names):
        self.names = names

    async def _token(self, service, rid, scopes=None, min_validity=0):
        return 'machine-token'


@pytest.fixture
def duo(tmp_path, monkeypatch):
    monkeypatch.setenv('GM_AGENTS_ALLOWED_HOSTS', 'testserver,testserver:*')
    table_id, gm_user = str(uuid.uuid4()), 'user/' + str(uuid.uuid4())
    alice, bob = 'user/' + str(uuid.uuid4()), 'user/' + str(uuid.uuid4())
    world = World()
    ids = [world.characters.add_pc(name='Elarion'), world.characters.add_pc(name='Borin')]
    refs = ['characters:character/' + i for i in ids]
    owners = {refs[0]: alice, refs[1]: bob}
    for ident, ref in zip(ids, refs):
        world.characters.sheets[ident].update(owner_sub=owners[ref], universe_ref=UNIVERSE, edition_id=EDITION)
    hub_state = {'session': {'id': 'session/' + table_id, 'state': 'running'}, 'campaign_ref': CAMPAIGN,
        'universe_ref': UNIVERSE, 'edition_id': EDITION, 'gm_type': 'ai', 'total': 2,
        'participants': [{'role': 'player', 'user_id': alice, 'character_ref': refs[0]},
                         {'role': 'player', 'user_id': bob, 'character_ref': refs[1]}]}
    hub_http = httpx.MockTransport(lambda request: httpx.Response(200, json=hub_state))

    membership = StaticMembership({(alice, CAMPAIGN): 'player', (bob, CAMPAIGN): 'player',
        (gm_user, CAMPAIGN): 'gm', ('service/table', CAMPAIGN): 'gm'})
    membership._url, membership._transport = 'http://localhost:9', hub_http
    membership._tokens = StaticTokenProvider({'rpg-hub': 'hub-token'})

    settings = Settings(provider='fake', env='dev', limits=Limits(max_tokens_per_turn=100_000,
        max_tokens_per_session=1_000_000, max_eur_per_turn=1.0, max_eur_per_session=10.0))
    provider = FakeProvider([])
    table_mcp = CallableBackend(lambda tool, args, token: {'session_id': table_id, 'campaign_ref': CAMPAIGN,
        'universe_ref': UNIVERSE, 'edition_id': EDITION, 'session_state': 'running'})
    services = build_services(settings=settings, llm=LLMClient(provider, settings),
        backends={'rules': world.rules, 'characters': world.chars, 'codex': world.codex, 'media': world.media,
            'table': table_mcp},
        tokens=StaticTokenProvider({a: 'T' for a in ('rpg-rules', 'rpg-characters', 'rpg-codex', 'rpg-media',
            'rpg-table')}), membership=membership, auth=MachineAuth(), engine=make_engine('sqlite://'),
        enable_planned=False)
    gm_app = create_app(services)

    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))
    store.create(table_id, CAMPAIGN)
    hub = Hub(table_id, CAMPAIGN, owners)
    hub.context.update(universe_ref=UNIVERSE, edition_id=EDITION)
    names = {refs[0]: 'Elarion', refs[1]: 'Borin'}
    rooms = Rooms(None, hub, store, Sources(names))
    client = AgentClient(SimpleNamespace(gm_agents_origin='http://testserver'), Sources(names),
        transport=httpx.ASGITransport(app=gm_app))
    agents = Agents(rooms, client)

    def actor(sub, role):
        return {'sub': sub, 'exp': time.time() + 900, 'token_use': 'user', 'campaigns': {CAMPAIGN: role},
            'scope': ['table:read', 'table:state', 'table:write']}

    value = SimpleNamespace(table=table_id, refs=refs, provider=provider, services=services, store=store,
        agents=agents, client=client, gm=actor(gm_user, 'gm'), alice=actor(alice, 'player'), bob=actor(bob, 'player'))
    asyncio.run(agents.setup(value.gm, table_id, AgentSetup(operation_id=uuid.uuid4()), RID))
    yield value
    store.engine.dispose()


def say(ref, text):
    return ActionCommand(operation_id=uuid.uuid4(), character_ref=ref, text=text)


def narrate(provider, *texts):
    for text in texts:
        provider.push(ROLEPLAY, text)


def narrations(d, action):
    """Textes de narration publiés par le MJ IA pour une action, lus dans le journal réel de la table."""
    with Session(d.store.engine) as db:
        rows = db.exec(select(Activity).where(Activity.action_id == action.id, Activity.type == 'agent.narration')
            .order_by(Activity.seq)).all()
    return [row.payload['data']['text'] for row in rows]


def test_two_humans_one_ai_gm_answers_in_turn_through_real_queue(duo):
    d = duo
    d.expected = ["Le tavernier hoche la tête devant Elarion.", "Le garde recule d’un pas devant Borin."]
    narrate(d.provider, *d.expected)

    async def play():
        # Les deux joueurs parlent « en même temps » : les deux actions sont reçues avant tout traitement.
        a, b = await asyncio.gather(d.agents.enqueue(d.alice, d.table, say(d.refs[0], 'Bonjour tavernier.'), RID),
            d.agents.enqueue(d.bob, d.table, say(d.refs[1], 'Laissez-nous passer, garde.'), RID))
        await d.agents.drain(d.table)  # vraie boucle Agents.drain : un tour à la fois, ordre d'arrivée
        return a, b

    a, b = asyncio.run(play())
    first, second = sorted((d.store.get_action(d.table, v['action_id'][7:]) for v in (a, b)), key=lambda x: x.seq)
    assert first.status == second.status == 'completed'
    # Une réponse du MJ par joueur, rattachée à la bonne action, dans l'ordre de la file.
    assert narrations(d, first) == [d.expected[0]] and narrations(d, second) == [d.expected[1]]
    assert first.gm_turn_id != second.gm_turn_id and first.started_at <= second.started_at
    with Session(d.services.engine) as s:
        turns = s.exec(select(Turn).order_by(Turn.seq)).all()
    assert [t.status for t in turns] == ['completed', 'completed'] and [t.seq for t in turns] == [1, 2]
    assert {t.id for t in turns} == {first.gm_turn_id, second.gm_turn_id}
    # Mémoire de session partagée : au second tour, le MJ voit le tour du premier joueur.
    second_prompt = d.provider.requests[3].messages[-1].content
    assert 'player: Elarion: Bonjour tavernier.' in second_prompt and 'PLAYER Borin (data)' in second_prompt
    # Un rejeu de la même opération ne crée ni action ni tour de plus.
    cmd = say(d.refs[0], 'Encore.')
    asyncio.run(d.agents.enqueue(d.alice, d.table, cmd, RID))
    assert asyncio.run(d.agents.enqueue(d.alice, d.table, cmd, RID))['action_id'] == 'action/' + first_next(d, cmd)


def first_next(d, cmd):
    with Session(d.store.engine) as db:
        return db.exec(select(AgentAction).where(AgentAction.operation_id == str(cmd.operation_id))).one().id


def test_demo_transcript_alternates_players(duo, capsys):
    d = duo
    narrate(d.provider, 'MJ#1 : le tavernier sourit.', 'MJ#2 : le garde s\u2019\u00e9carte.', 'MJ#3 : la bi\u00e8re arrive.')
    script = (('Alice/Elarion', d.alice, d.refs[0], 'Une bi\u00e8re !'), ('Bob/Borin', d.bob, d.refs[1], 'Passage, garde !'),
        ('Alice/Elarion', d.alice, d.refs[0], 'Merci.'))

    async def play():
        ids = [(await d.agents.enqueue(who, d.table, say(ref, text), RID))['action_id'][7:] for _, who, ref, text in script]
        await d.agents.drain(d.table)
        return ids

    for (label, _, _, text), ident in zip(script, asyncio.run(play())):
        action = d.store.get_action(d.table, ident)
        assert action.status == 'completed'
        print(f'{label} : {text}  ->  {narrations(d, action)[0]}')
    lines = capsys.readouterr().out.strip().splitlines()
    assert [line.split('->')[1].strip().split(' :')[0] for line in lines] == ['MJ#1', 'MJ#2', 'MJ#3']
    with capsys.disabled():  # visible avec `pytest -s` : extrait de démonstration
        print('\n'.join(lines))


def test_gm_agents_refuses_second_simultaneous_turn_so_the_table_queue_is_required(duo):
    d = duo
    d.provider.delay = 0.3
    narrate(d.provider, 'Premier récit.')
    link = d.store.agent_link(d.table)

    def body(sub, ref, name):
        return {'subject_sub': sub, 'operation_id': str(uuid.uuid4()), 'actor': {'character_ref': ref, 'name': name},
            'text': 'Je parle.', 'lang': 'fr', 'mode': 'ai_gm'}

    async def consume(b):
        return [f async for f in d.client.stream(link.gm_session_id, b, RID)]

    async def race():
        return await asyncio.gather(consume(body(d.alice['sub'], d.refs[0], 'Elarion')),
            consume(body(d.bob['sub'], d.refs[1], 'Borin')), return_exceptions=True)

    results = asyncio.run(race())
    errors = [r for r in results if isinstance(r, TableError)]
    frames = [r for r in results if isinstance(r, list)]
    assert len(errors) == 1 and errors[0].status == 409
    assert len(frames) == 1 and frames[0][-1]['event'] == 'turn.completed'
