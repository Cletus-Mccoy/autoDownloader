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
const LOOK_NAMES = { auto: 'Auto', classic: 'Classic', flow: 'Flow', upgraded: 'Upgraded' };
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

// ── WebGL: flow and upgraded in one shader, blended by u_up ─────────────────
const VERT = 'attribute vec2 p; void main(){ gl_Position = vec4(p, 0.0, 1.0); }';
const FRAG = `
precision mediump float;
float frac(float x){ return x - floor(x); }
uniform vec2 u_res; uniform float u_time, u_beat, u_pulse, u_bar, u_bass, u_mid, u_high, u_level, u_energy, u_hue, u_minor, u_up, u_mix;
uniform sampler2D u_spec;
vec3 hsv(float h, float s, float v){ vec3 k = clamp(abs(mod(h*6.0 + vec3(0.0,4.0,2.0), 6.0) - 3.0) - 1.0, 0.0, 1.0); return v * mix(vec3(1.0), k, s); }
vec3 flow(vec2 p){
    float t = u_time * (0.15 + 0.6*u_energy);
    p /= 1.0 + 0.08*u_pulse;
    // A warped plasma: the bass pushes the warp, the energy sets the speed.
    vec2 q = p + 0.35*vec2(sin(p.y*2.3 + t*0.9), cos(p.x*2.1 - t*0.7));
    q += 0.2*vec2(sin(q.y*4.0 - t*1.3), cos(q.x*3.7 + t*1.1))*(0.5 + u_bass);
    float v = sin(q.x*3.0 + t) + sin(q.y*3.4 - t*1.3) + sin((q.x + q.y)*2.6 + t*0.7) + sin(length(q*4.0)*3.0 - t*1.5);
    v *= 0.25;
    float band = 0.5 + 0.5*sin(v*9.42 + t*0.5);
    vec3 c = hsv(u_hue + 0.12*v + 0.05*sin(t*0.3), 0.65 + 0.25*u_energy - 0.1*u_minor, 0.1 + 0.75*pow(band, 1.5)*(0.55 + 0.8*u_level));
    c += hsv(u_hue + 0.15, 0.5, 1.0)*0.18*smoothstep(0.92, 1.0, band);
    c += 0.25*u_pulse*hsv(u_hue + 0.5, 0.35, 1.0)*smoothstep(0.9, 0.0, length(p));
    return c;
}
vec3 upgraded(vec2 p){
    float r = length(p), a = atan(p.y, p.x);
    float seg = 6.2831853/6.0;
    a = abs(mod(a + u_mix*1.6*sin(u_time*0.6), seg) - seg*0.5);
    vec2 q = r*vec2(cos(a), sin(a));
    float depth = 0.32/(r + 0.04) + u_beat;
    float ring = smoothstep(0.1, 0.0, abs(frac(depth) - 0.5) - 0.36 + 0.1*u_bass);
    float s = texture2D(u_spec, vec2(clamp(r*1.1, 0.0, 1.0), 0.5)).r;
    float rays = pow(abs(sin(q.y*11.0 + u_time*0.5)), 16.0 - 10.0*u_high);
    vec3 c = hsv(u_hue + depth*0.04, 0.75 - 0.15*u_minor, 1.0)*ring*(0.25 + 1.3*s)*(0.5 + u_energy);
    c += hsv(u_hue + 0.33, 0.55, 1.0)*rays*0.3*(0.3 + u_mid);
    c += hsv(u_hue + 0.5, 0.2, 1.0)*0.5*u_bar*smoothstep(0.7, 0.0, r);
    c += hsv(u_hue, 0.6, 1.0)*0.12*u_pulse;
    return c*(0.35 + 0.65*smoothstep(0.0, 0.35, r));
}
void main(){
    vec2 p = (gl_FragCoord.xy - 0.5*u_res)/u_res.y;
    vec3 c = mix(flow(p), upgraded(p), u_up);
    c *= 1.0 - 0.35*dot(p, p);
    gl_FragColor = vec4(c, 1.0);
}`;

