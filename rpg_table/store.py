"""Durable chat and journal outbox; independent of in-memory connections."""
from datetime import datetime, timezone
import hashlib
import json
from threading import RLock
from uuid import uuid4

from sqlalchemy import Column, JSON, UniqueConstraint, literal, union_all, func, true, false
from sqlmodel import SQLModel, Field, Session, create_engine, select
from sqlalchemy.pool import StaticPool

from rpg_table.errors import TableError
from rpg_table.state import State, project_state, project_event
from rpg_table.migrations import upgrade
from rpg_table.dice import parse, evaluate
from rpg_table.actions import AgentLink, AgentAction, Activity, AgentCancellation, AgentControl, activity_view
from rpg_table.action_store import ActionStore
from rpg_table.preparation import TablePreparation
from rpg_table.rules import RulesResolution, RulesReferral
from rpg_table.zones import ZonePlacement
from rpg_table.hidden_rolls import HiddenRoll, HiddenRollOperation, HiddenRollStore
from rpg_table.console import ConsoleState, ConsoleReceipt
from rpg_table.scenes import SceneRecord
from rpg_table.claude_gm import ClaudeLink, ClaudeClaim, ClaudeAssistantLink
from rpg_table.vision_store import Audience, VisionStore, MapWalls, MapLights, MapTerrain, MapElevation, MapScene3D, Exploration
from rpg_table.loot import LootShare
from rpg_table.market import MarketStall
from rpg_table.observer_chat import ObserverChatStore, ObserverMessage


class RoomRecord(SQLModel, table=True):
    id: str = Field(primary_key=True)
    campaign_ref: str
    version: int = 1
    seq: int = 0


