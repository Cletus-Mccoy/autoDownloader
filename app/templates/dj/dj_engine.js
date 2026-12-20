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
const PREROLL = 4.0;           // seconds before the mix the incoming deck starts, muted, to lock
const SETTLE = 0.3;            // seconds after play/seek before a deck's position is trusted
const SEEK_ERR = 0.03;         // a muted incoming deck further off than this is seeked, not nudged
const PRELOAD_AHEAD = 90;      // seconds before the mix the next track's analysis and audio load
const RESCUE_ERR = 0.07;       // a phase error above this for more than a bar (after the first) is a train wreck
const RESCUE_FADE = 0.3;       // seconds a rescue takes to bring one deck down and the other up
const RESCUE_LEAD = 1.5;       // at least this many seconds from a rescue to its cut (fade, re-aim, echo)
const RING_SECONDS = 40;       // how much of each deck's sound the loop recorder keeps
const LOOP_FADE = 0.004;       // seconds the track and its loop cross over on the mix downbeat
const LOOP_ALIGN = 0.08;       // the loop's cut may move this far (s) to sit on the kicks it recorded
const GLIDE_JOIN = 0.002;      // a deck further than this from its own rate is mid-glide: a new glide starts from where it is
const MOVE_ENTRY_BARS = 8;      // a re-plan during the pre-roll moves the running incoming deck's entry at most this many bars
const FX_ARM = 0.35;           // seconds before an effect starts that it is put on the clock
const FX_MIN_LEAD = 0.03;      // closer than this to its start an effect is dropped (the faders still cut)
const FX_XFADE = 0.005;        // seconds the track hands over to its own brake or spinback (the same sound at that instant)
const FX_SEND_EARLY = 0.025;   // an echo or reverb send opens this long before its first beat: the attack is caught whole
const FX_SEND_SHUT = 0.008;    // ... and is shut this long before the drop: the outgoing downbeat is not thrown
const FX_RING_SECONDS = 8;     // what the FX worklet keeps of a deck's sound (a spinback reads back about a second)
const SEGUE_SILENT_DB = -48;   // a song's ending is over when its sound stays below this (dBFS, raw) ...
const SEGUE_SILENT_FOR = 0.8;  // ... for this many seconds, or its file ends
const SEGUE_LEAD = 0.02;       // seconds before its start the incoming song gets play() (it takes a moment to sound)
const END_FADE = 0.3;
const END_LEFT = 1.0;          // seconds of mix left when the outgoing file ends: up to this it plays out as planned          // seconds the incoming deck takes to its own knobs when the outgoing file ends mid-mix
const LAG_WINDOW = 3.0;        // seconds of the outgoing deck's recording its audio lag is measured over
const LAG_MAX = 0.12;          // the most the heard beats may sit off the clock's (seconds, either way)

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
        for (let k = 0; k < n; k++) { const j = (from + k) % this.cap; l[k] = this.l[j]; r[k] = this.r[j]; }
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
function holdAt(ap, t) {
    if (ap.cancelAndHoldAtTime) ap.cancelAndHoldAtTime(t);
    else { const v = ap.value; ap.cancelScheduledValues(t); ap.setValueAtTime(v, t); }
}

