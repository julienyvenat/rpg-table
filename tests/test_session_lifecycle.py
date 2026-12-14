"""Pause, reprise et fin de session : sauvegarde/restauration de l'état (tours, participants, journal).

Aucun service frère requis : le hub et l'identité sont des doubles explicites (comme tests/test_agents.py) ; l'app FastAPI,
le Store SQLite, les verrous de salle et la transaction sont réels. Fournisseur LLM : aucun appel.
"""
import asyncio
from copy import deepcopy
from time import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from rpg_table.migrations import LATEST
from rpg_table.actions import ActionCommand
from rpg_table.api.app import create_app
from rpg_table.config import Settings
from rpg_table.dice import RollCommand, evaluate
from rpg_table.errors import TableError
from rpg_table.hub import AuthorizedContext
from rpg_table.realtime import Rooms
from rpg_table.store import (JournalDelivery, PersistentState, SessionLifecycle, SessionSnapshot, StateEvent, Store)
from tests.test_agents import Hub as HubDouble

SCOPES = ['table:read', 'table:state', 'table:write']
GM_TOKEN = '00000000-0000-4000-8000-0000000000a1'
NPC_TOKEN = '00000000-0000-4000-8000-0000000000a2'
SECRET_TOKEN = '00000000-0000-4000-8000-0000000000a3'


class Table(HubDouble):
    """Double du hub : contexte, appartenance, propriétaires et liste des participants."""

    def __init__(self, session, campaign, owners):
        super().__init__(session, campaign, owners)
        self.participants = [{'user_id': 'alice', 'role': 'player', 'character_ref': next(iter(owners))},
                             {'user_id': 'gm', 'role': 'gm', 'character_ref': None}]

    async def authorize(self, actor, session, rid, **kwargs):
        # Comme le vrai hub : contexte portant l'acteur (lu par /events pour les messages privés).
        return AuthorizedContext(await super().authorize(actor, session, rid, **kwargs), actor)

    async def roster(self, context, session, rid):
        return deepcopy(self.participants)


class Sources:
    async def validate_state(self, state, context, rid, **kwargs):
        return {}

    async def combat_mechanics(self, token, context, rid, *, owners=None):
        return {'bonus': 2, 'walk_speed_ft': 30, 'provenance': {'edition_id': context['edition_id'],
            'catalog': {'version': '1', 'sha256': 'a' * 64}, 'sources': {'license': 'CC-BY-4.0', 'attribution': 'x'}}}


def actor(sub, role, campaign):
    return {'sub': sub, 'exp': time() + 900, 'token_use': 'user', 'scope': SCOPES, 'campaigns': {campaign: role}}


@pytest.fixture
def table(tmp_path):
    session, campaign, ref = str(uuid4()), 'campaign/' + str(uuid4()), 'characters:character/' + str(uuid4())
    settings = Settings(database_url='sqlite:///' + str(tmp_path / 'table.sqlite'))
    actors = {n: actor(n, r, campaign) for n, r in (('gm', 'gm'), ('alice', 'player'), ('bob', 'player'))}
    double = Table(session, campaign, {ref: 'alice'})
    app = create_app(settings, sources=Sources())
    app.state.hub.authorize, app.state.hub.owners, app.state.hub.roster = double.authorize, double.owners, double.roster

    async def who(request):
        name = request.headers.get('authorization', '').removeprefix('Bearer ')
        if name not in actors:
            raise TableError(401)
        return actors[name]
    app.state.browser.actor = who
    value = SimpleNamespace(app=app, settings=settings, session=session, campaign=campaign, ref=ref, hub=double,
        actors=actors, path=f'/api/v1/sessions/{session}', client=None)
    with TestClient(app) as client:
        value.client = client
        assert client.post(value.path + '/table', headers=auth('gm')).status_code == 201
        yield value


def auth(who='gm'):
    return {'Authorization': 'Bearer ' + who}


def op(version):
    return {'operation_id': str(uuid4()), 'expected_version': version}


def version(t):
    return t.client.get(t.path + '/state', headers=auth()).json()['version']


