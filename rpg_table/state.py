"""Validated table state and audience-specific projections."""
from copy import deepcopy
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictInt, field_validator, model_validator
from rpg_table.schemas import Strict

REF = r'[a-z0-9]+(?:[_-][a-z0-9]+)*'


class Name(Strict):
    en: str | None = Field(default=None, max_length=200)
    fr: str | None = Field(default=None, max_length=200)

    @model_validator(mode='after')
    def not_empty(self):
        if not any(value and value.strip() for value in (self.en, self.fr)):
            raise ValueError('Name required')
        return self


class Map(Strict):
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/' + REF + r'$', max_length=160)
    width: StrictInt = Field(default=15, ge=1, le=200)
    height: StrictInt = Field(default=15, ge=1, le=200)
    cell_size: StrictInt = Field(default=48, ge=16, le=256)
    distance_per_cell: float = Field(default=5, gt=0, le=1000, strict=True, allow_inf_nan=False)
    unit: Literal['ft', 'm'] = 'ft'


class Token(Strict):
    id: str = Field(pattern=r'^token/[0-9a-f-]{36}$')
    source_ref: str = Field(pattern=r'^(characters:character|codex:(npc|monster))/' + REF + r'$', max_length=160)
    name: Name
    x: StrictInt = Field(ge=0)
    y: StrictInt = Field(ge=0)
    size: StrictInt = Field(default=1, ge=1, le=4)
    visibility: Literal['public', 'gm'] = 'gm'
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/' + REF + r'$', max_length=160)

    @field_validator('id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value[6:])) != value[6:]:
            raise ValueError('Canonical UUID required')
        return value


class Combatant(Strict):
    token_id: str = Field(pattern=r'^token/[0-9a-f-]{36}$')
    initiative: StrictInt
    bonus: StrictInt = Field(ge=-10000, le=10000)
    roll_id: str = Field(pattern=r'^roll/[0-9a-f-]{36}$')
    walk_speed_ft: float = Field(ge=0, le=100000, strict=True, allow_inf_nan=False)
    source_ref: str
    provenance: dict


class CombatState(Strict):
    round: StrictInt = Field(ge=1)
    active_token_id: str
    order: list[Combatant] = Field(min_length=1, max_length=200)
    moved_ft: float = Field(default=0, ge=0, le=1000000, strict=True, allow_inf_nan=False)


class FogRect(Strict):
    """A rectangle of cells hidden from players; the MJ always sees through it."""
    x: StrictInt = Field(ge=0, le=199)
    y: StrictInt = Field(ge=0, le=199)
    w: StrictInt = Field(ge=1, le=200)
    h: StrictInt = Field(ge=1, le=200)


class State(Strict):
    map: Map = Field(default_factory=Map)
    tokens: list[Token] = Field(default_factory=list, max_length=200)
    phase: Literal['narrative', 'combat'] = 'narrative'
    combat: CombatState | None = None
    fog: list[FogRect] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def token_invariants(self):
        if len({token.id for token in self.tokens}) != len(self.tokens):
            raise ValueError('Duplicate token')
        for token in self.tokens:
            if token.x + token.size > self.map.width or token.y + token.size > self.map.height:
                raise ValueError('Token outside map')
        for rect in self.fog:
            if rect.x + rect.w > self.map.width or rect.y + rect.h > self.map.height:
                raise ValueError('Fog outside map')
        if self.combat is not None:
            ids = [entry.token_id for entry in self.combat.order]
            if (self.phase != 'combat' or len(set(ids)) != len(ids)
                    or not set(ids) <= {t.id for t in self.tokens} or self.combat.active_token_id not in ids):
                raise ValueError('Invalid combat state')
        elif self.phase == 'combat':
            raise ValueError('Combat authority required')
        return self


class Update(Strict):
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)
    state: State


def fogged(token: dict, fog: list) -> bool:
    """Creatures touching a hidden area stay secret; the party's own characters never do."""
    if token['source_ref'].startswith('characters:'):
        return False
    size = token.get('size', 1)
    return any(token['x'] < r['x'] + r['w'] and r['x'] < token['x'] + size
        and token['y'] < r['y'] + r['h'] and r['y'] < token['y'] + size for r in fog)


def clip_fog(fog: list, width: int, height: int) -> list:
    """Keep the hidden areas that still fit a resized map, trimmed to its borders."""
    result = []
    for r in fog:
        w, h = min(r['w'], width - r['x']), min(r['h'], height - r['y'])
        if w >= 1 and h >= 1:
            result.append({'x': r['x'], 'y': r['y'], 'w': w, 'h': h})
    return result


def project_state(state: dict, role: str):
    result = deepcopy(state)
    if role != 'gm':
        fog = result.get('fog') or []
        result['tokens'] = [token for token in result.get('tokens', [])
            if token['visibility'] == 'public' and not fogged(token, fog)]
        if result.get('combat'):
            visible = {t['id'] for t in result['tokens']}
            result['combat']['order'] = [entry for entry in result['combat']['order'] if entry['token_id'] in visible]
            for entry in result['combat']['order']:
                provenance = entry['provenance']
                sources = provenance.get('sources', {})
                def legal(source):
                    return {key: value for key, value in source.items() if key in ('license', 'attribution', 'modifications')}
                metadata = [legal(source) for source in sources if isinstance(source, dict)] if isinstance(sources, list) else legal(sources)
                entry['provenance'] = {'edition_id': provenance.get('edition_id'), 'sources': metadata}
            if result['combat']['active_token_id'] not in visible:
                result['combat']['active_token_id'] = None
                result['combat']['moved_ft'] = 0
    return result


def project_event(event: dict, role: str):
    if event.get('visibility') == 'gm' and role != 'gm':
        return None
    if event.get('type') == 'roll.result' and event['payload']['visibility'] == 'gm' and role != 'gm':
        return None
    result = deepcopy(event)
    if event.get('type') == 'state.updated':
        result['payload']['state'] = project_state(event['payload']['state'], role)
    elif role != 'gm' and event.get('type') == 'agent.effect.applied':
        data = result['payload']['data']
        result['payload']['data'] = {key: value for key, value in data.items() if key in ('effect_id', 'kind', 'target')}
    elif role != 'gm' and event.get('type') == 'agent.rule.cited':
        data = result['payload']['data']
        result['payload']['data'] = {key: value for key, value in data.items() if key in ('ref', 'edition_id', 'license', 'attribution', 'modifications', 'content_lang')}
    elif role != 'gm' and event.get('type') == 'agent.error':
        result['payload']['data'] = {'code': 'service_unavailable', 'message': 'Agent turn failed'}
    elif event.get('type') == 'state.snapshot':
        result['payload'] = project_state(event['payload'], role)
    return result