function makeGL(canvas) {
    let gl = null;
    try { gl = canvas.getContext('webgl', { antialias: false, alpha: false, preserveDrawingBuffer: true }); } catch (e) { gl = null; }
    if (!gl) return null;
    const sh = (type, src) => {
        const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
        if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
        return s;
    };
    try {
        const prog = gl.createProgram();
        gl.attachShader(prog, sh(gl.VERTEX_SHADER, VERT)); gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, FRAG));
        gl.linkProgram(prog);
        if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
        gl.useProgram(prog);
        const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
        const loc = gl.getAttribLocation(prog, 'p'); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
        const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
        const u = {};
        for (const n of ['res', 'time', 'beat', 'pulse', 'bar', 'bass', 'mid', 'high', 'level', 'energy', 'hue', 'minor', 'up', 'mix', 'spec']) u[n] = gl.getUniformLocation(prog, 'u_' + n);
        gl.uniform1i(u.spec, 0);
        return { gl, u, tex };
    } catch (e) {
        if (root.console) console.warn('DJ visuals: WebGL off,', e.message || e);
        return null;
    }
}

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
`;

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
        this.debug = { pulse: 0, bar: 0, beat: NaN, mix: 0, frames: 0, fromGrid: false };
        this.userClosed = false;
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
            <span class="djv-looks">${['auto', ...LOOKS].map(k => `<button type="button" data-look="${k}" title="${k === 'auto' ? 'Follow the set' : 'Keep this look'}">${LOOK_NAMES[k]}</button>`).join('')}</span>
            <button type="button" class="djv-btn" data-act="min" title="Minimise">–</button>
            <button type="button" class="djv-btn" data-act="fs" title="Full screen (or double-click the picture)">□</button>
            <button type="button" class="djv-btn x" data-act="close" title="Close (the Visuals button opens it again)">×</button></div>
            <div class="djv-stage"><canvas class="djv-gl"></canvas><canvas class="djv-2d"></canvas></div>
            <div class="djv-lcd"><div class="now">RESIDENT DJ · waiting for the set</div><div class="next dim">&nbsp;</div></div>`;
        document.body.appendChild(w);
        const r = this.rect || { w: 380, h: 270 };
        w.style.width = r.w + 'px'; w.style.height = r.h + 'px';
        w.style.left = (r.x != null ? r.x : Math.max(8, innerWidth - r.w - 24)) + 'px';
        w.style.top = (r.y != null ? r.y : Math.max(8, innerHeight - r.h - 110)) + 'px';
        this.keepOnScreen();
        this.c2 = w.querySelector('.djv-2d'); this.cg = w.querySelector('.djv-gl');
        this.g2 = this.c2.getContext('2d');
        this.glx = makeGL(this.cg);
        this.cg.addEventListener('webglcontextlost', e => { e.preventDefault(); this.glx = null; this.syncButtons(); });
        this.lcdNow = w.querySelector('.now'); this.lcdNext = w.querySelector('.next');
        w.querySelectorAll('[data-look]').forEach(b => b.addEventListener('click', () => this.setMode(b.dataset.look)));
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

    open() { this.userClosed = false; this.win.classList.remove('hidden'); this.save(); this.resize(); this.wake(); }
    close() {
        if (document.fullscreenElement === this.win) document.exitFullscreen();
        this.userClosed = true; this.win.classList.add('hidden'); this.save(); this.wake();
    }
    toggle() { if (this.win.classList.contains('hidden')) this.open(); else this.close(); }
    get isOpen() { return !this.win.classList.contains('hidden'); }

    setMode(m) {
        if (m !== 'auto' && m !== 'classic' && !this.glx) return;     // no WebGL: only classic
        this.mode = m;
        this.syncButtons(); this.save();
    }
    syncButtons() {
        this.win.querySelectorAll('[data-look]').forEach(b => {
            b.classList.toggle('on', b.dataset.look === this.mode);
            b.disabled = !this.glx && (b.dataset.look === 'flow' || b.dataset.look === 'upgraded');
        });
        if (!this.glx && this.mode !== 'auto') this.mode = 'classic';
    }

    resize() {
        const st = this.win.querySelector('.djv-stage');
        const w = Math.max(1, st.clientWidth), h = Math.max(1, st.clientHeight);
        const d2 = Math.min(root.devicePixelRatio || 1, 2);
        // The shader is the costly part: cap its pixels (about 2 million) on big screens.
        let dg = Math.min(root.devicePixelRatio || 1, 1.5);
        dg = Math.min(dg, Math.sqrt(2.1e6 / (w * h)));
        this.c2.width = Math.round(w * d2); this.c2.height = Math.round(h * d2);
        this.cg.width = Math.max(1, Math.round(w * dg)); this.cg.height = Math.max(1, Math.round(h * dg));
        this.scale2 = d2;
    }

    load() {
        try {
            const s = JSON.parse(localStorage.getItem(STORE) || '{}');
            if (s.mode) this.mode = s.mode;
            if (s.rect) this.rect = s.rect;
            this.userClosed = !!s.closed;
            this.startMin = !!s.min;
        } catch (e) { /* first visit */ }
    }
    save() {
        try {
            const w = this.win;
            const rect = (w.classList.contains('fs') || w.classList.contains('max')) ? this.rect
                : { x: w.offsetLeft, y: w.offsetTop, w: w.offsetWidth, h: w.classList.contains('min') ? (this.rect || {}).h || 270 : w.offsetHeight };
            this.rect = rect;
            localStorage.setItem(STORE, JSON.stringify({ mode: this.mode, rect, closed: this.userClosed, min: w.classList.contains('min') }));
        } catch (e) { /* private mode */ }
    }
    saveSoon() { clearTimeout(this.saveT); this.saveT = setTimeout(() => this.save(), 400); }

    // ── state from the view ─────────────────────────────────────────────
    update(s) {
        const was = this.state;
        this.state = s;
        const playing = s && s.mode === 'playing';
        if (playing && !(was && was.mode === 'playing') && !this.userClosed) {
            this.win.classList.remove('hidden');
            if (this.startMin) { this.win.classList.add('min'); this.startMin = false; }
            this.resize();
        }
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
        const dt = Math.min(0.1, (ts - (this.lastFrame || ts)) / 1000) || 1 / 60;
        this.lastFrame = ts;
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

    /** Auto: the look follows the set. Changes land on a phrase boundary (every
     * 8 bars, at least 16 bars apart), or blend in over a mix when the next
     * track wants another look. A pinned look just eases in. */
    chooseLook(vf, dt, mix) {
        const s = this.state, cur = s && s.current, nx = s && (s.queue || [])[s.idx + 1];
        const e = t => 0.6 * (t && t.energy != null ? t.energy : this.eSm) + 0.4 * this.eSm;
        let target;
        if (this.mode !== 'auto') target = oneHot(this.mode);
        else {
            const bar = vf && Number.isFinite(vf.bar) ? Math.floor(vf.bar) : NaN;
            const want = lookFor(e(cur), this.look);
            const now = performance.now();
            const onPhrase = Number.isFinite(bar) ? (bar !== this.lastBar && bar % 8 === 0 && bar - this.lastLookBar >= 16)
                : now - this.lastLookAt > 30000;
            if (bar < this.lastLookBar) this.lastLookBar = bar - 16;     // a new track: bars count from 0 again
            if (want !== this.look && onPhrase && !(mix > 0)) { this.look = want; this.lastLookBar = bar; this.lastLookAt = now; }
            this.lastBar = bar;
            target = oneHot(this.look);
            if (mix > 0 && nx) {
                // During a mix: blend from this look to the look the next track will get.
                const after = lookFor(e(nx), this.look);
                if (after !== this.look) {
                    const m = smooth(mix), to = oneHot(after);
                    for (const l of LOOKS) target[l] = target[l] * (1 - m) + to[l] * m;
                    if (mix > 0.98) { this.look = after; this.lastLookBar = -1e9; this.lastLookAt = now; }
                }
            }
        }
        if (!this.glx) target = oneHot('classic');
        const k = 1 - Math.exp(-dt * (mix > 0 && this.mode === 'auto' ? 8 : 1.6));
        for (const l of LOOKS) this.weights[l] += (target[l] - this.weights[l]) * k;
        this.debug.weights = Object.assign({}, this.weights);
    }

    draw() {
        const wC = this.weights.classic, glW = 1 - wC;
        this.c2.style.opacity = String(wC); this.cg.style.opacity = glW > 0.01 ? '1' : '0';
        if (glW > 0.01 && this.glx) this.drawGL();
        if (wC > 0.01) this.drawClassic();
        else this.g2.clearRect(0, 0, this.c2.width, this.c2.height);
    }

    drawGL() {
        const { gl, u, tex } = this.glx, w = this.cg.width, h = this.cg.height;
        const up = this.weights.upgraded / Math.max(1e-3, this.weights.flow + this.weights.upgraded);
        gl.viewport(0, 0, w, h);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        if (this.spec) gl.texImage2D(gl.TEXTURE_2D, 0, gl.LUMINANCE, 64, 1, 0, gl.LUMINANCE, gl.UNSIGNED_BYTE, this.spec);
        gl.uniform2f(u.res, w, h);
        gl.uniform1f(u.time, ((performance.now() - this.time0) / 1000) % 1000);
        gl.uniform1f(u.beat, this.beatPos || 0); gl.uniform1f(u.pulse, this.pulse || 0); gl.uniform1f(u.bar, this.barFlash || 0);
        gl.uniform1f(u.bass, this.bass || 0); gl.uniform1f(u.mid, this.mid || 0); gl.uniform1f(u.high, this.high || 0);
        gl.uniform1f(u.level, this.level || 0); gl.uniform1f(u.energy, this.eSm || 0);
        gl.uniform1f(u.hue, this.hue); gl.uniform1f(u.minor, this.minor); gl.uniform1f(u.up, up); gl.uniform1f(u.mix, this.debug.mix || 0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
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
    keyColour, lookFor,
};
})(typeof window !== 'undefined' ? window : globalThis);