def seed(t):
    """Carte + trois jetons (PNJ public, PJ public, monstre secret) puis un combat en cours (round 2)."""
    state = {'map': {'width': 20, 'height': 12}, 'phase': 'narrative', 'tokens': [
        {'id': 'token/' + GM_TOKEN, 'source_ref': t.ref, 'name': {'en': 'Elarion'}, 'x': 1, 'y': 1, 'visibility': 'public'},
        {'id': 'token/' + NPC_TOKEN, 'source_ref': 'codex:npc/innkeeper', 'name': {'en': 'Innkeeper'}, 'x': 3, 'y': 3, 'visibility': 'public'},
        {'id': 'token/' + SECRET_TOKEN, 'source_ref': 'codex:monster/hidden-dragon', 'name': {'en': 'GM_SECRET_DRAGON'}, 'x': 5, 'y': 5, 'visibility': 'gm'}]}
    r = t.client.put(t.path + '/state', headers=auth(), json=op(1) | {'state': state})
    assert r.status_code == 200, r.text
    ids = ['token/' + i for i in (GM_TOKEN, NPC_TOKEN, SECRET_TOKEN)]
    r = t.client.post(t.path + '/combat/start', headers=auth(), json=op(version(t)) | {'token_ids': ids})
    assert r.status_code == 200, r.text
    for _ in range(4):  # 3 combattants : 4 passages = round 2, 2e combattant actif
        assert t.client.post(t.path + '/combat/next', headers=auth(), json=op(version(t))).status_code == 200
    state = t.client.get(t.path + '/state', headers=auth()).json()
    assert state['combat']['round'] == 2
    return state


