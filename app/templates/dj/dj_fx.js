/* Resident DJ FX rack: tempo-synced effect units modelled on the DJM-900NXS2
 * (dj-perform-contract.md sections 2.2-2.6 and 5; research section 1).
 *
 * Per deck one COLOUR unit before the fader (filter, noise, crush: like the
 * Sound Color FX knob) and one BEAT unit after it (echo, ping pong, delay,
 * spiral, reverb, flanger, phaser, trans/gate, roll, masher, tape stop,
 * pitch, pump: like Beat FX; closing the fader leaves the tail ringing, which
 * is an echo out by hand), plus one beat unit on the master.
 *
 * Timing: a move's times are beats of its clock (clock.beatTime(b): the
 * context time of beat b of the move, from the deck's real grid), put on the
 * AudioContext clock FX_LOOKAHEAD ahead, so a rate step moves a point by at
 * most half a millisecond. Every on/off is on a beat; every jump is a ramp of
 * at least MIN_RAMP (5 ms: no clicks); a step down ends on its beat, a step
 * up starts on it, a crossfade is complete on its beat. Delay times are the
 * beat value at the deck's tempo, re-aimed when the tempo moves; in a
 * feedback cycle shorter by what the browser adds to a cycle (Chrome runs a
 * delay cycle one render quantum late, Firefox does not: cycleLate measures
 * it once per sample rate). Tails fade over their last beat and are silent on
 * beatTime(beats + tail_beats), which the planner puts on a phrase line
 * (tail_beats 'phrase': the engine finds the line itself, phraseTail).
 *
 * Cost: an idle unit is three plain gains (input -> dry -> output) in the dry
 * path (rule R1: nothing else ever goes in series there). Wet graphs,
 * convolvers and worklet nodes are built when a move is armed (FX_ARM_AHEAD
 * before it) and freed after its tail (R4, R5).
 *
 * Registers the 'fx' engine plugin (DJEngine.use) when the engine is loaded:
 * it builds engine.rack on unlock and arms tracks[i].effects (the playing
 * deck, never in a mix), transition.effects and layer effects. */
