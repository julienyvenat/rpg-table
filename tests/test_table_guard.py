"""Garde-fous de table, lots 2 et 3 (GF-8 à GF-15) : carte X anonyme, « Corriger » et « Annuler le dernier tour »."""
import asyncio
import json
import time
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlmodel import Session, select

from rpg_table.actions import Activity, AgentAction, Operation
from rpg_table.console import Console
from rpg_table.dice import RollCommand
from rpg_table.errors import TableError
from rpg_table.guard import Correction, TableGuard
from rpg_table.state import State, Update
from rpg_table.store import PersistentState, RoomRecord
from tests.test_agents import Remote, bridge, command, frame  # noqa: F401  (fixture)


class GmAgents(Remote):
    """Double de gm-agents qui accepte aussi le retour en arrière d'un tour."""

    recorded = False  # la mémoire de campagne a déjà relevé le tour : gm-agents répond 409

    async def request(self, method, path, rid, *, body=None, subject=None, timeout=None):
        if path.endswith('/rewind'):
            self.calls.append((method, path, body, subject))
            if self.recorded:
                raise TableError(409)
            return {'turn_id': path.split('/')[-2], 'removed': 2}
        return await super().request(method, path, rid, body=body, subject=subject)


class Sheets:
    """Versions des fiches dans rpg-characters ; `revert` remet la version visée (une nouvelle version)."""

    def __init__(self, ref):
        self.versions, self.reverts, self.down = {ref: 5}, [], False

    async def version(self, ref, rid):
        if self.down:
            raise TableError(503)
        return self.versions[ref]

    async def revert(self, ref, target, current, operation, rid):
        self.reverts.append((ref, target, current))
        self.versions[ref] = current + 1


@pytest.fixture
def table(bridge):
    b = bridge
    b.remote.__class__ = GmAgents
    b.rooms = b.agents.rooms
    b.rooms.agents = b.agents
    b.rooms.console = Console(b.rooms)
    b.sheets_state = Sheets(b.ref)
    b.guard = b.rooms.guard = TableGuard(b.rooms, sheets=b.sheets_state)
    return b


def everything(b, role, subject=None):
    events, _ = b.store.messages(b.session, limit=200, role=role, subject=subject)
    return events


def turn(b, *events, text='Narration', intent='roleplay'):
    """Tour simulé de gm-agents ; `intent` (action, roleplay, system…) dit si c'est un tour de jeu, donc annulable."""
    ident = str(uuid4())
    events = ((('intent', 'gm', {'intent': intent}),) if intent else ()) + events
    b.remote.frames = [frame(ident, 1, 'turn.started'), *[frame(ident, i + 2, e, v, **d) for i, (e, v, d) in enumerate(events)],
                       frame(ident, len(events) + 2, 'narration', text=text), frame(ident, len(events) + 3, 'turn.completed')]
    return ident


# ---------- carte X (GF-8 à GF-11) ----------

def test_x_card_is_anonymous_for_every_role_and_steers_the_next_turn_only(table):
    b = table
    async def run():
        await b.guard.x_card(b.alice, b.session, 'player', 'rid')
        await b.guard.x_card(b.bob, b.session, 'player', 'rid')  # une deuxième carte avant le tour : une seule consigne
        turn(b, ('x_card.applied', 'gm', {}))
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        turn(b)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
    asyncio.run(run())
    assert b.remote.posts[0]['x_card'] is True and 'x_card' not in b.remote.posts[1]
    # Le joueur, l'autre joueur et l'hôte voient seulement qu'une carte a été jouée, et quand.
    for role, subject in (('player', 'alice'), ('player', 'bob'), ('gm', 'gm')):
        played = [e for e in everything(b, role, subject) if e['type'] == 'x_card.played']
        assert len(played) == 2 and all(e['payload'] == {} and e['created_at'] for e in played)
        assert 'alice' not in json.dumps(played) and 'bob' not in json.dumps(played)
    with Session(b.store.engine) as db:
        rows = db.exec(select(Activity).where(Activity.type == 'x_card.played')).all()
        assert {row.actor_sub for row in rows} == {'service/table'}  # rien de nominatif, même en base
        # La réponse de gm-agents ne s'inscrit pas sous l'action d'Alice, qui n'a pas forcément joué la carte.
        assert not db.exec(select(Activity).where(Activity.type == 'agent.x_card.applied')).all()


