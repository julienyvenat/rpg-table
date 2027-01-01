"""Walls of the table's maps and exploration memory (CDC Murs, portes, vision et éclairage, lot 3).

Walls are GM data, never part of the state sent to players: they live in their own table, per campaign and map image,
so a door opened in one session is still open in the next. The exploration (MV-7) is kept per character and map, from
one session to the next. Visibility itself is computed, never stored (`vision.py`). Difficult terrain (CDC Mesure des
distances, lot 4) lives beside the walls, per campaign and map: players only get the difficult cells they know. So do
the altitude zones (CDC Hauteur et altitude, lot 3, HA-6): the ground under a token, never sent to players.
"""
from collections import OrderedDict
from datetime import datetime, timezone
from threading import Lock
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, StrictBool, StrictInt, StringConstraints, model_validator
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field as Db, Session, select

from rpg_table.battlemap import Versioned
from rpg_table.logging_utils import log_event
from rpg_table.schemas import Strict
from rpg_table.state import REF, Rect
from rpg_table.vision import BRIGHT, DARK, AMBIANCES, Walls, ambiance_of, cell_states, lighting, origin, pack, perceive, unpack

MAX_WALLS = 5000
MAX_LIGHTS = 500
MAX_TERRAIN = 500
MAX_TERRAIN_POINTS = 100
MAX_ELEVATION = 500
CHARACTER = Annotated[str, StringConstraints(pattern=r'^characters:character/' + REF + r'$', max_length=160)]


class MapWalls(SQLModel, table=True):
    """Walls of one map of a campaign, as rpg-codex stores them (`docs/walls.md` there)."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    walls: list = Db(sa_column=Column(JSON, nullable=False))
    revision: int = 1


class MapLights(SQLModel, table=True):
    """Lights placed on one map of a campaign and its ambiance (lot 4, MV-14, MV-17): `ambiance` None and no light,
    the map is lit everywhere as before; `clock` (or None with lights) follows the game clock; otherwise forced."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    lights: list = Db(sa_column=Column(JSON, nullable=False))
    ambiance: str | None = None
    revision: int = 1


class MapTerrain(SQLModel, table=True):
    """Difficult terrain of one map of a campaign (CDC Mesure des distances, lot 4, MD-15): zones as rpg-codex draws them."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    zones: list = Db(sa_column=Column(JSON, nullable=False))
    revision: int = 1


class MapElevation(SQLModel, table=True):
    """Altitude zones of one map of a campaign (CDC Hauteur et altitude, HA-5, HA-6): zones as rpg-codex draws them."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    zones: list = Db(sa_column=Column(JSON, nullable=False))
    revision: int = 1


class MapScene3D(SQLModel, table=True):  # type: ignore[call-arg]
    """3D scene of one map of a campaign (CDC Décors et cartes de combat en 3D, lot 2): ambiances, layers and the state the
    GM gave the mobile elements, as `scene3d.py` describes them. The files stay in rpg-codex."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    scene: dict = Db(sa_column=Column(JSON, nullable=False))
    revision: int = 1


class Exploration(SQLModel, table=True):
    """Cells a character has already seen on a map (MV-7), as a bitset of the map's grid."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    character_ref: str = Db(primary_key=True)
    width: int
    height: int
    cells: str
    updated_at: str


class Wall(Strict):
    """Same contract as rpg-codex: coordinates in fractions of the map image, origin at the top left."""
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')
    kind: Literal['wall', 'window', 'door'] = 'wall'
    c: list[Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]] = Field(min_length=4, max_length=4)
    door: Literal['open', 'closed', 'locked'] | None = None
    secret: StrictBool = False
    dc: StrictInt | None = Field(default=None, ge=1, le=40)
    discovered: StrictBool = False
    # MV-30 (HA-7): height in metres; none, the wall hides at any altitude (a codex map gives its default, 3 m).
    height: float | None = Field(default=None, gt=0, le=1000, strict=False, allow_inf_nan=False)

    @model_validator(mode='after')
    def consistent(self):
        if self.c[:2] == self.c[2:]:
            raise ValueError('A wall needs two distinct ends')
        if self.kind != 'door' and self.door is not None:
            raise ValueError('Only a door is open, closed or locked')
        if self.kind == 'door' and self.door is None:
            self.door = 'closed'
        return self


class Light(Strict):
    """Same contract as rpg-codex: position in fractions of the map image, radii in feet."""
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')
    x: float = Field(ge=0, le=1, strict=False, allow_inf_nan=False)
    y: float = Field(ge=0, le=1, strict=False, allow_inf_nan=False)
    bright: float = Field(default=0, ge=0, le=1000, strict=False, allow_inf_nan=False)
    dim: float = Field(gt=0, le=1000, strict=False, allow_inf_nan=False)
    color: str | None = Field(default=None, pattern=r'^#[0-9a-f]{6}$')
    on: StrictBool = True

    @model_validator(mode='after')
    def radii(self):
        if self.dim < self.bright:
            raise ValueError('Dim light reaches at least as far as bright light')
        return self


AMBIANCE = Literal['clock', 'day', 'dusk', 'night', 'underground']


