"""Hidden rolls (CDC « Jets cachés », lots 1-4): GM secret rolls, player rolls against a hidden difficulty,
group rolls, reveal and cancellation with a mandatory redo. CDC « Jets en un clic », lot 3: a request may name the
roll of the player's sheet (`check`, the bonus is read from each sheet), have no difficulty (the GM decides with the
total), be answered with a real die (`entered`, two faces with advantage), or be secret (`secret`: the player taps,
only the GM sees the result; with a real die the human GM types their own die).

Only this server knows a secret result and a difficulty (SEC-1): every event, REST reply and MCP result goes
through `project_hidden_roll`, which keeps difficulty, outcome and the GM's reason off non-GM audiences until the
GM reveals the roll. Dice are always drawn here (SEC-3). A player's requested roll is an ordinary public roll
(the table sees die and total) linked to a GM-only hidden roll holding the difficulty and the outcome.

A group roll (JC-10) is a `group` row holding the difficulty and the group outcome, and one requested roll per
member pointing to it (`group_id`). The group success rule is read from rpg-rules when the GM asks for the roll
(`rule.group_check` of the edition's resolution catalog) and kept with its citation; nothing about a game system is
coded here. Without a usable rule the group outcome stays empty and the GM decides.
"""
from datetime import datetime, timezone
import hashlib
import json
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

from fastapi import Query, Request
from pydantic import Field, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import SQLModel, Field as Column_, Session, select

from rpg_table.dice import parse, evaluate
from rpg_table.errors import TableError
from rpg_table.rules import TEXT_ONLY
from rpg_table.schemas import Strict

STATUSES = ('requested', 'rolled', 'resolved', 'revealed', 'cancelled')
OPEN = ('requested', 'rolled', 'resolved')
KINDS = ('secret', 'requested', 'group')
MAX_MEMBERS = 12
# What every member may see of a requested roll before its reveal: the request, the die and the total.
PUBLIC_REQUESTED = ('hidden_roll_id', 'kind', 'status', 'label', 'expression', 'target_sub', 'character_ref',
    'check', 'secret', 'author_kind', 'roll_id', 'replaces', 'replaced_by', 'group_id', 'lang', 'created_at', 'updated_at', 'rolled_at')
# A secret GM roll only shows that the GM is rolling (« Le MJ lance les dés… »).
PUBLIC_SECRET = ('hidden_roll_id', 'kind', 'status', 'author_kind', 'created_at', 'updated_at')
PUBLIC_RESULT = ('expression', 'dice', 'kept', 'modifier', 'total', 'mode', 'natural')
# The reason and the cited rule stay with the GM even after a reveal (JC-5 reveals result, difficulty, outcome).
REVEALED = PUBLIC_REQUESTED + ('difficulty', 'outcome', 'revealed_at')
# Roll of the sheet a request lights up (lot 1 `roll-options` keys: skill/perception, save/dexterity, ability/strength).
CHECK = r'^(skill|save|ability)/[a-z_]{1,40}$'
FACES = list[Annotated[int, Field(ge=1, le=1000, strict=True)]]
# A group roll shows who is asked (each member's own request), never the count of successes before a reveal.
PUBLIC_GROUP = ('hidden_roll_id', 'kind', 'status', 'label', 'expression', 'author_kind', 'replaces', 'replaced_by',
    'lang', 'created_at', 'updated_at', 'rolled_at')
# Revealed group: members counted, successes and the number required; the cited rule stays with the GM.
GROUP_RESULT = ('members', 'successes', 'required')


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
    # Member of a group roll (JC-10): the group row's id.
    group_id: str | None = Column_(default=None, index=True)
    # Jets en un clic, lot 3: the sheet roll asked for, and a secret request (only the GM sees its result).
    sheet_check: str | None = None
    secret: bool | None = None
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


class HiddenRollMember(Strict):
    """One player of a group roll; the expression defaults to the group's (each sheet has its own bonus)."""
    target: str = Field(min_length=1, max_length=200, strict=True)
    expression: str | None = Field(default=None, min_length=1, max_length=128, strict=True)


