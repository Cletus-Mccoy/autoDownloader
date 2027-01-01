/* Resident DJ engine: two decks mixed in the browser with the Web Audio API.
 *
 * Each deck: <audio> (pitch kept when the tempo changes) -> trim (replay gain)
 * -> 3-band EQ -> highpass -> lowpass -> fader -> master, plus a pre-fader
 * send into a feedback delay for echo-outs. Master: volume -> gentle
 * compressor -> speakers.
 *
 * Timing: the outgoing deck is the clock. A tick (25 ms, from a worker so a
 * background tab does not slow it down) smooths each deck's currentTime,
 * starts the incoming deck early and muted, keeps it phase-locked with tiny
 * playbackRate nudges (seeks only while it is still silent), and schedules
 * every knob change on the AudioContext clock a little ahead, one beat-grid
 * point at a time. The maths lives in dj_core.js.
 *
 * Loops: each deck's raw sound is recorded into a ring of the last
 * RING_SECONDS. A loop technique cuts its bars out of that ring on the beat
 * grid (fine-aligned on the kicks it hears), and on the mix downbeat an
 * AudioBufferSource takes over from the track, sample-exact and looping, into
 * the same deck chain, so the technique's knobs shape the loop. The track
 * keeps playing silently underneath as the clock the incoming deck locks to.
 *
 * FX techniques (spinback, brake, echo_throw, scratch_in, reverb_wash): the
 * faders move on the grid like any technique; the effect itself is put on the
 * AudioContext clock a moment before it starts (armFx), sample-exact on the
 * beat. A brake or spinback plays the deck's own live sound through an
 * AudioWorklet that can slow it down or run it backwards ('dj-fx', a short
 * ring of the deck's sound read at any speed). An echo throw and a reverb
 * wash get their own send, delay or reverb and return; their tails ring on
 * after the mix. A scratch is rendered ahead from the incoming track's own
 * first downbeat (decoded from its file, or recorded while it pre-rolled).
 */
(function (root) {
'use strict';
const C = root.DJCore;

const TICK_MS = 25;
const LOOKAHEAD = 1.5;         // seconds of knob changes scheduled ahead of the clock
const HOOK_AHEAD = 15;         // seconds before a trick its vocal hook file is fetched and decoded
const TRICK_AHEAD = 1.0;       // seconds before a planned trick sounds it is rendered and put on the clock
// A deck's file is fetched once and decoded; the browser's HTTP cache would keep
// another 25 MB per track for nothing (in memory in a private window).
const NO_STORE = { cache: 'no-store' };
const MAX_PARTS = 4;           // parts of its track a stretch deck keeps for tricks (each under ~30 s)
const LOAD_HURRY_S = 45;       // seconds before its mix the next deck's load stops pacing (STREAM_PACE)
const PREROLL = 4.0;           // seconds before the mix the incoming deck starts, muted, to lock
const SKIP_LEAD_BARS = 8;      // a skip jumps to this many bars before the planned mix (past the preroll, a phrase)
const SETTLE = 0.3;            // seconds after play/seek before a deck's position is trusted
const KEYLOCK_FROM = 0.02;     // key lock only for stretches this big or bigger: under it (a third of a semitone) the deck plays vinyl style, hits sample-tight
const SEEK_ERR = 0.03;         // a muted incoming deck further off than this is seeked, not nudged
const PRELOAD_AHEAD = 90;      // seconds before the mix the next track's analysis and audio load
const PARTIAL_WAIT = 12;       // s a head plan (plan.partial) waits for the full plan before it loads its next track:
                               // the full plan usually brings another next track, and the head plan's download and decode were for nothing
const RESCUE_ERR = 0.07;       // a phase error above this for more than a bar (after the first) is a train wreck
const RESCUE_FADE = 0.3;       // seconds a rescue takes to bring one deck down and the other up
const RESCUE_LEAD = 1.5;       // at least this many seconds from a rescue to its cut (fade, re-aim, echo)
const RING_SECONDS = 40;       // how much of each deck's sound the loop recorder keeps
const LOOP_FADE = 0.004;       // seconds the track and its loop cross over on the mix downbeat
const LOOP_ALIGN = 0.08;       // the loop's cut may move this far (s) to sit on the kicks it recorded
const GLIDE_JOIN = 0.002;      // a deck further than this from its own rate is mid-glide: a new glide starts from where it is
const HEAR_STEP = 0.25;        // seconds between two measurements of the heard offset between the decks
const HEAR_WINDOW = 2.0;       // seconds of both recordings one measurement looks at
const HEAR_SEARCH = 0.12;      // a kick is looked for this far (s) either side of the outgoing deck's beat
const HEAR_SMOOTH = 7;          // hops (32 samples) of the box the heard-offset envelopes are smoothed with, twice
const ERR_STEADY = 0.004;      // the lock error may move at most this much (s) over a heard-offset window
const HEAR_SETTLE = 0.8;       // a measurement only looks at sound from this long after the last correction step
const AUDIO_MAX = 0.08;        // the audio-based phase correction stays within this (s): two grids each off by up to ~35 ms
const AUDIO_DEAD = 0.0025;     // a heard offset below this is left alone
const AUDIO_GAIN = 0.7;        // share of a heard offset one correction step takes
const AUDIO_STEP_MAX = 0.006;  // the largest correction step (s) once the incoming deck can be heard
const HEAR_AGREE = 0.004;      // a heard offset is acted on only when the reading before it agrees this well (s)
const HEAR_ALIAS = 0.45;       // the heard offset is looked for within this share of a 16th note: a 16th hat looks like a kick 1/16 off
const LAG_STEP = 0.5;          // seconds between two measurements of how late the outgoing deck's beats sound
const LAG_MAX = 0.10;          // knob changes and effects move at most this far (s) to land on the heard beat (MP3s in Chrome: ~60-80 ms)
const STEP_RAMP = 0.003;      // seconds every knob step takes (a jump clicks)
const HEAD_NEAR = 1.5;         // an entry this close (s) to its file start (too little pre-roll to lock) begins from a decoded head, sample-exact
const HEAD_SECONDS = 20;       // seconds past the entry the head holds (it hands over to the track well before)
const HEAD_BYTES = 4 << 20;    // the first bytes fetched for the head (a whole file only when they do not decode)
const HEAD_WAIT = 0.25;        // the head is put on the clock at most this far (s) ahead
const SOLO_MAX = 8;            // seconds the head plays on after a short mix at most before it hands over anyway
const HEAD_AGREE = 0.002;      // the head hands over once the track sounds within this (s) of it
const HEAD_FADE = 0.01;        // seconds the head and the track cross over
const AUDIO_BARS = 4;          // bars into the mix after which the correction holds still
// The low EQ is a shelf: cutting it leaves the kick's body (50-150 Hz) quieter
// and also earlier, by almost the same time across that band, 0.079 ms per dB
// cut (2.07 ms at the -26 dB kill; Web Audio's lowshelf at 200 Hz, computed and
// seen by lagscope on the deck channels after the EQ). A short delay after the
// EQ, following the low knob, puts that body back on the beat.
const EQ_LOW_LEAD = 0.079e-3;  // s the kick band runs early per dB of low cut
const EQ_COMP_MAX = 0.0025;    // the most that delay is (s)
const EQ_COMP_TAU = 0.2;       // s: the delay glides (a 2 ms step over 0.2 s is a 1% pitch blip, a step would click)
// A DelayNode in a feedback cycle: Chrome runs each pass one render quantum
// late, Firefox does not. DJFx measures it per browser (cycleLate); without the
// rack loaded, one quantum (Chrome). A cycle delay is set shorter by it, so
// every echo repeat lands k beats on.
const cycleLate = ctx => (root.DJFx && root.DJFx.cycleLate ? root.DJFx.cycleLate(ctx) : 128 / ctx.sampleRate);
const cycleSec = (ctx, sec) => Math.max(128 / ctx.sampleRate, sec - cycleLate(ctx));
/** A soft-clip curve for a WaveShaper (a gritty segue tail): tanh(k x) / k, slope 1 at zero and never above the
 * input, so a feedback loop through it stays stable (a curve scaled to unity at full scale amplified small
 * signals 2.5 times: the gritty tail ran away into a clipping howl, 40 clicks in one rock render, 2026-12-25).
 * The drive comes from a gain in front of it (TAIL_GRIT_DRIVE), taken back after. */
function gritCurve(k) {
    const n = 2048, c = new Float32Array(n);
    for (let i = 0; i < n; i++) { const x = i / (n - 1) * 2 - 1; c[i] = Math.tanh(k * x) / k; }
    return c;
}
const MOVE_ENTRY_BARS = 8;      // a re-plan during the pre-roll moves the running incoming deck's entry at most this many bars
const FX_ARM = 0.35;           // seconds before an effect starts that it is put on the clock
const FX_MIN_LEAD = 0.03;      // closer than this to its start an effect is dropped (the faders still cut)
const FX_XFADE = 0.005;        // seconds the track hands over to its own brake or spinback (the same sound at that instant)
const FX_SEND_EARLY = 0.025;   // an echo or reverb send opens this long before its first beat: the attack is caught whole
const FX_SEND_SHUT = 0.008;    // ... and is shut this long before the drop: the outgoing downbeat is not thrown
const FX_RING_SECONDS = 8;     // what the FX worklet keeps of a deck's sound (a spinback reads back about a second)
const SEGUE_SILENT_DB = -48;   // a song's ending is over when its sound stays below this (dBFS, raw) ...
const SEGUE_SILENT_FOR = 0.8;  // ... for this many seconds, or its file ends
const SEGUE_QUIET_DB = -32;    // ... or stays this quiet (the tail of a fade-out, a last sustain dying away, hiss) ...
const SEGUE_QUIET_FOR = 1.5;   // ... for this long, measured over SEGUE_QUIET_WIN: a fade's tail above SEGUE_SILENT_DB kept the
const SEGUE_QUIET_WIN = 2048;  //     next song waiting 3-5 s in near-silence (rock renders, 2026-12-25); a radio segue cuts a fade there
const SEGUE_LEAD = 0.02;       // seconds before its start the incoming song gets play() (it takes a moment to sound)
const SEGUE_PRE = 0.25;        // s a crossfading segue's incoming runs muted before it is heard: a start that reaches the deck late lands in that stretch, not on the drop's first kick
// A segue tail (the listener 2026-12-25, rock night: "distort the last piece of sound of one track and blend it, effect wise,
// into the other, like some of the pros do"): the ending goes into an echo or a reverb that rings on under the next song
// (segueTailOpen, segueTailRing; the planner picks it: rulebook.segue_tail)
const TAIL_LEAD = 6.0;         // s before the planned ending that the tail's send opens (the ending is known to about a second, 8 s for one song in ten)
const TAIL_RISE = 2.0;         // s the send takes to open: the repeats build behind the last bars, no step
const TAIL_ECHO_UNDER = 0.25;  // the echo return behind the song still playing ...
const TAIL_ECHO_RING = 0.55;   // ... and pushed up where the song has ended: the last sound rings out (the DJ leans on the echo)
const TAIL_FEEDBACK = 0.5, TAIL_FEEDBACK_RING = 0.62;   // a repeat is this much of the one before; longer once it rings out
const TAIL_REVERB_UNDER = 0.4, TAIL_REVERB_RING = 0.8;
const TAIL_HP_START = 260, TAIL_HP_END = 1800;   // the tail's highpass sweeps up over the ring-out: the repeats thin out behind the new song's low end
const TAIL_GRIT = 2.5;         // soft-clip knee of a gritty echo tail (rock, metal): the repeats crunch a little more each time round ...
const TAIL_GRIT_DRIVE = 3.0;   // ... driven this much harder into the knee (gritCurve: the shaper itself never amplifies)
const END_FADE = 0.3;          // seconds the incoming deck takes to its own knobs when the outgoing file ends mid-mix
const END_LEFT = 1.0;          // seconds of mix left when the outgoing file ends: up to this it plays out as planned

/** The FX worklet: keeps the last FX_RING_SECONDS of a deck's sound and, while
 * a program runs, plays it back at the program's speed (one rate per
 * `stepFrames` frames, linear in between), starting from the live sample. It
 * never reads ahead of what came in, so slowing down or going backwards
 * always has the sound in hand. Built from DJCore.fxRead, one resampler for
 * the worklet and the scratch. */
const fxWorkletSource = () => `'use strict';
${C.fxRead.toString()}
const fxReadAhead = ${C.fxReadAhead.toString()};
class DJFx extends AudioWorkletProcessor {
  constructor(){
    super(); this.cap = Math.round(sampleRate * ${FX_RING_SECONDS}); this.L = new Float32Array(this.cap); this.R = new Float32Array(this.cap); this.prog = null;
    this.port.onmessage = e => { const m = e.data; if (m.cancel) { if (this.prog && (m.id == null || m.id === this.prog.id)) this.prog = null; } else { m.pos = null; this.prog = m; } };
  }
  process(inputs, outputs){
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
registerProcessor('dj-fx', DJFx);`;

/** Records a deck's raw sound into a ring buffer, sample frames numbered on the
 * AudioContext clock (frame = ctx time x sample rate). AudioWorklet where the
 * browser has it, else a ScriptProcessor. */
/** The master limiter (AudioWorklet): what keeps the mix under -1 dBFS
 * without a compressor's pumping and splatter. It looks LIMITER.lookahead
 * ahead: the gain it needs for each peak (the sample and three points
 * between samples, 4x: inter-sample peaks count too) is the smallest over
 * the coming lookahead, held, then averaged over the lookahead, so it
 * ramps down smoothly and is there in full when the peak passes. It comes
 * back up after a hold, faster after a single hit, slower while it keeps
 * working (program dependent). Stereo linked. The sound is delayed by the
 * lookahead plus 8 samples (the interpolation), the same for everything:
 * no timing between the decks moves. */
const LIMITER = { lookahead: 0.003, hold: 0.015, releaseFast: 0.1, releaseSlow: 0.6, ceilingDb: -1 };
const FILTER_Q_DB = -3.01;      // the deck highpass/lowpass: Butterworth (v10; was 0.9 dB, a resonant bump)
const LIMITER_TRIM_DB = 7.3;   // the level into the limiter: the compressor's +4 dB plus its own makeup (it barely compressed), same integrated loudness (+-0.2 LU on four real mixes)
const LIMITER_JS = `class DJLimiter extends AudioWorkletProcessor {
  constructor(o) {
    super();
    const p = (o && o.processorOptions) || {};
    this.L = Math.max(8, Math.round((p.lookahead || 0.003) * sampleRate));
    this.H = Math.round((p.hold != null ? p.hold : 0.015) * sampleRate);
    this.ceil = Math.pow(10, (p.ceilingDb != null ? p.ceilingDb : -1) / 20);
    this.relFast = p.releaseFast || 0.1; this.relSlow = p.releaseSlow || 0.6;
    this.T = 8;
    const N = 4096; this.M = N - 1;
    this.xl = new Float32Array(N); this.xr = new Float32Array(N);
    this.rb = new Float64Array(N).fill(1);                 // the released gain, for the average over the lookahead
    this.dqI = new Float64Array(N); this.dqV = new Float32Array(N); this.dh = 0; this.dt = 0;   // queue of the smallest requirement
    this.n = 0; this.r = 1; this.sum = this.L; this.hold = 0; this.grAvg = 0; this.prevTp = 0;
    this.k = [];                                            // 4x interpolation, 16 taps per point (Hann-windowed sinc)
    for (let q = 1; q < 4; q++) {
      const h = new Float32Array(16); let s = 0;
      for (let j = 0; j < 16; j++) { const u = q / 4 - (j - 7), w = 0.5 * (1 + Math.cos(Math.PI * u / 8.5)); h[j] = Math.sin(Math.PI * u) / (Math.PI * u) * w; s += h[j]; }
      for (let j = 0; j < 16; j++) h[j] /= s;
      this.k.push(h);
    }
    this.hist = new Uint32Array(241); this.blocks = 0; this.minG = 1;
    this.port.onmessage = e => { if (e.data === 'stats') this.port.postMessage({ hist: Array.from(this.hist), blocks: this.blocks, minG: this.minG, latency: this.L + this.T }); };
  }
  process(inputs, outputs) {
    const inp = inputs[0], out = outputs[0], n = out[0].length;
    const il = inp && inp.length ? inp[0] : null, ir = inp && inp.length > 1 ? inp[1] : il;
    const ol = out[0], or = out.length > 1 ? out[1] : null;
    const M = this.M, L = this.L, T = this.T, ceil = this.ceil, xl = this.xl, xr = this.xr, rb = this.rb, qI = this.dqI, qV = this.dqV;
    const k1 = this.k[0], k2 = this.k[1], k3 = this.k[2];
    const tRel = this.relFast + (this.relSlow - this.relFast) * Math.min(1, Math.max(0, this.grAvg / 4));
    const a = 1 - Math.exp(-1 / (tRel * sampleRate));
    let grBlock = 0;
    for (let i = 0; i < n; i++) {
      const w = this.n++, m = w - T;
      xl[w & M] = il ? il[i] : 0; xr[w & M] = ir ? ir[i] : 0;
      // the peak at m: the sample and the three points between it and the next
      let y1l = 0, y2l = 0, y3l = 0, y1r = 0, y2r = 0, y3r = 0;
      for (let j = 0; j < 16; j++) { const q = (m - 7 + j) & M, vl = xl[q], vr = xr[q]; y1l += k1[j] * vl; y2l += k2[j] * vl; y3l += k3[j] * vl; y1r += k1[j] * vr; y2r += k2[j] * vr; y3r += k3[j] * vr; }
      const tp = Math.max(Math.abs(y1l), Math.abs(y2l), Math.abs(y3l), Math.abs(y1r), Math.abs(y2r), Math.abs(y3r));
      const pk = Math.max(Math.abs(xl[m & M]), Math.abs(xr[m & M]), tp, this.prevTp);
      this.prevTp = tp;
      const req = pk > ceil ? ceil / pk : 1;
      while (this.dt > this.dh && qV[(this.dt - 1) & M] >= req) this.dt--;
      qI[this.dt & M] = m; qV[this.dt & M] = req; this.dt++;
      while (qI[this.dh & M] < m - L) this.dh++;
      const mn = qV[this.dh & M];
      if (mn < this.r) { this.r = mn; this.hold = this.H; }
      else if (this.hold > 0) this.hold--;
      else this.r += (mn - this.r) * a;
      this.sum += this.r - rb[(m - L) & M]; rb[m & M] = this.r;
      if ((w & 65535) === 0) { let s = 0; for (let j = 0; j < L; j++) s += rb[(m - j) & M]; this.sum = s; }
      const g = Math.min(1, this.sum / L), o = (m - L) & M;
      ol[i] = xl[o] * g; if (or) or[i] = xr[o] * g;
      if ((i & 15) === 0) { const gr = g < 1 ? -20 * Math.log10(g) : 0; this.hist[Math.min(240, Math.round(gr * 10))]++; grBlock += gr; if (g < this.minG) this.minG = g; }
    }
    this.blocks++;
    this.grAvg += (grBlock / Math.ceil(n / 16) - this.grAvg) * (1 - Math.exp(-n / sampleRate));
    return true;
  }
}
registerProcessor('dj-limiter', DJLimiter);`;

const RECORDER_JS = `class DJRecorder extends AudioWorkletProcessor {
  constructor(){ super(); this.n = 0; this.l = new Float32Array(2048); this.r = new Float32Array(2048); }
  process(inputs){
    const i = inputs[0];
    if (i && i.length){
      const l = i[0], r = i[1] || i[0];
      if (this.n === 0) this.f0 = currentFrame;
      this.l.set(l, this.n); this.r.set(r, this.n); this.n += l.length;
      if (this.n >= 2048){
        this.port.postMessage({ frame: this.f0, l: this.l, r: this.r }, [this.l.buffer, this.r.buffer]);
        this.l = new Float32Array(2048); this.r = new Float32Array(2048); this.n = 0;
      }
    } else if (this.n){ this.n = 0; }
    return true;
  }
}
registerProcessor('dj-recorder', DJRecorder);`;

class Ring {
    constructor(sr) {
        this.sr = sr; this.cap = Math.round(sr * RING_SECONDS);
        this.l = new Float32Array(this.cap); this.r = new Float32Array(this.cap);
        this.end = 0;              // frame number after the newest sample
        this.start = 0;            // oldest frame held
    }
    write(frame, l, r) {
        const n = l.length;
        if (frame !== this.end) {
            if (frame < this.end || frame - this.end > this.cap) { this.start = frame; }   // jump: start over
            else { for (let f = this.end; f < frame; f++) { this.l[f % this.cap] = 0; this.r[f % this.cap] = 0; } }   // a short gap is silence
        }
        for (let k = 0; k < n; k++) { const j = (frame + k) % this.cap; this.l[j] = l[k]; this.r[j] = r[k]; }
        this.end = frame + n;
        this.start = Math.max(this.start, this.end - this.cap);
    }
    has(from, to) { return from >= this.start && to <= this.end; }
    read(from, n) {
        const l = new Float32Array(n), r = new Float32Array(n);
        for (let k = 0; k < n;) {          // in one or two pieces around the end of the ring
            const j = (from + k) % this.cap, m = Math.min(n - k, this.cap - j);
            l.set(this.l.subarray(j, j + m), k); r.set(this.r.subarray(j, j + m), k);
            k += m;
        }
        return { l, r };
    }
}

/** A tick source that keeps running in a background tab (timers there are
 * throttled to once a second; a worker's are not). Falls back to setInterval. */
function makeTicker(fn) {
    try {
        const src = `setInterval(() => postMessage(0), ${TICK_MS});`;
        let url = URL.createObjectURL(new Blob([src], { type: 'text/javascript' }));
        const revoke = () => { if (url) { URL.revokeObjectURL(url); url = null; } };
        let w;
        try { w = new Worker(url); } catch (e) { revoke(); throw e; }
        w.onmessage = e => { revoke(); fn(e); };      // first tick: the worker has loaded, the blob URL can go
        return { stop: () => { revoke(); w.terminate(); } };
    } catch (e) {
        const id = setInterval(fn, TICK_MS);
        return { stop: () => clearInterval(id) };
    }
}

/** How many samples to move a loop's cut so the recorded kicks fit the grid's
 * beats best: onset strength (rise in short-time energy, 256-sample hops)
 * summed at the expected beat frames, over shifts up to +-maxShift. Zero when
 * nothing stands out (no clear kicks). */
function loopShift(l, r, beats, maxShift) {
    const hop = 128, win = 256, n = Math.floor((l.length - win) / hop);
    if (n < 4 || !beats.length) return 0;
    const env = new Float32Array(n);
    let prev = 0;
    for (let i = 0; i < n; i++) {
        let e = 0; const o = i * hop;
        for (let k = 0; k < win; k++) { const v = l[o + k] + r[o + k]; e += v * v; }
        env[i] = Math.max(0, e - prev); prev = e;
    }
    let best = 0, bestScore = -1, sum = 0, count = 0;
    for (let s = -maxShift; s <= maxShift; s += hop / 2) {
        let score = 0;
        for (const b of beats) { const i = Math.round((b + s) / hop); if (i >= 0 && i < n) score += env[i]; }
        sum += score; count++;
        if (score > bestScore) { bestScore = score; best = s; }
    }
    return bestScore > 1.5 * (sum / Math.max(1, count)) ? Math.round(best) : 0;
}

/** Samples to move a scratch's cue (within +-maxShift) onto the attack it is
 * meant to start on: the biggest rise in short-time energy near it. Zero when
 * nothing stands out. */
function onsetSnap(l, r, cue, maxShift) {
    const hop = 8, win = 32, lo = cue - maxShift - win, n = Math.floor((2 * maxShift + win) / hop);
    if (lo < 0 || lo + (n + 1) * hop + win > l.length) return 0;
    let prev = -1, best = 0, bestRise = 0, sum = 0;
    for (let i = 0; i <= n; i++) {
        let e = 0; const o = lo + i * hop;
        for (let k = 0; k < win; k++) { const v = l[o + k] + r[o + k]; e += v * v; }
        // the window just took in `hop` new samples at its end: the attack is there
        if (prev >= 0) { const rise = e - prev; sum += Math.abs(rise); if (rise > bestRise) { bestRise = rise; best = o + win - hop - cue; } }
        prev = e;
    }
    return bestRise > 4 * (sum / Math.max(1, n)) ? C.clamp(best, -maxShift, maxShift) : 0;
}

/** Hold an AudioParam where it is at `t`, dropping what comes after (curves too). */
/** A loop roll of the outgoing into a drop where the incoming's lows are still
 * killed (a bass swap on the drop) keeps its own lows: its highpass sweep
 * would leave no bass on either deck for the last beats before the swap. */
function rollKeepsLows(k, tw) {
    if (k.deck !== 'out' || (k.name !== 'loop_roll' && k.name !== 'pitch_roll') || k.hp_to === 0) return k;
    const low = tw.curves && tw.curves.in && tw.curves.in.low, drop = k.drop_beat;
    if (!low || !low.length || !Number.isFinite(drop)) return k;
    // the incoming's lows step in on the swap downbeat (eqBlend): a roll that drops there or before it runs while
    // the incoming still has none, so it keeps the outgoing's lows (a highpass would leave a bass hole)
    if (C.valueBefore(low, drop / C.BEATS_PER_BAR, 0) > C.KILL_DB / 2) return k;     // the incoming already has its lows
    return { ...k, hp_to: 0 };
}

/** cancelScheduledValues(t) then setValueAtTime(v, at): safe inside a running value curve (see holdAt). */
function cancelSet(ap, t, v, at) {
    try { ap.cancelScheduledValues(t); ap.setValueAtTime(v, at == null ? t : at); }
    catch (e) { ap.cancelScheduledValues(0); ap.setValueAtTime(v, at == null ? t : at); }
}

function holdAt(ap, t) {
    if (ap.cancelAndHoldAtTime) { ap.cancelAndHoldAtTime(t); return; }
    // Firefox (no cancelAndHoldAtTime): a value curve that began before t survives cancelScheduledValues(t), and
    // setting a value inside it throws ("Can't add events during a curve event": Stop during a mix or an effect
    // left the set half-stopped, lagscope 2026-12-24). Then everything goes, the running curve too.
    const v = ap.value;
    try { ap.cancelScheduledValues(t); ap.setValueAtTime(v, t); }
    catch (e) { ap.cancelScheduledValues(0); ap.setValueAtTime(v, t); }
}

/** Onset strength of a recording: the rise in energy over 256 samples, every 32 samples. */
function onsetEnvelope(l, r) {
    const hop = 32, win = 256, n = Math.max(0, Math.floor((l.length - win) / hop));
    const cum = new Float64Array(l.length + 1);
    for (let k = 0; k < l.length; k++) { const v = l[k] + r[k]; cum[k + 1] = cum[k] + v * v; }
    const env = new Float32Array(n);
    for (let i = 1; i < n; i++) {
        const o = i * hop;
        env[i] = Math.max(0, (cum[o + win] - cum[o]) - (cum[o - hop + win] - cum[o - hop]));
    }
    return { env, hop };
}

/** A recording split into two bands and turned into onset envelopes (32-sample
 * hops): the kick body (under ~150 Hz) and the transients (over ~2 kHz: the
 * kick's click, claps, hats). One-pole filters, two passes each. */
function bandEnvelopes(l, r, sr) {
    const n = l.length, lo = new Float32Array(n), hi = new Float32Array(n);
    const aL = 1 - Math.exp(-2 * Math.PI * 150 / sr), aH = 1 - Math.exp(-2 * Math.PI * 2000 / sr);
    let l1 = 0, l2 = 0, h1 = 0, h2 = 0;
    for (let k = 0; k < n; k++) {
        const x = l[k] + r[k];
        l1 += aL * (x - l1); l2 += aL * (l1 - l2); lo[k] = l2;
        h1 += aH * (x - h1); h2 += aH * (h1 - h2); hi[k] = x - h2;
    }
    return [onsetEnvelope(lo, lo), onsetEnvelope(hi, hi)].map(e => ({ env: smoothEnvelope(e.env, HEAR_SMOOTH), hop: e.hop }));
}

/** An envelope run through a box of `k` hops twice (a triangle): a hit the
 * stretch moved a few ms still overlaps its neighbours in a correlation. */
function smoothEnvelope(env, k) {
    let x = env;
    for (let pass = 0; pass < 2; pass++) {
        const out = new Float32Array(x.length), h = k >> 1;
        let acc = 0;
        for (let i = 0; i < x.length + h; i++) {
            if (i < x.length) acc += x[i];
            if (i - k >= 0) acc -= x[i - k];
            if (i - h >= 0 && i - h < x.length) out[i - h] = acc / k;
        }
        x = out;
    }
    return x;
}

/** How much later (samples) the incoming deck's beats sound than the outgoing
 * deck's, from both decks' recordings over the same stretch of the context
 * clock. `beats`: the outgoing deck's beats as frames into both. Per band
 * (kick body, transients) the onset envelopes are cross-correlated over lags
 * within +-maxShift, counting only the stretches around the beats (so offbeat
 * hats and a rolling bassline weigh little). Each beat's stretch correlates
 * on its own (normalized) and the beats are averaged, so a loud downbeat
 * weighs no more than a quiet beat and the stretch's single-hit jitter
 * averages out; the band that correlates better wins, refined between its
 * neighbouring lags. Null when no band
 * correlates (>= 0.3) at a clear peak. `sr` defaults to 48 kHz. */
function heardOffset(a, b, beats, maxShift, sr = 48000) {
    const EA = bandEnvelopes(a.l, a.r, sr), EB = bandEnvelopes(b.l, b.r, sr), hop = EA[0].hop;
    const n = Math.min(EA[0].env.length, EB[0].env.length), w = Math.ceil(maxShift / hop), h = w >> 1;
    // the beats with room for the whole search either side
    const cs = [];
    for (const f of beats) { const c = Math.round(f / hop); if (c - w - h >= 0 && c + w + h < n) cs.push(c); }
    if (cs.length < 2) return null;
    let best = null;
    for (let band = 0; band < 2; band++) {
        const A = EA[band].env, B = EB[band].env;
        // a beat counts only where both recordings show a clear onset (well over their usual level):
        // a stretch without a hit would otherwise weigh as much as one with a kick, noise over noise
        const typical = env => { const xs = Array.from(env.subarray(0, n)).sort((x, y) => x - y); return xs[Math.floor(xs.length * 0.9)] || 0; };
        const ta = typical(A), tb = typical(B);
        const peak = (env, lo, hi) => { let v = 0; for (let i = lo; i <= hi; i++) if (env[i] > v) v = env[i]; return v; };
        // per beat a normalized correlation over the stretch around it (half a search either side),
        // then the mean over the beats: each beat weighs the same, however loud it is
        const score = new Float64Array(2 * w + 1);
        let used = 0;
        for (const c of cs) {
            const pa = peak(A, c - h, c + h), pb = peak(B, c - h - w, c + h + w);
            if (!(pa > 1e-9 && pb > 1e-9) || pa < 3 * ta || pb < 3 * tb) continue;
            let sa = 0;
            for (let i = c - h; i <= c + h; i++) sa += A[i] * A[i];
            if (!(sa > 1e-12)) continue;
            // B's energy over the whole searched stretch, the same for every lag: normalizing by the
            // energy under each lag instead favours lags where B is near silent (noise over noise)
            let sb = 0;
            for (let i = c - h - w; i <= c + h + w; i++) sb += B[i] * B[i];
            if (!(sb > 1e-12)) continue;
            const one = new Float64Array(2 * w + 1), norm = 1 / Math.sqrt(sa * sb);
            for (let L = -w; L <= w; L++) {
                let sab = 0;
                for (let i = c - h; i <= c + h; i++) sab += A[i] * B[i + L];
                one[L + w] = sab * norm;
            }
            used++;
            for (let q = 0; q < one.length; q++) score[q] += one[q];
        }
        if (used < 2) continue;
        for (let q = 0; q < score.length; q++) score[q] /= used;
        let k = 0;
        for (let q = 1; q < score.length; q++) if (score[q] > score[k]) k = q;
        const top = score[k], mean = score.reduce((x, y) => x + y, 0) / score.length;
        if (!(top >= 0.3 && top > 1.3 * mean) || k === 0 || k === score.length - 1) continue;
        const y0 = score[k - 1], y2 = score[k + 1], d = y0 - 2 * top + y2;
        const frac = d < 0 ? C.clamp(0.5 * (y0 - y2) / d, -0.5, 0.5) : 0;
        if (!best || top > best.corr) best = { shift: (k - w + frac) * hop, corr: top, band: band ? 'transients' : 'kick', beats: used };
    }
    return best;
}

/** The earliest time from which the lock error in `log` ([time, s]) up to
 * t1 stayed within ERR_STEADY (-Infinity without entries). */
function steadySince(log, t1) {
    let lo = Infinity, hi = -Infinity;
    for (let i = (log || []).length - 1; i >= 0; i--) {
        const [te, e] = log[i];
        if (te > t1) continue;
        lo = Math.min(lo, e); hi = Math.max(hi, e);
        if (hi - lo > ERR_STEADY) return te + 1e-6;
    }
    return -Infinity;
}

/** The lock's mean error over context times t0..t1 from `log` ([time, s]
 * entries): 0 without entries, null when it moved more than ERR_STEADY there
 * (a heard offset measured over a moving deck is a smear of offsets). */
function steadyErr(log, t0, t1) {
    const xs = (log || []).filter(([te]) => te >= t0 && te <= t1).map(([, e]) => e);
    if (!xs.length) return 0;
    if (Math.max(...xs) - Math.min(...xs) > ERR_STEADY) return null;
    return xs.reduce((a, b) => a + b, 0) / xs.length;
}

/** Where the kicks start in a recording against the frames `beats` say: per
 * beat the strongest onset within +-maxShift, then back from it to the first
 * sample above a quarter of that kick's peak and twice what plays under it
 * (the attack, not the energy rise).
 * Returns the samples each beat's kick starts after its frame (one vote per
 * beat with a clear kick), or null for fewer than 3. */
function kickStarts(rec, beats, maxShift) {
    const E = onsetEnvelope(rec.l, rec.r), hop = E.hop, n = E.env.length, w = Math.ceil(maxShift / hop);
    const sorted = Array.from(E.env).sort((x, y) => x - y), typical = sorted[Math.floor(sorted.length * 0.9)] || 0;
    const votes = [];
    for (const f of beats) {
        const c = Math.round(f / hop);
        if (c - w < 1 || c + w >= n) continue;
        let bi = -1, bv = 0;
        for (let i = c - w; i <= c + w; i++) if (E.env[i] > bv) { bv = E.env[i]; bi = i; }
        if (bi < 0 || !(bv > 1e-9) || bv < 3 * typical) continue;
        // the rise peaks when the 256-sample window's newest part holds the attack: look from a window before to a window after
        const lo = Math.max(0, bi * hop - 256), hi = Math.min(rec.l.length, bi * hop + 512);
        // around its own mean: an offset (DC, a slow bass swell) is not part of the kick
        let m = 0; const m0 = Math.max(0, lo - 256);
        for (let k = m0; k < hi; k++) m += rec.l[k] + rec.r[k];
        m /= Math.max(1, hi - m0);
        const x = k => Math.abs(rec.l[k] + rec.r[k] - m);
        let pk = 0, floor = 0;
        for (let k = lo; k < hi; k++) pk = Math.max(pk, x(k));
        for (let k = m0; k < lo; k++) floor = Math.max(floor, x(k));   // what plays under it
        const thr = Math.max(0.25 * pk, 2 * floor);
        if (thr >= pk) continue;
        let k = lo;
        while (k < hi && x(k) < thr) k++;
        votes.push(k - f);
    }
    return votes.length >= 3 ? votes : null;
}

// ── the track loader (v8 STREAM) ─────────────────────────────────────────
// Every whole-file fetch and decode of the page goes through one queue per AudioContext:
// - one decodeAudioData at a time. Decoding a 6-minute MP3 is seconds of CPU and its end makes
//   the main thread materialise ~140 MB; two at once (a head plan's next track and the full
//   plan's, a layer's source during a mix) starved the output on a busy client (the listener's
//   listen 2026-12-23: 14 'starve', 2 'gap' events, each a few seconds after a track fetch began);
// - priority order: 0 the deck that must sound now, 0.5 a vocal hook (small, due in seconds), 1 the next deck, 2 layers, 3 extras;
//   fetches go one at a time too (on a slow link two downloads only make the urgent one later),
//   except that a more urgent job never waits behind a less urgent download;
// - a job nobody wants any more (a re-plan, a skip) is aborted: its download stops, it is never decoded;
// - a layer's (prio >= 2) decode waits while a mix runs, unless its deadline comes within HOLD_UNTIL s.
const LOAD_HOLD_UNTIL = 20;
class TrackLoader {
    constructor(ctx) {
        this.ctx = ctx; this.engine = null;
        this.jobs = []; this.seq = 0;
        this.stats = { fetches: 0, decodes: 0, aborted: 0, skipped: 0, maxDecoding: 0, maxFetching: 0, decodedInMix: 0, log: [] };
    }
    static for(ctx) {
        let l = TrackLoader.byCtx.get(ctx);
        if (!l) { l = new TrackLoader(ctx); TrackLoader.byCtx.set(ctx, l); }
        return l;
    }
    /** A job: { promise (the decoded AudioBuffer), cancel() }. opts: prio, deadline (context time it is
     * needed by, for the hold), init (fetch options), label (stats), decode: (data, job) => promise, used
     * instead of decodeAudioData in the same one-at-a-time slot (the promise resolves to whatever it gives). */
    load(url, opts = {}) {
        const prio = opts.prio != null ? opts.prio : 1;
        // the same file asked for again while it loads (two layers from one track, a layer and a scratch): one download, one decode
        // (a job with its own decode, a stretch deck streaming into its worklet, is never shared)
        const same = !opts.decode && this.jobs.find(j => j.url === url && !j.cancelled && !j.decodeFn && JSON.stringify(j.init) === JSON.stringify(opts.init || null));
        if (same) {
            same.refs++; this.stats.shared = (this.stats.shared || 0) + 1;
            if (prio < same.prio) { same.prio = prio; this.pump(); }
            if (Number.isFinite(opts.deadline) && !(same.deadline <= opts.deadline)) same.deadline = opts.deadline;
            let gone = false;
            const view = { url, prio, promise: same.promise, get cancelled() { return gone || same.cancelled; },
                           cancel: () => { if (gone) return; gone = true; if (--same.refs <= 0) this.cancel(same); } };
            return view;
        }
        const job = { id: ++this.seq, url, prio, deadline: opts.deadline, init: opts.init || null, refs: 1,
                      label: opts.label || '', state: 'queued', data: null, abort: null, cancelled: false, decodeFn: opts.decode || null };
        job.promise = new Promise((ok, bad) => { job.ok = ok; job.bad = bad; });
        job.promise.catch(() => {});
        let gone = false;
        job.cancel = () => { if (gone) return; gone = true; if (--job.refs <= 0) this.cancel(job); };
        this.jobs.push(job);
        this.pump();
        return job;
    }
    cancel(job) {
        if (!job || job.cancelled || job.state === 'done') return;
        job.cancelled = true; this.stats.aborted++;
        if (job.abort) { try { job.abort.abort(); } catch (e) { /* gone */ } }
        if (job.state !== 'decoding') this.finish(job, null, new Error('cancelled'));
        this.pump();
    }
    finish(job, buf, err) {
        if (job.state === 'done') return;
        job.state = 'done'; job.data = null;
        this.jobs.splice(this.jobs.indexOf(job), 1);
        if (err) job.bad(err); else job.ok(buf);
    }
    held(job) {
        const e = this.engine;
        if (job.prio < 2 || !e || !e.inTransition) return false;
        return !(Number.isFinite(job.deadline) && job.deadline - this.ctx.currentTime < LOAD_HOLD_UNTIL);
    }
    pump() {
        const by = (a, b) => a.prio - b.prio || a.id - b.id;
        const fetching = this.jobs.filter(j => j.state === 'fetching');
        const waiting = this.jobs.filter(j => j.state === 'queued').sort(by);
        for (const j of waiting) {
            if (fetching.length && !fetching.every(f => f.prio > j.prio)) break;
            this.fetch(j); fetching.push(j);
        }
        this.stats.maxFetching = Math.max(this.stats.maxFetching, fetching.length);
        if (this.jobs.some(j => j.state === 'decoding')) return;
        const next = this.jobs.filter(j => j.state === 'fetched' && !this.held(j)).sort(by)[0];
        if (next) this.decode(next);
        else if (this.jobs.some(j => j.state === 'fetched') && !this.holdTimer) {
            this.holdTimer = setTimeout(() => { this.holdTimer = null; this.pump(); }, 500);   // a held decode: look again
        }
    }
    fetch(job) {
        job.state = 'fetching'; this.stats.fetches++;
        const init = Object.assign({}, NO_STORE, job.init || {});
        if (typeof AbortController !== 'undefined') { job.abort = new AbortController(); init.signal = job.abort.signal; }
        fetch(job.url, init).then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.arrayBuffer(); })
            .then(data => { if (job.cancelled) return; job.data = data; job.state = 'fetched'; this.pump(); },
                  err => { if (!job.cancelled) this.finish(job, null, err); this.pump(); });
    }
    decode(job) {
        job.state = 'decoding'; this.stats.decodes++;
        const e = this.engine, inMix = !!(e && e.inTransition);
        if (inMix) this.stats.decodedInMix++;
        const t0 = typeof performance !== 'undefined' ? performance.now() : 0;
        const data = job.data; job.data = null;
        const ctx = this.ctx;
        (job.decodeFn ? Promise.resolve().then(() => job.decodeFn(data, job)) : decodeWhole(ctx, data))
            .then(buf => {
                const log = this.stats.log; log.push({ label: job.label, prio: job.prio, ms: Math.round((typeof performance !== 'undefined' ? performance.now() : 0) - t0), inMix });
                if (log.length > 40) log.shift();
                if (job.cancelled) { this.stats.skipped++; this.finish(job, null, new Error('cancelled')); } else this.finish(job, buf);
            }, err => this.finish(job, null, err))
            .then(() => this.pump());
    }
}
TrackLoader.byCtx = new WeakMap();

