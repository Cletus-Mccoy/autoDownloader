/* Resident DJ decks and mixer: a live picture of how the DJ mixes, like the
 * dual-deck view of a DJ program. Read only: it never changes the engine.
 *
 * - scrolling waveforms of every deck, stacked, coloured by band (low blue,
 *   mid amber, high white), with the beat grid, downbeats, phrase starts
 *   ("bar 1"), the mix-out / mix-in points and the loop region, around a fixed
 *   centre playhead. Both lanes share one time axis (wall seconds), so beats
 *   that are heard together sit on the same x;
 * - per deck: a platter turning at the real playback rate (it slows on a
 *   brake, runs backwards in a spinback or scratch), title, bpm, pitch %, key,
 *   key lock;
 * - the mixer: channel faders, 3-band EQ, filter, echo send, a level meter per
 *   channel and the master, all read from the real AudioParam values every
 *   frame; the crossfader shows the balance of the two channel faders (the
 *   engine mixes with channel faders, it has no crossfader of its own);
 * - the technique with a bar countdown, the heard beat offset in ms, and a
 *   flash for scratches, echo throws, brakes, loops and the drop.
 *
 * Waveforms are computed in the page from the decoded track (a worker splits
 * the bands; cached per track). Engine state is read through readState(), a
 * small adapter that works with the <audio> decks of today and with decks that
 * hold an AudioBuffer (deck.buffer) and/or tell their own heard position
 * (deck.sourceTimeAt, as dj_stretch.js does).
 */
