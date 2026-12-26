/* Resident DJ decks and mixer: a live picture of how the DJ mixes, like the
 * four-deck view of a DJ program. Read only: it never changes the engine and
 * never touches the audio path (level meters are analysers with no output,
 * connected only while the view is drawn).
 *
 * - scrolling waveforms of every deck, stacked, coloured by band (low blue,
 *   mid amber, high white), with the beat grid, downbeats, phrase starts, the
 *   mix-out / mix-in points, hot cues, planned jumps and loop regions, around a
 *   fixed centre playhead. All lanes share one time axis (wall seconds), so
 *   beats heard together sit on the same x. Layer decks C and D get a lane only
 *   while a layer plays on them;
 * - per deck: platter at the real playback rate, title, bpm, pitch %, key with
 *   its key shift (8A +1 st -> 3A), hot cue pads, loop and next jump; a layer
 *   deck shows its role, loop and level instead of hot cues;
 * - the mixer (channel order C A B D, as on a 4-channel club mixer): faders,
 *   3-band EQ, filter, level meters, and per channel the colour FX unit and the
 *   beat FX unit (effect name, beat value, wet level), plus the master beat
 *   unit, read from engine.rack.readState() (dj-perform-contract.md 2.6);
 * - the technique with a bar countdown, the heard beat offset in ms, and one
 *   plain line saying what the DJ is doing ("echo out 3/4 beat on deck A",
 *   "layering acapella on deck D", "double drop in 4 bars").
 *
 * Cost: at most `fps` (30) frames a second; nothing at all while the view is
 * hidden (no animation frame, no analyser connected), off screen or the tab is
 * in the background. Per-grid lookups are cached, beats are found by binary
 * search, waveforms are copied from tiles drawn ahead, caches are bounded.
 */