function decodeWhole(ctx, data) {
    return new Promise((ok, bad) => { try { const p = ctx.decodeAudioData(data, ok, bad); if (p && p.catch) p.catch(bad); } catch (err) { bad(err); } });
}

// ── MP3 through WebCodecs (v8 STREAM2) ───────────────────────────────────
// decodeAudioData gives one AudioBuffer of the whole track (~130 MB for 6 minutes) that Firefox frees only at a
// GC: the tab's memory grew ~195 MB per track (lagscope, 2026-12-23). An AudioDecoder hands the track over in
// small AudioData pieces that close() frees at once, and they go straight into the stretch worklet, so no copy
// of the whole track ever sits on the page. It is also faster: 1.3 s against 2.7 s of CPU for 6 minutes
// (Firefox, 1 core, 32 frames per chunk; one frame per chunk is slower than decodeAudioData).
// Bit-exact to decodeAudioData (Firefox, measured on 3 library files, max diff 0): frame 1 is the Xing/Info
// frame (not audio); the LAME tag in it gives the encoder delay and padding; the decoder's own delay is 529
// samples, so the track is the decoded samples from delay + 529 on, frames * 1152 - delay - padding long.
// Anything else (no LAME tag, frames that do not follow each other, another sample rate than the context's,
// no AudioDecoder: e.g. plain http) returns null and the caller uses decodeAudioData.
const MP3_BR = [[0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320], [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]];
const MP3_SR = { 3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000] };
const MP3_DECODER_DELAY = 529, MP3_FRAMES_PER_CHUNK = 32, MP3_QUEUE = 8;
// A track that is not to sound now (the next deck) streams in at most STREAM_PACE times real time (a 6-minute
// track in 15 s): its decode and the worklet's copies of its pieces come in small doses instead of one burst of
// 3 s at full speed, which on a client short of CPU (the test host at load 8 on 4 cores) took the audio thread's
// time: 300 ms of output lost at a track load (streamtest 2026-12-24). It hurries when the deck is wanted now
// (prio 0: a skip, playNow) or a more urgent load waits behind it.
const STREAM_PACE = 24;
/** The MPEG-1/2 layer III frames of a file: { at: Int32Array, len: Int32Array, count, sr, ch, delay, padding, n }, or null. */
function mp3Frames(u) {
    let i = 0;
    if (u[0] === 0x49 && u[1] === 0x44 && u[2] === 0x33) i = 10 + ((u[6] << 21) | (u[7] << 14) | (u[8] << 7) | u[9]) + ((u[5] & 0x10) ? 10 : 0);
    let cap = 1 << 14, at = new Int32Array(cap), len = new Int32Array(cap), count = 0, info = null, sr0 = 0, ch0 = 0, end = -1;
    while (i + 4 <= u.length) {
        if (u[i] !== 0xFF || (u[i + 1] & 0xE0) !== 0xE0) { if (end >= 0) break; i++; continue; }
        const ver = (u[i + 1] >> 3) & 3, layer = (u[i + 1] >> 1) & 3, bri = u[i + 2] >> 4, sri = (u[i + 2] >> 2) & 3, pad = (u[i + 2] >> 1) & 1;
        if (ver === 1 || layer !== 1 || bri === 0 || bri === 15 || sri === 3) { if (end >= 0) break; i++; continue; }
        const sr = MP3_SR[ver][sri], br = MP3_BR[ver === 3 ? 0 : 1][bri] * 1000, n = Math.floor((ver === 3 ? 144 : 72) * br / sr) + pad;
        const mono = (u[i + 3] >> 6) === 3, ch = mono ? 1 : 2;
        if (end < 0) {                                          // the first frame: the Xing/Info frame with the LAME tag, or no stream
            const x = i + 4 + (ver === 3 ? (mono ? 17 : 32) : (mono ? 9 : 17));
            const tag = String.fromCharCode(u[x], u[x + 1], u[x + 2], u[x + 3]);
            if (tag !== 'Xing' && tag !== 'Info') return null;
            const fl = u[x + 7]; let p = x + 8;
            if (fl & 1) p += 4; if (fl & 2) p += 4; if (fl & 4) p += 100; if (fl & 8) p += 4;
            const enc = String.fromCharCode(u[p], u[p + 1], u[p + 2], u[p + 3]);
            if (enc !== 'LAME' && enc !== 'Lavc' && enc !== 'Lavf' && enc !== 'L3.9') return null;
            const d = p + 21;
            info = { delay: (u[d] << 4) | (u[d + 1] >> 4), padding: ((u[d + 1] & 15) << 8) | u[d + 2] };
            sr0 = sr; ch0 = ch;
        } else {
            if (i !== end || sr !== sr0 || ch !== ch0) return null;   // frames must follow each other, all alike
            if (i + n > u.length) break;                        // a cut-off last frame: left out, as the decoder does
            if (count === cap) { cap *= 2; const a = new Int32Array(cap), b = new Int32Array(cap); a.set(at); b.set(len); at = a; len = b; }
            at[count] = i; len[count] = n; count++;
        }
        i += n; end = i;
    }
    // what follows the frames (an ID3v1 or APE tag, a few hundred bytes) is never a frame header: the walk stops
    // there. Much more left over is something else (a broken stream in the middle): decodeAudioData's business
    // padding under the decoder's delay: the decoder never gives the track's last samples (1 library file in 30,
    // measured 2026-12-23); decodeAudioData decides what such a file is
    if (!info || count < 2 || u.length - end > 65536 || info.delay > 4000 || info.padding > 4000 || info.padding < MP3_DECODER_DELAY) return null;
    const n = count * 1152 - info.delay - info.padding;
    if (n <= 0) return null;
    return { at, len, count, sr: sr0, ch: ch0, delay: info.delay, padding: info.padding, n };
}
let mp3Support = null;
/** Promise: can this page decode MP3 with an AudioDecoder at `sr`/`ch`. */
function mp3Decodable(sr, ch) {
    if (typeof AudioDecoder === 'undefined' || typeof EncodedAudioChunk === 'undefined') return Promise.resolve(false);
    const key = `${sr}/${ch}`;
    mp3Support = mp3Support || new Map();
    if (!mp3Support.has(key)) {
        mp3Support.set(key, AudioDecoder.isConfigSupported({ codec: 'mp3', sampleRate: sr, numberOfChannels: ch })
            .then(r => !!(r && r.supported), () => false));
    }
    return mp3Support.get(key);
}
/** Decode an MP3 file (bytes `data`) piece by piece into `open(n, ch, sr)`'s writer (StretchDeck.loadStream's:
 * put(channels) -> promise of bool, end(), step). `stop()` true: give up. Each AudioData is closed as soon as it
 * is copied. Resolves { n, sr, ch, streamed: true } when all of it went, null when the file does not qualify
 * (nothing was opened: use decodeAudioData) or it was stopped; rejects on a decoder error. */
async function mp3Stream(data, sr, open, stop, pace) {
    const u = new Uint8Array(data);
    const f = mp3Frames(u);
    if (!f || f.sr !== sr || !(await mp3Decodable(f.sr, f.ch))) return null;
    const w = open(f.n, f.ch, f.sr);
    try {
        return await mp3Decode(u, f, w, mp3Group, stop, pace);
    } catch (e) {
        // Chromium's decoder takes one frame per chunk only ("invalid packet length" on the first chunk, before any
        // output): from then on this page sends single frames
        if (!(e && e.mp3Retry) || mp3Group === 1) throw e && e.cause ? e.cause : e;
        mp3Group = 1;
        return mp3Decode(u, f, w, 1, stop, pace);
    }
}
let mp3Group = MP3_FRAMES_PER_CHUNK;
async function mp3Decode(u, f, w, group, stop, pace) {
    const sr = f.sr, step = w.step || Math.round(sr / 2), ch = f.ch, queue = MP3_QUEUE * Math.ceil(MP3_FRAMES_PER_CHUNK / group);
    let skip = f.delay + MP3_DECODER_DELAY, left = f.n, piece = null, fill = 0, err = null, tmp = null, outputs = 0;
    const ready = [];
    const decoder = new AudioDecoder({
        output: a => {
            outputs++;
            try {
                const m = a.numberOfFrames;
                let from = Math.min(m, skip); skip -= from;
                if (from >= m || left <= 0) return;
                if (!tmp || tmp[0].length < m) tmp = Array.from({ length: ch }, () => new Float32Array(Math.max(m, group * 1152)));
                for (let c = 0; c < ch; c++) a.copyTo(tmp[c].subarray(0, m), { planeIndex: Math.min(c, a.numberOfChannels - 1), format: 'f32-planar' });
                while (from < m && left > 0) {
                    if (!piece) { piece = Array.from({ length: ch }, () => new Float32Array(Math.min(step, left))); fill = 0; }
                    const take = Math.min(m - from, piece[0].length - fill);
                    for (let c = 0; c < ch; c++) piece[c].set(tmp[c].subarray(from, from + take), fill);
                    fill += take; from += take;
                    if (fill === piece[0].length) { left -= fill; ready.push(piece); piece = null; fill = 0; }
                }
            } catch (e) { err = err || e; } finally { a.close(); }
        },
        error: e => { err = err || e; if (wake) wake(); },
    });
    let wake = null;                                // an error ends a wait for 'dequeue' (none comes after it)
    const fail = e => { if (!outputs && group > 1) { const r = new Error('mp3 chunk refused'); r.mp3Retry = true; r.cause = e; return r; } return e; };
    const flush = async () => {
        while (ready.length) { if (!await w.put(ready.shift())) return false; }
        return true;
    };
    const now = () => (typeof performance !== 'undefined' ? performance.now() : Date.now()), t0 = now();
    try {
        decoder.configure({ codec: 'mp3', sampleRate: sr, numberOfChannels: ch });
        for (let k = 0; k < f.count; k += group) {
            if (err) throw fail(err);
            if (stop && stop()) return null;
            const e = Math.min(f.count, k + group) - 1;
            decoder.decode(new EncodedAudioChunk({ type: 'key', timestamp: Math.round(k * 1152 / sr * 1e6), data: u.subarray(f.at[k], f.at[e] + f.len[e]) }));
            while (decoder.decodeQueueSize > queue && !err) await new Promise(r => { wake = r; decoder.addEventListener('dequeue', r, { once: true }); });
            if (!await flush()) return null;
            if (pace && !(pace.hurry && pace.hurry())) {       // a track due later: spread its CPU (see STREAM_PACE)
                const ahead = (k + group) * 1152 / sr / pace.x - (now() - t0) / 1000;
                if (ahead > 0.01) await new Promise(r => setTimeout(r, Math.min(1000, ahead * 1000)));
            }
        }
        try { await decoder.flush(); } catch (e) { err = err || e; }
        if (err) throw fail(err);
        if (!await flush()) return null;
        if (left > 0) throw new Error(`mp3 stream short by ${left} samples`);
        const done = await w.end();
        return done ? { n: f.n, sr, ch, streamed: true } : null;
    } finally {
        if (decoder.state !== 'closed') { try { decoder.close(); } catch (e) { /* closed */ } }
    }
}

/** A sample-exact deck player with the HTMLAudioElement surface the engine
 * uses (src + load, play, pause, currentTime, playbackRate, paused, ended,
 * duration, preservesPitch, the canplay / playing / seeked / ended / error
 * events), built on the Web Audio clock: the whole file is fetched and
 * decoded once, and each play or seek starts an AudioBufferSourceNode at an
 * exact context time. currentTime is then computed, not read: position at the
 * last start or rate change plus rate times the context time since, so it is
 * exact to the sample (no decoder pipeline, no buffering stalls, no
 * unknown lag). Seeks while playing cross over in SEEK_FADE.
 *
 * Key lock hook: a pitch-correcting node set on BufferPlayer.stretcher, a
 * factory (ctx) => { input, output, latency, setPitch(ratio, when) }. The
 * source plays at the tempo rate (vinyl), the stretcher shifts the pitch
 * back by 1/rate with a fixed latency (s, heard after its input), which
 * currentTime takes out, so the reported position is the heard one. Without
 * a stretcher, key lock is not available and the deck plays vinyl style. */
const SEEK_FADE = 0.004;       // seconds two source nodes cross over at a seek
/** Samples [a, b) of channel `c` of an AudioBuffer, copied out (copyFromChannel): never getChannelData on a whole
 * decoded track, which makes Firefox build all of it as JS arrays (~140 MB, 0.2 s of main thread). */
