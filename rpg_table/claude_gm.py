"""Claude comme MJ IA, côté table (CDC Claude comme MJ IA v1.0, lots 3 et 4 : CM-9 à CM-14).

Le Claude d'un MJ de la campagne (son abonnement personnel) mène la partie par la passerelle MCP de gm-agents, qui
relaie ici avec le jeton de service de gm-agents et le sujet du membre (`operator_sub`, vérifié par la passerelle auprès
du hub). La table ne croit pas ce sujet sur parole : l'hôte doit avoir choisi « Claude de ce membre » comme MJ IA dans la
console (`ai.driver`, console.py) et le membre doit être MJ actif de la campagne au hub, à chaque appel.

- Attente (CM-9) : `wait` tient l'appel ouvert jusqu'à un événement ou au délai. Les actions des joueurs et les jets
  demandés par Claude qui viennent d'être lancés sont des travaux en attente : ils sont redonnés à chaque appel tant que
  Claude n'y a pas répondu, si bien qu'une coupure n'en perd aucun et qu'une reprise n'en applique aucun deux fois.
- Résumé et état courant (CM-10) : relus depuis les écritures durables de la table, jamais depuis la mémoire de Claude.
- Narration (CM-11) : `narration.published`, lue à voix haute par la TV comme celle d'un MJ humain ; refusée si elle cite
  une difficulté (CM-8). Elle répond aux actions (`in_reply_to`) et narre l'issue des jets (`resolves`), une seule fois.
- Supervision (CM-12 à CM-14) : la console de l'hôte journalise tout (console.py), la suspension s'applique par
  `Hub.authorize`, l'indicateur public « Le MJ réfléchit… » et l'alerte « Le MJ ne répond plus » viennent d'ici.
- Plusieurs Claude MJ (YVE-72, CM-19 à CM-21) : les assistants nommés par l'hôte suivent la partie (attente, état,
  résumé) sans rien prendre ni jamais parler à la table ; ils proposent au principal par des notes entre MJ, que le
  principal reçoit dans son attente et dont il fait ce qu'il veut. Quand la vigie déclare le principal injoignable, la
  relève automatique s'annonce (console.py) et s'applique si l'hôte ne l'annule pas.
"""
import asyncio
import os
import re
from contextlib import suppress
from datetime import datetime, timezone
from time import monotonic, time
from typing import Literal
from uuid import UUID, uuid4, uuid5, NAMESPACE_URL

from pydantic import Field as InputField, StrictInt
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field, Session, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict


def bounded_env(name, default, low, high):
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        raise ValueError(f'{name} must be a number') from None
    if not low <= value <= high:
        raise ValueError(f'{name} must lie between {low} and {high}')
    return value


# Délai d'un appel d'attente : sous les ~60 s au bout desquelles un client MCP courant abandonne une requête
# (à mesurer dans l'application Claude, CDC §16) ; Claude rappelle aussitôt, l'attente coûte presque rien.
WAIT_MAX_S = bounded_env('TABLE_CLAUDE_WAIT_MAX_S', 50, 5, 600)
# Silence au bout duquel un Claude qui avait du travail en cours est déclaré injoignable (CM-15).
SILENCE_S = bounded_env('TABLE_CLAUDE_SILENCE_S', 180, 20, 3600)
POLL_S = 1.0
LOG_BATCH = 40  # événements du journal par réponse ; actions et jets passent devant
TEXT_MAX = 8000
# CM-8 : aucune difficulté chiffrée dans la narration (« DD 15 », « DC 12 », « difficulté de 14 », « seuil : 10 »).
CITED_DIFFICULTY = re.compile(r'\b(?:dd|dc|nd)\s*[:=]?\s*\d{1,3}\b|\b(?:difficult[ée]|difficulty|seuil|threshold)\s*'
                              r'(?:de|du|of|est|is|était|was|à|:|=)?\s*(?:de\s+)?\d{1,3}\b', re.I)
ACTION_REF = r'^action/[0-9a-f-]{36}$'
HIDDEN_REF = r'^hidden-roll/[0-9a-f-]{36}$'
INSTRUCTIONS = {
    'active': 'Répondez aux actions et narrez l’issue des jets lancés (gm_narrate), puis rappelez gm_wait_for_event.',
    'suspended': 'L’hôte a suspendu le MJ IA : n’écrivez rien, rappelez seulement gm_wait_for_event.',
    'human': 'L’hôte a repris la main en MJ humain : n’écrivez rien ; rappelez gm_wait_for_event pour savoir s’il vous la rend.',
    'assistant': ('Vous êtes MJ assistant : ne narrez jamais et ne demandez aucun jet. Proposez au MJ principal (gm_send_note : '
                  'réplique de PNJ, tactique des monstres, point de règle) ; il garde le dernier mot. Puis rappelez gm_wait_for_event.'),
}


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


class ClaudeLink(SQLModel, table=True):
    """État de la boucle de Claude pour une session : curseur du journal de table, jets déjà annoncés, signes de vie."""
    session_id: str = Field(primary_key=True)
    operator_sub: str
    cursor: int = 0
    delivered_rolls: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    last_call_at: float = 0
    waiting: int = 0
    thinking: bool = False
    alert: str | None = None


class ClaudeClaim(SQLModel, table=True):
    """Action de joueur remise à Claude, sans réponse pour l'instant ; redonnée à chaque appel jusqu'à sa narration."""
    action_id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    operator_sub: str
    claimed_at: float
    deliveries: int = 1


class ClaudeAssistantLink(SQLModel, table=True):
    """Curseur du journal de table pour un MJ assistant (CM-19) : il suit la partie sans rien prendre ni signe de vie."""
    session_id: str = Field(primary_key=True)
    operator_sub: str = Field(primary_key=True)
    cursor: int = 0
    last_call_at: float = 0


class Operator(Strict):
    operator_sub: str = InputField(min_length=1, max_length=200, strict=True)


