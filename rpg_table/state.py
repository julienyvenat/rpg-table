"""Validated table state and audience-specific projections."""
from copy import deepcopy
from typing import Literal
from uuid import UUID

from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator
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


MODES = ('narration', 'exploration', 'combat')


class Rect(Strict):
    x: StrictInt = Field(ge=0, le=199)
    y: StrictInt = Field(ge=0, le=199)
    w: StrictInt = Field(ge=1, le=200)
    h: StrictInt = Field(ge=1, le=200)


class Fog(Strict):
    """Revealed rectangles; everything else is hidden from player and TV projections."""
    enabled: StrictBool = False
    revealed: list[Rect] = Field(default_factory=list, max_length=256)


class Element(Strict):
    """A hidden or discovered scene element; players only ever receive public ones."""
    id: str = Field(pattern=r'^element/[0-9a-f-]{36}$')
    kind: Literal['clue', 'item', 'trap', 'door', 'place', 'note'] = 'clue'
    label: Name
    detail: str = Field(default='', max_length=1000, strict=True)
    x: StrictInt | None = Field(default=None, ge=0)
    y: StrictInt | None = Field(default=None, ge=0)
    visibility: Literal['public', 'gm'] = 'gm'

    @field_validator('id')
    @classmethod
    def canonical_id(cls, value):
        if str(UUID(value[8:])) != value[8:]:
            raise ValueError('Canonical UUID required')
        return value


class Notes(Strict):
    """GM-only preparation shown on the GM tablet and to the AI GM, never to players."""
    scenario: str = Field(default='', max_length=4000, strict=True)
    next_step: str = Field(default='', max_length=2000, strict=True)
    goal: str = Field(default='', max_length=2000, strict=True)


class Scene(Strict):
    title: str = Field(default='', max_length=200, strict=True)


class State(Strict):
    map: Map = Field(default_factory=Map)
    tokens: list[Token] = Field(default_factory=list, max_length=200)
    phase: Literal['narrative', 'combat'] = 'narrative'
    combat: CombatState | None = None
    # Display mode chosen only by the GM; distinct from the mechanical combat phase.
    mode: Literal['narration', 'exploration', 'combat'] = 'narration'
    fog: Fog = Field(default_factory=Fog)
    elements: list[Element] = Field(default_factory=list, max_length=100)
    notes: Notes = Field(default_factory=Notes)
    scene: Scene = Field(default_factory=Scene)

    @model_validator(mode='after')
    def token_invariants(self):
        if len({token.id for token in self.tokens}) != len(self.tokens):
            raise ValueError('Duplicate token')
        for token in self.tokens:
            if token.x + token.size > self.map.width or token.y + token.size > self.map.height:
                raise ValueError('Token outside map')
        if len({element.id for element in self.elements}) != len(self.elements):
            raise ValueError('Duplicate element')
        for element in self.elements:
            if (element.x is None) != (element.y is None):
                raise ValueError('Element position requires x and y')
            if element.x is not None and (element.x >= self.map.width or element.y >= self.map.height):
                raise ValueError('Element outside map')
        for rect in self.fog.revealed:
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


DEFAULTS = {'mode': 'narration', 'fog': {'enabled': False, 'revealed': []}, 'elements': [],
    'notes': {'scenario': '', 'next_step': '', 'goal': ''}, 'scene': {'title': ''}}


def with_defaults(state: dict):
    """States persisted before the display modes keep working without a data migration."""
    result = deepcopy(state)
    for key, value in DEFAULTS.items():
        result.setdefault(key, deepcopy(value))
    return result


def revealed(fog: dict, x: int, y: int, size: int = 1):
    """True when any cell of the footprint lies in a revealed rectangle."""
    return any(r['x'] < x + size and x < r['x'] + r['w'] and r['y'] < y + size and y < r['y'] + r['h']
        for r in fog.get('revealed', []))


def project_state(state: dict, role: str):
    result = with_defaults(state)
    if role != 'gm':
        fog = result['fog']
        # Player characters stay visible; other public tokens must also be outside the fog.
        result['tokens'] = [token for token in result.get('tokens', []) if token['visibility'] == 'public'
            and (not fog['enabled'] or token['source_ref'].startswith('characters:')
                or revealed(fog, token['x'], token['y'], token.get('size', 1)))]
        result['elements'] = [element for element in result['elements'] if element['visibility'] == 'public']
        result.pop('notes', None)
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


def chat_visible(payload: dict, role: str, subject: str | None):
    """Private messages reach their author, their recipient and the GMs only."""
    recipient = payload.get('to')
    if recipient is None or role == 'gm':
        return True
    return subject is not None and subject in (payload.get('actor_sub'), recipient)


def project_event(event: dict, role: str, subject: str | None = None):
    if event.get('visibility') == 'gm' and role != 'gm':
        return None
    if event.get('type') == 'chat.message' and not chat_visible(event['payload'], role, subject):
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
