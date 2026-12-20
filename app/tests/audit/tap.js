/* Transition audit, the in-page half. Injected into the player page by
 * run_audit.py; touches no product code. It builds its own DJEngine (the real
 * dj_engine.js + dj_core.js the app serves), plays ONE planned transition
 * (track A from shortly before its mix, then B), and records:
 *   - raw sound of each deck before its EQ and fader (the timing truth),
 *   - each deck's output after the fader (+ its echo return),
 *   - the master after the compressor,
 * each stamped with the AudioContext frame, plus a log of what the engine
 * believed every tick (positions, rates, knob values, phase error), its
 * events, seeks and the transition window it built.
 */
(function () {
'use strict';
const TAP_JS = `class AuditTap extends AudioWorkletProcessor {
  constructor(o) {
    super();
    this.dec = o.processorOptions.dec;
    this.cap = Math.ceil(sampleRate / this.dec * 0.5);
    this.buf = new Float32Array(this.cap + 256); this.n = 0; this.acc = 0; this.k = 0;
    this.bufFrame = null;
    this.port.onmessage = () => this.flush();
  }
  flush() {
    if (this.n) this.port.postMessage({ frame: this.bufFrame, data: this.buf.slice(0, this.n) });
    this.n = 0; this.bufFrame = null;
  }
  process(inputs) {
    const inp = inputs[0];
    const l = inp && inp.length ? inp[0] : null, r = inp && inp.length > 1 ? inp[1] : l;
    const len = l ? l.length : 128;
    for (let i = 0; i < len; i++) {
      if (this.k === 0 && this.bufFrame === null) this.bufFrame = currentFrame + i;
      this.acc += l ? (l[i] + r[i]) * 0.5 : 0;
      if (++this.k === this.dec) { this.buf[this.n++] = this.acc / this.dec; this.acc = 0; this.k = 0; }
    }
    if (this.n >= this.cap) this.flush();
    return true;
  }
}
registerProcessor('audit-tap', AuditTap);`;

const DECK_DEC = 2;            // decks at half the context rate (Nyquist 11-12 kHz): transients, kicks, levels
const MASTER_DEC = 1;          // master at full rate: clicks need the top end

/** A made-up track for the self-test, with a KNOWN beat: kick on every beat
 * (with a short attack click), hats on the 8ths, a clap on 2 and 4, optional
 * rolling 16th bassline (acid) and an optional silent intro. The analysis it
 * reports puts the beats `gridShiftMs` away from where they really sound, so
 * the audit can be checked against a known error. */
function synthTrack(spec, sr) {
    const bpm = spec.bpm, beat = 60 / bpm, dur = spec.duration || 210, n = Math.floor(dur * sr);
    const x = new Float32Array(n);
    let seed = spec.seed || 1;
    const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 * 2 - 1; };
    const silentUntil = (spec.silentBars || 0) * 4 * beat;
    const add = (t0, len, f) => { const i0 = Math.floor(t0 * sr); for (let i = 0; i < len * sr && i0 + i < n; i++) if (i0 + i >= 0) x[i0 + i] += f(i / sr); };
    for (let k = 0; k * beat < dur; k++) {
        const t = k * beat + (spec.audioOffset || 0);
        if (t < silentUntil) continue;
        let ph = 0;
        add(t, 0.25, u => { const f = 50 + 90 * Math.exp(-u * 30); ph += 2 * Math.PI * f / sr; return 0.8 * Math.sin(ph) * Math.exp(-u * 12); });
        add(t, 0.002, () => 0.5 * rnd());                                   // the kick's attack click
        for (const h of [0, 0.5]) add(t + h * beat, 0.03, u => 0.12 * rnd() * Math.exp(-u * 150));
        if (k % 2 === 1) add(t, 0.12, u => 0.25 * rnd() * Math.exp(-u * 30));
        if (spec.acid) for (const q of [0.25, 0.5, 0.75]) { let p2 = 0; add(t + q * beat, 0.09, u => { p2 += 2 * Math.PI * 55 / sr; return 0.5 * ((p2 / Math.PI) % 2 - 1) * Math.exp(-u * 20); }); }
    }
    // high-pass the made-up noise a little: a running difference on the hat/clap band is enough
    const pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) pcm[i] = Math.max(-32767, Math.min(32767, Math.round(x[i] * 0.6 * 32767)));
    const hdr = new DataView(new ArrayBuffer(44));
    const w = (o, str) => { for (let i = 0; i < str.length; i++) hdr.setUint8(o + i, str.charCodeAt(i)); };
    w(0, 'RIFF'); hdr.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt '); hdr.setUint32(16, 16, true);
    hdr.setUint16(20, 1, true); hdr.setUint16(22, 1, true); hdr.setUint32(24, sr, true); hdr.setUint32(28, sr * 2, true);
    hdr.setUint16(32, 2, true); hdr.setUint16(34, 16, true); w(36, 'data'); hdr.setUint32(40, n * 2, true);
    const url = URL.createObjectURL(new Blob([hdr.buffer, pcm.buffer], { type: 'audio/wav' }));
    const shift = (spec.gridShiftMs || 0) / 1000;
    const beats = [];
    for (let k = 0; k * beat < dur; k++) beats.push(k * beat + (spec.audioOffset || 0) + shift);
    return { url, analysis: { bpm, beats, downbeats: beats.filter((_, i) => i % 4 === 0), duration: dur, replay_gain: -7,
                              bar_seconds: 4 * beat, phrases: beats.filter((_, i) => i % 32 === 0) } };
}

