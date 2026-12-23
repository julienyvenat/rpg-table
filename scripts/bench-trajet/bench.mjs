// MV-26b: the recast-navigation-js half of the bench (see bench.py). Reads the cases, prints one result per case.
// One navigation mesh per case: the floor of the map and, for each wall, a thin box two units high. The creature is a
// cylinder of radius `size / 2` (in cells) minus RADIUS_SLACK, so that a creature of size n passes a gap of n cells
// as on the grid.
import { readFileSync } from 'node:fs';
import { performance } from 'node:perf_hooks';
import { init, NavMeshQuery } from 'recast-navigation';
import { generateSoloNavMesh } from 'recast-navigation/generators';

const RUNS = 5;
const CS = 0.25; // voxel size, in cells
const CH = 0.1;
const THICK = 0.05; // half thickness of a wall, in cells
const RADIUS_SLACK = Number(process.env.RADIUS_SLACK ?? CS);

function geometry(c) {
  const positions = [0, 0, 0, c.width, 0, 0, c.width, 0, c.height, 0, 0, c.height];
  const indices = [0, 2, 1, 0, 3, 2];
  for (const [x1, y1, x2, y2] of c.segments) {
    const len = Math.hypot(x2 - x1, y2 - y1);
    const nx = (-(y2 - y1) / len) * THICK, ny = ((x2 - x1) / len) * THICK;
    const base = positions.length / 3;
    for (const h of [0, 2]) {
      positions.push(x1 + nx, h, y1 + ny, x2 + nx, h, y2 + ny, x2 - nx, h, y2 - ny, x1 - nx, h, y1 - ny);
    }
    // 4 sides and the top of the box
    for (const [a, b] of [[0, 1], [1, 2], [2, 3], [3, 0]]) {
      indices.push(base + a, base + b, base + 4 + b, base + a, base + 4 + b, base + 4 + a);
      indices.push(base + a, base + 4 + b, base + b, base + a, base + 4 + a, base + 4 + b);
    }
    indices.push(base + 4, base + 5, base + 6, base + 4, base + 6, base + 7);
  }
  return { positions, indices };
}

function config(c) {
  return {
    cs: CS, ch: CH, walkableHeight: Math.ceil(1 / CH), walkableClimb: 2, walkableSlopeAngle: 45,
    walkableRadius: Math.max(0, Math.round((c.size / 2 - RADIUS_SLACK) / CS)),
  };
}

const t0 = performance.now();
await init();
const initMs = performance.now() - t0;
const cases = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const out = [];
for (const c of cases) {
  const { positions, indices } = geometry(c);
  let build = Infinity, query = Infinity, navMesh, path, success;
  for (let i = 0; i < RUNS; i++) {
    navMesh?.destroy();
    let t = performance.now();
    const made = generateSoloNavMesh(positions, indices, config(c));
    build = Math.min(build, performance.now() - t);
    if (!made.success) throw new Error(made.error);
    navMesh = made.navMesh;
    const q = new NavMeshQuery(navMesh, { maxNodes: 65535 });
    const half = c.size / 2;
    const at = ([x, y]) => ({ x: x + half, y: 0, z: y + half });
    t = performance.now();
    ({ success, path } = q.computePath(at(c.start), at(c.goal), { halfExtents: { x: 0.5, y: 1, z: 0.5 }, maxPathPolys: 4096, maxStraightPathPoints: 4096 }));
    query = Math.min(query, performance.now() - t);
    q.destroy();
  }
  navMesh.destroy();
  const goal = c.goal.map((v) => v + c.size / 2);
  const last = path?.at(-1);
  // Detour returns a partial path to the nearest reachable point when the goal cannot be reached.
  const reached = success && last && Math.hypot(last.x - goal[0], last.z - goal[1]) < 0.3;
  let length = 0;
  for (let i = 1; i < (path?.length ?? 0); i++) length += Math.hypot(path[i].x - path[i - 1].x, path[i].z - path[i - 1].z);
  out.push({ build_ms: build, query_ms: query, verdict: reached ? 'chemin' : 'bloqué', length: reached ? length : 0,
             points: path?.length ?? 0 });
}
out.forEach((r) => (r.init_ms = initMs));
console.log(JSON.stringify(out));