class LightToggle(Versioned):
    """MV-16: switch a light on or off: a light of the map (GM) or the light a token carries (GM, or the player of
    that character)."""
    light_id: str | None = Field(default=None, pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')
    token_id: str | None = Field(default=None, pattern=r'^token/[0-9a-f-]{36}$')
    on: StrictBool

    @model_validator(mode='after')
    def one_light(self):
        if (self.light_id is None) == (self.token_id is None):
            raise ValueError('Name a light of the map or a token')
        return self


class PropSet(Versioned):
    """DC-5: the GM gives a mobile element of the 3D map (chest, rock, breakable wall) one of its states; the table swaps its
    layer, it sends no new picture. A door follows its wall (`door.update`)."""
    element: str = Field(pattern=r'^prop:[a-z0-9][a-z0-9_-]{0,39}$')
    state: str = Field(pattern=r'^[a-z0-9][a-z0-9_-]{0,39}$')


class AmbianceSet(Versioned):
    """MV-17: the GM forces the ambiance of the current map, `clock` follows the game clock, null turns lighting off
    (the map is lit everywhere, as without lights)."""
    ambiance: AMBIANCE | None


class DifficultTerrain(Strict):
    """Same contract as rpg-codex: a closed contour `[x0, y0, x1, y1, x2, y2, ...]` in fractions of the map image."""
    id: str = Field(pattern=r'^[a-z0-9][a-z0-9-]{0,39}$')
    c: list[Annotated[float, Field(ge=0, le=1, strict=False, allow_inf_nan=False)]] = Field(
        min_length=6, max_length=2 * MAX_TERRAIN_POINTS)

    @model_validator(mode='after')
    def surface(self):
        points = list(zip(self.c[::2], self.c[1::2]))
        if len(self.c) % 2 or abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]))) < 2e-6:
            raise ValueError('A contour needs three points that are not aligned')
        return self


class TerrainUpdate(Versioned):
    """MD-15: the GM replaces the difficult terrain of the current map in one block (an empty list removes it)."""
    difficult_terrain: list[DifficultTerrain] = Field(max_length=MAX_TERRAIN)

    @model_validator(mode='after')
    def unique(self):
        if len({zone.id for zone in self.difficult_terrain}) != len(self.difficult_terrain):
            raise ValueError('Duplicate zone id')
        return self


class ElevationZone(DifficultTerrain):
    """Same contract as rpg-codex: a closed contour and the altitude of its ground, in metres (HA-5)."""
    height: float = Field(gt=0, le=1000, strict=False, allow_inf_nan=False)


def codex_elevation(items) -> list:
    """Altitude zones read from the codex, checked like its walls."""
    from pydantic import TypeAdapter, ValidationError
    from rpg_table.errors import TableError
    try:
        zones = TypeAdapter(list[ElevationZone]).validate_python(items)
        if len(zones) > MAX_ELEVATION or len({zone.id for zone in zones}) != len(zones):
            raise ValueError('Invalid altitude zones')
    except (ValidationError, ValueError):
        raise TableError(422) from None
    return [zone.model_dump(mode='json') for zone in zones]


def codex_terrain(items) -> list:
    """Difficult terrain read from the codex, checked like the GM's own."""
    from pydantic import TypeAdapter, ValidationError
    from rpg_table.errors import TableError
    try:
        zones = TypeAdapter(list[DifficultTerrain]).validate_python(items)
        if len(zones) > MAX_TERRAIN or len({zone.id for zone in zones}) != len(zones):
            raise ValueError('Invalid terrain')
    except (ValidationError, ValueError):
        raise TableError(422) from None
    return [zone.model_dump(mode='json') for zone in zones]


def zone_cells(zone, width: int, height: int):
    """(height, width) booleans: the cells whose centre lies inside the zone (even-odd rule, the image stretched over
    the grid like the walls)."""
    xs, ys = np.meshgrid(np.arange(width) + .5, np.arange(height) + .5)
    px, py = np.array(zone['c'][::2]) * width, np.array(zone['c'][1::2]) * height
    inside = np.zeros((height, width), dtype=bool)
    for i in range(len(px)):
        x0, y0, x1, y1 = px[i - 1], py[i - 1], px[i], py[i]
        if y0 == y1:
            continue
        crosses = (y0 > ys) != (y1 > ys)
        inside ^= crosses & (xs < x0 + (ys - y0) * (x1 - x0) / (y1 - y0))
    return inside


def terrain_cells(zones, width: int, height: int):
    """(height, width) booleans: the cells inside a zone of difficult terrain."""
    out = np.zeros((height, width), dtype=bool)
    for zone in zones:
        out |= zone_cells(zone, width, height)
    return out


def ground_cells(zones, width: int, height: int):
    """HA-6: (height, width) altitude of the ground of each cell, in metres: the highest zone over it, 0 elsewhere."""
    out = np.zeros((height, width))
    for zone in zones:
        out = np.where(zone_cells(zone, width, height), np.maximum(out, zone['height']), out)
    return out


def mask_text(mask) -> str:
    """One character per cell, row by row: `1` difficult, `0` not (like `vision.cells`)."""
    return (mask.astype(np.uint8) + ord('0')).tobytes().decode('ascii')


class WallsUpdate(Versioned):
    """Replaces the walls of the current map in one block: given (`walls`, an empty list removes them and everything
    is visible), or copied from a codex map of the universe (`source`: imported, detected or drawn in the Studio)."""
    walls: list[Wall] | None = Field(default=None, max_length=MAX_WALLS)
    # Lot 4: the lights of the map, replaced when given (with `source`, those of the codex map).
    lights: list[Light] | None = Field(default=None, max_length=MAX_LIGHTS)
    source: str | None = Field(default=None, pattern=r'^codex:map/' + REF + r'$', max_length=160)

    @model_validator(mode='after')
    def unique(self):
        if (self.walls is None) == (self.source is None):
            raise ValueError('Send walls or a codex map')
        if self.walls is not None:
            check_walls(self.walls)
        if self.lights is not None and self.source is not None:
            raise ValueError('A codex map brings its own lights')
        if self.lights is not None and len({light.id for light in self.lights}) != len(self.lights):
            raise ValueError('Duplicate light id')
        return self


def wall_json(wall: Wall) -> dict:
    """A wall as stored: without height when it has none (a map without heights keeps its exact shape)."""
    data = wall.model_dump(mode='json')
    if data['height'] is None:
        del data['height']
    return data


def check_walls(walls):
    if len({wall.id for wall in walls}) != len(walls):
        raise ValueError('Duplicate wall id')


