"""Doors (CDC Murs, portes, vision et éclairage, lot 5, MV-19 to MV-23).

A door is a wall of kind `door` (rpg-codex contract): open, closed or locked, maybe secret with a difficulty (`dc`,
GM only) and `discovered`. Players only learn the doors their characters know of (`vision.doors`): never a secret
door before its discovery, never a difficulty, a locked door shows as closed until they try it.
"""
from typing import Literal

import numpy as np
from pydantic import Field, StrictBool, model_validator

from rpg_table.battlemap import Versioned

WALL_ID = r'^[a-z0-9][a-z0-9-]{0,39}$'
# MV-21: no difficulty set on a locked door: the SRD's usual one for a lock (DC 15).
DEFAULT_DC = 15
# MV-23: a character this close to a secret door notices it with its passive Perception.
NOTICE_FT = 10
# MV-21: the engine has no tool proficiency yet: picking a lock is a Dexterity (Sleight of Hand) check, forcing a
# door a Strength (Athletics) check.
METHODS = {'pick': ('dex', 'sleight_of_hand'), 'force': ('str', 'athletics')}


class DoorUpdate(Versioned):
    """The GM opens, closes, locks or reveals a door (MV-19, MV-22)."""
    wall_id: str = Field(pattern=WALL_ID)
    door: Literal['open', 'closed', 'locked'] | None = None
    discovered: StrictBool | None = None

    @model_validator(mode='after')
    def not_empty(self):
        if self.door is None and self.discovered is None:
            raise ValueError('Nothing to change')
        return self


class DoorUse(Versioned):
    """A player opens or closes a door next to their character in one click (MV-20); a locked door is picked or forced
    by a check of the rules engine, its difficulty hidden (MV-21)."""
    wall_id: str = Field(pattern=WALL_ID)
    token_id: str = Field(pattern=r'^token/[0-9a-f-]{36}$')
    method: Literal['pick', 'force'] | None = None


def known(wall: dict) -> bool:
    """A door players may learn of: not secret, or discovered."""
    return wall.get('kind') == 'door' and (not wall.get('secret') or bool(wall.get('discovered')))


def cells_of(wall: dict, width: int, height: int):
    """Ends of the wall in cell units."""
    x0, y0, x1, y1 = wall['c']
    return x0 * width, y0 * height, x1 * width, y1 * height


def around(wall: dict, width: int, height: int):
    """Cells on both sides of the middle of a wall (a door is seen from either side)."""
    x0, y0, x1, y1 = cells_of(wall, width, height)
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    return {(int(np.clip(np.floor(mx + dx), 0, width - 1)), int(np.clip(np.floor(my + dy), 0, height - 1)))
            for dx in (-.5, .5) for dy in (-.5, .5)}


def player_doors(walls, width: int, height: int, visible: np.ndarray) -> list:
    """`vision.doors` of an audience: the doors it knows of next to a cell it sees now (a door out of sight would show
    what an unseen creature did to it). A locked door looks closed; no secret, difficulty nor discovery flag leaves
    the server."""
    result = []
    for wall in walls or []:
        if known(wall) and any(visible[y, x] for x, y in around(wall, width, height)):
            result.append({'id': wall['id'], 'c': list(wall['c']), 'door': 'open' if wall.get('door') == 'open' else 'closed'})
    return result


def distance(token: dict, wall: dict, width: int, height: int) -> float:
    """Distance in cells between the footprint of a token and a wall segment (0 when the wall crosses it)."""
    x0, y0, x1, y1 = cells_of(wall, width, height)
    size = token.get('size', 1)
    left, top, right, bottom = token['x'], token['y'], token['x'] + size, token['y'] + size

    def to_rect(px, py):
        return float(np.hypot(max(left - px, 0, px - right), max(top - py, 0, py - bottom)))

    def to_segment(px, py):
        ex, ey = x1 - x0, y1 - y0
        t = np.clip(((px - x0) * ex + (py - y0) * ey) / (ex * ex + ey * ey), 0, 1)
        return float(np.hypot(px - (x0 + t * ex), py - (y0 + t * ey)))

    edges = [((left, top), (right, top)), ((right, top), (right, bottom)), ((right, bottom), (left, bottom)),
             ((left, bottom), (left, top))]
    if to_rect(x0, y0) == 0 or to_rect(x1, y1) == 0 or any(_cross((x0, y0, x1, y1), (*a, *b)) for a, b in edges):
        return 0.0
    return min(to_rect(x0, y0), to_rect(x1, y1), *(to_segment(px, py) for px, py in
                                                   ((left, top), (right, top), (right, bottom), (left, bottom))))


def _cross(s, t):
    def side(ax, ay, bx, by, cx, cy):
        return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
    d1, d2 = side(*t[:2], *t[2:], *s[:2]), side(*t[:2], *t[2:], *s[2:])
    d3, d4 = side(*s[:2], *s[2:], *t[:2]), side(*s[:2], *s[2:], *t[2:])
    return d1 * d2 < 0 and d3 * d4 < 0


def adjacent(token: dict, wall: dict, width: int, height: int) -> bool:
    """MV-20: the door touches the footprint or a cell next to it."""
    return distance(token, wall, width, height) <= 1 + 1e-9