(function (root) {
'use strict';
const C = root.DJCore;

const BPS = 150;                // waveform buckets per second of the track
const WINDOW = 8;               // seconds of wall time across the waveform view
const LANE_H = 64;              // css px per waveform lane (2 decks)
const LANE_H4 = 50;             // ... with 3 or 4 decks
const STRIP_H = 44;             // the status strip under the lanes
const MAX_CACHE = 6;            // tracks whose waveform is kept
const MAX_TILES = 4;            // waveform tiles kept per track (2 are on screen at most)
const TILE_PX = 2048;           // a waveform is drawn ahead into tiles this wide ...
const TILE_PPS = BPS;           // ... at one bucket per pixel; frames only copy (and stretch) them
const FPS = 30;                 // frames a second at most
const MAX_DPR = 1.5;            // canvases are not drawn sharper than this
const HIST = 256;               // level history points of a layer lane without waveform
const RPM = 33.333;
const NAMES = 'ABCD';
const COLORS = { low: '#3b82f6', mid: '#f59e0b', high: '#f8fafc', grid: 'rgba(255,255,255,0.18)', bar: 'rgba(255,255,255,0.55)',
                 phrase: '#f472b6', head: '#ef4444', out: '#f97316', inn: '#22c55e', loop: 'rgba(129,140,248,0.22)', cue: '#facc15',
                 jump: '#38bdf8', text: '#e5e7eb', dim: '#9ca3af', panel: '#111827', edge: '#1f2937', accent: '#818cf8',
                 color: '#2dd4bf', beat: '#f472b6', layer: '#c084fc' };
const PAD_WORDS = { intro: 'INTR', build: 'BLD', drop: 'DROP', break: 'BRK', vocal: 'VOX', hook: 'HOOK', outro: 'OUT', loop: 'LOOP' };
const CUE_COLORS = { intro: '#22c55e', build: '#f59e0b', drop: '#ef4444', break: '#38bdf8', vocal: '#c084fc', hook: '#f472b6', outro: '#94a3b8', loop: '#818cf8' };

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

    // the waveform of the deck's track: ready data, or null while it loads. A layer deck
    // (mayFetch false) is drawn only from audio the deck already holds: never a second download.
    get(deck, mayFetch = true) {
        const e = deck.entry;
        if (!e) return null;
        if (!mayFetch && !this.cache.has(e.track_id) && !(deck.buffer && deck.buffer.getChannelData)) return null;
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
        const n = buf.length, x = new Float32Array(n), B = 1 << 16, tmp = new Float32Array(B);
        // a block at a time (copyFromChannel): getChannelData on a deck's whole decoded track makes Firefox build it as JS arrays (~140 MB, 0.2 s)
        for (let c = 0; c < buf.numberOfChannels; c++) {
            for (let a = 0; a < n; a += B) {
                const m = Math.min(B, n - a), blk = m === B ? tmp : tmp.subarray(0, m);
                if (buf.copyFromChannel) buf.copyFromChannel(blk, c, a); else blk.set(buf.getChannelData(c).subarray(a, a + m));
                for (let i = 0; i < m; i++) x[a + i] += blk[i] / buf.numberOfChannels;
            }
        }
        return this._work(x, buf.sampleRate);
    }
}

// ── the read-only adapter ───────────────────────────────────────────────
const knob = (d, name) => (d.params && d.params[name] ? d.params[name].value : C.DEFAULTS[name]);
const fin = v => (Number.isFinite(v) ? v : null);

/** Camelot key after a shift of `st` semitones (one semitone = 7 steps round the wheel). */
function camelotAfter(key, st) {
    const m = /^(\d{1,2})([AB])$/.exec(String(key || ''));
    if (!m || !st) return key || null;
    return `${(((+m[1] - 1 + 7 * Math.round(st)) % 12) + 12) % 12 + 1}${m[2]}`;
}

/** A beat value as a DJ says it: 0.75 -> "3/4", 2 -> "2", 0.0625 -> "1/16". */
function beatFrac(v) {
    if (!Number.isFinite(v) || v <= 0) return '';
    for (const den of [1, 2, 3, 4, 8, 16, 32]) {
        const num = Math.round(v * den);
        if (num > 0 && Math.abs(num / den - v) < 1e-3) return den === 1 ? `${num}` : `${num}/${den}`;
    }
    return v.toFixed(2);
}

/** One frame of engine state for the view. Reads only. */
function readState(engine) {
    const ctx = engine.ctx;
    if (!ctx || !engine.decks) return null;
    const t = ctx.currentTime, tw = engine.tw, cur = engine.cur, nxt = engine.nxt;
    const fx = (tw && tw.fx) || null;
    let rack = null, layers = [];
    try { rack = engine.rack && engine.rack.readState ? engine.rack.readState(t) : null; } catch (e) { rack = null; }
    try { layers = engine.layers && engine.layers.readState ? engine.layers.readState(t) || [] : []; } catch (e) { layers = []; }
    const decks = engine.decks.map((d, i) => {
        const name = d.name || NAMES[i];
        const rate = d.rate || 1;
        const layer = i >= 2 ? layers.find(l => l.deck === name) || null : null;
        const playing = d.entry ? (d.el && 'paused' in d.el ? d.started && !d.el.paused : !!(d.active || d.playing)) : !!(layer && layer.playing);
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
        const g = d.grid, e = d.entry;
        const pitch = d.el && Number.isFinite(d.el._pitch) ? d.el._pitch : 0;     // the key shift sounding now (semitones)
        const key = (g && g.camelot) || (e && e.camelot) || null;
        const units = rack && rack.decks ? rack.decks[name] || null : null;
        return {
            name, deck: d, entry: e, grid: g, playing, rate, clock, heard, spin, layer,
            // a layer deck shows only while a layer plays on it (or, before the layers state exists, while it plays)
            shown: i < 2 || (layer ? !!layer.playing : playing),
            role: d === cur ? 'live' : d === nxt ? 'next' : layer ? layer.role || 'layer' : '',
            keyLock: d.el ? !!d.el.preservesPitch : d.keyLock !== false,
            bpm: g && g.bpm ? g.bpm * rate : (e && e.bpm ? e.bpm * rate : layer && layer.bpm ? layer.bpm : null),
            key, keyShift: pitch, keyNow: camelotAfter(key, pitch),
            cues: (e && e.cues) || null, jumps: (e && e.jumps) || null,
            fx: { color: units ? units.color || null : null, beat: units ? units.beat || null : null },
            knobs: { fader: knob(d, 'fader'), low: knob(d, 'low'), mid: knob(d, 'mid'), high: knob(d, 'high'), hp: knob(d, 'hp'), lp: knob(d, 'lp'), echo: knob(d, 'echo'),
                     trim: d.trim ? d.trim.gain.value : 1, src: d.srcGain ? d.srcGain.gain.value : 1 },
        };
    });
    let tr = null;
    if (tw && cur && cur.entry && cur.grid) {
        const posOut = decks[engine.decks.indexOf(cur)].clock;
        const bar = tw.barAt ? tw.barAt(posOut) : NaN;
        const spec = tw.transition || cur.entry.transition || {};
        tr = {
            technique: tw.technique, name: ((C.TECHNIQUE_NAMES && C.TECHNIQUE_NAMES[tw.technique]) || tw.technique) + (tw.tail && C.TAIL_NAMES ? ' · ' + (C.TAIL_NAMES[tw.tail] || tw.tail) : ''),
            bars: tw.bars, active: !!engine.inTransition, barsIn: bar, barsLeft: tw.bars - bar,
            startOut: tw.startOut, endOut: tw.endOut, startIn: tw.startIn, out: cur, inn: nxt,
            shape: spec.shape || null, dropBeat: fin(spec.drop_beat),
            loop: tw.loop && tw.loop.regionStart != null ? { on: tw.loop.state === 'on', bars: tw.loop.bars, from: tw.loop.regionStart, to: tw.loop.regionEnd, deck: tw.loop.deck || cur } : null,
            fx: fx ? { kind: fx.kind, state: fx.state, t0: fx.t0, tDrop: fx.tDrop, end: fx.end } : null,
        };
    }
    const offset = engine.inTransition ? (Number.isFinite(engine.audioOffset) ? engine.audioOffset : engine.lastPhaseError) : null;
    return { t, playing: engine.mode === 'playing' && !engine.paused, mode: engine.mode, decks, transition: tr, layers,
             master: rack ? rack.master || null : null, dropped: rack ? rack.dropped || 0 : 0,
             offsetMs: Number.isFinite(offset) ? offset * 1000 : null, offsetHeard: engine.inTransition && Number.isFinite(engine.audioOffset) };
}

// ── what the DJ is doing, in words ──────────────────────────────────────
const FX_WORDS = { echo: 'echo', ping_pong: 'ping-pong echo', delay: 'delay', spiral: 'spiral echo', filter: 'filter', flanger: 'flanger',
                   phaser: 'phaser', gate: 'gate', roll: 'beat roll', masher: 'beat masher', crush: 'bit crush', noise: 'noise riser',
                   reverb: 'reverb', tape_stop: 'tape stop', pitch: 'pitch shift', pump: 'sidechain pump' };
const TIME_FX = { echo: 1, ping_pong: 1, delay: 1, spiral: 1 };
const LAYER_WORDS = { acapella: 'acapella', perc: 'percussion loop', tool: 'tool loop', carpet: 'carpet loop', mashup: 'mashup',
                      bed: 'bed', noise: 'noise bed', double_drop: 'third deck for the double drop', rapid: 'rapid-fire layer' };

/** One FX unit in words: "echo out 3/4 beat", "high-pass filter sweep", "gate 1/16". */
function fxWords(S, deckName, s) {
    if (!S || !S.type) return '';
    const k = S.knobs || {};
    let w = FX_WORDS[S.type] || S.type.replace(/_/g, ' ');
    if (S.type === 'filter') w = `${k.mode === 'hp' ? 'high-pass' : k.mode === 'bp' ? 'band-pass' : 'low-pass'} filter ${k.cycle ? 'wobble' : 'sweep'}`;
    if (S.type === 'noise') w = k.shape === 'sweep_down' ? 'noise sweep down' : 'noise riser';
    const tr = s && s.transition;
    if (TIME_FX[S.type] && tr && tr.out && tr.out.name === deckName && (tr.active || !S.on)) w = w.replace(/^(ping-pong |spiral )?echo|^delay/, m => `${m} out`);
    const beat = k.beat != null ? k.beat : k.step != null ? k.step : null;
    if (beat != null && S.type !== 'spiral') w += ` ${beatFrac(beat)} beat`;
    else if (S.type === 'spiral' && k.beat != null) w += ` ${beatFrac(k.beat)}${k.beat_to != null ? ` to ${beatFrac(k.beat_to)}` : ''} beat`;
    else if (S.type === 'roll' && Array.isArray(k.sizes)) w += ` ${k.sizes.map(beatFrac).join(', ')}`;
    else if (S.type === 'pitch' && k.st != null) w += ` ${k.st > 0 ? '+' : ''}${k.st} st`;
    if (!S.on) w += ' (tail)';
    return w;
}

/** The short line under the decks: what the DJ is doing now, for a listener. */
function describe(s) {
    if (!s) return '';
    const out = [];
    const tr = s.transition;
    // a double drop: the strongest moment, named first
    if (tr && tr.shape === 'double_drop' && tr.dropBeat != null && Number.isFinite(tr.barsIn)) {
        const left = tr.dropBeat / 4 - tr.barsIn;
        if (left > 0.01) { const b = Math.max(1, Math.ceil(left - 1e-6)); out.push(`double drop in ${b} bar${b === 1 ? '' : 's'}`); }
        else if (left > -2) out.push('double drop: both drops together');
    }
    // layers: a showpiece for the listener, named before the effects
    for (const l of s.layers || []) {
        if (!l.playing) continue;
        const what = LAYER_WORDS[l.role] || (l.kind === 'hook' ? 'vocal hook' : l.kind === 'loop' ? 'loop' : 'track');
        out.push(`layering ${what} on deck ${l.deck}${l.loop && l.loop.on && l.loop.bars ? ` (${l.loop.bars}-bar loop)` : ''}`);
    }
    // the FX units that sound (input fed or tail ringing), master last
    for (const d of s.decks) {
        if (!d.shown) continue;
        for (const unit of ['beat', 'color']) {
            const S = d.fx && d.fx[unit];
            if (S && (S.on || (S.tailEnd != null && s.t < S.tailEnd)) && (S.wet == null || S.wet > 0.01)) out.push(`${fxWords(S, d.name, s)} on deck ${d.name}`);
        }
    }
    if (s.master && (s.master.on || s.t < (s.master.tailEnd || 0))) out.push(`${fxWords(s.master, null, s)} on the master`);
    // key shift on the incoming or live deck
    for (const d of s.decks) if (d.shown && d.entry && d.keyShift && d.role) out.push(`key shifted ${d.keyShift > 0 ? '+' : ''}${d.keyShift} st on deck ${d.name} (${d.key} -> ${d.keyNow})`);
    // a planned jump on the live deck within 4 bars
    const live = s.decks.find(d => d.role === 'live');
    if (live && live.jumps && Number.isFinite(live.heard)) {
        const bar = (live.grid && (live.grid.bar_seconds || live.grid.barSeconds)) || (live.bpm ? 240 / (live.bpm / live.rate) : 0);
        const j = bar ? live.jumps.find(x => x.at > live.heard && x.at - live.heard < 4 * bar) : null;
        if (j) {
            const b = Math.max(1, Math.ceil((j.at - live.heard) / bar - 1e-6)), n = Math.abs(j.bars || Math.round((j.to - j.at) / bar));
            const kind = j.kind === 'juggle' ? 'beat juggle' : j.to < j.at ? `jump back ${n} bars` : `skip ahead ${n} bars`;
            out.push(`${kind} in ${b} bar${b === 1 ? '' : 's'}`);
        }
    }
    if (!out.length && tr && tr.active) {
        const left = Math.max(0, Math.ceil(tr.barsLeft - 1e-6));
        out.push(`${tr.name} from deck ${tr.out && tr.out.name} into deck ${tr.inn && tr.inn.name}, ${left} bar${left === 1 ? '' : 's'} left`);
    }
    if (!out.length && live && s.playing) out.push(`playing deck ${live.name}${live.entry && live.entry.title ? `: ${live.entry.title}` : ''}`);
    return out.slice(0, 3).join(' · ');
}

// ── drawing helpers ─────────────────────────────────────────────────────
const fmtTime = s => (!Number.isFinite(s) || s < 0 ? '-:--' : `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`);
const eqDb = v => C.clamp(v, C.KILL_DB, 6);
const filterAmount = k => {       // -1 (lowpass closed) .. 0 .. +1 (highpass up)
    if (k.hp > C.HP_OFF * 1.5) return C.clamp(Math.log(k.hp / C.HP_OFF) / Math.log(2500 / C.HP_OFF), 0, 1);
    if (k.lp < C.LP_OFF * 0.9) return -C.clamp(Math.log(C.LP_OFF / k.lp) / Math.log(C.LP_OFF / 150), 0, 1);
    return 0;
};
/** first index with arr[i] >= v (arr sorted) */
function lowerBound(arr, v) { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m] < v) lo = m + 1; else hi = m; } return lo; }
// per grid, once: downbeat and phrase starts as sets of beat indexes
const gridIndex = new WeakMap();
function indexOf(grid) {
    let ix = gridIndex.get(grid);
    if (ix) return ix;
    const beats = grid.beats, mark = arr => { const out = new Set(); for (const v of arr || []) { const i = lowerBound(beats, v - 0.002); if (i < beats.length && Math.abs(beats[i] - v) < 0.002) out.add(i); } return out; };
    ix = { db: mark(grid.downbeats), ph: mark(grid.phrases) };
    gridIndex.set(grid, ix);
    return ix;
}
/** the knob needle angle for a 0..1 value (7 o'clock to 5 o'clock) */
const knobAngle = v => -1.25 * Math.PI + C.clamp(v, 0, 1) * 1.5 * Math.PI;

