"""Walls of the table's maps and exploration memory (CDC Murs, portes, vision et éclairage, lot 3).

Walls are GM data, never part of the state sent to players: they live in their own table, per campaign and map image,
so a door opened in one session is still open in the next. The exploration (MV-7) is kept per character and map, from
one session to the next. Visibility itself is computed, never stored (`vision.py`).
"""
from datetime import datetime, timezone
import logging
from threading import Lock
from typing import Annotated, Literal

import numpy as np
from pydantic import Field, StrictBool, StrictInt, StringConstraints, model_validator
from sqlalchemy import Column, JSON
from sqlmodel import SQLModel, Field as Db, Session, select

from rpg_table.battlemap import Versioned
from rpg_table.schemas import Strict
from rpg_table.state import REF, Rect
from rpg_table.vision import Walls, pack, sight, unpack

log = logging.getLogger('rpg_table.vision')
MAX_WALLS = 5000
CHARACTER = Annotated[str, StringConstraints(pattern=r'^characters:character/' + REF + r'$', max_length=160)]


class MapWalls(SQLModel, table=True):
    """Walls of one map of a campaign, as rpg-codex stores them (`docs/walls.md` there)."""
    campaign_ref: str = Db(primary_key=True)
    map_key: str = Db(primary_key=True)
    walls: list = Db(sa_column=Column(JSON, nullable=False))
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

    @model_validator(mode='after')
    def consistent(self):
        if self.c[:2] == self.c[2:]:
            raise ValueError('A wall needs two distinct ends')
        if self.kind != 'door' and self.door is not None:
            raise ValueError('Only a door is open, closed or locked')
        if self.kind == 'door' and self.door is None:
            self.door = 'closed'
        return self


class WallsUpdate(Versioned):
    """Replaces the walls of the current map in one block: given (`walls`, an empty list removes them and everything
    is visible), or copied from a codex map of the universe (`source`: imported, detected or drawn in the Studio)."""
    walls: list[Wall] | None = Field(default=None, max_length=MAX_WALLS)
    source: str | None = Field(default=None, pattern=r'^codex:map/' + REF + r'$', max_length=160)

    @model_validator(mode='after')
    def unique(self):
        if (self.walls is None) == (self.source is None):
            raise ValueError('Send walls or a codex map')
        if self.walls is not None:
            check_walls(self.walls)
        return self


def check_walls(walls):
    if len({wall.id for wall in walls}) != len(walls):
        raise ValueError('Duplicate wall id')


def codex_walls(items) -> list:
    """Walls read from the codex, checked like the GM's own (a broken codex map is refused, never half applied)."""
    from pydantic import TypeAdapter, ValidationError
    from rpg_table.errors import TableError
    try:
        walls = TypeAdapter(list[Wall]).validate_python(items)
        if len(walls) > MAX_WALLS:
            raise ValueError('Too many walls')
        check_walls(walls)
    except (ValidationError, ValueError):
        raise TableError(422) from None
    return [wall.model_dump(mode='json') for wall in walls]


class ExplorationEdit(Versioned):
    """MV-10: the GM reveals an area (explored: the map shows, never the creatures) or makes the party forget it."""
    action: Literal['reveal', 'reset']
    area: Rect | None = None
    characters: list[CHARACTER] | None = Field(default=None, max_length=20)


def map_key(state: dict) -> str:
    return state['map'].get('asset_ref') or 'none'


def party(state: dict) -> list:
    """Characters whose eyes count: public player-character tokens on the map."""
    return [t for t in state['tokens'] if t['source_ref'].startswith('characters:') and t['visibility'] == 'public']


class VisionStore:
    """Mixed into `Store`: same engine and lock. Caches are per process, written only through this class."""

    def init_vision(self):
        self.vision_lock = Lock()
        self.wall_index = {}     # (campaign, map key, width, height) -> (revision, Walls)
        self.wall_cache = {}     # (campaign, map key) -> (revision, walls) or None
        self.memory = {}         # (campaign, map key, character) -> (width, height, mask)
        self.last_view = {}      # (campaign, map key, role, subject) -> last view computed
        self.known = {}          # (campaign, map key) -> characters with a memory there
        self.vision_failed = set()

    def forget_vision(self):
        """After a rolled back write: caches may hold walls or memory that were never stored."""
        with self.vision_lock:
            self.wall_cache.clear()
            self.wall_index.clear()
            self.memory.clear()
            self.known.clear()
            self.last_view.clear()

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
        revision, walls = found
        cache_key = (campaign, key, grid['width'], grid['height'])
        with self.vision_lock:
            cached = self.wall_index.get(cache_key)
            if cached and cached[0] == revision:
                return cached[1]
        index = Walls(walls, grid['width'], grid['height'])
        with self.vision_lock:
            self.wall_index[cache_key] = (revision, index)
        return index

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
        """GM read of the current map's walls (secrets and difficulties included)."""
        state = self.current_state(session_id)
        found = self.map_walls(campaign, map_key(state))
        return {'map_key': map_key(state), 'revision': found[0] if found else 0, 'walls': found[1] if found else []}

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
            for token in party(state):
                seen = sight(index, token)
                before = self.memory_of(campaign, key, token['source_ref'], grid['width'], grid['height'], db)
                if before is None or np.any(seen & ~before):
                    self.remember(db, campaign, key, token['source_ref'], seen if before is None else before | seen)
            self.vision_failed.discard((campaign, map_key(state)))
        except Exception:
            log.exception('vision_failed', extra={'campaign_ref': campaign})
            self.vision_failed.add((campaign, map_key(state)))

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

    # Projection ------------------------------------------------------------------------------------------------
    def vision_view(self, state, campaign, role, subject, remember=True):
        """What `project_state` needs for this audience, or None on a map without walls (everything visible).

        A player sees through the characters they control (MV-5, MV-6); the TV (no subject) through the whole party
        (MV-8); the GM sees everything (MV-9) and only learns whether the computation works. If it fails, players
        keep their last vision and the GM is told (`status: failed`); the turn goes on."""
        key = map_key(state)
        try:
            index = self.walls_index(campaign, state)
            if index is None:
                return None
            if role == 'gm':
                return {'walls': len(self.map_walls(campaign, key)[1]),
                        'status': 'failed' if (campaign, key) in self.vision_failed else 'ok'}
            grid = state['map']
            viewers = [t for t in party(state) if subject is None or t.get('owner_sub') == subject]
            visible = np.zeros((grid['height'], grid['width']), dtype=bool)
            for token in viewers:
                visible |= sight(index, token)
            characters = None if subject is None else {t['source_ref'] for t in viewers}
            explored = self.remembered(campaign, key, grid['width'], grid['height'], characters)
            view = {'visible': visible, 'explored': explored, 'characters': characters,
                    'failed': lambda: self.vision_failed.add((campaign, key))}
            if remember:
                with self.vision_lock:
                    self.last_view[(campaign, key, role, subject)] = view
            return view
        except Exception:
            log.exception('vision_failed', extra={'campaign_ref': campaign})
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
        return self.store.vision_view(state, self.campaign, self.role, self.subject, remember=not self.history)

    def unseen(self, state=None):
        if self.role == 'gm':
            return set()
        from rpg_table.state import project_state
        state = state if state is not None else self.store.current_state(self.session_id)
        view = self.view(state)
        if view is None:
            return set()
        shown = {t['id'] for t in project_state(state, self.role, view)['tokens']}
        return {t['id'] for t in state['tokens']} - shown
