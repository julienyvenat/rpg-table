"""Garde-fous de table, lots 2 et 3 (CDC « Garde-fous de table », GF-8 à GF-15).

Carte X : n'importe quel participant la joue (commande WebSocket `x_card.play`, jamais journalisée avec son auteur). La
table l'enregistre sous l'identité `service/table`, sans rien qui désigne un joueur, l'annonce à tous et la pose sur le
tour suivant du MJ IA (`x_card`), jusqu'à ce que gm-agents réponde `x_card.applied`. Avec un MJ humain, l'annonce suffit.

« Corriger » : un joueur signale une erreur en une phrase ; un tour `correction` du MJ IA reprend sa dernière narration.
Correction refusée par gm-agents (faits établis) : l'hôte peut l'appliquer quand même (`correction_forced`).

« Annuler le dernier tour » : avant chaque tour de jeu du MJ IA, la table garde un instantané (état de la table, rang du
journal, version de la fiche de chaque PJ). L'hôte seul revient à cet instantané : gm-agents oublie le tour, chaque fiche
revient à sa version (rpg-characters `revert_state`), la table reprend son état et tout ce qui a suivi est marqué annulé.
Un seul tour : l'instantané est consommé.
"""
from copy import deepcopy
from typing import Literal
from uuid import UUID, uuid5

import asyncio
from pydantic import Field as InputField
from sqlmodel import Session, select

from rpg_table.actions import ActionCommand, Activity, AgentAction, Operation, activity_view
from rpg_table.errors import TableError

CORRECTION_MAX = 300
NAMESPACE = UUID('6a1f7c52-3e4b-4d1e-9f0c-2b7a5d8e1c43')
SHEET_SECONDS = 2


class Correction(Operation):
    """« Corriger » (GF-12) : l'erreur en une phrase, signalée par le joueur de ce personnage."""
    character_ref: str = InputField(pattern=r'^characters:character/[0-9a-f-]{36}$')
    text: str = InputField(min_length=1, max_length=CORRECTION_MAX, strict=True)
    lang: Literal['en', 'fr'] = 'en'


class CorrectionTurn(ActionCommand):
    """Tour du MJ IA fait par la table : reprendre sa dernière narration. Jamais accepté d'un client."""
    trigger: Literal['correction', 'correction_forced'] = 'correction'


class Sheets:
    """État de jeu des PJ dans rpg-characters : version courante et retour à une version passée."""

    def __init__(self, sources):
        self.sources = sources

    async def version(self, ref, rid):
        ident = ref.removeprefix('characters:character/')
        body = await self.sources.read('characters', f'/api/v1/characters/{ident}/rules-context', rid)
        version = body.get('character_version') if isinstance(body, dict) else None
        if type(version) is not int:
            raise TableError(503)
        return version

    async def revert(self, ref, target, current, operation, rid):
        import httpx
        from rpg_table.auth import bounded_json
        ident = ref.removeprefix('characters:character/')
        token = await self.sources._token('characters', rid, scopes=['characters:state'])
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                transport=self.sources.transports.get('characters', self.sources.transport)) as client:
            return await bounded_json(client, 'POST', self.sources.origins['characters'] + f'/api/v1/characters/{ident}/state',
                headers={'X-Request-ID': rid, 'Authorization': 'Bearer ' + token},
                json={'kind': 'revert_state', 'target_version': target, 'expected_version': current, 'operation_id': operation})


