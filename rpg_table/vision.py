"""Server-side vision (CDC Murs, portes, vision et éclairage, lot 3, MV-5): what a token sees on the grid.

Walls come from the codex map (`docs/walls.md` of rpg-codex): segments in fractions of the map image, which is
stretched over the grid. A cell is seen when the segment from the centre of the viewer's footprint to the centre of
the cell crosses no wall that blocks the view (a wall, a closed or locked door; never a window nor an open door).

The visibility polygon is computed by an angular sweep. Seen from the viewer, the nearest wall can only change at a
wall endpoint or where two walls cross: between two such events it is the wall hit by a ray cast in the middle of the
interval. A cell is then tested against that wall and the walls of the two neighbouring intervals (a cell on a
boundary may be hidden by either side) instead of every wall (numpy, a few milliseconds per viewer).
Light and darkvision (lot 4) will narrow this line of sight; `sight` is the extension point.
"""
from collections import OrderedDict
from threading import Lock

import numpy as np

# Walls are closed at their ends by this fraction of their length, so joined walls leave no gap at the joint.
JOINT = 1e-6
TINY = 1e-12
NUDGE = 1e-3
CHUNK = 512


def blocks_sight(wall: dict) -> bool:
    """MV-4, MV-19: a window and an open door let the view through; walls and closed or locked doors stop it."""
    if wall.get('kind') == 'window':
        return False
    return not (wall.get('kind') == 'door' and wall.get('door') == 'open')


class Walls:
    """Sight-blocking segments of one map in cell units, with their sweep events computed once."""

    def __init__(self, walls, width: int, height: int):
        self.width, self.height = width, height
        rows = [w['c'] for w in walls if blocks_sight(w)]
        self.segments = np.array(rows, dtype=float).reshape(-1, 4) * [width, height, width, height]
        self.events = self._events()
        self.cache = OrderedDict()
        self.lock = Lock()

    def _events(self):
        """Wall endpoints and crossings, where the nearest wall seen along a ray may change."""
        if not len(self.segments):
            return np.zeros((0, 2))
        points = [self.segments[:, :2], self.segments[:, 2:]]
        p, e = self.segments[:, :2], self.segments[:, 2:] - self.segments[:, :2]
        for start in range(0, len(p), CHUNK):
            a, ea = p[start:start + CHUNK, None, :], e[start:start + CHUNK, None, :]
            denom = ea[..., 0] * e[None, :, 1] - ea[..., 1] * e[None, :, 0]
            w = p[None, :, :] - a
            with np.errstate(divide='ignore', invalid='ignore'):
                s = (w[..., 0] * e[None, :, 1] - w[..., 1] * e[None, :, 0]) / denom
                u = (w[..., 0] * ea[..., 1] - w[..., 1] * ea[..., 0]) / denom
            cross = (np.abs(denom) > TINY) & (s > 0) & (s < 1) & (u > 0) & (u < 1)
            rows, _ = np.nonzero(cross)
            if len(rows):
                points.append(a[rows, 0, :] + s[cross][:, None] * ea[rows, 0, :])
        return np.unique(np.round(np.concatenate(points), 9), axis=0)

    def los(self, x: float, y: float) -> np.ndarray:
        """Boolean (height, width) mask of the cells whose centre is in line of sight of the point (x, y)."""
        key = (round(x, 6), round(y, 6))
        with self.lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                return self.cache[key]
        mask = self._los(x, y)
        mask.setflags(write=False)
        with self.lock:
            self.cache[key] = mask
            if len(self.cache) > 256:
                self.cache.popitem(last=False)
        return mask

    def _los(self, ox, oy):
        ys, xs = np.mgrid[0:self.height, 0:self.width]
        cx, cy = xs.ravel() + .5, ys.ravel() + .5
        if not len(self.segments):
            return np.ones((self.height, self.width), dtype=bool)
        bounds = np.unique(np.arctan2(self.events[:, 1] - oy, self.events[:, 0] - ox))
        # One ray in the middle of each angular interval between two events (the last one wraps around).
        middles = (bounds + np.append(bounds[1:], bounds[0] + 2 * np.pi)) / 2
        hit = self._nearest(ox, oy, np.cos(middles), np.sin(middles))
        theta = np.arctan2(cy - oy, cx - ox)
        interval = (np.searchsorted(bounds, theta, side='right') - 1) % len(bounds)
        blocked = np.zeros(len(cx), dtype=bool)
        # A cell on an interval boundary may be hidden by the wall of either side.
        for shift in (-1, 0, 1):
            wall = hit[(interval + shift) % len(bounds)]
            known = wall >= 0
            blocked[known] |= self._crosses(ox, oy, cx[known] - ox, cy[known] - oy, self.segments[wall[known]])
        return ~blocked.reshape(self.height, self.width)

    def _nearest(self, ox, oy, dx, dy):
        """Index of the first wall hit by each ray from (ox, oy), or -1."""
        p, e = self.segments[:, :2], self.segments[:, 2:] - self.segments[:, :2]
        wx, wy = p[:, 0] - ox, p[:, 1] - oy
        result = np.full(len(dx), -1)
        for start in range(0, len(dx), CHUNK):
            rx, ry = dx[start:start + CHUNK, None], dy[start:start + CHUNK, None]
            denom = rx * e[None, :, 1] - ry * e[None, :, 0]
            with np.errstate(divide='ignore', invalid='ignore'):
                t = (wx * e[:, 1] - wy * e[:, 0])[None, :] / denom
                s = (wx[None, :] * ry - wy[None, :] * rx) / denom
            valid = (np.abs(denom) > TINY) & (t > 0) & (s >= 0) & (s <= 1)
            t = np.where(valid, t, np.inf)
            nearest = np.argmin(t, axis=1)
            found = np.isfinite(t[np.arange(len(nearest)), nearest])
            result[start:start + CHUNK] = np.where(found, nearest, -1)
        return result

    @staticmethod
    def _crosses(ox, oy, dx, dy, segment):
        """Does the sight line (ox, oy) -> (ox + dx, oy + dy) cross the wall, strictly between its two ends?"""
        px, py = segment[:, 0] - ox, segment[:, 1] - oy
        ex, ey = segment[:, 2] - segment[:, 0], segment[:, 3] - segment[:, 1]
        denom = dx * ey - dy * ex
        with np.errstate(divide='ignore', invalid='ignore'):
            t = (px * ey - py * ex) / denom
            s = (px * dy - py * dx) / denom
        return (np.abs(denom) > TINY) & (t > 1e-9) & (t < 1 - 1e-9) & (s >= -JOINT) & (s <= 1 + JOINT)