def test_x_card_waits_for_a_narrated_turn_and_needs_a_participant(table):
    b = table
    async def run():
        await b.guard.x_card(b.alice, b.session, 'player', 'rid')
        turn(b)  # un tour sans x_card.applied (question de règles) laisse la carte en attente
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        turn(b, ('x_card.applied', 'gm', {}))
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        for outsider in (b.alice | {'token_use': 'tv'}, b.alice | {'token_use': 'service'}):
            with pytest.raises(TableError):
                await b.guard.x_card(outsider, b.session, 'player', 'rid')
    asyncio.run(run())
    assert b.remote.posts[0]['x_card'] is True and b.remote.posts[1]['x_card'] is True


# ---------- « Corriger » (GF-12, GF-13) ----------

def correction(b, text='Ce PNJ est mort au chapitre 2.'):
    return Correction(operation_id=uuid4(), character_ref=b.ref, text=text, lang='fr')


def test_a_correction_rewrites_the_turn_and_retracts_the_old_narration(table):
    b = table
    async def run():
        first = turn(b, text='Le vieux Garrick vous salue.')
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        turn(b, ('correction.applied', 'all', {'replaces_turn_id': first}), text='Le comptoir est vide.', intent=None)
        await b.guard.correct(b.alice, b.session, correction(b), 'rid')
        await b.agents.drain(b.session)
        with pytest.raises(ValidationError):  # une phrase : 422 à l'entrée de la route
            correction(b, 'x' * 301)
    asyncio.run(run())
    sent = b.remote.posts[1]
    assert sent['trigger'] == 'correction' and sent['text'] == 'Ce PNJ est mort au chapitre 2.' and 'x_card' not in sent
    events = everything(b, 'player', 'bob')
    old = [e for e in events if e['type'] == 'agent.narration' and e['payload']['data']['text'] == 'Le vieux Garrick vous salue.']
    assert old[0]['payload']['retracted'] is True
    assert any(e['type'] == 'narration.retracted' and e['payload']['event_id'] == old[0]['event_id'] for e in events)
    # La correction ne devient pas le tour annulable : l'hôte annule toujours le tour de jeu d'origine.
    assert b.guard.undo_target(b.session)['action_id'] == b.store.list_actions(b.session)[0][0]['action_id'][7:]


def test_the_host_applies_a_refused_correction_anyway(table):
    b = table
    async def run():
        turn(b, ('correction.refused', 'all', {'reason': 'Garrick est vivant.'}), text='Garrick est vivant.', intent=None)
        queued = await b.guard.correct(b.alice, b.session, correction(b), 'rid')
        await b.agents.drain(b.session)
        ident = queued['action_id'][7:]
        with pytest.raises(TableError) as denied:
            await b.guard.force(b.alice, b.session, ident, Operation(operation_id=uuid4()), 'rid')
        assert denied.value.status == 403
        turn(b, ('correction.applied', 'all', {'replaces_turn_id': str(uuid4())}), text='Personne au comptoir.', intent=None)
        forced = await b.guard.force(b.gm, b.session, ident, Operation(operation_id=uuid4()), 'rid')
        await b.agents.drain(b.session)
        return forced
    forced = asyncio.run(run())
    assert b.remote.posts[-1]['trigger'] == 'correction_forced' and b.remote.posts[-1]['subject_sub'] == 'gm'
    assert b.remote.posts[-1]['actor']['character_ref'] == b.ref and forced['status'] in ('queued', 'completed')


# ---------- « Annuler le dernier tour » (GF-14, GF-15) ----------

def ai_changes_the_table(b):
    """Pendant le tour : le MJ IA change la table (mode, via le moteur) et un jet est lancé ; la fiche change aussi."""
    with Session(b.store.engine) as db:
        version = db.get(RoomRecord, b.session).version
    b.store.update_state(b.session, b.campaign, 'service/gm-agents',
                         Update(operation_id=uuid4(), expected_version=version, state=State()), {b.ref: 'alice'},
                         transform=lambda state: State.model_validate(state | {'mode': 'exploration'}))
    b.store.roll(b.session, b.campaign, 'alice', RollCommand(operation_id=uuid4(), expression='1d20'))
    b.sheets_state.versions[b.ref] = 7


