"""Garde-fous de table, lots 2 et 3, de bout en bout avec le vrai gm-agents en mémoire (faux fournisseur scripté) : la
carte X atteint le narrateur sans auteur, « Corriger » remplace la narration, « Annuler » fait oublier le tour."""
import asyncio
import uuid

import pytest

pytest.importorskip('rpg_gm_agents')

from rpg_gm_agents.db import MemoryMessage  # noqa: E402
from sqlmodel import Session, select  # noqa: E402

from rpg_table.actions import Activity, Operation  # noqa: E402
from rpg_table.console import Console  # noqa: E402
from rpg_table.guard import Correction, TableGuard  # noqa: E402
from tests.test_multiplayer_fake_gm import RID, ROLEPLAY, duo, narrate, say  # noqa: E402,F401 (fixture)


class Sheets:
    async def version(self, ref, rid):
        return 3

    async def revert(self, ref, target, current, operation, rid):
        raise AssertionError('no sheet changed')


def guarded(d):
    rooms = d.agents.rooms
    rooms.agents, rooms.console = d.agents, Console(rooms)
    rooms.guard = TableGuard(rooms, sheets=Sheets())
    return rooms.guard


def gm_memory(d):
    with Session(d.services.engine) as db:
        return [m.text for m in db.exec(select(MemoryMessage).order_by(MemoryMessage.seq)).all()]


def test_x_card_correction_and_undo_through_the_real_gm_agents(duo):
    d = duo
    guard = guarded(d)
    narrate(d.provider, 'Des araignées descendent du plafond.', 'La scène bascule : le groupe se retrouve dehors.')
    d.provider.push({'contradicts': False, 'reason': ''}, 'Le groupe se retrouve dehors, sous la pluie.')

    async def play():
        await d.agents.enqueue(d.alice, d.table, say(d.refs[0], 'J’avance.'), RID)
        await d.agents.drain(d.table)
        await guard.x_card(d.bob, d.table, 'player', RID)
        await d.agents.enqueue(d.alice, d.table, say(d.refs[0], 'Je regarde autour.'), RID)
        await d.agents.drain(d.table)
        await guard.correct(d.alice, d.table, Correction(operation_id=uuid.uuid4(), character_ref=d.refs[0],
                                                         text='Il pleut depuis ce matin.', lang='fr'), RID)
        await d.agents.drain(d.table)
        return await guard.undo_turn(d.gm, d.table, Operation(operation_id=uuid.uuid4()), RID)

    done = asyncio.run(play())
    narrator = [r.messages[-1].content for r in d.provider.requests if 'MAÎTRE DU JEU' in r.messages[0].content]
    assert 'X CARD' in narrator[1] and 'araignées' in narrator[1] and 'Borin' not in narrator[1].split('X CARD')[1]
    assert not guard.guard(d.table).get('x_card')  # carte traitée : plus rien en attente
    with Session(d.store.engine) as db:
        retracted = [a for a in db.exec(select(Activity).where(Activity.type == 'agent.narration')).all()
                     if a.payload.get('retracted')]
    assert [a.payload['data']['text'] for a in retracted] == ['La scène bascule : le groupe se retrouve dehors.']
    # Annulé : gm-agents a oublié le dernier tour de jeu et sa correction ; le premier tour reste.
    assert gm_memory(d) == ['Elarion: J’avance.', 'Des araignées descendent du plafond.']
    assert done['unrestored'] == [] and not guard.undo_target(d.table)
