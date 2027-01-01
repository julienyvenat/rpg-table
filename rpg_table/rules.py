"""Rules engine integration (CDC moteur de règles, lot 9).

The table sends rpg-rules the full context of every resolution (RM-2): phase, round,
turn, clock, grid, every creature with its position, active conditions and sheet or
stat block. rpg-rules never rolls (RM-3): the table rolls with its own authoritative
dice, or forwards the real dice entered by the player, then applies the returned
bricks. Nothing about a game system is coded here: unknown bricks are reported, not
interpreted, and any failure of rpg-rules becomes a referral to the GM, never a blocked
turn (CDC §7). Limited-use counters and the clock in seconds are kept by the table.
"""
import asyncio
from contextlib import suppress
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re
import time
from typing import Literal
from uuid import UUID, uuid4, uuid5

import httpx
from pydantic import Field, StrictBool, StrictInt, model_validator
from sqlalchemy import Column, JSON, UniqueConstraint, func
from sqlmodel import Field as SQLField, SQLModel, Session, select

from rpg_table.errors import TableError
from rpg_table.ranges import RangeSource
from rpg_table.one_click import hide_creature_hit_points, hide_defense
from rpg_table.schemas import Strict

MAX_STEPS = 4
MAX_RESPONSE = 1024 * 1024
TEXT_LIMIT = 4000
CATALOG_TTL = 300  # seconds: a changed rules definition reaches the table without a restart (ET-0)
MODULE_RETRY = 10  # seconds: an unreadable module is not asked again on every click (the room lock is held)
MODULE_FACETS = ('resolution', 'action_economy', 'abilities_skills', 'currency', 'grid')
IDENT = re.compile(r'[a-z][a-z0-9_]{0,39}')
ROLL_EXPRESSIONS = {'single': '1d20{}', 'highest': '1d20{} adv', 'lowest': '1d20{} dis'}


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
    # Jet d'attaque avec son arme ou son sort (CDC Mesure des distances, MD-7) : la table vérifie la portée ; une
    # exception accordée par le MJ (MD-13) laisse partir un jet hors de portée.
    range: RangeSource | None = None
    range_exception: str | None = Field(default=None, pattern=r'^range-request/[0-9a-f-]{36}$')
    # Dégâts d'une attaque touchée (CDC Jets en un clic, JU-10) : la table y met la cible et le critique de l'attaque.
    attack: str | None = Field(default=None, pattern=r'^resolution/[0-9a-f-]{36}$')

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
    rest: str | None = Field(default=None, pattern=r'^[a-z][a-z0-9_]{0,39}$')  # a rest of the rules module (`rests`)
    visible: StrictBool | None = None
    lang: Literal['en', 'fr'] = 'en'

    @model_validator(mode='after')
    def one_change(self):
        advances = [v for v in (self.seconds, self.duration, self.activity) if v is not None]
        if len(advances) > 1 or not advances and self.visible is None and self.rest is None:
            raise ValueError('One clock change required')
        return self


TOKEN = r'^token/[0-9a-f-]{36}$'
CONDITION = r'^[a-z0-9]+/[a-z0-9]+(?:[_-][a-z0-9]+)*$'


class SaveCheck(Strict):
    """Saving throw the target makes against the condition; resolved by rpg-rules (ET-2)."""
    ability: str = Field(min_length=1, max_length=20, strict=True)
    dc: StrictInt | str = Field(union_mode='left_to_right')


class ConditionCommand(Strict):
    """« Pose cet état » (ET-1) : on a player, monster or NPC token, in combat or not.

    `visibility` is the GM's choice (players always pose known conditions). `manual` is the GM's decision when
    rpg-rules cannot answer (CDC États §7): the condition is recorded without rules."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    target: str = Field(pattern=TOKEN)
    condition: str = Field(pattern=CONDITION, max_length=120)
    source: str | None = Field(default=None, pattern=TOKEN)
    level: StrictInt | None = Field(default=None, ge=1, le=100)
    save: SaveCheck | None = None
    end_triggers: list[dict] = Field(default_factory=list, max_length=20)
    label: str | None = Field(default=None, max_length=200, strict=True)
    visibility: Literal['known', 'hidden'] = 'known'
    manual: StrictBool = False
    rolls: list[dict] = Field(default_factory=list, max_length=10)
    dice: Literal['server', 'manual'] = 'server'
    lang: Literal['en', 'fr'] = 'en'


class ConditionChange(Strict):
    """Reveal a hidden condition (ET-11), or remove one; `manual` removes it without rpg-rules (CDC États §7)."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    token_id: str = Field(pattern=TOKEN)
    instance: str = Field(min_length=1, max_length=400, strict=True)
    manual: StrictBool = False
    lang: Literal['en', 'fr'] = 'en'


class ConcentrationEnd(Strict):
    """« La concentration est rompue » (ET-7) : failed save, dropped by its caster, decided by the GM."""
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    token_id: str = Field(pattern=TOKEN)
    lang: Literal['en', 'fr'] = 'en'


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


# Univers sur un système de règles absent de la plateforme (CDC « Créer un univers par chat », lot 8) : la table n'appelle
# pas le moteur, signale l'absence de règles et renvoie chaque action au MJ.
TEXT_ONLY = 'text-only'


def text(value, limit=60):
    return str(value)[:limit] if isinstance(value, (str, int)) else ''


def items(value, limit=40):
    return [v for v in value[:limit] if isinstance(v, dict) and IDENT.fullmatch(str(v.get('id', '')))] if isinstance(value, list) else []


def module_view(module, facets):
    """What the table shows and checks from the campaign's rules module (SR-3), in one language; nothing is assumed
    for a facet the module does not provide."""
    resolution, economy = facets.get('resolution') or {}, facets.get('action_economy') or {}
    abilities, currency, grid = facets.get('abilities_skills') or {}, facets.get('currency') or {}, facets.get('grid') or {}
    labels, kernel = resolution.get('labels') or {}, resolution.get('kernel') or {}
    modes = list(kernel.get('modes') or {})
    natural = {test: {str(face): {'id': text(result, 40), 'label': text(labels.get(result, result))}
                      for face, result in faces.items()} for test, faces in (kernel.get('natural_results') or {}).items()
               if isinstance(faces, dict)}
    # A natural result that holds for every test of the module (« 20 naturel : un degré de mieux ») can be said of a die
    # rolled without knowing the test; one that holds for some tests only (a critical hit on an attack) cannot.
    tests = [t for t in resolution.get('tests') or {} if isinstance(t, str)]
    always = {face: value for face, value in (natural.get(tests[0]) or {}).items()
              if all((natural.get(t) or {}).get(face) == value for t in tests)} if tests else {}
    dice = kernel.get('dice') if isinstance(kernel.get('dice'), dict) else None
    coins = (currency.get('trade') or {}).get('coins') or {}
    coin_labels = currency.get('coin_labels') or {}
    return {
        'module': {'id': text(module.get('id'), 80), 'version': text(module.get('version'), 20)},
        'dice': {'count': dice.get('count'), 'faces': dice.get('faces')} if dice else None,
        'modes': [{'id': m, 'label': text(labels.get(m, m))} for m in sorted(modes, key=lambda m: m != 'normal')],
        'degrees': [{'id': d, 'label': text(labels.get(d, d))} for d in kernel.get('degrees') or [] if isinstance(d, str)],
        'natural_results': natural,
        'natural_always': always,
        'per_turn': [{'id': s['id'], 'count': s['count'] if type(s.get('count')) is int and 0 < s['count'] <= 10 else 1,
                      'timing': 'any_time' if s.get('timing') == 'any_time' else 'own_turn', 'label': text(s.get('label') or s['id'])}
                     for s in items(economy.get('per_turn'), 10)],
        'movement': {'label': text((economy.get('movement') or {}).get('label'))} if economy.get('movement') else None,
        'rests': [{'id': r['id'], 'unit': text(r.get('unit'), 40), 'label': text(r.get('label') or r['id'])}
                  for r in items(economy.get('rests'), 10)],
        'abilities': [{'id': a, 'label': text((abilities.get('labels') or {}).get(a, a)),
                       'abbreviation': text((abilities.get('abbreviations') or {}).get(a, a), 8)}
                      for a in (abilities.get('abilities') or [])[:20] if isinstance(a, str) and IDENT.fullmatch(a)],
        'saves': [{'id': s, 'label': text((abilities.get('labels') or {}).get(s, s))}
                  for s in (abilities.get('saves') or [])[:10] if isinstance(s, str) and IDENT.fullmatch(s)],
        'skills': [{'id': k['id'], 'ability': text(k.get('ability'), 40), 'label': text(k.get('label') or k['id'])}
                   for k in items(abilities.get('skills'), 60)],
        'coins': sorted(({'id': c, 'value': v, 'name': text((coin_labels.get(c) or {}).get('name') or c),
                          'abbreviation': text((coin_labels.get(c) or {}).get('abbreviation') or c, 8)}
                         for c, v in coins.items() if IDENT.fullmatch(c) and type(v) is int and v > 0), key=lambda c: -c['value']),
        'change': [c for c in (currency.get('trade') or {}).get('change') or [] if c in coins][:10],  # coins a price is shown in
        'meters_per_foot': (grid.get('zones') or {}).get('meters_per_foot'),
    }