(function (root) {
'use strict';
const C = root.DJCore;

const FX_LOOKAHEAD = 0.5;        // s: points within this are put on the AudioContext clock
const FX_ARM_AHEAD = 1.0;        // s before its first beat a move is armed (built)
const FX_ARM_AHEAD_REVERB = 2.5; // ... a reverb (its impulse response takes the main thread a while)
const FX_MIN_LEAD = 0.03;        // s: closer to its start than this a move is dropped
const MIN_RAMP = 0.005;          // s every step and crossfade takes (no clicks)
const STOP_FADE = 0.012;         // s a hard stop (no tails) fades in
const FX_SEND_EARLY = 0.025;     // s a send opens before beat 0: the first attack is caught whole
const FX_SEND_SHUT = 0.008;      // s it shuts before the end: the next downbeat is not thrown
const GATE_MIN_OPEN = 0.012;     // s: a gate slot open shorter than this doubles (two 5 ms ramps need room)
const RERATE = 0.0005;           // a tempo move above 0.05 % re-aims delay times and LFOs
const RERATE_TAU = 0.05;         // ... with this time constant
const REAIM_MIN = 0.0002;        // s: points the clock has moved by more than this are put on it again
const REAIM_SAFE = 0.06;         // ... those at least this far ahead (the audio thread renders ahead)
const SUB_BEAT = 0.25;           // beats: continuous ramps are cut into pieces this long (they follow the clock)
const ROLL_AUDIO_AHEAD = 8;      // s before a roll or masher its audio is asked of a stretch deck
const MAX_CHANNELS_WITH_FX = 2;  // research 1.1: one Beat FX + colour FX on at most two channels
const MAX_GRAPHS = 2;            // a unit holds one move and at most one ringing tail
const BPB = 4;
// A filter ride that opens away from its neutral end (a high-pass rising from `from`, a low-pass falling from it) enters
// from that end over its first beats (at most FILTER_ENTRY_BEATS, a quarter of the move): switched in at `from`, a
// 100 Hz high-pass on a techno track cut its kick ~6 dB in one step (v8 tier 2, go loco 1394 -> 1306 filter_out,
// -3.9 dB loudness / -6.4 dB bass on the beat the ride started; hp_sweep track effects start the same way).
const FILTER_NEUTRAL = { hp: 20, lp: 20000 };
const FILTER_ENTRY_BEATS = 4;

const TYPES = ['echo', 'ping_pong', 'delay', 'spiral', 'filter', 'flanger', 'phaser', 'gate', 'roll', 'masher', 'crush', 'noise',
               'reverb', 'tape_stop', 'pitch', 'pump'];
const UNIT_OF = { filter: 'color', noise: 'color', crush: 'color' };
const TIME_TYPES = ['echo', 'ping_pong', 'delay', 'spiral', 'reverb'];
const NEEDS_WORKLET = ['crush', 'pitch', 'tape_stop'];
const ROOMS = ['room', 'hall', 'plate', 'spring'];

/** Defaults (research 6.2) and clamps (DJM-900NXS2 ranges): [default, lo, hi] or a list of choices. */
const PARAMS = {
    echo:      { beat: [0.75, 1 / 16, 16], feedback: [0.5, 0, 0.85], hp: [250, 150, 600], lp: [8000, 1000, 20000], wet: [0.4, 0, 1] },
    ping_pong: { beat: [0.5, 1 / 16, 16], feedback: [0.5, 0, 0.85], hp: [250, 150, 600], lp: [8000, 1000, 20000], wet: [0.35, 0, 1] },
    delay:     { beat: [0.75, 1 / 16, 16], hp: [200, 20, 600], lp: [9000, 1000, 20000], wet: [0.4, 0, 1] },
    spiral:    { beat: [1, 1 / 16, 16], beat_to: [1 / 16, 1 / 16, 16], feedback: [0.6, 0, 0.9], feedback_to: [0.85, 0, 0.9], hp: [250, 150, 600], lp: [9000, 1000, 20000], wet: [0.45, 0, 1] },
    filter:    { mode: ['lp', 'hp', 'bp'], from: [20000, 20, 20000], to: [400, 20, 20000], q: [0.7, 0.5, 12], cycle: [0, 0, 64], wet: [1, 0, 1] },
    flanger:   { cycle: [16, 8, 64], depth_ms: [2, 0.5, 5], feedback: [0.6, 0, 0.85], wet: [0.5, 0, 1] },
    phaser:    { cycle: [16, 8, 64], stages: [4, 2, 8], feedback: [0.4, 0, 0.9], wet: [0.5, 0, 1] },
    gate:      { step: [0.125, 1 / 32, 16], duty: [0.5, 0.1, 0.9], depth: [1, 0, 1], wet: [1, 0, 1] },
    roll:      { hp_to: [2000, 0, 8000], wet: [1, 0, 1] },
    masher:    { size: [0.5, 1 / 8, 4], wet: [1, 0, 1] },
    crush:     { bits: [6, 3, 12], down: [4, 1, 16], hp: [0, 0, 2000], wet: [1, 0, 1] },
    noise:     { shape: ['riser', 'sweep_down'], from: [200, 20, 20000], to: [8000, 20, 20000], level: [0.12, 0, 0.5], wet: [1, 0, 1] },
    reverb:    { room: ROOMS, decay: [3, 0.8, 8], predelay: [0, 0, 120], hp: [200, 150, 600], shimmer: [0, 0, 0.6], wet: [0.4, 0, 1] },
    tape_stop: { wet: [1, 0, 1] },
    pitch:     { st: [12, -12, 12], glide: [1, 0, 1], wet: [1, 0, 1] },
    pump:      { depth_db: [6, 0, 12], release: [0.6, 0.1, 1], every: [1, 0.25, 4], wet: [1, 0, 1] },
};
/** Tail beats when the plan gives none (the planner always does). */
const TAIL_DEFAULT = { echo: 4, ping_pong: 4, delay: 2, spiral: 4 };

const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const nowMs = () => (root.performance && root.performance.now ? root.performance.now() : Date.now());

/** The move's parameters, defaults filled in and clamped. */
function resolveParams(type, given) {
    const spec = PARAMS[type] || {}, g = given || {}, out = {};
    for (const k of Object.keys(spec)) {
        const s = spec[k], v = g[k];
        if (typeof s[0] === 'string') out[k] = s.indexOf(v) >= 0 ? v : s[0];
        else out[k] = v !== null && v !== undefined && v !== '' && Number.isFinite(+v) ? clamp(+v, s[1], s[2]) : s[0];
    }
    for (const k of Object.keys(g)) if (!(k in out)) out[k] = g[k];   // sizes, order, ... pass through
    return out;
}

// ── worklets: bitcrusher, pitch shifter, tape stop ──────────────────────
/** One module, three processors. Each ends (returns false) on {end: true},
 * so a freed node costs nothing. The tape stop reads with DJCore.fxRead, the
 * same resampler as the engine's brake and spinback. */
const workletSource = () => `'use strict';
${C.fxRead.toString()}
const fxReadAhead = ${C.fxReadAhead.toString()};
class Crush extends AudioWorkletProcessor {
  static get parameterDescriptors(){ return [
    { name: 'bits', defaultValue: 12, minValue: 1, maxValue: 16, automationRate: 'k-rate' },
    { name: 'down', defaultValue: 1, minValue: 1, maxValue: 64, automationRate: 'k-rate' }]; }
  constructor(){ super(); this.h = [0, 0]; this.c = 0; this.done = false; this.port.onmessage = e => { if (e.data && e.data.end) this.done = true; }; }
  process(inputs, outputs, p){
    if (this.done) return false;
    const inp = inputs[0], out = outputs[0], n = out[0].length;
    const q = Math.pow(2, p.bits[0] - 1), down = Math.max(1, Math.round(p.down[0]));
    const l = inp && inp[0], r = inp && (inp[1] || inp[0]);
    for (let k = 0; k < n; k++){
      if (this.c <= 0){ this.h[0] = l ? Math.round(l[k] * q) / q : 0; this.h[1] = r ? Math.round(r[k] * q) / q : 0; this.c = down; }
      this.c--;
      out[0][k] = this.h[0]; if (out[1]) out[1][k] = this.h[1];
    }
    return true;
  }
}
class Pitch extends AudioWorkletProcessor {
  // Two read heads on a delay line, each moving at the pitch ratio and faded in and out (sin^2) over its grain;
  // a head that wraps jumps one grain back (or on) to where the waveform matches what the other head plays now
  // (a cross-correlation over +-S), so the phase runs on and the pitch is exact (no slip per grain).
  static get parameterDescriptors(){ return [{ name: 'st', defaultValue: 0, minValue: -24, maxValue: 24, automationRate: 'k-rate' }]; }
  constructor(){
    super(); this.N = 32768; this.W = Math.round(sampleRate * 0.05); this.S = Math.round(sampleRate * 0.008); this.Lc = Math.round(sampleRate * 0.006);
    this.MIN = this.Lc + this.S + 8;
    this.L = new Float32Array(this.N); this.R = new Float32Array(this.N); this.M = new Float32Array(this.N);
    this.w = 0; this.dir = 0; this.h = [{ d: this.MIN + this.W, ph: 0 }, { d: this.MIN + this.W / 2, ph: 0.5 }];
    this.done = false; this.port.onmessage = e => { if (e.data && e.data.end) this.done = true; };
  }
  corr(xa, xb){
    const N = this.N, M = this.M, Lc = this.Lc; let dot = 0, en = 1e-9;
    for (let k = 0; k < Lc; k += 2){ const a = M[(((xa - k) % N) + N) % N], b = M[(((xb - k) % N) + N) % N]; dot += a * b; en += b * b; }
    return dot / Math.sqrt(en);
  }
  jump(h, o, up){
    const W = this.W, S = this.S, w = this.w;
    const dn = h.d + (up ? W : -W), xo = w - Math.round(o.d);
    let best = 0, bv = -Infinity;
    for (let s = -S; s <= S; s += 2){
      const d = dn + s; if (d < this.MIN || d > this.N - W - 64) continue;
      const v = this.corr(xo, w - Math.round(d)); if (v > bv){ bv = v; best = s; }
    }
    for (const s of [best - 1, best + 1]){ const d = dn + s; if (d >= this.MIN && d <= this.N - W - 64){ const v = this.corr(xo, w - Math.round(d)); if (v > bv){ bv = v; best = s; } } }
    h.d = Math.min(this.N - W - 64, Math.max(this.MIN, dn + best));
  }
  process(inputs, outputs, p){
    if (this.done) return false;
    const inp = inputs[0], out = outputs[0], n = out[0].length, N = this.N, L = this.L, R = this.R, M = this.M, H = this.h;
    const l = inp && inp[0], r = inp && (inp[1] || inp[0]);
    const step = 1 - Math.pow(2, p.st[0] / 12), inc = Math.abs(step) / this.W, dir = step < 0 ? 1 : step > 0 ? -1 : 0;
    if (dir && !this.dir && dir < 0){ this.h[0].d = this.MIN; this.h[1].d = this.MIN + this.W / 2; }   // down: the heads start short
    if (dir) this.dir = dir;
    const rd = (buf, x) => { const i = Math.floor(x), f = x - i, a = buf[((i % N) + N) % N], b = buf[(((i + 1) % N) + N) % N]; return a + (b - a) * f; };
    for (let k = 0; k < n; k++){
      const w = this.w; L[w] = l ? l[k] : 0; R[w] = r ? r[k] : 0; M[w] = 0.5 * (L[w] + R[w]);
      let oL = 0, oR = 0;
      for (let i = 0; i < 2; i++){
        const h = H[i];
        h.d += step; h.ph += inc;
        if (h.ph >= 1 || h.d < this.MIN || h.d > this.MIN + this.W + this.S){ h.ph -= Math.floor(h.ph); this.jump(h, H[1 - i], h.d < this.MIN + this.W / 2); }
        const g = Math.sin(Math.PI * h.ph), gg = g * g, x = w - h.d;
        oL += gg * rd(L, x); oR += gg * rd(R, x);
      }
      out[0][k] = oL; if (out[1]) out[1][k] = oR;
      this.w = (w + 1) % N;
    }
    return true;
  }
}
class Tape extends AudioWorkletProcessor {
  constructor(){
    super(); this.cap = Math.round(sampleRate * 4); this.L = new Float32Array(this.cap); this.R = new Float32Array(this.cap); this.prog = null; this.done = false;
    this.port.onmessage = e => { const m = e.data; if (m.end) this.done = true; else { m.pos = null; this.prog = m; } };
  }
  process(inputs, outputs){
    if (this.done) return false;
    const inp = inputs[0], out = outputs[0], n = out[0].length, f0 = currentFrame, cap = this.cap;
    const l = inp && inp[0], r = inp && (inp[1] || inp[0]);
    for (let k = 0; k < n; k++){ const j = (f0 + k) % cap; this.L[j] = l ? l[k] : 0; this.R[j] = r ? r[k] : 0; }
    const oL = out[0], oR = out[1];
    let p = this.prog;
    for (let k = 0; k < n; k++){
      let vl = 0, vr = 0;
      if (p){
        const f = f0 + k, u = (f - p.start) / p.stepFrames;
        if (u >= p.rate.length - 1){ this.prog = p = null; }
        else if (u >= 0){
          if (p.pos == null) p.pos = f - 3;
          const i = Math.floor(u), rate = p.rate[i] + (p.rate[i + 1] - p.rate[i]) * (u - i);
          p.pos = Math.max(f - cap + 64, Math.min(f - fxReadAhead(rate), p.pos));
          vl = fxRead(this.L, cap, p.pos, rate); vr = fxRead(this.R, cap, p.pos, rate);
          p.pos += rate;
        }
      }
      oL[k] = vl; if (oR) oR[k] = vr;
    }
    return true;
  }
}
registerProcessor('djfx-crush', Crush);
registerProcessor('djfx-pitch', Pitch);
registerProcessor('djfx-tape', Tape);`;

const workletLoads = new WeakMap();
/** Load the FX worklets into `ctx` once (a promise; rejects without AudioWorklet). */
function loadWorklets(ctx) {
    if (!ctx || !ctx.audioWorklet || typeof AudioWorkletNode === 'undefined') return Promise.reject(new Error('no AudioWorklet'));
    let p = workletLoads.get(ctx);
    if (!p) {
        const url = URL.createObjectURL(new Blob([workletSource()], { type: 'text/javascript' }));
        p = ctx.audioWorklet.addModule(url).then(() => { URL.revokeObjectURL(url); p.ready = true; }, e => { URL.revokeObjectURL(url); throw e; });
        p.catch(() => {});
        workletLoads.set(ctx, p);
    }
    return p;
}
const workletReady = ctx => { const p = workletLoads.get(ctx); return !!(p && p.ready); };

// ── sound material ───────────────────────────────────────────────────────
const noiseBufs = new WeakMap();
/** 2 s of seeded stereo white noise at RMS 1, looped (one per context). */
function noiseBuffer(ctx) {
    let b = noiseBufs.get(ctx);
    if (b) return b;
    const sr = ctx.sampleRate, n = Math.round(2 * sr);
    b = ctx.createBuffer(2, n, sr);
    let st = 0x2545f491 >>> 0;
    const rnd = () => { st = (Math.imul(st, 1664525) + 1013904223) >>> 0; return st / 2147483648 - 1; };
    for (let c = 0; c < 2; c++) { const d = b.getChannelData(c); for (let k = 0; k < n; k++) d[k] = rnd() * Math.sqrt(3); }
    noiseBufs.set(ctx, b);
    return b;
}

/** Room models: pre-delay, early reflections [s, level], how fast the highs
 * die (damp x decay), the lowpass over the tail from fc0 to fc1, the onset,
 * and the spring's flutter (a repeat every `flutter` s). */
const ROOM_MODEL = {
    room:   { pre: 0.003, er: [[0.0071, 0.55], [0.0119, 0.42], [0.0173, 0.33], [0.0237, 0.26], [0.0311, 0.2]], damp: 0.25, fc0: 9000, fc1: 2200, onset: 0.004 },
    hall:   { pre: 0.022, er: [[0.0193, 0.32], [0.0311, 0.27], [0.0467, 0.22], [0.0613, 0.16]], damp: 0.4, fc0: 10000, fc1: 1800, onset: 0.03 },
    plate:  { pre: 0.0, er: [], damp: 0.7, fc0: 15000, fc1: 6000, onset: 0.002 },
    spring: { pre: 0.002, er: [[0.0313, 0.4], [0.0626, 0.28], [0.0939, 0.2]], damp: 0.35, fc0: 6000, fc1: 2500, onset: 0.003, flutter: 0.0313 },
};
/** A stereo impulse response for `room` lasting `decay` seconds to -60 dB,
 * seeded (the same room every time), unit energy like DJCore.reverbImpulse. */
function reverbIR(sr, room, decay) {
    const m = ROOM_MODEL[room] || ROOM_MODEL.hall;
    const n = Math.round(sr * Math.min(8.5, decay * 1.15 + m.pre)), pre = Math.round(sr * m.pre);
    const chans = [];
    for (let c = 0; c < 2; c++) {
        let st = (0x9e3779b9 ^ (c * 7919 + ROOMS.indexOf(room) * 104729)) >>> 0;
        const rnd = () => { st = (st + 0x6D2B79F5) >>> 0; let x = Math.imul(st ^ (st >>> 15), st | 1); x ^= x + Math.imul(x ^ (x >>> 7), x | 61); return (((x ^ (x >>> 14)) >>> 0) / 4294967296) * 2 - 1; };
        const d = new Float32Array(n);
        let lpv = 0, e = 0;
        for (let k = pre; k < n; k++) {
            const t = (k - pre) / sr;
            const fc = m.fc1 + (m.fc0 - m.fc1) * Math.exp(-t / (m.damp * decay));
            lpv += (1 - Math.exp(-2 * Math.PI * fc / sr)) * (rnd() - lpv);
            let env = Math.exp(-6.91 * t / decay) * Math.min(1, t / m.onset);
            if (m.flutter) env *= 1 + 0.35 * Math.cos(2 * Math.PI * t / m.flutter) * Math.exp(-t / (0.5 * decay));
            d[k] = lpv * env;
        }
        for (const [s, lv] of m.er) {         // early reflections, a little apart left and right
            const k = pre + Math.round((s * (c ? 1.07 : 0.94)) * sr);
            if (k < n) { d[k] += lv * (c ? -1 : 1) * 0.6; if (k + 1 < n) d[k + 1] += lv * 0.3; }
        }
        for (let k = 0; k < n; k++) e += d[k] * d[k];
        const g = 1 / Math.sqrt(e || 1);
        for (let k = 0; k < n; k++) d[k] *= g;
        chans.push(d);
    }
    return chans;
}

// ── clocks ───────────────────────────────────────────────────────────────
/** A clock from a function beat -> context time (NaN when it can no longer
 * say, e.g. after its deck stopped): it then carries on from the last time it
 * could, at that tempo (a tail outlives its deck). */
function makeClock(fn, secFn) {
    // secFn(b): the length of beat b in seconds as the deck plays it now (the grid's beat over the deck's
    // current rate). Without it a beat is the difference of two heard times; a stretch deck's time map may
    // sit up to 512 samples off between transients, so that difference can be ~10 ms off: delay times and
    // LFO rates take secFn when the caller has one
    let a = null;
    const sec = b => { const v = secFn ? secFn(b) : NaN; return Number.isFinite(v) && v > 0 ? v : NaN; };
    const clock = {
        beatTime(b) {
            const v = fn(b);
            if (Number.isFinite(v)) {
                let s1 = sec(b);
                if (!Number.isFinite(s1)) { const v1 = fn(b + 1); s1 = Number.isFinite(v1) && v1 > v ? v1 - v : NaN; }
                if (Number.isFinite(s1)) a = { b, t: v, sec: s1 };
                return v;
            }
            return a ? a.t + (b - a.b) * a.sec : NaN;
        },
        beatSec(b) {
            const v = sec(b);
            return Number.isFinite(v) ? v : clock.beatTime(b + 1) - clock.beatTime(b);
        },
    };
    return clock;
}
/** A steady grid: beat 0 at context time t0, beatSec seconds a beat (tests, the view). */
const gridClock = (t0, beatSec) => ({ beatTime: b => t0 + b * beatSec, beatSec: () => beatSec });

// ── lanes: one AudioParam's points in beats, put on the clock ahead ─────
/** Point kinds: 'step' (MIN_RAMP: down ends on the beat, up starts on it),
 * 'end' (a MIN_RAMP ramp ending on the beat, either way: crossfades),
 * 'start' (a MIN_RAMP ramp starting on it), 'ramp' (from the last point, lin
 * or exp), 'hold' (stays: anchors the next ramp). `dt` shifts a point by
 * seconds (sends open 25 ms early). Lanes of one param may share their state
 * (`shared`: the unit's dry gain, one move after another). */
class Lane {
    constructor(param, v0, exp, shared) {
        this.p = param; this.s = shared || { v: v0, t: -Infinity }; this.exp = !!exp; this.pts = []; this.i = 0;
        if (!shared) param.value = v0;
    }
    get v() { return this.s.v; }
    add(b, v, k, o) { this.pts.push(Object.assign({ b, v, k: k || 'step' }, o || {})); return this; }
    sort() { this.pts.sort((x, y) => (x.b - y.b) || ((x.dt || 0) - (y.dt || 0))); }
    /** Put the points that fall before `horizon` on the clock. */
    run(clock, horizon, now) {
        while (this.i < this.pts.length) {
            const q = this.pts[this.i], T = clock.beatTime(q.b) + (q.dt || 0);
            if (!(T < horizon)) break;
            q.T = T;
            this.put(T, q.v, q.k, now, q.x);
            this.i++;
        }
    }
    pending() { return this.i < this.pts.length; }
    /** How far the clock has moved the last point already put on it (when it is later than `after`). */
    drift(clock, after) {
        const q = this.i > 0 ? this.pts[this.i - 1] : null;
        return q && q.T > after ? Math.abs(clock.beatTime(q.b) + (q.dt || 0) - q.T) : 0;
    }
    /** The tempo moved since the points were put on the clock: take back those after `at` (holding the
     * value there) so the next run puts them again where the beats now fall. */
    reaim(at) {
        let j = this.i;
        while (j > 0 && this.pts[j - 1].T > at) j--;
        if (j === this.i) return false;
        const v = this.valueAt(at), p = this.p;
        if (p.cancelAndHoldAtTime) p.cancelAndHoldAtTime(at); else { p.cancelScheduledValues(at); p.setValueAtTime(v, at); }
        this.segs = (this.segs || []).filter(g => g.a <= at);
        const g = this.segs[this.segs.length - 1];
        if (g && g.b > at) { g.b = at; g.v1 = v; }
        this.s.v = v; this.s.t = at; this.i = j;
        return true;
    }
    /** The value this lane put on its param for time `t` (from the segments it scheduled). */
    valueAt(t) {
        // before every segment that starts after t: the value the earliest of them starts from (the param holds it
        // until then); the lane's state is already the value after them (a re-aim before a lane's first point
        // took 1 for the send's value while the param still held 0, and the send never opened)
        const segs = this.segs || [];
        let held = null;
        for (let k = segs.length - 1; k >= 0; k--) {
            const g = segs[k];
            if (g.a > t) { held = g.v0; continue; }
            if (t >= g.b || g.b <= g.a) return g.v1;
            const f = (t - g.a) / (g.b - g.a);
            return g.exp && g.v0 > 0 && g.v1 > 0 ? g.v0 * Math.pow(g.v1 / g.v0, f) : g.v0 + (g.v1 - g.v0) * f;
        }
        return held != null ? held : this.s.v;
    }
    seg(a, b, v0, v1, exp) {
        const segs = this.segs || (this.segs = []);
        segs.push({ a, b, v0, v1, exp });
        if (segs.length > 64) segs.splice(0, segs.length - 32);
    }
    put(T, v, k, now, x) {
        const p = this.p, s = this.s, exp = x ? x === 'exp' : this.exp;
        const fix = val => (exp ? Math.max(1e-4, val) : val);
        const ramp = (val, at) => (exp ? p.exponentialRampToValueAtTime(fix(val), at) : p.linearRampToValueAtTime(val, at));
        if (k === 'hold') {
            const at = Math.max(T, now, s.t);
            p.setValueAtTime(fix(s.v), at); this.seg(at, at, s.v, s.v, exp); s.t = at;
            return;
        }
        if (k === 'ramp') {
            if (s.t < now) { p.setValueAtTime(fix(s.v), now); s.t = now; }
            const at = Math.max(T, s.t + 1e-4);
            ramp(v, at); this.seg(s.t, at, s.v, v, exp); s.t = at; s.v = v;
            return;
        }
        if (v === s.v) return;
        let a, b;
        if (k === 'end') { a = T - MIN_RAMP; b = T; }
        else if (k === 'start') { a = T; b = T + MIN_RAMP; }
        else if (v < s.v) { a = T - MIN_RAMP; b = T; }     // step down ends on the beat
        else { a = T; b = T + MIN_RAMP; }                  // step up starts on it
        if (a < s.t) { b += s.t - a; a = s.t; }
        if (a < now) { b += now - a; a = now; }
        p.setValueAtTime(fix(s.v), a); ramp(v, b);
        this.seg(a, b, s.v, v, exp);
        if (exp && v <= 1e-4) p.setValueAtTime(0, b + 1e-4);   // an exponential ramp never reaches 0: silent after it
        s.t = b; s.v = v;
    }
    /** Drop the points not yet on the clock and the events after `at`. */
    cut(at) {
        this.pts.length = this.i;
        const p = this.p;
        if (p.cancelAndHoldAtTime) p.cancelAndHoldAtTime(at); else { p.cancelScheduledValues(at); p.setValueAtTime(this.s.v, at); }
        this.s.t = at;
        return this.s.v;
    }
}

/** A continuous curve from beat b0 (value v0) to b1 (v1) as pieces of at
 * most SUB_BEAT, so it follows the clock: kinds lin, exp, eqp (equal power). */
function curvePoints(b0, v0, b1, v1, kind) {
    const out = [], span = b1 - b0;
    if (span <= 0) return [[b1, v1]];
    const n = Math.max(1, Math.ceil(span / Math.min(SUB_BEAT, Math.max(span / 8, 1 / 32))));
    for (let i = 1; i <= n; i++) {
        const f = i / n;
        let v;
        if (kind === 'exp') v = Math.max(1e-4, v0) * Math.pow(Math.max(1e-4, v1) / Math.max(1e-4, v0), f);
        else if (kind === 'eqp') v = v1 >= v0 ? v0 + (v1 - v0) * Math.sin(f * Math.PI / 2) : v1 + (v0 - v1) * Math.cos(f * Math.PI / 2);
        else v = v0 + (v1 - v0) * f;
        out.push([b0 + span * f, v]);
    }
    return out;
}
/** A ramp on a lane: hold at b0, pieces to b1. */
function laneCurve(lane, b0, v0, b1, v1, kind, x) {
    lane.add(b0, v0, 'hold');
    for (const [b, v] of curvePoints(b0, v0, b1, v1, kind)) lane.add(b, v, 'ramp', x ? { x } : null);
}

// ── the unit ─────────────────────────────────────────────────────────────
let moveSeq = 0;

class FxUnit {
    /** opts: name (deck A-D or 'master'), kind ('color'|'beat'), irCache,
     * rack, deck (the engine Deck), trickDeck (DJTricks' view of the deck,
     * for roll and masher: a function or an object). */
    constructor(ctx, opts) {
        const o = opts || {};
        this.ctx = ctx; this.name = o.name || '?'; this.kind = o.kind || 'beat'; this.irCache = o.irCache || {};
        this.rack = o.rack || null; this.trickDeck = o.trickDeck || null; this.deck = o.deck || null;
        this.input = ctx.createGain(); this.dry = ctx.createGain(); this.output = ctx.createGain();
        this.input.connect(this.dry).connect(this.output);
        probeCycle(ctx);                                  // what this browser adds to a delay cycle (echo repeats)
        this.dryState = { v: 1, t: -Infinity };
        this.handles = []; this.dropped = 0; this.lastDrop = null; this.armed = 0;
    }

    /** Arm `move` (an EFFECT of the plan, contract section 3) on `clock`:
     * builds its wet graph now; returns its handle, or null (dropped: busy,
     * too late, unknown, needs a worklet that is not there). */
    arm(move, clock) {
        const ctx = this.ctx, type = move && move.type;
        const drop = why => { this.dropped++; this.lastDrop = why; if (this.rack) this.rack.noteDrop(this, why); return null; };
        if (TYPES.indexOf(type) < 0) return drop('unknown type ' + type);
        if (NEEDS_WORKLET.indexOf(type) >= 0 && !workletReady(ctx)) return drop('needs a worklet');
        const beatSec = clock.beatSec(0);
        if (!(beatSec > 0.05 && beatSec < 3)) return drop('no tempo');
        const now = ctx.currentTime, T0 = clock.beatTime(0);
        if (!(T0 - now >= FX_MIN_LEAD * 0.5)) return drop('too late');
        let beats = Math.max(1, Math.round(Number(move.beats) || (type === 'roll' || type === 'masher' ? 4 : 1)));   // FX_OFF_GRID: whole beats
        if (type === 'roll' || type === 'masher') beats = Math.max(4, Math.round(beats / 4) * 4);                // rendered in bars
        const p = resolveParams(type, move.params);
        let tail = Number(move.tail_beats);
        if (move.tail_beats === 'phrase' && Number.isFinite(move._phraseTail)) tail = move._phraseTail;
        else if (!Number.isFinite(tail) || tail < 0) tail = TAIL_DEFAULT[type] != null ? TAIL_DEFAULT[type] : type === 'reverb' ? Math.ceil(p.decay / beatSec) : 0;
        tail = Math.round(tail);
        // busy: one move at a time; a tail may ring under the next one (two graphs at most)
        const live = this.handles.filter(h => !h.freed);
        if (live.some(h => !h.stopped && h.t1 > T0 + 1e-4)) return drop('unit busy');
        if (live.length >= MAX_GRAPHS) return drop('two graphs ringing');
        const h = {
            id: ++moveSeq, move, type, unit: this, clock, p, beats, tail, beatSec0: beatSec,
            t0: T0, t1: clock.beatTime(beats), tailEnd: clock.beatTime(beats + tail), nodes: [], sources: [], worklets: [], lanes: [], shots: [], tricks: [],
            delays: [], lfos: [], knobs: {}, auto: {}, wet: null, wetScale: 1, stopped: false, started: false, freed: false, armedAt: now,
        };
        try { BUILD[type](this, h, p); } catch (e) { this.free(h); return drop('build: ' + (e && e.message)); }
        if (h.dropWhy) { this.free(h); return drop(h.dropWhy); }
        this.applyAuto(h, move.auto);
        for (const l of h.lanes) l.sort();
        this.handles.push(h);
        this.armed++;
        this.tick(now);
        return h;
    }

    /** The plan's `auto` entries [beat, param, value, kind] onto the move's lanes. */
    applyAuto(h, auto) {
        if (!Array.isArray(auto)) return;
        const last = {};
        for (const a of auto.slice().sort((x, y) => x[0] - y[0])) {
            const [b, name, value, kind] = a;
            const tgt = h.auto[name];
            if (!tgt || !Number.isFinite(+b) || !Number.isFinite(+value)) continue;
            const v = tgt.f ? tgt.f(+value) : +value;
            const k = kind === 'lin' || kind === 'exp' || kind === 'eqp' ? kind : 'step';
            const prev = last[name] || { b: 0, v: tgt.lane.v };
            if (k === 'step') tgt.lane.add(+b, v, 'step');
            else laneCurve(tgt.lane, prev.b, prev.v, +b, v, k, tgt.x || (k === 'exp' ? 'exp' : null));
            last[name] = { b: +b, v };
        }
    }

    /** Put what falls within FX_LOOKAHEAD on the clock; re-aim delays and LFOs
     * when the tempo moves; free graphs whose tail is over. */
    tick(t) {
        if (!this.handles.length) return;
        const now = this.ctx.currentTime, horizon = Math.max(t || 0, now) + FX_LOOKAHEAD;
        for (const h of this.handles) {
            if (h.freed) continue;
            // a transition effect's clock ends with its mix (NaN after): a tail that rings on past it keeps the
            // beat it last had, so its points still go on and the graph is freed at its end (else: never freed, a
            // NaN end never passes, and the wet stays up; read from the code, not seen in a recording)
            if (!Number.isFinite(h.clock.beatTime(0)) && Number.isFinite(h.t0) && Number.isFinite(h.t1)) {
                h.clock = gridClock(h.t0, (h.t1 - h.t0) / Math.max(1, h.beats)); h.clockKept = true;
            }
            const c = h.clock;
            if (!h.stopped) { h.t0 = c.beatTime(0); h.t1 = c.beatTime(h.beats); h.tailEnd = c.beatTime(h.beats + h.tail); }
            if (now >= h.t0) h.started = true;
            if (!h.stopped) {
                // the deck's tempo moved (a drift or glide step) since points were put on the clock: put them again
                let moved = 0;
                for (const l of h.lanes) moved = Math.max(moved, l.drift(c, now + REAIM_SAFE));
                if (moved > REAIM_MIN) { for (const l of h.lanes) l.reaim(now + REAIM_SAFE); h.reaims = (h.reaims || 0) + 1; }
            }
            for (const l of h.lanes) l.run(c, horizon, now);
            for (const s of h.shots) if (!s.done) { const T = c.beatTime(s.b); if (T < horizon) { s.done = true; s.fn(Math.max(T, now)); } }
            // the delays follow the deck's tempo through the tail too: a deck still gliding
            // (the drift after a mix) moved its beat under a ringing echo, repeat by repeat
            if (!h.stopped && (h.delays.length || h.lfos.length) && now < h.tailEnd) {
                const sec = c.beatSec(Math.max(0, (now - h.t0) / h.beatSec0));
                if (Number.isFinite(sec) && sec > 0 && Math.abs(sec / (h.aimSec || h.beatSec0) - 1) > RERATE) {
                    h.aimSec = sec;
                    const late = cycleLate(this.ctx);
                    for (const d of h.delays) if (!d.lane || !d.lane.pending()) d.param.setTargetAtTime(Math.max(d.min || 0, d.beats * sec - (d.cycle ? late : 0)), now, RERATE_TAU);
                    for (const o of h.lfos) o.param.setTargetAtTime(1 / (o.beats * sec), now, RERATE_TAU);
                }
            }
            if (now > (h.freeAt != null ? h.freeAt : h.tailEnd + 0.1)) this.free(h);
        }
        if (this.handles.length > 4) this.handles = this.handles.filter(h => !h.freed);
    }

    /** Stop every move from `t`: tails false: a STOP_FADE fade, then the
     * nodes are freed; true: the input shuts on `t` (a beat) and a time
     * effect's tail rings out over its tail beats (at least one), fading over
     * the last. */
    stop(t, tails) {
        const now = this.ctx.currentTime, at = Math.max(t, now + 0.002);
        for (const h of this.handles) {
            if (h.freed) continue;
            if (!h.started && h.t0 > at + MIN_RAMP) { this.free(h); continue; }   // not heard yet
            if (h.stopped && tails) continue;
            h.stopped = true;
            for (const k of h.tricks) { try { k.stop(at); } catch (e) { /* gone */ } }
            for (const s of h.shots) s.done = true;
            const isTime = TIME_TYPES.indexOf(h.type) >= 0;
            const beatSec = h.clock.beatSec(h.beats), tailSec = tails && isTime ? Math.max(1, h.tail) * beatSec : 0;
            for (const l of h.lanes) {
                const v = l.cut(at);
                if (l.dry) l.put(tails ? at : at + STOP_FADE, 1, tails ? 'end' : 'ramp', now);
                else if (l === h.sendLane || l.shutOnStop) l.put(tails ? at : at + STOP_FADE, 0, tails ? 'end' : 'ramp', now);
                else if (l === h.wetLane && tailSec > 0) { l.put(at + tailSec - Math.min(tailSec, beatSec), v, 'hold', now); l.put(at + tailSec, 0, 'ramp', now); }
                else if (l === h.wetLane) l.put(tails ? at : at + STOP_FADE, 0, tails ? 'end' : 'ramp', now);
            }
            if (h.tapeWet) { h.tapeWet.gain.cancelScheduledValues(at); h.tapeWet.gain.setValueAtTime(h.tapeWet.gain.value, at); h.tapeWet.gain.linearRampToValueAtTime(0, at + STOP_FADE); }
            h.t1 = Math.min(h.t1, at);
            h.tailEnd = at + Math.max(tailSec, STOP_FADE);
            h.freeAt = h.tailEnd + 0.05;
            if (!tails && typeof setTimeout === 'function' && !this.ctx.startRendering) setTimeout(() => this.free(h), (h.freeAt - now) * 1000 + 30);
        }
    }

    /** Disconnect and release a move's nodes. */
    free(h) {
        if (h.freed) return;
        h.freed = true;
        for (const s of h.sources) { try { s.stop(); } catch (e) { /* not started */ } }
        for (const w of h.worklets) { try { w.port.postMessage({ end: true }); } catch (e) { /* gone */ } }
        for (const n of h.nodes) { try { n.disconnect(); } catch (e) { /* gone */ } }
        if (h.tap) { try { this.input.disconnect(h.tap); } catch (e) { /* gone */ } }
        h.nodes = []; h.sources = []; h.worklets = [];
    }

    /** Live wet graphs (freed ones excluded). */
    liveGraphs() { let n = 0; for (const h of this.handles) if (!h.freed) n++; return n; }

    /** The unit's state for the deck view (contract 2.6), or null when idle. */
    readState(t) {
        let h = null;
        for (const x of this.handles) if (!x.freed && (!h || x.t0 >= h.t0)) h = x;
        if (!h) return null;
        const on = !h.stopped && t >= h.t0 && t < h.t1;
        let wet = 0;
        if (h.wet) wet = h.wet.gain.value * h.wetScale;
        else if (h.ownsDry && on) wet = 1 - this.dry.gain.value;
        const knobs = Object.assign({}, h.knobs);
        if (h.live) for (const k of Object.keys(h.live)) knobs[k] = h.live[k].value;
        return { type: h.type, unit: this.kind, on, wet: clamp(wet, 0, 1), knobs, t0: h.t0, t1: h.t1, tailEnd: h.tailEnd, beats: h.beats };
    }
}

// ── the effects ──────────────────────────────────────────────────────────
const mk = (h, n) => { h.nodes.push(n); return n; };
const gain = (u, h, v) => { const g = mk(h, u.ctx.createGain()); g.gain.value = v; return g; };
const biquad = (u, h, type, f, q) => { const b = mk(h, u.ctx.createBiquadFilter()); b.type = type; b.frequency.value = f; b.Q.value = q == null ? 0.7 : q; return b; };
const tapIn = (u, h, node) => { u.input.connect(node); h.tap = node; };
const pushLane = (h, lane) => { h.lanes.push(lane); return lane; };
/** The move's lane on the unit's dry gain (shared state: one move after another). */
function dryLane(u, h) {
    const l = new Lane(u.dry.gain, 1, false, u.dryState);
    l.dry = true; h.ownsDry = true; h.lanes.push(l);
    return l;
}

/** A send (input -> send gain) that opens FX_SEND_EARLY before beat 0 and
 * shuts FX_SEND_SHUT before the end, and a wet gain that fades over the last
 * tail beat to 0 on beatTime(beats + tail). */
function sendAndWet(u, h, wetLevel, open) {
    const send = gain(u, h, 0), wet = gain(u, h, wetLevel);
    tapIn(u, h, send);
    wet.connect(u.output);
    h.sendLane = new Lane(send.gain, 0);
    // `open` beats: the send fades in over them from beat 0 (a wash enters, it does not jump in)
    if (open > 0) laneCurve(h.sendLane, 0, 0, open, 1, 'eqp');
    else h.sendLane.add(0, 1, 'end', { dt: -FX_SEND_EARLY });
    h.sendLane.add(h.beats, 0, 'end', { dt: -FX_SEND_SHUT });
    h.wetLane = new Lane(wet.gain, wetLevel);
    const te = h.beats + h.tail;
    h.wetLane.add(Math.max(0, te - 1), wetLevel, 'hold').add(te, 0, 'ramp');
    h.lanes.push(h.sendLane, h.wetLane);
    h.wet = wet;
    h.auto = { wet: { lane: h.wetLane } };
    return { send, wet };
}
/** A series effect (colour filter, crush, pitch): the dry fades out as the
 * wet path fades in, both complete on beat 0, and back, complete on the end
 * beat (the dry is whole on the one). `level` is the wet path's share. */
function crossfade(u, h, wetIn, wetOut, level) {
    tapIn(u, h, wetIn);
    const wet = gain(u, h, 0);
    wetOut.connect(wet).connect(u.output);
    const w = clamp(level, 0, 1);
    h.wetLane = new Lane(wet.gain, 0).add(0, w, 'end').add(h.beats, 0, 'end');
    h.lanes.push(h.wetLane);
    dryLane(u, h).add(0, 1 - w, 'end').add(h.beats, 1, 'end');
    h.wet = wet;
    h.auto = { wet: { lane: h.wetLane } };
    return wet;
}
/** Equal loudness: the dry level d that keeps the sum's power where the dry
 * alone was, for a wet copy at `m` whose power is `g` times the input's and
 * whose correlation with the dry is `rho` (d^2 + 2 d m rho sqrt(g) + m^2 g = 1;
 * rho 0: a delayed comb or a room, the copies add as power; a phaser's
 * all-pass copy stays mostly in phase, rho about 0.85, measured). */
const makeupDry = (m, g, rho) => {
    const r = (rho || 0) * m * Math.sqrt(g);
    return Math.max(0.2, -r + Math.sqrt(Math.max(0, r * r - m * m * g + 1)));
};
/** Flanger/phaser mix: the modulated copy goes up to wet/2 and the dry down
 * to equal power (`g` = the copy's power gain, e.g. a feedback
 * comb's 1/(1-fb^2)) over the first beat, back over the last one: the level
 * a listener hears stays put. */
function modMix(u, h, modOut, w, g, rho) {
    const wet = gain(u, h, 0);
    modOut.connect(wet).connect(u.output);
    const ramp = Math.min(1, h.beats / 4), m = clamp(w, 0, 1) / 2, half = m, dryTo = makeupDry(m, g || 1, rho);
    h.wetLane = new Lane(wet.gain, 0);
    laneCurve(h.wetLane, 0, 0, ramp, half, 'lin');
    laneCurve(h.wetLane, h.beats - ramp, half, h.beats, 0, 'lin');
    h.lanes.push(h.wetLane);
    const dl = dryLane(u, h);
    laneCurve(dl, 0, 1, ramp, dryTo, 'lin');
    laneCurve(dl, h.beats - ramp, dryTo, h.beats, 1, 'lin');
    h.wet = wet; h.wetScale = 2;
    h.auto = { wet: { lane: h.wetLane, f: v => clamp(v, 0, 1) / 2 } };
}
/** What a DelayNode feedback cycle adds to its delay time, in seconds: one render quantum in
 * Chrome, nothing in Firefox (each echo repeat then came 2.7 ms early, adding up: +8 ms by the
 * third). Measured once per sample rate on a tiny offline render (probeCycle); until that is
 * back, one quantum. */
const cycleLates = new Map();
function cycleLate(ctx) {
    const v = cycleLates.get(ctx.sampleRate);
    return typeof v === 'number' ? v : 128 / ctx.sampleRate;
}
const cycleProbes = new Map();
function probeCycle(ctx) {
    const sr = ctx.sampleRate;
    if (cycleProbes.has(sr)) return cycleProbes.get(sr);
    if (typeof OfflineAudioContext === 'undefined') return Promise.resolve(cycleLate(ctx));
    cycleLates.set(sr, null);
    let done;
    cycleProbes.set(sr, new Promise(res => { done = () => res(cycleLate(ctx)); }));
    try {
        const n = 2048, d = 256, o = new OfflineAudioContext(1, n, sr), imp = o.createBuffer(1, n, sr);
        imp.getChannelData(0)[64] = 1;
        const src = o.createBufferSource(), sum = o.createGain(), fb = o.createGain(), loop = o.createDelay(1);
        src.buffer = imp; fb.gain.value = 0.5; loop.delayTime.value = d / sr;
        src.connect(sum); sum.connect(o.destination); sum.connect(fb).connect(loop).connect(sum);
        src.start();
        o.startRendering().then(b => {
            const x = b.getChannelData(0);
            let k = -1;
            for (let i = 65 + d - 8; i < n; i++) if (x[i] > 0.25) { k = i; break; }
            const extra = k < 0 ? 128 : Math.round((k - 64 - d) / 128) * 128;      // whole quanta
            cycleLates.set(sr, Math.max(0, extra) / sr);
            done();
        }, () => { cycleLates.delete(sr); done(); });
    } catch (e) { cycleLates.delete(sr); done(); }
    return cycleProbes.get(sr);
}
/** A delay time in seconds for `beats` at the move's tempo (a feedback cycle: shorter by cycleLate). */
const delaySec = (u, h, beats, cycle) => {
    const q = 128 / u.ctx.sampleRate;
    return Math.min(15.9, Math.max(cycle ? q : 0, beats * h.beatSec0 - (cycle ? cycleLate(u.ctx) : 0)));
};

const BUILD = {
    echo(u, h, p) { echoLike(u, h, p, false); },
    spiral(u, h, p) { echoLike(u, h, p, true); },
    delay(u, h, p) {
        const ctx = u.ctx, { send, wet } = sendAndWet(u, h, p.wet);
        const d = mk(h, ctx.createDelay(16)), hp = biquad(u, h, 'highpass', p.hp, 0.7), lp = biquad(u, h, 'lowpass', p.lp, 0.5);
        d.delayTime.value = delaySec(u, h, p.beat, false);
        send.connect(d).connect(hp).connect(lp).connect(wet);
        h.delays.push({ param: d.delayTime, beats: p.beat });
        h.knobs = { beat: p.beat, hp: p.hp };
    },
    ping_pong(u, h, p) {
        // L repeats on 1, 3, 5... x the beat value, R on 2, 4...: two cycles of twice the time, each fed once
        const ctx = u.ctx, { send, wet } = sendAndWet(u, h, p.wet);
        send.channelCount = 1; send.channelCountMode = 'explicit';
        const hp = biquad(u, h, 'highpass', p.hp, 0.7), lp = biquad(u, h, 'lowpass', p.lp, 0.5);
        send.connect(hp).connect(lp);
        const side = (firstBeats, pan) => {
            const first = mk(h, ctx.createDelay(16)), loop = mk(h, ctx.createDelay(16)), fb = gain(u, h, p.feedback * p.feedback);
            const pn = mk(h, ctx.createStereoPanner()); pn.pan.value = pan;
            first.delayTime.value = delaySec(u, h, firstBeats * p.beat, false);
            loop.delayTime.value = delaySec(u, h, 2 * p.beat, true);
            const sum = gain(u, h, firstBeats === 1 ? 1 : p.feedback);
            lp.connect(first).connect(sum).connect(pn).connect(wet);
            sum.connect(fb).connect(loop).connect(sum);
            h.delays.push({ param: first.delayTime, beats: firstBeats * p.beat }, { param: loop.delayTime, beats: 2 * p.beat, cycle: true, min: 128 / ctx.sampleRate });
        };
        side(1, -0.9); side(2, 0.9);
        h.knobs = { beat: p.beat, feedback: p.feedback };
    },
    reverb(u, h, p) {
        // the send opens over a beat; the dry gives way to equal power while the wash builds (the room's
        // IR has unit energy: its wet adds wet^2 of the input's power) and is whole again on the end beat
        const open = Math.min(1, h.beats / 2), ctx = u.ctx, { send, wet } = sendAndWet(u, h, p.wet, open);
        const dryTo = makeupDry(p.wet, 1), dl = dryLane(u, h);
        const wa = h.move && Array.isArray(h.move.auto)
            ? h.move.auto.filter(a => a && a[1] === 'wet' && Number.isFinite(+a[0]) && Number.isFinite(+a[2])).sort((x, y) => x[0] - y[0]) : [];
        if (wa.length) {
            // the wet is automated (reverb_impact: 0 -> 1 over the wash): the dry gives way only as far as the wet
            // has come (equal power at each point). v8 tier 2 go loco 1914 -> 1394: on its own schedule the dry was
            // at 0.2 (-14 dB) after one beat with the wet at 0.5, and a short stop in the track under the wash
            // measured as a 95 ms silence gap in the master (14.2 dB down)
            let pb = 0, pw = clamp(p.wet, 0, 1);
            dl.add(0, 1, 'hold');
            for (const [b0, , v0, kind] of wa) {
                const b = +b0, w = clamp(+v0, 0, 1);
                if (kind === 'lin' || kind === 'exp' || kind === 'eqp') {
                    for (const [bb, ww] of curvePoints(pb, pw, b, w, kind)) dl.add(bb, makeupDry(clamp(ww, 0, 1), 1), 'ramp');
                } else dl.add(b, makeupDry(w, 1), 'step');
                pb = b; pw = w;
            }
            if (pb < h.beats) laneCurve(dl, Math.max(pb, h.beats - open), makeupDry(pw, 1), h.beats, 1, 'lin');
            else dl.add(h.beats, 1, 'end');            // whole again on the end beat (the cut: a mix's fader is shut there)
        } else {
            laneCurve(dl, 0, 1, open, dryTo, 'lin');
            laneCurve(dl, h.beats - open, dryTo, h.beats, 1, 'lin');
        }
        const key = `djfx:${p.room}:${p.decay.toFixed(2)}:${ctx.sampleRate}`;
        let ir = u.irCache[key];
        if (!ir) {
            const [l, r] = reverbIR(ctx.sampleRate, p.room, p.decay);
            ir = ctx.createBuffer(2, l.length, ctx.sampleRate); ir.getChannelData(0).set(l); ir.getChannelData(1).set(r);
            u.irCache[key] = ir;
        }
        const hp = biquad(u, h, 'highpass', p.hp, 0.6), conv = mk(h, ctx.createConvolver());
        conv.normalize = false; conv.buffer = ir;
        let last = send.connect(hp);
        if (p.predelay > 0) { const pd = mk(h, ctx.createDelay(0.2)); pd.delayTime.value = p.predelay / 1000; last = last.connect(pd); }
        last.connect(conv).connect(wet);
        if (p.shimmer > 0 && workletReady(ctx)) {
            // Shimmer (DJM-V10): the tail an octave up, fed back into the room, so it rises as it rings (breakdowns)
            const ps = mk(h, new AudioWorkletNode(ctx, 'djfx-pitch', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] }));
            h.worklets.push(ps);
            ps.parameters.get('st').value = 12;
            const shp = biquad(u, h, 'highpass', 600, 0), fbk = gain(u, h, p.shimmer), gap = mk(h, ctx.createDelay(0.1));
            gap.delayTime.value = 0.03;
            conv.connect(ps).connect(shp).connect(fbk).connect(gap).connect(conv);
        }
        h.knobs = { room: p.room, decay: p.decay, hp: p.hp, shimmer: p.shimmer };
    },
    filter(u, h, p) {
        const ctx = u.ctx, type = { lp: 'lowpass', hp: 'highpass', bp: 'bandpass' }[p.mode];
        // q is a plain Q (0.707: no bump; 12: a screaming peak); Web Audio reads a lowpass/highpass Q in dB
        const qOf = v => (p.mode === 'bp' ? v : 20 * Math.log10(v));
        // a ride opening away from its neutral end enters from it (FILTER_NEUTRAL), never in one step
        const opens = !(p.cycle > 0) && ((p.mode === 'hp' && p.to > p.from && p.from > FILTER_NEUTRAL.hp * 1.25)
                                       || (p.mode === 'lp' && p.to < p.from && p.from < FILTER_NEUTRAL.lp * 0.8));
        const entry = opens ? Math.min(FILTER_ENTRY_BEATS, h.beats / 4) : 0;
        const f0 = entry > 0 ? FILTER_NEUTRAL[p.mode] : p.from;
        const f = biquad(u, h, type, f0, qOf(p.q));
        crossfade(u, h, f, f, p.wet);
        h.live = { freq: f.frequency };
        h.knobs = { mode: p.mode, q: p.q };
        if (p.cycle > 0) {
            // the LFO filter (Beat FX FILTER): the cutoff swings between from and to every `cycle` beats, from `from` on beat 0
            const mid = Math.sqrt(p.from * p.to), cents = 1200 * Math.log2(Math.max(p.from, p.to) / Math.min(p.from, p.to)) / 2;
            f.frequency.value = mid;
            const lfo = mk(h, ctx.createOscillator()), depth = gain(u, h, cents * (p.from < p.to ? 1 : -1));
            lfo.setPeriodicWave(ctx.createPeriodicWave(new Float32Array([0, -1]), new Float32Array([0, 0]), { disableNormalization: true }));   // -cos: starts at -1
            lfo.frequency.value = 1 / (p.cycle * h.beatSec0);
            lfo.connect(depth).connect(f.detune);
            h.sources.push(lfo); h.lfo = lfo;
            h.lfos.push({ param: lfo.frequency, beats: p.cycle });
            h.shots.push({ b: 0, fn: T => lfo.start(T) });
            h.knobs.cycle = p.cycle;
        } else {
            const lane = pushLane(h, new Lane(f.frequency, f0, true));
            if (entry > 0) laneCurve(lane, 0, f0, entry, p.from, 'exp', 'exp');
            laneCurve(lane, entry, p.from, h.beats, p.to, 'exp', 'exp');
            h.auto.freq = { lane, x: 'exp' };
        }
        h.auto.q = { lane: pushLane(h, new Lane(f.Q, qOf(p.q))), f: v => qOf(clamp(v, 0.5, 12)) };
    },
    noise(u, h, p) {
        const ctx = u.ctx, src = mk(h, ctx.createBufferSource());
        src.buffer = noiseBuffer(ctx); src.loop = true;
        const riser = p.shape !== 'sweep_down';
        const f0 = riser ? p.from : p.to, f1 = riser ? p.to : p.from;
        const filt = biquad(u, h, riser ? 'highpass' : 'lowpass', f0, 0.9);
        const nyq = ctx.sampleRate / 2;
        // the filter takes power off white noise: `level` is the RMS where the move peaks (a riser's end, a sweep down's start)
        const comp = riser ? 1 / Math.sqrt(Math.max(0.05, 1 - f1 / nyq)) : 1 / Math.sqrt(Math.max(0.02, f0 / nyq));
        const lvl = p.level * p.wet * comp;
        const g = gain(u, h, 1e-4);
        src.connect(filt).connect(g).connect(u.output);
        h.sources.push(src);
        h.shots.push({ b: 0, fn: T => src.start(Math.max(ctx.currentTime, T - 0.05)) }, { b: h.beats, fn: T => src.stop(T + 0.01) });
        const end = h.beats - MIN_RAMP / h.beatSec0;
        const fl = pushLane(h, new Lane(filt.frequency, f0, true));
        laneCurve(fl, 0, f0, h.beats, f1, 'exp', 'exp');
        const gl = pushLane(h, new Lane(g.gain, 1e-4, true));
        if (riser) { gl.add(0, lvl * 0.03, 'end'); laneCurve(gl, 0, lvl * 0.03, end, lvl, 'exp', 'exp'); }
        else { gl.add(0, lvl, 'end'); laneCurve(gl, 0, lvl, end, lvl * 0.03, 'exp', 'exp'); }
        gl.add(h.beats, 1e-4, 'end');               // cut on the one
        gl.shutOnStop = true;
        h.wet = g; h.wetScale = lvl > 0 ? 1 / lvl : 1;
        h.live = { freq: filt.frequency };
        h.knobs = { shape: p.shape, level: p.level };
        h.auto = { freq: { lane: fl, x: 'exp' } };
    },
    crush(u, h, p) {
        const ctx = u.ctx;
        const node = mk(h, new AudioWorkletNode(ctx, 'djfx-crush', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] }));
        h.worklets.push(node);
        node.parameters.get('bits').value = p.bits; node.parameters.get('down').value = p.down;
        let out = node;
        if (p.hp > 0) out = node.connect(biquad(u, h, 'highpass', p.hp, 0.7));
        crossfade(u, h, node, out, p.wet);
        h.knobs = { bits: p.bits, down: p.down };
        h.auto.bits = { lane: pushLane(h, new Lane(node.parameters.get('bits'), p.bits)) };
        h.auto.down = { lane: pushLane(h, new Lane(node.parameters.get('down'), p.down)) };
    },
    flanger(u, h, p) {
        const ctx = u.ctx, q = 128 / ctx.sampleRate;
        const d = mk(h, ctx.createDelay(0.05)), fb = gain(u, h, p.feedback);
        // a delay in a feedback cycle cannot go under one render quantum: the sweep sits just above it
        d.delayTime.value = q + 0.0003 + p.depth_ms / 2000;
        const lfo = mk(h, ctx.createOscillator()), depth = gain(u, h, p.depth_ms / 2000);
        lfo.type = 'triangle'; lfo.frequency.value = 1 / (p.cycle * h.beatSec0);
        lfo.connect(depth).connect(d.delayTime);
        tapIn(u, h, d);
        d.connect(fb).connect(d);
        modMix(u, h, d, p.wet, 1 / (1 - p.feedback * p.feedback));
        h.sources.push(lfo); h.lfo = lfo; h.lfos.push({ param: lfo.frequency, beats: p.cycle });
        h.shots.push({ b: 0, fn: T => lfo.start(T) });
        h.knobs = { cycle: p.cycle, depth_ms: p.depth_ms, feedback: p.feedback };
        h.auto.feedback = { lane: pushLane(h, new Lane(fb.gain, p.feedback)) };
    },
    phaser(u, h, p) {
        const ctx = u.ctx, n = Math.round(p.stages / 2) * 2;
        const lfo = mk(h, ctx.createOscillator()), depth = gain(u, h, 1800);   // +-1.5 octaves around 700 Hz
        lfo.frequency.value = 1 / (p.cycle * h.beatSec0);
        lfo.connect(depth);
        let last = null, first = null;
        for (let i = 0; i < n; i++) {
            const ap = biquad(u, h, 'allpass', 700 * Math.pow(1.35, i - n / 2), 0.5 + 1.5 * p.feedback);
            depth.connect(ap.detune);
            if (last) last.connect(ap); else first = ap;
            last = ap;
        }
        tapIn(u, h, first);
        modMix(u, h, last, p.wet, 1, 0.85);
        h.sources.push(lfo); h.lfo = lfo; h.lfos.push({ param: lfo.frequency, beats: p.cycle });
        h.shots.push({ b: 0, fn: T => lfo.start(T) });
        h.knobs = { cycle: p.cycle, stages: n, feedback: p.feedback };
    },
    gate(u, h, p) {
        // TRANS: the dry is cut in step with the beat value; `step` and `depth` may change on beats (auto, steps)
        const steps = autoSteps(h.move.auto, 'step', p.step), depths = autoSteps(h.move.auto, 'depth', p.depth);
        const at = (list, b) => { let v = list[0][1]; for (const [x, y] of list) if (x <= b + 1e-9) v = y; return v; };
        const lane = dryLane(u, h), shut = [], open = [];
        let b = 0;
        while (b < h.beats - 1e-9) {
            let s = Math.max(1 / 32, at(steps, b));
            while (s * p.duty * h.beatSec0 < GATE_MIN_OPEN && s < 1) s *= 2;
            const close = b + s * p.duty, next = Math.min(h.beats, b + s);
            const lo = 1 - clamp(at(depths, b) * p.wet, 0, 1);
            if (close < h.beats - 1e-9) { lane.add(close, lo, 'step'); shut.push(close); }
            if (next < h.beats - 1e-9) { lane.add(next, 1, 'step'); open.push(next); }
            b = next;
        }
        lane.add(h.beats, 1, 'step');
        h.gateCloses = shut; h.gateOpens = open;
        h.knobs = { step: p.step, duty: p.duty, depth: p.depth };
        h.auto = {};
    },
    pump(u, h, p) {
        // sidechain pump: the dry dips from every `every` beats (MIN_RAMP down from the beat) and comes back over `release` of the gap
        const lane = dryLane(u, h), lo = Math.pow(10, -p.depth_db * p.wet / 20), gap = p.every, r = MIN_RAMP / h.beatSec0;
        const rel = Math.min(p.release * gap, gap - 3 * r);
        for (let b = 0; b < h.beats - 1e-9; b += gap) {
            lane.add(b, lo, 'start');
            lane.add(b + r + rel * 0.35, 1 - (1 - lo) * 0.35, 'ramp');
            lane.add(b + r + rel, 1, 'ramp');
        }
        h.knobs = { depth_db: p.depth_db, release: p.release, every: p.every };
        h.auto = {};
    },
    tape_stop(u, h, p) {
        // the deck's own sound through a slowing copy (DJCore's brake program, the same resampler as the engine's brake);
        // self-contained in the unit, so it never fights armFx or the slip tricks for the deck's gains
        const ctx = u.ctx, sr = ctx.sampleRate, eng = u.rack && u.rack.engine;
        if (eng && u.deck && eng.tw && eng.tw.fx && eng.tw.fx.out === u.deck && eng.tw.fx.state === 'on') { h.dropWhy = 'the transition effect owns the deck'; return; }
        const node = mk(h, new AudioWorkletNode(ctx, 'djfx-tape', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] }));
        h.worklets.push(node);
        const lp = biquad(u, h, 'lowpass', C.LP_OFF, 0.5), wet = gain(u, h, 0);
        tapIn(u, h, node);
        node.connect(lp).connect(wet).connect(u.output);
        const seconds = h.beats * h.beatSec0, prog = C.fxProgram('brake', seconds, {});
        // the deck hands over to the slowing copy on beat 0 (the same sound at that instant) and is back, whole, on the end beat
        dryLane(u, h).add(0, 0, 'start').add(h.beats, 1, 'end');
        h.shots.push({ b: 0, fn: T => {
            node.port.postMessage({ start: Math.round(T * sr), stepFrames: prog.step * sr, rate: prog.rate });
            const g = Float32Array.from(prog.gain, (x, k) => x * p.wet * Math.min(1, k * prog.step / MIN_RAMP));
            wet.gain.setValueAtTime(0, Math.max(ctx.currentTime, T - 0.001)); C.setCurve(wet.gain, g, T, seconds);
            C.setCurve(lp.frequency, prog.lp, T, seconds);
        } });
        h.wet = wet; h.tapeWet = wet; h.program = prog;
        h.knobs = { beats: h.beats };
        h.auto = {};
    },
    pitch(u, h, p) {
        const ctx = u.ctx;
        const node = mk(h, new AudioWorkletNode(ctx, 'djfx-pitch', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] }));
        h.worklets.push(node);
        crossfade(u, h, node, node, p.wet);
        const st = node.parameters.get('st'), lane = pushLane(h, new Lane(st, p.glide ? 0 : p.st));
        if (p.glide) laneCurve(lane, 0, 0, h.beats, p.st, 'lin');
        h.auto.st = { lane };
        h.live = { st };
        h.knobs = { st: p.st };
    },
    roll(u, h, p) { rendered(u, h, p, 'loop_roll'); },
    masher(u, h, p) { rendered(u, h, p, 'slicer'); },
};