def codex_lights(items) -> list:
    """Lights read from the codex, checked like the GM's own."""
    from pydantic import TypeAdapter, ValidationError
    from rpg_table.errors import TableError
    try:
        lights = TypeAdapter(list[Light]).validate_python(items)
        if len(lights) > MAX_LIGHTS or len({light.id for light in lights}) != len(lights):
            raise ValueError('Invalid lights')
    except (ValidationError, ValueError):
        raise TableError(422) from None
    return [light.model_dump(mode='json') for light in lights]


def codex_walls(items, wall_height=None) -> list:
    """Walls read from the codex, checked like the GM's own (a broken codex map is refused, never half applied). A wall
    without height takes the map's default, `wall_height` (MV-30)."""
    from pydantic import TypeAdapter, ValidationError
    from rpg_table.errors import TableError
    try:
        if wall_height is not None:
            items = [dict(item, height=item.get('height') or wall_height) if isinstance(item, dict) else item
                     for item in items]
        walls = TypeAdapter(list[Wall]).validate_python(items)
        if len(walls) > MAX_WALLS:
            raise ValueError('Too many walls')
        check_walls(walls)
    except (ValidationError, ValueError):
        raise TableError(422) from None
    return [wall_json(wall) for wall in walls]


class ExplorationEdit(Versioned):
    """MV-10: the GM reveals an area (explored: the map shows, never the creatures) or makes the party forget it."""
    action: Literal['reveal', 'reset']
    area: Rect | None = None
    characters: list[CHARACTER] | None = Field(default=None, max_length=20)


def map_key(state: dict) -> str:
    return state['map'].get('asset_ref') or 'none'


KEEP = object()


def feet_per_cell(grid: dict) -> float:
    """Light radii and darkvision are in feet (codex, rules); a grid in metres counts 1.5 m as 5 ft."""
    return grid['distance_per_cell'] * (1 if grid.get('unit', 'ft') == 'ft' else 10 / 3)


def eyes(index, token, levels, grid):
    """(visible, perceived level, clear) of a token; without lighting (None) everything in line of sight is bright."""
    if levels is None:
        from rpg_table.vision import sight
        mask = sight(index, token)
        return mask, np.where(mask, BRIGHT, DARK).astype(np.int8), mask
    return perceive(index, token, levels, feet_per_cell(grid), (token.get('senses') or {}).get('darkvision_ft'))


def party(state: dict) -> list:
    """Characters whose eyes count: public player-character tokens on the map."""
    return [t for t in state['tokens'] if t['source_ref'].startswith('characters:') and t['visibility'] == 'public']


