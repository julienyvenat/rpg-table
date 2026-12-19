/** Dessin et pointeur partagé (CDC Dessin et pointeur partagé, lot 0): the map's drawing layer.
 *  Pointers and drawings of the room are drawn here in cells (SVG viewBox = the map), above the tokens and under the
 *  map's labels; the gestures of this device's « Pointer » and « Dessiner » tools are read here and leave the map as
 *  events (`draw-pointer`, `draw-stroke`, `draw-done`). Nothing is kept by the map beyond what the table sent. */
const SVG = 'http://www.w3.org/2000/svg';
export const EPHEMERAL_MS = 8000;  // DP-4: what the table says (`expires_in_ms`) wins
const POINTER_MS = 2400;
const LIVE_MS = 8000;  // a stroke whose author vanished mid-gesture leaves the screens
const FRAME_MS = 50;  // live strokes: ~20 frames per second, under the table's rate limit
const MAX_POINTS = 200;
const HOLD_MS = 600;  // DP-5: a long touch on the map (not on a token) points without choosing a tool

export const DRAW_CSS = `
  .draw-layer { position:absolute; inset:0; width:100%; height:100%; pointer-events:none; overflow:visible; z-index:5; }
  .draw-layer .outline { fill:none; stroke:#000a; stroke-width:.3; stroke-linecap:round; stroke-linejoin:round; }
  .draw-layer .ink { fill:none; stroke-width:.16; stroke-linecap:round; stroke-linejoin:round; }
  .draw-layer .head { stroke:#000a; stroke-width:.06; }
  .draw-layer .ephemeral { animation: draw-fade var(--ttl, 8000ms) linear forwards; }
  .draw-layer .live { opacity:.85; }
  .draw-layer .private .ink { stroke-dasharray:.45 .3; }
  .draw-layer .pointer circle { fill:none; stroke-width:.14; }
  .draw-layer .pointer .dot { stroke:#000a; stroke-width:.05; }
  .draw-layer .pointer .ring { animation: draw-ping 1.2s ease-out 2; transform-box: fill-box; transform-origin: center; }
  @keyframes draw-fade { 0%, 75% { opacity:1; } 100% { opacity:0; } }
  @keyframes draw-ping { from { transform: scale(.3); opacity:1; } to { transform: scale(2.2); opacity:0; } }
  @media (prefers-reduced-motion: reduce) { .draw-layer .pointer .ring { animation:none; } .draw-layer .ephemeral { animation:none; } }
  :host([data-draw-tool]) .viewport { cursor:crosshair; }
  /* DP-5: while a drawing tool is chosen, nothing on the map moves a token, not even the altitude arrows. */
  :host([data-draw-tool]) .lift { display:none !important; }
`;

export class DrawLayer {
  constructor(map, svg) {
    this.map = map; this.svg = svg;
    this.items = new Map();  // drawing_id -> {drawing, timer}
    this.pointers = new Set();
    this.tool = null;  // null | 'pointer' | 'freehand' | 'line' | 'arrow' | 'circle'
    this.visibility = 'shared';
    this.gesture = null;
  }

  // Tool and gestures -------------------------------------------------------------------------------------------

  setTool(tool, visibility = 'shared') {
    this.tool = tool || null; this.visibility = visibility === 'private' ? 'private' : 'shared';
    if (this.tool) this.map.setAttribute('data-draw-tool', this.tool); else this.map.removeAttribute('data-draw-tool');
  }
  point(e) {
    const map = this.map.state.map, p = this.map.pointAt(e);
    const clamp = (v, max) => Math.round(Math.min(max, Math.max(0, v)) * 100) / 100;
    return {x: clamp(p.x, map.width), y: clamp(p.y, map.height)};
  }
  emit(type, detail) { this.map.dispatchEvent(new CustomEvent(type, {bubbles:true, composed:true, detail})); }
  down(e) {
    const p = this.point(e);
    if (this.tool === 'pointer') { this.emit('draw-pointer', p); return true; }
    const id = crypto.randomUUID();
    this.gesture = {drawing_id: id, shape: this.tool, points: this.tool === 'freehand' ? [p] : [p, p], sent: 0};
    this.showLocal();
    return true;
  }
  move(e) {
    const g = this.gesture;
    if (!g) return;
    const p = this.point(e), last = g.points.at(-1);
    if (g.shape === 'freehand') {
      if (Math.hypot(p.x - last.x, p.y - last.y) < .15 || g.points.length >= MAX_POINTS) return;
      g.points.push(p);
    } else g.points[1] = p;
    this.showLocal();
    const now = performance.now();
    if (now - g.sent >= FRAME_MS) { g.sent = now; this.emit('draw-stroke', this.shape(g)); }
  }
  up() {
    const g = this.gesture; this.gesture = null;
    if (!g) return;
    const [a, b] = [g.points[0], g.points.at(-1)];
    // A tap with a pen draws nothing: the table would only get a dot.
    if (g.points.length < 2 || Math.hypot(b.x - a.x, b.y - a.y) < .2 && g.shape !== 'freehand') { this.drop(g.drawing_id); return; }
    this.emit('draw-done', this.shape(g));
  }
  cancel() { if (this.gesture) { this.drop(this.gesture.drawing_id); this.gesture = null; } }
  shape(g) { return {drawing_id: g.drawing_id, shape: g.shape, points: g.points.map(p => ({...p})), visibility: this.visibility}; }
  showLocal() {
    const g = this.gesture;
    this.show({...this.shape(g), color: this.map.drawingColor?.() || '#f2f2f2', live: true, local: true});
  }