/** Echo or spiral: send -> first delay -> HP -> LP -> wet, LP -> feedback ->
 * a cycle delay (shorter by cycleLate) -> HP. Spiral glides the time from `beat`
 * to `beat_to` while the feedback rises (a pitch-bending build). */
function echoLike(u, h, p, spiral) {
    const ctx = u.ctx, q = 128 / ctx.sampleRate, { send, wet } = sendAndWet(u, h, p.wet);
    const first = mk(h, ctx.createDelay(16)), loop = mk(h, ctx.createDelay(16));
    const hp = biquad(u, h, 'highpass', p.hp, 0.7), lp = biquad(u, h, 'lowpass', p.lp, 0.5), fb = gain(u, h, p.feedback);
    send.connect(first).connect(hp).connect(lp).connect(wet);
    lp.connect(fb).connect(loop).connect(hp);
    const fl = pushLane(h, new Lane(first.delayTime, delaySec(u, h, p.beat, false)));
    const ll = pushLane(h, new Lane(loop.delayTime, delaySec(u, h, p.beat, true)));
    const fbl = pushLane(h, new Lane(fb.gain, p.feedback));
    h.delays.push({ param: first.delayTime, beats: p.beat, lane: fl }, { param: loop.delayTime, beats: p.beat, cycle: true, min: q, lane: ll });
    if (spiral) {
        laneCurve(fl, 0, fl.v, h.beats, delaySec(u, h, p.beat_to, false), 'exp', 'exp');
        laneCurve(ll, 0, ll.v, h.beats, delaySec(u, h, p.beat_to, true), 'exp', 'exp');
        laneCurve(fbl, 0, p.feedback, h.beats, Math.max(p.feedback, p.feedback_to), 'lin');
    }
    // a beat value change moves both delays together (the cycle one shorter by cycleLate)
    const late = cycleLate(ctx);
    const both = { get v() { return fl.v; }, add: (b, v, k, o) => { fl.add(b, v, k, o); ll.add(b, Math.max(q, v - late), k, o); return both; } };
    h.auto.beat = { lane: both, f: v => delaySec(u, h, clamp(v, 1 / 16, 16), false) };
    h.auto.feedback = { lane: fbl, f: v => clamp(v, 0, spiral ? 0.9 : 0.85) };
    h.knobs = spiral ? { beat: p.beat, beat_to: p.beat_to, feedback: p.feedback } : { beat: p.beat, feedback: p.feedback, hp: p.hp };
    h.live = { feedback: fb.gain };
}