class DeckView {
    constructor(engine, container, opts = {}) {
        this.engine = engine;
        this.el = container;
        this.window = opts.window || WINDOW;
        this.fps = opts.fps || FPS;
        this.waves = new Waveforms();
        this.angles = new Map(); this.meters = new Map(); this.hist = new Map(); this.flash = null; this.lastT = null; this.lastFrame = null; this.lastDraw = -1e9;
        this.stats = { callbacks: 0, draws: 0 };
        this.on = opts.on != null ? opts.on : (root.localStorage && localStorage.getItem('djDecks') === '1');
        this.visible = true;
        container.innerHTML = '';
        this.waveCanvas = document.createElement('canvas');
        this.deckCanvas = document.createElement('canvas');
        for (const c of [this.waveCanvas, this.deckCanvas]) { c.style.width = '100%'; c.style.display = 'block'; container.appendChild(c); }
        this.deckCanvas.style.marginTop = '8px';
        this.raf = null;
        // hidden (display none, scrolled away) or a background tab: no frames at all, analysers disconnected
        if (root.IntersectionObserver) {
            this.io = new IntersectionObserver(es => { for (const e of es) this.visible = e.isIntersecting; this.wake(); });
            this.io.observe(container);
        }
        if (root.document) document.addEventListener('visibilitychange', () => this.wake());
        this.show(this.on);
    }

    toggle() { this.show(!this.on); return this.on; }

    show(on) {
        this.on = !!on;
        // the one thing it tells the engine: keep a mono copy of each track for the waveforms while shown
        if (this.engine && this.engine.setViewAudio) this.engine.setViewAudio(this.on);
        this.el.classList.toggle('hidden', !this.on);
        if (root.localStorage) localStorage.setItem('djDecks', this.on ? '1' : '0');
        this.wake();
    }

    get active() { return this.on && this.visible && !(root.document && document.hidden) && (this.io || !!this.el.offsetParent); }

    // start or stop the animation frames
    wake() {
        if (this.active) { if (this.raf == null) this.raf = requestAnimationFrame(ts => this.frame(ts)); return; }
        if (this.raf != null) { cancelAnimationFrame(this.raf); this.raf = null; }
        this.untap();
        this.lastT = null;
    }

