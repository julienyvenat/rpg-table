"""Commands shared by REST, WS and MCP; viewport stays in the browser."""
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, StrictFloat, StrictInt, StrictBool, StringConstraints, model_validator

from rpg_table.schemas import Strict
from rpg_table.state import Map, Token, Name, State, FogRect, CarriedLight, Senses, clip_fog, normalize_fog
from rpg_table.errors import TableError


class Versioned(Strict):
    operation_id: UUID
    expected_version: StrictInt = Field(ge=1)


class MapPatch(Versioned):
    map: Map


class TokenCreate(Versioned):
    source_ref: str = Field(pattern=r'^(characters:character|codex:(npc|monster))/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=160)
    name: Name
    x: StrictInt = Field(ge=0)
    y: StrictInt = Field(ge=0)
    size: StrictInt = Field(default=1, ge=1, le=4)
    visibility: Literal['public', 'gm'] = 'gm'
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=160)
    # Absent: a creature appears as a silhouette until the GM or a roll identifies it (CB-DA-4).
    identified: StrictBool | None = None
    light: CarriedLight | None = None
    senses: Senses | None = None


class TokenPatch(Versioned):
    name: Name | None = None
    size: StrictInt | None = Field(default=None, ge=1, le=4)
    visibility: Literal['public', 'gm'] | None = None
    asset_ref: str | None = Field(default=None, pattern=r'^media:asset/[a-z0-9]+(?:[_-][a-z0-9]+)*$', max_length=160)
    identified: StrictBool | None = None
    # MV-12: characters who perceive the creature without seeing it (noise, Perception, GM's call).
    spotted_by: list[Annotated[str, StringConstraints(pattern=r'^characters:character/[a-z0-9]+(?:[_-][a-z0-9]+)*$',
        max_length=160)]] | None = Field(default=None, max_length=20)
    # MV-14, MV-15: a carried light (null removes it) and the senses read by the vision (null: read again).
    light: CarriedLight | None = None
    senses: Senses | None = None
    # MV-25: the GM lets the creature through walls, or stops it again.
    through_walls: StrictBool | None = None
    # HA-4: the GM corrects the altitude of any token (metres; 0 puts it back on the ground).
    altitude_m: StrictInt | StrictFloat | None = Field(default=None, ge=-10000, le=10000)

    @model_validator(mode='after')
    def valid_patch(self):
        if not self.model_fields_set - {'operation_id', 'expected_version'}:
            raise ValueError('Empty patch')
        if any(getattr(self, k) is None for k in self.model_fields_set & {'name', 'size', 'visibility', 'identified', 'spotted_by', 'through_walls',
                                                                    'altitude_m'}):
            raise ValueError('Null value')
        return self


class FogPatch(Versioned):
    """Replaces the hidden areas; an empty list reveals the whole map."""
    fog: list[FogRect] = Field(max_length=100)


class Move(Versioned):
    override_speed: StrictBool = False
    x: StrictInt = Field(ge=0)
    y: StrictInt = Field(ge=0)
    # HA-3: the altitude reached (metres); omitted, the token keeps its own. rpg-rules says what climbing and flying allow.
    altitude_m: StrictInt | StrictFloat | None = Field(default=None, ge=-10000, le=10000)

    @model_validator(mode='after')
    def no_null_altitude(self):
        if 'altitude_m' in self.model_fields_set and self.altitude_m is None:
            raise ValueError('Null value')
        return self


def change_state(state, action, command, token_id, *, actor, role, owners, cells=None, climb=None, altitude=None,
                 meters_per_foot=0.3):
    """Apply only after operation lookup/version check in the write transaction. `altitude`: where a created or moved
    token stands, the ground of an altitude zone included (HA-6); None leaves it as the command says."""
    # owner_sub is derived afresh; never accepted as an input field.
    state = {k: v for k, v in state.items() if k in State.model_fields}
    state = dict(state, tokens=[{k: v for k, v in t.items() if k != 'owner_sub'} for t in state['tokens']])
    payload = command.model_dump(mode='json', exclude={'operation_id', 'expected_version'}, exclude_unset=True)
    if action == 'map':
        state['map'] = command.map.model_dump(mode='json')
        width, height = state['map']['width'], state['map']['height']
        # A smaller map clips the fog (revealed and hidden areas) and unpins elements instead of refusing the GM's resize.
        state['fog'] = clip_fog(state.get('fog'), width, height)
        state['elements'] = [dict(e, x=None, y=None) if e.get('x') is not None and (e['x'] >= width or e['y'] >= height) else e
            for e in state.get('elements', [])]
    elif action == 'fog':
        # NAS fog painter: replaces only the always-hidden areas; lot 1's enabled/revealed stay as they are.
        if role != 'gm':
            raise TableError(403)
        state['fog'] = dict(normalize_fog(state.get('fog')), hidden=[rect.model_dump(mode='json') for rect in command.fog])
    elif action == 'create':
        if payload.get('identified') is None:
            payload['identified'] = command.source_ref.startswith('characters:')
        if altitude:
            payload['altitude_m'] = altitude
        state['tokens'].append(Token.model_validate(payload | {'id': 'token/' + str(uuid4())}).model_dump(mode='json'))
    else:
        token = next((t for t in state['tokens'] if t['id'] == token_id), None)
        if token is None or role != 'gm' and token['visibility'] != 'public':
            raise TableError(404)
        if action == 'move':
            if role != 'gm':
                if command.override_speed:
                    raise TableError(403)
                if not token['source_ref'].startswith('characters:') or owners.get(token['source_ref']) != actor['sub']:
                    raise TableError(403)
            payload.pop('override_speed', None)
            if state['phase'] == 'combat':
                from rpg_table.combat import move_in_combat
                move_in_combat(state, token, command, role, cells, climb, meters_per_foot)
            token.update(payload)
            if altitude is not None:
                token['altitude_m'] = altitude
        elif action == 'patch':
            token.update(payload)
        elif action == 'delete':
            state['tokens'].remove(token)
            if state.get('combat'):
                from rpg_table.combat import remove_combatant
                remove_combatant(state, token_id)
        else:
            raise TableError(422)
    return State.model_validate(state)