/** [[beat, value]] of a parameter that changes in steps (gate step and depth). */
function autoSteps(auto, name, v0) {
    const out = [[0, v0]];
    if (Array.isArray(auto)) for (const a of auto.slice().sort((x, y) => x[0] - y[0])) if (a[1] === name && Number.isFinite(+a[2])) out.push([+a[0], +a[2]]);
    return out;
}

/** Roll and masher: DJTricks renders them from the deck's own audio at arm
 * time (a loop roll halving into the end beat with a rising high-pass; the
 * slicer's bar order) and plays them over the ducked deck (slip: the track
 * runs on underneath and is back on the end beat). */
function rendered(u, h, p, name) {
    const T = root.DJTricks;
    if (!T || typeof T.perform !== 'function') { h.dropWhy = 'no DJTricks'; return; }
    const deck = typeof u.trickDeck === 'function' ? u.trickDeck() : u.trickDeck;
    if (!deck || !deck.src || !deck.insert) { h.dropWhy = 'no deck audio'; return; }
    const bars = Math.max(1, Math.round(h.beats / BPB)), bpm = 60 / h.beatSec0;
    const sizes = Array.isArray(p.sizes) && p.sizes.length ? p.sizes.map(Number) : undefined;
    const params = name === 'loop_roll' ? { bars, bpm, drop: h.t1, sizes, hpTo: p.hp_to, level: p.wet } : { bars, bpm, order: p.order || 'masher' };
    const k = T.perform(u.ctx, name, deck, h.t0, params);
    if (!k) { h.dropWhy = 'trick could not render'; return; }
    h.tricks.push(k); h.trick = k;
    h.knobs = name === 'loop_roll' ? { sizes: sizes || 'halving', hp_to: p.hp_to } : { order: params.order };
    h.auto = {};
}