(function (root) {
'use strict';
const C = root.DJCore;

const BPS = 150;                // waveform buckets per second of the track
const WINDOW = 8;               // seconds of wall time across the waveform view
const LANE_H = 64;              // css px per waveform lane
const MAX_CACHE = 6;            // tracks whose waveform is kept
const TILE_PX = 2048;           // a waveform is drawn ahead into tiles this wide ...
const TILE_PPS = BPS;           // ... at one bucket per pixel; frames only copy (and stretch) them
const RPM = 33.333;
const COLORS = { low: '#3b82f6', mid: '#f59e0b', high: '#f8fafc', grid: 'rgba(255,255,255,0.18)', bar: 'rgba(255,255,255,0.55)',
                 phrase: '#f472b6', head: '#ef4444', out: '#f97316', inn: '#22c55e', loop: 'rgba(129,140,248,0.22)', cue: '#facc15',
                 text: '#e5e7eb', dim: '#9ca3af', panel: '#111827', edge: '#1f2937', accent: '#818cf8' };

// ── waveform data ───────────────────────────────────────────────────────
// The worker: mono samples in, peak per bucket per band out (low < 200 Hz,
// mid 200-2500 Hz, high above), each scaled to the track's own loudness.
function bandsWorker() {
    onmessage = e => {
        const { id, x, sr, bps } = e.data;
        const n = Math.ceil(x.length / sr * bps), per = sr / bps;
        const lo = new Float32Array(n), mid = new Float32Array(n), hi = new Float32Array(n);
        const k1 = 1 - Math.exp(-2 * Math.PI * 200 / sr), k2 = 1 - Math.exp(-2 * Math.PI * 2500 / sr);
        // each band through its own two-pole filters (no differences of phase-shifted signals)
        let a1 = 0, a2 = 0, b1 = 0, b2 = 0, c1 = 0, c2 = 0, d1 = 0, d2 = 0;
        for (let i = 0; i < x.length; i++) {
            const v = x[i];
            a1 += k1 * (v - a1); a2 += k1 * (a1 - a2);                          // low: lowpass 200 Hz
            b1 += k2 * (v - b1); b2 += k2 * (b1 - b2);                          // mid: lowpass 2500 Hz ...
            c1 += k1 * (b2 - c1); const h1 = b2 - c1; c2 += k1 * (h1 - c2);      // ... then highpass 200 Hz
            d1 += k2 * (v - d1); const e1 = v - d1; d2 += k2 * (e1 - d2);        // high: highpass 2500 Hz
            const j = Math.floor(i / per), l = Math.abs(a2), m = Math.abs(h1 - c2), h = Math.abs(e1 - d2);
            if (l > lo[j]) lo[j] = l; if (m > mid[j]) mid[j] = m; if (h > hi[j]) hi[j] = h;
        }
        const tot = Float32Array.from(lo, (v, i) => Math.max(v, mid[i], hi[i]));
        const s = Float32Array.from(tot).sort(), ref = s[Math.floor(s.length * 0.98)] || 1;
        // one scale for all bands keeps their sizes comparable; the highs get a lift (they are small)
        for (const [arr, lift] of [[lo, 1], [mid, 1.2], [hi, 2.2]]) for (let i = 0; i < arr.length; i++) arr[i] = Math.min(1, arr[i] / ref * 0.95 * lift);
        postMessage({ id, lo, mid, hi, bps, duration: x.length / sr }, [lo.buffer, mid.buffer, hi.buffer]);
    };
}

class Waveforms {
    constructor() {
        this.cache = new Map();     // track_id -> {state, data}
        this.worker = null; this.seq = 0; this.waiting = new Map();
    }

    _work(x, sr) {
        if (!this.worker) {
            const url = URL.createObjectURL(new Blob([`(${bandsWorker.toString()})()`], { type: 'application/javascript' }));
            this.worker = new Worker(url);
            this.worker.onmessage = e => { const res = this.waiting.get(e.data.id); this.waiting.delete(e.data.id); if (res) res(e.data); };
        }
        const id = ++this.seq;
        return new Promise(res => { this.waiting.set(id, res); this.worker.postMessage({ id, x, sr, bps: BPS }, [x.buffer]); });
    }

    // the waveform of the deck's track: ready data, or null while it loads
    get(deck) {
        const e = deck.entry;
        if (!e) return null;
        const key = e.track_id;
        let c = this.cache.get(key);
        if (!c) {
            c = { state: 'loading', data: null };
            this.cache.set(key, c);
            if (this.cache.size > MAX_CACHE) this.cache.delete(this.cache.keys().next().value);
            this._load(deck, e).then(d => { c.data = d; c.state = 'ready'; }, err => { c.state = 'failed'; c.why = String(err && err.message || err); });
        }
        return c.data;
    }

    async _load(deck, entry) {
        let buf = deck.buffer && deck.buffer.getChannelData ? deck.buffer : null;
        if (!buf) {
            // the <audio> decks stream; fetch the file once the deck itself has what it needs to play
            if (deck.ready) await deck.ready.catch(() => {});
            if (deck.entry !== entry) throw new Error('deck moved on');
            buf = deck.buffer && deck.buffer.getChannelData ? deck.buffer : null;   // a stretch deck's copy, made while it loaded
        }
        if (!buf) {
            const url = deck.streamUrl ? deck.streamUrl(entry) : `/api/stream/${entry.track_id}`;
            const data = await (await fetch(url)).arrayBuffer();
            buf = await new OfflineAudioContext(1, 1, 22050).decodeAudioData(data);
        }
        const n = buf.length, x = new Float32Array(n);
        for (let c = 0; c < buf.numberOfChannels; c++) { const ch = buf.getChannelData(c); for (let i = 0; i < n; i++) x[i] += ch[i] / buf.numberOfChannels; }
        return this._work(x, buf.sampleRate);
    }
}

// ── the read-only adapter ───────────────────────────────────────────────
const knob = (d, name) => (d.params && d.params[name] ? d.params[name].value : C.DEFAULTS[name]);

/** One frame of engine state for the view. Reads only. */
function readState(engine) {
    const ctx = engine.ctx;
    if (!ctx || !engine.decks) return null;
    const t = ctx.currentTime, tw = engine.tw, cur = engine.cur, nxt = engine.nxt;
    const fx = (tw && tw.fx) || null;
    const decks = engine.decks.map((d, i) => {
        const rate = d.rate || 1;
        const playing = d.entry ? (d.el ? d.started && !d.el.paused : !!(d.active || d.playing)) : false;
        let clock = NaN, heard = NaN;
        if (d.entry) {
            if (d.sourceTimeAt) { heard = clock = d.sourceTimeAt(t); }
            else if (d.pos) { clock = d.pos(t); heard = clock - (d.heardLag ? d.heardLag() : 0) * rate; }
        }
        // the platter: the playback rate, or what an effect does with the record
        let spin = playing && !engine.paused ? rate : 0;
        if (fx && fx.state === 'on' && t >= fx.t0 && t <= fx.tDrop) {
            if (fx.out === d && fx.program && fx.program.rate) {
                const k = Math.min(fx.program.rate.length - 1, Math.floor((t - fx.t0) / fx.program.step));
                spin = rate * fx.program.rate[k];
            } else if (fx.inn === d && fx.pattern && C.scratchAt) {
                spin = C.scratchAt(fx.pattern, t - fx.t0).rate;
            }
        }
        const g = d.grid;
        return {
            name: d.name || 'ABC'[i], deck: d, entry: d.entry, grid: g, playing, rate, clock, heard, spin,
            role: d === cur ? 'live' : d === nxt ? 'next' : '',
            keyLock: d.el ? !!d.el.preservesPitch : d.keyLock !== false,
            bpm: g && g.bpm ? g.bpm * rate : (d.entry && d.entry.bpm ? d.entry.bpm * rate : null),
            key: (g && g.camelot) || (d.entry && d.entry.camelot) || null,
            knobs: { fader: knob(d, 'fader'), low: knob(d, 'low'), mid: knob(d, 'mid'), high: knob(d, 'high'), hp: knob(d, 'hp'), lp: knob(d, 'lp'), echo: knob(d, 'echo'),
                     trim: d.trim ? d.trim.gain.value : 1, src: d.srcGain ? d.srcGain.gain.value : 1 },
        };
    });
    let tr = null;
    if (tw && cur && cur.entry && cur.grid) {
        const posOut = decks[engine.decks.indexOf(cur)].clock;
        const bar = tw.barAt ? tw.barAt(posOut) : NaN;
        tr = {
            technique: tw.technique, name: (C.TECHNIQUE_NAMES && C.TECHNIQUE_NAMES[tw.technique]) || tw.technique,
            bars: tw.bars, active: !!engine.inTransition, barsIn: bar, barsLeft: tw.bars - bar,
            startOut: tw.startOut, endOut: tw.endOut, startIn: tw.startIn, out: cur, inn: nxt,
            loop: tw.loop && tw.loop.regionStart != null ? { on: tw.loop.state === 'on', bars: tw.loop.bars, from: tw.loop.regionStart, to: tw.loop.regionEnd, deck: tw.loop.deck || cur } : null,
            fx: fx ? { kind: fx.kind, state: fx.state, t0: fx.t0, tDrop: fx.tDrop, end: fx.end } : null,
        };
    }
    const offset = engine.inTransition ? (Number.isFinite(engine.audioOffset) ? engine.audioOffset : engine.lastPhaseError) : null;
    return { t, playing: engine.mode === 'playing' && !engine.paused, mode: engine.mode, decks, transition: tr,
             offsetMs: Number.isFinite(offset) ? offset * 1000 : null, offsetHeard: engine.inTransition && Number.isFinite(engine.audioOffset) };
}

// ── drawing helpers ─────────────────────────────────────────────────────
const fmtTime = s => (!Number.isFinite(s) || s < 0 ? '-:--' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`);
const eqDb = v => C.clamp(v, C.KILL_DB, 6);
const filterAmount = k => {       // -1 (lowpass closed) .. 0 .. +1 (highpass up)
    if (k.hp > C.HP_OFF * 1.5) return C.clamp(Math.log(k.hp / C.HP_OFF) / Math.log(2500 / C.HP_OFF), 0, 1);
    if (k.lp < C.LP_OFF * 0.9) return -C.clamp(Math.log(C.LP_OFF / k.lp) / Math.log(C.LP_OFF / 150), 0, 1);
    return 0;
};

class DeckView {
    constructor(engine, container, opts = {}) {
        this.engine = engine;
        this.el = container;
        this.window = opts.window || WINDOW;
        this.waves = new Waveforms();
        this.angles = new Map(); this.meters = new Map(); this.flash = null; this.lastT = null; this.lastFrame = null;
        this.on = opts.on != null ? opts.on : (root.localStorage && localStorage.getItem('djDecks') === '1');
        container.innerHTML = '';
        this.waveCanvas = document.createElement('canvas');
        this.deckCanvas = document.createElement('canvas');
        for (const c of [this.waveCanvas, this.deckCanvas]) { c.style.width = '100%'; c.style.display = 'block'; container.appendChild(c); }
        this.deckCanvas.style.marginTop = '8px';
        this.raf = null;
        this.show(this.on);
    }

    toggle() { this.show(!this.on); return this.on; }

    show(on) {
        this.on = !!on;
        // the one thing it tells the engine: keep a mono copy of each track for the waveforms while shown
        if (this.engine && this.engine.setViewAudio) this.engine.setViewAudio(this.on);
        this.el.classList.toggle('hidden', !this.on);
        if (root.localStorage) localStorage.setItem('djDecks', this.on ? '1' : '0');
        if (this.on && !this.raf) this.raf = requestAnimationFrame(ts => this.frame(ts));
    }

    // a level meter tapped off a node (an analyser with no output: it changes nothing)
    level(key, node) {
        if (!node || !this.engine.ctx) return 0;
        let m = this.meters.get(key);
        if (!m || m.node !== node) {
            const a = node === this.engine.analyser ? node : this.engine.ctx.createAnalyser();
            a.fftSize = 1024;
            if (a !== node) node.connect(a);
            m = { node, a, buf: new Float32Array(a.fftSize), v: 0 };
            this.meters.set(key, m);
        }
        m.a.getFloatTimeDomainData(m.buf);
        let p = 0; for (let i = 0; i < m.buf.length; i++) p = Math.max(p, Math.abs(m.buf[i]));
        m.v = Math.max(p, m.v * 0.9);     // falls back slowly, like a meter
        return m.v;
    }

    size(canvas, h) {
        const dpr = root.devicePixelRatio || 1, w = Math.max(320, this.el.clientWidth || 800);
        if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
            canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); canvas.style.height = h + 'px';
        }
        const g = canvas.getContext('2d');
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        return { g, w, h };
    }

    frame(ts) {
        this.raf = null;
        if (!this.on) return;
        this.raf = requestAnimationFrame(t2 => this.frame(t2));
        if (!this.el.offsetParent) return;        // the DJ view is hidden: draw nothing
        const s = readState(this.engine);
        const dt = this.lastT == null ? 0 : Math.min(0.1, (ts - this.lastT) / 1000);
        this.lastT = ts;
        this.draw(s, dt);
    }

    draw(s, dt) {
        const decks = s ? s.decks : [];
        const lanes = Math.max(2, decks.length);
        const W = this.size(this.waveCanvas, lanes * LANE_H + 26);
        const D = this.size(this.deckCanvas, 250);
        const frame = { t: s ? s.t : 0, lanes: [], decks: [], pxPerSec: W.w / this.window, center: W.w / 2 };
        this.drawWaves(W, s, frame);
        this.drawDecks(D, s, dt, frame);
        this.lastFrame = frame;
    }

    // ── waveforms ───────────────────────────────────────────────────────
    drawWaves({ g, w, h }, s, frame) {
        g.fillStyle = '#030712'; g.fillRect(0, 0, w, h);
        const x0 = w / 2, pps = w / this.window, tr = s && s.transition;
        const decks = s ? s.decks : [];
        decks.forEach((d, i) => {
            const top = i * LANE_H + 2, mid = top + LANE_H / 2 - 1, half = LANE_H / 2 - 4;
            g.fillStyle = i % 2 ? '#0b1120' : '#0f172a'; g.fillRect(0, top, w, LANE_H - 2);
            const lane = { name: d.name, track_id: d.entry && d.entry.track_id, heard: d.heard, rate: d.rate, beatXs: [], downbeatXs: [], wave: false };
            frame.lanes.push(lane);
            if (!d.entry || !Number.isFinite(d.heard)) { this.label(g, d, top, 'empty'); return; }
            const xOf = p => x0 + (p - d.heard) / d.rate * pps;       // file second -> x (wall time axis)
            const pOf = x => d.heard + (x - x0) / pps * d.rate;
            // loop region and mix points under the waveform
            if (tr && tr.loop && tr.loop.deck === d.deck) {
                g.fillStyle = tr.loop.on ? 'rgba(129,140,248,0.35)' : COLORS.loop;
                g.fillRect(xOf(tr.loop.from), top, xOf(tr.loop.to) - xOf(tr.loop.from), LANE_H - 2);
            }
            // the waveform: copied from tiles drawn ahead (one or two drawImage calls per lane)
            const wf = this.waves.get(d.deck);
            if (wf) {
                lane.wave = true;
                const ts = TILE_PX / TILE_PPS, i0 = Math.max(0, Math.floor(pOf(0) / ts)), i1 = Math.min(Math.ceil(wf.duration / ts) - 1, Math.floor(pOf(w) / ts));
                for (let k = i0; k <= i1; k++) g.drawImage(this.tile(wf, k), xOf(k * ts), top, ts / d.rate * pps, LANE_H - 2);
            } else {
                g.fillStyle = COLORS.dim; g.font = '11px sans-serif'; g.fillText('waveform loading…', x0 + 8, mid + 4);
            }
            // beat grid
            const grid = d.grid;
            if (grid && grid.beats) {
                const lo = pOf(0), hi = pOf(w);
                const db = new Set((grid.downbeats || []).map(v => Math.round(v * 1000)));
                const ph = new Set((grid.phrases || []).map(v => Math.round(v * 1000)));
                for (const b of grid.beats) {
                    if (b < lo || b > hi) continue;
                    const x = Math.round(xOf(b)) + 0.5, key = Math.round(b * 1000), isBar = db.has(key), isPhrase = ph.has(key);
                    lane.beatXs.push(xOf(b));
                    if (isBar) lane.downbeatXs.push(xOf(b));
                    g.strokeStyle = isPhrase ? COLORS.phrase : isBar ? COLORS.bar : COLORS.grid;
                    g.lineWidth = isPhrase ? 2 : 1;
                    g.beginPath();
                    if (isBar || isPhrase) { g.moveTo(x, top); g.lineTo(x, top + LANE_H - 2); }
                    else { g.moveTo(x, top); g.lineTo(x, top + 7); g.moveTo(x, top + LANE_H - 9); g.lineTo(x, top + LANE_H - 2); }
                    g.stroke();
                    if (isPhrase) { g.fillStyle = COLORS.phrase; g.font = 'bold 9px sans-serif'; g.fillText('1', x + 3, top + 10); }
                }
            }
            // cue points: where the deck came in / goes out
            const cues = [];
            if (tr && tr.out === d.deck) { cues.push([tr.startOut, 'MIX OUT', COLORS.out]); cues.push([tr.endOut, 'END', COLORS.out]); }
            if (tr && tr.inn === d.deck) cues.push([tr.startIn, 'MIX IN', COLORS.inn]);
            if (d.entry.play_from) cues.push([d.entry.play_from, 'CUE', COLORS.cue]);
            for (const [p, text, color] of cues) {
                if (!Number.isFinite(p)) continue;
                const x = xOf(p);
                if (x < -40 || x > w + 40) continue;
                g.fillStyle = color;
                g.beginPath(); g.moveTo(x - 5, top); g.lineTo(x + 5, top); g.lineTo(x, top + 7); g.fill();
                g.fillRect(x - 0.5, top, 1.5, LANE_H - 2);
                g.font = 'bold 9px sans-serif'; g.fillText(text, x + 4, top + LANE_H - 6);
            }
            this.label(g, d, top);
        });
        // the playhead
        g.fillStyle = COLORS.head; g.fillRect(x0 - 1, 0, 2, decks.length * LANE_H + 2);
        // the strip under the lanes: technique, countdown, heard offset
        const y = Math.max(2, decks.length) * LANE_H + 4;
        g.fillStyle = '#0b1120'; g.fillRect(0, y, w, 22);
        g.font = '12px sans-serif'; g.fillStyle = COLORS.text;
        let text = s && s.mode === 'playing' ? 'playing' : 'idle';
        if (tr) {
            const left = Math.max(0, Math.ceil(tr.barsLeft - 1e-6));
            text = tr.active ? `${tr.name}, ${left} bar${left === 1 ? '' : 's'} left` : (Number.isFinite(tr.barsIn) && tr.barsIn < 0 ? `${tr.name} in ${Math.ceil(-tr.barsIn)} bars` : tr.name);
        }
        g.fillText(text, 8, y + 15);
        frame.status = text;
        this.drawPhaseMeter(g, w - 190, y + 3, 180, 16, s);
        this.drawFlash(g, w, s);
    }

    // tile k of a track's waveform (TILE_PX wide, the lane's height at the screen's pixel ratio)
    tile(wf, k) {
        const dpr = root.devicePixelRatio || 1, H = Math.round((LANE_H - 2) * dpr);
        if (!wf.tiles || wf.tilesH !== H) { wf.tiles = new Map(); wf.tilesH = H; }
        let c = wf.tiles.get(k);
        if (c) return c;
        c = document.createElement('canvas'); c.width = TILE_PX; c.height = H;
        const g = c.getContext('2d'), mid = H / 2, half = H / 2 - 3 * dpr, b0 = k * TILE_PX;
        for (const [arr, color, size, alpha] of [[wf.lo, COLORS.low, 1, 0.95], [wf.mid, COLORS.mid, 0.75, 0.9], [wf.hi, COLORS.high, 0.5, 0.85]]) {
            g.fillStyle = color; g.globalAlpha = alpha; g.beginPath();
            for (let x = 0; x < TILE_PX; x++) {
                const v = arr[b0 + x];
                if (!(v > 0)) continue;
                const hh = v * half * size;
                if (hh > 0.4) g.rect(x, mid - hh, 1, hh * 2);
            }
            g.fill();
        }
        wf.tiles.set(k, c);
        if (wf.tiles.size > 8) wf.tiles.delete(wf.tiles.keys().next().value);
        return c;
    }

    label(g, d, top, extra) {
        g.font = 'bold 11px sans-serif';
        g.fillStyle = d.role === 'live' ? COLORS.accent : COLORS.dim;
        const title = d.entry ? (d.entry.title || `track ${d.entry.track_id}`) : '';
        g.fillText(`${d.name}${d.role ? ' · ' + d.role : ''}${extra ? ' · ' + extra : ''}  ${title}`.slice(0, 80), 6, top + 12);
    }

    drawPhaseMeter(g, x, y, w, h, s) {
        g.fillStyle = '#030712'; g.fillRect(x, y, w, h);
        g.strokeStyle = COLORS.edge; g.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
        g.fillStyle = 'rgba(34,197,94,0.25)'; g.fillRect(x + w / 2 - w / 2 * 5 / 30, y + 1, w * 5 / 30, h - 2);   // ±5 ms
        g.fillStyle = COLORS.dim; g.fillRect(x + w / 2, y + 1, 1, h - 2);
        const ms = s ? s.offsetMs : null;
        g.font = '10px sans-serif';
        if (ms == null) { g.fillStyle = COLORS.dim; g.fillText('phase', x - 36, y + 12); return; }
        const v = C.clamp(ms, -30, 30), px = x + w / 2 + v / 30 * (w / 2 - 2);
        g.fillStyle = Math.abs(ms) < 5 ? '#22c55e' : Math.abs(ms) < 15 ? '#f59e0b' : '#ef4444';
        g.fillRect(px - 2, y + 1, 4, h - 2);
        g.fillText(`${ms >= 0 ? '+' : ''}${ms.toFixed(1)} ms`, x - 62, y + 12);
    }

    drawFlash(g, w, s) {
        const tr = s && s.transition;
        let msg = null;
        if (tr && tr.fx && tr.fx.state === 'on' && s.t >= tr.fx.t0 - 0.05 && s.t <= tr.fx.tDrop + 0.4) {
            msg = { spinback: 'SPINBACK', brake: 'BRAKE', echo_throw: 'ECHO THROW', scratch_in: 'SCRATCH', reverb_wash: 'REVERB WASH' }[tr.fx.kind] || tr.fx.kind.toUpperCase();
            if (s.t >= tr.fx.tDrop) msg = 'DROP';
        } else if (tr && tr.loop && tr.loop.on) msg = `LOOP ${tr.loop.bars} BAR${tr.loop.bars === 1 ? '' : 'S'}`;
        else if (tr && tr.active && tr.barsIn >= 0 && tr.barsIn < 0.25) msg = 'IN';
        if (msg) this.flash = { msg, until: s.t + 0.6 };
        if (!this.flash || !s || s.t > this.flash.until) return;
        const a = C.clamp((this.flash.until - s.t) / 0.6, 0, 1);
        g.font = 'bold 22px sans-serif';
        const tw = g.measureText(this.flash.msg).width;
        g.fillStyle = `rgba(244,114,182,${0.25 + 0.75 * a})`;
        g.fillText(this.flash.msg, w - tw - 12, 26);
    }

    // ── decks and mixer ─────────────────────────────────────────────────
    drawDecks({ g, w, h }, s, dt, frame) {
        g.fillStyle = COLORS.panel; g.fillRect(0, 0, w, h);
        const decks = s ? s.decks.slice(0, 3) : [];
        const mixW = Math.min(300, w * 0.36), deckW = (w - mixW) / 2;
        const slots = [[0, deckW], [deckW + mixW, deckW]];
        decks.slice(0, 2).forEach((d, i) => this.drawDeck(g, slots[i][0], 0, slots[i][1], h, d, dt, frame));
        this.drawMixer(g, deckW, 0, mixW, h, s, frame);
    }

    drawDeck(g, x, y, w, h, d, dt, frame) {
        g.strokeStyle = d.role === 'live' ? COLORS.accent : COLORS.edge; g.lineWidth = 1;
        g.strokeRect(x + 4.5, y + 4.5, w - 9, h - 9);
        const r = Math.min(w * 0.22, h * 0.32), cx = x + 14 + r, cy = y + h - 16 - r;
        // the platter
        let ang = this.angles.get(d.name) || 0;
        ang += d.spin * RPM / 60 * 2 * Math.PI * dt;
        this.angles.set(d.name, ang);
        g.fillStyle = '#030712'; g.beginPath(); g.arc(cx, cy, r, 0, 2 * Math.PI); g.fill();
        g.strokeStyle = '#374151'; for (let k = 1; k < 5; k++) { g.beginPath(); g.arc(cx, cy, r * k / 5, 0, 2 * Math.PI); g.stroke(); }
        g.fillStyle = d.role === 'live' ? COLORS.accent : '#4b5563'; g.beginPath(); g.arc(cx, cy, r * 0.28, 0, 2 * Math.PI); g.fill();
        g.strokeStyle = COLORS.text; g.lineWidth = 3; g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + Math.sin(ang) * r * 0.95, cy - Math.cos(ang) * r * 0.95); g.stroke();
        g.lineWidth = 1;
        // the text
        const tx = cx + r + 14, tw = x + w - 10 - tx;
        g.fillStyle = d.role === 'live' ? COLORS.accent : COLORS.dim; g.font = 'bold 12px sans-serif';
        g.fillText(`DECK ${d.name}${d.role ? ' · ' + d.role.toUpperCase() : ''}`, x + 12, y + 22);
        if (!d.entry) { g.fillStyle = COLORS.dim; g.font = '12px sans-serif'; g.fillText('empty', x + 12, y + 42); frame.decks.push({ name: d.name, spin: 0 }); return; }
        g.fillStyle = COLORS.text; g.font = 'bold 14px sans-serif';
        this.fit(g, d.entry.title || `track ${d.entry.track_id}`, x + 12, y + 42, w - 24);
        g.fillStyle = COLORS.dim; g.font = '12px sans-serif';
        this.fit(g, d.entry.artist || '', x + 12, y + 59, w - 24);
        const pitch = (d.rate - 1) * 100;
        g.font = 'bold 22px sans-serif'; g.fillStyle = COLORS.text;
        g.fillText(d.bpm ? d.bpm.toFixed(1) : '--', tx, cy - r * 0.35);
        g.font = '11px sans-serif'; g.fillStyle = COLORS.dim; g.fillText('BPM', tx, cy - r * 0.35 + 14);
        g.font = 'bold 13px sans-serif'; g.fillStyle = Math.abs(pitch) < 0.05 ? COLORS.dim : '#fbbf24';
        g.fillText(`${pitch >= 0 ? '+' : ''}${pitch.toFixed(2)}%`, tx + Math.min(90, tw * 0.55), cy - r * 0.35);
        g.font = 'bold 13px sans-serif'; g.fillStyle = '#a78bfa';
        g.fillText(d.key || '--', tx, cy + r * 0.25 + 10);
        g.font = '10px sans-serif'; g.fillStyle = d.keyLock ? '#22c55e' : COLORS.dim;
        g.fillText(d.keyLock ? 'KEY LOCK' : 'KEY LOCK OFF', tx + 40, cy + r * 0.25 + 10);
        const dur = d.grid && d.grid.duration;
        g.fillStyle = COLORS.dim; g.font = '11px sans-serif';
        g.fillText(`${fmtTime(d.heard)} / -${fmtTime(dur ? dur - d.heard : NaN)}`, tx, cy + r * 0.25 + 28);
        frame.decks.push({ name: d.name, spin: d.spin, bpm: d.bpm, pitch, keyLock: d.keyLock });
    }

    fit(g, text, x, y, w) {
        let t = String(text);
        while (t.length > 1 && g.measureText(t).width > w) t = t.slice(0, -2) + '…';
        g.fillText(t, x, y);
    }

    drawMixer(g, x, y, w, h, s, frame) {
        g.strokeStyle = COLORS.edge; g.strokeRect(x + 4.5, y + 4.5, w - 9, h - 9);
        g.fillStyle = COLORS.dim; g.font = 'bold 10px sans-serif'; g.fillText('MIXER', x + w / 2 - 16, y + 18);
        const decks = s ? s.decks.slice(0, 2) : [];
        const colW = (w - 50) / 2;
        const knobs = [];
        decks.forEach((d, i) => {
            const cx0 = x + 10 + i * (colW + 30) + (i ? 20 : 0);
            const k = d.knobs, kx = cx0 + colW / 2;
            const rows = [['HI', eqDb(k.high), C.KILL_DB, 6], ['MID', eqDb(k.mid), C.KILL_DB, 6], ['LOW', eqDb(k.low), C.KILL_DB, 6]];
            rows.forEach(([name, v, lo, hi], j) => this.knob(g, kx - 18, y + 38 + j * 40, 11, (v - lo) / (hi - lo), name, `${v > 0 ? '+' : ''}${v.toFixed(0)}`, (0 - lo) / (hi - lo), true));
            this.knob(g, kx + 18, y + 38, 11, (filterAmount(k) + 1) / 2, 'FILT', filterAmount(k) === 0 ? '' : filterAmount(k) > 0 ? 'HP' : 'LP', 0.5);
            this.knob(g, kx + 18, y + 78, 11, C.clamp(k.echo, 0, 1), 'ECHO', '', 0);
            // channel fader and meter
            const fy = y + 150, fh = h - fy - 34;
            g.fillStyle = '#030712'; g.fillRect(kx - 3, fy, 6, fh);
            const fv = C.clamp(k.fader, 0, 1);
            g.fillStyle = '#d1d5db'; g.fillRect(kx - 12, fy + (1 - fv) * fh - 4, 24, 8);
            g.fillStyle = COLORS.panel; g.fillRect(kx - 12, fy + (1 - fv) * fh - 0.5, 24, 1);
            const lv = this.level('ch' + d.name, d.deck.fader);
            this.meter(g, kx + 18, fy, 5, fh, lv);
            g.fillStyle = COLORS.dim; g.font = 'bold 10px sans-serif'; g.fillText(d.name, kx - 3, h - 22);
            knobs.push({ name: d.name, fader: k.fader, low: k.low, mid: k.mid, high: k.high, filter: filterAmount(k), echo: k.echo, level: lv });
        });
        // master meter
        const ml = this.engine.analyser ? this.level('master', this.engine.analyser) : 0;
        this.meter(g, x + w / 2 - 3, y + 150, 6, h - 150 - 34, ml);
        g.fillStyle = COLORS.dim; g.font = '9px sans-serif'; g.fillText('MST', x + w / 2 - 9, h - 22);
        // the balance of the two channel faders, shown as a crossfader
        if (decks.length >= 2) {
            const a = decks[0].knobs.fader, b = decks[1].knobs.fader, bal = a + b > 1e-4 ? b / (a + b) : 0.5;
            const cy = h - 12, x1 = x + 30, x2 = x + w - 30;
            g.fillStyle = '#030712'; g.fillRect(x1, cy - 2, x2 - x1, 4);
            g.fillStyle = '#d1d5db'; g.fillRect(x1 + bal * (x2 - x1) - 7, cy - 6, 14, 12);
            frame.balance = bal;
        }
        frame.mixer = knobs; frame.master = ml;
    }

    knob(g, x, y, r, v, name, text, zero, left) {
        const a0 = -0.75 * Math.PI - Math.PI / 2, a1 = 0.75 * Math.PI - Math.PI / 2, a = a0 + C.clamp(v, 0, 1) * (a1 - a0), az = a0 + zero * (a1 - a0);
        g.fillStyle = '#030712'; g.beginPath(); g.arc(x, y, r, 0, 2 * Math.PI); g.fill();
        g.strokeStyle = '#374151'; g.lineWidth = 2; g.beginPath(); g.arc(x, y, r + 3, a0, a1); g.stroke();
        g.strokeStyle = COLORS.accent; g.beginPath(); g.arc(x, y, r + 3, Math.min(a, az), Math.max(a, az)); g.stroke();
        g.strokeStyle = COLORS.text; g.beginPath(); g.moveTo(x, y); g.lineTo(x + Math.cos(a) * r, y + Math.sin(a) * r); g.stroke();
        g.lineWidth = 1;
        g.fillStyle = COLORS.dim; g.font = '8px sans-serif';
        g.fillText(name, x - g.measureText(name).width / 2, y + r + 11);
        if (text) { g.fillStyle = COLORS.text; g.fillText(text, left ? x - r - 5 - g.measureText(text).width : x + r + 4, y + 3); }
    }

    meter(g, x, y, w, h, v) {
        g.fillStyle = '#030712'; g.fillRect(x, y, w, h);
        const db = 20 * Math.log10(Math.max(v, 1e-5)), f = C.clamp((db + 48) / 48, 0, 1);
        const grad = g.createLinearGradient(0, y + h, 0, y);
        grad.addColorStop(0, '#22c55e'); grad.addColorStop(0.75, '#eab308'); grad.addColorStop(1, '#ef4444');
        g.fillStyle = grad; g.fillRect(x, y + h * (1 - f), w, h * f);
    }
}

let instance = null;
root.DJDeckView = {
    readState,
    /** The view for this engine, drawn into `container` (created once). */
    attach(engine, container, opts) { if (!instance) instance = new DeckView(engine, container, opts); return instance; },
    get instance() { return instance; },
    DeckView,
};
})(typeof window !== 'undefined' ? window : globalThis);