    frame(ts) {
        this.raf = null;
        this.stats.callbacks++;
        if (!this.active) return this.wake();
        this.raf = requestAnimationFrame(t2 => this.frame(t2));
        if (ts - this.lastDraw < 1000 / this.fps - 4) return;     // at most fps frames a second
        this.lastDraw = ts;
        const s = readState(this.engine);
        const dt = this.lastT == null ? 0 : Math.min(0.1, (ts - this.lastT) / 1000);
        this.lastT = ts;
        this.draw(s, dt);
    }

    // a level meter tapped off a node (an analyser with no output: it changes nothing)
    level(key, node) {
        if (!node || !node.connect || !this.engine.ctx) return 0;
        let m = this.meters.get(key);
        if (!m || m.node !== node) {
            if (m && m.a !== m.node) try { m.node.disconnect(m.a); } catch (e) { /* gone already */ }
            const a = node === this.engine.analyser ? node : this.engine.ctx.createAnalyser();
            if (a !== node) a.fftSize = 256;
            if (a !== node) node.connect(a);
            m = { node, a, buf: new Float32Array(a.fftSize), v: 0 };
            this.meters.set(key, m);
        }
        m.a.getFloatTimeDomainData(m.buf);
        let p = 0; for (let i = 0; i < m.buf.length; i++) { const v = m.buf[i] < 0 ? -m.buf[i] : m.buf[i]; if (v > p) p = v; }
        m.v = Math.max(p, m.v * 0.85);     // falls back slowly, like a meter
        return m.v;
    }

    untap() {
        for (const m of this.meters.values()) if (m.a !== m.node) try { m.node.disconnect(m.a); } catch (e) { /* gone already */ }
        this.meters.clear();
    }