class RulesGateway:
    """Fixed-origin calls to rpg-rules; fixed-path sheet reads and writes to rpg-characters."""

    def __init__(self, rooms):
        self.rooms = rooms
        self.monsters = {}
        self.units = {}
        self.catalogs = {}
        self.group_rules = {}
        self.ranges = {}
        self.modules = {}
        self.module_failures = {}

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
        if edition == TEXT_ONLY:
            return fallback('rules_absent', request['action'])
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

    async def check_outcomes(self, edition, modifier, dc, lang, rid):
        """The engine's verdict for each face of the d20 on an ability check at this modifier and DC, as
        {face: {outcome, label}}: the table never judges a hidden roll itself (SR-1). The degree is kept when the engine
        names one, else success or failure; labels come from the module's `degrees`. None when the engine cannot say."""
        module = await self.module(edition, lang, rid)
        faces = ((module or {}).get('dice') or {}).get('faces')
        abilities = (module or {}).get('abilities')
        if not abilities or faces != 20 or not -100 <= modifier <= 100:
            return None
        names = {f'face{face}': face for face in range(1, faces + 1)}
        request = {'contract_version': '1', 'context': {'phase': 'out_of_combat', 'creatures': [{'id': name} for name in names]},
                   'action': {'kind': 'ability_check', 'ability': abilities[0]['id'], 'dc': dc,
                              'rollers': [{'creature': name, 'modifier': modifier} for name in names]},
                   'rolls': [{'id': f'ability_check:{name}', 'dice': [face]} for name, face in names.items()]}
        data = await self.resolve(edition, request, lang, rid)
        if data.get('outcome') != 'effects':
            return None
        labels = {d['id']: d['label'] for d in module['degrees']}
        found = {}
        for effect in data.get('effects') or []:
            if not isinstance(effect, dict) or effect.get('brick') != 'outcome.d20_test':
                continue
            face = names.get(str(effect.get('roll_id')).removeprefix('ability_check:'))
            outcome = effect.get('degree') if isinstance(effect.get('degree'), str) else (
                {True: 'success', False: 'failure'}.get(effect.get('success')))
            if face is not None and outcome is not None:
                found[face] = {'outcome': outcome[:40], 'label': labels.get(outcome)}
        return found if len(found) == faces else None

    async def monster(self, edition, slug, rid):
        key = (edition, slug)
        if key not in self.monsters:
            try:
                body = await self.call('GET', f'/api/v1/editions/{edition}/resolution/monsters/{slug}', rid)
                self.monsters[key] = body.get('data') if isinstance(body.get('data'), dict) else None
            except (TableError, httpx.HTTPError, OSError, ValueError, AttributeError):
                return None
        return self.monsters[key]

    async def conditions(self, edition, lang, rid):
        """Conditions of the rules system (name, text, bricks), as rpg-rules publishes them (ET-0); None if unreachable."""
        key = (edition, lang)
        if key not in self.catalogs or time.monotonic() - self.catalogs[key][0] > CATALOG_TTL:
            try:
                body = await self.call('GET', f'/api/v1/editions/{edition}/resolution/conditions', rid, params={'lang': lang})
                items = (body.get('data') or {}).get('conditions')
                if not isinstance(items, list):
                    return None
            except (TableError, httpx.HTTPError, OSError, ValueError, AttributeError):
                return None
            abilities = (body.get('data') or {}).get('abilities') or []
            self.catalogs[key] = time.monotonic(), {'catalog': (body.get('data') or {}).get('catalog'),
                'abilities': [{'id': str(a['id'])[:20], 'name': str(a.get('name') or a['id'])[:60]}
                              for a in abilities[:20] if isinstance(a, dict) and isinstance(a.get('id'), str)],
                'conditions': [
                {'id': c['id'], 'name': str(c.get('name') or c['id'])[:200], 'text_md': str(c.get('text_md') or '')[:TEXT_LIMIT],
                 'executable': bool(c.get('executable')),
                 'effects': [str(e.get('description') or e.get('brick'))[:300] for e in c.get('effects') or [] if isinstance(e, dict)][:20],
                 'end_triggers': [str(e.get('description') or e.get('brick'))[:300] for e in c.get('end_triggers') or [] if isinstance(e, dict)][:20]}
                for c in items[:200] if isinstance(c, dict) and isinstance(c.get('id'), str)]}
        return self.catalogs[key][1]

    async def module(self, edition, lang, rid):
        """The campaign's rules module as the table reads it (`module_view`); None for text only or if rpg-rules is
        unreachable (asked again next time). A facet the module does not provide (404) stays empty."""
        if edition == TEXT_ONLY or not re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*', edition or ''):
            return None
        key = (edition, lang)
        if key in self.module_failures and time.monotonic() - self.module_failures[key] < MODULE_RETRY:
            return None
        if key not in self.modules or time.monotonic() - self.modules[key][0] > CATALOG_TTL:
            self.module_failures[key] = time.monotonic()  # cleared once read
            facets, module = {}, None
            try:
                for facet in MODULE_FACETS:
                    try:
                        body = await self.call('GET', f'/api/v1/editions/{edition}/module/{facet}', rid, params={'lang': lang})
                    except TableError as error:
                        if error.status != 404:
                            raise
                        continue
                    data = body.get('data') or {}
                    module = module or data.get('module')
                    facets[facet] = data.get('data') if isinstance(data.get('data'), dict) else {}
                if not isinstance(module, dict):
                    return None
                view = module_view(module, facets)
            except (TableError, httpx.HTTPError, OSError, ValueError, TypeError, AttributeError, KeyError):
                return None
            self.modules[key] = time.monotonic(), view
            self.module_failures.pop(key, None)
        return deepcopy(self.modules[key][1])

    async def group_rule(self, edition, lang, rid):
        """Group success rule of the edition (resolution catalog `group_check`) with its citation; None if unknown."""
        from rpg_table.hidden_rolls import group_rule
        if not re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*', edition or ''):
            return None
        key = (edition, lang)
        if key not in self.group_rules:
            try:
                body = await self.call('GET', f'/api/v1/editions/{edition}/resolution', rid, params={'lang': lang})
                rule = group_rule(body.get('data') if isinstance(body.get('data'), dict) else None)
            except (TableError, httpx.HTTPError, OSError, ValueError, TypeError, AttributeError):
                return None  # rpg-rules unreachable: the GM decides the group outcome; asked again next time
            if rule is None:
                return None
            self.group_rules[key] = rule
        return deepcopy(self.group_rules[key])

    async def darkvision(self, edition, rid):
        """Darkvision range of each monster stat block (resolution catalog 1.5.0, `light.monster_darkvision_ft`)."""
        if not re.fullmatch(r'[a-z0-9]+(?:[_.-][a-z0-9]+)*', edition or ''):
            return {}
        if edition not in self.ranges:
            try:
                body = await self.call('GET', f'/api/v1/editions/{edition}/resolution', rid)
                ranges = ((body.get('data') or {}).get('light') or {}).get('monster_darkvision_ft')
            except (TableError, httpx.HTTPError, OSError, ValueError, TypeError, AttributeError):
                return {}  # asked again next time
            self.ranges[edition] = {k: v for k, v in ranges.items() if type(v) is int} if isinstance(ranges, dict) else {}
        return self.ranges[edition]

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


# Display names of a roll (YVE-542), French then English; the rules say which roll it is.
ABILITY_NAMES = {'str': ('Force', 'Strength'), 'dex': ('Dextérité', 'Dexterity'), 'con': ('Constitution', 'Constitution'),
                 'int': ('Intelligence', 'Intelligence'), 'wis': ('Sagesse', 'Wisdom'), 'cha': ('Charisme', 'Charisma')}
SKILL_NAMES = {'acrobatics': ('Acrobaties', 'Acrobatics'), 'animal_handling': ('Dressage', 'Animal Handling'), 'arcana': ('Arcanes', 'Arcana'),
               'athletics': ('Athlétisme', 'Athletics'), 'deception': ('Tromperie', 'Deception'), 'history': ('Histoire', 'History'),
               'insight': ('Intuition', 'Insight'), 'intimidation': ('Intimidation', 'Intimidation'),
               'investigation': ('Investigation', 'Investigation'), 'medicine': ('Médecine', 'Medicine'), 'nature': ('Nature', 'Nature'),
               'perception': ('Perception', 'Perception'), 'performance': ('Représentation', 'Performance'),
               'persuasion': ('Persuasion', 'Persuasion'), 'religion': ('Religion', 'Religion'),
               'sleight_of_hand': ('Escamotage', 'Sleight of Hand'), 'stealth': ('Discrétion', 'Stealth'), 'survival': ('Survie', 'Survival')}
TEST_NAMES = {'saving_throw': ('Sauvegarde', 'Saving throw'), 'ability_check': ('Test', 'Check'), 'attack_roll': ('Attaque', 'Attack'),
              'damage': ('Dégâts', 'Damage'), 'healing': ('Soins', 'Healing'), 'recharge': ('Recharge', 'Recharge')}


def roll_reason(action, roll, tokens, lang, visibility):
    """« Sauvegarde de Force · Brunhild » (YVE-542): what was rolled and by whom, never the roll's id. The action's label (a
    weapon, a trap) follows unless it only repeats the ability or skill. A public roll names only a player character: a
    creature may be out of the party's sight, behind a wall or unidentified, and players never learn its name from a roll."""
    fr = lang == 'fr'
    test = roll.get('test') or action.get('kind')
    skill = SKILL_NAMES.get(str(roll.get('skill') or action.get('skill') or '').removeprefix('skill/'))
    ability = ABILITY_NAMES.get(str(roll.get('ability') or action.get('ability') or '')[:3])
    subject = (skill or ability or ('', ''))[0 if fr else 1]
    if test in ('saving_throw', 'ability_check') and subject:
        title = (('Sauvegarde ' if test == 'saving_throw' else 'Test ') + ('d’' if subject[0] in 'AEIOUÉH' else 'de ') + subject
                 if fr else f"{subject} {'saving throw' if test == 'saving_throw' else 'check'}")
    else:
        title = TEST_NAMES.get(test, ('', ''))[0 if fr else 1]
    label = action.get('label').strip() if isinstance(action.get('label'), str) else ''
    if label.lower() in (subject.lower(), title.lower()):
        label = ''
    token = next((t for t in tokens if t['id'] == roll.get('creature')), None)
    who = name_of(token, lang) if token and (visibility == 'gm' or token['source_ref'].startswith('characters:')) else ''
    return ' · '.join(part for part in (title, label, who) if part)[:200] or action['kind']


def creature_of(token, state, lang, sheet=None, monster=None, overrides=None, ground=0):
    """One contract creature per token; sheet data comes from rpg-characters, play data from the table. `ground`: the
    altitude of the ground under it (an altitude zone, HA-6)."""
    rules = token.get('rules') or {}
    creature = {}
    if sheet:
        creature.update(deepcopy(sheet['creature']))
    creature.update({'id': token['id'], 'name': name_of(token, lang),
        'kind': 'character' if token['source_ref'].startswith('characters:') else 'npc',
        'position': {'x': token['x'], 'y': token['y']}, 'size_cells': token.get('size', 1),
        'conditions': deepcopy(rules.get('conditions', []))})
    if token.get('altitude_m'):
        # HA-10: a creature above the ground flies (on an altitude zone, it stands on it): it falls when a condition
        # stops it, unless it hovers (rpg-rules decides).
        creature['position']['altitude_m'] = token['altitude_m']
        creature['flying'] = token['altitude_m'] > ground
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


