/* Resident DJ visuals: a small window in the spirit of the old media-player
 * visualizers, that you drag, resize and blow up to full screen, and that
 * moves between three looks as the set goes:
 *
 *   classic   spectrum bars and an oscilloscope line, LCD style
 *   flow      soft plasma; colour from the track's key, speed from its energy
 *   upgraded  a beat-locked tunnel drawn on the graphics chip (WebGL)
 *
 * On "Auto" the look follows the set: the planned energy of the track and the
 * energy of the bar playing now pick it, a change only lands on a phrase
 * boundary, and when the next track wants another look the two looks blend
 * over the length of the DJ's mix. The colour slides from one key to the
 * next during that same mix.
 *
 * It only reads: the sound through the engine's analyser (a side branch off the
 * master, after the compressor) and the beat grid through engine.visualFrame().
 * Drawing runs on requestAnimationFrame, apart from the engine's ticker, and
 * stops when the window is closed, minimised or the tab is hidden.
 *
 *   const vis = DJVisual.attach(engine);   // once
 *   vis.update(state);                     // from the view's onState render
 */
(function (root) {
'use strict';
const C = root.DJCore;
const LOOKS = ['classic', 'flow', 'upgraded'];
const LOOK_NAMES = { auto: 'Auto', classic: 'Classic', flow: 'Flow', upgraded: 'Upgraded', studio: 'Studio' };
const TABS = ['auto', ...LOOKS, 'studio'];   // studio: your own visual (dj_studio.js), never picked by Auto
const STORE = 'dj-visual-v1';
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const frac = x => x - Math.floor(x);
const smooth = x => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };

/** Camelot key -> hue (0..1). Neighbours on the wheel mix well, so they get
 * neighbouring colours; minor keys (A) a little cooler and deeper. */
function keyColour(camelot) {
    const m = /^(\d{1,2})\s*([AB])$/i.exec(String(camelot || ''));
    if (!m) return { hue: 0.62, minor: 0 };
    const n = clamp(parseInt(m[1], 10), 1, 12);
    return { hue: frac((n - 1) / 12 + 0.55), minor: m[2].toUpperCase() === 'A' ? 1 : 0 };
}
/** Shortest way round the colour wheel from a to b, `t` of the way. */
const hueLerp = (a, b, t) => { let d = b - a; if (d > 0.5) d -= 1; if (d < -0.5) d += 1; return frac(a + d * t); };

/** Energy -> look, with a margin so a value on the edge does not flip back and forth. */
function lookFor(e, current) {
    const m = 0.05;
    if (current === 'classic') return e > 0.45 + m ? (e > 0.7 + m ? 'upgraded' : 'flow') : 'classic';
    if (current === 'upgraded') return e < 0.7 - m ? (e < 0.45 - m ? 'classic' : 'flow') : 'upgraded';
    return e < 0.45 - m ? 'classic' : e > 0.7 + m ? 'upgraded' : 'flow';
}
const oneHot = look => ({ classic: +(look === 'classic'), flow: +(look === 'flow'), upgraded: +(look === 'upgraded') });

const CSS = `
#dj-vis{position:fixed;z-index:60;display:flex;flex-direction:column;min-width:260px;min-height:190px;resize:both;overflow:hidden;
  border-radius:10px;border:1px solid #2b3a55;background:#05080f;box-shadow:0 12px 40px rgba(0,0,0,.6),inset 0 1px 0 rgba(255,255,255,.08);
  font:12px system-ui,sans-serif;color:#cfe3ff;user-select:none}
#dj-vis.hidden{display:none}
#dj-vis.min{resize:none;height:auto!important;min-height:0}
#dj-vis.min .djv-stage,#dj-vis.min .djv-lcd{display:none}
#dj-vis .djv-bar{display:flex;align-items:center;gap:6px;padding:4px 6px 4px 10px;cursor:move;
  background:linear-gradient(#2d4270,#16233f 55%,#0e1830);border-bottom:1px solid #000;text-shadow:0 1px 0 #000}
#dj-vis .djv-title{font-weight:600;letter-spacing:.02em;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;flex:1}
#dj-vis .djv-looks{display:flex;border:1px solid #0a1222;border-radius:6px;overflow:hidden}
#dj-vis .djv-looks button{padding:1px 6px;font-size:11px;background:linear-gradient(#22345a,#152340);color:#9fb6dc;border-right:1px solid #0a1222}
#dj-vis .djv-looks button:last-child{border-right:0}
#dj-vis .djv-looks button.on{background:linear-gradient(#5d8be0,#2c56a8);color:#fff}
#dj-vis .djv-looks button:disabled{opacity:.35}
#dj-vis .djv-btn{width:18px;height:18px;border-radius:50%;font-size:11px;line-height:16px;text-align:center;color:#dfe9ff;
  background:radial-gradient(circle at 35% 30%,#7a96c8,#2a3f69 70%);border:1px solid #0a1222}
#dj-vis .djv-btn.x{background:radial-gradient(circle at 35% 30%,#ff9a8a,#a3291c 70%)}
#dj-vis .djv-stage{position:relative;flex:1;min-height:0;background:#000;cursor:zoom-in}
#dj-vis .djv-stage canvas{position:absolute;inset:0;width:100%;height:100%;display:block;transition:opacity .25s linear}
#dj-vis .djv-lcd{font:11px/1.35 ui-monospace,Consolas,monospace;color:#7dffb0;background:#020604;border-top:1px solid #0d2a18;
  padding:4px 8px;text-shadow:0 0 6px rgba(80,255,150,.45);white-space:nowrap;overflow:hidden}
#dj-vis .djv-lcd div{overflow:hidden;text-overflow:ellipsis}
#dj-vis .djv-lcd .dim{color:#3f9a68}
#dj-vis.fs,#dj-vis.max{inset:0!important;width:100%!important;height:100%!important;border-radius:0;resize:none;border:0}
#dj-vis.fs .djv-bar{position:absolute;top:0;left:0;right:0;z-index:2;opacity:0;transition:opacity .3s}
#dj-vis.fs:hover .djv-bar{opacity:.92}
#dj-vis.fs .djv-lcd{position:absolute;left:16px;bottom:16px;border:1px solid #0d2a18;border-radius:6px;font-size:15px;opacity:.85;max-width:70%}
#dj-vis.fs .djv-stage{cursor:zoom-out}
#dj-vis .djv-sp{position:absolute;left:6px;bottom:6px;z-index:1;max-width:calc(100% - 12px);max-height:calc(100% - 12px);overflow:auto;cursor:default;
  background:rgba(5,8,15,.84);border:1px solid #2b3a55;border-radius:8px;padding:3px 6px;font-size:11px}
#dj-vis .djv-sp.hidden{display:none}
#dj-vis .djv-sp-t{color:#cfe3ff;font-weight:600;font-size:11px;background:none}
#dj-vis .djv-sp-b{display:grid;grid-template-columns:auto 1fr;gap:3px 6px;align-items:center;margin:3px 0 2px}
#dj-vis .djv-sp.shut .djv-sp-b{display:none}
#dj-vis .djv-sp select,#dj-vis .djv-sp input{font-size:11px;background:#0c1426;color:#cfe3ff;border:1px solid #2b3a55;border-radius:4px;max-width:150px}
`;

// Post effects over the whole picture, picked per scene by the director (switchScene): at most two at once in
// Upgraded, only a whisper of grain or bloom in Flow, none in Classic. Values are the full strength (0..1).
const POST_FX = ['quad', 'kal', 'hue', 'bloom', 'vhs', 'edge', 'poster', 'grain', 'vig'];
const POST_FULL = { quad: 1, kal: 1, hue: 1, bloom: 0.8, vhs: 0.8, edge: 0.85, poster: 0.7, grain: 0.6, vig: 0.8 };
const POST_GEOMETRIC = ['quad', 'kal'];

class Visual {
    constructor(engine, opts) {
        this.engine = engine;
        this.opts = opts || {};
        this.mode = 'auto';            // auto, or a pinned look
        this.look = 'classic';         // the look Auto settled on
        this.weights = oneHot('classic');
        this.state = null;
        this.hue = 0.62; this.minor = 0;
        this.eSm = 0.4; this.level = 0; this.bassAvg = 0.2; this.onsetPulse = 0;
        this.peaks = new Float32Array(40); this.bars = new Float32Array(40);
        this.lastBar = NaN; this.lastLookBar = -1e9; this.lastLookAt = 0;
        this.frames = 0; this.lastFrame = 0; this.raf = null; this.time0 = performance.now();
        this.glScale = 1; this.frameMs = 16; this.glScaleAt = 0;   // fewer shader pixels when frames are slow
        this.debug = { pulse: 0, bar: 0, beat: NaN, mix: 0, frames: 0, fromGrid: false };
        this.userClosed = false;
        // the director (chooseLook): level, scene, transition, effects
        this.vlevel = 'classic'; this.vbeat = 0; this.lastGridBeat = NaN; this.barsSince = 0; this.hold = 16; this.prevMix = 0;
        this.sceneA = 0; this.seedA = Math.random(); this.tr = null; this.nextAsked = false;
        this.fx = { fb: 0.3, zoom: 1.004, rot: 0.002, chroma: 0, flash: 0, glitch: 0, mirror: false, speed: 0.7, kalN: 6, hueRot: 0 };
        for (const k of POST_FX) this.fx[k] = 0;
        this.fxTarget = Object.assign({}, this.fx); this.hueCycle = 0; this.hueShift = 0; this.hueShiftTarget = 0; this.punch = 0;
        this.load();
        this.build();
        document.addEventListener('visibilitychange', () => this.wake());
        this.wake();
    }

    // ── window ───────────────────────────────────────────────────────────
    build() {
        if (!document.getElementById('dj-vis-css')) {
            const st = document.createElement('style'); st.id = 'dj-vis-css'; st.textContent = CSS; document.head.appendChild(st);
        }
        const w = this.win = document.createElement('div');
        w.id = 'dj-vis'; w.className = 'hidden'; w.setAttribute('role', 'region'); w.setAttribute('aria-label', 'Resident DJ visuals');
        w.innerHTML = `<div class="djv-bar"><span class="djv-title" title="Resident DJ · Visuals">Resident DJ</span>
            <span class="djv-looks">${TABS.map(k => `<button type="button" data-look="${k}" title="${k === 'auto' ? 'Follow the set' : k === 'studio' ? 'Build your own visual' : 'Keep this look'}">${LOOK_NAMES[k]}</button>`).join('')}</span>
            <button type="button" class="djv-btn" data-act="next" title="Next visual (N)">»</button>
            <button type="button" class="djv-btn" data-act="min" title="Minimise">–</button>
            <button type="button" class="djv-btn" data-act="fs" title="Full screen (or double-click the picture)">□</button>
            <button type="button" class="djv-btn x" data-act="close" title="Close (the Visuals button opens it again)">×</button></div>
            <div class="djv-stage"><canvas class="djv-gl"></canvas><canvas class="djv-2d"></canvas><canvas class="djv-studio" style="opacity:0"></canvas>${this.studioPanel()}</div>
            <div class="djv-lcd"><div class="now">RESIDENT DJ · waiting for the set</div><div class="next dim">&nbsp;</div></div>`;
        document.body.appendChild(w);
        const r = this.rect || { w: 380, h: 270 };
        w.style.width = r.w + 'px'; w.style.height = r.h + 'px';
        w.style.left = (r.x != null ? r.x : Math.max(8, innerWidth - r.w - 24)) + 'px';
        w.style.top = (r.y != null ? r.y : Math.max(8, innerHeight - r.h - 110)) + 'px';
        this.keepOnScreen();
        this.c2 = w.querySelector('.djv-2d'); this.cg = w.querySelector('.djv-gl');
        this.g2 = this.c2.getContext('2d');
        this.glx = root.DJScenes ? root.DJScenes.createRenderer(this.cg) : null;
        this.cg.addEventListener('webglcontextlost', e => { e.preventDefault(); this.glx = null; this.syncButtons(); });
        this.cs = w.querySelector('.djv-studio');
        this.studio = root.DJStudio ? new root.DJStudio.Studio(this.cs) : null;
        this.wireStudio();
        this.lcdNow = w.querySelector('.now'); this.lcdNext = w.querySelector('.next');
        w.querySelectorAll('[data-look]').forEach(b => b.addEventListener('click', () => this.setMode(b.dataset.look)));
        w.querySelector('[data-act="next"]').addEventListener('click', () => this.next());
        addEventListener('keydown', e => {
            if ((e.key === 'n' || e.key === 'N') && this.isOpen && !e.ctrlKey && !e.metaKey && !e.altKey
                && !(document.activeElement && ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName))) this.next();
        });
        w.querySelector('[data-act="min"]').addEventListener('click', () => { w.classList.toggle('min'); this.save(); this.wake(); });
        w.querySelector('[data-act="fs"]').addEventListener('click', () => this.toggleFull());
        w.querySelector('[data-act="close"]').addEventListener('click', () => this.close());
        w.querySelector('.djv-stage').addEventListener('dblclick', () => this.toggleFull());
        document.addEventListener('fullscreenchange', () => {
            w.classList.toggle('fs', document.fullscreenElement === w);
            if (document.fullscreenElement !== w) w.classList.remove('max');
            this.resize();
        });
        this.drag(w.querySelector('.djv-bar'));
        if (root.ResizeObserver) new ResizeObserver(() => { this.resize(); this.saveSoon(); }).observe(w);
        this.syncButtons();
        this.resize();
    }

    // ── Studio tab: the settings panel over the picture ──────────────────
    studioPanel() {
        const S = root.DJStudio;
        if (!S) return '';
        const opts = (o, none) => (none ? '<option value="none">None</option>' : '') + Object.keys(o).map(k => `<option value="${k}">${typeof o[k] === 'string' ? o[k] : o[k].name}</option>`).join('');
        return `<div class="djv-sp hidden"><button type="button" class="djv-sp-t" title="Show or hide the settings">Studio ▾</button><div class="djv-sp-b">
            <label>Start from</label><select data-k="preset"><option value="">Pick a preset…</option>${Object.keys(S.PRESETS).map(n => `<option>${n}</option>`).join('')}</select>
            <label>Layout</label><select data-k="layout">${opts(S.LAYOUTS)}</select>
            <label>Layer</label><select data-k="layer">${opts(S.LAYOUTS, true)}</select>
            <label>Colours</label><select data-k="palette">${opts(S.PALETTES)}</select>
            <label>Background</label><select data-k="background">${opts(S.BACKGROUNDS)}</select>
            <label>Glow</label><input type="range" data-k="glow" min="0" max="1" step="0.05">
            <label>Trails</label><input type="range" data-k="trails" min="0" max="0.95" step="0.05"></div></div>`;
    }
    wireStudio() {
        const p = this.win.querySelector('.djv-sp');
        if (!p || !this.studio) return;
        this.sp = p;
        this.studio.onchange = () => this.syncStudio();
        p.addEventListener('dblclick', e => e.stopPropagation());
        p.addEventListener('keydown', e => e.stopPropagation());
        if (this.studio.settings.panelShut) p.classList.add('shut');
        p.querySelector('.djv-sp-t').addEventListener('click', () => { p.classList.toggle('shut'); this.studio.set({ panelShut: p.classList.contains('shut') }); });
        p.querySelectorAll('[data-k]').forEach(el => el.addEventListener(el.tagName === 'SELECT' ? 'change' : 'input', () => {
            const k = el.dataset.k;
            if (k === 'preset') { if (el.value) this.studio.preset(el.value); el.value = ''; }
            else this.studio.set({ [k]: el.type === 'range' ? parseFloat(el.value) : el.value });
            this.syncStudio();
        }));
        this.syncStudio();
    }
    syncStudio() {
        if (!this.sp) return;
        const st = this.studio.settings;
        this.sp.querySelectorAll('[data-k]').forEach(el => { if (el.dataset.k !== 'preset') el.value = st[el.dataset.k]; });
    }

    drag(handle) {
        let sx, sy, ox, oy, id = null;
        handle.addEventListener('pointerdown', e => {
            if (e.target.closest('button') || this.win.classList.contains('fs') || this.win.classList.contains('max')) return;
            id = e.pointerId; handle.setPointerCapture(id);
            sx = e.clientX; sy = e.clientY; ox = this.win.offsetLeft; oy = this.win.offsetTop;
        });
        handle.addEventListener('pointermove', e => {
            if (e.pointerId !== id) return;
            this.win.style.left = (ox + e.clientX - sx) + 'px'; this.win.style.top = (oy + e.clientY - sy) + 'px';
            this.keepOnScreen();
        });
        const end = e => { if (e.pointerId === id) { id = null; this.save(); } };
        handle.addEventListener('pointerup', end); handle.addEventListener('pointercancel', end);
        addEventListener('resize', () => this.keepOnScreen());
    }

    keepOnScreen() {
        const w = this.win;
        w.style.left = clamp(w.offsetLeft, 0, Math.max(0, innerWidth - 120)) + 'px';
        w.style.top = clamp(w.offsetTop, 0, Math.max(0, innerHeight - 40)) + 'px';
    }

    toggleFull() {
        const w = this.win;
        if (document.fullscreenElement === w) { document.exitFullscreen(); return; }
        if (w.classList.contains('max')) { w.classList.remove('max'); this.resize(); return; }
        if (w.requestFullscreen) w.requestFullscreen().catch(() => { w.classList.add('max'); this.resize(); });
        else { w.classList.add('max'); this.resize(); }   // iPhone: no element full screen, fill the window instead
    }

    open() {
        this.userClosed = false; this.win.classList.remove('hidden');
        if (this.startMin) { this.win.classList.add('min'); this.startMin = false; }
        this.save(); this.resize(); this.wake();
    }
    close() {
        if (document.fullscreenElement === this.win) document.exitFullscreen();
        this.userClosed = true; this.win.classList.add('hidden'); this.save(); this.wake();
    }
    toggle() { if (this.win.classList.contains('hidden')) this.open(); else this.close(); }
    get isOpen() { return !this.win.classList.contains('hidden'); }

    setMode(m) {
        if (m === 'studio' && !this.studio) return;
        if (m !== 'auto' && m !== 'classic' && m !== 'studio' && !this.glx) return;     // no WebGL: only classic (and the 2D studio)
        this.mode = m;
        this.syncButtons(); this.save();
    }
    syncButtons() {
        this.win.querySelectorAll('[data-look]').forEach(b => {
            b.classList.toggle('on', b.dataset.look === this.mode);
            b.disabled = (!this.glx && (b.dataset.look === 'flow' || b.dataset.look === 'upgraded')) || (b.dataset.look === 'studio' && !this.studio);
        });
        if (!this.glx && this.mode !== 'auto' && !(this.mode === 'studio' && this.studio)) this.mode = 'classic';
        if (this.sp) this.sp.classList.toggle('hidden', this.mode !== 'studio');
    }

    resize() {
        const st = this.win.querySelector('.djv-stage');
        const w = Math.max(1, st.clientWidth), h = Math.max(1, st.clientHeight);
        const d2 = Math.min(root.devicePixelRatio || 1, 2);
        // The shader is the costly part: cap its pixels (about 2 million) on big screens.
        let dg = Math.min(root.devicePixelRatio || 1, 1.5);
        dg = Math.min(dg, Math.sqrt(2.1e6 / (w * h))) * this.glScale;
        this.c2.width = Math.round(w * d2); this.c2.height = Math.round(h * d2);
        this.cg.width = Math.max(1, Math.round(w * dg)); this.cg.height = Math.max(1, Math.round(h * dg));
        this.scale2 = d2;
    }

    load() {
        try {
            const s = JSON.parse(localStorage.getItem(STORE) || '{}');
            if (s.mode) this.mode = s.mode;
            if (s.rect) this.rect = s.rect;
            this.startMin = !!s.min;
        } catch (e) { /* first visit */ }
    }
    save() {
        try {
            const w = this.win;
            const rect = (w.classList.contains('fs') || w.classList.contains('max')) ? this.rect
                : { x: w.offsetLeft, y: w.offsetTop, w: w.offsetWidth, h: w.classList.contains('min') ? (this.rect || {}).h || 270 : w.offsetHeight };
            this.rect = rect;
            localStorage.setItem(STORE, JSON.stringify({ mode: this.mode, rect, min: w.classList.contains('min') }));
        } catch (e) { /* private mode */ }
    }
    saveSoon() { clearTimeout(this.saveT); this.saveT = setTimeout(() => this.save(), 400); }

    // ── state from the view ─────────────────────────────────────────────
    update(s) {
        const was = this.state;
        this.state = s;
        // The window opens only from the Visuals button (Rainer, 2026-12-21): never by itself when a set
        // starts or the page loads. Its look (tab), place and size are remembered, the open state is not.
        void was;
        if (this.studio && s && s.current) this.studio.setArt(`/api/art/${s.current.track_id}`);
        this.lcd(s);
        this.wake();
    }

    lcd(s) {
        const t = s && s.current;
        if (!t) { this.lcdNow.textContent = 'RESIDENT DJ · waiting for the set'; this.lcdNext.innerHTML = '&nbsp;'; return; }
        const g = s.grid || {}, bpm = (g.bpm || t.bpm || 0) * (s.rate || 1);
        const mm = v => { v = Math.max(0, Math.round(v || 0)); return `${Math.floor(v / 60)}:${String(v % 60).padStart(2, '0')}`; };
        this.lcdNow.textContent = `${s.paused ? '❚❚' : '▶'} ${t.artist ? t.artist + ' – ' : ''}${t.title || 'Track ' + t.track_id}  ·  ${bpm ? bpm.toFixed(1) + ' BPM' : ''} ${g.camelot || t.camelot || ''}`;
        const nx = (s.queue || [])[s.idx + 1];
        let line = s.mode === 'done' ? 'SET FINISHED' : nx ? `NEXT ${nx.artist ? nx.artist + ' – ' : ''}${nx.title || 'Track ' + nx.track_id}` : 'LAST TRACK OF THE SET';
        if (s.inTransition && s.window) line = `MIXING · ${C.describeTransition(s.window)}  →  ${nx ? (nx.title || '') : ''}`;
        else if (s.window && nx) line += `  ·  mix in ${mm(s.window.toMix)}`;
        this.lcdNext.textContent = line;
    }

    // ── drawing loop ────────────────────────────────────────────────────
    wake() {
        const run = this.isOpen && !this.win.classList.contains('min') && !document.hidden;
        if (run && !this.raf) this.raf = requestAnimationFrame(ts => this.frame(ts));
        if (!run && this.raf) { cancelAnimationFrame(this.raf); this.raf = null; }
    }

    frame(ts) {
        this.raf = null;
        if (!(this.isOpen && !this.win.classList.contains('min') && !document.hidden)) return;
        this.raf = requestAnimationFrame(t2 => this.frame(t2));
        const s = this.state, live = s && s.mode === 'playing';
        // 60 frames a second at most (120 Hz screens), 12 while no set plays.
        const minGap = live ? 1000 / 61 : 1000 / 12;
        if (ts - this.lastFrame < minGap) return;
        const dt = this.dt = Math.min(0.1, (ts - (this.lastFrame || ts)) / 1000) || 1 / 60;
        this.lastFrame = ts;
        // Slow frames (software WebGL, a weak chip) mean the shaders take the processor
        // from the music: draw them on fewer pixels, and back up when there is room again.
        // Never during a DJ mix: a resize rebuilds the buffers, a hitch right when timing counts.
        if (live && this.glx && this.weights.classic < 0.99 && !(this.debug.mix > 0)) {
            this.frameMs += (dt * 1000 - this.frameMs) * 0.1;
            const down = this.frameMs > 28 && this.glScale > 0.3, up = this.frameMs < 18 && this.glScale < 1;
            if ((down && ts - this.glScaleAt > 500) || (up && ts - this.glScaleAt > 20000)) {
                this.glScale = down ? Math.max(0.3, this.glScale * Math.max(0.4, Math.sqrt(22 / this.frameMs))) : Math.min(1, this.glScale / 0.8);
                this.glScaleAt = ts; this.frameMs = 20; this.resize();
            }
        }
        this.step(dt);
        this.draw();
        this.frames++; this.debug.frames = this.frames;
    }

    /** Read the sound and the grid, move the smoothed values on by dt seconds. */
    step(dt) {
        const an = this.engine && this.engine.analyser;
        if (an) {
            if (!this.freq || this.freq.length !== an.frequencyBinCount) {
                this.freq = new Uint8Array(an.frequencyBinCount); this.wave = new Uint8Array(an.fftSize);
                this.spec = new Uint8Array(64); this.hz = an.context.sampleRate / an.fftSize;
            }
            an.getByteFrequencyData(this.freq); an.getByteTimeDomainData(this.wave);
        }
        const f = this.freq, band = (lo, hi) => {
            if (!f) return 0;
            const a = Math.max(1, Math.floor(lo / this.hz)), b = Math.max(a + 1, Math.min(f.length, Math.ceil(hi / this.hz)));
            let sum = 0; for (let i = a; i < b; i++) sum += f[i];
            return sum / ((b - a) * 255);
        };
        const bass = band(25, 150), mid = band(250, 2000), high = band(4000, 14000);
        const level = 0.5 * bass + 0.35 * mid + 0.15 * high;
        const k = 1 - Math.exp(-dt * 12);
        this.bass = (this.bass || 0) + (bass - (this.bass || 0)) * k;
        this.mid = (this.mid || 0) + (mid - (this.mid || 0)) * k;
        this.high = (this.high || 0) + (high - (this.high || 0)) * k;
        this.level += (level - this.level) * k;
        // 40 log-spaced bars (30 Hz - 16 kHz) for classic, 64 for the shader.
        for (let i = 0; i < 40; i++) {
            const lo = 30 * Math.pow(16000 / 30, i / 40), hi = 30 * Math.pow(16000 / 30, (i + 1) / 40);
            const v = Math.pow(band(lo, hi), 1.3) * 1.15;
            this.bars[i] = Math.max(v, this.bars[i] - dt * 2.2);
            this.peaks[i] = Math.max(this.bars[i], this.peaks[i] - dt * 0.45);
        }
        if (this.spec) for (let i = 0; i < 64; i++) this.spec[i] = Math.round(255 * clamp(band(40 * Math.pow(400, i / 64), 40 * Math.pow(400, (i + 1) / 64)) * 1.2, 0, 1));

        const vf = this.engine && this.engine.visualFrame ? this.engine.visualFrame() : null;
        const grid = !!(vf && Number.isFinite(vf.beat));
        // The pulse comes from the beat grid when there is one: it lands on the beat, it does not trail it.
        let pulse, barFlash;
        if (grid && vf.playing) {
            pulse = Math.exp(-frac(vf.beat) * 5);
            barFlash = Number.isFinite(vf.bar) ? Math.exp(-frac(vf.bar) * 3.2) : 0;
        } else {
            // No grid (or paused): a kick in the bass is a beat.
            this.bassAvg += (bass - this.bassAvg) * (1 - Math.exp(-dt * 1.5));
            if (bass > this.bassAvg * 1.3 + 0.04 && this.onsetPulse < 0.4) this.onsetPulse = 1;
            this.onsetPulse *= Math.exp(-dt * 6);
            pulse = this.onsetPulse; barFlash = 0;
        }
        this.pulse = pulse; this.barFlash = barFlash;
        this.beatPos = grid ? ((vf.beat % 16) + 16) % 16 : (this.beatPos || 0) + dt * 2;
        const mix = vf ? vf.mix : 0;
        const liveE = vf && vf.energy != null ? (vf.nextEnergy != null ? vf.energy + (vf.nextEnergy - vf.energy) * mix : vf.energy) : clamp(this.level * 1.6, 0, 1);
        this.eSm += (liveE - this.eSm) * (1 - Math.exp(-dt / 4));
        // Colour: the key of this track, sliding to the next key over the mix.
        const a = keyColour(vf && vf.key), b = keyColour(vf && vf.nextKey);
        const targetHue = mix > 0 && vf.nextKey ? hueLerp(a.hue, b.hue, smooth(mix)) : a.hue;
        const targetMinor = mix > 0 && vf.nextKey ? a.minor + (b.minor - a.minor) * smooth(mix) : a.minor;
        const hk = 1 - Math.exp(-dt * 1.2);
        this.hue = hueLerp(this.hue, targetHue, hk); this.minor += (targetMinor - this.minor) * hk;
        this.chooseLook(vf, dt, mix);
        Object.assign(this.debug, { pulse, bar: barFlash, beat: vf ? vf.beat : NaN, mix, fromGrid: grid && vf.playing, look: this.look, energy: this.eSm });
    }

    /** Skip to another visual now (the » button, or N). */
    next() { this.nextAsked = true; this.wake(); }

    /** Auto: a level for the coming stretch, at random, leaning on the energy:
     * calm sets mostly classic and flow, the peak mostly upgraded. */
    rollLevel() {
        if (!this.glx) return 'classic';
        const e = this.eSm, r = Math.random();
        const pC = e < 0.4 ? 0.4 : e < 0.65 ? 0.15 : 0.05;
        const pU = e < 0.4 ? 0.15 : e < 0.65 ? 0.4 : 0.8;
        return r < pC ? 'classic' : r < pC + pU ? 'upgraded' : 'flow';
    }

    /** Start a scene change. `mixDriven`: its progress follows the DJ's mix. */
    switchScene(level, mixDriven) {
        if (!this.glx || level === 'classic') { this.barsSince = 0; this.hold = 16; return; }
        const scenes = this.glx.scenes.filter(sc => (level === 'flow' ? sc.soft : true) && !this.glx.failed.includes(sc.name));
        if (!scenes.length) return;
        const from = this.tr ? this.tr.to : this.sceneA;
        if (this.tr) { this.sceneA = this.tr.to; this.seedA = this.tr.seed; }   // a change during a change: carry on from the newer scene
        // Lean on the energy: scenes made for about this energy are likelier, any can come.
        const e = this.eSm, weights = scenes.map(sc => 0.15 + Math.exp(-Math.pow((sc.energy == null ? 0.5 : sc.energy) - e, 2) / 0.06));
        let r = Math.random() * weights.reduce((a, b) => a + b, 0), k = 0;
        while (k < scenes.length - 1 && (r -= weights[k]) > 0) k++;
        let pick = scenes[k].index;
        if (pick === from && scenes.length > 1) pick = scenes[(scenes.findIndex(sc => sc.index === pick) + 1) % scenes.length].index;
        const upgraded = level === 'upgraded';
        const type = upgraded ? (Math.random() < 0.12 ? 0 : 1 + Math.floor(Math.random() * (this.glx.transitions.length - 1))) : 0;
        const beats = upgraded ? [2, 4, 4, 8][Math.floor(Math.random() * 4)] : [8, 16][Math.floor(Math.random() * 2)];
        this.tr = { to: pick, seed: Math.random(), type, start: this.vbeat, beats, mixDriven: !!mixDriven, typeSeed: Math.random() };
        this.barsSince = 0;
        this.hold = upgraded ? (this.eSm > 0.65 ? 8 : [8, 16][Math.floor(Math.random() * 2)]) : [16, 32][Math.floor(Math.random() * 2)];
        // the effects that go with the new scene
        const t = this.fxTarget;
        if (upgraded) {
            t.fb = [0, 0.45, 0.65, 0.8][Math.floor(Math.random() * 4)];
            t.zoom = 1 + 0.004 + Math.random() * 0.025; t.rot = (Math.random() - 0.5) * 0.02;
            t.mirror = Math.random() < 0.2; t.speed = 0.9 + 0.6 * this.eSm;
        } else {
            t.fb = 0.3; t.zoom = 1.004; t.rot = 0.002; t.mirror = false; t.speed = 0.55 + 0.3 * this.eSm;
        }
        // post effects: none, one or two in Upgraded (never both mirror-kinds), a faint grain or glow in Flow
        for (const k of POST_FX) t[k] = 0;
        if (upgraded) {
            const r = Math.random(), n = r < 0.3 ? 0 : r < 0.75 ? 1 : 2, chosen = [];
            while (chosen.length < n) {
                const k = POST_FX[Math.floor(Math.random() * POST_FX.length)];
                if (chosen.includes(k) || (POST_GEOMETRIC.includes(k) && chosen.some(c => POST_GEOMETRIC.includes(c)))) continue;
                chosen.push(k);
            }
            for (const k of chosen) t[k] = POST_FULL[k] * (0.7 + 0.3 * Math.random());
            if (t.kal) t.kalN = [4, 6, 8][Math.floor(Math.random() * 3)];
            if (t.quad || t.kal) t.mirror = false;
        } else if (Math.random() < 0.4) {
            t[Math.random() < 0.5 ? 'grain' : 'bloom'] = 0.25;
        }
    }

    /** The director: which level (classic / flow / upgraded) and which scene
     * plays, when it changes and how.
     *   classic   the bars and the scope, nothing else
     *   flow      the soft scenes, always see-through crossfades of 2-4 bars, a change every 16-32 bars
     *   upgraded  every scene, every transition (1/2/4/8 beats on the beat), trails, colour split,
     *             zoom and flash punches; a change every 8-16 bars
     *   auto      rolls the level at random (leaning on the energy) and the scene with it
     * Changes land on phrase boundaries; every DJ mix is a scene change that runs exactly as long as the mix. */
    chooseLook(vf, dt, mix) {
        // A beat clock that keeps running across tracks: the grid's beats when there is one, else the tempo.
        const playing = !!(vf && vf.playing);
        let dB = dt * (vf && vf.bpm > 40 ? vf.bpm : 120) / 60;
        if (vf && Number.isFinite(vf.beat) && Number.isFinite(this.lastGridBeat)) {
            const d = vf.beat - this.lastGridBeat;
            if (d >= 0 && d < 1) dB = d;
        }
        if (!playing) dB = dt * 0.4;
        this.lastGridBeat = vf ? vf.beat : NaN;
        this.vbeat += dB;
        this.beatPos = this.vbeat % 16;
        const bar = vf && playing && Number.isFinite(vf.bar) ? Math.floor(vf.bar) : Math.floor(this.vbeat / 4);
        const newBar = bar !== this.lastBar;
        this.lastBar = bar;
        if (newBar) this.barsSince++;
        const phrase = newBar && ((bar % 8) + 8) % 8 === 0;
        const mixStart = mix > 0 && !(this.prevMix > 0), mixEnd = !(mix > 0) && this.prevMix > 0;
        this.prevMix = mix;

        const pinned = this.mode !== 'auto' ? (this.glx && this.mode !== 'studio' ? this.mode : 'classic') : null;
        let level = pinned || this.vlevel;
        if (pinned && pinned !== this.vlevel) { this.vlevel = pinned; if (pinned !== 'classic') this.switchScene(pinned, false); }
        if (!pinned && this.autoStarted !== true) { this.autoStarted = true; this.vlevel = this.rollLevel(); this.switchScene(this.vlevel, false); }
        const due = phrase && this.barsSince >= this.hold;
        if (this.nextAsked) {
            this.nextAsked = false;
            if (!pinned && (this.vlevel === 'classic' || Math.random() < 0.3)) this.vlevel = this.rollLevel() === 'classic' ? 'upgraded' : this.rollLevel();
            if (this.vlevel === 'classic' && !pinned) this.vlevel = 'flow';
            this.switchScene(this.vlevel, false);
            if (this.tr) this.tr.beats = Math.min(this.tr.beats, 4);
        } else if (mixStart || due) {
            if (!pinned && (mixStart ? Math.random() < 0.6 : Math.random() < 0.5)) this.vlevel = this.rollLevel();
            this.switchScene(this.vlevel, mixStart && playing);
        }
        level = this.vlevel;
        if (!pinned) this.autoStarted = true;
        if (this.mode !== 'auto') this.autoStarted = false;

        // Transition progress: on the beat clock, or along the mix.
        const tr = this.tr;
        if (tr) {
            tr.prog = tr.mixDriven ? (mixEnd || !(mix > 0) ? 1 : smooth(mix)) : clamp((this.vbeat - tr.start) / tr.beats, 0, 1);
            if (tr.prog >= 1) { this.sceneA = tr.to; this.seedA = tr.seed; this.tr = null; }
        }

        // Effects: ease to the scene's targets, plus the punches on the beat in upgraded.
        const up = level === 'upgraded', t = this.fxTarget, f = this.fx;
        const ke = 1 - Math.exp(-dt * 2);
        for (const k of ['fb', 'zoom', 'rot', 'speed']) f[k] += (t[k] - f[k]) * ke;
        f.mirror = t.mirror && up;
        // post effects ease in and out; Flow keeps only faint grain/bloom, Classic none
        const flow = level === 'flow';
        for (const k of POST_FX) {
            const goal = up ? t[k] : flow && (k === 'grain' || k === 'bloom') ? Math.min(t[k], 0.3) : 0;
            f[k] += (goal - f[k]) * ke;
            if (f[k] < 0.002 && goal === 0) f[k] = 0;
        }
        if (f.kal < 0.02) f.kalN = t.kalN || 6;     // segments change only while the kaleidoscope is off
        if (newBar && f.hue > 0.01) this.hueCycle += (Math.random() < 0.75 ? 1 : -1) / 6;
        f.hueRot += (this.hueCycle * 2 * Math.PI - f.hueRot) * (1 - Math.exp(-dt * 3));
        const e = this.eSm;
        f.chroma = up ? 0.003 + 0.014 * (this.pulse || 0) * (0.4 + e) : 0;
        f.flash = up && e > 0.55 ? 0.12 * (this.barFlash || 0) : 0;
        if (up && newBar && playing && e > 0.7 && Math.random() < 0.18) this.punch = 1;
        this.punch *= Math.exp(-dt * 5);
        f.glitch = up ? this.punch : 0;
        if (up && newBar && playing && e > 0.6 && Math.random() < 0.3) this.hueShiftTarget += (Math.random() < 0.5 ? -1 : 1) / 12;
        if (!up) this.hueShiftTarget = Math.round(this.hueShiftTarget);
        this.hueShift += (this.hueShiftTarget - this.hueShift) * (1 - Math.exp(-dt * 4));
        this.zoomNow = f.zoom + (up ? 0.018 * (this.pulse || 0) : 0);

        // How much of the classic canvas shows.
        const k = 1 - Math.exp(-dt * (mix > 0 ? 3 : 1.8));
        const target = { classic: +(level === 'classic'), flow: +(level === 'flow'), upgraded: +(level === 'upgraded') };
        for (const l of LOOKS) this.weights[l] += (target[l] - this.weights[l]) * k;
        this.look = level;
        const sc = this.glx && level !== 'classic' ? this.glx.scenes[this.tr ? this.tr.to : this.sceneA] : null;
        const name = sc ? sc.name : 'Classic';
        if (name !== this.debug.scene) {
            const el = this.win.querySelector('.djv-title');
            el.textContent = `Resident DJ · ${name}`; el.title = `Resident DJ · ${name}`;
        }
        Object.assign(this.debug, {
            weights: Object.assign({}, this.weights), level, scene: name,
            transition: this.tr && this.glx ? this.glx.transitions[this.tr.type] : null, vbeat: this.vbeat,
            post: POST_FX.filter(k => f[k] > 0.05),
        });
    }

    draw() {
        if (this.mode === 'studio' && this.studio) {
            this.c2.style.opacity = '0'; this.cg.style.opacity = '0'; this.cs.style.opacity = '1';
            this.studio.draw(this.studioMusic(), this.dt || 1 / 60);
            return;
        }
        if (this.cs) this.cs.style.opacity = '0';
        const wC = this.weights.classic;
        this.c2.style.opacity = String(wC); this.cg.style.opacity = wC < 0.99 ? '1' : '0';
        if (wC < 0.99 && this.glx) this.drawGL();
        if (wC > 0.01) this.drawClassic();
        else this.g2.clearRect(0, 0, this.c2.width, this.c2.height);
    }

    /** What the studio reacts to: the analyser, the beat grid, and a drop (a mix starting, an effect landing). */
    studioMusic() {
        const e = this.engine, tw = e && e.tw, t = e && e.ctx ? e.ctx.currentTime : 0, fx = tw && tw.fx;
        const mix = this.debug.mix || 0;
        let drop = mix > 0 && !(this.studioMix > 0);
        if (fx && fx.state === 'on' && Number.isFinite(fx.tDrop) && t >= fx.tDrop && !(this.studioDropAt === fx.tDrop)) { drop = true; this.studioDropAt = fx.tDrop; }
        this.studioMix = mix;
        const vf = e && e.visualFrame ? e.visualFrame() : null;
        return { spec: this.spec, wave: this.wave, bass: this.bass || 0, mid: this.mid || 0, high: this.high || 0, level: this.level || 0,
                 pulse: this.pulse || 0, bar: this.barFlash || 0, barIndex: this.lastBar, beatPos: this.beatPos, bpm: vf && vf.bpm, hue: frac(this.hue + this.hueShift),
                 drop, playing: !!(vf && vf.playing) };
    }

    drawGL() {
        const tr = this.tr, f = this.fx;
        this.glx.render({
            a: this.sceneA, seedA: this.seedA, b: tr ? tr.to : null, seedB: tr ? tr.seed : 0,
            prog: tr ? tr.prog || 0 : 0, trans: tr ? tr.type : 0, transSeed: tr ? tr.typeSeed : 0,
            fx: { fb: f.fb, zoom: this.zoomNow || f.zoom, rot: f.rot, chroma: f.chroma, flash: f.flash, glitch: f.glitch, mirror: f.mirror,
                  quad: f.quad, kal: f.kal, kalN: f.kalN, hue: f.hue, hueRot: f.hueRot, bloom: f.bloom, vhs: f.vhs, edge: f.edge,
                  poster: f.poster, grain: f.grain, vig: f.vig },
            music: {
                time: ((performance.now() - this.time0) / 1000) % 1000, beat: this.beatPos || 0, pulse: this.pulse || 0, bar: this.barFlash || 0,
                bass: this.bass || 0, mid: this.mid || 0, high: this.high || 0, level: this.level || 0,
                energy: this.eSm || 0, hue: frac(this.hue + this.hueShift), minor: this.minor, speed: f.speed,
            },
            spec: this.spec, wave: this.wave,
        });
    }

    drawClassic() {
        const g = this.g2, W = this.c2.width, H = this.c2.height, s = this.scale2;
        const bg = g.createLinearGradient(0, 0, 0, H);
        bg.addColorStop(0, '#02050b'); bg.addColorStop(1, '#071a2c');
        g.fillStyle = bg; g.fillRect(0, 0, W, H);
        // Oscilloscope over the top 40 %.
        const top = H * 0.4, mid = top * 0.55;
        if (this.wave) {
            g.lineWidth = 1.5 * s; g.strokeStyle = `hsl(${Math.round(this.hue * 360)},90%,${62 + 18 * (this.pulse || 0)}%)`;
            g.shadowColor = g.strokeStyle; g.shadowBlur = W < 1000 ? 6 * s : 0;
            g.beginPath();
            const n = this.wave.length, step = Math.max(1, Math.floor(n / Math.min(n, W / 2)));
            for (let i = 0, x = 0; i < n; i += step) {
                x = i / (n - 1) * W;
                const y = mid + ((this.wave[i] - 128) / 128) * top * 0.45;
                if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
            }
            g.stroke(); g.shadowBlur = 0;
        }
        // Spectrum bars in LCD blocks, green to yellow to red, with falling peak caps.
        const n = this.bars.length, gap = Math.max(1, 2 * s), bw = (W - gap * (n + 1)) / n, base = H - 6 * s, room = H - top - 14 * s;
        const block = Math.max(2, 4 * s), bgap = Math.max(1, 1 * s);
        const grad = g.createLinearGradient(0, base, 0, base - room);
        grad.addColorStop(0, '#2bff72'); grad.addColorStop(0.6, '#e8ff3a'); grad.addColorStop(1, '#ff3b2f');
        g.fillStyle = grad;
        for (let i = 0; i < n; i++) {
            const x = gap + i * (bw + gap), hgt = clamp(this.bars[i], 0, 1) * room;
            for (let y = 0; y < hgt; y += block + bgap) g.fillRect(x, base - y - block, bw, block);
        }
        g.fillStyle = '#d8f4ff';
        for (let i = 0; i < n; i++) {
            const x = gap + i * (bw + gap), y = base - clamp(this.peaks[i], 0, 1) * room - block - bgap;
            g.fillRect(x, y, bw, Math.max(1, 2 * s));
        }
        // Scan lines, and a flash of the frame on every downbeat.
        g.fillStyle = 'rgba(0,0,0,0.18)';
        for (let y = 0; y < H; y += 3 * s) g.fillRect(0, y, W, s);
        if (this.barFlash > 0.05) {
            g.strokeStyle = `rgba(120,200,255,${0.55 * this.barFlash})`; g.lineWidth = 3 * s; g.strokeRect(1.5 * s, 1.5 * s, W - 3 * s, H - 3 * s);
        }
    }
}

let instance = null;
root.DJVisual = {
    /** One visualizer per page, on the engine the view made. */
    attach(engine, opts) { if (!instance) instance = new Visual(engine, opts); return instance; },
    get instance() { return instance; },
    keyColour, lookFor, Visual,
};
})(typeof window !== 'undefined' ? window : globalThis);
