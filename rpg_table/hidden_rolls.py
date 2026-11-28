"""Hidden rolls (CDC « Jets cachés », lots 1-3): GM secret rolls, player rolls against a hidden difficulty,
reveal and cancellation with a mandatory redo.

Only this server knows a secret result and a difficulty (SEC-1): every event, REST reply and MCP result goes
through `project_hidden_roll`, which keeps difficulty, outcome and the GM's reason off non-GM audiences until the
GM reveals the roll. Dice are always drawn here (SEC-3). A player's requested roll is an ordinary public roll
(the table sees die and total) linked to a GM-only hidden roll holding the difficulty and the outcome.
"""
from datetime import datetime, timezone
import hashlib
import json
from typing import Literal
from uuid import UUID, uuid4, uuid5

from fastapi import Query, Request
from pydantic import Field, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import SQLModel, Field as Column_, Session, select

from rpg_table.dice import parse, evaluate
from rpg_table.errors import TableError
from rpg_table.schemas import Strict

STATUSES = ('requested', 'rolled', 'resolved', 'revealed', 'cancelled')
OPEN = ('requested', 'rolled', 'resolved')
# What every member may see of a requested roll before its reveal: the request, the die and the total.
PUBLIC_REQUESTED = ('hidden_roll_id', 'kind', 'status', 'label', 'expression', 'target_sub', 'character_ref',
    'author_kind', 'roll_id', 'replaces', 'replaced_by', 'lang', 'created_at', 'updated_at', 'rolled_at')
# A secret GM roll only shows that the GM is rolling (« Le MJ lance les dés… »).
PUBLIC_SECRET = ('hidden_roll_id', 'kind', 'status', 'author_kind', 'created_at', 'updated_at')
PUBLIC_RESULT = ('expression', 'dice', 'kept', 'modifier', 'total', 'mode', 'natural', 'crit')
# The reason and the cited rule stay with the GM even after a reveal (JC-5 reveals result, difficulty, outcome).
REVEALED = PUBLIC_REQUESTED + ('difficulty', 'outcome', 'revealed_at')


class HiddenRoll(SQLModel, table=True):
    id: str = Column_(primary_key=True)
    session_id: str = Column_(index=True)
    kind: str
    status: str
    expression: str
    difficulty: int | None = None
    label: str = ''
    reason: str = ''
    rule_ref: str | None = None
    author_sub: str
    author_kind: str
    target_sub: str | None = None
    character_ref: str | None = None
    roll_id: str | None = None
    result: dict | None = Column_(default=None, sa_column=Column(JSON, nullable=True))
    outcome: str | None = None
    replaces: str | None = None
    replaced_by: str | None = None
    cancel_reason: str | None = None
    lang: str = 'en'
    created_at: str
    updated_at: str
    rolled_at: str | None = None
    resolved_at: str | None = None
    revealed_at: str | None = None
    cancelled_at: str | None = None


class HiddenRollOperation(SQLModel, table=True):
    """Idempotency of every hidden-roll command: a retry returns the same receipt, never a new die."""
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = Column_(primary_key=True)
    session_id: str = Column_(index=True)
    actor_sub: str
    operation_id: str
    command_hash: str
    hidden_roll_id: str
    created_at: str


class HiddenRollCreate(Strict):
    operation_id: UUID
    kind: Literal['secret', 'requested']
    expression: str = Field(min_length=1, max_length=128, strict=True)
    # Hidden difficulty: optional for a secret roll, required for a roll requested from a player.
    difficulty: int | None = Field(default=None, ge=0, le=1000, strict=True)
    # Type of roll (« Perception »): the player sees it on a request; everyone sees it after a reveal.
    label: str = Field(default='', max_length=120, strict=True)
    # Why the GM rolls: GM only, never revealed.
    reason: str = Field(default='', max_length=200, strict=True)
    # Rule cited by the AI GM (IA-1); GM only.
    rule_ref: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    # Requested roll: participant subject or characters:character/<uuid> reference.
    target: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def shape(self):
        if self.kind == 'requested' and (self.target is None or self.difficulty is None):
            raise ValueError('requested rolls need a target and a difficulty')
        if self.kind == 'secret' and self.target is not None:
            raise ValueError('secret rolls have no target')
        return self