class WaitCommand(Operator):
    timeout_s: StrictInt | None = InputField(default=None, ge=1, le=600)
    # Relire le journal depuis ce numéro (reprise dans une nouvelle conversation) ; sinon le curseur de la table.
    since_seq: StrictInt | None = InputField(default=None, ge=0)


class NarrateCommand(Operator):
    operation_id: UUID
    text: str = InputField(min_length=1, max_length=TEXT_MAX, strict=True)
    lang: Literal['fr', 'en'] = 'fr'
    # Réplique d'un PNJ : son nom est affiché ; la voix reste celle de la table (CM-11).
    speaker: str | None = InputField(default=None, min_length=1, max_length=80, strict=True)
    in_reply_to: list[str] = InputField(default_factory=list, max_length=6)
    resolves: list[str] = InputField(default_factory=list, max_length=6)


class ToolLog(Operator):
    """Lecture faite par Claude à la passerelle (lore, règles, fiches) : journalisée pour l'hôte (CM-12)."""
    tool: str = InputField(pattern=r'^gm_[a-z_]{1,60}$')
    arguments: str = InputField(default='', max_length=300, strict=True)
    code: str = InputField(default='ok', pattern=r'^[a-z_]{1,60}$')


class NoteCommand(Operator):
    """Note entre Claude MJ, jamais montrée aux joueurs : proposition d'un assistant au principal, consigne du principal."""
    operation_id: UUID
    text: str = InputField(min_length=1, max_length=TEXT_MAX // 4, strict=True)
    kind: Literal['npc', 'monster', 'rules', 'note'] = 'note'
    speaker: str | None = InputField(default=None, min_length=1, max_length=80, strict=True)
    lang: Literal['fr', 'en'] = 'fr'


class SummaryCommand(Operator):
    operation_id: UUID
    text: str = InputField(min_length=1, max_length=TEXT_MAX, strict=True)
    lang: Literal['fr', 'en'] = 'fr'


def short(text, size=400):
    text = str(text or '').strip()
    return text if len(text) <= size else text[:size - 1] + '…'


def cites_difficulty(text):
    return CITED_DIFFICULTY.search(text) is not None


class ClaudeGm:
    def __init__(self, rooms, console):
        self.rooms, self.console = rooms, console
        self.store, self.hub = rooms.store, rooms.hub
        self.watchdog = None

    # ---- outils ----
    def room(self, session):
        from rpg_table.realtime import Room
        return self.rooms.rooms.setdefault(session, Room())

    def signal(self, session):
        room = self.room(session)
        if getattr(room, 'claude_signal', None) is None:
            room.claude_signal = asyncio.Event()
        return room.claude_signal

    def claimed(self, action_id):
        with self.store.lock, Session(self.store.engine) as db:
            return db.get(ClaudeClaim, action_id) is not None

    # ---- autorité ----
    @staticmethod
    def role(data, operator):
        """« principal » (le Claude qui mène), « assistant » (CM-19) ou None (ni l'un ni l'autre)."""
        claude = data['ai'].get('claude') or {}
        if data['ai'].get('driver') == 'claude' and claude.get('operator_sub') == operator:
            return 'principal'
        if any(a['operator_sub'] == operator for a in data['ai'].get('assistants', [])):
            return 'assistant'
        return None

    async def authority(self, actor, session, operator, rid, *, write=False, assistant=False):
        """Jeton de service de gm-agents (la passerelle), Claude désigné par l'hôte (principal, ou assistant quand
        `assistant`), membre encore MJ de la campagne. Rend aussi le rôle du Claude à cette table."""
        if actor.get('token_use') != 'service':
            raise TableError(403)
        context = await self.hub.authorize(actor, session, rid, permission='write' if write else 'read', gm=True,
                                           running=write)
        if context['gm_type'] != 'ai':
            raise TableError(409, code='human_gm_session')
        self.store.snapshot(session, context['campaign_ref'], role='gm')
        data = self.console.data(session)
        role = self.role(data, operator)
        if role is None:
            raise TableError(409, code='claude_not_designated')
        if role == 'assistant' and not assistant:
            raise TableError(409, code='claude_assistant_only')  # une seule voix narrative : celle du principal
        membership = await self.hub.membership(operator, context['campaign_ref'], rid)
        if not membership.active or membership.role != 'gm':
            raise TableError(403, code='claude_operator_not_gm')
        return context, data, role

    def status(self, data, role='principal'):
        ai = data['ai']
        if role == 'assistant':
            if ai['controller'] == 'human':
                return 'human'
            return 'suspended' if ai['suspended'] else 'assistant'
        if ai.get('driver') != 'claude':
            return 'released'
        if ai['controller'] == 'human':
            return 'human'
        return 'suspended' if ai['suspended'] else 'active'

    # ---- boucle d'attente (CM-9) ----
    def link(self, db, session, operator):
        from rpg_table.store import RoomRecord
        link = db.get(ClaudeLink, session)
        if link is None or link.operator_sub != operator:
            # Nouveau Claude : il commence au présent ; l'état courant et le résumé lui donnent le passé (CM-10).
            room = db.get(RoomRecord, session)
            link = link or ClaudeLink(session_id=session, operator_sub=operator)
            link.operator_sub, link.cursor, link.delivered_rolls = operator, room.seq if room else 0, []
            link.thinking, link.alert = False, None
        return link

    async def touch(self, session, operator, delta):
        """Entrée (+1) ou sortie (-1) d'un appel : signe de vie, alerte levée, indicateur recalculé."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            link = self.link(db, session, operator)
            link.waiting = max(0, link.waiting + delta)
            link.last_call_at = time()
            cleared = link.alert is not None
            link.alert = None
            db.add(link); db.commit()
        if cleared:
            await self.console.withdraw_auto(session, operator)
        await self.refresh(session, force=cleared)

    def thinking(self, db, session, link):
        """« Le MJ réfléchit… » (CM-14) : Claude a du travail remis et n'est pas revenu attendre."""
        if link is None or link.waiting:
            return False
        if db.exec(select(ClaudeClaim).where(ClaudeClaim.session_id == session)).first():
            return True
        return bool(self.rolled(db, session) & set(link.delivered_rolls))

    def owes(self, db, session, link):
        """Claude a du travail : remis sans réponse, ou en file sans qu'il vienne le prendre (action, jet lancé non annoncé)."""
        from rpg_table.actions import AgentAction
        if self.thinking(db, session, link):
            return True
        if self.store.lifecycle_status(db, session) != 'running':
            return False  # partie en pause : rien n'est remis à Claude, il n'a pas à venir le prendre
        if self.rolled(db, session) - set(link.delivered_rolls):
            return True
        return db.exec(select(AgentAction).where(AgentAction.session_id == session, AgentAction.kind == 'action',
            AgentAction.status == 'queued', AgentAction.cancel_requested.is_(False))).first() is not None

    def rolled(self, db, session):
        from rpg_table.hidden_rolls import HiddenRoll
        return {row.id for row in db.exec(select(HiddenRoll).where(HiddenRoll.session_id == session,
            HiddenRoll.author_kind == 'ai', HiddenRoll.status == 'rolled')).all()}

    async def refresh(self, session, *, force=False):
        """Diffuse l'indicateur public quand il change (téléphones, TV, console)."""
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            link = db.get(ClaudeLink, session)
            if link is None:
                return
            thinking = self.thinking(db, session, link)
            changed = force or thinking != link.thinking
            link.thinking = thinking
            db.add(link); db.commit()
            payload = {'thinking': thinking, 'unresponsive': link.alert == 'unresponsive'}
        if changed:
            await self.rooms.broadcast(self.room(session), {'v': 1, 'type': 'ai.status', 'event_id': str(uuid4()),
                'created_at': now(), 'payload': payload})

    def public_status(self, session):
        with self.store.lock, Session(self.store.engine) as db:
            link = db.get(ClaudeLink, session)
            return {'thinking': bool(link and link.thinking), 'unresponsive': bool(link and link.alert == 'unresponsive')}

    async def wait(self, actor, session, command, rid):
        context, data, role = await self.authority(actor, session, command.operator_sub, rid, assistant=True)
        if role == 'assistant':
            return await self.observe(session, command)
        operator = command.operator_sub
        timeout = min(command.timeout_s or WAIT_MAX_S, WAIT_MAX_S)
        deadline = monotonic() + timeout
        await self.touch(session, operator, +1)
        try:
            since = command.since_seq
            while True:
                signal = self.signal(session)
                signal.clear()
                data = self.console.data(session)
                status = self.status(data)
                if status == 'released':
                    raise TableError(409, code='claude_not_designated')
                batch = await self.collect(session, context, operator, since=since, claim=status == 'active')
                since = None
                remaining = deadline - monotonic()
                if batch['events'] or remaining <= 0:
                    return batch | {'status': status, 'timed_out': not batch['events'], 'instructions': INSTRUCTIONS[status]}
                with suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(signal.wait(), timeout=min(POLL_S, remaining))
        finally:
            await self.touch(session, operator, -1)

    async def observe(self, session, command):
        """Attente d'un MJ assistant : le journal (actions, narrations du principal, notes des autres MJ) et les travaux en
        attente, en lecture seule. Il ne prend rien, ne lève aucune alerte et ne compte pas comme signe de vie du principal."""
        operator = command.operator_sub
        deadline = monotonic() + min(command.timeout_s or WAIT_MAX_S, WAIT_MAX_S)
        since = command.since_seq
        while True:
            signal = self.signal(session)
            signal.clear()
            data = self.console.data(session)
            if self.role(data, operator) != 'assistant':
                raise TableError(409, code='claude_not_designated')
            status = self.status(data, 'assistant')
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                link = self.assistant_link(db, session, operator)
                cursor = link.cursor if since is None else since
                db.add(link); db.commit()
            events, last = self.log_events(session, cursor, viewer=operator, assistant=True)
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                link = self.assistant_link(db, session, operator)
                link.cursor, link.last_call_at = max(link.cursor, last), time()
                db.add(link); db.commit()
            since = None
            remaining = deadline - monotonic()
            if events or remaining <= 0:
                return {'events': events, 'cursor': max(cursor, last), 'pending': self.pending_view(session),
                        'status': status, 'timed_out': not events, 'instructions': INSTRUCTIONS[status]}
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(signal.wait(), timeout=min(POLL_S, remaining))

    def assistant_link(self, db, session, operator):
        from rpg_table.store import RoomRecord
        link = db.get(ClaudeAssistantLink, (session, operator))
        if link is None:
            room = db.get(RoomRecord, session)  # comme le principal, il commence au présent (CM-10 pour le passé)
            link = ClaudeAssistantLink(session_id=session, operator_sub=operator, cursor=room.seq if room else 0)
        return link

    def pending_view(self, session):
        """Travaux en attente vus par un assistant : actions sans réponse, jets à narrer, jets attendus ; rien n'est pris."""
        from rpg_table.actions import AgentAction
        from rpg_table.hidden_rolls import HiddenRoll, hidden_view
        with self.store.lock, Session(self.store.engine) as db:
            names = self.names(db, session)
            actions = db.exec(select(AgentAction).where(AgentAction.session_id == session, AgentAction.kind == 'action',
                AgentAction.status.in_(['queued', 'running']), AgentAction.cancel_requested.is_(False))
                .order_by(AgentAction.seq)).all()
            rolls = db.exec(select(HiddenRoll).where(HiddenRoll.session_id == session, HiddenRoll.author_kind == 'ai',
                HiddenRoll.status.in_(['requested', 'rolled'])).order_by(HiddenRoll.created_at)).all()
            items = [self.roll_item(hidden_view(row), names) for row in rolls]
            return {'actions': [self.action_item(row, names, redelivered=row.status == 'running') for row in actions][:20],
                    'rolls_to_narrate': [i for i in items if i['status'] == 'rolled'][:20],
                    'rolls_awaited': [i for i in items if i['status'] == 'requested'][:20]}

    async def collect(self, session, context, operator, *, since=None, claim=True):
        """Événements nouveaux (journal de table après le curseur) et travaux en attente (actions, jets lancés)."""
        from rpg_table.actions import AgentAction, action_view
        from rpg_table.hidden_rolls import HiddenRoll, hidden_view
        from rpg_table.store import RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            link = self.link(db, session, operator)
            cursor = link.cursor if since is None else since
        events, last = self.log_events(session, cursor, viewer=operator)
        claimed, cancelled = [], []
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            link = self.link(db, session, operator)
            link.cursor = max(link.cursor, last)
            names = self.names(db, session)
            rows = db.exec(select(AgentAction).where(AgentAction.session_id == session, AgentAction.kind == 'action',
                AgentAction.status.in_(['queued', 'running'])).order_by(AgentAction.seq)).all()
            pending_actions = []
            for row in rows:
                claim_row = db.get(ClaudeClaim, row.id)
                if row.cancel_requested:
                    if claim_row is not None:
                        cancelled.append(row.id)
                    continue
                if row.status == 'queued' and claim and self.store.lifecycle_status(db, session) == 'running':
                    claimed.append(row.id)
                elif claim_row is None:
                    continue  # en file pendant une pause : pas encore remise à Claude
                else:
                    claim_row.deliveries += 1
                    db.add(claim_row)
                pending_actions.append(self.action_item(row, names, redelivered=row.status == 'running'))
            rolled = db.exec(select(HiddenRoll).where(HiddenRoll.session_id == session, HiddenRoll.author_kind == 'ai',
                HiddenRoll.status.in_(['requested', 'rolled'])).order_by(HiddenRoll.created_at)).all()
            to_narrate, awaited = [], []
            fresh_rolls = []
            for row in rolled:
                item = self.roll_item(hidden_view(row), names)
                if row.status == 'requested':
                    awaited.append(item)
                    continue
                to_narrate.append(item)
                if row.id not in link.delivered_rolls:
                    fresh_rolls.append(item)
                    link.delivered_rolls = [*link.delivered_rolls, row.id][-200:]
            db.add(link); db.commit()
        for ident in claimed:
            await self.take(session, operator, ident)
        for ident in cancelled:
            await self.cancelled(session, ident)
        work = [{'type': 'action_cancelled', 'action_id': 'action/' + ident} for ident in cancelled]
        work.extend(dict(item, type='player_action') for item in pending_actions
                    if item['action_id'].removeprefix('action/') in claimed)
        work.extend(dict(item, type='roll_completed') for item in fresh_rolls)
        events = work + events
        await self.refresh(session)
        return {'events': events, 'cursor': max(cursor, last),
                'pending': {'actions': pending_actions[:20], 'rolls_to_narrate': to_narrate[:20], 'rolls_awaited': awaited[:20]}}

    def names(self, db, session):
        from rpg_table.store import PersistentState
        state = db.get(PersistentState, session)
        return {t.get('source_ref'): t.get('name') for t in (state.data.get('tokens', []) if state else [])
                if isinstance(t, dict) and t.get('source_ref')}

    @staticmethod
    def action_item(row, names, *, redelivered=False):
        ref = row.payload.get('character_ref')
        return {'action_id': 'action/' + row.id, 'character_ref': ref, 'character': names.get(ref) or ref,
                'player_sub': row.actor_sub, 'text': row.payload.get('text', ''), 'redelivered': redelivered}

    @staticmethod
    def roll_item(view, names):
        result = view.get('result') or {}
        return {'hidden_roll_id': view['hidden_roll_id'], 'kind': view['kind'], 'status': view['status'],
                'label': view['label'], 'reason': view['reason'], 'expression': view['expression'],
                'character_ref': view['character_ref'], 'character': names.get(view['character_ref']) or view['character_ref'],
                # Difficulté et issue : pour Claude (vision MJ, CM-5), jamais à citer dans la narration (CM-8).
                'difficulty': view['difficulty'], 'total': result.get('total'), 'natural': result.get('natural'),
                # No `crit`: what a natural 20 or 1 does belongs to the module (Starfinder 2e: one degree, not a critical);
                # the engine's `outcome` says what the roll gave.
                'outcome': view['outcome']}

    def log_events(self, session, cursor, *, viewer=None, assistant=False):
        """Ce qui s'est passé à la table depuis le curseur et que Claude doit savoir (vue MJ, sans ses propres écritures)."""
        from rpg_table.console import ai_subject
        events, last, offset = [], cursor, 0
        while True:
            rows, total = self.store.messages(session, cursor, limit=100, offset=offset, role='gm')
            for event in rows:
                item = self.log_item(event, ai_subject, viewer, assistant)
                if item and len(events) == LOG_BATCH:
                    return events, last  # la suite au prochain appel : le curseur ne dépasse rien de non remis
                last = max(last, event.get('seq') or 0)
                if item:
                    events.append(item)
            offset += len(rows)
            if not rows or offset >= total or offset >= 500:
                return events, last

    @staticmethod
    def log_item(event, ai_subject, viewer=None, assistant=False):
        type_, payload, seq = event.get('type'), event.get('payload') or {}, event.get('seq')
        if type_ == 'ai.note':
            if payload.get('operator_sub') == viewer:
                return None
            return {'type': 'gm_note', 'seq': seq, 'from': payload.get('operator_sub'), 'role': payload.get('role'),
                    'kind': payload.get('kind'), 'speaker': payload.get('speaker'), 'text': short(payload.get('text'), 2000)}
        if assistant and type_ == 'narration.published' and payload.get('by') == 'claude':
            # L'assistant suit ce que le principal a dit à la table, pour proposer juste.
            return {'type': 'narration', 'seq': seq, 'speaker': payload.get('speaker'), 'text': short(payload.get('text'), 1000)}
        if type_ == 'chat.message' and not ai_subject(payload.get('actor_sub')):
            if payload.get('to') not in (None, 'gm') or payload.get('channel') not in ('adventure', None):
                return None
            return {'type': 'chat', 'seq': seq, 'from': payload.get('actor_sub'), 'private': payload.get('to') == 'gm',
                    'text': short(payload.get('text'), 1000)}
        if type_ == 'roll.result' and not ai_subject(payload.get('actor_sub')) and payload.get('visibility') == 'public':
            return {'type': 'player_roll', 'seq': seq, 'from': payload.get('actor_sub'), 'expression': payload.get('expression'),
                    'total': payload.get('total'), 'reason': short(payload.get('reason'), 200)}
        if type_ == 'state.updated':
            change = payload.get('change') or {}
            if change.get('type') in ('mode.set', 'session.pause', 'session.resume', 'session.end', 'console.undo') \
                    and not ai_subject(payload.get('actor_sub')):
                return {'type': 'table_changed', 'seq': seq, 'change': {k: change.get(k) for k in ('type', 'mode', 'undone_change')}}
            return None
        if type_ in ('console.suspended', 'console.resumed', 'console.taken_over', 'console.driver', 'console.assistants',
                     'narration.retracted'):
            return {'type': 'control', 'seq': seq, 'event': type_,
                    **({'retracted': payload.get('event_id')} if type_ == 'narration.retracted' else {})}
        if type_ == 'narration.published' and payload.get('by') != 'claude':
            return {'type': 'host_narration', 'seq': seq, 'text': short(payload.get('text'), 1000)}
        return None

    async def take(self, session, operator, ident):
        """Une action en file est remise à Claude : « en cours » pour le joueur, réfléchit pour la table."""
        from rpg_table.actions import AgentAction, action_view, activity_view
        from rpg_table.store import RoomRecord
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            row = db.get(AgentAction, ident)
            if row is None or row.status != 'queued' or db.get(ClaudeClaim, ident):
                return
            row.status, row.started_at = 'running', time()
            event = self.store._activity(db, db.get(RoomRecord, session), row.actor_sub, 'action.running',
                action_view(row), row.visibility)
            db.add_all([row, ClaudeClaim(action_id=ident, session_id=session, operator_sub=operator, claimed_at=time())])
            db.commit()
            view = activity_view(event)
        await self.rooms.broadcast(self.room(session), view)

    async def finish(self, session, ident, status):
        from rpg_table.actions import AgentAction
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            claim = db.get(ClaudeClaim, ident)
            row = db.get(AgentAction, ident)
            current = row.status if row is not None else None
            if claim is not None:
                db.delete(claim)
            db.commit()
        if current is not None and current not in ('completed', 'cancelled', 'failed'):
            event = self.store.update_action(ident, status=status)
            if event:
                await self.rooms.broadcast(self.room(session), event)

    async def cancelled(self, session, ident):
        """Action annulée par son joueur ou par l'hôte pendant que Claude y réfléchissait."""
        await self.finish(session, ident, 'cancelled')
        await self.refresh(session)

    async def release(self, session, *, requeue=True):
        """L'hôte (ou la relève) change de MJ IA : les actions remises à Claude sans réponse reviennent en file pour le Claude
        choisi ou pour le MJ IA interne s'il est relié (jamais perdues) ; sans aucun des deux, ou quand un MJ humain reprend
        la main (`requeue` faux), elles sont closes plutôt que de bloquer la file (CM-15). Le Claude choisi est guetté dès
        ce moment : s'il ne vient jamais attendre, la vigie alerte l'hôte."""
        from rpg_table.actions import AgentAction
        link = self.store.agent_link(session)
        control = self.store.ai_control(session)
        claude = control.get('driver') == 'claude'
        successor = requeue and (claude or bool(link and link.status == 'ready'))
        with self.store.lock, Session(self.store.engine) as db:
            idents = [c.action_id for c in db.exec(select(ClaudeClaim).where(ClaudeClaim.session_id == session)).all()]
        for ident in idents:
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                row, claim = db.get(AgentAction, ident), db.get(ClaudeClaim, ident)
                if claim is not None:
                    db.delete(claim)
                running = row is not None and row.status == 'running'
                requeue = running and not row.cancel_requested and successor
                db.commit()
            if running:
                event = self.store.update_action(ident, status='queued' if requeue else 'cancelled')
                if event:
                    await self.rooms.broadcast(self.room(session), event)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            link = db.get(ClaudeLink, session)
            if link is not None:
                db.delete(link)
                db.flush()
            if claude and control.get('operator'):
                fresh = self.link(db, session, control['operator'])
                fresh.last_call_at = time()
                db.add(fresh)
            db.commit()
        await self.rooms.broadcast(self.room(session), {'v': 1, 'type': 'ai.status', 'event_id': str(uuid4()),
            'created_at': now(), 'payload': {'thinking': False, 'unresponsive': False}})
        self.signal(session).set()

    # ---- narration (CM-11) ----
    async def narrate(self, actor, session, command, rid):
        from rpg_table.actions import AgentAction, AgentControl, activity_view
        from rpg_table.action_store import digest
        from rpg_table.hidden_rolls import HiddenRoll, HiddenRollStep
        from rpg_table.store import RoomRecord, JournalDelivery
        if not command.text.strip():
            raise TableError(422)
        if cites_difficulty(command.text) or cites_difficulty(command.speaker or ''):
            raise TableError(422, code='hidden_difficulty_cited')
        replies = [self.ref(value, 'action/') for value in command.in_reply_to]
        resolves = [self.ref(value, 'hidden-roll/') for value in command.resolves]
        context, _, _ = await self.authority(actor, session, command.operator_sub, rid, write=True)
        await self.touch(session, command.operator_sub, 0)
        operation = str(command.operation_id)
        hashed = digest({'kind': 'claude.narration', 'body': command.model_dump(mode='json')})
        async with self.room(session).lock:
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                room = db.get(RoomRecord, session)
                if room is None or room.campaign_ref != context['campaign_ref']:
                    raise TableError(404)
                old = db.get(AgentControl, (session, actor['sub'], operation))
                if old:
                    if old.command_hash != hashed or old.response is None:
                        raise TableError(409)
                    receipt, view = old.response, None
                else:
                    if self.store.any_operation_used(db, session, actor['sub'], operation):
                        raise TableError(409)
                    if self.role(self.console.read(db, session)[0], command.operator_sub) != 'principal':
                        raise TableError(409, code='claude_not_designated')  # relevé entre-temps : une seule voix
                    self.store.require_running(db, session)
                    for ident in replies:
                        row = db.get(AgentAction, ident)
                        if row is None or row.session_id != session or db.get(ClaudeClaim, ident) is None:
                            raise TableError(409, code='action_not_pending')
                    for ident in resolves:
                        row = db.get(HiddenRoll, ident)
                        if row is None or row.session_id != session or row.author_kind != 'ai' or row.status != 'rolled':
                            raise TableError(409, code='roll_not_pending')
                    payload = {'actor_sub': actor['sub'], 'text': command.text, 'lang': command.lang, 'by': 'claude',
                               'operator_sub': command.operator_sub, 'speaker': command.speaker,
                               'in_reply_to': ['action/' + i for i in replies]}
                    event = self.store._activity(db, room, actor['sub'], 'narration.published', payload, 'public')
                    event.operation_id = operation
                    receipt = {'operation_id': operation, 'event_id': event.id, 'seq': event.seq,
                               'answered': payload['in_reply_to'], 'resolved': ['hidden-roll/' + i for i in resolves]}
                    db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation,
                                        command_hash=hashed, response=receipt))
                    db.add(JournalDelivery(event_id=event.id, session_id=session, entry={
                        'event_id': event.id, 'type': 'narration', 'visibility': 'public', 'text': command.text,
                        'data': {'actor_sub': actor['sub'], 'operation_id': operation, 'lang': command.lang, 'by': 'claude',
                                 'speaker': command.speaker}}))
                    db.commit()
                    view = activity_view(event)
            if view:
                await self.rooms.broadcast(self.room(session), view)
        # Réponses et issues : idempotentes, rejouées sans effet si la narration l'était (reprise après coupure).
        for ident in replies:
            await self.finish(session, ident, 'completed')
        for ident in resolves:
            step = HiddenRollStep(operation_id=uuid5(NAMESPACE_URL, f'rpg-table:claude-resolve:{operation}:{ident}'))
            with suppress(TableError):
                await self.rooms.hidden.step(actor, session, ident, 'resolve', step, rid)
        await self.refresh(session)
        return receipt

    @staticmethod
    def ref(value, prefix):
        try:
            if not value.startswith(prefix):
                raise ValueError()
            return str(UUID(value.removeprefix(prefix)))
        except (ValueError, AttributeError):
            raise TableError(422) from None

    async def log_tool(self, actor, session, command, rid):
        from rpg_table.actions import activity_view
        from rpg_table.store import RoomRecord
        _, _, role = await self.authority(actor, session, command.operator_sub, rid, assistant=True)
        if role == 'principal':
            await self.touch(session, command.operator_sub, 0)
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            event = self.store._activity(db, db.get(RoomRecord, session), actor['sub'], 'ai.tool',
                {'tool': command.tool, 'arguments': command.arguments, 'code': command.code,
                 'operator_sub': command.operator_sub}, 'gm')
            db.commit()
            view = activity_view(event)
        await self.rooms.broadcast(self.room(session), view)
        return {'event_id': view['event_id'], 'seq': view['seq']}

    # ---- résumé et état courant (CM-10) ----
    async def write_summary(self, actor, session, command, rid):
        """Fin de session (parcours §5, 6) : Claude écrit le résumé dans le journal ; relu par gm_session_summary."""
        from rpg_table.actions import AgentControl, activity_view
        from rpg_table.action_store import digest
        from rpg_table.store import RoomRecord, JournalDelivery
        if not command.text.strip():
            raise TableError(422)
        context, _, _ = await self.authority(actor, session, command.operator_sub, rid, write=True)
        operation = str(command.operation_id)
        hashed = digest({'kind': 'claude.summary', 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            room = db.get(RoomRecord, session)
            old = db.get(AgentControl, (session, actor['sub'], operation))
            if old:
                if old.command_hash != hashed or old.response is None:
                    raise TableError(409)
                return old.response
            if self.store.any_operation_used(db, session, actor['sub'], operation):
                raise TableError(409)
            event = self.store._activity(db, room, actor['sub'], 'ai.summary',
                {'text': command.text, 'lang': command.lang, 'operator_sub': command.operator_sub}, 'gm')
            event.operation_id = operation
            receipt = {'operation_id': operation, 'event_id': event.id, 'seq': event.seq}
            db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation, command_hash=hashed,
                                response=receipt))
            db.add(JournalDelivery(event_id=event.id, session_id=session, entry={'event_id': event.id, 'type': 'narration',
                'visibility': 'gm', 'text': command.text, 'data': {'kind': 'session_summary', 'lang': command.lang}}))
            db.commit()
            view = activity_view(event)
        await self.rooms.broadcast(self.room(session), view)
        return receipt

    async def summary(self, actor, session, operator, rid):
        """Le fil de la partie, pour reprendre après une longue session ou dans une nouvelle conversation."""
        from rpg_table.actions import Activity, AgentAction
        from rpg_table.hidden_rolls import HiddenRoll, hidden_view
        from rpg_table.store import SessionSnapshot
        context, _, _ = await self.authority(actor, session, operator, rid, assistant=True)
        with self.store.lock, Session(self.store.engine) as db:
            names = self.names(db, session)
            saved = db.exec(select(Activity).where(Activity.session_id == session, Activity.type == 'ai.summary')
                .order_by(Activity.seq.desc()).limit(3)).all()
            told = db.exec(select(Activity).where(Activity.session_id == session,
                Activity.type.in_(['narration.published', 'agent.narration'])).order_by(Activity.seq.desc()).limit(15)).all()
            actions = db.exec(select(AgentAction).where(AgentAction.session_id == session, AgentAction.kind == 'action')
                .order_by(AgentAction.seq.desc()).limit(15)).all()
            rolls = db.exec(select(HiddenRoll).where(HiddenRoll.session_id == session)
                .order_by(HiddenRoll.created_at.desc()).limit(10)).all()
            snapshot = db.exec(select(SessionSnapshot).where(SessionSnapshot.session_id == session)
                .order_by(SessionSnapshot.seq.desc())).first()
            narrations = []
            for row in reversed(told):
                payload = row.payload or {}
                text = payload.get('text') if row.type == 'narration.published' else (payload.get('data') or {}).get('text')
                if payload.get('retracted'):
                    continue
                narrations.append({'seq': row.seq, 'at': row.created_at, 'by': payload.get('by') or
                                   ('ai' if row.type == 'agent.narration' else 'host'), 'speaker': payload.get('speaker'),
                                   'text': short(text, 600)})
            return {'campaign_ref': context['campaign_ref'],
                    'saved_summaries': [{'at': row.created_at, 'text': short(row.payload.get('text'), 3000)} for row in saved],
                    'last_pause_summary': snapshot.journal if snapshot else None,
                    'recent_narrations': narrations,
                    'recent_actions': [self.action_item(row, names) | {'status': row.status} for row in reversed(actions)],
                    'recent_rolls': [self.roll_item(hidden_view(row), names) for row in reversed(rolls)]}

    async def current(self, actor, session, operator, rid):
        """État courant de la table, vision MJ (CM-5) : mode, scène, horloge, combat, pions, éléments, travaux en attente."""
        context, data, role = await self.authority(actor, session, operator, rid, assistant=True)
        snapshot = self.store.snapshot(session, context['campaign_ref'], role='gm')
        if role == 'assistant':  # l'assistant ne touche ni au curseur ni aux jets annoncés du principal
            pending = {'pending': self.pending_view(session), 'cursor': None}
        else:
            pending = await self.collect(session, context, operator, claim=False)
        with self.store.lock, Session(self.store.engine) as db:
            lifecycle = self.store.lifecycle_status(db, session)
        tokens = []
        for token in snapshot.get('tokens', [])[:60]:
            rules = token.get('rules') or {}
            # identified=false: players and the TV only see a nameless silhouette (CB-DA-4) until identify_token.
            tokens.append({k: token.get(k) for k in ('id', 'name', 'source_ref', 'visibility', 'x', 'y')}
                          | {'identified': token.get('identified', True), 'hit_points': rules.get('hit_points'),
                             'conditions': [c.get('condition') if isinstance(c, dict) else c for c in rules.get('conditions', [])][:10]}
                          | ({'altitude_m': token['altitude_m']} if token.get('altitude_m') else {}))
        notes = snapshot.get('notes') or {}
        return {'campaign_ref': context['campaign_ref'], 'session_state': lifecycle, 'status': self.status(data, role),
                'role': role, 'assistants': [a['operator_sub'] for a in data['ai'].get('assistants', [])],
                'version': snapshot.get('version'), 'mode': snapshot.get('mode'), 'scene': snapshot.get('scene'),
                'current_scene': notes.get('current_scene'), 'clock': snapshot.get('clock'), 'combat': snapshot.get('combat'),
                'tokens': tokens,
                'elements': [{k: e.get(k) for k in ('id', 'label', 'kind', 'visibility')} for e in snapshot.get('elements', [])][:60],
                'players': [{'player_sub': p.get('user_id'), 'character_ref': p.get('character_ref')}
                            for p in context.get('participants', []) if p.get('role') == 'player'][:12],
                'pending': pending['pending'], 'cursor': pending['cursor']}

    async def sessions(self, actor, campaign, operator, rid):
        """Les tables de cette campagne où l'hôte a confié la partie au Claude de ce membre, comme principal ou comme
        assistant (lookup de la passerelle). Pour le principal, `connected` : un appel d'attente est ouvert en ce moment ;
        `idle_s` : secondes depuis son dernier appel (ou sa désignation). Le script local de relève lance Claude Code
        quand son Claude est désigné et que personne ne mène."""
        from rpg_table.console import ConsoleState
        from rpg_table.store import RoomRecord
        if actor.get('token_use') != 'service':
            raise TableError(403)
        with self.store.lock, Session(self.store.engine) as db:
            rows = db.exec(select(ConsoleState, RoomRecord).join(RoomRecord, RoomRecord.id == ConsoleState.session_id)
                .where(RoomRecord.campaign_ref == campaign)).all()
            candidates = [state.session_id for state, _ in rows if self.role(state.data, operator)
                          and self.store.lifecycle_status(db, state.session_id) != 'ended']
        items = []
        for session in candidates[:10]:
            with suppress(TableError):
                _, data, role = await self.authority(actor, session, operator, rid, assistant=True)
                idle = connected = None
                if role == 'principal':
                    with self.store.lock, Session(self.store.engine) as db:
                        link = db.get(ClaudeLink, session)
                    if link is not None and link.operator_sub == operator:
                        idle, connected = max(0, int(time() - link.last_call_at)), link.waiting > 0
                items.append({'session_id': session, 'status': self.status(data, role), 'role': role, 'idle_s': idle,
                              'connected': connected})
        return {'items': items}

    async def send_note(self, actor, session, command, rid):
        """Note entre Claude MJ (CM-19), au MJ seulement : l'assistant propose (réplique de PNJ, monstres, règles), le
        principal décide et parle seul à la table ; le principal peut aussi confier une consigne à ses assistants."""
        from rpg_table.actions import AgentControl, activity_view
        from rpg_table.action_store import digest
        from rpg_table.store import RoomRecord
        if cites_difficulty(command.speaker or ''):
            raise TableError(422, code='hidden_difficulty_cited')
        _, _, role = await self.authority(actor, session, command.operator_sub, rid, write=True, assistant=True)
        if role == 'principal':
            await self.touch(session, command.operator_sub, 0)
        operation = str(command.operation_id)
        hashed = digest({'kind': 'claude.note', 'body': command.model_dump(mode='json')})
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            old = db.get(AgentControl, (session, actor['sub'], operation))
            if old:
                if old.command_hash != hashed or old.response is None:
                    raise TableError(409)
                return old.response
            if self.store.any_operation_used(db, session, actor['sub'], operation):
                raise TableError(409)
            event = self.store._activity(db, db.get(RoomRecord, session), actor['sub'], 'ai.note',
                {'operator_sub': command.operator_sub, 'role': role, 'kind': command.kind, 'speaker': command.speaker,
                 'text': command.text, 'lang': command.lang}, 'gm')
            event.operation_id = operation
            receipt = {'operation_id': operation, 'event_id': event.id, 'seq': event.seq, 'role': role}
            db.add(AgentControl(session_id=session, actor_sub=actor['sub'], operation_id=operation, command_hash=hashed,
                                response=receipt))
            db.commit()
            view = activity_view(event)
        await self.rooms.broadcast(self.room(session), view)
        self.signal(session).set()
        return receipt

    # ---- vigie (CM-15) ----
    def start(self):
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            for link in db.exec(select(ClaudeLink)).all():
                link.waiting = 0  # aucun appel ne survit au redémarrage du service
                db.add(link)
            db.commit()
        self.watchdog = asyncio.create_task(self.watch())

    async def close(self):
        if self.watchdog:
            self.watchdog.cancel()
            with suppress(asyncio.CancelledError):
                await self.watchdog

    async def watch(self):
        while True:
            await asyncio.sleep(5)
            with suppress(Exception):
                await self.check()

    async def check(self, at=None):
        """Claude avait du travail et ne rappelle plus (limite d'usage, conversation fermée, réseau) : la table l'indique et
        l'hôte est alerté. La partie n'est jamais bloquée : la relève automatique annonce le suivant de l'ordre de l'hôte,
        qui prend la main après le délai laissé à l'hôte pour annuler ou choisir quelqu'un d'autre (CM-21)."""
        from rpg_table.store import RoomRecord
        from rpg_table.actions import activity_view
        at = time() if at is None else at
        alerted = []
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            for link in db.exec(select(ClaudeLink).where(ClaudeLink.alert.is_(None), ClaudeLink.waiting == 0)).all():
                data = self.console.data(link.session_id)
                if self.status(data) != 'active' or at - link.last_call_at < SILENCE_S or not self.owes(db, link.session_id, link):
                    continue
                link.alert = 'unresponsive'
                event = self.store._activity(db, db.get(RoomRecord, link.session_id), 'service/table', 'ai.alert',
                    {'alert': 'unresponsive', 'operator_sub': link.operator_sub, 'silent_s': int(at - link.last_call_at)}, 'gm')
                db.add(link)
                alerted.append((link.session_id, activity_view(event), link.operator_sub))
            db.commit()
        for session, view, operator in alerted:
            await self.rooms.broadcast(self.room(session), view)
            await self.refresh(session, force=True)
            await self.console.auto_relief(session, operator, at)  # CM-21 : le suivant de l'ordre est annoncé
        await self.console.apply_due(at)
        return [session for session, _, _ in alerted]


