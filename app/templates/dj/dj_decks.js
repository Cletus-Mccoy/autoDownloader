/* Resident DJ layer decks C and D (owner: B3, the multi-deck builder).
 *
 * Extra decks locked to a host deck, registered with DJEngine.use
 * (dj-perform-contract.md 2.1, 2.5, 2.6, 3 and 5; research 2.2-2.5 and 6.3).
 *
 * - C and D are made only when a plan holds layers (tracks[i].layers or
 *   tracks[i].transition.layers), then kept for the session. engine.decks
 *   becomes [A, B, C, D]; it is never reordered. A plan without layers leaves
 *   the engine exactly as it was: no node, no call on A/B (R1, R2, R5).
 * - Each is an ordinary engine Deck (StretchPlayer + the full channel strip)
 *   into engine.masterIn. C: percussion, tool and carpet loops. D: acapellas,
 *   hooks, beds and noise (research 2.2). The planner keeps to the roles.
 * - A layer locks to its host (cur, or nxt while it is locked) with the same
 *   maths as A/B: C.lockRate(rate, base, err, beatWall, LOCK_DEAD_EXACT) every
 *   LOCK_STEP, base = host.rate * beatLength(layer) / beatLength(host), target =
 *   the layer's beat that matches the host's beat. Positions come from both
 *   stretch decks' own timelines (exact), so the lock holds within a fraction
 *   of a millisecond.
 * - A layer loads a slice, not the whole track: [from - pre-roll, end + 1 bar],
 *   read from a deck that already holds the track (sd.readFrames: the worklet
 *   holds the only copy) or decoded once and cut. A hook (an 8-bar stem) loads
 *   whole, with a made-up grid (beats k * 60 / bpm from file second 0).
 *   Positions on a layer deck are slice seconds; its grid is shifted with them.
 * - It starts muted PREROLL early, locks, then its knobs follow `auto` (or the
 *   defaults: low off and highs first in; highs, then mids, then the fader out).
 *   Loops jump back on the loop's bar line (el.seekAt: one crossfaded frame).
 *   On its last beat it stops; the deck lets go of the audio and its worklet.
 * - A layer that runs past the mix is rehosted from out to inn at handover
 *   (inn is beat-locked to out: the beat offset is a constant, nothing jumps).
 * - Publishes engine.layers: readState(t) (contract 2.6), beatClock(layer, b),
 *   stats() (tests: counts, tick cost, bytes held).
 */
