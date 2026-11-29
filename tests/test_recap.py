"""« Précédemment dans la campagne… » (CDC « Mémoire de campagne », lot 2 : MC-9 à MC-11 ; §13 « résumé lu d'office
avec le faux fournisseur réactif en MJ IA ; lecture au choix avec un MJ humain »).

rpg-gm-agents est remplacé par un client qui rend le résumé joueurs comme le fait sa route `/recap` ; le hub par le
double de `test_preparation`. Le résumé lui-même (vue joueurs seulement, sans secret) est testé dans rpg-gm-agents."""
import asyncio
import time
import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from rpg_table.actions import Activity, AgentLink
from rpg_table.agents import Agents
from rpg_table.errors import TableError
from rpg_table.hub import AuthorizedContext
from rpg_table.preparation import Preparation, PrepareCommand
from rpg_table.realtime import Rooms
from rpg_table.memory_notices import MemoryNotices
from rpg_table.recap import EVENT, Recaps
from rpg_table.table_modes import NotesUpdate
from rpg_table.store import Store
from rpg_table.voice import Voice
from tests.test_preparation import CAMPAIGN, EDITION, RID, UNIVERSE, Hub, Sources

TEXT = "Précédemment dans la campagne : vous avez débarqué sur le quai et êtes montés au phare."


class Client:
    """Route `/recap` de rpg-gm-agents : résumé de la séance précédente, 404 tant qu'il n'y en a pas."""

    def __init__(self):
        self.calls, self.recap, self.down = [], {'text': TEXT, 'lang': 'fr', 'session_ref': 'session/' + str(uuid.uuid4()),
                                                  'campaign_ref': CAMPAIGN, 'created_at': '2026-11-28T20:00:00Z'}, False
        self.notices = []

    async def request(self, method, path, rid, *, body=None, subject=None, timeout=None):
        if method == 'POST' and path.endswith('/memory/scene-end'):  # annonces de la mémoire (memory_notices)
            self.notices.append((path, body))
            if self.down:
                raise TableError(503)
            return {'scheduled': True}
        self.calls.append((method, path, subject))
        if self.down:
            raise TableError(503)
        if self.recap is None:
            raise TableError(404)
        return dict(self.recap)


def actor(sub, role):
    return {'sub': sub, 'exp': time.time() + 900, 'token_use': 'user', 'campaigns': {CAMPAIGN: role},
            'scope': ['table:read', 'table:state', 'table:write']}


@pytest.fixture
def table(tmp_path):
    session = str(uuid.uuid4())
    host, alice = 'user/' + str(uuid.uuid4()), 'user/' + str(uuid.uuid4())
    ref = 'characters:character/' + str(uuid.uuid4())
    state = {'session': {'id': 'session/' + session, 'state': 'running', 'voice_enabled': True},
             'campaign_ref': CAMPAIGN, 'universe_ref': UNIVERSE, 'edition_id': EDITION, 'gm_type': 'ai', 'total': 1,
             'participants': [{'role': 'player', 'user_id': alice, 'character_ref': ref},
                              {'role': 'gm', 'user_id': host, 'character_ref': None}]}
    store = Store('sqlite:///' + str(tmp_path / 'table.sqlite'))
    hub = Hub(state, {host: 'gm', alice: 'player'})
    rooms = Rooms(None, hub, store, Sources({ref: 'Elarion'}))
    client = Client()
    rooms.agents = Agents(rooms, client)
    rooms.preparation = Preparation(rooms.agents, 'http://table.test/tv')
    rooms.recaps = Recaps(rooms)
    rooms.memory_notices = MemoryNotices(rooms)
    store.create(session, CAMPAIGN)
    yield SimpleNamespace(session=session, state=state, store=store, rooms=rooms, client=client, ref=ref,
                          host=actor(host, 'gm'), alice=actor(alice, 'player'), recaps=rooms.recaps)
    store.engine.dispose()


def published(t):
    with Session(t.store.engine) as db:
        return db.exec(select(Activity).where(Activity.session_id == t.session, Activity.type == EVENT)).all()


def link(t, gm_session):
    with Session(t.store.engine) as db:
        if db.get(AgentLink, t.session) is not None:  # « prépare-toi » rejoué : session du MJ IA déjà liée
            return
        db.add(AgentLink(session_id=t.session, actor_sub=t.host['sub'], operation_id=str(uuid.uuid4()), command_hash='h',
                         request={}, gm_session_id=gm_session, status='ready'))
        db.commit()


def test_ai_gm_reads_the_recap_once_as_soon_as_it_is_connected(table, monkeypatch):
    """MC-10 : MJ IA → lu d'office en début de séance, une seule fois, voix Piper sur la télé seulement."""
    gm_session = str(uuid.uuid4())

    async def attach(session, context, row, owners, rid):
        link(table, gm_session)
        return [table.ref]
    monkeypatch.setattr(table.rooms.preparation, 'attach', attach)
    for _ in range(2):  # « prépare-toi » rejoué : jamais une seconde lecture
        result = asyncio.run(table.rooms.preparation.prepare(table.host, table.session, PrepareCommand(), RID))
        assert result['ai_gm'] == 'connected'
    rows = published(table)
    assert len(rows) == 1 and rows[0].visibility == 'public' and rows[0].payload['text'] == TEXT
    # Lu par la session du MJ IA liée, au nom de l'hôte ; pas de second appel une fois lu.
    assert table.client.calls == [('GET', f'/sessions/{gm_session}/recap', table.host['sub'])]
    voice = Voice(table.rooms)
    context = AuthorizedContext(table.state | {'role': 'player'}, table.alice)
    assert voice.line(table.session, rows[0].id, context, 'tv') == (TEXT, 'public')
    with pytest.raises(TableError) as error:
        voice.route(table.session, 'public', table.alice['sub'], 'default')
    assert error.value.status == 403  # la voix publique ne sort que sur la télé


