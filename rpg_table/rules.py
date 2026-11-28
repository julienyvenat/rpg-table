"""Rules engine integration (CDC moteur de règles, lot 9).

The table sends rpg-rules the full context of every resolution (RM-2): phase, round,
turn, clock, grid, every creature with its position, active conditions and sheet or
stat block. rpg-rules never rolls (RM-3): the table rolls with its own authoritative
dice, or forwards the real dice entered by the player, then applies the returned
bricks. Nothing about a game system is coded here: unknown bricks are reported, not
interpreted, and any failure of rpg-rules becomes a referral to the GM, never a blocked
turn (CDC §7). Limited-use counters and the clock in seconds are kept by the table.
"""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from pydantic import Field, StrictBool, StrictInt, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import Field as SQLField, SQLModel, Session, select

from rpg_table.errors import TableError
from rpg_table.schemas import Strict

MAX_STEPS = 4
MAX_RESPONSE = 1024 * 1024
TEXT_LIMIT = 4000
ROLL_EXPRESSIONS = {'single': '1d20', 'highest': '1d20 adv', 'lowest': '1d20 dis'}


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


class RulesCommand(Strict):
    """« Résous cette action » : the action and the dice are those of the contract (docs/resolution-contract.md)."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    action: dict
    # Real dice read by the player for the rolls previously required (`{id, dice}` or `{id, total}`).
    rolls: list[dict] = Field(default_factory=list, max_length=100)
    dice: Literal['server', 'manual'] = 'server'
    apply: StrictBool = True
    visibility: Literal['public', 'gm'] = 'public'
    catalog_version: str | None = Field(default=None, pattern=r'^\d+\.\d+\.\d+$')
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def bounded(self):
        if not isinstance(self.action.get('kind'), str) or len(json.dumps(self.action)) > 20000:
            raise ValueError('Invalid action')
        return self


class ReferralDecision(Strict):
    operation_id: UUID
    decision: str = Field(min_length=1, max_length=2000, strict=True)
    status: Literal['decided', 'dismissed'] = 'decided'


class ClockCommand(Strict):
    """Advance the clock by seconds, by a rules duration or by an activity estimate; or show/hide it."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    seconds: StrictInt | None = Field(default=None, ge=0, le=10 ** 9)
    duration: dict | None = None
    activity: dict | None = None
    rest: Literal['short', 'long'] | None = None
    visible: StrictBool | None = None
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def one_change(self):
        advances = [v for v in (self.seconds, self.duration, self.activity) if v is not None]
        if len(advances) > 1 or not advances and self.visible is None and self.rest is None:
            raise ValueError('One clock change required')
        return self


class RulesResolution(SQLModel, table=True):
    """Each resolution with its final rules response, so an identical retry never rolls again (RM-4)."""
    __table_args__ = (UniqueConstraint('session_id', 'actor_sub', 'operation_id'),)
    id: str = SQLField(primary_key=True)
    session_id: str = SQLField(index=True)
    actor_sub: str
    operation_id: str
    command_hash: str
    result: dict = SQLField(sa_column=Column(JSON, nullable=False))
    created_at: str


class RulesReferral(SQLModel, table=True):
    """An effect referred to the GM (RM-3, RM-11); listed in the host console (RM-31)."""
    id: str = SQLField(primary_key=True)
    session_id: str = SQLField(index=True)
    seq: int
    resolution_id: str
    actor_sub: str
    status: str = 'open'
    reason: str
    label: str | None = None
    action_kind: str
    subject: str | None = None
    referral: dict = SQLField(sa_column=Column(JSON, nullable=False))
    catalog: dict = SQLField(sa_column=Column(JSON, nullable=False))
    created_at: str
    decided_by: str | None = None
    decision: str | None = None
    decided_at: str | None = None
    decision_operation_id: str | None = None


def referral_view(row):
    return {'id': 'referral/' + row.id, 'seq': row.seq, 'status': row.status, 'reason': row.reason, 'label': row.label,
            'action_kind': row.action_kind, 'subject': row.subject, 'referral': row.referral, 'catalog': row.catalog,
            'resolution_id': 'resolution/' + row.resolution_id, 'actor_sub': row.actor_sub, 'created_at': row.created_at,
            'decided_by': row.decided_by, 'decision': row.decision, 'decided_at': row.decided_at}


