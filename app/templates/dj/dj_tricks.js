/* Resident DJ performance tricks: scratches, loop rolls, vocal chops and
 * acapella layers, rendered ahead into a buffer and played on exact context
 * times. Self-contained (no outside names); works on an AudioContext and an
 * OfflineAudioContext. Served as /dj/assets/dj_tricks.js; documented in
 * dj_tricks.md next to it.
 *
 * Every trick is pure maths on a source (an AudioBuffer, or
 * {channels: [Float32Array...], sampleRate}, or a part of a track:
 * {channels, sampleRate, from} where from is the file sample of channels[0][0];
 * the stretch decks keep only parts) and the beat length at the set
 * tempo: render* gives the trick's audio, plan* its timing; play() puts that
 * audio on the context clock, its first sample on the sample nearest `when`.
 * Grid times inside a trick are placed on the sample nearest their exact
 * context time (counted from the context's sample 0, not from the buffer's
 * start), so a trick and a deck scheduled on the same times line up to the
 * sample. Source positions are read with a cubic (fast: a windowed sinc)
 * interpolator, so any sample rate and any record speed work. */
(function (root) {
'use strict';

const SCRATCH_LOW_HZ = 200, SCRATCH_LOW_DB = -26;     // = DJCore.SCRATCH_LOW_HZ / SCRATCH_LOW_DB (the scratch voice's lows killed)
const BPB = 4;                 // beats per bar
const GATE_RAMP = 0.0015;      // seconds a crossfader cut takes (no click)
const EDGE = 0.002;            // seconds a slice fades out at its end (no click)
const EDGE_IN = 0.001;         // ... and in at its start: short, so a kick's attack stays on its sample
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// ── reading a source ─────────────────────────────────────────────────────
/** {channels, sampleRate, off, length} of an AudioBuffer or a plain object.
 * off: the file sample of channels[c][0] (0 for a whole track); length: the
 * file sample just after the last one held. Reads index channels at
 * (file sample - off); outside the part they give 0. */
function source(src) {
    if (!src) throw new Error('DJTricks: no source');
    if (src.channels) {
        const off = Math.max(0, Math.round(src.from || 0));
        return { channels: src.channels, sampleRate: src.sampleRate, off, length: off + src.channels[0].length };
    }
    const channels = [];
    for (let c = 0; c < src.numberOfChannels; c++) channels.push(src.getChannelData(c));
    return { channels, sampleRate: src.sampleRate, off: 0, length: src.length };
}

/** One sample of `x` at fractional index `pos` heard at speed `rate` (sign
 * ignored): cubic Hermite up to 1.05x, faster a windowed sinc with its cutoff
 * lowered by the speed (a fast scratch does not alias). 0 outside the data. */
function readAt(x, pos, rate) {
    const n = x.length, i = Math.floor(pos), f = pos - i;
    const at = k => (k >= 0 && k < n ? x[k] : 0);
    const s = Math.abs(rate || 1);
    if (s <= 1.05) {
        if (f === 0) return at(i);
        const xm = at(i - 1), x0 = at(i), x1 = at(i + 1), x2 = at(i + 2);
        const c1 = 0.5 * (x1 - xm), c2 = xm - 2.5 * x0 + 2 * x1 - 0.5 * x2, c3 = 0.5 * (x2 - xm) + 1.5 * (x0 - x1);
        return ((c3 * f + c2) * f + c1) * f + x0;
    }
    const h = Math.min(24, Math.ceil(3 * s)), w = 1 / s;
    let acc = 0, norm = 0;
    for (let k = 1 - h; k <= h; k++) {
        const d = k - f, a = Math.PI * d * w;
        const g = (a === 0 ? 1 : Math.sin(a) / a) * (0.5 + 0.5 * Math.cos(Math.PI * d / (h + 1)));
        acc += g * at(i + k); norm += g;
    }
    return acc / norm;
}

/** Output sample index (from the context's sample 0) of context time t. */
const sampleOf = (t, sr) => Math.round(t * sr);

// ── scratch: the record ──────────────────────────────────────────────────
// The record is driven by a POSITION curve (what a hand does), the speed is
// its slope, so pitch follows speed like vinyl and reverse is free. The curve
// is rendered ahead into a buffer: the same result as a turntable worklet
// fed the curve, but exact on an OfflineAudioContext too and nothing to keep
// in sync. Numbers from Hansen & Bresin's measurements of a scratch DJ (KTH):
// ~90 degrees (0.45 s of audio) a stroke, the fader clicked more than 5
// times a second and open at most 0.5 s, most turns hidden by the fader.
const MOTOR_RAMP = 0.03;          // a released record reaches motor speed in this long
const FADER = {
    clickSec: 0.028,              // a flare click (shut) lasts this long (20-35 ms measured)
    tapSec: 0.045,                // a transformer tap is open this long (25-50 ms)
    crabTapSec: 0.016,            // a crab finger tap (12-20 ms) ...
    crabGapSec: 0.03,             // ... every 30 ms (25-35 ms)
    chirpSilentSec: 0.1,          // a chirp's fader is shut ~0.1 s around the turn (Hansen 2002)
    splitSec: 0.022,              // the cut a pro puts into an opening longer than maxOpen, closed up to a turn
};
const SCRIBBLE_TURNS = 20;        // a scribble turns ~20 times a second (Hansen & Bresin 2004)
const SCRIBBLE_AMP = 0.022;       // ... around a point, +-15-30 ms of audio (research 4.2)
const HYDRO = { hz: 30, depth: 0.25 };   // hydroplane: ~30 slowdowns a second, the rate dipping 15-30% (Hansen 2002)
/** Fractions of a stroke of `dur` s where the fader is open, from times in seconds. */
const secs = (dur, list) => list.map(([a, b]) => [clamp(a / dur, 0, 1), clamp(b / dur, 0, 1)]).filter(([a, b]) => b > a);
const transformerTaps = n => dur => secs(dur, Array.from({ length: n }, (_, i) => [i * dur / n, i * dur / n + Math.min(FADER.tapSec, 0.5 * dur / n)]));
const flareClicks = n => dur => {
    const open = [], c = Math.min(FADER.clickSec, 0.4 * dur / (n + 1));
    let a = 0;
    for (let i = 1; i <= n; i++) { const m = i * dur / (n + 1); open.push([a, m - c / 2]); a = m + c / 2; }
    open.push([a, dur]);
    return secs(dur, open);
};
const crabBursts = (bursts, taps = 4) => dur => {
    const out = [];
    for (let b = 0; b < bursts; b++) {
        const t0 = b * dur / bursts;
        for (let i = 0; i < taps; i++) out.push([t0 + i * FADER.crabGapSec, t0 + i * FADER.crabGapSec + FADER.crabTapSec]);
    }
    return secs(dur, out);
};
// chirp: the fader closes soon after the push starts and lets in only the end of the pull: ~0.1 s shut around the turn
const chirpGate = side => dur => {
    const s = Math.min(FADER.chirpSilentSec / 2, 0.6 * dur);
    return side === 'push' ? secs(dur, [[0, dur - s]]) : secs(dur, [[s, dur]]);
};
/** Scribble: a push to the middle of the sample, then a tensed-arm oscillation
 * of +-SCRIBBLE_AMP s of audio at ~SCRIBBLE_TURNS turns a second, then home.
 * A cycle of 4 16ths; its turns are marked osc (a tremolo, not a hand turn). */
function scribbleCycle(u, reach) {
    const amp = clamp(SCRIBBLE_AMP / reach, 0.03, 0.3), mid = 0.45, oscLen = 3;
    const m = Math.max(4, 2 * Math.round(oscLen * u * SCRIBBLE_TURNS / 2));
    const cyc = [[mid, 0.5, 1]];
    for (let i = 0; i < m; i++) cyc.push([i === m - 1 ? mid : (i % 2 ? mid - amp : mid + amp), oscLen / m, 1, 'hand', { osc: true }]);
    cyc.push([0, 0.5, 1]);
    return cyc;
}
// A pattern is a cycle of strokes [to, length, fader, shape, extra], or a
// function (16th seconds, reach seconds) -> such a cycle:
//  to      where the stroke ends, a fraction of the reach (0 = the cue)
//  length  16th notes, or {sec: s} (a fixed hand time, e.g. a stab), or
//          {fill: n} (until the cycle is n 16ths long: back on the grid)
//  fader   1 open, 0 shut, a list of [from, to] fractions of the stroke where
//          it is open, or a function (stroke seconds) -> such a list
//  shape   'hand' (default: speed rises and falls, zero at the turns) or
//          'release' (let go: up to motor speed in 30 ms, then 1.0x)
//  extra   {osc: true} a scribble's tremolo stroke; {mod: {hz, depth}} the
//          hand's speed dips `depth` `hz` times a second (hydroplane)
// Every cycle ends back on the cue.
const PATTERNS = {
    // push 1/8, pull 1/8, fader open: both directions heard, 2 sounds a beat ("wika-wika")
    baby: [[1, 2, 1], [0, 2, 1]],
    // the push heard, the pull silent: 1 sound a beat
    forward: [[1, 2, 1], [0, 2, 0]],
    // the pull heard (the word reversed), the push silent
    backward: [[1, 2, 0], [0, 2, 1]],
    // let the word play at motor speed for an 1/8, pull back fast and silent (the fader shut 4 ms before the hand catches it)
    release: [[1, 2, dur => secs(dur, [[0, dur - 0.004]]), 'release'], [0, 2, 0]],
    // a fast baby on 16ths over 0.6 of the reach; the fader shut ~0.1 s around each turn at the far end
    chirp: [[0.6, 1, chirpGate('push')], [0, 1, chirpGate('pull')]],
    // slow drag, a beat each way, the fader tapped open on every 16th
    transformer: [[1, 4, transformerTaps(4)], [0, 4, transformerTaps(4)]],
    // the same on 32nds over 8th strokes: the fast transform
    transform: [[1, 2, transformerTaps(4)], [0, 2, transformerTaps(4)]],
    // push 1/8, the pull torn in two: half back, a short hold, the rest
    tear: [[1, 2, 1], [0.5, 0.85, 1], [0.5, 0.3, 1], [0, 0.85, 1]],
    // a very fast push over half the reach (75 ms, 3-5x), only it heard, then silent
    stab: [[0.5, { sec: 0.075 }, 1], [0, { fill: 4 }, 0]],
    // drag: a quick silent push, then a slow audible pull (the backward twin of the stab: a growl)
    drag: [[1, 1, 0], [0, 3, 1]],
    // one-click flare: the fader starts open and clicks shut once a stroke
    flare1: [[1, 2, flareClicks(1)], [0, 2, flareClicks(1)]],
    // two-click flare: a beat each way, two clicks a stroke (3 sounds a stroke)
    flare: [[1, 4, flareClicks(2)], [0, 4, flareClicks(2)]],
    flare2: [[1, 4, flareClicks(2)], [0, 4, flareClicks(2)]],
    // three-click flare: 4 sounds a stroke
    flare3: [[1, 4, flareClicks(3)], [0, 4, flareClicks(3)]],
    // 2-click orbit: the flare on both 8th strokes, 6 sounds a cycle
    orbit: [[1, 2, flareClicks(2)], [0, 2, flareClicks(2)]],
    // crab: a beat-long push, a burst of four finger taps on each 8th; silent return
    crab: [[1, 4, crabBursts(2)], [0, 4, 0]],
    // twiddle: as the crab with two fingers
    twiddle: [[1, 4, crabBursts(2, 2)], [0, 4, 0]],
    // scribble: ~20 turns a second around the middle of the word
    scribble: scribbleCycle,
    // hydroplane: a slow push and pull, a finger bouncing on the record: the speed dips 30 times a second
    hydroplane: [[1, 4, 1, 'hand', { mod: HYDRO }], [0, 4, 1, 'hand', { mod: HYDRO }]],
    // twin peaks (Hansen & Bresin 2004, a third of the measured performance): long push with a click,
    // a slightly shorter pull, a shorter push with a 2-click flare, the pull home with a click (~8 attacks)
    twinpeaks: [[1, 2, flareClicks(1)], [0.08, 2, 1], [0.6, 2, flareClicks(2)], [0, 2, flareClicks(1)]],
};
const PATTERN_NAMES = Object.keys(PATTERNS);
const REACH_DEFAULT = 0.35;       // audio seconds of a full push when the sample's length is not known
const MAX_RATE = 5;               // no stroke spins the record faster than this
const TABLE_STEP = 1 / 20000;     // seconds between the points of a computed stroke's position table

/** A stroke whose speed is a function: rateOf(x) (x seconds into it) shapes
 * it. scale null: the stroke is stretched to end on st.to; a number: the
 * speed is rateOf x scale and st.to is where it ends. The position comes from
 * a table integrated with Simpson's rule (error far under a microsecond). */
function fnStroke(st, rateOf, scale) {
    const n = Math.max(2, Math.ceil(st.dur / TABLE_STEP)), h = st.dur / n, tab = new Float64Array(n + 1);
    let prev = rateOf(0);
    for (let i = 1; i <= n; i++) {
        const mid = rateOf((i - 0.5) * h), cur = rateOf(i * h);
        tab[i] = tab[i - 1] + h * (prev + 4 * mid + cur) / 6;
        prev = cur;
    }
    const s = scale == null ? (st.to - st.from) / (tab[n] || 1) : scale;
    if (scale != null) st.to = st.from + s * tab[n];
    st.shape = 'fn'; st.rateOf = rateOf; st.scale = s; st.tab = tab; st.h = h;
    return st;
}
/** The hydroplane's hand: a half-sine speed profile with `hz` dips of `depth`. */
const modRate = (dur, mod) => x => Math.sin(Math.PI * clamp(x / dur, 0, 1)) * (1 - mod.depth * (1 - Math.cos(2 * Math.PI * mod.hz * x)) / 2);

/** A tiny seeded random stream (the same plan always sounds the same). */
function rng(seed) {
    let st = (Math.round(Number(seed) || 1) * 2654435761) >>> 0 || 1;
    return () => { st = (Math.imul(st, 1664525) + 1013904223) >>> 0; return st / 4294967296; };
}
const peakOf = st => (st.shape === 'hand' ? Math.PI / 2 * Math.abs(st.to - st.from) / st.dur : 0);

/** The hand of a human (research 4.1, Hansen & Bresin 2004), on the record
 * only: the fader keeps its rhythm on the grid. Per cycle the reach varies
 * +-10%; a push-pull turn comes 4-8% of the pair late (+-4 ms), so the pull
 * is shorter in time and faster; a pull that goes home goes 10-30% further
 * back, behind the cue (outside the sound), and the next push starts that
 * much earlier, so the record crosses the cue (the sample's attack) on the
 * grid all the same. No stroke goes over MAX_RATE (a change that would is
 * dropped). Changes strokes in place. */
function humanize(strokes, rnd) {
    const ok = sts => sts.every(st => peakOf(st) <= MAX_RATE && st.dur > 0.004);
    const factor = new Map();
    for (let i = 0; i < strokes.length; i++) {
        const st = strokes[i], prev = strokes[i - 1];
        if (!factor.has(st.cyc)) factor.set(st.cyc, 1 + 0.1 * (2 * rnd() - 1));
        const f = factor.get(st.cyc), from = i ? prev.to : 0;
        if (st.shape === 'release') { const len = st.to - st.from; st.from = from; st.to = from + len; continue; }
        st.from = from;
        if (st.to !== 0 && i < strokes.length - 1) { const to0 = st.to; st.to *= f; if (!ok([st])) st.to = to0; }
    }
    // late turns: push longer, pull shorter (faster)
    for (let i = 0; i + 1 < strokes.length; i++) {
        const a = strokes[i], b = strokes[i + 1];
        if (a.shape !== 'hand' || b.shape !== 'hand' || a.osc || b.osc || a.cyc !== b.cyc) continue;
        if (!(a.to > a.from + 1e-6 && b.to < b.from - 1e-6)) continue;
        const pair = a.dur + b.dur, d = clamp(pair * (0.02 + 0.03 * rnd()) + 0.004 * (2 * rnd() - 1), 0, 0.3 * b.dur);
        a.dur += d; b.t0 += d; b.dur -= d;
        if (!ok([a, b])) { a.dur -= d; b.t0 -= d; b.dur += d; }
    }
    // pulls home go behind the cue; the next push anticipates so the cue is crossed on the grid
    for (let i = 0; i + 2 < strokes.length; i++) {
        const b = strokes[i], c = strokes[i + 1];
        if (b.shape !== 'hand' || c.shape !== 'hand' || b.osc || c.osc || b.mod || c.mod) continue;
        if (Math.abs(b.to) > 1e-9 || !(b.from > 1e-6) || !(c.to > 1e-6) || Math.abs(c.from) > 1e-9) continue;
        let o = Math.min(0.015, (0.05 + 0.1 * rnd()) * b.from);
        for (let tries = 0; tries < 4 && o > 0.002; tries++, o /= 2) {
            const q = o / (c.to + o);
            let lead = 0;
            for (let it = 0; it < 8; it++) lead = (c.dur + lead) * Math.acos(1 - 2 * q) / Math.PI;
            if (lead > 0.4 * b.dur) continue;
            const save = [b.to, b.dur, c.t0, c.dur, c.from];
            b.to = -o; b.dur -= lead; c.t0 -= lead; c.dur += lead; c.from = -o;
            if (ok([b, c])) break;
            [b.to, b.dur, c.t0, c.dur, c.from] = save;
        }
    }
}

/** Split fader openings longer than maxOpen seconds (a pro never holds it
 * open over ~0.5 s, Hansen & Bresin 2004): a FADER.splitSec cut that ends
 * on the latest stroke boundary that keeps the piece short enough (a turn:
 * the new stroke's attack stays whole), else on the limit itself. */
function splitOpen(gates, bounds, maxOpen) {
    const out = [];
    for (const g of gates) {
        let a = g[0];
        while (g[1] - a > maxOpen + 1e-9) {
            const inside = bounds.filter(b => b > a + 2 * FADER.splitSec && b <= a + maxOpen + 1e-9 && b < g[1] - FADER.splitSec);
            const cut = inside.length ? inside[inside.length - 1] : a + maxOpen;
            out.push([a, cut - FADER.splitSec]);
            a = cut;
        }
        out.push([a, g[1]]);
    }
    return out;
}

/** A scratch of `beats` beats at `beatSec` seconds a beat. `names`: one
 * pattern name, or a routine: a list of names (equal shares of the beats)
 * or of [name, beats] pairs. opts.reach: audio seconds of a full push
 * (default: opts.sampleLen, the word's length, 0.06..0.5 s); opts.maxOpen:
 * longest fader opening in seconds (the plan gives 0.5); opts.human: the
 * hand of a human (humanize, seeded by opts.seed), and the fader's off-grid
 * edges +-3 ms. Returns {dur, strokes, gates, beats, beatSec, names};
 * positions are audio seconds from the cue, times seconds from the
 * scratch's start. Ends on the cue. */
function scratchPattern(names, beatSec, beats, opts) {
    const o = opts || {}, u = beatSec / 4, total = Math.max(1, Math.round(beats * 4));
    let list = (Array.isArray(names) ? names : [names]).map(x => (Array.isArray(x) ? [x[0], x[1] * 4] : [x, null]));
    list = list.map(([n, s]) => [PATTERNS[n] ? n : 'baby', s]);
    const fixed = list.reduce((a, [, s]) => a + (s || 0), 0), free = list.filter(([, s]) => !s).length;
    const reach0 = o.reach || clamp(o.sampleLen || REACH_DEFAULT, 0.06, 0.5);
    const strokes = [], gates = [], bounds = [];
    let t = 0, pos = 0, used = 0, cyc = 0;
    list.forEach(([name, s16], li) => {
        let want = s16 != null ? Math.round(s16) : Math.round((total - fixed) / Math.max(1, free));
        if (li === list.length - 1) want = total - used;
        want = Math.max(0, Math.min(want, total - used));
        const def = PATTERNS[name];
        const cycleFor = r => (typeof def === 'function' ? def(u, r) : def);
        let cycle = cycleFor(reach0);
        // stroke durations of one cycle, in 16ths
        const lensOf = cy => {
            const lens = [];
            let acc = 0;
            for (const st of cy) {
                const L = st[1];
                const l = typeof L === 'number' ? L : L.sec != null ? L.sec / u : Math.max(0.1, L.fill - acc);
                lens.push(l); acc += l;
            }
            return lens;
        };
        let lens = lensOf(cycle);
        // the reach this pattern can take without spinning past MAX_RATE
        let reach = reach0;
        cycle.forEach((st, i) => {
            const prev = i ? cycle[i - 1][0] : 0, d = Math.abs(st[0] - prev) * reach, dur = lens[i] * u;
            const peak = st[3] === 'release' ? 1 : Math.PI / 2 * d / dur * (st[4] && st[4].mod ? 1.2 : 1);
            if (peak > MAX_RATE) reach *= MAX_RATE / peak;
        });
        if (reach !== reach0 && typeof def === 'function') { cycle = cycleFor(reach); lens = lensOf(cycle); }
        const clen = lens.reduce((a, b) => a + b, 0);
        let left = want;
        while (left > 1e-9) {
            const take = Math.min(clen, left);
            let inCycle = 0;
            for (let i = 0; i < cycle.length; i++) {
                if (inCycle >= take - 1e-9) break;
                const [frac, , gate, shape, extra] = cycle[i];
                const l = Math.min(lens[i], take - inCycle), dur = l * u;
                const last = inCycle + l >= take - 1e-9;     // a cut-short cycle still goes home
                let to = last ? 0 : frac * reach;
                if (shape === 'release' && !last) to = pos + Math.max(0, dur - MOTOR_RAMP / 2);   // 1.0x after the ramp
                const st = { t0: t, dur, from: pos, to, name, shape: shape === 'release' && !last ? 'release' : 'hand', cyc };
                if (extra && extra.osc) st.osc = true;
                if (extra && extra.mod) st.mod = extra.mod;
                strokes.push(st);
                const g = typeof gate === 'function' ? gate(dur) : gate;
                if (g === 1) gates.push([t, t + dur]);
                else if (Array.isArray(g)) for (const [a, b] of g) gates.push([t + a * dur, t + b * dur]);
                t += dur; pos = to; inCycle += l;
                bounds.push(t);
            }
            left -= take;
            cyc++;
        }
        used += want;
    });
    gates.sort((a, b) => a[0] - b[0]);
    let merged = [];
    for (const g of gates) {
        const m = merged[merged.length - 1];
        if (m && g[0] <= m[1] + 1e-9) m[1] = Math.max(m[1], g[1]); else merged.push(g.slice());
    }
    if (o.maxOpen) merged = splitOpen(merged, bounds, o.maxOpen);
    if (o.human) {
        const rnd = rng(o.seed == null ? 1 : o.seed);
        humanize(strokes, rnd);
        // the fader hand: edges off the 16th grid move +-3 ms (never under 8 ms open or 6 ms shut)
        const onGrid = x => Math.abs(x / u - Math.round(x / u)) < 1e-6;
        for (let i = 0; i < merged.length; i++) {
            const g = merged[i], lo = i ? merged[i - 1][1] + 0.006 : 0, hi = i + 1 < merged.length ? merged[i + 1][0] - 0.006 : t;
            if (!onGrid(g[0]) && g[0] > 0) g[0] = clamp(g[0] + 0.003 * (2 * rnd() - 1), lo, g[1] - 0.008);
            if (!onGrid(g[1]) && g[1] < t) g[1] = clamp(g[1] + 0.003 * (2 * rnd() - 1), g[0] + 0.008, hi);
        }
    }
    for (const st of strokes) if (st.mod) fnStroke(st, modRate(st.dur, st.mod), null);
    return { dur: t, strokes, gates: merged, beats: total / 4, beatSec, names: list.map(x => x[0]), human: !!o.human };
}

/** Where the record is `t` seconds into a pattern: {pos (audio seconds from
 * the cue), rate (record speed, negative = backwards), gate (crossfader 0..1,
 * GATE_RAMP edges centred on the cut times)}. */
function scratchAt(p, t) {
    const ss = p.strokes;
    let lo = 0, hi = ss.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (ss[m].t0 <= t) lo = m; else hi = m - 1; }
    const st = ss[lo], d = st.to - st.from, x = clamp(t - st.t0, 0, st.dur);
    let pos, rate;
    if (st.shape === 'release') {
        // speed rises as a half cosine to 1.0 over MOTOR_RAMP, then stays
        const r = MOTOR_RAMP;
        if (x < r) { rate = (1 - Math.cos(Math.PI * x / r)) / 2; pos = st.from + x / 2 - r * Math.sin(Math.PI * x / r) / (2 * Math.PI); }
        else { rate = 1; pos = st.from + r / 2 + (x - r); }
    } else if (st.shape === 'line') {
        // constant speed (a reverse "censor" at -1x)
        rate = d / st.dur; pos = st.from + rate * x;
    } else if (st.shape === 'start') {
        // a record let go from standstill: speed rises as sin^2 to 1.0 at the end (vinyl start);
        // it covers half its time in audio
        const D = st.dur;
        rate = Math.pow(Math.sin(Math.PI * x / (2 * D)), 2);
        pos = st.from + x / 2 - D * Math.sin(Math.PI * x / D) / (2 * Math.PI);
    } else if (st.shape === 'fn') {
        // a computed stroke (hydroplane, backspin): the table between its points, the speed exact
        const n = st.tab.length - 1, f = Math.min(n - 1e-9, x / st.h), i = Math.floor(f), w = f - i;
        pos = st.from + st.scale * (st.tab[i] + (st.tab[i + 1] - st.tab[i]) * w);
        rate = st.scale * st.rateOf(x);
    } else {
        const tau = x / st.dur;
        pos = st.from + d * (1 - Math.cos(Math.PI * tau)) / 2;
        rate = d * Math.PI / (2 * st.dur) * Math.sin(Math.PI * tau);
    }
    let gate = 0;
    const gs = p.gates;
    for (let i = 0; i < gs.length; i++) {
        const a = gs[i][0], b = gs[i][1];
        if (t < a - GATE_RAMP || t > b + GATE_RAMP) continue;
        gate = Math.max(gate, clamp(Math.min(t - a, b - t) / GATE_RAMP + 0.5, 0, 1));
    }
    return { pos, rate, gate };
}

/** What a pattern does, as the research counts it (Hansen & Bresin 2004):
 * fader opens (clicks) a second, the longest opening, the share of time the
 * sound is on, and the record's turns: how many, and how many are heard (the
 * fader open 10 ms before and after the turn, and the record inside the
 * sound: more than 20 ms past the cue). A scribble's tremolo turns are
 * counted apart (osc). Also the mean speed of pushes and pulls and their
 * mean distance. */
function scratchStats(p) {
    let opens = 0, longest = 0;
    for (const g of p.gates) { opens++; longest = Math.max(longest, g[1] - g[0]); }
    const onTime = p.gates.reduce((a, g) => a + g[1] - g[0], 0);
    let turns = 0, heard = 0, osc = 0;
    const moving = p.strokes.filter(st => st.shape === 'release' || Math.abs(st.to - st.from) > 1e-4);
    const sgn = st => Math.sign(st.to - st.from);
    for (let i = 1; i < moving.length; i++) {
        const a = moving[i - 1], b = moving[i];
        if (sgn(a) === sgn(b)) continue;
        if (a.osc && b.osc) { osc++; continue; }
        turns++;
        const t = b.t0, at = scratchAt(p, t);
        if (scratchAt(p, t - 0.01).gate > 0.5 && scratchAt(p, t + 0.01).gate > 0.5 && at.pos > 0.02) heard++;
    }
    const push = moving.filter(st => sgn(st) > 0 && !st.osc), pull = moving.filter(st => sgn(st) < 0 && !st.osc);
    const mean = xs => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : 0);
    return {
        dur: p.dur, opens, clicksPerSec: opens / p.dur, longestOpen: longest, soundShare: onTime / p.dur,
        turns, heardTurns: heard, heardShare: turns ? heard / turns : 0, oscTurns: osc, oscPerSec: osc / p.dur,
        pushSpeed: mean(push.map(st => Math.abs(st.to - st.from) / st.dur)), pullSpeed: mean(pull.map(st => Math.abs(st.to - st.from) / st.dur)),
        pushDist: mean(push.map(st => Math.abs(st.to - st.from))), pullDist: mean(pull.map(st => Math.abs(st.to - st.from))),
    };
}