(function (root) {
'use strict';
const C = root.DJCore, E = root.DJEngine;
if (!C || !E || !E.use) return;

const BPB = C.BEATS_PER_BAR || 4;
const PREROLL = 4.0;          // s a layer starts muted before its first beat (contract 2.1)
const PRELOAD_AHEAD = 30;     // s ahead a layer's audio is loaded (contract 5)
const PREFETCH_AHEAD = 100;   // s ahead a layer's source no deck holds is fetched and decoded (v8 STREAM: on a slow link the
                              // download alone took most of PRELOAD_AHEAD, and its decode then landed in the mix)
const LOOKAHEAD = 0.5;        // s: knob points go on the clock this far ahead (as FX_LOOKAHEAD)
const LOOP_AHEAD = 0.5;       // s: a loop's jump goes on the clock this far ahead (more than el.lead)
const STEP_RAMP = 0.003;      // s a knob step takes (as the engine's)
const SEEK_ERR = 0.03;        // s: a muted layer further off than this is seeked, not nudged
const LATE_BEATS = 0.25;      // a layer not started this far past its first beat is given up (never starts late)
const JUMP_BEATS = 0.5;       // a host phase jump bigger than this between ticks is a host jump: the layer's beats follow
const WAIT_EVERY = 0.25;
const START_WAIT = 0.12;      // s: a start without pre-roll goes on the clock at most this far beyond the deck's lead (a tick or two)      // s between checks of layers still waiting
const PRE_FILE = PREROLL * (1 + C.MAX_RATE_DEV) + 0.5;   // file seconds before `from` a slice keeps (the pre-roll at any rate)
const KILL = C.KILL_DB;

/** Defaults per role, research 2.2, 2.3.3 and 6.3 (all E): layers sit lower and get a high-pass. */
const ROLE = {
    tool:        { gain_db: -6,   hp: 300, eq: { low: KILL, mid: -3, high: 0 } },
    perc:        { gain_db: -7.5, hp: 300, eq: { low: KILL, mid: -3, high: 0 } },
    carpet:      { gain_db: -3,   hp: 150, eq: { low: 0, mid: 0, high: 0 } },
    acapella:    { gain_db: 0,    hp: 140, eq: { low: 0, mid: 0, high: 0 } },
    mashup:      { gain_db: -3,   hp: 140, eq: { low: KILL, mid: -3, high: 0 } },
    bed:         { gain_db: -9,   hp: 200, eq: { low: 0, mid: 0, high: -3 } },
    noise:       { gain_db: -9,   hp: 200, eq: { low: 0, mid: 0, high: 0 } },
    double_drop: { gain_db: -3,   hp: 120, eq: { low: KILL, mid: 0, high: 0 } },
    rapid:       { gain_db: -6,   hp: 200, eq: { low: KILL, mid: 0, high: 0 } },
};
const ROLE_ANY = { gain_db: -6, hp: 200, eq: { low: 0, mid: 0, high: 0 } };
const DECK_OF_ROLE = { tool: 'C', perc: 'C', carpet: 'C', double_drop: 'C', rapid: 'C', acapella: 'D', mashup: 'D', bed: 'D', noise: 'D' };

const num = (x, d) => (typeof x === 'number' && Number.isFinite(x) ? x : d);
const isFreq = p => p === 'hp' || p === 'lp';

// ── the plan's layers ──────────────────────────────────────────────────────
/** Every layer of a plan as a spec: key (the layer id, or its place), scope
 * 'track' (host = the deck playing that track) or 'mix' (host = the outgoing
 * deck of that transition, rehosted onto the incoming one at handover). */
function specsOf(plan) {
    const out = new Map(), tr = (plan && plan.tracks) || [];
    tr.forEach((t, i) => {
        if (!t) return;
        (Array.isArray(t.layers) ? t.layers : []).forEach((L, k) => {
            if (!L || typeof L !== 'object') return;
            const key = L.id != null ? String(L.id) : `t${i}.${k}`;
            out.set(key, { key, L, scope: 'track', ti: i, hostTrack: t.track_id });
        });
        const x = t.transition;
        if (x && Array.isArray(x.layers) && tr[i + 1]) x.layers.forEach((L, k) => {
            if (!L || typeof L !== 'object') return;
            const key = L.id != null ? String(L.id) : `x${i}.${k}`;
            out.set(key, { key, L, scope: 'mix', ti: i, outTrack: t.track_id, inTrack: tr[i + 1].track_id });
        });
    });
    return out;
}

/** A hook's made-up grid: beats k * 60 / bpm from file second 0, 4 beats a bar, the first a downbeat. */
function hookGrid(bpm, duration) {
    bpm = num(bpm, 120);
    const step = 60 / bpm, beats = [];
    for (let k = 0; k * step < duration + 8 * step; k++) beats.push(k * step);
    return { bpm, beats, downbeats: beats.filter((_, i) => i % BPB === 0), barSeconds: BPB * step, duration,
             phrases: beats.filter((_, i) => i % (8 * BPB) === 0), replayGain: undefined, onAttack: true, synthetic: true, hook: true };
}

/** A grid moved by `off` seconds (slice coordinates). */
function shiftGrid(g, off, duration) {
    const sh = a => (Array.isArray(a) ? a.map(x => x - off) : a);
    return Object.assign({}, g, { beats: sh(g.beats), downbeats: sh(g.downbeats), phrases: sh(g.phrases), duration, sliceOffset: off });
}

/** Knob curves of a layer in beats from its first beat, { curves: {param: [[beat, value, kind]...]},
 * start: {param: value before its first point}, base }. `len` = beats it lasts. */
function layerCurves(L, len) {
    const r = ROLE[L.role] || ROLE_ANY;
    const eq = Object.assign({}, r.eq, L.eq || {});
    const hp = L.hp === 0 || L.hp === null ? C.HP_OFF : num(L.hp, r.hp);
    const base = { fader: 1, low: num(eq.low, 0), mid: num(eq.mid, 0), high: num(eq.high, 0), hp: Math.max(C.HP_OFF, hp),
                   lp: num(L.lp, C.LP_OFF), echo: 0 };
    const auto = {};
    for (const a of (Array.isArray(L.auto) ? L.auto : [])) {
        if (!Array.isArray(a) || a.length < 3 || C.PARAMS.indexOf(a[1]) < 0 || !Number.isFinite(+a[0]) || !Number.isFinite(+a[2])) continue;
        (auto[a[1]] = auto[a[1]] || []).push([+a[0], +a[2], a[3] || 'lin']);
    }
    // default entry (low off, highs first) and exit (highs, then mids, then the fader): research 2.3.4
    let ein = len >= 64 ? 16 : len >= 32 ? 8 : len >= 16 ? 4 : 0;   // short layers (a kick loop over a cut): on and off on the beat
    const eout = ein;
    const def = {
        fader: ein ? [[0, 0, 'step'], [ein, 1, 'lin']] : [[0, 1, 'step']],
        mid: ein && base.mid > KILL ? [[0, KILL, 'step'], [ein, base.mid, 'lin']] : [],
        low: ein && base.low > KILL ? [[0, KILL, 'step'], [ein, KILL, 'hold'], [ein + Math.max(1, ein / 2), base.low, 'lin']] : [],
        high: [],
    };
    if (eout) {
        const x0 = len - eout;
        if (base.low > KILL) def.low.push([x0, base.low, 'hold'], [x0 + 1, KILL, 'lin']);
        def.high.push([x0, base.high, 'hold'], [x0 + eout / 2, KILL, 'lin']);
        if (base.mid > KILL) def.mid.push([x0 + eout / 2, base.mid, 'hold'], [x0 + 3 * eout / 4, KILL, 'lin']);
        def.fader.push([x0 + 3 * eout / 4, 1, 'hold'], [len, 0, 'lin']);
    } else def.fader.push([len, 0, 'step']);
    // a plan's `auto` owns the whole shape (the knobs it leaves out hold their base value); the defaults only without one
    const own = Object.keys(auto).length > 0;
    const curves = {}, start = {};
    for (const p of C.PARAMS) {
        let pts = auto[p] ? auto[p].sort((a, b) => a[0] - b[0]) : own ? [] : (def[p] || []);
        if (p === 'fader' && own && !auto[p]) auto[p] = pts = [[0, 1, 'step']];
        if (p === 'fader' && auto[p]) {
            // a layer is silent before its first beat and after its last, whatever `auto` says
            if (!pts.length || pts[0][0] > 0) pts.unshift([0, 0, 'step']);
            const last = pts[pts.length - 1];
            if (last[0] < len || last[1] > 0) pts.push([len, 0, 'step']);
        }
        pts = pts.filter(q => q[0] <= len + 1e-6);
        curves[p] = expandEqp(pts, base[p]);
        // the value before the first point: that point's, when it is on beat 0 or a ramp (the deck is muted then anyway)
        start[p] = p === 'fader' ? 0 : (pts.length && (pts[0][0] <= 0 || (pts[0][2] !== 'step' && pts[0][2] !== 'hold')) ? pts[0][1] : base[p]);
    }
    return { curves, start, base };
}

/** Equal-power segments as 8 straight pieces (each scheduled like any ramp). */
function expandEqp(pts, def) {
    const out = [];
    let pb = 0, pv = def;
    for (const [b, v, kind] of pts) {
        if (kind === 'eqp' && out.length && b > pb) {
            for (let k = 1; k < 8; k++) { const f = k / 8; out.push([pb + (b - pb) * f, C.interp(pv, v, f, 'eqp'), 'lin']); }
            out.push([b, v, 'lin']);
        } else out.push([b, v, kind === 'eqp' ? 'lin' : kind]);
        pb = b; pv = v;
    }
    return out;
}

// ── loading a slice ────────────────────────────────────────────────────────
function decode(ctx, url) {
    return fetch(url, { cache: 'no-store' }).then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.arrayBuffer(); })
        .then(data => new Promise((ok, bad) => { try { const p = ctx.decodeAudioData(data, ok, bad); if (p && p.catch) p.catch(bad); } catch (e) { bad(e); } }));
}

/** v8 STREAM2: a layer's slice [a, b) (file samples) of an MP3, decoded with WebCodecs and kept only for the slice
 * (E.mp3Stream): the decode stops once the slice is in, and no decoded copy of the whole track is made (an
 * AudioBuffer of it stays until Firefox's next GC: the tab grew ~195 MB per track). { sliced, chans } or, when
 * the file does not qualify, decodeAudioData's AudioBuffer; null when stopped. */
async function sliceMp3(ctx, data, a, b, stop) {
    let sink = null;
    const r = E.mp3Stream ? await E.mp3Stream(data, ctx.sampleRate, (n, ch) => (sink = sliceSink(n, a, b)), stop).catch(() => null) : null;
    if (sink && sink.complete) return { sliced: true, chans: sink.chans };
    if (sink && (r || stop())) return null;        // stopped (or short): nothing to give
    return new Promise((ok, bad) => { try { const p = ctx.decodeAudioData(data, ok, bad); if (p && p.catch) p.catch(bad); } catch (err) { bad(err); } });
}
function sliceSink(n, a, b) {
    b = Math.min(b, n);
    const chans = [new Float32Array(Math.max(0, b - a)), new Float32Array(Math.max(0, b - a))];
    let at = 0;
    const sink = { chans, complete: b <= a, step: 1 << 15 };
    sink.put = async chs => {
        const m = chs[0].length, lo = Math.max(a, at), hi = Math.min(b, at + m);
        if (hi > lo) for (let c = 0; c < 2; c++) chans[c].set(chs[Math.min(c, chs.length - 1)].subarray(lo - at, hi - at), lo - a);
        at += m;
        if (at >= b) { sink.complete = true; return false; }     // the slice is in: the decode stops here
        return true;
    };
    sink.end = async () => ({ type: 'loaded' });
    return sink;
}