class Deck {
    constructor(ctx, master, name, keyLock = true) {
        this.name = name;
        this.ctx = ctx;
        const el = this.el = new Audio();
        el.preload = 'auto';
        // Key lock: a stretched track keeps its pitch. Chrome does that with
        // WSOLA, which moves single drum hits by up to ~25 ms when the two
        // decks run at different rates; keyLock false (vinyl style, pitch
        // follows tempo) keeps hits sample-tight. See dj_engine_test.html.
        el.preservesPitch = keyLock; el.mozPreservesPitch = keyLock; el.webkitPreservesPitch = keyLock;
        const src = this.src = ctx.createMediaElementSource(el);
        this.srcGain = ctx.createGain();          // the track itself; down while its loop plays
        this.trim = ctx.createGain();
        this.low = Object.assign(ctx.createBiquadFilter(), { type: 'lowshelf' }); this.low.frequency.value = 200;
        this.mid = Object.assign(ctx.createBiquadFilter(), { type: 'peaking' }); this.mid.frequency.value = 1000; this.mid.Q.value = 0.8;
        this.high = Object.assign(ctx.createBiquadFilter(), { type: 'highshelf' }); this.high.frequency.value = 4000;
        this.hp = Object.assign(ctx.createBiquadFilter(), { type: 'highpass' }); this.hp.Q.value = 0.9;
        this.lp = Object.assign(ctx.createBiquadFilter(), { type: 'lowpass' }); this.lp.Q.value = 0.9;
        this.fader = ctx.createGain();
        this.echoSend = ctx.createGain();
        this.delay = ctx.createDelay(4);
        this.feedback = ctx.createGain();
        this.echoReturn = ctx.createGain(); this.echoReturn.gain.value = 0.8;
        src.connect(this.srcGain).connect(this.trim).connect(this.low).connect(this.mid).connect(this.high).connect(this.hp).connect(this.lp).connect(this.fader).connect(master);
        this.lp.connect(this.echoSend).connect(this.delay).connect(this.feedback).connect(this.delay);
        this.delay.connect(this.echoReturn).connect(master);
        // A brake or spinback: the FX worklet (attached by startFx) -> a lowpass -> a gain, into the deck's chain
        // next to the track itself, so the deck's knobs and fader shape it too.
        this.fxLp = Object.assign(ctx.createBiquadFilter(), { type: 'lowpass' }); this.fxLp.frequency.value = C.LP_OFF; this.fxLp.Q.value = 0.5;
        this.fxGain = ctx.createGain(); this.fxGain.gain.value = 0;
        this.fxLp.connect(this.fxGain).connect(this.trim);
        this.params = { fader: this.fader.gain, low: this.low.gain, mid: this.mid.gain, high: this.high.gain,
                        hp: this.hp.frequency, lp: this.lp.frequency, echo: this.echoSend.gain };
        this.tracker = new C.PosTracker();
        this.clear();
        el.addEventListener('playing', () => { this.settleUntil = ctx.currentTime + SETTLE; this.tracker.reset(ctx.currentTime, el.currentTime, this.rate); });
        el.addEventListener('seeked', () => { this.rateSince = ctx.currentTime; this.settleUntil = ctx.currentTime + SETTLE; this.tracker.reset(ctx.currentTime, el.currentTime, this.rate); });
    }

    clear() {
        if (this.offReady) { this.offReady(); this.offReady = null; }   // the last track's load must not report into the next one
        this.entry = null; this.grid = null; this.started = false; this.ready = null; this.failed = false;
        this.seeks = 0; this.lastBeat = null; this.lastLock = null; this.settleUntil = Infinity; this.rate = 1; this.drift = null;
        this.rateSince = 0;
        this.scratchSrc = null; this.scratchLoading = null;   // the decoded audio around this track's entry, for a scratch
        this.hist = [];                                       // [ctx time, track position] over the last seconds
    }

    /** Load a plan entry (track + its grid) without playing it. */
    load(entry, grid) {
        this.clear();
        this.entry = entry; this.grid = grid;
        this.el.playbackRate = 1;
        this.trim.gain.value = C.trimGain(grid.replayGain);
        this.ready = new Promise((resolve, reject) => {
            const ok = () => { off(); resolve(); }, bad = () => { off(); this.failed = true; reject(new Error('stream failed')); };
            const off = () => { this.el.removeEventListener('canplay', ok); this.el.removeEventListener('error', bad); };
            this.el.addEventListener('canplay', ok); this.el.addEventListener('error', bad);
            this.offReady = off;
        });
        this.ready.catch(() => {});
        this.el.src = this.streamUrl ? this.streamUrl(entry) : `/api/stream/${entry.track_id}`;
        this.el.load();
        return this.ready;
    }

    /** Smoothed position; before the deck has settled, the raw reading. */
    pos(t) {
        // a file that played to its end: where it would be now, so a mix that
        // runs past the end keeps its clock (the grid points after it still come)
        if (this.started && this.el.ended) { const v = this.tracker.at(t); if (Number.isFinite(v) && v >= this.el.currentTime) return v; }
        if (!this.started || this.el.paused || t < this.settleUntil) return this.el.currentTime;
        const p = this.tracker.at(t);
        return Number.isFinite(p) ? p : this.el.currentTime;
    }

    sample(t) { if (this.started && !this.el.paused && t >= this.settleUntil) this.tracker.sample(t, this.el.currentTime); }

    /** Remember where the deck was at `t` (the last few seconds): turns recorded
     * frames back into track positions even while the tempo glides. */
    note(t, pos) {
        if (!this.started || this.el.paused || t < this.settleUntil || !Number.isFinite(pos)) return;
        const h = this.hist;
        if (h.length && (t <= h[h.length - 1][0] || pos <= h[h.length - 1][1])) { if (pos < h[h.length - 1][1] - 0.05) h.length = 0; else return; }
        h.push([t, pos]);
        while (h.length && h[0][0] < t - 8) h.shift();
    }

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
            const ap = this.params[p];
            ap.cancelScheduledValues(t);
            ap.setValueAtTime(values[p] != null ? values[p] : C.DEFAULTS[p], t);
        }
    }

    stop() { this.el.pause(); this.started = false; }
}