/** The record program of a backspin of `dur` seconds from a deck playing at
 * 1x: the hand catches the record (1x -> 0 in 25 ms), flicks it back to
 * about -opts.peak (4.5x) at once, and friction and the motor brake it: the
 * spin decays and the fader shuts 3 ms before the end, so it ends in silence
 * exactly where the next track lands (Grandmaster Flash's exit). */
const HANDOVER = 0.0015;          // a backspin's fader is half open here (its ramp: GATE_RAMP around it)
function backspinProgram(dur, opts) {
    const o = opts || {}, peak = o.peak || 4.5, c = Math.min(0.025, 0.2 * dur), sd = dur - c;
    const catchSt = fnStroke({ t0: 0, dur: c, from: 0, to: 0, name: 'backspin' }, x => (1 + Math.cos(Math.PI * clamp(x / c, 0, 1))) / 2, 1);
    const ta = 0.012, td = 0.22 * sd;
    const shape = x => -(1 - Math.exp(-x / ta)) * Math.exp(-x / td);
    let top = 0;
    for (let x = 0; x < sd; x += sd / 400) top = Math.max(top, -shape(x));
    const spin = fnStroke({ t0: c, dur: sd, from: catchSt.to, to: 0, name: 'backspin' }, shape, peak / top);
    // the fader opens over the first ms (the deck crossfades out under it) and shuts 3 ms before the end
    return { dur, strokes: [catchSt, spin], gates: [[HANDOVER, Math.max(0, dur - 0.003 - GATE_RAMP / 2)]], beats: null, names: ['backspin'] };
}