class HiddenRollCreate(Strict):
    operation_id: UUID
    kind: Literal['secret', 'requested', 'group']
    # With a sheet roll (`check`), each player's expression is read from their sheet; this one is the fallback.
    expression: str = Field(default='1d20', min_length=1, max_length=128, strict=True)
    # Hidden difficulty, optional: without it the GM decides with the total (JU-2).
    difficulty: int | None = Field(default=None, ge=0, le=1000, strict=True)
    # Type of roll (« Perception »): the player sees it on a request; everyone sees it after a reveal.
    label: str = Field(default='', max_length=120, strict=True)
    # Why the GM rolls: GM only, never revealed.
    reason: str = Field(default='', max_length=200, strict=True)
    # Rule cited by the AI GM (IA-1); GM only.
    rule_ref: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    # Requested roll: participant subject or characters:character/<uuid> reference.
    target: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    # Group roll (JC-10): the players asked, same type of roll and hidden difficulty for all.
    members: list[HiddenRollMember] | None = Field(default=None, min_length=2, max_length=MAX_MEMBERS)
    # Requested or group roll: the sheet roll that lights up on the players' phones (« Perception »).
    check: str | None = Field(default=None, pattern=CHECK)
    # Requested or group roll: the player taps, only the GM sees the result until a reveal (JU-3).
    secret: bool = False
    # Secret GM roll with a real die (JU-7): the faces the GM read.
    entered: FACES | None = Field(default=None, min_length=1, max_length=100)
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def shape(self):
        if self.kind == 'requested' and self.target is None:
            raise ValueError('requested rolls need a target')
        if self.kind == 'secret' and (self.target is not None or self.check is not None or self.secret):
            raise ValueError('secret rolls have no target nor sheet roll')
        if self.kind != 'secret' and self.entered is not None:
            raise ValueError('players roll their own requests')
        if self.kind == 'group':
            if self.members is None or self.target is not None:
                raise ValueError('group rolls need members, and no single target')
            if len({member.target for member in self.members}) != len(self.members):
                raise ValueError('a player appears twice in the group')
        elif self.members is not None:
            raise ValueError('only group rolls have members')
        return self


class HiddenRollStep(Strict):
    operation_id: UUID


class HiddenRollAnswer(HiddenRollStep):
    """The player's answer: advantage or disadvantage kept or changed (d20 only), real die faces (JU-4, JU-5)."""
    mode: Literal['normal', 'advantage', 'disadvantage'] = 'normal'
    entered: FACES | None = Field(default=None, min_length=1, max_length=100)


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
        'bonus': row.result.get('modifier') if row.result else None, 'outcome': row.outcome,
        'replaces': 'hidden-roll/' + row.replaces if row.replaces else None,
        'replaced_by': 'hidden-roll/' + row.replaced_by if row.replaced_by else None,
        'group_id': 'hidden-roll/' + row.group_id if row.group_id else None,
        'check': row.sheet_check, 'secret': bool(row.secret), 'cancel_reason': row.cancel_reason, 'lang': row.lang, 'created_at': row.created_at, 'updated_at': row.updated_at,
        'rolled_at': row.rolled_at, 'resolved_at': row.resolved_at, 'revealed_at': row.revealed_at,
        'cancelled_at': row.cancelled_at}


def project_hidden_roll(item, role):
    """Audience projection, shared by WebSocket, REST and MCP. None = the audience receives nothing."""
    if role == 'gm':
        return item
    if item['kind'] == 'secret' and item['status'] != 'revealed':
        # A cancelled secret roll never existed for the players; its redo shows the indicator again.
        return None if item['status'] == 'cancelled' else {key: item[key] for key in PUBLIC_SECRET}
    if item['kind'] == 'group':
        revealed = item['status'] == 'revealed'
        result = {key: item.get(key) for key in PUBLIC_GROUP + (('difficulty', 'outcome', 'revealed_at') if revealed else ())}
        if revealed and (item.get('result') or {}).get('summary'):
            result['result'] = {key: item['result']['summary'].get(key) for key in GROUP_RESULT}
        return result
    keys = REVEALED if item['status'] == 'revealed' else PUBLIC_REQUESTED
    if item['kind'] == 'secret':
        # The revealed redo of a cancelled secret roll must not point to it.
        keys = tuple(key for key in keys if key not in ('replaces', 'replaced_by'))
    result = {key: item.get(key) for key in keys}
    if item.get('secret') and item['status'] != 'revealed':
        result['roll_id'] = None  # JU-3: the player tapped, only the GM sees the die and the total
    elif item.get('result'):
        result['result'] = {key: item['result'].get(key) for key in PUBLIC_RESULT}
        if item['status'] == 'revealed' and item['result'].get('outcome_label'):
            result['result']['outcome_label'] = item['result']['outcome_label']  # the degree's name, like the outcome itself
    return result


def outcome_of(result, difficulty):
    """Repli sans moteur de règles : réussite si le total atteint la difficulté, sinon échec, sans degré."""
    if difficulty is None or result is None:
        return None
    return 'success' if result['total'] >= difficulty else 'failure'


def d20_modifier(expression):
    """Modificateur d'un jet d'un seul d20 (`1d20+3`) ; None pour toute autre expression, que le moteur ne juge pas."""
    terms = parse(expression).terms
    if terms[0] != (1, 1, 20) or any(sides for _, _, sides in terms[1:]):
        return None
    return sum(sign * amount for sign, amount, _ in terms[1:])


SUCCESSES = ('success', 'critical_success')