def test_players_consult_the_recap_during_the_session(table):
    """MC-11 : consultable sur l'écran de chaque joueur, avant comme après la lecture."""
    before = asyncio.run(table.recaps.view(table.alice, table.session, RID))
    assert before['text'] == TEXT and before['event_id'] is None
    assert table.client.calls[-1][2] == table.alice['sub']  # lu pour le joueur qui regarde
    table.client.down = True  # gm-agents tombe (ou la présence du joueur expire) : le résumé reste consultable
    assert asyncio.run(table.recaps.view(table.alice, table.session, RID))['text'] == TEXT
    table.client.down = False
    table.state['gm_type'] = 'human'
    done = asyncio.run(table.recaps.read(table.host, table.session, RID))
    after = asyncio.run(table.recaps.view(table.alice, table.session, RID))
    assert after['event_id'] == done['event_id'] and after['text'] == TEXT


def test_human_gm_chooses_to_read_the_recap(table):
    """MC-10 : MJ humain → rien d'office ; le MJ lit s'il le décide ; les joueurs ne peuvent pas le déclencher."""
    table.state['gm_type'] = 'human'
    result = asyncio.run(table.rooms.preparation.prepare(table.host, table.session, PrepareCommand(), RID))
    assert result['ai_gm'] == 'not_needed' and not published(table) and not table.client.calls
    with pytest.raises(TableError) as error:
        asyncio.run(table.recaps.read(table.alice, table.session, RID))
    assert error.value.status == 403 and not published(table)
    first = asyncio.run(table.recaps.read(table.host, table.session, RID))
    again = asyncio.run(table.recaps.read(table.host, table.session, RID))
    assert first == again and len(published(table)) == 1  # une seule lecture par séance
    # Pas de session de MJ IA liée : résumé de la campagne, au nom du MJ.
    assert table.client.calls == [('GET', '/campaigns/demo/recap', table.host['sub'])]


def test_no_recap_or_gm_agents_down_never_blocks_the_session(table, monkeypatch):
    table.client.recap = None
    with pytest.raises(TableError) as error:
        asyncio.run(table.recaps.view(table.alice, table.session, RID))
    assert error.value.status == 404
    table.client.recap, table.client.down = Client().recap, True

    async def attach(session, context, row, owners, rid):
        link(table, str(uuid.uuid4()))
        return [table.ref]
    monkeypatch.setattr(table.rooms.preparation, 'attach', attach)
    result = asyncio.run(table.rooms.preparation.prepare(table.host, table.session, PrepareCommand(), RID))
    assert result['status'] == 'ready' and result['ai_gm'] == 'connected' and not published(table)  # la séance part
    table.client.down = False
    asyncio.run(table.rooms.preparation.prepare(table.host, table.session, PrepareCommand(), RID))
    assert len(published(table)) == 1  # rattrapé au passage suivant


def change_scene(t, title, **extra):
    version = t.store.snapshot(t.session, CAMPAIGN, role='gm')['version']
    command = NotesUpdate.model_validate({'operation_id': str(uuid.uuid4()), 'expected_version': version, **extra,
                                          **({'scene': {'title': title}} if title is not None else {})})

    async def run():
        result = await t.rooms.display(t.host, t.session, command, RID, action='notes.update')
        await t.rooms.memory_notices.drain()
        return result
    return asyncio.run(run())


def test_each_scene_change_ends_a_scene_for_the_ai_gm_memory(table):
    """Mémoire, lot 1 (MC-2, coût par lots) : la fin de scène déclenche le relevé, au nom du MJ qui change la scène."""
    gm_session = str(uuid.uuid4())
    link(table, gm_session)
    change_scene(table, 'Le quai')
    change_scene(table, 'Le phare')
    change_scene(table, None, notes={'next_step': 'Monter au phare'})  # même scène : rien
    path = f'/sessions/{gm_session}/memory/scene-end'
    assert table.client.notices == [(path, {'next_scene_ref': 'Le quai', 'subject_sub': table.host['sub']}),
        (path, {'scene_ref': 'Le quai', 'next_scene_ref': 'Le phare', 'subject_sub': table.host['sub']})]


def test_a_human_gm_session_is_announced_then_each_scene_end(table):
    """MJ humain : la séance est annoncée (relevé dans le journal du hub), puis chaque fin de scène ; jamais bloquant."""
    table.state['gm_type'] = 'human'

    async def prepare():
        result = await table.rooms.preparation.prepare(table.host, table.session, PrepareCommand(), RID)
        await table.rooms.memory_notices.drain()
        return result
    assert asyncio.run(prepare())['ai_gm'] == 'not_needed'
    table.client.down = True  # gm-agents indisponible : la scène change quand même
    assert change_scene(table, 'La grotte')['version'] >= 2
    path = f'/hub-sessions/{table.session}/memory/scene-end'
    assert table.client.notices == [(path, {}), (path, {'next_scene_ref': 'La grotte'})]