def lifecycle(t, who='gm'):
    r = t.client.get(t.path + '/lifecycle', headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


def command(t, action, who='gm', version_=None, **extra):
    body = op(version(t) if version_ is None else version_) | extra
    return body, t.client.post(f'{t.path}/{action}', headers=auth(who), json=body)


def test_initial_status_is_running_without_row(table):
    assert lifecycle(table) == {'status': 'running', 'version': 1, 'last_seq': 0, 'updated_at': None, 'snapshot': None}


def test_pause_saves_turns_participants_and_journal_then_blocks_writes(table):
    t = table
    before = seed(t)
    assert t.client.post(t.path + '/chat', headers=auth('alice'), json={'operation_id': str(uuid4()), 'text': 'Avant la pause'}).status_code == 200
    _, paused = command(t, 'pause')
    assert paused.status_code == 200, paused.text
    assert paused.json()['status'] == 'paused'
    info = lifecycle(t)
    assert info['status'] == 'paused'
    snapshot = info['snapshot']
    assert snapshot['kind'] == 'pause'
    saved = deepcopy(snapshot['state'])
    for key in ('map', 'phase', 'combat'):
        assert saved[key] == before[key]
    assert {tok['id'] for tok in saved['tokens']} == {tok['id'] for tok in before['tokens']}
    assert saved['combat']['round'] == 2 and saved['combat']['active_token_id'] == before['combat']['active_token_id']
    assert [e['token_id'] for e in saved['combat']['order']] == [e['token_id'] for e in before['combat']['order']]
    assert {p['user_id'] for p in snapshot['participants']} == {'alice', 'gm'}
    assert snapshot['journal']['chat_count'] == 1
    assert snapshot['journal']['recent_chat'][-1]['text'] == 'Avant la pause'
    assert snapshot['journal']['roll_count'] == 3  # une initiative par combattant
    assert snapshot['journal']['last_seq'] == snapshot['seq']  # le résumé inclut l'événement de pause
    # joueurs : statut et état projeté seulement, rien du MJ
    player = lifecycle(t, 'alice')
    assert player['status'] == 'paused' and 'participants' not in player['snapshot'] and 'journal' not in player['snapshot']
    assert 'GM_SECRET' not in str(player)
    # écritures refusées avec un code stable ; lectures toujours possibles
    blocked = [
        t.client.post(t.path + '/chat', headers=auth('alice'), json={'operation_id': str(uuid4()), 'text': 'Pendant la pause'}),
        t.client.post(t.path + '/rolls', headers=auth('alice'), json={'operation_id': str(uuid4()), 'expression': '1d20'}),
        t.client.put(t.path + '/state', headers=auth(), json=op(version(t)) | {'state': {'map': {'width': 5, 'height': 5}}}),
        t.client.post(t.path + '/combat/next', headers=auth(), json=op(version(t))),
        t.client.post(t.path + f'/tokens/{NPC_TOKEN}/move', headers=auth(), json=op(version(t)) | {'x': 4, 'y': 4, 'override_speed': True}),
    ]
    for i, r in enumerate(blocked):
        assert r.status_code == 409 and r.json()['error']['code'] == 'session_paused', (i, r.text)
    assert t.client.get(t.path + '/state', headers=auth('alice')).status_code == 200
    assert t.client.get(t.path + '/events', headers=auth('alice')).status_code == 200


def test_resume_restores_saved_state_even_if_it_diverged_and_reopens_writes(table):
    t = table
    seed(t)
    assert command(t, 'pause')[1].status_code == 200
    saved = lifecycle(t)['snapshot']['state']
    # Corruption directe de l'état courant pendant la pause (aucune route ne le permet).
    with Session(t.app.state.store.engine) as db:
        row = db.get(PersistentState, t.session)
        row.data = row.data | {'tokens': [], 'phase': 'narrative', 'combat': None}
        db.add(row)
        db.commit()
    assert t.client.get(t.path + '/state', headers=auth()).json()['combat'] is None
    paused_version = version(t)
    body, resumed = command(t, 'resume')
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()['status'] == 'running' and resumed.json()['version'] == paused_version + 1
    state = t.client.get(t.path + '/state', headers=auth()).json()
    assert state['combat'] == saved['combat'] and len(state['tokens']) == 3 and state['phase'] == 'combat'
    assert {tok['id'] for tok in state['tokens']} == {'token/' + i for i in (GM_TOKEN, NPC_TOKEN, SECRET_TOKEN)}
    assert lifecycle(t)['status'] == 'running'
    # le jeu reprend : le tour suivant avance depuis le tour sauvegardé
    nxt = t.client.post(t.path + '/combat/next', headers=auth(), json=op(version(t)))
    assert nxt.status_code == 200, nxt.text
    assert t.client.post(t.path + '/chat', headers=auth('alice'), json={'operation_id': str(uuid4()), 'text': 'On reprend'}).status_code == 200


def test_operations_are_idempotent_and_conflicts_are_409(table):
    t = table
    seed(t)
    body, first = command(t, 'pause')
    assert first.status_code == 200
    seq = lifecycle(t)['last_seq']
    again = t.client.post(t.path + '/pause', headers=auth(), json=body)
    assert again.status_code == 200 and again.json() == first.json()
    assert lifecycle(t)['last_seq'] == seq
    ids = [e['event_id'] for e in t.client.get(t.path + '/events', headers=auth()).json()['items']]
    assert len(ids) == len(set(ids))
    # même opération rejouée sur une autre commande : conflit
    assert t.client.post(t.path + '/end', headers=auth(), json=body).status_code == 409
    # nouvelle opération alors qu'on est déjà en pause
    assert command(t, 'pause')[1].json()['error']['code'] == 'session_paused'
    # version périmée
    stale = command(t, 'resume', version_=1)[1]
    assert stale.status_code == 409
    # reprise valide, puis seconde reprise refusée
    assert command(t, 'resume')[1].status_code == 200
    r = command(t, 'resume')[1]
    assert r.status_code == 409 and r.json()['error']['code'] == 'session_running'


def test_only_the_current_gm_may_change_the_lifecycle(table):
    t = table
    for action in ('pause', 'resume', 'end'):
        assert command(t, action, 'alice')[1].status_code == 403
    assert t.client.post(t.path + '/pause', headers=auth('nobody'), json=op(1)).status_code == 401
    t.hub.revoked.add('gm')
    assert command(t, 'pause', version_=1)[1].status_code == 404
    t.hub.revoked.clear()
    assert lifecycle(t)['status'] == 'running'
    assert t.client.post(t.path + '/pause', headers=auth(), json={'operation_id': 'x', 'expected_version': 1}).status_code == 422
    assert t.client.post(t.path + '/pause', headers=auth(), json=op(1) | {'extra': 1}).status_code == 422


def test_end_is_final_and_keeps_an_end_snapshot(table):
    t = table
    seed(t)
    r = command(t, 'end')[1]
    assert r.status_code == 200 and r.json()['status'] == 'ended'
    info = lifecycle(t)
    assert info['status'] == 'ended' and info['snapshot']['kind'] == 'end'
    assert info['snapshot']['state']['combat']['round'] == 2
    for action in ('pause', 'resume', 'end'):
        denied = command(t, action)[1]
        assert denied.status_code == 409 and denied.json()['error']['code'] == 'session_ended'
    assert t.client.post(t.path + '/chat', headers=auth('alice'), json={'operation_id': str(uuid4()), 'text': 'Trop tard'}).status_code == 409
    assert t.client.post(t.path + '/rolls', headers=auth(), json={'operation_id': str(uuid4()), 'expression': '1d6'}).status_code == 409


def test_end_from_paused_keeps_both_snapshots(table):
    t = table
    seed(t)
    assert command(t, 'pause')[1].status_code == 200
    assert command(t, 'end')[1].status_code == 200
    with Session(t.app.state.store.engine) as db:
        kinds = sorted(s.kind for s in db.exec(select(SessionSnapshot)).all())
    assert kinds == ['end', 'pause']


def test_lifecycle_events_are_replayable_and_projected_and_journaled(table):
    t = table
    seed(t)
    assert command(t, 'pause')[1].status_code == 200
    assert command(t, 'resume')[1].status_code == 200
    items = t.client.get(t.path + '/events', headers=auth('alice')).json()['items']
    changes = [i['payload'].get('change', {}).get('type') for i in items if i['type'] == 'state.updated']
    assert changes[-2:] == ['session.pause', 'session.resume']
    assert 'GM_SECRET' not in str(items)
    with Session(t.app.state.store.engine) as db:
        texts = [d.entry['text'] for d in db.exec(select(JournalDelivery)).all() if d.entry['type'] == 'message']
        assert texts == ['Session paused', 'Session resumed']
        assert all(d.status in ('pending', 'sent', 'failed') for d in db.exec(select(JournalDelivery)).all())


def test_pause_survives_a_restart_of_the_service(table):
    t = table
    seed(t)
    assert command(t, 'pause')[1].status_code == 200
    saved = lifecycle(t)['snapshot']
    app = create_app(t.settings, sources=Sources())
    app.state.hub.authorize, app.state.hub.owners, app.state.hub.roster = t.hub.authorize, t.hub.owners, t.hub.roster
    app.state.browser.actor = t.app.state.browser.actor
    with TestClient(app) as restarted:
        info = restarted.get(t.path + '/lifecycle', headers=auth()).json()
        assert info['status'] == 'paused' and info['snapshot'] == saved
        assert restarted.post(t.path + '/chat', headers=auth('alice'), json={'operation_id': str(uuid4()), 'text': 'x'}).status_code == 409
        v = restarted.get(t.path + '/state', headers=auth()).json()['version']
        assert restarted.post(t.path + '/resume', headers=auth(), json=op(v)).status_code == 200


# --- unitaires : Store, garde et migration ---------------------------------------------------------------------------

@pytest.fixture
def store(tmp_path):
    s = Store('sqlite:///' + str(tmp_path / 'unit.sqlite'))
    s.create('s1', 'campaign/c')
    yield s
    s.engine.dispose()


def force(store, status):
    with Session(store.engine) as db:
        db.add(SessionLifecycle(session_id='s1', status=status, updated_at='2026-11-21T00:00:00Z'))
        db.commit()


def test_unit_guard_blocks_chat_roll_and_agent_actions_but_not_replays(store):
    chat_op = str(uuid4())
    event, created = store.chat('s1', 'campaign/c', 'alice', chat_op, 'hello')
    assert created
    roll = RollCommand(operation_id=uuid4(), expression='1d6')
    first_roll, _ = store.roll('s1', 'campaign/c', 'alice', roll)
    force(store, 'paused')
    # un rejeu exact d'une opération déjà acceptée reste lisible
    assert store.chat('s1', 'campaign/c', 'alice', chat_op, 'hello') == (event, False)
    assert store.roll('s1', 'campaign/c', 'alice', roll)[1] is False
    with pytest.raises(TableError) as error:
        store.chat('s1', 'campaign/c', 'alice', str(uuid4()), 'new')
    assert (error.value.status, error.value.code) == (409, 'session_paused')
    with pytest.raises(TableError) as error:
        store.roll('s1', 'campaign/c', 'alice', RollCommand(operation_id=uuid4(), expression='1d6'))
    assert error.value.code == 'session_paused'
    with pytest.raises(TableError) as error:
        store.enqueue_action('s1', 'campaign/c', {'sub': 'alice'}, ActionCommand(operation_id=uuid4(), character_ref='characters:character/' + str(uuid4()), text='x'))
    assert error.value.code == 'session_paused'
    assert store.messages('s1')[1] == 2  # rien d'écrit pendant la pause


def test_unit_status_and_unknown_room(store):
    with Session(store.engine) as db:
        assert store.lifecycle_status(db, 's1') == 'running'
        store.require_running(db, 's1')
    force(store, 'ended')
    with Session(store.engine) as db, pytest.raises(TableError) as error:
        store.require_running(db, 's1')
    assert error.value.code == 'session_ended'
    assert store.lifecycle('s1', 'campaign/c')['status'] == 'ended'
    with pytest.raises(TableError) as missing:
        store.lifecycle('nope', 'campaign/c')
    assert missing.value.status == 404
    with pytest.raises(TableError) as wrong:
        store.lifecycle('s1', 'campaign/other')
    assert wrong.value.status == 404


def test_unit_resume_without_pause_snapshot_is_refused(tmp_path):
    session, campaign, ref = str(uuid4()), 'campaign/' + str(uuid4()), 'characters:character/' + str(uuid4())
    store = Store('sqlite:///' + str(tmp_path / 'u.sqlite'))
    store.create(session, campaign)
    hub = Table(session, campaign, {ref: 'alice'})
    rooms = Rooms(None, hub, store, Sources())
    from rpg_table.battlemap import Versioned
    force_row = SessionLifecycle(session_id=session, status='paused', updated_at='2026-11-21T00:00:00Z')
    with Session(store.engine) as db:
        db.add(force_row)
        db.commit()
    with pytest.raises(TableError) as error:
        asyncio.run(rooms.lifecycle(actor('gm', 'gm', campaign), session, Versioned(operation_id=uuid4(), expected_version=1), 'rid', action='session.resume'))
    assert error.value.status == 409
    with Session(store.engine) as db:
        assert db.exec(select(StateEvent)).first() is None  # rien commité, rien émis
        assert db.get(SessionLifecycle, session).status == 'paused'
    store.engine.dispose()


def test_unit_rooms_lifecycle_broadcast_once(tmp_path):
    session, campaign, ref = str(uuid4()), 'campaign/' + str(uuid4()), 'characters:character/' + str(uuid4())
    store = Store('sqlite:///' + str(tmp_path / 'b.sqlite'))
    store.create(session, campaign)
    rooms = Rooms(None, Table(session, campaign, {ref: 'alice'}), store, Sources())
    from rpg_table.battlemap import Versioned
    sent = []

    async def broadcast(room, event):
        sent.append(event)
    rooms.broadcast = broadcast
    command_ = Versioned(operation_id=uuid4(), expected_version=1)
    gm = actor('gm', 'gm', campaign)
    first = asyncio.run(rooms.lifecycle(gm, session, command_, 'rid', action='session.pause'))
    retry = asyncio.run(rooms.lifecycle(gm, session, command_, 'rid', action='session.pause'))
    assert first == retry and first['status'] == 'paused'
    assert len(sent) == 1 and sent[0]['payload']['change'] == {'type': 'session.pause'}
    store.engine.dispose()


def test_unit_migration_6_to_latest_adds_tables_and_keeps_data(tmp_path):
    location = 'sqlite:///' + str(tmp_path / 'legacy.sqlite')
    first = Store(location)
    first.create('s1', 'campaign/c')
    first.chat('s1', 'campaign/c', 'alice', str(uuid4()), 'avant migration')
    with first.engine.begin() as connection:
        connection.execute(text('DROP TABLE sessionlifecycle'))
        connection.execute(text('DROP TABLE sessionsnapshot'))
        connection.execute(text('UPDATE table_schema_version SET version=6'))
    first.engine.dispose()
    upgraded = Store(location)
    with upgraded.engine.begin() as connection:
        assert connection.execute(text('SELECT version FROM table_schema_version')).scalar() == LATEST
        names = {row[0] for row in connection.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))}
    assert {'sessionlifecycle', 'sessionsnapshot'} <= names
    assert upgraded.messages('s1')[0][0]['payload']['text'] == 'avant migration'
    assert upgraded.lifecycle('s1', 'campaign/c')['status'] == 'running'
    upgraded.engine.dispose()