def condition_meta(rules, instances, effects, pose):
    """Keep who posed each instance and who sees it (CDC États §9) when rpg-rules returns a new instance list.

    A new instance inherits from its parent (included state) or the instance it persisted from, adopts the
    entry of a vanished instance with the same condition and source (a manual record that rpg-rules keyed, a
    replaced duration), or takes the pose of the current action. Without a pose (round, clock, rest), it stays
    hidden: the GM reveals it. Nothing here depends on a game system."""
    from rpg_table.state import condition_key
    old = rules.get('condition_meta') or {}
    keys = [condition_key(c) for c in instances if isinstance(c, dict) and isinstance(c.get('id'), str)]
    persisted = {e.get('instance'): e.get('persisted_from') for e in effects
                 if e.get('brick') == 'effect.apply_condition' and e.get('persisted_from')}
    posed = {e.get('instance') for e in effects if e.get('brick') == 'effect.apply_condition'}
    orphans = [meta for key, meta in old.items() if key not in keys]
    meta = {}
    for condition, key in zip(instances, keys):
        inherited = old.get(condition.get('parent')) or meta.get(condition.get('parent')) or old.get(persisted.get(key))
        if key in old:
            entry = dict(old[key])
            if key in posed and pose and pose['visibility'] == 'known' and entry['visibility'] == 'hidden':
                entry['visibility'] = 'known'  # announced again: the GM's choice, never a re-hide
        elif inherited:
            entry = dict(inherited, condition=condition['id'], source=condition.get('source'))
        else:
            match = next((m for m in orphans if m['condition'] == condition['id'] and m.get('source') == condition.get('source')), None)
            if match is not None:
                orphans.remove(match)
                entry = dict(match)
            else:
                entry = dict(pose or {'visibility': 'hidden', 'posed_by': 'rules'}, condition=condition['id'],
                             source=condition.get('source'))
        meta[key] = entry
    rules['condition_meta'] = meta


def apply_response(state, data, sheets, pose=None):
    """Apply the bricks the table owns; return what goes to the sheets and what nobody applied.

    The response's `conditions` (full instance lists of each modified creature) are copied as is; `pose`
    describes who acts and who may see what it poses (`visibility`, `posed_by`, `round`, `clock`)."""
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
            rules = rules_of(tokens[creature])
            rules['conditions'] = deepcopy(instances)[:50]
            condition_meta(rules, rules['conditions'], [e for e in data.get('effects') or [] if isinstance(e, dict)
                                                         and e.get('creature') == creature], pose)
            applied.append({'brick': 'conditions', 'creature': creature})
    effects = list(data.get('effects') or [])
    cast = (data.get('referral') or {}).get('cast') or {}
    effects += [e for e in cast.get('effects', []) if isinstance(e, dict)]
    for effect in effects:
        brick, creature = effect.get('brick'), effect.get('creature')
        token = tokens.get(creature)
        if brick in ('effect.apply_condition', 'effect.remove_condition', 'effect.condition_immunity',
                     'outcome.d20_test', 'outcome.group_check', 'outcome.zone', 'spell.preview', 'spell.confirmation',
                     'spell.refusal', 'time.duration', 'time.estimate', 'effect.drop_held', 'effect.falls'):
            continue  # recorded in `conditions`, informative for the table and the GM, or resolved next (`falls`)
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
        elif brick == 'outcome.fall' and token and type(effect.get('fall_meters')) in (int, float):
            # HA-10: the creature lands; the damage and prone come in their own bricks.
            token['altitude_m'] = max(-10000, round((token.get('altitude_m') or 0) - effect['fall_meters'], 2)) or None
            applied.append({'brick': brick, 'creature': creature, 'fall_meters': effect['fall_meters']})
        elif brick == 'effect.breaks_concentration' and token:
            rules_of(token)['concentrating_on'] = None
            applied.append({'brick': brick, 'creature': creature})
        else:
            unapplied.append(effect)
    return to_sheets, applied, unapplied


class Secret:
    """Secret condition instances, each tied to its token: a key without source is the bare condition id, and the same
    key may be known on one creature and hidden on another (ET-11)."""

    def __init__(self, pairs, tokens):
        self.pairs, self.tokens, self.keys = set(pairs), set(tokens), {key for _, key in pairs}

    def __bool__(self):
        return bool(self.pairs)

    def has(self, creature, key):
        """Whether `key` on `creature` is secret; with no known creature, any secret instance of that key is."""
        if not isinstance(key, str):
            return False
        return (creature, key) in self.pairs if creature in self.tokens else key in self.keys

    def named_in(self, text):
        """A rules path such as `referral.missing` (`context.creatures[<token>].conditions[<instance>]…`)."""
        return any(f'creatures[{creature}].conditions[{key}]' in text for creature, key in self.pairs)

    def roll(self, roll):
        """A roll whose id names a secret instance (repeat save `repeat_save:<creature>:<instance>`) stays with the GM."""
        rid = str(roll.get('id') or '')
        return any(f'{creature}:{key}' in rid for creature, key in self.pairs)


def secrets(*states):
    """Secret instances, and the condition ids only secret instances carry, over the given states.

    An instance is secret when hidden, or when its token is GM-only: players never learn what an unseen token carries."""
    from rpg_table.state import condition_key, hidden_instances
    pairs, tokens, hidden_ids, shown_ids = set(), set(), set(), set()
    for state in states:
        for token in state['tokens']:
            tokens.add(token['id'])
            secret = hidden_instances(token)
            if token.get('visibility') != 'public':
                secret |= {condition_key(c) for c in (token.get('rules') or {}).get('conditions', [])}
            pairs |= {(token['id'], key) for key in secret}
            for condition in (token.get('rules') or {}).get('conditions', []):
                (hidden_ids if condition_key(condition) in secret else shown_ids).add(condition.get('id'))
    return Secret(pairs, tokens), hidden_ids - shown_ids


def hidden_conditions(*states):
    """(token, condition id) of each secret instance over the given states: what players must not see posed or ended.

    Combat events name a condition by id, not by instance; the same id may be known elsewhere (ET-11)."""
    from rpg_table.state import condition_key, hidden_instances
    pairs = set()
    for state in states:
        for token in state['tokens']:
            secret = hidden_instances(token)
            for condition in (token.get('rules') or {}).get('conditions', []):
                if token.get('visibility') != 'public' or condition_key(condition) in secret:
                    pairs.add((token['id'], condition.get('id')))
    return pairs


def descendants(conditions, keys):
    """The given instance keys and every condition they include, at any depth (a rules definition may nest them)."""
    from rpg_table.state import condition_key
    keys = set(keys)
    while True:
        more = {condition_key(c) for c in conditions if c.get('parent') in keys} - keys
        if not more:
            return keys
        keys |= more


def lasting(record, hour):
    """A duration of an hour or more (ET-9), measured in the rules' own hour; the GM ends it, not the clock.

    When rpg-rules does not give its hour, every timed expiry is kept for the GM: none ends without them (§7)."""
    at, until = (record or {}).get('applied_at'), (record or {}).get('expires_at')
    if type(at) is not int or type(until) is not int:
        return False
    return until - at >= hour if type(hour) is int and hour > 0 else True