/** A slow record is quieter: about sqrt(speed / 0.35) over most of the range,
 * full from 0.35x, but quadratic near a standstill: a gain with a corner at
 * zero speed (sqrt, or even linear in |speed|) gives a tiny click at every turn. */
const vinylGain = speed => { const x = speed / 0.35; return Math.min(1, 1.02 * x * x / (x * x + 0.02)); };

/** The scratch as audio: the source read at the pattern's record positions
 * from file second `cue` on, at sample rate `sr`, its first sample on the
 * sample nearest context time `when`. Vinyl: a slow record is quiet and dull
 * (gain ~ sqrt(speed), a low-pass near 4 kHz x speed), which also hides the
 * turns; opts.vinyl = false turns both off (tests). opts.level: gain. */
function renderScratch(src, cue, pattern, sr, when, opts) {
    const s = source(src), o = opts || {}, level = o.level == null ? 1 : o.level, vinyl = o.vinyl !== false;
    const k0 = sampleOf(when || 0, sr), off = k0 / sr - (when || 0);
    // the last sample just before the grid sample of its end (a backspin ends on the drop's sample)
    const n = Math.max(1, sampleOf((when || 0) + pattern.dur, sr) - k0), out = s.channels.map(() => new Float32Array(n));
    const ssr = s.sampleRate, lpHz = o.lpHz || 4000;
    // the low-pass starts on the record's first sample (a hand taking over a playing deck has no step)
    const a0 = scratchAt(pattern, off), lp = s.channels.map(ch => readAt(ch, (cue + a0.pos) * ssr - s.off, 1));
    let e2 = 0, ne = 0;
    for (let k = 0; k < n; k++) {
        const a = scratchAt(pattern, k / sr + off), speed = Math.abs(a.rate);
        const g = level * a.gate * (vinyl ? vinylGain(speed) : 1);
        const p = (cue + a.pos) * ssr;
        // the low-pass runs on every sample (its state must follow the record), cheap: one pole
        const fc = clamp(lpHz * speed, 300, 18000), alpha = vinyl ? 1 - Math.exp(-2 * Math.PI * fc / sr) : 1;
        for (let c = 0; c < out.length; c++) {
            const v = g > 0 || vinyl ? readAt(s.channels[c], p - s.off, a.rate * ssr / sr) : 0;
            lp[c] += alpha * (v - lp[c]);
            out[c][k] = g * lp[c];
            if (a.gate >= 0.99 && c === 0) { e2 += out[0][k] * out[0][k]; ne++; }
        }
    }
    // openRms: the level of the scratch where the fader is open (for its level against the music)
    return { channels: out, sampleRate: sr, start: k0 / sr, end: (k0 + n) / sr, pattern, openRms: ne ? Math.sqrt(e2 / ne) : 0 };
}
/** A short scratchable sample near [from, to] file seconds: an attack that
 * stands out (a vocal word, a stab, a snare) with a body after it that dies
 * away. `beats` (optional, file seconds) favour attacks on a beat. Returns
 * {cue, len, score, kind: 'stab' | 'hit'} or null. Cheap: 5 ms frames. */
function findScratchSample(src, from, to, beats) {
    const s = source(src), sr = s.sampleRate, hop = Math.round(0.005 * sr);
    const a = Math.max(s.off, Math.floor(from * sr)), b = Math.min(s.length, Math.ceil(to * sr)), o0 = s.off;
    const nf = Math.floor((b - a) / hop);
    if (nf < 20) return null;
    const env = new Float32Array(nf), hi = new Float32Array(nf);
    for (let i = 0; i < nf; i++) {
        let e = 0, h = 0, prev = 0;
        for (let k = a + i * hop; k < a + (i + 1) * hop; k++) {
            let v = 0;
            for (const ch of s.channels) v += ch[k - o0];
            v /= s.channels.length;
            e += v * v; h += (v - prev) * (v - prev); prev = v;
        }
        env[i] = Math.sqrt(e / hop); hi[i] = Math.sqrt(h / hop);
    }
    const mean = env.reduce((x, y) => x + y, 0) / nf + 1e-9;
    let best = null;
    for (let i = 4; i < nf - 16; i++) {
        const before = Math.max(env[i - 4], env[i - 3], env[i - 2]);
        const rise = env[i + 1] - before;
        if (rise <= 0.15 * mean || env[i + 1] < env[i]) continue;
        // the body: frames after the attack until it falls under 30% of its peak
        let peak = 0, end = i + 1;
        for (let j = i + 1; j < Math.min(nf, i + 80); j++) {
            peak = Math.max(peak, env[j]);
            if (env[j] < 0.3 * peak && j > i + 3) { end = j; break; }
            end = j;
        }
        const len = (end - i) * hop / sr;
        if (len < 0.04) continue;
        // a body of 80-300 ms is the best: long enough to hear the pitch move, short enough to be a word
        const bodyFit = len < 0.08 ? len / 0.08 : len > 0.3 ? Math.max(0.3, 0.3 / len) : 1;
        const bright = hi[i + 1] / (env[i + 1] + 1e-9);
        let score = (rise / mean) * bodyFit * (0.6 + Math.min(1, bright));
        const t = (a + i * hop) / sr;
        if (beats && beats.length && beats.some(x => Math.abs(x - t) < 0.02)) score *= 1.5;
        if (!best || score > best.score) best = { cue: t, len: Math.min(0.4, len), score, kind: len < 0.12 ? 'hit' : 'stab' };
    }
    if (!best) return null;
    // the exact attack: the 1 ms step with the biggest rise inside its frame
    const k0 = Math.round(best.cue * sr), step = Math.max(1, Math.round(0.001 * sr));
    let bestRise = -1, at = k0;
    for (let k = Math.max(o0 + step, k0 - hop); k < Math.min(s.length - step, k0 + 2 * hop); k += step) {
        let e1 = 0, e0 = 0;
        for (let j = 0; j < step; j++) { const v = s.channels[0][k + j - o0], w = s.channels[0][k - step + j - o0]; e1 += v * v; e0 += w * w; }
        if (e1 - e0 > bestRise) { bestRise = e1 - e0; at = k; }
    }
    best.cue = Math.max(0, at - step) / sr;
    return best;
}

// ── loop roll / beat repeat ──────────────────────────────────────────────
/** The timing of a loop roll of `bars` bars into a drop: stages of beat
 * repeats halving towards the drop, released on the one. Default (research
 * 2.2): 4+ bars: 1 beat until bar -2, 1/2 beat for bar -2, 1/4 for the first
 * half of bar -1, 1/8 for its second half; 2 bars: 1/2, 1/4, 1/8 the same way;
 * 1 bar (the short, most common one): 1/2 x 2 beats, 1/4 x 1, 1/8 x 1.
 * opts.sizes (beats) and opts.stageBeats (beats per stage) override;
 * opts.gapBeats: silence right before the drop (default 0).
 * Returns [{fromBeat, toBeat, size}] in beats from the roll's start. */