/** Samples [a, b) of a deck's track, read from its worklet a second at a time (short copies on the audio thread). */
async function readRange(el, a, b) {
    const sr = el.sr, token = el.loadToken, n = b - a;
    if (!(n > 0)) return null;
    const chans = [new Float32Array(n), new Float32Array(n)];
    for (let s = a; s < b; s += sr) {
        const k = Math.min(sr, b - s);
        const got = await el.sd.readFrames(s, k);
        if (token !== el.loadToken || !got || !got.length) return null;
        for (let c = 0; c < 2; c++) chans[c].set(got[Math.min(c, got.length - 1)].subarray(0, k), s - a);
    }
    return chans;
}

/** Give a layer deck's StretchPlayer a slice (what StretchPlayer.load does after its decode). */
async function loadSlice(el, chans, sr, anchors) {
    el.pauseNow();
    el.dur = NaN; el.p0 = 0; el.ended = false; el.parts.clear(); el.reading.clear();
    const token = ++el.loadToken, ctx = el.ctx;
    await el.mod;
    if (token !== el.loadToken) return false;
    if (!el.sd) {
        el.sd = new root.DJStretch.StretchDeck(ctx, { channels: 2 });
        el.sd.connect(el.output);
        el.sd.onended = e => { if (el.paused || e.time < el.tStart) return; el.p0 = el.dur; el.t0 = e.time; el.paused = true; el.ended = true; el.emit('ended'); };
    }
    el.dur = chans[0].length / sr; el.sr = sr;
    let done;
    try { done = el.sd.loadChannels(chans); } catch (e) { done = el.sd.loadChannels(chans.map(x => x.slice())); }
    el.sd.setAnchors(anchors && anchors.length ? anchors : null);
    await done;
    return token === el.loadToken;
}

/** A layer deck lets go of everything: the slice in its worklet, then the worklet node itself (R5). */
function releaseDeck(d, t) {
    if (d.started || !d.el.paused) d.stop();
    d.setKnobs({ fader: 0 }, t);
    d.clear();
    if (d.el.sd) { try { d.el.sd.dispose(); } catch (e) { /* gone */ } d.el.sd = null; }
}

/** File second a deck plays at context time `t`, from its stretch deck's own timeline when it has one
 * (exact, scheduled jumps included), else the deck's clock. */
/** Analysis version from which a grid's beats sit on the hits' attacks (= dj_core's ATTACK_GRID_VERSION). */
const ATTACK_V = 4;

/** Where a track's kick sounds against its grid near file second `pos` (s, + = after the beat), for a layer
 * and for its host: `k` = { measured, kicks, whole }.
 * A grid analysed from v4 on has every beat on its hit's attack, as kicktime's template measures it (the
 * analysis and the heard checks use the same measure), fallback grids included: on v7 every 8-beat block of
 * 10 techno tracks sat within 0.1 ms of its kicks, grid errors 1 to 71 ms. So 0, whatever the engine's own
 * detector says: its half rise of a boxed envelope reads those grids -2.8 to +35 ms off, and adding that put a
 * loop 2-8 ms off its host (1914 on 1745: -2.2 ms; 1745 on 1914: +3 to +8 ms). Older grids: the detector's
 * 8-beat blocks, interpolated between their centres (a grid that wanders against its kicks), else its value
 * over the whole track. */
function kickAtPos(k, pos) {
    if (!k || k.measured) return 0;
    const b = k.kicks || [];
    if (b.length) {
        const mid = x => (x.a + x.b) / 2;
        if (pos <= mid(b[0])) return b[0].off;
        for (let i = 1; i < b.length; i++) {
            const m0 = mid(b[i - 1]), m1 = mid(b[i]);
            if (pos <= m1) return b[i - 1].off + (b[i].off - b[i - 1].off) * (pos - m0) / Math.max(1e-6, m1 - m0);
        }
        return b[b.length - 1].off;
    }
    return k.whole || 0;
}

function posOf(d, t) {
    const el = d.el;
    if (el.sd && d.started && !el.paused) { const v = el.sd.sourceTimeAt(t); if (Number.isFinite(v)) return v; }
    return d.pos(t);
}

// ── the plugin's state ─────────────────────────────────────────────────────
class Layers {
    constructor(engine) {
        this.engine = engine;
        this.specs = new Map();       // key -> spec (the plan's layers)
        this.runs = new Map();        // key -> run (a layer being loaded, played or done)
        this.nextWait = 0;
        this.counts = { started: 0, ended: 0, missed: 0, failed: 0, rehosted: 0, faded: 0, hostJumps: 0, loops: 0, seeks: 0 };
        this.tickMs = [];             // plugin tick cost (R3), the last 4000
        this.peakBytes = 0;
        this.anchors = new Map();     // "out>in" track ids -> the incoming deck's beat phase at the mix's beat 0 (after a handover)
        this.measured = new Map();    // track id -> true when its grid is analysed on the attacks (v4+), a promise while it is fetched
    }

    /** Is this track's grid analysed on the kicks' attacks (v4 and later)? Fetched once per track. */
    async gridMeasured(id) {
        if (id == null) return false;
        if (this.measured.has(id)) return this.measured.get(id);
        const e = this.engine;
        const p = Promise.resolve().then(() => e.hooks.loadGrid({ track_id: id })).then(a => !!(a && ((a.version || a.analysis_version || 0) >= ATTACK_V)
            && Array.isArray(a.beats) && a.beats.length >= 2), () => false);
        this.measured.set(id, p);
        const v = await p;
        this.measured.set(id, v);
        return v;
    }
    /** The host's kick against its grid at file second posH (see kickAtPos). */
    hostKick(host, posH) {
        if (!host || (host.grid && host.grid.onAttack)) return 0;
        const id = host.entry && host.entry.track_id, m = this.measured.get(id);
        return kickAtPos({ measured: m === true, kicks: host.kicks, whole: host.kickOffset }, posH);
    }
    /** Slice seconds to add to the layer's grid position `posL` so its kick sounds with the host's at host position posH:
     * the layer's kick offset minus the host's, the host's turned into layer seconds by the rates. */
    corrAt(R, posL, posH) {
        const ratio = R.deck && R.host && R.host.rate > 0 ? (R.deck.rate || 1) / R.host.rate : 1;
        return C.clamp(kickAtPos(R.kick, posL) - this.hostKick(R.host, posH) * ratio, -0.03, 0.03);
    }