def group_rule(catalog):
    """The group success rule of a rpg-rules resolution catalog, with its citation; None if absent or unknown."""
    rule = (catalog or {}).get('group_check')
    if not isinstance(rule, dict) or rule.get('rule') != 'at_least_fraction':
        return None
    numerator, denominator = rule.get('numerator'), rule.get('denominator')
    if type(numerator) is not int or type(denominator) is not int or not 0 < numerator <= denominator:
        return None
    cited = ((catalog.get('rules') or {}).get('group_check') or {})
    citation = {key: cited.get(key) for key in ('ref', 'title', 'source', 'section', 'attribution')
        if isinstance(cited.get(key), str)}
    version = catalog.get('version') if isinstance(catalog.get('version'), str) else None
    return {'rule': 'at_least_fraction', 'numerator': numerator, 'denominator': denominator,
        'ref': citation.get('ref') or 'rule:group_check', 'citation': citation, 'catalog_version': version}


def group_outcome(rule, members):
    """Members who rolled count; the rule from rpg-rules gives the successes required. None: the GM decides."""
    rolled = [member for member in members if member.outcome is not None]
    if rule is None or not rolled:
        return None, {'members': len(rolled), 'successes': None, 'required': None}
    successes = sum(member.outcome in SUCCESSES for member in rolled)
    required = -(-len(rolled) * rule['numerator'] // rule['denominator'])
    return ('success' if successes >= required else 'failure'), {'members': len(rolled), 'successes': successes,
        'required': required}


TEXT = {
    'fr': {'secret': 'Jet secret du MJ', 'requested': 'Jet demandé', 'rolled': 'Jet à difficulté cachée',
        'revealed': 'Jet révélé', 'cancelled': 'Jet annulé, à refaire', 'success': 'réussite', 'failure': 'échec',
        'dc': 'DD', 'group': 'Jet de groupe', 'group_rolled': 'Jet de groupe lancé', 'resolved': 'Issue narrée',
        'players': 'joueurs', 'successes': 'réussites', 'required': 'requis', 'no_rule': 'règle de groupe indisponible, le MJ tranche',
        'skipped': 'sans jet', 'gm_decides': 'le MJ tranche'},
    'en': {'secret': 'GM secret roll', 'requested': 'Roll requested', 'rolled': 'Hidden difficulty roll',
        'revealed': 'Roll revealed', 'cancelled': 'Roll cancelled, to be redone', 'success': 'success',
        'failure': 'failure', 'dc': 'DC', 'group': 'Group roll', 'group_rolled': 'Group roll done', 'resolved': 'Outcome narrated',
        'players': 'players', 'successes': 'successes', 'required': 'required', 'no_rule': 'no group rule, the GM decides',
        'skipped': 'no roll', 'gm_decides': 'the GM decides'},
}


def outcome_word(row, words):
    """The outcome as the rules module names it (« Succès critique »), else the table's own word: a degree the module does
    not name counts as a success or a failure."""
    return (row.result or {}).get('outcome_label') or words['success' if row.outcome in SUCCESSES else 'failure']


def journal_text(row, step, members=None):
    words = TEXT.get(row.lang, TEXT['en'])
    parts = [words[step] + (' · ' + row.label if row.label else '')]
    if row.kind == 'group':
        summary = (row.result or {}).get('summary')
        if summary and summary['successes'] is not None:
            parts.append(f"{summary['successes']}/{summary['members']} {words['successes']} "
                f"({words['required']} {summary['required']})")
        elif members is not None:
            parts.append(f"{members} {words['players']}")
        if row.difficulty is not None:
            parts.append(f"{words['dc']} {row.difficulty}")
        if row.outcome:
            parts.append(outcome_word(row, words))
        elif row.difficulty is None and step in ('group_rolled', 'resolved'):
            parts.append(words['gm_decides'])
        elif step == 'group_rolled' or (step == 'resolved' and not row.outcome):
            parts.append(words['no_rule'] if not (row.result or {}).get('rule') else words['skipped'])
        if step == 'cancelled' and row.cancel_reason:
            parts.append(row.cancel_reason)
        return ' · '.join(parts)
    if row.result:
        parts.append(f"{row.expression} = {row.result['total']}")
    elif step == 'requested':
        parts.append(row.expression)
    if row.difficulty is not None:
        parts.append(f"{words['dc']} {row.difficulty}")
    if row.outcome:
        parts.append(outcome_word(row, words))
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

    def hidden_journal(self, db, row, step, visibility, view=None, members=None):
        from rpg_table.store import JournalDelivery
        ident = str(uuid4())
        db.add(JournalDelivery(event_id=ident, session_id=row.session_id, entry={'event_id': ident, 'type': 'roll',
            'text': journal_text(row, step, members), 'visibility': visibility,
            'data': {'hidden_roll': view or hidden_view(row), 'step': step, 'source_ref': 'table:table/' + row.session_id}}))

    def hidden_draw(self, db, room, row, actor_sub, operation, visibility, *, mode='normal', entered=None, judge=None):
        """Server die (SEC-3) as an authoritative roll: secret (gm) or the player's public die and total. A real die:
        the faces read, checked against the expression (JU-8); advantage or disadvantage applies to a d20 only."""
        from rpg_table.store import RollRecord, JournalDelivery, roll_view
        if mode != 'normal' and parse(row.expression).mode != 'normal':
            raise TableError(422)
        expression = parse(row.expression + {'normal': '', 'advantage': ' adv', 'disadvantage': ' dis'}[mode])
        result = evaluate(expression, entered=entered)
        ident = str(uuid4())
        room.seq += 1
        payload = result | {'roll_id': 'roll/' + ident, 'actor_sub': actor_sub, 'operation_id': operation,
            'visibility': visibility, 'reason': row.label if visibility == 'public' else row.reason,
            'lang': row.lang, 'hidden_roll_id': 'hidden-roll/' + row.id}
        request = {'hidden_roll_id': row.id, 'operation_id': operation, 'expression': expression.normalized,
            'visibility': visibility} | ({'entered': entered} if entered is not None else {})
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
            'total', 'mode', 'natural')}
        if row.difficulty is not None:
            # The outcome comes from the campaign's rules engine (`judge`: its verdict for each face of the d20, read
            # before the draw); without a verdict the roll falls back to success or failure and says so.
            verdict = (judge or {}).get(result['natural']) if result['natural'] is not None else None
            if verdict:
                row.outcome = verdict['outcome']
                row.result = row.result | {'outcome_source': 'rules'} | (
                    {'outcome_label': verdict['label']} if verdict.get('label') else {})
            else:
                row.outcome = outcome_of(row.result, row.difficulty)
                # `judge` is {} when the engine was asked and could not say, None when it was not asked (see `judge`).
                row.result = row.result | {'outcome_source': 'not_judged' if judge is None else 'fallback'}
        row.rolled_at = row.updated_at = now()
        row.status = 'rolled'
        return roll_view(record)

    def hidden_peek(self, session_id, ident):
        """The roll about to be drawn: (kind, expression, difficulty, lang), None if unknown."""
        with Session(self.engine) as db:
            row = db.get(HiddenRoll, ident)
            return (row.kind, row.expression, row.difficulty, row.lang) if row is not None and row.session_id == session_id else None

    def hidden_room(self, db, session_id, campaign):
        from rpg_table.store import RoomRecord
        room = db.get(RoomRecord, session_id)
        if room is None or room.campaign_ref != campaign:
            raise TableError(404)
        return room

    def hidden_members(self, db, group_id):
        return db.exec(select(HiddenRoll).where(HiddenRoll.group_id == group_id)
            .order_by(HiddenRoll.created_at, HiddenRoll.id)).all()

    def hidden_settle(self, db, group, *, partial=False):
        """Group outcome from its members (JC-10) once every active member rolled, or on demand (`partial`)."""
        active = [member for member in self.hidden_members(db, group.id) if member.status != 'cancelled']
        if not partial and any(member.result is None for member in active):
            return False
        rule = (group.result or {}).get('rule')
        group.outcome, summary = group_outcome(rule, active)
        group.result = {'rule': rule, 'summary': summary}
        group.rolled_at = group.updated_at = now()
        group.status = 'rolled'
        self.hidden_journal(db, group, 'group_rolled', 'gm')
        return True

    def hidden_new_group(self, db, session_id, actor_sub, template, members, stamp, *, replaces=None):
        """Group row and one request per member (target, character, expression), all with the group's difficulty."""
        group = HiddenRoll(id=str(uuid4()), session_id=session_id, kind='group', status='requested',
            expression=template['expression'], difficulty=template['difficulty'], label=template['label'],
            reason=template['reason'], rule_ref=template['rule_ref'], author_sub=actor_sub,
            author_kind=template['author_kind'], result={'rule': template['rule'], 'summary': None},
            sheet_check=template.get('check'), secret=template.get('secret', False),
            replaces=replaces, lang=template['lang'], created_at=stamp, updated_at=stamp)
        rows = [group]
        # Same timestamp for the whole group: ordered ids keep the members in the GM's order in every listing.
        for ident, member in zip(sorted(str(uuid4()) for _ in members), members):
            rows.append(HiddenRoll(id=ident, session_id=session_id, kind='requested', status='requested',
                expression=member['expression'], difficulty=group.difficulty, label=group.label, reason=group.reason,
                rule_ref=group.rule_ref, author_sub=actor_sub, author_kind=group.author_kind,
                target_sub=member['target_sub'], character_ref=member['character_ref'], group_id=group.id,
                sheet_check=group.sheet_check, secret=group.secret, replaces=member.get('replaces'), lang=group.lang, created_at=stamp, updated_at=stamp))
        self.hidden_journal(db, group, 'group', 'gm', members=len(members))
        for row in rows[1:]:
            self.hidden_journal(db, row, 'requested', 'gm')
        return rows

    def hidden_create(self, session_id, campaign, actor_sub, command, *, author_kind, target_sub=None, character_ref=None,
                      members=None, rule=None, expression=None, judge=None):
        """JC-1 / JC-2 / JC-10: a secret roll is drawn at once; a requested or group roll waits for its players."""
        # The retry hash keeps the GM's own expression: a sheet bonus read again (changed, sheet down) still replays.
        typed = parse(command.expression)
        expression = parse(expression) if expression else typed
        request = command.model_dump(mode='json') | {'expression': typed.normalized, 'step': 'create'}
        operation = str(command.operation_id)
        with self.lock, Session(self.engine) as db:
            self.transaction(db)
            room = self.hidden_room(db, session_id, campaign)
            old = self.hidden_operation(db, session_id, actor_sub, operation, digest(request))
            if old:
                row = db.get(HiddenRoll, old.hidden_roll_id)
                return [hidden_view(row), *(hidden_view(m) for m in self.hidden_members(db, row.id))], [], False
            self.require_running(db, session_id)
            stamp = now()
            if command.kind == 'group':
                template = {'expression': expression.normalized, 'difficulty': command.difficulty, 'label': command.label,
                    'reason': command.reason, 'rule_ref': command.rule_ref, 'author_kind': author_kind, 'rule': rule,
                    'lang': command.lang, 'check': command.check, 'secret': command.secret}
                for member in members:
                    member['expression'] = parse(member['expression'] or command.expression).normalized
                rows = self.hidden_new_group(db, session_id, actor_sub, template, members, stamp)
                db.add_all([room, *rows, HiddenRollOperation(id=str(uuid4()), session_id=session_id, actor_sub=actor_sub,
                    operation_id=operation, command_hash=digest(request), hidden_roll_id=rows[0].id, created_at=stamp)])
                db.commit()
                return [hidden_view(row) for row in rows], [], True
            row = HiddenRoll(id=str(uuid4()), session_id=session_id, kind=command.kind,
                status='requested', expression=expression.normalized, difficulty=command.difficulty,
                label=command.label, reason=command.reason, rule_ref=command.rule_ref, author_sub=actor_sub,
                author_kind=author_kind, target_sub=target_sub, character_ref=character_ref, lang=command.lang,
                sheet_check=command.check, secret=command.secret, created_at=stamp, updated_at=stamp)
            rolls = []
            if command.kind == 'secret':
                rolls.append(self.hidden_draw(db, room, row, actor_sub, operation, 'gm', entered=command.entered, judge=judge))
            self.hidden_journal(db, row, 'secret' if command.kind == 'secret' else 'requested', 'gm')
            db.add_all([room, row, HiddenRollOperation(id=str(uuid4()), session_id=session_id, actor_sub=actor_sub,
                operation_id=operation, command_hash=digest(request), hidden_roll_id=row.id, created_at=stamp)])
            db.commit()
            return [hidden_view(row)], rolls, True

    def hidden_step(self, session_id, campaign, actor_sub, ident, step, command, *, check=None, judge=None):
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
            group = db.get(HiddenRoll, row.group_id) if row.group_id else None
            self.require_running(db, session_id)
            stamp = now()
            rolls, changed = [], [row]
            if step == 'roll':
                if row.kind != 'requested' or row.status != 'requested':
                    raise TableError(409)
                rolls.append(self.hidden_draw(db, room, row, actor_sub, operation, 'gm' if row.secret else 'public',
                    mode=command.mode, entered=command.entered, judge=judge))
                self.hidden_journal(db, row, 'rolled', 'gm')
                if group is not None and group.status == 'requested':
                    db.flush()
                    if self.hidden_settle(db, group):
                        changed.append(group)
            elif row.kind == 'group':
                changed += self.hidden_group_step(db, row, step, command, actor_sub, operation, stamp)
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
                if group is not None and group.status not in ('requested', 'rolled', 'resolved'):
                    # A closed group (revealed or cancelled) keeps its members as they were.
                    raise TableError(409)
                if row.status not in ('requested', 'rolled', 'resolved'):
                    raise TableError(409)
                expression = parse(command.expression).normalized if command.expression else row.expression
                difficulty = command.difficulty if command.difficulty is not None else row.difficulty
                redo = HiddenRoll(id=str(uuid4()), session_id=session_id, kind=row.kind, status='requested',
                    expression=expression, difficulty=difficulty,
                    label=row.label if command.label is None else command.label, reason=row.reason,
                    rule_ref=row.rule_ref, author_sub=actor_sub, author_kind=row.author_kind,
                    target_sub=row.target_sub, character_ref=row.character_ref, replaces=row.id, group_id=row.group_id,
                    sheet_check=row.sheet_check, secret=row.secret, lang=row.lang, created_at=stamp, updated_at=stamp)
                row.status, row.cancelled_at, row.updated_at = 'cancelled', stamp, stamp
                row.cancel_reason, row.replaced_by = command.reason, redo.id
                if redo.kind == 'secret':
                    # « Relance par le MJ » : the server redraws the secret die under a derived operation.
                    redo_operation = str(uuid5(UUID(operation), 'hidden-roll-redo'))
                    if self.any_operation_used(db, session_id, actor_sub, redo_operation):
                        raise TableError(409)
                    rolls.append(self.hidden_draw(db, room, redo, actor_sub, redo_operation, 'gm', judge=judge))
                self.hidden_journal(db, row, 'cancelled', 'gm')
                self.hidden_journal(db, redo, 'secret' if redo.kind == 'secret' else 'requested', 'gm')
                changed.append(redo)
                if group is not None and group.status != 'requested':
                    # The member must roll again: the group waits for it, its outcome is computed anew.
                    group.status, group.outcome, group.rolled_at, group.resolved_at = 'requested', None, None, None
                    group.result, group.updated_at = {'rule': (group.result or {}).get('rule'), 'summary': None}, stamp
                    changed.append(group)
            else:
                raise TableError(400)
            db.add_all([room, *changed, HiddenRollOperation(id=str(uuid4()), session_id=session_id,
                actor_sub=actor_sub, operation_id=operation, command_hash=digest(request), hidden_roll_id=row.id,
                created_at=stamp)])
            db.commit()
            return [hidden_view(item) for item in changed], rolls, True

    def hidden_group_step(self, db, group, step, command, actor_sub, operation, stamp):
        """resolve, reveal and cancel of a whole group roll; returns the other rows it changed."""
        members = self.hidden_members(db, group.id)
        active = [member for member in members if member.status != 'cancelled']
        if step == 'roll':
            raise TableError(409)
        if step == 'resolve':
            # The GM narrated the outcome to each player; the GM may go on without a player who has not rolled
            # (CDC §11): the group is computed on those who rolled, the other requests are closed « sans jet ».
            if group.status not in ('requested', 'rolled'):
                raise TableError(409)
            if group.status == 'requested':
                self.hidden_settle(db, group, partial=True)
            group.status, group.resolved_at, group.updated_at = 'resolved', stamp, stamp
            self.hidden_journal(db, group, 'resolved', 'gm')
            for member in active:
                if member.status in ('requested', 'rolled'):
                    member.status, member.resolved_at, member.updated_at = 'resolved', stamp, stamp
            return [member for member in active if member.updated_at == stamp]
        if step == 'reveal':
            if group.status not in ('rolled', 'resolved'):
                raise TableError(409)
            group.status, group.revealed_at, group.updated_at = 'revealed', stamp, stamp
            revealed = []
            for member in active:
                if member.result is not None and member.status in ('rolled', 'resolved'):
                    member.status, member.revealed_at, member.updated_at = 'revealed', stamp, stamp
                    revealed.append(member)
            self.hidden_journal(db, group, 'revealed', 'public', project_hidden_roll(hidden_view(group), 'player'))
            for member in revealed:
                self.hidden_journal(db, member, 'revealed', 'public', project_hidden_roll(hidden_view(member), 'player'))
            return revealed
        if step == 'cancel':
            # JC-8: the whole group must be redone; every member gets a new request, the cancelled rows stay in the
            # GM journal. Corrections apply to every member.
            if group.status not in ('requested', 'rolled', 'resolved'):
                raise TableError(409)
            template = {'expression': parse(command.expression).normalized if command.expression else group.expression,
                'difficulty': command.difficulty if command.difficulty is not None else group.difficulty,
                'label': group.label if command.label is None else command.label, 'reason': group.reason,
                'rule_ref': group.rule_ref, 'author_kind': group.author_kind, 'rule': (group.result or {}).get('rule'),
                'lang': group.lang, 'check': group.sheet_check, 'secret': group.secret}
            redo_members = [{'target_sub': member.target_sub, 'character_ref': member.character_ref,
                'expression': template['expression'] if command.expression else member.expression,
                'replaces': member.id} for member in active]
            rows = self.hidden_new_group(db, group.session_id, actor_sub, template, redo_members, stamp,
                replaces=group.id)
            group.status, group.cancelled_at, group.updated_at = 'cancelled', stamp, stamp
            group.cancel_reason, group.replaced_by = command.reason, rows[0].id
            self.hidden_journal(db, group, 'cancelled', 'gm')
            for member, redo in zip(active, rows[1:]):
                member.status, member.cancelled_at, member.updated_at = 'cancelled', stamp, stamp
                member.cancel_reason, member.replaced_by = command.reason, redo.id
            # The redo group first: the reply shows it as `redo`.
            return [rows[0], *active, *rows[1:]]
        raise TableError(400)