function loopRollPlan(bars, opts) {
    const o = opts || {}, total = Math.max(1, bars) * BPB, gap = clamp(o.gapBeats || 0, 0, 2);
    let sizes, lens;
    if (o.sizes && o.sizes.length) {
        sizes = o.sizes.map(Number);
        lens = o.stageBeats && o.stageBeats.length === sizes.length ? o.stageBeats.map(Number) : sizes.map(() => (total - gap) / sizes.length);
    } else if (bars >= 3) { sizes = [1, 0.5, 0.25, 0.125]; lens = [total - 8, 4, 2, 2]; }
    else if (bars >= 2) { sizes = [0.5, 0.25, 0.125]; lens = [total - 4, 2, 2]; }
    else { sizes = [0.5, 0.25, 0.125]; lens = [total - 2, 1, 1]; }
    const stages = [];
    let b = 0;
    sizes.forEach((size, i) => {
        // a stage holds whole repeats of its size, the last one ends on the drop (minus the gap)
        const end = i === sizes.length - 1 ? total - gap : Math.min(total - gap, b + lens[i]);
        if (end - b < size - 1e-9) return;
        const fit = Math.floor((end - b) / size + 1e-9) * size;
        stages.push({ fromBeat: b, toBeat: b + fit, size });
        b += fit;
    });
    return stages;
}

const ROLL_HP = { 1: 20, 0.5: 400, 0.25: 1000, 0.125: 2000 };   // high-pass (Hz) at the start of a stage of that size (research 2.2)

/** The rising high-pass of a roll: [[beat, Hz]] points, swept exponentially
 * between them, from opts.hpFrom (20 Hz) to opts.hpTo (2000 Hz) on the drop. */
function rollFilterPoints(stages, bars, opts) {
    const o = opts || {}, total = bars * BPB, from = o.hpFrom || 20, to = o.hpTo || 2000;
    const pts = [[0, from]];
    for (const st of stages) {
        const hz = ROLL_HP[st.size];
        if (st.fromBeat > 0 && hz && hz > pts[pts.length - 1][1]) pts.push([st.fromBeat, Math.min(hz, to)]);
    }
    pts.push([total, Math.max(to, pts[pts.length - 1][1])]);
    return pts;
}

/** The roll as audio. `srcAt(beat)` gives the file second the source track
 * is at `beat` beats after the roll's start (a number = the start, then
 * srcBeatSec seconds a beat). Each stage repeats the source captured at that
 * stage's start (slip roll: the track runs on underneath; a stage that would
 * catch a gap keeps the piece before it), each repeat on the
 * sample nearest its grid time, faded in over EDGE_IN and out over EDGE; the last repeat ends
 * on the drop sample. `when` = the roll's first beat, `beatSec` = seconds a
 * beat at the set tempo. Returns {channels, sampleRate, start, end, stages}. */
function renderLoopRoll(src, srcAt, srcBeatSec, when, beatSec, bars, sr, opts) {
    const s = source(src), o = opts || {}, ssr = s.sampleRate;
    const at = typeof srcAt === 'function' ? srcAt : (b => srcAt + b * srcBeatSec);
    const stages = loopRollPlan(bars, o);
    const k0 = sampleOf(when, sr), kDrop = sampleOf(when + bars * BPB * beatSec, sr);
    const n = Math.max(1, kDrop - k0), out = s.channels.map(() => new Float32Array(n));
    const edge = Math.max(4, Math.round(EDGE * sr)), edgeIn = Math.max(2, Math.round(EDGE_IN * sr));
    const gains = o.stageGains || stages.map((_, i) => 1 - 0.06 * i);     // the buzz of tiny repeats is louder: a little down
    const onsets = [];
    // mean square of the source over `len` seconds from file second `t` (outside the source: 0)
    const power = (t, len) => {
        const x = s.channels[0], i0 = Math.round(t * ssr) - s.off, n1 = Math.max(1, Math.round(len * ssr));
        let e = 0;
        for (let k = i0; k < i0 + n1; k++) if (k >= 0 && k < x.length) e += x[k] * x[k];
        return e / n1;
    };
    let held = at(0);
    stages.forEach((st, si) => {
        // a stage repeats the track where it is now (slip), unless the track is
        // 6 dB or more quieter there than the piece rolled so far (a gap or a
        // dropped kick before the drop): then it keeps rolling that piece
        let from = at(st.fromBeat);
        const win = Math.max(st.size, 0.25) * (srcBeatSec || beatSec);
        if (si && power(from, win) < 0.25 * power(held, win)) from = held;
        held = from;
        const reps = Math.round((st.toBeat - st.fromBeat) / st.size);
        for (let r = 0; r < reps; r++) {
            const a = sampleOf(when + (st.fromBeat + r * st.size) * beatSec, sr) - k0;
            const b = sampleOf(when + (st.fromBeat + (r + 1) * st.size) * beatSec, sr) - k0;
            onsets.push(a);
            const len = b - a, fade = Math.min(edge, len >> 2), fadeIn = Math.min(edgeIn, len >> 3);
            // pitch riser: each repeat a little faster (and higher), up to opts.pitchUp semitones on the drop
            const rate = o.pitchUp ? Math.pow(2, o.pitchUp * (a / n) / 12) : 1;
            for (let k = 0; k < len; k++) {
                const env = gains[si] * Math.min(1, (k + 1) / fadeIn, (len - k) / fade);
                const p = (from + rate * k / sr) * ssr;
                for (let c = 0; c < out.length; c++) out[c][a + k] = env * readAt(s.channels[c], p - s.off, rate * ssr / sr);
            }
        }
    });
    return { channels: out, sampleRate: sr, start: k0 / sr, end: kDrop / sr, stages, onsets };
}

// ── vocal chops ──────────────────────────────────────────────────────────
// Chop patterns over beats: hits [beat, length in beats, offset into the hook
// in beats]. A hit plays the hook from its start (+offset) for its length.
const CHOPS = {
    // hot-cue stutter into a hook: the first syllable retriggered on 8ths for a
    // beat, on 16ths for a beat ("ba-ba-ba-baby"); the hook itself comes on beat 3
    stutter: { beats: 2, hits: [[0, 0.5, 0], [0.5, 0.5, 0], [1, 0.25, 0], [1.25, 0.25, 0], [1.5, 0.25, 0], [1.75, 0.25, 0]] },
    // the same, then the word plays out for two beats (when no deck plays the hook)
    stutter_word: { beats: 4, hits: [[0, 0.5, 0], [0.5, 0.5, 0], [1, 0.25, 0], [1.25, 0.25, 0], [1.5, 0.25, 0], [1.75, 0.25, 0], [2, 2, 0]] },
    // word loop: a 1-beat loop on a word toggled with its 1/2 beat, then a bar of
    // 1/8 fader chops on the 1-beat loop (research 2.3)
    wordloop: { beats: 8, hits: [[0, 1, 0], [1, 1, 0], [2, 0.5, 0], [2.5, 0.5, 0], [3, 1, 0],
                                 ...Array.from({ length: 8 }, (_, i) => [4 + i * 0.5, 0.25, (i % 2) * 0.5])] },
    // word cut-up: the word cut on beats 1, 2 and 3 (and the and of 3), the track back on 4
    cutup: { beats: 4, hits: [[0, 0.75, 0], [1, 0.75, 0], [2, 0.5, 0], [2.5, 0.5, 0]] },
    // 3-3-2 over a bar: the chop on 1, the and of 2, and 4
    chop332: { beats: 4, hits: [[0, 1.5, 0], [1.5, 1.5, 0], [3, 1, 0]] },
    // call and answer: the chop on 1 and the and of 2, the hook's second beat answering
    call: { beats: 4, hits: [[0, 1, 0], [1.5, 0.5, 0], [2, 1, 1], [3.5, 0.5, 1]] },
    // a 1-beat chop on every beat of a bar (the build's pulse)
    pulse: { beats: 4, hits: [[0, 0.75, 0], [1, 0.75, 0], [2, 0.75, 0], [3, 0.75, 0]] },
    // 16th stutter of the first syllable over a whole bar: a build's riser
    roll16: { beats: 4, hits: Array.from({ length: 16 }, (_, i) => [i * 0.25, 0.2, 0]) },
};
const CHOP_NAMES = Object.keys(CHOPS);

/** A chop pattern as audio. The hook is file seconds [start, end] of `src`
 * at `hookBeatSec` seconds a beat; hits are placed on the set grid
 * (`beatSec`) from context time `when`. `repeat` plays the pattern that many
 * times. A hit takes no more than the hook has. */
function renderChops(src, hook, hookBeatSec, name, when, beatSec, sr, opts) {
    const s = source(src), o = opts || {}, ssr = s.sampleRate, pat = CHOPS[name] || CHOPS.stutter;
    const repeat = Math.max(1, o.repeat || 1), level = o.level == null ? 1 : o.level;
    const k0 = sampleOf(when, sr), total = pat.beats * repeat;
    const n = Math.max(1, sampleOf(when + total * beatSec, sr) - k0), out = s.channels.map(() => new Float32Array(n));
    const edge = Math.max(2, Math.round(EDGE_IN * sr)), rel = Math.round(0.006 * sr);
    const onsets = [];
    for (let r = 0; r < repeat; r++) {
        for (const [beat, len, offBeats] of pat.hits) {
            const a = sampleOf(when + (r * pat.beats + beat) * beatSec, sr) - k0;
            const from = hook.start + offBeats * hookBeatSec;
            const room = Math.max(0, (hook.end - from) * sr);
            const want = Math.min(sampleOf(when + (r * pat.beats + beat + len) * beatSec, sr) - k0 - a, Math.floor(room), n - a);
            if (want <= edge) continue;
            onsets.push(a);
            for (let k = 0; k < want; k++) {
                const env = level * Math.min(1, (k + 1) / edge, (want - k) / rel);
                const p = (from + k / sr) * ssr;
                for (let c = 0; c < out.length; c++) out[c][a + k] += env * readAt(s.channels[c], p - s.off, ssr / sr);
            }
        }
    }
    return { channels: out, sampleRate: sr, start: k0 / sr, end: (k0 + n) / sr, onsets };
}

// ── acapella layer ───────────────────────────────────────────────────────
/** Time-stretch channels by `ratio` (output length = input / ratio) with the
 * pitch unchanged: WSOLA, 1024-sample Hann frames every 256, each frame moved
 * up to 256 samples to where it continues the last best. For vocals over a
 * few percent: good enough, and pure maths (works offline). */
function stretch(channels, ratio) {
    if (Math.abs(ratio - 1) < 1e-6) return channels.map(c => c.slice());
    const N = 1024, H = 256, tol = 256, n = channels[0].length;
    const outLen = Math.floor(n / ratio), out = channels.map(() => new Float32Array(outLen + N));
    const norm = new Float32Array(outLen + N), win = new Float32Array(N);
    for (let i = 0; i < N; i++) win[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / N);
    const mono = channels[0];
    let prevSrc = 0;
    for (let o = 0; o < outLen; o += H) {
        const ideal = Math.round(o * ratio);
        let best = ideal;
        if (o > 0) {
            // the natural continuation of the last frame is prevSrc + H: find the
            // position near `ideal` that looks most like it
            const nat = prevSrc + H;
            let bestC = -Infinity;
            for (let d = -tol; d <= tol; d += 4) {
                const p = ideal + d;
                if (p < 0 || p + N > n) continue;
                let c = 0;
                for (let k = 0; k < N; k += 8) c += mono[p + k] * (nat + k < n ? mono[nat + k] : 0);
                if (c > bestC) { bestC = c; best = p; }
            }
        }
        best = clamp(best, 0, Math.max(0, n - N));
        for (let k = 0; k < N; k++) {
            const w = win[k];
            for (let c = 0; c < out.length; c++) out[c][o + k] += w * channels[c][best + k];
            norm[o + k] += w;
        }
        prevSrc = best;
    }
    for (let c = 0; c < out.length; c++) for (let k = 0; k < outLen; k++) out[c][k] /= Math.max(1e-3, norm[k]);
    return out.map(c => c.subarray(0, outLen));
}