    /** Decks C and D, made once (only stretch decks can hold a slice and lock exactly). */
    ensureDecks() {
        const e = this.engine;
        if (!e.decks) return false;
        if (e.decks.length >= 4 || this.pending) return true;
        if (!(e.decks[0].el instanceof E.StretchPlayer) || !root.DJStretch) { this.unsupported = 'layers need stretch decks (AudioWorklet)'; return false; }
        this.pending = ['C', 'D'].map(name => {
            const d = new E.Deck(e.ctx, e.masterIn, name, true);
            if (e.hooks.streamUrl) d.streamUrl = e.hooks.streamUrl;
            d.viewAudio = false;
            d.layer = true;
            d.setKnobs({ fader: 0 }, e.ctx.currentTime);
            return d;
        });
        this.madeAt = performance.now();
        this.attach();
        return true;
    }
    /** C and D join engine.decks once the engine has put its recorder and FX worklets on A and B: it does
     * that asynchronously over engine.decks after unlock(), and a layer deck needs neither (R5). */
    attach() {
        const e = this.engine, a = e.decks[0];
        if (!this.pending) return;
        if (!((a.recorder && a.fxNode) || performance.now() - this.madeAt > 3000)) return;
        for (const d of this.pending) e.decks.push(d);
        this.pending = null;
    }
    deck(name) {
        const e = this.engine;
        return (e.decks && e.decks.find(d => d.name === name)) || (this.pending && this.pending.find(d => d.name === name)) || null;
    }

    setPlan(plan, keepRunning) {
        const specs = specsOf(plan);
        // a layer the new plan keeps (same id, same source) keeps its prefetched audio; a dropped one's download and decode stop
        const same = (x, y) => JSON.stringify([x.L.kind, x.L.source, x.L.loop, x.ti, x.scope]) === JSON.stringify([y.L.kind, y.L.source, y.L.loop, y.ti, y.scope]);
        for (const [key, old] of this.specs || []) {
            const nu = specs.get(key);
            if (nu && !old.run && old.audio !== undefined && same(old, nu)) { nu.audio = old.audio; nu.job = old.job; continue; }
            if (old.job && !(keepRunning && nu && old.run)) { old.job.cancel(); old.job = null; }
        }
        if (specs.size && !this.ensureDecks()) { this.specs = new Map(); return; }
        const t = this.engine.ctx.currentTime;
        for (const [key, R] of [...this.runs]) {
            if (keepRunning && specs.has(key)) { const s = specs.get(key); s.run = R; if (R.spec) R.spec = s; continue; }   // the same id plays on
            if (R.state === 'playing') this.fade(R, t);
            else if (R.state !== 'fading') { this.finish(R, 'dropped'); this.runs.delete(key); }
        }
        this.specs = specs;
        this.nextWait = 0;
    }

    // ── host and phases ──
    /** The host deck of a spec now (null: none yet) and its beat phases [ph0, ph1] on that host. */
    resolve(spec) {
        const e = this.engine, cur = e.cur, nxt = e.nxt, tw = e.tw, L = spec.L;
        if (!cur || !cur.entry) return null;
        if (spec.scope === 'track') {
            let host = null;
            if (cur.entry.track_id === spec.hostTrack && cur.grid) host = cur;
            else if (nxt && nxt.entry && nxt.entry.track_id === spec.hostTrack && nxt.grid && tw) host = nxt;
            if (!host) return null;
            const b = host.grid.beats;
            const ph0 = L.at != null ? Math.round(C.beatPhase(b, +L.at)) : NaN;
            const ph1 = L.until != null ? Math.round(C.beatPhase(b, +L.until)) : NaN;
            if (!Number.isFinite(ph0) || !(ph1 > ph0)) return null;
            return { host, ph0, ph1 };
        }
        // a transition layer that starts after the mix (at_beat past its end, B4): its beats on the incoming deck, which is cur now
        const anchor = this.anchors.get(`${spec.outTrack}>${spec.inTrack}`);
        if (anchor != null && cur.entry.track_id === spec.inTrack && cur.grid && L.at_beat != null) {
            const ph0 = Math.round(anchor + +L.at_beat), ph1 = Math.round(anchor + num(+L.until_beat, NaN));
            return Number.isFinite(ph0) && ph1 > ph0 ? { host: cur, ph0, ph1 } : null;
        }
        if (!tw || cur.entry.track_id !== spec.outTrack || !nxt || !nxt.entry || nxt.entry.track_id !== spec.inTrack || !cur.grid) return null;
        const b = cur.grid.beats, p0 = C.beatPhase(b, tw.posAtBeat(0));
        let ph0, ph1;
        if (L.at_beat != null) { ph0 = Math.round(p0 + +L.at_beat); ph1 = Math.round(p0 + num(+L.until_beat, NaN)); }
        else { ph0 = Math.round(C.beatPhase(b, +L.at)); ph1 = Math.round(C.beatPhase(b, +L.until)); }
        if (!Number.isFinite(ph0) || !(ph1 > ph0)) return null;
        return { host: cur, ph0, ph1, tw };
    }

    /** Wall seconds until the host plays beat phase `ph` (an estimate while the host is not playing yet). */
    untilPhase(host, ph, t) {
        const e = this.engine, pos = C.posAtPhase(host.grid.beats, ph);
        if (host.started && !host.el.paused) return e.deckTimeAt(host, pos) - t;
        const tw = e.tw, cur = e.cur;
        if (tw && host === e.nxt && cur && cur.started) {
            const toMix = (tw.startOut - cur.pos(t)) / Math.max(0.5, cur.rate);
            return toMix + (pos - tw.startIn) / Math.max(0.5, tw.rateIn || 1);
        }
        return Infinity;
    }
    beatWallAt(host, ph) { return C.beatLength(host.grid.beats, C.posAtPhase(host.grid.beats, ph)) / Math.max(0.5, host.rate || 1); }

    // ── runs ──
    deckBusy(name) {
        for (const R of this.runs.values()) if (R.deckName === name && R.state !== 'done') return true;
        return false;
    }

    begin(spec, res) {
        const L = spec.L, name = L.deck === 'C' || L.deck === 'D' ? L.deck : (DECK_OF_ROLE[L.role] || 'C');
        if (this.deckBusy(name)) return null;                 // one layer per deck at a time (the planner books 30 s apart)
        const R = { key: spec.key, spec, L, deckName: name, deck: this.deck(name), host: res.host, ph0: res.ph0, ph1: res.ph1,
                    state: 'loading', seeks: 0, errLog: [], loopK: 1, idx: {}, bytes: 0, phaseErr: null, tw: res.tw || null };
        R.loopBeats = L.loop && num(+L.loop.bars, 0) > 0 ? Math.round(+L.loop.bars * BPB) : 0;
        this.runs.set(spec.key, R);
        spec.run = R;
        const fail = err => { if (err) R.error = String((err && err.message) || err); if (R.state === 'loading') { this.counts.failed++; this.finish(R, 'failed'); } };
        this.load(R).then(ok => { if (R.state !== 'loading') return; if (ok) R.state = 'ready'; else fail(null); }, fail);
        return R;
    }