// ── the rack ─────────────────────────────────────────────────────────────
class FxRack {
    /** engine: the DJ engine (or anything with ctx, decks [{name, fxPre,
     * fader, fxPost}], masterIn and volume). Builds nothing up front: a
     * deck's colour or beat unit (or the master's) is made and spliced in
     * the first time a move is armed on it, so a plan without effects plays
     * on step 0's plain chain, node for node and bit for bit. */
    constructor(engine) {
        this.engine = engine; this.ctx = engine.ctx; this.irCache = engine.irCache || (engine.irCache = {});
        this.units = {}; this.master = null; this.masterRefused = false; this.dropped = 0; this.drops = []; this.armed = 0;
        this.tickMs = []; this.tickN = 0;
        loadWorklets(this.ctx).catch(() => {});     // modules, not nodes: ready before the first pitch/crush/tape move
    }
    /** The deck object for a name (A-D) or a Deck. */
    deckOf(deck) {
        if (deck && typeof deck === 'object') return deck;
        return (this.engine.decks || []).find(d => d && d.name === deck) || null;
    }
    /** Make and splice one unit (kind 'color': fxPre -> unit -> fader; 'beat': fxPost -> unit -> master),
     * once. Only where the plain chain is as step 0 built it (a second path would double the deck). The new
     * path is connected and the old one cut in the same task; the unit's dry gain is 1: bit for bit the same. */
    attach(d, kind) {
        if (!d || !d.name || !d.fxPre || !d.fxPost || !d.fader) return null;
        const slot = this.units[d.name] || (this.units[d.name] = { color: null, beat: null });
        if (slot[kind]) return slot[kind];
        if (slot['refused_' + kind]) return null;
        const ctx = this.ctx, eng = this.engine, dest = eng.masterIn || eng.volume;
        const from = kind === 'color' ? d.fxPre : d.fxPost, to = kind === 'color' ? d.fader : dest;
        const trickDeck = () => (eng.trickDeck && d.insert ? eng.trickDeck(d) : null);
        const u = new FxUnit(ctx, { name: d.name, kind, irCache: this.irCache, rack: this, deck: d, trickDeck });
        u.output.connect(to);
        from.connect(u.input);
        try { from.disconnect(to); } catch (e) {
            from.disconnect(u.input); u.output.disconnect();
            slot['refused_' + kind] = true;
            this.drops.push(`${d.name}: ${kind === 'color' ? 'fxPre is not wired to the fader' : 'fxPost is not wired to the master'}, no ${kind} unit`);
            return null;
        }
        slot[kind] = u;
        return u;
    }
    attachMaster() {
        const eng = this.engine;
        if (this.master || this.masterRefused) return this.master;
        if (!eng.masterIn || !eng.volume) { this.masterRefused = true; return null; }
        const u = new FxUnit(this.ctx, { name: 'master', kind: 'beat', irCache: this.irCache, rack: this });
        u.output.connect(eng.volume);
        eng.masterIn.connect(u.input);
        try { eng.masterIn.disconnect(eng.volume); } catch (e) {
            eng.masterIn.disconnect(u.input); u.output.disconnect();
            this.masterRefused = true; this.drops.push('masterIn is not wired to the volume, no master unit');
            return null;
        }
        this.master = u;
        return u;
    }
    unitFor(deck, kind) {
        if (deck === 'master') return this.attachMaster();
        return this.attach(this.deckOf(deck), kind === 'color' ? 'color' : 'beat');
    }
    noteDrop(unit, why) { this.dropped++; this.drops.push(`${unit.name}/${unit.kind}: ${why}`); if (this.drops.length > 20) this.drops.shift(); }
    /** Arm an EFFECT on `deck` (a Deck, its name or 'master') with `clock`.
     * Refused when it would make a third channel with wet FX (research 1.1). */
    arm(deck, move, clock) {
        const kind = deck === 'master' ? 'beat' : UNIT_OF[move && move.type] || 'beat';
        const unit = this.unitFor(deck, kind);
        if (!unit) { this.dropped++; this.drops.push('no unit for ' + ((deck && deck.name) || deck)); return null; }
        const t0 = clock.beatTime(0), t1 = clock.beatTime(Math.max(1, Math.round(Number(move.beats) || 1)));
        const busy = new Set();
        for (const u of this.allUnits()) for (const h of u.handles) if (!h.freed && !h.stopped && h.t0 < t1 && h.t1 > t0) busy.add(u.name);
        if (!busy.has(unit.name) && busy.size >= MAX_CHANNELS_WITH_FX) { unit.dropped++; this.noteDrop(unit, 'third channel with FX'); return null; }
        const h = unit.arm(move, clock);
        if (h) this.armed++;
        return h;
    }
    allUnits() {
        const out = [];
        for (const k of Object.keys(this.units)) for (const u of [this.units[k].color, this.units[k].beat]) if (u) out.push(u);
        if (this.master) out.push(this.master);
        return out;
    }
    tick(t) {
        const a = nowMs();
        for (const u of this.allUnits()) u.tick(t);
        this.tickN++; this.tickMs.push(nowMs() - a); if (this.tickMs.length > 2048) this.tickMs.shift();
    }
    /** Stop everything: tails false (stop, a reset): a fast fade; true (skip,
     * a new plan): each move stops on its next beat and its tail rings out. */
    stopAll(tails) {
        const now = this.ctx.currentTime;
        for (const u of this.allUnits()) {
            if (!u.handles.some(h => !h.freed)) continue;
            if (!tails) { u.stop(now, false); continue; }
            for (const h of u.handles) {
                if (h.freed || h.stopped) continue;
                const c = h.clock, b = (now - c.beatTime(0)) / c.beatSec(0);
                let nb = Math.ceil(b + 1e-6), T = c.beatTime(nb);
                if (T - now < 0.02) T = c.beatTime(++nb);
                u.stop(Math.max(T, now), true);
            }
        }
    }
    /** Contract 2.6: {decks: {A: {color, beat}, ... D}, master, dropped}. */
    readState(t) {
        const tt = t == null ? this.ctx.currentTime : t, decks = {};
        for (const n of ['A', 'B', 'C', 'D']) {
            const u = this.units[n];
            decks[n] = { color: u && u.color ? u.color.readState(tt) : null, beat: u && u.beat ? u.beat.readState(tt) : null };
        }
        return { decks, master: this.master ? this.master.readState(tt) : null, dropped: this.dropped };
    }
    /** Plugin tick cost (R3): median, p99 and max in ms over the last ticks. */
    tickStats() {
        const s = this.tickMs.slice().sort((x, y) => x - y), q = f => (s.length ? s[Math.min(s.length - 1, Math.floor(f * s.length))] : 0);
        return { n: this.tickN, median: q(0.5), p99: q(0.99), max: s.length ? s[s.length - 1] : 0 };
    }
}