def trimmed_referral(referral):
    """Keep the rule texts readable by the GM, bounded for storage."""
    value = deepcopy(referral)
    for rule in value.get('rules', []) if isinstance(value.get('rules'), list) else []:
        if isinstance(rule, dict) and isinstance(rule.get('text_md'), str):
            rule['text_md'] = rule['text_md'][:TEXT_LIMIT]
    raw = json.dumps(value, ensure_ascii=False)
    if len(raw) > 60000:
        value = {key: value[key] for key in ('reason', 'rules') if key in value}
        value['rules'] = [{k: r.get(k) for k in ('ref', 'title', 'page')} for r in value.get('rules', []) if isinstance(r, dict)]
    return value


def fallback(reason, action, detail=None):
    """Synthetic referral when rpg-rules cannot answer: the GM decides, the turn goes on (CDC §7)."""
    referral = {'reason': reason, 'rules': []}
    if detail:
        referral['detail'] = detail
    return {'contract_version': '1', 'outcome': 'gm_referral', 'catalog': None, 'request_digest': None,
            'action': {'kind': action.get('kind'), 'label': action.get('label')}, 'referral': referral}


class RulesGateway:
    """Fixed-origin calls to rpg-rules; fixed-path sheet reads and writes to rpg-characters."""

    def __init__(self, rooms):
        self.rooms = rooms
        self.monsters = {}
        self.units = {}

    @property
    def sources(self):
        # Read at call time: the authoritative sources of the room set (tests may swap them).
        return self.rooms.sources

    @property
    def origin(self):
        origins = getattr(self.sources, 'origins', None)
        if not isinstance(origins, dict) or 'rules' not in origins:
            raise ValueError('No rules origin')
        return origins['rules']

    def transport(self, service):
        return getattr(self.sources, 'transports', {}).get(service, getattr(self.sources, 'transport', None))

    async def call(self, method, path, rid, *, params=None, body=None):
        origin = self.origin
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                transport=self.transport('rules')) as client:
            from rpg_table.auth import bounded_json
            return await bounded_json(client, method, origin + path, maximum=MAX_RESPONSE, params=params,
                headers={'X-Request-ID': rid, 'Accept': 'application/json'}, **({'json': body} if body is not None else {}))

    async def resolve(self, edition, request, lang, rid):
        """Never raises for a rules problem: unknown or unreachable becomes a referral."""
        if not re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*', edition or ''):
            return fallback('rules_unavailable', request['action'])
        try:
            body = await self.call('POST', f'/api/v1/editions/{edition}/resolve', rid, params={'lang': lang}, body=request)
            data = body.get('data')
            if not isinstance(data, dict) or data.get('outcome') not in ('roll_required', 'effects', 'gm_referral'):
                raise ValueError()
            return data
        except TableError as error:
            if error.status == 422:
                return fallback('invalid_request', request['action'])
            return fallback('rules_unavailable', request['action'])
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            return fallback('rules_unavailable', request['action'])

    async def monster(self, edition, slug, rid):
        key = (edition, slug)
        if key not in self.monsters:
            try:
                body = await self.call('GET', f'/api/v1/editions/{edition}/resolution/monsters/{slug}', rid)
                self.monsters[key] = body.get('data') if isinstance(body.get('data'), dict) else None
            except (TableError, httpx.HTTPError, OSError, ValueError, AttributeError):
                return None
        return self.monsters[key]

    async def seconds(self, edition, unit, rid):
        """Length of a rules time unit (round, short_rest…) as published by the system package."""
        key = (edition, unit)
        if key not in self.units:
            data = await self.resolve(edition, {'context': {'phase': 'out_of_combat', 'creatures': [{'id': 'clock'}]},
                'action': {'kind': 'convert_duration', 'duration': {'amount': 1, 'unit': unit}}}, 'en', rid)
            seconds = next((e.get('seconds') for e in data.get('effects', []) if e.get('brick') == 'time.duration'), None)
            if type(seconds) is not int:
                return None
            self.units[key] = seconds
        return self.units[key]

    async def sheet(self, ref, rid):
        ident = ref.removeprefix('characters:character/')
        try:
            body = await self.sources.read('characters', f'/api/v1/characters/{ident}/rules-context', rid)
            if body.get('character_id') != 'character/' + ident or not isinstance(body.get('creature'), dict):
                return None
            return body
        except (TableError, AttributeError):
            return None

    async def sheet_effects(self, ref, effects, version, operation, confirmed, rid):
        ident = ref.removeprefix('characters:character/')
        token = await self.sources._token('characters', rid, scopes=['characters:state'])
        async with httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False,
                transport=self.transport('characters')) as client:
            from rpg_table.auth import bounded_json
            return await bounded_json(client, 'POST', self.sources.origins['characters'] + f'/api/v1/characters/{ident}/rules-effects',
                headers={'X-Request-ID': rid, 'Authorization': 'Bearer ' + token},
                json={'operation_id': operation, 'expected_version': version, 'effects': effects, 'confirmed': confirmed})