    size(canvas, h) {
        const dpr = Math.min(MAX_DPR, root.devicePixelRatio || 1), w = Math.max(320, this.el.clientWidth || 800);
        if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
            canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); canvas.style.height = h + 'px';
            canvas._g = canvas.getContext('2d');
        }
        const g = canvas._g || (canvas._g = canvas.getContext('2d'));
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        return { g, w, h, dpr };
    }

    draw(s, dt) {
        this.stats.draws++;
        const shown = s ? s.decks.filter(d => d.shown) : [];
        const laneH = shown.length > 2 ? LANE_H4 : LANE_H;
        const W = this.size(this.waveCanvas, Math.max(2, shown.length) * laneH + STRIP_H + 4);
        const D = this.size(this.deckCanvas, shown.length > 2 ? 340 : 300);
        const frame = { t: s ? s.t : 0, lanes: [], decks: [], pxPerSec: W.w / this.window, center: W.w / 2, laneH, shown: shown.map(d => d.name), knobs: [] };
        this.drawWaves(W, s, shown, laneH, frame);
        this.drawDecks(D, s, shown, dt, frame);
        this.lastFrame = frame;
    }

    // ── waveforms ───────────────────────────────────────────────────────
    drawWaves({ g, w, h }, s, decks, laneH, frame) {
        g.fillStyle = '#030712'; g.fillRect(0, 0, w, h);
        const x0 = w / 2, pps = w / this.window, tr = s && s.transition;
        decks.forEach((d, i) => {
            const top = i * laneH + 2, mid = top + laneH / 2 - 1, LH = laneH - 2;
            g.fillStyle = i >= 2 ? '#150f24' : i % 2 ? '#0b1120' : '#0f172a'; g.fillRect(0, top, w, LH);
            const lane = { name: d.name, track_id: d.entry ? d.entry.track_id : d.layer ? d.layer.track_id : null, heard: d.heard, rate: d.rate, beatXs: [], downbeatXs: [], cueXs: [], wave: false };
            frame.lanes.push(lane);
            const layerLane = NAMES.indexOf(d.name) >= 2;
            if (layerLane) this.pushHist(d);
            if (!d.entry || !Number.isFinite(d.heard)) {
                if (layerLane) this.drawHist(g, d, top, LH, x0);
                this.label(g, d, top, d.layer ? '' : 'empty');
                return;
            }
            const xOf = p => x0 + (p - d.heard) / d.rate * pps;       // file second -> x (wall time axis)
            const pOf = x => d.heard + (x - x0) / pps * d.rate;
            const lo = pOf(0), hi = pOf(w);
            // loop regions under the waveform: the transition loop, and a layer's loop
            if (tr && tr.loop && tr.loop.deck === d.deck) {
                g.fillStyle = tr.loop.on ? 'rgba(129,140,248,0.35)' : COLORS.loop;
                g.fillRect(xOf(tr.loop.from), top, xOf(tr.loop.to) - xOf(tr.loop.from), LH);
            }
            // the waveform: copied from tiles drawn ahead (one or two drawImage calls per lane)
            const wf = this.waves.get(d.deck, !layerLane);
            if (wf) {
                lane.wave = true;
                const ts = TILE_PX / TILE_PPS, i0 = Math.max(0, Math.floor(lo / ts)), i1 = Math.min(Math.ceil(wf.duration / ts) - 1, Math.floor(hi / ts));
                for (let k = i0; k <= i1; k++) g.drawImage(this.tile(wf, k, LH), xOf(k * ts), top, ts / d.rate * pps, LH);
            } else if (layerLane) {
                this.drawHist(g, d, top, LH, x0);
            } else {
                g.fillStyle = COLORS.dim; g.font = '11px sans-serif'; g.fillText('waveform loading…', x0 + 8, mid + 4);
            }
            // beat grid: only the beats on screen (binary search), bar and phrase marks from the cached index
            const grid = d.grid;
            if (grid && grid.beats && grid.beats.length) {
                const ix = indexOf(grid), beats = grid.beats;
                g.lineWidth = 1;
                g.strokeStyle = COLORS.grid; g.beginPath();
                const marks = [];
                for (let k = lowerBound(beats, lo); k < beats.length && beats[k] <= hi; k++) {
                    const xb = xOf(beats[k]), x = Math.round(xb) + 0.5;
                    lane.beatXs.push(xb);
                    if (ix.db.has(k) || ix.ph.has(k)) { lane.downbeatXs.push(xb); marks.push(x, ix.ph.has(k) ? 1 : 0); continue; }
                    g.moveTo(x, top); g.lineTo(x, top + 7); g.moveTo(x, top + LH - 7); g.lineTo(x, top + LH);
                }
                g.stroke();
                for (let k = 0; k < marks.length; k += 2) {
                    const x = marks[k], ph = marks[k + 1];
                    g.strokeStyle = ph ? COLORS.phrase : COLORS.bar; g.lineWidth = ph ? 2 : 1;
                    g.beginPath(); g.moveTo(x, top); g.lineTo(x, top + LH); g.stroke();
                    if (ph) { g.fillStyle = COLORS.phrase; g.font = 'bold 9px sans-serif'; g.fillText('1', x + 3, top + 10); }
                }
                g.lineWidth = 1;
            }
            // markers: mix points, hot cues, planned jumps
            const marks = [];
            if (tr && tr.out === d.deck) { marks.push([tr.startOut, 'MIX OUT', COLORS.out]); marks.push([tr.endOut, 'END', COLORS.out]); }
            if (tr && tr.inn === d.deck) marks.push([tr.startIn, 'MIX IN', COLORS.inn]);
            if (d.entry.play_from && !d.cues) marks.push([d.entry.play_from, 'CUE', COLORS.cue]);
            if (d.cues) d.cues.forEach((c, j) => marks.push([c.at, `${j + 1} ${(c.id || c.kind || '').toUpperCase()}`, CUE_COLORS[c.kind] || COLORS.cue, 'cue']));
            for (const [p, text, color, kind] of marks) {
                if (!Number.isFinite(p) || p < lo - 1 || p > hi + 1) continue;
                const x = xOf(p);
                if (kind === 'cue') lane.cueXs.push(x);
                g.fillStyle = color;
                g.beginPath(); g.moveTo(x - 5, top); g.lineTo(x + 5, top); g.lineTo(x, top + 7); g.fill();
                g.fillRect(x - 0.5, top, 1.5, LH);
                g.font = 'bold 9px sans-serif'; g.fillText(text, x + 4, top + LH - 5);
            }
            if (d.jumps) for (const j of d.jumps) {
                if (!Number.isFinite(j.at) || j.at < lo - 1 || j.at > hi + 1) continue;
                const x = xOf(j.at);
                g.strokeStyle = COLORS.jump; g.lineWidth = 2; g.setLineDash([4, 3]);
                g.beginPath(); g.moveTo(x, top + 12); g.lineTo(x, top + LH); g.stroke(); g.setLineDash([]); g.lineWidth = 1;
                g.fillStyle = COLORS.jump; g.font = 'bold 9px sans-serif';
                g.fillText(`JUMP ${j.bars > 0 ? '+' : ''}${j.bars != null ? j.bars : ''}`, x + 4, top + 22);
            }
            this.label(g, d, top);
        });
        // the playhead
        const lanesH = Math.max(2, decks.length) * laneH;
        g.fillStyle = COLORS.head; g.fillRect(x0 - 1, 0, 2, decks.length * laneH + 2);
        // the strip under the lanes: technique and countdown, heard offset, and what the DJ is doing
        const y = lanesH + 4;
        g.fillStyle = '#0b1120'; g.fillRect(0, y, w, STRIP_H);
        g.font = '11px sans-serif'; g.fillStyle = COLORS.dim;
        let text = s && s.mode === 'playing' ? 'playing' : 'idle';
        if (tr) {
            const left = Math.max(0, Math.ceil(tr.barsLeft - 1e-6));
            text = tr.active ? `${tr.name}, ${left} bar${left === 1 ? '' : 's'} left` : (Number.isFinite(tr.barsIn) && tr.barsIn < 0 ? `${tr.name} in ${Math.ceil(-tr.barsIn)} bars` : tr.name);
        }
        g.fillText(text, 8, y + 14);
        frame.status = text;
        const doing = describe(s);
        frame.doing = doing;
        g.font = 'bold 14px sans-serif'; g.fillStyle = '#f0abfc';
        this.fit(g, doing, 8, y + 34, w - 16);
        this.drawPhaseMeter(g, w - 190, y + 3, 180, 14, s);
        this.drawFlash(g, w, s);
    }

    // a layer lane without waveform: its level over the last seconds, scrolling left of the playhead
    pushHist(d) {
        let hst = this.hist.get(d.name);
        if (!hst) { hst = { v: new Float32Array(HIST), i: 0 }; this.hist.set(d.name, hst); }
        const lv = d.playing ? Math.max(this.meters.has('ch' + d.name) ? this.meters.get('ch' + d.name).v : 0, d.layer && d.layer.gain != null ? 0.15 * d.layer.gain : 0) : 0;
        hst.v[hst.i] = lv; hst.i = (hst.i + 1) % HIST;
    }

    drawHist(g, d, top, LH, x0) {
        const hst = this.hist.get(d.name);
        if (!hst) return;
        const step = x0 / HIST, mid = top + LH / 2;
        g.fillStyle = COLORS.layer; g.globalAlpha = 0.7; g.beginPath();
        for (let k = 0; k < HIST; k++) {
            const v = hst.v[(hst.i + k) % HIST];
            if (v > 0.002) { const hh = Math.min(1, Math.sqrt(v)) * (LH / 2 - 3); g.rect(k * step, mid - hh, Math.max(1, step), hh * 2); }
        }
        g.fill(); g.globalAlpha = 1;
    }

    // tile k of a track's waveform (TILE_PX wide, the lane's height at the screen's pixel ratio)
    tile(wf, k, LH) {
        const dpr = Math.min(MAX_DPR, root.devicePixelRatio || 1), H = Math.round(LH * dpr);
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
        if (wf.tiles.size > MAX_TILES) wf.tiles.delete(wf.tiles.keys().next().value);
        return c;
    }

    label(g, d, top, extra) {
        g.font = 'bold 11px sans-serif';
        g.fillStyle = d.role === 'live' ? COLORS.accent : d.layer ? COLORS.layer : COLORS.dim;
        const title = d.entry ? (d.entry.title || `track ${d.entry.track_id}`) : d.layer ? d.layer.title || `${d.layer.kind || 'layer'} ${d.layer.track_id || ''}` : '';
        g.fillText(`${d.name}${d.role ? ' · ' + d.role : ''}${extra ? ' · ' + extra : ''}  ${title}`.slice(0, 80), 6, top + 12);
    }

    drawPhaseMeter(g, x, y, w, h, s) {
        g.fillStyle = '#030712'; g.fillRect(x, y, w, h);
        g.strokeStyle = COLORS.edge; g.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
        g.fillStyle = 'rgba(34,197,94,0.25)'; g.fillRect(x + w / 2 - w / 2 * 5 / 30, y + 1, w * 5 / 30, h - 2);   // ±5 ms
        g.fillStyle = COLORS.dim; g.fillRect(x + w / 2, y + 1, 1, h - 2);
        const ms = s ? s.offsetMs : null;
        g.font = '10px sans-serif';
        if (ms == null) { g.fillStyle = COLORS.dim; g.fillText('phase', x - 36, y + 11); return; }
        const v = C.clamp(ms, -30, 30), px = x + w / 2 + v / 30 * (w / 2 - 2);
        g.fillStyle = Math.abs(ms) < 5 ? '#22c55e' : Math.abs(ms) < 15 ? '#f59e0b' : '#ef4444';
        g.fillRect(px - 2, y + 1, 4, h - 2);
        g.fillText(`${ms >= 0 ? '+' : ''}${ms.toFixed(1)} ms`, x - 62, y + 11);
    }

    drawFlash(g, w, s) {
        const tr = s && s.transition;
        let msg = null;
        if (tr && tr.fx && tr.fx.state === 'on' && s.t >= tr.fx.t0 - 0.05 && s.t <= tr.fx.tDrop + 0.4) {
            msg = { spinback: 'SPINBACK', brake: 'BRAKE', echo_throw: 'ECHO THROW', scratch_in: 'SCRATCH', reverb_wash: 'REVERB WASH' }[tr.fx.kind] || String(tr.fx.kind).toUpperCase();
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
    drawDecks({ g, w, h }, s, decks, dt, frame) {
        g.fillStyle = COLORS.panel; g.fillRect(0, 0, w, h);
        const by = n => decks.find(d => d.name === n);
        const four = decks.length > 2;
        const mixW = Math.min(four ? 440 : 300, w * (four ? 0.46 : 0.36)), deckW = (w - mixW) / 2;
        // left column A (over C), right column B (over D)
        for (const [main, extra, x] of [[by('A'), by('C'), 0], [by('B'), by('D'), deckW + mixW]]) {
            const hMain = four ? Math.round(h * 0.56) : h;
            if (main) this.drawDeck(g, x, 0, deckW, extra ? hMain : (four ? hMain : h), main, dt, frame);
            if (extra) this.drawLayerDeck(g, x, hMain, deckW, h - hMain, extra, frame);
        }
        this.drawMixer(g, deckW, 0, mixW, h, s, ['C', 'A', 'B', 'D'].map(by).filter(Boolean), frame);
    }

    drawDeck(g, x, y, w, h, d, dt, frame) {
        g.strokeStyle = d.role === 'live' ? COLORS.accent : COLORS.edge; g.lineWidth = 1;
        g.strokeRect(x + 4.5, y + 4.5, w - 9, h - 9);
        const r = Math.min(w * 0.18, (h - 110) * 0.5, 54), cx = x + 14 + r, cy = y + h - 40 - r;
        // the platter
        let ang = this.angles.get(d.name) || 0;
        ang += d.spin * RPM / 60 * 2 * Math.PI * dt;
        this.angles.set(d.name, ang % (2 * Math.PI));
        if (r > 8) {
            g.fillStyle = '#030712'; g.beginPath(); g.arc(cx, cy, r, 0, 2 * Math.PI); g.fill();
            g.strokeStyle = '#374151'; g.beginPath(); for (let k = 2; k < 5; k += 2) { g.moveTo(cx + r * k / 5, cy); g.arc(cx, cy, r * k / 5, 0, 2 * Math.PI); } g.stroke();
            g.fillStyle = d.role === 'live' ? COLORS.accent : '#4b5563'; g.beginPath(); g.arc(cx, cy, r * 0.28, 0, 2 * Math.PI); g.fill();
            g.strokeStyle = COLORS.text; g.lineWidth = 3; g.beginPath(); g.moveTo(cx, cy); g.lineTo(cx + Math.sin(ang) * r * 0.95, cy - Math.cos(ang) * r * 0.95); g.stroke();
            g.lineWidth = 1;
        }
        g.fillStyle = d.role === 'live' ? COLORS.accent : COLORS.dim; g.font = 'bold 12px sans-serif';
        g.fillText(`DECK ${d.name}${d.role ? ' · ' + d.role.toUpperCase() : ''}`, x + 12, y + 22);
        if (!d.entry) { g.fillStyle = COLORS.dim; g.font = '12px sans-serif'; g.fillText('empty', x + 12, y + 42); frame.decks.push({ name: d.name, spin: 0 }); return; }
        g.fillStyle = COLORS.text; g.font = 'bold 14px sans-serif';
        this.fit(g, d.entry.title || `track ${d.entry.track_id}`, x + 12, y + 42, w - 24);
        g.fillStyle = COLORS.dim; g.font = '12px sans-serif';
        this.fit(g, d.entry.artist || '', x + 12, y + 58, w - 24);
        const pitch = (d.rate - 1) * 100;
        const tx = cx + r + 14, tw = x + w - 10 - tx, ty = y + 84;
        g.font = 'bold 22px sans-serif'; g.fillStyle = COLORS.text;
        g.fillText(d.bpm ? d.bpm.toFixed(1) : '--', tx, ty);
        g.font = '10px sans-serif'; g.fillStyle = COLORS.dim; g.fillText('BPM', tx, ty + 12);
        g.font = 'bold 12px sans-serif'; g.fillStyle = Math.abs(pitch) < 0.05 ? COLORS.dim : '#fbbf24';
        g.fillText(`${pitch >= 0 ? '+' : ''}${pitch.toFixed(2)}%`, tx + Math.min(80, tw * 0.5), ty);
        // key and key shift
        g.font = 'bold 13px sans-serif'; g.fillStyle = '#a78bfa';
        const keyText = d.keyShift ? `${d.key || '--'} ${d.keyShift > 0 ? '+' : ''}${d.keyShift} st → ${d.keyNow}` : (d.key || '--');
        g.fillText(keyText, tx, ty + 32);
        const compact = h < 230;     // a 4-deck column: no key lock line
        if (!compact) { g.font = '10px sans-serif'; g.fillStyle = d.keyLock ? '#22c55e' : COLORS.dim; g.fillText(d.keyLock ? 'KEY LOCK' : 'KEY LOCK OFF', tx, ty + 46); }
        const dur = d.grid && d.grid.duration;
        g.fillStyle = COLORS.dim; g.font = '11px sans-serif';
        g.fillText(`${fmtTime(d.heard)} / -${fmtTime(dur ? dur - d.heard : NaN)}`, tx, ty + (compact ? 48 : 62));
        // the next jump
        const nextJump = d.jumps && Number.isFinite(d.heard) ? d.jumps.find(j => j.at > d.heard) : null;
        if (nextJump) { g.fillStyle = COLORS.jump; g.font = 'bold 10px sans-serif'; this.fit(g, `JUMP ${nextJump.bars > 0 ? '+' : ''}${nextJump.bars} bars at ${fmtTime(nextJump.at)}${nextJump.kind ? ' · ' + nextJump.kind : ''}`, tx, ty + (compact ? 63 : 78), tw); }
        // hot cue pads: 8 like a CDJ, lit when set, bright when just passed
        const pads = [], pw = Math.min(30, (w - 24 - 7 * 4) / 8), py = y + h - 30;
        for (let k = 0; k < 8; k++) {
            const c = d.cues && d.cues[k], px = x + 12 + k * (pw + 4);
            g.fillStyle = c ? (CUE_COLORS[c.kind] || COLORS.cue) : '#1f2937';
            g.globalAlpha = c && Number.isFinite(d.heard) && d.heard >= c.at && d.heard - c.at < 2 ? 1 : c ? 0.55 : 1;
            g.fillRect(px, py, pw, 18);
            g.globalAlpha = 1;
            if (c) { g.fillStyle = '#030712'; g.font = 'bold 9px sans-serif'; g.fillText(PAD_WORDS[c.kind] || String(c.id || k + 1).slice(0, 4).toUpperCase(), px + 2, py + 12); pads.push(c.id || c.kind); }
        }
        frame.decks.push({ name: d.name, spin: d.spin, bpm: d.bpm, pitch, keyLock: d.keyLock, key: d.key, keyShift: d.keyShift, keyNow: d.keyNow, keyText, pads, jump: nextJump ? nextJump.bars : null });
    }

    drawLayerDeck(g, x, y, w, h, d, frame) {
        const l = d.layer || {};
        g.strokeStyle = COLORS.layer; g.lineWidth = 1; g.strokeRect(x + 4.5, y + 2.5, w - 9, h - 7);
        g.fillStyle = COLORS.layer; g.font = 'bold 12px sans-serif';
        g.fillText(`DECK ${d.name} · ${(l.role || l.kind || 'layer').toUpperCase()}`, x + 12, y + 20);
        g.fillStyle = COLORS.text; g.font = 'bold 13px sans-serif';
        this.fit(g, l.title || (d.entry && d.entry.title) || `${l.kind || 'layer'} ${l.track_id || ''}`, x + 12, y + 38, w - 24);
        g.fillStyle = COLORS.dim; g.font = '11px sans-serif';
        this.fit(g, l.artist || (d.entry && d.entry.artist) || '', x + 12, y + 53, w - 24);
        const bits = [];
        if (d.bpm) bits.push(`${d.bpm.toFixed(1)} BPM`);
        if (d.keyNow) bits.push(d.keyShift ? `${d.key} ${d.keyShift > 0 ? '+' : ''}${d.keyShift} st → ${d.keyNow}` : d.keyNow);
        if (l.loop && l.loop.bars) bits.push(`${l.loop.on ? 'LOOP' : 'loop'} ${l.loop.bars} bar${l.loop.bars === 1 ? '' : 's'}`);
        if (Number.isFinite(l.gain)) bits.push(`${l.gain > 0 ? (20 * Math.log10(l.gain)).toFixed(1) : '-inf'} dB`);
        g.font = 'bold 11px sans-serif'; g.fillStyle = '#e9d5ff';
        this.fit(g, bits.join('  ·  '), x + 12, y + 72, w - 24);
        if (Number.isFinite(l.phaseErrMs)) {
            g.font = '10px sans-serif'; g.fillStyle = Math.abs(l.phaseErrMs) < 1.5 ? '#22c55e' : '#f59e0b';
            g.fillText(`lock ${l.phaseErrMs >= 0 ? '+' : ''}${l.phaseErrMs.toFixed(1)} ms`, x + 12, y + 88);
        }
        frame.decks.push({ name: d.name, layer: l.id || null, role: l.role || null, loop: l.loop ? l.loop.bars : null, spin: d.spin, bpm: d.bpm });
    }

    fit(g, text, x, y, w) {
        let t = String(text);
        if (g.measureText(t).width > w) { while (t.length > 1 && g.measureText(t + '…').width > w) t = t.slice(0, Math.max(1, Math.floor(t.length * 0.9))); t += '…'; }
        g.fillText(t, x, y);
    }

    drawMixer(g, x, y, w, h, s, chans, frame) {
        g.strokeStyle = COLORS.edge; g.strokeRect(x + 4.5, y + 4.5, w - 9, h - 9);
        g.fillStyle = COLORS.dim; g.font = 'bold 10px sans-serif'; g.fillText('MIXER', x + w / 2 - 16, y + 16);
        const n = Math.max(2, chans.length), masterW = 26, colW = (w - 16 - masterW) / n;
        const knobs = [];
        const colorY = y + 118, beatY = y + 141, masterY = y + 166, fy = y + 198, fh = h - fy - 22;
        chans.forEach((d, i) => {
            const cx0 = x + 8 + i * colW + (i >= n / 2 ? masterW : 0), kx = cx0 + colW / 2, k = d.knobs, r = Math.min(10, colW / 6);
            const eq = [['HI', eqDb(k.high)], ['MID', eqDb(k.mid)], ['LOW', eqDb(k.low)]];
            const rec = { name: d.name, fader: k.fader, low: k.low, mid: k.mid, high: k.high, filter: filterAmount(k), echo: k.echo, knobs: {} };
            eq.forEach(([nm, v], j) => { rec.knobs[nm] = this.knob(g, kx - colW * 0.2, y + 34 + j * 30, r, (v - C.KILL_DB) / (6 - C.KILL_DB), '', `${nm} ${v > 0 ? '+' : ''}${v.toFixed(0)}`, (0 - C.KILL_DB) / (6 - C.KILL_DB), true); });
            const fa = filterAmount(k);
            rec.knobs.FILT = this.knob(g, kx + colW * 0.22, y + 34, r, (fa + 1) / 2, fa === 0 ? 'FILT' : fa > 0 ? 'FILT HP' : 'FILT LP', '', 0.5);
            rec.knobs.ECHO = this.knob(g, kx + colW * 0.22, y + 88, r, C.clamp(k.echo, 0, 1), 'ECHO', '', 0);
            // the two FX units of the channel: colour (pre-fader) and beat (post-fader)
            rec.color = this.fxUnit(g, cx0 + 3, colorY, colW - 6, 20, d.fx.color, 'COLOR', COLORS.color, s);
            rec.beat = this.fxUnit(g, cx0 + 3, beatY, colW - 6, 20, d.fx.beat, 'BEAT', COLORS.beat, s);
            // channel fader and meter
            g.fillStyle = '#030712'; g.fillRect(kx - 3, fy, 6, fh);
            const fv = C.clamp(k.fader, 0, 1);
            g.fillStyle = '#d1d5db'; g.fillRect(kx - 11, fy + (1 - fv) * fh - 4, 22, 8);
            g.fillStyle = COLORS.panel; g.fillRect(kx - 11, fy + (1 - fv) * fh - 0.5, 22, 1);
            rec.faderY = fy + (1 - fv) * fh; rec.kx = kx;
            const lv = this.level('ch' + d.name, d.deck.fader);
            this.meter(g, kx + 15, fy, 4, fh, lv);
            rec.level = lv;
            g.fillStyle = NAMES.indexOf(d.name) >= 2 ? COLORS.layer : COLORS.dim; g.font = 'bold 11px sans-serif'; g.fillText(d.name, kx - 26, fy + 10);
            knobs.push(rec);
        });
        // master: meter and the master beat unit
        const mx = x + 8 + Math.ceil(n / 2) * colW;
        const ml = this.engine.analyser ? this.level('master', this.engine.analyser) : 0;
        this.meter(g, mx + masterW / 2 - 3, fy, 6, fh, ml);
        g.fillStyle = COLORS.dim; g.font = '9px sans-serif'; g.fillText('MST', mx + 4, fy - 3);
        const master = this.fxUnit(g, x + 10, masterY, w - 20, 20, s && s.master, 'MASTER BEAT FX', COLORS.beat, s);
        if (s && s.dropped) { g.fillStyle = COLORS.dim; g.font = '9px sans-serif'; g.fillText(`${s.dropped} dropped`, x + w - 64, masterY + 30); }
        // the balance of channel faders A and B, shown as a crossfader
        const a = chans.find(d => d.name === 'A'), b = chans.find(d => d.name === 'B');
        if (a && b) {
            const fa = a.knobs.fader, fb = b.knobs.fader, bal = fa + fb > 1e-4 ? fb / (fa + fb) : 0.5;
            const cy = h - 8, x1 = x + w * 0.3, x2 = x + w * 0.7;
            g.fillStyle = '#030712'; g.fillRect(x1, cy - 2, x2 - x1, 4);
            g.fillStyle = '#d1d5db'; g.fillRect(x1 + bal * (x2 - x1) - 6, cy - 5, 12, 10);
            frame.balance = bal;
        }
        frame.mixer = knobs; frame.master = ml; frame.masterFx = master;
    }

    // an FX unit: name, beat value and a wet bar; dim when idle. Returns what it drew.
    fxUnit(g, x, y, w, h, S, label, color, s) {
        const live = S && S.type && (S.on || (s && S.tailEnd != null && s.t < S.tailEnd));
        g.fillStyle = live ? '#1e1b2e' : '#0b1120'; g.fillRect(x, y, w, h);
        g.strokeStyle = live ? color : COLORS.edge; g.strokeRect(x + 0.5, y + 0.5, w - 1, h - 1);
        if (!live) { g.fillStyle = '#4b5563'; g.font = '8px sans-serif'; g.fillText(label, x + 3, y + 13); return null; }
        const k = S.knobs || {}, wet = C.clamp(S.wet == null ? 0 : S.wet, 0, 1);
        const val = k.beat != null ? beatFrac(k.beat) : k.step != null ? beatFrac(k.step) : k.cycle != null ? `${k.cycle}b` : k.q != null ? `Q${(+k.q).toFixed(1)}` : k.st != null ? `${k.st > 0 ? '+' : ''}${k.st}st` : '';
        g.fillStyle = color; g.globalAlpha = S.on ? 0.55 : 0.3; g.fillRect(x + 1, y + h - 5, (w - 2) * wet, 4); g.globalAlpha = 1;
        const pct = `${Math.round(wet * 100)}%${S.on ? '' : '~'}`;
        g.fillStyle = COLORS.dim; g.font = '9px sans-serif';
        const pw = g.measureText(pct).width;
        g.fillText(pct, x + w - 3 - pw, y + 12);
        g.fillStyle = COLORS.text; g.font = `bold ${w < 100 ? 9 : 10}px sans-serif`;
        this.fit(g, `${(FX_WORDS[S.type] || S.type).toUpperCase()} ${val}`, x + 3, y + 12, w - 10 - pw);
        return { type: S.type, wet, value: val, on: !!S.on, width: (w - 2) * wet };
    }

    knob(g, x, y, r, v, name, text, zero, left) {
        const a0 = knobAngle(0), a1 = knobAngle(1), a = knobAngle(v), az = knobAngle(zero);
        g.fillStyle = '#030712'; g.beginPath(); g.arc(x, y, r, 0, 2 * Math.PI); g.fill();
        g.strokeStyle = '#374151'; g.lineWidth = 2; g.beginPath(); g.arc(x, y, r + 3, a0, a1); g.stroke();
        g.strokeStyle = COLORS.accent; g.beginPath(); g.arc(x, y, r + 3, Math.min(a, az), Math.max(a, az)); g.stroke();
        g.strokeStyle = COLORS.text; g.beginPath(); g.moveTo(x, y); g.lineTo(x + Math.cos(a) * r, y + Math.sin(a) * r); g.stroke();
        g.lineWidth = 1;
        g.fillStyle = COLORS.dim; g.font = '8px sans-serif';
        if (name) g.fillText(name, x - g.measureText(name).width / 2, y + r + 11);
        if (text) { g.fillStyle = COLORS.text; g.fillText(text, left ? x - r - 5 - g.measureText(text).width : x + r + 4, y + 3); }
        return { x, y, r, v: C.clamp(v, 0, 1), angle: a };
    }

    meter(g, x, y, w, h, v) {
        g.fillStyle = '#030712'; g.fillRect(x, y, w, h);
        const db = 20 * Math.log10(Math.max(v, 1e-5)), f = C.clamp((db + 48) / 48, 0, 1);
        if (!this.grad || this.grad.y !== y || this.grad.h !== h) {
            const grad = g.createLinearGradient(0, y + h, 0, y);
            grad.addColorStop(0, '#22c55e'); grad.addColorStop(0.75, '#eab308'); grad.addColorStop(1, '#ef4444');
            this.grad = { y, h, grad };
        }
        g.fillStyle = this.grad.grad; g.fillRect(x, y + h * (1 - f), w, h * f);
    }

    /** sizes of what the view keeps, for the memory test */
    held() {
        let tiles = 0;
        for (const c of this.waves.cache.values()) if (c.data && c.data.tiles) tiles += c.data.tiles.size;
        return { tracks: this.waves.cache.size, tiles, meters: this.meters.size, hist: this.hist.size, angles: this.angles.size, waiting: this.waves.waiting.size };
    }
}

let instance = null;
root.DJDeckView = {
    readState, describe, beatFrac, camelotAfter, knobAngle,
    /** The view for this engine, drawn into `container` (created once). */
    attach(engine, container, opts) { if (!instance) instance = new DeckView(engine, container, opts); return instance; },
    get instance() { return instance; },
    DeckView,
};
})(typeof window !== 'undefined' ? window : globalThis);
