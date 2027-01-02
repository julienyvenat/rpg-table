/** Authoritative state in, movement and fog intents out; zoom/pan and effects never write game state. */
import {DrawLayer, DRAW_CSS} from './drawing.js';
const CELL_PAN = 40;
const SVG = 'http://www.w3.org/2000/svg';
// Live zone frames expire if their author vanishes mid-drag; checked and submitted templates stay longer.
// Lingering zones and traps (`active`) stay until the table says they ended.
const ZONE_TTL = {drag: 45000, idle: 45000, checked: 600000, submitted: 1800000, active: Infinity};
const STOP_DELAY = 350;

/** Flat length of a ruler, one cell per step, diagonals included: what the ruler shows while the finger moves, and
 *  what the table falls back to without the rules engine (CDC Mesure des distances, lot 1). */
export function flatDistance(points, map) {
  let cells = 0;
  for (let i = 1; i < points.length; i++)
    cells += Math.max(Math.abs(points[i].x - points[i - 1].x), Math.abs(points[i].y - points[i - 1].y));
  const feet = Math.round(cells * cellFeet(map) * 100) / 100;
  return {cells, feet, meters: Math.round(feet * 0.3 * 100) / 100};
}

/** « 9 m (6 cases) » / « 9 m (6 squares) »: metres and cells, in both languages (MD-1). */
export function distanceLabel(distance, lang = 'fr', approximate = false) {
  const meters = (Math.round(distance.meters * 10) / 10).toLocaleString(lang === 'en' ? 'en' : 'fr');
  const cells = lang === 'en' ? `${distance.cells} ${distance.cells === 1 ? 'square' : 'squares'}` : `${distance.cells} ${distance.cells === 1 ? 'case' : 'cases'}`;
  return `${approximate ? '≈ ' : ''}${meters} m (${cells})`;
}

/** YVE-568: the unit shown for the map's distances. A French screen shows metres (0.3 m per foot: 5 ft = 1.5 m, one
 *  square of the grid), an English one feet; a map already in metres stays in metres. `factor` turns a value in the
 *  map's unit into the shown one. */
export function distanceDisplay(map, lang = 'fr') {
  const metres = map.unit === 'm' || lang !== 'en';
  return {unit: metres ? 'm' : 'ft', factor: metres && map.unit !== 'm' ? 0.3 : 1};
}

/** MD-4, MD-6: distance moved and movement left while a token is dragged (« 6 m / reste 3 m »), in the map unit.
 *  `cells`: what the move costs in cells (one per step, or the path the table proposes around walls and mud). The
 *  budget is the active combatant's (`walk_speed_ft` less `moved_ft`); out of combat or for another token, the distance
 *  alone. `over`: beyond the movement left, refused by the table unless the GM places the token himself. */
export function moveBudget(token, cells, state, lang = 'fr') {
  const map = state.map, perFoot = map.unit === 'm' ? 0.3 : 1, {unit, factor} = distanceDisplay(map, lang);
  const round = value => Math.round(value * 10) / 10, show = value => round(value * factor).toLocaleString(lang === 'en' ? 'en' : 'fr');
  const spent = cells * map.distance_per_cell;
  const combat = state.combat, entry = combat?.active_token_id === token.id ? combat.order?.find(e => e.token_id === token.id) : null;
  const squares = lang === 'en' ? `${cells} ${cells === 1 ? 'square' : 'squares'}` : `${cells} ${cells === 1 ? 'case' : 'cases'}`;
  const moved = `${show(spent)} ${unit} (${squares})`;
  if (!entry) return {text: moved, over: false, spent: round(spent), left: null};
  const left = round((Number(entry.walk_speed_ft) || 0) * perFoot - (Number(combat.moved_ft) || 0) * perFoot);
  const over = round(spent) > left;
  const rest = lang === 'en' ? `${show(Math.max(0, left - spent))} ${unit} left` : `reste ${show(Math.max(0, left - spent))} ${unit}`;
  const beyond = over ? (lang === 'en' ? ` — beyond your movement (${show(left)} ${unit})` : ` — au-delà du déplacement (${show(left)} ${unit})`) : '';
  return {text: `${moved} / ${rest}${beyond}`, over, spent: round(spent), left};
}

/** HA-1: altitude of a token, in metres with its equivalent in cells (1 cell = 1,5 m on a 5-foot grid): `short` for
 *  the badge (« 9 m »), `long` for screen readers and the tooltip (« 9 m (6 cases) »). */
export function altitudeLabel(meters, map, lang = 'fr') {
  const locale = lang === 'en' ? 'en' : 'fr', cell = map.unit === 'm' ? map.distance_per_cell : map.distance_per_cell * 0.3;
  const short = `${(Math.round(meters * 10) / 10).toLocaleString(locale)} m`;
  const cells = Math.round(meters / cell * 10) / 10, count = cells.toLocaleString(locale), one = Math.abs(cells) === 1;
  return {short, long: `${short} (${count} ${lang === 'en' ? (one ? 'square' : 'squares') : (one ? 'case' : 'cases')})`, step: cell};
}

// A hooded figure drawn in the browser: a silhouette never needs the creature's portrait (CB-DA-4).
const SHADE = '<svg class="shade" viewBox="0 0 40 40" aria-hidden="true"><path d="M20 5c-5.5 0-9 4.6-9 10.2 0 3.4 1.4 6.2 3.4 8-4.9 1.6-8.4 5.9-8.4 11.8h28c0-5.9-3.5-10.2-8.4-11.8 2-1.8 3.4-4.6 3.4-8C29 9.6 25.5 5 20 5z"/></svg>';

/** Up to two initials of a name, shown on a token without a portrait (CB-DA-2). */
export function initials(name) {
  return (name || '').split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0].toUpperCase()).join('') || '?';
}

/** Feet per cell of the map grid; metres convert with the rules engine's 0.3 m per foot. */
export function cellFeet(map) {
  return map.unit === 'm' ? map.distance_per_cell / 0.3 : map.distance_per_cell;
}

/** Point where the ray from the centre of `rect` towards `p` leaves the rectangle (origin of a self cone or line). */
export function edgePoint(rect, p) {
  const cx = rect.x + rect.size / 2, cy = rect.y + rect.size / 2, dx = p.x - cx, dy = p.y - cy;
  const scale = Math.max(Math.abs(dx), Math.abs(dy)) / (rect.size / 2);
  return scale <= 0 ? {x: cx + rect.size / 2, y: cy} : {x: cx + dx / scale, y: cy + dy / scale};
}

/** SVG outline of a template, in cells: the same geometry names as the rules package (drawing only). */
export function zonePath(t, map, footprint) {
  const feet = cellFeet(map), size = (t.size_feet || 0) / feet, o = t.origin, g = t.geometry || 'radius';
  if (g === 'emanation') {
    if (!footprint) return null;
    const r = size, x0 = footprint.x - r, y0 = footprint.y - r, w = footprint.size + 2 * r;
    return {kind: 'rect', x: x0, y: y0, w, h: w, rx: r};
  }
  if (!o) return null;
  if (g === 'radius') return {kind: 'circle', cx: o.x, cy: o.y, r: size};
  const d = t.direction || {x: 1, y: 0}, n = Math.hypot(d.x, d.y) || 1, ux = d.x / n, uy = d.y / n, px = -uy, py = ux;
  const half = g === 'cone' ? (t.width_ratio || 1) * size / 2 : g === 'line' ? ((t.width_feet || feet) / feet) / 2 : size / 2;
  const tip = {x: o.x + ux * size, y: o.y + uy * size};
  const pts = g === 'cone'
    ? [o, {x: tip.x + px * half, y: tip.y + py * half}, {x: tip.x - px * half, y: tip.y - py * half}]
    : [{x: o.x + px * half, y: o.y + py * half}, {x: tip.x + px * half, y: tip.y + py * half},
       {x: tip.x - px * half, y: tip.y - py * half}, {x: o.x - px * half, y: o.y - py * half}];
  return {kind: 'polygon', points: pts.map(p => `${+p.x.toFixed(3)},${+p.y.toFixed(3)}`).join(' ')};
}

/** Cells of `rect` not covered by `cut`, as at most four rectangles. */
export function subtract(rect, cut) {
  const x1 = Math.max(rect.x, cut.x), y1 = Math.max(rect.y, cut.y);
  const x2 = Math.min(rect.x + rect.w, cut.x + cut.w), y2 = Math.min(rect.y + rect.h, cut.y + cut.h);
  if (x1 >= x2 || y1 >= y2) return [rect];
  const parts = [];
  if (rect.y < y1) parts.push({x:rect.x, y:rect.y, w:rect.w, h:y1-rect.y});
  if (y2 < rect.y + rect.h) parts.push({x:rect.x, y:y2, w:rect.w, h:rect.y+rect.h-y2});
  if (rect.x < x1) parts.push({x:rect.x, y:y1, w:x1-rect.x, h:y2-y1});
  if (x2 < rect.x + rect.w) parts.push({x:x2, y:y1, w:rect.x+rect.w-x2, h:y2-y1});
  return parts;
}

