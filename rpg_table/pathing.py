"""Movement through walls (CDC Murs, portes, vision et éclairage, lot 6, MV-24 to MV-26).

Walls, windows and closed or locked doors (secret or not) block the passage; an open door does not (MV-4, MV-19). A
token moves from cell to cell (eight neighbours, a diagonal counts one cell as in the SRD 5.2.1 grid rules): a step is
free when the segment between the two cell centres crosses no blocking wall, with the same geometry as the line of
sight (`vision.py`: fractions of the image stretched over the grid, wall ends closed). A large token needs every cell
of its footprint to step freely and no wall inside its footprint. The proposed path is the shortest one (A*).

Difficult terrain (CDC Mesure des distances, lot 4, MD-16): a step into a position whose footprint touches a cell of
difficult terrain costs the rules' multiplier (twice in the SRD 5.2.1); the cheapest path goes around the mud when that
is shorter, and a move costs what it spends.
"""
import heapq

import numpy as np

from rpg_table.vision import JOINT, TINY

# Bound of one search (positions expanded): a long search on a big map neither blocks nor slows the table.
LIMIT = 12000
STEPS = ((1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, 1), (1, -1), (-1, -1))
# Among paths of the same length, a tiny surcharge per diagonal keeps the straightest one.
DIAGONAL = 1 + 1e-6


class TooLong(Exception):
    """The search went beyond `LIMIT` positions: no verdict."""


def blocks_move(wall: dict) -> bool:
    """MV-4, MV-19, MV-24: only an open door lets a token through; a window stops it like a wall."""
    return not (wall.get('kind') == 'door' and wall.get('door') == 'open')