class HiddenRollStep(Strict):
    operation_id: UUID


class HiddenRollCancel(Strict):
    operation_id: UUID
    reason: str = Field(default='', max_length=200, strict=True)
    # The cancelled roll must be redone (JC-8): the redo keeps its settings unless corrected here.
    expression: str | None = Field(default=None, min_length=1, max_length=128, strict=True)
    difficulty: int | None = Field(default=None, ge=0, le=1000, strict=True)
    label: str | None = Field(default=None, max_length=120, strict=True)


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def digest(request):
    return hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def hidden_view(row):
    """Full GM view (JC-4): die, bonus, total, difficulty, outcome, time, reason, author, status, rule."""
    return {'hidden_roll_id': 'hidden-roll/' + row.id, 'kind': row.kind, 'status': row.status,
        'expression': row.expression, 'difficulty': row.difficulty, 'label': row.label, 'reason': row.reason,
        'rule_ref': row.rule_ref, 'author_sub': row.author_sub, 'author_kind': row.author_kind,
        'target_sub': row.target_sub, 'character_ref': row.character_ref,
        'roll_id': 'roll/' + row.roll_id if row.roll_id else None, 'result': row.result,
        'bonus': row.result['modifier'] if row.result else None, 'outcome': row.outcome,
        'replaces': 'hidden-roll/' + row.replaces if row.replaces else None,
        'replaced_by': 'hidden-roll/' + row.replaced_by if row.replaced_by else None,
        'cancel_reason': row.cancel_reason, 'lang': row.lang, 'created_at': row.created_at, 'updated_at': row.updated_at,
        'rolled_at': row.rolled_at, 'resolved_at': row.resolved_at, 'revealed_at': row.revealed_at,
        'cancelled_at': row.cancelled_at}


def project_hidden_roll(item, role):
    """Audience projection, shared by WebSocket, REST and MCP. None = the audience receives nothing."""
    if role == 'gm':
        return item
    if item['kind'] == 'secret' and item['status'] != 'revealed':
        # A cancelled secret roll never existed for the players; its redo shows the indicator again.
        return None if item['status'] == 'cancelled' else {key: item[key] for key in PUBLIC_SECRET}
    keys = REVEALED if item['status'] == 'revealed' else PUBLIC_REQUESTED
    if item['kind'] == 'secret':
        # The revealed redo of a cancelled secret roll must not point to it.
        keys = tuple(key for key in keys if key not in ('replaces', 'replaced_by'))
    result = {key: item.get(key) for key in keys}
    if item.get('result'):
        result['result'] = {key: item['result'].get(key) for key in PUBLIC_RESULT}
    return result


def outcome_of(result, difficulty):
    if difficulty is None or result is None:
        return None
    return 'success' if result['total'] >= difficulty else 'failure'


TEXT = {
    'fr': {'secret': 'Jet secret du MJ', 'requested': 'Jet demandé', 'rolled': 'Jet à difficulté cachée',
        'revealed': 'Jet révélé', 'cancelled': 'Jet annulé, à refaire', 'success': 'réussite', 'failure': 'échec',
        'dc': 'DD'},
    'en': {'secret': 'GM secret roll', 'requested': 'Roll requested', 'rolled': 'Hidden difficulty roll',
        'revealed': 'Roll revealed', 'cancelled': 'Roll cancelled, to be redone', 'success': 'success',
        'failure': 'failure', 'dc': 'DC'},
}


def journal_text(row, step):
    words = TEXT.get(row.lang, TEXT['en'])
    parts = [words[step] + (' · ' + row.label if row.label else '')]
    if row.result:
        parts.append(f"{row.expression} = {row.result['total']}")
    elif step == 'requested':
        parts.append(row.expression)
    if row.difficulty is not None:
        parts.append(f"{words['dc']} {row.difficulty}")
    if row.outcome:
        parts.append(words[row.outcome])
    if step == 'cancelled' and row.cancel_reason:
        parts.append(row.cancel_reason)
    return ' · '.join(parts)