def stat_block_ref(npc):
    block = ((npc or {}).get('data') or {}).get('stat_block')
    ref = (block or {}).get('base', {}).get('ref') if isinstance(block, dict) else None
    if isinstance(ref, str) and re.fullmatch(r'(rules:)?monster/[a-z0-9]+(?:[_-][a-z0-9]+)*', ref):
        return ref.removeprefix('rules:'), (block.get('overrides') or {})
    return None, {}


def name_of(token, lang):
    return token['name'].get(lang) or token['name'].get('en') or token['name'].get('fr')


def creature_of(token, state, lang, sheet=None, monster=None, overrides=None):
    """One contract creature per token; sheet data comes from rpg-characters, play data from the table."""
    rules = token.get('rules') or {}
    creature = {}
    if sheet:
        creature.update(deepcopy(sheet['creature']))
    creature.update({'id': token['id'], 'name': name_of(token, lang),
        'kind': 'character' if token['source_ref'].startswith('characters:') else 'npc',
        'position': {'x': token['x'], 'y': token['y']}, 'size_cells': token.get('size', 1),
        'conditions': deepcopy(rules.get('conditions', []))})
    if monster:
        creature['stat_block'] = monster['id']
    if rules.get('concentrating_on'):
        creature['concentrating_on'] = rules['concentrating_on']
    if not token['source_ref'].startswith('characters:'):
        if rules.get('hit_points'):
            creature['hit_points'] = deepcopy(rules['hit_points'])
        elif monster:
            maximum = (overrides or {}).get('hit_points')
            if type(maximum) is not int:
                maximum = (monster.get('hit_points') or {}).get('average')
            if type(maximum) is int and maximum >= 1:
                creature['hit_points'] = {'current': maximum, 'max': maximum, 'temp': 0}
    return creature


def context_of(state, creatures, lang):
    combat = state.get('combat')
    context = {'phase': 'combat' if state['phase'] == 'combat' else 'out_of_combat',
        'clock_seconds': state.get('clock', {}).get('seconds', 0),
        'grid': {'distance_per_cell': state['map']['distance_per_cell'], 'unit': state['map']['unit']},
        'creatures': creatures, 'house_rules': []}
    if combat:
        context.update(round=combat['round'], turn=combat['active_token_id'])
    return context