class DJEngine {
    /** `hooks.emit(type, fields)` sends a learning event; `hooks.onState(state)` repaints the view;
     *  `hooks.loadGrid(entry)` resolves the track's full analysis (or null);
     *  `hooks.streamUrl(entry)` (optional) where a track's audio comes from;
     *  `hooks.keyLock` (default true) keeps pitch when the tempo changes. */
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
        this.audioLag = 0; this.lagCount = 0;   // how far the heard beats sit after the clock's (see measureLag)
    }

    /** Must run inside a click handler: browsers only let audio start from one. */
    unlock() {
        if (!this.ctx) {
            const ctx = this.ctx = new (root.AudioContext || root.webkitAudioContext)({ latencyHint: 'playback' });
            this.volume = ctx.createGain(); this.volume.gain.value = 0.9;
            this.makeup = ctx.createGain(); this.makeup.gain.value = C.dbToGain(4);   // replay gain pulls tracks down; win it back before the compressor
            const comp = ctx.createDynamicsCompressor();
            comp.threshold.value = -10; comp.knee.value = 6; comp.ratio.value = 4; comp.attack.value = 0.003; comp.release.value = 0.25;
            this.volume.connect(this.makeup).connect(comp).connect(ctx.destination);
            // The visualizer listens here: a side branch off the master, read only.
            // It changes nothing in what you hear and nothing in the mixing clock.
            this.analyser = ctx.createAnalyser();
            this.analyser.fftSize = 2048; this.analyser.smoothingTimeConstant = 0.72;
            comp.connect(this.analyser);
            const keyLock = this.hooks.keyLock !== false;
            this.decks = [new Deck(ctx, this.volume, 'A', keyLock), new Deck(ctx, this.volume, 'B', keyLock)];
            if (this.hooks.streamUrl) for (const d of this.decks) d.streamUrl = this.hooks.streamUrl;   // tests feed made-up audio
            for (const d of this.decks) {
                d.el.addEventListener('error', () => this.onDeckError(d, d.entry));
                d.el.addEventListener('ended', () => this.onDeckEnded(d));
            }
            this.cur = this.decks[0]; this.nxt = this.decks[1];
            this.startRecorders();
            this.startFx();
        }
        if (this.ctx.state !== 'running') this.ctx.resume();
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

    setKeyLock(on) {
        this.hooks.keyLock = on;
        if (this.decks) for (const d of this.decks) { d.el.preservesPitch = on; d.el.mozPreservesPitch = on; d.el.webkitPreservesPitch = on; }
    }

    setVolume(v) { if (this.ctx) this.volume.gain.setTargetAtTime(C.clamp(v, 0, 1), this.ctx.currentTime, 0.05); }

    /** Start a new set from a plan response. */
    async start(plan) {
        this.unlock();
        this.stop(true);
        this.plan = plan; this.planId = plan.plan_id;
        this.queue = (plan.tracks || []).slice(); this.idx = 0; this.played = [];
        if (!this.queue.length) throw new Error('The plan has no tracks.');
        this.mode = 'playing';
        await this.playNow(this.queue[0], null);
        this.ticker = makeTicker(() => this.tick());
    }

    stop(quiet) {
        if (this.ticker) { this.ticker.stop(); this.ticker = null; }
        if (this.mode === 'playing' && !quiet && this.cur.entry) this.emit('track_end', { track_id: this.cur.entry.track_id, position: this.cur.el.currentTime });
        if (this.tw) this.dropLoop(this.tw);
        this.dropAllFx();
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
        for (const d of this.decks) if (d.started) d.el.pause();
        this.ctx.suspend();
        this.state(true);
        return true;
    }

    resume() {
        if (this.mode !== 'playing' || !this.paused) return false;
        this.paused = false;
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
     * (first track, or recovery when a mix could not happen). */
    async playNow(entry, grid) {
        const d = this.cur, t = this.ctx.currentTime;
        grid = grid || await this.gridFor(entry);
        if (d.entry !== entry) d.load(entry, grid);
        d.setKnobs(C.DEFAULTS, t);
        try { await d.ready; } catch (e) { return this.dropCurrent(entry); }
        d.el.currentTime = C.snapToDownbeat(grid.downbeats, entry.play_from || 0);
        d.setRate(1, this.ctx.currentTime);
        d.started = true;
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
        const token = this.preloadToken = {};
        const grid = await this.gridFor(entry);
        if (token !== this.preloadToken || this.queue[this.idx + 1] !== entry) return;   // a re-plan came in meanwhile
        this.nxt.stop();
        this.nxt.load(entry, grid);
        this.nxt.setKnobs({ fader: 0 }, this.ctx.currentTime);
        this.nxt.ready.then(() => { if (token === this.preloadToken) this.nxtReady = true; }, () => {});
        this.planWindow();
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
        if (tw.startOut < minPos && tw.technique !== 'segue') { o.startOut = C.skipPoint(cur.grid, minPos); tw = make(); }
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
        if (old && old.scheduled > 0 && !this.inTransition) {
            // The old window already put knob changes on the clock: drop them, or
            // they still play out at the old mix point.
            const now = this.ctx.currentTime;
            cur.setKnobs(C.initialValues(tw.curves, 'out'), now);
            nxt.setKnobs(C.initialValues(tw.curves, 'in'), now);
        }
        tw.scheduled = 0;            // grid points whose knob changes are on the clock
        tw.startedEvent = false;
        this.tw = tw;
        if (tw.curves.fx && tw.curves.fx.kind === 'scratch_in') this.prepareScratch(nxt);
        if (tw.curves.fx && tw.curves.fx.kind === 'reverb_wash') tw.convolver = this.makeConvolver(tw.curves.fx.decay);
        if (nxt.started) { nxt.seeks = 0; }   // already running muted: the lock re-aims it
        this.state(true);
    }

    // ── the tick ──────────────────────────────────────────────────────────
    tick() {
        if (this.mode !== 'playing' || !this.ctx || this.paused) return;
        const t = this.ctx.currentTime, cur = this.cur, nxt = this.nxt, tw = this.tw;
        for (const fx of this.fxLive) if (t > fx.end) this.releaseFx(fx);
        cur.sample(t); nxt.sample(t);
        const posA = cur.pos(t);
        cur.note(t, posA);
        // (a file that played to its end is paused too: a segue or a mix that runs past it goes on)
        if ((cur.el.paused && !(cur.el.ended && tw && (tw.technique === 'segue' || tw.endedAt != null))) || !cur.started) { this.state(); return; }

        // Tempo of the outgoing deck, changed once per beat: drift back to its
        // own tempo after the last mix, then glide into the next mix's tempo.
        const beat = Math.floor(C.beatPhase(cur.grid.beats, posA));
        if (!this.inTransition && beat !== cur.lastBeat) {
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

        if (tw.technique === 'segue') { this.segueTick(t, posA); this.state(); return; }
        if (tw.endedAt != null && !tw.virtual) { if (t >= tw.finishAt) this.finishTransition(t); this.state(); return; }   // the outgoing file ended mid-mix
        const toMix = (tw.startOut - posA) / cur.rate;
        if (!nxt.started && toMix <= PREROLL) {
            if (nxt.failed) return this.onDeckError(nxt, nxt.entry);
            if (!this.nxtReady) {
                // Not loaded yet: push the mix to a later phrase rather than mix in late.
                this.planWindow();
                return;
            }
            this.startIncoming(t, posA);
        }
        if (nxt.started) this.lock(t, posA);
        // before the window's first knob change goes on the clock: how late the outgoing deck is heard
        if (tw.lag == null && toMix <= LOOKAHEAD + 0.7) tw.lag = this.measureLag(cur);
        this.schedule(t, posA);
        if (tw.curves.fx && nxt.started && !tw.rescue) this.armFx(t, posA);
        if (tw.loop && !tw.loop.state && !this.inTransition && posA >= tw.loop.regionEnd + 0.2 * cur.rate) this.armLoop(t, posA);

        if (!tw.startedEvent && posA >= tw.startOut - 0.01) {
            tw.startedEvent = true; this.inTransition = true;
            cur.setRate(tw.rateOut, t);
            this.emit('transition_start', { track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id, technique: tw.technique, bars: tw.bars, position: posA });
            this.played.push(nxt.entry.track_id);
            this.emit('track_start', { track_id: nxt.entry.track_id, position: nxt.pos(t) });
        }
        if (this.inTransition && (tw.rescue ? t >= tw.rescue.cutAt + 0.02 : posA >= tw.endOut - 0.005 + (tw.lag || 0) * cur.rate)) this.finishTransition(t);
        this.state();
    }

    /** Start the incoming deck muted, a few seconds early, where the phase map
     * says it must be; the lock pulls it the rest of the way. */
    startIncoming(t, posA) {
        const nxt = this.nxt, tw = this.tw;
        const lead = 0.06;                                  // play() takes a moment to sound
        const target = tw.targetIn(posA + lead * this.cur.rate);
        if (target < 0) return;                              // its start is still in the future: wait
        nxt.setKnobs(C.initialValues(tw.curves, 'in'), t);
        nxt.setRate(tw.baseIn(posA), t);
        nxt.delay.delayTime.setValueAtTime(tw.curves.echoDelay, t);
        this.cur.delay.delayTime.setValueAtTime(tw.curves.echoDelay, t);
        this.cur.feedback.gain.setValueAtTime(tw.curves.echoFeedback, t);
        nxt.feedback.gain.setValueAtTime(0, t);
        nxt.el.currentTime = target;
        nxt.started = true; nxt.seeks = 0; nxt.lastBeat = null; nxt.lastLock = null;
        const entry = nxt.entry;
        nxt.el.play().catch(() => this.onDeckError(nxt, entry));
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
        const err = posB - tw.targetIn(posA);
        this.lastPhaseError = err;
        if (this.inTransition) {
            this.phaseLog.push([tw.barAt(posA), err]); if (this.phaseLog.length > 2000) this.phaseLog.shift();
            if (this.wrecked(t, posA, posB, err)) return this.rescue(t, posA);
        }
        const silentFor = (tw.startOut - posA) / this.cur.rate + tw.firstAudibleBar * tw.durationWall / tw.bars;
        if (Math.abs(err) > SEEK_ERR && silentFor > 1.0 && nxt.seeks < 3) {
            nxt.seeks++;
            nxt.el.currentTime = tw.targetIn(posA + 0.05 * this.cur.rate);
            return;
        }
        // Decided on a time step, not per beat of the incoming grid: a hole in
        // that grid would otherwise freeze the rate until the next beat.
        if (nxt.lastLock == null || t - nxt.lastLock >= C.LOCK_STEP - 1e-3) {
            nxt.lastLock = t;
            const beatWall = C.beatLength(nxt.grid.beats, posB) / Math.max(0.5, nxt.rate);
            nxt.setRate(C.lockRate(nxt.rate, tw.baseIn(posA), err, beatWall), t);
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
        const needed = tw.baseIn(posA) - err / (2 * beatWall);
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
        const keepOut = cur.params.fader.value >= nxt.params.fader.value;
        const fadeEnd = t + RESCUE_FADE;
        const hold = ap => { if (ap.cancelAndHoldAtTime) ap.cancelAndHoldAtTime(t); else { const v = ap.value; ap.cancelScheduledValues(t); ap.setValueAtTime(v, t); } };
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
            nxt.el.currentTime = r.downIn - r.rate * (r.cutAt - t - 0.05);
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
        if (!nxt.started) return;
        const decks = { out: cur, in: nxt };
        while (tw.scheduled < tw.points.length) {
            const p = tw.points[tw.scheduled];
            const at = t + (p.pos - posA) / cur.rate + (tw.lag || 0);   // on the beat as it is heard
            if (at > t + LOOKAHEAD) break;
            const when = Math.max(at, t + 0.005);           // a missed point (busy tab) happens now
            for (const ev of C.automationEvents(tw.curves, p, tw.scheduled)) {
                const ap = decks[ev.deck].params[ev.param];
                const w = ev.dt ? Math.max(t + 0.002, when + ev.dt) : when;   // an FX step's short ramp starts just before the beat
                if (ev.type === 'set') ap.setValueAtTime(ev.value, w);
                else if (ev.type === 'exp') ap.exponentialRampToValueAtTime(Math.max(1, ev.value), w);
                else ap.linearRampToValueAtTime(ev.value, w);
            }
            tw.scheduled++;
        }
    }

    /** The outgoing deck is done: stop it, the incoming one becomes the
     * current deck and starts drifting back to its own tempo. */
    finishTransition(t) {
        const out = this.cur, inn = this.nxt, tw = this.tw;
        const posB = inn.pos(t);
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
        inn.drift = { from: inn.rate, bar: C.beatPhase(inn.grid.downbeats, posB), bars: C.driftBarsFor(inn.rate) };
        inn.lastBeat = null;
        this.cur = inn; this.nxt = out;
        out.clear();
        this.idx++;
        this.inTransition = false; this.tw = null; this.nxtReady = false; this.preloadToken = null;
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
        Object.assign(lp, { state: 'on', node, gain, deck: cur, t0: ta, shift: shift / sr });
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
        g.cancelScheduledValues(t); g.setValueAtTime(1, t + 0.01);
    }

    // ── the heard beat ────────────────────────────────────────────────────
    /** How far the deck's heard beats sit after where its clock (currentTime
     * and the beat grid) puts them, in seconds. The sound reaches the graph
     * through the media pipeline, and the grid comes from another decoder: on
     * MP3s the kicks come about 60 ms after the clock's beats (WAV: none). The
     * window's knob changes and effects are moved by it, so a cut or an effect
     * lands on the beat you hear, not 60 ms before it. Measured like a loop's
     * cut (loopShift): the kicks in the last LAG_WINDOW seconds of the deck's
     * recording against its grid. No clear kicks: the last good measure. */
    measureLag(d) {
        const sr = this.ctx.sampleRate, h = d.hist, ring = d.ring;
        if (!ring || !d.grid || h.length < 20) return this.audioLag;
        const tEnd = Math.min(ring.end / sr - 0.02, h[h.length - 1][0]), tStart = Math.max(h[0][0], tEnd - LAG_WINDOW);
        if (tEnd - tStart < 1.5) return this.audioLag;
        const interp = (k, v, x) => {                          // column k -> column 1 - k at x, linear in the history
            let lo = 0, hi = h.length - 1;
            while (hi - lo > 1) { const m = (lo + hi) >> 1; if (h[m][k] <= x) lo = m; else hi = m; }
            const a = h[lo], b = h[hi], f = (x - a[k]) / ((b[k] - a[k]) || 1);
            return a[1 - k] + f * (b[1 - k] - a[1 - k]);
        };
        const posStart = interp(0, 0, tStart), posEnd = interp(0, 0, tEnd), edge = (LAG_MAX + 0.02) * d.rate;
        const beats = d.grid.beats.filter(b => b > posStart + edge && b < posEnd - edge);
        const f0 = Math.round(tStart * sr), n = Math.round((tEnd - tStart) * sr);
        if (beats.length < 3 || !ring.has(f0, f0 + n)) return this.audioLag;
        const raw = ring.read(f0, n);
        const shift = loopShift(raw.l, raw.r, beats.map(b => Math.round(interp(1, 0, b) * sr) - f0), Math.round(LAG_MAX * sr));
        if (!shift) return this.audioLag;
        const lag = shift / sr;
        this.audioLag = this.lagCount++ ? 0.5 * (this.audioLag + lag) : lag;
        return lag;
    }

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
        const at = beats => t + (tw.posAtBeat(beats) - posA) / cur.rate + (tw.lag || 0);   // as heard
        const t0 = at(spec.startBeat), tDrop = at(spec.dropBeat);
        if (t0 - t > FX_ARM) return;
        this.lastFx = fx;
        if (t0 - this.ctx.currentTime < FX_MIN_LEAD) { fx.state = 'off'; fx.why = 'too late'; return; }
        Object.assign(fx, { t0, tDrop, beatWall: (tDrop - t0) / (spec.dropBeat - spec.startBeat), out: cur, inn: nxt, armedAt: t, lag: tw.lag || 0 });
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
        g.setValueAtTime(0, now); g.setValueCurveAtTime(gain, fx.t0, seconds);
        lp.setValueAtTime(C.LP_OFF, now); lp.setValueCurveAtTime(prog.lp, fx.t0, seconds);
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
        // The first repeat comes through a plain delay; the rest go round a feedback cycle, where Chrome runs a
        // delay one render quantum (128 frames) late on every pass: that one is a quantum shorter.
        const d0 = Math.min(3.9, spec.delayBeats * fx.beatWall);
        first.delayTime.value = d0; loop.delayTime.value = Math.max(128 / ctx.sampleRate, d0 - 128 / ctx.sampleRate);
        Object.assign(hp, { type: 'highpass' }); hp.frequency.value = 280; hp.Q.value = 0.7;
        Object.assign(lp, { type: 'lowpass' }); lp.frequency.value = 7000; lp.Q.value = 0.5;
        d.lp.connect(send); send.connect(first); first.connect(hp); hp.connect(lp); lp.connect(wet); wet.connect(this.volume);
        lp.connect(fb); fb.connect(loop); loop.connect(hp);
        send.gain.setValueAtTime(0, fx.t0 - FX_SEND_EARLY - 0.005); send.gain.linearRampToValueAtTime(1, fx.t0 - FX_SEND_EARLY);
        send.gain.setValueAtTime(1, fx.tDrop - FX_SEND_SHUT - C.FX_EDGE); send.gain.linearRampToValueAtTime(0, fx.tDrop - FX_SEND_SHUT);
        const tail = spec.tailBeats * fx.beatWall;
        wet.gain.setValueCurveAtTime(Float32Array.from({ length: 200 }, (_, k) => spec.wet * Math.pow(1 - k / 199, 1.5)), fx.tDrop, tail);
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
        send.gain.setValueCurveAtTime(Float32Array.from({ length: nPts }, (_, k) => {
            const x = k / (nPts - 1) * len;
            return Math.sin(Math.min(1, x / (len - C.FX_EDGE)) * Math.PI / 2) * C.clamp((len - x) / C.FX_EDGE, 0, 1);
        }), fx.t0, len);
        wet.gain.setValueCurveAtTime(Float32Array.from({ length: 200 }, (_, k) => spec.wet * (1 - k / 199)), fx.tDrop, spec.decay);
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
        const pattern = fx.pattern = C.scratchPattern(fx.beatWall, spec.beats);
        const reach = 0.25;                               // seconds of audio after the cue a stroke may reach (1.3 x 0.16 s + the reader's taps)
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
        const audio = C.renderScratch(L, R, sr, cue, pattern);
        const buf = ctx.createBuffer(2, audio.L.length, sr);
        buf.getChannelData(0).set(audio.L); buf.getChannelData(1).set(audio.R);
        const node = ctx.createBufferSource(), gain = ctx.createGain();
        node.buffer = buf; gain.gain.value = fx.level = spec.level * d.trim.gain.value;
        node.connect(gain).connect(this.volume);
        node.start(fx.t0);
        Object.assign(fx, { nodes: [node, gain], sources: [node], wet: gain, end: fx.tDrop + 0.1 });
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
        const url = d.streamUrl ? d.streamUrl(entry) : `/api/stream/${entry.track_id}`;
        fetch(url).then(r => (r.ok ? r.arrayBuffer() : Promise.reject(new Error('fetch ' + r.status))))
            .then(b => ctx.decodeAudioData(b))
            .then(buf => {
                if (d.entry !== entry) return;
                const sr = buf.sampleRate, tw = this.tw;
                const center = tw && this.nxt === d ? tw.endIn : (entry.play_from || 0);
                const from = Math.max(0, Math.floor((center - 6) * sr)), to = Math.min(buf.length, Math.ceil((center + 24) * sr));
                if (to - from < sr) return;
                const L = buf.getChannelData(0).slice(from, to), R = (buf.numberOfChannels > 1 ? buf.getChannelData(1) : buf.getChannelData(0)).slice(from, to);
                d.scratchSrc = { entry, offset: from / sr, L, R };
            })
            .catch(() => {})
            .finally(() => { if (d.scratchLoading === entry) d.scratchLoading = null; });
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
    skip() {
        if (this.mode !== 'playing' || this.inTransition || !this.nxt.entry) return false;
        const posA = this.cur.pos(this.ctx.currentTime);
        this.emit('skip', { track_id: this.cur.entry.track_id, position: posA });
        this.planWindow({ transition: C.skipTransition(this.cur.entry.transition), startOut: posA });   // planWindow moves it past the preroll
        return true;
    }

    /** A new plan from a nudge. Its first track is the one playing now: keep it
     * playing, take the new queue after it (after the running mix, if any). */
    applyPlan(plan) {
        this.plan = plan; this.planId = plan.plan_id || this.planId;
        const q = (plan.tracks || []).slice();
        if (this.inTransition) this.pendingQueue = q; else this.applyQueue(q);
    }

    applyQueue(tracks) {
        const curId = this.cur.entry && this.cur.entry.track_id;
        let start = tracks.findIndex(t => t.track_id === curId);
        const rest = start >= 0 ? tracks.slice(start + 1) : tracks;
        const curEntry = start >= 0 ? Object.assign({}, this.cur.entry, tracks[start]) : this.cur.entry;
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
        return this.playNow(entry, this.cur.entry === entry ? this.cur.grid : null);
    }

    onDeckEnded(d) {
        if (this.mode !== 'playing' || d !== this.cur) return;
        const t = this.ctx.currentTime, tw = this.tw;
        if (tw && tw.technique === 'segue') { tw.segue = tw.segue || { state: 'wait' }; tw.segue.endedAt = t; return; }   // segueTick goes on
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
        this.playNow(next, nd.entry === next ? nd.grid : null);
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
     * SEGUE_SILENT_FOR) or its file ended, at full level. Both at rate 1, no
     * lock, no EQ; an end of file is part of the plan, never a rescue. */
    segueTick(t, posA) {
        const tw = this.tw, cur = this.cur, nxt = this.nxt, sg = tw.segue || (tw.segue = { state: 'wait' });
        if (nxt.failed) return this.onDeckError(nxt, nxt.entry);
        if (!this.nxtReady) return;                        // the outgoing plays on meanwhile
        if (!sg.cued) {                                     // the incoming waits paused on its first sound
            sg.cued = true;
            nxt.setRate(1, t);
            nxt.setKnobs(Object.assign({}, C.DEFAULTS, { fader: tw.bars > 0 ? 0 : 1 }), t);
            nxt.el.currentTime = tw.startIn;
        }
        const ended = sg.endedAt != null || cur.el.ended || cur.el.currentTime >= (cur.el.duration || Infinity) - 0.02;
        if (sg.state === 'wait' && (posA >= tw.startOut - 0.02 || ended)) {
            this.inTransition = true; tw.startedEvent = true;
            this.emit('transition_start', { track_id: cur.entry.track_id, next_track_id: nxt.entry.track_id, technique: 'segue', bars: tw.bars, position: posA });
            if (tw.bars > 0 && !ended) {
                const tIn = t + SEGUE_LEAD, n = Math.max(16, Math.ceil(tw.overlap * 200)), g = C.segueCurves(n);
                for (const [d, c] of [[cur, g.out], [nxt, g.in]]) { holdAt(d.params.fader, t); d.params.fader.setValueAtTime(d === cur ? d.params.fader.value : 0, tIn - 0.001); d.params.fader.setValueCurveAtTime(c, tIn, tw.overlap); }
                Object.assign(sg, { state: 'xfade', tIn, until: tIn + tw.overlap });
                this.segueStart(t);
            } else sg.state = 'tail';
        }
        if (sg.state === 'tail') {
            // the gap counts from its last sound: found in its recording (a file
            // that ended needs no wait for silence); no recording: from now
            if (sg.silentAt == null) sg.silentAt = cur.ring ? this.silentSince(cur, t, ended ? 0.05 : SEGUE_SILENT_FOR) : ended ? t : null;
            if (ended && sg.endSeen == null) sg.endSeen = sg.endedAt != null ? sg.endedAt : t;
            if (sg.silentAt == null && ended && t > sg.endSeen + 0.5) sg.silentAt = sg.endSeen;   // nothing usable recorded
            if (sg.silentAt != null && t >= sg.silentAt + tw.gap - SEGUE_LEAD) {
                holdAt(cur.params.fader, t); cur.params.fader.linearRampToValueAtTime(0, t + 0.02);   // whatever is left of it (a hiss)
                Object.assign(sg, { state: 'gap', tIn: t + SEGUE_LEAD, until: t + SEGUE_LEAD });
                this.segueStart(t);
            }
        }
        if ((sg.state === 'xfade' || sg.state === 'gap') && t >= sg.until + 0.02) this.finishTransition(t);
    }

    /** The incoming song starts (it was cued paused on its first sound). */
    segueStart(t) {
        const nxt = this.nxt, entry = nxt.entry;
        nxt.started = true; nxt.seeks = 0; nxt.lastBeat = null; nxt.lastLock = null;
        this.played.push(entry.track_id);
        this.emit('track_start', { track_id: entry.track_id, position: this.tw.startIn });
        nxt.el.play().catch(() => this.onDeckError(nxt, entry));
    }

    /** When the deck went silent (its recording below SEGUE_SILENT_DB for the
     * last `quiet` seconds): the context time of its last sound, else null. */
    silentSince(d, t, quiet = SEGUE_SILENT_FOR) {
        const ring = d.ring, sr = this.ctx.sampleRate;
        if (!ring) return null;
        const n = Math.round(1.5 * sr), from = ring.end - n;
        if (!ring.has(from, ring.end)) return null;
        const { l, r } = ring.read(from, n), thr = Math.pow(10, SEGUE_SILENT_DB / 20), win = 256;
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
        this.hooks.onState({
            mode: this.mode, paused: this.paused, planId: this.planId, plan: this.plan, queue: this.queue, idx: this.idx,
            current: cur && cur.entry, grid: cur && cur.grid, position: posA, rate: cur ? cur.rate : 1,
            inTransition: this.inTransition, window: tw ? { technique: tw.technique, bars: tw.bars, tempo: tw.tempo,
                loop: tw.loop ? { bars: tw.loop.bars, on: tw.loop.state === 'on' } : null,
                startOut: tw.startOut, toMix: (tw.startOut - posA) / (cur.rate || 1) } : null,
            phaseError: this.inTransition ? this.lastPhaseError : null, lastTransition: this.lastTransition,
        });
    }
}

root.DJEngine = DJEngine;
DJEngine.loopShift = loopShift;     // for the loops test page
DJEngine.onsetSnap = onsetSnap;     // for the FX test page
})(typeof window !== 'undefined' ? window : globalThis);