async function run(A, B, opts) {
    const o = Object.assign({ post: 12, timeout: 240 }, opts);
    const C = window.DJCore;
    const events = [], log = [], seeks = [], windows = [], errors = [];
    const grids = new Map();
    const synth = new Map();
    if (o.synth) for (const [entry, spec] of [[A, o.synth.A], [B, o.synth.B]]) synth.set(entry.track_id, synthTrack(spec, 44100));
    const loadGrid = async entry => {
        if (synth.has(entry.track_id)) return synth.get(entry.track_id).analysis;
        if (grids.has(entry.track_id)) return grids.get(entry.track_id);
        const r = await fetch(`/api/dj/tracks/${entry.track_id}`);
        const a = r.ok ? await r.json() : null;
        grids.set(entry.track_id, a);
        return a;
    };
    let ctx = null;
    const engine = new window.DJEngine({
        emit: (type, f) => events.push(Object.assign({ type, t: ctx ? ctx.currentTime : 0, wall: performance.now() }, f)),
        onState: () => {}, loadGrid, keyLock: o.keyLock !== false,
        streamUrl: o.synth ? (entry => synth.has(entry.track_id) ? synth.get(entry.track_id).url : `/api/stream/${entry.track_id}`) : undefined,
    });
    engine.unlock();
    ctx = engine.ctx;
    await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([TAP_JS], { type: 'text/javascript' })));
    const sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
    const taps = {};
    const tap = (name, nodes, dec) => {
        const node = new AudioWorkletNode(ctx, 'audit-tap', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1],
                                                              processorOptions: { dec } });
        const chunks = [];
        node.port.onmessage = e => chunks.push([e.data.frame, e.data.data, performance.now()]);
        for (const n of nodes) n.connect(node);
        node.connect(sink);
        taps[name] = { node, chunks, dec };
    };
    const [dA, dB] = engine.decks;             // deck A starts as the current (outgoing) deck
    tap('rawA', [dA.trim], DECK_DEC); tap('rawB', [dB.trim], DECK_DEC);
    tap('outA', [dA.fader, dA.echoReturn], DECK_DEC); tap('outB', [dB.fader, dB.echoReturn], DECK_DEC);
    tap('master', [engine.analyser], MASTER_DEC);
    for (const d of engine.decks) d.el.addEventListener('seeked', () => seeks.push({ deck: d.name, t: ctx.currentTime, pos: d.el.currentTime,
                                                                                   fader: d.params.fader.value }));
    // The tick log: what the engine believed, each tick.
    const origTick = engine.tick.bind(engine);
    let lastTw = null;
    engine.tick = () => {
        origTick();
        const t = ctx.currentTime, tw = engine.tw;
        if (tw && tw !== lastTw) {
            lastTw = tw;
            windows.push({ t, technique: tw.technique, bars: tw.bars, tempo: tw.tempo, rateOut: tw.rateOut, rateIn: tw.rateIn,
                           startOut: tw.startOut, endOut: tw.endOut, startIn: tw.startIn, endIn: tw.endIn,
                           glideStart: tw.glideStart, durationWall: tw.durationWall, firstAudibleBar: tw.firstAudibleBar,
                           loop: tw.loop ? { bars: tw.loop.bars } : null, curves: tw.curves, transition: tw.transition,
                           outDeck: engine.cur.name });
        }
        const row = [t, performance.now()];
        for (const d of engine.decks) {
            const p = d.params;
            row.push(d.started ? d.pos(t) : null, d.el.currentTime, d.rate, p.fader.value, p.low.value, p.mid.value, p.high.value,
                     p.hp.value, p.lp.value, p.echo.value, d.srcGain.gain.value);
        }
        row.push(engine.cur.name, engine.inTransition ? 1 : 0, engine.inTransition ? (engine.lastPhaseError || 0) : null,
                 tw && tw.loop ? (tw.loop.state || '') : '', tw && tw.rescue ? 1 : 0);
        log.push(row);
    };
    const gridOf = d => d.grid ? { beats: d.grid.beats, downbeats: d.grid.downbeats, bpm: d.grid.bpm, synthetic: d.grid.synthetic } : null;
    let gA = null, gB = null;
    const t0wall = performance.now();
    try {
        // a stream that never becomes playable must not hang the run
        await Promise.race([engine.start({ plan_id: 'audit', tracks: [A, B] }),
                            new Promise((_, no) => setTimeout(() => no(new Error('track A did not start in 60 s')), 60000))]);
    } catch (e) { errors.push('start: ' + e.message); }
    // Real time: the audio clock against the wall clock (a render thread that
    // cannot keep up falls behind), and the browser's own underrun counts.
    const rt = { clock: [], playout0: null };
    const playout = () => { const s = ctx.playoutStats; return s ? { underrunDuration: s.underrunDuration, underrunEvents: s.underrunEvents, fallbackFramesEvents: s.fallbackFramesEvents, totalFramesDuration: s.totalFramesDuration } : null; };
    try { rt.playout0 = playout(); } catch (e) { /* not in this browser */ }
    // Wait for the end of the transition plus `post` seconds, or a timeout.
    await new Promise(resolve => {
        const iv = setInterval(() => {
            rt.clock.push([performance.now() / 1000, ctx.currentTime]);
            if (!gA && engine.tw) { gA = gridOf(engine.cur); gB = gridOf(engine.nxt); }
            const end = events.find(e => e.type === 'transition_end');
            const tooLong = (performance.now() - t0wall) / 1000 > o.timeout || errors.some(e => e.startsWith('start:'));
            if ((end && ctx.currentTime > end.t + o.post) || tooLong || engine.mode !== 'playing') {
                if (tooLong) errors.push('timeout');
                if (engine.mode !== 'playing') errors.push('engine mode ' + engine.mode);
                clearInterval(iv); resolve();
            }
        }, 100);
    });
    // the audio clock's worst slip behind the wall clock over any stretch, ms
    let slip = 0, lo = Infinity;
    for (const [w, c] of rt.clock) { const d = w - c; lo = Math.min(lo, d); slip = Math.max(slip, d - lo); }
    let playout1 = null; try { playout1 = playout(); } catch (e) { /* none */ }
    const realtime = { clock_slip_ms: Math.round(slip * 10000) / 10, seconds: rt.clock.length ? rt.clock[rt.clock.length - 1][1] - rt.clock[0][1] : 0,
                       playout_start: rt.playout0, playout_end: playout1, decks: engine.decks.map(d => d.el.constructor.name || 'Audio') };
    for (const k in taps) taps[k].node.port.postMessage('flush');
    await new Promise(r => setTimeout(r, 300));
    const lastRescue = engine.lastRescue;
    engine.stop(true);
    // Each tap: one Int16 array from its first frame on (gaps filled with zeros), base64.
    const out = {};
    for (const [name, tp] of Object.entries(taps)) {
        const ch = tp.chunks;
        if (!ch.length) { out[name] = null; continue; }
        const f0 = ch[0][0], last = ch[ch.length - 1];
        const n = Math.floor((last[0] - f0) / tp.dec) + last[1].length;
        const pcm = new Int16Array(n);
        let peak = 0;
        for (const [f, data] of ch) {
            const at = Math.floor((f - f0) / tp.dec);
            for (let i = 0; i < data.length && at + i < n; i++) {
                const v = data[i]; if (Math.abs(v) > peak) peak = Math.abs(v);
                pcm[at + i] = Math.max(-32767, Math.min(32767, Math.round(v * 16384)));   // headroom: 2x full scale
            }
        }
        let s = ''; const bytes = new Uint8Array(pcm.buffer);
        for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        out[name] = { frame0: f0, dec: tp.dec, scale: 16384, peak, b64: btoa(s),
                      wall: ch.map(c => [c[0], c[2]]).filter((_, i) => i % 4 === 0) };
    }
    return { sampleRate: ctx.sampleRate, realtime, events, log, seeks, windows, errors, gridA: gA, gridB: gB, lastRescue,
             logCols: ['t', 'wall', ...['A', 'B'].flatMap(d => ['pos', 'el', 'rate', 'fader', 'low', 'mid', 'high', 'hp', 'lp', 'echo', 'src'].map(c => c + d)),
                       'cur', 'inTr', 'phaseErr', 'loop', 'rescue'],
             taps: out };
}

window.DJAudit = { run };
})();