class HiddenRollStore:
    """Mixin of rpg_table.store.Store: one transaction writes the hidden roll, its die, its seq and its journal."""

    def hidden_rolls(self, session_id, *, status=None, limit=200, offset=0):
        with self.lock, Session(self.engine) as db:
            statement = select(HiddenRoll).where(HiddenRoll.session_id == session_id)
            if status:
                statement = statement.where(HiddenRoll.status == status)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(HiddenRoll.created_at, HiddenRoll.id).offset(offset).limit(limit)).all()
            return [hidden_view(row) for row in rows], total

    def hidden_recent(self, session_id, limit=200):
        """Every open roll (a pending request must survive, JC-9) plus the newest closed ones, oldest first."""
        with self.lock, Session(self.engine) as db:
            mine = HiddenRoll.session_id == session_id
            opened = db.exec(select(HiddenRoll).where(mine, HiddenRoll.status.in_(OPEN))).all()
            closed = db.exec(select(HiddenRoll).where(mine, HiddenRoll.status.not_in(OPEN))
                .order_by(HiddenRoll.created_at.desc(), HiddenRoll.id.desc()).limit(limit)).all()
            rows = sorted([*opened, *closed], key=lambda row: (row.created_at, row.id))
            return [hidden_view(row) for row in rows]

    def hidden_roll(self, session_id, ident):
        with self.lock, Session(self.engine) as db:
            row = db.get(HiddenRoll, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            return hidden_view(row)

    def hidden_operation(self, db, session_id, actor_sub, operation, command_hash):
        """Existing receipt for a retry, 409 for an operation already used by another command."""
        old = db.exec(select(HiddenRollOperation).where(HiddenRollOperation.session_id == session_id,
            HiddenRollOperation.actor_sub == actor_sub, HiddenRollOperation.operation_id == operation)).first()
        if old:
            if old.command_hash != command_hash:
                raise TableError(409)
            return old
        if self.any_operation_used(db, session_id, actor_sub, operation):
            raise TableError(409)
        return None

    def hidden_journal(self, db, row, step, visibility, view=None):
        from rpg_table.store import JournalDelivery
        ident = str(uuid4())
        db.add(JournalDelivery(event_id=ident, session_id=row.session_id, entry={'event_id': ident, 'type': 'roll',
            'text': journal_text(row, step), 'visibility': visibility,
            'data': {'hidden_roll': view or hidden_view(row), 'step': step, 'source_ref': 'table:table/' + row.session_id}}))

    def hidden_draw(self, db, room, row, actor_sub, operation, visibility):
        """Server die (SEC-3) as an authoritative roll: secret (gm) or the player's public die and total."""
        from rpg_table.store import RollRecord, JournalDelivery, roll_view
        expression = parse(row.expression)
        result = evaluate(expression)
        ident = str(uuid4())
        room.seq += 1
        payload = result | {'roll_id': 'roll/' + ident, 'actor_sub': actor_sub, 'operation_id': operation,
            'visibility': visibility, 'reason': row.label if visibility == 'public' else row.reason,
            'lang': row.lang, 'hidden_roll_id': 'hidden-roll/' + row.id}
        request = {'hidden_roll_id': row.id, 'operation_id': operation, 'expression': expression.normalized,
            'visibility': visibility}
        record = RollRecord(id=ident, session_id=row.session_id, seq=room.seq, actor_sub=actor_sub,
            operation_id=operation, command_hash=digest(request), visibility=visibility, payload=payload,
            created_at=now())
        db.add(record)
        if visibility == 'public':
            # The public journal gets the die and the total only, like any roll (the difficulty stays out).
            db.add(JournalDelivery(event_id=ident, session_id=row.session_id, entry={'event_id': ident, 'type': 'roll',
                'text': row.label, 'visibility': 'public', 'data': payload | {'source_ref': 'table:table/' + row.session_id}}))
        row.roll_id = ident
        row.result = {key: result[key] for key in ('expression', 'source', 'terms', 'dice', 'kept', 'modifier',
            'total', 'mode', 'natural', 'crit')}
        row.outcome = outcome_of(row.result, row.difficulty)
        row.rolled_at = row.updated_at = now()
        row.status = 'rolled'
        return roll_view(record)

    def hidden_room(self, db, session_id, campaign):
        from rpg_table.store import RoomRecord
        room = db.get(RoomRecord, session_id)
        if room is None or room.campaign_ref != campaign:
            raise TableError(404)
        return room

    def hidden_create(self, session_id, campaign, actor_sub, command, *, author_kind, target_sub=None, character_ref=None):
        """JC-1 / JC-2: a secret roll is drawn at once; a requested roll waits for its player."""
        expression = parse(command.expression)
        request = command.model_dump(mode='json') | {'expression': expression.normalized, 'step': 'create'}
        operation = str(command.operation_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = self.hidden_room(db, session_id, campaign)
            old = self.hidden_operation(db, session_id, actor_sub, operation, digest(request))
            if old:
                return [hidden_view(db.get(HiddenRoll, old.hidden_roll_id))], [], False
            self.require_running(db, session_id)
            stamp = now()
            row = HiddenRoll(id=str(uuid4()), session_id=session_id, kind=command.kind,
                status='requested', expression=expression.normalized, difficulty=command.difficulty,
                label=command.label, reason=command.reason, rule_ref=command.rule_ref, author_sub=actor_sub,
                author_kind=author_kind, target_sub=target_sub, character_ref=character_ref, lang=command.lang,
                created_at=stamp, updated_at=stamp)
            rolls = []
            if command.kind == 'secret':
                rolls.append(self.hidden_draw(db, room, row, actor_sub, operation, 'gm'))
            self.hidden_journal(db, row, 'secret' if command.kind == 'secret' else 'requested', 'gm')
            db.add_all([room, row, HiddenRollOperation(id=str(uuid4()), session_id=session_id, actor_sub=actor_sub,
                operation_id=operation, command_hash=digest(request), hidden_roll_id=row.id, created_at=stamp)])
            db.commit()
            return [hidden_view(row)], rolls, True

    def hidden_step(self, session_id, campaign, actor_sub, ident, step, command, *, check=None):
        """roll (target player), resolve, reveal and cancel (GM). Returns changed views, new roll events, created."""
        request = command.model_dump(mode='json') | {'step': step, 'hidden_roll_id': ident}
        operation = str(command.operation_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = self.hidden_room(db, session_id, campaign)
            row = db.get(HiddenRoll, ident)
            if row is None or row.session_id != session_id:
                raise TableError(404)
            if check:
                check(row)
            old = self.hidden_operation(db, session_id, actor_sub, operation, digest(request))
            if old:
                views = [hidden_view(row)]
                if step == 'cancel' and row.replaced_by:
                    views.append(hidden_view(db.get(HiddenRoll, row.replaced_by)))
                return views, [], False
            self.require_running(db, session_id)
            stamp = now()
            rolls, changed = [], [row]
            if step == 'roll':
                if row.kind != 'requested' or row.status != 'requested':
                    raise TableError(409)
                rolls.append(self.hidden_draw(db, room, row, actor_sub, operation, 'public'))
                self.hidden_journal(db, row, 'rolled', 'gm')
            elif step == 'resolve':
                # The GM narrated the outcome (JC-9): the player's reminder goes away.
                if row.status != 'rolled':
                    raise TableError(409)
                row.status, row.resolved_at, row.updated_at = 'resolved', stamp, stamp
            elif step == 'reveal':
                if row.status not in ('rolled', 'resolved'):
                    raise TableError(409)
                row.status, row.revealed_at, row.updated_at = 'revealed', stamp, stamp
                self.hidden_journal(db, row, 'revealed', 'public', project_hidden_roll(hidden_view(row), 'player'))
            elif step == 'cancel':
                if row.status not in ('requested', 'rolled', 'resolved'):
                    raise TableError(409)
                expression = parse(command.expression).normalized if command.expression else row.expression
                difficulty = command.difficulty if command.difficulty is not None else row.difficulty
                redo = HiddenRoll(id=str(uuid4()), session_id=session_id, kind=row.kind, status='requested',
                    expression=expression, difficulty=difficulty,
                    label=row.label if command.label is None else command.label, reason=row.reason,
                    rule_ref=row.rule_ref, author_sub=actor_sub, author_kind=row.author_kind,
                    target_sub=row.target_sub, character_ref=row.character_ref, replaces=row.id, lang=row.lang,
                    created_at=stamp, updated_at=stamp)
                row.status, row.cancelled_at, row.updated_at = 'cancelled', stamp, stamp
                row.cancel_reason, row.replaced_by = command.reason, redo.id
                if redo.kind == 'secret':
                    # « Relance par le MJ » : the server redraws the secret die under a derived operation.
                    redo_operation = str(uuid5(UUID(operation), 'hidden-roll-redo'))
                    if self.any_operation_used(db, session_id, actor_sub, redo_operation):
                        raise TableError(409)
                    rolls.append(self.hidden_draw(db, room, redo, actor_sub, redo_operation, 'gm'))
                self.hidden_journal(db, row, 'cancelled', 'gm')
                self.hidden_journal(db, redo, 'secret' if redo.kind == 'secret' else 'requested', 'gm')
                changed.append(redo)
            else:
                raise TableError(400)
            db.add_all([room, *changed, HiddenRollOperation(id=str(uuid4()), session_id=session_id,
                actor_sub=actor_sub, operation_id=operation, command_hash=digest(request), hidden_roll_id=row.id,
                created_at=stamp)])
            db.commit()
            return [hidden_view(item) for item in changed], rolls, True


def hidden_ref(value):
    value = str(value)
    try:
        return str(UUID(value.removeprefix('hidden-roll/')))
    except ValueError:
        raise TableError(404) from None


def host_only(actor, context, step):
    """IA-5: with an AI GM, the human host (user token, gm role) may only reveal; the AI GM keeps every action."""
    if context.get('gm_type') == 'ai' and actor.get('token_use') != 'service' and step != 'reveal':
        raise TableError(409, code='human_gm_required')


def updated_event(view):
    return {'v': 1, 'type': 'hidden_roll.updated', 'event_id': str(uuid4()), 'created_at': view['updated_at'],
        'payload': view}


class HiddenRolls:
    """Controller shared by REST, MCP (through REST) and WebSocket commands."""

    def __init__(self, rooms):
        self.rooms = rooms

    async def publish(self, session_id, views, rolls):
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        for event in rolls:
            await self.rooms.broadcast(room, event)
        for view in views:
            await self.rooms.broadcast(room, updated_event(view))

    def reply(self, views, role):
        items = [item for item in (project_hidden_roll(view, role) for view in views) if item is not None]
        if not items:
            raise TableError(404)
        return items[0] | ({'redo': items[1]} if len(items) > 1 else {})

    async def create(self, actor, session_id, command, rid):
        from rpg_table.auth import scope
        from rpg_table.realtime import Room
        scope(actor, 'write')
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            host_only(actor, context, 'create')
            target_sub = character_ref = None
            if command.kind == 'requested':
                target = command.target
                if target.startswith('characters:character/'):
                    target = (await self.rooms.hub.owners(context, session_id, rid)).get(target)
                participant = next((p for p in context.get('participants', []) if p.get('user_id') == target
                    and p.get('role') == 'player'), None)
                if participant is None:
                    raise TableError(422)
                target_sub, character_ref = target, participant.get('character_ref')
            author_kind = 'ai' if actor.get('token_use') == 'service' else 'human'
            views, rolls, created = self.rooms.store.hidden_create(session_id, context['campaign_ref'], actor['sub'],
                command, author_kind=author_kind, target_sub=target_sub, character_ref=character_ref)
            if created:
                await self.publish(session_id, views, rolls)
        return self.reply(views, 'gm')

    async def step(self, actor, session_id, ident, step, command, rid):
        from rpg_table.auth import scope
        from rpg_table.realtime import Room
        ident = hidden_ref(ident)
        gm = step != 'roll'
        scope(actor, 'write' if gm else 'state')
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write' if gm else 'state', gm=gm)
            if gm:
                host_only(actor, context, step)

            def check(row):
                # Only the requested player rolls their own die; nobody else learns the request exists by id.
                if not gm and (actor.get('token_use') != 'user' or row.target_sub != actor['sub']):
                    raise TableError(404)
            views, rolls, created = self.rooms.store.hidden_step(session_id, context['campaign_ref'], actor['sub'],
                ident, step, command, check=check)
            if created:
                await self.publish(session_id, views, rolls)
        return self.reply(views, context['role'])

    async def command(self, actor, session_id, kind, payload, rid):
        """WebSocket commands hidden_roll.create|roll|resolve|reveal|cancel."""
        payload = dict(payload)
        if kind == 'hidden_roll.create':
            return await self.create(actor, session_id, HiddenRollCreate.model_validate(payload), rid)
        step = kind.removeprefix('hidden_roll.')
        if step not in ('roll', 'resolve', 'reveal', 'cancel'):
            raise TableError(400)
        ident = payload.pop('hidden_roll_id')
        model = HiddenRollCancel if step == 'cancel' else HiddenRollStep
        return await self.step(actor, session_id, ident, step, model.model_validate(payload), rid)

    async def listing(self, actor, session_id, rid, *, status=None, limit=200, offset=0, tv=False, recent=False):
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        self.rooms.store.snapshot(session_id, context['campaign_ref'])
        gm = context['role'] == 'gm' and not tv
        if recent:
            # What a screen needs at (re)connection: every open roll and the newest `limit` closed ones.
            every = self.rooms.store.hidden_recent(session_id, limit)
            items = every if gm else [item for item in (project_hidden_roll(view, 'player') for view in every) if item]
            return {'items': items, 'total': len(items), 'limit': limit, 'offset': 0}
        # The shared TV is a public audience, even when opened with the GM's account.
        if gm:
            items, total = self.rooms.store.hidden_rolls(session_id, status=status, limit=limit, offset=offset)
        else:
            # Projection before pagination: players never count what they may not see.
            every, _ = self.rooms.store.hidden_rolls(session_id, status=status, limit=10000)
            visible = [item for item in (project_hidden_roll(view, 'player') for view in every) if item is not None]
            items, total = visible[offset:offset + limit], len(visible)
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}


def attach_hidden_rolls(app, rooms, actor, query):
    hidden = rooms.hidden = HiddenRolls(rooms)

    @app.get('/api/v1/sessions/{ident}/hidden-rolls')
    async def hidden_list(ident: UUID, request: Request, status: Literal[STATUSES] | None = None,
                          limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                          view: Literal['default', 'tv'] = 'default', recent: bool = False):
        query(request, {'status', 'limit', 'offset', 'view', 'recent'})
        if recent and (status or offset):
            raise TableError(422)
        return await hidden.listing(await actor(request), str(ident), request.state.request_id,
            status=status, limit=limit, offset=offset, tv=view == 'tv', recent=recent)

    @app.post('/api/v1/sessions/{ident}/hidden-rolls')
    async def hidden_create(ident: UUID, body: HiddenRollCreate, request: Request):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await hidden.create(principal, str(ident), body, request.state.request_id)

    async def step(ident, roll, body, request, name):
        query(request, set())
        principal = await actor(request)
        rooms.rate(principal['sub'])
        return await hidden.step(principal, str(ident), str(roll), name, body, request.state.request_id)

    @app.post('/api/v1/sessions/{ident}/hidden-rolls/{roll}/roll')
    async def hidden_player_roll(ident: UUID, roll: UUID, body: HiddenRollStep, request: Request):
        return await step(ident, roll, body, request, 'roll')

    @app.post('/api/v1/sessions/{ident}/hidden-rolls/{roll}/resolve')
    async def hidden_resolve(ident: UUID, roll: UUID, body: HiddenRollStep, request: Request):
        return await step(ident, roll, body, request, 'resolve')

    @app.post('/api/v1/sessions/{ident}/hidden-rolls/{roll}/reveal')
    async def hidden_reveal(ident: UUID, roll: UUID, body: HiddenRollStep, request: Request):
        return await step(ident, roll, body, request, 'reveal')

    @app.post('/api/v1/sessions/{ident}/hidden-rolls/{roll}/cancel')
    async def hidden_cancel(ident: UUID, roll: UUID, body: HiddenRollCancel, request: Request):
        return await step(ident, roll, body, request, 'cancel')

    return hidden