// ── the engine plugin ────────────────────────────────────────────────────
const doneSets = new WeakMap();
const doneFor = o => { let s = doneSets.get(o); if (!s) doneSets.set(o, s = new Set()); return s; };
const aheadOf = fx => (fx && fx.type === 'reverb' ? FX_ARM_AHEAD_REVERB : FX_ARM_AHEAD);
const isRendered = fx => fx && (fx.type === 'roll' || fx.type === 'masher');

/** Tail 'phrase': the beats from the move's end to the next phrase line (16 beats), or to the
 * next half phrase (8 beats) when the phrase line is further than 8 beats (research 6.2: at most
 * 8 beats of tail over an instrumental). At least one beat. */
function phraseTail(endBeat) {
    let r = Math.ceil(endBeat / 16 - 1e-9) * 16 - endBeat;
    if (r < 1 || r > 8) r = Math.ceil(endBeat / 8 - 1e-9) * 8 - endBeat;
    return r < 1 ? r + 8 : r;
}
function trackPhraseTail(d, ph0, fx) {
    const db = d.grid.downbeats, end = C.posAtPhase(d.grid.beats, ph0 + Math.max(1, Math.round(fx.beats || 1)));
    if (!db || db.length < 2) return 4;
    return phraseTail(Math.round(C.beatPhase(db, end) * BPB));
}

