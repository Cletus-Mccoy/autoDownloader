/* Resident DJ visuals, "Studio" tab: build your own visual from familiar
 * ingredients, in the spirit of the old media-player visualizers (spectrum
 * bars, oscilloscope, a tunnel with trails) and of modern waveform players.
 * Own code and look: no presets or assets from anywhere else.
 *
 *   layout       ring spectrum, spectrum bars, oscilloscope, 3D terrain,
 *                tunnel, particle field (one, or two layered)
 *   palette      neon, amber, ice, acid, sunset, mono, or from the album art
 *   glow         a soft bloom over the picture
 *   trails       the last frames stay behind, zooming out (feedback)
 *   background   album art blurred, pitch black, wireframe grid, slow gradient
 *
 * It reacts to the master analyser (spectrum, waveform) and to the beat grid
 * that dj_visual.js reads: a pulse on every beat, a bigger hit on the 1, the
 * biggest on a drop or a trick. Plain 2D canvas, drawn at a capped
 * resolution, so it stays light in the small window and in full screen.
 *
 *   const st = new DJStudio.Studio(canvas);   // dj_visual.js makes one
 *   st.draw(music, dt);                       // every frame
 */
(function (root) {
'use strict';
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const STORE = 'dj-studio-v1';

const LAYOUTS = { ring: 'Ring spectrum', bars: 'Spectrum bars', scope: 'Oscilloscope', terrain: '3D terrain', tunnel: 'Tunnel', particles: 'Particle field' };
const PALETTES = {
    neon: { name: 'Neon cyan/magenta', stops: ['#00f0ff', '#6a5cff', '#ff2bd6'] },
    amber: { name: 'Warm amber', stops: ['#5a1a00', '#ff8a00', '#ffd27a'] },
    ice: { name: 'Ice blue', stops: ['#0a2a6b', '#3fa9ff', '#e8f7ff'] },
    acid: { name: 'Acid green', stops: ['#1bff5a', '#d8ff2e', '#ff3b2f'] },
    sunset: { name: 'Sunset', stops: ['#3b0a6b', '#ff3f6c', '#ffb347'] },
    mono: { name: 'Mono white', stops: ['#5c5c5c', '#c8c8c8', '#ffffff'] },
    art: { name: 'From album art', stops: null },
};
const BACKGROUNDS = { art: 'Album art, blurred', black: 'Pitch black', grid: 'Wireframe grid', gradient: 'Slow gradient' };
const DEFAULTS = { layout: 'bars', layer: 'scope', palette: 'acid', background: 'black', glow: 0.25, trails: 0 };
const PRESETS = {
    'Winamp classic bars': { layout: 'bars', layer: 'scope', palette: 'acid', background: 'black', glow: 0.2, trails: 0 },
    'MilkDrop tunnel': { layout: 'tunnel', layer: 'particles', palette: 'neon', background: 'black', glow: 0.6, trails: 0.75 },
    'Oscilloscope green': { layout: 'scope', layer: 'none', palette: 'acid', background: 'grid', glow: 0.7, trails: 0.5 },
    'Neon ring': { layout: 'ring', layer: 'particles', palette: 'neon', background: 'gradient', glow: 0.8, trails: 0.4 },
    'Amber terrain': { layout: 'terrain', layer: 'none', palette: 'amber', background: 'gradient', glow: 0.5, trails: 0.1 },
};

const hexRgb = h => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const hslRgb = (h, s, l) => {
    const f = n => { const k = (n + h * 12) % 12, a = s * Math.min(l, 1 - l); return Math.round(255 * (l - a * Math.max(-1, Math.min(k - 3, 9 - k, 1)))); };
    return [f(0), f(8), f(4)];
};

/** Three colours from a picture: the most colourful dark, middle and bright pixels of a 24x24 copy. */
function paletteFromImage(img) {
    try {
        const c = document.createElement('canvas'); c.width = c.height = 24;
        const g = c.getContext('2d'); g.drawImage(img, 0, 0, 24, 24);
        const d = g.getImageData(0, 0, 24, 24).data, px = [];
        for (let i = 0; i < d.length; i += 4) {
            const r = d[i], gg = d[i + 1], b = d[i + 2], mx = Math.max(r, gg, b), mn = Math.min(r, gg, b);
            px.push({ rgb: [r, gg, b], light: (mx + mn) / 510, sat: mx ? (mx - mn) / mx : 0 });
        }
        const pick = (lo, hi) => {
            const cand = px.filter(p => p.light >= lo && p.light < hi).sort((a, b) => b.sat - a.sat);
            return cand.length ? cand[0].rgb : null;
        };
        const s = [pick(0.12, 0.4), pick(0.4, 0.65), pick(0.65, 0.98)];
        if (s.some(v => !v)) return null;
        // keep it lively: a grey cover still gets a little colour from its brightest pixel
        return s.map(v => '#' + v.map(x => x.toString(16).padStart(2, '0')).join(''));
    } catch (e) { return null; }       // a cover from another origin cannot be read
}

class Studio {
    constructor(canvas, opts = {}) {
        this.canvas = canvas;
        this.g = canvas.getContext('2d');
        this.layer = document.createElement('canvas'); this.lg = this.layer.getContext('2d');
        this.fb = document.createElement('canvas'); this.fg = this.fb.getContext('2d');
        this.glowC = document.createElement('canvas'); this.gg = this.glowC.getContext('2d');
        this.glowD = document.createElement('canvas'); this.gd = this.glowD.getContext('2d');
        this.bgC = document.createElement('canvas'); this.bgg = this.bgC.getContext('2d');
        this.settings = Object.assign({}, DEFAULTS, opts.settings || this.load());
        this.t = 0; this.hit = 0; this.lastBar = NaN; this.lastBeat = NaN;
        this.rows = []; this.rowT = 0;                       // terrain history
        this.parts = []; this.tunnelZ = 0;
        this.artImg = null; this.artPal = null; this.artUrl = null; this.bgKey = '';
        this.rgb = []; this.setPalette();
        this.frames = 0;
    }

    load() { try { return JSON.parse(localStorage.getItem(STORE) || 'null') || {}; } catch (e) { return {}; } }
    save() { try { localStorage.setItem(STORE, JSON.stringify(this.settings)); } catch (e) { /* private mode */ } }
    set(patch) { Object.assign(this.settings, patch); this.setPalette(); this.bgKey = ''; this.save(); if (this.onchange) this.onchange(this.settings); }
    preset(name) { if (PRESETS[name]) this.set(Object.assign({}, PRESETS[name])); }

    /** The album art of the track playing (for the background and the palette). */
    setArt(url) {
        if (!url || url === this.artUrl) return;
        this.artUrl = url;
        const img = new Image();
        img.onload = () => { this.artImg = img; this.artPal = paletteFromImage(img); this.setPalette(); this.bgKey = ''; };
        img.onerror = () => { this.artImg = null; this.artPal = null; this.setPalette(); };
        img.src = url;
    }

    setPalette(hue) {
        const p = PALETTES[this.settings.palette] || PALETTES.neon;
        let stops = p.stops;
        if (!stops) stops = this.artPal || null;
        if (stops) this.rgb = stops.map(hexRgb);
        else { const h = hue != null ? hue : (this.keyHue != null ? this.keyHue : 0.6); this.rgb = [hslRgb(h, 0.8, 0.3), hslRgb((h + 0.08) % 1, 0.9, 0.55), hslRgb((h + 0.16) % 1, 0.9, 0.8)]; }
    }

    /** Palette colour at t (0..1) as css, alpha a. */
    col(t, a = 1, lift = 0) {
        const s = this.rgb, x = clamp(t, 0, 1) * (s.length - 1), i = Math.min(s.length - 2, Math.floor(x)), f = x - i;
        const c = [0, 1, 2].map(k => Math.round(clamp(s[i][k] + (s[i + 1][k] - s[i][k]) * f + lift * 255, 0, 255)));
        return `rgba(${c[0]},${c[1]},${c[2]},${a})`;
    }

    size() {
        const W0 = Math.max(1, this.canvas.clientWidth), H0 = Math.max(1, this.canvas.clientHeight);
        // capped: about half a million pixels whatever the screen (a soft, glowing picture; the browser scales it up)
        const sc = Math.min(1, Math.sqrt(5e5 / (W0 * H0)));
        const W = Math.max(2, Math.round(W0 * sc)), H = Math.max(2, Math.round(H0 * sc));
        if (this.canvas.width !== W || this.canvas.height !== H) {
            for (const c of [this.canvas, this.layer, this.bgC]) { c.width = W; c.height = H; }
            this.fb.width = Math.max(1, W >> 1); this.fb.height = Math.max(1, H >> 1);
            this.glowC.width = Math.max(1, W >> 2); this.glowC.height = Math.max(1, H >> 2);
            this.glowD.width = Math.max(1, W >> 3); this.glowD.height = Math.max(1, H >> 3);
            this.bgKey = '';
        }
        return { W, H };
    }

    /** One frame. `m`: {spec Uint8Array(64), wave Uint8Array, bass, mid, high, level, pulse, bar, beat, bpm, hue, drop, playing, art} */
    draw(m, dt) {
        const { W, H } = this.size(), g = this.g, s = this.settings;
        this.t += dt; this.frames++;
        m = this.music(m, dt);
        if (m.hue != null && this.settings.palette === 'art' && !this.artPal && Math.abs((this.keyHue || 0) - m.hue) > 0.01) { this.keyHue = m.hue; this.setPalette(); }
        // hits: every beat a pulse (from the music), a bigger one on the 1, the biggest on a drop or a trick
        const barNow = Number.isFinite(m.barIndex) ? m.barIndex : NaN;
        if (Number.isFinite(barNow) && barNow !== this.lastBar) { this.hit = Math.max(this.hit, 0.6); this.lastBar = barNow; }
        if (m.drop) this.hit = 1.3;
        this.hit *= Math.exp(-dt * 4);
        m.hit = this.hit;
        // 1. background
        this.drawBackground(g, W, H, m);
        // 2. feedback: the last frame, a little bigger and turned, fading (trails)
        if (s.trails > 0.01 && this.frames > 1) {
            g.save();
            g.globalAlpha = clamp(s.trails, 0, 1) * 0.9;
            g.translate(W / 2, H / 2);
            g.scale(1.01 + 0.025 * s.trails * (0.3 + m.pulse * 0.7), 1.01 + 0.025 * s.trails * (0.3 + m.pulse * 0.7));
            g.rotate(0.003 + 0.006 * m.hit);
            g.drawImage(this.fb, -W / 2, -H / 2, W, H);
            g.restore();
        }
        // 3. the layouts: straight onto the picture, or onto their own layer when they glow
        const glow = s.glow > 0.01, lg = glow ? this.lg : g;
        if (glow) lg.clearRect(0, 0, W, H);
        this.drawLayout(lg, s.layout, W, H, m, 1);
        if (s.layer && s.layer !== 'none' && s.layer !== s.layout) this.drawLayout(lg, s.layer, W, H, m, 0.75);
        if (glow) g.drawImage(this.layer, 0, 0);
        // 4. glow: the layer shrunk to 1/4 and 1/8 and stretched back up (a cheap blur), added on top
        if (glow) {
            const gc = this.glowC, gdc = this.glowD;
            this.gg.clearRect(0, 0, gc.width, gc.height); this.gg.drawImage(this.layer, 0, 0, gc.width, gc.height);
            this.gd.clearRect(0, 0, gdc.width, gdc.height); this.gd.drawImage(gc, 0, 0, gdc.width, gdc.height);
            g.save();
            g.globalCompositeOperation = 'lighter';
            const a = clamp(s.glow, 0, 1) * (0.7 + 0.3 * m.pulse);
            g.globalAlpha = a * 0.6; g.drawImage(gc, 0, 0, W, H);
            g.globalAlpha = a; g.drawImage(gdc, 0, 0, W, H);
            g.restore();
        }
        // a flash of light on the big hits
        if (m.hit > 0.65) { g.fillStyle = this.col(0.9, (m.hit - 0.65) * 0.25); g.fillRect(0, 0, W, H); }
        if (s.trails > 0.01) this.fg.drawImage(this.canvas, 0, 0, this.fb.width, this.fb.height);     // half size: trails are soft anyway
    }

    /** The music for a frame; with no sound (no set playing) a gentle made-up 124 bpm groove, so the preview moves. */
    music(m, dt) {
        m = Object.assign({}, m || {});
        const silent = !m.spec || !(m.level > 0.01);
        if (silent) {
            const beat = this.t * 124 / 60, ph = beat % 1, kick = Math.exp(-ph * 6);
            if (!this.fakeSpec) { this.fakeSpec = new Uint8Array(64); this.fakeWave = new Uint8Array(1024); }
            for (let i = 0; i < 64; i++) {
                const shape = i < 8 ? kick : 0.35 + 0.25 * Math.sin(this.t * 1.3 + i * 0.4) + (i > 40 ? 0.35 * Math.exp(-((beat + 0.5) % 1) * 9) : 0);
                this.fakeSpec[i] = Math.round(255 * clamp(shape * (1 - i / 90), 0, 1));
            }
            for (let i = 0; i < 1024; i++) this.fakeWave[i] = 128 + Math.round(70 * (kick * Math.sin(i * 0.05) + 0.3 * Math.sin(i * 0.37 + this.t * 9)));
            Object.assign(m, { spec: this.fakeSpec, wave: this.fakeWave, bass: kick * 0.8, mid: 0.4, high: 0.3, level: 0.45, pulse: kick,
                               barIndex: Math.floor(beat / 4), bpm: 124 });
        }
        if (!Number.isFinite(m.barIndex)) m.barIndex = NaN;
        m.pulse = m.pulse || 0; m.bass = m.bass || 0; m.level = m.level || 0;
        return m;
    }

    drawBackground(g, W, H, m) {
        const b = this.settings.background;
        if (b === 'art' && this.artImg) {
            if (this.bgKey !== 'art' + this.artUrl) {           // blurred once per cover and size
                const x = this.bgg;
                x.save(); x.filter = 'blur(24px) brightness(0.45) saturate(1.3)';
                const s = Math.max(W, H) * 1.15;
                x.drawImage(this.artImg, (W - s) / 2, (H - s) / 2, s, s);
                x.restore();
                this.bgKey = 'art' + this.artUrl;
            }
            g.drawImage(this.bgC, 0, 0);
            return;
        }
        if (b === 'gradient') {
            const a = this.t * 0.05, gr = g.createLinearGradient(W / 2 + Math.cos(a) * W, H / 2 + Math.sin(a) * H, W / 2 - Math.cos(a) * W, H / 2 - Math.sin(a) * H);
            gr.addColorStop(0, this.col(0, 1, -0.35)); gr.addColorStop(0.5, '#000'); gr.addColorStop(1, this.col(1, 0.6, -0.45));
            g.fillStyle = '#000'; g.fillRect(0, 0, W, H);
            g.fillStyle = gr; g.globalAlpha = 0.55; g.fillRect(0, 0, W, H); g.globalAlpha = 1;
            return;
        }
        g.fillStyle = '#000'; g.fillRect(0, 0, W, H);
        if (b === 'grid') {
            // a wireframe floor running toward you on the beat, and a horizon
            const hz = H * 0.55, s = Math.min(W, H) / 400;
            g.strokeStyle = this.col(0.3, 0.35 + 0.25 * m.pulse); g.lineWidth = Math.max(1, s);
            g.beginPath();
            for (let i = -12; i <= 12; i++) { g.moveTo(W / 2 + i * W * 0.02, hz); g.lineTo(W / 2 + i * W * 0.22, H); }
            const scroll = ((m.beatPos != null ? m.beatPos : this.t * 2) % 1);
            for (let k = 0; k < 14; k++) { const z = (k + 1 - scroll) / 14, y = hz + (H - hz) * z * z; g.moveTo(0, y); g.lineTo(W, y); }
            g.stroke();
            g.strokeStyle = this.col(0.8, 0.4); g.beginPath(); g.moveTo(0, hz); g.lineTo(W, hz); g.stroke();
        }
    }

    drawLayout(g, name, W, H, m, alpha) {
        g.save(); g.globalAlpha = alpha;
        const f = this['l_' + name];
        if (f) f.call(this, g, W, H, m);
        g.restore();
    }

    spec(m, i, n) {       // band i of n from the 64 bins, 0..1
        const a = Math.floor(i / n * 56), b = Math.max(a + 1, Math.floor((i + 1) / n * 56));
        let v = 0; for (let k = a; k < b; k++) v = Math.max(v, m.spec[k]);
        return v / 255;
    }

    l_ring(g, W, H, m) {
        const n = 96, R = Math.min(W, H), r0 = R * (0.2 + 0.03 * m.pulse + 0.03 * m.hit), cx = W / 2, cy = H / 2;
        g.lineWidth = Math.max(1.5, R / 160); g.lineCap = 'round';
        for (let i = 0; i < n; i++) {
            const k = i < n / 2 ? i : n - 1 - i, v = this.spec(m, k, n / 2), a = i / n * Math.PI * 2 - Math.PI / 2 + this.t * 0.1;
            const len = R * 0.04 + v * R * 0.26;
            g.strokeStyle = this.col(v * 0.8 + 0.2 * (k / (n / 2)), 0.95);
            g.beginPath(); g.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0); g.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len)); g.stroke();
        }
        g.strokeStyle = this.col(0.9, 0.5 + 0.5 * m.pulse); g.lineWidth = Math.max(1, R / 250);
        g.beginPath(); g.arc(cx, cy, r0 * 0.92, 0, Math.PI * 2); g.stroke();
    }

    l_bars(g, W, H, m) {
        const n = 40, gap = Math.max(1, W / 400), bw = (W - gap * (n + 1)) / n, base = H * 0.96, room = H * 0.62;
        if (!this.peaks || this.peaks.length !== n) { this.peaks = new Float32Array(n); this.barsV = new Float32Array(n); }
        const block = Math.max(2, H / 90), bg = Math.max(1, H / 300);
        const gr = g.createLinearGradient(0, base, 0, base - room);
        gr.addColorStop(0, this.col(0)); gr.addColorStop(0.6, this.col(0.5)); gr.addColorStop(1, this.col(1));
        g.fillStyle = gr;
        for (let i = 0; i < n; i++) {
            const v = Math.pow(this.spec(m, i, n), 1.2);
            this.barsV[i] = Math.max(v, this.barsV[i] - 0.035);
            this.peaks[i] = Math.max(this.barsV[i], this.peaks[i] - 0.008);
            const x = gap + i * (bw + gap), h = this.barsV[i] * room;
            for (let y = 0; y < h; y += block + bg) g.fillRect(x, base - y - block, bw, block);
        }
        g.fillStyle = this.col(1, 1, 0.3);
        for (let i = 0; i < n; i++) g.fillRect(gap + i * (bw + gap), base - this.peaks[i] * room - block - bg * 2, bw, Math.max(1, block * 0.5));
    }

    l_scope(g, W, H, m) {
        const w = m.wave, n = w.length, mid = this.settings.layout === 'scope' ? H / 2 : H * 0.25, amp = (this.settings.layout === 'scope' ? 0.38 : 0.2) * H;
        g.lineWidth = Math.max(2, H / 110) * (1 + 0.5 * m.pulse); g.lineJoin = 'round';
        g.strokeStyle = this.col(0.55 + 0.4 * m.pulse, 1, 0.1 * m.hit);
        g.beginPath();
        const step = Math.max(1, Math.floor(n / Math.min(n, W / 1.5)));
        for (let i = 0; i < n; i += step) { const x = i / (n - 1) * W, y = mid + (w[i] - 128) / 128 * amp; if (i === 0) g.moveTo(x, y); else g.lineTo(x, y); }
        g.stroke();
    }

    l_terrain(g, W, H, m) {
        // a new row of the spectrum about 30 times a second, scrolling toward you
        this.rowT += 1 / 60;
        const cols = 48;
        if (!this.rows.length || this.rowT > 1 / 30) {
            this.rowT = 0;
            const row = new Float32Array(cols);
            for (let i = 0; i < cols; i++) { const j = i < cols / 2 ? cols / 2 - 1 - i : i - cols / 2; row[i] = this.spec(m, j, cols / 2); }
            this.rows.unshift(row);
            if (this.rows.length > 40) this.rows.pop();
        }
        const hz = H * 0.3, n = this.rows.length;
        g.lineWidth = Math.max(1, H / 400);
        for (let r = n - 1; r >= 0; r--) {
            const z = 1 - r / 40, y0 = hz + (H * 0.95 - hz) * z * z, sx = 0.25 + 0.75 * z, row = this.rows[r];
            g.strokeStyle = this.col(0.15 + 0.85 * z, 0.25 + 0.75 * z, 0.15 * m.hit * z);
            g.beginPath();
            for (let i = 0; i < cols; i++) {
                const x = W / 2 + (i / (cols - 1) - 0.5) * W * 1.3 * sx, y = y0 - row[i] * H * 0.28 * z;
                if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
            }
            g.stroke();
        }
    }

    l_tunnel(g, W, H, m) {
        const bpm = m.bpm || 124;
        this.tunnelZ += (bpm / 60) * (0.35 + 0.65 * m.level + 0.6 * m.hit) / 60;
        const rings = 18, cx = W / 2 + Math.sin(this.t * 0.4) * W * 0.05, cy = H / 2 + Math.cos(this.t * 0.3) * H * 0.05, R = Math.max(W, H);
        g.lineWidth = Math.max(1, R / 300);
        for (let k = rings; k >= 1; k--) {
            const z = (k - (this.tunnelZ % 1)) / rings, r = R * 0.06 / Math.max(0.03, z), sides = 8;
            const b = this.spec(m, Math.floor((1 - z) * 20), 24), rot = this.t * 0.3 + k * 0.12;
            g.strokeStyle = this.col((k / rings + this.t * 0.05) % 1, clamp(1.1 - z, 0, 1) * (0.5 + 0.5 * b), 0.3 * m.pulse * (1 - z));
            g.beginPath();
            for (let i = 0; i <= sides; i++) {
                const a = rot + i / sides * Math.PI * 2, rr = r * (1 + 0.12 * b * Math.sin(i * 3 + this.t * 2));
                const x = cx + Math.cos(a) * rr, y = cy + Math.sin(a) * rr;
                if (i === 0) g.moveTo(x, y); else g.lineTo(x, y);
            }
            g.stroke();
        }
    }

    l_particles(g, W, H, m) {
        const want = 260, P = this.parts;
        const spawn = () => ({ a: Math.random() * Math.PI * 2, z: Math.random(), s: 0.3 + Math.random() * 0.7, c: Math.random() });
        while (P.length < want) P.push(spawn());
        if (m.hit > 1 && !this.burst) { for (let i = 0; i < 120; i++) P.push(Object.assign(spawn(), { z: 0.02, s: 2 })); this.burst = true; }
        if (m.hit < 0.5) this.burst = false;
        const cx = W / 2, cy = H / 2, R = Math.max(W, H) * 0.7, speed = (0.12 + 0.5 * m.level + 0.6 * m.pulse) / 60;
        for (let i = P.length - 1; i >= 0; i--) {
            const p = P[i];
            p.z += speed * p.s * (0.3 + p.z);
            if (p.z > 1) { if (P.length > want) { P.splice(i, 1); continue; } Object.assign(p, spawn(), { z: 0.02 }); }
            const r = p.z * p.z * R, x = cx + Math.cos(p.a) * r, y = cy + Math.sin(p.a) * r, size = 0.6 + p.z * 3.2 * (1 + m.hit);
            g.fillStyle = this.col(p.c, clamp(p.z * 1.5, 0, 1));
            g.fillRect(x - size / 2, y - size / 2, size, size);
        }
    }
}

root.DJStudio = { Studio, LAYOUTS, PALETTES, BACKGROUNDS, PRESETS, DEFAULTS, STORE, paletteFromImage };
})(typeof window !== 'undefined' ? window : globalThis);