def apply_response(state, data, sheets):
    """Apply the bricks the table owns; return what goes to the sheets and what nobody applied.

    The response's `conditions` (full instance lists of each modified creature) are copied as is."""
    tokens = {t['id']: t for t in state['tokens']}
    to_sheets, unapplied, applied = {}, [], []

    def rules_of(token):
        token['rules'] = token.get('rules') or {'conditions': [], 'hit_points': None, 'usages': {}, 'concentrating_on': None}
        return token['rules']

    def sheet_ref(creature):
        token = tokens.get(creature)
        return token['source_ref'] if token and token['source_ref'] in sheets else None

    for creature, instances in (data.get('conditions') or {}).items():
        if creature in tokens and isinstance(instances, list):
            rules_of(tokens[creature])['conditions'] = deepcopy(instances)[:50]
            applied.append({'brick': 'conditions', 'creature': creature})
    effects = list(data.get('effects') or [])
    cast = (data.get('referral') or {}).get('cast') or {}
    effects += [e for e in cast.get('effects', []) if isinstance(e, dict)]
    for effect in effects:
        brick, creature = effect.get('brick'), effect.get('creature')
        token = tokens.get(creature)
        if brick in ('effect.apply_condition', 'effect.remove_condition', 'effect.condition_immunity',
                     'outcome.d20_test', 'outcome.group_check', 'outcome.zone', 'spell.preview', 'spell.confirmation',
                     'spell.refusal', 'time.duration', 'time.estimate', 'effect.drop_held'):
            continue  # recorded in `conditions`, or informative for the table and the GM
        if brick in ('outcome.damage', 'outcome.healing') and token:
            after = (effect.get('hit_points') or {}).get('after')
            if sheet_ref(creature):
                to_sheets.setdefault(sheet_ref(creature), []).append(effect)
            elif after:
                rules_of(token)['hit_points'] = {k: after[k] for k in ('current', 'max', 'temp')}
            applied.append({'brick': brick, 'creature': creature, 'total': effect.get('total')})
        elif brick in ('resource.spend', 'item.consume') and sheet_ref(creature):
            to_sheets.setdefault(sheet_ref(creature), []).append(effect)
            applied.append({'brick': brick, 'creature': creature})
        elif brick == 'usage.consume' and token and isinstance(effect.get('recipe'), str):
            usage = rules_of(token)['usages'].setdefault(effect['recipe'], {'used': 0, 'limit': None})
            usage['used'] += 1
            usage['limit'] = effect.get('limit') or effect.get('usage') or usage.get('limit')
            applied.append({'brick': brick, 'creature': creature, 'recipe': effect['recipe']})
        elif brick == 'usage.recharge' and token:
            for recipe in [effect.get('recipe')] if isinstance(effect.get('recipe'), str) else []:
                if effect.get('recharged') and recipe in rules_of(token)['usages']:
                    rules_of(token)['usages'][recipe]['used'] = 0
            applied.append({'brick': brick, 'creature': creature, 'recharged': effect.get('recharged')})
        elif brick == 'spell.cast' and token:
            if effect.get('concentration'):
                rules_of(token)['concentrating_on'] = effect.get('spell')
            applied.append({'brick': brick, 'creature': creature, 'spell': effect.get('spell')})
        elif brick == 'effect.breaks_concentration' and token:
            rules_of(token)['concentrating_on'] = None
            applied.append({'brick': brick, 'creature': creature})
        else:
            unapplied.append(effect)
    return to_sheets, applied, unapplied


def required_dice(rolls):
    """Expression for the table's own dice, from the contract's dice description."""
    expressions = []
    for roll in rolls:
        dice = roll.get('dice') or {}
        count, faces, keep = dice.get('count'), dice.get('faces'), dice.get('keep')
        if keep in ROLL_EXPRESSIONS and faces == 20:
            expressions.append(ROLL_EXPRESSIONS[keep])
        elif keep == 'sum' and type(count) is int and type(faces) is int and 1 <= count <= 100 and 2 <= faces <= 1000:
            expressions.append(f'{count}d{faces}')
        else:
            return None
    return expressions


