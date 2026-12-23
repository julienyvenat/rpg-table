"""MV-26b (CDC Murs, portes, vision et éclairage v1.2, lot 6): the A* of the table (`rpg_table/pathing.py`) against
recast-navigation-js (MIT) on three cases: a big map (speed), a large or huge creature that does not pass everywhere,
a move off the grid. A bench only: recast is never a dependency of the service.

    cd scripts/bench-trajet && npm ci && cd ../.. && python scripts/bench-trajet/bench.py

Writes the cases to `cas.json`, runs `bench.mjs` (recast) on them and prints the two sets of results side by side.
Conclusions: `docs/trajet-comparaison.md`.
"""
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))

import rpg_table.pathing as pathing  # noqa: E402
from rpg_table.pathing import Moves, TooLong  # noqa: E402

RUNS = 5


def walls_of(segments, width, height):
    """Walls in the table's format: segment ends as fractions of the map."""
    return [{'kind': 'wall', 'c': [x1 / width, y1 / height, x2 / width, y2 / height]}
            for x1, y1, x2, y2 in segments]


def rooms(width, height, room, rng):
    """A dungeon of `room`-cell square rooms; each inner wall keeps a 2-cell doorway at a random place."""
    segments = []
    for x in range(room, width, room):
        for y in range(0, height, room):
            door = y + rng.randrange(1, room - 2)
            segments += [(x, y, x, door), (x, door + 2, x, min(y + room, height))]
    for y in range(room, height, room):
        for x in range(0, width, room):
            door = x + rng.randrange(1, room - 2)
            segments += [(x, y, door, y), (door + 2, y, min(x + room, width), y)]
    return segments


def cases():
    rng = random.Random(464)
    out = []
    # 1. Big maps: rooms and doorways, corner to corner.
    for side in (60, 120, 200):
        out.append({'case': 'grande_carte', 'name': f'{side}x{side}', 'width': side, 'height': side,
                    'segments': rooms(side, side, 10, rng), 'size': 1, 'start': [1, 1],
                    'goal': [side - 2, side - 2]})
    # The worst search: the destination is walled in, every reachable position is visited before saying so.
    closed = rooms(200, 200, 10, rng) + [(190, 190, 200, 190), (190, 190, 190, 200)]
    out.append({'case': 'grande_carte', 'name': '200x200, arrivée fermée', 'width': 200, 'height': 200,
                'segments': closed, 'size': 1, 'start': [1, 1], 'goal': [198, 198]})
    # 2. Large (2), huge (3) and gargantuan (4) creatures through a gap of 1 to 4 cells in a wall across the map.
    for gap in (1, 2, 3, 4):
        top = 10 - gap // 2
        segments = [(20, 0, 20, top), (20, top + gap, 20, 20)]
        for size in (1, 2, 3, 4):
            out.append({'case': 'grande_creature', 'name': f'passage {gap}, taille {size}', 'width': 40, 'height': 20,
                        'segments': segments, 'size': size, 'gap': gap, 'start': [5, 10 - size // 2],
                        'goal': [34 - size, 10 - size // 2]})
    # 3. Off the grid: an open hall with slanted walls and pillars, random trips.
    segments = [(10, 10, 25, 22), (35, 5, 45, 30), (15, 40, 40, 35), (50, 45, 52, 58)]
    for cx, cy in ((30, 30), (20, 50), (48, 15)):
        segments += [(cx, cy, cx + 3, cy), (cx + 3, cy, cx + 3, cy + 3), (cx + 3, cy + 3, cx, cy + 3), (cx, cy + 3, cx, cy)]
    for i in range(10):
        start = [rng.randrange(60), rng.randrange(60)]
        goal = [rng.randrange(60), rng.randrange(60)]
        out.append({'case': 'hors_grille', 'name': f'trajet {i + 1}', 'width': 60, 'height': 60,
                    'segments': segments, 'size': 1, 'start': start, 'goal': goal})
    return out


def length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def astar(case):
    walls = walls_of(case['segments'], case['width'], case['height'])
    build, query, path, verdict = [], [], None, None
    for _ in range(RUNS):
        t = time.perf_counter()
        moves = Moves(walls, case['width'], case['height'])
        build.append(time.perf_counter() - t)
        t = time.perf_counter()
        try:
            path = moves.route(tuple(case['start']), tuple(case['goal']), case['size'])
            verdict = 'chemin' if path else 'bloqué'
        except TooLong:
            path, verdict = None, 'trop long'
        query.append(time.perf_counter() - t)
    out = {'build_ms': 1000 * min(build), 'query_ms': 1000 * min(query), 'verdict': verdict}
    if verdict == 'trop long':
        # The same search without the bound of the service: its true cost.
        saved, pathing.LIMIT = pathing.LIMIT, 10 ** 9
        try:
            t = time.perf_counter()
            path = Moves(walls, case['width'], case['height']).route(tuple(case['start']), tuple(case['goal']), case['size'])
            out['unbounded_ms'] = 1000 * (time.perf_counter() - t)
        finally:
            pathing.LIMIT = saved
    if path:
        half = case['size'] / 2
        out['cells'] = len(path) - 1
        out['length'] = length([(x + half, y + half) for x, y in path])
    return out


def main():
    all_cases = cases()
    (HERE / 'cas.json').write_text(json.dumps(all_cases))
    recast = json.loads(subprocess.run(['node', str(HERE / 'bench.mjs'), str(HERE / 'cas.json')], check=True,
                                       capture_output=True, text=True).stdout)
    print('| cas | nom | A* construction (ms) | A* trajet (ms) | A* verdict | A* cases | A* longueur | '
          'recast construction (ms) | recast trajet (ms) | recast verdict | recast longueur | ligne droite |')
    print('|' + '---|' * 12)
    for case, r in zip(all_cases, recast):
        a = astar(case)
        half = case['size'] / 2
        straight = math.dist([v + half for v in case['start']], [v + half for v in case['goal']])
        query = f"{a['query_ms']:.1f}" + (f" (sans borne {a['unbounded_ms']:.0f})" if 'unbounded_ms' in a else '')
        print(f"| {case['case']} | {case['name']} | {a['build_ms']:.1f} | {query} | {a['verdict']} | "
              f"{a.get('cells', '—')} | {a.get('length', 0):.1f} | {r['build_ms']:.1f} | {r['query_ms']:.2f} | "
              f"{r['verdict']} | {r.get('length', 0):.1f} | {straight:.1f} |")


if __name__ == '__main__':
    main()
