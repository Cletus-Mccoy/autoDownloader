/* Resident DJ: the maths of mixing.
 *
 * No DOM and no audio nodes in here, so every number the engine acts on can be
 * checked in a test page (app/tests/js/dj_core_test.html). The engine
 * (dj_engine.js) reads the clocks and moves the knobs; this file decides where
 * the beats are, how fast each deck runs and what every knob does per bar.
 *
 * Units: "pos" is seconds into a track (its own timeline, what
 * HTMLAudioElement.currentTime reports), "t" is AudioContext time, a "phase"
 * is a fractional beat index into a track's beat grid, a "bar" counts
 * downbeats from the start of a transition.
 */
(function (root) {
'use strict';

const BEATS_PER_BAR = 4;
/** Loop techniques and what they are without their loop (skip, or no recorder). */
const ECHO_OUT_SEND = 0.6, ECHO_OUT_DRY = 0.5;     // echo_out: send at the drop, dry under the tail (levels.py ECHO_OUT_DRY)
const LOOP_BASE = { loop_blend: 'blend', loop_bass: 'bass_swap' };
/** FX techniques: the outgoing track leaves through an effect (spun back,
 * braked to a stop, thrown into an echo or a reverb) or the incoming one is
 * scratched in, and the incoming track drops on the next downbeat. Like a
 * cut they need no shared grid. */
const FX_TECHNIQUES = ['spinback', 'brake', 'echo_throw', 'scratch_in', 'reverb_wash'];
/** segue: full songs (classical, jazz, rock, ballads, live): the outgoing plays
 * to its natural end, the incoming follows after a gap (bars 0) or over a
 * crossfade in seconds; no beat grid, no tempo lock, both at their own speed. */
// moves through the beatless parts (rulebook 8b): no shared grid, both decks at their own tempo,
// run by the engine like a segue that starts on the outgoing's mix point
const BREAKDOWN_TECHNIQUES = ['drop_in', 'breakdown_swap'];
const TECHNIQUES = ['blend', 'bass_swap', 'filter', 'echo_out', 'cut', 'loop_blend', 'loop_bass', 'chop', 'segue'].concat(BREAKDOWN_TECHNIQUES, FX_TECHNIQUES);
/** A window the engine runs on the clock in seconds (segueTick), not on a shared grid. */
const isSegueLike = technique => technique === 'segue' || BREAKDOWN_TECHNIQUES.indexOf(technique) >= 0;
const SEGUE_GAP = 1.5;         // seconds of silence between two songs (bars 0)
const DROP_FADE = 0.006;       // a drop-in's outgoing ramps out over this (s), ending on mix_out: its own drop comes back there
const isFx = technique => FX_TECHNIQUES.indexOf(technique) >= 0;
const KILL_DB = -26;           // a "killed" EQ band: low enough to vanish under the other deck
const HP_OFF = 10;             // highpass this low lets everything through
const LP_OFF = 22000;          // lowpass this high lets everything through
const MAX_RATE_DEV = 0.12;     // never stretch a track more than 12%: it starts to sound wrong
const LEAVE_RATE_DEV = 0.06;   // ... and a track that leaves alone is not hurried or held back by more than 6%
const DEFAULT_REPLAY_GAIN = -7;
// Deck trim target for a track's loud part (analysis `energy`: dBFS of its loud
// bars). Replay gain measures the whole track, intros and breakdowns included, so
// two tracks' grooves could meet up to 6 dB apart; trimming the loud parts to one
// level makes a bass swap or a blend change the sound, not the loudness.
const LOUD_TARGET_DB = -20;
const ATTACK_GRID_VERSION = 4;  // analysis version from which a grid's beats sit on the hits' attacks

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const dbToGain = db => Math.pow(10, db / 20);

// ── beat grids ────────────────────────────────────────────────────────────
/** Index of the last value <= x, -1 when x is before the first. */
function floorIndex(arr, x) {
    let lo = 0, hi = arr.length - 1, ans = -1;
    while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (arr[mid] <= x) { ans = mid; lo = mid + 1; } else hi = mid - 1;
    }
    return ans;
}

const TEMPO_WINDOW = 8;        // beats the local tempo is fitted over (the beat model has 20 ms frames)
const EDGE_WINDOW = 32;        // beats the tempo past either end of a grid is fitted over (a long lever)

/** Local beat length at beat `i`: the least-squares slope of beat time
 * against beat index over about TEMPO_WINDOW beats around it. One interval
 * is only good to a frame (20 ms, ~4% of a beat at 128 bpm); the slope over 8
 * beats is good to a fraction of a percent. Near the ends the window slides
 * inwards. `window` beats: TEMPO_WINDOW, or EDGE_WINDOW to carry a grid on
 * past its ends, where a small tempo error adds up beat after beat. */
function localBeatLength(beats, i, window = TEMPO_WINDOW) {
    const n = beats.length;
    if (n < 2) return NaN;
    const w = Math.min(n - 1, window);
    const lo = clamp(Math.round(i) - (w >> 1), 0, n - 1 - w);
    let sx = 0, sy = 0, sxx = 0, sxy = 0;
    for (let k = lo; k <= lo + w; k++) { const x = k - lo; sx += x; sy += beats[k]; sxx += x * x; sxy += x * beats[k]; }
    const m = w + 1;
    return (m * sxy - sx * sy) / (m * sxx - sx * sx);
}

/** Fractional beat index at `pos`. Linear between beats; before the first and
 * after the last beat the local tempo carries on (fitted over the edge beats,
 * not the single edge interval, which may be a missed beat), so a deck that
 * started a little early (or runs into a beatless outro) still has a phase. */
function beatPhase(beats, pos) {
    const n = beats.length;
    if (n < 2) return NaN;
    if (pos < beats[0]) return (pos - beats[0]) / localBeatLength(beats, 0, EDGE_WINDOW);
    if (pos >= beats[n - 1]) return n - 1 + (pos - beats[n - 1]) / localBeatLength(beats, n - 1, EDGE_WINDOW);
    const i = clamp(floorIndex(beats, pos), 0, n - 2);
    return i + (pos - beats[i]) / (beats[i + 1] - beats[i]);
}

/** Inverse of beatPhase. */
function posAtPhase(beats, phase) {
    const n = beats.length;
    if (n < 2) return NaN;
    if (phase < 0) return beats[0] + phase * localBeatLength(beats, 0, EDGE_WINDOW);
    if (phase >= n - 1) return beats[n - 1] + (phase - (n - 1)) * localBeatLength(beats, n - 1, EDGE_WINDOW);
    const i = clamp(Math.floor(phase), 0, n - 2);
    return beats[i] + (phase - i) * (beats[i + 1] - beats[i]);
}

/** Seconds per beat around `pos` (track time): the local tempo, robust to
 * frame jitter and to the ends of the grid. */
function beatLength(beats, pos) {
    const n = beats.length;
    if (n < 2) return NaN;
    if (pos < beats[0]) return localBeatLength(beats, 0, EDGE_WINDOW);
    if (pos >= beats[n - 1]) return localBeatLength(beats, n - 1, EDGE_WINDOW);
    return localBeatLength(beats, beatPhase(beats, pos));
}

const median = xs => { const s = xs.slice().sort((a, b) => a - b), m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };

const EXTRA_BEAT = 0.6;        // an interval shorter than this many local beats holds a beat the model made up
const OFF_GRID = 0.15;         // a beat this far off whole beats on both sides is one too (20 ms frames are ~0.04)

/** The usual beat length around each interval: the median over about 16
 * intervals either side of the ones that look like one beat (within
 * 0.6-1.5x the median of the whole grid), so a run of made-up beats in an
 * intro or a stretch of missed ones cannot pull it off. */
function localPeriods(beats) {
    const iv = [];
    for (let i = 1; i < beats.length; i++) iv.push(beats[i] - beats[i - 1]);
    const all = median(iv);
    const plain = iv.map(x => (x >= EXTRA_BEAT * all && x <= 1.5 * all ? x : NaN));
    return iv.map((_, i) => {
        const near = plain.slice(Math.max(0, i - 16), i + 17).filter(Number.isFinite);
        return near.length >= 4 ? median(near) : all;
    });
}

/** A beat grid without the beats the model made up. Real intros have them
 * (hi-hats, a vocal chop: 0.08-0.26 s after a real beat), and every one
 * shifts the phase map a whole beat, so the lock clamps and the mix falls
 * apart. Beats closer than EXTRA_BEAT of a beat to a neighbour, and beats
 * well off the beat on both sides (one made up next to a missed one), are
 * contested; each run of contested beats is resolved between the clean
 * beats either side: keep the subset whose intervals are closest to whole
 * beats, every interval at least EXTRA_BEAT long, a missed beat (an interval
 * of two) costing a little and a dropped beat a little, so a real beat is
 * only given up for a much better fit. Holes are filled afterwards. */
function dropExtraBeats(beats) {
    const n = beats.length;
    if (n < 4) return beats.slice();
    const period = localPeriods(beats);                   // period[i]: around the interval beats[i] -> beats[i + 1]
    const T = i => period[clamp(i, 0, n - 2)];
    const g = i => (beats[i + 1] - beats[i]) / T(i);     // interval i in local beats
    const offGrid = i => Math.abs(g(i) - Math.round(g(i))) > OFF_GRID;
    const contested = beats.map((_, i) => (i > 0 && g(i - 1) < EXTRA_BEAT) || (i < n - 1 && g(i) < EXTRA_BEAT)
        || (i > 0 && i < n - 1 && offGrid(i - 1) && offGrid(i)));
    if (!contested.some(Boolean)) return beats.slice();
    const DROP = 0.3, HOLE = 0.5, FIT = 12;
    const keep = contested.map(c => !c);
    for (let i = 0; i < n; i++) {
        if (!contested[i]) continue;
        let j = i;
        while (j + 1 < n && contested[j + 1]) j++;
        // nodes: the clean beat before the run, the run, the clean beat after it
        const nodes = [];
        if (i > 0) nodes.push(i - 1);
        for (let k = i; k <= j; k++) nodes.push(k);
        if (j < n - 1) nodes.push(j + 1);
        const anchoredStart = i > 0, anchoredEnd = j < n - 1;
        const cost = new Array(nodes.length).fill(Infinity), from = new Array(nodes.length).fill(-1);
        for (let a = 0; a < nodes.length; a++) {
            const start = anchoredStart ? (a === 0 ? 0 : Infinity) : a * DROP;   // without a clean beat before: start anywhere
            if (start < cost[a]) { cost[a] = start; from[a] = -1; }
            if (!Number.isFinite(cost[a])) continue;
            for (let b = a + 1; b < nodes.length; b++) {
                const span = (beats[nodes[b]] - beats[nodes[a]]) / T(nodes[a]);
                if (span < EXTRA_BEAT) continue;
                const whole = Math.max(1, Math.round(span));
                const c = cost[a] + FIT * (span - whole) ** 2 + HOLE * (whole - 1) + DROP * (b - a - 1);
                if (c < cost[b]) { cost[b] = c; from[b] = a; }
            }
        }
        let best = -1, bestCost = Infinity;
        for (let b = 0; b < nodes.length; b++) {
            if (anchoredEnd && b !== nodes.length - 1) continue;
            const c = cost[b] + (anchoredEnd ? 0 : (nodes.length - 1 - b) * DROP);
            if (c < bestCost) { bestCost = c; best = b; }
        }
        for (let b = best; b >= 0; b = from[b]) keep[nodes[b]] = true;
        i = j;
    }
    return beats.filter((_, i) => keep[i]);
}

/** A beat grid with its holes filled: an interval longer than 1.5x the local
 * median beat (a beat the model missed) gets evenly spaced beats put back in,
 * so the phase map does not slow to half speed over it. */
function fillBeatGaps(beats) {
    const n = beats.length;
    if (n < 3) return beats.slice();
    const iv = [];
    for (let i = 1; i < n; i++) iv.push(beats[i] - beats[i - 1]);
    const out = [beats[0]];
    for (let i = 0; i < iv.length; i++) {
        const med = median(iv.slice(Math.max(0, i - 8), i + 9));
        const parts = iv[i] > 1.5 * med ? Math.max(2, Math.round(iv[i] / med)) : 1;
        for (let k = 1; k < parts; k++) out.push(beats[i] + iv[i] * k / parts);
        out.push(beats[i + 1]);
    }
    return out;
}

/** Beat times with the frame jitter taken out: each beat moved onto the
 * least-squares line through the beats around it (about 8). A steady track
 * comes out steady, a slow tempo change is still followed, and the phase map
 * no longer jumps back and forth by a frame every beat. */
function smoothBeats(beats) {
    const n = beats.length;
    if (n <= 3) return beats.slice();
    const w = Math.min(n - 1, TEMPO_WINDOW);
    return beats.map((_, i) => {
        const lo = clamp(i - (w >> 1), 0, n - 1 - w);
        let sx = 0, sy = 0, sxx = 0, sxy = 0;
        for (let k = lo; k <= lo + w; k++) { sx += k; sy += beats[k]; sxx += k * k; sxy += k * beats[k]; }
        const m = w + 1, slope = (m * sxy - sx * sy) / (m * sxx - sx * sx);
        return (sy - slope * sx) / m + slope * i;
    });
}

/** Downbeats as beat indices into the (filled) grid, holes filled with the
 * usual bar length and carried on to the last beat, then read back from the
 * (smoothed) beats: every downbeat sits exactly on a beat, so bars stay whole. */
function downbeatIndices(filled, downbeats) {
    const idx = [];
    for (const d of downbeats) {
        const i = clamp(Math.round(beatPhase(filled, d)), 0, filled.length - 1);
        if (Math.abs(filled[i] - d) < 0.25 * beatLength(filled, d) && (!idx.length || i > idx[idx.length - 1])) idx.push(i);
    }
    if (idx.length < 2) return idx;
    const steps = [];
    for (let k = 1; k < idx.length; k++) steps.push(idx[k] - idx[k - 1]);
    const bar = Math.max(1, Math.round(median(steps)));
    // A downbeat the model put on a made-up beat (or one off by a beat) breaks
    // the bars on both sides while its neighbours agree: drop it, the bar
    // filling below puts the right one back.
    const offBar = (x, y) => (y - x) % bar !== 0;
    for (let k = 0; k < idx.length && idx.length > 2; k++) {
        const prev = idx[k - 1], next = idx[k + 1], cur = idx[k];
        const lone = k === 0 ? offBar(cur, next) && !offBar(next, idx[k + 2])
            : k === idx.length - 1 ? offBar(prev, cur) && !offBar(idx[k - 2], prev)
            : offBar(prev, cur) && offBar(cur, next) && !offBar(prev, next);
        if (lone) idx.splice(k--, 1);
    }
    const out = [idx[0]];
    for (let k = 1; k < idx.length; k++) {
        while (idx[k] - out[out.length - 1] > 1.5 * bar) out.push(out[out.length - 1] + bar);
        out.push(idx[k]);
    }
    while (out[out.length - 1] + bar < filled.length) out.push(out[out.length - 1] + bar);
    return out;
}

/** A grid the engine can always rely on: at least two beats and downbeats.
 * A track without analysis gets a straight grid from its bpm, starting at
 * play_from (the planner only picks analysed tracks, so this is the fallback
 * for a track whose analysis could not be fetched). */
function normalizeGrid(analysis, track) {
    const a = analysis || {};
    const bpm = a.bpm || (track && track.bpm) || 120;
    let beats = Array.isArray(a.beats) ? a.beats.slice() : [];
    let downbeats = Array.isArray(a.downbeats) ? a.downbeats.slice() : [];
    const duration = a.duration || (track && track.duration) || 600;
    if (beats.length < 2) {
        const start = (track && track.play_from) || a.mix_in || 0;
        const step = 60 / bpm;
        beats = [];
        for (let p = start % step; p < duration + step; p += step) beats.push(p);
        downbeats = [];
    } else {
        const filled = fillBeatGaps(dropExtraBeats(beats));
        const idx = downbeatIndices(filled, downbeats);
        beats = smoothBeats(filled);
        if (idx.length >= 2) downbeats = idx.map(i => beats[i]);
    }
    if (downbeats.length < 2) {
        const start = (track && track.play_from) || beats[0];
        const i0 = clamp(Math.round(beatPhase(beats, start)), 0, beats.length - 1) % BEATS_PER_BAR;
        downbeats = beats.filter((_, i) => i % BEATS_PER_BAR === i0);
        if (downbeats.length < 2) downbeats = [beats[0], posAtPhase(beats, BEATS_PER_BAR)];
    }
    const barSeconds = a.bar_seconds || (BEATS_PER_BAR * 60 / bpm);
    return {
        bpm, beats, downbeats, barSeconds, duration,
        phrases: Array.isArray(a.phrases) && a.phrases.length ? a.phrases : downbeats.filter((_, i) => i % 8 === 0),
        replayGain: typeof a.energy === 'number' && a.energy > -60 ? LOUD_TARGET_DB - a.energy
            : typeof a.replay_gain === 'number' ? a.replay_gain : DEFAULT_REPLAY_GAIN,
        camelot: a.camelot || (track && track.camelot) || null,
        key: a.key ? `${a.key}${a.scale === 'minor' ? 'm' : ''}` : null,
        synthetic: !(analysis && Array.isArray(analysis.beats) && analysis.beats.length >= 2),
        // analysis v4 and later put every beat on its hit's attack (the same
        // measurement the kick timing tests use): the grid is where the kick
        // sounds, nothing needs to be guessed on top of it. Only when the kick lock
        // held (grid_confidence > 0, error within 3 ms): a fallback grid (swung
        // hip hop, soft house kicks) keeps the heard correction.
        onAttack: (a.version || 0) >= ATTACK_GRID_VERSION && Array.isArray(a.beats) && a.beats.length >= 2
            && (a.grid_confidence || 0) > 0 && !(typeof a.grid_error_ms === 'number' && a.grid_error_ms > 3),
        // v4 and later: each beat block sits on its kicks by the template (lagscope, within ~0.1 ms) even when
        // grid_error_ms is high; the engine's own kick detector reads those -3..+35 ms off, so it adds nothing
        kickMeasured: (a.version || 0) >= ATTACK_GRID_VERSION && Array.isArray(a.beats) && a.beats.length >= 2,
    };
}

/** The downbeat nearest to `pos`. The planner moves mix_out of long tracks to
 * play_from + N bars, which is near a downbeat but not on the analysed grid;
 * snapping puts it back on the grid (and absorbs float noise). */
function snapToDownbeat(downbeats, pos) {
    return posAtPhase(downbeats, Math.round(beatPhase(downbeats, pos)));
}

/** Where a record that starts without a mix (a record that follows one that ran
 * out or would not play) begins: at its own start, the way a DJ drops the
 * needle at the record's start. The planner's play_from when it is a short lead
 * at the file start (OPEN_LEAD seconds or less, played as it is: never snapped to
 * a downbeat, which before the first downbeat lands before the file start), else
 * second 0: a mix-in, a late entry or a drop in the body is where a record is
 * mixed INTO, never where a record starts unmixed (the listener 12-23: "starting your dj set half
 * way a song"). */
const OPEN_LEAD = 2.0;
function openingPoint(entry) {
    const p = Number(entry && entry.play_from);
    return Number.isFinite(p) && p > 0 && p <= OPEN_LEAD ? p : 0;
}

/** The position `bars` downbeats after (or before, when negative) `pos`. */
function barsFrom(downbeats, pos, bars) {
    return posAtPhase(downbeats, beatPhase(downbeats, pos) + bars);
}

/** Where a skip mixes out: the next phrase start if one comes within
 * `phraseBars` bars (a skip should not wait long), else the next downbeat,
 * never sooner than `minPos`. */
function skipPoint(grid, minPos, phraseBars = 4) {
    const barPh = Math.ceil(beatPhase(grid.downbeats, minPos) - 1e-6);
    const nextDown = posAtPhase(grid.downbeats, barPh);
    const pi = floorIndex(grid.phrases, minPos - 1e-6) + 1;
    if (pi < grid.phrases.length) {
        const phrase = grid.phrases[pi];
        if (phrase >= minPos && beatPhase(grid.downbeats, phrase) - barPh <= phraseBars + 1e-6) return snapToDownbeat(grid.downbeats, phrase);
    }
    return nextDown;
}

// ── tempo ─────────────────────────────────────────────────────────────────
const clampRate = r => clamp(r, 1 - MAX_RATE_DEV, 1 + MAX_RATE_DEV);
/** The rate a track leaves at when nothing of the next one is heard with it (an FX exit, a cut): its tempo meets
 * the next one's (or its half or double, so an echo still falls on the beat) only where that is a nudge. Clamped
 * instead, a hip hop song at 84 on its way to rock at 174 ran up to 1.12 over its last bars (2026-12-26). */
const leaveRate = r => { const k = [1, 2, 0.5].find(m => Math.abs(r / m - 1) <= LEAVE_RATE_DEV); return k ? r / k : 1; };

/** The transition the engine actually runs. The planner's when it fits both
 * tracks; after a dropped track it may not, then pick a tempo both reach
 * within 8%, else cut (one bar; the outgoing deck goes silent at once, so its
 * stretch does not matter). */
function repairTransition(planned, aBpm, bBpm) {
    const p = Object.assign({ bars: 16, technique: 'blend', tempo: aBpm }, planned || {});
    const fits = tempo => Math.abs(tempo / aBpm - 1) <= 0.08 && Math.abs(tempo / bBpm - 1) <= 0.08;
    // a technique this engine does not know (a newer planner) plays as a cut
    if (TECHNIQUES.indexOf(p.technique) < 0) return Object.assign({}, p, { technique: 'cut', bars: 1, tempo: fits(p.tempo) ? p.tempo : bBpm });
    if (p.technique === 'cut') return Object.assign({}, p, { tempo: fits(p.tempo) ? p.tempo : bBpm });
    if (p.technique === 'segue') return Object.assign({}, p, { bars: clamp(Math.round(p.bars) || 0, 0, 32), tempo: bBpm });
    if (p.technique === 'drop_in') return Object.assign({}, p, { bars: 1, tempo: bBpm });
    if (p.technique === 'breakdown_swap') return Object.assign({}, p, { bars: clamp(Math.round((planned && planned.bars) || 4), 1, 16), tempo: bBpm });
    if (isFx(p.technique)) return Object.assign({}, p, { bars: clamp(Math.round(p.bars) || 1, 1, 8), tempo: fits(p.tempo) ? p.tempo : bBpm });
    for (const tempo of [p.tempo, aBpm, bBpm, (aBpm + bBpm) / 2]) {
        if (tempo && fits(tempo)) return Object.assign({}, p, { tempo });
    }
    return Object.assign({}, p, { technique: 'cut', bars: 1, tempo: bBpm });
}

/** A short version of the planned transition for the Skip button: 4-8 bars, a cut stays a cut. */
function skipTransition(planned) {
    const p = Object.assign({ bars: 8, technique: 'blend' }, planned || {});
    // a loop needs its bars recorded at a steady tempo before the mix: a skip has no time for that
    const technique = LOOP_BASE[p.technique] || p.technique;
    // a move through a breakdown needs the breakdown: a skip cuts on the next downbeat
    if (BREAKDOWN_TECHNIQUES.indexOf(technique) >= 0) return Object.assign({}, p, { technique: 'cut', bars: 1 });
    // a skipped song does not play to its end: a short crossfade from where it is
    if (technique === 'segue') return Object.assign({}, p, { technique, bars: 1, fx: Object.assign({}, p.fx, { overlap_seconds: 3 }) });
    // an FX needs one bar or two: a skip keeps it short
    const bars = technique === 'cut' ? 1 : isFx(technique) ? clamp(Math.round(p.bars) || 1, 1, 2) : clamp(Math.round(p.bars), 4, 8);
    return Object.assign({}, p, { technique, bars });
}

/** Rate of the outgoing deck before its mix: its own tempo (1.0, or still
 * drifting back from the last transition), then a straight glide over the
 * last bars before mix_out so it arrives at the transition tempo. */
function outgoingRate(pos, base, glideStart, mixOut, rateOut) {
    if (glideStart == null || pos <= glideStart) return base;
    if (pos >= mixOut) return rateOut;
    return base + (rateOut - base) * (pos - glideStart) / (mixOut - glideStart);
}

/** After a transition the new track drifts from the transition rate back to
 * its own tempo, in a straight line over `driftBars` bars. */
function driftRate(fromRate, barsSince, driftBars) {
    if (barsSince <= 0) return fromRate;
    if (barsSince >= driftBars) return 1;
    return fromRate + (1 - fromRate) * barsSince / driftBars;
}

/** 8 bars for a change you barely hear, 16 when the tempo moved more than 2%. */
const driftBarsFor = rate => (Math.abs(rate - 1) < 0.02 ? 8 : 16);

/** Phase lock: the rate that removes `errSec` (track seconds the incoming
 * deck is ahead, negative = behind) over `horizon` wall seconds, within a few
 * percent of the base rate so you never hear it. A dead band keeps it still
 * when the decks are already together. */
function nudgeRate(base, errSec, opts) {
    const o = Object.assign({ horizon: 1.0, max: 0.03, deadband: 0.003 }, opts || {});
    if (Math.abs(errSec) <= o.deadband) return base;
    return clamp(base - errSec / o.horizon, base * (1 - o.max), base * (1 + o.max));
}

const LOCK_STEP = 0.1;         // seconds between rate decisions of the phase lock
const LOCK_SLEW = 0.004;       // the most the incoming rate moves per decision (4% a second)
const LOCK_DEAD_EXACT = 0.0001; // the lock's dead band (s) when both decks' positions are read back exact (stretch decks; nudgeRate's 3 ms is for the others)

/** One decision of the phase lock, made every LOCK_STEP seconds whatever the
 * beat grid does (a hole in the grid must not freeze the rate): the nudged
 * rate, moved at most LOCK_SLEW from the rate the deck runs at now, so a
 * correction is a smooth glide and never a jump. `deadband` (s) overrides
 * nudgeRate's 3 ms (stretch decks hold much tighter). */
function lockRate(current, base, errSec, beatWall, deadband) {
    const target = nudgeRate(base, errSec, deadband != null ? { horizon: 2 * beatWall, deadband } : { horizon: 2 * beatWall });
    return clampRate(clamp(target, current - LOCK_SLEW, current + LOCK_SLEW));
}

/** Smoothed track position from noisy currentTime readings.
 * currentTime is read on our tick, which jitters; a deck's real position moves
 * in a straight line at its rate, so predict that line and pull it a little
 * towards each reading. A reading far off (seek, stall) starts a new line. */
class PosTracker {
    constructor(alpha = 0.15, maxJump = 0.25) { this.alpha = alpha; this.maxJump = maxJump; this.t0 = null; this.rate = 1; }
    reset(t, pos, rate) { this.t0 = t; this.p0 = pos; if (rate != null) this.rate = rate; }
    setRate(t, rate) { if (this.t0 != null) this.p0 = this.at(t); this.t0 = t; this.rate = rate; }
    at(t) { return this.t0 == null ? NaN : this.p0 + this.rate * (t - this.t0); }
    sample(t, pos) {
        if (this.t0 == null) return this.reset(t, pos);
        const resid = pos - this.at(t);
        if (Math.abs(resid) > this.maxJump) return this.reset(t, pos);
        this.p0 = this.at(t) + this.alpha * resid;
        this.t0 = t;
    }
}

// ── the transition window ────────────────────────────────────────────────
/** Everything about one transition in track positions: where the outgoing
 * deck mixes out and ends, where the incoming one starts, both rates, the
 * beat-by-beat grid the knobs move on, and the phase map that says where the
 * incoming deck must be for any position of the outgoing one.
 * `opts.startOut` overrides the planned mix_out (Skip, late preload),
 * `opts.startIn` the incoming entry point (play_from; a re-plan while the
 * incoming deck already runs moves it with the mix), `opts.transition` the
 * planned transition. */
function transitionWindow(outTrack, outGrid, inTrack, inGrid, opts) {
    const o = opts || {};
    const tr = repairTransition(o.transition || outTrack.transition, outGrid.bpm, inGrid.bpm);
    if (isSegueLike(tr.technique)) return segueWindow(outTrack, outGrid, inTrack, tr, o);
    const bars = Math.max(1, Math.round(tr.bars));
    const alone = isFx(tr.technique) || tr.technique === 'cut';     // no two beats are heard together
    const rateOut = (alone ? leaveRate : clampRate)(tr.tempo / outGrid.bpm);
    const rateIn = clampRate(tr.tempo / inGrid.bpm);
    const startOut = snapToDownbeat(outGrid.downbeats, o.startOut != null ? o.startOut : outTrack.mix_out);
    const endOut = barsFrom(outGrid.downbeats, startOut, bars);
    // An FX drops the incoming track in on the last downbeat: there it must be
    // at its play_from, so it runs (muted) from `bars` bars before that, counted in seconds of its own
    // clock (the window's wall time at rateIn covers exactly bars * barSeconds of it), not on the downbeat
    // list: a grid with a five-beat bar before the entry (hip hop 1608, 24.5 -> 27.6 s) started it a
    // downbeat back by the list and dropped it one beat early, onto a quiet pickup (-8 dB hole, 2026-12-25)
    const startIn = o.startIn != null ? snapToDownbeat(inGrid.downbeats, o.startIn)
        : isFx(tr.technique) ? Math.max(0, snapToDownbeat(inGrid.downbeats, inTrack.play_from || 0) - bars * inGrid.barSeconds)
        : snapToDownbeat(inGrid.downbeats, inTrack.play_from || 0);
    const outPh0 = Math.round(beatPhase(outGrid.beats, startOut));
    const outPh1 = Math.round(beatPhase(outGrid.beats, endOut));
    const inPh0 = Math.round(beatPhase(inGrid.beats, startIn));
    const bar0 = beatPhase(outGrid.downbeats, startOut);
    const points = [];
    for (let j = outPh0; j <= outPh1; j++) {
        const pos = posAtPhase(outGrid.beats, j);
        const bar = Math.round((beatPhase(outGrid.downbeats, pos) - bar0) * 1000) / 1000;
        points.push({ pos, bar });
    }
    const curves = techniqueCurves(tr.technique, bars, tr.tempo, tr.fx);
    // A loop technique loops the `loop_bars` bars that end one bar before the mix
    // (the engine records the deck and needs that bar to have the audio in hand),
    // played on from where the track would be on the mix downbeat. The tempo glide
    // ends before those bars, so they are recorded at the transition tempo.
    let loop = null;
    const loopBars = Math.round(tr.loop_bars || 0);
    if (LOOP_BASE[tr.technique] && (loopBars === 4 || loopBars === 8 || loopBars === 2)) {
        // Counted in beats (4 a bar) back from the mix downbeat, not on the downbeat list: a grid with a half
        // bar in it (go loco 1321 at 202.175 -> 203.02, v8 tier 2) slid the region two beats on, onto the fill in
        // the bar before the mix, and every pass played it as a one-beat bass dip (levels.py counts in beats).
        const ph = beatPhase(outGrid.beats, startOut), back = k => posAtPhase(outGrid.beats, ph - 4 * k);
        const regionStart = back(loopBars + 1), regionEnd = back(1);
        loop = { bars: loopBars, regionStart, regionEnd, startAt: back(loopBars) };
    }
    // The glide changes the rate once per beat, on the tick after each beat: ending
    // it a beat before the loop's bars puts its last step before them, not on their first beat.
    const glideEnd = loop ? posAtPhase(outGrid.beats, beatPhase(outGrid.beats, loop.regionStart) - 1) : startOut;
    // Once the loop plays (the engine sets loop.state 'on'; it starts on the mix downbeat) the outgoing
    // that is heard is the loop: its bars over and over at the deck's rate, not the deck running on
    // muted into its next section. The lock follows the loop's beats then: a breakdown the grid
    // bridges at another tempo (921: 404 ms beats after 400 ms ones) once held the incoming at 0.99
    // and the loop ran 4 ms a beat ahead of it.
    const loopAt = outPos => {
        const L = loop.regionEnd - loop.regionStart, u = (loop.startAt - loop.regionStart) + (outPos - startOut);
        const w = Math.floor(u / L), v = loop.regionStart + (u - w * L);
        return { v, ph: outPh0 + beatPhase(outGrid.beats, v) - beatPhase(outGrid.beats, loop.startAt)
                        + w * (beatPhase(outGrid.beats, loop.regionEnd) - beatPhase(outGrid.beats, loop.regionStart)) };
    };
    const looping = outPos => !!loop && loop.state === 'on' && outPos >= startOut;
    const outPhase = outPos => looping(outPos) ? loopAt(outPos).ph : beatPhase(outGrid.beats, outPos);
    const mapIn = outPos => posAtPhase(inGrid.beats, inPh0 + (outPhase(outPos) - outPh0));
    return {
        technique: tr.technique, bars, tempo: tr.tempo, rateOut, rateIn, transition: tr,
        startOut, endOut, startIn, glideStart: barsFrom(outGrid.downbeats, glideEnd, -4), glideEnd, loop,
        endIn: posAtPhase(inGrid.beats, inPh0 + (outPh1 - outPh0)),
        points, curves, firstAudibleBar: firstAudible(curves.in.fader),
        durationWall: (endOut - startOut) / rateOut,
        /** Where the incoming deck must be when the outgoing one is at `outPos`:
         * the same number of beats past the two aligned downbeats. */
        targetIn: mapIn,
        /** The incoming deck's base rate at `outPos`: outgoing rate times the
         * ratio of their local tempos, each fitted over ~8 beats (follows grids
         * that wander, ignores single-beat jitter, holes and grid ends). */
        baseIn: outPos => rateOut * beatLength(inGrid.beats, mapIn(outPos)) / beatLength(outGrid.beats, looping(outPos) ? loopAt(outPos).v : outPos),
        barAt: outPos => beatPhase(outGrid.downbeats, outPos) - bar0,
        /** Outgoing track position `beats` beats into the transition (FX timing). */
        posAtBeat: beats => posAtPhase(outGrid.beats, outPh0 + beats),
    };
}

/** The window of a segue, in seconds of each track (no shared grid): the
 * outgoing's natural ending starts at mix_out (not snapped to a bar), the
 * incoming starts at its play_from (often its first sound). bars > 0: an
 * equal-power crossfade of fx.overlap_seconds, else `bars` bars of the
 * outgoing at its own tempo, starting at mix_out. bars 0: the incoming starts
 * fx.gap_seconds after the outgoing has gone silent or ended. Both decks at
 * their own speed (rate 1), no knob curves, no lock. */
function segueWindow(outTrack, outGrid, inTrack, tr, o) {
    const f = tr.fx || {}, bars = tr.bars;
    // drop_in: the incoming starts on its drop at full level and the outgoing is gone by then (a few ms
    // ramp ending on mix_out: there its own breakdown drops back in, a beat of it doubled the drop);
    // breakdown_swap: equal-power crossfade over `bars` bars of the outgoing, full range
    const dropIn = tr.technique === 'drop_in', swap = tr.technique === 'breakdown_swap';
    const overlap = dropIn ? DROP_FADE
        : swap ? clamp(bars * outGrid.barSeconds, 0.5, 60)
        : bars > 0 ? clamp(Number.isFinite(+f.overlap_seconds) && f.overlap_seconds !== null ? +f.overlap_seconds : bars * outGrid.barSeconds, 0.5, 60) : 0;
    const gap = clamp(Number.isFinite(+f.gap_seconds) && f.gap_seconds !== null ? +f.gap_seconds : SEGUE_GAP, 0, 10);
    // a segue tail (planner / rulebook.segue_tail): the ending leaves through an echo or a reverb that rings on under the next song
    const tail = bars > 0 || dropIn || swap ? null : (f.tail === 'echo' || f.tail === 'reverb' ? f.tail : null);
    const tailSeconds = clamp(Number.isFinite(+f.tail_seconds) && f.tail_seconds !== null ? +f.tail_seconds : 3, 1, 8);
    const tailDelayBeats = clamp(Number.isFinite(+f.tail_delay_beats) && f.tail_delay_beats !== null ? +f.tail_delay_beats : 0.75, 0.25, 2);
    const startOut = clamp(o.startOut != null ? o.startOut : (outTrack.mix_out != null ? outTrack.mix_out : outGrid.duration), 0, outGrid.duration);
    const startIn = Math.max(0, o.startIn != null ? o.startIn : (inTrack.play_from || 0));
    const curves = techniqueCurves('segue', 1, tr.tempo);
    return {
        technique: tr.technique, bars, tempo: tr.tempo, rateOut: 1, rateIn: 1, transition: tr, overlap, gap, inFull: dropIn, tail, tailSeconds, tailDelayBeats, tailGrit: !!f.tail_grit,
        // a drop-in's mix still ends a beat after the drop: a start that reached the deck late is put right meanwhile
        settle: dropIn ? outGrid.barSeconds / BEATS_PER_BAR : overlap,
        startOut, endOut: dropIn ? startOut : bars > 0 ? Math.min(outGrid.duration, startOut + overlap) : outGrid.duration, startIn, endIn: startIn + overlap,
        glideStart: barsFrom(outGrid.downbeats, startOut, -4), glideEnd: startOut, loop: null,
        points: [], curves, firstAudibleBar: 0, durationWall: Math.max(overlap, 0.001),
        targetIn: () => startIn, baseIn: () => 1, barAt: pos => (pos - startOut) / outGrid.barSeconds,
        posAtBeat: beats => startOut + beats * outGrid.barSeconds / BEATS_PER_BAR,
    };
}

// A breakdown swap: the outgoing's lows (its fader and low shelf together) fall
// this many dB, evenly per beat, over the swap; the incoming's lows rise as what
// is left of one. Both basslines are never full together and neither steps.
const SWAP_LOW_FALL_DB = 40;
/** A breakdown swap's low shelf gains (dB) over `n` points, on top of the
 * equal-power faders of segueCurves: {out, in} Float32Arrays. */
function swapLowCurves(n) {
    const out = new Float32Array(n), inn = new Float32Array(n);
    const shelf = (want, fader) => (fader > 1e-6 ? clamp(20 * Math.log10(Math.max(want, 1e-9) / fader), KILL_DB, 0) : (want > 0 ? 0 : KILL_DB));
    for (let k = 0; k < n; k++) {
        const x = k / (n - 1), lowOut = k === n - 1 ? 0 : Math.pow(10, -SWAP_LOW_FALL_DB * x / 20);   // at the end: all the incoming's
        out[k] = shelf(lowOut, Math.cos(x * Math.PI / 2));
        inn[k] = shelf(1 - lowOut, Math.sin(x * Math.PI / 2));
    }
    return { out, in: inn };
}

/** A value curve on an AudioParam. Browsers with cancelAndHoldAtTime get setValueCurveAtTime. Firefox has
 * none: it clamps cancelScheduledValues to now and refuses every new event inside a running curve ("Can't
 * add events during a curve event"), so a Stop or an effect released mid-curve could not be scheduled at
 * all (engine.stop threw, lagscope 2026-12-24). There the curve is laid as linear ramps, at most
 * CURVE_RAMPS_PER_S a second, which cancelScheduledValues can cut. */
const CURVE_RAMPS_PER_S = 100;
function setCurve(ap, curve, t, seconds) {
    if (ap.cancelAndHoldAtTime) { ap.setValueCurveAtTime(curve, t, seconds); return; }
    const n = curve.length;
    ap.setValueAtTime(curve[0], t);
    if (n < 2 || !(seconds > 0)) return;
    const steps = Math.max(1, Math.min(n - 1, Math.ceil(seconds * CURVE_RAMPS_PER_S)));
    for (let k = 1; k <= steps; k++) {
        const x = k / steps * (n - 1), i = Math.min(n - 2, Math.floor(x));
        ap.linearRampToValueAtTime(curve[i] + (curve[i + 1] - curve[i]) * (x - i), t + seconds * k / steps);
    }
}

/** Equal-power crossfade gains over `n` points: [outgoing, incoming]. */
function segueCurves(n) {
    const out = new Float32Array(n), inn = new Float32Array(n);
    for (let k = 0; k < n; k++) { const x = k / (n - 1) * Math.PI / 2; out[k] = Math.cos(x); inn[k] = Math.sin(x); }
    out[n - 1] = 0; inn[0] = 0;
    return { out, in: inn };
}

// ── techniques: what every knob does per bar ─────────────────────────────
// A curve is a list of [bar, value, kind]. Before the first point the value
// is the default when that point is a 'step', else the first point's value
// (so a 'hold' point means "stay here until"). Between points the later
// point's kind says how to get there: 'step' (jump on that downbeat), 'hold'
// (stay, then jump), 'lin', 'exp' (frequencies) or 'eqp' (equal power, so a
// crossfade has no dip in the middle).
const DEFAULTS = { fader: 1, low: 0, mid: 0, high: 0, hp: HP_OFF, lp: LP_OFF, echo: 0 };
const PARAMS = Object.keys(DEFAULTS);

const SPIN_BREATH_S = 0.04;     // a spinback's silence before the drop (a tight release; under lagscope's 80 ms gap)
const SCRATCH_DUCK_DB = -9;     // the outgoing's low shelf at the drop of a scratch-in, ridden down over the scratch
// The scratch voice plays with its lows killed, as a DJ scratches with the scratch channel's low EQ down: the
// sample is the incoming's downbeat (its kick and bass), and scratched at full range it boomed on top of the
// outgoing (v8 tier 2, hip hop 1582 -> 1646: +8.6 dB bass on the first chirp, +4.7 on the last). A low shelf
// at the decks' EQ corner and kill depth; the scratch's mids and highs (the part a listener hears) are untouched.
const SCRATCH_LOW_HZ = 200;
const SCRATCH_LOW_DB = KILL_DB;
const FX_EDGE = 0.003;          // seconds an FX technique's fader steps take (no click)
const FX_EDGE_LEAD = 0.004;    // ... done this long before the beat, so its attack is all the new deck's

/** What an FX technique does besides the faders, for the engine to build:
 * which effect, from which beat of the transition (counted from its first
 * downbeat) to the drop on the last one, and its settings. Settings come from
 * the plan's optional `fx` field, kept in safe ranges. Null for the others. */
function fxSpec(technique, B, tempo, fx) {
    const f = fx || {}, num = (v, d, lo, hi) => clamp(Number.isFinite(+v) && v !== null && v !== '' ? +v : d, lo, hi);
    const drop = B * BEATS_PER_BAR, beat = 60 / (tempo || 120);
    switch (technique) {
    case 'spinback': {
        const beats = num(f.spin_beats, 1, 0.5, 2);
        // the whoosh fills the time to the drop except a breath of silence (SPIN_BREATH_S). v8 exits: it was 15% of
        // the spin (95 ms at 95 BPM), as long as the dropouts the listener heard as faults (65-565 ms starves); measured
        // as a silence gap in the master on a hip hop backspin (1669 -> 1601)
        const breath = 1 - SPIN_BREATH_S / Math.max(1e-3, beats * beat);
        return { kind: 'spinback', startBeat: drop - beats, dropBeat: drop, beats, peak: num(f.peak, 3.5, 2, 6),
                 length: num(f.length, clamp(breath, 0.85, 1), 0.5, 1) };
    }
    case 'brake': {
        const beats = num(f.brake_beats, 2, 0.5, 4);
        return { kind: 'brake', startBeat: drop - beats, dropBeat: drop, beats };
    }
    case 'echo_throw': {
        const beats = num(f.throw_beats, 1, 0.5, 4);
        return { kind: 'echo_throw', startBeat: drop - beats, dropBeat: drop, beats,
                 delayBeats: num(f.delay_beats, 0.75, 0.25, 2), feedback: num(f.feedback, 0.55, 0, 0.8),
                 tailBeats: num(f.tail_beats, 3, 2, 4), wet: num(f.wet, 0.8, 0.2, 1) };
    }
    case 'scratch_in': {
        // 1, 2, 4 or 8 beats (never longer than the transition); the planner's pattern
        // (a DJTricks pattern name or routine) is played when dj_tricks.js is loaded
        const want = num(f.scratch_beats != null ? f.scratch_beats : f.beats, 2, 1, 8);
        const beats = [8, 4, 2, 1].find(b => b <= want + 0.25 && b <= drop) || 1;
        const pattern = typeof f.pattern === 'string' || Array.isArray(f.pattern) ? f.pattern : null;
        const sampleLen = f.sample && Number.isFinite(+f.sample.len) ? +f.sample.len : null;
        return { kind: 'scratch_in', startBeat: drop - beats, dropBeat: drop, beats, level: num(f.level, 0.9, 0.3, 1.2), pattern, sampleLen };
    }
    case 'reverb_wash': {
        const beats = Math.min(drop, num(f.wash_beats, BEATS_PER_BAR, 2, 8));
        return { kind: 'reverb_wash', startBeat: drop - beats, dropBeat: drop, beats,
                 decay: num(f.decay_seconds != null ? f.decay_seconds : f.decay, 3.5, 1.5, 6), wet: num(f.wet, 0.7, 0.2, 1.2), beat };
    }
    default: return null;
    }
}

// HOOK(B5): quick-cut patterns of the chop (transition fx.chop; moves.py places
// them, levels.py CHOP_PATTERNS mirrors them). The last beats of the mix as
// [deck, beats] stays; before them the outgoing plays alone, after them the
// incoming. Every switch is a fader step on a beat, never both decks at once.
//   double: the incoming for one beat on the one of the last bar, back to the
//           outgoing, then the incoming for good (research 3.4 "double cut")
//   quick:  back and forth with stays of 2, then 1 beat (hardcore: 5 of 21
//           Thunderdome transitions, stays of 1-4 beats, setstats 3)
const CHOP_PATTERNS = {
    double: () => [['in', 1], ['out', 3]],
    quick: B => (B >= 2 ? [['in', 2], ['out', 2], ['in', 1], ['out', 1], ['in', 1], ['out', 1]]
                        : [['in', 1], ['out', 1], ['in', 1], ['out', 1]]),
};
/** {out, in}: the fader curves of chop pattern `name` over B bars. */
function chopPattern(name, B) {
    const stays = CHOP_PATTERNS[name](B);
    let b = B * BEATS_PER_BAR - stays.reduce((s, x) => s + x[1], 0);
    const out = [[0, 1, 'step']], inn = [[0, 0, 'step']];
    for (const [deck, beats] of stays) {
        out.push([b / BEATS_PER_BAR, deck === 'in' ? 0 : 1, 'step']);
        inn.push([b / BEATS_PER_BAR, deck === 'in' ? 1 : 0, 'step']);
        b += beats;
    }
    out.push([B, 0, 'step']); inn.push([B, 1, 'step']);
    return { out, in: inn };
}

/** Knob curves for both decks over a transition of `bars` bars. Every
 * keyframe sits on a whole bar, so changes land on downbeats. */
function techniqueCurves(technique, bars, tempo, fx) {
    const B = Math.max(1, Math.round(bars));
    const mid = Math.max(1, Math.floor(B / 2));           // the swap downbeat
    const q = Math.max(1, Math.round(B / 4));
    const out = {}, inn = {};
    switch (technique) {
    case 'spinback':
    case 'brake':
    case 'echo_throw':
        // The effect (built by the engine) carries the outgoing track out; its
        // dry sound stops on the last downbeat, where the incoming one drops in.
        out.fader = [[B, 0, 'step']];
        inn.fader = [[0, 0, 'step'], [B, 1, 'step']];
        break;
    case 'scratch_in': {
        // The incoming downbeat is scratched over the outgoing track's last
        // beats; the outgoing bass rides down under them (SCRATCH_DUCK_DB) so
        // the scratch and then the drop stand out. v8 exits: it was killed
        // (-26 dB) in one step: with a sparse pattern (a transformer's 45 ms
        // taps) over it the low end fell 19 dB and the music dropped out for
        // the bar before the drop (hip hop 1627 -> 2451).
        const beats = fxSpec(technique, B, tempo, fx).beats;
        out.low = [[B - beats / BEATS_PER_BAR, 0, 'hold'], [B, SCRATCH_DUCK_DB, 'lin']];
        out.fader = [[B, 0, 'step']];
        inn.fader = [[0, 0, 'step'], [B, 1, 'step']];
        break;
    }
    case 'reverb_wash': {
        // The outgoing's reverb builds over the wash under its dry sound, which
        // stays up to the drop and goes in the FX edge ramp just before it: a
        // fade over the wash left the beat before the drop ~12 dB down (the
        // reverb is highpassed, it does not fill the kick), and a shorter fade
        // still becomes a straight line over the last beat (knobs move per beat).
        // The incoming drops on the downbeat under the reverb tail.
        out.fader = [[B, 0, 'step']];
        inn.fader = [[0, 0, 'step'], [B, 1, 'step']];
        break;
    }
    case 'cut':
        // Both switch on the first downbeat: the incoming track sounds from
        // exactly the play_from that was aligned to it.
        out.fader = [[0, 0, 'step']];
        inn.fader = [[0, 1, 'step']];
        break;
    case 'bass_swap':
        // Mids and highs blend over the first half, the lows swap hard on the
        // middle downbeat (two kick drums at once is what sounds muddy), then
        // the outgoing deck fades away over the second half.
    {
        // The planner may move the low swap (fx.swap_at, a share of the mix) to
        // where the outgoing drops its kick, so no bar is left without bass.
        // The incoming fader is up within a quarter (its low still cut), so the
        // swap is the only change heard and the outgoing never plays alone thin.
        const sa = fx && Number(fx.swap_at) > 0 && Number(fx.swap_at) < 1 ? Number(fx.swap_at) : 0.5;
        const sw = B > 1 ? Math.min(B - 1, Math.max(1, Math.round(B * sa))) : 1;
        eqBlend(out, inn, B, sw, q, lowTrim(fx));    // v10: the one EQ blend family, the swap where the planner put it
        break;
    }
    case 'filter':
        // The outgoing track thins out under a rising highpass while the
        // incoming one opens up from behind a lowpass.
        // The basses never pile up: the outgoing highpass is past the bass (300 Hz)
        // on the middle downbeat, and that is where the incoming bass comes in.
        out.hp = [[0, HP_OFF, 'step'], [mid, 300, 'exp'], [B, 1500, 'exp']];
        out.fader = [[Math.max(0, B - q), 1, 'hold'], [B, 0, 'lin']];
        inn.lp = [[0, 250, 'step'], [B, LP_OFF, 'exp']];
        inn.fader = [[0, 0, 'step'], [q, 1, 'lin']];
        inn.low = [[0, KILL_DB, 'step'], [mid, 0, 'step']];
        break;
    case 'echo_out': {
        // The outgoing deck feeds a delay over its last bar(s), then dry and
        // send cut on the last downbeat: the echoes ring out on tempo (both
        // decks run at the transition tempo) while the new track drops in.
        // The repeats land on the beat, in step with the dry: send 0.9 into return 0.8 and feedback 0.55
        // swelled the master +6 dB over the tail and fell 2.6 dB a beat on the drop (go loco 1293 -> 1306,
        // v8 tier 2). The dry now fades to half as the send rises to 0.6: about +1.4 dB at the top.
        const tail = Math.min(2, B);
        out.echo = [[B - tail, 0, 'hold'], [B, ECHO_OUT_SEND, 'lin'], [B, 0, 'step']];
        out.fader = [[B - tail, 1, 'hold'], [B, ECHO_OUT_DRY, 'lin'], [B, 0, 'step']];
        inn.fader = [[0, 0, 'step'], [B, 1, 'step']];
        break;
    }
    case 'loop_bass':
        // The outgoing deck's loop, narrowed to its bass over the first bar,
        // carries the low end under the incoming track's mids and highs; on the
        // middle downbeat the basses swap and the loop is gone.
        // v9 (curves audit): the lowpass closes over the first quarter while the incoming comes
        // up equal-power (closing it in one bar under a -12 dB incoming cut the whole top end away)
        out.lp = [[0, LP_OFF, 'step'], [q, 180, 'exp']];
        out.fader = [[mid, 0, 'step']];
        inn.fader = [[0, 0, 'step'], [q, 1, 'eqp']];
        inn.low = [[0, KILL_DB, 'step'], [mid, 0, 'step']];
        break;
    case 'chop': {
        // Fast mixing (hard techno): both tracks run beat-matched and the faders
        // swap hard, one bar each for the first half, half a bar each after, so it
        // builds; the incoming track keeps the last downbeat. Never both at once.
        // HOOK(B5): fx.chop picks a quick-cut pattern (moves.py, levels.py mirrors it)
        const pat = fx && CHOP_PATTERNS[fx.chop] ? chopPattern(fx.chop, B) : null;
        if (pat) { out.fader = pat.out; inn.fader = pat.in; break; }
        const outF = [], inF = [];
        let b = 0, inOn = true;
        while (b < B - 1e-9) {
            outF.push([b, inOn ? 0 : 1, 'step']); inF.push([b, inOn ? 1 : 0, 'step']);
            b += (B <= 4 || b >= B / 2) ? 0.5 : 1;
            inOn = !inOn;
        }
        outF.push([B, 0, 'step']); inF.push([B, 1, 'step']);
        out.fader = outF; inn.fader = inF;
        break;
    }
    case 'segue':           // no knob curves: the engine fades in seconds (segueCurves, swapLowCurves), not on bars
    case 'drop_in':
    case 'breakdown_swap':
        break;
    case 'loop_blend':      // the blend, over a loop of the outgoing groove (the engine adds the loop)
    case 'blend':
    default:
        // v9 (curves audit): an EQ blend. The incoming fades in over the first half with its lows
        // killed and its tops held back; the lows are handed over within two bars round the middle
        // (never two basslines for bars, never a thin hat-heavy middle); the tops are traded as in
        // the bass swap and the outgoing's fader closes once it is thin.
        if (B < 4) {
            inn.fader = [[0, 0, 'step'], [Math.max(1, Math.round(B * 3 / 4)), 1, 'eqp']];
            out.fader = [[Math.min(B - 1, q), 1, 'hold'], [B, 0, 'eqp']];
            inn.low = lowHandover(B, true);
            out.low = lowHandover(B, false);
            break;
        }
        eqBlend(out, inn, B, mid, q, lowTrim(fx));   // v10: the one EQ blend family, the swap on the middle phrase
        break;
    }
    const fill = c => { for (const p of PARAMS) if (!c[p]) c[p] = []; return c; };
    const curves = { out: fill(out), in: fill(inn), echoDelay: 60 / (tempo || 120), echoFeedback: 0.55 };
    const spec = fxSpec(technique, B, tempo, fx);
    if (spec) { curves.fx = spec; curves.edge = FX_EDGE; curves.edgeLead = FX_EDGE_LEAD; }
    if (EQ_BLEND_TECHS.has(technique)) { curves.edge = Math.max(curves.edge || 0, EQ_EDGE); curves.edgeLead = Math.max(curves.edgeLead || 0, EQ_EDGE_LEAD); }
    return curves;
}

/** A blend's low bands handed over with gains that add to one (the incoming at f of the mix, the
 * outgoing at 1 - f; -6 dB each halfway, so beat-matched kicks add up to the level of one). Crossing
 * them linearly in dB left both at -13 dB halfway: 10 dB less bass for bars (v5 run, 1387 -> 1321).
 * Points every half bar (a quarter of a short mix), linear in dB between, no lower than KILL_DB. */
function lowHandover(B, up, at) {
    if (at != null) {       // v9: within the two bars round bar `at`, killed before (incoming) or after (outgoing)
        const pts = up ? [[0, KILL_DB, 'step']] : [];
        for (let k = 0; k <= 4; k++) {
            const g = up ? k / 4 : 1 - k / 4;
            pts.push([at - 1 + k * 0.5, g > 0 ? Math.max(KILL_DB, 20 * Math.log10(g)) : KILL_DB, k ? 'lin' : 'hold']);
        }
        return pts;
    }
    const pts = [], step = Math.min(0.5, B / 4), n = Math.round(B / step);
    for (let k = 0; k <= n; k++) {
        const b = k * step, g = up ? b / B : 1 - b / B;
        pts.push([b, g > 0 ? Math.max(KILL_DB, 20 * Math.log10(g)) : KILL_DB, k ? 'lin' : (up ? 'step' : 'hold')]);
    }
    return pts;
}

/** v9: one kick and one bassline, for real. The low shelf alone leaves a killed deck's kick body in
 * (-13 dB at 200 Hz, -9 dB at 400 Hz: a shelf, not an isolator), so two kicks thump on each other for
 * the whole mix (the listener 2026-12-24: "make the bass and beat sound as clean as possible during the mix").
 * The deck without the bass also runs through its highpass at ISOLATE_HZ: the incoming until the lows
 * change hands (it opens over the last beat before `a`), the outgoing from then on (it closes over the
 * first beat after `b`, then thins on to ISOLATE_OUT_HZ a quarter later). */
const ISOLATE_HZ = 220, ISOLATE_MID_HZ = 400, ISOLATE_OUT_HZ = 1200;
function isolateLows(out, inn, B, a, b, q) {
    const open = Math.max(0, a - SWAP_BEAT), shut = Math.min(B, b + SWAP_BEAT), e = Math.min(B, b + q);
    inn.hp = open > 0 ? [[open, ISOLATE_HZ, 'hold'], [a, HP_OFF, 'exp']] : [[0, ISOLATE_HZ, 'step'], [a, HP_OFF, 'exp']];
    // v10 (sound-dsp research): the outgoing leaves as thinning hats and air (a highpass rising to ISOLATE_OUT_HZ
    // at the end), not as a 400-700 Hz lump under a lowpass
    out.hp = [[b, HP_OFF, 'hold'], [shut, ISOLATE_HZ, 'exp']];
    if (e > shut + 1e-9) out.hp.push([e, ISOLATE_MID_HZ, 'exp']);
    if (B > e + 1e-9) out.hp.push([B, ISOLATE_OUT_HZ, 'exp']);
}

/** v10 (blend-execution and sound-dsp research, 2026-12-24): the one EQ blend family behind bass_swap,
 * blend and loop_blend; the technique only tells the planner where the swap bar `sw` may sit.
 * The incoming is heard from bar 1 (FADER_IN_FIRST) and sits at FADER_IN_HOLD for the phrase before the
 * swap with its highs TOP_IN_HIGH_DB and mids TOP_IN_MID_DB held back (opened to -3/0 dB on the swap, the
 * highs to 0 an eighth later); the lows AND the 220 Hz isolation change hands in ONE beat ending on the
 * swap downbeat (every DJ source: "both hands move together"; v9's two-bar crossfade left two kicks and
 * two basslines for five beats, the 3 ms steps a thump); the outgoing's tops sink at 0.5-1.5 dB a bar
 * (an 8-bar swap that was heard as abrupt moved them 6-10 dB a bar) and it leaves on its fader
 * after the EQ has swapped, its tail thinned by a rising highpass (no 700 Hz lowpass: a filter-sweep
 * signature no DJ source uses). Up to 8 bars: a fader blend with the lows and highs switched in that one
 * beat and no EQ exit (the quick swap of hard techno). */
const TOP_IN_HIGH_DB = -9, TOP_IN_MID_DB = -4, TOP_OUT_HIGH_DB = -20, TOP_OUT_MID_DB = -12;
const FADER_IN_FIRST = 0.2, FADER_IN_HOLD = 0.8;
const SWAP_BEAT = 0.25;        // bars: the one beat round the swap in which the isolation filters and the quick swap's highs move
const EQ_EDGE = 0.025, EQ_EDGE_LEAD = 0.005;   // s: the low swap's step as a ramp, done this long before the one (sound-dsp research)
const LOW_TRIM_MAX = 4;        // dB: the most fx.low_trim_db takes off the incoming's lows on the swap (planner: levels.low_trim)

/** fx.low_trim_db, clamped: dB the incoming's low shelf stays under full from the swap (a hotter bass coming in). */
function lowTrim(fx) {
    const t = fx && Number(fx.low_trim_db);
    return t > 0 ? Math.min(LOW_TRIM_MAX, t) : 0;
}
const EQ_BLEND_TECHS = new Set(['bass_swap', 'blend', 'loop_blend', 'loop_bass']);   // the loop forms swap their lows the same way
function eqBlend(out, inn, B, sw, q, trim) {
    const e8 = Math.max(1, B / 8), hold = Math.max(1, sw / 2);
    const rising = pts => pts.filter((p, i) => !i || p[0] > pts[i - 1][0] + 1e-9);     // bars strictly rising
    // the knobs are sampled once a beat and the low shelf's gain ramps in dB, so a ramp over the swap beat would
    // sag the bass 7 dB halfway (two basses at -13 dB): the lows step on the downbeat instead, and the step is a
    // EQ_EDGE ramp that ends EQ_EDGE_LEAD before it (techniqueCurves), so the downbeat kick is all the new deck's.
    // A hotter incoming bass (fx.low_trim_db, levels.low_trim) comes in `trim` dB under full and opens over the
    // last eighth, once the outgoing is thin: the low end keeps its level across the swap, as a DJ's gain hand would
    const t = trim > 0 ? -trim : 0;
    inn.low = t ? rising([[0, KILL_DB, 'step'], [sw, t, 'step'], [Math.max(sw, B - e8), t, 'hold'], [B, 0, 'lin']])
                : [[0, KILL_DB, 'step'], [sw, 0, 'step']];
    out.low = [[sw, KILL_DB, 'step']];
    isolateLows(out, inn, B, sw, sw, q);
    if (B <= 8) {
        inn.fader = [[0, 0, 'step'], [1, 0.3, 'lin'], [sw, 1, 'eqp']];
        inn.high = [[Math.max(0, sw - SWAP_BEAT), -6, 'hold'], [sw, 0, 'lin']];
        out.high = [[Math.max(0, sw - SWAP_BEAT), 0, 'hold'], [sw, -9, 'lin']];
        out.fader = [[sw, 1, 'hold'], [B, 0, 'eqp']];
        return;
    }
    // the tops trade over the eighth before the swap, equal power (in -9 -> -3 against out 0 -> -6, in -4 -> 0
    // against out 0 -> -4) with the incoming's fader at 1 by then: on the swap downbeat only the lows step, and
    // the master does not jump (the level model heard +2 dB steps when the tops opened on the swap itself)
    const top = Math.max(hold + 0.5, sw - e8);
    inn.fader = rising([[0, 0, 'step'], [1, FADER_IN_FIRST, 'lin'], [hold, FADER_IN_HOLD, 'eqp'], [top, 1, 'lin']]);
    inn.high = rising([[top, TOP_IN_HIGH_DB, 'hold'], [sw, -3, 'lin'], [Math.min(B, sw + e8), 0, 'lin']]);
    inn.mid = rising([[top, TOP_IN_MID_DB, 'hold'], [sw, 0, 'lin']]);
    out.high = rising([[top, 0, 'hold'], [sw, -6, 'lin'], [Math.min(B, sw + e8), -9, 'lin'],
                       [Math.min(B, Math.max(sw + e8 + 0.5, B - e8)), TOP_OUT_HIGH_DB, 'lin']]);
    out.mid = rising([[top, 0, 'hold'], [sw, -4, 'lin'], [Math.min(B, sw + q), -6, 'lin'], [B, TOP_OUT_MID_DB, 'lin']]);
    out.fader = [[Math.min(sw + e8, B - 1), 1, 'hold'], [B, 0, 'eqp']];
}

function interp(v0, v1, f, kind) {
    f = clamp(f, 0, 1);
    switch (kind) {
    case 'step': case 'hold': return v0;
    case 'exp': return v0 > 0 && v1 > 0 ? v0 * Math.pow(v1 / v0, f) : v0 + (v1 - v0) * f;
    case 'eqp': return v1 >= v0 ? v0 + (v1 - v0) * Math.sin(f * Math.PI / 2) : v1 + (v0 - v1) * Math.cos(f * Math.PI / 2);
    default: return v0 + (v1 - v0) * f;
    }
}

/** Value of a curve at `bar`, after any step on that bar. */
function valueAt(points, bar, def) {
    if (!points.length) return def;
    let pb = points[0][0], pv = points[0][2] === 'step' ? def : points[0][1];
    if (bar < pb) return pv;
    for (const [b, v, kind] of points) {
        if (bar < b) return interp(pv, v, (bar - pb) / (b - pb), kind);
        pb = b; pv = v;
    }
    return pv;
}

/** Value just before `bar`: what a step on that bar jumps away from. */
function valueBefore(points, bar, def) {
    return valueAt(points, bar - 1e-9, def);
}

/** True when the curve jumps on `bar` (a step or hold point, or two points on one bar). */
const hasStepAt = (points, bar, def) => Math.abs(valueAt(points, bar, def) - valueBefore(points, bar, def)) > 1e-6;

/** First bar where a fader curve is above zero (the incoming deck becomes audible). */
function firstAudible(fader) {
    for (let bar = 0; bar <= 512; bar += 0.25) if (valueAt(fader, bar, 0) > 1e-4) return bar;
    return 0;
}

/** AudioParam events for one grid point: for every knob on both decks either
 * a ramp to the point's value, or (on a step) a ramp to the value just before
 * and a jump at the same instant. The engine turns the point into a time with
 * the outgoing deck's clock. Frequencies ramp exponentially. With
 * `curves.edge` (FX techniques) a step is a ramp of that many seconds that
 * ends `curves.edgeLead` before the point instead (`dt` on the event: seconds
 * from the point). */
function automationEvents(curves, point, index) {
    const evs = [], edge = curves.edge || 0, lead = curves.edgeLead || 0;
    for (const deck of ['out', 'in']) {
        for (const param of PARAMS) {
            const pts = curves[deck][param], def = DEFAULTS[param];
            const v = valueAt(pts, point.bar, def);
            const ramp = (param === 'hp' || param === 'lp') ? 'exp' : 'lin';
            if (index === 0) { evs.push({ deck, param, type: 'set', value: v }); continue; }
            if (hasStepAt(pts, point.bar, def)) {
                if (edge) {
                    evs.push({ deck, param, type: ramp, value: valueBefore(pts, point.bar, def), dt: -edge - lead });
                    evs.push({ deck, param, type: ramp, value: v, dt: -lead });
                    continue;
                }
                evs.push({ deck, param, type: ramp, value: valueBefore(pts, point.bar, def) });
                evs.push({ deck, param, type: 'set', value: v });
            } else evs.push({ deck, param, type: ramp, value: v });
        }
    }
    return evs;
}

/** Knob values for a deck before its transition starts (the incoming deck is silent). */
function initialValues(curves, deck) {
    const o = {};
    for (const p of PARAMS) o[p] = valueBefore(curves[deck][p], 0, DEFAULTS[p]);
    if (deck === 'in') o.fader = 0;
    return o;
}

// ── FX sound: variable-speed playback, scratch, reverb ───────────────────
/** One sample of `buf` (a ring of `cap` samples, indexed by absolute sample
 * number) at fractional position `pos`, played at speed `rate` (negative =
 * backwards). Up to real speed a cubic (Hermite) interpolation; faster, a
 * windowed sinc with its cutoff lowered by the speed, so a record spun back at
 * 3x does not alias. Reads up to ceil(3 x speed) + 1 samples ahead of `pos`.
 * Self-contained (no outside names): the engine copies its source into the
 * FX AudioWorklet. */
function fxRead(buf, cap, pos, rate) {
    const s = Math.abs(rate), i = Math.floor(pos), f = pos - i;
    const at = k => buf[((k % cap) + cap) % cap];
    if (s <= 1.05) {
        const xm = at(i - 1), x0 = at(i), x1 = at(i + 1), x2 = at(i + 2);
        const c1 = 0.5 * (x1 - xm), c2 = xm - 2.5 * x0 + 2 * x1 - 0.5 * x2, c3 = 0.5 * (x2 - xm) + 1.5 * (x0 - x1);
        return ((c3 * f + c2) * f + c1) * f + x0;
    }
    const h = Math.ceil(3 * s), w = 1 / s;
    let acc = 0, norm = 0;
    for (let k = 1 - h; k <= h; k++) {
        const x = k - f, a = Math.PI * x * w;
        const g = (a === 0 ? 1 : Math.sin(a) / a) * (0.5 + 0.5 * Math.cos(Math.PI * x / (h + 1)));
        acc += g * at(i + k); norm += g;
    }
    return acc / norm;
}
/** How far ahead of its read position fxRead looks at `rate`. */
const fxReadAhead = rate => (Math.abs(rate) <= 1.05 ? 3 : Math.ceil(3 * Math.abs(rate)) + 2);

const FX_STEP = 0.001;         // seconds between the points of an FX program

/** The turntable motion of a brake or a spinback lasting `seconds`, as three
 * curves sampled every FX_STEP: playback rate (1 = normal, negative =
 * backwards), output gain and a lowpass cutoff (Hz).
 * brake: the motor is off and the platter slows to a stop at a steady rate,
 *   so the pitch falls all the way down; the sound gets duller and quieter as
 *   it slows (a cartridge's output falls with the stylus speed).
 * spinback: the hand throws the record back: from forward to `peak` x
 *   backwards in a few hundredths of a second, then friction slows it to a
 *   stop; the pitched-up reverse is darkened a little and fades as it stops. */
function fxProgram(kind, seconds, opts) {
    const o = opts || {}, n = Math.max(2, Math.ceil(seconds / FX_STEP) + 1);
    const rate = new Float32Array(n), gain = new Float32Array(n), lp = new Float32Array(n);
    const peak = o.peak || 3.5, turn = Math.min(0.05, 0.15 * seconds);
    for (let k = 0; k < n; k++) {
        const t = k * seconds / (n - 1), u = t / seconds;
        if (kind === 'brake') {
            const r = 1 - u;
            rate[k] = r; gain[k] = Math.sqrt(r); lp[k] = 250 + 17750 * Math.pow(r, 1.5);
        } else {
            let r;
            if (t <= turn) r = 1 - (1 + peak) * (1 - Math.cos(Math.PI * t / turn)) / 2;
            // v8 exits: floored at 0: the last point's t can round a hair past `seconds`, and a negative base to the
            // power 1.6 is NaN (the lowpass curve then threw 'non-finite' and the worklet played NaN: seen once the
            // spinback's default length moved from 0.85)
            else r = -peak * Math.pow(Math.max(0, 1 - (t - turn) / (seconds - turn)), 1.6);
            const a = Math.abs(r);
            rate[k] = r;
            gain[k] = t <= turn ? 1 : Math.min(1, Math.sqrt(a));
            lp[k] = clamp(18000 * Math.min(1, a + 0.15) / Math.pow(Math.max(1, a), 0.8), 300, 18000);
        }
    }
    gain[n - 1] = 0;
    return { step: seconds / (n - 1), rate, gain, lp, seconds };
}

/** A scratch of the incoming track's first downbeat over `beats` beats (1 or
 * 2) at `beatSec` seconds a beat: strokes of the record (forward, back) in
 * 16ths and 32nds, each a smooth push (speed rises and falls like a hand's,
 * zero at every turn), and the crossfader gates: a baby scratch (both
 * directions heard), then forward scratches (the fader shut on the way back)
 * and a transform (three fader taps in one push). The last stroke brings the
 * record back to the cue, silent, so the drop plays the downbeat in time.
 * Positions are seconds of audio from the cue. */
function scratchPattern(beatSec, beats) {
    const u = beatSec / 4, X = clamp(0.9 * u, 0.05, 0.16);
    // [direction, length in 16ths, gate: 1 open, 0 shut, 't' transform]
    const seq = beats >= 2
        ? [[1, 1, 1], [-1, 1, 1], [1, 1, 1], [-1, 1, 1], [1, 0.5, 1], [-1, 0.5, 0], [1, 0.5, 1], [-1, 0.5, 0], [1, 1, 't'], [-1, 1, 0]]
        : [[1, 0.5, 1], [-1, 0.5, 1], [1, 0.5, 1], [-1, 0.5, 0], [1, 1, 't'], [-1, 1, 0]];
    const strokes = [], gates = [];
    let t = 0, pos = 0;
    for (const [dir, len, gate] of seq) {
        const dur = len * u, ext = gate === 't' ? 1.3 * X : len >= 1 ? X : 0.7 * X;
        const to = dir > 0 ? ext : 0;
        strokes.push({ t0: t, dur, from: pos, to });
        if (gate === 1) gates.push([t, t + dur]);
        else if (gate === 't') for (const [a, b] of [[0, 0.22], [0.38, 0.6], [0.76, 1]]) gates.push([t + a * dur, t + b * dur]);
        t += dur; pos = to;
    }
    return { dur: t, strokes, gates, beats, beatSec };
}

const SCRATCH_RAMP = 0.0015;   // a crossfader cut takes this long (no click)

/** Where the record is at `t` seconds into a scratch pattern: position
 * (seconds from the cue), speed, and the crossfader gain. */
function scratchAt(pattern, t) {
    let st = pattern.strokes[pattern.strokes.length - 1];
    for (const s of pattern.strokes) if (t < s.t0 + s.dur) { st = s; break; }
    const tau = clamp((t - st.t0) / st.dur, 0, 1), d = st.to - st.from;
    let gate = 0;
    for (const [a, b] of pattern.gates) gate = Math.max(gate, clamp(Math.min(t - a, b - t) / SCRATCH_RAMP, 0, 1));
    return { pos: st.from + d * (1 - Math.cos(Math.PI * tau)) / 2, rate: d * Math.PI / (2 * st.dur) * Math.sin(Math.PI * tau), gate };
}

/** The scratch as audio: channels `L`, `R` (sample rate `sr`) read at the
 * pattern's record positions from sample `cue` on. */
function renderScratch(L, R, sr, cue, pattern) {
    const n = Math.round(pattern.dur * sr), oL = new Float32Array(n), oR = new Float32Array(n);
    for (let k = 0; k < n; k++) {
        const a = scratchAt(pattern, k / sr);
        if (a.gate <= 0) continue;
        const p = cue + a.pos * sr;
        oL[k] = a.gate * fxRead(L, L.length, p, a.rate);
        oR[k] = a.gate * fxRead(R, R.length, p, a.rate);
    }
    return { L: oL, R: oR };
}

/** A stereo reverb impulse response made up from noise: dense from the start
 * (12 ms pre-delay, 8 ms onset), -60 dB after `decay` seconds, the highs dying
 * first (a lowpass that closes over the tail), left and right uncorrelated.
 * Scaled to unit energy, so the reverb is about as loud as what goes in.
 * Seeded: the same room every time. */
function reverbImpulse(sr, decay, seed) {
    const n = Math.round(sr * Math.min(8, decay * 1.15)), pre = Math.round(sr * 0.012);
    const chans = [];
    for (let c = 0; c < 2; c++) {
        let st = ((seed || 1) * 9781 + c * 6271 + 1) >>> 0;
        const rnd = () => {      // mulberry32
            st = (st + 0x6D2B79F5) >>> 0;
            let x = Math.imul(st ^ (st >>> 15), st | 1);
            x ^= x + Math.imul(x ^ (x >>> 7), x | 61);
            return (((x ^ (x >>> 14)) >>> 0) / 4294967296) * 2 - 1;
        };
        const d = new Float32Array(n);
        let lpv = 0, e = 0;
        for (let k = pre; k < n; k++) {
            const t = (k - pre) / sr;
            const fc = 1500 + 10500 * Math.exp(-t / (0.35 * decay));
            lpv += (1 - Math.exp(-2 * Math.PI * fc / sr)) * (rnd() - lpv);
            d[k] = lpv * Math.exp(-6.91 * t / decay) * Math.min(1, t / 0.008);
            e += d[k] * d[k];
        }
        const g = 1 / Math.sqrt(e || 1);
        for (let k = 0; k < n; k++) d[k] *= g;
        chans.push(d);
    }
    return chans;
}

// ── loudness and display ─────────────────────────────────────────────────
/** Deck trim from replay gain, so a loud master and a quiet one meet at the
 * same level. Clamped: a bad analysis must not blast or bury a track. */
// The floor was -15 dB (v8 techswap, 2026-12-24): a master louder than -5 dB played over LOUD_TARGET_DB, up to
// 3.1 dB in the library, and its mixes stepped down on the swap; levels.py TRIM_LO is the same.
const TRIM_FLOOR_DB = -20;
const trimGain = rg => dbToGain(clamp(typeof rg === 'number' ? rg : DEFAULT_REPLAY_GAIN, TRIM_FLOOR_DB, 6));

/** SVG polyline points for the energy curve of a set (x = set time, y = energy 0..1). */
function energyPoints(tracks, width, height) {
    if (!tracks || !tracks.length) return '';
    const end = setLength(tracks);
    return tracks.map(t => {
        const x = ((t.set_time || 0) / end) * width;
        const y = height - clamp(t.energy == null ? 0.5 : t.energy, 0, 1) * height;
        return `${x.toFixed(1)},${y.toFixed(1)}`;
    }).join(' ');
}
const setLength = tracks => Math.max(1, ...tracks.map(t => (t.set_time || 0) + Math.max(30, (t.mix_out || 0) - (t.play_from || 0))));

const TECHNIQUE_NAMES = { drop_in: 'drop-in', breakdown_swap: 'breakdown swap', blend: 'blend', bass_swap: 'bass swap', filter: 'filter sweep', echo_out: 'echo out', cut: 'cut',
                         loop_blend: 'blend over a loop', loop_bass: 'bass loop', chop: 'chop',
                         segue: 'segue', spinback: 'spinback', brake: 'brake stop', echo_throw: 'echo throw', scratch_in: 'scratch in', reverb_wash: 'reverb wash' };
const TAIL_NAMES = { echo: 'echo out', reverb: 'reverb out' };   // a segue tail (segueWindow tail)
const describeTransition = tr => !tr ? '' : tr.technique === 'segue'
    ? `${TECHNIQUE_NAMES.segue}${tr.bars > 0 ? ` · ${tr.bars} bar${tr.bars === 1 ? '' : 's'} crossfade` : tr.fx && TAIL_NAMES[tr.fx.tail] ? ` · ${TAIL_NAMES[tr.fx.tail]}` : ' · gap'}`     // full songs: no beat grid, no shared tempo
    : tr ? `${tr.bars} bar${tr.bars === 1 ? '' : 's'} · ${TECHNIQUE_NAMES[tr.technique] || tr.technique}${tr.tempo ? ' · ' + Math.round(tr.tempo) + ' bpm' : ''}` : '';

/** One event for POST /api/dj/events (only the fields the contract names). */
function eventPayload(planId, type, fields, nowMs) {
    const e = { plan_id: planId, type, at: (nowMs == null ? Date.now() : nowMs) / 1000 };
    for (const k of ['track_id', 'next_track_id', 'position', 'value', 'technique', 'bars']) {
        if (fields && fields[k] !== undefined && fields[k] !== null) e[k] = fields[k];
    }
    if (typeof e.position === 'number') e.position = Math.round(e.position * 10) / 10;
    return e;
}

root.DJCore = {
    BEATS_PER_BAR, KILL_DB, HP_OFF, LP_OFF, SWAP_BEAT, ISOLATE_HZ, ISOLATE_OUT_HZ, MAX_RATE_DEV, DEFAULTS, PARAMS, clamp, dbToGain, floorIndex,
    beatPhase, posAtPhase, beatLength, normalizeGrid, snapToDownbeat, barsFrom, skipPoint, OPEN_LEAD, openingPoint,
    clampRate, repairTransition, skipTransition, outgoingRate, driftRate, driftBarsFor, nudgeRate,
    LOCK_STEP, LOCK_SLEW, LOCK_DEAD_EXACT, lockRate, localBeatLength, dropExtraBeats, fillBeatGaps, smoothBeats,
    PosTracker, transitionWindow, techniqueCurves, valueAt, valueBefore, interp, hasStepAt,
    firstAudible, automationEvents, initialValues, trimGain, LOUD_TARGET_DB, energyPoints, setLength,
    describeTransition, eventPayload, LOOP_BASE,
    CHOP_PATTERNS, chopPattern,   // HOOK(B5)
    FX_TECHNIQUES, TECHNIQUES, TECHNIQUE_NAMES, TAIL_NAMES, isFx, fxSpec, SCRATCH_DUCK_DB, SCRATCH_LOW_HZ, SCRATCH_LOW_DB, FX_EDGE, FX_EDGE_LEAD, FX_STEP, fxRead, fxReadAhead, fxProgram,
    scratchPattern, scratchAt, renderScratch, reverbImpulse, segueWindow, segueCurves, setCurve, swapLowCurves, SWAP_LOW_FALL_DB, SEGUE_GAP, DROP_FADE, BREAKDOWN_TECHNIQUES, isSegueLike,
};
})(typeof window !== 'undefined' ? window : globalThis);