/** An acapella hook looped over `bars` bars of the set grid from context
 * time `when`: the hook (file seconds [start, end] at hookBpm) is cut to whole
 * beats (1, 2, 4, 8 or 16 of them), stretched to the set tempo with the pitch
 * unchanged, and repeated, every repeat on the sample of its grid time. It
 * fades in over opts.fadeBeats (default 1) and out over the last beat.
 * Returns {channels, sampleRate, start, end, onsets, hookBeats}. */
function renderAcapella(src, hook, hookBpm, when, bpm, bars, sr, opts) {
    const s = source(src), o = opts || {}, ssr = s.sampleRate, level = o.level == null ? 0.85 : o.level;
    const hookBeat = 60 / hookBpm, beatSec = 60 / bpm;
    const fit = [16, 8, 4, 2, 1].find(b => b * hookBeat <= hook.end - hook.start + 0.02 * hookBeat) || 1;
    const hookBeats = Math.min(fit, bars * BPB);
    // the hook at the source's rate, then stretched to the set tempo, then read at the context's rate
    const a = Math.max(s.off, Math.floor(hook.start * ssr)), len = Math.max(0, Math.min(s.length - a, Math.ceil(hookBeats * hookBeat * ssr) + 2));
    if (len < 2) return null;
    const piece = s.channels.map(c => c.subarray(a - s.off, a - s.off + len));
    // HOOK(B6): opts.semitones moves the hook's key (keys.py): stretched longer by pf, then read pf faster
    const pf = Number(o.semitones) ? Math.pow(2, Number(o.semitones) / 12) : 1;
    const st = stretch(piece, bpm / hookBpm / pf);
    const k0 = sampleOf(when, sr), kEnd = sampleOf(when + bars * BPB * beatSec, sr), n = Math.max(1, kEnd - k0);
    const out = s.channels.map(() => new Float32Array(n));
    const edge = Math.max(4, Math.round(EDGE * sr)), fadeIn = (o.fadeBeats == null ? 1 : o.fadeBeats) * beatSec * sr, fadeOut = beatSec * sr;
    const reps = Math.floor(bars * BPB / hookBeats), onsets = [];
    for (let r = 0; r < reps; r++) {
        const ra = sampleOf(when + r * hookBeats * beatSec, sr) - k0, rb = sampleOf(when + (r + 1) * hookBeats * beatSec, sr) - k0;
        onsets.push(ra);
        for (let k = 0; k < rb - ra && ra + k < n; k++) {
            const i = ra + k;
            const env = level * Math.min(1, (k + 1) / edge, (rb - ra - k) / edge, fadeIn > 0 ? (i + 1) / fadeIn : 1, (n - i) / fadeOut);
            const p = k * ssr / sr * pf;     // HOOK(B6): pf = 1 without a key shift
            for (let c = 0; c < out.length; c++) out[c][i] = env * readAt(st[c], p, ssr / sr * pf);
        }
    }
    return { channels: out, sampleRate: sr, start: k0 / sr, end: kEnd / sr, onsets, hookBeats };
}

// ── on the context clock ─────────────────────────────────────────────────
/** Play rendered audio into `dest` from its own start sample. opts.filter:
 * {type, from, to, q} swept exponentially over the trick (a loop roll's rising
 * high-pass); opts.gain (default 1). Returns a handle: {source, gain, filter,
 * start, end, stop(t), disconnect()}. stop(t) ramps out in 3 ms from t. */
function play(ctx, dest, r, opts) {
    const o = opts || {}, sr = ctx.sampleRate;
    if (r.sampleRate !== sr) throw new Error('DJTricks: rendered at ' + r.sampleRate + ' Hz, context runs ' + sr);
    const buf = ctx.createBuffer(r.channels.length, r.channels[0].length, sr);
    r.channels.forEach((c, i) => buf.copyToChannel ? buf.copyToChannel(c, i) : buf.getChannelData(i).set(c));
    const node = ctx.createBufferSource(), gain = ctx.createGain();
    node.buffer = buf;
    gain.gain.value = o.gain == null ? 1 : o.gain;
    let filter = null, last = node;
    if (o.filter) {
        filter = ctx.createBiquadFilter();
        filter.type = o.filter.type || 'highpass';
        filter.Q.value = o.filter.q == null ? 0.9 : o.filter.q;
        if (o.filter.gain != null) filter.gain.value = o.filter.gain;      // a shelf's depth (dB)
        filter.frequency.setValueAtTime(o.filter.from, r.start);
        filter.frequency.exponentialRampToValueAtTime(o.filter.to, o.filter.until || r.end);
        node.connect(filter); last = filter;
    }
    last.connect(gain).connect(dest);
    node.start(r.start);
    node.stop(r.start + buf.length / sr + 0.01);
    const h = {
        source: node, gain, filter, start: r.start, end: r.start + buf.length / sr, rendered: r,
        stop(t) {
            const at = Math.max(t, ctx.currentTime);
            gain.gain.cancelScheduledValues(at);
            gain.gain.setValueAtTime(gain.gain.value, at);
            gain.gain.linearRampToValueAtTime(0, at + 0.003);
            try { node.stop(at + 0.004); } catch (e) { /* already stopped */ }
        },
        disconnect() { [node, filter, gain].forEach(x => x && x.disconnect()); },
    };
    node.onended = () => { if (o.onended) o.onended(h); };
    return h;
}

/** Duck a deck's channel (any gain AudioParam) to 0 from t0 to t1 with
 * GATE_RAMP edges that both end on their time: silent from t0, fully back
 * on t1, so the drop's attack on t1 is whole. The trick replacing the deck
 * fades out by t1 itself. Leaves `level` (default 1) after t1. */
function duck(param, t0, t1, level) {
    const lv = level == null ? 1 : level;
    param.setValueAtTime(lv, Math.max(0, t0 - GATE_RAMP));
    param.linearRampToValueAtTime(0, t0);
    param.setValueAtTime(0, t1 - GATE_RAMP);
    param.linearRampToValueAtTime(lv, t1);
}

// ── slicer / beatmasher ──────────────────────────────────────────────────
// Slot i of the bar plays slice ORDER[i] of the captured bar (8 slices of an
// 8th each; -1 = a rest).
const SLICES = {
    stutter: [0, 1, 0, 1, 4, 5, 6, 7],
    masher: [0, 0, 2, 2, 4, 4, 6, 7],
    backbeat: [0, 1, 2, 3, 2, 3, 6, 7],
    skip: [0, 1, 2, 3, 4, 4, 4, 4],
    gap: [0, 1, 2, -1, 4, 5, 6, -1],
};
const SLICE_NAMES = Object.keys(SLICES);

/** A bar (or `bars`) of the source cut into 8th slices and replayed in the
 * `order` (a SLICES name or a list). srcAt(beat): file second at a beat of
 * the captured bar. Returns {channels, sampleRate, start, end, onsets}. */
function renderSlicer(src, srcAt, srcBeatSec, when, beatSec, sr, opts) {
    const s = source(src), o = opts || {}, ssr = s.sampleRate;
    const at = typeof srcAt === 'function' ? srcAt : (b => srcAt + b * srcBeatSec);
    const order = Array.isArray(o.order) ? o.order : SLICES[o.order] || SLICES.stutter;
    const bars = Math.max(1, o.bars || 1), slot = 0.5, per = order.length;
    const k0 = sampleOf(when, sr), kEnd = sampleOf(when + bars * BPB * beatSec, sr), n = Math.max(1, kEnd - k0);
    const out = s.channels.map(() => new Float32Array(n)), onsets = [];
    const edge = Math.max(4, Math.round(EDGE * sr)), edgeIn = Math.max(2, Math.round(EDGE_IN * sr));
    for (let bar = 0; bar < bars; bar++) {
        for (let i = 0; i < per; i++) {
            const idx = order[i];
            if (idx == null || idx < 0) continue;
            const beat = bar * BPB + i * slot;
            const a = sampleOf(when + beat * beatSec, sr) - k0, b = sampleOf(when + (beat + slot) * beatSec, sr) - k0;
            const from = at(bar * BPB + idx * slot), len = b - a;
            onsets.push(a);
            for (let k = 0; k < len; k++) {
                const env = Math.min(1, (k + 1) / edgeIn, (len - k) / edge), p = (from + k / sr) * ssr;
                for (let c = 0; c < out.length; c++) out[c][a + k] = env * readAt(s.channels[c], p - s.off, ssr / sr);
            }
        }
    }
    return { channels: out, sampleRate: sr, start: k0 / sr, end: kEnd / sr, onsets };
}

// ── beat juggling: two copies of the break ───────────────────────────────
// Slots over 2 bars: [length in beats, beat of the break it plays, kind]. The
// juggler's two copies: a slot that does not carry on from the one before is
// the other copy, cued there while the first one played (Kool Herc's two-copy
// break, research 4.3). kind 'spin': the copy just heard is spun back by hand,
// heard (the classic juggle flourish), on the way to its cue.
const JUGGLES = {
    // 1 2 3 4 | 1 2 1 2: the break's first half doubled
    double: [[1, 0], [1, 1], [1, 2], [1, 3], [1, 0], [1, 1], [1, 0], [1, 1]],
    // kick kick snare, kick kick snare | 1 2, kick kick snare snare
    stutter: [[0.5, 0], [0.5, 0], [1, 1], [0.5, 0], [0.5, 0], [1, 1], [1, 0], [1, 1], [0.5, 0], [0.5, 0], [0.5, 1], [0.5, 1]],
    // 1 2 3 4 | 1 1 2 2 1111 2222: a juggle that builds
    build: [[1, 0], [1, 1], [1, 2], [1, 3], [0.5, 0], [0.5, 0], [0.5, 1], [0.5, 1],
            [0.25, 0], [0.25, 0], [0.25, 0], [0.25, 0], [0.25, 1], [0.25, 1], [0.25, 1], [0.25, 1]],
    // 1 2 3 4& with a spin back on the and of 4, | 1 2 1 2& with a spin back
    spin: [[1, 0], [1, 1], [1, 2], [0.5, 3], [0.5, 0, 'spin'], [1, 0], [1, 1], [1, 0], [0.5, 1], [0.5, 0, 'spin']],
};
const JUGGLE_NAMES = Object.keys(JUGGLES);

/** A beat juggle as audio. srcAt(beat): file second of the deck at `beat`
 * beats after the juggle's first downbeat (the break). Every slot starts on
 * the sample of its grid time and reads the break from srcAt(its beat) at
 * the deck's speed, faded in over EDGE_IN and out over EDGE (the crossfader
 * cut between the copies, no click). opts: pattern (JUGGLES name or a list
 * of slots), bars (default the pattern's; the pattern repeats over them).
 * Returns {channels, sampleRate, start, end, onsets, slots: [{beat, len,
 * src, copy: 'A'|'B', kind}]}. */
function renderJuggle(src, srcAt, srcBeatSec, when, beatSec, sr, opts) {
    const s = source(src), o = opts || {}, ssr = s.sampleRate;
    const at = typeof srcAt === 'function' ? srcAt : (b => srcAt + b * srcBeatSec);
    const unit = Array.isArray(o.pattern) ? o.pattern : JUGGLES[o.pattern] || JUGGLES.double;
    const unitBeats = unit.reduce((a, x) => a + x[0], 0);
    const bars = Math.max(1, o.bars || unitBeats / BPB), total = bars * BPB;
    const k0 = sampleOf(when, sr), kEnd = sampleOf(when + total * beatSec, sr), n = Math.max(1, kEnd - k0);
    const out = s.channels.map(() => new Float32Array(n)), onsets = [], slots = [];
    const edge = Math.max(4, Math.round(EDGE * sr)), edgeIn = Math.max(2, Math.round(EDGE_IN * sr));
    let beat = 0, copy = 'A', prevSrcEnd = null;
    for (let i = 0; beat < total - 1e-9; i++) {
        const [len0, off, kind] = unit[i % unit.length], len = Math.min(len0, total - beat);
        const a = sampleOf(when + beat * beatSec, sr) - k0, b = sampleOf(when + (beat + len) * beatSec, sr) - k0;
        if (kind === 'spin') {
            // the copy just heard, spun back by hand from where it is: a hand stroke back, peak <= MAX_RATE
            const from = prevSrcEnd != null ? prevSrcEnd : at(off), dur = (b - a) / sr;
            const back = Math.min(Math.max(0, from - at(off)), 0.8 * MAX_RATE * 2 / Math.PI * dur);
            const prog = { dur, strokes: [{ t0: 0, dur, from: 0, to: -back, shape: 'hand' }], gates: [[0, 0.8 * dur]] };
            const r = renderScratch(src, from, prog, sr, (k0 + a) / sr, { level: o.spinLevel == null ? 0.7 : o.spinLevel });
            for (let c = 0; c < out.length; c++) for (let k = 0; k < r.channels[c].length && a + k < n; k++) out[c][a + k] += r.channels[c][k];
            slots.push({ beat, len, src: from, copy, kind: 'spin' });
            copy = copy === 'A' ? 'B' : 'A';          // while it spins back, the other copy is the next one heard
            prevSrcEnd = null;
        } else {
            const from = at(off);
            if (prevSrcEnd != null && Math.abs(from - prevSrcEnd) > 0.002) copy = copy === 'A' ? 'B' : 'A';
            onsets.push(a);
            const m = b - a, fade = Math.min(edge, m >> 2), fadeIn = Math.min(edgeIn, m >> 3);
            for (let k = 0; k < m; k++) {
                const env = Math.min(1, (k + 1) / fadeIn, (m - k) / fade), p = (from + k / sr) * ssr;
                for (let c = 0; c < out.length; c++) out[c][a + k] = env * readAt(s.channels[c], p - s.off, ssr / sr);
            }
            slots.push({ beat, len, src: from, copy, kind: 'play' });
            prevSrcEnd = from + m / sr;
        }
        beat += len;
    }
    return { channels: out, sampleRate: sr, start: k0 / sr, end: kEnd / sr, onsets, slots };
}