function copyOut(buf, c, a, b) {
    const x = new Float32Array(Math.max(0, b - a));
    if (buf.copyFromChannel) buf.copyFromChannel(x, c, a); else x.set(buf.getChannelData(c).subarray(a, b));
    return x;
}
class BufferPlayer {
    constructor(ctx) {
        this.ctx = ctx;
        this.output = ctx.createGain();
        // a silent source keeps the deck's chain running between tracks, like a
        // media element does: the recorder's frames stay continuous and knob
        // automation goes on while nothing plays (Chrome skips idle nodes)
        try { const keep = ctx.createConstantSource(); keep.offset.value = 0; keep.connect(this.output); keep.start(); this.keepAlive = keep; } catch (e) { /* old browser */ }
        this.buffer = null; this._src = ''; this.loadToken = 0;
        this.node = null; this.nodeGain = null;
        this.p0 = 0; this.t0 = 0; this._rate = 1;
        this.paused = true; this.ended = false;
        this._keyLock = false; this.stretch = null;
        this.settle = 0.02;               // seconds after play/seek before the engine trusts the position (exact here)
        this.exact = true; this.lead = 0;   // starts and seeks sound at once
        this.listeners = {};
    }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) { const l = this.listeners[type]; if (l) { const i = l.indexOf(fn); if (i >= 0) l.splice(i, 1); } }
    emit(type) { setTimeout(() => { for (const fn of (this.listeners[type] || []).slice()) fn({ type, target: this }); }, 0); }

    get src() { return this._src; }
    set src(url) { this._src = url; }
    get duration() { return this.buffer ? this.buffer.duration : NaN; }

    /** Fetch the whole file and decode it (canplay when ready, error when not).
     * The last track's buffer is let go at once. */
    load() {
        this.pauseNow();
        this.buffer = null; this.p0 = 0; this.ended = false;
        const token = ++this.loadToken, url = this._src, ctx = this.ctx;
        this.cancelLoad();
        if (!url) return;
        const job = this.job = TrackLoader.for(ctx).load(url, { prio: this.prio != null ? this.prio : 1, label: url });
        job.promise
            .then(buf => { if (token !== this.loadToken) return; this.job = null; this.buffer = buf; this.emit('canplay'); },
                  () => { if (token === this.loadToken && !job.cancelled) this.emit('error'); });
    }
    /** Stop a load still under way (its download, and its decode when it has not begun). */
    cancelLoad() { if (this.job) { this.job.cancel(); this.job = null; } }

    seekAt(when, pos) {
        if (this.paused || !this.buffer) return false;
        const asked = when;
        when = Math.max(when, this.ctx.currentTime);
        this.startAt(pos + (when - asked) * this._rate, when);   // late: the file moved on with it
        return when;
    }
    /** Part of the track's audio (for tricks), as StretchPlayer.read. */
    read(from, seconds) {
        const b = this.buffer; if (!b) return Promise.resolve([]);
        const a = Math.max(0, Math.floor(from * b.sampleRate)), e = Math.min(b.length, a + Math.floor(seconds * b.sampleRate));
        return Promise.resolve(e > a ? [0, Math.min(1, b.numberOfChannels - 1)].map(c => copyOut(b, c, a, e)) : []);
    }
    sourceTimeAt(t) { return this.positionAt(t); }

    // ── the clock ─────────────────────────────────────────────────────────
    latency() { return this._keyLock && this.stretch ? this.stretch.latency : 0; }
    /** The position heard now (a stretcher's latency taken out). */
    /** The heard position at context time `t` (unclamped: a mix running past the file end keeps its clock). */
    positionAt(t) { return this.paused ? this.p0 : this.p0 + this._rate * (t - this.t0 - this.latency()); }
    get currentTime() {
        if (this.paused) return this.p0;
        const p = this.p0 + this._rate * (this.ctx.currentTime - this.t0 - this.latency());
        return this.buffer ? Math.min(Math.max(this.p0 - 0, p), this.buffer.duration) : p;
    }
    set currentTime(pos) {
        pos = Math.max(0, pos);
        if (this.buffer) pos = Math.min(pos, this.buffer.duration);
        this.ended = false;
        if (this.paused) { this.p0 = pos; this.emit('seeked'); return; }
        this.startAt(pos, this.ctx.currentTime);
        this.emit('seeked');
    }
    get playbackRate() { return this._rate; }
    set playbackRate(r) {
        if (!(r > 0) || r === this._rate) return;
        const t = this.ctx.currentTime;
        if (!this.paused) { this.p0 = this.p0 + this._rate * (t - this.t0); this.t0 = t; }
        this._rate = r;
        if (this.node) this.node.playbackRate.setValueAtTime(r, t);
        if (this.stretch && this._keyLock) this.stretch.setPitch(1 / r, t);
    }
    get preservesPitch() { return this._keyLock; }
    set preservesPitch(on) {
        on = !!on && !!BufferPlayer.stretcher;
        if (on === this._keyLock) return;
        this._keyLock = on;
        this.route();
    }
    set mozPreservesPitch(v) { /* the one setter above does it */ }
    set webkitPreservesPitch(v) { }

    /** Source nodes -> (stretcher) -> output. */
    route() {
        const t = this.ctx.currentTime;
        if (this._keyLock && !this.stretch) { this.stretch = BufferPlayer.stretcher(this.ctx); this.stretch.output.connect(this.output); }
        if (this.stretch) this.stretch.setPitch(this._keyLock ? 1 / this._rate : 1, t);
        if (!this.paused) { const p = this.currentTime; this.startAt(p, t); }   // re-route the running source
    }

    /** A new source node playing from `pos` at context time `when`; the old one fades out. */
    startAt(pos, when) {
        const ctx = this.ctx, old = this.node, oldGain = this.nodeGain;
        if (old) {
            oldGain.gain.setValueAtTime(1, when); oldGain.gain.linearRampToValueAtTime(0, when + SEEK_FADE);
            old.onended = null;
            try { old.stop(when + SEEK_FADE + 0.001); } catch (e) { /* stopped */ }
            setTimeout(() => { try { old.disconnect(); oldGain.disconnect(); } catch (e) { /* gone */ } }, 500);
        }
        this.node = null; this.nodeGain = null;
        if (!this.buffer) return;
        const node = ctx.createBufferSource(), g = ctx.createGain();
        node.buffer = this.buffer;
        node.playbackRate.setValueAtTime(this._rate, when);
        g.gain.setValueAtTime(old ? 0 : 1, when);
        if (old) g.gain.linearRampToValueAtTime(1, when + SEEK_FADE);
        node.connect(g).connect(this._keyLock && this.stretch ? this.stretch.input : this.output);
        const off = Math.min(pos, Math.max(0, this.buffer.duration - 1e-4));
        node.start(when, off);
        node.onended = () => { if (this.node !== node) return; this.p0 = this.buffer ? this.buffer.duration : this.p0; this.paused = true; this.ended = true; this.node = null; this.emit('ended'); };
        this.node = node; this.nodeGain = g;
        this.p0 = off; this.t0 = when;                 // the stretcher latency is taken out when the position is read
    }

    play(when) {
        if (!this.buffer) return Promise.reject(new Error('not loaded'));
        if (!this.paused) return Promise.resolve();
        if (this.ended || this.p0 >= this.buffer.duration - 1e-3) { this.p0 = 0; this.ended = false; }
        this.paused = false;
        const at = Math.max(this.ctx.currentTime, when || 0);
        this.startAt(this.p0 + (when && at > when ? (at - when) * this._rate : 0), at);
        this.emit('playing');
        return Promise.resolve();
    }
    pauseNow() {
        if (this.paused) return;
        const t = this.ctx.currentTime, p = this.currentTime;
        this.paused = true;
        const node = this.node, g = this.nodeGain;
        this.node = null; this.nodeGain = null;
        if (node) {
            node.onended = null;
            g.gain.setValueAtTime(1, t); g.gain.linearRampToValueAtTime(0, t + SEEK_FADE);
            try { node.stop(t + SEEK_FADE + 0.001); } catch (e) { /* stopped */ }
            setTimeout(() => { try { node.disconnect(); g.disconnect(); } catch (e) { /* gone */ } }, 500);
        }
        this.p0 = p;
    }
    pause() { this.pauseNow(); this.emit('pause'); }
}
BufferPlayer.stretcher = null;

/** A mono copy at half the rate (pairs averaged), shaped like an AudioBuffer: the decks view's waveform. */
function monoHalf(buf) {
    const n = buf.length >> 1, x = new Float32Array(n), nc = buf.numberOfChannels;
    const g = 0.5 / nc, B = 1 << 16, tmp = new Float32Array(B);
    // a block at a time out of the buffer (copyFromChannel): its whole channels as JS arrays would cost Firefox ~140 MB and 0.2 s
    for (let c = 0; c < nc; c++) {
        for (let a = 0; a < 2 * n; a += B) {
            const m = Math.min(B, 2 * n - a), blk = m === B ? tmp : tmp.subarray(0, m);
            if (buf.copyFromChannel) buf.copyFromChannel(blk, c, a); else blk.set(buf.getChannelData(c).subarray(a, a + m));
            for (let i = 0; i + 1 < m; i += 2) x[(a + i) >> 1] += g * (blk[i] + blk[i + 1]);
        }
    }
    return { numberOfChannels: 1, sampleRate: buf.sampleRate / 2, length: n, duration: n / (buf.sampleRate / 2), getChannelData: () => x };
}

/** monoHalf built from a track's pieces as they stream in (StretchPlayer.onPiece): add(channels) in order;
 * full once all n samples came; buf is then shaped like monoHalf's result. */
function monoStream(n, sr) {
    const h = n >> 1, x = new Float32Array(h);
    let at = 0;
    const o = { full: false, buf: { numberOfChannels: 1, sampleRate: sr / 2, length: h, duration: h / (sr / 2), getChannelData: () => x } };
    o.add = chs => {
        const nc = chs.length, g = 0.5 / nc, m = chs[0].length;
        for (let c = 0; c < nc; c++) { const a = chs[c]; for (let i = 0; i < m; i++) { const j = (at + i) >> 1; if (j < h) x[j] += g * a[i]; } }
        at += m; if (at >= n) o.full = true;
    };
    return o;
}

/** Where the track's beat is heard against its analysed grid (s, + = after the
 * grid), from the decoded audio: the beat-synchronous average of the
 * pre-emphasised (highs weighted, so the click the ear hears counts, not only
 * the low body that comes 20-50 ms later on sidechained techno) energy over up
 * to 256 beats spread across the track, smoothed 1 ms; the attack is where
 * that average first rises half way from its floor to its peak. An average
 * over many beats finds distorted kicks too. 0 when there is no clear attack.
 * A grid and its kicks can sit tens of ms apart; the mix lines up kicks, so
 * this goes into the lock target. */
function kickOffset(buf, grid) {
    if (!buf || !grid || !grid.beats || grid.beats.length < 16 || grid.synthetic || grid.onAttack || grid.kickMeasured) return 0;   // an attack grid (v4+) is on the kick already
    const v = kickOffsetOf(buf, grid.beats, 16);
    return v == null ? 0 : v;
}

/** kickOffset over the given beats only (at least `min` inside the file); null when no clear attack. */
function kickOffsetOf(buf, allBeats, min) {
    const sr = buf.sampleRate, n = buf.length, W = Math.round(0.08 * sr);
    const L = buf.getChannelData(0), R = buf.getChannelData(Math.min(1, buf.numberOfChannels - 1));
    const beats = allBeats.filter(b => b * sr > W + 2 && b * sr < n - W - 2);
    if (beats.length < min) return null;
    const step = Math.max(1, Math.floor(beats.length / 256)), acc = new Float64Array(2 * W);
    let used = 0;
    for (let i = 0; i < beats.length; i += step) {
        const c = Math.round(beats[i] * sr);
        let prev = 0.5 * (L[c - W - 1] + R[c - W - 1]);
        for (let k = -W; k < W; k++) { const x = 0.5 * (L[c + k] + R[c + k]), y = x - 0.95 * prev; prev = x; acc[k + W] += y * y; }
        used++;
    }
    const sm = Math.max(1, Math.round(0.001 * sr)), avg = new Float64Array(2 * W);
    let run = 0;
    for (let k = 0; k < 2 * W; k++) { run += acc[k] - (k >= sm ? acc[k - sm] : 0); avg[k] = run / (sm * used); }
    // floor: the quietest 10 ms before the beat; peak: the loudest point from 30 ms before to 60 ms after
    let floor = Infinity;
    for (let k = sm; k + Math.round(0.01 * sr) < W; k += Math.round(0.002 * sr)) {
        let m = 0; const e = k + Math.round(0.01 * sr); for (let j = k; j < e; j++) m += avg[j]; floor = Math.min(floor, m / (e - k));
    }
    let pk = -1, pv = 0;
    for (let k = W - Math.round(0.03 * sr); k < W + Math.round(0.06 * sr); k++) if (avg[k] > pv) { pv = avg[k]; pk = k; }
    if (pk < 0 || !(pv > 3 * floor)) return null;                  // no clear attack on the beat
    const half = floor + 0.5 * (pv - floor);
    let k = pk; while (k > 0 && avg[k - 1] >= half) k--;
    if (k <= 0) return null;
    const frac = (half - avg[k - 1]) / Math.max(1e-30, avg[k] - avg[k - 1]);
    // the 1 ms box moves the rise sm/2 later
    return C.clamp((k - 1 + frac - sm / 2 - W) / sr, -0.06, 0.06);
}

/** The kick offset along the track: kickOffset over 8-beat stretches, one
 * starting every 4 beats ({a, b: first and last beat, off}). A grid that
 * wanders against its kicks (a fallback grid, its tempo slightly off) is
 * tens of ms out in one place and right in another; a cut or a drop-in lines
 * up the beats right there, so it needs the offset there, not the track's
 * average. Empty for an attack grid (its beats are on the kicks). */
const KICK_BLOCK = 8, KICK_STRIDE = 4;
function kickBlocks(buf, grid) {
    if (!buf || !grid || !grid.beats || grid.beats.length < KICK_BLOCK || grid.synthetic || grid.onAttack || grid.kickMeasured) return [];
    const out = [], b = grid.beats;
    for (let i = 0; i + KICK_BLOCK <= b.length; i += KICK_STRIDE) {
        const part = b.slice(i, i + KICK_BLOCK), off = kickOffsetOf(buf, part, 6);
        if (off != null) out.push({ a: part[0], b: part[part.length - 1], off });
    }
    return out;
}

/** The deck player on DJStretch (dj_stretch.js): the same interface as the
 * media element and BufferPlayer, but the whole file lives in the stretch
 * worklet, so every tempo keeps its pitch (rate 1 is a bit-exact copy) and
 * the heard position at any context time is read from its timeline, exact.
 * Its events need a lead (`lead` s): play() and a seek while playing sound
 * from now + lead, a rate change takes effect then; the engine schedules
 * with that lead, so positions stay exact. The decoded file is moved to the
 * worklet (its only copy) and not kept here; release() frees it once the
 * track is done. A planned trick gets the part it reads (want, source), read
 * back from the worklet a second at a time well before it plays. */
class StretchPlayer {
    constructor(ctx) {
        this.ctx = ctx;
        this.output = ctx.createGain();
        try { const keep = ctx.createConstantSource(); keep.offset.value = 0; keep.connect(this.output); keep.start(); this.keepAlive = keep; } catch (e) { /* old browser */ }
        this.mod = root.DJStretch.loadStretchModule(ctx);
        this.sd = null; this._src = ''; this.loadToken = 0; this.dur = NaN; this.buffer = null;   // buffer: always null (no copy here)
        this.sr = ctx.sampleRate;
        this.parts = new Map();                       // role -> {from (file sample), channels}: the parts of the track kept for tricks
        this.reading = new Map();                     // role -> the read under way
        this.onDecoded = null;                        // called with the decoded AudioBuffer just before it moves to the worklet
        this.needsBuffer = null;                      // () => true when onDecoded must have the whole file (else the MP3 streams in)
        this.onPiece = null;                          // { open(n, ch, sr), put(channels) }: sees a streamed track's pieces (the decks view)
        this.stats = { streamed: 0, decoded: 0, streamFailed: 0 };
        this.p0 = 0; this.t0 = 0; this._rate = 1;   // the clock: position p0 at context time t0, at _rate
        this.tStart = 0;                              // when the running start or seek sounds
        this.paused = true; this.ended = false;
        this.lead = 0.06;                             // the worklet wants 29 ms; message slack on top
        this.settle = 0.02; this.exact = true;
        this.timeline = true;                         // its position is read back from the worklet: what it plays, not what was asked
        this.anchors = null;                          // beats (file s) the stretcher locks its frames to (an attack grid), or null
        this.listeners = {};
    }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    removeEventListener(type, fn) { const l = this.listeners[type]; if (l) { const i = l.indexOf(fn); if (i >= 0) l.splice(i, 1); } }
    emit(type) { setTimeout(() => { for (const fn of (this.listeners[type] || []).slice()) fn({ type, target: this }); }, 0); }

    get src() { return this._src; }
    set src(url) { this._src = url; }
    get duration() { return this.dur; }

    load() {
        this.pauseNow();
        this.dur = NaN; this.p0 = 0; this.ended = false; this.parts.clear(); this.reading.clear();
        const token = ++this.loadToken, url = this._src, ctx = this.ctx;
        this.cancelLoad();
        if (!url) return;
        // v8 STREAM2: an MP3 is decoded piece by piece straight into the worklet (mp3Stream) unless the deck needs the
        // whole decoded file (onDecoded: a grid not on the kicks wants kickOffset over all of it). Nothing of the
        // track stays on the page then; a file that does not qualify falls back to decodeAudioData in the same slot.
        const whole = this.needsBuffer ? !!this.needsBuffer() : !!this.onDecoded;
        const decode = whole || StretchPlayer.stream === false ? null : (data, j) => this.streamIn(data, j, token);
        const job = this.job = TrackLoader.for(ctx).load(url, { prio: this.prio != null ? this.prio : 1, label: url, decode });
        job.promise
            .then(buf => this.mod.then(() => {
                if (token !== this.loadToken) return null;
                this.job = null;
                if (buf && buf.streamed) { this.stats.streamed++; return buf.done; }
                this.stats.decoded++;
                this.ensureDeck();
                this.dur = buf.duration; this.sr = buf.sampleRate;
                // the deck takes what it needs from the whole file first (kick offset, the decks view's copy)
                if (this.onDecoded) { try { this.onDecoded(buf); } catch (e) { /* plays without it */ } }
                // piece by piece out of the decoded buffer (copyFromChannel): its whole channels as JS arrays
                // (getChannelData) cost Firefox's main thread 160-270 ms and another ~140 MB at every track load;
                // the buffer is let go here, so the worklet then holds the only copy
                const done = this.sd.loadChannels(buf);
                this.moved = true;
                this.sd.setAnchors(this.anchors);     // after the load (the worklet takes messages in order)
                return done;
            }))
            .then(done => { if (done != null && token === this.loadToken) this.emit('canplay'); },
                  () => { if (token === this.loadToken && !job.cancelled) this.emit('error'); });
    }
    ensureDeck() {
        if (this.sd) return;
        const ctx = this.ctx;
        this.sd = new root.DJStretch.StretchDeck(ctx, { channels: 2 });
        this.sd.connect(this.output);
        this.sd.onended = e => { if (this.paused || e.time < this.tStart) return; this.p0 = this.dur; this.t0 = e.time; this.paused = true; this.ended = true; this.emit('ended'); };
    }
    /** The loader's decode for this deck: the MP3 into the worklet piece by piece. Resolves { streamed, done }
     * (done: the worklet's 'loaded', null when a newer load came first), or the AudioBuffer of decodeAudioData
     * when the file does not qualify. The bytes are freed (detached) as soon as they are decoded. */
    async streamIn(data, job, token) {
        await this.mod;
        const stop = () => job.cancelled || token !== this.loadToken;
        if (stop()) return { streamed: true, done: null };
        let r = null;
        try {
            r = await mp3Stream(data, this.ctx.sampleRate, (n, ch, sr) => {
                this.ensureDeck();
                this.dur = n / sr; this.sr = sr;
                const w = this.sd.loadStream(n, ch);
                this.sd.setAnchors(this.anchors);     // after the load message, as above
                this.moved = true;
                if (this.onPiece) { try { this.onPiece.open(n, ch, sr); } catch (e) { this.onPiece = null; } }
                const put = w.put;
                if (this.onPiece) w.put = chs => { try { this.onPiece.put(chs); } catch (e) { /* the view only */ } return put(chs); };
                return w;
            }, stop, this.prio >= 1 ? { x: StretchPlayer.pace || STREAM_PACE, hurry: () => this.hurry(job) } : null);
        } catch (e) {
            this.stats.streamFailed++;               // a decoder error: decodeAudioData has the last word below
            if (this.sd && !stop()) { this.sd._post({ type: 'unload' }); }
            r = null;
        }
        if (r) { if (data.transfer) { try { data.transfer(0); } catch (e) { /* gone */ } } return { streamed: true, done: { type: 'loaded' } }; }
        if (stop()) return { streamed: true, done: null };
        return decodeWhole(this.ctx, data);
    }
    /** Stop a load still under way (its download, and its decode when it has not begun). */
    cancelLoad() { if (this.job) { this.job.cancel(); this.job = null; } }
    /** A paced stream (STREAM_PACE) goes full speed: the deck is wanted now, or a more urgent load waits. */
    hurry(job) {
        if (!(this.prio >= 1)) return true;
        const L = TrackLoader.for(this.ctx);
        return L.jobs.some(j => j !== job && !j.cancelled && j.prio < job.prio);
    }
    /** STEP0: key shift in semitones from context time `when` (the stretch deck's, when it has one; else false). */
    setPitch(st, when) { this._pitch = st; return this.sd && this.sd.setPitch ? this.sd.setPitch(st, when) : false; }
    /** The beats the stretcher locks its frames to, for the next load (null: none). */
    setAnchors(beats) { this.anchors = beats && beats.length ? beats.slice() : null; }
    /** Let the worklet drop the track (a finished deck holds no audio). */
    release() {
        if (this.job) { this.cancelLoad(); ++this.loadToken; }   // a load under way never lands on a released deck
        this.parts.clear(); this.reading.clear();
        if (this.sd && Number.isFinite(this.dur)) { this.pauseNow(); this.sd._post({ type: 'unload' }); this.dur = NaN; ++this.loadToken; }
    }

    // ── parts of the track for tricks ──
    /** True when a kept part holds file seconds [from, to] (clipped to the track). */
    holds(from, to) {
        const sr = this.sr, a = Math.max(0, Math.floor(from * sr)), b = Math.min(Math.ceil(to * sr), Number.isFinite(this.dur) ? Math.floor(this.dur * sr) : Infinity);
        for (const p of this.parts.values()) if (p.from <= a && p.from + p.channels[0].length >= b) return true;
        return false;
    }
    /** Make part `role` hold file seconds [from, to]: what another part already
     * holds is copied here, the rest read from the worklet a second at a time
     * (short copies on the audio thread). Promise of the part (null: no track). */
    want(role, from, to) {
        if (!this.sd || !Number.isFinite(this.dur)) return Promise.resolve(null);
        const sr = this.sr, a = Math.max(0, Math.floor(from * sr)), b = Math.min(Math.floor(this.dur * sr), Math.ceil(to * sr));
        if (b - a < sr / 4) return Promise.resolve(null);
        for (const q of this.parts.values()) if (q.from <= a && q.from + q.channels[0].length >= b) return Promise.resolve(q);   // held already
        const busy = this.reading.get(role);
        if (busy && busy.a <= a && busy.b >= b) return busy.p;
        const token = this.loadToken, nch = 2;
        const channels = Array.from({ length: nch }, () => new Float32Array(b - a));
        const todo = [];                                   // [start, end) file samples still to read
        let k = a;
        while (k < b) {
            const p = [...this.parts.values()].find(q => q.from <= k && q.from + q.channels[0].length > k);
            if (p) {
                const e = Math.min(b, p.from + p.channels[0].length);
                for (let c = 0; c < nch; c++) channels[c].set(p.channels[Math.min(c, p.channels.length - 1)].subarray(k - p.from, e - p.from), k - a);
                k = e;
            } else {
                let e = k + 1;
                while (e < b && ![...this.parts.values()].some(q => q.from <= e && q.from + q.channels[0].length > e)) e = Math.min(b, e + sr);
                todo.push([k, Math.min(e, b)]); k = Math.min(e, b);
            }
        }
        const step = sr;                                   // a second per message
        const run = async () => {
            for (const [s0, s1] of todo) {
                for (let s = s0; s < s1; s += step) {
                    const n = Math.min(step, s1 - s);
                    const got = await this.sd.readFrames(s, n);
                    if (token !== this.loadToken) return null;
                    if (!got || !got.length) return null;
                    for (let c = 0; c < nch; c++) channels[c].set(got[Math.min(c, got.length - 1)].subarray(0, n), s - a);
                }
            }
            const part = { from: a, channels };
            this.parts.delete(role); this.parts.set(role, part);
            // a few parts at most: the oldest go (a trick that comes later reads its part again)
            for (const key of this.parts.keys()) { if (this.parts.size <= MAX_PARTS) break; if (key !== role) this.parts.delete(key); }
            return part;
        };
        const job = { a, b, p: null };
        job.p = run().catch(() => null).finally(() => { if (this.reading.get(role) === job) this.reading.delete(role); });
        this.reading.set(role, job);
        return job.p;
    }
    /** A trick's source for file seconds [from, to]: the kept part that holds
     * most of it ({channels, sampleRate, from}: see DJTricks), or null. */
    source(from, to) {
        const sr = this.sr, a = Math.floor(from * sr), b = Math.ceil(to * sr);
        let best = null, bestN = 0;
        for (const p of this.parts.values()) {
            const n = Math.min(b, p.from + p.channels[0].length) - Math.max(a, p.from);
            if (n > bestN) { bestN = n; best = p; }
        }
        return best ? { channels: best.channels, sampleRate: sr, from: best.from } : null;
    }

    /** Jump while playing: from context time `when` on, file second `pos` is heard (a 46 ms crossfade centred on it). */
    seekAt(when, pos) {
        if (this.paused || !this.sd) return false;
        const asked = when;
        when = Math.max(when, this.ctx.currentTime + this.lead);
        pos += (when - asked) * this._rate;      // too late to sound then: later, the file moved on with it (the timing holds)
        this.sd.seek(when, pos);
        this.p0 = pos; this.t0 = when; this.tStart = when;
        return when;
    }
    /** Part of the track's audio (for tricks): Promise of [left, right] Float32Arrays from file second `from`. */
    read(from, seconds) { return this.sd && Number.isFinite(this.dur) ? this.sd.read(from, seconds) : Promise.resolve([]); }
    /** The file second heard at context time `t` (exact), for tricks that play in step with the deck. */
    sourceTimeAt(t) { return this.positionAt(t); }

    latency() { return 0; }
    /** The heard position at context time `t`: the worklet's timeline while it
     * sounds, the clock (unclamped) before its start and after the file end. */
    positionAt(t) {
        if (this.paused) return this.p0;
        if (t >= this.tStart && this.sd) { const v = this.sd.sourceTimeAt(t); if (Number.isFinite(v)) return v; }
        return this.p0 + this._rate * (t - this.t0);
    }
    get currentTime() {
        const p = this.positionAt(this.ctx.currentTime);
        return Number.isFinite(this.dur) ? Math.min(Math.max(0, p), this.dur) : p;
    }
    set currentTime(pos) {
        pos = Math.max(0, pos);
        if (Number.isFinite(this.dur)) pos = Math.min(pos, this.dur - 1e-3);
        this.ended = false;
        if (this.paused) { this.p0 = pos; this.emit('seeked'); return; }
        const when = this.ctx.currentTime + this.lead;
        this.sd.seek(when, pos);
        this.p0 = pos; this.t0 = when; this.tStart = when;
        this.emit('seeked');
    }
    get playbackRate() { return this._rate; }
    set playbackRate(r) {
        if (!(r > 0) || r === this._rate) return;
        r = Math.min(2, Math.max(0.5, r));
        if (this.paused || !this.sd) { this._rate = r; if (this.sd) this.sd._rate = r; return; }
        const when = this.ctx.currentTime + this.lead;
        this.p0 = this.positionAt(when); this.t0 = when; this._rate = r;
        this.sd.setRate(r, when);
    }
    // the stretch deck keeps the pitch at every tempo
    get preservesPitch() { return true; }
    set preservesPitch(on) { }
    set mozPreservesPitch(v) { }
    set webkitPreservesPitch(v) { }