    /** The layer's audio: { grid, chans, a (first file sample), via }, or null when it is to be read from a deck
     * later (`early`: a prefetch, which leaves a track that a deck holds or is about to hold to readFrames).
     * A source no deck holds is fetched and decoded through the engine's track loader (one decode at a time,
     * after the decks' own tracks, never starting during a mix unless the layer is due within 20 s). */
    async audioFor(spec, res, deadline, early) {
        const e = this.engine, ctx = e.ctx, sr = ctx.sampleRate, L = spec.L, src = L.source || {}, d = this.deck(this.deckOf(L));
        const loader = E.TrackLoader ? E.TrackLoader.for(ctx) : null;
        const get = (url, init, slice) => {
            if (!loader) return decode(ctx, url);
            const job = spec.job = loader.load(url, { prio: L.kind === 'hook' ? 0.5 : 2, deadline, label: `layer ${spec.key}`, init,   // a hook stem is small
                                                      decode: slice ? (data, j) => sliceMp3(ctx, data, slice[0], slice[1], () => j.cancelled) : undefined });
            return job.promise.finally(() => { if (spec.job === job) spec.job = null; });
        };
        if (L.kind === 'hook') {
            const file = src.file || `hooks/${src.track_id}.opus`;
            const url = e.hooks.hookUrl ? e.hooks.hookUrl(file) : `/dj/hooks/${file}`;
            const buf = await get(url);
            const chans = [];
            for (let c = 0; c < 2; c++) chans.push(buf.getChannelData(Math.min(c, buf.numberOfChannels - 1)).slice());
            return { grid: hookGrid(src.bpm, buf.duration), chans, a: 0, via: 'hook' };
        }
        const loopBeats = L.loop && num(+L.loop.bars, 0) > 0 ? Math.round(+L.loop.bars * BPB) : 0;
        const len = loopBeats || (res.ph1 - res.ph0);
        const entry = { track_id: src.track_id, bpm: src.bpm, play_from: src.from };
        const held = x => x && x.entry && x.entry.track_id === src.track_id;
        if (early && (e.decks.slice(0, 2).some(held) || held({ entry: e.queue && e.queue[e.idx + 1] }))) return null;
        const grid = await e.gridFor(entry);
        const from = num(+src.from, 0), phF = C.beatPhase(grid.beats, from);
        const end = C.posAtPhase(grid.beats, Math.round(phF) + len + BPB) + 0.25;
        const a = Math.max(0, Math.floor((from - PRE_FILE) * sr));
        let b = Math.ceil(end * sr);
        const holder = e.decks.slice(0, 2).find(x => held(x) && x.el.sd && Number.isFinite(x.el.dur));
        if (holder) {
            if (early) return null;
            b = Math.min(b, Math.floor(holder.el.dur * sr));
            const chans = await readRange(holder.el, a, b);
            if (chans) return { grid, chans, a, via: 'readFrames' };
        }
        const url = d && d.streamUrl ? d.streamUrl(entry) : e.hooks.streamUrl ? e.hooks.streamUrl(entry) : `/api/stream/${src.track_id}`;
        let buf = await get(url, undefined, [a, b]);
        if (buf && buf.sliced) return { grid, chans: buf.chans, a, via: 'stream' };   // v8 STREAM2: no decoded track at all
        b = Math.min(b, buf.length);
        const chans = [];
        // the slice only, copied out of the decoded buffer (getChannelData would make Firefox build the whole track as JS arrays)
        for (let c = 0; c < 2; c++) chans.push(E.copyOut ? E.copyOut(buf, Math.min(c, buf.numberOfChannels - 1), a, b) : buf.getChannelData(Math.min(c, buf.numberOfChannels - 1)).slice(a, b));
        buf = null;                                       // the whole track goes: only the slice is kept
        return { grid, chans, a, via: 'decode' };
    }
    deckOf(L) { return L.deck === 'C' || L.deck === 'D' ? L.deck : (DECK_OF_ROLE[L.role] || 'C'); }

    /** Fetch and decode a layer's source well before it plays (PREFETCH_AHEAD), so neither the download on a
     * slow link nor the decode lands in the mix it is for. Best effort: load() takes over when it fails. */
    prefetch(spec, res, deadline) {
        if (spec.audio !== undefined) return;
        spec.audio = this.audioFor(spec, res, deadline, true).catch(() => null);
        this.counts.prefetched = (this.counts.prefetched || 0) + 1;
    }

    async load(R) {
        const e = this.engine, ctx = e.ctx, sr = ctx.sampleRate, L = R.L, src = L.source || {}, d = R.deck;
        let got = R.spec.audio ? await R.spec.audio : null;
        if (R.state !== 'loading') return false;
        if (!got) {
            const until = this.untilPhase(R.host, R.ph0, ctx.currentTime);
            got = await this.audioFor(R.spec, R, ctx.currentTime + (Number.isFinite(until) ? until : PRELOAD_AHEAD), false);
        }
        R.spec.audio = null;                              // the slice moves to the deck: no second copy kept here
        const { grid, chans, a } = got;
        R.via = got.via;
        if (R.state !== 'loading') return false;
        const off = a / sr, n = chans[0].length;
        const g = shiftGrid(grid, off, n / sr);
        // the layer's first beat: source.from on its grid (a whole beat when it is within a tenth of one)
        let phL0 = C.beatPhase(g.beats, num(+src.from, 0) - off);
        if (Math.abs(phL0 - Math.round(phL0)) < 0.1) phL0 = Math.round(phL0);
        R.grid = g; R.phL0 = phL0; R.off = off; R.sliceSeconds = n / sr;
        // the layer's kick against its grid (kickAtPos): nothing on a grid analysed on the attacks; else the engine's
        // detector over the beats it plays (a loop: its own bars; a longer layer: 8-beat blocks along the slice)
        const ids = [src.track_id, R.host.entry && R.host.entry.track_id, R.spec && R.spec.inTrack, R.spec && R.spec.outTrack];
        const meas = await Promise.all(ids.map(id => (id != null && L.kind !== 'hook' ? this.gridMeasured(id) : false)));
        if (R.state !== 'loading') return false;
        R.kick = { measured: g.onAttack || meas[0], kicks: [], whole: 0 };
        if (!R.kick.measured && E.kickOffsetOf) {
            try {
                const ab = ctx.createBuffer(1, n, sr); ab.copyToChannel(chans[0], 0);
                if (R.loopBeats) {
                    const lb = []; for (let k = 0; k <= R.loopBeats; k++) lb.push(C.posAtPhase(g.beats, phL0 + k));
                    const v = E.kickOffsetOf(ab, lb, Math.min(6, R.loopBeats));
                    R.kick.whole = v == null ? (E.kickOffset(ab, g) || 0) : v;
                } else {
                    R.kick.kicks = E.kickBlocks ? E.kickBlocks(ab, g) : [];
                    R.kick.whole = E.kickOffset(ab, g) || 0;
                }
            } catch (err) { R.kick = { measured: true, kicks: [], whole: 0 }; }
        }
        R.corr = this.corrAt(R, C.posAtPhase(g.beats, phL0), R.host.grid ? C.posAtPhase(R.host.grid.beats, R.ph0) : 0);   // at the first beat (stats, the start)
        d.stop(); d.clear();
        d.entry = { track_id: src.track_id != null ? src.track_id : null, title: src.title || L.title || null, artist: src.artist || null,
                    layer: R.key, kind: L.kind || null, role: L.role || null };
        d.grid = g;
        d.trim.gain.value = C.trimGain(grid.replayGain) * C.dbToGain(num(+L.gain_db, (ROLE[L.role] || ROLE_ANY).gain_db));
        const anchors = g.onAttack ? g.beats.filter(x => x >= 0 && x <= n / sr) : null;
        R.bytes = n * 2 * 4;
        const ok = await loadSlice(d.el, chans, sr, anchors);
        if (!ok || R.state !== 'loading') { if (d.entry && d.entry.layer === R.key) releaseDeck(d, ctx.currentTime); R.bytes = 0; return false; }
        const { curves, start } = layerCurves(L, R.ph1 - R.ph0);
        R.curves = curves; R.start = start;
        for (const p of C.PARAMS) R.idx[p] = 0;
        this.peakBytes = Math.max(this.peakBytes, this.heldBytes());
        return true;
    }