class TableGuard:
    def __init__(self, rooms, *, sheets=None):
        self.rooms, self.store = rooms, rooms.store
        self.sheets = sheets or Sheets(rooms.sources)

    @property
    def console(self):
        return self.rooms.console

    def guard(self, session):
        return self.console.data(session).get('guard') or {}

    async def announce(self, session, events):
        from rpg_table.realtime import Room
        for event in events:
            await self.rooms.broadcast(self.rooms.rooms.setdefault(session, Room()), event)

    def write(self, session, change, events=()):
        """État des garde-fous dans celui de la console (une transaction), activités sous l'identité de la table."""
        def apply(data):
            guard = dict(data.get('guard') or {})
            if change(guard) is False:
                return None
            return data | {'guard': guard}
        return self.console.system_apply(session, apply, lambda data: list(events))[1]

    # ---- carte X (GF-8 à GF-11) ----
    async def x_card(self, actor, session, rid):
        """Aucun auteur n'est gardé ni montré : ni dans l'activité, ni dans l'état, ni dans le journal du service."""
        if actor.get('token_use') != 'user':
            raise TableError(403)
        context = await self.rooms.hub.authorize(actor, session, rid, permission='read')
        if context.get('role') not in ('player', 'gm'):
            raise TableError(403)
        ai = context.get('gm_type') == 'ai'
        def change(guard):
            guard['x_card'] = ai or guard.get('x_card', False)
        await self.announce(session, self.write(session, change, [('x_card.played', {}, 'public')]))
        return {'played': True}

    def x_card_pending(self, session):
        return bool(self.guard(session).get('x_card'))

    def x_card_applied(self, session):
        def change(guard):
            if not guard.get('x_card'):
                return False
            guard['x_card'] = False
        self.write(session, change)

    # ---- « Corriger » (GF-12, GF-13) ----
    async def correct(self, actor, session, command, rid):
        turn = CorrectionTurn(operation_id=command.operation_id, character_ref=command.character_ref,
                              text=command.text, lang=command.lang)
        return await self.rooms.agents.enqueue(actor, session, turn, rid)

    async def force(self, actor, session, ident, command, rid):
        """L'hôte tranche : la correction refusée part quand même, en son nom, pour le même personnage."""
        await self.console.host(actor, session, rid, write=True)
        action = self.store.get_action(session, ident)
        if action.payload.get('trigger') != 'correction':
            raise TableError(404)
        with self.store.lock, Session(self.store.engine) as db:
            refused = db.exec(select(Activity).where(Activity.session_id == session, Activity.action_id == ident,
                                                     Activity.type == 'agent.correction.refused')).first()
        if refused is None:
            raise TableError(409, code='correction_not_refused')
        turn = CorrectionTurn(operation_id=command.operation_id, character_ref=action.payload['character_ref'],
                              text=action.payload['text'], lang=action.payload['lang'], trigger='correction_forced')
        return await self.rooms.agents.enqueue(actor, session, turn, rid)

    async def retract_turn(self, session, gm_turn_id, actor_sub):
        """Correction appliquée : l'ancienne narration du tour repris disparaît des écrans ; le journal la garde, barrée."""
        from rpg_table.realtime import Room
        from rpg_table.store import RoomRecord
        views = []
        async with self.rooms.rooms.setdefault(session, Room()).lock:
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                rows = db.exec(select(Activity).where(Activity.session_id == session, Activity.type == 'agent.narration')).all()
                room = db.get(RoomRecord, session)
                for row in rows:
                    if (row.payload or {}).get('turn_id') != gm_turn_id or row.payload.get('retracted'):
                        continue
                    row.payload = dict(row.payload, retracted=True)
                    db.add(row)
                    views.append(activity_view(self.store._activity(db, room, actor_sub, 'narration.retracted',
                                                                    {'event_id': row.id}, 'public')))
                db.commit()
        await self.announce(session, views)

    async def on_frame(self, action, frame):
        """Événements de gm-agents qui touchent les garde-fous (appelé après l'enregistrement de chaque événement)."""
        if frame['event'] == 'x_card.applied':
            self.x_card_applied(action.session_id)
        elif frame['event'] == 'correction.applied':
            turn = frame['data'].get('replaces_turn_id')
            if isinstance(turn, str):
                await self.retract_turn(action.session_id, turn, action.actor_sub)

    # ---- instantané par tour et « Annuler le dernier tour » (GF-14, GF-15) ----
    async def snapshot(self, action, context, rid):
        """Avant un tour de jeu du MJ IA : de quoi revenir exactement à l'état d'avant. Une fiche illisible est notée
        (elle sera signalée à l'annulation), jamais bloquante."""
        from rpg_table.store import RoomRecord, StateEvent
        owners = await self.rooms.hub.owners(context, action.session_id, rid)
        refs = sorted(ref for ref in owners if ref.startswith('characters:'))
        async def version(ref):
            try:
                return await asyncio.wait_for(self.sheets.version(ref, rid), SHEET_SECONDS)
            except Exception:  # noqa: BLE001 - fiche injoignable : notée, le tour part quand même
                return None
        versions = await asyncio.gather(*(version(ref) for ref in refs))
        with self.store.lock, Session(self.store.engine) as db:
            seq = db.get(RoomRecord, action.session_id).seq
            last = db.exec(select(StateEvent.id).where(StateEvent.session_id == action.session_id)
                           .order_by(StateEvent.seq.desc())).first()
        point = {'action_id': action.id, 'seq': seq, 'state_event': last, 'characters': dict(zip(refs, versions))}
        def change(guard):
            guard['undo'] = point
        self.write(action.session_id, change)

    def undo_target(self, session):
        return self.guard(session).get('undo')

    async def undo_turn(self, actor, session, command, rid):
        from rpg_table.state import State
        from rpg_table.store import RoomRecord, StateEvent
        context = await self.console.host(actor, session, rid, write=True)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        operation = str(command.operation_id)
        with self.store.lock, Session(self.store.engine) as db:
            done = db.exec(select(StateEvent).where(StateEvent.session_id == session, StateEvent.actor_sub == actor['sub'],
                                                    StateEvent.operation_id == operation)).first()
            if done is not None:
                if (done.payload.get('change') or {}).get('type') != 'turn.undone':
                    raise TableError(409)
                return deepcopy(done.payload['change']['receipt'])
        point = self.undo_target(session)
        if not point:
            raise TableError(409, code='undo_unavailable')
        with self.store.lock, Session(self.store.engine) as db:
            busy = db.exec(select(AgentAction).where(AgentAction.session_id == session,
                                                     AgentAction.status.in_(('queued', 'running', 'uncertain')))).first()
            action = db.get(AgentAction, point['action_id'])
            target = db.get(StateEvent, point['state_event']) if point['state_event'] else None
        if busy is not None:
            raise TableError(409, code='turn_running')
        # 1. gm-agents oublie le tour (mémoire de séance et de campagne) ; s'il refuse, rien n'a encore changé.
        link = self.store.agent_link(session)
        if action is not None and action.gm_turn_id and link and link.gm_session_id:
            agents = self.rooms.agents
            await agents.client.request('POST', f'/sessions/{link.gm_session_id}/turns/{action.gm_turn_id}/rewind', rid,
                body={'subject_sub': actor['sub'], 'operation_id': agents.control_operation('undo-turn', session, actor['sub'],
                                                                                            command.operation_id)})
        # 2. Chaque fiche revient à sa version d'avant le tour ; une fiche injoignable est signalée, pas bloquante.
        unrestored = []
        for ref, before in point['characters'].items():
            try:
                if before is None:
                    raise TableError(503)
                current = await self.sheets.version(ref, rid)
                if current != before:
                    await self.sheets.revert(ref, before, current, str(uuid5(NAMESPACE, f'{operation}:{ref}')), rid)
            except Exception:  # noqa: BLE001 - signalée à la table, jamais bloquante
                unrestored.append(ref)
        # 3. La table reprend son état d'avant le tour, et l'annonce.
        source = deepcopy(target.payload['state']) if target else State().model_dump(mode='json')
        for token in source['tokens']:
            token.pop('owner_sub', None)
        restored = State.model_validate(source)
        owners = await self.rooms.hub.owners(context, session, rid)
        with self.store.lock, Session(self.store.engine) as db:
            version = db.get(RoomRecord, session).version
        receipt = {'operation_id': operation, 'undone': 'action/' + point['action_id'], 'since_seq': point['seq'],
                   'unrestored': unrestored}
        update = SimpleUpdate(operation_id=command.operation_id, expected_version=version)
        event, _ = self.store.update_state(session, context['campaign_ref'], actor['sub'], update, owners,
            action='guard.undo', transform=lambda state: restored,
            change={'type': 'turn.undone', 'receipt': receipt})
        def change(guard):
            guard.pop('undo', None)
        announced = self.write(session, change, [('turn.undone', {'since_seq': point['seq'],
                                                                  'unrestored': len(unrestored)}, 'public')])
        await self.announce(session, [event, *announced])
        return receipt


class SimpleUpdate(Operation):
    expected_version: int