def test_undo_restores_the_table_the_sheets_and_the_gm_memory_of_the_last_turn(table):
    b = table
    async def run():
        ident = turn(b)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        ai_changes_the_table(b)
        with pytest.raises(TableError) as denied:
            await b.guard.undo_turn(b.alice, b.session, Operation(operation_id=uuid4()), 'rid')
        assert denied.value.status == 403
        op = Operation(operation_id=uuid4())
        started = time.monotonic()
        done = await b.guard.undo_turn(b.gm, b.session, op, 'rid')
        elapsed = time.monotonic() - started
        assert await b.guard.undo_turn(b.gm, b.session, op, 'rid') == done  # même reçu au rejeu
        with pytest.raises(TableError) as again:
            await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        return ident, done, elapsed, again.value
    ident, done, elapsed, again = asyncio.run(run())
    assert elapsed < 2 and again.status == 409 and again.code == 'undo_unavailable'  # un seul tour (GF-15)
    with Session(b.store.engine) as db:
        assert db.get(PersistentState, b.session).data['mode'] == 'narration'
    assert b.sheets_state.reverts == [(b.ref, 5, 7)]
    rewind = [call for call in b.remote.calls if call[1].endswith('/rewind')]
    assert len(rewind) == 1 and rewind[0][1].endswith(f'/turns/{ident}/rewind') and rewind[0][2]['subject_sub'] == 'gm'
    assert done['unrestored'] == []
    # Annoncée à la table : tout ce qui suit l'instantané (narration, jet) est marqué annulé à l'écran.
    undone = [e for e in everything(b, 'player', 'bob') if e['type'] == 'turn.undone']
    assert len(undone) == 1 and undone[0]['payload']['since_seq'] == done['since_seq']
    later = [e for e in everything(b, 'player', 'bob') if e['seq'] > done['since_seq'] and e['type'] in ('roll.result', 'agent.narration')]
    assert {e['type'] for e in later} == {'roll.result', 'agent.narration'}


def test_undo_waits_for_the_running_turn_and_reports_a_sheet_it_could_not_restore(table):
    b = table
    async def run():
        with pytest.raises(TableError) as nothing:
            await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        assert nothing.value.code == 'undo_unavailable'
        turn(b)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')  # en file : l'annulation attend
        with pytest.raises(TableError) as busy:
            await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        assert busy.value.code == 'turn_running'
        with Session(b.store.engine) as db:
            for row in db.exec(select(AgentAction).where(AgentAction.status == 'queued')).all():
                row.status = 'cancelled'
                db.add(row)
            db.commit()
        b.sheets_state.versions[b.ref] = 7
        b.sheets_state.down = True
        return await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
    done = asyncio.run(run())
    assert done['unrestored'] == [b.ref] and b.sheets_state.reverts == []


def test_with_a_human_gm_the_x_card_is_a_discreet_notice_for_the_gm_only(table):
    b = table
    other = str(uuid4())
    b.store.create(other, b.campaign)  # partie sans MJ IA : aucun lien à gm-agents
    asyncio.run(b.guard.x_card(b.alice, other, 'player', 'rid'))
    for role, subject, seen in (('player', 'alice', 0), ('player', 'bob', 0), ('gm', 'gm', 1)):
        events, _ = b.store.messages(other, limit=200, role=role, subject=subject)
        played = [e for e in events if e['type'] == 'x_card.played']
        assert len(played) == seen and all(e['payload'] == {} for e in played)
    assert not b.guard.guard(other).get('x_card')  # rien en attente pour un MJ IA absent


def test_a_card_played_while_the_previous_one_is_in_flight_is_kept(table):
    b = table
    async def run():
        await b.guard.x_card(b.alice, b.session, 'player', 'rid')
        assert b.guard.x_card_take(b.session) == 1  # part avec le tour
        await b.guard.x_card(b.bob, b.session, 'player', 'rid')  # jouée pendant ce tour
        b.guard.x_card_applied(b.session)
    asyncio.run(run())
    assert b.guard.x_card_take(b.session) == 1


def test_a_failed_snapshot_never_blocks_the_turn_and_a_rules_question_keeps_the_undo(table):
    b = table
    async def broken(*args):
        raise TableError(503)
    async def run():
        turn(b)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        first = b.guard.undo_target(b.session)['action_id']
        turn(b, intent='system')  # question de règles : le tour d'avant reste annulable
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        assert b.guard.undo_target(b.session)['action_id'] == first
        b.guard.snapshot = broken  # roster ou console en panne pendant l'instantané
        turn(b)
        queued = await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        assert b.store.get_action(b.session, queued['action_id'][7:]).status == 'completed'
        with pytest.raises(TableError) as unavailable:
            await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        assert unavailable.value.code == 'undo_unavailable'  # jamais l'instantané d'un tour plus ancien
    asyncio.run(run())


def test_a_turn_already_in_the_campaign_memory_is_no_longer_undoable(table):
    b = table
    async def run():
        turn(b)
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        b.remote.recorded = True
        with pytest.raises(TableError) as refused:
            await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        return refused.value
    refused = asyncio.run(run())
    assert refused.code == 'undo_unavailable' and b.guard.undo_target(b.session) is None
    assert b.sheets_state.reverts == []  # rien n'a changé