    /** Layer position (slice s) that matches host beat phase `ph`. */
    target(R, ph) {
        let b = ph - R.ph0;
        if (R.loopBeats && b >= 0) b %= R.loopBeats;
        const posL = C.posAtPhase(R.grid.beats, R.phL0 + b);
        R.corr = this.corrAt(R, posL, C.posAtPhase(R.host.grid.beats, ph));
        return posL + R.corr;
    }
    /** Context time of the layer's beat b (0 = its first), on the host's clock. */
    tAt(R, b) { return this.engine.deckTimeAt(R.host, C.posAtPhase(R.host.grid.beats, R.ph0 + b)); }
    hostPh(R, t) { return C.beatPhase(R.host.grid.beats, posOf(R.host, t)); }
    baseRate(R, posL, posH) { return R.host.rate * C.beatLength(R.grid.beats, posL) / C.beatLength(R.host.grid.beats, posH); }

    start(R, t) {
        const d = R.deck, el = d.el, lead = (el.lead || 0.06) + 0.02;
        const host = R.host;
        let when = t + lead, posH = posOf(host, when), pos = this.target(R, C.beatPhase(host.grid.beats, posH));
        if (pos < 0) {
            // nothing before the slice start to pre-roll on (a hook from its file second 0, a track layer near its file
            // start): the deck starts, sample-exact, at the moment its first sample is due (the stretch deck's start is exact)
            // it goes on the clock only on the last tick before it is due: the host may still change its rate (its glide into
            // the mix tempo), and a start predicted 4 s ahead would be off by that (12 ms at 0.3%)
            const bz = C.beatPhase(R.grid.beats, -R.corr) - R.phL0;
            const tz = this.tAt(R, bz);
            if (tz > t + lead + START_WAIT) return false;
            if (tz >= t + lead) { when = tz; posH = posOf(host, when); pos = 0; }
            else { pos = Math.max(0, pos); R.clamped = true; }
        }
        d.setKnobs(Object.assign({}, R.start, { fader: 0 }), t);
        d.setRate(this.baseRate(R, pos, posH), t);
        el.currentTime = pos;
        // HOOK(B4): the layer's key_shift (keys.py / layers.py) on its own deck, set while it is still silent
        if (root.DJKeys) {
            const K = root.DJKeys, st = K.clampSt((R.L && R.L.key_shift) || 0);
            if (st || K.deckPitch(el)) {
                if (K.setDeckPitch(el, st)) { if (st) this.counts.keyShifted = (this.counts.keyShifted || 0) + 1; }
                else if (st) this.counts.keySkipped = (this.counts.keySkipped || 0) + 1;
            }
        }
        d.started = true; d.lastLock = null;
        R.state = 'playing'; R.lastPh = null; R.t0 = this.tAt(R, 0); R.startedAt = t;
        const entry = d.entry;
        el.play(when).catch(() => { if (d.entry === entry) { this.counts.failed++; this.finish(R, 'failed'); } });
        this.counts.started++;
        this.engine.emit('layer', { track_id: host.entry && host.entry.track_id, value: R.key, position: C.posAtPhase(host.grid.beats, R.ph0) });
        return true;
    }

    lock(R, t) {
        const d = R.deck, host = R.host;
        if (d.el.paused || !host.started) return;
        const posH = posOf(host, t), phH = C.beatPhase(host.grid.beats, posH), posL = posOf(d, t);
        // a host jump (a planned beat jump): the layer goes on where it is, its beats move with the host's
        if (R.lastPh != null) {
            const want = R.lastPh + (t - R.lastT) * host.rate / C.beatLength(host.grid.beats, posH);
            if (Math.abs(phH - want) > JUMP_BEATS) { const dph = phH - want; R.ph0 += dph; R.ph1 += dph; this.counts.hostJumps++; }
        }
        R.lastPh = phH; R.lastT = t;
        let err = posL - this.target(R, phH);
        if (R.loopBeats) {
            const span = C.posAtPhase(R.grid.beats, R.phL0 + R.loopBeats) - C.posAtPhase(R.grid.beats, R.phL0);
            if (err > span / 2) err -= span; else if (err < -span / 2) err += span;
        }
        R.phaseErr = -err / Math.max(0.5, d.rate);    // as the engine's lastPhaseError: + = the layer sounds late
        if (Math.abs(err) > SEEK_ERR && d.params.fader.value < 1e-3 && R.seeks < 3 && t < R.t0 - 0.3) {
            const w = t + (d.el.lead || 0.06), to = this.target(R, this.hostPh(R, w));
            if (to >= 0 && t >= d.el.tStart) {                // (before its first sample is due, a waiting start is already exact)
                R.seeks++; this.counts.seeks++;
                d.el.currentTime = to;
                d.lastLock = null;
                return;
            }
        }
        if (t < d.el.tStart) return;                          // not sounding yet: nothing to lock
        if (d.lastLock == null || t - d.lastLock >= C.LOCK_STEP - 1e-3) {
            d.lastLock = t;
            const beatWall = C.beatLength(R.grid.beats, posL) / Math.max(0.5, d.rate);
            d.setRate(C.lockRate(d.rate, this.baseRate(R, posL, posH), err, beatWall, C.LOCK_DEAD_EXACT), t);
            if (R.errLog.length < 4000) R.errLog.push([t, err]);
        }
    }