/** A white-noise riser of `beats` beats ending on the drop: noise through a
 * band-pass sweeping up (opts.from 300 Hz -> opts.to 9 kHz), rising in level
 * (opts.level, default 0.12) and cut on the drop sample. Seeded noise.
 * Returns {channels, sampleRate, start, end}. */
function renderNoiseRiser(when, beats, beatSec, sr, opts) {
    const o = opts || {}, k0 = sampleOf(when, sr), kEnd = sampleOf(when + beats * beatSec, sr), n = Math.max(1, kEnd - k0);
    const L = new Float32Array(n), R = new Float32Array(n);
    let st = 0x9e3779b9 >>> 0;
    const rnd = () => { st = (Math.imul(st, 1664525) + 1013904223) >>> 0; return st / 2147483648 - 1; };
    const level = o.level == null ? 0.12 : o.level, f0 = o.from || 300, f1 = o.to || 9000;
    // state-variable band-pass, swept per sample (no node automation needed: exact and offline-safe)
    const bp = [{ lp: 0, bp: 0 }, { lp: 0, bp: 0 }], q = 1 / (o.q || 2.5), edge = Math.max(4, Math.round(EDGE * sr));
    for (let k = 0; k < n; k++) {
        const u = k / n, fc = f0 * Math.pow(f1 / f0, u), F = 2 * Math.sin(Math.PI * Math.min(fc, sr / 6) / sr);
        const g = level * Math.pow(u, 1.5) * Math.min(1, (n - k) / edge);
        const ch = [L, R];
        for (let c = 0; c < 2; c++) {
            const x = rnd(), f = bp[c];
            const hp = x - f.lp - q * f.bp;
            f.bp += F * hp; f.lp += F * f.bp;
            ch[c][k] = g * f.bp * 2;
        }
    }
    return { channels: [L, R], sampleRate: sr, start: k0 / sr, end: kEnd / sr };
}

// ── a deck's insert: the knobs tricks turn ───────────────────────────────
/** Build once per deck and put in the deck's strip (deck source -> insert.input,
 * insert.output -> the rest of the strip). Neutral when idle. Holds:
 *   gate     a gain (gater, duck for slip tricks)
 *   low      a low shelf at 200 Hz, gain in dB (bass kill)
 *   hp, lp   a high-pass at 10 Hz and a low-pass at 22 kHz (filter dips)
 *   flanger  a short modulated delay mixed in (wet 0 when idle)
 *   dry      the deck's sound after all that (send FX tap here)
 *   overlay  where rendered tricks go: summed after the gate, so a slip trick
 *            is heard while the deck itself is ducked
 * Rendered tricks of the incoming deck heard before its fader opens go to the
 * audible deck's overlay instead (perform's params.dest). */
function createInsert(ctx) {
    const input = ctx.createGain(), output = ctx.createGain(), gate = ctx.createGain(), dry = ctx.createGain(), overlay = ctx.createGain();
    const low = ctx.createBiquadFilter(), hp = ctx.createBiquadFilter(), lp = ctx.createBiquadFilter();
    low.type = 'lowshelf'; low.frequency.value = 200; low.gain.value = 0;
    hp.type = 'highpass'; hp.frequency.value = 10; hp.Q.value = 0.707;
    lp.type = 'lowpass'; lp.frequency.value = Math.min(22000, ctx.sampleRate / 2 - 100); lp.Q.value = 0.707;
    input.connect(low).connect(hp).connect(lp).connect(gate).connect(dry).connect(output);
    overlay.connect(output);
    // flanger: dry -> delay (1-6 ms, swept by an LFO) -> wet -> output; feedback through fb
    const fDelay = ctx.createDelay(0.05), fWet = ctx.createGain(), fFb = ctx.createGain(), lfo = ctx.createOscillator(), lfoDepth = ctx.createGain();
    fDelay.delayTime.value = 0.003; fWet.gain.value = 0; fFb.gain.value = 0;
    lfo.frequency.value = 0.25; lfoDepth.gain.value = 0;
    lfo.connect(lfoDepth).connect(fDelay.delayTime);
    dry.connect(fDelay); fDelay.connect(fWet).connect(output); fDelay.connect(fFb).connect(fDelay);
    lfo.start();
    return { input, output, gate, low, hp, lp, dry, overlay, flanger: { delay: fDelay, wet: fWet, fb: fFb, lfo, depth: lfoDepth } };
}

/** Ramp an AudioParam from `from` to `v`, the ramp ending on t (no click).
 * `from` is the value the param has before (a knob's idle value): a ramp
 * with no event before it would start at time 0. */
function setAt(param, v, t, ramp, from) {
    const r = ramp == null ? GATE_RAMP : ramp;
    param.setValueAtTime(from, t - r);
    param.linearRampToValueAtTime(v, t);
}
/** Back to `v` from wherever the param is at t (stop): a fast exponential approach. */
function release(param, v, t, ctx) {
    const at = Math.max(t, ctx.currentTime);
    if (param.cancelAndHoldAtTime) param.cancelAndHoldAtTime(at); else param.cancelScheduledValues(at);
    param.setTargetAtTime(v, at, 0.002);
}

/** A delay time for a DelayNode in a feedback cycle: shorter by what the browser
 * adds to each pass (DJFx.cycleLate: a render quantum in Chrome, nothing in
 * Firefox; one quantum when the rack is not loaded), so repeats land k beats on. */
function cycleSec(ctx, sec) {
    const q = 128 / ctx.sampleRate, late = root.DJFx && root.DJFx.cycleLate ? root.DJFx.cycleLate(ctx) : q;
    return Math.max(q, sec - late);
}

/** A send effect off the deck's dry tap: a delay line with feedback, a
 * high-pass on the way in, wet out to `dest`. The first repeat comes through a
 * plain delay, the next ones round one feedback cycle with a single delay in it
 * (cycleSec: the browser's extra per pass is known only for that shape).
 * Returns the nodes; `loops` = the cycle delays. */
function delayLine(ctx, tap, dest, delaySec, feedback, hpHz, pingPong) {
    const send = ctx.createGain(), wet = ctx.createGain(), hp = ctx.createBiquadFilter();
    send.gain.value = 0; wet.gain.value = 1;
    hp.type = 'highpass'; hp.frequency.value = hpHz || 250;
    tap.connect(send);
    const first = ctx.createDelay(4), bus = ctx.createGain(), loop = ctx.createDelay(4);
    first.delayTime.value = delaySec;
    if (!pingPong) {
        const fb = ctx.createGain();
        loop.delayTime.value = cycleSec(ctx, delaySec); fb.gain.value = feedback;
        send.connect(hp).connect(first).connect(bus).connect(wet).connect(dest);
        bus.connect(fb).connect(loop).connect(bus);
        return { send, wet, nodes: [send, hp, first, bus, fb, loop, wet], delays: [first, loop], loops: [loop], fbs: [fb] };
    }
    // ping-pong: mono in, left repeats on odd beats, right on even ones. The left goes round
    // a two-beat cycle (feedback squared); the right is the left one beat later, outside it.
    const right = ctx.createDelay(4), fr = ctx.createGain(), fl = ctx.createGain(), merge = ctx.createChannelMerger(2);
    const mono = ctx.createGain(); mono.channelCount = 1; mono.channelCountMode = 'explicit'; mono.channelInterpretation = 'speakers';
    right.delayTime.value = delaySec; fr.gain.value = feedback;
    loop.delayTime.value = cycleSec(ctx, 2 * delaySec); fl.gain.value = feedback * feedback;
    send.connect(hp).connect(mono).connect(first).connect(bus);
    bus.connect(merge, 0, 0); bus.connect(fr).connect(right).connect(merge, 0, 1);
    bus.connect(fl).connect(loop).connect(bus);
    merge.connect(wet).connect(dest);
    return { send, wet, nodes: [send, hp, mono, first, bus, right, fr, fl, loop, merge, wet], delays: [first, right, loop], loops: [loop], fbs: [fl] };
}

/** RMS of a source (mid of its channels) over file seconds [a, b]. */
function musicRms(src, a, b) {
    const s = source(src), sr = s.sampleRate;
    const i0 = Math.max(s.off, Math.floor(a * sr)), i1 = Math.min(s.length, Math.ceil(b * sr));
    let e = 0, n = 0;
    for (let k = i0; k < i1; k += 2) {
        let v = 0;
        for (const ch of s.channels) v += ch[k - s.off];
        v /= s.channels.length; e += v * v; n++;
    }
    return n ? Math.sqrt(e / n) : 0;
}

/** Every trick by name: DJTricks.perform(ctx, name, deck, when, params).
 *   deck   {insert (createInsert), src (decoded track: AudioBuffer or
 *          {channels, sampleRate}), sourceTimeAt(t) (file second heard at
 *          context time t), bpm (the deck's tempo now)}
 *   when   context time the trick starts (on a beat; a roll/riser: see `drop`)
 *   params per trick (all optional), plus dest (where rendered audio goes,
 *          default deck.insert.overlay) and src (another source, e.g. the
 *          incoming track for a scratch-in or a hook file)
 * Returns {name, start, end, nodes, stop(t)} or null (cannot play: skip it).
 * stop(t) silences it from t and gives the insert its idle values back.
 * Slip tricks duck the deck (insert.gate) for their span; the deck keeps
 * running underneath and is back on the sample where the trick ends. */
