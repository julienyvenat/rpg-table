"""GM display commands: current mode, fog of war, hidden elements and private notes.

Shared by REST, WS and MCP. The mode only changes what screens show; the
mechanical combat phase keeps its own commands and invariants.
"""
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictBool, StrictInt, model_validator

from rpg_table.battlemap import Versioned
from rpg_table.errors import TableError
from rpg_table.state import Element, Name, Notes, Rect, Scene, Screen, ScreenImage, ScreenZoom, State

ACTIONS = ('mode.set', 'fog.update', 'element.create', 'element.update', 'element.delete', 'notes.update', 'effects.set',
           'range_requests.set', 'player_drawing.set', 'screen.set')


class ModeSet(Versioned):
    mode: Literal['narration', 'exploration', 'combat']


class FogUpdate(Versioned):
    enabled: StrictBool | None = None
    revealed: list[Rect] | None = Field(default=None, max_length=256)

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields or any(getattr(self, key) is None for key in fields):
            raise ValueError('Empty fog update')
        return self


class ElementCreate(Versioned):
    kind: Literal['clue', 'item', 'trap', 'door', 'place', 'note'] = 'clue'
    label: Name
    detail: str = Field(default='', max_length=1000, strict=True)
    x: StrictInt | None = Field(default=None, ge=0)
    y: StrictInt | None = Field(default=None, ge=0)
    visibility: Literal['public', 'gm'] = 'gm'
    visited: StrictBool = False


class ElementPatch(Versioned):
    kind: Literal['clue', 'item', 'trap', 'door', 'place', 'note'] | None = None
    label: Name | None = None
    detail: str | None = Field(default=None, max_length=1000, strict=True)
    visibility: Literal['public', 'gm'] | None = None
    visited: StrictBool | None = None

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields or any(getattr(self, key) is None for key in fields):
            raise ValueError('Empty element patch')
        return self


class NotesUpdate(Versioned):
    notes: Notes | None = None
    scene: Scene | None = None

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields or any(getattr(self, key) is None for key in fields):
            raise ValueError('Empty notes update')
        return self


class EffectsSet(Versioned):
    """Combat visual effects for the session (lot 5, EV-7): only the fields sent change."""
    enabled: StrictBool | None = None
    reduced: StrictBool | None = None

    @model_validator(mode='after')
    def not_empty(self):
        fields = self.model_fields_set - {'operation_id', 'expected_version'}
        if not fields or any(getattr(self, key) is None for key in fields):
            raise ValueError('Empty effects settings')
        return self


class RangeRequestsSet(Versioned):
    """« Demander au MJ » ouvert ou coupé pour la séance (CDC Mesure des distances, risque §11)."""
    enabled: StrictBool


class PlayerDrawingSet(Versioned):
    """Dessin et pointage des joueurs ouverts ou coupés pour la séance (CDC Dessin et pointeur, DP-9)."""
    enabled: StrictBool


class ScreenSet(Versioned):
    """Écran salle (lot 1, ES-8) : l'état d'affichage entier voulu par le MJ ; `follow` revient au suivi automatique."""
    mode: Literal['follow', 'show', 'pause']
    content: ScreenImage | None = None
    zoom: ScreenZoom | None = None

    @model_validator(mode='after')
    def coherent(self):
        Screen(mode=self.mode, content=self.content, zoom=self.zoom)
        return self


MODELS = {'mode.set': ModeSet, 'fog.update': FogUpdate, 'element.create': ElementCreate,
    'element.update': ElementPatch, 'element.delete': Versioned, 'notes.update': NotesUpdate, 'effects.set': EffectsSet,
    'range_requests.set': RangeRequestsSet, 'player_drawing.set': PlayerDrawingSet, 'screen.set': ScreenSet}


def element_ref(value):
    """Accept a bare or prefixed canonical UUID from WS/MCP callers."""
    ident = str(value).removeprefix('element/')
    if str(UUID(ident)) != ident:
        raise ValueError('Canonical UUID required')
    return 'element/' + ident


def change_display(state, action, command, element_id=None):
    """Apply after the operation/version check, inside the room lock."""
    state = {k: v for k, v in state.items() if k in State.model_fields}
    state['tokens'] = [{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']]
    payload = command.model_dump(mode='json', exclude={'operation_id', 'expected_version'}, exclude_unset=True)
    if action == 'mode.set':
        state['mode'] = command.mode
    elif action == 'fog.update':
        state['fog'] = dict(state['fog'], **payload)
    elif action == 'effects.set':
        state['effects'] = dict(state.get('effects') or {}, **payload)
    elif action == 'range_requests.set':
        state['range_requests'] = command.enabled
    elif action == 'player_drawing.set':
        state['player_drawing'] = command.enabled
    elif action == 'screen.set':
        state['screen'] = {'mode': command.mode, 'content': payload.get('content'), 'zoom': payload.get('zoom')}
    elif action == 'element.create':
        state['elements'] = state['elements'] + [Element.model_validate(
            payload | {'id': 'element/' + str(uuid4())}).model_dump(mode='json')]
    elif action == 'notes.update':
        # Only the fields sent change: a caller unaware of the v1.2 fields keeps the scene and off-script flag.
        if 'notes' in payload:
            state['notes'] = dict(state.get('notes') or {}, **payload['notes'])
        if 'scene' in payload:
            state['scene'] = payload['scene']
    elif action in ('element.update', 'element.delete'):
        element = next((e for e in state['elements'] if e['id'] == element_id), None)
        if element is None:
            raise TableError(404)
        if action == 'element.delete':
            state['elements'] = [e for e in state['elements'] if e['id'] != element_id]
        else:
            state['elements'] = [dict(e, **payload) if e['id'] == element_id else e for e in state['elements']]
    else:
        raise TableError(422)
    return State.model_validate(state)