def origin(token: dict):
    """Centre of the footprint, nudged off the grid lines: the centre of a 2 x 2 token is a grid corner, and a wall
    drawn along that line must still hide one side from it."""
    size = token.get('size', 1)
    return token['x'] + size / 2 + NUDGE, token['y'] + size / 2 + 2 * NUDGE


def sight(walls: Walls, token: dict) -> np.ndarray:
    """Cells a token sees: line of sight from the centre of its footprint, plus the footprint itself.

    Lot 4 (light, darkvision) narrows this mask; until then the view is limited by walls only."""
    mask = walls.los(*origin(token)).copy()
    size = token.get('size', 1)
    mask[token['y']:token['y'] + size, token['x']:token['x'] + size] = True
    return mask


def manual(fog: dict, width: int, height: int) -> np.ndarray:
    """Cells the GM's own fog tools leave open (`state.cell_fogged` for every cell): they still apply over the vision."""
    mask = np.full((height, width), not fog.get('enabled'), dtype=bool)
    if fog.get('enabled'):
        for r in fog.get('revealed', []):
            mask[r['y']:r['y'] + r['h'], r['x']:r['x'] + r['w']] = True
    for r in fog.get('hidden', []):
        mask[r['y']:r['y'] + r['h'], r['x']:r['x'] + r['w']] = False
    return mask


def cell_states(visible: np.ndarray, explored: np.ndarray) -> str:
    """MV-11 for the renderer: one character per cell, row by row: 0 unexplored, 1 explored out of sight, 2 visible."""
    states = np.where(visible, 2, np.where(explored, 1, 0)).astype(np.uint8) + ord('0')
    return states.tobytes().decode('ascii')


def pack(mask: np.ndarray) -> str:
    from base64 import b64encode
    return b64encode(np.packbits(mask.ravel()).tobytes()).decode('ascii')


def unpack(data: str, width: int, height: int) -> np.ndarray:
    from base64 import b64decode
    bits = np.unpackbits(np.frombuffer(b64decode(data), dtype=np.uint8), count=width * height)
    return bits.astype(bool).reshape(height, width)