class Moves:
    """Free steps of one map: `free[d][y, x]` is true when step `STEPS[d]` from cell (x, y) stays on the map and
    crosses no blocking wall. Each wall is tested only against the steps around it."""

    def __init__(self, walls, width: int, height: int):
        self.width, self.height = width, height
        self.free = np.ones((len(STEPS), height, width), dtype=bool)
        for d, (dx, dy) in enumerate(STEPS):
            if dx:
                self.free[d][:, -1 if dx > 0 else 0] = False
            if dy:
                self.free[d][-1 if dy > 0 else 0, :] = False
        rows = [w['c'] for w in walls if blocks_move(w)]
        if rows:
            self._block(np.array(rows, dtype=float).reshape(-1, 4) * [width, height, width, height])
        self.sizes = {}

    def _block(self, segments):
        # Every cell whose steps may reach a wall: its bounding box in cells, one cell wider on each side.
        x0 = np.clip(np.floor(np.minimum(segments[:, 0], segments[:, 2])).astype(int) - 1, 0, self.width - 1)
        x1 = np.clip(np.floor(np.maximum(segments[:, 0], segments[:, 2])).astype(int) + 1, 0, self.width - 1)
        y0 = np.clip(np.floor(np.minimum(segments[:, 1], segments[:, 3])).astype(int) - 1, 0, self.height - 1)
        y1 = np.clip(np.floor(np.maximum(segments[:, 1], segments[:, 3])).astype(int) + 1, 0, self.height - 1)
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        count = bw * bh
        wall = np.repeat(np.arange(len(segments)), count)
        offset = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        cx, cy = x0[wall] + offset % bw[wall], y0[wall] + offset // bw[wall]
        seg = segments[wall]
        px, py = seg[:, 0] - (cx + .5), seg[:, 1] - (cy + .5)
        ex, ey = seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1]
        for d, (dx, dy) in enumerate(STEPS):
            denom = dx * ey - dy * ex
            with np.errstate(divide='ignore', invalid='ignore'):
                t = (px * ey - py * ex) / denom
                s = (px * dy - py * dx) / denom
            # A wall through a cell centre is met at the end of the step into that cell: it counts there, so the
            # cell cannot be crossed (stepping out of it, met at the start, stays free).
            hit = (np.abs(denom) > TINY) & (t > 1e-9) & (t <= 1 + 1e-9) & (s >= -JOINT) & (s <= 1 + JOINT)
            self.free[d][cy[hit], cx[hit]] = False

    def _allowed(self, size):
        """For a token of this size: (columns, steps), `steps[d]` the flat positions (top-left of the footprint)
        from which step d leads to a position where the whole footprint stands, wall-free inside."""
        if size in self.sizes:
            return self.sizes[size]
        w, h = self.width - size + 1, self.height - size + 1
        if w <= 0 or h <= 0:
            self.sizes[size] = (0, [b''] * len(STEPS))
            return self.sizes[size]
        def every(mask, cells):
            out = np.ones((h, w), dtype=bool)
            for i, j in cells:
                out &= mask[j:j + h, i:i + w]
            return out
        footprint = [(i, j) for i in range(size) for j in range(size)]
        whole = every(self.free[0], [(i, j) for i, j in footprint if i < size - 1]) & \
            every(self.free[1], [(i, j) for i, j in footprint if j < size - 1])
        steps = []
        for d, (dx, dy) in enumerate(STEPS):
            ok = every(self.free[d], footprint)
            # The destination footprint must be whole too (and on the map: off-map steps are never free).
            target = np.zeros((h, w), dtype=bool)
            ys, xs = slice(max(0, -dy), h - max(0, dy)), slice(max(0, -dx), w - max(0, dx))
            target[ys, xs] = whole[max(0, dy):h - max(0, -dy), max(0, dx):w - max(0, -dx)]
            steps.append((ok & target).ravel().tobytes())
        self.sizes[size] = (w, steps)
        return self.sizes[size]

    def route(self, start, goal, size: int = 1, known=None, difficult=None, multiplier=2):
        """MV-26: the shortest path from `start` to `goal` (top-left cells of the footprint), `[[x, y], ...]` both
        included, or None when walls close every way. `known` (cells, (height, width) booleans): a player plans only
        through the cells their characters know (explored or in view), so a path never shows what lies beyond; the
        destination itself may be unknown (one step into the dark). `difficult` (cells, (height, width) booleans): a
        step into it costs `multiplier`. Beyond `LIMIT` positions: `TooLong`."""
        w, steps = self._allowed(size)
        h = self.height - size + 1
        (sx, sy), (gx, gy) = start, goal
        if not (0 <= gx < w and 0 <= gy < h and 0 <= sx < w and 0 <= sy < h):
            return None
        if (sx, sy) == (gx, gy):
            return [[sx, sy]]
        passable = None
        if known is not None:
            k = np.ones((h, w), dtype=bool)
            for i in range(size):
                for j in range(size):
                    k &= known[j:j + h, i:i + w]
            passable = k.ravel().tobytes()
        rough = footprints(difficult, size, w, h).ravel().tobytes() if difficult is not None and difficult.any() else None
        floor = min(1, multiplier) if rough is not None else 1
        begin, end = sy * w + sx, gy * w + gx
        cost = {begin: 0.0}
        came = {}
        heap = [(0.0, begin)]
        expanded = 0
        while heap:
            _, node = heapq.heappop(heap)
            expanded += 1
            if expanded > LIMIT:
                raise TooLong()
            if node == end:
                path = [node]
                while node in came:
                    node = came[node]
                    path.append(node)
                return [[n % w, n // w] for n in reversed(path)]
            x, y, here = node % w, node // w, cost[node]
            for d, (dx, dy) in enumerate(STEPS):
                if not steps[d][node]:
                    continue
                nxt = node + dy * w + dx
                if passable is not None and nxt != end and not passable[nxt]:
                    continue
                value = here + (DIAGONAL if dx and dy else 1) * (multiplier if rough is not None and rough[nxt] else 1)
                if value < cost.get(nxt, float('inf')):
                    cost[nxt], came[nxt] = value, node
                    ax, ay = abs(gx - x - dx), abs(gy - y - dy)
                    # A house rule may make difficult terrain cheaper than a step: the estimate stays below the true cost.
                    heapq.heappush(heap, (value + floor * (max(ax, ay) + (DIAGONAL - 1) * min(ax, ay)), nxt))
        return None


def footprints(cells, size, w, h):
    """(h, w) booleans: the positions (top-left of a footprint of `size`) where the footprint touches a true cell."""
    out = np.zeros((h, w), dtype=bool)
    for i in range(size):
        for j in range(size):
            out |= cells[j:j + h, i:i + w]
    return out


def step_cost(path, size, difficult, multiplier):
    """Cells of movement a path spends: one per step, `multiplier` for a step into difficult terrain (MD-16)."""
    if difficult is None or not difficult.any():
        return len(path) - 1
    height, width = difficult.shape
    rough = footprints(difficult, size, width - size + 1, height - size + 1)
    return sum(multiplier if rough[y, x] else 1 for x, y in path[1:])