    /** Knob points whose time comes within LOOKAHEAD: a ramp once its start is that close, a step once its end is. */
    automate(R, t) {
        const d = R.deck, horizon = t + LOOKAHEAD;
        for (const p of C.PARAMS) {
            const pts = R.curves[p], ap = d.params[p];
            let i = R.idx[p];
            while (i < pts.length) {
                const [b, v, kind] = pts[i];
                const step = kind === 'step' || kind === 'hold' || i === 0;
                const T = this.tAt(R, b);
                if (!(step ? T - STEP_RAMP <= horizon : this.tAt(R, pts[i - 1][0]) <= horizon)) break;
                const prev = i === 0 ? R.start[p] : pts[i - 1][1];
                const fq = isFreq(p), val = fq ? Math.max(1, v) : v;
                if (step) {
                    if (Math.abs(v - prev) < 1e-9) ap.setValueAtTime(val, Math.max(T, t));
                    else {
                        // down ends on the beat, up starts on it (as the engine's steps)
                        const down = !fq && v < prev, t0 = down ? T - STEP_RAMP : T, t1 = down ? T : T + STEP_RAMP;
                        if (t0 > t) ap.setValueAtTime(fq ? Math.max(1, prev) : prev, t0);
                        if (fq) ap.exponentialRampToValueAtTime(val, Math.max(t1, t + STEP_RAMP));
                        else ap.linearRampToValueAtTime(val, Math.max(t1, t + STEP_RAMP));
                    }
                } else if (fq) ap.exponentialRampToValueAtTime(val, T);
                else if (kind === 'exp' && v > 0 && prev > 0) ap.exponentialRampToValueAtTime(val, T);
                else ap.linearRampToValueAtTime(val, T);
                i++;
            }
            R.idx[p] = i;
        }
        d.compensateEq(t);            // the low cut's delay, as on A/B (EQ_LOW_LEAD)
    }

    /** The next jump back to the loop start, on the loop's bar line. */
    loop(R, t) {
        if (!R.loopBeats) return;
        const b = R.loopK * R.loopBeats;
        if (R.ph0 + b >= R.ph1 - 1e-6) return;
        const T = this.tAt(R, b), el = R.deck.el, lead = (el.lead || 0.06) + 0.005;
        if (T - t > LOOP_AHEAD) return;
        if (T - t >= lead) { const pL = C.posAtPhase(R.grid.beats, R.phL0); el.seekAt(T, pL + this.corrAt(R, pL, C.posAtPhase(R.host.grid.beats, R.ph0 + b))); }
        else { const w = t + lead; el.seekAt(w, this.target(R, this.hostPh(R, w))); }   // late (a stalled tick): in phase, a little after the line
        R.loopK++; this.counts.loops++;
    }

    /** Fade a playing layer out by its host's next downbeat (a re-plan or a skip dropped it). */
    fade(R, t) {
        const host = R.host, d = R.deck;
        if (!host || !host.grid || !host.started) { this.finish(R, 'faded'); return; }
        const db = host.grid.downbeats, k = Math.ceil(C.beatPhase(db, posOf(host, t + 0.15)) - 1e-6);
        const tEnd = Math.max(t + 0.05, this.engine.deckTimeAt(host, C.posAtPhase(db, k)));
        const fp = d.params.fader;
        if (fp.cancelAndHoldAtTime) fp.cancelAndHoldAtTime(t); else { fp.cancelScheduledValues(t); fp.setValueAtTime(fp.value, t); }
        fp.linearRampToValueAtTime(0, tEnd);
        if (R.curves) for (const q of C.PARAMS) R.idx[q] = R.curves[q].length;    // no more of the plan's knob moves
        R.ph1 = Math.min(R.ph1, C.beatPhase(host.grid.beats, C.posAtPhase(db, k)));
        R.tEnd = tEnd;
        R.state = 'fading'; this.counts.faded++;
    }

    finish(R, why) {
        if (R.state === 'done') return;
        const prev = R.state, d = R.deck, t = this.engine.ctx ? this.engine.ctx.currentTime : 0;
        R.state = 'done'; R.why = why; R.endedAt = t;
        if (prev === 'playing' || prev === 'fading') this.counts.ended++;
        if (why === 'missed') this.counts.missed++;
        if (d && ((d.entry && d.entry.layer === R.key) || prev === 'loading')) releaseDeck(d, t);
        R.bytes = 0;
    }

    heldBytes() { let n = 0; for (const R of this.runs.values()) if (R.state !== 'done') n += R.bytes || 0; return n; }

    // ── the tick ──
    tick(t) {
        const w0 = performance.now(), e = this.engine;
        if (this.pending) this.attach();
        // layers still waiting: resolve, preload 30 s ahead, give up when too late
        if (t >= this.nextWait) {
            this.nextWait = t + WAIT_EVERY;
            for (const spec of this.specs.values()) {
                if (spec.run) continue;                            // begun or done: a re-plan with a new id is a new layer
                const res = this.resolve(spec);
                if (!res) continue;
                const until = this.untilPhase(res.host, res.ph0, t);
                if (until < -LATE_BEATS * this.beatWallAt(res.host, res.ph0) || this.untilPhase(res.host, res.ph1, t) < 0) {
                    spec.run = { state: 'done', key: spec.key, why: 'missed' }; this.counts.missed++; continue;
                }
                if (until <= PRELOAD_AHEAD) this.begin(spec, res);
                else if (until <= PREFETCH_AHEAD) this.prefetch(spec, res, t + until);
            }
        }
        for (const [key, R] of this.runs) {
            if (R.state === 'done') { if (!this.specs.has(key)) this.runs.delete(key); continue; }
            const host = R.host;
            if (R.state === 'loading' || R.state === 'ready') {
                // a mix layer follows its window while it waits (a moved mix moves it)
                if (R.spec.scope === 'mix' && R.tw && e.tw && e.tw !== R.tw) {
                    const res = this.resolve(R.spec);
                    if (res && res.host === host) { R.ph0 = res.ph0; R.ph1 = res.ph1; R.tw = res.tw; }
                }
                const until = this.untilPhase(host, R.ph0, t);
                if (until < -LATE_BEATS * this.beatWallAt(host, R.ph0)) { this.finish(R, 'missed'); continue; }
                if (R.state === 'ready' && host.started && !host.el.paused && (host === e.cur || host === e.nxt) && until <= PREROLL) this.start(R, t);
                continue;
            }
            if (R.state === 'playing' && (!host.started || host.el.paused)) { this.fade(R, t); continue; }   // the host stopped or ended
            this.lock(R, t);
            if (R.state === 'playing') {
                this.automate(R, t);
                this.loop(R, t);
                R.tEnd = this.tAt(R, R.ph1 - R.ph0);
                if (t > R.tEnd + 0.03) this.finish(R, 'ended');
            } else if (t > R.tEnd + 0.03) this.finish(R, 'faded');
        }
        this.tickMs.push(performance.now() - w0); if (this.tickMs.length > 4000) this.tickMs.shift();
    }