class ChatEvent(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('session_id', 'actor_sub', 'operation_id'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    text: str
    created_at: str
    # Private message recipient ('gm' or a subject); absent for table-wide messages.
    recipient: str | None = None


class ChatDetails(SQLModel, table=True):
    """Additive metadata: historical ChatEvent rows remain unchanged and readable."""
    event_id: str = Field(primary_key=True, foreign_key='chatevent.id')
    channel: str = Field(index=True)
    author_role: str
    character_ref: str | None = None
    # Chat vocal, lot 3 (CV-10) : message privé dit à la voix au MJ IA puis retranscrit.
    spoken: bool | None = None


class JournalDelivery(SQLModel, table=True):
    event_id: str = Field(primary_key=True)
    session_id: str
    entry: dict = Field(sa_column=Column(JSON, nullable=False))
    status: str = 'pending'
    attempts: int = 0
    next_attempt: float = 0



class PersistentState(SQLModel, table=True):
    session_id: str = Field(primary_key=True)
    data: dict = Field(sa_column=Column(JSON, nullable=False))


class StateEvent(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('session_id', 'actor_sub', 'operation_id'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    command_hash: str
    payload: dict = Field(sa_column=Column(JSON, nullable=False))
    created_at: str



class SessionLifecycle(SQLModel, table=True):
    """Table-side lifecycle; no row means 'running'. 'ended' is terminal."""
    session_id: str = Field(primary_key=True)
    status: str
    updated_seq: int = 0
    updated_at: str


class SessionSnapshot(SQLModel, table=True):
    """State (turns/combat, map, tokens), roster and journal summary saved at pause or end."""
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    kind: str
    seq: int
    version: int
    state: dict = Field(sa_column=Column(JSON, nullable=False))
    participants: list = Field(sa_column=Column(JSON, nullable=False))
    journal: dict = Field(sa_column=Column(JSON, nullable=False))
    created_at: str


class TokenIdentity(SQLModel, table=True):
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    source_ref: str



class RollRecord(SQLModel, table=True):
    __table_args__ = (UniqueConstraint('session_id', 'seq'), UniqueConstraint('session_id', 'actor_sub', 'operation_id'))
    id: str = Field(primary_key=True)
    session_id: str = Field(index=True)
    seq: int
    actor_sub: str
    operation_id: str
    command_hash: str
    visibility: str = Field(index=True)
    payload: dict = Field(sa_column=Column(JSON, nullable=False))
    created_at: str


def roll_view(row):
    return {'v': 1, 'type': 'roll.result', 'event_id': row.id, 'seq': row.seq,
        'created_at': row.created_at, 'payload': row.payload}


def roll_text(payload, reason, lang):
    """Journal line of a roll (YVE-542): « Sauvegarde de Force · Brunhild : 14 + 5 = 19 », the same detail as the screens
    (the kept die, every die thrown when there are more, the bonus, the total)."""
    kept, dice, modifier = payload['kept'], payload['dice'], payload['modifier']
    detail = ' + '.join(str(die) for die in kept) + (f" ({', '.join(str(die) for die in dice)})" if len(dice) > len(kept) else '')
    detail += (f' + {modifier}' if modifier > 0 else f' − {-modifier}' if modifier else '') + f" = {payload['total']}"
    return (reason or payload['expression']) + (' : ' if lang == 'fr' else ': ') + detail


def correction_view(row, correction):
    """The corrected roll as a live event of its own (its own id, so a screen that knows the roll still takes it)."""
    return {'v': 1, 'type': 'roll.corrected', 'event_id': correction['event_id'], 'seq': row.seq,
        'created_at': correction['at'], 'payload': row.payload}


# What passes a turn (JU-15): after one of these a player can no longer correct a roll, only the GM can.
TURN_CHANGES = {'combat.start', 'combat.next', 'combat.end_turn', 'combat.end'}

def state_view(row, role, vision=None):
    return project_event({'v': 1, 'type': 'state.updated', 'event_id': row.id, 'seq': row.seq,
        'created_at': row.created_at, 'payload': row.payload}, role, vision=vision)

def chat_view(row, details=None):
    payload = {'actor_sub': row.actor_sub, 'text': row.text, 'operation_id': row.operation_id,
        'channel': details.channel if details else 'adventure',
        'author_role': details.author_role if details else None,
        'character_ref': details.character_ref if details else None}
    if row.recipient:
        payload['to'] = row.recipient
    if details is not None and details.spoken:
        payload['spoken'] = True
    return {'v': 1, 'type': 'chat.message', 'event_id': row.id, 'seq': row.seq,
        'created_at': row.created_at, 'payload': payload}


def chat_audience(role, subject):
    """SQL filter twin of state.chat_visible: private lines reach author, recipient and GMs only."""
    if role == 'gm':
        return true()
    mine = (ChatEvent.actor_sub == subject) | (ChatEvent.recipient == subject) if subject else false()
    return ChatEvent.recipient.is_(None) | mine


def state_command_hash(command, action=None, token_id=None):
    request = command.model_dump(mode='json', exclude_unset=bool(action))
    # Preserve pre-combat operation fingerprints while keeping PATCH omission meaningful.
    if action == 'move' and request.get('override_speed') is False:
        request.pop('override_speed')
    if action is None and request.get('state', {}).get('combat') is None:
        request.get('state', {}).pop('combat', None)
    if action is None and 'state' in request:
        # Display fields postdate stored fingerprints; only explicit ones are part of the command.
        for key in ('mode', 'fog', 'elements', 'notes', 'scene', 'clock'):
            if key not in command.state.model_fields_set:
                request['state'].pop(key, None)
        fog = request['state'].get('fog')
        if isinstance(fog, dict):
            # The NAS hidden areas postdate lot 1 fingerprints, and the NAS build dropped an empty fog.
            if not fog.get('hidden'):
                fog.pop('hidden', None)
            if fog == {'enabled': False, 'revealed': []}:
                request['state'].pop('fog')
        # The v1.2 GM bookkeeping postdates stored fingerprints: drop it while it keeps its default.
        notes = request['state'].get('notes')
        if isinstance(notes, dict):
            if notes.get('current_scene') == '':
                notes.pop('current_scene')
            if notes.get('off_script') is False:
                notes.pop('off_script')
        for element in request['state'].get('elements') or []:
            if element.get('visited') is False:
                element.pop('visited')
    if action:
        request.update(action=action, token_id=token_id)
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


class Store(ActionStore, HiddenRollStore, VisionStore, ObserverChatStore):
    def __init__(self, database_url):
        options = {}
        if database_url.startswith('sqlite:'):
            options['connect_args'] = {'check_same_thread': False, 'timeout': 5}
            if database_url in ('sqlite://', 'sqlite:///:memory:'):
                options['poolclass'] = StaticPool
        self.engine = create_engine(database_url, **options)
        self.lock = RLock()
        from rpg_table.npc_speech import NpcSpeech  # paroles des PNJ (identité des PNJ, lot 5) : table additive
        from rpg_table.ranges import RangeRequest  # exceptions de portée (mesure des distances, lot 2) : additive
        from rpg_table.drawings import DrawingColor, PinnedDrawing  # dessin et pointeur partagé, lot 0 : additive
        from rpg_table.media_recovery import PendingImage  # image en attente (messages guidés, lot 2) : additive
        from rpg_table.one_click import DiceModeSetting  # mode de dés mémorisé (jets en un clic, lot 1) : additive
        from rpg_table.travel import TravelOperation, TravelRecord  # voyage de la campagne (carte du monde, lot 2) : additive
        upgrade(self.engine, [RoomRecord.__table__, ChatEvent.__table__, JournalDelivery.__table__],
            [PersistentState.__table__, StateEvent.__table__, TokenIdentity.__table__], RollRecord.__table__,
            [AgentLink.__table__, AgentAction.__table__, Activity.__table__, AgentCancellation.__table__, AgentControl.__table__],
            [TablePreparation.__table__], [ChatDetails.__table__],
            [SessionLifecycle.__table__, SessionSnapshot.__table__], [RulesResolution.__table__, RulesReferral.__table__],
            [HiddenRoll.__table__, HiddenRollOperation.__table__],
            [ConsoleState.__table__, ConsoleReceipt.__table__], [ZonePlacement.__table__], [SceneRecord.__table__, NpcSpeech.__table__, PendingImage.__table__],
            [ClaudeLink.__table__, ClaudeClaim.__table__, ClaudeAssistantLink.__table__],
            [MapWalls.__table__, Exploration.__table__, MapLights.__table__, MapTerrain.__table__, MapElevation.__table__, MapScene3D.__table__], [LootShare.__table__, MarketStall.__table__],
            [RangeRequest.__table__], [DrawingColor.__table__, PinnedDrawing.__table__],
            [DiceModeSetting.__table__], [TravelRecord.__table__, TravelOperation.__table__], [ObserverMessage.__table__])
        self.init_vision()

    def transaction(self, db):
        if self.engine.dialect.name == 'sqlite':
            db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        elif self.engine.dialect.name == 'postgresql':
            db.connection().exec_driver_sql('SELECT pg_advisory_xact_lock(718242)')

    def create(self, session_id, campaign):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room:
                if room.campaign_ref != campaign:
                    raise TableError(409)
                return {'id': 'table/' + room.id, 'version': room.version}
            room = RoomRecord(id=session_id, campaign_ref=campaign)
            db.add(room)
            db.commit()
            return {'id': 'table/' + room.id, 'version': room.version}

    def snapshot(self, session_id, campaign, role='player', subject=None, drawing=False):
        """`subject`: the player whose characters' vision applies on a map with walls; None for the TV (the party).
        `drawing`: for a screen (WebSocket), the GM also gets what its clouds are drawn from (lot 7)."""
        with self.lock, Session(self.engine) as db:
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            state = db.get(PersistentState, session_id)
            payload = state.data if state else State().model_dump(mode='json')
            view = self.vision_view(payload, campaign, role, subject, drawing=drawing)
            return project_state(payload, role, view) | {'version': room.version, 'last_seq': room.seq}

    def messages(self, session_id, after=0, limit=50, offset=0, role='player', subject=None, seer=..., counted=True):
        """`subject`: private chat audience; `seer`: whose vision on a map with walls (default: `subject`); `counted`:
        False when the caller pages by `after` alone (the WebSocket resume), the total is then None."""
        seer = subject if seer is ... else seer
        with self.lock, Session(self.engine) as db:
            visible_chat = select(ChatEvent.id.label('event_id'), ChatEvent.seq.label('seq'), literal('chat').label('kind')).where(
                ChatEvent.session_id == session_id, ChatEvent.seq > after, chat_audience(role, subject))
            visible_rolls = select(RollRecord.id.label('event_id'), RollRecord.seq.label('seq'), literal('roll').label('kind')).where(
                RollRecord.session_id == session_id, RollRecord.seq > after)
            if role != 'gm':
                visible_rolls = visible_rolls.where(RollRecord.visibility == 'public')
            visible_activities = select(Activity.id.label('event_id'), Activity.seq.label('seq'), literal('activity').label('kind')).where(
                Activity.session_id == session_id, Activity.seq > after)
            if role != 'gm':
                visible_activities = visible_activities.where(Activity.visibility == 'public')
            index = union_all(visible_chat,
                select(StateEvent.id.label('event_id'), StateEvent.seq.label('seq'), literal('state').label('kind'))
                    .where(StateEvent.session_id == session_id, StateEvent.seq > after), visible_rolls, visible_activities).subquery()
            total = db.exec(select(func.count()).select_from(index)).one() if counted else None
            page = db.execute(select(index).order_by(index.c.seq, index.c.event_id).offset(offset).limit(limit)).all()
            room = db.get(RoomRecord, session_id)
            # Past states are projected with the vision of their own token positions (and today's memory).
            vision = Audience(self, session_id, room.campaign_ref, role, seer, history=True) if room else None
            rows = [chat_view(db.get(ChatEvent, row.event_id), db.get(ChatDetails, row.event_id)) if row.kind == 'chat'
                else state_view(db.get(StateEvent, row.event_id), role, vision) if row.kind == 'state'
                else activity_view(db.get(Activity, row.event_id), role, vision) if row.kind == 'activity'
                else roll_view(db.get(RollRecord, row.event_id)) for row in page]
            return rows, total

    def private_messages(self, session_id, after=0, limit=50):
        """GM inbox and outbox of whispers (COM-6): every private line of the session, oldest first."""
        with self.lock, Session(self.engine) as db:
            query = select(ChatEvent).where(ChatEvent.session_id == session_id, ChatEvent.recipient.is_not(None), ChatEvent.seq > after)
            rows = db.exec(query.order_by(ChatEvent.seq).limit(limit)).all()
            return [chat_view(row, db.get(ChatDetails, row.id)) for row in rows]

    def chat_history(self, session_id, channel, *, before_seq=None, limit=50, role='player', subject=None):
        with self.lock, Session(self.engine) as db:
            query = select(ChatEvent).outerjoin(ChatDetails, ChatDetails.event_id == ChatEvent.id).where(
                ChatEvent.session_id == session_id, func.coalesce(ChatDetails.channel, 'adventure') == channel,
                chat_audience(role, subject))
            if before_seq is not None:
                query = query.where(ChatEvent.seq < before_seq)
            page = db.exec(query.order_by(ChatEvent.seq.desc()).limit(limit + 1)).all()
            items = [chat_view(row, db.get(ChatDetails, row.id)) for row in reversed(page[:limit])]
            return {'items': items, 'next_before_seq': page[limit - 1].seq if len(page) > limit else None}

    def state_operation(self, session_id, campaign, actor_sub, command, *, action=None, token_id=None):
        command_hash = state_command_hash(command, action, token_id)
        with self.lock, Session(self.engine) as db:
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            operation = str(command.operation_id)
            if self.new_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            for model in (ChatEvent, RollRecord, StateEvent):
                old = db.exec(select(model).where(model.session_id == session_id,
                    model.actor_sub == actor_sub, model.operation_id == operation)).first()
                if old:
                    if not isinstance(old, StateEvent) or old.command_hash != command_hash:
                        raise TableError(409)
                    return state_view(old, 'gm')
            if room.version != command.expected_version:
                raise TableError(409)
        return None

    def update_state(self, session_id, campaign, actor_sub, command, owners, *, transform=None, action=None, token_id=None, prepare=None, change=None, finish=None):
        command_hash = state_command_hash(command, action, token_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            operation = str(command.operation_id)
            if self.new_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            if db.exec(select(RollRecord).where(RollRecord.session_id == session_id,
                    RollRecord.actor_sub == actor_sub, RollRecord.operation_id == operation)).first():
                raise TableError(409)
            if db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id,
                    ChatEvent.actor_sub == actor_sub, ChatEvent.operation_id == operation)).first():
                raise TableError(409)
            old = db.exec(select(StateEvent).where(StateEvent.session_id == session_id,
                StateEvent.actor_sub == actor_sub, StateEvent.operation_id == operation)).first()
            if old:
                if old.command_hash != command_hash:
                    raise TableError(409)
                return state_view(old, 'gm'), False
            if room.version != command.expected_version:
                raise TableError(409)
            if not (action or '').startswith('session.'):
                self.require_running(db, session_id)
            current = db.get(PersistentState, session_id)
            source = current.data if current else State().model_dump(mode='json')
            if prepare:
                source = prepare(db, room, source)
            state = (transform(source) if transform else command.state).model_dump(mode='json')
            from rpg_table.ambiance import follow_mode
            state = follow_mode(current.data if current else None, state)  # PA-1 : l'ambiance suit le mode
            previous_tokens = {t['id']: t for t in (current.data['tokens'] if current else [])}
            for token in state['tokens']:
                identity = db.get(TokenIdentity, token['id'])
                if identity and (identity.session_id != session_id or identity.source_ref != token['source_ref']):
                    raise TableError(409)
                if identity is None:
                    db.add(TokenIdentity(id=token['id'], session_id=session_id, source_ref=token['source_ref']))
                token['owner_sub'] = owners.get(token['source_ref'])
                previous_token = previous_tokens.get(token['id'])
                if token['source_ref'].startswith('characters:') and previous_token and previous_token['source_ref'] == token['source_ref']:
                    token['owner_sub'] = token['owner_sub'] or previous_token.get('owner_sub')
                if token['source_ref'].startswith('characters:') and not token['owner_sub']:
                    raise TableError(422)
            if len(json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode('utf-8')) > 60000:
                raise TableError(422)
            room.version += 1
            room.seq += 1
            row = StateEvent(id=str(uuid4()), session_id=session_id, seq=room.seq, actor_sub=actor_sub,
                operation_id=operation, command_hash=command_hash,
                payload={'state': state, 'version': room.version, 'operation_id': operation} | ({'change': change} if change else {}),
                created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
            record = db.get(PersistentState, session_id) or PersistentState(session_id=session_id, data=state)
            record.data = state
            db.add_all([room, record, row])
            if finish:
                finish(db, room, row, state)
            # MV-7: what the characters now see joins their memory; a failure never blocks the change.
            self.explore(db, campaign, state)
            try:
                db.commit()
            except Exception:
                self.forget_vision()
                raise
            return state_view(row, 'gm'), True

    def lifecycle_status(self, db, session_id):
        row = db.get(SessionLifecycle, session_id)
        return row.status if row else 'running'

    def turn_owner(self, session_id, campaign):
        """Pastille du sélecteur de parties (ART-9) : le compte dont c'est le tour de combat (personnage joueur public),
        sinon None ; table absente, d'une autre campagne, en pause ou finie : None."""
        with self.lock, Session(self.engine) as db:
            room, record = db.get(RoomRecord, session_id), db.get(PersistentState, session_id)
            if room is None or record is None or room.campaign_ref != campaign or self.lifecycle_status(db, session_id) != 'running':
                return None
            state = record.data
        combat = state.get('combat') or {}
        token = next((t for t in state.get('tokens') or [] if t.get('id') == combat.get('active_token_id')), None)
        if token is None or token.get('visibility') != 'public' or not str(token.get('source_ref', '')).startswith('characters:'):
            return None
        return token.get('owner_sub')

    def require_running(self, db, session_id):
        """Paused or ended tables accept no new chat, roll, state or action: 409 with a stable code."""
        status = self.lifecycle_status(db, session_id)
        if status != 'running':
            raise TableError(409, code='session_' + status)

    def assert_running(self, session_id):
        with self.lock, Session(self.engine) as db:
            self.require_running(db, session_id)

    def lifecycle(self, session_id, campaign, role='player', subject=None):
        with self.lock, Session(self.engine) as db:
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            row = db.get(SessionLifecycle, session_id)
            result = {'status': row.status if row else 'running', 'version': room.version, 'last_seq': room.seq,
                'updated_at': row.updated_at if row else None, 'snapshot': None}
            snap = db.exec(select(SessionSnapshot).where(SessionSnapshot.session_id == session_id)
                .order_by(SessionSnapshot.seq.desc())).first()
            if snap:
                result['snapshot'] = {'id': 'snapshot/' + snap.id, 'kind': snap.kind, 'seq': snap.seq,
                    'version': snap.version, 'created_at': snap.created_at,
                    'state': project_state(snap.state, role, self.vision_view(snap.state, campaign, role, subject))}
                if role == 'gm':
                    result['snapshot'] |= {'participants': snap.participants, 'journal': snap.journal}
            return result

    def session_journal(self, db, session_id, room):
        """Journal summary at save time: counters and the last public chat lines."""
        chats = db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id).order_by(ChatEvent.seq.desc()).limit(10)).all()
        return {'last_seq': room.seq,
            'chat_count': db.exec(select(func.count()).select_from(ChatEvent).where(ChatEvent.session_id == session_id)).one(),
            'roll_count': db.exec(select(func.count()).select_from(RollRecord).where(RollRecord.session_id == session_id)).one(),
            'pending_deliveries': db.exec(select(func.count()).select_from(JournalDelivery).where(
                JournalDelivery.session_id == session_id, JournalDelivery.status == 'pending')).one(),
            'recent_chat': [{'seq': c.seq, 'actor_sub': c.actor_sub, 'text': c.text} for c in reversed(chats)]}

    def initiative(self, db, room, actor_sub, operation, bonus, visibility):
        """Called inside the combat state's transaction; source failures happen before RNG."""
        for model in (ChatEvent, StateEvent, RollRecord):
            if db.exec(select(model).where(model.session_id == room.id,
                    model.actor_sub == actor_sub, model.operation_id == operation)).first():
                raise TableError(409)
        if self.new_operation_used(db, room.id, actor_sub, operation):
            raise TableError(409)
        expression = parse('1d20' + (f'+{bonus}' if bonus >= 0 else str(bonus)))
        result = evaluate(expression)
        ident = str(uuid4())
        room.seq += 1
        payload = result | {'roll_id': 'roll/' + ident, 'actor_sub': actor_sub, 'operation_id': operation,
            'visibility': visibility, 'reason': 'Initiative', 'lang': 'en'}
        command = {'operation_id': operation, 'expression': expression.normalized,
            'visibility': visibility, 'reason': 'Initiative', 'lang': 'en'}
        digest = hashlib.sha256(json.dumps(command, sort_keys=True).encode()).hexdigest()
        row = RollRecord(id=ident, session_id=room.id, seq=room.seq, actor_sub=actor_sub,
            operation_id=operation, command_hash=digest, visibility=visibility, payload=payload,
            created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
        entry = {'event_id': ident, 'type': 'roll', 'text': roll_text(payload, 'Initiative', 'en'), 'visibility': visibility,
            'data': payload | {'source_ref': 'table:table/' + room.id}}
        db.add_all([row, JournalDelivery(event_id=ident, session_id=room.id, entry=entry)])
        return roll_view(row)

    def chat_by_operation(self, session_id, actor_sub, operation_id):
        with self.lock, Session(self.engine) as db:
            row = db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id, ChatEvent.actor_sub == actor_sub,
                ChatEvent.operation_id == operation_id)).first()
            return chat_view(row, db.get(ChatDetails, row.id)) if row else None

    def chat(self, session_id, campaign, actor_sub, operation_id, message, to=None, *, channel='adventure', author_role='player', character_ref=None, spoken=False):
        if channel not in ('adventure', 'ooc'):
            raise TableError(422)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            if self.new_operation_used(db, session_id, actor_sub, operation_id):
                raise TableError(409)
            if db.exec(select(RollRecord).where(RollRecord.session_id == session_id,
                    RollRecord.actor_sub == actor_sub, RollRecord.operation_id == operation_id)).first():
                raise TableError(409)
            if db.exec(select(StateEvent).where(StateEvent.session_id == session_id,
                    StateEvent.actor_sub == actor_sub, StateEvent.operation_id == operation_id)).first():
                raise TableError(409)
            old = db.exec(select(ChatEvent).where(ChatEvent.session_id == session_id,
                ChatEvent.actor_sub == actor_sub, ChatEvent.operation_id == operation_id)).first()
            if old:
                details = db.get(ChatDetails, old.id)
                if old.text != message or old.recipient != to or (details.channel if details else 'adventure') != channel:
                    raise TableError(409)
                return chat_view(old, details), False
            self.require_running(db, session_id)
            room.seq += 1
            row = ChatEvent(id=str(uuid4()), session_id=session_id, seq=room.seq, actor_sub=actor_sub,
                operation_id=operation_id, text=message, recipient=to,
                created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
            # The hub journal has no per-player audience: private messages stay GM-only there.
            entry = {'event_id': row.id, 'type': 'message', 'text': message, 'visibility': 'gm' if to else 'public',
                'data': {'source_ref': 'table:table/' + session_id, 'actor_sub': actor_sub, 'operation_id': operation_id, 'channel': channel}
                    | ({'to': to} if to else {})}
            db.add(room)
            db.add(row)
            # SQLAlchemy models have no ORM relationship; flush the parent first
            # so PostgreSQL enforces the metadata FK in this same transaction.
            db.flush()
            details = ChatDetails(event_id=row.id, channel=channel, author_role=author_role, character_ref=character_ref,
                                  spoken=True if spoken else None)
            db.add(details)
            # Off-topic conversations stay durable in Table, outside the story journal.
            if channel == 'adventure':
                db.add(JournalDelivery(event_id=row.id, session_id=session_id, entry=entry))
            db.commit()
            return chat_view(row, details), True

    def pending(self, now):
        with self.lock, Session(self.engine) as db:
            return db.exec(select(JournalDelivery).where(JournalDelivery.status == 'pending', JournalDelivery.next_attempt <= now)
                .order_by(JournalDelivery.next_attempt, JournalDelivery.event_id).limit(20)).all()

    def delivery(self, event_id, *, sent=False, failed=False, now=0):
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            row = db.get(JournalDelivery, event_id)
            if row:
                row.attempts += 1
                row.status = 'sent' if sent else 'failed' if failed else 'pending'
                row.next_attempt = now + min(300, 2 ** min(row.attempts, 9))
                db.add(row)
                db.commit()

    def delivery_status(self, event_id):
        with self.lock, Session(self.engine) as db:
            row = db.get(JournalDelivery, event_id)
            return row.status if row else 'not_applicable'

    def roll(self, session_id, campaign, actor_sub, command, *, internal=False):
        """`internal`: a roll the table makes for a step of its own (rules dice). Its fingerprint leaves out the name and the
        bonus, which may change before a replay (YVE-542): the step keeps its roll. It carries a mark no roll sent by a
        client has, so a client never records in advance the die of a step (a forged 20 under a derived operation: 409)."""
        expression = parse(command.expression)
        request = command.hashed(expression.normalized)
        if internal:
            request = {'internal': True} | {k: v for k, v in request.items() if k not in ('expression', 'reason', 'lang')}
        command_hash = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        operation = str(command.operation_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            if room is None or room.campaign_ref != campaign:
                raise TableError(404)
            if self.new_operation_used(db, session_id, actor_sub, operation):
                raise TableError(409)
            for model in (ChatEvent, StateEvent):
                if db.exec(select(model).where(model.session_id == session_id, model.actor_sub == actor_sub, model.operation_id == operation)).first():
                    raise TableError(409)
            old = db.exec(select(RollRecord).where(RollRecord.session_id == session_id, RollRecord.actor_sub == actor_sub, RollRecord.operation_id == operation)).first()
            if old:
                if old.command_hash != command_hash:
                    raise TableError(409)
                return roll_view(old), False
            self.require_running(db, session_id)
            result = evaluate(expression) if command.entered is None else evaluate(expression, entered=command.entered)
            ident = str(uuid4())
            room.seq += 1
            payload = result | {'roll_id': 'roll/' + ident, 'actor_sub': actor_sub, 'operation_id': operation,
                'visibility': command.visibility, 'reason': command.reason, 'lang': command.lang}
            row = RollRecord(id=ident, session_id=session_id, seq=room.seq, actor_sub=actor_sub,
                operation_id=operation, command_hash=command_hash, visibility=command.visibility, payload=payload,
                created_at=datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'))
            entry = {'event_id': ident, 'type': 'roll', 'text': roll_text(payload, command.reason, command.lang),
                'visibility': command.visibility, 'data': payload | {'source_ref': 'table:table/' + session_id}}
            db.add_all([room, row, JournalDelivery(event_id=ident, session_id=session_id, entry=entry)])
            db.commit()
            return roll_view(row), True

    def correct_roll(self, session_id, campaign, actor_sub, role, ident, command):
        """Replace the faces of a real-dice roll (JU-15): its author before the turn passes, the GM at any time.

        The roll takes a new sequence number, so a screen that reconnects gets the corrected result; the old result and who
        corrected it stay in `corrections`, and the journal notes the correction in an entry of its own."""
        operation = str(command.operation_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = db.get(RoomRecord, session_id)
            row = db.get(RollRecord, ident)
            if room is None or room.campaign_ref != campaign or row is None or row.session_id != session_id \
                    or (row.visibility != 'public' and role != 'gm'):
                raise TableError(404)
            payload = row.payload
            done = next((c for c in payload.get('corrections', []) if c['operation_id'] == operation), None)
            if done:
                if done['entered'] != command.entered:
                    raise TableError(409)
                return correction_view(row, done), False
            if role != 'gm' and row.actor_sub != actor_sub:
                raise TableError(403)
            if payload.get('source') != 'manual':
                raise TableError(422)
            first_seq = payload.get('rolled_seq', row.seq)
            if role != 'gm' and any((event.payload.get('change') or {}).get('type') in TURN_CHANGES for event in db.exec(
                    select(StateEvent).where(StateEvent.session_id == session_id, StateEvent.seq > first_seq))):
                raise TableError(403, code='turn_passed')
            self.require_running(db, session_id)
            result = evaluate(parse(payload['expression']), entered=command.entered)
            by = 'gm' if role == 'gm' else 'player'
            note = str(uuid4())
            correction = {'operation_id': operation, 'event_id': note, 'by': by, 'actor_sub': actor_sub, 'entered': command.entered,
                'previous_dice': payload['dice'], 'previous_total': payload['total'],
                'at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')}
            updated = payload | result | {'rolled_seq': first_seq, 'corrections': payload.get('corrections', []) + [correction]}
            room.seq += 1
            row.seq, row.payload = room.seq, updated
            fr = command.lang == 'fr'
            who = ('le MJ' if fr else 'the GM') if by == 'gm' else ('le joueur' if fr else 'the player')
            text = (f"Correction du jet par {who} · {updated.get('reason') or updated['expression']} : "
                f"{payload['total']} → {updated['total']}") if fr else (
                f"Roll corrected by {who} · {updated.get('reason') or updated['expression']}: {payload['total']} → {updated['total']}")
            entry = {'event_id': note, 'type': 'roll', 'text': text, 'visibility': row.visibility,
                'data': {'corrects': payload['roll_id'], 'by': by, 'source': 'manual', 'actor_sub': row.actor_sub,
                    'corrected_by': actor_sub, 'expression': updated['expression'], 'previous_total': payload['total'],
                    'total': updated['total'], 'dice': updated['dice'], 'source_ref': 'table:table/' + session_id}}
            db.add_all([room, row, JournalDelivery(event_id=note, session_id=session_id, entry=entry)])
            db.commit()
            return correction_view(row, correction), True

    def rolls(self, session_id, role='player', limit=50, offset=0):
        with self.lock, Session(self.engine) as db:
            statement = select(RollRecord).where(RollRecord.session_id == session_id)
            if role != 'gm':
                statement = statement.where(RollRecord.visibility == 'public')
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(RollRecord.seq, RollRecord.id).offset(offset).limit(limit)).all()
            return [roll_view(row) for row in rows], total