function perform(ctx, name, deck, when, params) {
    const p = params || {}, ins = deck && deck.insert, sr = ctx.sampleRate;
    const bpm = p.bpm || (deck && deck.bpm) || 120, beatSec = 60 / bpm;
    const src = p.src || (deck && deck.src);
    const dest = p.dest || (ins && ins.overlay) || ctx.destination;
    const srcTime = t => (deck && deck.sourceTimeAt ? deck.sourceTimeAt(t) : NaN);
    const srcAt = b => srcTime(when + b * beatSec);           // the deck's own audio at a beat from `when` (slip)
    const fileBeat = p.srcBeat || beatSec;
    const done = (h, extra) => Object.assign(h, { name }, extra || {});
    // a rendered slip trick: play it, duck the deck for its span
    const slip = (r, gain, filter) => {
        const h = play(ctx, dest, r, { gain: gain == null ? 1 : gain, filter });
        if (ins && p.slip !== false) duck(ins.gate.gain, r.start, r.end);
        const stop0 = h.stop;
        h.stop = t => { stop0(t); if (ins) release(ins.gate.gain, 1, t, ctx); };
        return h;
    };
    const span = (b, def) => (b == null ? def : b);
    switch (name) {
    case 'scratch':                // over the mix (dest of the audible deck), no duck
    case 'scratch_fill': {         // the deck's own word scratched in place of the deck (slip)
        if (!src) return null;
        const beats = span(p.beats, name === 'scratch_fill' ? 4 : 2);
        let cue = p.cue, len = p.sampleLen;
        if (cue == null) {
            const a = p.find ? p.find[0] : srcTime(when), b = p.find ? p.find[1] : a + 8 * fileBeat;
            const f = Number.isFinite(a) ? findScratchSample(src, a, b) : null;
            if (!f) return null;
            cue = f.cue; len = len || f.len;
        }
        const pick = (a, b) => (a != null ? a : b);
        const pat = scratchPattern(p.pattern || (name === 'scratch_fill' ? [['transformer', beats / 2], ['flare', beats / 2]] : 'baby'), beatSec, beats,
                                   { sampleLen: len, maxOpen: pick(p.maxOpen, p.max_open), human: p.human, seed: p.seed });
        const relDb = pick(p.relDb, p.rel_db);
        const r = renderScratch(src, cue, pat, sr, when, { level: relDb != null ? 1 : p.level });
        let gain = 1;
        if (relDb != null) {
            // the scratch's open level set relDb against the music: the track around its sample (a hook
            // file is a vocal stem: then the deck's own track where it plays); else the plan's level
            let rms = 0;
            if (!p.src) rms = musicRms(src, cue - 2 * fileBeat, cue + 6 * fileBeat);
            else if (deck && deck.src && Number.isFinite(srcTime(when))) rms = musicRms(deck.src, srcTime(when), srcTime(when) + 8 * fileBeat);
            let peak = 0;
            for (const ch of r.channels) for (let k = 0; k < ch.length; k++) peak = Math.max(peak, Math.abs(ch[k]));
            gain = rms > 1e-6 && r.openRms > 1e-6 ? clamp(Math.pow(10, relDb / 20) * rms / r.openRms, 0.1, 4) : (p.level == null ? 1 : p.level);
            gain = Math.min(gain, peak > 0 ? 0.9 / peak : gain);
            for (const ch of r.channels) for (let k = 0; k < ch.length; k++) ch[k] *= gain;
        }
        const h = name === 'scratch_fill' ? slip(r) : play(ctx, dest, r, {});
        return done(h, { pattern: pat, cue, gain, openRms: r.openRms * gain });
    }
    case 'juggle': {               // two copies of the break juggled on the grid (slip: the deck is back after it)
        if (!src || !Number.isFinite(srcTime(when))) return null;
        const r = renderJuggle(src, b => srcTime(when + b * beatSec), fileBeat, when, beatSec, sr, p);
        return done(slip(r), { slots: r.slots, onsets: r.onsets });
    }
    case 'backspin_in': {          // the deck spun back by hand into silence on `drop`, where the next track lands
        if (!src || !ins) return null;
        const beats = span(p.beats, 1), dur = beats * beatSec, cue = srcTime(when);
        if (!Number.isFinite(cue)) return null;
        const prog = backspinProgram(dur, p);
        // bright at 1x (the deck's own sound when the hand takes it), dull as it spins down
        const r = renderScratch(src, cue, prog, sr, when, { level: p.level, lpHz: 16000 });
        const h = play(ctx, dest, r, {});
        // the deck hands over to the hand in a crossfade over the trick's first 1.5 ms (the same record:
        // the deck's strip filters shift its phase a little, a hard switch would step), and stays shut
        // a beat after the drop (the cut closes its fader there anyway)
        const hold = r.end + span(p.holdBeats, 1) * beatSec, g = ins.gate.gain, x0 = r.start + HANDOVER - GATE_RAMP / 2;
        g.setValueAtTime(1, x0); g.linearRampToValueAtTime(0, x0 + GATE_RAMP);
        g.setValueAtTime(0, hold - GATE_RAMP); g.linearRampToValueAtTime(1, hold);
        const stop0 = h.stop;
        h.stop = t => { stop0(t); release(ins.gate.gain, 1, t, ctx); };
        return done(h, { pattern: prog, drop: r.end, cue });
    }
    case 'loop_roll':
    case 'pitch_roll': {
        if (!src) return null;
        const bars = span(p.bars, 1), drop = p.drop != null ? p.drop : when + bars * BPB * beatSec;
        const start = drop - bars * BPB * beatSec;
        const at = p.srcAt != null ? p.srcAt : (b => srcTime(start + b * beatSec));
        if (typeof at !== 'function' && !Number.isFinite(at)) return null;
        if (typeof at === 'function' && !Number.isFinite(at(0))) return null;
        const h = loopRoll(ctx, dest, src, at, fileBeat, drop, bpm, bars,
                           { ...p, pitchUp: name === 'pitch_roll' ? span(p.pitchUp, 12) : p.pitchUp, duck: ins && p.slip !== false ? ins.gate.gain : null });
        return done(h);
    }
    case 'vocal_chop':
    case 'word_cut': {
        if (!src) return null;
        const hook = p.hook || (() => {                 // the deck's own next word
            const a = srcTime(when), f = Number.isFinite(a) ? findScratchSample(src, a, a + 8 * fileBeat) : null;
            return f ? { start: f.cue, end: f.cue + Math.max(0.25, 2 * fileBeat), bpm } : null;
        })();
        if (!hook) return null;
        const r = renderChops(src, hook, 60 / (hook.bpm || bpm), p.pattern || (name === 'word_cut' ? 'cutup' : 'stutter'), when, beatSec, sr, p);
        const h = name === 'word_cut' ? slip(r) : play(ctx, dest, r, {});
        return done(h);
    }
    case 'acapella': {
        if (!src || !p.hook) return null;
        return done(acapella(ctx, dest, src, p.hook, p.hook.bpm || bpm, when, bpm, span(p.bars, 8), p));
    }
    case 'slicer': {
        if (!src || !Number.isFinite(srcTime(when))) return null;
        const r = renderSlicer(src, b => srcTime(when + b * beatSec), fileBeat, when, beatSec, sr, p);
        return done(slip(r));
    }
    case 'rewind':                 // a hand spins the record back fast, then silence (restart: the engine's)
    case 'censor':                 // the deck's audio backwards at 1x for the span (slip)
    case 'vinyl_start': {          // the record let go from standstill into the deck's playing position
        if (!src) return null;
        const beats = span(p.beats, name === 'rewind' ? 2 : name === 'censor' ? 1 : 1);
        const dur = beats * beatSec;
        let cue, stroke;
        if (name === 'rewind') {
            cue = srcTime(when);
            const back = span(p.back, Math.min(cue, 4 * 2 * (0.85 * dur) / Math.PI));   // peak about -4x
            stroke = [{ t0: 0, dur: 0.85 * dur, from: 0, to: -back, shape: 'hand' }, { t0: 0.85 * dur, dur: 0.15 * dur, from: -back, to: -back, shape: 'hand' }];
        } else if (name === 'censor') {
            cue = srcTime(when);
            stroke = [{ t0: 0, dur, from: 0, to: -dur, shape: 'line' }];
        } else {
            cue = p.cue != null ? p.cue : srcTime(when + dur) - dur / 2;   // ends where the deck is then
            stroke = [{ t0: 0, dur, from: 0, to: dur / 2, shape: 'start' }];
        }
        if (!Number.isFinite(cue)) return null;
        const prog = { dur, strokes: stroke, gates: [[0, name === 'rewind' ? 0.85 * dur : dur]] };
        const r = renderScratch(src, cue, prog, sr, when, { level: p.level, vinyl: name !== 'censor' });
        const h = slip(r);
        return done(h, { restartAt: name === 'rewind' ? r.end : null });
    }
    case 'noise_riser': {
        const beats = span(p.beats, 16), drop = p.drop != null ? p.drop : when + beats * beatSec;
        const r = renderNoiseRiser(drop - beats * beatSec, beats, beatSec, sr, p);
        return done(play(ctx, dest, r, {}));
    }
    // ── the insert's knobs ──
    case 'gater': {                // trance gate: the deck chopped on 8ths or 16ths
        if (!ins) return null;
        const beats = span(p.beats, 4), step = span(p.step, 0.25), duty = clamp(span(p.duty, 0.5), 0.1, 0.9), depth = clamp(span(p.depth, 1), 0, 1);
        const g = ins.gate.gain, end = when + beats * beatSec, n = Math.round(beats / step);
        for (let i = 0; i < n; i++) {
            const a = when + i * step * beatSec, b = a + duty * step * beatSec;
            if (i === 0) g.setValueAtTime(1, a);
            else { g.setValueAtTime(1 - depth, a - GATE_RAMP); g.linearRampToValueAtTime(1, a); }
            g.setValueAtTime(1, b - GATE_RAMP); g.linearRampToValueAtTime(1 - depth, b);
        }
        g.setValueAtTime(1 - depth, end - GATE_RAMP); g.linearRampToValueAtTime(1, end);
        return done({ start: when, end, nodes: [], stop: t => release(g, 1, t, ctx) });
    }
    case 'bass_kill': {            // the bass out for the span, slammed back on the 1
        if (!ins) return null;
        const end = when + span(p.beats, 4) * beatSec, kill = span(p.db, -40), g = ins.low.gain;
        setAt(g, kill, when, 0.003, 0); g.setValueAtTime(kill, end - 0.002); g.linearRampToValueAtTime(0, end);
        return done({ start: when, end, nodes: [], stop: t => release(g, 0, t, ctx) });
    }
    case 'filter_dip': {           // a low-pass (or high-pass) dip and back: down over the first half, up over the rest
        if (!ins) return null;
        const beats = span(p.beats, 4), end = when + beats * beatSec, hpMode = p.type === 'hp';
        const f = hpMode ? ins.hp.frequency : ins.lp.frequency, idle = f.value, to = span(p.to, hpMode ? 800 : 400);
        const mid = when + span(p.hold, 0.5) * beats * beatSec;
        f.setValueAtTime(idle, when); f.exponentialRampToValueAtTime(to, mid);
        if (p.snap) f.setValueAtTime(to, end - 0.003); f.exponentialRampToValueAtTime(idle, end);
        return done({ start: when, end, nodes: [], stop: t => release(f, idle, t, ctx) });
    }
    case 'flanger': {
        if (!ins) return null;
        const beats = span(p.beats, 16), end = when + beats * beatSec, fl = ins.flanger;
        // one sweep per opts.sweepBeats (default 2 bars), 1-5 ms
        fl.lfo.frequency.setValueAtTime(1 / (span(p.sweepBeats, 8) * beatSec), when);
        const on = [[fl.depth.gain, span(p.depthSec, 0.002)], [fl.fb.gain, span(p.feedback, 0.5)], [fl.wet.gain, span(p.wet, 0.7)]];
        for (const [prm, v] of on) { setAt(prm, v, when, 0.05, 0); prm.setValueAtTime(v, end - 0.05); prm.linearRampToValueAtTime(0, end); }
        const off = t => { for (const [prm] of on) release(prm, 0, t, ctx); };
        return done({ start: when, end, nodes: [], stop: off });
    }
    // ── send effects off the deck's dry tap ──
    case 'echo_throw':             // a word or snare thrown into a beat-synced echo, the deck plays on
    case 'ping_pong':
    case 'ramp_delay': {           // the delay time shrinks over the span: a pitch-rising build into the drop
        if (!ins) return null;
        const open = span(p.beats, name === 'ramp_delay' ? 8 : 0.5) * beatSec;
        const delay = span(p.delayBeats, name === 'ping_pong' ? 0.5 : 0.75) * beatSec;
        const fb = clamp(span(p.feedback, name === 'ramp_delay' ? 0.6 : 0.55), 0, 0.85);
        const tail = span(p.tailBeats, 4) * beatSec;
        const d = delayLine(ctx, ins.dry, p.dest || ins.overlay, delay, fb, p.hp || 250, name === 'ping_pong');
        const wetLevel = span(p.wet, 0.8);
        d.send.gain.setValueAtTime(0, when - GATE_RAMP); d.send.gain.linearRampToValueAtTime(1, when);
        d.send.gain.setValueAtTime(1, when + open); d.send.gain.linearRampToValueAtTime(0, when + open + 0.005);
        d.wet.gain.setValueAtTime(wetLevel, when);
        let end = when + open + tail;
        if (name === 'ramp_delay') {
            for (const dl of d.delays) {
                const cyc = d.loops.includes(dl), sec = v => (cyc ? cycleSec(ctx, v) : v);
                dl.delayTime.setValueAtTime(sec(delay), when); dl.delayTime.exponentialRampToValueAtTime(sec(beatSec / 32), when + open);
            }
            for (const g of d.fbs) { g.gain.setValueAtTime(fb, when); g.gain.linearRampToValueAtTime(Math.min(0.85, fb + 0.2), when + open); }
            // cut on the drop: no tail into the new section
            d.wet.gain.setValueAtTime(wetLevel, when + open - 0.003); d.wet.gain.linearRampToValueAtTime(0, when + open);
            end = when + open;
        } else {
            d.wet.gain.setValueAtTime(wetLevel, end - 0.4 * tail); d.wet.gain.linearRampToValueAtTime(0, end);
        }
        // free the nodes after the tail (real time only: an offline render runs on no wall clock)
        const offline = typeof OfflineAudioContext !== 'undefined' && ctx instanceof OfflineAudioContext;
        const cleanup = offline ? null : setTimeout(() => d.nodes.forEach(x => x.disconnect()), Math.max(0, (end - ctx.currentTime + 0.5) * 1000));
        return done({
            start: when, end, nodes: d.nodes, send: d.send, wet: d.wet,
            stop: t => { release(d.send.gain, 0, t, ctx); release(d.wet.gain, 0, t, ctx); },
            cleanup,
        });
    }
    default: return null;
    }
}
const TRICK_NAMES = ['scratch', 'scratch_fill', 'loop_roll', 'pitch_roll', 'vocal_chop', 'word_cut', 'acapella', 'slicer',
    'rewind', 'censor', 'vinyl_start', 'noise_riser', 'gater', 'bass_kill', 'filter_dip', 'flanger', 'echo_throw', 'ping_pong', 'ramp_delay',
    'juggle', 'backspin_in'];