def attach_claude(app, rooms, actor, query, claude):
    from fastapi import Query, Request

    @app.get('/api/v1/ai-gm/sessions')
    async def claude_sessions(request: Request, campaign_ref: str = Query(pattern=r'^campaign/[A-Za-z0-9_-]{1,191}$'),
                              operator_sub: str = Query(min_length=1, max_length=200)):
        query(request, {'campaign_ref', 'operator_sub'})
        return await claude.sessions(await actor(request), campaign_ref, operator_sub, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ai-gm/wait')
    async def claude_wait(ident: UUID, body: WaitCommand, request: Request):
        query(request, set())
        return await claude.wait(await actor(request), str(ident), body, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ai-gm/state')
    async def claude_state(ident: UUID, request: Request, operator_sub: str = Query(min_length=1, max_length=200)):
        query(request, {'operator_sub'})
        return await claude.current(await actor(request), str(ident), operator_sub, request.state.request_id)

    @app.get('/api/v1/sessions/{ident}/ai-gm/summary')
    async def claude_summary(ident: UUID, request: Request, operator_sub: str = Query(min_length=1, max_length=200)):
        query(request, {'operator_sub'})
        return await claude.summary(await actor(request), str(ident), operator_sub, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ai-gm/narrations')
    async def claude_narrate(ident: UUID, body: NarrateCommand, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await claude.narrate(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ai-gm/journal')
    async def claude_log_tool(ident: UUID, body: ToolLog, request: Request):
        query(request, set())
        return await claude.log_tool(await actor(request), str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ai-gm/notes')
    async def claude_send_note(ident: UUID, body: NoteCommand, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await claude.send_note(principal, str(ident), body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/ai-gm/summaries')
    async def claude_write_summary(ident: UUID, body: SummaryCommand, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await claude.write_summary(principal, str(ident), body, request.state.request_id)

    return claude