function armTrackEffects(e, r, t, posA) {
    const d = e.cur, entry = d && d.entry, list = entry && entry.effects;
    if (!list || !list.length || !d.grid || !d.grid.beats || !d.started) return;
    const done = doneFor(entry), beats = d.grid.beats;
    for (let i = 0; i < list.length; i++) {
        const fx = list[i];
        if (done.has(i) || !fx || !Number.isFinite(fx.at)) continue;
        if (fx.at < posA) { done.add(i); continue; }
        const lead = (fx.at - posA) / (d.rate || 1);
        if (isRendered(fx) && lead < ROLL_AUDIO_AHEAD && e.wantTrickAudio) { try { e.wantTrickAudio({ at: fx.at }, d, null, null); } catch (er) { /* best effort */ } }
        if (lead > aheadOf(fx)) continue;
        done.add(i);
        if (e.inTransition || (e.tw && fx.at > e.tw.startOut - 1)) { r.dropped++; r.drops.push('track effect inside a mix'); continue; }
        const ph0 = Math.round(C.beatPhase(beats, fx.at));          // on its beat (FX_OFF_GRID)
        const clock = makeClock(b => (d.entry === entry && d.started && !d.el.paused ? e.deckTimeAt(d, C.posAtPhase(beats, ph0 + b)) : NaN),
                                b => (d.rate > 0 ? (C.posAtPhase(beats, ph0 + b + 1) - C.posAtPhase(beats, ph0 + b)) / d.rate : NaN));
        const move = fx.tail_beats === 'phrase' ? Object.assign({}, fx, { _phraseTail: trackPhraseTail(d, ph0, fx) }) : fx;
        r.arm(fx.deck === 'master' ? 'master' : d, move, clock);
    }
}