    /** `when` (optional): the context time it sounds, at the earliest now + lead. */
    play(when) {
        if (!this.sd || !Number.isFinite(this.dur)) return Promise.reject(new Error('not loaded'));
        if (!this.paused) return Promise.resolve();
        if (this.ended || this.p0 >= this.dur - 1e-3) { this.p0 = 0; this.ended = false; }
        const asked = when;
        when = Math.max(this.ctx.currentTime + this.lead, when || 0);
        if (asked && when > asked) this.p0 += (when - asked) * this._rate;   // a start asked for a time already gone keeps its timing
        this.sd._rate = this._rate;
        this.sd.start(when, this.p0);
        this.t0 = when; this.tStart = when;
        this.paused = false;
        this.emit('playing');
        return Promise.resolve();
    }
    pauseNow() {
        if (this.paused) return;
        const t = this.ctx.currentTime, p = this.currentTime;
        this.paused = true;
        if (this.sd) this.sd.stop(t);
        this.p0 = p; this.t0 = t;
    }
    pause() { this.pauseNow(); this.emit('pause'); }
}

class Deck {
    constructor(ctx, master, name, keyLock = true) {
        this.name = name;
        this.ctx = ctx;
        // the deck's player: sample-exact on the context clock (BufferPlayer), or
        // the browser's media element when asked for (hooks.decks === 'media')
        const kind = Deck.kind || 'stretch';
        const exact = kind !== 'media';
        const el = this.el = kind === 'stretch' ? new StretchPlayer(ctx) : kind === 'buffer' ? new BufferPlayer(ctx) : new Audio();
        if (!exact) el.preload = 'auto';
        // Key lock: a stretched track keeps its pitch. Chrome does that with
        // WSOLA, which moves single drum hits by up to ~25 ms when the two
        // decks run at different rates; keyLock false (vinyl style, pitch
        // follows tempo) keeps hits sample-tight. See dj_engine_test.html.
        el.preservesPitch = keyLock; el.mozPreservesPitch = keyLock; el.webkitPreservesPitch = keyLock;
        const src = this.src = exact ? el.output : ctx.createMediaElementSource(el);
        this.srcGain = ctx.createGain();          // the track itself; down while its loop plays
        this.trim = ctx.createGain();
        this.low = Object.assign(ctx.createBiquadFilter(), { type: 'lowshelf' }); this.low.frequency.value = 200;
        this.mid = Object.assign(ctx.createBiquadFilter(), { type: 'peaking' }); this.mid.frequency.value = 1000; this.mid.Q.value = 0.8;
        this.high = Object.assign(ctx.createBiquadFilter(), { type: 'highshelf' }); this.high.frequency.value = 4000;
        // v10 (sound-dsp research): Web Audio takes a lowpass/highpass Q in dB; -3.01 dB is Butterworth (flat). 0.9 dB
        // put a +1.4..+1.9 dB bump above every cutoff: a boxy 300-500 Hz on the isolated deck, a honk on the exit
        this.hp = Object.assign(ctx.createBiquadFilter(), { type: 'highpass' }); this.hp.Q.value = FILTER_Q_DB;
        this.lp = Object.assign(ctx.createBiquadFilter(), { type: 'lowpass' }); this.lp.Q.value = FILTER_Q_DB;
        this.fader = ctx.createGain();
        this.echoSend = ctx.createGain();
        // echo-out: the first repeat through a plain delay, the next ones round a
        // feedback cycle (echoLoop, shorter by cycleLate: see setEcho)
        this.delay = ctx.createDelay(4);
        this.echoBus = ctx.createGain();
        this.feedback = ctx.createGain();
        this.echoLoop = ctx.createDelay(4);
        this.echoReturn = ctx.createGain(); this.echoReturn.gain.value = 0.8;
        // DJTricks' insert (gate, bass kill, filter dips, flanger, overlay) between the deck's sound and its trim; neutral when idle
        this.insert = root.DJTricks && root.DJTricks.createInsert ? root.DJTricks.createInsert(ctx) : null;
        if (this.insert) { src.connect(this.srcGain).connect(this.insert.input); this.insert.output.connect(this.trim); }
        else src.connect(this.srcGain).connect(this.trim);
        this.eqComp = ctx.createDelay(0.01); this.eqCompTo = 0;   // see EQ_LOW_LEAD
        // STEP0: FX insert points, plain gains (no timing change): fxPre before the fader (colour FX), fxPost after it (beat FX, tails ring on)
        this.fxPre = ctx.createGain(); this.fxPost = ctx.createGain();
        this.trim.connect(this.low).connect(this.mid).connect(this.high).connect(this.hp).connect(this.lp).connect(this.eqComp).connect(this.fxPre).connect(this.fader).connect(this.fxPost).connect(master);
        this.lp.connect(this.echoSend).connect(this.delay).connect(this.echoBus).connect(this.echoReturn).connect(master);
        this.echoBus.connect(this.feedback).connect(this.echoLoop).connect(this.echoBus);
        // A brake or spinback: the FX worklet (attached by startFx) -> a lowpass -> a gain, into the deck's chain
        // next to the track itself, so the deck's knobs and fader shape it too.
        this.fxLp = Object.assign(ctx.createBiquadFilter(), { type: 'lowpass' }); this.fxLp.frequency.value = C.LP_OFF; this.fxLp.Q.value = 0.5;
        this.fxGain = ctx.createGain(); this.fxGain.gain.value = 0;
        this.fxLp.connect(this.fxGain).connect(this.trim);
        this.params = { fader: this.fader.gain, low: this.low.gain, mid: this.mid.gain, high: this.high.gain,
                        hp: this.hp.frequency, lp: this.lp.frequency, echo: this.echoSend.gain };
        this.tracker = new C.PosTracker();
        this.clear();
        el.addEventListener('playing', () => { this.settleUntil = ctx.currentTime + (el.settle != null ? el.settle : SETTLE); this.tracker.reset(ctx.currentTime, el.currentTime, this.rate); this.hist = []; });
        el.addEventListener('seeked', () => { this.rateSince = ctx.currentTime; this.settleUntil = ctx.currentTime + (el.settle != null ? el.settle : SETTLE); this.tracker.reset(ctx.currentTime, el.currentTime, this.rate); this.hist = []; });
    }

    /** The echo-out delay: `sec` a repeat. The first comes through the plain
     * delay, the rest round the cycle, whose delay is shorter by cycleLate. */
    setEcho(sec, t) {
        this.delay.delayTime.setValueAtTime(sec, t);
        this.echoLoop.delayTime.setValueAtTime(cycleSec(this.ctx, sec), t);
    }

    /** The decoded track for the decks view (StretchPlayer: a mono copy at half
     * rate, made only while the view is open (viewAudio); BufferPlayer: its buffer; media: none). */
    get buffer() { return this.el.buffer || this.viewBuf || null; }
    /** The file second heard at context time `t` (exact on the stretch and buffer decks). */
    sourceTimeAt(t) { return this.el.sourceTimeAt && this.started && !this.el.paused ? this.el.sourceTimeAt(t) : this.pos(t); }

    clear() {
        if (this.offReady) { this.offReady(); this.offReady = null; }   // the last track's load must not report into the next one
        if (this.el.release) this.el.release();      // the stretch deck lets go of the last track's audio
        else if (this.el.cancelLoad && this.el.job) { this.el.cancelLoad(); this.el.loadToken++; }   // a buffer deck's load still under way stops
        this.entry = null; this.grid = null; this.started = false; this.ready = null; this.failed = false;
        this.seeks = 0; this.lastBeat = null; this.lastLock = null; this.settleUntil = Infinity; this.rate = 1; this.drift = null;
        this.tricksDone = null;        // the plan's in-track tricks already put on the clock
        this.rateSince = 0;
        this.scratchSrc = null; this.scratchLoading = null;   // the decoded audio around this track's entry, for a scratch
        this.hist = [];            // [ctx time, smoothed position] of the last seconds, to find its beats in the recording
        this.lag = 0; this.lagN = 0; this.lagNext = 0;   // s its beats sound after its clock says (knob changes follow)
        this.stopHead();
        this.headLoad = null; this.headBuffer = null;   // the decoded first seconds (see prepareHead)
        this.viewBuf = null;
    }

    // ── the head: a sample-exact start at the file start ──────────────────
    /** Decode the first seconds of the track (a range of its bytes; the whole
     * file when that does not decode), for an entry too close to the file
     * start to pre-roll the track itself. Best effort: null when it fails. */
    prepareHead(url, seconds) {
        const ctx = this.ctx;
        const decode = buf => new Promise((ok, bad) => { try { ctx.decodeAudioData(buf, ok, bad); } catch (e) { bad(e); } });
        const trim = b => {
            const n = Math.min(b.length, Math.round(seconds * b.sampleRate));
            if (n === b.length) return b;
            const out = ctx.createBuffer(b.numberOfChannels, n, b.sampleRate);
            for (let c = 0; c < b.numberOfChannels; c++) out.copyToChannel(b.getChannelData(c).subarray(0, n), c);
            return out;
        };
        this.headLoad = fetch(url, { cache: 'no-store', headers: { Range: `bytes=0-${HEAD_BYTES - 1}` } })
            .then(r => r.arrayBuffer()).then(decode)
            .catch(() => fetch(url, NO_STORE).then(r => r.arrayBuffer()).then(decode))
            .then(trim, () => null);
        this.headLoad.catch(() => {});
        return this.headLoad;
    }

    stopHead(when) {
        const h = this.head;
        if (!h) return;
        this.head = null;
        const t = Math.max(when || 0, this.ctx.currentTime);
        try { h.node.stop(t + HEAD_FADE + 0.01); } catch (e) { /* not started */ }
        setTimeout(() => { try { h.node.disconnect(); h.gain.disconnect(); } catch (e) { /* gone */ } }, 1000);
        this.srcGain.gain.cancelScheduledValues(t);
        this.srcGain.gain.setValueAtTime(this.srcGain.gain.value, t);
        this.srcGain.gain.linearRampToValueAtTime(1, t + HEAD_FADE);
    }

    setKeyLock(on) {
        this.keyLock = on;
        this.el.preservesPitch = on; this.el.mozPreservesPitch = on; this.el.webkitPreservesPitch = on;
    }

    /** Note where the deck is (once settled), to find its beats in its recording. */
    remember(t) {
        if (!this.started || this.el.paused || t < this.settleUntil) return;
        const h = this.hist, p = this.pos(t);
        if (h.length && (t <= h[h.length - 1][0] || p <= h[h.length - 1][1])) return;
        h.push([t, p]);
        while (h.length > 2 && h[0][0] < t - HEAR_WINDOW - 1) h.shift();
    }

    /** Context time the deck played position `pos` at, from its history; NaN outside it. */
    timeAt(pos) {
        const h = this.hist;
        if (h.length < 2 || pos < h[0][1] || pos > h[h.length - 1][1]) return NaN;
        let i = 1;
        while (h[i][1] < pos) i++;
        const [t0, p0] = h[i - 1], [t1, p1] = h[i];
        return t0 + (pos - p0) * (t1 - t0) / (p1 - p0);
    }

    /** Seconds this deck's beats sound after its clock (0 until measured 3 times). */
    heardLag() { return this.lagN >= 3 ? this.lag : 0; }

    /** How late this deck's beats sound after its clock puts them (the media
     * pipeline, ~3-6 ms on WAV; on MP3s also the other decoder the grid came
     * from, ~60-80 ms in Chrome): its kicks in its recording against its beats,
     * a trimmed mean per measurement, smoothed. Knob changes and effects timed
     * on its clock add it (heardLag), so a cut, a chop or an FX drop lands on
     * the heard beat. One measurement for everything. */
    measureLag(t, sr) {
        const h = this.hist;
        if (!this.ring || !this.grid || h.length < 2 || t < this.lagNext) return;
        // a stretch deck sounds where its timeline says, and an attack grid is where its kicks start:
        // nothing to measure (the kick detector here reads a different point of each kick's rise, -12..+5 ms)
        if (this.el.timeline && this.grid.onAttack) { this.lag = 0; this.lagN = 0; return; }
        this.lagNext = t + LAG_STEP;
        const search = Math.round(HEAR_SEARCH * sr), last = h[h.length - 1][0];
        const f0 = Math.max(this.ring.start, Math.round(Math.max(h[0][0], last - HEAR_WINDOW) * sr) - search);
        const f1 = Math.min(this.ring.end, Math.round(last * sr) + search);
        if (f1 - f0 < 0.8 * sr) return;
        const beats = [];
        for (const b of this.grid.beats) { const tb = this.timeAt(b); if (Number.isFinite(tb)) beats.push(Math.round(tb * sr) - f0); }
        const v = kickStarts(this.ring.read(f0, f1 - f0), beats, search);
        if (!v) return;
        v.sort((x, y) => x - y);
        const med = v[v.length >> 1], near = v.filter(x => Math.abs(x - med) <= 0.01 * sr);
        const x = C.clamp(near.reduce((a, b) => a + b, 0) / near.length / sr, -LAG_MAX, LAG_MAX);
        this.lag = this.lagN ? this.lag + 0.3 * (x - this.lag) : x;
        this.lagN++;
    }

    /** Keep the delay after the EQ on what the low knob's cut moved the kick by (EQ_LOW_LEAD). */
    compensateEq(t) {
        const d = C.clamp(-EQ_LOW_LEAD * this.low.gain.value, 0, EQ_COMP_MAX);
        if (Math.abs(d - this.eqCompTo) < 2e-5) return;
        this.eqCompTo = d;
        this.eqComp.delayTime.cancelScheduledValues(t);
        this.eqComp.delayTime.setTargetAtTime(d, t, EQ_COMP_TAU);
    }

    /** Load a plan entry (track + its grid) without playing it. `prio`: its place in the track
     * loader's queue (0: it must sound now, 1: the next track; see TrackLoader). */
    load(entry, grid, prio = 1) {
        this.clear();
        this.entry = entry; this.grid = grid;
        this.el.prio = prio;
        this.el.playbackRate = 1;
        this.trim.gain.value = C.trimGain(grid.replayGain);
        this.ready = new Promise((resolve, reject) => {
            const ok = () => { off(); resolve(); }, bad = () => { off(); this.failed = true; reject(new Error('stream failed')); };
            const off = () => { this.el.removeEventListener('canplay', ok); this.el.removeEventListener('error', bad); };
            this.el.addEventListener('canplay', ok); this.el.addEventListener('error', bad);
            this.offReady = off;
        });
        this.ready.catch(() => {});
        this.kickOffset = 0; this.kicks = [];
        if ('onDecoded' in this.el) {
            // a stretch deck keeps no copy of the file: what needs all of it happens now
            this.el.onDecoded = buf => {
                if (this.entry !== entry) return;
                this.kickOffset = kickOffset(buf, grid);
                this.kicks = kickBlocks(buf, grid);
                if (this.viewAudio) this.viewBuf = monoHalf(buf);
            };
            // the whole decoded file is needed only by a grid that is not on the kicks (kickOffset, kickBlocks);
            // else the MP3 streams into the worklet and the decks view builds its copy from the pieces
            this.el.needsBuffer = () => !!(grid && grid.beats && grid.beats.length >= KICK_BLOCK && !grid.synthetic && !grid.onAttack && !grid.kickMeasured);
            this.el.onPiece = { open: (n, ch, sr) => { this.monoAcc = this.entry === entry && this.viewAudio ? monoStream(n, sr) : null; },
                                put: chs => { const m = this.monoAcc; if (m) { m.add(chs); if (m.full) { this.viewBuf = m.buf; this.monoAcc = null; } } } };
        } else {
            this.ready.then(() => { if (this.entry === entry) { this.kickOffset = kickOffset(this.el.buffer, grid); this.kicks = kickBlocks(this.el.buffer, grid); } }, () => {});
        }
        // a stretch deck locks its frames to an attack grid's beats: every kick on time at any tempo
        if (this.el.setAnchors) this.el.setAnchors(grid && grid.onAttack ? grid.beats : null);
        this.el.src = this.streamUrl ? this.streamUrl(entry) : `/api/stream/${entry.track_id}`;
        this.el.load();
        return this.ready;
    }

    /** Where this track's kick sounds against its grid at file second `pos`
     * (s, + = after the grid), from the kickBlocks stretch that starts there
     * (`dir` 1: the beats from pos on, an entry) or ends there (-1: the beats
     * up to pos, an exit), within 2 s; else the track's average (kickOffset).
     * 0 on an attack grid. */
    kickAt(pos, dir = 1) {
        let best = null, bd = 2;
        for (const k of this.kicks || []) { const d = Math.abs((dir > 0 ? k.a : k.b) - pos); if (d < bd) { bd = d; best = k; } }
        return best ? best.off : (this.kickOffset || 0);
    }

    /** Smoothed position; before the deck has settled, the raw reading. The
     * exact player is read as it is: its position is computed, not sampled. */
    pos(t) {
        if (this.el.exact && this.started && !this.el.paused) return this.el.positionAt(t);
        // a file that played to its end: where it would be now, so a mix that
        // runs past the end keeps its clock (the grid points after it still come)
        if (this.started && this.el.ended) { const v = this.tracker.at(t); if (Number.isFinite(v) && v >= this.el.currentTime) return v; }
        if (!this.started || this.el.paused || t < this.settleUntil) return this.el.currentTime;
        const p = this.tracker.at(t);
        return Number.isFinite(p) ? p : this.el.currentTime;
    }

    sample(t) { if (this.started && !this.el.paused && t >= this.settleUntil) this.tracker.sample(t, this.el.currentTime); }

    setRate(r, t) {
        r = C.clampRate(r);
        if (Math.abs(r - this.rate) < 1e-5) return;
        this.el.playbackRate = r;
        this.rate = r; this.rateSince = t;
        this.tracker.setRate(t, r);
    }

    /** Put every knob at `values` now, dropping anything still scheduled. */
    setKnobs(values, t) {
        for (const p of C.PARAMS) {
            const ap = this.params[p], v = values[p] != null ? values[p] : C.DEFAULTS[p];
            // from where it is to the new value in STEP_RAMP: a jump in a heard knob clicks
            holdAt(ap, t);
            if (p === 'hp' || p === 'lp') ap.exponentialRampToValueAtTime(Math.max(1, v), t + STEP_RAMP);
            else ap.linearRampToValueAtTime(v, t + STEP_RAMP);
        }
    }

    stop() { this.el.pause(); this.started = false; this.stopHead(); }
}

class DJEngine {
    /** `hooks.emit(type, fields)` sends a learning event; `hooks.onState(state)` repaints the view;
     *  `hooks.loadGrid(entry)` resolves the track's full analysis (or null);
     *  `hooks.streamUrl(entry)` (optional) where a track's audio comes from;
     *  `hooks.keyLock` (default true) keeps pitch when the tempo changes by at least
     *  `hooks.keyLockFrom` (default KEYLOCK_FROM, 2%; 0 = at any stretch). */
    constructor(hooks) {
        this.hooks = hooks;
        this.ctx = null;
        this.mode = 'idle';            // idle | playing | done
        this.paused = false;           // a playing set on hold (space bar, media keys)
        this.queue = []; this.idx = 0; this.played = [];
        this.tw = null; this.inTransition = false; this.pendingQueue = null;
        this.nxtReady = false; this.preloadToken = null;   // next track loaded; guards a preload a re-plan overtook
        this.lastTransition = null; this.lastStateAt = 0;
        this.phaseLog = [];            // [outgoing bar, phase error in s] during mixes, for the view and tests
        this.lastRescue = null;        // the last mix the safety net took over: why, when, how
        this.fxLive = new Set();       // effects on the clock or still ringing out
        this.lastFx = null;            // the last effect armed (or given up), for the view and tests
        this.fxSeq = 0; this.irCache = {};
        this.trickHandles = [];        // DJTricks handles on the clock or sounding (stopped on skip, stop, re-plan)
        this.hookBufs = new Map();     // decoded vocal hooks from the stems pass, by file
        this.audioOffset = null;       // s the incoming deck's kicks are heard after the outgoing deck's (from the recordings)
    }

    /** Must run inside a click handler: browsers only let audio start from one. */
    unlock() {
        if (!this.ctx) {
            const ctx = this.ctx = new (root.AudioContext || root.webkitAudioContext)({ latencyHint: 'playback' });
            if (root.DJFx && root.DJFx.probeCycle) root.DJFx.probeCycle(ctx);   // the delay cycle latency, before the first echo
            this.loader = TrackLoader.for(ctx); this.loader.engine = this;   // every track fetch and decode, one at a time
            this.volume = ctx.createGain(); this.volume.gain.value = 0.9;
            // replay gain pulls tracks down; win it back before the master's dynamics: the
            // limiter (startLimiter, LIMITER_TRIM_DB) once its worklet is in, the old compressor
            // (+4 dB into it) until then and where there is no AudioWorklet
            this.makeup = ctx.createGain(); this.makeup.gain.value = C.dbToGain(4);
            const comp = this.comp = ctx.createDynamicsCompressor();
            comp.threshold.value = -10; comp.knee.value = 6; comp.ratio.value = 4; comp.attack.value = 0.003; comp.release.value = 0.25;
            this.masterOut = ctx.createGain(); this.masterOut.connect(ctx.destination);
            this.volume.connect(this.makeup).connect(comp).connect(this.masterOut);
            // The visualizer listens here: a side branch off the master, read only.
            // It changes nothing in what you hear and nothing in the mixing clock.
            this.analyser = ctx.createAnalyser();
            this.analyser.fftSize = 2048; this.analyser.smoothingTimeConstant = 0.72;
            this.masterOut.connect(this.analyser);
            this.masterReady = this.startLimiter();
            const keyLock = this.hooks.keyLock !== false;
            // decks: 'stretch' (default where dj_stretch.js is loaded), 'buffer', or 'media'
            Deck.kind = this.hooks.decks || (root.DJStretch ? 'stretch' : 'buffer');
            if (Deck.kind === 'stretch' && !root.DJStretch) Deck.kind = 'buffer';
            // A page served over plain http from an address (not localhost) is no
            // secure context: the browser gives it no AudioWorklet, so no stretch
            // deck (key lock), no exact recorder, no turntable effects. Say so
            // plainly; the buffer decks still play sample-exact (pitch follows tempo).
            this.warning = null;
            if (!ctx.audioWorklet || typeof AudioWorkletNode === 'undefined') {
                this.warning = (root.isSecureContext === false ? 'This page is not a secure context (plain http to an address). ' : 'This browser has no AudioWorklet. ')
                    + 'Key lock, loops and turntable effects need it: open the player via https or http://localhost. Playing without them (pitch follows tempo).';
                if (Deck.kind === 'stretch') Deck.kind = 'buffer';
                try { console.warn('DJ engine: ' + this.warning); } catch (e) { /* no console */ }
                if (this.hooks.onWarning) { try { this.hooks.onWarning(this.warning); } catch (e) { /* view */ } }
            }
            this.masterIn = ctx.createGain(); this.masterIn.connect(this.volume);   // STEP0: the master FX point (a plain gain)
            this.decks = [new Deck(ctx, this.masterIn, 'A', keyLock), new Deck(ctx, this.masterIn, 'B', keyLock)];
            if (this.hooks.streamUrl) for (const d of this.decks) d.streamUrl = this.hooks.streamUrl;   // tests feed made-up audio
            for (const d of this.decks) {
                d.viewAudio = !!this.viewAudio;
                d.el.addEventListener('error', () => this.onDeckError(d, d.entry));
                d.el.addEventListener('ended', () => this.onDeckEnded(d));
            }
            this.cur = this.decks[0]; this.nxt = this.decks[1];
            this.startRecorders();
            this.startFx();
            this.plug('unlock');   // STEP0
        }
        if (this.ctx.state !== 'running') this.ctx.resume();
    }

