/** Authoritative state in, movement intent out; zoom/pan never write game state. */
export class BattleMap extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: 'open'});
    this.zoom = 1;
    this.pan = {x: 0, y: 0};
    this.shadowRoot.innerHTML = `<style>
      :host { display:block; min-width:0; font:14px system-ui; color:#e8edf1; }
      * { box-sizing:border-box; }
      nav { display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin-bottom:8px; }
      button { background:#213746; color:inherit; border:1px solid #78909c; border-radius:5px; min-width:36px; min-height:36px; }
      button:focus-visible,.token:focus-visible { outline:3px solid #f6c66d; outline-offset:2px; }
      .viewport { position:relative; width:100%; height: var(--map-height, min(65vh,560px)); min-height:260px; overflow:hidden; background:#111e27; border:1px solid #526575; border-radius:8px; touch-action:none; }
      .board { position:absolute; transform-origin:0 0; background-color:#263640; background-repeat:no-repeat; background-size:100% 100%; }
      .grid { position:absolute; inset:0; pointer-events:none; background-image:linear-gradient(to right,#ffffff30 1px,transparent 1px),linear-gradient(to bottom,#ffffff30 1px,transparent 1px); }
      .token { position:absolute; display:flex; align-items:center; justify-content:center; overflow:hidden; border:2px solid #f6c66d; border-radius:50%; background:#254e63; color:#fff; font:inherit; padding:2px; text-align:center; overflow-wrap:anywhere; }
      .token[disabled] { opacity:1; cursor:default; }
      .token img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
      .token span { position:relative; background:#112331bf; border-radius:3px; }
      output { min-width:42px; } .status { min-height:1.5em; }
      .fog { position:absolute; inset:0; pointer-events:none; }
      .element { position:absolute; display:flex; align-items:center; justify-content:center; pointer-events:none; }
      .element span { width:60%; height:60%; transform:rotate(45deg); border:2px solid #f6c66d; background:#f6c66d55; }
      .element.hidden span { border-style:dashed; border-color:#c59cff; background:#c59cff33; }
      :host([readonly]) nav { display:none; }
    </style><nav aria-label="Map controls">
      <button type="button" data-action="out" aria-label="Zoom out">−</button>
      <output aria-label="Zoom">100%</output>
      <button type="button" data-action="in" aria-label="Zoom in">+</button>
      <button type="button" data-action="reset">Fit map</button>
      <button type="button" data-action="left" aria-label="Pan left">←</button>
      <button type="button" data-action="up" aria-label="Pan up">↑</button>
      <button type="button" data-action="down" aria-label="Pan down">↓</button>
      <button type="button" data-action="right" aria-label="Pan right">→</button>
    </nav><div class="viewport" role="group" aria-label="Battle map"><div class="board"><div class="grid"></div></div></div>
      <div class="status" role="status" aria-live="polite"></div>`;
    this.viewport = this.shadowRoot.querySelector('.viewport');
    this.board = this.shadowRoot.querySelector('.board');
    this.shadowRoot.querySelector('nav').addEventListener('click', e => this.control(e.target.dataset.action));
    this.viewport.addEventListener('wheel', e => {
      e.preventDefault();
      this.setZoom(this.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15));
    }, {passive:false});
    this.viewport.addEventListener('pointerdown', e => this.pointerDown(e));
    this.viewport.addEventListener('pointermove', e => this.pointerMove(e));
    this.viewport.addEventListener('pointerup', e => this.pointerUp(e));
    this.viewport.addEventListener('pointercancel', () => { this.drag = null; });
    this.board.addEventListener('keydown', e => this.keyMove(e));
  }
  set snapshot(value) {
    this.state = value;
    this.render();
  }
  get snapshot() { return this.state; }
  assetURL(ref) {
    const match = /^media:asset\/([0-9a-f-]{36})$/.exec(ref || '');
    if (!match || !/^[0-9a-f-]{36}$/.test(this.sessionId || '')) return null;
    // The shared TV asks for the public, server-masked image even when a GM signed in on it.
    return `/api/v1/sessions/${this.sessionId}/assets/${match[1]}/file${this.view === 'tv' ? '?view=tv' : ''}`;
  }
  editable(token) {
    return this.role === 'gm' || token.visibility === 'public' && token.owner_sub === this.subject && token.source_ref.startsWith('characters:');
  }
  render() {
    if (!this.state) return;
    const map = this.state.map;
    this.board.style.width = `${map.width * map.cell_size}px`;
    this.board.style.height = `${map.height * map.cell_size}px`;
    const url = this.assetURL(map.asset_ref);
    this.board.style.backgroundImage = url ? `url("${url}")` : 'none';
    this.board.querySelector('.grid').style.backgroundSize = `${map.cell_size}px ${map.cell_size}px`;
    this.board.querySelectorAll('.token,.element,.fog').forEach(n => n.remove());
    for (const element of this.state.elements || []) {
      if (element.x == null || this.role !== 'gm' && element.visibility !== 'public') continue;
      const node = document.createElement('div');
      node.className = 'element' + (element.visibility === 'public' ? '' : ' hidden');
      node.title = element.label[this.lang || 'en'] || element.label.en || element.label.fr || '';
      Object.assign(node.style, {left:`${element.x * map.cell_size}px`, top:`${element.y * map.cell_size}px`, width:`${map.cell_size}px`, height:`${map.cell_size}px`});
      node.append(document.createElement('span')); this.board.append(node);
    }
    for (const token of this.state.tokens) {
      // Also keep MJ-only items out of a mistakenly overbroad client snapshot.
      if (this.role !== 'gm' && token.visibility !== 'public') continue;
      const node = document.createElement('button');
      node.type = 'button'; node.className = 'token'; node.dataset.id = token.id;
      const name = token.name[this.lang || 'en'] || token.name.en || token.name.fr;
      node.setAttribute('aria-label', `${name}, ${token.x}, ${token.y}`);
      node.disabled = !this.editable(token);
      const size = token.size * map.cell_size;
      Object.assign(node.style, {left:`${token.x * map.cell_size}px`, top:`${token.y * map.cell_size}px`, width:`${size}px`,height:`${size}px`});
      const portrait = this.assetURL(token.asset_ref);
      if (portrait) {
        const img = document.createElement('img'); img.src = portrait; img.alt = ''; img.draggable = false; node.append(img);
      }
      const label = document.createElement('span'); label.textContent = name; node.append(label); this.board.append(node);
    }
    // Under tokens: a player's own character stays visible even when standing in the fog.
    if (this.state.fog?.enabled) this.board.querySelector('.grid').after(this.fogLayer(map, this.state.fog.revealed || []));
    if (this.hasAttribute('readonly')) this.control('reset');
    else this.transform();
  }
  fogLayer(map, revealed) {
    // Players' image is already masked server-side; this layer also covers grid-only maps and shows the GM what is hidden.
    const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
    svg.setAttribute('class', 'fog'); svg.setAttribute('viewBox', `0 0 ${map.width} ${map.height}`); svg.setAttribute('preserveAspectRatio', 'none');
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
  transform() {
    this.board.style.transform = `translate(${this.pan.x}px,${this.pan.y}px) scale(${this.zoom})`;
    this.shadowRoot.querySelector('output').textContent = `${Math.round(this.zoom * 100)}%`;
  }
  setZoom(value) {
    const next = Math.min(4, Math.max(.1, value));
    const x = this.viewport.clientWidth / 2, y = this.viewport.clientHeight / 2;
    this.pan = {x:x-(x-this.pan.x)*next/this.zoom, y:y-(y-this.pan.y)*next/this.zoom};
    this.zoom = next; this.transform();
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
    const delta = {left:[40,0],right:[-40,0],up:[0,40],down:[0,-40]}[action];
    if (delta) { this.pan.x += delta[0]; this.pan.y += delta[1]; this.transform(); }
  }
  pointerDown(e) {
    if (e.button !== 0 || !this.state) return;
    const node = e.target.closest('.token');
    if (node && node.disabled) return;
    e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
    this.drag = {id:node?.dataset.id, x:e.clientX, y:e.clientY, pan:{...this.pan}};
  }
  pointerMove(e) {
    if (!this.drag || this.drag.id) return;
    this.pan = {x:this.drag.pan.x+e.clientX-this.drag.x, y:this.drag.pan.y+e.clientY-this.drag.y}; this.transform();
  }
  pointerUp(e) {
    const drag = this.drag; this.drag = null;
    if (!drag?.id || !this.state) return;
    const token = this.state.tokens.find(t => t.id === drag.id);
    if (!token) return;
    const cell = this.state.map.cell_size * this.zoom;
    this.intent(token, token.x + Math.round((e.clientX-drag.x)/cell), token.y + Math.round((e.clientY-drag.y)/cell));
  }
  keyMove(e) {
    const delta = {ArrowLeft:[-1,0],ArrowRight:[1,0],ArrowUp:[0,-1],ArrowDown:[0,1]}[e.key];
    const node = e.target.closest('.token');
    if (!delta || !node || node.disabled) return;
    e.preventDefault();
    const token = this.state.tokens.find(t => t.id === node.dataset.id);
    if (token) this.intent(token, token.x+delta[0], token.y+delta[1]);
  }
  intent(token, x, y) {
    if (!this.editable(token) || x < 0 || y < 0 || x+token.size > this.state.map.width || y+token.size > this.state.map.height) return;
    if (x === token.x && y === token.y) return;
    this.shadowRoot.querySelector('.status').textContent = 'Waiting for table confirmation…';
    this.dispatchEvent(new CustomEvent('token-move', {bubbles:true, composed:true,
      detail:{token_id:token.id.slice(6),x,y,expected_version:this.state.version,operation_id:crypto.randomUUID()}}));
  }
  confirm(message = '') { this.shadowRoot.querySelector('.status').textContent = message; }
}
customElements.define('rpg-battlemap', BattleMap);
