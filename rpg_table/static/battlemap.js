/** Authoritative state in, movement and fog intents out; zoom/pan and effects never write game state. */
const CELL_PAN = 40;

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
      :host { display:block; min-width:0; font:14px system-ui; color:#e8edf1; }
      * { box-sizing:border-box; }
      nav { display:flex; gap:6px; flex-wrap:wrap; align-items:center; margin-bottom:8px; }
      nav .fog-tools { display:none; gap:6px; flex-wrap:wrap; align-items:center; margin-left:auto; }
      :host([gm]) nav .fog-tools { display:flex; }
      button { background:#213746; color:inherit; border:1px solid #78909c; border-radius:5px; min-width:36px; min-height:36px; }
      button[aria-pressed="true"] { background:#e7bc72; color:#17272d; border-color:#e7bc72; }
      button:focus-visible,.token:focus-visible { outline:3px solid #f6c66d; outline-offset:2px; }
      .viewport { position:relative; width:100%; height: var(--map-height, min(65vh,560px)); min-height:260px; overflow:hidden; background:radial-gradient(circle at 50% 40%,#18303d,#0b141a 80%); border:1px solid #526575; border-radius:8px; touch-action:none; }
      .viewport.fog-mode { cursor:crosshair; }
      .board { position:absolute; transform-origin:0 0; background-color:#263640; background-repeat:no-repeat; background-size:100% 100%; box-shadow:0 10px 40px #0009; }
      .grid { position:absolute; inset:0; pointer-events:none; background-image:linear-gradient(to right,#ffffff30 1px,transparent 1px),linear-gradient(to bottom,#ffffff30 1px,transparent 1px); }
      .fog { position:absolute; pointer-events:none; background:#05080b; box-shadow:0 0 18px 6px #05080b; }
      :host([gm]) .fog { background:repeating-linear-gradient(45deg,#05080bb0 0 8px,#0d1a22b0 8px 16px); box-shadow:none; outline:1px dashed #8fb3c0; }
      .fog-draft { position:absolute; pointer-events:none; border:2px dashed #e7bc72; background:#e7bc7233; }
      .fog-draft.reveal { border-color:#8fe0c0; background:#8fe0c033; }
      .token { position:absolute; display:flex; align-items:center; justify-content:center; overflow:visible; border:2px solid #f6c66d; border-radius:50%; background:#254e63; color:#fff; font:inherit; padding:2px; text-align:center; overflow-wrap:anywhere; box-shadow:0 3px 8px #000a; }
      .token.npc { border-color:#e0705c; background:#5a2b2b; }
      .token.secret { border-style:dashed; opacity:.75; }
      .token[disabled] { opacity:1; cursor:default; }
      .token.secret[disabled] { opacity:.75; }
      .token .face { position:absolute; inset:0; border-radius:50%; overflow:hidden; }
      .token img { position:absolute; inset:0; width:100%; height:100%; object-fit:cover; }
      .token span { position:relative; background:#112331bf; border-radius:3px; padding:0 2px; font-size:.85em; line-height:1.2; }
      .token.active { border-color:#fff3c4; z-index:3; }
      .token.active::before { content:''; position:absolute; inset:-9px; border-radius:50%; border:3px solid #f6c66d; animation:pulse 1.4s ease-in-out infinite; pointer-events:none; }
      .token.active::after { content:'▼'; position:absolute; top:-1.6em; left:50%; transform:translateX(-50%); color:#f6c66d; font-size:1.1em; text-shadow:0 0 6px #000; animation:bob 1s ease-in-out infinite; pointer-events:none; }
      .token.dragging { z-index:4; opacity:.85; transition:none !important; box-shadow:0 10px 24px #000c; }
      :host([effects]) .token { transition:left .45s cubic-bezier(.2,.9,.3,1.2), top .45s cubic-bezier(.2,.9,.3,1.2), transform .12s; }
      :host([effects]) .token.hit { animation:shake .4s; }
      .float { position:absolute; z-index:5; pointer-events:none; transform:translate(-50%,0); font-weight:800; font-size:16px; white-space:nowrap; padding:2px 8px; border-radius:999px; background:#000a; text-shadow:0 1px 2px #000; animation:rise 1.6s ease-out forwards; }
      .float.damage { color:#ff8a7a; } .float.heal { color:#8fe0a0; } .float.condition { color:#c7a8ff; } .float.resource { color:#8fd0ff; }
      @keyframes pulse { 0%,100% { transform:scale(1); opacity:.9; } 50% { transform:scale(1.12); opacity:.35; } }
      @keyframes bob { 0%,100% { transform:translate(-50%,0); } 50% { transform:translate(-50%,-4px); } }
      @keyframes rise { 0% { opacity:0; transform:translate(-50%,6px) scale(.8); } 15% { opacity:1; transform:translate(-50%,0) scale(1.15); } 100% { opacity:0; transform:translate(-50%,-38px) scale(1); } }
      @keyframes shake { 0%,100% { transform:translateX(0); } 25% { transform:translateX(-4px); } 75% { transform:translateX(4px); } }
      :host(:not([effects])) .token.active::before, :host(:not([effects])) .token.active::after { animation:none; }
      :host(:not([effects])) .float { animation:fade 1.6s forwards; }
      @keyframes fade { 0%,70% { opacity:1; } 100% { opacity:0; } }
      output { min-width:42px; } .status { min-height:1.5em; }
      .reveal-fog { position:absolute; inset:0; pointer-events:none; }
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
      <span class="fog-tools" role="group" aria-label="Brouillard de guerre">
        <button type="button" data-action="fog-hide" aria-pressed="false">Cacher une zone</button>
        <button type="button" data-action="fog-reveal" aria-pressed="false">Révéler une zone</button>
        <button type="button" data-action="fog-all">Tout cacher</button>
        <button type="button" data-action="fog-clear">Tout révéler</button>
      </span>
    </nav><div class="viewport" role="group" aria-label="Battle map"><div class="board"><div class="grid"></div><div class="fog-layer"></div></div></div>
      <div class="status" role="status" aria-live="polite"></div>`;
    this.viewport = this.shadowRoot.querySelector('.viewport');
    this.board = this.shadowRoot.querySelector('.board');
    this.fogLayer = this.shadowRoot.querySelector('.fog-layer');
    this.shadowRoot.querySelector('nav').addEventListener('click', e => { const b = e.target.closest('button'); if (b) this.control(b.dataset.action); });
    this.viewport.addEventListener('wheel', e => {
      e.preventDefault();
      this.setZoom(this.zoom * (e.deltaY < 0 ? 1.15 : 1 / 1.15));
    }, {passive:false});
    this.viewport.addEventListener('pointerdown', e => this.pointerDown(e));
    this.viewport.addEventListener('pointermove', e => this.pointerMove(e));
    this.viewport.addEventListener('pointerup', e => this.pointerUp(e));
    this.viewport.addEventListener('pointercancel', () => this.cancelDrag());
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
  editable(token) {
    return this.role === 'gm' || token.visibility === 'public' && token.owner_sub === this.subject && token.source_ref.startsWith('characters:');
  }
  name(token) { return token.name[this.lang || 'en'] || token.name.en || token.name.fr; }
  render() {
    if (!this.state) return;
    const map = this.state.map, cell = map.cell_size;
    this.toggleAttribute('gm', this.role === 'gm');
    if (this.role !== 'gm' && this.fogMode) this.setFogMode(null);
    this.board.style.width = `${map.width * cell}px`;
    this.board.style.height = `${map.height * cell}px`;
    const url = this.assetURL(map.asset_ref);
    this.board.style.backgroundImage = url ? `url("${url}")` : 'none';
    this.board.querySelector('.grid').style.backgroundSize = `${cell}px ${cell}px`;
    this.board.querySelectorAll('.element,.reveal-fog').forEach(n => n.remove());
    for (const element of this.state.elements || []) {
      if (element.x == null || this.role !== 'gm' && element.visibility !== 'public') continue;
      const node = document.createElement('div');
      node.className = 'element' + (element.visibility === 'public' ? '' : ' hidden');
      node.title = element.label[this.lang || 'en'] || element.label.en || element.label.fr || '';
      Object.assign(node.style, {left:`${element.x * cell}px`, top:`${element.y * cell}px`, width:`${cell}px`, height:`${cell}px`});
      node.append(document.createElement('span')); this.fogLayer.before(node);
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
        const label = document.createElement('span'); label.className = 'label'; node.append(label);
        this.nodes.set(token.id, node); this.board.append(node);
      }
      const name = this.name(token);
      const turn = token.id === active ? ', à son tour' : '';
      node.setAttribute('aria-label', `${name}, ${token.x}, ${token.y}${turn}`);
      node.disabled = !this.editable(token);
      node.classList.toggle('npc', !token.source_ref.startsWith('characters:'));
      node.classList.toggle('secret', token.visibility !== 'public');
      node.classList.toggle('active', token.id === active);
      node.classList.toggle('in-combat', fighting.has(token.id));
      const size = token.size * cell;
      Object.assign(node.style, {left:`${token.x * cell}px`, top:`${token.y * cell}px`, width:`${size}px`, height:`${size}px`});
      const face = node.querySelector('.face');
      const portrait = this.assetURL(token.asset_ref);
      if ((face.dataset.src || '') !== (portrait || '')) {
        face.replaceChildren(); face.dataset.src = portrait || '';
        if (portrait) { const img = document.createElement('img'); img.src = portrait; img.alt = ''; img.draggable = false; face.append(img); }
      }
      node.querySelector('.label').textContent = name;
    }
    for (const [id, node] of this.nodes) if (!seen.has(id)) { node.remove(); this.nodes.delete(id); }
    this.renderFog();
    // Under tokens: a player's own character stays visible even when standing in the fog.
    const fog = this.state.fog;
    if (fog && !Array.isArray(fog) && fog.enabled) this.board.querySelector('.grid').after(this.revealLayer(map, fog.revealed || []));
    if (this.hasAttribute('readonly')) this.control('reset');
    else this.transform();
  }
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
  renderFog() {
    const cell = this.state.map.cell_size;
    this.fogLayer.replaceChildren(...this.hiddenFog().map(rect => {
      const node = document.createElement('div'); node.className = 'fog';
      Object.assign(node.style, {left:`${rect.x*cell}px`, top:`${rect.y*cell}px`, width:`${rect.w*cell}px`, height:`${rect.h*cell}px`});
      return node;
    }));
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
    if (mode) this.confirm(mode === 'hide' ? 'Tracez la zone à cacher sur la carte.' : 'Tracez la zone à révéler sur la carte.');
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
    if (this.fogMode && this.role === 'gm' && !this.hasAttribute('readonly')) {
      e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
      const start = this.cellAt(e);
      const draft = document.createElement('div'); draft.className = 'fog-draft' + (this.fogMode === 'reveal' ? ' reveal' : '');
      this.board.append(draft);
      this.drag = {fog:true, start, draft};
      this.drawDraft(start);
      return;
    }
    const node = e.target.closest('.token');
    if (node && node.disabled) return;
    e.preventDefault(); this.viewport.setPointerCapture(e.pointerId);
    this.drag = {id:node?.dataset.id, node, x:e.clientX, y:e.clientY, pan:{...this.pan}};
  }
  drawDraft(end) {
    const rect = this.draftRect(this.drag.start, end), cell = this.state.map.cell_size;
    Object.assign(this.drag.draft.style, {left:`${rect.x*cell}px`, top:`${rect.y*cell}px`, width:`${rect.w*cell}px`, height:`${rect.h*cell}px`});
    this.drag.rect = rect;
  }
  pointerMove(e) {
    if (!this.drag) return;
    if (this.drag.fog) { this.drawDraft(this.cellAt(e)); return; }
    if (this.drag.id) {
      // Visual preview only: the token snaps back until the table confirms the move.
      this.drag.node.classList.add('dragging');
      this.drag.node.style.transform = `translate(${(e.clientX-this.drag.x)/this.zoom}px,${(e.clientY-this.drag.y)/this.zoom}px)`;
      return;
    }
    this.pan = {x:this.drag.pan.x+e.clientX-this.drag.x, y:this.drag.pan.y+e.clientY-this.drag.y}; this.transform();
  }
  cancelDrag() {
    const drag = this.drag; this.drag = null;
    drag?.draft?.remove();
    if (drag?.node) { drag.node.classList.remove('dragging'); drag.node.style.transform = ''; }
    return drag;
  }
  pointerUp(e) {
    const drag = this.cancelDrag();
    if (!drag || !this.state) return;
    if (drag.fog) {
      const rect = this.draftRect(drag.start, this.cellAt(e));
      const current = this.hiddenFog();
      this.fogIntent(this.fogMode === 'hide' ? [...current, rect] : current.flatMap(r => subtract(r, rect)));
      return;
    }
    if (!drag.id) return;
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
  fogIntent(fog) {
    if (fog.length > 100) { this.confirm('Trop de zones : révélez ou cachez une zone plus large.'); return; }
    this.confirm('Brouillard envoyé, en attente de la table…');
    this.dispatchEvent(new CustomEvent('fog-change', {bubbles:true, composed:true,
      detail:{fog, expected_version:this.state.version, operation_id:crypto.randomUUID()}}));
  }
  confirm(message = '') { this.shadowRoot.querySelector('.status').textContent = message; }
}
customElements.define('rpg-battlemap', BattleMap);