/** A high-pass ride on the outgoing that starts while the incoming's lows are
 * still killed (a bass swap, a loop_bass) leaves no bass on either deck: it
 * rides after the swap instead, up to the mix end (older plans; the planner
 * places it there now). Returns the effect, moved, or null when no room is
 * left or the outgoing is gone by then. */
function rideAfterSwap(fx, tw) {
    if (!fx || fx.deck !== 'out' || fx.type !== 'filter' || !fx.params || fx.params.mode !== 'hp') return fx;
    const low = tw.curves && tw.curves.in && tw.curves.in.low, B = C.BEATS_PER_BAR;
    if (!low || !low.length || C.valueAt(low, fx.at_beat / B, 0) > C.KILL_DB / 2) return fx;
    let bar = fx.at_beat / B;
    while (bar < 512 && C.valueAt(low, bar, 0) <= C.KILL_DB / 2) bar += 0.25;
    const fader = tw.curves.out && tw.curves.out.fader;
    if (fader && fader.length && C.valueAt(fader, bar, 1) <= 0) return null;
    const at = bar * B, beats = Math.min(fx.beats || 0, (tw.bars || 0) * B - at);
    return beats >= 4 ? Object.assign({}, fx, { at_beat: at, beats }) : null;
}

function armTransitionEffects(e, r, t) {
    const tw = e.tw, list = tw && tw.transition && tw.transition.effects;
    if (!list || !list.length || !tw.posAtBeat || tw.rescue) return;
    const done = doneFor(tw), out = e.cur, inn = e.nxt, ctx = e.ctx;
    for (let i = 0; i < list.length; i++) {
        if (done.has(i) || !list[i] || !Number.isFinite(list[i].at_beat)) continue;
        const fx = rideAfterSwap(list[i], tw);
        if (!fx) { done.add(i); continue; }
        const atBeat = fx.at_beat;
        const clock = makeClock(b => {
            if (e.tw !== tw || !out.started) return NaN;
            const now = ctx.currentTime;
            return now + (tw.posAtBeat(atBeat + b) - out.pos(now)) / out.rate + out.heardLag();   // as heard, like armFx
        }, b => (e.tw === tw && out.rate > 0 ? (tw.posAtBeat(atBeat + b + 1) - tw.posAtBeat(atBeat + b)) / out.rate : NaN));
        const T0 = clock.beatTime(0);
        if (!Number.isFinite(T0)) continue;
        if (isRendered(fx) && T0 - t < ROLL_AUDIO_AHEAD && e.wantTrickAudio) {
            const d = fx.deck === 'in' ? inn : out;
            try { e.wantTrickAudio({ at_beat: atBeat }, d, beat => t + (tw.posAtBeat(beat) - out.pos(t)) / out.rate, null); } catch (er) { /* best effort */ }
        }
        if (T0 - t > aheadOf(fx)) continue;
        done.add(i);
        if (T0 - ctx.currentTime < FX_MIN_LEAD) { r.dropped++; r.drops.push('too late'); continue; }
        if (fx.deck === 'in' && !inn.started) { r.dropped++; r.drops.push('incoming not started'); continue; }
        const deck = fx.deck === 'master' ? 'master' : fx.deck === 'in' ? inn : out;
        const move = fx.tail_beats === 'phrase' ? Object.assign({}, fx, { _phraseTail: phraseTail(atBeat + Math.max(1, Math.round(fx.beats || 1))) }) : fx;
        r.arm(deck, move, clock);
    }
}

/** Layer effects (B3's engine.layers): `at_beat` beats from the layer's start, on its clock. */
function armLayerEffects(e, r, t) {
    const L = e.layers;
    if (!L || typeof L.beatClock !== 'function' || typeof L.readState !== 'function') return;
    let st;
    try { st = L.readState(t) || []; } catch (er) { return; }
    const plans = [].concat((e.cur && e.cur.entry && e.cur.entry.layers) || [], (e.tw && e.tw.transition && e.tw.transition.layers) || []);
    for (const s of st) {
        if (!s || !s.playing) continue;
        const layer = plans.find(x => x && x.id === s.id), list = layer && layer.effects;
        if (!list || !list.length) continue;
        const deck = (e.decks || []).find(d => d.name === s.deck);
        if (!deck) continue;
        const done = doneFor(layer);
        for (let i = 0; i < list.length; i++) {
            const fx = list[i];
            if (done.has(i) || !fx) continue;
            const at = Number.isFinite(fx.at_beat) ? fx.at_beat : 0;
            // HOOK(B3): a beat's length from the layer clock's beatSec (its grid beat over the layer deck's rate), as the track clocks
            const lc = L.beatClock(layer);
            const clock = makeClock(b => { const v = L.beatClock(layer, at + b); return typeof v === 'number' ? v : (v && v.beatTime ? v.beatTime(0) : NaN); },
                                    lc && typeof lc.rate === 'function' ? (b => { const c = L.beatClock(layer); return c && c.rate() > 0 ? c.beatSec(at + b) : NaN; }) : null);
            const T0 = clock.beatTime(0);
            if (!Number.isFinite(T0) || T0 - t > aheadOf(fx)) continue;
            done.add(i);
            if (T0 - e.ctx.currentTime < FX_MIN_LEAD) { r.dropped++; r.drops.push('too late'); continue; }
            r.arm(fx.deck === 'master' ? 'master' : deck, fx, clock);
        }
    }
}

const plugin = {
    name: 'fx',
    unlock(e) { if (!e.rack && e.ctx) e.rack = new FxRack(e); },
    tick(e, t, posA) {
        const r = e.rack;
        if (!r) return;
        const a = nowMs();
        armTrackEffects(e, r, t, posA);
        armTransitionEffects(e, r, t);
        armLayerEffects(e, r, t);
        r.tick(t);
        r.tickMs[r.tickMs.length - 1] = nowMs() - a;      // the whole plugin tick, arming included
    },
    skip(e) { if (e.rack) e.rack.stopAll(true); },
    plan(e) { if (e.rack) e.rack.stopAll(true); },
    stop(e) { if (e.rack) e.rack.stopAll(false); },
    state(e, s) {
        const r = e.rack;
        if (!r) return;
        let live = 0;
        for (const u of r.allUnits()) live += u.liveGraphs();
        s.fx_rack = { live, dropped: r.dropped, armed: r.armed };
    },
};
if (root.DJEngine && typeof root.DJEngine.use === 'function') root.DJEngine.use(plugin);

root.DJFx = {
    TYPES, UNIT_OF, TIME_TYPES, NEEDS_WORKLET, ROOMS, PARAMS, TAIL_DEFAULT,
    FX_LOOKAHEAD, FX_ARM_AHEAD, FX_ARM_AHEAD_REVERB, FX_MIN_LEAD, MIN_RAMP, STOP_FADE, FX_SEND_EARLY, FX_SEND_SHUT, MAX_CHANNELS_WITH_FX,
    FxUnit, FxRack, Lane, plugin, cycleLate, probeCycle, rideAfterSwap, makeClock, gridClock, loadWorklets, workletReady, reverbIR, resolveParams, curvePoints, phraseTail, makeupDry,
};
})(typeof window !== 'undefined' ? window : globalThis);