def hidden_ref(value):
    value = str(value)
    try:
        return str(UUID(value.removeprefix('hidden-roll/')))
    except ValueError:
        raise TableError(404) from None


def host_only(actor, context, step):
    """IA-5: with an AI GM, the human host (user token, gm role) may only reveal; the AI GM keeps every action."""
    if context['gm_type'] == 'ai' and actor.get('token_use') != 'service' and step != 'reveal':
        raise TableError(409, code='human_gm_required')


# A secret request's turn text never carries the total: the AI GM reads it in its own listing.
TURN_TEXT = {'fr': {'requested': 'Jet lancé · {label} : {total}', 'group': 'Le groupe a lancé les dés · {label}',
        'secret': 'Jet secret lancé · {label}'},
    'en': {'requested': 'Roll made · {label}: {total}', 'group': 'The group rolled · {label}', 'secret': 'Secret roll made · {label}'}}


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

    def reply(self, views, role, *, redo=False):
        items = [item for item in (project_hidden_roll(view, role) for view in views) if item is not None]
        if not items:
            raise TableError(404)

        def with_members(item):
            # A group roll comes with its members' requests (JC-10: detail per player for the GM).
            if item['kind'] != 'group':
                return item
            return item | {'members': [m for m in items if m.get('group_id') == item['hidden_roll_id']]}
        result = with_members(items[0])
        if redo and len(items) > 1:
            result['redo'] = with_members(items[1])
        return result

    async def target_of(self, context, session_id, target, rid):
        """Participant subject or characters:character/<uuid> of a player of this session; 422 otherwise."""
        if target.startswith('characters:character/'):
            target = (await self.rooms.hub.owners(context, session_id, rid)).get(target)
        participant = next((p for p in context.get('participants', []) if p.get('user_id') == target
            and p.get('role') == 'player'), None)
        if participant is None:
            raise TableError(422)
        return target, participant.get('character_ref')

    async def sheet_expression(self, check, character_ref, lang, rid):
        """`1d20+bonus` of this sheet roll, bonus computed by rpg-characters (lot 1 `roll-options`); None if unknown."""
        if check is None or not (character_ref or '').startswith('characters:character/'):
            return None
        ident = character_ref.removeprefix('characters:character/')
        try:
            options = await self.rooms.sources.read('characters', f'/api/v1/characters/{ident}/roll-options', rid,
                                                    params={'lang': lang})
        except TableError:
            return None  # sheet unreachable: the GM's expression, the game goes on
        bonus = next((item.get('bonus') for item in (options or {}).get('checks') or []
                      if isinstance(item, dict) and item.get('check') == check), None)
        return f'1d20{bonus:+d}' if type(bonus) is int else None

    async def group_rule(self, context, lang, rid):
        resolver = getattr(self.rooms, 'resolver', None)
        if resolver is None:
            return None
        return await resolver.gateway.group_rule(context.get('edition_id'), lang, rid)

    async def judge(self, context, expression, difficulty, lang, rid):
        """What the campaign's rules engine makes of each natural die for this roll (modifier, difficulty). {} when the
        engine was asked and could not say: the roll falls back to success or failure, and says so. None when it was not
        asked (not a single d20, no rules service, text only, a module without a d20): the roll is not judged by the engine."""
        resolver = getattr(self.rooms, 'resolver', None)
        modifier = d20_modifier(expression)
        if resolver is None or modifier is None or context.get('edition_id') == TEXT_ONLY:
            return None
        module = await resolver.gateway.module(context.get('edition_id'), lang, rid)
        if module is not None and (not module.get('abilities') or ((module.get('dice') or {}).get('faces')) != 20):
            return None  # the module has no d20 test to judge with
        return await resolver.gateway.check_outcomes(context.get('edition_id'), modifier, difficulty, lang, rid) or {}

    async def create(self, actor, session_id, command, rid):
        from rpg_table.auth import scope
        from rpg_table.realtime import Room
        scope(actor, 'write')
        if actor.get('token_use') == 'service' and command.entered is not None:
            raise TableError(422)  # JU-7 : seul le MJ humain lance un vrai dé ; le dé du MJ IA est tiré ici
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            host_only(actor, context, 'create')
            target_sub = character_ref = members = rule = expression = None
            if command.kind == 'requested':
                target_sub, character_ref = await self.target_of(context, session_id, command.target, rid)
                expression = await self.sheet_expression(command.check, character_ref, command.lang, rid)
            elif command.kind == 'group':
                members = []
                for member in command.members:
                    sub, ref = await self.target_of(context, session_id, member.target, rid)
                    own = member.expression or await self.sheet_expression(command.check, ref, command.lang, rid)
                    members.append({'target_sub': sub, 'character_ref': ref, 'expression': own})
                if len({member['target_sub'] for member in members}) != len(members):
                    raise TableError(422)
                # The group success rule comes from rpg-rules, with its citation (JC-10); kept for this roll.
                rule = await self.group_rule(context, command.lang, rid)
            author_kind = 'ai' if actor.get('token_use') == 'service' else 'human'
            if author_kind == 'ai' and self.rooms.store.ai_control(session_id).get('driver') == 'claude':
                from rpg_table.claude_gm import cites_difficulty
                if cites_difficulty(command.label or ''):
                    raise TableError(422, code='hidden_difficulty_cited')  # libellé montré aux joueurs (CM-8)
            judge = None
            if command.kind == 'secret' and command.difficulty is not None:
                judge = await self.judge(context, command.expression, command.difficulty, command.lang, rid)
            views, rolls, created = self.rooms.store.hidden_create(session_id, context['campaign_ref'], actor['sub'],
                command, author_kind=author_kind, target_sub=target_sub, character_ref=character_ref, members=members,
                rule=rule, expression=expression, judge=judge)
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
                if gm:
                    return
                user = actor.get('token_use') == 'user'
                if user and row.target_sub == actor['sub']:
                    if row.secret and command.entered is not None:
                        # JU-7: a secret die is never read by the player; the GM rolls their own real die.
                        raise TableError(422, code='secret_die_typed_by_gm')
                    return
                # JU-7: the human GM types their real die for a player's secret request.
                if not (user and row.secret and command.entered is not None and context['role'] == 'gm'
                        and context['gm_type'] != 'ai'):
                    raise TableError(404)
            judge = None
            drawn = self.rooms.store.hidden_peek(session_id, ident) if step in ('roll', 'cancel') else None
            if drawn and (step == 'roll' or drawn[0] == 'secret'):
                # A cancelled secret roll is redrawn here with the corrections of the cancellation.
                expression = getattr(command, 'expression', None) or drawn[1]
                difficulty = drawn[2] if getattr(command, 'difficulty', None) is None else command.difficulty
                if difficulty is not None:
                    judge = await self.judge(context, expression, difficulty, drawn[3], rid)
            views, rolls, created = self.rooms.store.hidden_step(session_id, context['campaign_ref'], actor['sub'],
                ident, step, command, check=check, judge=judge)
            if created:
                await self.publish(session_id, views, rolls)
        if step == 'roll' and created and context['gm_type'] == 'ai':
            # Outside the room lock: the agent queue takes it.
            await self.ai_turn(actor, session_id, views, command, rid)
        return self.reply(views, context['role'], redo=step == 'cancel')

    async def ai_turn(self, actor, session_id, views, command, rid):
        """The player rolled what the AI GM asked (the last member, for a group): the AI GM gets a turn to narrate it."""
        from rpg_table.actions import HiddenRollTurn
        row = views[0]
        if row['author_kind'] != 'ai' or not row.get('character_ref') or getattr(self.rooms, 'agents', None) is None:
            return
        if self.rooms.store.ai_control(session_id).get('driver') == 'claude':
            return  # Claude MJ (YVE-71) reçoit le jet lancé par son outil d'attente (roll_completed) : pas de tour en double.
        head = row
        if row.get('group_id'):
            head = next((view for view in views if view['hidden_roll_id'] == row['group_id']), None)
            if head is None or head['status'] != 'rolled':
                return  # other members still have to roll
        words = TURN_TEXT.get(row['lang'], TURN_TEXT['en'])
        text = words['group' if head['kind'] == 'group' else 'secret' if row.get('secret') else 'requested'].format(label=row['label'] or '🎲',
            total=(row.get('result') or {}).get('total'))
        turn = HiddenRollTurn(operation_id=uuid5(command.operation_id, 'hidden-roll-turn'), text=text[:2000],
            character_ref=row['character_ref'], lang=row['lang'])
        try:
            await self.rooms.agents.enqueue(actor, session_id, turn, rid)
        except Exception:  # noqa: BLE001 - the die is already committed and published: never fail the player's roll
            # No ready AI GM link, a full queue, a sheet unreachable…: the outcome is narrated at the AI GM's next turn.
            pass

    async def command(self, actor, session_id, kind, payload, rid):
        """WebSocket commands hidden_roll.create|roll|resolve|reveal|cancel."""
        payload = dict(payload)
        if kind == 'hidden_roll.create':
            return await self.create(actor, session_id, HiddenRollCreate.model_validate(payload), rid)
        step = kind.removeprefix('hidden_roll.')
        if step not in ('roll', 'resolve', 'reveal', 'cancel'):
            raise TableError(400)
        ident = payload.pop('hidden_roll_id')
        model = HiddenRollCancel if step == 'cancel' else HiddenRollAnswer if step == 'roll' else HiddenRollStep
        return await self.step(actor, session_id, ident, step, model.model_validate(payload), rid)

    async def listing(self, actor, session_id, rid, *, status=None, limit=200, offset=0, tv=False, recent=False):
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        self.rooms.store.snapshot(session_id, context['campaign_ref'])
        gm = context['role'] == 'gm' and not tv
        from rpg_table.hub import witnessed
        if recent:
            # What a screen needs at (re)connection: every open roll and the newest `limit` closed ones; an observer
            # gets no closed roll from before their admission (OB-11).
            every = [item for item in self.rooms.store.hidden_recent(session_id, limit)
                     if item['status'] in OPEN or witnessed(actor, item['created_at'])]
            items = every if gm else [item for item in (project_hidden_roll(view, 'player') for view in every) if item]
            return {'items': items, 'total': len(items), 'limit': limit, 'offset': 0}
        # The shared TV is a public audience, even when opened with the GM's account.
        if gm:
            items, total = self.rooms.store.hidden_rolls(session_id, status=status, limit=limit, offset=offset)
        else:
            # Projection before pagination: players never count what they may not see.
            every, _ = self.rooms.store.hidden_rolls(session_id, status=status, limit=10000)
            every = [item for item in every if item['status'] in OPEN or witnessed(actor, item['created_at'])]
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
    async def hidden_player_roll(ident: UUID, roll: UUID, body: HiddenRollAnswer, request: Request):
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
