"""Combat sequencing and movement; mechanics come only from authoritative sources."""
from copy import deepcopy
from decimal import Decimal
import math
import json
import re
from typing import Annotated, Literal

from pydantic import Field, StrictBool, field_validator

from rpg_table.battlemap import Versioned
from rpg_table.errors import TableError


class Start(Versioned):
    token_ids: list[Annotated[str, Field(pattern=r'^token/[0-9a-f-]{36}$')]] = Field(min_length=1, max_length=200)

    @field_validator('token_ids')
    @classmethod
    def unique_ids(cls, value):
        from uuid import UUID
        if len(set(value)) != len(value) or any(str(UUID(v[6:])) != v[6:] for v in value):
            raise ValueError('Canonical unique identifiers required')
        return value


class Spend(Versioned):
    """Marks an action, a bonus action or a reaction used (or unused after a mistaken tap), CB-DA-5."""
    token_id: str = Field(pattern=r'^[0-9a-f-]{36}$')
    resource: Literal['action', 'bonus', 'reaction']
    used: StrictBool = True


def spend(state, command, *, role, actor_sub, owners):
    """Action and bonus action on the combatant's own turn; a reaction at any time, once until its next turn."""
    combat = state.get('combat')
    if not combat:
        raise TableError(409)
    token_id = 'token/' + command.token_id
    token = next((t for t in state['tokens'] if t['id'] == token_id), None)
    if token is None or token_id not in {e['token_id'] for e in combat['order']}:
        raise TableError(404)
    if role != 'gm' and token['visibility'] != 'public':
        raise TableError(404)  # a hidden combatant does not exist for players, as for every token command
    if role != 'gm' and (not token['source_ref'].startswith('characters:') or owners.get(token['source_ref']) != actor_sub):
        raise TableError(403)
    if command.resource != 'reaction' and combat['active_token_id'] != token_id:
        raise TableError(409)
    used = set(combat.setdefault('spent', {}).get(token_id, []))
    (used.add if command.used else used.discard)(command.resource)
    if used:
        combat['spent'][token_id] = [r for r in ('action', 'bonus', 'reaction') if r in used]
    else:
        combat['spent'].pop(token_id, None)


def insufficient():
    raise TableError(422, code='insufficient_data')


def mechanics(body, edition, *, npc=False):
    """Accept a supported, versioned server receipt; never compute an absent bonus."""
    if npc:
        resolved = body.get('resolved_rules')
        block = (body.get('data') or {}).get('stat_block')
        base = block.get('base') if isinstance(block, dict) else None
        if (not isinstance(resolved, dict) or not isinstance(base, dict)
                or resolved.get('edition_id') != edition or base.get('edition_id') != edition
                or resolved.get('ref') != base.get('ref')):
            insufficient()
        data = resolved.get('data')
        if not isinstance(data, dict) or not isinstance(data.get('initiative'), dict) or not isinstance(data.get('speed'), dict):
            insufficient()
        bonus = data['initiative'].get('mod')
        speed = data['speed'].get('walk')
        provenance = {'edition_id': edition, 'rules_ref': resolved['ref'], 'sources': resolved.get('sources')}
    else:
        combat = body.get('combat')
        if (not isinstance(combat, dict) or combat.get('schema_version') != '1'
                or combat.get('edition_id') != edition or type(combat.get('character_version')) is not int
                or type(body.get('version')) is not int or combat['character_version'] != body['version']
                or not isinstance(combat.get('catalog'), dict)
                or not isinstance(combat['catalog'].get('sha256'), str)
                or not re.fullmatch(r'[0-9a-f]{64}', combat['catalog']['sha256'])
                or not isinstance(combat.get('capabilities'), dict)
                or combat['capabilities'].get('scope') != 'effective_passive_parameters_within_reviewed_coverage'
                or not isinstance(combat.get('sources'), dict)):
            insufficient()
        if not all(isinstance(combat['sources'].get(k), str) and combat['sources'][k] for k in ('license', 'attribution')):
            insufficient()
        bonus, speed = combat.get('initiative_bonus'), combat.get('walk_speed_ft')
        provenance = {key: deepcopy(combat[key]) for key in ('edition_id', 'character_version', 'catalog', 'capabilities', 'sources')}
    if (type(bonus) is not int or not -10000 <= bonus <= 10000
            or type(speed) not in (int, float) or not math.isfinite(speed) or not 0 <= speed <= 100000):
        insufficient()
    if not provenance.get('sources'):
        insufficient()
    try:
        json.dumps(provenance, allow_nan=False)
    except (ValueError, TypeError):
        insufficient()
    return {'bonus': bonus, 'walk_speed_ft': float(speed), 'provenance': provenance}


def next_combat(state):
    combat = state.get('combat')
    if not combat:
        raise TableError(409)
    ids = [entry['token_id'] for entry in combat['order']]
    index = (ids.index(combat['active_token_id']) + 1) % len(ids)
    combat['active_token_id'] = ids[index]
    if index == 0:
        combat['round'] += 1
    combat['moved_ft'] = 0
    combat.setdefault('spent', {}).pop(ids[index], None)  # its action, bonus action and reaction come back


def remove_combatant(state, token_id):
    combat = state['combat']
    ids = [e['token_id'] for e in combat['order']]
    if token_id not in ids:
        return
    index = ids.index(token_id)
    active = combat['active_token_id'] == token_id
    combat['order'] = [e for e in combat['order'] if e['token_id'] != token_id]
    combat.get('spent', {}).pop(token_id, None)
    if not combat['order']:
        state.update(phase='narrative', combat=None)
    elif active:
        if index == len(combat['order']):
            combat['round'] += 1
            index = 0
        combat['active_token_id'] = combat['order'][index]['token_id']
        combat['moved_ft'] = 0
        combat.get('spent', {}).pop(combat['active_token_id'], None)


def move_in_combat(state, token, command, role, cells=None, climb=None):
    """`cells`: length of the path around the walls (lot 6, MV-26); the straight distance without walls. `climb`: a
    move in height (HA-3), `(cost in feet, speed of its mode in feet)` as rpg-rules measured them."""
    combat = state.get('combat')
    if not combat:
        raise TableError(409)
    if role == 'gm' and command.override_speed:
        return
    if token['id'] != combat['active_token_id']:
        raise TableError(409)
    entry = next(e for e in combat['order'] if e['token_id'] == token['id'])
    if cells is None:
        cells = max(abs(command.x - token['x']), abs(command.y - token['y']))
    cost = Decimal(cells) * Decimal(str(state['map']['distance_per_cell']))
    if state['map']['unit'] == 'm':
        cost /= Decimal('0.3')  # 1,5 m pour 5 pieds, comme rpg-rules (`zones.meters_per_foot`) et la règle « Mesurer »
    speed = Decimal(str(entry['walk_speed_ft']))
    if climb is not None:
        # Flying uses its own speed; a creature whose conditions stop it (speed 0) does not fly either.
        cost, speed = Decimal(str(climb[0])), Decimal(str(climb[1])) if entry['walk_speed_ft'] else Decimal(0)
    moved = Decimal(str(combat['moved_ft'])) + cost
    if cost > 0 and speed == 0:
        raise TableError(409, code='movement_exceeded')
    if moved > speed + Decimal('0.000000001'):
        raise TableError(409, code='movement_exceeded')
    combat['moved_ft'] = float(moved)