# ---------- journal de la console de l'hôte (lot 6, GF-10, GF-24) ----------

def test_the_host_journal_lists_every_safety_tool_and_never_the_author_of_an_x_card(table):
    b = table
    async def run():
        await b.guard.x_card(b.alice, b.session, 'player', 'rid')
        first = turn(b, ('x_card.applied', 'gm', {}), ('resolution.warning', 'gm', {
            'code': 'turn_review', 'verdict': 'rewritten', 'stage': 1, 'reasons': ['npc_dead'], 'duration_ms': 40}),
            text='Le vieux Garrick vous salue.')
        await b.agents.enqueue(b.alice, b.session, command(b), 'rid')
        await b.agents.drain(b.session)
        turn(b, ('correction.applied', 'all', {'replaces_turn_id': first}), text='Le comptoir est vide.', intent=None)
        await b.guard.correct(b.alice, b.session, correction(b), 'rid')
        await b.agents.drain(b.session)
        turn(b, ('correction.refused', 'all', {'reason': 'Garrick est vivant.'}), text='Garrick est vivant.', intent=None)
        refused = await b.guard.correct(b.alice, b.session, correction(b, 'Garrick est mort.'), 'rid')
        await b.agents.drain(b.session)
        turn(b, ('correction.applied', 'all', {'replaces_turn_id': first}), text='Personne au comptoir.', intent=None)
        await b.guard.force(b.gm, b.session, refused['action_id'][7:], Operation(operation_id=uuid4()), 'rid')
        await b.agents.drain(b.session)
        await b.guard.undo_turn(b.gm, b.session, Operation(operation_id=uuid4()), 'rid')
        # Tests par rôle : seul l'hôte lit le journal ; joueurs et MJ IA sont refusés.
        service = {'sub': 'service/gm-agents', 'token_use': 'service', 'scope': ['table:read', 'table:write']}
        for outsider in (b.alice, b.bob, service):
            with pytest.raises(TableError):
                await b.rooms.console.journal(outsider, b.session, 'rid', 200)
        return (await b.rooms.console.journal(b.gm, b.session, 'rid', 200))['items']
    items = asyncio.run(run())
    safety = {}
    for item in items:
        if item['kind'] == 'safety':
            safety.setdefault(item['type'], []).append(item)
    assert set(safety) == {'x_card.played', 'review.refused', 'correction.requested', 'correction.applied',
                           'correction.refused', 'correction.forced', 'narration.replaced', 'turn.undone'}
    # Carte X : ni sujet, ni nom, ni lien à l'action du joueur qui a parlé ensuite (GF-10).
    card = safety['x_card.played'][0]
    assert card['actor'] == 'anonymous' and card['actor_sub'] is None and 'alice' not in json.dumps(card)
    assert card['summary'] == 'Carte X jouée (anonyme)'
    # Corrections : leur auteur est visible de l'hôte (GF-24).
    asked = safety['correction.requested']
    assert len(asked) == 2 and all(e['actor'] == 'player' and e['actor_sub'] == 'alice' for e in asked)
    assert any('Ce PNJ est mort au chapitre 2.' in e['summary'] for e in asked)
    assert safety['correction.refused'][0]['summary'] == 'Correction refusée par le MJ IA : Garrick est vivant.'
    assert safety['correction.forced'][0]['actor'] == 'host' and safety['correction.forced'][0]['actor_sub'] == 'gm'
    assert all(e['actor'] == 'ai' for e in safety['narration.replaced'])
    assert safety['review.refused'][0]['summary'] == 'Relecture : tour réécrit (PNJ mort)'
    undone = safety['turn.undone'][0]
    assert undone['actor'] == 'host' and undone['summary'] == 'Dernier tour annulé par l’hôte'


def test_no_journal_ties_an_x_card_to_whoever_played_it_host_or_human_gm_table(table):
    b = table
    other = str(uuid4())
    b.store.create(other, b.campaign)  # partie menée par un MJ humain : la carte est une notification au MJ
    async def run():
        await b.guard.x_card(b.gm, b.session, 'gm', 'rid')  # l'hôte joue aussi la carte
        await b.guard.x_card(b.alice, other, 'player', 'rid')
        return [(await b.rooms.console.journal(b.gm, s, 'rid', 200))['items'] for s in (b.session, other)]
    for items in asyncio.run(run()):
        cards = [e for e in items if e['type'] == 'x_card.played']
        assert len(cards) == 1 and cards[0]['actor'] == 'anonymous' and cards[0]['actor_sub'] is None
        assert all('alice' not in json.dumps(e) and '"gm"' not in json.dumps(e) for e in cards)