class VisionStore:
    """Mixed into `Store`: same engine and lock. Caches are per process, written only through this class."""

    def init_vision(self):
        self.vision_lock = Lock()
        self.wall_index = {}     # (campaign, map key, width, height) -> (revision, Walls)
        self.move_index = {}     # (campaign, map key, width, height) -> (revision, Moves)
        self.wall_cache = {}     # (campaign, map key) -> (revision, walls) or None
        self.memory = {}         # (campaign, map key, character) -> (width, height, mask)
        self.last_view = {}      # (campaign, map key, role, subject) -> last view computed
        self.known = {}          # (campaign, map key) -> characters with a memory there
        self.vision_failed = set()
        self.light_cache = {}    # (campaign, map key) -> (revision, lights, ambiance) or None
        self.terrain_cache = {}  # (campaign, map key) -> (revision, zones) or None
        self.terrain_index = {}  # (campaign, map key, width, height) -> (revision, cells)
        self.elevation_cache = {}  # (campaign, map key) -> (revision, zones) or None
        self.elevation_index = {}  # (campaign, map key, width, height) -> (revision, ground)
        self.lighting_cache = OrderedDict()
        self.scene_cache = {}    # (campaign, map key) -> (revision, scene) or None
        self.scene_files = OrderedDict()  # sha256 -> (bytes, mime): the last files asked of the codex

    def forget_vision(self):
        """After a rolled back write: caches may hold walls or memory that were never stored."""
        with self.vision_lock:
            self.wall_cache.clear()
            self.wall_index.clear()
            self.move_index.clear()
            self.memory.clear()
            self.known.clear()
            self.last_view.clear()
            self.light_cache.clear()
            self.terrain_cache.clear()
            self.terrain_index.clear()
            self.elevation_cache.clear()
            self.elevation_index.clear()
            self.lighting_cache.clear()
            self.scene_cache.clear()

    # Walls -----------------------------------------------------------------------------------------------------
    def map_walls(self, campaign, key, db=None):
        """(revision, walls) of a map, or None without walls."""
        with self.vision_lock:
            if (campaign, key) in self.wall_cache:
                return self.wall_cache[(campaign, key)]
        if db is None:
            with Session(self.engine) as own:
                row = own.get(MapWalls, (campaign, key))
        else:
            row = db.get(MapWalls, (campaign, key))
        value = (row.revision, row.walls) if row and row.walls else None
        with self.vision_lock:
            self.wall_cache[(campaign, key)] = value
        return value

    def walls_index(self, campaign, state, db=None):
        key, grid = map_key(state), state['map']
        found = self.map_walls(campaign, key, db)
        if found is None:
            return None
        # A wall's height counts from the ground under it (HA-7): the index follows the altitude zones too.
        elevation = self.map_elevation(campaign, key, db)
        revision, walls = (found[0], elevation[0] if elevation else 0), found[1]
        cache_key = (campaign, key, grid['width'], grid['height'])
        with self.vision_lock:
            cached = self.wall_index.get(cache_key)
            if cached and cached[0] == revision:
                return cached[1]
        index = Walls(walls, grid['width'], grid['height'], self.ground_index(campaign, state, elevation))
        with self.vision_lock:
            self.wall_index[cache_key] = (revision, index)
        return index

    def route(self, campaign, state, token, x, y, subject=None, multiplier=2):
        """Lot 6 (MV-24 to MV-26): the shortest path of a token to (x, y) around the walls, `[[x, y], ...]`; None where
        nothing is checked: a map without walls, a token the GM lets through walls (MV-25), a destination off the map
        (refused by the move itself), a search too long. No way through: `409 move_blocked`.

        `subject`: a player. Their path only crosses the cells their characters know (explored or in view), the
        destination excepted (one step into the dark), and so does the verdict: neither a refusal nor a movement cost
        ever tells what lies beyond what they have seen (a room behind an undiscovered secret door). Vision failed with
        nothing computed yet: nothing is checked, the move is never blocked.

        Difficult terrain (CDC Mesure des distances, lot 4, MD-16): a step into it costs `multiplier`; the path goes
        around it when cheaper, on a map without walls too. A player only pays for the mud they know of. Returns
        `(path, movement cells)`."""
        from rpg_table.errors import TableError
        from rpg_table.pathing import Moves, TooLong, step_cost
        from rpg_table.vision import manual
        key, grid = map_key(state), state['map']
        found = self.map_walls(campaign, key)
        terrain = self.terrain_of(campaign, state)
        size = token.get('size', 1)
        if found is not None and token.get('through_walls'):
            found = None  # MV-25: through the walls, still slowed by the mud
        if found is None and terrain is None or not (0 <= x <= grid['width'] - size and 0 <= y <= grid['height'] - size):
            return None
        cache_key = (campaign, key, grid['width'], grid['height'], found is None)
        revision = found[0] if found else 0
        with self.vision_lock:
            cached = self.move_index.get(cache_key)
        if cached and cached[0] == revision:
            moves = cached[1]
        else:
            moves = Moves(found[1] if found else [], grid['width'], grid['height'])
            with self.vision_lock:
                self.move_index[cache_key] = (revision, moves)
        known = difficult = seen = None
        if subject is not None:
            fog = state.get('fog') or {}
            seen = manual(fog if isinstance(fog, dict) else {'hidden': fog}, grid['width'], grid['height'])
        if subject is not None and self.map_walls(campaign, key) is not None:
            view = self.vision_view(state, campaign, 'player', subject, remember=False)
            if not (view['visible'] | view['explored']).any():
                return None
            # MD-10: what the GM's fog hides again is unknown to the player too, as in their projection.
            known = (view['visible'] | view['explored']) & seen
        if terrain is not None:
            difficult = terrain[1]
            if subject is not None:
                # The player pays only for the mud they know: in view or explored, out of the GM's fog.
                difficult = difficult & seen & (known if known is not None else True)
        try:
            path = moves.route((token['x'], token['y']), (x, y), size, known if found else None, difficult, multiplier)
        except TooLong:
            return None
        if path is None:
            raise TableError(409, code='move_blocked')
        return path, step_cost(path, size, difficult, multiplier)

    def write_walls(self, db, campaign, state, walls):
        key = map_key(state)
        row = db.get(MapWalls, (campaign, key))
        if row is None:
            row = MapWalls(campaign_ref=campaign, map_key=key, walls=walls, revision=1)
        else:
            row.walls, row.revision = walls, row.revision + 1
        db.add(row)
        with self.vision_lock:
            self.wall_cache.pop((campaign, key), None)

    def walls_view(self, session_id, campaign):
        """GM read of the current map's walls (secrets and difficulties included), lights and ambiance."""
        state = self.current_state(session_id)
        found = self.map_walls(campaign, map_key(state))
        lit = self.map_lights(campaign, map_key(state))
        terrain = self.map_terrain(campaign, map_key(state))
        elevation = self.map_elevation(campaign, map_key(state))
        return {'map_key': map_key(state), 'revision': found[0] if found else 0, 'walls': found[1] if found else [],
                'lights': lit[1] if lit else [], 'ambiance': lit[2] if lit else None,
                'difficult_terrain': terrain[1] if terrain else [], 'elevation_zones': elevation[1] if elevation else []}

    def write_door(self, db, campaign, state, wall_id, **changes):
        """Lot 5: change one door of the current map (state, discovery); anything else than a door is refused."""
        from rpg_table.errors import TableError
        row = db.get(MapWalls, (campaign, map_key(state)))
        walls = list(row.walls) if row else []
        door = next((wall for wall in walls if wall['id'] == wall_id), None)
        if door is None or door.get('kind') != 'door':
            raise TableError(404)
        self.write_walls(db, campaign, state, [dict(wall, **changes) if wall['id'] == wall_id else wall for wall in walls])
        return dict(door, **changes)

    def door_of(self, campaign, state, wall_id):
        found = self.map_walls(campaign, map_key(state))
        return next((wall for wall in (found[1] if found else []) if wall['id'] == wall_id), None)

    # 3D scene (CDC Décors et cartes de combat en 3D, lot 2) -------------------------------------------------------
    def map_scene(self, campaign, key):
        """(revision, scene) of a map, or None for a 2D map."""
        with self.vision_lock:
            if (campaign, key) in self.scene_cache:
                return self.scene_cache[(campaign, key)]
        with Session(self.engine) as session:
            row = session.get(MapScene3D, (campaign, key))
        value = (row.revision, row.scene) if row else None
        with self.vision_lock:
            self.scene_cache[(campaign, key)] = value
        return value

    def write_scene(self, db, campaign, state, scene):
        """Copy of the 3D scene of a codex map (`walls.update`); None for a 2D map takes the previous scene away. The state
        the GM gave to the mobile elements of the same codex map is kept."""
        key = map_key(state)
        row = db.get(MapScene3D, (campaign, key))
        if scene is None:
            if row is not None:
                db.delete(row)
        else:
            if row is not None and row.scene.get('source') == scene['source']:
                scene['props'] = {k: v for k, v in row.scene.get('props', {}).items()
                                  if any(layer['element'] == k and layer['state'] == v for layer in scene['layers'])}
            if row is None:
                row = MapScene3D(campaign_ref=campaign, map_key=key, scene=scene, revision=0)
            row.scene, row.revision = scene, row.revision + 1
            db.add(row)
        with self.vision_lock:
            self.scene_cache.pop((campaign, key), None)

    def write_prop(self, db, campaign, state, element, value):
        """The GM gives a mobile element its state (DC-5); a door answers to its wall, an element of the GM to nobody."""
        from rpg_table.errors import TableError
        row = db.get(MapScene3D, (campaign, map_key(state)))
        if row is None:
            raise TableError(404)
        layers = [layer for layer in row.scene['layers'] if layer['element'] == element]
        if not layers or layers[0]['kind'] != 'prop' or not any(layer['state'] == value for layer in layers):
            raise TableError(422)
        row.scene = dict(row.scene, props=dict(row.scene.get('props', {}), **{element: value}))
        row.revision += 1
        db.add(row)
        with self.vision_lock:
            self.scene_cache.pop((campaign, map_key(state)), None)

    def scene_view(self, campaign, state, role, visible=None, explored=None):
        """`state.scene3d` of an audience, or None for a 2D map. The ambiance is the one the table's light uses (the GM's
        choice, else the game clock), the lights themselves stay calculated by the table (DC-6)."""
        from rpg_table import scene3d
        key, grid = map_key(state), state['map']
        found = self.map_scene(campaign, key)
        if found is None:
            return None
        lit = self.map_lights(campaign, key)
        setting = lit[2] if lit else None
        light = ambiance_of(None if setting in (None, 'clock') else setting, (state.get('clock') or {}).get('seconds', 0))
        walls = self.map_walls(campaign, key)
        return scene3d.view(found[1], walls[1] if walls else [], role, light, grid['width'], grid['height'], visible, explored)

    def safe_scene(self, campaign, state, role, visible=None, explored=None):
        """`scene_view` that never breaks the vision: a scene that cannot be read shows nothing 3D (the 2D map stays)."""
        try:
            return self.scene_view(campaign, state, role, visible, explored)
        except Exception as exc:
            log_event('scene3d_failed', '3D scene could not be read', 'ERROR', campaign_ref=campaign, error_type=type(exc).__name__)
            return None

    # Difficult terrain (CDC Mesure des distances, lot 4) -----------------------------------------------------------
    def map_terrain(self, campaign, key):
        """(revision, zones) of a map, or None without difficult terrain."""
        with self.vision_lock:
            if (campaign, key) in self.terrain_cache:
                return self.terrain_cache[(campaign, key)]
        with Session(self.engine) as session:
            row = session.get(MapTerrain, (campaign, key))
        value = (row.revision, row.zones) if row and row.zones else None
        with self.vision_lock:
            self.terrain_cache[(campaign, key)] = value
        return value

    def write_terrain(self, db, campaign, state, zones):
        key = map_key(state)
        row = db.get(MapTerrain, (campaign, key)) or MapTerrain(campaign_ref=campaign, map_key=key, zones=[], revision=0)
        row.zones, row.revision = zones, row.revision + 1
        db.add(row)
        with self.vision_lock:
            self.terrain_cache.pop((campaign, key), None)

    def terrain_of(self, campaign, state):
        """(zones, difficult cells) of the current map, or None without difficult terrain."""
        key, grid = map_key(state), state['map']
        found = self.map_terrain(campaign, key)
        if found is None:
            return None
        cache_key = (campaign, key, grid['width'], grid['height'])
        with self.vision_lock:
            cached = self.terrain_index.get(cache_key)
        if not cached or cached[0] != found[0]:
            cached = (found[0], terrain_cells(found[1], grid['width'], grid['height']))
            with self.vision_lock:
                self.terrain_index[cache_key] = cached
        return found[1], cached[1]

    # Altitude zones (CDC Hauteur et altitude, lot 3) -------------------------------------------------------------
    def map_elevation(self, campaign, key, db=None):
        """(revision, zones) of a map, or None without altitude zones; `db`: read inside that write (as `map_walls`)."""
        with self.vision_lock:
            if (campaign, key) in self.elevation_cache:
                return self.elevation_cache[(campaign, key)]
        with Session(self.engine) if db is None else _same(db) as session:
            row = session.get(MapElevation, (campaign, key))
        value = (row.revision, row.zones) if row and row.zones else None
        with self.vision_lock:
            self.elevation_cache[(campaign, key)] = value
        return value

    def write_elevation(self, db, campaign, state, zones):
        key = map_key(state)
        row = db.get(MapElevation, (campaign, key)) or MapElevation(campaign_ref=campaign, map_key=key, zones=[], revision=0)
        row.zones, row.revision = zones, row.revision + 1
        db.add(row)
        with self.vision_lock:
            self.elevation_cache.pop((campaign, key), None)

    def ground_index(self, campaign, state, found):
        """Altitude of the ground of every cell for these zones `(revision, zones)`, computed once per revision; None
        without zones."""
        if found is None:
            return None
        grid = state['map']
        cache_key = (campaign, map_key(state), grid['width'], grid['height'])
        with self.vision_lock:
            cached = self.elevation_index.get(cache_key)
        if not cached or cached[0] != found[0]:
            cached = (found[0], ground_cells(found[1], grid['width'], grid['height']))
            with self.vision_lock:
                self.elevation_index[cache_key] = cached
        return cached[1]

    def ground(self, campaign, state, x, y, size=1) -> float:
        """HA-6: altitude of the ground under a footprint at (x, y), in metres: its highest cell, 0 without zones."""
        ground = self.ground_index(campaign, state, self.map_elevation(campaign, map_key(state)))
        if ground is None:
            return 0
        cells = ground[max(0, y):y + size, max(0, x):x + size]
        return float(cells.max()) if cells.size else 0

    # Lights (lot 4) --------------------------------------------------------------------------------------------
    def map_lights(self, campaign, key, db=None):
        """(revision, lights, ambiance setting) of a map, or None when it has no lighting (lit everywhere)."""
        with self.vision_lock:
            if (campaign, key) in self.light_cache:
                return self.light_cache[(campaign, key)]
        with Session(self.engine) if db is None else _same(db) as session:
            row = session.get(MapLights, (campaign, key))
        value = (row.revision, row.lights, row.ambiance) if row and (row.lights or row.ambiance) else None
        with self.vision_lock:
            self.light_cache[(campaign, key)] = value
        return value

    def write_lights(self, db, campaign, state, *, lights=KEEP, ambiance=KEEP):
        key = map_key(state)
        row = db.get(MapLights, (campaign, key)) or MapLights(campaign_ref=campaign, map_key=key, lights=[], revision=0)
        if lights is not KEEP:
            row.lights = lights
        if ambiance is not KEEP:
            row.ambiance = ambiance
        row.revision += 1
        db.add(row)
        with self.vision_lock:
            self.light_cache.pop((campaign, key), None)

    def switch_light(self, db, campaign, state, light_id, on):
        """MV-16: the GM switches a light of the current map on or off; an unknown light is refused."""
        from rpg_table.errors import TableError
        row = db.get(MapLights, (campaign, map_key(state)))
        lights = list(row.lights) if row else []
        if not any(light['id'] == light_id for light in lights):
            raise TableError(404)
        self.write_lights(db, campaign, state, lights=[dict(light, on=on) if light['id'] == light_id else light
                                                       for light in lights])

    def lighting_of(self, campaign, state, index, db=None):
        """(light level of every cell, effective ambiance) of the current map; (None, None) without lighting."""
        found = self.map_lights(campaign, map_key(state), db)
        if found is None:
            return None, None
        _, lights, setting = found
        grid = state['map']
        ambiance = ambiance_of(None if setting in (None, 'clock') else setting, (state.get('clock') or {}).get('seconds', 0))
        sources = [(light['x'] * grid['width'], light['y'] * grid['height'], light['bright'], light['dim'])
                   for light in lights if light.get('on', True)]
        sources += [(*origin(token), token['light']['bright'], token['light']['dim'])
                    # A GM-only creature's light stays dark until the GM reveals it: it would show where it stands.
                    for token in state['tokens'] if (token.get('light') or {}).get('on') and token['visibility'] == 'public']
        cache_key = (index, ambiance, feet_per_cell(grid), tuple(sorted(sources)))
        with self.vision_lock:
            if cache_key in self.lighting_cache:
                self.lighting_cache.move_to_end(cache_key)
                return self.lighting_cache[cache_key], ambiance
        levels = lighting(index, [{'x': x, 'y': y, 'bright': b, 'dim': d} for x, y, b, d in sources], ambiance,
                          feet_per_cell(grid))
        levels.setflags(write=False)
        with self.vision_lock:
            self.lighting_cache[cache_key] = levels
            if len(self.lighting_cache) > 64:
                self.lighting_cache.popitem(last=False)
        return levels, ambiance

    def current_state(self, session_id):
        from rpg_table.store import PersistentState
        from rpg_table.state import State
        with self.lock, Session(self.engine) as db:
            record = db.get(PersistentState, session_id)
            return record.data if record else State().model_dump(mode='json')

    # Exploration -----------------------------------------------------------------------------------------------
    def remembered(self, campaign, key, width, height, characters, db=None):
        """Union of the explored cells of these characters (all characters of the map when None)."""
        result = np.zeros((height, width), dtype=bool)
        if characters is None:
            characters = self.characters_of(campaign, key, db)
        for ref in characters:
            mask = self.memory_of(campaign, key, ref, width, height, db)
            if mask is not None:
                result |= mask
        return result

    def characters_of(self, campaign, key, db=None):
        """Characters with a memory of this map (the party, for the TV); read once, then kept by `remember`."""
        with self.vision_lock:
            known = self.known.get((campaign, key))
        if known is None:
            with Session(self.engine) if db is None else _same(db) as session:
                known = set(session.exec(select(Exploration.character_ref).where(
                    Exploration.campaign_ref == campaign, Exploration.map_key == key)).all())
            with self.vision_lock:
                self.known[(campaign, key)] = known
        return sorted(known)

    def memory_of(self, campaign, key, ref, width, height, db=None):
        with self.vision_lock:
            cached = self.memory.get((campaign, key, ref))
        if cached is None:
            with Session(self.engine) if db is None else _same(db) as session:
                row = session.get(Exploration, (campaign, key, ref))
            cached = (row.width, row.height, unpack(row.cells, row.width, row.height)) if row else (0, 0, None)
            with self.vision_lock:
                self.memory[(campaign, key, ref)] = cached
        # A resized map starts a fresh memory: old cells no longer match the grid.
        return cached[2] if cached[:2] == (width, height) else None

    def remember(self, db, campaign, key, ref, mask):
        height, width = mask.shape
        row = db.get(Exploration, (campaign, key, ref))
        now = datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')
        if row is None:
            row = Exploration(campaign_ref=campaign, map_key=key, character_ref=ref, width=width, height=height,
                              cells=pack(mask), updated_at=now)
        else:
            row.width, row.height, row.cells, row.updated_at = width, height, pack(mask), now
        db.add(row)
        with self.vision_lock:
            self.memory[(campaign, key, ref)] = (width, height, mask)
            if (campaign, key) in self.known:
                self.known[(campaign, key)].add(ref)

    def explore(self, db, campaign, state):
        """After each change: every character on the map adds what it sees to its memory. Never fails the change."""
        try:
            index = self.walls_index(campaign, state, db)
            if index is None:
                return
            grid, key = state['map'], map_key(state)
            levels, _ = self.lighting_of(campaign, state, index, db)
            noticed = set()
            for token in party(state):
                seen, level, _ = eyes(index, token, levels, grid)
                before = self.memory_of(campaign, key, token['source_ref'], grid['width'], grid['height'], db)
                if before is None or np.any(seen & ~before):
                    self.remember(db, campaign, key, token['source_ref'], seen if before is None else before | seen)
                noticed |= self.notice(campaign, state, token, seen, level, db)
            if noticed:
                walls = self.map_walls(campaign, key, db)[1]
                self.write_walls(db, campaign, state, [dict(wall, discovered=True) if wall['id'] in noticed else wall
                                                       for wall in walls])
                log_event('secret_door_noticed', 'Secret door noticed by passive Perception', campaign_ref=campaign,
                          count=len(noticed))
            self.vision_failed.discard((campaign, map_key(state)))
        except Exception as exc:
            log_event('vision_failed', 'Vision computation failed', 'ERROR', campaign_ref=campaign,
                      error_type=type(exc).__name__)
            self.vision_failed.add((campaign, map_key(state)))

    def notice(self, campaign, state, token, seen, level, db=None):
        """MV-23: the passive Perception of a character near a secret door it can see (within 10 ft) is compared with
        the door's difficulty, like a hidden roll: nothing is said, the door simply becomes a known door. Dim light
        (as the character perceives it) costs 5 (disadvantage), darkness hides the door."""
        from rpg_table.doors import NOTICE_FT, around, distance
        from rpg_table.vision import DIM
        passive = (token.get('senses') or {}).get('passive_perception')
        if passive is None:
            return set()
        grid = state['map']
        width, height = grid['width'], grid['height']
        found = set()
        for wall in self.map_walls(campaign, map_key(state), db)[1]:
            if wall.get('kind') != 'door' or not wall.get('secret') or wall.get('discovered') or wall.get('dc') is None:
                continue
            if distance(token, wall, width, height) * feet_per_cell(grid) > NOTICE_FT:
                continue
            lit = [int(level[y, x]) for x, y in around(wall, width, height) if seen[y, x]]
            if lit and max(lit) > DARK and passive - (5 if max(lit) == DIM else 0) >= wall['dc']:
                found.add(wall['id'])
        return found

    def party_vision(self, session_id, campaign):
        """MV-29, for the AI GM (who sees everything): what each character of the party perceives, as its player
        receives it: its light, the creatures it sees or only spots (silhouette) and the doors it knows of; then every
        other creature with the best perception of the party (`perceived`: seen, spotted or None). `walls: false`: a
        map without walls, everything is visible as before."""
        from rpg_table.state import project_state
        from rpg_table.vision import LEVELS
        state = self.current_state(session_id)
        key, grid = map_key(state), state['map']
        index = self.walls_index(campaign, state)
        if index is None:
            return {'walls': False, 'characters': []}
        levels, ambiance = self.lighting_of(campaign, state, index)
        walls = self.map_walls(campaign, key)[1]
        real = {t['id']: t for t in state['tokens']}
        characters = []
        for token in party(state):
            seen, level, clear = eyes(index, token, levels, grid)
            ref = token['source_ref']
            explored = self.remembered(campaign, key, grid['width'], grid['height'], [ref]) | seen
            view = {'visible': seen, 'explored': explored, 'characters': {ref}, 'clear': clear, 'walls': walls,
                    'light': level if levels is not None else None, 'ambiance': ambiance}
            shown = project_state(state, 'player', view)
            size = token.get('size', 1)
            characters.append({
                'token_id': token['id'], 'character_ref': ref, 'name': token['name'],
                'light': LEVELS[int(level[token['y']:token['y'] + size, token['x']:token['x'] + size].max())],
                'creatures': [{'token_id': t['id'], 'name': real[t['id']]['name'], 'perception': t['perception'],
                               'identified': real[t['id']].get('identified', True), 'x': t['x'], 'y': t['y']}
                              for t in shown['tokens'] if t.get('perception') and t['id'] != token['id']],
                'doors': shown['vision'].get('doors', [])})
        # Every other creature of the map with the best perception the party has of it (None: unseen), for the
        # narration review of the AI GM (rpg-gm-agents: never narrate what no character perceives).
        best = {}
        for character in characters:
            for creature in character['creatures']:
                if best.get(creature['token_id']) != 'seen':
                    best[creature['token_id']] = creature['perception']
        creatures = [{'token_id': t['id'], 'source_ref': t['source_ref'], 'name': t['name'], 'perceived': best.get(t['id']),
                      'identified': t.get('identified', True), 'visibility': t['visibility']}
                     for t in state['tokens'] if not t['source_ref'].startswith('characters:')]
        return {'walls': True, 'ambiance': ambiance, 'characters': characters, 'creatures': creatures}

    def edit_exploration(self, db, campaign, state, command):
        grid, key = state['map'], map_key(state)
        width, height = grid['width'], grid['height']
        area = np.zeros((height, width), dtype=bool)
        if command.area is None:
            area[:, :] = True
        else:
            r = command.area
            area[r.y:r.y + r.h, r.x:r.x + r.w] = True
        if command.characters is not None:
            refs = command.characters
        else:
            refs = {t['source_ref'] for t in party(state)} | {row.character_ref for row in db.exec(select(Exploration).where(
                Exploration.campaign_ref == campaign, Exploration.map_key == key)).all()}
        for ref in sorted(refs):
            before = self.memory_of(campaign, key, ref, width, height, db)
            before = np.zeros((height, width), dtype=bool) if before is None else before
            self.remember(db, campaign, key, ref, before | area if command.action == 'reveal' else before & ~area)

    def party_drawing(self, campaign, state, index, levels):
        """Lot 7 (MV-9, MV-13): what the GM's semi-transparent clouds show: the party's cells (the TV's) over the
        real light of the whole map."""
        grid, key = state['map'], map_key(state)
        seen = np.zeros((grid['height'], grid['width']), dtype=bool)
        for token in party(state):
            seen |= eyes(index, token, levels, grid)[0]
        drawing = {'cells': cell_states(seen, self.remembered(campaign, key, grid['width'], grid['height'], None))}
        if levels is not None:
            drawing['light'] = (levels.astype(np.uint8) + ord('0')).tobytes().decode('ascii')
        return drawing

    # Projection ------------------------------------------------------------------------------------------------
    def vision_view(self, state, campaign, role, subject, remember=True, drawing=False):
        """What `project_state` needs for this audience, or None on a map without walls (everything visible).

        A player sees through the characters they control (MV-5, MV-6); the TV (no subject) through the whole party
        (MV-8); the GM sees everything (MV-9) and only learns whether the computation works. If it fails, players
        keep their last vision and the GM is told (`status: failed`); the turn goes on.

        `drawing`: a GM screen (lot 7), which also gets the party's cells and the light of every cell for its clouds;
        every other GM reader (rules, REST, MCP, history) does without them.

        `terrain` (CDC Mesure des distances, lot 4): the difficult terrain of the map, its zones for the GM only; on a
        map without walls, the view holds nothing else."""
        key = map_key(state)
        try:
            terrain = self.terrain_of(campaign, state)
        except Exception as exc:
            log_event('terrain_failed', 'Difficult terrain could not be read', 'ERROR', campaign_ref=campaign,
                      error_type=type(exc).__name__)
            terrain = None
        if terrain is not None:
            terrain = {'cells': terrain[1]} | ({'zones': terrain[0]} if role == 'gm' else {})
        scene = self.safe_scene(campaign, state, role)
        try:
            index = self.walls_index(campaign, state)
            if index is None:
                # No walls: no door either. A player gets the picture alone.
                return ({'terrain': terrain} if terrain is not None else {}) | ({'scene3d': scene} if scene else {}) or None
            levels, ambiance = self.lighting_of(campaign, state, index)
            grid = state['map']
            if role == 'gm':
                lit = self.map_lights(campaign, key)
                view = {'walls': len(self.map_walls(campaign, key)[1]),
                        'status': 'failed' if (campaign, key) in self.vision_failed else 'ok'} | (
                    {'ambiance': ambiance, 'ambiance_setting': lit[2]} if lit else {})
                if drawing:
                    try:
                        view |= self.party_drawing(campaign, state, index, levels)
                    except Exception as exc:
                        # Clouds the GM cannot draw: none, the map stays bare; the vision itself still works.
                        log_event('vision_drawing_failed', 'GM clouds could not be drawn', 'ERROR', campaign_ref=campaign,
                                  error_type=type(exc).__name__)
                return view | ({'terrain': terrain} if terrain else {}) | ({'scene3d': scene} if scene else {})
            viewers = [t for t in party(state) if subject is None or t.get('owner_sub') == subject]
            visible = np.zeros((grid['height'], grid['width']), dtype=bool)
            light = np.zeros((grid['height'], grid['width']), dtype=np.int8)
            clear = np.zeros((grid['height'], grid['width']), dtype=bool)
            for token in viewers:
                seen, level, sharp = eyes(index, token, levels, grid)
                visible |= seen
                clear |= sharp
                light = np.maximum(light, level)
            characters = None if subject is None else {t['source_ref'] for t in viewers}
            explored = self.remembered(campaign, key, grid['width'], grid['height'], characters)
            # `clear`: seen clearly (identified); visible in dim light only, without darkvision: a silhouette (MV-12).
            view = {'visible': visible, 'explored': explored, 'characters': characters, 'clear': clear,
                    'walls': self.map_walls(campaign, key)[1],
                    'light': light if levels is not None else None, 'ambiance': ambiance,
                    'failed': lambda: self.vision_failed.add((campaign, key))} | ({'terrain': terrain} if terrain else {})
            scene = self.safe_scene(campaign, state, role, visible, explored)
            if scene:
                view['scene3d'] = scene
            if remember:
                with self.vision_lock:
                    self.last_view[(campaign, key, role, subject)] = view
            return view
        except Exception as exc:
            log_event('vision_failed', 'Vision computation failed', 'ERROR', campaign_ref=campaign,
                      error_type=type(exc).__name__)
            self.vision_failed.add((campaign, key))
            if role == 'gm':
                return {'walls': None, 'status': 'failed'}
            with self.vision_lock:
                last = self.last_view.get((campaign, key, role, subject))
            if last is not None and last['visible'].shape == (state['map']['height'], state['map']['width']):
                return last
            # Nothing computed yet: nothing is shown rather than everything.
            empty = np.zeros((state['map']['height'], state['map']['width']), dtype=bool)
            return {'visible': empty, 'explored': empty, 'characters': set()}


