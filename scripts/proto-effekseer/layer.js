// EV-2b prototype (CDC Effets visuels v1.1, lot 0): Effekseer (EffekseerForWebGL 1.80.8, MIT) drawn in the WebGL
// context of the table's own effects engine (`/static/play/effects.js`), in place of the JB2A clips. The engine keeps
// its particles; Effekseer draws right after PixiJS on each frame. Prototype only, never loaded by the table.
/* global effekseer */

// CC0 samples shipped with the Effekseer editor (effets/readme-samples-effekseer.txt), converted to .efkefc by the
// editor 1.80.8 (`Effekseer -cui -in X.efkproj -o X.efkefc`). They are authored in 3D for a side view, on a Y-up
// ground. `size`: board pixels per Effekseer unit, per pixel of the cue's radius (measured on the screenshots).
// `ground`: an effect drawn on its ground, tipped over so that this ground is the board and its height points to us.
// `shift`: its centre is that many Effekseer units above its origin on the board (the fireball's flames rise).
const EFFECTS = {
  zone_burst: {file: 'Pierre02/FireBall.efkefc', size: 0.35, ground: true, shift: 1.35},
  healing: {file: 'NextSoft01/MagicHeal2.efkefc', size: 0.26, ground: true},
  critical: {file: 'AndrewFM01/hit_eff.efkefc', size: 0.6, ground: false},
};
const MAX_MS = 2000;

export async function createLayer(engine, base, sizes = {}) {
  const started = performance.now();
  // Under the table's CSP (no 'wasm-unsafe-eval') the WebAssembly is refused and neither callback is ever called.
  await new Promise((ok, ko) => {
    effekseer.initRuntime(base + 'runtime/effekseer.wasm', ok, () => ko(new Error('wasm')));
    setTimeout(() => ko(new Error('WebAssembly refusé (CSP sans wasm-unsafe-eval ?)')), 10000);
  });
  const renderer = engine.app.renderer, gl = renderer.gl;
  const context = effekseer.createContext();
  context.init(gl, {instanceMaxCount: 4000, squareMaxCount: 10000});
  // Pixi resets its own state after each Effekseer draw: no need for Effekseer to save and restore it.
  context.setRestorationOfStatesFlag(false);
  const {columns, rows, cell} = engine.host, width = columns * cell, height = rows * cell;
  // A point (x, y) of the board is (x, -y, 0) in Effekseer's world, seen from its Z axis. A camera looking straight down
  // its Y axis would be simpler, but Effekseer's billboards are then drawn edge-on (the critical hit disappears).
  context.setProjectionOrthographic(width, height, 1, 4000);
  context.setCameraLookAt(width / 2, -height / 2, 2000, width / 2, -height / 2, 0, 0, 1, 0);
  const loaded = {};
  await Promise.all(Object.entries(EFFECTS).map(([family, spec]) => new Promise((ok, ko) => {
    loaded[family] = context.loadEffect(base + 'effets/' + spec.file, 1, ok, reason => ko(new Error(`${spec.file}: ${reason}`)));
  })));
  const live = new Set(), blendFuncSeparate = gl.blendFuncSeparate.bind(gl);
  engine.app.ticker.add(ticker => {
    if (!live.size) return;
    context.update(ticker.deltaMS * 60 / 1000);
    // Additive blends (dst ONE) would also add alpha: on the transparent layer of the table, the black background of
    // their textures would show as a dark square. They add light only, as they would over an opaque 3D scene.
    gl.blendFunc = (src, dst) => blendFuncSeparate(src, dst, dst === gl.ONE ? gl.ZERO : src, dst === gl.ONE ? gl.ONE : dst);
    gl.blendFuncSeparate = (src, dst, srcAlpha, dstAlpha) =>
      blendFuncSeparate(src, dst, dst === gl.ONE ? gl.ZERO : srcAlpha, dst === gl.ONE ? gl.ONE : dstAlpha);
    try { context.draw(); } finally { delete gl.blendFunc; delete gl.blendFuncSeparate; }
    renderer.resetState();
  }, null, -50);  // UPDATE_PRIORITY.UTILITY: after PixiJS has rendered (LOW)
  const stats = {ready_ms: Math.round(performance.now() - started), played: 0, errors: 0};

  function start(cue) {
    const spec = EFFECTS[cue.family], effect = loaded[cue.family], host = engine.host;
    const at = cue.zone?.origin ? {x: cue.zone.origin.x * host.cell, y: cue.zone.origin.y * host.cell} : host.token(cue.target);
    if (!at) return;
    const radius = cue.zone?.size_feet ? cue.zone.size_feet / (cue.zone.feet_per_cell || host.feet || 5) * host.cell : at.r;
    try {
      const scale = radius * (sizes[cue.family] ?? spec.size);
      const handle = context.play(effect, at.x, -at.y - (spec.shift || 0) * scale, 0);
      handle.setScale(scale, scale, scale);
      if (spec.ground) handle.setRotation(Math.PI / 2, 0, 0);
      const born = performance.now(), length = Math.min(MAX_MS, cue.duration_ms || 1000);
      let ending = false;
      live.add(handle);
      // One more effect for the engine: its ticker runs (and is measured) while Effekseer still draws.
      engine.live.push({update: () => {
        const age = performance.now() - born;
        // At the planned length the emitters stop and the last particles fade; at 2 s everything stops (§7).
        if (!ending && age > length) { handle.stopRoot(); ending = true; }
        if (age > MAX_MS) handle.stop();
        if (!handle.exists) live.delete(handle);
        return handle.exists;
      }, destroy: () => { handle.stop(); live.delete(handle); }});
      if (!engine.app.ticker.started) { engine.window = null; engine.app.ticker.start(); }
      stats.played++;
    } catch (error) { stats.errors++; }
  }

  return {
    stats,
    // The cues of the server's plan that Effekseer draws; the engine plays the others, and its particles for all.
    play(cues) {
      for (const cue of cues) if (EFFECTS[cue.family] && loaded[cue.family]) setTimeout(() => start(cue), Math.min(MAX_MS, cue.start_ms || 0));
    },
  };
}
