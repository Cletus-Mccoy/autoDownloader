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

async function run(A, B, opts) {
    const o = Object.assign({ post: 12, timeout: 240 }, opts);
    const C = window.DJCore;
    const events = [], log = [], seeks = [], windows = [], errors = [];
    const grids = new Map();
    const loadGrid = async entry => {
        if (grids.has(entry.track_id)) return grids.get(entry.track_id);
        const r = await fetch(`/api/dj/tracks/${entry.track_id}`);
        const a = r.ok ? await r.json() : null;
        grids.set(entry.track_id, a);
        return a;
    };
    let ctx = null;
    const engine = new window.DJEngine({
        emit: (type, f) => events.push(Object.assign({ type, t: ctx ? ctx.currentTime : 0, wall: performance.now() }, f)),
        onState: () => {}, loadGrid,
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
        await engine.start({ plan_id: 'audit', tracks: [A, B] });
    } catch (e) { errors.push('start: ' + e.message); }
    // Wait for the end of the transition plus `post` seconds, or a timeout.
    await new Promise(resolve => {
        const iv = setInterval(() => {
            if (!gA && engine.tw) { gA = gridOf(engine.cur); gB = gridOf(engine.nxt); }
            const end = events.find(e => e.type === 'transition_end');
            const tooLong = (performance.now() - t0wall) / 1000 > o.timeout;
            if ((end && ctx.currentTime > end.t + o.post) || tooLong || engine.mode !== 'playing') {
                if (tooLong) errors.push('timeout');
                if (engine.mode !== 'playing') errors.push('engine mode ' + engine.mode);
                clearInterval(iv); resolve();
            }
        }, 100);
    });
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
    return { sampleRate: ctx.sampleRate, events, log, seeks, windows, errors, gridA: gA, gridB: gB, lastRescue,
             logCols: ['t', 'wall', ...['A', 'B'].flatMap(d => ['pos', 'el', 'rate', 'fader', 'low', 'mid', 'high', 'hp', 'lp', 'echo', 'src'].map(c => c + d)),
                       'cur', 'inTr', 'phaseErr', 'loop', 'rescue'],
             taps: out };
}

window.DJAudit = { run };
})();
