/* Resident DJ performance tricks: scratches, loop rolls, vocal chops and
 * acapella layers, rendered ahead into a buffer and played on exact context
 * times. Self-contained (no outside names); works on an AudioContext and an
 * OfflineAudioContext. Served as /dj/assets/dj_tricks.js; documented in
 * dj_tricks.md next to it.
 *
 * Every trick is pure maths on a source (an AudioBuffer, or
 * {channels: [Float32Array...], sampleRate}) and the beat length at the set
 * tempo: render* gives the trick's audio, plan* its timing; play() puts that
 * audio on the context clock, its first sample on the sample nearest `when`.
 * Grid times inside a trick are placed on the sample nearest their exact
 * context time (counted from the context's sample 0, not from the buffer's
 * start), so a trick and a deck scheduled on the same times line up to the
 * sample. Source positions are read with a cubic (fast: a windowed sinc)
 * interpolator, so any sample rate and any record speed work. */
(function (root) {
'use strict';

const BPB = 4;                 // beats per bar
const GATE_RAMP = 0.0015;      // seconds a crossfader cut takes (no click)
const EDGE = 0.002;            // seconds a slice fades out at its end (no click)
const EDGE_IN = 0.001;         // ... and in at its start: short, so a kick's attack stays on its sample
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));

// ── reading a source ─────────────────────────────────────────────────────
/** {channels, sampleRate, length} of an AudioBuffer or a plain object. */
function source(src) {
    if (!src) throw new Error('DJTricks: no source');
    if (src.channels) return { channels: src.channels, sampleRate: src.sampleRate, length: src.channels[0].length };
    const channels = [];
    for (let c = 0; c < src.numberOfChannels; c++) channels.push(src.getChannelData(c));
    return { channels, sampleRate: src.sampleRate, length: src.length };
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
//
// A pattern is a cycle of strokes [to, length, fader, shape]:
//  to      where the stroke ends, a fraction of the reach (0 = the cue)
//  length  16th notes, or {sec: s} (a fixed hand time, e.g. a stab), or
//          {fill: n} (until the cycle is n 16ths long: back on the grid)
//  fader   1 open, 0 shut, a list of [from, to] fractions of the stroke where
//          it is open, or a function (stroke seconds) -> such a list
//  shape   'hand' (default: speed rises and falls, zero at the turns) or
//          'release' (let go: up to motor speed in 30 ms, then 1.0x)
// Every cycle ends back on the cue.
const MOTOR_RAMP = 0.03;          // a released record reaches motor speed in this long
const FADER = {
    clickSec: 0.028,              // a flare click (shut) lasts this long (20-35 ms measured)
    tapSec: 0.045,                // a transformer tap is open this long (25-50 ms)
    crabTapSec: 0.016,            // a crab finger tap (12-20 ms) ...
    crabGapSec: 0.03,             // ... every 30 ms (25-35 ms)
};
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
const crabBursts = bursts => dur => {
    const out = [];
    for (let b = 0; b < bursts; b++) {
        const t0 = b * dur / bursts;
        for (let i = 0; i < 4; i++) out.push([t0 + i * FADER.crabGapSec, t0 + i * FADER.crabGapSec + FADER.crabTapSec]);
    }
    return secs(dur, out);
};
const PATTERNS = {
    // push 1/8, pull 1/8, fader open: both directions heard, 2 sounds a beat ("wika-wika")
    baby: [[1, 2, 1], [0, 2, 1]],
    // the push heard, the pull silent: 1 sound a beat
    forward: [[1, 2, 1], [0, 2, 0]],
    // the pull heard (the word reversed), the push silent
    backward: [[1, 2, 0], [0, 2, 1]],
    // let the word play at motor speed for an 1/8, pull back fast and silent
    release: [[1, 2, 1, 'release'], [0, 2, 0]],
    // fast baby on 16ths over 0.6 of the reach, the fader shut for the last 40% before each turn
    chirp: [[0.6, 1, [[0, 0.6]]], [0, 1, [[0, 0.6]]]],
    // slow drag, a beat each way, the fader tapped open on every 16th
    transformer: [[1, 4, transformerTaps(4)], [0, 4, transformerTaps(4)]],
    // push 1/8, the pull torn in two: half back, a short hold, the rest
    tear: [[1, 2, 1], [0.5, 0.85, 1], [0.5, 0.3, 1], [0, 0.85, 1]],
    // a very fast push over half the reach (75 ms, 3-5x), only it heard, then silent
    stab: [[0.5, { sec: 0.075 }, 1], [0, { fill: 4 }, 0]],
    // one-click flare: the fader starts open and clicks shut once a stroke
    flare1: [[1, 2, flareClicks(1)], [0, 2, flareClicks(1)]],
    // two-click flare: a beat each way, two clicks a stroke (3 sounds a stroke)
    flare: [[1, 4, flareClicks(2)], [0, 4, flareClicks(2)]],
    // crab: a beat-long push, a burst of four finger taps on each 8th; silent return
    crab: [[1, 4, crabBursts(2)], [0, 4, 0]],
};
const PATTERN_NAMES = Object.keys(PATTERNS);
const REACH_DEFAULT = 0.35;       // audio seconds of a full push when the sample's length is not known
const MAX_RATE = 5;               // no stroke spins the record faster than this

/** A scratch of `beats` beats at `beatSec` seconds a beat. `names`: one
 * pattern name, or a routine: a list of names (equal shares of the beats)
 * or of [name, beats] pairs. opts.reach: audio seconds of a full push
 * (default: opts.sampleLen, the word's length, 0.06..0.5 s). Returns {dur,
 * strokes, gates, beats, beatSec, names}; positions are audio seconds from
 * the cue, times seconds from the scratch's start. Ends on the cue. */
function scratchPattern(names, beatSec, beats, opts) {
    const o = opts || {}, u = beatSec / 4, total = Math.max(1, Math.round(beats * 4));
    let list = (Array.isArray(names) ? names : [names]).map(x => (Array.isArray(x) ? [x[0], x[1] * 4] : [x, null]));
    list = list.map(([n, s]) => [PATTERNS[n] ? n : 'baby', s]);
    const fixed = list.reduce((a, [, s]) => a + (s || 0), 0), free = list.filter(([, s]) => !s).length;
    const reach0 = o.reach || clamp(o.sampleLen || REACH_DEFAULT, 0.06, 0.5);
    const strokes = [], gates = [];
    let t = 0, pos = 0, used = 0;
    list.forEach(([name, s16], li) => {
        let want = s16 != null ? Math.round(s16) : Math.round((total - fixed) / Math.max(1, free));
        if (li === list.length - 1) want = total - used;
        want = Math.max(0, Math.min(want, total - used));
        const cycle = PATTERNS[name];
        // stroke durations of one cycle, in 16ths
        const lens = [];
        let acc = 0;
        for (const st of cycle) {
            const L = st[1];
            const l = typeof L === 'number' ? L : L.sec != null ? L.sec / u : Math.max(0.1, L.fill - acc);
            lens.push(l); acc += l;
        }
        const clen = acc;
        // the reach this pattern can take without spinning past MAX_RATE
        let reach = reach0;
        cycle.forEach((st, i) => {
            const prev = i ? cycle[i - 1][0] : 0, d = Math.abs(st[0] - prev) * reach, dur = lens[i] * u;
            const peak = st[3] === 'release' ? 1 : Math.PI / 2 * d / dur;
            if (peak > MAX_RATE) reach *= MAX_RATE / peak;
        });
        let left = want;
        while (left > 1e-9) {
            const take = Math.min(clen, left);
            let inCycle = 0;
            for (let i = 0; i < cycle.length; i++) {
                if (inCycle >= take - 1e-9) break;
                const [frac, , gate, shape] = cycle[i];
                const l = Math.min(lens[i], take - inCycle), dur = l * u;
                const last = inCycle + l >= take - 1e-9;     // a cut-short cycle still goes home
                let to = last ? 0 : frac * reach;
                if (shape === 'release' && !last) to = pos + Math.max(0, dur - MOTOR_RAMP / 2);   // 1.0x after the ramp
                strokes.push({ t0: t, dur, from: pos, to, name, shape: shape === 'release' && !last ? 'release' : 'hand' });
                const g = typeof gate === 'function' ? gate(dur) : gate;
                if (g === 1) gates.push([t, t + dur]);
                else if (Array.isArray(g)) for (const [a, b] of g) gates.push([t + a * dur, t + b * dur]);
                t += dur; pos = to; inCycle += l;
            }
            left -= take;
        }
        used += want;
    });
    gates.sort((a, b) => a[0] - b[0]);
    const merged = [];
    for (const g of gates) {
        const m = merged[merged.length - 1];
        if (m && g[0] <= m[1] + 1e-9) m[1] = Math.max(m[1], g[1]); else merged.push(g.slice());
    }
    return { dur: t, strokes, gates: merged, beats: total / 4, beatSec, names: list.map(x => x[0]) };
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

/** The scratch as audio: the source read at the pattern's record positions
 * from file second `cue` on, at sample rate `sr`, its first sample on the
 * sample nearest context time `when`. Vinyl: a slow record is quiet and dull
 * (gain ~ sqrt(speed), a low-pass near 4 kHz x speed), which also hides the
 * turns; opts.vinyl = false turns both off (tests). opts.level: gain. */
function renderScratch(src, cue, pattern, sr, when, opts) {
    const s = source(src), o = opts || {}, level = o.level == null ? 1 : o.level, vinyl = o.vinyl !== false;
    const k0 = sampleOf(when || 0, sr), off = k0 / sr - (when || 0);
    const n = Math.max(1, Math.round(pattern.dur * sr)), out = s.channels.map(() => new Float32Array(n));
    const ssr = s.sampleRate, lp = s.channels.map(() => 0);
    for (let k = 0; k < n; k++) {
        const a = scratchAt(pattern, k / sr + off), speed = Math.abs(a.rate);
        const g = level * a.gate * (vinyl ? Math.min(1, Math.sqrt(speed / 0.35)) : 1);
        const p = (cue + a.pos) * ssr;
        // the low-pass runs on every sample (its state must follow the record), cheap: one pole
        const fc = clamp(4000 * speed, 300, 18000), alpha = vinyl ? 1 - Math.exp(-2 * Math.PI * fc / sr) : 1;
        for (let c = 0; c < out.length; c++) {
            const v = g > 0 || vinyl ? readAt(s.channels[c], p, a.rate * ssr / sr) : 0;
            lp[c] += alpha * (v - lp[c]);
            out[c][k] = g * lp[c];
        }
    }
    return { channels: out, sampleRate: sr, start: k0 / sr, pattern };
}
/** A short scratchable sample near [from, to] file seconds: an attack that
 * stands out (a vocal word, a stab, a snare) with a body after it that dies
 * away. `beats` (optional, file seconds) favour attacks on a beat. Returns
 * {cue, len, score, kind: 'stab' | 'hit'} or null. Cheap: 5 ms frames. */
function findScratchSample(src, from, to, beats) {
    const s = source(src), sr = s.sampleRate, hop = Math.round(0.005 * sr);
    const a = Math.max(0, Math.floor(from * sr)), b = Math.min(s.length, Math.ceil(to * sr));
    const nf = Math.floor((b - a) / hop);
    if (nf < 20) return null;
    const env = new Float32Array(nf), hi = new Float32Array(nf);
    for (let i = 0; i < nf; i++) {
        let e = 0, h = 0, prev = 0;
        for (let k = a + i * hop; k < a + (i + 1) * hop; k++) {
            let v = 0;
            for (const ch of s.channels) v += ch[k];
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
    for (let k = Math.max(step, k0 - hop); k < Math.min(s.length - step, k0 + 2 * hop); k += step) {
        let e1 = 0, e0 = 0;
        for (let j = 0; j < step; j++) { const v = s.channels[0][k + j], w = s.channels[0][k - step + j]; e1 += v * v; e0 += w * w; }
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
 * stage's start (slip roll: the track runs on underneath), each repeat on the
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
    stages.forEach((st, si) => {
        const from = at(st.fromBeat);                    // file second captured for this stage
        const reps = Math.round((st.toBeat - st.fromBeat) / st.size);
        for (let r = 0; r < reps; r++) {
            const a = sampleOf(when + (st.fromBeat + r * st.size) * beatSec, sr) - k0;
            const b = sampleOf(when + (st.fromBeat + (r + 1) * st.size) * beatSec, sr) - k0;
            onsets.push(a);
            const len = b - a, fade = Math.min(edge, len >> 2), fadeIn = Math.min(edgeIn, len >> 3);
            for (let k = 0; k < len; k++) {
                const env = gains[si] * Math.min(1, (k + 1) / fadeIn, (len - k) / fade);
                const p = (from + k / sr) * ssr;
                for (let c = 0; c < out.length; c++) out[c][a + k] = env * readAt(s.channels[c], p, ssr / sr);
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
                for (let c = 0; c < out.length; c++) out[c][a + k] += env * readAt(s.channels[c], p, ssr / sr);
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
    const a = Math.max(0, Math.floor(hook.start * ssr)), len = Math.min(s.length - a, Math.ceil(hookBeats * hookBeat * ssr) + 2);
    const piece = s.channels.map(c => c.subarray(a, a + len));
    const st = stretch(piece, bpm / hookBpm);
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
            const p = k * ssr / sr;
            for (let c = 0; c < out.length; c++) out[c][i] = env * readAt(st[c], p, ssr / sr);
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
 * GATE_RAMP edges that finish on t0 and start on t1: the loop roll replaces
 * the deck, the deck is back on the drop sample. Leaves the value 1 after t1. */
function duck(param, t0, t1, level) {
    const lv = level == null ? 1 : level;
    param.setValueAtTime(lv, t0 - GATE_RAMP);
    param.linearRampToValueAtTime(0, t0);
    param.setValueAtTime(0, t1);
    param.linearRampToValueAtTime(lv, t1 + GATE_RAMP);
}

// ── one call per trick: render + play ────────────────────────────────────
/** Scratch `src` at file second `cue` from context time `when` for `beats`
 * beats at `bpm`. opts: pattern (name or list), level, sampleLen, reach. */
function scratch(ctx, dest, src, cue, when, bpm, beats, opts) {
    const o = opts || {}, p = scratchPattern(o.pattern || 'baby', 60 / bpm, beats, o);
    const r = renderScratch(src, cue, p, ctx.sampleRate, when, o);
    const h = play(ctx, dest, r, { gain: 1 });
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
        return acapella(ctx, dest, hs, hook, t.hook.bpm || bpm, when, bpm, t.bars || 8, { level: t.level });
    default: return null;
    }
}

root.DJTricks = {
    BPB, GATE_RAMP, EDGE, EDGE_IN, FADER, MOTOR_RAMP, PATTERNS, PATTERN_NAMES, CHOPS, CHOP_NAMES,
    readAt, scratchPattern, scratchAt, renderScratch, findScratchSample,
    loopRollPlan, rollFilterPoints, renderLoopRoll, renderChops, stretch, renderAcapella,
    play, duck, scratch, loopRoll, vocalChop, acapella, fromPlan,
};
})(typeof window !== 'undefined' ? window : globalThis);