    /** Layers on `out` move to `inn` before the swap: inn's beats are out's plus a constant (the phase map). */
    handover(t, out, inn, tw) {
        if (!inn || !inn.grid || !out.grid) return;
        const seg = C.isSegueLike(tw.technique);
        const delta = C.beatPhase(inn.grid.beats, tw.targetIn(tw.endOut)) - C.beatPhase(out.grid.beats, tw.endOut);
        if (!seg && out.entry && inn.entry) this.anchors.set(`${out.entry.track_id}>${inn.entry.track_id}`, C.beatPhase(inn.grid.beats, tw.targetIn(tw.posAtBeat(0))));
        for (const R of this.runs.values()) {
            if (R.state === 'done' || R.host !== out) continue;
            if (seg) { if (R.state === 'playing') this.fade(R, t); else if (R.state !== 'fading') this.finish(R, 'segue'); continue; }   // no shared beat to carry it
            R.host = inn; R.ph0 += delta; R.ph1 += delta; R.lastPh = null; R.tw = null;
            this.counts.rehosted++;
        }
    }

    skip() {
        // the playing track jumps on its next bar line: its own layers fade on it; the mix's layers stay with the mix
        const t = this.engine.ctx.currentTime;
        for (const R of this.runs.values()) {
            if (!R.spec || R.spec.scope !== 'track' || R.host !== this.engine.cur) continue;
            if (R.state === 'playing') this.fade(R, t); else if (R.state === 'loading' || R.state === 'ready') this.finish(R, 'skipped');
        }
    }

    stopAll() {
        for (const R of this.runs.values()) this.finish(R, 'stopped');
        for (const spec of this.specs.values()) if (spec.job) { spec.job.cancel(); spec.job = null; }
        this.runs.clear(); this.specs = new Map();
    }

    // ── what others read ──
    find(layer) {
        if (layer == null) return null;
        if (typeof layer === 'object' && layer.key != null && this.runs.get(layer.key) === layer) return layer;
        const key = typeof layer === 'object' ? (layer.id != null ? String(layer.id) : null) : String(layer);
        if (key != null && this.runs.has(key)) return this.runs.get(key);
        for (const R of this.runs.values()) if (R.L === layer) return R;
        return null;
    }

    /** The layer's clock for its effects (B1): beatClock(layer, b) = context time of its beat b (0 = its first
     * beat); beatClock(layer) = { beatTime(b), beatSec(b), rate(), deck }. beatSec is the layer's own grid beat
     * over its deck's current rate (as dj_fx's track clocks, 752e25a: not a difference of two heard times);
     * rate() is the layer deck's playback rate now. null while the layer has no host. */
    beatClock(layer, b) {
        const R = this.find(layer);
        if (!R || !R.host || !R.host.grid || R.state === 'done' || R.ph0 == null) return null;
        const own = x => {
            if (!R.grid || !(R.deck && R.deck.rate > 0)) return NaN;
            let k = x; if (R.loopBeats && k >= 0) k %= R.loopBeats;
            const p0 = C.posAtPhase(R.grid.beats, R.phL0 + k), p1 = C.posAtPhase(R.grid.beats, R.phL0 + k + 1);
            return (p1 - p0) / R.deck.rate;
        };
        const clock = {
            deck: R.deck,
            rate: () => (R.deck && R.deck.rate > 0 ? R.deck.rate : NaN),
            beatTime: x => this.tAt(R, x),
            beatSec: x => { const v = own(x); return Number.isFinite(v) && v > 0 ? v : this.beatWallAt(R.host, R.ph0 + x); },
        };
        return b == null ? clock : clock.beatTime(b);
    }

    readState(t) {
        const out = [];
        for (const R of this.runs.values()) {
            if (R.state === 'done' || !R.deck) continue;
            const L = R.L, src = L.source || {}, d = R.deck, hb = R.host && R.host.grid ? R.host.grid.beats : null;
            out.push({
                deck: R.deckName, id: R.key, kind: L.kind || null, role: L.role || null, track_id: src.track_id != null ? src.track_id : null,
                title: src.title || L.title || null, artist: src.artist || null,
                playing: R.state === 'playing' || R.state === 'fading', state: R.state,
                phaseErrMs: R.phaseErr == null ? null : R.phaseErr * 1000,
                loop: R.loopBeats ? { on: R.state === 'playing', bars: R.loopBeats / BPB } : null,
                at: hb ? C.posAtPhase(hb, R.ph0) : null, until: hb ? C.posAtPhase(hb, R.ph1) : null,
                host: R.host ? R.host.name : null,
                gain: d.params.fader.value * d.trim.gain.value,
            });
        }
        return out;
    }

    stats() {
        const s = this.tickMs.slice().sort((a, b) => a - b);
        const q = f => (s.length ? s[Math.min(s.length - 1, Math.floor(f * s.length))] : null);
        return { counts: Object.assign({}, this.counts), tickMedianMs: q(0.5), tickP99Ms: q(0.99), heldBytes: this.heldBytes(), peakBytes: this.peakBytes,
                 decks: this.engine.decks ? this.engine.decks.length : 0, unsupported: this.unsupported || null };
    }
}

const layersOf = engine => (engine.layers instanceof Layers ? engine.layers : null);
const ensure = engine => layersOf(engine) || (engine.layers = new Layers(engine));

E.use({
    name: 'decks',
    // start(): only a plan with layers makes C/D; plan() (a nudge): the same id plays on, the rest fades on the next downbeat
    start(engine, plan) { const L = specsOf(plan).size ? ensure(engine) : layersOf(engine); if (L) L.setPlan(plan, false); },
    plan(engine, plan) { const L = specsOf(plan).size ? ensure(engine) : layersOf(engine); if (L) L.setPlan(plan, true); },
    tick(engine, t) { const L = layersOf(engine); if (L && (L.specs.size || L.runs.size)) L.tick(t); },
    handover(engine, t, out, inn, tw) { const L = layersOf(engine); if (L && (L.runs.size || L.specs.size)) L.handover(t, out, inn, tw); },
    skip(engine) { const L = layersOf(engine); if (L && L.runs.size) L.skip(); },
    stop(engine) { const L = layersOf(engine); if (L) L.stopAll(); },
    state(engine, s) { const L = layersOf(engine); if (L && L.runs.size) s.layers = L.readState(engine.ctx.currentTime); },
});

root.DJDecks = { Layers, specsOf, hookGrid, layerCurves, shiftGrid, posOf, ROLE, DECK_OF_ROLE, PREROLL, PRELOAD_AHEAD, PREFETCH_AHEAD, sliceMp3 };
})(typeof window !== 'undefined' ? window : globalThis);