class _same:
    """Reuse the caller's open session as a context manager without closing it."""
    def __init__(self, db):
        self.db = db

    def __enter__(self):
        return self.db

    def __exit__(self, *exc):
        return False


class Audience:
    """One audience of a session (a player, the TV, the GM) for `project_event`: its view of any state, and the
    creatures of the current state it does not perceive, which no other event may name to it (MV-27)."""

    def __init__(self, store, session_id, campaign, role, subject, history=False):
        self.store, self.session_id, self.campaign, self.role, self.subject = store, session_id, campaign, role, subject
        self.history = history

    def view(self, state):
        # A past state never becomes the "last vision" kept when the computation fails.
        # Only a live screen draws the GM's clouds; the history never does.
        return self.store.vision_view(state, self.campaign, self.role, self.subject, remember=not self.history,
                                      drawing=not self.history)

    def unseen(self, state=None):
        if self.role == 'gm':
            return set()
        from rpg_table.state import project_state
        state = state if state is not None else self.store.current_state(self.session_id)
        view = self.view(state)
        if view is None or 'visible' not in view:  # no walls (difficult terrain alone hides nothing)
            return set()
        shown = {t['id'] for t in project_state(state, self.role, view)['tokens']}
        return {t['id'] for t in state['tokens']} - shown