// ── one call per trick: render + play ────────────────────────────────────
/** Scratch `src` at file second `cue` from context time `when` for `beats`
 * beats at `bpm`. opts: pattern (name or list), level, sampleLen, reach. */
function scratch(ctx, dest, src, cue, when, bpm, beats, opts) {
    const o = opts || {}, p = scratchPattern(o.pattern || 'baby', 60 / bpm, beats, o);
    const r = renderScratch(src, cue, p, ctx.sampleRate, when, o);
    // the scratch channel's low EQ killed, as the engine's scratch-in (DJCore.SCRATCH_LOW_HZ/DB): a scratched
    // downbeat's kick and bass would boom over the mix
    // (opts.lows === false: full range, for a sample-exact comparison with renderScratch)
    const h = play(ctx, dest, r, { gain: 1, filter: o.lows === false ? null : { type: 'lowshelf', from: SCRATCH_LOW_HZ, to: SCRATCH_LOW_HZ, gain: SCRATCH_LOW_DB } });
    h.pattern = p;
    return h;
}

/** A loop roll of `bars` bars ending on `dropTime` (the drop on the 1).
 * srcAt: file second at the roll's first beat (or a function of the beat),
 * srcBeatSec: file seconds a beat. opts: sizes, stageBeats, gapBeats, hpFrom
 * (Hz, 20), hpTo (2000; 0 = no filter), q (1.5), level (1), liftDb (+1.5 dB
 * over the roll), duck (a gain AudioParam of the deck: silent from the roll's
 * start to the drop, back on the drop sample). The filter and the lift sit on
 * the roll only, so the drop is clean whatever they do. */
function loopRoll(ctx, dest, src, srcAt, srcBeatSec, dropTime, bpm, bars, opts) {
    const o = opts || {}, beatSec = 60 / bpm, when = dropTime - bars * BPB * beatSec;
    const r = renderLoopRoll(src, srcAt, srcBeatSec, when, beatSec, bars, ctx.sampleRate, o);
    const h = play(ctx, dest, r, { gain: o.level == null ? 1 : o.level });
    if (o.hpTo !== 0) {
        const f = ctx.createBiquadFilter();
        f.type = 'highpass'; f.Q.value = o.q == null ? 1.5 : o.q;
        const pts = rollFilterPoints(r.stages, bars, o);
        f.frequency.setValueAtTime(pts[0][1], r.start);
        for (const [b, hz] of pts.slice(1)) f.frequency.exponentialRampToValueAtTime(hz, Math.min(r.end, when + b * beatSec));
        h.source.disconnect(); h.source.connect(f).connect(h.gain);
        h.filter = f; h.filterPoints = pts;
    }
    const lift = Math.pow(10, (o.liftDb == null ? 1.5 : o.liftDb) / 20), g0 = o.level == null ? 1 : o.level;
    h.gain.gain.setValueAtTime(g0, r.start);
    h.gain.gain.linearRampToValueAtTime(g0 * lift, r.end);
    if (o.duck) duck(o.duck, r.start, r.end, o.duckLevel);
    h.drop = r.end;
    return h;
}

/** Vocal chops of a hook (file seconds {start, end} at hookBpm) from `when`
 * at `bpm`. opts: pattern (CHOPS name), repeat, level. */
function vocalChop(ctx, dest, src, hook, hookBpm, when, bpm, opts) {
    const o = opts || {};
    const r = renderChops(src, hook, 60 / hookBpm, o.pattern || 'stutter', when, 60 / bpm, ctx.sampleRate, o);
    return play(ctx, dest, r, { gain: 1, filter: o.hp ? { type: 'highpass', from: o.hp, to: o.hp } : null });
}

/** An acapella hook layered over `bars` bars from `when` at `bpm`. opts:
 * level (default 0.85), hp (Hz, default 160: the acapella's lows out). */
function acapella(ctx, dest, src, hook, hookBpm, when, bpm, bars, opts) {
    const o = opts || {};
    const r = renderAcapella(src, hook, hookBpm, when, bpm, bars, ctx.sampleRate, o);
    if (!r) return null;                     // the hook is not in the part of the track held
    const hp = o.hp == null ? 160 : o.hp;
    return play(ctx, dest, r, { gain: 1, filter: hp ? { type: 'highpass', from: hp, to: hp, q: 0.7 } : null });
}

/** A trick from the plan (a transition's `tricks` entry) as one call:
 * `t` the plan's dict, `at(beat)` the context time of a beat of the
 * transition (the engine's beat wall), `src` the decoded track of t.deck,
 * `hookSrc` the decoded hook file (or null: the hook is read from src), `bpm`
 * the transition tempo, `dest` the deck's channel strip input. Returns the
 * handle, or null when the trick cannot be played (the engine just skips). */
function fromPlan(ctx, dest, t, at, src, hookSrc, bpm, opts) {
    if (!t || !src) return null;
    const o = opts || {}, when = at(t.at_beat);
    const hook = t.hook ? { start: hookSrc ? (t.hook.file_start || 0) : t.hook.start, end: hookSrc ? (t.hook.file_end || (t.hook.end - t.hook.start)) : t.hook.end } : null;
    const hs = hookSrc || src;
    switch (t.name) {
    case 'scratch': {
        const cue = hook ? hook.start : t.sample && t.sample.at;
        if (cue == null) return null;
        return scratch(ctx, dest, hs, cue, when, bpm, t.beats || 1,
                       { pattern: t.pattern, level: t.level, sampleLen: hook ? hook.end - hook.start : t.sample.len });
    }
    case 'loop_roll':
        if (t.src_at == null) return null;
        return loopRoll(ctx, dest, src, t.src_at, t.src_beat || 60 / bpm, at(t.drop_beat), bpm, (t.drop_beat - t.at_beat) / BPB,
                        { sizes: t.sizes, gapBeats: t.gap_beats, hpTo: t.hp_to, level: t.level, duck: o.duck });
    case 'vocal_chop':
        if (!hook) return null;
        return vocalChop(ctx, dest, hs, hook, t.hook.bpm || bpm, when, bpm, { pattern: t.pattern, repeat: t.repeat, level: t.level });
    case 'acapella':
        if (!hook) return null;
        return acapella(ctx, dest, hs, hook, t.hook.bpm || bpm, when, bpm, t.bars || 8, { level: t.level, semitones: t.key_shift || 0 });   // HOOK(B6)
    default: return null;
    }
}

/** THE engine entry for planned tricks. `t`: one entry of a transition's
 * `tricks` list (has at_beat) or of a track's `tricks` list (has `at`, a file
 * second of that track). `deck`: {insert, src, sourceTimeAt, contextTimeAt,
 * bpm} of the deck whose audio t.deck names (in-track: the track's own deck).
 * `at(beat)`: context time of a beat of the transition (null for in-track).
 * extra: {dest (where the audio must be heard, e.g. the audible deck's
 * insert.overlay for an incoming scratch before its fader opens), hookSrc
 * (the decoded hook file when t.hook.file was fetched)}.
 * Returns perform()'s handle or null. A rewind's handle has restartAt: seek
 * the deck to t.restart at that time. */
function performPlanned(ctx, t, deck, at, extra) {
    if (!t || !deck) return null;
    const e = extra || {};
    const when = t.at_beat != null && at ? at(t.at_beat) : (deck.contextTimeAt && t.at != null ? deck.contextTimeAt(t.at) : NaN);
    if (!Number.isFinite(when)) return null;
    // a hook: in its own file (fetched) from 0, or in the track's audio at start..end
    const hook = t.hook ? (e.hookSrc ? { start: t.hook.file_start || 0, end: (t.hook.file_start || 0) + (t.hook.end - t.hook.start), bpm: t.hook.bpm }
                                     : { start: t.hook.start, end: t.hook.end, bpm: t.hook.bpm }) : null;
    const base = { bpm: t.bpm || deck.bpm, level: t.level, dest: e.dest, src: hook && e.hookSrc ? e.hookSrc : undefined };
    switch (t.name) {
    case 'scratch': {
        const p = { ...base, beats: t.beats || 2, pattern: t.pattern, maxOpen: t.max_open, human: t.human, seed: t.seed, relDb: t.rel_db };
        if (hook) { p.cue = hook.start; p.sampleLen = Math.min(0.5, hook.end - hook.start); }
        else if (t.sample && t.sample.find) p.find = t.sample.find;
        else if (t.sample && t.sample.at != null) { p.cue = t.sample.at; p.sampleLen = t.sample.len; }
        return perform(ctx, 'scratch', deck, when, p);
    }
    case 'loop_roll':
    case 'pitch_roll': {
        const bars = Math.max(1, Math.round((t.beats || 4) / BPB));
        const drop = t.drop_beat != null && at ? at(t.drop_beat) : when + bars * BPB * 60 / base.bpm;
        const p = { ...base, bars, drop, sizes: t.sizes, gapBeats: t.gap_beats, hpTo: t.hp_to, pitchUp: t.pitchUp };
        if (!(deck.sourceTimeAt && Number.isFinite(deck.sourceTimeAt(when))) && t.src_at != null) { p.srcAt = t.src_at; p.srcBeat = t.src_beat; }
        return perform(ctx, t.name, deck, when, p);
    }
    case 'vocal_chop':
    case 'word_cut':
        return perform(ctx, t.name, deck, when, { ...base, hook: hook || undefined, pattern: t.pattern, repeat: t.repeat });
    case 'acapella':
        return hook ? perform(ctx, 'acapella', deck, when, { ...base, hook, bars: t.bars || 8, semitones: t.key_shift || 0 }) : null;   // HOOK(B6)
    default: {
        // the in-track tricks: their fields are perform's params
        const p = { ...t, ...base };
        delete p.name; delete p.at; delete p.why; delete p.land; delete p.hook;
        if (t.name === 'noise_riser' && t.land != null && deck.contextTimeAt) p.drop = deck.contextTimeAt(t.land);
        return perform(ctx, t.name, deck, when, p);
    }
    }
}

root.DJTricks = {
    BPB, GATE_RAMP, EDGE, EDGE_IN, FADER, MOTOR_RAMP, PATTERNS, PATTERN_NAMES, CHOPS, CHOP_NAMES, MAX_RATE, SCRIBBLE_TURNS, HYDRO,
    readAt, cycleSec, delayLine, scratchPattern, scratchAt, scratchStats, humanize, backspinProgram, renderScratch, findScratchSample, musicRms,
    JUGGLES, JUGGLE_NAMES, renderJuggle,
    loopRollPlan, rollFilterPoints, renderLoopRoll, renderChops, stretch, renderAcapella,
    play, duck, scratch, loopRoll, vocalChop, acapella, fromPlan,
    SLICES, SLICE_NAMES, renderSlicer, renderNoiseRiser, createInsert, perform, performPlanned, TRICK_NAMES,
};
})(typeof window !== 'undefined' ? window : globalThis);