  // DP-5: a long touch on an empty spot of the map points, whatever the tool (the token moves keep the short ones).
  hold(e, allowed) {
    clearTimeout(this.holdTimer);
    if (!allowed) return;
    const start = {x: e.clientX, y: e.clientY}, p = this.point(e);
    this.holdStart = start;
    this.holdTimer = setTimeout(() => { this.holdStart = null; this.emit('draw-pointer', p); }, HOLD_MS);
  }
  holdMove(e) {
    if (this.holdStart && Math.hypot(e.clientX - this.holdStart.x, e.clientY - this.holdStart.y) > 8) this.holdEnd();
  }
  holdEnd() { clearTimeout(this.holdTimer); this.holdStart = null; }

  // What the table sends ----------------------------------------------------------------------------------------

  /** `drawing.stroke` (live), `drawing.created` (ephemeral), `drawing.pinned`. */
  show(drawing) {
    if (!drawing || typeof drawing.drawing_id !== 'string' || !Array.isArray(drawing.points)) return;
    const old = this.items.get(drawing.drawing_id);
    // This device's own stroke under the finger is never replaced by the table's echo of an older frame.
    if (drawing.live && old?.drawing.local && !drawing.local && this.gesture?.drawing_id === drawing.drawing_id) return;
    if (drawing.live && old && !old.drawing.live) return;  // a finished drawing never goes back to a live frame
    clearTimeout(old?.timer);
    const ttl = drawing.pinned ? 0 : drawing.live ? LIVE_MS : Number(drawing.expires_in_ms) || EPHEMERAL_MS;
    const item = {drawing: {...drawing, local: drawing.local ?? (this.gesture?.drawing_id === drawing.drawing_id)}, since: performance.now(), ttl};
    if (ttl) item.timer = setTimeout(() => this.drop(drawing.drawing_id), ttl);
    this.items.set(drawing.drawing_id, item);
    this.render();
  }
  drop(id) {
    if (id === '*') { for (const item of this.items.values()) clearTimeout(item.timer); this.items.clear(); }
    else { clearTimeout(this.items.get(id)?.timer); this.items.delete(id); }
    this.render();
  }
  /** The drawings still on this screen, newest first (to pin the last one, DP-4). */
  visible() { return [...this.items.values()].map(i => i.drawing).filter(d => !d.live).reverse(); }
  pointer(p) {
    if (!p || !Number.isFinite(p.x) || !Number.isFinite(p.y) || !this.map.state) return;
    const group = document.createElementNS(SVG, 'g');
    group.setAttribute('class', 'pointer');
    group.dataset.author = p.author_sub || '';
    for (const [cls, r] of [['ring', .9], ['ring', .5], ['dot', .22]]) {
      const c = document.createElementNS(SVG, 'circle');
      c.setAttribute('class', cls); c.setAttribute('cx', p.x); c.setAttribute('cy', p.y); c.setAttribute('r', r);
      c.setAttribute(cls === 'dot' ? 'fill' : 'stroke', p.color || '#f2f2f2');
      if (cls === 'dot') c.style.fill = p.color || '#f2f2f2';
      group.append(c);
    }
    this.pointers.add(group);
    this.svg.append(group);
    setTimeout(() => { group.remove(); this.pointers.delete(group); }, POINTER_MS);
  }

  // Drawing -----------------------------------------------------------------------------------------------------

  render() {
    const state = this.map.state;
    if (!state || !this.svg) return;
    this.svg.setAttribute('viewBox', `0 0 ${state.map.width} ${state.map.height}`);
    const parts = [];
    for (const [id, item] of this.items) {
      const d = item.drawing, group = document.createElementNS(SVG, 'g');
      group.dataset.drawing = id;
      group.dataset.shape = d.shape;
      group.setAttribute('class', 'drawing' + (d.pinned ? ' pinned' : d.live ? ' live' : ' ephemeral') + (d.local ? ' mine' : '') + (d.visibility === 'private' ? ' private' : ''));
      if (!d.pinned && !d.live) group.style.setProperty('--ttl', `${item.ttl}ms`), group.style.animationDelay = `-${Math.round(performance.now() - item.since)}ms`;
      for (const cls of ['outline', 'ink']) {
        const node = this.geometry(d);
        if (!node) continue;
        node.setAttribute('class', cls);
        if (cls === 'ink') node.style.stroke = d.color;
        group.append(node);
      }
      if (d.shape === 'arrow') group.append(this.head(d));
      parts.push(group);
    }
    this.svg.replaceChildren(...parts, ...this.pointers);
  }
  geometry(d) {
    const [a, b] = d.points;
    if (!a) return null;
    if (d.shape === 'circle') {
      const c = document.createElementNS(SVG, 'circle');
      c.setAttribute('cx', a.x); c.setAttribute('cy', a.y); c.setAttribute('r', b ? Math.hypot(b.x - a.x, b.y - a.y) : 0);
      return c;
    }
    const line = document.createElementNS(SVG, 'polyline');
    line.setAttribute('points', (d.shape === 'freehand' ? d.points : [a, b || a]).map(p => `${p.x},${p.y}`).join(' '));
    return line;
  }
  head(d) {
    const [a, b] = d.points, angle = Math.atan2(b.y - a.y, b.x - a.x), size = .55;
    const corner = turn => `${b.x - size * Math.cos(angle + turn)},${b.y - size * Math.sin(angle + turn)}`;
    const head = document.createElementNS(SVG, 'polygon');
    head.setAttribute('class', 'head');
    head.setAttribute('points', `${b.x},${b.y} ${corner(.45)} ${corner(-.45)}`);
    head.style.fill = d.color;
    return head;
  }
}