export class BattleMap extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.zoom = 1;
    this.pan = {x: 0, y: 0};
    this.nodes = new Map();
    this.fogMode = null;
    this.effects = true;
    this.shadowRoot.innerHTML = `<style>
      :host { display:block; min-width:0; font:14px var(--da-font-ui, system-ui); color:var(--da-text, #ecebf1);
        --gold:var(--da-gold, #d4af64); --foe:var(--da-danger, #e5675a); --hp:var(--da-move, #5fc98a); --ink:var(--da-bg, #16161a); }
      * { box-sizing:border-box; }
      nav { display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin-bottom:8px; }
      nav .fog-tools { display:none; gap:6px; flex-wrap:wrap; align-items:center; margin-left:auto; }
      :host([gm]) nav .fog-tools { display:flex; }
      nav button { background:transparent; color:var(--gold); border:1px solid var(--gold); border-radius:var(--da-radius, 8px); min-width:44px; min-height:44px; font:600 13px var(--da-font-ui, system-ui); }
      nav button[aria-pressed="true"] { background:var(--gold); color:var(--ink); }
      button:focus-visible,.token:focus-visible { outline:3px solid var(--gold); outline-offset:2px; }
      .viewport { position:relative; width:100%; height: var(--map-height, min(65vh,560px)); min-height:260px; overflow:hidden; background:radial-gradient(circle at 50% 40%,#24232b,var(--ink) 80%); border:1px solid var(--da-line, #3a3944); border-radius:8px; touch-action:none; }
      .viewport.fog-mode { cursor:crosshair; }
      .board { position:absolute; transform-origin:0 0; background-color:#1f1f25; background-repeat:no-repeat; background-size:100% 100%; box-shadow:0 10px 40px #0009; }
      .scene3d { position:absolute; inset:0; pointer-events:none; overflow:hidden; }
      .scene3d img { position:absolute; display:block; width:100%; height:100%; user-select:none; -webkit-user-drag:none; }
      :host([scene3d]) .door-layer .door { display:none; }
      .grid { position:absolute; inset:0; pointer-events:none; background-image:linear-gradient(to right,#ecebf124 1px,transparent 1px),linear-gradient(to bottom,#ecebf124 1px,transparent 1px); }
      .fog { position:absolute; pointer-events:none; background:#05080b; box-shadow:0 0 18px 6px #05080b; }
      :host([gm]) .fog { background:repeating-linear-gradient(45deg,#05080bb0 0 8px,#0d1a22b0 8px 16px); box-shadow:none; outline:1px dashed #8fb3c0; }
      .fog-draft { position:absolute; pointer-events:none; border:2px dashed #e7bc72; background:#e7bc7233; }
      .fog-draft.reveal { border-color:#8fe0c0; background:#8fe0c033; }
      .token { position:absolute; display:flex; align-items:center; justify-content:center; overflow:visible; border:3px solid var(--gold); border-radius:50%; background:#2a2a31; color:var(--da-text, #ecebf1); font:inherit; padding:0; text-align:center; box-shadow:0 0 0 1px var(--ink), 0 3px 10px #000c; }
      .token.npc { border-color:var(--foe); background:#3a2226; }
      .token .label { position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0); white-space:nowrap; }
      .token .initials { position:relative; font-family:var(--da-font-title, serif); font-weight:700; line-height:1; letter-spacing:.04em; }
      .token.portrait .initials { display:none; }
      .token .hp { position:absolute; left:12%; right:12%; bottom:-7px; height:5px; border-radius:3px; background:#000c; box-shadow:0 0 0 1px var(--ink); overflow:hidden; pointer-events:none; }
      .token .hp i { display:block; height:100%; background:var(--hp); }
      /* HA-1, HA-2: a token in the air rises above its cell, its shadow stays on the ground, its badge gives the height. */
      .token .alt { position:absolute; top:-9px; right:-12px; z-index:2; padding:1px 5px; border-radius:9px; border:2px solid #8fd0ff; background:#0b2340; color:#fff; font:700 12px/1.2 system-ui, sans-serif; white-space:nowrap; pointer-events:none; box-shadow:0 1px 4px #000c; scale:max(1, var(--unzoom, 1)); transform-origin:100% 0; }
      .ground { position:absolute; pointer-events:none; box-sizing:border-box; border-radius:50%; border:2px dashed #ecebf1b3; background:radial-gradient(ellipse at center, #000e 0, #000b 60%, #0008 100%); box-shadow:0 0 0 1px #000a; }
      .lift { position:absolute; z-index:6; display:flex; flex-direction:column; gap:4px; transform-origin:0 0; }
      .lift[hidden], .viewport.placing .lift, .viewport.measuring .lift { display:none; }
      .lift button { width:44px; height:44px; padding:0; border-radius:50%; border:2px solid #8fd0ff; background:#0b2340; color:#fff; font:700 18px/1 system-ui, sans-serif; box-shadow:0 2px 6px #000c; }
      .lift button:disabled { opacity:.4; }
      .token .hp.low i { background:var(--foe); }
      /* CB-DA-4: a spotted creature nobody identified is a dark nameless silhouette (players get no name nor portrait). */
      .token .shade { display:none; position:absolute; inset:8%; fill:#0b0b0e; stroke:#ecebf140; stroke-width:1.2; }
      .token.silhouette { background:radial-gradient(circle at 50% 35%,#3b3b44,#1a1a1f 70%); }
      .token.silhouette .shade { display:block; }
      .token.silhouette .initials, .token.silhouette .face { display:none; }
      :host([gm]) .token.silhouette .face { display:block; opacity:.35; filter:grayscale(1); }
      :host([gm]) .token.silhouette .shade { opacity:.75; }
      .token.secret { border-style:dashed; opacity:.75; }
      /* DA lot 4 (MJ-7): on the GM's map, a creature the party does not see right now (under its clouds). */
      .token.unseen { outline:2px dashed var(--da-private, #b99cff); outline-offset:2px; }
      .token[disabled] { opacity:1; cursor:default; }
      .token.secret[disabled] { opacity:.75; }
      .token .face { position:absolute; inset:0; border-radius:50%; overflow:hidden; }
      .token img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
      .token.active { z-index:3; box-shadow:0 0 0 2px var(--ink), 0 0 18px 4px var(--gold); }
      .token.active::before { content:''; position:absolute; inset:-9px; border-radius:50%; border:3px solid var(--gold); animation:pulse 1.4s ease-in-out infinite; pointer-events:none; }
      .token.active::after { content:'▼'; position:absolute; top:-1.6em; left:50%; transform:translateX(-50%); color:var(--gold); font-size:1.1em; text-shadow:0 0 6px #000; animation:bob 1s ease-in-out infinite; pointer-events:none; }
      .token.dragging { z-index:4; opacity:.85; transition:none !important; box-shadow:0 10px 24px #000c; }
      :host([effects]) .token { transition:left .45s cubic-bezier(.2,.9,.3,1.2), top .45s cubic-bezier(.2,.9,.3,1.2), transform .12s; }
      :host([effects]) .token.hit { animation:shake .4s; }
      :host([effects]) .viewport.quake .board { animation:quake .32s; }
      .float { position:absolute; z-index:5; pointer-events:none; transform:translate(-50%,0); font-weight:800; font-size:16px; white-space:nowrap; padding:2px 8px; border-radius:999px; background:#000a; text-shadow:0 1px 2px #000; animation:rise 1.6s ease-out forwards; }
      .float.damage { color:#ff8a7a; } .float.heal { color:#8fe0a0; } .float.condition { color:#c7a8ff; } .float.resource { color:#8fd0ff; }
      @keyframes pulse { 0%,100% { transform:scale(1); opacity:.9; } 50% { transform:scale(1.12); opacity:.35; } }
      @keyframes bob { 0%,100% { transform:translate(-50%,0); } 50% { transform:translate(-50%,-4px); } }
      @keyframes rise { 0% { opacity:0; transform:translate(-50%,6px) scale(.8); } 15% { opacity:1; transform:translate(-50%,0) scale(1.15); } 100% { opacity:0; transform:translate(-50%,-38px) scale(1); } }
      @keyframes shake { 0%,100% { transform:translateX(0); } 25% { transform:translateX(-4px); } 75% { transform:translateX(4px); } }
      /* \`translate\`, not \`transform\`: the board's pan and zoom stay untouched while the screen shakes (EV-4). */
      @keyframes quake { 0%,100% { translate:0 0; } 25% { translate:-5px 3px; } 50% { translate:4px -3px; } 75% { translate:-3px -2px; } }
      :host(:not([effects])) .token.active::before, :host(:not([effects])) .token.active::after { animation:none; }
      :host(:not([effects])) .float { animation:fade 1.6s forwards; }
      @keyframes fade { 0%,70% { opacity:1; } 100% { opacity:0; } }
      output { min-width:42px; } .status { min-height:1.5em; }
      .reveal-fog { position:absolute; inset:0; pointer-events:none; }
      /* DA lot 4: once the clouds are drawn (PixiJS, under the tokens), they replace the flat masks of the fog. */
      :host([clouds]) .reveal-fog, :host([clouds]) .fog { display:none; }
      .conds { position:absolute; z-index:3; display:flex; gap:2px; transform:translate(-30%,-45%); }
      .cond { min-width:22px; height:22px; padding:0 4px; border-radius:11px; border:2px solid #17272d; background:#e7bc72; color:#17272d; font:700 11px/1 system-ui,sans-serif; cursor:pointer; }
      .cond.hidden { background:#3b4a52; color:#f6c66d; border-style:dashed; border-color:#f6c66d; }
      .cond-detail { position:absolute; z-index:6; width:min(280px,80vw); padding:10px 12px; border-radius:10px; background:#10202a; color:#f3efe6; border:1px solid #e7bc72; box-shadow:0 8px 24px #000c; font:14px/1.35 system-ui,sans-serif; }
      .cond-detail h4 { margin:0 0 4px; font-size:15px; color:#f6c66d; }
      .cond-detail p { margin:4px 0; }
      .cond-detail .actions { display:flex; gap:6px; margin-top:8px; flex-wrap:wrap; }
      .element { position:absolute; display:flex; align-items:center; justify-content:center; pointer-events:none; }
      .element span { width:60%; height:60%; transform:rotate(45deg); border:2px solid #f6c66d; background:#f6c66d55; }
      .element.hidden span { border-style:dashed; border-color:#c59cff; background:#c59cff33; }
      :host([gridless]) .grid { display:none; }
      /* Carte d'exploration (DA lot 2) : image peinte assombrie sur les bords, fond neutre de la charte si elle manque,
         grille hexagonale très discrète sur une région (EX-DA-1, EX-DA-2), lieux en losanges et épingle or du groupe (EX-DA-4). */
      :host([exploration]) .viewport { background:radial-gradient(circle at 50% 40%,#1f1f25,#0b0b0e 80%); border-color:var(--da-line,#3a3944); }
      :host([exploration]) .board { background-color:var(--da-surface,#1f1f25); box-shadow:inset 0 0 140px 40px #0b0b0ecc, 0 10px 40px #0009; }
      :host([hexgrid]) .grid { background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 173.2 300' preserveAspectRatio='none'%3E%3Cpath d='M86.6 0L173.2 50V150L86.6 200L0 150V50ZM86.6 200V300' fill='none' stroke='%23ecebf1' stroke-opacity='.11' stroke-width='1' vector-effect='non-scaling-stroke'/%3E%3C/svg%3E"); }
      .element.place span { border-color:var(--da-gold,#d4af64); background:#16161acc; box-shadow:0 0 0 2px #16161a99; }
      .element.place.hidden span { border-color:#c59cff; }
      .element.place b { position:absolute; top:100%; left:50%; transform:translateX(-50%); white-space:nowrap; font:600 13px var(--da-font-title,serif); letter-spacing:.04em; color:#ecebf1; text-shadow:0 1px 3px #000, 0 0 6px #000; }
      .party-pin { position:absolute; z-index:4; width:30px; height:42px; transform:translate(-50%,-100%); pointer-events:none; color:var(--da-gold,#d4af64); filter:drop-shadow(0 3px 4px #000c); }
      /* Mesure des distances, lot 4 (MD-15): difficult terrain, hatched, under the tokens; a player gets the cells they know. */
      .terrain-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; }
      .terrain-layer path { fill:url(#terrain-hatch); stroke:#c08a52aa; stroke-width:.04; }
      .fog-draft.terrain { border-color:#c08a52; background:#c08a5233; }
      .zone-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; }
      .zone-layer .shape { fill:#e7bc7233; stroke:#e7bc72; stroke-width:.08; stroke-dasharray:.25 .15; }
      .zone-layer .valid .shape { fill:#4fd18b38; stroke:#4fd18b; stroke-dasharray:none; }
      .zone-layer .invalid .shape { fill:#ff5d5d38; stroke:#ff5d5d; stroke-dasharray:none; }
      .zone-layer .unchecked .shape { stroke-dasharray:none; }
      .zone-layer .lingering .shape { fill:#a46bff2e; stroke:#b98cff; stroke-dasharray:none; }
      .zone-layer .lingering .cell { fill:#a46bff26; }
      .zone-layer .lingering.secret .shape { fill:#a46bff14; stroke-dasharray:.3 .18; }
      .zone-layer .lingering.spent .shape { stroke-opacity:.5; fill-opacity:.4; }
      .zone-layer .cell { fill:#ffffff1f; }
      .zone-layer .arrow { stroke:#8fd0ff; stroke-width:.14; fill:none; marker-end:url(#zone-arrowhead); }
      .zone-layer marker path { fill:#8fd0ff; }
      .token.touched { box-shadow:0 0 0 3px #fff3c4, 0 0 14px 6px #ff9a3c; z-index:3; }
      .zone-hint { position:absolute; left:8px; bottom:8px; z-index:6; background:#000b; border-radius:6px; padding:3px 8px; pointer-events:none; font-size:.9em; }
      .zone-hint:empty { display:none; }
      .viewport.placing { cursor:crosshair; }
      :host([readonly]) nav { display:none; }
      .door-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; z-index:2; }
      .door-layer .door { stroke:#c8925a; stroke-width:.22; stroke-linecap:round; }
      .door-layer .door.open { stroke:#e7d2a8; stroke-dasharray:.18 .14; stroke-width:.12; }
      .door-layer .hit { stroke:transparent; stroke-width:.8; stroke-linecap:round; }
      :host([doors]) .door-layer .hit { pointer-events:stroke; cursor:pointer; }
      .path-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; z-index:3; }
      .move-label { position:absolute; z-index:7; pointer-events:none; transform:translate(-50%, calc(-100% - 4px)); white-space:nowrap;
        background:#1d1a16ee; color:#f4ead7; font:600 14px/1.25 system-ui, sans-serif; padding:4px 8px; border-radius:6px; }
      .move-label.over { background:#8c2a1eee; color:#fff; }
      .path-layer polyline { fill:none; stroke:#e7d2a8; stroke-width:.14; stroke-dasharray:.3 .18; stroke-linecap:round; stroke-linejoin:round; }
      .door-layer g:focus-visible .door { stroke:#fff3c4; }
      .measure-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; z-index:4; }
      .measure-layer polyline { fill:none; stroke:#8fd0ff; stroke-width:.12; stroke-linecap:round; stroke-linejoin:round; }
      .measure-layer .shared polyline { stroke:#ffd36b; }
      .measure-layer circle { fill:#8fd0ff; }
      .measure-layer .shared circle { fill:#ffd36b; }
      ${DRAW_CSS}
      .measure-layer text { font:700 .55px system-ui,sans-serif; fill:#fff; stroke:#000; stroke-width:.12; paint-order:stroke; }
      .viewport.measuring { cursor:crosshair; touch-action:none; }
    </style><nav aria-label="Map controls">
      <button type="button" data-action="out" aria-label="Zoom out">−</button>
      <output aria-label="Zoom">100%</output>
      <button type="button" data-action="in" aria-label="Zoom in">+</button>
      <button type="button" data-action="reset">Fit map</button>
      <button type="button" data-action="left" aria-label="Pan left">←</button>
      <button type="button" data-action="up" aria-label="Pan up">↑</button>
      <button type="button" data-action="down" aria-label="Pan down">↓</button>
      <button type="button" data-action="right" aria-label="Pan right">→</button>
      <span class="fog-tools" role="group" aria-label="Brouillard de guerre">
        <button type="button" data-action="fog-hide" aria-pressed="false">Cacher une zone</button>
        <button type="button" data-action="fog-reveal" aria-pressed="false">Révéler une zone</button>
        <button type="button" data-action="fog-all">Tout cacher</button>
        <button type="button" data-action="fog-clear">Tout révéler</button>
        <button type="button" data-action="terrain-draw" aria-pressed="false">Terrain difficile</button>
      </span>
    </nav><div class="viewport" role="group" aria-label="Battle map"><div class="board"><div class="grid"></div><svg class="terrain-layer" preserveAspectRatio="none" aria-hidden="true"><defs><pattern id="terrain-hatch" width=".5" height=".5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width=".5" height=".5" fill="#8b5e3440"/><line x1="0" y1="0" x2="0" y2=".5" stroke="#c08a52" stroke-width=".12"/></pattern></defs><path/></svg><svg class="zone-layer" aria-hidden="true"><defs><marker id="zone-arrowhead" viewBox="0 0 10 10" refX="7" refY="5" markerWidth="4" markerHeight="4" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z"/></marker></defs><g class="zones"></g></svg><div class="fog-layer"></div><svg class="door-layer" preserveAspectRatio="none"></svg><svg class="path-layer" preserveAspectRatio="none" aria-hidden="true"></svg><div class="move-label" role="status" aria-live="polite" hidden></div><div class="lift" role="group" hidden><button type="button" data-lift="1">▲</button><button type="button" data-lift="-1">▼</button></div><svg class="measure-layer" preserveAspectRatio="none" aria-hidden="true"></svg><svg class="draw-layer" preserveAspectRatio="none" aria-hidden="true"></svg></div><div class="zone-hint" role="status" aria-live="polite"></div></div>
      <div class="status" role="status" aria-live="polite"></div>`;
    this.viewport = this.shadowRoot.querySelector('.viewport');
    this.board = this.shadowRoot.querySelector('.board');
    this.fogLayer = this.shadowRoot.querySelector('.fog-layer');
    this.zoneLayer = this.shadowRoot.querySelector('.zone-layer');
    this.zoneGroup = this.shadowRoot.querySelector('.zone-layer .zones');
    this.zoneHint = this.shadowRoot.querySelector('.zone-hint');
    this.doorLayer = this.shadowRoot.querySelector('.door-layer');
    this.pathLayer = this.shadowRoot.querySelector('.path-layer');
    this.moveLabel = this.shadowRoot.querySelector('.move-label');
    this.measureLayer = this.shadowRoot.querySelector('.measure-layer');
    // HA-3: two arrows next to the selected token to climb or fly up and down, one cell at a time.
    this.liftControl = this.shadowRoot.querySelector('.lift');
    this.liftControl.addEventListener('pointerdown', e => e.stopPropagation());
    this.liftControl.addEventListener('click', e => { const b = e.target.closest('button'); if (b) this.liftIntent(Number(b.dataset.lift), e.shiftKey); });
    this.grounds = new Map();
    this.selected = null;
    // Rulers (CDC Mesure des distances): measure_id -> {points, distance, approximate, shared, local}. This device's
    // own ruler is local and never replaced by the table's echo of it.
    this.measures = new Map();
    this.rulerSpec = null;
    // CDC Dessin et pointeur, lot 0: pointers and drawings of the room, and this device's « Pointer » / « Dessiner » tools.
    this.drawLayer = new DrawLayer(this, this.shadowRoot.querySelector('.draw-layer'));
    this.pointing = false;  // DP-5: a long touch points (set by the screens that may point)
    this.drawingColor = () => null;  // this participant's colour (DP-3), known once the table said it
    // Lot 5: a click on a door never starts a drag of the map; it asks the table to open or close it.
    this.doorLayer.addEventListener('pointerdown', e => { if (e.target.closest('g[data-door]')) e.stopPropagation(); });
    this.doorLayer.addEventListener('click', e => this.useDoor(e.target.closest('g[data-door]')));
    this.doorLayer.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); this.useDoor(e.target.closest('g[data-door]')); } });
    // placement_id -> {payload, local, expires}; the local draft of this device is never overwritten by its echo.
    this.zones = new Map();
    this.placementSpec = null;
    this.draft = null;
    this.shadowRoot.querySelector('nav').addEventListener('click', e => { const b = e.target.closest('button'); if (b) this.control(b.dataset.action); });
    this.viewport.addEventListener('wheel', e => {
      e.preventDefault();
      this.setZoom(this.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15));
    }, {passive:false});
    this.viewport.addEventListener('pointerdown', e => this.pointerDown(e));
    this.viewport.addEventListener('pointermove', e => this.pointerMove(e));
    this.viewport.addEventListener('pointerup', e => this.pointerUp(e));
    this.viewport.addEventListener('pointercancel', () => { if (this.drag?.draw) this.drawLayer.cancel(); this.cancelDrag(); });
    this.board.addEventListener('keydown', e => this.keyMove(e));
    this.reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  }
  // Attributes may not be set in the constructor when the element is created by script (React).
  connectedCallback() { this.applyEffects(); }
  set snapshot(value) {
    this.state = value;
    this.render();
  }
  get snapshot() { return this.state; }
  /** MJ-7 (DA lot 4): the server sends players nothing of this creature. Same rules as `project_state`: under the
   * lot 1 fog (touches a hidden area, or outside every revealed one), then on a map with walls neither on a cell the
   * party sees nor spotted by it (a silhouette is not hidden). */
  unseen(token) {
    const fog = this.state.fog, map = this.state.map, size = token.size || 1, cells = this.state.vision?.cells;
    const overlaps = r => r.x < token.x + size && token.x < r.x + r.w && r.y < token.y + size && token.y < r.y + r.h;
    if (this.hiddenFog().some(overlaps) || !Array.isArray(fog) && fog?.enabled && !(fog.revealed || []).some(overlaps)) return true;
    if (!cells || cells.length !== map.width * map.height || token.spotted_by?.length) return false;
    for (let y = token.y; y < token.y + size; y++)
      for (let x = token.x; x < token.x + size; x++)
        if (x >= 0 && y >= 0 && x < map.width && y < map.height && cells[y * map.width + x] === '2') return false;
    return true;
  }
  /** Visual effects only; the reduced-motion preference always wins. */
  set fx(value) { this.effects = Boolean(value); this.applyEffects(); }
  get fx() { return this.effects; }
  applyEffects() { if (this.isConnected) this.toggleAttribute('effects', this.effects && !this.reducedMotion.matches); }
  assetURL(ref) {
    const match = /^media:asset\/([0-9a-f-]{36})$/.exec(ref || '');
    if (!match || !/^[0-9a-f-]{36}$/.test(this.sessionId || '')) return null;
    // The shared TV asks for the public, server-masked image even when a GM signed in on it.
    return `/api/v1/sessions/${this.sessionId}/assets/${match[1]}/file${this.view === 'tv' ? '?view=tv' : ''}`;
  }
  /** Address of the picture (`base`) or of a layer of the 3D scene the server describes in `state.scene3d`; the table serves
   *  them by role, so a layer this screen holds no entry for is never asked. */
  sceneURL(kind, scene, layer) {
    if (!scene?.ambiance || !/^[0-9a-f-]{36}$/.test(this.sessionId || '')) return null;
    const query = new URLSearchParams({ambiance: scene.ambiance});
    if (kind === 'layer') { query.set('element', layer.element); if (layer.state != null) query.set('state', layer.state); }
    if (this.view === 'tv') query.set('view', 'tv');
    return `/api/v1/sessions/${this.sessionId}/scene3d/${kind}?${query}`;
  }
  renderScene() {
    const scene = this.state.scene3d;
    this.toggleAttribute('scene3d', Boolean(scene));
    if (!scene) { this.sceneLayer?.remove(); this.sceneLayer = null; return; }
    if (!this.sceneLayer) {
      this.sceneLayer = document.createElement('div'); this.sceneLayer.className = 'scene3d'; this.sceneLayer.setAttribute('aria-hidden', 'true');
      this.board.prepend(this.sceneLayer);
    }
    const kept = new Set();
    for (const layer of scene.layers || []) {
      const [x0, y0, x1, y1] = layer.bbox, src = this.sceneURL('layer', scene, layer), key = layer.element;
      kept.add(key);
      let image = this.sceneLayer.querySelector(`img[data-element="${CSS.escape(key)}"]`);
      if (!image) { image = document.createElement('img'); image.alt = ''; image.draggable = false; image.dataset.element = key; this.sceneLayer.append(image); }
      // Only the layer whose state changed is fetched again: the picture of the map stays.
      if (image.dataset.src !== src) { image.dataset.src = src; image.dataset.state = layer.state ?? ''; image.src = src; }
      Object.assign(image.style, {left: `${x0 * 100}%`, top: `${y0 * 100}%`, width: `${(x1 - x0) * 100}%`, height: `${(y1 - y0) * 100}%`});
    }
    for (const image of [...this.sceneLayer.children]) if (!kept.has(image.dataset.element)) image.remove();
  }
  editable(token) {
    return this.role === 'gm' || token.visibility === 'public' && token.owner_sub === this.subject && token.source_ref.startsWith('characters:');
  }
  name(token) { return token.name[this.lang || 'en'] || token.name.en || token.name.fr; }
  render() {
    if (!this.state) return;
    const map = this.state.map, cell = map.cell_size;
    this.toggleAttribute('gm', this.role === 'gm');
    // Exploration (DA lot 2): hexagons on a region, nothing on the world map; combat always keeps the square grid.
    const kind = this.state.mode === 'exploration' ? map.kind || null : null;
    this.toggleAttribute('exploration', this.state.mode === 'exploration');
    this.toggleAttribute('hexgrid', kind === 'region');
    this.toggleAttribute('gridless', map.grid === false || kind === 'world');
    if (this.role !== 'gm' && this.fogMode) this.setFogMode(null);
    this.board.style.width = `${map.width * cell}px`;
    this.board.style.height = `${map.height * cell}px`;
    // Décors en 3D (lot 2) : l'image de l'ambiance en cours, puis un calque par élément mobile dans son état ; une 2D reste telle quelle.
    const url = this.sceneURL('base', this.state.scene3d) || this.assetURL(map.asset_ref);
    this.board.style.backgroundImage = url ? `url("${url}")` : 'none';
    this.renderScene();
    this.board.querySelector('.grid').style.backgroundSize = kind === 'region' ? `${cell * Math.sqrt(3)}px ${cell * 3}px` : `${cell}px ${cell}px`;
    this.board.querySelectorAll('.element,.reveal-fog,.party-pin').forEach(n => n.remove());
    for (const element of this.state.elements || []) {
      if (element.x == null || this.role !== 'gm' && element.visibility !== 'public') continue;
      const node = document.createElement('div');
      node.className = 'element' + (element.kind === 'place' ? ' place' : '') + (element.visibility === 'public' ? '' : ' hidden');
      node.title = element.label[this.lang || 'en'] || element.label.en || element.label.fr || '';
      Object.assign(node.style, {left:`${element.x * cell}px`, top:`${element.y * cell}px`, width:`${cell}px`, height:`${cell}px`});
      node.append(document.createElement('span'));
      if (element.kind === 'place') { const name = document.createElement('b'); name.textContent = node.title; node.append(name); }
      this.fogLayer.before(node);
    }
    const active = this.state.combat?.active_token_id;
    const fighting = new Set((this.state.combat?.order || []).map(entry => entry.token_id));
    const seen = new Set();
    for (const token of this.state.tokens) {
      // Also keep MJ-only items out of a mistakenly overbroad client snapshot.
      if (this.role !== 'gm' && token.visibility !== 'public') continue;
      seen.add(token.id);
      let node = this.nodes.get(token.id);
      if (!node) {
        node = document.createElement('button');
        node.type = 'button'; node.className = 'token'; node.dataset.id = token.id;
        const face = document.createElement('span'); face.className = 'face'; node.append(face);
        node.insertAdjacentHTML('beforeend', SHADE);
        const initials = document.createElement('span'); initials.className = 'initials'; initials.setAttribute('aria-hidden', 'true'); node.append(initials);
        const label = document.createElement('span'); label.className = 'label'; node.append(label);
        const hp = document.createElement('span'); hp.className = 'hp'; hp.setAttribute('aria-hidden', 'true'); hp.append(document.createElement('i')); node.append(hp);
        const alt = document.createElement('span'); alt.className = 'alt'; alt.setAttribute('aria-hidden', 'true'); node.append(alt);
        this.nodes.set(token.id, node); this.board.append(node);
      }
      const name = this.name(token);
      const ally = token.source_ref.startsWith('characters:');
      // Players only ever receive « Créature inconnue » here; the GM sees the real creature, marked as unidentified.
      const unknown = !ally && token.identified === false;
      const turn = token.id === active ? ', à son tour' : '';
      const hp = token.rules?.hit_points, max = hp?.max || 0, health = max > 0 ? Math.max(0, Math.min(1, hp.current / max)) : null;
      // The party's own characters are always shown to it; other creatures under its clouds are not (MJ-7).
      const unseen = this.role === 'gm' && !ally && token.visibility === 'public' && this.unseen(token);
      const altitude = Number(token.altitude_m) || 0, height = altitude ? altitudeLabel(altitude, map, this.lang) : null;
      const status = (unknown && this.role === 'gm' ? ', non identifié' : '') + (unseen ? ', caché aux joueurs' : '') + (health === null ? '' : `, ${hp.current} PV sur ${max}`)
        + (height ? (this.lang === 'en' ? `, altitude ${height.long}` : `, à ${height.long} d'altitude`) : '');
      node.setAttribute('aria-label', `${name}, ${token.x}, ${token.y}${status}${turn}`);
      node.title = unknown && this.role !== 'gm' ? '' : name;
      node.disabled = !this.editable(token);
      node.classList.toggle('npc', !ally);
      node.classList.toggle('silhouette', unknown);
      node.classList.toggle('secret', token.visibility !== 'public');
      node.classList.toggle('unseen', unseen);
      node.classList.toggle('active', token.id === active);
      node.classList.toggle('in-combat', fighting.has(token.id));
      // CB-DA-2: the token's footprint follows the creature's size (cells of the rules grid).
      const size = token.size * cell;
      Object.assign(node.style, {left:`${token.x * cell}px`, top:`${token.y * cell}px`, width:`${size}px`, height:`${size}px`, fontSize:`${Math.max(10, Math.round(size * .34))}px`});
      const face = node.querySelector('.face');
      const portrait = this.assetURL(token.asset_ref);
      if ((face.dataset.src || '') !== (portrait || '')) {
        face.replaceChildren(); face.dataset.src = portrait || '';
        if (portrait) { const img = document.createElement('img'); img.src = portrait; img.alt = ''; img.draggable = false; face.append(img); }
      }
      node.classList.toggle('portrait', Boolean(portrait));
      node.querySelector('.initials').textContent = initials(name);
      node.querySelector('.label').textContent = name;
      const bar = node.querySelector('.hp');
      bar.hidden = health === null;
      bar.classList.toggle('low', health !== null && health <= .25);
      bar.firstChild.style.width = `${Math.round((health || 0) * 100)}%`;
      const badge = node.querySelector('.alt');
      badge.hidden = !height; badge.textContent = height ? height.short : '';
      node.classList.toggle('aloft', altitude > 0);
      const lift = altitude > 0 ? Math.max(6, Math.round(size * .35)) : 0;
      node.style.translate = lift ? `0 -${lift}px` : '';
      let ground = this.grounds.get(token.id);
      if (lift && !ground) { ground = document.createElement('div'); ground.className = 'ground'; this.grounds.set(token.id, ground); }
      if (ground && !lift) { ground.remove(); this.grounds.delete(token.id); ground = null; }
      if (ground) {
        Object.assign(ground.style, {left:`${token.x * cell + size * .12}px`, top:`${token.y * cell + size * .62}px`, width:`${size * .76}px`, height:`${size * .4}px`});
        if (ground.nextSibling !== node) node.before(ground);
      }
    }
    for (const [id, node] of this.nodes) if (!seen.has(id)) { node.remove(); this.nodes.delete(id); }
    for (const [id, ground] of this.grounds) if (!seen.has(id)) { ground.remove(); this.grounds.delete(id); }
    this.renderLift(cell);
    if (this.state.mode === 'exploration') this.renderPartyPin(cell);
    this.renderConditions(cell, seen);
    this.renderFog();
    this.renderTerrain();
    this.renderZones();
    this.renderMeasures();
    this.drawLayer.render();
    this.renderDoors();
    // Under tokens: a player's own character stays visible even when standing in the fog.
    const fog = this.state.fog;
    if (fog && !Array.isArray(fog) && fog.enabled) this.board.querySelector('.grid').after(this.revealLayer(map, fog.revealed || []));
    if (this.hasAttribute('readonly')) this.control('reset');
    else this.transform();
  }
  /** Lot 5 (MV-20): the doors the server says this screen knows of (`vision.doors`); clickable when `doors` is set. */
  set doors(value) { this.toggleAttribute('doors', Boolean(value)); this.renderDoors(); }
  renderDoors() {
    if (!this.state || !this.doorLayer) return;
    const map = this.state.map, clickable = this.hasAttribute('doors');
    this.doorLayer.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`);
    this.doorLayer.replaceChildren();
    for (const door of this.state.vision?.doors || []) {
      const group = document.createElementNS(SVG, 'g');
      group.dataset.door = door.id;
      const state = door.door === 'open' ? 'Porte ouverte' : 'Porte fermée';
      if (clickable) {
        group.setAttribute('role', 'button'); group.setAttribute('tabindex', '0');
        group.setAttribute('aria-label', `${state} : ${door.door === 'open' ? 'fermer' : 'ouvrir'}`);
      } else { group.setAttribute('role', 'img'); group.setAttribute('aria-label', state); }
      const [x0, y0, x1, y1] = door.c;
      for (const kind of ['door' + (door.door === 'open' ? ' open' : ''), 'hit']) {
        const line = document.createElementNS(SVG, 'line');
        Object.entries({x1: x0 * map.width, y1: y0 * map.height, x2: x1 * map.width, y2: y1 * map.height, class: kind}).forEach(([k, v]) => line.setAttribute(k, v));
        group.append(line);
      }
      this.doorLayer.append(group);
    }
  }
  useDoor(group) {
    if (!group || !this.hasAttribute('doors')) return;
    this.dispatchEvent(new CustomEvent('door-use', {bubbles:true, composed:true, detail:{wall_id: group.dataset.door}}));
  }
  /** EX-DA-4: one gold pin above the middle of the party's characters (always visible to everyone, server-side too). */
  renderPartyPin(cell) {
    const party = this.state.tokens.filter(t => t.source_ref.startsWith('characters:') && (this.role === 'gm' || t.visibility === 'public'));
    if (!party.length) return;
    const middle = key => party.reduce((sum, t) => sum + t[key] + t.size / 2, 0) / party.length * cell;
    const pin = document.createElement('div');
    pin.className = 'party-pin'; pin.setAttribute('role', 'img'); pin.setAttribute('aria-label', 'Position du groupe');
    // Tip on the top edge of the highest character, so the pin never covers a lone character's face.
    Object.assign(pin.style, {left:`${middle('x')}px`, top:`${Math.min(...party.map(t => t.y)) * cell}px`});
    pin.innerHTML = '<svg viewBox="0 0 30 42" width="100%" height="100%" aria-hidden="true"><path d="M15 1C7.3 1 1 7.2 1 14.9 1 25.3 15 41 15 41s14-15.7 14-26.1C29 7.2 22.7 1 15 1z" fill="currentColor" stroke="#16161a" stroke-width="2"/><path d="M15 8l5 7-5 7-5-7z" fill="#16161a"/></svg>';
    this.board.append(pin);
  }
  /** Condition catalog from the rules system (`{id: {name, text_md, effects, end_triggers}}`) and the round length. */
  set conditions(value) { this.catalog = value || {}; if (this.state) this.render(); }
  get conditions() { return this.catalog || {}; }
  conditionName(id) { return this.conditions[id]?.name || id.split('/').at(-1); }
  /** One badge per condition the snapshot carries (players only receive the ones they may see, ET-11). */
  renderConditions(cell, seen) {
    this.board.querySelectorAll('.conds').forEach(n => n.remove());
    for (const token of this.state.tokens) {
      const conditions = (token.rules?.conditions || []).filter(c => !c.parent);
      if (!seen.has(token.id) || !conditions.length) continue;
      const box = document.createElement('div'); box.className = 'conds';
      Object.assign(box.style, {left:`${(token.x + token.size) * cell - 10}px`, top:`${token.y * cell}px`});
      for (const condition of conditions) {
        const key = condition.instance || `${condition.id}#${condition.source || ''}`;
        const meta = token.rules.condition_meta?.[key] || {};
        const name = this.conditionName(condition.id);
        const badge = document.createElement('button'); badge.type = 'button';
        badge.className = 'cond' + (meta.visibility === 'hidden' ? ' hidden' : '');
        badge.textContent = name.slice(0, 2) + (condition.level ? condition.level : '');
        badge.setAttribute('aria-label', `État ${name} sur ${this.name(token)}${meta.visibility === 'hidden' ? ' (caché aux joueurs)' : ''}`);
        badge.addEventListener('click', () => this.showDetail(token, condition, key, meta));
        box.append(badge);
      }
      this.board.append(box);
    }
    if (this.detail) {
      const {token, key} = this.detail;
      const current = this.state.tokens.find(t => t.id === token);
      const condition = (current?.rules?.conditions || []).find(c => (c.instance || `${c.id}#${c.source || ''}`) === key);
      if (current && condition) this.showDetail(current, condition, key, current.rules.condition_meta?.[key] || {});
      else this.closeDetail();
    }
  }
  remaining(condition) {
    const clock = this.state.clock?.seconds;
    if (condition.expires_at == null || clock == null) return null;
    const left = Math.max(0, condition.expires_at - clock), round = this.roundSeconds;
    if (round && left <= round * 100) { const n = Math.ceil(left / round); return `${n} round${n > 1 ? 's' : ''} restant${n > 1 ? 's' : ''}`; }
    if (left >= 3600) return `${Math.round(left / 360) / 10} h restantes`;
    return `${Math.ceil(left / 60)} min restantes`;
  }
  /** Detail on tap (ET-13): name, effect, duration or rounds left, source; the GM can reveal or remove. */
  showDetail(token, condition, key, meta) {
    this.closeDetail();
    const info = this.conditions[condition.id] || {}, cell = this.state.map.cell_size;
    const panel = document.createElement('div'); panel.className = 'cond-detail';
    panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', `Détail de l’état ${this.conditionName(condition.id)}`);
    const title = document.createElement('h4'); title.textContent = this.conditionName(condition.id) + (condition.level ? ` (niveau ${condition.level})` : '');
    const effect = document.createElement('p'); effect.className = 'effect';
    effect.textContent = (info.effects || []).join(' · ') || (info.text_md || '').replace(/[#*_>]/g, '').slice(0, 300) || 'Effet décrit par les règles du jeu.';
    const duration = document.createElement('p'); duration.className = 'duration';
    duration.textContent = 'Durée : ' + (this.remaining(condition) || (info.end_triggers || []).join(' · ') || 'jusqu’à ce qu’il soit retiré');
    const source = document.createElement('p'); source.className = 'source';
    const from = this.state.tokens.find(t => t.id === (meta.source || condition.source));
    source.textContent = 'Source : ' + (from ? this.name(from) : condition.source || (meta.posed_by === 'player' ? 'un joueur' : 'le MJ'));
    panel.append(title, effect, duration, source);
    if (this.role === 'gm' && !this.hasAttribute('readonly')) {
      const visibility = document.createElement('p'); visibility.className = 'visibility';
      visibility.textContent = meta.visibility === 'hidden' ? 'Caché aux joueurs' : meta.visibility === 'revealed' ? 'Révélé aux joueurs' : 'Connu des joueurs';
      const actions = document.createElement('div'); actions.className = 'actions';
      const button = (label, type) => {
        const b = document.createElement('button'); b.type = 'button'; b.textContent = label;
        b.addEventListener('click', () => { this.closeDetail(); this.dispatchEvent(new CustomEvent(type, {bubbles:true, composed:true,
          detail:{token_id:token.id, instance:key, expected_version:this.state.version, operation_id:crypto.randomUUID()}})); });
        return b;
      };
      if (meta.visibility === 'hidden') actions.append(button('Révéler', 'condition-reveal'));
      actions.append(button('Retirer', 'condition-remove'));
      panel.append(visibility, actions);
    }
    const close = document.createElement('button'); close.type = 'button'; close.className = 'close'; close.textContent = 'Fermer';
    close.addEventListener('click', () => this.closeDetail());
    panel.append(close);
    Object.assign(panel.style, {left:`${(token.x + token.size) * cell}px`, top:`${token.y * cell}px`});
    this.board.append(panel);
    this.detail = {token:token.id, key, node:panel};
  }
  closeDetail() { this.detail?.node.remove(); this.detail = null; }
  /** Always-hidden areas painted by the GM (NAS); older snapshots carried them as a bare list. */
  hiddenFog() {
    const fog = this.state?.fog;
    return Array.isArray(fog) ? fog : fog?.hidden || [];
  }
  revealLayer(map, revealed) {
    // Lot 1 fog: everything outside the revealed areas is covered. Players' image is already masked
    // server-side; this layer also covers grid-only maps and shows the GM what is hidden.
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'reveal-fog'); svg.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`); svg.setAttribute('preserveAspectRatio', 'none');
    svg.setAttribute('aria-hidden', 'true');
    const mask = document.createElementNS(ns, 'mask'); mask.id = 'fog-mask';
    const all = document.createElementNS(ns, 'rect');
    Object.entries({x:0, y:0, width:map.width, height:map.height, fill:'white'}).forEach(([k, v]) => all.setAttribute(k, v));
    mask.append(all);
    for (const r of revealed) {
      const hole = document.createElementNS(ns, 'rect');
      Object.entries({x:r.x, y:r.y, width:r.w, height:r.h, fill:'black'}).forEach(([k, v]) => hole.setAttribute(k, v));
      mask.append(hole);
    }
    const cover = document.createElementNS(ns, 'rect');
    Object.entries({x:0, y:0, width:map.width, height:map.height, fill:'#05090c', 'fill-opacity':this.role === 'gm' ? .55 : 1, mask:'url(#fog-mask)'}).forEach(([k, v]) => cover.setAttribute(k, v));
    svg.append(mask, cover);
    return svg;
  }
  renderTerrain() {
    // Difficult cells as one path, one square per cell (`difficult_terrain.cells`: 1 per difficult cell, row by row).
    const map = this.state.map, cells = this.state.difficult_terrain?.cells || '', svg = this.shadowRoot.querySelector('.terrain-layer');
    svg.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`);
    let d = '';
    for (let i = cells.indexOf('1'); i >= 0; i = cells.indexOf('1', i + 1)) d += `M${i % map.width} ${Math.floor(i / map.width)}h1v1h-1z`;
    svg.querySelector('path').setAttribute('d', d);
    const draw = this.shadowRoot.querySelector('[data-action="terrain-draw"]');
    if (draw) draw.textContent = this.lang === 'en' ? 'Difficult terrain' : 'Terrain difficile';
  }
  renderFog() {
    const cell = this.state.map.cell_size;
    this.fogLayer.replaceChildren(...this.hiddenFog().map(rect => {
      const node = document.createElement('div'); node.className = 'fog';
      Object.assign(node.style, {left:`${rect.x*cell}px`, top:`${rect.y*cell}px`, width:`${rect.w*cell}px`, height:`${rect.h*cell}px`});
      return node;
    }));
  }
  /** Where the combat visual effects draw (CDC Effets visuels, lot 2): the board, its grid, the shown tokens, and
   * the EV-4 feel (token and screen shake) that only plays with effects on and motion allowed. */
  fxHost() {
    if (!this.state) return null;
    const map = this.state.map;
    return {board: this.board, cell: map.cell_size, columns: map.width, rows: map.height, feet: cellFeet(map),
      token: id => {
        const node = this.nodes.get(id);
        if (!node) return null;
        const size = parseFloat(node.style.width);
        return {x: parseFloat(node.style.left) + size / 2, y: parseFloat(node.style.top) + size / 2, r: size / 2};
      },
      shake: id => { const node = this.nodes.get(id); if (node) { node.classList.remove('hit'); void node.offsetWidth; node.classList.add('hit'); setTimeout(() => node.classList.remove('hit'), 450); } },
      quake: () => { this.viewport.classList.remove('quake'); void this.viewport.offsetWidth; this.viewport.classList.add('quake'); setTimeout(() => this.viewport.classList.remove('quake'), 350); }};
  }
  /** Short floating label above a token, e.g. "Dégâts" or "Soin". Purely cosmetic. */
  flash(tokenId, text, tone = 'damage') {
    const node = this.nodes.get(tokenId);
    if (!node || !this.state) return false;
    const label = document.createElement('div');
    label.className = `float ${tone}`; label.textContent = text; label.setAttribute('aria-hidden', 'true');
    const cell = this.state.map.cell_size;
    label.style.left = `${parseFloat(node.style.left) + parseFloat(node.style.width) / 2}px`;
    label.style.top = `${parseFloat(node.style.top) - cell * .35}px`;
    this.board.append(label);
    if (tone === 'damage') { node.classList.remove('hit'); void node.offsetWidth; node.classList.add('hit'); }
    setTimeout(() => { label.remove(); node.classList.remove('hit'); }, 1700);
    return true;
  }
  transform() {
    this.board.style.transform = `translate(${this.pan.x}px,${this.pan.y}px) scale(${this.zoom})`;
    // The altitude arrows keep a 44 px touch target whatever the zoom (HA-3, 390 px phones).
    this.liftControl.style.scale = String(1 / this.zoom);
    this.board.style.setProperty('--unzoom', String(1 / this.zoom));
    this.shadowRoot.querySelector('output').textContent = `${Math.round(this.zoom * 100)}%`;
  }
  setZoom(value) {
    const next = Math.min(4, Math.max(.1, value));
    const x = this.viewport.clientWidth / 2, y = this.viewport.clientHeight / 2;
    this.pan = {x:x-(x-this.pan.x)*next/this.zoom, y:y-(y-this.pan.y)*next/this.zoom};
    this.zoom = next; this.transform();
  }
  setFogMode(mode) {
    this.fogMode = mode;
    this.viewport.classList.toggle('fog-mode', Boolean(mode));
    this.shadowRoot.querySelector('[data-action="fog-hide"]').setAttribute('aria-pressed', String(mode === 'hide'));
    this.shadowRoot.querySelector('[data-action="fog-reveal"]').setAttribute('aria-pressed', String(mode === 'reveal'));
    this.shadowRoot.querySelector('[data-action="terrain-draw"]').setAttribute('aria-pressed', String(mode === 'terrain'));
    const en = this.lang === 'en';
    if (mode) this.confirm(mode === 'hide' ? 'Tracez la zone à cacher sur la carte.' : mode === 'reveal' ? 'Tracez la zone à révéler sur la carte.'
      : en ? 'Draw the difficult terrain (mud, scree…) on the map.' : 'Tracez le terrain difficile (boue, éboulis…) sur la carte.');
  }
  control(action) {
    if (action === 'in') this.setZoom(this.zoom * 1.25);
    if (action === 'out') this.setZoom(this.zoom / 1.25);
    if (action === 'reset' && this.state) {
      const map = this.state.map, w = map.width * map.cell_size, h = map.height * map.cell_size;
      // A read-only display (shared TV) fills and centres its viewport; interactive maps never upscale.
      const display = this.hasAttribute('readonly');
      this.zoom = Math.max(.1, Math.min(display ? 4 : 1, this.viewport.clientWidth / w, this.viewport.clientHeight / h));
      this.pan = display ? {x:(this.viewport.clientWidth - w * this.zoom) / 2, y:(this.viewport.clientHeight - h * this.zoom) / 2} : {x:0,y:0};
      this.transform();
    }
    const delta = {left:[CELL_PAN,0],right:[-CELL_PAN,0],up:[0,CELL_PAN],down:[0,-CELL_PAN]}[action];
    if (delta) { this.pan.x += delta[0]; this.pan.y += delta[1]; this.transform(); }
    if (this.role !== 'gm' || !this.state || this.hasAttribute('readonly')) return;
    if (action === 'fog-hide' || action === 'fog-reveal') {
      const mode = action === 'fog-hide' ? 'hide' : 'reveal';
      this.setFogMode(this.fogMode === mode ? null : mode);
    }
    if (action === 'terrain-draw') this.setFogMode(this.fogMode === 'terrain' ? null : 'terrain');
    if (action === 'fog-all') this.fogIntent([{x:0, y:0, w:this.state.map.width, h:this.state.map.height}]);
    if (action === 'fog-clear') this.fogIntent([]);
  }
  cellAt(e) {
    const box = this.board.getBoundingClientRect(), cell = this.state.map.cell_size * this.zoom;
    return {
      x: Math.min(this.state.map.width - 1, Math.max(0, Math.floor((e.clientX - box.left) / cell))),
      y: Math.min(this.state.map.height - 1, Math.max(0, Math.floor((e.clientY - box.top) / cell))),
    };
  }
  draftRect(a, b) {
    return {x:Math.min(a.x,b.x), y:Math.min(a.y,b.y), w:Math.abs(a.x-b.x)+1, h:Math.abs(a.y-b.y)+1};
  }
  pointerDown(e) {
    if (e.button !== 0 || !this.state) return;
    if (this.drawLayer.tool) {
      // DP-5: with the « Pointer » or « Dessiner » tool, the finger points or draws and never moves a token.
      e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
      this.drag = {draw:true};
      this.drawLayer.down(e);
      return;
    }
    if (this.rulerSpec) {
      // MD-2: the first touch starts the ruler, each new touch adds a waypoint; sliding moves the last point.
      e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
      const cell = this.cellAt(e), ruler = this.measures.get(this.rulerSpec.measure_id);
      if (!this.knownCell(cell)) { this.outOfSight(true); return; }
      this.outOfSight(false);
      const points = ruler?.local && ruler.points.length && ruler.points.length < 50 ? [...ruler.points, cell] : [cell, cell];
      this.drag = {ruler:true};
      this.rulerAt(points);
      return;
    }
    if (this.placementSpec && !this.hasAttribute('readonly')) {
      e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
      this.drag = {placing:true};
      this.place(this.pointAt(e), true);
      return;
    }
    if (this.fogMode && this.role === 'gm' && !this.hasAttribute('readonly')) {
      e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
      const start = this.cellAt(e);
      const draft = document.createElement('div'); draft.className = 'fog-draft' + (this.fogMode === 'reveal' ? ' reveal' : this.fogMode === 'terrain' ? ' terrain' : '');
      this.board.append(draft);
      this.drag = {fog:true, start, draft};
      this.drawDraft(start);
      return;
    }
    if (e.target.closest('.cond, .cond-detail')) return;  // a tap on a condition opens its detail (ET-13)
    if (this.detail) this.closeDetail();
    const node = e.target.closest('.token');
    if (node && node.disabled) return;
    if (node) { this.selected = node.dataset.id; this.renderLift(this.state.map.cell_size); }
    e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
    // Lot 6 (MV-25): the GM holds Shift to place a token freely, through walls (as `override_speed`).
    this.drag = {id:node?.dataset.id, node, x:e.clientX, y:e.clientY, pan:{...this.pan}, free:e.shiftKey && this.role === 'gm'};
    this.drawLayer.hold(e, this.pointing && !node);
  }
  drawDraft(end) {
    const rect = this.draftRect(this.drag.start, end), cell = this.state.map.cell_size;
    Object.assign(this.drag.draft.style, {left:`${rect.x*cell}px`, top:`${rect.y*cell}px`, width:`${rect.w*cell}px`, height:`${rect.h*cell}px`});
    this.drag.rect = rect;
  }
  pointerMove(e) {
    if (!this.drag) return;
    if (this.drag.draw) { this.drawLayer.move(e); return; }
    this.drawLayer.holdMove(e);
    if (this.drag.ruler) {
      const ruler = this.measures.get(this.rulerSpec?.measure_id), cell = this.cellAt(e), last = ruler?.points.at(-1);
      if (!ruler || cell.x === last.x && cell.y === last.y) return;
      // MD-10: the ruler stays on the last cell the player knows; it never reaches into what is hidden.
      if (!this.knownCell(cell)) { this.outOfSight(true); return; }
      this.outOfSight(false);
      this.rulerAt([...ruler.points.slice(0, -1), cell]); this.scheduleRulerStop();
      return;
    }
    if (this.drag.placing) { this.place(this.pointAt(e), false); return; }
    if (this.drag.fog) { this.drawDraft(this.cellAt(e)); return; }
    if (this.drag.id) {
      // Visual preview only: the token snaps back until the table confirms the move.
      this.drag.node.classList.add('dragging');
      this.drag.node.style.transform = `translate(${(e.clientX-this.drag.x)/this.zoom}px,${(e.clientY-this.drag.y)/this.zoom}px)`;
      const token = this.state?.tokens.find(t => t.id === this.drag.id), cell = this.state?.map.cell_size * this.zoom;
      if (token && !this.drag.free) {
        const x = token.x + Math.round((e.clientX-this.drag.x)/cell), y = token.y + Math.round((e.clientY-this.drag.y)/cell);
        this.showBudget(token, x, y, Math.max(Math.abs(x - token.x), Math.abs(y - token.y)));
        this.previewPath(token, x, y);
      }
      return;
    }
    this.pan = {x:this.drag.pan.x+e.clientX-this.drag.x, y:this.drag.pan.y+e.clientY-this.drag.y}; this.transform();
  }
  /** Lot 6 (MV-26): on a map with walls, the path the table proposes around them while a token is dragged; the
   * table computes it (a player's only crosses the cells their character knows, as the move itself) and says when no
   * way goes through. */
  previewPath(token, x, y) {
    const key = `${token.id}:${x}:${y}`;
    // Difficult terrain (distances, lot 4): the path goes around the mud on a map without walls too.
    if (!this.state.vision && !this.state.difficult_terrain || !/^[0-9a-f-]{36}$/.test(this.sessionId || '') || key === this.pathKey) return;
    this.pathKey = key;
    clearTimeout(this.pathTimer);
    this.pathTimer = setTimeout(async () => {
      let path = null, refused = false, spent = null, cost = null;
      try {
        const response = await fetch(`/api/v1/sessions/${this.sessionId}/tokens/${token.id.slice(6)}/path?x=${x}&y=${y}`, {credentials:'same-origin'});
        if (response.ok) {
          const found = await response.json();
          path = found.path;
          // MD-16: the cost of the move when difficult terrain makes it dearer than its length.
          if (found.movement_cells > found.cells) spent = Math.round(found.movement_cells * this.state.map.distance_per_cell * 10) / 10;
          if (Number.isFinite(found.movement_cells)) cost = found.movement_cells;
        }
        else refused = (await response.json().catch(() => ({})))?.error?.code === 'move_blocked';
      } catch { /* no preview: the move itself is still checked by the table */ }
      if (this.pathKey !== key) return;
      // MD-4: the movement left counts the path the table proposes (around walls, mud counting double), for the cell
      // still under the finger only: an older answer never overwrites it.
      if (cost != null && this.drag?.id === token.id) this.showBudget(token, x, y, cost);
      this.drawPath(path, token.size || 1);
      const gm = this.role === 'gm';
      const {unit, factor} = distanceDisplay(this.state.map, this.lang), shown = spent == null ? null : Math.round(spent * factor * 10) / 10;
      this.confirm(!refused ? (shown == null ? '' : this.lang === 'en' ? `Move: ${shown} ${unit}, difficult terrain included.`
        : `Déplacement : ${shown.toLocaleString('fr')} ${unit}, terrain difficile compris.`) : this.lang === 'en'
        ? (gm ? 'No way through: a wall or a closed door blocks the path (Shift: free placement).' : 'No known way: a wall or a closed door blocks the path, or it goes where your character has not been yet (move step by step).')
        : (gm ? 'Aucun passage : un mur ou une porte fermée bloque le chemin (Maj : placement libre).' : 'Aucun passage connu : un mur ou une porte fermée bloque le chemin, ou il passe par où votre personnage n’est pas encore allé (avancez pas à pas).'));
    }, 120);
  }
  /** MD-4: « 6 m / reste 3 m » above the cell where the dragged token would land; red beyond the movement left (MD-6). */
  showBudget(token, x, y, cells) {
    if (!this.moveLabel || !this.state || !this.drag) return;
    this.drag.cells = cells;
    const budget = moveBudget(token, cells, this.state, this.lang), size = this.state.map.cell_size;
    this.moveLabel.textContent = budget.text;
    this.moveLabel.classList.toggle('over', budget.over);
    Object.assign(this.moveLabel.style, {left: `${(x + (token.size || 1) / 2) * size}px`, top: `${y * size}px`});
    this.moveLabel.hidden = cells === 0;
  }
  drawPath(path, size = 1) {
    if (!this.pathLayer || !this.state) return;
    const map = this.state.map;
    this.pathLayer.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`);
    this.pathLayer.replaceChildren();
    if (!path || path.length < 2) return;
    const line = document.createElementNS(SVG, 'polyline');
    line.setAttribute('points', path.map(([x, y]) => `${x + size / 2},${y + size / 2}`).join(' '));
    this.pathLayer.append(line);
  }
  cancelDrag() {
    this.drawLayer.holdEnd();
    clearTimeout(this.pathTimer); this.pathKey = null; this.drawPath(null);
    if (this.moveLabel) this.moveLabel.hidden = true;
    const drag = this.drag; this.drag = null;
    drag?.draft?.remove();
    if (drag?.node) { drag.node.classList.remove('dragging'); drag.node.style.transform = ''; }
    return drag;
  }
  pointerUp(e) {
    const drag = this.cancelDrag();
    if (!drag || !this.state) return;
    if (drag.draw) { this.drawLayer.up(); return; }
    if (drag.ruler) { this.finishRuler(); return; }
    if (drag.placing) { this.finishPlacement(); return; }
    if (drag.fog) {
      const rect = this.draftRect(drag.start, this.cellAt(e));
      if (this.fogMode === 'terrain') { this.terrainIntent(rect); return; }
      const current = this.hiddenFog();
      this.fogIntent(this.fogMode === 'hide' ? [...current, rect] : current.flatMap(r => subtract(r, rect)));
      return;
    }
    if (!drag.id) return;
    const token = this.state.tokens.find(t => t.id === drag.id);
    if (!token) return;
    const cell = this.state.map.cell_size * this.zoom;
    const x = token.x + Math.round((e.clientX-drag.x)/cell), y = token.y + Math.round((e.clientY-drag.y)/cell);
    // MD-6: beyond the movement left, said and not sent; the GM may still place the token freely (Shift).
    const budget = moveBudget(token, drag.cells ?? Math.max(Math.abs(x - token.x), Math.abs(y - token.y)), this.state, this.lang);
    if (budget.over && !drag.free && this.role !== 'gm') {
      const {unit, factor} = distanceDisplay(this.state.map, this.lang), left = Math.round(budget.left * factor * 10) / 10;
      this.confirm(this.lang === 'en' ? `Beyond your movement: ${left.toLocaleString('en')} ${unit} left. Only the GM can move you further.`
        : `Au-delà de votre déplacement : il vous reste ${left.toLocaleString('fr')} ${unit}. Seul le MJ peut vous déplacer plus loin.`);
      return;
    }
    this.intent(token, x, y, drag.free);
  }
  keyMove(e) {
    const delta = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    if (this.placementSpec && this.draft && (delta || e.key === 'Enter')) {
      // Keyboard placement: arrows move the aim point by one cell, Enter asks the rules (same as lifting the finger).
      e.preventDefault();
      if (e.key === 'Enter') { this.finishPlacement(); return; }
      const aim = this.draft.aim || this.draft.template?.origin || {x: this.state.map.width / 2, y: this.state.map.height / 2};
      this.place({x: aim.x + delta[0], y: aim.y + delta[1]}, false);
      this.scheduleStop();
      return;
    }
    const node = e.target.closest('.token');
    if (!delta || !node || node.disabled) return;
    e.preventDefault();
    const token = this.state.tokens.find(t => t.id === node.dataset.id);
    if (token) this.intent(token, token.x+delta[0], token.y+delta[1], e.shiftKey && this.role === 'gm');
  }
  intent(token, x, y, free = false) {
    if (!this.editable(token) || x < 0 || y < 0 || x+token.size > this.state.map.width || y+token.size > this.state.map.height) return;
    if (x === token.x && y === token.y) return;
    this.shadowRoot.querySelector('.status').textContent = 'Waiting for table confirmation…';
    this.dispatchEvent(new CustomEvent('token-move', {bubbles:true, composed:true,
      detail:{token_id:token.id.slice(6),x,y,expected_version:this.state.version,operation_id:crypto.randomUUID(),...(free ? {override_speed:true} : {})}}));
  }
  /** HA-3: the arrows sit next to the selected token this device may move (a player's own character by default), as
   *  dragging does: never on the TV, which moves nothing. */
  renderLift(cell) {
    let token = this.state.tokens.find(t => t.id === this.selected && this.editable(t));
    if (!token && this.role !== 'gm') token = this.state.tokens.find(t => this.editable(t));
    this.liftControl.hidden = !token;
    if (!token) return;
    const altitude = Number(token.altitude_m) || 0, step = altitudeLabel(0, this.state.map, this.lang).step;
    const [up, down] = this.liftControl.querySelectorAll('button'), amount = altitudeLabel(step, this.state.map, this.lang).short;
    up.setAttribute('aria-label', this.lang === 'en' ? `Go up ${amount}` : `Monter de ${amount}`);
    down.setAttribute('aria-label', this.lang === 'en' ? `Go down ${amount}` : `Descendre de ${amount}`);
    up.title = up.getAttribute('aria-label'); down.title = down.getAttribute('aria-label');
    down.disabled = altitude <= 0;
    this.liftControl.dataset.id = token.id;
    this.liftControl.setAttribute('aria-label', `${this.name(token)} : altitude`);
    Object.assign(this.liftControl.style, {left:`${(token.x + token.size) * cell + 6}px`, top:`${token.y * cell}px`});
  }
  /** One cell up or down at the token's place; the table asks the rules (climbing, flying) and refuses the impossible. */
  liftIntent(direction, free = false) {
    const token = this.state?.tokens.find(t => t.id === this.liftControl.dataset.id);
    if (!token || !this.editable(token)) return;
    const step = altitudeLabel(0, this.state.map, this.lang).step;
    const altitude = Math.max(0, Math.round(((Number(token.altitude_m) || 0) + direction * step) * 100) / 100);
    if (altitude === (Number(token.altitude_m) || 0)) return;
    this.shadowRoot.querySelector('.status').textContent = this.lang === 'en' ? 'Waiting for table confirmation…' : 'En attente de la table…';
    this.dispatchEvent(new CustomEvent('token-move', {bubbles:true, composed:true,
      detail:{token_id:token.id.slice(6), x:token.x, y:token.y, altitude_m:altitude, expected_version:this.state.version,
              operation_id:crypto.randomUUID(), ...(free && this.role === 'gm' ? {override_speed:true} : {})}}));
  }
  fogIntent(fog) {
    if (fog.length > 100) { this.confirm('Trop de zones : révélez ou cachez une zone plus large.'); return; }
    this.confirm('Brouillard envoyé, en attente de la table…');
    this.dispatchEvent(new CustomEvent('fog-change', {bubbles:true, composed:true,
      detail:{fog, expected_version:this.state.version, operation_id:crypto.randomUUID()}}));
  }
  /** MD-15: the GM adds a rectangle of difficult terrain; the zone is a contour in fractions of the map, as in the Studio. */
  terrainIntent(rect) {
    const map = this.state.map, zones = this.state.difficult_terrain?.zones || [];
    if (zones.length >= 500) { this.confirm(this.lang === 'en' ? 'Too many zones of difficult terrain.' : 'Trop de zones de terrain difficile.'); return; }
    const [x0, y0, x1, y1] = [rect.x / map.width, rect.y / map.height, (rect.x + rect.w) / map.width, (rect.y + rect.h) / map.height];
    const zone = {id:'t-' + crypto.randomUUID().slice(0, 8), c:[x0, y0, x1, y0, x1, y1, x0, y1]};
    this.confirm(this.lang === 'en' ? 'Difficult terrain sent, waiting for the table…' : 'Terrain difficile envoyé, en attente de la table…');
    this.dispatchEvent(new CustomEvent('terrain-change', {bubbles:true, composed:true,
      detail:{difficult_terrain:[...zones, zone], expected_version:this.state.version, operation_id:crypto.randomUUID()}}));
  }
  confirm(message = '') { this.shadowRoot.querySelector('.status').textContent = message; }

  // Mesure des distances (CDC Mesure des distances, lot 1) ------------------------------------------------

  /** CDC Dessin et pointeur: this device's tool, {tool: 'pointer'|'freehand'|'line'|'arrow'|'circle', visibility}, or null. */
  set drawTool(spec) {
    // YVE-545: the screens give the same tool again on each update; only a real change drops the gesture under the finger.
    const tool = spec?.tool || null, visibility = spec?.visibility === 'private' ? 'private' : 'shared';
    if (tool === this.drawLayer.tool && visibility === this.drawLayer.visibility) return;
    this.drawLayer.cancel(); this.drawLayer.setTool(tool, visibility);
  }
  get drawTool() { return this.drawLayer.tool; }
  /** `pointer.shown` (DP-1). */
  pointerShow(pointer) { this.drawLayer.pointer(pointer); }
  /** `drawing.stroke` (live), `drawing.created`, `drawing.pinned` (DP-2, DP-4). */
  drawingShow(drawing, live = false) { this.drawLayer.show(live ? {...drawing, live: true} : drawing); }
  /** `drawing.deleted`, or '*' for `drawings.cleared`. */
  drawingClear(id) { this.drawLayer.drop(id); }
  /** The finished drawings still on this screen, newest first. */
  drawingsShown() { return this.drawLayer.visible(); }
  /** Ruler of this device: {measure_id}, or null to leave the tool (its last measure stays until cleared). */
  set ruler(spec) {
    const previous = this.rulerSpec;
    this.rulerSpec = spec || null;
    this.viewport.classList.toggle('measuring', Boolean(spec));
    if (previous && (!spec || spec.measure_id !== previous.measure_id)) { clearTimeout(this.rulerTimer); this.measures.delete(previous.measure_id); this.renderMeasures(); this.outOfSight(false); }
  }
  get ruler() { return this.rulerSpec; }
  /** MD-10: a player measures only the cells their characters know (`vision.cells` with walls, the GM's fog without:
   *  what the table sent this screen); the GM measures everything. The table checks it again. */
  knownCell(cell) {
    if (this.role === 'gm') return true;
    const map = this.state.map, cells = this.state.vision?.cells, inside = r => cell.x >= r.x && cell.x < r.x + r.w && cell.y >= r.y && cell.y < r.y + r.h;
    // A token on this screen is perceived (a silhouette in the dark too): its position is no secret.
    if (this.state.tokens.some(t => inside({x:t.x, y:t.y, w:t.size || 1, h:t.size || 1}))) return true;
    if (cells) return cells[cell.y * map.width + cell.x] !== '0';
    const fog = this.state.fog;
    if (this.hiddenFog().some(inside)) return false;
    return !(fog && !Array.isArray(fog) && fog.enabled) || (fog.revealed || []).some(inside);
  }
  outOfSight(on) {
    if (!on && !this.rulerHidden) return;  // another message of the map stays
    this.rulerHidden = on;
    const text = !on ? '' : this.lang === 'en' ? 'You can only measure what your characters know.' : 'On ne mesure que ce que vos personnages connaissent.';
    if (this.shadowRoot.querySelector('.status').textContent !== text) this.confirm(text);
  }
  /** The ruler follows the finger at once, with its flat length; the rules engine is asked only when it stops. */
  rulerAt(points) {
    const id = this.rulerSpec.measure_id, current = this.measures.get(id);
    this.measures.set(id, {...(current || {}), points, distance: flatDistance(points, this.state.map), approximate: false, local: true, live: true});
    this.renderMeasures();
    this.dispatchEvent(new CustomEvent('measure-draft', {bubbles:true, composed:true, detail:{measure_id: id, points}}));
  }
  scheduleRulerStop() {
    clearTimeout(this.rulerTimer);
    this.rulerTimer = setTimeout(() => { if (this.drag?.ruler) this.finishRuler(); }, STOP_DELAY);
  }
  finishRuler() {
    clearTimeout(this.rulerTimer);
    const ruler = this.rulerSpec && this.measures.get(this.rulerSpec.measure_id);
    if (!ruler) return;
    this.dispatchEvent(new CustomEvent('measure-stop', {bubbles:true, composed:true, detail:{measure_id: this.rulerSpec.measure_id, points: ruler.points}}));
  }
  /** The table's answer for this device's ruler, or a measure shared by someone else (WebSocket `measure.shared`). */
  measureShow(measure) {
    if (!measure || typeof measure.measure_id !== 'string' || !Array.isArray(measure.points)) return;
    const current = this.measures.get(measure.measure_id);
    if (current?.local) {
      // The answer belongs to the points it was asked for: a finger that moved on keeps its live ruler.
      if (JSON.stringify(current.points) !== JSON.stringify(measure.points)) return;
      this.measures.set(measure.measure_id, {...current, distance: measure.distance, approximate: measure.approximate, shared: measure.shared, live: false});
    } else this.measures.set(measure.measure_id, {...measure, local: false});
    this.renderMeasures();
  }
  measureClear(id) {
    if (id === '*') { for (const [key, m] of this.measures) if (!m.local) this.measures.delete(key); }
    else if (!this.measures.get(id)?.local) this.measures.delete(id);
    this.renderMeasures();
  }
  clearRuler() {
    if (!this.rulerSpec) return;
    clearTimeout(this.rulerTimer);
    this.measures.delete(this.rulerSpec.measure_id);
    this.renderMeasures();
  }
  renderMeasures() {
    if (!this.state || !this.measureLayer) return;
    const map = this.state.map, parts = [];
    this.measureLayer.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`);
    for (const [id, m] of this.measures) {
      if (!Array.isArray(m.points) || m.points.length < 2) continue;
      const group = document.createElementNS(SVG, 'g'), centre = p => [p.x + .5, p.y + .5];
      group.dataset.measure = id;
      group.setAttribute('class', 'measure' + (m.shared ? ' shared' : '') + (m.local ? ' mine' : ''));
      const line = document.createElementNS(SVG, 'polyline');
      line.setAttribute('points', m.points.map(p => centre(p).join(',')).join(' '));
      group.append(line);
      for (const p of m.points) {
        const dot = document.createElementNS(SVG, 'circle');
        const [cx, cy] = centre(p);
        Object.entries({cx, cy, r: .14}).forEach(([k, v]) => dot.setAttribute(k, v));
        group.append(dot);
      }
      if (m.distance) {
        const text = document.createElementNS(SVG, 'text'), [x, y] = centre(m.points.at(-1));
        Object.entries({x: x + .35, y: y - .35}).forEach(([k, v]) => text.setAttribute(k, v));
        text.textContent = distanceLabel(m.distance, this.lang, m.approximate);
        group.append(text);
      }
      parts.push(group);
    }
    this.measureLayer.replaceChildren(...parts);
  }

  // Zones d'effet (CDC Zones d'effet, ZE-2 à ZE-8) ----------------------------------------------------------

  /** Template being placed on this device: {placement_id, mode:'template'|'arrow', shape, geometry, size_feet,
   *  width_feet, width_ratio, self_origin, caster}. Null ends placement mode. */
  set placement(spec) {
    const previous = this.placementSpec;
    this.placementSpec = spec || null;
    this.viewport.classList.toggle('placing', Boolean(spec));
    if (!spec) {
      if (previous) this.zones.delete(previous.placement_id);
      this.draft = null; clearTimeout(this.stopTimer); this.hint(''); this.renderZones();
      return;
    }
    const same = previous && previous.placement_id === spec.placement_id;
    // The pad opens on the whole map, like a mini-map (ZE-2); zoom buttons stay available for precision.
    if (!previous && this.state) this.control('reset');
    const keep = same && this.draft ? this.draft : {arrows: [], template: null, aim: null, status: null};
    if (!same || previous.shape !== spec.shape || previous.size_feet !== spec.size_feet || previous.mode !== spec.mode) {
      keep.status = null;
      if (spec.mode === 'template' && spec.geometry === 'emanation') keep.template = this.templateFor(spec, null);
      else if (keep.aim && spec.mode === 'template') keep.template = this.templateFor(spec, keep.aim);
      else if (spec.mode === 'template') keep.template = null;
    }
    this.draft = keep;
    this.hint(spec.mode === 'arrow' ? 'Tracez une flèche du doigt.' : spec.geometry === 'emanation' ? 'Zone autour du lanceur.' : 'Touchez puis glissez pour placer le gabarit.');
    this.storeDraft();
  }
  get placement() { return this.placementSpec; }
  hint(text) { this.zoneHint.textContent = text; }
  pointAt(e) {
    const box = this.board.getBoundingClientRect(), cell = this.state.map.cell_size * this.zoom;
    return {x: (e.clientX - box.left) / cell, y: (e.clientY - box.top) / cell};
  }
  snap(p, centre = false) {
    // ZE-5: snapped to the grid (intersections, or cell centres for arrows) unless the map has no grid.
    if (this.state.map.grid === false) return {x: +p.x.toFixed(2), y: +p.y.toFixed(2)};
    return centre ? {x: Math.floor(p.x) + .5, y: Math.floor(p.y) + .5} : {x: Math.round(p.x), y: Math.round(p.y)};
  }
  casterRect(spec) {
    const token = this.state.tokens.find(t => t.id === spec.caster);
    return token ? {x: token.x, y: token.y, size: token.size} : null;
  }
  templateFor(spec, aim) {
    const base = {shape: spec.shape, geometry: spec.geometry, size_feet: spec.size_feet, width_ratio: spec.width_ratio || 1,
      ...(spec.width_feet ? {width_feet: spec.width_feet} : {})};
    if (spec.geometry === 'emanation') return base;
    if (!aim) return null;
    const directional = ['cone', 'line', 'square_from_face'].includes(spec.geometry);
    const rect = spec.self_origin ? this.casterRect(spec) : null;
    if (rect && directional) {
      let origin = edgePoint(rect, aim);
      if (this.state.map.grid !== false) origin = {x: Math.round(origin.x * 2) / 2, y: Math.round(origin.y * 2) / 2};
      const d = {x: aim.x - origin.x, y: aim.y - origin.y};
      return {...base, origin, direction: Math.hypot(d.x, d.y) > .05 ? {x: +d.x.toFixed(3), y: +d.y.toFixed(3)} : {x: 1, y: 0}};
    }
    const current = this.draft?.template;
    if (directional) {
      const origin = this.draft?.anchor || this.snap(aim);
      const d = {x: aim.x - origin.x, y: aim.y - origin.y};
      const direction = Math.hypot(d.x, d.y) > .3 ? {x: +d.x.toFixed(3), y: +d.y.toFixed(3)} : current?.direction || {x: 1, y: 0};
      return {...base, origin, direction};
    }
    return {...base, origin: this.snap(aim)};
  }
  place(point, starting) {
    const spec = this.placementSpec, draft = this.draft;
    if (!spec || !draft) return;
    const map = this.state.map;
    const aim = {x: Math.max(0, Math.min(map.width, point.x)), y: Math.max(0, Math.min(map.height, point.y))};
    const before = JSON.stringify([draft.template, draft.arrows]);
    if (spec.mode === 'arrow') {
      const p = this.snap(aim, true);
      if (starting) draft.arrows = [...draft.arrows.slice(-4), {start: p, end: p}];
      else if (draft.arrows.length) draft.arrows[draft.arrows.length - 1] = {...draft.arrows.at(-1), end: p};
    } else {
      if (starting && ['cone', 'line', 'square_from_face'].includes(spec.geometry) && !spec.self_origin) draft.anchor = this.snap(aim);
      draft.aim = aim;
      const template = this.templateFor(spec, aim);
      if (JSON.stringify(template) !== JSON.stringify(draft.template)) { draft.template = template; draft.status = null; }
    }
    // Finger jitter, or a new touch on the same snapped point, changes nothing: the verdict and the highlight stay.
    if (JSON.stringify([draft.template, draft.arrows]) === before) return;
    this.storeDraft();
    this.emit('zone-draft', 'drag');
    if (!starting) this.scheduleStop();
  }
  scheduleStop() {
    clearTimeout(this.stopTimer);
    // The finger rests without lifting: same as lifting it (ZE-5b, 3).
    this.stopTimer = setTimeout(() => { if (this.drag?.placing || this.placementSpec) this.emit('zone-stop', 'idle'); }, STOP_DELAY);
  }
  finishPlacement() {
    clearTimeout(this.stopTimer);
    if (!this.placementSpec || !this.draft) return;
    if (this.placementSpec.mode === 'template' && this.placementSpec.geometry === 'emanation' && !this.draft.template)
      this.draft.template = this.templateFor(this.placementSpec, null);
    this.storeDraft();
    this.emit('zone-stop', 'idle');
  }
  emit(type, state) {
    const spec = this.placementSpec, draft = this.draft;
    if (!spec || !draft) return;
    this.dispatchEvent(new CustomEvent(type, {bubbles:true, composed:true, detail:{placement_id: spec.placement_id, state,
      template: spec.mode === 'template' ? draft.template : null, arrows: draft.arrows.map(a => ({start: a.start, end: a.end}))}}));
  }
  /** Rules verdict for this device's draft: green (in range), red (out of range) or neutral (not checked). */
  zoneStatus(status) {
    if (!this.draft) return;
    this.draft.status = status || null;
    const out = status?.in_range === false;
    this.hint(out ? 'Hors de portée' : status?.state === 'checked' ? '' : this.zoneHint.textContent);
    this.storeDraft();
  }
  clearArrows() {
    if (!this.draft) return;
    this.draft.arrows = [];
    this.storeDraft();
    this.emit('zone-draft', 'drag');
  }
  storeDraft() {
    const spec = this.placementSpec, draft = this.draft;
    if (!spec || !draft || !this.state) { this.renderZones(); return; }
    const status = draft.status || {};
    this.zones.set(spec.placement_id, {local: true, expires: Infinity, payload: {placement_id: spec.placement_id,
      state: status.state || 'drag', template: spec.mode === 'template' ? draft.template : null, arrows: draft.arrows,
      user: spec.caster || null, in_range: status.in_range, fallback: status.fallback, touched: status.touched || [],
      cells: status.cells || null}});
    this.renderZones();
  }
  /** A frame from the room (WebSocket `zone.preview`): drawn as received, or removed on `clear`. */
  zonePreview(payload) {
    if (!payload || typeof payload.placement_id !== 'string') return;
    const id = payload.placement_id, current = this.zones.get(id);
    if (current?.local) return;
    if (payload.state === 'clear') this.zones.delete(id);
    else {
      // A checked verdict arrives after the template it belongs to: keep its arrows if the frame has none.
      const merged = {...(current?.payload || {}), ...payload};
      if (!payload.arrows && current?.payload?.arrows) merged.arrows = current.payload.arrows;
      if (payload.state === 'drag' || payload.state === 'idle') { merged.touched = []; merged.cells = null; merged.in_range = undefined; }
      this.zones.set(id, {local: false, expires: Date.now() + (ZONE_TTL[payload.state] || ZONE_TTL.drag), payload: merged});
    }
    this.renderZones();
  }
  clearZones() { for (const [id, zone] of this.zones) if (!zone.local) this.zones.delete(id); this.renderZones(); }
  renderZones() {
    if (!this.state || !this.zoneGroup) return;
    const map = this.state.map, now = Date.now(), touched = new Set(), parts = [];
    this.zoneLayer.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`);
    for (const [id, zone] of this.zones) {
      if (zone.expires < now) { this.zones.delete(id); continue; }
      const p = zone.payload, group = document.createElementNS(SVG, 'g');
      group.dataset.placement = id;
      const tone = p.state === 'active' ? 'lingering' + (p.hidden ? ' secret' : '') + (p.spent ? ' spent' : '')
        : p.fallback ? 'unchecked' : p.in_range === false ? 'invalid' : ['checked', 'submitted'].includes(p.state) ? 'valid' : 'neutral';
      group.setAttribute('class', 'zone ' + tone);
      for (const [x, y] of Array.isArray(p.cells) ? p.cells : []) {
        const cell = document.createElementNS(SVG, 'rect');
        Object.entries({x, y, width: 1, height: 1, class: 'cell'}).forEach(([k, v]) => cell.setAttribute(k, v));
        group.append(cell);
      }
      const footprint = p.template && (p.template.origin_creature || p.user) ? this.state.tokens.find(t => t.id === (p.template.origin_creature || p.user)) : null;
      const shape = p.template ? zonePath(p.template, map, footprint && {x: footprint.x, y: footprint.y, size: footprint.size}) : null;
      if (shape) {
        const node = document.createElementNS(SVG, shape.kind);
        const attrs = shape.kind === 'circle' ? {cx: shape.cx, cy: shape.cy, r: shape.r} : shape.kind === 'rect'
          ? {x: shape.x, y: shape.y, width: shape.w, height: shape.h, rx: shape.rx} : {points: shape.points};
        Object.entries({...attrs, class: 'shape'}).forEach(([k, v]) => node.setAttribute(k, v));
        group.append(node);
      }
      for (const arrow of Array.isArray(p.arrows) ? p.arrows : []) {
        const line = document.createElementNS(SVG, 'line');
        Object.entries({x1: arrow.start.x, y1: arrow.start.y, x2: arrow.end.x, y2: arrow.end.y, class: 'arrow'}).forEach(([k, v]) => line.setAttribute(k, v));
        group.append(line);
      }
      for (const token of Array.isArray(p.touched) ? p.touched : []) touched.add(token);
      parts.push(group);
    }
    this.zoneGroup.replaceChildren(...parts);
    for (const [id, node] of this.nodes) node.classList.toggle('touched', touched.has(id));
    // Frames whose author left mid-drag fade out on their own, even if nothing else redraws the map.
    const next = Math.min(...[...this.zones.values()].map(z => z.expires));
    clearTimeout(this.sweep);
    if (Number.isFinite(next)) this.sweep = setTimeout(() => this.renderZones(), Math.max(1000, next - now + 50));
  }
}
customElements.define('rpg-battlemap', BattleMap);