    /** Swap the compressor for the limiter (LIMITER) once its worklet is loaded:
     * before any track plays (start() waits for it). Stays on the compressor
     * where there is no AudioWorklet or the module fails. */
    startLimiter() {
        const ctx = this.ctx;
        if (this.hooks.master === 'compressor' || !ctx.audioWorklet || typeof AudioWorkletNode === 'undefined') return Promise.resolve(false);
        const url = URL.createObjectURL(new Blob([LIMITER_JS], { type: 'text/javascript' }));
        return ctx.audioWorklet.addModule(url).then(() => {
            URL.revokeObjectURL(url);
            const node = new AudioWorkletNode(ctx, 'dj-limiter', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2], processorOptions: LIMITER });
            this.makeup.disconnect();
            this.makeup.gain.value = C.dbToGain(LIMITER_TRIM_DB);
            this.makeup.connect(node).connect(this.masterOut);
            this.limiter = node;
            return true;
        }).catch(() => { URL.revokeObjectURL(url); return false; });
    }

    /** A ring recorder on each deck's raw sound, for loops. Best effort: without
     * one, loop techniques play without their loop. */
    startRecorders() {
        const ctx = this.ctx;
        const sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
        const attach = (d, node) => { d.src.connect(node); node.connect(sink); d.recorder = node; };
        for (const d of this.decks) d.ring = new Ring(ctx.sampleRate);
        const fallback = () => {
            if (!ctx.createScriptProcessor) return;
            for (const d of this.decks) {
                if (d.recorder) continue;
                const sp = ctx.createScriptProcessor(2048, 2, 2);
                sp.onaudioprocess = e => {
                    const b = e.inputBuffer;
                    d.ring.write(Math.round(e.playbackTime * ctx.sampleRate), b.getChannelData(0), b.numberOfChannels > 1 ? b.getChannelData(1) : b.getChannelData(0));
                };
                attach(d, sp);
            }
        };
        if (!ctx.audioWorklet || typeof AudioWorkletNode === 'undefined') return fallback();
        const url = URL.createObjectURL(new Blob([RECORDER_JS], { type: 'text/javascript' }));
        ctx.audioWorklet.addModule(url).then(() => {
            URL.revokeObjectURL(url);
            for (const d of this.decks) {
                const node = new AudioWorkletNode(ctx, 'dj-recorder', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1] });
                node.port.onmessage = e => d.ring.write(e.data.frame, e.data.l, e.data.r);
                attach(d, node);
            }
        }).catch(() => { URL.revokeObjectURL(url); fallback(); });
    }

    /** The FX worklet on each deck's raw sound, for brakes and spinbacks. Best
     * effort: without it those play as a plain cut. */
    startFx() {
        const ctx = this.ctx;
        if (!ctx.audioWorklet || typeof AudioWorkletNode === 'undefined') return;
        const url = URL.createObjectURL(new Blob([fxWorkletSource()], { type: 'text/javascript' }));
        ctx.audioWorklet.addModule(url).then(() => {
            URL.revokeObjectURL(url);
            for (const d of this.decks) {
                const node = new AudioWorkletNode(ctx, 'dj-fx', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [2] });
                d.src.connect(node); node.connect(d.fxLp); d.fxNode = node;
            }
        }).catch(() => URL.revokeObjectURL(url));
    }

    /** The decks view is open (on) or closed: a stretch deck then keeps a
     * mono copy of the next tracks it loads for the waveform (not otherwise:
     * the worklet holds the only full copy). */
    setViewAudio(on) {
        this.viewAudio = !!on;
        if (this.decks) for (const d of this.decks) { d.viewAudio = this.viewAudio; if (!on) d.viewBuf = null; }
    }

    setKeyLock(on) {
        this.hooks.keyLock = on;
        if (this.decks) for (const d of this.decks) d.setKeyLock(this.keyLockFor(d.rate));
    }

    /** Key lock for a deck at `rate`: only when it is on (hooks.keyLock) and
     * the stretch is at least hooks.keyLockFrom (default KEYLOCK_FROM; 0 =
     * always). Chrome's key lock (WSOLA) moves single kicks by +-15-20 ms in a
     * saw over a few beats, which no phase correction can follow; a small
     * stretch is better heard as a small pitch change, like a DJ riding the
     * pitch fader. Decided when a deck starts, never while it is heard. */
    keyLockFor(rate) {
        if (this.hooks.keyLock === false) return false;
        const from = this.hooks.keyLockFrom != null ? this.hooks.keyLockFrom : KEYLOCK_FROM;
        return Math.abs(rate - 1) >= from - 1e-9;
    }

    setVolume(v) { if (this.ctx) this.volume.gain.setTargetAtTime(C.clamp(v, 0, 1), this.ctx.currentTime, 0.05); }

    /** Start a new set from a plan response. */
    async start(plan) {
        this.unlock();
        if (this.masterReady) await this.masterReady;      // the limiter in place before the first sound
        this.stop(true);
        this.plan = plan; this.planId = plan.plan_id;
        this.queue = (plan.tracks || []).slice(); this.idx = 0; this.played = [];
        if (!this.queue.length) throw new Error('The plan has no tracks.');
        this.mode = 'playing';
        this.partialFrom = 0;
        this.plug('start', plan);   // STEP0
        await this.playNow(this.queue[0], null);
        // HOOK(fasttest): tests/fast/offline.js drives the tick on an OfflineAudioContext clock (never set in the player)
        this.ticker = (root.__djFastTicker || makeTicker)(() => this.tick());
    }

    stop(quiet) {
        if (this.ticker) { this.ticker.stop(); this.ticker = null; }
        if (this.mode === 'playing' && !quiet && this.cur.entry) this.emit('track_end', { track_id: this.cur.entry.track_id, position: this.cur.el.currentTime });
        if (this.tw) this.dropLoop(this.tw);
        this.dropAllFx();
        this.stopTricks();
        if (this.ctx) this.plug('stop');   // STEP0
        if (this.decks) for (const d of this.decks) {
            // an <audio> still plays a tenth of a second of buffered sound after pause(): the fader takes it down at once
            const t = this.ctx.currentTime;
            holdAt(d.params.fader, t); d.params.fader.linearRampToValueAtTime(0, t + 0.01);
            d.stop(); d.clear();
        }
        this.tw = null; this.inTransition = false; this.pendingQueue = null; this.nxtReady = false; this.preloadToken = null;
        this.mode = 'idle'; this.paused = false;
        this.state(true);
    }

    /** Hold the set: both decks and the AudioContext clock stop together, so
     *  positions, the mix point and scheduled knob changes all wait. */
    pause() {
        if (this.mode !== 'playing' || this.paused) return false;
        this.paused = true;
        this.plug('pause');   // STEP0
        for (const d of this.decks) if (d.started) d.el.pause();
        this.ctx.suspend();
        this.state(true);
        return true;
    }

    resume() {
        if (this.mode !== 'playing' || !this.paused) return false;
        this.paused = false;
        this.plug('resume');   // STEP0
        this.ctx.resume().then(() => {
            if (this.mode !== 'playing' || this.paused) return;
            for (const d of this.decks) if (d.started) { const entry = d.entry; d.el.play().catch(() => this.onDeckError(d, entry)); }
        });
        this.state(true);
        return true;
    }

    togglePause() { return this.paused ? this.resume() : this.pause(); }

    emit(type, fields) { try { this.hooks.emit(type, fields || {}); } catch (e) { /* learning is best effort */ } }

    async gridFor(entry) {
        let analysis = null;
        try { analysis = await this.hooks.loadGrid(entry); } catch (e) { analysis = null; }
        return C.normalizeGrid(analysis, entry);
    }

    /** Start a track at once on the current deck, at its own tempo, full volume
     * (first track, or recovery when a mix could not happen). `recovery`: no mix
     * into it, so the record plays from its start (C.openingPoint), never from the
     * entry it would have been mixed into (the listener 12-23: "half way a song"). The
     * set's first record starts at the plan's play_from (the planner opens on
     * second 0): as it is when it lies before the first downbeat (a snap there
     * lands before the file start), else on its downbeat. */
    async playNow(entry, grid, recovery) {
        const d = this.cur, t = this.ctx.currentTime;
        if (recovery) entry.play_from = C.openingPoint(entry);
        grid = grid || await this.gridFor(entry);
        if (d.entry !== entry) { d.load(entry, grid, 0); this.plug('load', d, entry, grid); }   // STEP0
        else if (d.el.prio != null) d.el.prio = 0;      // its load (the preloaded next deck, a skip) is wanted now: no pacing
        d.setKnobs(C.DEFAULTS, t);
        try { await d.ready; } catch (e) { return this.dropCurrent(entry); }
        const from = Math.max(0, entry.play_from || 0), db = grid.downbeats || [];
        d.el.currentTime = db.length && from > db[0] + 0.01 ? C.snapToDownbeat(db, from) : from;
        d.setRate(1, this.ctx.currentTime);
        d.started = true;
        d.setKeyLock(this.keyLockFor(d.rate));
        try { await d.el.play(); } catch (e) { return this.dropCurrent(entry); }
        this.trackStarted(d);
        this.preloadNext();
    }

    trackStarted(d) {
        this.played.push(d.entry.track_id);
        this.emit('track_start', { track_id: d.entry.track_id, position: d.el.currentTime });
        this.state(true);
    }

    /** Load the next track's analysis and audio and work out the transition. */
    async preloadNext() {
        const entry = this.queue[this.idx + 1];
        this.tw = null;
        if (!entry) return;
        if (this.plan && this.plan.partial) {           // from the first track's start; the tick asks again
            if (!this.partialFrom) this.partialFrom = this.ctx.currentTime;
            if (this.ctx.currentTime < this.partialFrom + PARTIAL_WAIT) return;
        }
        const token = this.preloadToken = {};
        // hooks.cueFor(entry): a hot cue (file second, e.g. the hook or the drop) the incoming starts from
        if (this.hooks.cueFor && entry.cue_applied == null) {
            let c = null; try { c = this.hooks.cueFor(entry); } catch (e) { c = null; }
            if (Number.isFinite(c) && c >= 0) { entry.play_from = c; entry.cue_applied = c; }
        }
        const grid = await this.gridFor(entry);
        if (token !== this.preloadToken || this.queue[this.idx + 1] !== entry) return;   // a re-plan came in meanwhile
        this.nxt.stop();
        this.nxt.load(entry, grid, 1);
        this.plug('load', this.nxt, entry, grid);   // STEP0
        this.nxt.setKnobs({ fader: 0 }, this.ctx.currentTime);
        this.nxt.ready.then(() => { if (token === this.preloadToken) this.nxtReady = true; }, () => {});
        this.planWindow();
        if (this.tw && this.tw.startIn < HEAD_NEAR && !this.nxt.el.exact) {
            const d = this.nxt;
            d.prepareHead(d.el.src, this.tw.startIn + HEAD_SECONDS)
                .then(b => { if (d.entry === entry) d.headBuffer = b; });
        }
    }

    /** The transition from the current track into the next one. Moves the mix
     * point to the next phrase if the planned one is already too close. */
    planWindow(opts) {
        const cur = this.cur, nxt = this.nxt;
        if (!cur.entry || !nxt.entry) { this.tw = null; return; }
        const o = Object.assign({}, opts);
        const posA = cur.pos(this.ctx.currentTime);
        const minPos = posA + (PREROLL + 0.5) * cur.rate;
        const make = () => C.transitionWindow(cur.entry, cur.grid, nxt.entry, nxt.grid, o);
        let tw = make();
        if (tw.startOut < minPos && !C.isSegueLike(tw.technique)) { o.startOut = C.skipPoint(cur.grid, minPos); tw = make(); }
        const old = this.tw;
        // The incoming deck already runs, muted and locked (pre-roll): when the
        // mix moves N bars, its entry moves N bars too, so it stays where it is
        // and the lock goes on. Re-aiming it back instead can need a position
        // before its file start (a play_from a few seconds in): the seek stops
        // at 0 and the mix starts out of phase. Moved too far (or still short
        // of the file start), its pre-roll starts over.
        if (nxt.started && old && !this.inTransition) {
            const bars = Math.round(C.beatPhase(cur.grid.downbeats, tw.startOut) - C.beatPhase(cur.grid.downbeats, old.startOut));
            if (Math.abs(bars) <= MOVE_ENTRY_BARS) { o.startIn = C.barsFrom(nxt.grid.downbeats, old.startIn, bars); tw = make(); }
            if (Math.abs(bars) > MOVE_ENTRY_BARS || !(tw.targetIn(posA + 0.1 * cur.rate) >= 0)) { nxt.stop(); nxt.settleUntil = Infinity; }
        }
        // The glide into the mix tempo goes on from the rate the deck runs at
        // now when it has begun already, or when the deck is not at the rate
        // the glide would start from (a skip in the middle of an earlier
        // glide): never a jump in tempo.
        const baseNow = cur.drift ? C.driftRate(cur.drift.from, C.beatPhase(cur.grid.downbeats, posA) - cur.drift.bar, cur.drift.bars) : 1;
        if (tw.glideStart <= posA || Math.abs(cur.rate - baseNow) > GLIDE_JOIN) { tw.glideStart = posA; tw.glideFrom = cur.rate; }
        if (old && !this.inTransition) { this.dropLoop(old); this.dropFx(old); }
        if (old && old !== tw) this.stopTricks();           // a re-plan: what the old plan put on the clock goes
        if (old && old.scheduled > 0 && !this.inTransition) {
            // The old window already put knob changes on the clock: drop them, or
            // they still play out at the old mix point.
            const now = this.ctx.currentTime;
            cur.setKnobs(C.initialValues(tw.curves, 'out'), now);
            nxt.setKnobs(C.initialValues(tw.curves, 'in'), now);
        }
        // see audioCorrection; a new window starts from the tracks' own kick offsets against their grids
        tw.audioCorr = old && nxt.started ? old.audioCorr || 0 : 0;
        tw.scheduled = 0;            // grid points whose knob changes are on the clock
        tw.startedEvent = false;
        this.tw = tw;
        if (tw.curves.fx && tw.curves.fx.kind === 'scratch_in') this.prepareScratch(nxt);
        if (tw.curves.fx && tw.curves.fx.kind === 'reverb_wash') tw.convolver = this.makeConvolver(tw.curves.fx.decay);
        if (nxt.started) { nxt.seeks = 0; }   // already running muted: the lock re-aims it
        this.plug('window', tw);   // STEP0
        this.state(true);
    }

    // ── the tick ──────────────────────────────────────────────────────────
    tick() {
        if (this.mode !== 'playing' || !this.ctx || this.paused) return;
        const t = this.ctx.currentTime, cur = this.cur, nxt = this.nxt, tw = this.tw;
        for (const fx of this.fxLive) if (t > fx.end) this.releaseFx(fx);
        cur.sample(t); nxt.sample(t);
        cur.compensateEq(t); nxt.compensateEq(t);
        const posA = cur.pos(t);
        // (a file that played to its end is paused too: a segue or a mix that runs past it goes on)
        if ((cur.el.paused && !(cur.el.ended && tw && (C.isSegueLike(tw.technique) || tw.endedAt != null))) || !cur.started) { this.state(); return; }
        cur.remember(t);
        cur.measureLag(t, this.ctx.sampleRate);
        if (cur.head) this.headSolo(t);
        this.trickTick(t, cur, posA);
        if (DJEngine.plugins.length) this.plug('tick', t, posA);   // STEP0

        // Tempo of the outgoing deck, changed once per beat: drift back to its
        // own tempo after the last mix, then glide into the next mix's tempo.
        const beat = Math.floor(C.beatPhase(cur.grid.beats, posA));
        if (!this.inTransition && beat !== cur.lastBeat && !(cur.head && cur.head.solo)) {
            cur.lastBeat = beat;
            let base = 1;
            if (cur.drift) base = C.driftRate(cur.drift.from, C.beatPhase(cur.grid.downbeats, posA) - cur.drift.bar, cur.drift.bars);
            if (tw) {
                const glideBase = tw.glideFrom != null ? tw.glideFrom : cur.drift ? C.driftRate(cur.drift.from, C.beatPhase(cur.grid.downbeats, tw.glideStart) - cur.drift.bar, cur.drift.bars) : 1;
                base = posA > tw.glideStart ? C.outgoingRate(posA, glideBase, tw.glideStart, tw.glideEnd || tw.startOut, tw.rateOut) : base;
            }
            cur.setRate(base, t);
        }

        if (!tw) {
            if (!this.queue[this.idx + 1]) this.state();
            else if (!this.nxt.entry && !this.preloadToken) this.preloadNext();
            this.state();
            return;
        }

        // the next deck's paced stream (STREAM_PACE) goes full speed once its mix is near: pacing is on the wall
        // clock, so a short lead (tier 1's offline render runs ~6x real time, a re-plan onto a later track, a short
        // outgoing) left a long incoming still streaming at the mix, which the engine then kept pushing back
        if (!this.nxtReady && nxt.el && nxt.el.prio >= 1 && (tw.startOut - posA) / cur.rate <= LOAD_HURRY_S) nxt.el.prio = 0;
        if (C.isSegueLike(tw.technique)) { this.segueTick(t, posA); this.state(); return; }
        if (tw.endedAt != null && !tw.virtual) { if (t >= tw.finishAt) this.finishTransition(t); this.state(); return; }   // the outgoing file ended mid-mix
        const toMix = (tw.startOut - posA) / cur.rate;
        if (!nxt.started && toMix <= PREROLL) {
            if (nxt.failed) return this.onDeckError(nxt, nxt.entry);
            if (!this.nxtReady) {
                // Not loaded yet: push the mix to a later phrase rather than mix in late.
                this.planWindow();
                return;
            }
            this.startHead(t, posA);
            this.startIncoming(t, posA);
        }
        if (nxt.head) this.headLock(t, posA);
        if (nxt.started) {
            if (nxt.head) this.headCorrection(t); else this.audioCorrection(t, posA);
            this.lock(t, posA);
        }
        this.schedule(t, posA);
        // v8 exits: armed without waiting for the incoming deck to run: an echo throw, a spinback or a scratch-in
        // (its sample decoded from the file, prepareScratch) onto a record dropped from its first beat started
        // after the effect should have and played as a bare cut ('too late')
        if (tw.curves.fx && (nxt.started || this.nxtReady) && !tw.rescue) this.armFx(t, posA);
        if (tw.loop && !tw.loop.state && !this.inTransition && posA >= tw.loop.regionEnd + 0.2 * cur.rate) this.armLoop(t, posA);

        if (!tw.startedEvent && posA >= tw.startOut - 0.01) {
            tw.startedEvent = true; this.inTransition = true;
            cur.setRate(tw.rateOut, t);
            this.emit('transition_start', { track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id, technique: tw.technique, bars: tw.bars, position: posA });
            this.played.push(nxt.entry.track_id);
            this.emit('track_start', { track_id: nxt.entry.track_id, position: nxt.pos(t) });
        }
        // the mix ends on its last beat as heard (knob changes follow the deck's lag too)
        const heardEnd = tw.endOut - 0.005 + cur.heardLag() * cur.rate;
        if (this.inTransition && (tw.rescue ? t >= tw.rescue.cutAt + 0.02 : posA >= heardEnd)) this.finishTransition(t);
        this.state();
    }

    /** Start the incoming deck muted, a few seconds early, where the phase map
     * says it must be; the lock pulls it the rest of the way. */
    startIncoming(t, posA) {
        const nxt = this.nxt, tw = this.tw;
        const lead = nxt.el.lead != null ? nxt.el.lead : 0.06;   // a media element's play() takes a moment to sound; the stretch deck sounds after its lead; BufferPlayer now
        // the lock starts from the tracks' own kick offsets against their grids (measured at load)
        if (!tw.kickInit && !tw.audioCorr && !this.gridsTrusted()) {
            tw.kickInit = true;
            // where the mix happens, not the tracks' averages (a cut lines up only that spot)
            tw.audioCorr = C.clamp(nxt.kickAt(tw.startIn, 1) - this.cur.kickAt(tw.startOut, -1) * (tw.rateOut > 0 && tw.rateIn > 0 ? tw.rateIn / tw.rateOut : 1), -AUDIO_MAX, AUDIO_MAX);
        }
        const target = tw.targetIn(posA + lead * this.cur.rate) + (tw.audioCorr || 0);
        if (target < 0) return;                              // its start is still in the future: wait
        nxt.setKnobs(C.initialValues(tw.curves, 'in'), t);
        nxt.setRate(this.lockBase(posA), t);
        nxt.setKeyLock(this.keyLockFor(tw.baseIn(posA)));   // muted still: the one moment it may change
        nxt.setEcho(tw.curves.echoDelay, t);
        this.cur.setEcho(tw.curves.echoDelay, t);
        this.cur.feedback.gain.setValueAtTime(tw.curves.echoFeedback, t);
        nxt.feedback.gain.setValueAtTime(0, t);
        nxt.el.currentTime = target;
        nxt.started = true; nxt.seeks = 0; nxt.lastBeat = null; nxt.lastLock = null;
        const entry = nxt.entry;
        nxt.el.play().catch(() => this.onDeckError(nxt, entry));
        this.plug('incoming', t, nxt, tw);   // STEP0: still muted
    }

    /** Where the head must be at context time `t`: the incoming position the
     * phase map gives for the outgoing deck's beat as it sounds (its clock
     * minus its measured lag), moved by the incoming track's own offset
     * between its grid and its kicks (measured on the head), so its kicks
     * land on the outgoing deck's kicks. */
    headTarget(t, posA) {
        const cur = this.cur, h = this.nxt.head;
        return this.tw.targetIn(posA - cur.heardLag() * cur.rate) + h.gridOffset;
    }

    /** An entry near the file start: no pre-roll is possible, the track's
     * first beat is the mix downbeat. Play its decoded head from an
     * AudioBufferSource started at the exact context time instead (its
     * position is then known to the sample), with the track itself running
     * muted underneath to lock on it; headCorrection lines the track up with
     * the head, and handOver crosses to it. */
    startHead(t, posA) {
        const nxt = this.nxt, tw = this.tw, ctx = this.ctx;
        const buf = nxt.headBuffer;
        if (nxt.head || !buf || tw.startIn >= HEAD_NEAR || nxt.el.exact) return;   // the exact player starts sample-exact itself
        const sr = buf.sampleRate, rate = tw.baseIn(posA);
        if (this.keyLockFor(rate)) return;               // the head changes pitch with its rate: a key-locked track would jump at the hand-over
        // the incoming track's own grid-to-kick offset, from the head's sound (once per buffer)
        if (nxt.headGridFor !== buf) {
            nxt.headGridFor = buf;
            const beats = nxt.grid.beats.filter(b => b > 0.15 && b < buf.duration - 0.15).map(b => Math.round(b * sr));
            const v = kickStarts({ l: buf.getChannelData(0), r: buf.numberOfChannels > 1 ? buf.getChannelData(1) : buf.getChannelData(0) }, beats, Math.round(HEAR_SEARCH * sr));
            let gridOffset = 0;
            if (v && !nxt.grid.onAttack && !nxt.grid.kickMeasured) { v.sort((x, y) => x - y); const med = v[v.length >> 1], near = v.filter(x => Math.abs(x - med) <= 0.01 * sr); gridOffset = C.clamp(near.reduce((a, b) => a + b, 0) / near.length / sr, -0.06, 0.06); }
            nxt.headGridOffset = gridOffset;
        }
        const gridOffset = nxt.headGridOffset;
        const lead = 0.08;
        let when = t + lead, offset = 0;
        nxt.head = { gridOffset };                     // headTarget reads it
        const tgt = this.headTarget(t, posA + lead * this.cur.rate);
        // the outgoing deck may still be gliding: start the head close to its time, not seconds ahead on a guessed rate
        if (tgt < 0 && -tgt / rate > HEAD_WAIT) { nxt.head = null; return; }
        if (tgt < 0) when += -tgt / rate; else offset = tgt;
        if (offset >= buf.duration - 1) { nxt.head = null; return; }
        const node = ctx.createBufferSource(), gain = ctx.createGain();
        node.buffer = buf; node.playbackRate.value = rate;
        node.connect(gain).connect(nxt.trim);
        node.start(when, offset);
        // the track runs muted until the hand-over (the recorder still hears it: it is before srcGain)
        cancelSet(nxt.srcGain.gain, t, 0);
        Object.assign(nxt.head, { node, gain, buffer: buf, start: when, log: [[when, offset, rate]], state: 'on', lastLock: null });
        this.headInfo = { gridOffset, target: tgt, when: when - t, offset, rate, lag: this.cur.lag, lagN: this.cur.lagN, errs: [] };
    }

    /** The head's position at context time `t` (exact: it moves only at the rates set). */
    headPos(t, d = this.nxt) {
        const log = d.head.log;
        let i = log.length - 1;
        while (i > 0 && log[i][0] > t) i--;
        const [t0, p0, r] = log[i];
        return t < log[0][0] ? NaN : p0 + r * (t - t0);
    }

    /** The context time the head played (plays) track position `pos`. */
    headTimeOf(pos, d = this.nxt) {
        const log = d.head.log;
        let i = log.length - 1;
        while (i > 0 && log[i][1] > pos) i--;
        const [t0, p0, r] = log[i];
        return t0 + (pos - p0) / r;
    }

    /** Set the head's rate from `at` on (logged: its position stays exact). */
    headRate(d, r, at) {
        const h = d.head, last = h.log[h.log.length - 1];
        if (Math.abs(r - last[2]) < 1e-6) return;
        const pos = this.headPos(at, d);
        h.node.playbackRate.setValueAtTime(r, at);
        h.log.push([at, pos, r]);
        if (h.log.length > 400) h.log.splice(1, 1);
    }

    /** Keep the head on its target with the lock's small rate nudges. */
    headLock(t, posA) {
        const h = this.nxt.head, tw = this.tw;
        if (!h || h.state !== 'on' || t < h.start) return;
        if (h.lastLock != null && t - h.lastLock < C.LOCK_STEP - 1e-3) return;
        h.lastLock = t;
        const at = t + 0.03, pos = this.headPos(at), err = pos - this.headTarget(at, posA + 0.03 * this.cur.rate);
        const last = h.log[h.log.length - 1], beatWall = C.beatLength(this.nxt.grid.beats, pos) / Math.max(0.5, last[2]);
        if (this.headInfo && this.headInfo.errs.length < 12) this.headInfo.errs.push(err);
        this.headRate(this.nxt, C.lockRate(last[2], this.lockBase(posA), err, beatWall), at);
        if (pos > h.buffer.duration - 0.5) this.handOver(t);        // the head runs out: hand over now
    }

    /** The head's sound over ring frames f0..f0+len, as it went out. */
    headSound(f0, len, d = this.nxt) {
        const h = d.head, b = h.buffer, sr = this.ctx.sampleRate, bs = b.sampleRate;
        const L = b.getChannelData(0), R = b.numberOfChannels > 1 ? b.getChannelData(1) : L;
        const l = new Float32Array(len), r = new Float32Array(len);
        for (let k = 0; k < len; k++) {
            const p = this.headPos((f0 + k) / sr, d) * bs;
            if (!(p >= 0) || p >= b.length - 1) continue;
            const i = Math.floor(p), f = p - i;
            l[k] = L[i] + f * (L[i + 1] - L[i]); r[k] = R[i] + f * (R[i + 1] - R[i]);
        }
        return { l, r };
    }

    /** How much later (s) the muted track sounds than the head over the
     * context stretch from..t. Null when the stretch is too short, nothing
     * correlates, or the track's lock still moved it there (`errLog`, [time,
     * s]: a moving deck smears the offset). */
    headVsTrack(d, from, t, errLog) {
        from = Math.max(from, steadySince(errLog, t));
        const h = d.head, sr = this.ctx.sampleRate, search = Math.round(HEAR_SEARCH * sr);
        const f0 = Math.max(d.ring.start, Math.round(from * sr) - search), f1 = Math.min(d.ring.end, Math.round(t * sr));
        if (f1 - f0 < 0.8 * sr) return null;
        const beats = [];
        for (const b of d.grid.beats) {
            const fb = Math.round(this.headTimeOf(b, d) * sr) - f0;   // the head's beats, as frames
            if (fb > 0 && fb < f1 - f0) beats.push(fb);
        }
        const m = heardOffset(this.headSound(f0, f1 - f0, d), d.ring.read(f0, f1 - f0), beats, search, sr);
        if (!m) return null;
        return steadyErr(errLog, (f0 + search) / sr, f1 / sr) == null ? null : m.shift / sr;
    }

    /** While the head plays in the mix, line the muted track up with it (the
     * offset goes into the lock target); once they agree within HEAD_AGREE,
     * the hand-over. A mix that ends first carries the head on (headSolo). */
    headCorrection(t) {
        const tw = this.tw, nxt = this.nxt, h = nxt.head;
        if (tw.audioCorr == null) tw.audioCorr = 0;
        if (!h || h.state !== 'on' || t < nxt.settleUntil || t < (tw.hearNext || 0) || !nxt.ring) return;
        tw.hearNext = t + HEAR_STEP;
        const from = Math.max(nxt.settleUntil, h.start, t - HEAR_WINDOW, tw.audioStepAt != null ? tw.audioStepAt + HEAR_SETTLE : -Infinity);
        const off = this.headVsTrack(nxt, from, t, tw.errLog);
        if (off == null) return;
        this.headOffset = off;
        if (Math.abs(off) < HEAD_AGREE) return this.handOver(t);
        tw.audioCorr = C.clamp(tw.audioCorr + AUDIO_GAIN * off * nxt.rate, -0.1, 0.1);
        tw.audioStepAt = t;
    }

    /** The mix ended with the head still on (a short mix): the head plays on
     * at the mix tempo and the track, still muted, locks on the head itself
     * until they agree (headSolo); the drift back waits for the hand-over. */
    startSolo(t, d, rate) {
        const h = d.head;
        this.headRate(d, rate, t + 0.03);
        h.solo = { rate, corr: d.pos(t + 0.03) - this.headPos(t + 0.03, d), from: t, next: t + HEAR_STEP, lockAt: null, stepAt: null, errLog: [] };
    }

    headSolo(t) {
        const d = this.cur, h = d.head;
        if (!h || h.state !== 'on' || !h.solo) return;
        const S = h.solo, at = t + 0.03, hp = this.headPos(at, d);
        if (hp > h.buffer.duration - 0.5 || t - S.from > SOLO_MAX) return this.handOver(t, d);
        if (S.lockAt == null || t - S.lockAt >= C.LOCK_STEP - 1e-3) {
            S.lockAt = t;
            const err = d.pos(at) - (hp + S.corr), beatWall = C.beatLength(d.grid.beats, hp) / S.rate;
            S.errLog.push([t, err]);
            while (S.errLog.length && S.errLog[0][0] < t - 2 * HEAR_WINDOW) S.errLog.shift();
            d.setRate(C.lockRate(d.rate, S.rate, err, beatWall), t);
        }
        if (t < S.next || !d.ring) return;
        S.next = t + HEAR_STEP;
        const off = this.headVsTrack(d, Math.max(S.from, t - HEAR_WINDOW, S.stepAt != null ? S.stepAt + HEAR_SETTLE : -Infinity), t, S.errLog);
        if (off == null) return;
        this.headOffset = off;
        if (Math.abs(off) < HEAD_AGREE) return this.handOver(t, d);
        S.corr += AUDIO_GAIN * off * d.rate;
        S.stepAt = t;
    }

    /** Cross from the head to the track (it is lined up with it by now). */
    handOver(t, d = this.nxt) {
        const h = d.head;
        if (!h || h.state !== 'on') return;
        h.state = 'done';
        const at = t + 0.03;
        h.gain.gain.setValueAtTime(1, at); h.gain.gain.linearRampToValueAtTime(0, at + HEAD_FADE);
        d.stopHead(at);                                  // the track's own sound comes up over the same fade
        this.handedOver = { at, offset: this.headOffset, solo: !!h.solo };
        if (h.solo && d.drift) {
            // the drift back to the track's own tempo starts now, from the tempo it held under the head
            d.setRate(h.solo.rate, t);
            d.drift = { from: h.solo.rate, bar: C.beatPhase(d.grid.downbeats, d.pos(t)), bars: d.drift.bars };
            d.lastBeat = null;
        }
    }

    /** A deck's sound over ring frames f0..f0+len as it went out: the ring,
     * or under a running loop the recorded bars the loop plays there (the
     * track itself is silent under it). Null when that is no longer recorded. */
    deckSound(d, f0, len) {
        const lp = this.tw && this.tw.loop, ring = d.ring;
        if (!(lp && lp.state === 'on' && lp.deck === d) || f0 + len <= lp.startF) return ring.has(f0, f0 + len) ? ring.read(f0, len) : null;
        if (!ring.has(lp.ring0, lp.ring0 + lp.n) || (f0 < lp.startF && !ring.has(f0, lp.startF))) return null;
        const l = new Float32Array(len), r = new Float32Array(len);
        for (let k = 0; k < len;) {
            const F = f0 + k;
            let m, src;
            if (F < lp.startF) { m = Math.min(len - k, lp.startF - F); src = ring.read(F, m); }
            else { const i = (F - lp.startF + lp.off0F) % lp.n; m = Math.min(len - k, lp.n - i); src = ring.read(lp.ring0 + i, m); }
            l.set(src.l, k); r.set(src.r, k); k += m;
        }
        return { l, r };
    }

    /** Both decks sound exactly where their clocks say (stretch decks: the
     * position is read back from the worklet's timeline) and both grids sit
     * on their hits' attacks (analysis v4+): the
     * beats the engine believes are the beats you hear, so the lock aims the
     * grids at each other and nothing else. The heard correction below
     * correlates the two kicks' whole energy envelopes, and two different
     * kicks peak at different points of their rise: on attack grids it moved
     * the incoming deck 2-7 ms off the outgoing one (lagscope, deck channels,
     * 2026-12-21). It stays for media decks, whose sound sits a pipeline
     * delay off their clock, and for buffer decks: they start and change rate
     * at the main thread's idea of the context time, which runs a few ms
     * behind the audio thread, so their sound can sit ms off their clock. */
    gridsTrusted() {
        const a = this.cur, b = this.nxt;
        return !!(a.el && b.el && a.el.timeline && b.el.timeline && a.grid && b.grid && a.grid.onAttack && b.grid.onAttack);
    }

    /** The beats as heard, for every beat-matched mix. A deck's sound can sit
     * off what its currentTime says (key lock: 10-20 ms; analysis grids that
     * put the beat a little before or after the kick: up to ~35 ms each), so
     * the decks' kicks are apart while the phase error says 0. Both decks are
     * recorded before their faders (a silent incoming deck too), on the
     * context clock: over the same stretch, the incoming kicks are compared
     * with the outgoing ones at the outgoing deck's beats (heardOffset), only
     * over stretches the lock held the deck still. A clear offset (over AUDIO_DEAD)
     * moves the lock target by AUDIO_GAIN of it (tw.audioCorr, incoming track
     * seconds, within AUDIO_MAX); the next measurement only listens from
     * HEAR_SETTLE after that step, when the lock has moved the deck, so it
     * reads what is left: a closed loop, the stretch's own quirks included.
     * While the incoming deck can be heard a step is at most AUDIO_STEP_MAX
     * and the lock glides it (never a jump). Pre-roll and the first
     * AUDIO_BARS of the mix; then it holds. The search stays within
     * HEAR_ALIAS of a 16th (a hat pattern a 16th off correlates like the
     * kick: on 1369->1769 it read a steady 105-118 ms, the muted step went
     * in whole and the mix ran 60-76 ms apart), and a step over
     * AUDIO_STEP_MAX needs two readings in a row that agree within HEAR_AGREE. */
    audioCorrection(t, posA) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt, sr = this.ctx.sampleRate;
        if (tw.audioCorr == null) tw.audioCorr = 0;
        if (!tw.errLog) tw.errLog = [];
        if (this.gridsTrusted()) { tw.audioCorr = 0; return; }
        if (tw.barAt(posA) >= AUDIO_BARS || t < (tw.hearNext || 0) || t < nxt.settleUntil) return;
        const h = cur.hist;
        if (!cur.ring || !nxt.ring || h.length < 2) return;
        tw.hearNext = t + HEAR_STEP;
        const search = Math.round(HEAR_SEARCH * sr), last = h[h.length - 1][0];
        // only the stretch since the lock last moved the deck (it settles within the pre-roll; a window over its move would be refused)
        const from = Math.max(h[0][0], nxt.settleUntil, last - HEAR_WINDOW, tw.audioStepAt != null ? tw.audioStepAt + HEAR_SETTLE : -Infinity, steadySince(tw.errLog, last));
        const f0 = Math.max(cur.ring.start, nxt.ring.start, Math.round(from * sr) - search);
        const f1 = Math.min(cur.ring.end, nxt.ring.end, Math.round(last * sr) + search);
        if (f1 - f0 < 0.8 * sr) return;
        const beats = [];
        for (const b of cur.grid.beats) { const tb = cur.timeAt(b); if (Number.isFinite(tb)) beats.push(Math.round(tb * sr) - f0); }
        const a = this.deckSound(cur, f0, f1 - f0);
        // within less than half a 16th: a hat pattern one 16th off correlates as well as the kick itself
        const sixteenth = C.beatLength(cur.grid.beats, posA) / cur.rate / 4;
        const shift = Math.min(search, Math.round(HEAR_ALIAS * sixteenth * sr));
        const m = a && heardOffset(a, nxt.ring.read(f0, f1 - f0), beats, shift, sr);
        if (!m) return;
        // the lock must have held the deck still over that stretch (a moving deck smears the offset); its
        // standing error (inside its dead band) is part of what is heard, so the heard offset is corrected whole
        if (steadyErr(tw.errLog, (f0 + search) / sr, (f1 - search) / sr) == null) return;
        const off = m.shift / sr;
        this.audioOffset = off;
        // a big step only on a reading the one before agrees with (that one less the steps taken since):
        // a single reading can lock on the wrong hit, and a wrong step while muted went in whole
        const prev = tw.hearPrev;
        tw.hearPrev = { off, corr: tw.audioCorr };
        // [t, reading, what the reading before predicts]: for a test page that sets engine.hearLog = []
        if (this.hearLog) this.hearLog.push([t, off, prev ? prev.off - (tw.audioCorr - prev.corr) / nxt.rate : null]);
        const agreed = !!prev && Math.abs(off - (prev.off - (tw.audioCorr - prev.corr) / nxt.rate)) <= HEAR_AGREE;
        if (Math.abs(off) < AUDIO_DEAD) return;
        const silentFor = (tw.startOut - posA) / cur.rate + tw.firstAudibleBar * tw.durationWall / tw.bars;
        let step = AUDIO_GAIN * off * nxt.rate;
        // a big step (while muted) only on an agreed reading; else at most a small one, which the next readings undo if wrong
        if (silentFor <= 0.5 || !agreed) step = C.clamp(step, -AUDIO_STEP_MAX, AUDIO_STEP_MAX);
        tw.audioCorr = C.clamp(tw.audioCorr + step, -AUDIO_MAX * nxt.rate, AUDIO_MAX * nxt.rate);
        tw.audioStepAt = t;
    }

    /** The incoming deck's rate that keeps it with the outgoing deck as that
     * deck runs now: the window's ratio of the two local tempos at the
     * outgoing deck's actual rate. The window assumes the mix rate; while the
     * outgoing deck still glides into it (the pre-roll) the lock would
     * otherwise carry a standing error of about its horizon times the rate
     * gap (1 s x 0.2% = 2 ms), still decaying a bar into the mix. */
    lockBase(posA) {
        const tw = this.tw, r = this.cur.rate;
        return tw.baseIn(posA) * (tw.rateOut > 0 && r > 0 ? r / tw.rateOut : 1);
    }

    /** Keep the incoming deck on the outgoing deck's beats. Error = how far it
     * is from where the phase map says it should be. While it is still silent
     * a big error is fixed by a seek; once it can be heard, only by a rate
     * nudge of at most 3%, re-decided every LOCK_STEP and moved smoothly. */
    lock(t, posA) {
        const nxt = this.nxt, tw = this.tw;
        if (t < nxt.settleUntil || nxt.el.paused) return;
        if (tw.rescue) return this.rescueLock(t);
        const posB = nxt.pos(t);
        const err = posB - tw.targetIn(posA) - tw.audioCorr;
        // reported as you hear it: how much later (wall s) the incoming deck's beat sounds than the outgoing
        // deck's (+ = late), the number lagscope's deck channels measure; on trusted grids audioCorr is 0, so
        // this is the believed grids against each other
        this.lastPhaseError = -err / Math.max(0.5, nxt.rate);
        if (tw.errLog) { tw.errLog.push([t, err]); if (tw.errLog.length > 200) tw.errLog.shift(); }
        if (this.inTransition) {
            this.phaseLog.push([tw.barAt(posA), this.lastPhaseError]); if (this.phaseLog.length > 2000) this.phaseLog.shift();
            if (this.wrecked(t, posA, posB, err)) return this.rescue(t, posA);
        }
        const silentFor = (tw.startOut - posA) / this.cur.rate + tw.firstAudibleBar * tw.durationWall / tw.bars;
        // a seek only where nobody hears it: before the fader opens, or under the head (the track is muted there)
        const muted = nxt.params.fader.value < 1e-3 || (nxt.head && nxt.head.state === 'on');
        if (Math.abs(err) > SEEK_ERR && (silentFor > 1.0 || (nxt.head && nxt.head.state === 'on')) && muted && nxt.seeks < 3) {
            nxt.seeks++;
            nxt.el.currentTime = tw.targetIn(posA + (nxt.el.lead != null ? nxt.el.lead : 0.05) * this.cur.rate) + tw.audioCorr;
            return;
        }
        // Decided on a time step, not per beat of the incoming grid: a hole in
        // that grid would otherwise freeze the rate until the next beat.
        if (nxt.lastLock == null || t - nxt.lastLock >= C.LOCK_STEP - 1e-3) {
            nxt.lastLock = t;
            const beatWall = C.beatLength(nxt.grid.beats, posB) / Math.max(0.5, nxt.rate);
            // stretch decks: positions read back without noise, so the lock holds the beat within a fraction of a ms
            const dead = nxt.el.timeline && this.cur.el.timeline ? C.LOCK_DEAD_EXACT : undefined;
            nxt.setRate(C.lockRate(nxt.rate, this.lockBase(posA), err, beatWall, dead), t);
        }
    }

    /** The safety net's watch over a running mix. A grid the cleaning could
     * not save shows as a phase error the lock does not bring down, or as a
     * rate the lock would need beyond the stretch limit. Either way the beat
     * match is lost: true once the error stayed above RESCUE_ERR for more
     * than a bar after the first (pull-in) bar, or the needed rate was out
     * of reach for more than a beat (a whole bar while still in the pull-in
     * bar). A cut has nothing to match. */
    wrecked(t, posA, posB, err) {
        const tw = this.tw, nxt = this.nxt;
        if (tw.technique === 'cut' || C.isFx(tw.technique)) return false;   // nothing is heard of both at once
        const barWall = tw.durationWall / tw.bars;
        const beatWall = C.beatLength(nxt.grid.beats, posB) / Math.max(0.5, nxt.rate);
        const needed = this.lockBase(posA) - err / (2 * beatWall);
        const outOfReach = !(Math.abs(needed - 1) <= C.MAX_RATE_DEV);
        tw.reachLostAt = outOfReach ? (tw.reachLostAt != null ? tw.reachLostAt : t) : null;
        const lost = tw.barAt(posA) >= 1 && Math.abs(err) > RESCUE_ERR;
        tw.lostAt = lost ? (tw.lostAt != null ? tw.lostAt : t) : null;
        // during the first (pull-in) bar the lock is still closing the entry error, which can briefly ask for a
        // rate out of reach: there it has to last a whole bar, afterwards one beat is enough
        const reachWindow = tw.barAt(posA) >= 1 ? barWall / C.BEATS_PER_BAR : barWall;
        if (tw.reachLostAt != null && t - tw.reachLostAt > reachWindow) { tw.rescueWhy = 'rate'; return true; }
        if (tw.lostAt != null && t - tw.lostAt > barWall) { tw.rescueWhy = 'phase'; return true; }
        return false;
    }

    /** Give up the beat match without a gap or a jump in level. The louder
     * deck stays: while the outgoing one still carries the mix, the incoming
     * one fades out within RESCUE_FADE, the outgoing deck comes back to full,
     * echoes out on its next downbeat (at least RESCUE_LEAD away), and on
     * that same instant the incoming track drops in at full level on one of
     * its own downbeats (re-aimed while it is silent). When the incoming deck
     * already carries it, the outgoing one fades out under an echo and the
     * mix ends there. Either way: an 'error' event "mix rescued" (the learner
     * stores it, never scores it), and the set goes on. */
    rescue(t, posA) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt;
        nxt.stopHead(t);                                  // the rescue re-aims the track itself
        const keepOut = cur.params.fader.value >= nxt.params.fader.value;
        const fadeEnd = t + RESCUE_FADE;
        const hold = ap => holdAt(ap, t);
        const glide = (deck, p, v, at) => {
            const ap = deck.params[p];
            if (p === 'hp' || p === 'lp') ap.exponentialRampToValueAtTime(Math.max(1, v), at); else ap.linearRampToValueAtTime(v, at);
        };
        for (const d of [cur, nxt]) for (const p of C.PARAMS) hold(d.params[p]);
        tw.scheduled = tw.points.length;               // the planned knob changes are off
        let cutAt;
        if (keepOut) {
            for (const p of C.PARAMS) if (p !== 'echo') glide(cur, p, C.DEFAULTS[p], fadeEnd);
            glide(nxt, 'fader', 0, fadeEnd);
            // the outgoing deck's clock says where its next downbeat is
            const minPos = posA + RESCUE_LEAD * cur.rate;
            const cutPos = C.posAtPhase(cur.grid.downbeats, Math.ceil(C.beatPhase(cur.grid.downbeats, minPos) - 1e-6));
            cutAt = t + (cutPos - posA) / cur.rate;
            glide(cur, 'echo', 0, Math.max(fadeEnd, cutAt - 2 * tw.curves.echoDelay));
            glide(cur, 'echo', 0.9, cutAt);
            cur.params.echo.setValueAtTime(0, cutAt);
            glide(cur, 'fader', 1, cutAt);
            cur.params.fader.setValueAtTime(0, cutAt);
            // the incoming deck, silent from fadeEnd: its knobs home, its fader up on the cut
            for (const p of C.PARAMS) if (p !== 'fader') nxt.params[p].setValueAtTime(C.DEFAULTS[p], fadeEnd + 0.01);
            nxt.params.fader.setValueAtTime(1, cutAt);
            // where it must be on the cut: its first own downbeat it can reach in time
            const rate = tw.rateIn, posB = nxt.pos(t);           // the honest tempo ratio, not what the lock pulled it to
            const reach = posB + rate * (cutAt - t);
            const downIn = C.posAtPhase(nxt.grid.downbeats, Math.ceil(C.beatPhase(nxt.grid.downbeats, reach) - 1e-6));
            tw.rescue = { keepOut, cutAt, fadeEnd, rate, downIn };
            nxt.seeks = 0; nxt.lastLock = null;
        } else {
            for (const p of C.PARAMS) if (p !== 'echo') glide(nxt, p, C.DEFAULTS[p], fadeEnd);
            glide(cur, 'echo', 0.9, fadeEnd);
            glide(cur, 'fader', 0, fadeEnd);
            cur.params.echo.setValueAtTime(0, fadeEnd);
            cutAt = fadeEnd;
            tw.rescue = { keepOut, cutAt, fadeEnd, rate: tw.rateIn };
        }
        nxt.setRate(tw.rescue.rate, t);
        this.lastRescue = { why: tw.rescueWhy, at: t, cutAt, keepOut, bar: tw.barAt(posA), error: this.lastPhaseError,
                            track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id };
        this.emit('error', { track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id, technique: tw.technique,
                             bars: tw.bars, value: 'mix rescued', position: posA });
        this.state(true);
    }

    /** After a rescue that keeps the outgoing deck: steer the silent incoming
     * deck so it reaches its chosen downbeat exactly on the cut (seeks while
     * there is time, then small nudges), at a steady rate. */
    rescueLock(t) {
        const nxt = this.nxt, r = this.tw.rescue;
        if (!r.keepOut || t < r.fadeEnd || t >= r.cutAt) return;
        const err = nxt.pos(t) - (r.downIn - r.rate * (r.cutAt - t));
        if (Math.abs(err) > SEEK_ERR && r.cutAt - t > 0.6 && nxt.seeks < 3) {
            nxt.seeks++;
            nxt.el.currentTime = r.downIn - r.rate * (r.cutAt - t - (nxt.el.lead != null ? nxt.el.lead : 0.05));
            return;
        }
        if (nxt.lastLock == null || t - nxt.lastLock >= C.LOCK_STEP - 1e-3) {
            nxt.lastLock = t;
            const beatWall = C.beatLength(nxt.grid.beats, nxt.pos(t)) / Math.max(0.5, nxt.rate);
            nxt.setRate(C.lockRate(nxt.rate, r.rate, err, beatWall), t);
        }
    }

    /** Put the knob changes of every grid point within LOOKAHEAD on the
     * AudioContext clock. A point's time comes from the outgoing deck's clock,
     * so every change lands on that deck's beat (steps on its downbeats). */
    schedule(t, posA) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt;
        // v8 exits: an FX technique whose incoming enters near its file start (a hip hop record dropped from its
        // first beat) cannot pre-roll: the deck starts only when its position reaches 0, up to `bars` bars into
        // the mix. The outgoing's knobs (a scratch-in's bass step-out) still move on their beats meanwhile; the
        // incoming's stay where startIncoming puts them (silent, constant up to the drop) and wait for its start.
        const early = !nxt.started && C.isFx(tw.technique) && this.nxtReady;
        if (!nxt.started && !early) return;
        const decks = { out: cur, in: nxt };
        while (tw.scheduled < tw.points.length) {
            const p = tw.points[tw.scheduled];
            if (early && p.bar >= tw.bars - 1e-6) break;    // the drop: the incoming deck's own step, once it runs
            const at = t + (p.pos - posA) / cur.rate + cur.heardLag();   // on the beat as it sounds
            if (at > t + LOOKAHEAD) break;
            const when = Math.max(at, t + 0.005);           // a missed point (busy tab) happens now
            const evs = C.automationEvents(tw.curves, p, tw.scheduled);
            this.scheduleEvents(early ? evs.filter(e => e.deck === 'out') : evs, decks, when, tw.scheduled === 0, t);
            tw.scheduled++;
        }
    }

    /** Put one curve point's knob events on the clock at `when`. A step (a
     * ramp to the old value, then a set) takes STEP_RAMP, since a jump clicks:
     * a step down ends on the beat and a step up starts on it, so a fader
     * swapped down and one swapped up never sound together. The first point
     * starts from where each knob is. An FX step (`dt` on its events) is two
     * short ramps already, ending `dt` before the beat. */
    scheduleEvents(evs, decks, when, first, t) {
        for (let i = 0; i < evs.length; i++) {
            const ev = evs[i], ap = decks[ev.deck].params[ev.param];
            const kind = ev.param === 'hp' || ev.param === 'lp' ? 'exp' : 'lin';
            const to = (v, at, k) => (k === 'exp' ? ap.exponentialRampToValueAtTime(Math.max(1, v), at) : ap.linearRampToValueAtTime(v, at));
            if (ev.type === 'set') {
                if (first) { ap.setValueAtTime(ap.value, when); to(ev.value, when + STEP_RAMP, kind); }
                continue;
            }
            const nx = evs[i + 1];
            if (nx && nx.type === 'set' && nx.deck === ev.deck && nx.param === ev.param) {
                const t0 = nx.value < ev.value ? when - STEP_RAMP : when;
                to(ev.value, t0, ev.type); to(nx.value, t0 + STEP_RAMP, kind);
                i++;
                continue;
            }
            to(ev.value, ev.dt ? Math.max(t + 0.002, when + ev.dt) : when, ev.type);
        }
    }

    /** The incoming deck's rate at the mix tempo as the transition ends (no
     * lock nudge in it); its current rate when the window cannot say. */
    mixRate(t) {
        const tw = this.tw, inn = this.nxt, posA = this.cur.pos(t);
        const r = tw && tw.baseIn && Number.isFinite(posA) ? tw.baseIn(posA) : NaN;
        return Number.isFinite(r) && r > 0.5 && r < 2 ? r : inn.rate;
    }

    /** The outgoing deck is done: stop it, the incoming one becomes the
     * current deck and starts drifting back to its own tempo. */
    finishTransition(t) {
        const out = this.cur, inn = this.nxt, tw = this.tw;
        const posB = inn.pos(t), mixRate = this.mixRate(t);
        this.emit('transition_end', { track_id: out.entry.track_id, next_track_id: inn.entry.track_id, technique: tw.technique, bars: tw.bars, position: posB });
        this.emit('track_end', { track_id: out.entry.track_id, position: out.pos(t) });
        this.lastTransition = { track_id: out.entry.track_id, next_track_id: inn.entry.track_id, technique: tw.technique, bars: tw.bars, rescued: !!tw.rescue,
                                looped: !!(tw.loop && tw.loop.state === 'on') };
        this.dropLoop(tw, t);
        this.dropFx(tw, false);       // an effect's tail rings on; it releases itself
        out.stop();
        // Its echo tail keeps ringing through the delay; let the feedback die out.
        out.feedback.gain.setTargetAtTime(0, t + 4 * tw.curves.echoDelay, 0.5);
        out.setKnobs({ fader: 0 }, t + 0.01);
        inn.setKnobs(C.DEFAULTS, t + 0.01);
        // drift back from the mix tempo, not from the lock's last nudge: a catch-up still running at the
        // end (an FX drop, a cut) would otherwise carry on for the whole drift, beats ever earlier
        inn.setRate(mixRate, t);
        inn.drift = { from: mixRate, bar: C.beatPhase(inn.grid.downbeats, posB), bars: C.driftBarsFor(mixRate) };
        if (inn.head && inn.head.state === 'on') this.startSolo(t, inn, mixRate);   // a short mix ended before the head handed over
        inn.lastBeat = null;
        this.plug('handover', t, out, inn, tw);   // STEP0: before the swap
        this.cur = inn; this.nxt = out;
        out.clear();
        this.idx++;
        this.inTransition = false; this.tw = null; this.nxtReady = false; this.preloadToken = null;
        this.lastAudioOffset = this.audioOffset; this.audioOffset = null;
        if (this.pendingQueue) { const q = this.pendingQueue; this.pendingQueue = null; this.applyQueue(q); }
        else this.preloadNext();
        this.state(true);
    }

    // ── loops ─────────────────────────────────────────────────────────────
    /** Cut the loop out of the outgoing deck's recording and put it on the
     * clock for the mix downbeat. Gives up (state 'off': the technique plays
     * without its loop) when the bars were not recorded whole at one tempo or
     * the downbeat is too close to schedule. */
    armLoop(t, posA) {
        const tw = this.tw, cur = this.cur, lp = tw.loop, ctx = this.ctx, sr = ctx.sampleRate;
        const rate = cur.rate;
        const at = pos => t + (pos - posA) / rate;            // ctx time the deck is (was) at `pos`
        const t0 = at(tw.startOut);
        lp.state = 'off';
        if (!cur.ring || t0 - t < 0.05) { lp.why = cur.ring ? 'too late' : 'no recorder'; return; }
        if (Math.abs(rate - tw.rateOut) > 1e-4 || cur.rateSince > at(lp.regionStart) - 0.01) { lp.why = `tempo (rate ${rate.toFixed(5)} vs ${tw.rateOut.toFixed(5)}, steady since ${(cur.rateSince - at(lp.regionStart)).toFixed(3)} s from the loop start)`; return; }   // not one steady tempo
        const n = Math.round((lp.regionEnd - lp.regionStart) / rate * sr);
        const margin = Math.round(LOOP_ALIGN * sr) + 512;
        const f0 = Math.round(at(lp.regionStart) * sr);
        // a beat jump inside the bars (or their margin): the recording there is of the old spot
        const jmp = this.lastJump;
        if (jmp && jmp.deck === cur && jmp.at * sr > f0 - margin) { lp.why = 'jumped into the loop bars'; return; }
        // the recorder hands its frames over in blocks (~50 ms): bars already
        // played but not delivered yet are waited for while there is time
        if (n >= sr && cur.ring.has(f0 - margin, Math.min(cur.ring.end, f0 + n + margin)) && cur.ring.end < f0 + n + margin
            && (f0 + n + margin) / sr < ctx.currentTime && t0 - t > 0.25) { lp.state = null; lp.why = 'waiting for the recorder'; return; }
        if (!cur.ring.has(f0 - margin, f0 + n + margin) || n < sr) { lp.why = `not recorded (ring ${cur.ring.start}-${cur.ring.end}, need ${f0 - margin}-${f0 + n + margin})`; return; }
        const raw = cur.ring.read(f0 - margin, n + 2 * margin);
        // Fine alignment: the deck's clock and what reached the graph can sit a
        // few ms apart; slide the cut to where the recorded kicks fit the grid best.
        const beats = cur.grid.beats.filter(b => b >= lp.regionStart - 1e-3 && b < lp.regionEnd - 1e-3)
            .map(b => Math.round((b - lp.regionStart) / rate * sr) + margin);
        const shift = loopShift(raw.l, raw.r, beats, Math.round(LOOP_ALIGN * sr));
        const from = margin + shift, fadeN = Math.min(256, from);
        const buf = ctx.createBuffer(2, n, sr);
        const L = buf.getChannelData(0), R = buf.getChannelData(1);
        L.set(raw.l.subarray(from, from + n)); R.set(raw.r.subarray(from, from + n));
        // The end flows into the start: cross the last samples with the ones just before the cut.
        for (let k = 0; k < fadeN; k++) {
            const w = (k + 1) / (fadeN + 1), j = n - fadeN + k, pre = from - fadeN + k;
            L[j] = L[j] * (1 - w) + raw.l[pre] * w; R[j] = R[j] * (1 - w) + raw.r[pre] * w;
        }
        // The track's own downbeat is heard `shift` after the clock says: so is the loop's.
        const ta = t0 + shift / sr;
        if (ta - LOOP_FADE - ctx.currentTime < 0.01) { lp.why = 'too late'; return; }
        const node = ctx.createBufferSource();
        node.buffer = buf; node.loop = true; node.loopStart = 0; node.loopEnd = n / sr;
        const gain = ctx.createGain(); gain.gain.value = 0;
        node.connect(gain).connect(cur.trim);
        const offset = ((lp.startAt - lp.regionStart) / rate) % (n / sr);
        node.start(ta - LOOP_FADE, Math.max(0, offset - LOOP_FADE));
        gain.gain.setValueAtTime(0, ta - LOOP_FADE); gain.gain.linearRampToValueAtTime(1, ta + LOOP_FADE);
        cur.srcGain.gain.cancelScheduledValues(t);
        cur.srcGain.gain.setValueAtTime(1, ta - LOOP_FADE); cur.srcGain.gain.linearRampToValueAtTime(0, ta + LOOP_FADE);
        Object.assign(lp, { state: 'on', node, gain, deck: cur, t0: ta, shift: shift / sr,
                            // where its sound comes from in the ring (for heardOffset): buffer sample i is ring frame ring0 + i
                            ring0: f0 - margin + from, startF: Math.round((ta - LOOP_FADE) * sr), off0F: Math.round(Math.max(0, offset - LOOP_FADE) * sr), n });
    }

    /** Take a loop off (mix over, re-planned, stopped, error) and give the deck its own sound back. */
    dropLoop(tw, when) {
        const lp = tw && tw.loop;
        if (!lp || lp.state !== 'on') { if (lp) lp.state = lp.state || 'off'; return; }
        const t = Math.max(when || 0, this.ctx.currentTime);
        lp.state = 'done';
        try { lp.node.stop(t + 0.01); } catch (e) { /* already stopped */ }
        setTimeout(() => { try { lp.node.disconnect(); lp.gain.disconnect(); } catch (e) { /* gone */ } }, 1000);
        const g = lp.deck.srcGain.gain;
        cancelSet(g, t, 1, t + 0.01);
    }

    // ── the heard beat ────────────────────────────────────────────────────
    // ── FX techniques ─────────────────────────────────────────────────────
    /** Put the window's effect on the AudioContext clock, FX_ARM seconds before
     * it starts. Its times come from the outgoing deck's clock, like the knob
     * changes, so it lands on that deck's beats; the drop is the last downbeat.
     * Given up ('off', the faders still cut on the downbeat) when it is too
     * late or its sound is not in hand. */
    armFx(t, posA) {
        const tw = this.tw, spec = tw.curves.fx, cur = this.cur, nxt = this.nxt;
        if (!tw.fx) tw.fx = { kind: spec.kind, state: 'waiting', nodes: [], sources: [], spec };
        const fx = tw.fx;
        if (fx.state !== 'waiting') return;
        const lag = cur.heardLag();
        const at = beats => t + (tw.posAtBeat(beats) - posA) / cur.rate + lag;   // as heard
        const t0 = at(spec.startBeat), tDrop = at(spec.dropBeat);
        if (t0 - t > FX_ARM) return;
        this.lastFx = fx;
        if (t0 - this.ctx.currentTime < FX_MIN_LEAD) { fx.state = 'off'; fx.why = 'too late'; return; }
        Object.assign(fx, { t0, tDrop, beatWall: (tDrop - t0) / (spec.dropBeat - spec.startBeat), out: cur, inn: nxt, armedAt: t, lag });
        try {
            const why = { spinback: () => this.fxTurntable(fx), brake: () => this.fxTurntable(fx), echo_throw: () => this.fxEcho(fx),
                          scratch_in: () => this.fxScratch(fx, at), reverb_wash: () => this.fxReverb(fx) }[spec.kind]();
            if (why) { fx.state = 'off'; fx.why = why; return; }
        } catch (e) {
            fx.state = 'on'; this.releaseFx(fx, true); fx.state = 'off'; fx.why = 'error: ' + (e && e.message);
            return;
        }
        fx.state = 'on';
        this.fxLive.add(fx);
    }

    /** Brake or spinback: the outgoing deck's live sound through its FX
     * worklet, which slows it to a stop or throws it backwards, with a gain and
     * a lowpass that follow the platter (DJCore.fxProgram). The track hands
     * over to the worklet in FX_XFADE at the start, where both are still the
     * same sound, and its own sound comes back (silent behind the closed
     * fader) after the drop. */
    fxTurntable(fx) {
        const d = fx.out, sr = this.ctx.sampleRate, spec = fx.spec, now = this.ctx.currentTime;
        if (!d.fxNode) return 'no fx worklet';
        const seconds = (fx.tDrop - fx.t0) * (spec.kind === 'spinback' ? spec.length : 1);
        const prog = fx.program = C.fxProgram(spec.kind, seconds, { peak: spec.peak });
        fx.id = ++this.fxSeq;
        d.fxNode.port.postMessage({ id: fx.id, start: Math.round(fx.t0 * sr), stepFrames: prog.step * sr, rate: prog.rate });
        const gain = Float32Array.from(prog.gain, (g, k) => g * Math.min(1, k * prog.step / FX_XFADE));
        const g = d.fxGain.gain, lp = d.fxLp.frequency, src = d.srcGain.gain;
        for (const ap of [g, lp, src]) ap.cancelScheduledValues(now);
        g.setValueAtTime(0, now); C.setCurve(g, gain, fx.t0, seconds);
        lp.setValueAtTime(C.LP_OFF, now); C.setCurve(lp, prog.lp, fx.t0, seconds);
        lp.setValueAtTime(C.LP_OFF, fx.tDrop + 0.05);
        src.setValueAtTime(1, now); src.setValueAtTime(1, fx.t0); src.linearRampToValueAtTime(0, fx.t0 + FX_XFADE);
        src.setValueAtTime(1, fx.tDrop + 0.05);      // the fader is shut by then
        fx.deckNodes = true;
        fx.end = fx.tDrop + 0.1;
    }

    /** Echo throw: the outgoing deck (after its filters, before its fader) is
     * thrown into a beat-synced feedback delay over its last beats; the dry
     * track cuts on the downbeat (the fader), the echoes ring on over the
     * incoming track and fade over the tail. A highpass and a gentle lowpass in
     * the loop make every repeat thinner, so the tail never muddies the new
     * bass. */
    fxEcho(fx) {
        const ctx = this.ctx, spec = fx.spec, d = fx.out;
        const send = ctx.createGain(), first = ctx.createDelay(4), loop = ctx.createDelay(4), hp = ctx.createBiquadFilter(), lp = ctx.createBiquadFilter();
        const fb = ctx.createGain(), wet = ctx.createGain();
        send.gain.value = 0; wet.gain.value = spec.wet; fb.gain.value = spec.feedback;
        // The first repeat comes through a plain delay; the rest go round a feedback cycle, shorter by what
        // the browser adds to a pass (cycleLate: a quantum in Chrome, nothing in Firefox).
        const d0 = Math.min(3.9, spec.delayBeats * fx.beatWall);
        first.delayTime.value = d0; loop.delayTime.value = cycleSec(ctx, d0);
        Object.assign(hp, { type: 'highpass' }); hp.frequency.value = 280; hp.Q.value = 0.7;
        Object.assign(lp, { type: 'lowpass' }); lp.frequency.value = 7000; lp.Q.value = 0.5;
        d.lp.connect(send); send.connect(first); first.connect(hp); hp.connect(lp); lp.connect(wet); wet.connect(this.volume);
        lp.connect(fb); fb.connect(loop); loop.connect(hp);
        send.gain.setValueAtTime(0, fx.t0 - FX_SEND_EARLY - 0.005); send.gain.linearRampToValueAtTime(1, fx.t0 - FX_SEND_EARLY);
        send.gain.setValueAtTime(1, fx.tDrop - FX_SEND_SHUT - C.FX_EDGE); send.gain.linearRampToValueAtTime(0, fx.tDrop - FX_SEND_SHUT);
        const tail = spec.tailBeats * fx.beatWall;
        C.setCurve(wet.gain, Float32Array.from({ length: 200 }, (_, k) => spec.wet * Math.pow(1 - k / 199, 1.5)), fx.tDrop, tail);
        Object.assign(fx, { nodes: [send, first, loop, hp, lp, fb, wet], tap: { from: d.lp, to: send }, wet, send, end: fx.tDrop + tail + 0.1 });
    }

    /** Reverb wash: the outgoing deck goes into a long reverb (a made-up room,
     * DJCore.reverbImpulse, cached per decay) through a highpass, its send
     * rising while its dry sound fades over the wash; on the downbeat the send
     * shuts, the incoming track drops in, and the tail decays under it. */
    fxReverb(fx) {
        const ctx = this.ctx, spec = fx.spec, d = fx.out, tw = this.tw;
        // built when the window was planned: loading a long impulse into a convolver takes the main thread a while
        const conv = tw.convolver || this.makeConvolver(spec.decay);
        tw.convolver = null;
        const send = ctx.createGain(), hp = ctx.createBiquadFilter(), wet = ctx.createGain();
        Object.assign(hp, { type: 'highpass' }); hp.frequency.value = 220; hp.Q.value = 0.6;
        send.gain.value = 0; wet.gain.value = spec.wet;
        d.lp.connect(send); send.connect(hp); hp.connect(conv); conv.connect(wet); wet.connect(this.volume);
        // one curve (1 ms points): rises (quarter sine) over the wash, shut in FX_EDGE just before the drop
        const len = fx.tDrop - FX_SEND_SHUT - fx.t0, nPts = Math.max(8, Math.ceil(len / 0.001) + 1);
        C.setCurve(send.gain, Float32Array.from({ length: nPts }, (_, k) => {
            const x = k / (nPts - 1) * len;
            return Math.sin(Math.min(1, x / (len - C.FX_EDGE)) * Math.PI / 2) * C.clamp((len - x) / C.FX_EDGE, 0, 1);
        }), fx.t0, len);
        C.setCurve(wet.gain, Float32Array.from({ length: 200 }, (_, k) => spec.wet * (1 - k / 199)), fx.tDrop, spec.decay);
        Object.assign(fx, { nodes: [send, hp, conv, wet], tap: { from: d.lp, to: send }, wet, send, end: fx.tDrop + spec.decay + 0.2 });
    }

    /** Scratch in: the incoming track's first downbeat, scratched over the
     * beats before the drop (DJCore.scratchPattern), rendered ahead into a
     * buffer that starts on the beat and ends on the drop, where the record is
     * back on its cue and the deck plays that downbeat in time. The sample is
     * the drop downbeat decoded from the file (prepareScratch), else the
     * incoming deck's downbeat one bar earlier, recorded while it pre-rolled. */
    fxScratch(fx, at) {
        const ctx = this.ctx, sr = ctx.sampleRate, d = fx.inn, tw = this.tw, spec = fx.spec;
        // the planner's pattern through DJTricks when it is loaded, else the built-in one
        const T = typeof DJTricks !== 'undefined' ? DJTricks : null;
        const usePattern = !!(T && spec.pattern);
        const pattern = fx.pattern = usePattern
            ? T.scratchPattern(spec.pattern, fx.beatWall, spec.beats, { sampleLen: spec.sampleLen || undefined })
            : C.scratchPattern(fx.beatWall, spec.beats);
        // seconds of audio after the cue a stroke may reach (DJTricks: up to 0.5 s, + the reader's taps)
        const reach = usePattern ? 0.6 : 0.25;
        let L, R, cue;
        const dec = d.scratchSrc;
        const ci = dec && dec.entry === d.entry ? Math.round((tw.endIn - dec.offset) * sr) : -1;
        if (ci >= 0.05 * sr && ci + reach * sr < dec.L.length) {
            L = dec.L; R = dec.R; cue = ci; fx.source = 'decoded';
        } else {
            if (!d.ring) return 'no recorder';
            const f = Math.round(at(spec.dropBeat - C.BEATS_PER_BAR) * sr), pad = Math.round(0.05 * sr), n = pad + Math.round(reach * sr);
            if (!d.ring.has(f - pad, f - pad + n)) return 'no sample (not decoded, not recorded)';
            const raw = d.ring.read(f - pad, n);
            L = raw.l; R = raw.r; cue = pad; fx.source = 'ring';
        }
        cue += fx.snap = onsetSnap(L, R, cue, Math.round(0.02 * sr));
        const audio = usePattern
            ? (r => ({ L: r.channels[0], R: r.channels[1] }))(T.renderScratch({ channels: [L, R], sampleRate: sr }, cue / sr, pattern, sr, fx.t0))
            : C.renderScratch(L, R, sr, cue, pattern);
        fx.patternSource = usePattern ? 'planner' : 'built-in';
        const buf = ctx.createBuffer(2, audio.L.length, sr);
        buf.getChannelData(0).set(audio.L); buf.getChannelData(1).set(audio.R);
        const node = ctx.createBufferSource(), gain = ctx.createGain();
        node.buffer = buf; gain.gain.value = fx.level = spec.level * d.trim.gain.value;
        // the scratch channel's low EQ killed (DJCore.SCRATCH_LOW_DB): the scratched downbeat's kick and bass
        // would boom over the outgoing, which keeps the low end until the drop
        // (DJEngine.SCRATCH_LOWS = false leaves them in: the fx test reads the record position from a ramp, i.e. DC)
        const lows = Object.assign(ctx.createBiquadFilter(), { type: 'lowshelf' });
        lows.frequency.value = C.SCRATCH_LOW_HZ; lows.gain.value = DJEngine.SCRATCH_LOWS === false ? 0 : C.SCRATCH_LOW_DB;
        node.connect(lows).connect(gain).connect(this.volume);
        // the render can take long on a busy machine: when its start has passed, skip what
        // is late so the rest of the strokes (and the drop) still land on their beats
        const late = Math.max(0, ctx.currentTime + 0.005 - fx.t0);
        node.start(fx.t0 + late, late);
        fx.lateStart = late;
        Object.assign(fx, { nodes: [node, lows, gain], sources: [node], wet: gain, lows, end: fx.tDrop + 0.1 });
    }

    /** A convolver holding the made-up room for `decay` seconds (impulse cached). */
    makeConvolver(decay) {
        const ctx = this.ctx, sr = ctx.sampleRate, key = decay.toFixed(2);
        let ir = this.irCache[key];
        if (!ir) {
            const [l, r] = C.reverbImpulse(sr, decay, 7);
            ir = this.irCache[key] = ctx.createBuffer(2, l.length, sr);
            ir.getChannelData(0).set(l); ir.getChannelData(1).set(r);
        }
        const conv = ctx.createConvolver();
        conv.normalize = false; conv.buffer = ir;
        return conv;
    }

    /** Decode the incoming track's file and keep the audio around its entry
     * (a scratch plays its first downbeat before the deck gets there). Best
     * effort; a re-plan may still move the entry a few bars. */
    prepareScratch(d) {
        const entry = d.entry, ctx = this.ctx;
        if (!entry || (d.scratchSrc && d.scratchSrc.entry === entry) || d.scratchLoading === entry || typeof fetch !== 'function') return;
        d.scratchLoading = entry;
        const center = () => (this.tw && this.nxt === d ? this.tw.endIn : (entry.play_from || 0));
        const done = () => { if (d.scratchLoading === entry) d.scratchLoading = null; };
        if (d.el.want) {
            // a stretch deck: read the part from its worklet (no second download and decode)
            Promise.resolve(d.ready).then(() => {
                if (d.entry !== entry) return null;
                const c = center();
                return d.el.want('scratch', c - 6, c + 24);
            }).then(part => {
                if (!part || d.entry !== entry) return;
                const sr = this.ctx.sampleRate;
                d.scratchSrc = { entry, offset: part.from / sr, L: part.channels[0], R: part.channels[1] || part.channels[0] };
            }).catch(() => {}).finally(done);
            return;
        }
        const url = d.streamUrl ? d.streamUrl(entry) : `/api/stream/${entry.track_id}`;
        (d.el.buffer ? Promise.resolve(d.el.buffer)          // a buffer deck holds the decoded file already
            : TrackLoader.for(ctx).load(url, { prio: 3, label: 'scratch' }).promise)
            .then(buf => {
                if (d.entry !== entry) return;
                const sr = buf.sampleRate, c = center();
                const from = Math.max(0, Math.floor((c - 6) * sr)), to = Math.min(buf.length, Math.ceil((c + 24) * sr));
                if (to - from < sr) return;
                const L = copyOut(buf, 0, from, to), R = copyOut(buf, Math.min(1, buf.numberOfChannels - 1), from, to);
                d.scratchSrc = { entry, offset: from / sr, L, R };
            })
            .catch(() => {})
            .finally(done);
    }

    /** A window is dropped (re-plan, skip, error) or done. Done: its effect
     * plays out and releases itself; dropped (`hard`, the default): it stops
     * now and every node goes. */
    dropFx(tw, hard = true) {
        const fx = tw && tw.fx;
        if (!fx) return;
        if (fx.state === 'waiting') { fx.state = 'off'; fx.why = 'dropped'; return; }
        if (fx.state === 'on' && hard) this.releaseFx(fx, true);
    }

    dropAllFx() { for (const fx of Array.from(this.fxLive)) this.releaseFx(fx, true); }

    /** Take an effect off: stop its sources, fade and disconnect its nodes,
     * give its decks their own sound back. `now`: cut it short (quick fade);
     * else it has played out already. */
    releaseFx(fx, now) {
        if (fx.state !== 'on') return;
        fx.state = 'done'; fx.releasedAt = this.ctx.currentTime;
        this.fxLive.delete(fx);
        const t = this.ctx.currentTime, end = t + (now ? 0.012 : 0);
        for (const n of [fx.wet, fx.send]) if (n) { holdAt(n.gain, t); n.gain.linearRampToValueAtTime(0, end); }
        for (const n of fx.sources) { try { n.stop(end + 0.005); } catch (e) { /* not started or stopped */ } }
        if (fx.deckNodes && fx.out) {
            const d = fx.out;
            if (d.fxNode) d.fxNode.port.postMessage({ cancel: true, id: fx.id });
            const g = d.fxGain.gain, src = d.srcGain.gain, lp = d.fxLp.frequency;
            for (const ap of [g, src, lp]) holdAt(ap, t);
            g.linearRampToValueAtTime(0, end);
            src.linearRampToValueAtTime(1, end + 0.002);
            lp.setValueAtTime(C.LP_OFF, end + 0.002);
        }
        const nodes = fx.nodes, tap = fx.tap;
        setTimeout(() => {
            if (tap) { try { tap.from.disconnect(tap.to); } catch (e) { /* gone */ } }
            for (const n of nodes) { try { n.disconnect(); } catch (e) { /* gone */ } }
        }, now ? 60 : 0);
        fx.disconnected = true;
    }

    // ── user actions ──────────────────────────────────────────────────────
    /** Skip: a short transition to the next track on the next phrase or downbeat. */
    // ── tricks (dj_tricks.js) ─────────────────────────────────────────────
    /** The deck as DJTricks sees it: its insert (between the deck's sound and
     * its trim, so a trick goes through the deck's EQ and fader), the decoded
     * track, the exact file second at any context time and back, its tempo now. */
    trickDeck(d, span) {
        const el = d.el, ctx = this.ctx;
        let src = el.buffer || null;
        if (!src && el.source) {                              // a stretch deck: the part read for the trick (wantTrickAudio)
            const p = d.pos(ctx.currentTime);
            src = span ? el.source(span[0], span[1]) : el.source(p - 2, p + 24);
        }
        return {
            insert: d.insert, src, name: d.name, grid: d.grid, entry: d.entry,
            bpm: (d.grid && d.grid.bpm || 120) * d.rate,
            sourceTimeAt: t => (el.sourceTimeAt ? el.sourceTimeAt(t) : d.pos(t)),
            contextTimeAt: f => (el.sd && el.sd.contextTimeAt ? el.sd.contextTimeAt(f) : ctx.currentTime + (f - d.pos(ctx.currentTime)) / d.rate),
        };
    }
    /** One planned trick on the clock; its handle is kept to stop it on skip, stop or re-plan. */
    playTrick(t, d, beatWall, extra) {
        const T = root.DJTricks;
        if (!T || typeof T.performPlanned !== 'function' || !d.insert || !d.started) return null;
        let h = null;
        const span = this.trickSpan(t, d, beatWall, extra && extra.hookSrc);
        try { h = T.performPlanned(this.ctx, t, this.trickDeck(d, span), beatWall, extra || {}); } catch (e) { h = null; }
        if (!h) return null;                                  // cannot play here: skip it
        this.trickHandles.push(h);
        // a rewind ends in silence: the deck goes on from t.restart at restartAt
        if (h.restartAt != null && t.restart != null && d.el.seekAt) d.el.seekAt(h.restartAt, t.restart);
        this.emit('trick', { track_id: d.entry && d.entry.track_id, value: t.name, position: d.pos(h.start != null ? h.start : this.ctx.currentTime) });
        return h;
    }
    /** File seconds [from, to] of the deck's track a planned trick reads: its
     * hook (when not in a file of its own), its sample, its loop source, or
     * the track where the trick plays. A stretch deck keeps that part ahead
     * (wantTrickAudio); other decks hold the whole file. */
    trickSpan(k, d, beatWall, hookSrc) {
        if (k.hook && !hookSrc && Number.isFinite(k.hook.start)) return [k.hook.start - 0.5, (Number.isFinite(k.hook.end) ? k.hook.end : k.hook.start + 8) + 1];
        const sm = k.sample;
        if (sm && Array.isArray(sm.find)) return [sm.find[0] - 0.5, sm.find[1] + 1];
        if (sm && Number.isFinite(sm.at)) return [sm.at - 0.5, sm.at + (sm.len || 0.5) + 1];
        if (Number.isFinite(k.src_at)) return [k.src_at - 1, k.src_at + 24];
        const t = this.ctx.currentTime;
        const pos = Number.isFinite(k.at_beat) && beatWall ? d.pos(t) + (beatWall(k.at_beat) - t) * d.rate
                  : Number.isFinite(k.at) ? k.at : d.pos(t);
        return [pos - 2, pos + 24];
    }
    /** Ahead of a planned trick (HOOK_AHEAD): a stretch deck reads the part it needs. */
    wantTrickAudio(k, d, beatWall, hookSrc) {
        const el = d.el;
        if (!el || !el.want || !d.entry) return;
        const span = this.trickSpan(k, d, beatWall, hookSrc);
        if (!el.holds(span[0], span[1])) el.want('trick@' + Math.round(span[0]), span[0] - 1, span[1] + 1);
    }

    /** Any trick by name now (DJTricks.perform), e.g. from the view. A stretch
     * deck plays it only where it holds a part of its track (a planned trick's). */
    perform(name, when, params = {}, d = this.cur) {
        const T = root.DJTricks;
        if (!T || typeof T.perform !== 'function' || !d.insert || !d.started) return null;
        let h = null;
        try { h = T.perform(this.ctx, name, this.trickDeck(d), when, params); } catch (e) { h = null; }
        if (h) this.trickHandles.push(h);
        return h;
    }
    /** A vocal hook or one-shot cut by the stems pass (data/dj/hooks, served at
     * /dj/hooks/<file>), decoded once and kept for the set (a few hundred kB
     * each); null until it is ready. hooks.hookUrl(file) overrides the url. */
    hookSrc(t) {
        const file = t && t.hook && t.hook.file;
        if (!file || typeof fetch !== 'function') return null;
        const c = this.hookBufs.get(file);
        if (c) return c.buf || null;
        const e = { buf: null };
        this.hookBufs.set(file, e);
        if (this.hookBufs.size > 24) this.hookBufs.delete(this.hookBufs.keys().next().value);
        const url = this.hooks.hookUrl ? this.hooks.hookUrl(file) : `/dj/hooks/${file}`;
        TrackLoader.for(this.ctx).load(url, { prio: 0.5, label: 'hook', init: { cache: 'default' } }).promise   // small and due in 15 s: before any whole track
            .then(b => { e.buf = b; }, () => { /* the hook is read from the track itself */ });
        return null;
    }
    /** Stop every trick on the clock or sounding (skip, stop, re-plan). */
    stopTricks() {
        const t = this.ctx ? this.ctx.currentTime : 0;
        for (const h of this.trickHandles || []) { try { h.stop(t); } catch (e) { /* gone */ } }
        this.trickHandles = [];
    }
    /** The plan's tricks, put on the clock TRICK_AHEAD s before they sound:
     * the playing track's own (track.tricks, file seconds; none inside a mix,
     * the transition owns the deck then) and the transition's (transition.tricks,
     * beats of the transition, from either deck). */
    trickTick(t, cur, posA) {
        if (!root.DJTricks) return;
        if (this.trickHandles.length > 16) this.trickHandles = this.trickHandles.filter(h => !(h.end < t - 1));
        const list = cur.entry && cur.entry.tricks;
        const tw = this.tw;
        if (list && list.length) {
            const done = cur.tricksDone || (cur.tricksDone = new Set());
            for (let i = 0; i < list.length; i++) {
                const k = list[i];
                if (done.has(i) || !Number.isFinite(k.at)) continue;
                if (k.at < posA) { done.add(i); continue; }                       // passed (a seek or a jump)
                if ((k.at - posA) / cur.rate > HOOK_AHEAD) continue;
                const src = this.hookSrc(k);                                        // fetched ahead, ready by then
                this.wantTrickAudio(k, cur, null, src);
                if ((k.at - posA) / cur.rate > TRICK_AHEAD) continue;
                done.add(i);
                if (this.inTransition || (tw && k.at > tw.startOut - 1)) continue;   // the mix owns the deck
                this.playTrick(k, cur, null, src ? { hookSrc: src } : {});
            }
        }
        const tt = tw && tw.transition && tw.transition.tricks;
        if (tt && tt.length && tw.posAtBeat && !tw.rescue) {
            const done = tw.tricksDone || (tw.tricksDone = new Set());
            const beatWall = beat => t + (tw.posAtBeat(beat) - posA) / cur.rate;
            const open = (tw.firstAudibleBar || 0) * 4;     // the incoming's fader opens here
            for (let i = 0; i < tt.length; i++) {
                const k = tt[i];
                if (done.has(i) || !Number.isFinite(k.at_beat)) continue;
                const when = beatWall(k.at_beat);
                if (when - t > HOOK_AHEAD) continue;
                const src = this.hookSrc(k);
                this.wantTrickAudio(k, k.deck === 'in' ? this.nxt : cur, beatWall, src);
                if (when - t > TRICK_AHEAD) continue;
                done.add(i);
                if (when < t + 0.1) continue;                                      // too late to render it
                const inn = k.deck === 'in', d = inn ? this.nxt : cur;
                if (inn && !this.nxt.started) continue;
                const dest = inn && k.at_beat < open && cur.insert ? cur.insert.overlay : undefined;
                this.playTrick(rollKeepsLows(k, tw), d, beatWall, src ? { dest, hookSrc: src } : { dest });
            }
        }
    }

    /** Beat jump: the playing track jumps `bars` bars (negative: back) on its
     * next bar line, sample-exact, so the groove goes on without a hiccup
     * (skip a verse, extend a groove). Not during a mix, never past the bars
     * the next mix needs. Returns the jump or null. */
    beatJump(bars, d = this.cur) {
        if (this.mode !== 'playing' || this.paused || this.inTransition || !d.started || !d.el.seekAt || !d.grid || !bars) return null;
        const ctx = this.ctx, t = ctx.currentTime, db = d.grid.downbeats || [];
        const lead = (d.el.lead || 0) + 0.05, now = d.pos(t), soon = d.pos(t + lead);
        let k = db.findIndex(x => x >= soon);
        if (k < 0 || k + bars < 0 || k + bars >= db.length) return null;
        const from = db[k], to = db[k + bars];
        const tw = this.tw;
        if (tw && !C.isSegueLike(tw.technique) && to > tw.startOut - PREROLL * d.rate - 4 * 60 / (d.grid.bpm || 120)) return null;   // the mix comes first
        return this.jumpAt(d, from, to, bars, t + (from - now) / d.rate);
    }

    // ── STEP0: plugins and helpers for the perform push (dj-perform-contract.md, sections 5 and 7) ──
    /** Call every registered plugin's `name` hook (DJEngine.use). A plugin
     * error is counted, never thrown: it must not stop the tick. */
    plug(name, ...args) {
        const list = DJEngine.plugins;
        for (let i = 0; i < list.length; i++) {
            const f = list[i][name];
            if (typeof f !== 'function') continue;
            try { f.call(list[i], this, ...args); } catch (e) {
                this.pluginErrors = (this.pluginErrors || 0) + 1;
                this.lastPluginError = `${list[i].name || '?'}.${name}: ${e && e.message}`;
            }
        }
    }
    /** Context time at which deck `d` plays file second `pos`: exact on a
     * playing stretch deck (its timeline), else from its clock and heard lag. */
    deckTimeAt(d, pos) {
        const el = d.el, t = this.ctx.currentTime;
        if (el.sd && el.sd.contextTimeAt && d.started && !el.paused) { const v = el.sd.contextTimeAt(pos, t); if (Number.isFinite(v)) return v; }
        return t + (pos - d.pos(t)) / d.rate + d.heardLag();
    }
    /** Jump deck `d` from file second `from` (heard at context time `when`,
     * default deckTimeAt) to `to`, sample-exact. Callers check where a jump is
     * allowed (beatJump: never into the next mix). Returns the jump or null. */
    jumpAt(d, from, to, bars, when) {
        if (!d.started || !d.el.seekAt) return null;
        const at = d.el.seekAt(when != null ? when : this.deckTimeAt(d, from), to);
        if (at === false) return null;
        d.hist = []; d.lastBeat = null;
        const jump = { bars, from, to, at, deck: d };
        this.lastJump = jump;
        this.emit('beat_jump', { track_id: d.entry && d.entry.track_id, position: from, value: to, bars });
        return jump;
    }
    // ── end STEP0 ──

    skip() {
        if (this.mode !== 'playing' || this.inTransition || !this.nxt.entry) return false;
        const posA = this.cur.pos(this.ctx.currentTime);
        this.stopTricks();
        this.plug('skip');   // STEP0
        this.emit('skip', { track_id: this.cur.entry.track_id, position: posA });
        // Skip to the planned mix: the track jumps on its next bar line to SKIP_LEAD_BARS
        // before the planned transition, which then plays as planned (placed and checked
        // by the planner). Already that close, or a deck that cannot jump: a short mix
        // from here, as before.
        const bars = this.skipJumpBars();
        if (bars > 0 && this.beatJump(bars)) return true;
        this.planWindow({ transition: C.skipTransition(this.cur.entry.transition), startOut: posA });   // planWindow moves it past the preroll
        return true;
    }

    /** Bars the playing track would jump for skip(): 0 when the planned mix is
     *  SKIP_LEAD_BARS away or closer, null when there is no planned mix to jump to. */
    skipJumpBars() {
        const tw = this.tw, d = this.cur;
        if (!tw || !d.grid || !d.el.seekAt) return null;
        const db = d.grid.downbeats || [], t = this.ctx.currentTime;
        const soon = d.pos(t + (d.el.lead || 0) + 0.05);
        const k = db.findIndex(x => x >= soon);
        const kMix = db.findIndex(x => x >= tw.startOut - 0.05);
        if (k < 0 || kMix < 0) return null;
        // a loop mix records its bars before the mix (an 8-bar loop: 9 bars): land a bar
        // before them, so the loop is cut from what plays after the jump
        const lp = tw.loop, lead = lp ? Math.max(SKIP_LEAD_BARS, Math.ceil(C.beatPhase(db, tw.startOut) - C.beatPhase(db, lp.regionStart) - 1e-6) + 1) : SKIP_LEAD_BARS;
        return Math.max(0, kMix - lead - k);
    }

    /** A new plan from a nudge. Its first track is the one playing now: keep it
     * playing, take the new queue after it (after the running mix, if any). */
    applyPlan(plan) {
        this.plan = plan; this.planId = plan.plan_id || this.planId;
        this.plug('plan', plan);   // STEP0
        const q = (plan.tracks || []).slice();
        if (this.inTransition) this.pendingQueue = q; else this.applyQueue(q);
    }

    applyQueue(tracks) {
        const curId = this.cur.entry && this.cur.entry.track_id;
        let start = tracks.findIndex(t => t.track_id === curId);
        // a plan that came in after the record it was planned from has gone (the full set after the quick
        // head, applied during the next record): records already played are not queued again
        const rest = (start >= 0 ? tracks.slice(start + 1) : tracks).filter(t => !this.played.includes(t.track_id));
        // the record playing keeps where it really started (the new plan's play_from is a plan, not the deck)
        const curEntry = start >= 0 ? Object.assign({}, this.cur.entry, tracks[start], { play_from: this.cur.entry.play_from }) : this.cur.entry;
        this.queue = this.queue.slice(0, this.idx).concat([curEntry], rest);
        this.cur.entry = curEntry;
        const next = rest[0];
        if (next && this.nxt.entry && this.nxt.entry.track_id === next.track_id) {
            this.nxt.entry = next;
            this.planWindow();
        } else {
            // the current deck may hold knob changes of the dropped window
            if (this.tw) { this.dropLoop(this.tw); this.dropFx(this.tw); }
            if (this.tw && this.tw.scheduled > 0) this.cur.setKnobs(C.initialValues(this.tw.curves, 'out'), this.ctx.currentTime);
            this.nxt.stop(); this.nxt.clear(); this.nxtReady = false; this.tw = null; this.preloadToken = null;
            this.preloadNext();
        }
        this.state(true);
    }

    // ── trouble ───────────────────────────────────────────────────────────
    /** `entry` is the track the error was about: a late second report of the
     *  same failure (error event and rejected play()) must not drop the next one. */
    onDeckError(d, entry) {
        if (this.mode !== 'playing' || !entry || d.entry !== entry) return;
        if (d === this.nxt && d.entry) {
            this.dropLoop(this.tw);
            this.dropFx(this.tw);
            if (this.inTransition) {
                // The incoming stream broke mid-mix: bring the outgoing deck back up.
                this.cur.setKnobs(C.DEFAULTS, this.ctx.currentTime);
                this.inTransition = false;
            }
            const bad = d.entry;
            d.stop(); d.clear(); this.tw = null; this.nxtReady = false; this.preloadToken = null;
            this.queue.splice(this.idx + 1, 1);
            this.emit('error', { track_id: bad.track_id, value: 'stream failed' });   // not the listener skipping
            this.preloadNext();
        } else if (d === this.cur) {
            this.dropCurrent(entry);
        }
    }

    /** The current track will not play: move straight on to the next one. */
    async dropCurrent(bad) {
        if (!bad || this.cur.entry !== bad) return;
        this.emit('error', { track_id: bad.track_id, value: 'stream failed' });
        if (this.tw) { this.dropLoop(this.tw); this.dropFx(this.tw); }
        this.cur.stop(); this.cur.clear();
        this.queue.splice(this.idx, 1);
        const entry = this.queue[this.idx];
        if (!entry) return this.finishSet();
        if (this.nxt.entry === entry) { const d = this.cur; this.cur = this.nxt; this.nxt = d; this.nxt.clear(); this.nxt.stop(); }
        this.tw = null; this.inTransition = false; this.nxtReady = false; this.preloadToken = null;
        return this.playNow(entry, this.cur.entry === entry ? this.cur.grid : null, true);
    }

    onDeckEnded(d) {
        if (this.mode !== 'playing' || d !== this.cur) return;
        const t = this.ctx.currentTime, tw = this.tw;
        if (tw && C.isSegueLike(tw.technique)) { tw.segue = tw.segue || { state: 'wait' }; tw.segue.endedAt = t; return; }   // segueTick goes on
        // a cut or an FX whose mix point is (about) the file end: the mix still comes, on the grid
        const atEnd = tw && !this.inTransition && this.nxt.started && (tw.technique === 'cut' || C.isFx(tw.technique)) && (tw.startOut - d.pos(t)) / d.rate <= END_LEFT;
        if (tw && !tw.rescue && (this.inTransition || atEnd)) return this.endedMidMix(t);
        // Ran out before its mix (last track, or the next one never loaded).
        if (this.nxt.started) this.nxt.el.pause();     // a muted pre-roll must not be heard before playNow seeks it
        this.emit('track_end', { track_id: d.entry.track_id, position: d.el.currentTime });
        const next = this.queue[this.idx + 1];
        if (!next) return this.finishSet();
        const nd = this.nxt;
        if (this.tw) { this.dropLoop(this.tw); this.dropFx(this.tw); }
        this.idx++;
        const d2 = this.cur; this.cur = nd; this.nxt = d2; d2.stop(); d2.clear();
        this.tw = null; this.inTransition = false; this.nxtReady = false; this.preloadToken = null;
        this.playNow(next, nd.entry === next ? nd.grid : null, true);
    }

    /** The outgoing file ended during its mix (the plan let it play to its
     * end). A cut, an FX (its drop is on the grid) or a mix with at most
     * END_LEFT seconds to go runs on, on the clock the deck would have had
     * (Deck.pos goes on past the end). A longer mix would fade the incoming in
     * over silence: it takes its own knobs over END_FADE instead and the mix
     * ends now. No rescue, no restart of the incoming track. */
    endedMidMix(t) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt;
        tw.endedAt = t;
        const left = (tw.endOut - cur.pos(t)) / cur.rate;
        if (tw.technique === 'cut' || C.isFx(tw.technique) || left <= END_LEFT) { tw.virtual = true; return; }
        tw.scheduled = tw.points.length;
        for (const p of C.PARAMS) {
            const ap = nxt.params[p], v = C.DEFAULTS[p];
            holdAt(ap, t);
            if (p === 'hp' || p === 'lp') ap.exponentialRampToValueAtTime(v, t + END_FADE); else ap.linearRampToValueAtTime(v, t + END_FADE);
        }
        tw.finishAt = t + END_FADE;
    }

    // ── segue ─────────────────────────────────────────────────────────────
    /** A segue between full songs, run on the tick instead of the grid: the
     * outgoing plays on to its natural ending (mix_out). bars > 0: from there
     * the incoming starts at its play_from and the two cross over equal-power
     * in `overlap` seconds. bars 0: the incoming starts `gap` seconds after the
     * outgoing went silent (its recording below SEGUE_SILENT_DB for
     * SEGUE_SILENT_FOR, or below SEGUE_QUIET_DB for SEGUE_QUIET_FOR) or its file ended, at full level. Both at rate 1, no
     * lock, no EQ; an end of file is part of the plan, never a rescue. */
    segueTick(t, posA) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt, sg = tw.segue || (tw.segue = { state: 'wait' });
        const LEAD = Math.max(SEGUE_LEAD, nxt.el.lead || 0);   // play() to sound: the stretch deck's lead
        if (nxt.failed) return this.onDeckError(nxt, nxt.entry);
        if (!this.nxtReady) return;                        // the outgoing plays on meanwhile
        if (!sg.cued) {                                     // the incoming waits paused on its first sound
            sg.cued = true;
            nxt.setRate(1, t);
            nxt.setKnobs(Object.assign({}, C.DEFAULTS, { fader: tw.bars > 0 ? 0 : 1 }), t);
            // a drop-in or breakdown swap lands the incoming downbeat on the outgoing's grid
            // point: start it where its kick then sounds with the outgoing's (both at rate 1)
            const onBeat = tw.technique === 'drop_in' || tw.technique === 'breakdown_swap';
            tw.kickCorr = onBeat ? C.clamp(nxt.kickAt(tw.startIn, 1) - cur.kickAt(tw.startOut, -1), -AUDIO_MAX, AUDIO_MAX) : 0;
            nxt.el.currentTime = Math.max(0, tw.startIn + tw.kickCorr);
        }
        const ended = sg.endedAt != null || cur.el.ended || cur.el.currentTime >= (cur.el.duration || Infinity) - 0.02;
        // the muted run-in before the incoming is heard (not before the file start)
        const pre = tw.bars > 0 ? Math.min(SEGUE_PRE, Math.max(0, nxt.el.currentTime)) : 0;
        // a segue tail: its send opens TAIL_LEAD before the planned ending, while the song still plays (segueTailOpen)
        if (tw.tail && !sg.tail && tw.bars === 0) {
            if (ended) sg.tail = 'off';
            else if (posA >= tw.startOut - TAIL_LEAD * cur.rate) sg.tail = this.segueTailOpen(t) || 'off';
        }
        if (sg.state === 'wait' && (posA >= tw.startOut - (LEAD + pre + 0.02) * cur.rate || ended)) {
            this.inTransition = true; tw.startedEvent = true;
            this.emit('transition_start', { track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id, technique: tw.technique, bars: tw.bars, position: posA, tail: tw.tail || null });
            if (tw.bars > 0 && !ended) {
                const tIn = t + Math.max(LEAD + pre, (tw.startOut - posA) / cur.rate), n = Math.max(16, Math.ceil(tw.overlap * 200)), g = C.segueCurves(n);
                if (tw.inFull) g.in = new Float32Array(n).fill(1);   // drop-in: the incoming lands on its drop at full level
                // drop-in: the outgoing's ramp ends on the mix point, where its own drop would come back
                for (const [d, c] of [[cur, g.out], [nxt, g.in]]) {
                    const at = tw.inFull && d === cur ? Math.max(t + 0.001, tIn - tw.overlap) : tIn;
                    holdAt(d.params.fader, t); d.params.fader.setValueAtTime(d === cur ? d.params.fader.value : 0, at - 0.001); C.setCurve(d.params.fader, c, at, tw.overlap);
                }
                // breakdown swap: the lows handed over (a trance breakdown keeps its bassline: two at once clash)
                if (tw.technique === 'breakdown_swap') {
                    const lo = C.swapLowCurves(n);
                    for (const [d, c] of [[cur, lo.out], [nxt, lo.in]]) {
                        holdAt(d.params.low, t); d.params.low.setValueAtTime(c[0], tIn - 0.001); C.setCurve(d.params.low, c, tIn, tw.overlap);
                    }
                }
                Object.assign(sg, { state: 'xfade', tIn, until: tIn + Math.max(tw.overlap, tw.settle || 0) });
                this.segueStart(t, tIn, pre);
            } else sg.state = 'tail';
        }
        if (sg.state === 'tail') {
            // the gap counts from its last sound: found in its recording (a file
            // that ended needs no wait for silence); no recording: from now
            if (sg.silentAt == null) {
                let s = cur.ring ? this.silentSince(cur, t, ended ? 0.05 : SEGUE_SILENT_FOR) : ended ? t : null;
                if (s == null && cur.ring && !ended) s = this.silentSince(cur, t, SEGUE_QUIET_FOR, SEGUE_QUIET_DB, SEGUE_QUIET_WIN);   // a quiet tail is over too
                sg.silentAt = s;
            }
            if (ended && sg.endSeen == null) sg.endSeen = sg.endedAt != null ? sg.endedAt : t;
            if (sg.silentAt == null && ended && t > sg.endSeen + 0.5) sg.silentAt = sg.endSeen;   // nothing usable recorded
            if (sg.silentAt != null && sg.tail && sg.tail !== 'off' && !sg.tail.rung) this.segueTailRing(sg.tail, t);   // the ending rings out
            if (sg.silentAt != null && t >= sg.silentAt + tw.gap - LEAD) {
                holdAt(cur.params.fader, t); cur.params.fader.linearRampToValueAtTime(0, t + 0.02);   // whatever is left of it (a hiss)
                Object.assign(sg, { state: 'gap', tIn: t + LEAD, until: t + LEAD });
                this.segueStart(t, t + LEAD);
            }
        }
        if ((sg.state === 'xfade' || sg.state === 'gap') && t >= sg.until + 0.02) this.finishTransition(t);
    }

    /** A segue tail (TAIL_*): the outgoing's sound after its filters and before its fader goes into a
     * tempo-synced feedback echo (tw.tail 'echo': a dotted eighth at the song's tempo, highpassed, each repeat a
     * little thinner, soft-clipped when tw.tailGrit) or into a reverb ('reverb': the made-up room of
     * makeConvolver). The send opens over TAIL_RISE, so the last bars build up behind the song; the dry song
     * plays to its real end (segueTick finds it), from there the tail rings out (segueTailRing). Released by the
     * tick like any effect (fx.end). Null when it cannot be built: the segue then keeps its plain gap. */
    segueTailOpen(t) {
        const ctx = this.ctx, tw = this.tw, d = this.cur, kind = tw.tail;
        if (!d || !d.lp || !this.volume) return null;
        const bpm = (d.grid && d.grid.bpm) || (d.entry && d.entry.bpm) || 100;
        const fx = { kind: 'tail_' + kind, state: 'on', nodes: [], sources: [], end: Infinity, tail: kind, out: d, armedAt: t, t0: t, tDrop: null };
        const send = ctx.createGain(), hp = ctx.createBiquadFilter(), wet = ctx.createGain();
        Object.assign(hp, { type: 'highpass' }); hp.frequency.value = TAIL_HP_START; hp.Q.value = 0.7;
        send.gain.value = 0;
        if (kind === 'reverb') {
            const conv = this.makeConvolver(tw.tailSeconds);
            wet.gain.value = TAIL_REVERB_UNDER;
            d.lp.connect(send); send.connect(hp); hp.connect(conv); conv.connect(wet); wet.connect(this.volume);
            fx.nodes.push(send, hp, conv, wet);
        } else {
            const first = ctx.createDelay(4), loop = ctx.createDelay(4), lp = ctx.createBiquadFilter(), fb = ctx.createGain();
            const d0 = Math.min(3.9, Math.max(0.08, tw.tailDelayBeats * 60 / bpm));
            first.delayTime.value = d0; loop.delayTime.value = cycleSec(ctx, d0);
            Object.assign(lp, { type: 'lowpass' }); lp.frequency.value = 6500; lp.Q.value = 0.5;
            fb.gain.value = TAIL_FEEDBACK; wet.gain.value = TAIL_ECHO_UNDER;
            // send -> first repeat -> hp -> (grit) -> lp -> wet -> out; lp -> fb -> loop -> hp: the feedback cycle
            let into = hp;
            if (tw.tailGrit) {
                const drive = ctx.createGain(), grit = ctx.createWaveShaper(), back = ctx.createGain();
                drive.gain.value = TAIL_GRIT_DRIVE; back.gain.value = 1 / TAIL_GRIT_DRIVE;
                grit.curve = gritCurve(TAIL_GRIT); grit.oversample = '2x';
                hp.connect(drive); drive.connect(grit); grit.connect(back); into = back;
                fx.nodes.push(drive, grit, back);
            }
            d.lp.connect(send); send.connect(first); first.connect(hp); into.connect(lp); lp.connect(wet); wet.connect(this.volume);
            lp.connect(fb); fb.connect(loop); loop.connect(hp);
            fx.fb = fb;
            fx.nodes.push(send, first, loop, hp, lp, fb, wet);
        }
        send.gain.setValueAtTime(0, t); send.gain.linearRampToValueAtTime(1, t + TAIL_RISE);
        Object.assign(fx, { tap: { from: d.lp, to: send }, send, wet, hp });
        this.fxLive.add(fx); this.lastFx = fx;
        return fx;
    }

    /** The dry song has ended (segueTick: silence, or its file end): the tail's send shuts, its return is
     * pushed up (TAIL_*_RING: the last sound rings out) and dies away over tw.tailSeconds under the next song,
     * the highpass sweeping up so the repeats thin out behind its low end; the tick releases it when it is over. */
    segueTailRing(fx, t) {
        const secs = this.tw.tailSeconds, ring = fx.tail === 'reverb' ? TAIL_REVERB_RING : TAIL_ECHO_RING, w0 = fx.wet.gain.value;
        fx.rung = true; fx.tDrop = t;
        holdAt(fx.send.gain, t); fx.send.gain.linearRampToValueAtTime(0, t + 0.02);
        holdAt(fx.wet.gain, t); fx.wet.gain.setValueAtTime(w0, t); fx.wet.gain.linearRampToValueAtTime(ring, t + 0.12);
        C.setCurve(fx.wet.gain, Float32Array.from({ length: 200 }, (_, k) => ring * Math.pow(1 - k / 199, 1.5)), t + 0.125, secs);
        if (fx.fb) { holdAt(fx.fb.gain, t); fx.fb.gain.linearRampToValueAtTime(TAIL_FEEDBACK_RING, t + 0.12); }
        fx.hp.frequency.setValueAtTime(Math.max(20, fx.hp.frequency.value), t); fx.hp.frequency.exponentialRampToValueAtTime(TAIL_HP_END, t + 0.125 + secs);
        fx.end = t + 0.125 + secs + 0.1;
    }

    /** The incoming song starts (it was cued paused on its first sound), `pre`
     * seconds before `tIn` and that far before its cue, its fader still down. */
    segueStart(t, tIn, pre = 0) {
        const nxt = this.nxt, entry = nxt.entry;
        if (pre > 0 && nxt.el.paused) { nxt.el.currentTime = nxt.el.currentTime - pre; tIn -= pre; }
        // a busy tick can leave too little lead: start that much further into the track, so
        // the beat it lands on stays where it was planned (a drop-in lines up kicks)
        const late = this.ctx.currentTime + (nxt.el.lead || 0) + 0.002 - tIn;
        if (late > 0 && nxt.el.paused) { nxt.el.currentTime = nxt.el.currentTime + late; tIn += late; }
        nxt.started = true; nxt.seeks = 0; nxt.lastBeat = null; nxt.lastLock = null;
        this.played.push(entry.track_id);
        this.emit('track_start', { track_id: entry.track_id, position: this.tw.startIn });
        nxt.el.play(tIn).catch(() => this.onDeckError(nxt, entry));
    }

    /** When the deck went silent (its recording below `db` dBFS, SEGUE_SILENT_DB, for the
     * last `quiet` seconds): the context time of its last sound, else null. */
    silentSince(d, t, quiet = SEGUE_SILENT_FOR, db = SEGUE_SILENT_DB, win = 256) {
        const ring = d.ring, sr = this.ctx.sampleRate;
        if (!ring) return null;
        const n = Math.round(Math.max(1.5, quiet + 0.2) * sr), from = ring.end - n;
        if (!ring.has(from, ring.end)) return null;
        const { l, r } = ring.read(from, n), thr = Math.pow(10, db / 20);
        let last = -1;
        for (let k = 0; k + win <= n; k += win) {
            let e = 0; for (let j = k; j < k + win; j++) e += l[j] * l[j] + r[j] * r[j];
            if (Math.sqrt(e / (2 * win)) > thr) last = k + win;
        }
        const quietFor = (n - Math.max(0, last)) / sr;
        return quietFor >= quiet ? (from + Math.max(0, last)) / sr : null;
    }

    finishSet() {
        if (this.ticker) { this.ticker.stop(); this.ticker = null; }
        this.mode = 'done';
        this.state(true);
    }

    // ── what the view shows ───────────────────────────────────────────────
    /** What the visualizer needs for one frame, read only: where the beat and
     * the bar are right now (from the beat grid, so the pulse lands on the real
     * beat, not on a guess from the sound), the energy of this bar, how far a
     * mix has come, and both tracks' keys. Null while nothing plays. */
    visualFrame() {
        const cur = this.cur;
        if (!this.ctx || !cur || !cur.entry || !cur.grid) return null;
        const t = this.ctx.currentTime, posA = cur.pos(t), g = cur.grid;
        const beat = g.beats && g.beats.length > 1 ? C.beatPhase(g.beats, posA) : NaN;
        const bar = g.downbeats && g.downbeats.length > 1 ? C.beatPhase(g.downbeats, posA) : NaN;
        const be = g.bar_energy || [];
        const energy = be.length && Number.isFinite(bar) ? be[C.clamp(Math.floor(bar), 0, be.length - 1)] : null;
        const tw = this.tw, nxt = this.nxt;
        let mix = 0;
        if (this.inTransition && tw && tw.endOut > tw.startOut) mix = C.clamp((posA - tw.startOut) / (tw.endOut - tw.startOut), 0, 1);
        let nextEnergy = null;
        if (this.inTransition && nxt && nxt.entry && nxt.grid && (nxt.grid.bar_energy || []).length && (nxt.grid.downbeats || []).length > 1) {
            const nb = C.beatPhase(nxt.grid.downbeats, nxt.pos(t)), ne = nxt.grid.bar_energy;
            if (Number.isFinite(nb)) nextEnergy = ne[C.clamp(Math.floor(nb), 0, ne.length - 1)];
        }
        return {
            playing: this.mode === 'playing' && !this.paused, beat, bar, energy, mix, nextEnergy,
            bpm: (g.bpm || cur.entry.bpm || 0) * (cur.rate || 1),
            key: g.camelot || cur.entry.camelot || null,
            nextKey: nxt && nxt.entry ? ((nxt.grid && nxt.grid.camelot) || nxt.entry.camelot || null) : null,
            target: cur.entry.energy == null ? null : cur.entry.energy,
            technique: this.inTransition && tw ? tw.technique : null,
        };
    }

    state(force) {
        if (!this.hooks.onState || !this.ctx) return;
        const now = performance.now();
        if (!force && now - this.lastStateAt < 250) return;
        this.lastStateAt = now;
        const t = this.ctx.currentTime, cur = this.cur, tw = this.tw;
        const posA = cur && cur.entry ? cur.pos(t) : 0;
        const s = {
            mode: this.mode, paused: this.paused, warning: this.warning || null, planId: this.planId, plan: this.plan, queue: this.queue, idx: this.idx,
            current: cur && cur.entry, grid: cur && cur.grid, position: posA, rate: cur ? cur.rate : 1,
            inTransition: this.inTransition, window: tw ? { technique: tw.technique, bars: tw.bars, tempo: tw.tempo,
                loop: tw.loop ? { bars: tw.loop.bars, on: tw.loop.state === 'on' } : null,
                startOut: tw.startOut, toMix: (tw.startOut - posA) / (cur.rate || 1) } : null,
            phaseError: this.inTransition ? this.lastPhaseError : null, lastTransition: this.lastTransition,
        };
        this.plug('state', s);   // STEP0: plugins add their fields
        this.hooks.onState(s);
    }
}