class Resolver:
    """Rooms-level authority for resolutions, referrals and the game clock."""

    def __init__(self, rooms, gateway):
        self.rooms, self.gateway = rooms, gateway

    @property
    def store(self):
        return self.rooms.store

    async def context(self, state, context, rid, lang, *, visible=None):
        """Build the contract context from the table state; sheets and stat blocks are read live."""
        tokens = [t for t in state['tokens'] if visible is None or t['id'] in visible]
        creatures, sheets = [], {}
        for token in tokens:
            sheet = monster = overrides = None
            if token['source_ref'].startswith('characters:'):
                sheet = await self.gateway.sheet(token['source_ref'], rid)
                if sheet:
                    sheets[token['source_ref']] = sheet
            else:
                try:
                    npc = await self.rooms.sources.npc(token['source_ref'], context, rid, lang=lang)
                except (TableError, AttributeError):
                    npc = None  # narrative NPC or codex unreachable: no stat block, rpg-rules decides
                slug, overrides = stat_block_ref(npc)
                if slug:
                    monster = await self.gateway.monster(context['edition_id'], slug, rid)
            creatures.append(creature_of(token, state, lang, sheet, monster, overrides))
        return context_of(state, creatures, lang), sheets

    async def run(self, state, context, request, command, actor, session_id, rid, *, step_prefix='', visibility_of=None):
        """Round trips with rpg-rules (RM-5); the table rolls each required die itself in server mode."""
        events, server_rolls = [], []
        edition = context['edition_id']
        data = await self.gateway.resolve(edition, request, command.lang, rid)
        for step in range(MAX_STEPS):
            if data['outcome'] != 'roll_required' or command.dice != 'server':
                break
            expressions = required_dice(data.get('rolls') or [])
            if expressions is None:
                data = fallback('dice_not_supported', request['action'])
                break
            from rpg_table.dice import RollCommand
            entered = []
            for roll, expression in zip(data['rolls'], expressions):
                visibility = visibility_of(roll.get('creature')) if visibility_of else command.visibility
                receipt = RollCommand(operation_id=uuid5(command.operation_id, f'{step_prefix}{step}:{roll["id"]}'),
                    expression=expression, visibility=visibility,
                    reason=((request['action'].get('label') or request['action']['kind']) + ' · ' + roll['id'])[:200],
                    lang=command.lang)
                event, created = self.store.roll(session_id, context['campaign_ref'], actor['sub'], receipt)
                if created:
                    events.append(event)
                entered.append({'id': roll['id'], 'dice': event['payload']['dice']})
                server_rolls.append({'id': roll['id'], 'roll_id': event['payload']['roll_id'], 'dice': event['payload']['dice']})
            request = dict(request, rolls=list(request.get('rolls', [])) + entered)
            data = await self.gateway.resolve(edition, request, command.lang, rid)
        return data, request, events, server_rolls

    def recorded(self, session_id, actor_sub, operation, command_hash):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.exec(select(RulesResolution).where(RulesResolution.session_id == session_id,
                RulesResolution.actor_sub == actor_sub, RulesResolution.operation_id == operation)).first()
            if row is None:
                return None
            if row.command_hash != command_hash:
                raise TableError(409)
            return deepcopy(row.result)

    def record(self, session_id, actor_sub, operation, command_hash, result, data, action, *, queue=True):
        """Persist the resolution and, for a referral in play (not a dry run), the GM's queue entry (RM-31)."""
        ident = str(uuid4())
        referral = None
        with self.store.lock, Session(self.store.engine) as db:
            self.store.transaction(db)
            if data['outcome'] == 'gm_referral' and queue:
                count = db.exec(select(func.count()).select_from(RulesReferral).where(RulesReferral.session_id == session_id)).one()
                row = RulesReferral(id=str(uuid4()), session_id=session_id, seq=count + 1, resolution_id=ident, actor_sub=actor_sub,
                    reason=str((data.get('referral') or {}).get('reason') or 'unknown')[:100],
                    label=(action.get('label') or None), action_kind=str(action.get('kind'))[:60],
                    subject=next((str(action[k]) for k in ('spell', 'recipe', 'condition') if isinstance(action.get(k), str)), None),
                    referral=trimmed_referral(data.get('referral') or {}), catalog=data.get('catalog') or {}, created_at=now())
                db.add(row)
                referral = referral_view(row)
            result = result | {'resolution_id': 'resolution/' + ident} | ({'referral_id': referral['id']} if referral else {})
            db.add(RulesResolution(id=ident, session_id=session_id, actor_sub=actor_sub, operation_id=operation,
                command_hash=command_hash, result=result, created_at=now()))
            db.commit()
        return result, referral

    async def resolve(self, actor, session_id, command, rid):
        from rpg_table.auth import scope
        from rpg_table.realtime import Room
        from rpg_table.state import State, project_state
        rooms = self.rooms
        room = rooms.rooms.setdefault(session_id, Room())
        writer = bool(actor['campaigns']) and 'table:write' in actor['scope']
        async with room.lock:
            context = await rooms.hub.authorize(actor, session_id, rid, permission='write' if writer else 'state')
            gm = context['role'] == 'gm'
            scope(actor, 'write' if gm else 'state')
            command_hash = digest(command.model_dump(mode='json'))
            operation = str(command.operation_id)
            previous = self.recorded(session_id, actor['sub'], operation, command_hash)
            if previous is not None:
                return previous
            self.store.assert_running(session_id)
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            if current['version'] != command.expected_version:
                raise TableError(409)
            owners = await rooms.hub.owners(context, session_id, rid)
            visible = None
            if not gm:
                # A player resolves only an action of a character they own, with what players can see.
                user = command.action.get('user')
                mine = next((t for t in current['tokens'] if t['id'] == user), None)
                if (mine is None or mine['visibility'] != 'public' or not mine['source_ref'].startswith('characters:')
                        or owners.get(mine['source_ref']) != actor['sub']):
                    raise TableError(403)
                visible = {t['id'] for t in project_state(current, 'player')['tokens']}
            state = {k: v for k, v in current.items() if k in State.model_fields}
            rules_context, sheets = await self.context(state, context, rid, command.lang, visible=visible)
            request = {'contract_version': '1', 'context': rules_context, 'action': deepcopy(command.action),
                       'rolls': deepcopy(command.rolls)}
            if command.catalog_version:
                request['catalog_version'] = command.catalog_version
            hidden = {t['id'] for t in state['tokens'] if t['visibility'] == 'gm'}
            data, request, roll_events, server_rolls = await self.run(state, context, request, command, actor, session_id, rid,
                visibility_of=lambda creature: 'gm' if command.visibility == 'gm' or creature in hidden else 'public')
            result = {'outcome': data['outcome'], 'rules': data, 'server_rolls': server_rolls, 'applied': [], 'unapplied': [],
                      'sheets': {}, 'version': current['version']}
            state_event = None
            if command.apply and data['outcome'] in ('effects', 'gm_referral'):
                candidate = deepcopy(state)
                to_sheets, applied, unapplied = apply_response(candidate, data, sheets)
                result.update(applied=applied, unapplied=unapplied)
                confirmed = bool(command.action.get('confirm_consumption'))
                for ref, effects in to_sheets.items():
                    sheet = sheets[ref]
                    try:
                        receipt = await self.gateway.sheet_effects(ref, [sheet_brick(e) for e in effects], sheet['character_version'],
                            str(uuid5(command.operation_id, 'sheet:' + ref)), confirmed, rid)
                        result['sheets'][ref] = {'status': 'applied', 'version': receipt.get('version')}
                    except (TableError, httpx.HTTPError, OSError, ValueError, AttributeError):
                        # The sheet refused or is unreachable: the GM decides, the turn goes on.
                        result['sheets'][ref] = {'status': 'failed'}
                        result['unapplied'] += effects
                if candidate != state:
                    context = await rooms.hub.authorize(actor, session_id, rid, permission='write' if gm else 'state')
                    try:
                        state_event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                            action='rules.resolve', transform=lambda _: State.model_validate(clean(candidate)),
                            change={'type': 'rules.applied', 'outcome': data['outcome'], 'action_kind': command.action['kind'],
                                    'applied': applied[:50]})
                    except Exception as error:
                        if isinstance(error, TableError):
                            raise
                        raise TableError(422) from None
                    result['version'] = state_event['payload']['version']
            result, referral = self.record(session_id, actor['sub'], operation, command_hash, result, data, command.action,
                                           queue=command.apply)
            for event in roll_events:
                await rooms.broadcast(room, event)
            if state_event is not None:
                await rooms.broadcast(room, state_event)
            shown = {t['id'] for t in project_state(current, 'player')['tokens']}
            payload = {'resolution_id': result['resolution_id'], 'outcome': data['outcome'], 'action': data.get('action'),
                       'applied': result['applied'], 'actor_sub': actor['sub']}
            # Players and the TV never learn that a GM-only token was hit (not even its opaque id).
            await rooms.broadcast(room, {'v': 1, 'type': 'rules.resolved', 'visibility': 'gm' if command.visibility == 'gm' else 'public',
                'payload': payload | {'applied': [a for a in result['applied'] if a.get('creature') in (None, *shown)]},
                'gm_payload': payload})
            if referral:
                await rooms.broadcast(room, {'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': referral})
            return result

    def referrals(self, session_id, status=None, limit=50, offset=0):
        with self.store.lock, Session(self.store.engine) as db:
            statement = select(RulesReferral).where(RulesReferral.session_id == session_id)
            if status:
                statement = statement.where(RulesReferral.status == status)
            total = db.exec(select(func.count()).select_from(statement.subquery())).one()
            rows = db.exec(statement.order_by(RulesReferral.seq.desc()).offset(offset).limit(limit)).all()
            return [referral_view(row) for row in rows], total

    async def decide(self, actor, session_id, ident, command, rid):
        from rpg_table.realtime import Room
        room = self.rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True, running=False)
            with self.store.lock, Session(self.store.engine) as db:
                self.store.transaction(db)
                row = db.get(RulesReferral, ident)
                if row is None or row.session_id != session_id:
                    raise TableError(404)
                if row.status != 'open':
                    if row.decision_operation_id == str(command.operation_id) and row.decision == command.decision:
                        return referral_view(row)
                    raise TableError(409)
                row.status, row.decision, row.decided_by = command.status, command.decision, actor['sub']
                row.decided_at, row.decision_operation_id = now(), str(command.operation_id)
                db.add(row)
                db.commit()
                db.refresh(row)
                view = referral_view(row)
            await self.rooms.broadcast(room, {'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': view})
            return view

    async def clock(self, actor, session_id, command, rid):
        """Advance the single game clock (RM-21 to RM-23); expired conditions are removed by rpg-rules."""
        from rpg_table.realtime import Room
        from rpg_table.state import State
        rooms = self.rooms
        room = rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            command_hash = digest(command.model_dump(mode='json') | {'kind': 'clock'})
            previous = self.recorded(session_id, actor['sub'], str(command.operation_id), command_hash)
            if previous is not None:
                return previous
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            if current['version'] != command.expected_version:
                raise TableError(409)
            state = {k: deepcopy(v) for k, v in current.items() if k in State.model_fields}
            edition = context['edition_id']
            seconds, estimate = command.seconds, None
            probe = {'phase': 'out_of_combat', 'creatures': [{'id': 'clock'}]}
            if command.duration is not None or command.activity is not None:
                action = ({'kind': 'convert_duration', 'duration': command.duration} if command.duration is not None
                          else {'kind': 'estimate_duration', 'activity': command.activity})
                estimate = await self.gateway.resolve(edition, {'context': probe, 'action': action}, command.lang, rid)
                brick = next((e for e in estimate.get('effects', []) if e.get('brick') in ('time.duration', 'time.estimate')), {})
                seconds = brick.get('elapsed_seconds', brick.get('seconds'))
                if type(seconds) is not int:
                    # Not convertible or not validated: the GM states the seconds (referral returned).
                    return {'outcome': 'gm_referral', 'rules': estimate, 'version': current['version'], 'clock': state['clock']}
            elif command.rest and seconds is None:
                # PI-9: a rest alone is a GM action that takes its rules length (short_rest/long_rest);
                # `seconds: 0` records a rest within time that has already passed (after an ellipse).
                seconds = await self.gateway.seconds(edition, command.rest + '_rest', rid)
                if seconds is None:
                    return {'outcome': 'gm_referral', 'rules': None, 'version': current['version'], 'clock': state['clock']}
            result = {'outcome': 'effects', 'estimate': estimate, 'expired': [], 'ended': []}
            if command.visible is not None:
                state['clock']['visible'] = command.visible
            owners = await rooms.hub.owners(context, session_id, rid)
            server = RulesCommand(operation_id=command.operation_id, expected_version=command.expected_version,
                                  action={'kind': 'expire_conditions'}, lang=command.lang)
            if seconds:
                state['clock']['seconds'] += seconds
                rules_context, sheets = await self.context(state, context, rid, command.lang)
                data, _, _, _ = await self.run(state, context, {'context': rules_context, 'action': {'kind': 'expire_conditions'}},
                                               server, actor, session_id, rid, step_prefix='expire:')
                apply_response(state, data, sheets)
                result['expired'] = [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
                if data['outcome'] == 'gm_referral':
                    result['referral'] = data.get('referral')
            if command.rest:
                rules_context, sheets = await self.context(state, context, rid, command.lang)
                event = {'kind': 'condition_event', 'event': {'type': 'rest', 'rest': command.rest}}
                data, _, _, _ = await self.run(state, context, {'context': rules_context, 'action': event},
                                               server, actor, session_id, rid, step_prefix='rest:')
                apply_response(state, data, sheets)
                result['ended'] = [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
            short_rest = await self.gateway.seconds(edition, 'short_rest', rid)
            # « À l'ellipse, liste des états expirés et question sur le repos » (décision du 24/11).
            result['ask_rest'] = bool(seconds and short_rest and seconds >= short_rest and not command.rest
                                      and state['phase'] != 'combat')
            event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                action='clock', transform=lambda _: State.model_validate(clean(state)),
                change={'type': 'clock.advanced', 'seconds': seconds or 0, 'visible': state['clock']['visible']})
            result.update(version=event['payload']['version'], clock=state['clock'])
            result, _ = self.record(session_id, actor['sub'], str(command.operation_id), command_hash, result,
                                    {'outcome': 'effects'}, {'kind': 'clock'})
            if created:
                await rooms.broadcast(room, event)
            return result

    async def turn_changed(self, actor, session_id, before, operation, rid, *, permission='write'):
        """After a turn change: clock by one round, then turn end/start and expiry events (RM-8, RM-21)."""
        from rpg_table.realtime import Room
        from rpg_table.state import State
        rooms = self.rooms
        room = rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await rooms.hub.authorize(actor, session_id, rid, permission=permission)
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            combat, previous = current.get('combat'), (before or {}).get('combat')
            if not combat or not previous:
                return None
            state = {k: deepcopy(v) for k, v in current.items() if k in State.model_fields}
            edition = context['edition_id']
            if combat['round'] > previous['round']:
                seconds = await self.gateway.seconds(edition, 'round', rid)
                if seconds:
                    state['clock']['seconds'] += seconds * (combat['round'] - previous['round'])
            command = RulesCommand(operation_id=uuid5(UUID(operation), 'turn'), expected_version=current['version'],
                                   action={'kind': 'condition_event'})
            hidden = {t['id'] for t in state['tokens'] if t['visibility'] == 'gm'}
            ended, referrals = [], []
            events = [{'type': 'turn_end', 'creature': previous['active_token_id']},
                      {'type': 'turn_start', 'creature': combat['active_token_id']}]
            for index, event in enumerate(events):
                if not any((t.get('rules') or {}).get('conditions') for t in state['tokens']):
                    break  # no active condition: nothing for rpg-rules to end
                rules_context, sheets = await self.context(state, context, rid, 'en')
                data, _, rolls, _ = await self.run(state, context, {'context': rules_context,
                    'action': {'kind': 'condition_event', 'event': event}}, command, actor, session_id, rid,
                    step_prefix=f'turn{index}:', visibility_of=lambda c: 'gm' if c in hidden else 'public')
                for roll in rolls:
                    await rooms.broadcast(room, roll)
                apply_response(state, data, sheets)
                ended += [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
                if data['outcome'] == 'gm_referral':
                    referrals.append(data)
            if any((t.get('rules') or {}).get('conditions') for t in state['tokens']):
                rules_context, sheets = await self.context(state, context, rid, 'en')
                data, _, _, _ = await self.run(state, context, {'context': rules_context, 'action': {'kind': 'expire_conditions'}},
                                               command, actor, session_id, rid, step_prefix='expire:')
                apply_response(state, data, sheets)
                ended += [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
            if state == {k: v for k, v in current.items() if k in State.model_fields}:
                return {'ended': [], 'referrals': len(referrals)}
            owners = await rooms.hub.owners(context, session_id, rid)
            from rpg_table.battlemap import Versioned
            update = Versioned(operation_id=command.operation_id, expected_version=current['version'])
            event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], update, owners,
                action='rules.turn', transform=lambda _: State.model_validate(clean(state)),
                change={'type': 'rules.turn', 'ended': [{k: e.get(k) for k in ('creature', 'condition', 'instance')} for e in ended][:50]})
            for data in referrals:
                _, referral = self.record(session_id, actor['sub'], str(uuid4()), '', {}, data, {'kind': 'condition_event'})
                if referral:
                    await rooms.broadcast(room, {'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': referral})
            if created:
                await rooms.broadcast(room, event)
            return {'ended': ended, 'referrals': len(referrals)}


def sheet_brick(effect):
    """Only the fields the sheet needs; the brick itself is never rewritten."""
    keys = {'resource.spend': ('brick', 'creature', 'resource', 'slot_level', 'source'),
            'item.consume': ('brick', 'creature', 'item', 'quantity', 'spell'),
            'outcome.damage': ('brick', 'creature', 'total'), 'outcome.healing': ('brick', 'creature', 'total')}[effect['brick']]
    return {key: effect[key] for key in keys if key in effect}


def clean(state):
    value = deepcopy(state)
    for token in value['tokens']:
        token.pop('owner_sub', None)
    return value