def keep_lasting(state, before, data, hour):
    """Put back the instances of an hour or more that `expire_conditions` removed, with what they include.

    Each is flagged `due` once in its meta; return the newly due ones (for the GM's notification) and the kept
    (creature, instance) pairs. An included condition that persisted alone from a kept instance is dropped again."""
    from rpg_table.state import condition_key
    removed = [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
    due, kept = [], set()
    for token in state['tokens']:
        old = before.get(token['id']) or {}
        records = {condition_key(c): c for c in old.get('conditions', [])}
        long = {e.get('instance') for e in removed if e.get('creature') == token['id'] and e.get('reason') == 'expired'
                and lasting(records.get(e.get('instance')), hour)}
        if not long:
            continue
        keys = descendants(old['conditions'], long)
        persisted = {e.get('instance') for e in data.get('effects', []) if e.get('brick') == 'effect.apply_condition'
                     and e.get('creature') == token['id'] and e.get('persisted_from') in keys}
        rules = token['rules']
        current = [c for c in rules['conditions'] if condition_key(c) not in keys | persisted]
        rules['conditions'] = current + [deepcopy(c) for c in old['conditions'] if condition_key(c) in keys]
        meta = {k: v for k, v in (rules.get('condition_meta') or {}).items() if k not in persisted}
        meta.update({k: deepcopy(v) for k, v in (old.get('condition_meta') or {}).items() if k in keys})
        for key in sorted(long):
            if key in meta and meta[key].get('due') is None:
                meta[key]['due'] = state['clock']['seconds']
                due.append({'creature': token['id'], 'condition': records[key]['id'], 'instance': key,
                            'expires_at': records[key]['expires_at'], 'hidden': secret_due(token, meta[key])})
        rules['condition_meta'] = meta
        kept |= {(token['id'], key) for key in keys}
    return due, kept


def secret_due(token, meta):
    """A due condition the players must not hear of: hidden itself, or on a token they do not see (GM-only)."""
    return meta.get('visibility') == 'hidden' or token.get('visibility') != 'public'


def redact(data, keys, ids):
    """A player's copy of a rules answer: no hidden instance, and a hidden condition named only as `hidden`.

    The mechanical result stays (the player rolls with disadvantage), its hidden cause does not (ET-11)."""
    if not keys and not ids:
        return data
    from rpg_table.state import condition_key

    def secret(item, key):
        if not isinstance(item, dict):
            return False
        # The creature of an effect or a roll; for a list of records (`conditions[<token>]`), the token it is under.
        owner = item.get('creature') if isinstance(item.get('creature'), str) else key
        return (keys.has(owner, item.get('instance')) or keys.has(owner, item.get('parent'))
            or isinstance(item.get('id'), str) and 'instance' in item and keys.has(owner, condition_key(item))
            or item.get('brick', '').endswith('_condition') and item.get('condition') in ids and 'instance' not in item
            or isinstance(item.get('code'), str) and item.get('condition') in ids
            or item.get('ref') in ids)

    def walk(value, key=None):
        if isinstance(value, dict):
            return {('hidden' if k in ids else k): walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value if not secret(v, key)]
        if isinstance(value, str) and value in ids and (key in ('from', 'cause', 'condition', 'conditions', 'ref', 'source', 'rules') or (key or '').endswith('_sources')):
            return 'hidden'
        if isinstance(value, str) and keys.named_in(value):
            return 'hidden'  # a path such as `referral.missing` names the condition
        return value
    return walk(data)


NOTICE_TEXT = {
    'fr': {'advantage': 'Avantage appliqué', 'disadvantage': 'Désavantage appliqué', 'cancelled': 'Avantage et désavantage s’annulent',
           'auto_fail': 'Échec automatique', 'modifier': 'Modificateur {value:+d}', 'critical': 'Coup critique',
           'reroll': 'relance ton dé et saisis le second résultat', 'more': 'lance {count} dés et saisis chaque résultat',
           'kept': 'dés {dice} : {kept} gardé', 'highest': 'le plus haut', 'lowest': 'le plus bas', 'hidden': 'état caché', 'and': ' et ', 'colon': ' : ', 'join': ' ; '},
    'en': {'advantage': 'Advantage applied', 'disadvantage': 'Disadvantage applied', 'cancelled': 'Advantage and disadvantage cancel out',
           'auto_fail': 'Automatic failure', 'modifier': 'Modifier {value:+d}', 'critical': 'Critical hit',
           'reroll': 'roll your die again and enter the second result', 'more': 'roll {count} dice and enter each result',
           'kept': 'dice {dice}: kept {kept}', 'highest': 'the highest', 'lowest': 'the lowest', 'hidden': 'hidden condition', 'and': ' and ', 'colon': ': ', 'join': '; '},
}


def notices(trace, data, names, lang, manual):
    """What the rules changed on each d20 roll, said to the table (ET-4): mode and its causes, automatic failure,
    condition modifiers, critical hit, the die kept; with real dice, the extra die to roll (ET-5).

    Causes are those rpg-rules returned; `names` (the rules' condition catalog) gives their localized name, so
    nothing here knows a condition (ET-0). A redacted cause (`hidden`) is said as a hidden condition."""
    text = NOTICE_TEXT.get(lang, NOTICE_TEXT['en'])
    specs = {}
    for spec in trace.get('specs') or []:
        if isinstance(spec.get('id'), str):
            specs[spec['id']] = spec
    outcomes = {e.get('roll_id'): e for e in data.get('effects') or [] if isinstance(e, dict) and e.get('brick') == 'outcome.d20_test'}
    for rid, outcome in outcomes.items():
        # Real dice sent at once: no roll was asked for, the outcome itself names its causes (rpg-rules contract).
        if isinstance(rid, str):
            known = {k: outcome[k] for k in ('creature', 'mode', 'advantage_sources', 'disadvantage_sources', 'modifier_breakdown',
                                             'automatic', 'automatic_sources') if outcome.get(k) is not None}
            dice = {'count': max(len(outcome.get('dice') or []), 1), 'keep': outcome.get('keep')}
            specs[rid] = {'id': rid, **known, 'dice': dice} | specs.get(rid, {})
    pending = {r.get('id') for r in data.get('rolls') or [] if isinstance(r, dict)} if data.get('outcome') == 'roll_required' else set()
    rerolls = {r['id']: r for r in trace.get('reroll') or []}

    def label(source):
        return text['hidden'] if source == 'hidden' else str(names.get(source) or source)

    items = []
    for rid, spec in specs.items():
        found = []
        if spec.get('automatic'):
            found.append(('auto_fail', spec.get('automatic_sources') or [], None))
        else:
            advantage, disadvantage = spec.get('advantage_sources') or [], spec.get('disadvantage_sources') or []
            if spec.get('mode') in ('advantage', 'disadvantage'):
                found.append((spec['mode'], advantage if spec['mode'] == 'advantage' else disadvantage, None))
            elif advantage and disadvantage:
                found.append(('cancelled', advantage + disadvantage, None))
        for part in spec.get('modifier_breakdown') or []:
            if isinstance(part, dict) and (part.get('source') in names or part.get('source') == 'hidden') and type(part.get('value')) is int:
                found.append(('modifier', [part['source']], part['value']))
        outcome = outcomes.get(rid) or {}
        if outcome.get('critical') and outcome.get('critical_sources'):
            found.append(('critical', outcome['critical_sources'], None))
        dice = spec.get('dice') or {}
        count = dice.get('count') if type(dice.get('count')) is int else 1
        ask = manual and (rid in pending or rid in rerolls) and count > 1 and not spec.get('automatic')
        kept = None
        if outcome.get('kept') is not None and len(outcome.get('dice') or []) > 1 and dice.get('keep') in ('highest', 'lowest'):
            kept = text['kept'].format(dice=text['and'].join(str(d) for d in outcome['dice']), kept=outcome['kept']) \
                + ' (' + text[dice['keep']] + ')'
        if not found and not ask and not kept:
            continue
        parts = [text[kind].format(value=value) + (text['colon'] + ', '.join(label(s) for s in sources) if sources else '')
                 for kind, sources, value in found]
        if ask:
            parts.append(text['reroll'] if count == 2 else text['more'].format(count=count))
        if kept:
            parts.append(kept)
        message = text['join'].join(parts)
        items.append({'roll': rid, 'creature': spec.get('creature'), 'mode': spec.get('mode'),
                      'effects': [{'kind': kind, 'sources': list(sources), **({'value': value} if value is not None else {})}
                                  for kind, sources, value in found],
                      'dice': {'count': count, 'keep': dice.get('keep')}, 'reroll': bool(ask),
                      **({'entered': rerolls[rid]['entered']} if rid in rerolls else {}),
                      **({'kept': outcome['kept']} if outcome.get('kept') is not None else {}),
                      'message': message[:500]})
    return items


def effective_speed(base, effects):
    """Walking speed under the conditions' `effect.speed` bricks (vocabulary: `set`, `delta`, `per_level`), ET-6.

    Deltas add to the base, then the lowest `set` caps it; the bricks and their values come from rpg-rules."""
    sets, delta = [], 0
    for effect in effects:
        if not isinstance(effect, dict) or effect.get('brick') != 'effect.speed':
            continue
        if type(effect.get('set')) in (int, float):
            sets.append(effect['set'])
        if type(effect.get('delta')) in (int, float):
            level = effect.get('level') if type(effect.get('level')) is int and effect.get('per_level') else 1
            delta += effect['delta'] * level
    return float(min([max(0, base + delta), *sets]))


def unseen(result, visible):
    """A player's copy without the creatures they cannot see (a rules answer computed on every token)."""
    result = deepcopy(result)
    data = result.get('rules') or {}
    if isinstance(data.get('conditions'), dict):
        data['conditions'] = {k: v for k, v in data['conditions'].items() if k in visible}
    for holder, key in ((data, 'effects'), (data, 'notes'), (result, 'applied'), (result, 'unapplied')):
        if isinstance(holder.get(key), list):
            holder[key] = [e for e in holder[key] if not isinstance(e, dict) or e.get('creature') in (None, *visible)]
    return result


def fallers(data, state):
    """HA-10: the creatures a response makes fall (`effect.falls`), each with whether players do not see it."""
    from rpg_table.state import project_state
    shown = {t['id'] for t in project_state(state, 'player')['tokens']}
    tokens = {t['id'] for t in state['tokens']}
    found = [e['creature'] for e in data.get('effects') or [] if isinstance(e, dict) and e.get('brick') == 'effect.falls'
             and e.get('creature') in tokens]
    return [(creature, creature not in shown) for creature in dict.fromkeys(found)][:20]


def required_dice(rolls):
    """Expression for the table's own dice, from the contract's dice description, with the bonus rpg-rules adds to them
    (YVE-542): the roll every screen and the journal show has the total of the resolution, not the bare die."""
    signed = lambda value: f'{value:+d}' if value else ''
    expressions = []
    for roll in rolls:
        dice = roll.get('dice') or {}
        count, faces, keep = dice.get('count'), dice.get('faces'), dice.get('keep')
        if keep in ROLL_EXPRESSIONS and faces == 20:
            modifier = roll.get('modifier')
            expressions.append(ROLL_EXPRESSIONS[keep].format(signed(modifier) if type(modifier) is int else ''))
        elif keep == 'sum' and type(count) is int and type(faces) is int and 1 <= count <= 100 and 2 <= faces <= 1000:
            bonus = sum(value for value in (roll.get('bonus'), roll.get('critical_bonus')) if type(value) is int)
            expressions.append(f'{count}d{faces}{signed(bonus)}')
        else:
            return None
    return expressions


class Resolver:
    """Rooms-level authority for resolutions, referrals and the game clock."""

    def __init__(self, rooms, gateway):
        self.rooms, self.gateway = rooms, gateway
        self.effects = set()
        self.last_fx = {}  # session id -> its last plan and how to filter it, for the GM's replay (lot 5, EV-7)

    @property
    def store(self):
        return self.rooms.store

    def play(self, room, context, data, public_data, shown, *, hidden, hidden_rolls, gm_only, resolution, rid, session_id,
             enabled=True):
        """Combat visual effects of a resolved action (CDC Effets visuels, lot 2), after its resolution (EV-6).

        In the background: the codex association never delays nor blocks the turn (§7). Effects cut by the GM for the
        session (lot 5, EV-7) are not even planned."""
        if not enabled or data.get('outcome') != 'effects' or not isinstance(data.get('events'), list) or not data['events']:
            return None
        task = asyncio.get_running_loop().create_task(self.effects_of(room, context, data, public_data, shown,
            hidden=hidden, hidden_rolls=hidden_rolls, gm_only=gm_only, resolution=resolution, rid=rid, session_id=session_id))
        self.effects.add(task)
        task.add_done_callback(self.effects.discard)
        return task

    async def effects_of(self, room, context, data, public_data, shown, *, hidden, hidden_rolls, gm_only, resolution, rid,
                         session_id):
        from rpg_table.logging_utils import log_event
        from rpg_table import visual_effects as fx
        try:
            items, associations = fx.elements(data['events']), {}
            lookup = getattr(self.rooms.sources, 'visual_effects', None)
            if items and lookup is not None:
                try:
                    found = await asyncio.wait_for(lookup(context, items, rid), timeout=2)
                    associations = {fx.element_key(e): a for e, a in zip(items, found) if isinstance(a, dict)}
                except Exception:  # noqa: BLE001 - codex down or slow: each event keeps its generic effect
                    log_event('fx.codex_unavailable', 'Visual effects without codex association', 'WARNING', request_id=rid)
            cues = fx.plan(data['events'], associations)
            if not cues:
                return
            last = {'resolution': resolution, 'cues': cues, 'public': fx.plan(public_data.get('events'), associations),
                    'hidden': hidden, 'hidden_rolls': hidden_rolls, 'gm_only': gm_only}
            # Cut by the GM while the codex answered: nothing is sent, the replay keeps it.
            self.last_fx[session_id] = last
            if self.store.snapshot(session_id, context['campaign_ref'], role='gm')['effects']['enabled']:
                await self.rooms.broadcast(room, self.fx_event(last, shown))
        except Exception:  # noqa: BLE001 - an effect in error is skipped, never the turn (§7)
            log_event('fx.failed', 'Visual effects skipped', 'WARNING', request_id=rid)

    @staticmethod
    def fx_event(last, shown, **extra):
        """`fx.played`: ephemeral (never replayed on reconnection), its own id lets each screen play it once."""
        from rpg_table import visual_effects as fx
        players = fx.public(last['public'], shown, hidden=last['hidden'], hidden_rolls=last['hidden_rolls'])
        return {'v': 1, 'type': 'fx.played', 'event_id': str(uuid4()), 'visibility': 'gm' if last['gm_only'] else 'public',
                'payload': {'resolution_id': last['resolution'], 'cues': players, **extra},
                'gm_payload': {'resolution_id': last['resolution'], 'cues': last['cues'], **extra}}

    async def replay(self, actor, session_id, rid):
        """The GM plays the session's last effect again (lot 5, EV-7). The players' plan is filtered again on what they
        see now (a creature hidden since is no longer named); each screen's vision applies again on delivery."""
        from rpg_table.auth import scope
        from rpg_table.realtime import Room
        from rpg_table.state import project_state
        if actor.get('token_use') == 'service':
            raise TableError(403)  # the AI GM commands no visual effect (EV-5)
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
        scope(actor, 'write')
        self.store.assert_running(session_id)
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        if not current['effects']['enabled']:
            raise TableError(409)
        last = self.last_fx.get(session_id)
        if last is None:
            raise TableError(404)
        event = self.fx_event(last, {t['id'] for t in project_state(current, 'player')['tokens']}, replay=True)
        await self.rooms.broadcast(self.rooms.rooms.setdefault(session_id, Room()), event)
        return {'event_id': event['event_id']}

    async def npc_profiles(self, refs, context, rid, lang):
        """Codex stat block of each NPC, read once per NPC, all at the same time; a slow codex never holds a resolution
        (`last_known.py`). None: narrative NPC or nothing known, rpg-rules decides."""
        async def load(ref):
            npc = await self.rooms.sources.npc(ref, context, rid, lang=lang)
            return {'data': {'stat_block': (npc.get('data') or {}).get('stat_block')}}  # all the resolution needs

        async def one(ref):
            key = ('npc', context['campaign_ref'], context.get('universe_ref'), ref, lang)
            try:
                return await self.rooms.codex_reads.read(key, lambda: load(ref), rid)
            except (TableError, AttributeError):
                return None
        refs = list(dict.fromkeys(refs))
        return dict(zip(refs, await asyncio.gather(*(one(ref) for ref in refs))))

    async def context(self, state, context, rid, lang, *, visible=None):
        """Build the contract context from the table state; sheets and stat blocks are read live."""
        tokens = [t for t in state['tokens'] if visible is None or t['id'] in visible]
        creatures, sheets = [], {}
        profiles = await self.npc_profiles([t['source_ref'] for t in tokens if not t['source_ref'].startswith('characters:')],
                                           context, rid, lang)
        for token in tokens:
            sheet = monster = overrides = None
            if token['source_ref'].startswith('characters:'):
                sheet = await self.gateway.sheet(token['source_ref'], rid)
                if sheet:
                    sheets[token['source_ref']] = sheet
            else:
                slug, overrides = stat_block_ref(profiles[token['source_ref']])
                if slug:
                    monster = await self.gateway.monster(context['edition_id'], slug, rid)
            ground = self.store.ground(context['campaign_ref'], state, token['x'], token['y'], token.get('size', 1))
            creatures.append(creature_of(token, state, lang, sheet, monster, overrides, ground))
        self.lit(state, context, tokens, creatures)
        return context_of(state, creatures, lang), sheets

    def lit(self, state, context, tokens, creatures):
        """MV-18: on a lit map, the light of each creature's cells (the best of its footprint) and its darkvision
        (the GM's correction first) go to the rules engine, which applies their effects. Never blocks a resolution."""
        from rpg_table.vision import LEVELS
        try:
            index = self.store.walls_index(context['campaign_ref'], state)
            levels, _ = self.store.lighting_of(context['campaign_ref'], state, index) if index is not None else (None, None)
        except Exception:
            return
        if levels is None:
            return
        for token, creature in zip(tokens, creatures):
            size = token.get('size', 1)
            creature['light'] = LEVELS[int(levels[token['y']:token['y'] + size, token['x']:token['x'] + size].max())]
            darkvision = (token.get('senses') or {}).get('darkvision_ft')
            if darkvision is not None:
                creature['darkvision_ft'] = darkvision

    async def senses(self, token, context, rid):
        """MV-15, MV-23: darkvision and passive Perception of a creature, read from its sheet (rpg-characters) or the
        darkvision of its stat block (rpg-rules); None when nothing is known. Never raises."""
        values = {}
        if token['source_ref'].startswith('characters:'):
            creature = ((await self.gateway.sheet(token['source_ref'], rid)) or {}).get('creature') or {}
            values = {key: creature[key] for key in ('darkvision_ft', 'passive_perception') if type(creature.get(key)) is int}
        else:
            try:
                npc = await self.rooms.sources.npc(token['source_ref'], context, rid)
            except (TableError, AttributeError):
                npc = None
            slug, _ = stat_block_ref(npc)
            if slug:
                darkvision = (await self.gateway.darkvision(context['edition_id'], rid)).get(slug)
                if darkvision:
                    values['darkvision_ft'] = darkvision
        return values or None

    async def door_check(self, state, context, token, door, command, actor, session_id, rid):
        """MV-21: pick or force a locked door: an ability check resolved by rpg-rules with the door's difficulty, never
        sent to players. The table rolls the die in the open (its total, never the difficulty). Returns (success or
        None when the GM decides, the roll seen by the player, the roll events)."""
        from types import SimpleNamespace
        from rpg_table.doors import DEFAULT_DC, METHODS
        ability, skill = METHODS[command.method]
        rules_context, _ = await self.context(state, context, rid, 'en', visible={token['id']})
        action = {'kind': 'ability_check', 'ability': ability, 'skill': skill, 'dc': door.get('dc') or DEFAULT_DC,
                  'rollers': [token['id']], 'label': {'pick': 'Pick a lock', 'force': 'Force a door'}[command.method]}
        run = SimpleNamespace(dice='server', lang='en', visibility='public', operation_id=command.operation_id)
        data, _, events, rolls = await self.run(state, context, {'contract_version': '1', 'context': rules_context,
                                                                 'action': action, 'rolls': []}, run, actor, session_id, rid)
        test = next((e for e in data.get('effects') or [] if isinstance(e, dict) and e.get('brick') == 'outcome.d20_test'), {})
        success = test.get('success') if isinstance(test.get('success'), bool) else None
        roll = {'dice': rolls[0]['dice'], 'total': test.get('total')} if rolls else None
        return success, roll, events

    async def run(self, state, context, request, command, actor, session_id, rid, *, step_prefix='', visibility_of=None, trace=None):
        """Round trips with rpg-rules (RM-5); the table rolls each required die itself in server mode.

        `trace` collects every roll rpg-rules asked for (`specs`, with its mode and their sources) and, with real
        dice, the rolls that need one more die than the player entered (`reroll`, ET-5)."""
        events, server_rolls = [], []
        trace = {} if trace is None else trace
        trace.setdefault('specs', []), trace.setdefault('reroll', [])
        edition = context['edition_id']
        data = await self.gateway.resolve(edition, request, command.lang, rid)
        if command.dice == 'manual' and request.get('rolls') and (data.get('referral') or {}).get('reason') == 'invalid_request':
            data = await self.short_dice(edition, request, command.lang, rid, trace) or data
        for step in range(MAX_STEPS):
            if data['outcome'] == 'roll_required':
                trace['specs'] += [r for r in data.get('rolls') or [] if isinstance(r, dict)]
            if data['outcome'] != 'roll_required' or command.dice != 'server':
                break
            expressions = required_dice(data.get('rolls') or [])
            if expressions is None:
                data = fallback('dice_not_supported', request['action'])
                break
            from rpg_table.dice import RollCommand
            entered = []
            for roll, expression in zip(data['rolls'], expressions):
                visibility = visibility_of(roll) if visibility_of else command.visibility
                receipt = RollCommand(operation_id=uuid5(command.operation_id, f'{step_prefix}{step}:{roll["id"]}'),
                    expression=expression, visibility=visibility,
                    reason=roll_reason(request['action'], roll, state['tokens'], command.lang, visibility), lang=command.lang)
                # A replay (a fall finished after the rules came back) takes the roll already made for this step.
                event, created = self.store.roll(session_id, context['campaign_ref'], actor['sub'], receipt, internal=True)
                if created:
                    events.append(event)
                entered.append({'id': roll['id'], 'dice': event['payload']['dice']})
                server_rolls.append({'id': roll['id'], 'roll_id': event['payload']['roll_id'], 'dice': event['payload']['dice']})
            request = dict(request, rolls=list(request.get('rolls', [])) + entered)
            data = await self.gateway.resolve(edition, request, command.lang, rid)
        return data, request, events, server_rolls

    def typed_rolls(self, session_id, context, actor, command, data, visibility_of, tokens):
        """Real dice (JU-16, JU-17): a d20 test that rpg-rules settled with the dice the player typed leaves a roll of the
        table, as the table's own dice do: it reaches the TV and the journal (source `manual`) and can be corrected (JU-15).
        An unreadable roll never blocks the resolution: rpg-rules stays the authority."""
        from rpg_table.dice import RollCommand
        events = []
        for effect in data.get('effects') or []:
            if not isinstance(effect, dict) or effect.get('brick') != 'outcome.d20_test':
                continue
            dice, modifier, roll_id = effect.get('dice'), effect.get('modifier'), effect.get('roll_id')
            if not (isinstance(dice, list) and dice and all(type(d) is int for d in dice) and type(modifier) is int and isinstance(roll_id, str)):
                continue
            mode = {'advantage': ' adv', 'disadvantage': ' dis'}.get(effect.get('mode'), '') if len(dice) == 2 else ''
            roll = {'id': roll_id, 'creature': effect.get('creature'), 'test': roll_id.split(':')[0]}
            visibility = visibility_of(roll)
            receipt = RollCommand(operation_id=uuid5(command.operation_id, 'typed:' + roll_id),
                expression='1d20' + (f'{modifier:+d}' if modifier else '') + mode, visibility=visibility,
                reason=roll_reason(command.action, roll, tokens, command.lang, visibility), lang=command.lang, entered=dice)
            try:
                event, created = self.store.roll(session_id, context['campaign_ref'], actor['sub'], receipt, internal=True)
            except (TableError, ValueError):
                continue
            if created:
                events.append(event)
        return events

    async def short_dice(self, edition, request, lang, rid, trace):
        """Real dice refused: replay the round trips with the player's dice to find a roll that needs more dice than
        entered (advantage, disadvantage: ET-5). Its answer asks for the missing dice; None if that is not the cause."""
        entered = [r for r in request['rolls'] if isinstance(r, dict)]
        by_id, given = {r.get('id'): r for r in entered}, []
        for _ in range(MAX_STEPS):
            data = await self.gateway.resolve(edition, dict(request, rolls=given), lang, rid)
            if data['outcome'] != 'roll_required':
                return None
            short, more = [], False
            for spec in data.get('rolls') or []:
                roll, count = by_id.get(spec.get('id')), (spec.get('dice') or {}).get('count')
                if roll is None:
                    continue
                if isinstance(roll.get('dice'), list) and type(count) is int and len(roll['dice']) < count:
                    short.append({'id': spec['id'], 'entered': roll['dice'], 'count': count, 'keep': spec['dice'].get('keep')})
                elif roll not in given:
                    given.append(roll)
                    more = True
            if short:
                trace['reroll'] += short
                return data
            if not more:
                return None
        return None

    async def expire(self, state, context, command, actor, session_id, rid, lang, *, step_prefix, visibility_of=None):
        """`expire_conditions` at the state's clock (RM-23). Rounds and minutes end on their own (ET-7); a duration of
        an hour or more stays and is reported as due: the GM decides (ET-9). Return the response, the removals and
        the newly due instances."""
        before = {t['id']: deepcopy(t.get('rules') or {}) for t in state['tokens']}
        rules_context, sheets = await self.context(state, context, rid, lang)
        data, _, _, _ = await self.run(state, context, {'context': rules_context, 'action': {'kind': 'expire_conditions'}},
                                       command, actor, session_id, rid, step_prefix=step_prefix, visibility_of=visibility_of)
        apply_response(state, data, sheets)
        removed = [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
        due, kept = [], set()
        if removed:
            hour = await self.gateway.seconds(context['edition_id'], 'hour', rid)
            due, kept = keep_lasting(state, before, data, hour)
        return data, [e for e in removed if (e.get('creature'), e.get('instance')) not in kept], due

    async def notify_due(self, room, due, clock):
        """GM-only notice of durations that ran out (ET-9): the human GM's screen and the AI GM's next turn."""
        if due:
            await self.rooms.broadcast(room, {'v': 1, 'type': 'conditions.due', 'visibility': 'gm',
                                              'payload': {'items': due, 'clock': clock}})

    def recorded(self, session_id, actor_sub, operation, command_hash):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.exec(select(RulesResolution).where(RulesResolution.session_id == session_id,
                RulesResolution.actor_sub == actor_sub, RulesResolution.operation_id == operation)).first()
            if row is None:
                return None
            if row.command_hash != command_hash:
                raise TableError(409)
            return deepcopy(row.result)

    def receipt(self, session_id, actor_sub, operation):
        with self.store.lock, Session(self.store.engine) as db:
            row = db.exec(select(RulesResolution).where(RulesResolution.session_id == session_id,
                RulesResolution.actor_sub == actor_sub, RulesResolution.operation_id == operation)).first()
            return None if row is None else deepcopy(row.result)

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

    def damage_of(self, session_id, command):
        """JU-10, JU-12: the damage of a hit the table recorded, once, against its target. The table, not the phone,
        tells rpg-rules the target and whether the hit was critical (the engine then doubles the dice, JU-14)."""
        action = deepcopy(command.action)
        if action['kind'] != 'damage' or 'check' in action or 'area' in action:
            raise TableError(422)
        with self.store.lock, Session(self.store.engine) as db:
            row = db.get(RulesResolution, command.attack.removeprefix('resolution/'))
            if row is None or row.session_id != session_id:
                raise TableError(404)
            later = db.exec(select(RulesResolution.result).where(RulesResolution.session_id == session_id,
                                                                 RulesResolution.created_at >= row.created_at)).all()
        test = next((e for e in (row.result.get('rules') or {}).get('effects') or [] if isinstance(e, dict)
                     and e.get('brick') == 'outcome.d20_test' and e.get('test') == 'attack_roll'), None)
        target = ((test or {}).get('target') or {}).get('creature')
        if test is None or row.result.get('dry_run') or test.get('creature') != action.get('user') or not isinstance(target, str):
            raise TableError(422)
        if action.get('targets') not in (None, [target]):
            raise TableError(422)
        if test.get('success') is not True or any(r.get('attack') == command.attack for r in later):
            raise TableError(409)  # a miss deals nothing; a hit deals its damage once
        return action | {'targets': [target], 'critical': bool(test.get('critical'))}

    async def resolve(self, actor, session_id, command, rid, *, whole=False):
        """`whole`: rpg-rules sees every creature even for a player (an event that ends conditions anywhere).

        A creature in flight that a condition stops (`effect.falls`, HA-10) falls right after: the `fall` action is
        resolved in its own operation (`uuid5(operation, 'fall:<token>')`) at the table's current version, its dice
        rolled by the table, so a replay finishes a fall left undone and never makes it fall twice. The fall of a
        creature players do not see stays the GM's (rolls, event, receipt)."""
        from rpg_table.logging_utils import log_event
        falls = []
        result = await self.resolve_once(actor, session_id, command, rid, whole=whole, falls=falls)
        done_falls = []
        for creature, hidden in falls:
            follow = RulesCommand(operation_id=uuid5(command.operation_id, 'fall:' + creature),
                                  expected_version=result['version'], visibility='gm' if hidden else command.visibility,
                                  lang=command.lang, action={'kind': 'fall', 'user': creature})
            try:
                done = await self.resolve_once(actor, session_id, follow, rid, system=True)
            except TableError as error:
                log_event('fall_failed', 'Fall not resolved', 'WARNING', status=error.status)
                continue
            result = dict(result, version=max(result['version'], done['version']))
            if not hidden or command.visibility == 'gm':
                done_falls.append({'creature': creature, 'resolution_id': done.get('resolution_id'), 'outcome': done['outcome'],
                                   'applied': done.get('applied', [])})
        return dict(result, falls=done_falls) if done_falls else result

    async def resolve_once(self, actor, session_id, command, rid, *, whole=False, system=False, falls=None):
        """`system`: an action the table resolves itself after another one (a fall), for any creature."""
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
            command_hash = digest(command.model_dump(mode='json', exclude={'expected_version'}))  # a replay is known at any version
            operation = str(command.operation_id)
            previous = self.recorded(session_id, actor['sub'], operation, command_hash)
            if previous is not None:
                if falls is not None and command.apply and previous.get('outcome') == 'effects':
                    # A fall cut short (rules unreachable, crash) is finished by the replay; a done one is not redone.
                    falls += fallers(previous.get('rules') or {}, self.store.snapshot(session_id, context['campaign_ref'], role='gm'))
                return previous
            self.store.assert_running(session_id)
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            if system:
                # A fall follows its cause at the version it finds (the fingerprint ignores the version).
                command = command.model_copy(update={'expected_version': current['version']})
            elif current['version'] != command.expected_version:
                raise TableError(409)
            owners = await rooms.hub.owners(context, session_id, rid)
            visible = None
            if not gm and not system:
                # A player resolves only an action of a character they own, with what players can see.
                # Posing a condition (ET-1): the character is the source of the condition.
                user = command.action.get('source' if command.action['kind'] == 'apply_condition' else 'user')
                mine = next((t for t in current['tokens'] if t['id'] == user), None)
                if (mine is None or mine['visibility'] != 'public' or not mine['source_ref'].startswith('characters:')
                        or owners.get(mine['source_ref']) != actor['sub']):
                    raise TableError(403)
                # On a map with walls, what this player's characters perceive (CDC Murs, portes, vision, lot 3).
                sight = self.store.vision_view(current, context['campaign_ref'], 'player', actor['sub'])
                visible = None if whole else {t['id'] for t in project_state(current, 'player', sight)['tokens']}
                if command.action['kind'] == 'damage' and not command.attack:
                    raise TableError(403)  # a player deals damage only after a hit of theirs (JU-10)
                if command.action['kind'] == 'apply_condition' and (command.visibility == 'gm'
                        or command.action.get('level') is not None or command.action.get('end_triggers')):
                    raise TableError(403)  # a player's condition is known; level and duration are the GM's call
            action = self.damage_of(session_id, command) if command.attack else deepcopy(command.action)
            state = {k: v for k, v in current.items() if k in State.model_fields}
            rules_context, sheets = await self.context(state, context, rid, command.lang, visible=visible)
            request = {'contract_version': '1', 'context': rules_context, 'action': action,
                       'rolls': deepcopy(command.rolls)}
            faller = next((t for t in state['tokens'] if t['id'] == request['action'].get('user')), None)
            if request['action'].get('kind') == 'fall' and faller and 'landing_altitude_m' not in request['action']:
                # HA-6, HA-10: a creature lands on the ground under it, an altitude zone or the map (never above itself).
                ground = self.store.ground(context['campaign_ref'], state, faller['x'], faller['y'], faller.get('size', 1))
                request['action']['landing_altitude_m'] = min(ground, faller.get('altitude_m') or 0)
            if command.catalog_version:
                request['catalog_version'] = command.catalog_version
            ranges = getattr(rooms, 'ranges', None)
            exception = None if ranges is None else await ranges.guard(command, request, rules_context, context, state,
                                                                        session_id, actor, gm, rid)
            hidden = {t['id'] for t in state['tokens'] if t['visibility'] == 'gm'}
            secret_keys, _ = secrets(current)
            trace = {}
            visibility_of = (lambda roll: 'gm' if command.visibility == 'gm' or roll.get('creature') in hidden
                             or secret_keys.roll(roll) else 'public')
            data, request, roll_events, server_rolls = await self.run(state, context, request, command, actor, session_id, rid,
                visibility_of=visibility_of, trace=trace)
            if command.dice == 'manual':
                roll_events += self.typed_rolls(session_id, context, actor, command, data, visibility_of, state['tokens'])
            if system and (data.get('referral') or {}).get('reason') == 'rules_unavailable':
                # Not recorded: the next replay of its cause tries the fall again (its dice keep their operation ids).
                # Any other referral goes to the GM's queue, as for any resolution.
                raise TableError(503)
            names = {}
            if trace['specs'] or any(isinstance(e, dict) and e.get('brick') == 'outcome.d20_test' for e in data.get('effects') or []):
                catalog = await self.gateway.conditions(context['edition_id'], command.lang, rid)
                names = {c['id']: c['name'] for c in (catalog or {}).get('conditions', [])}
            manual = command.dice == 'manual'
            result = {'outcome': data['outcome'], 'rules': data, 'server_rolls': server_rolls, 'applied': [], 'unapplied': [],
                      'sheets': {}, 'version': current['version'], 'notices': notices(trace, data, names, command.lang, manual)}
            if trace['reroll']:
                result['reroll'] = trace['reroll']
            state_event = None
            if command.apply and data['outcome'] in ('effects', 'gm_referral'):
                candidate = deepcopy(state)
                # Posed by a player or announced by the GM: known; resolved by the GM in secret: hidden (ET-10, ET-11).
                combat = state.get('combat')
                pose = {'visibility': 'known' if not gm or command.visibility == 'public' else 'hidden',
                        'posed_by': 'gm' if gm else 'player', 'round': combat['round'] if combat else None,
                        'clock': state['clock']['seconds']}
                to_sheets, applied, unapplied = apply_response(candidate, data, sheets, pose)
                event = command.action.get('event') if command.action['kind'] == 'condition_event' else None
                if isinstance(event, dict) and event.get('type') == 'concentration_ended':
                    # The caster no longer concentrates; rpg-rules ended what depended on it (`conditions`).
                    caster = next((t for t in candidate['tokens'] if t['id'] == event.get('creature')), None)
                    if caster and (caster.get('rules') or {}).get('concentrating_on'):
                        caster['rules']['concentrating_on'] = None
                        applied.append({'brick': 'concentration_ended', 'creature': caster['id']})
                result.update(applied=applied, unapplied=unapplied)
                if falls is not None:
                    falls += fallers(data, current)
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
                                    'applied': applied[:50], **({'hidden': True} if gm and command.visibility == 'gm' else {})})
                    except Exception as error:
                        if isinstance(error, TableError):
                            raise
                        raise TableError(422) from None
                    result['version'] = state_event['payload']['version']
            if not gm:
                after = self.store.snapshot(session_id, context['campaign_ref'], role='gm') if state_event else current
                keys, ids = secrets(current, after)
                asked = command.action.get('condition')
                # What the player sent is theirs: hiding it would tell them the target carries it in secret.
                result = redact(result | {'notices': []}, keys, ids - {asked, 'condition/' + str(asked)})
                # La défense de la cible ne part jamais vers un joueur : touché ou raté seulement (JU-9) ; les PV d'une
                # créature restent au MJ, comme dans l'état (JU-10).
                result = hide_creature_hit_points(hide_defense(result), current)
                result['notices'] = notices(redact(trace, keys, ids - {asked, 'condition/' + str(asked)}), result['rules'],
                                            names, command.lang, manual)
                if whole:
                    sight = self.store.vision_view(current, context['campaign_ref'], 'player', actor['sub'])
                    result = unseen(result, {t['id'] for t in project_state(current, 'player', sight)['tokens']})
            if command.attack and command.apply and data['outcome'] == 'effects':
                result['attack'] = command.attack  # its damage is done: once per hit
            if not command.apply:
                result['dry_run'] = True  # a look ahead: never a hit that deals damage
            result, referral = self.record(session_id, actor['sub'], operation, command_hash, result, data, command.action,
                                           queue=command.apply)
            if exception and data['outcome'] != 'roll_required':
                await ranges.use(exception, room)  # l'exception de portée a servi à ce jet (MD-13)
            for event in roll_events:
                await rooms.broadcast(room, event)
            if state_event is not None:
                await rooms.broadcast(room, state_event)
                await self.zones_sweep(session_id, context['campaign_ref'])
            shown = {t['id'] for t in project_state(current, 'player')['tokens']}
            payload = {'resolution_id': result['resolution_id'], 'outcome': data['outcome'], 'action': data.get('action'),
                       'applied': result['applied'], 'actor_sub': actor['sub'], 'notices': result['notices']}
            # Players and the TV never learn that a GM-only token was hit (not even its opaque id), nor a hidden cause (ET-4, ET-11).
            after = self.store.snapshot(session_id, context['campaign_ref'], role='gm') if state_event else current
            keys, ids = secrets(current, after)
            public = [n for n in notices(redact(trace, keys, ids), redact(data, keys, ids), names, command.lang, manual) if n.get('creature') in (None, *shown)]
            await rooms.broadcast(room, {'v': 1, 'type': 'rules.resolved', 'visibility': 'gm' if command.visibility == 'gm' else 'public',
                'payload': payload | {'applied': [a for a in result['applied'] if a.get('creature') in (None, *shown)], 'notices': public},
                'gm_payload': payload | {'notices': notices(trace, data, names, command.lang, manual)}})
            if referral:
                await rooms.broadcast(room, {'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': referral})
            if command.apply:
                self.play(room, context, data, redact(data, keys, ids), shown, gm_only=command.visibility == 'gm',
                          hidden=hidden_conditions(current, after), hidden_rolls=any(e['payload'].get('visibility') == 'gm' for e in roll_events),
                          resolution=result['resolution_id'], rid=rid, session_id=session_id,
                          enabled=(after.get('effects') or {}).get('enabled', True))
            return result

    async def condition_catalog(self, actor, session_id, lang, rid):
        """The rules system's conditions for the picker and the token detail (ET-0, ET-13); public rules text."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        catalog = await self.gateway.conditions(context['edition_id'], lang, rid)
        round_seconds = await self.gateway.seconds(context['edition_id'], 'round', rid)
        if catalog is None:
            return {'available': False, 'conditions': [], 'abilities': [], 'catalog': None, 'round_seconds': round_seconds}
        return {'available': True, **catalog, 'round_seconds': round_seconds}

    async def module(self, actor, session_id, lang, rid):
        """The campaign's rules module (SR-3): action economy, rests, dice, abilities, skills and coins to show; public
        rules, read by every member. `available: false` for text only or while rpg-rules does not answer."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        view = await self.gateway.module(context['edition_id'], lang, rid)
        return {'available': view is not None, **(view or {})}

    async def pose(self, actor, session_id, command, rid):
        """Pose a condition (ET-1): rpg-rules decides with the target's save, immunities and stacking (ET-2, ET-3)."""
        if command.manual:
            return await self.manual(actor, session_id, command, rid, 'condition.pose', lambda state, token: self.place(state, token, command))
        action = {'kind': 'apply_condition', 'target': command.target, 'condition': command.condition,
                  'label': command.label or command.condition}
        if command.source:
            action['source'] = command.source
        if command.level is not None:
            action['level'] = command.level
        if command.end_triggers:
            action['end_triggers'] = command.end_triggers
        if command.save:
            action['check'] = {'test': 'saving_throw', 'ability': command.save.ability, 'dc': command.save.dc}
        resolution = RulesCommand(operation_id=command.operation_id, expected_version=command.expected_version, action=action,
            rolls=command.rolls, dice=command.dice, visibility='public' if command.visibility == 'known' else 'gm', lang=command.lang)
        return await self.resolve(actor, session_id, resolution, rid)

    async def reveal(self, actor, session_id, command, rid):
        """The GM reveals a hidden condition and the conditions it includes (ET-11)."""
        def change(state, token):
            from rpg_table.state import condition_key
            meta = (token.get('rules') or {}).get('condition_meta') or {}
            if command.instance not in meta:
                raise TableError(404)
            record = next((c for c in token['rules']['conditions'] if condition_key(c) == command.instance), {})
            if record.get('parent') and (meta.get(record['parent']) or {}).get('visibility') == 'hidden':
                raise TableError(409)  # revealing an included condition would name its hidden parent: reveal the parent
            for key in descendants(token['rules']['conditions'], {command.instance}):
                if key in meta and meta[key]['visibility'] == 'hidden':
                    meta[key]['visibility'] = 'revealed'
            return {'type': 'conditions.revealed', 'token_id': token['id'], 'instance': command.instance}
        return await self.manual(actor, session_id, command, rid, 'condition.reveal', change)

    async def remove(self, actor, session_id, command, rid):
        """The GM removes a condition: through rpg-rules (included states), or by hand when it cannot answer."""
        if command.manual:
            def change(state, token):
                from rpg_table.state import condition_key
                rules = token.get('rules') or {}
                gone = {command.instance} | {condition_key(c) for c in rules.get('conditions', []) if c.get('parent') == command.instance}
                if command.instance not in {condition_key(c) for c in rules.get('conditions', [])}:
                    raise TableError(404)
                hidden = (rules['condition_meta'].get(command.instance) or {}).get('visibility') == 'hidden'
                rules['conditions'] = [c for c in rules['conditions'] if condition_key(c) not in gone]
                rules['condition_meta'] = {k: v for k, v in rules['condition_meta'].items() if k not in gone}
                return {'type': 'conditions.changed', 'token_id': token['id'], 'removed': command.instance, 'hidden': hidden}
            return await self.manual(actor, session_id, command, rid, 'condition.remove', change)
        from rpg_table.state import condition_key
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
        previous = self.receipt(session_id, actor['sub'], str(command.operation_id))
        if previous is not None:
            if ((previous.get('rules') or {}).get('action') or {}).get('kind') != 'remove_condition':
                raise TableError(409)  # the operation id belongs to another command
            return previous  # a retried removal: the instance is already gone, the answer is the stored one
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        token = next((t for t in current['tokens'] if t['id'] == command.token_id), None)
        record = next((c for c in ((token or {}).get('rules') or {}).get('conditions', []) if condition_key(c) == command.instance), None)
        if record is None:
            raise TableError(404)
        hidden = (token['rules'].get('condition_meta', {}).get(command.instance) or {}).get('visibility') == 'hidden'
        action = {'kind': 'remove_condition', 'target': token['id'], 'condition': record['id']}
        if record.get('source'):
            action['source'] = record['source']
        resolution = RulesCommand(operation_id=command.operation_id, expected_version=command.expected_version, action=action,
                                  visibility='gm' if hidden else 'public', lang=command.lang)
        return await self.resolve(actor, session_id, resolution, rid)

    async def speed(self, state, context, token, base, rid):
        """Speed of a token for a move in combat (ET-6): rpg-rules describes the active bricks of its conditions.
        Unreachable or unsure rules keep the base speed: a turn is never blocked (CDC §7)."""
        if not (token.get('rules') or {}).get('conditions'):
            return base
        rules_context, _ = await self.context(dict(state, tokens=[token]), context, rid, 'en')
        data = await self.gateway.resolve(context['edition_id'], {'contract_version': '1', 'context': rules_context,
            'action': {'kind': 'describe_conditions', 'target': token['id']}}, 'en', rid)
        if data.get('outcome') != 'effects':
            return base
        return effective_speed(base, [e for e in data.get('effects') or [] if isinstance(e, dict) and e.get('creature') == token['id']])

    async def ascent(self, state, context, token, points, mode, left_feet, rid):
        """HA-3: the `outcome.distance` of a move in height (`measure_path`, paquet 1.9.0) in `mode` (`walk` or `fly`):
        climbing and flying as rpg-rules allows them. None when rpg-rules is unreachable, unsure, or ignores heights."""
        from rpg_table.measures import DISTANCE_PARAMETERS
        rules_context, _ = await self.context(dict(state, tokens=[token]), context, rid, 'en')
        zones = getattr(self.rooms, 'zones', None)
        if zones is not None:
            rules_context['house_rules'], _ = await zones.house_rules(context, rid, prefix=DISTANCE_PARAMETERS)
        action = {'kind': 'measure_path', 'user': token['id'], 'path': points, 'movement_mode': mode}
        if left_feet is not None:
            action['movement_left_feet'] = left_feet
        data = await self.gateway.resolve(context['edition_id'], {'contract_version': '1', 'context': rules_context,
                                                                  'action': action}, 'en', rid)
        effect = next((e for e in data.get('effects') or [] if isinstance(e, dict) and e.get('brick') == 'outcome.distance'), None)
        if data.get('outcome') != 'effects' or effect is None or effect.get('movement_mode') != mode \
                or type(effect.get('movement_feet')) not in (int, float):
            return None
        return effect

    async def due(self, actor, session_id, rid):
        """Conditions whose duration of an hour or more ran out (ET-9), still active until the GM removes them."""
        from rpg_table.state import condition_key
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', gm=True, running=False)
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        items = []
        for token in current['tokens']:
            rules = token.get('rules') or {}
            for condition in rules.get('conditions', []):
                meta = (rules.get('condition_meta') or {}).get(condition_key(condition)) or {}
                if meta.get('due') is not None:
                    items.append({'creature': token['id'], 'condition': condition['id'], 'instance': condition_key(condition),
                                  'expires_at': condition.get('expires_at'), 'due': meta['due'],
                                  'hidden': secret_due(token, meta)})
        return {'items': items, 'clock': current['clock']['seconds'], 'version': current['version']}

    async def end_concentration(self, actor, session_id, command, rid):
        """Signal `concentration_ended` (RM-8): rpg-rules ends the conditions tied to it, on every creature (ET-7).

        The GM, or the player of the caster (`user`), like any resolution; a GM-only caster stays with the GM."""
        context = await self.rooms.hub.authorize(actor, session_id, rid, permission='read', running=False)
        current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
        token = next((t for t in current['tokens'] if t['id'] == command.token_id), None)
        if token is None or token['visibility'] == 'gm' and context['role'] != 'gm':
            raise TableError(404)
        action = {'kind': 'condition_event', 'user': token['id'], 'label': 'concentration_ended',
                  'event': {'type': 'concentration_ended', 'creature': token['id']}}
        resolution = RulesCommand(operation_id=command.operation_id, expected_version=command.expected_version, action=action,
                                  visibility='gm' if token['visibility'] == 'gm' else 'public', lang=command.lang)
        return await self.resolve(actor, session_id, resolution, rid, whole=True)

    @staticmethod
    def place(state, token, command):
        """A GM's manual condition (rpg-rules unreachable): the contract's minimal record, keyed later by rpg-rules."""
        from rpg_table.state import condition_key
        combat = state.get('combat')
        record = {'id': command.condition, 'applied_at': state['clock']['seconds']}
        for key, value in (('source', command.source), ('level', command.level), ('applied_round', (combat or {}).get('round')),
                           ('applied_turn', (combat or {}).get('active_token_id'))):
            if value is not None:
                record[key] = value
        token['rules'] = token.get('rules') or {'conditions': [], 'hit_points': None, 'usages': {}, 'concentrating_on': None}
        rules = token['rules']
        key = condition_key(record)
        # Same condition already there: the manual record replaces it, so rpg-rules never sees two records of one
        # instance when it comes back (the instance key depends on stacking, which only the rules know).
        replaced = {condition_key(c) for c in rules['conditions'] if c['id'] == command.condition and not c.get('parent')
                    and (c.get('source') == command.source or condition_key(c) == command.condition)}
        replaced = descendants(rules['conditions'], replaced)
        rules['conditions'] = [c for c in rules['conditions'] if condition_key(c) not in replaced] + [record]
        rules['condition_meta'] = {k: v for k, v in rules.get('condition_meta', {}).items() if k not in replaced}
        rules.setdefault('condition_meta', {})[key] = {'condition': command.condition, 'source': command.source,
            'visibility': command.visibility, 'posed_by': 'gm', 'round': record.get('applied_round'),
            'clock': record['applied_at'], 'manual': True}
        return {'type': 'conditions.changed', 'token_id': token['id'], 'posed': key, 'hidden': command.visibility == 'hidden'}

    async def manual(self, actor, session_id, command, rid, kind, change):
        """GM-only change of a token's conditions without rpg-rules; same version, lock and receipt as the other commands."""
        from rpg_table.realtime import Room
        from rpg_table.state import State
        rooms = self.rooms
        room = rooms.rooms.setdefault(session_id, Room())
        async with room.lock:
            context = await rooms.hub.authorize(actor, session_id, rid, permission='write', gm=True)
            command_hash = digest(command.model_dump(mode='json', exclude={'expected_version'}) | {'kind': kind})
            previous = self.recorded(session_id, actor['sub'], str(command.operation_id), command_hash)
            if previous is not None:
                return previous
            self.store.assert_running(session_id)
            current = self.store.snapshot(session_id, context['campaign_ref'], role='gm')
            if current['version'] != command.expected_version:
                raise TableError(409)
            state = {k: deepcopy(v) for k, v in current.items() if k in State.model_fields}
            token = next((t for t in state['tokens'] if t['id'] == getattr(command, 'token_id', None) or t['id'] == getattr(command, 'target', None)), None)
            if token is None:
                raise TableError(404)
            described = change(state, token)
            owners = await rooms.hub.owners(context, session_id, rid)
            try:
                event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], command, owners,
                    action=kind, transform=lambda _: State.model_validate(clean(state)), change=described)
            except Exception as error:
                if isinstance(error, TableError):
                    raise
                raise TableError(422) from None
            result = {'outcome': 'effects', 'manual': True, 'change': described, 'version': event['payload']['version']}
            result, _ = self.record(session_id, actor['sub'], str(command.operation_id), command_hash, result,
                                    {'outcome': 'effects'}, {'kind': kind})
            if created:
                await rooms.broadcast(room, event)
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
            command_hash = digest(command.model_dump(mode='json', exclude={'expected_version'}) | {'kind': 'clock'})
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
            module = await self.gateway.module(edition, 'en', rid)
            rests = {r['id']: r['unit'] for r in module['rests']} if module else {}
            if command.rest and module and command.rest not in rests:
                raise TableError(422)  # not a rest of the campaign's rules module
            if command.rest and seconds is None:
                # PI-9: a rest alone is a GM action that takes its rules length (the module's unit, e.g. long_rest);
                # `seconds: 0` records a rest within time that has already passed (after an ellipse).
                seconds = await self.gateway.seconds(edition, rests[command.rest], rid) if command.rest in rests else None
                if seconds is None:
                    return {'outcome': 'gm_referral', 'rules': None, 'version': current['version'], 'clock': state['clock']}
            result = {'outcome': 'effects', 'estimate': estimate, 'expired': [], 'ended': [], 'due': []}
            masked, (secret_keys, _) = {t['id'] for t in state['tokens'] if t['visibility'] == 'gm'}, secrets(current)

            def hidden_rolls(roll):
                return 'gm' if roll.get('creature') in masked or secret_keys.roll(roll) else 'public'
            if command.visible is not None:
                state['clock']['visible'] = command.visible
            owners = await rooms.hub.owners(context, session_id, rid)
            server = RulesCommand(operation_id=command.operation_id, expected_version=command.expected_version,
                                  action={'kind': 'expire_conditions'}, lang=command.lang)
            if seconds:
                state['clock']['seconds'] += seconds
                data, result['expired'], result['due'] = await self.expire(state, context, server, actor, session_id, rid,
                    command.lang, step_prefix='expire:', visibility_of=hidden_rolls)
                if data['outcome'] == 'gm_referral':
                    result['referral'] = data.get('referral')
            if command.rest:
                rules_context, sheets = await self.context(state, context, rid, command.lang)
                event = {'kind': 'condition_event', 'event': {'type': 'rest', 'rest': command.rest}}
                data, _, _, _ = await self.run(state, context, {'context': rules_context, 'action': event},
                                               server, actor, session_id, rid, step_prefix='rest:', visibility_of=hidden_rolls)
                apply_response(state, data, sheets)
                result['ended'] = [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
            lengths = [await self.gateway.seconds(edition, unit, rid) for unit in rests.values()]
            short_rest = min((length for length in lengths if length), default=None)  # the module's shortest rest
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
                await self.notify_due(room, result['due'], state['clock']['seconds'])
                await self.zones_sweep(session_id, context['campaign_ref'])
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
            secret_keys, _ = secrets(current)
            ended, referrals = [], []
            events = [{'type': 'turn_end', 'creature': previous['active_token_id']},
                      {'type': 'turn_start', 'creature': combat['active_token_id']}]
            for index, event in enumerate(events):
                if not any((t.get('rules') or {}).get('conditions') for t in state['tokens']):
                    break  # no active condition: nothing for rpg-rules to end
                rules_context, sheets = await self.context(state, context, rid, 'en')
                data, _, rolls, _ = await self.run(state, context, {'context': rules_context,
                    'action': {'kind': 'condition_event', 'event': event}}, command, actor, session_id, rid,
                    step_prefix=f'turn{index}:', visibility_of=lambda roll: 'gm' if roll.get('creature') in hidden
                    or secret_keys.roll(roll) else 'public')
                for roll in rolls:
                    await rooms.broadcast(room, roll)
                apply_response(state, data, sheets)
                ended += [e for e in data.get('effects', []) if e.get('brick') == 'effect.remove_condition']
                if data['outcome'] == 'gm_referral':
                    referrals.append(data)
            due = []
            if any((t.get('rules') or {}).get('conditions') for t in state['tokens']):
                _, expired, due = await self.expire(state, context, command, actor, session_id, rid, 'en', step_prefix='expire:')
                ended += expired
            if state == {k: v for k, v in current.items() if k in State.model_fields}:
                return {'ended': [], 'referrals': len(referrals), 'due': []}
            secret, _ = secrets(current)
            owners = await rooms.hub.owners(context, session_id, rid)
            from rpg_table.battlemap import Versioned
            update = Versioned(operation_id=command.operation_id, expected_version=current['version'])
            event, created = self.store.update_state(session_id, context['campaign_ref'], actor['sub'], update, owners,
                action='rules.turn', transform=lambda _: State.model_validate(clean(state)),
                change={'type': 'rules.turn', 'ended': [{**{k: e.get(k) for k in ('creature', 'condition', 'instance')},
                                                         **({'hidden': True} if secret.has(e.get('creature'), e.get('instance')) else {})} for e in ended][:50]})
            for data in referrals:
                _, referral = self.record(session_id, actor['sub'], str(uuid4()), '', {}, data, {'kind': 'condition_event'})
                if referral:
                    await rooms.broadcast(room, {'v': 1, 'type': 'rules.referral', 'visibility': 'gm', 'payload': referral})
            if created:
                await rooms.broadcast(room, event)
                await self.notify_due(room, due, state['clock']['seconds'])
                await self.zones_sweep(session_id, context['campaign_ref'])
            return {'ended': ended, 'referrals': len(referrals), 'due': due}

    async def zones_sweep(self, session_id, campaign):
        """Lingering zones end with their spell: concentration broken, duration over (CDC Zones d'effet, ZE-14)."""
        zones = getattr(self.rooms, 'zones', None)
        if zones is not None:
            with suppress(Exception):
                await zones.sweep(session_id, campaign)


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