DJEngine.kickOffset = kickOffset;       // for tests
DJEngine.kickOffsetOf = kickOffsetOf;
DJEngine.kickBlocks = kickBlocks;
DJEngine.rollKeepsLows = rollKeepsLows;
DJEngine.LIMITER = LIMITER; DJEngine.LIMITER_JS = LIMITER_JS; DJEngine.LIMITER_TRIM_DB = LIMITER_TRIM_DB;
// STEP0: plugins (DJEngine.use) and the classes the perform modules build on
DJEngine.plugins = [];
DJEngine.use = p => { if (p && DJEngine.plugins.indexOf(p) < 0) DJEngine.plugins.push(p); return p; };
DJEngine.Deck = Deck;
DJEngine.StretchPlayer = StretchPlayer;
DJEngine.TrackLoader = TrackLoader;
DJEngine.mp3Frames = mp3Frames;      // v8 STREAM2, for tests
DJEngine.mp3Stream = mp3Stream;
DJEngine.STREAM_PACE = STREAM_PACE;
DJEngine.monoHalf = monoHalf;
DJEngine.monoStream = monoStream;
DJEngine.copyOut = copyOut;
DJEngine.BufferPlayer = BufferPlayer;
root.DJEngine = DJEngine;
DJEngine.loopShift = loopShift;     // for the loops test page
DJEngine.onsetSnap = onsetSnap;     // for the FX test page
DJEngine.heardOffset = heardOffset;
DJEngine.cycleSec = cycleSec;       // for the FX test page
DJEngine.kickStarts = kickStarts;
})(typeof window !== 'undefined' ? window : globalThis);
