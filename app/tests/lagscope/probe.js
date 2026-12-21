/* lagscope, the in-page half. Added as an init script before the player's own
 * scripts run; changes no product code and no sound. It finds the engine the
 * view builds (by wrapping window.DJEngine), then records:
 *   - every media event of both decks (waiting, stalled, seeking, ...) with
 *     readyState, buffered ranges, network state, on the AudioContext clock,
 *   - every seek and rate change the engine makes on a deck,
 *   - main-thread long tasks and the engine's tick gaps,
 *   - per tick what the engine believed (positions, rates, faders, phase
 *     error, heard lag per deck, audio offset, audio correction),
 *   - the raw sound of each deck (before EQ and fader: the timing truth)
 *     and the master after the compressor, as AudioWorklet taps.
 * The driver (lagscope.py) drains it about once a second.
 */
(function () {
'use strict';
const TAP_JS = `class LagTap extends AudioWorkletProcessor {
  constructor(o) {
    super();
    this.dec = o.processorOptions.dec;
    this.cap = Math.ceil(sampleRate / this.dec * 0.25);
    this.buf = new Float32Array(this.cap + 256); this.n = 0; this.acc = 0; this.k = 0; this.bufFrame = null; this.aligned = false;
  }
  process(inputs) {
    const inp = inputs[0];
    const l = inp && inp.length ? inp[0] : null, r = inp && inp.length > 1 ? inp[1] : l;
    const len = l ? l.length : 128;
    for (let i = 0; i < len; i++) {
      if (!this.aligned) { if ((currentFrame + i) % this.dec) continue; this.aligned = true; }   // every tap on the same frames: taps subtract exactly
      if (this.k === 0 && this.bufFrame === null) this.bufFrame = currentFrame + i;
      this.acc += l ? (l[i] + r[i]) * 0.5 : 0;
      if (++this.k === this.dec) { this.buf[this.n++] = this.acc / this.dec; this.acc = 0; this.k = 0; }
    }
    if (this.n >= this.cap) { this.port.postMessage({ frame: this.bufFrame, data: this.buf.slice(0, this.n) }); this.n = 0; this.bufFrame = null; }
    return true;
  }
}
registerProcessor('lag-tap', LagTap);
class PeakTap extends AudioWorkletProcessor {
  constructor() { super(); this.n = 0; this.pk = 0; this.f0 = null; this.out = []; }
  process(inputs) {
    const inp = inputs[0];
    if (this.f0 === null) this.f0 = currentFrame;
    for (let c = 0; inp && c < inp.length; c++) { const x = inp[c]; for (let i = 0; i < x.length; i++) { const v = x[i] < 0 ? -x[i] : x[i]; if (v > this.pk) this.pk = v; } }
    this.n += 128;
    if (this.n >= 2048) { this.out.push(this.f0, this.pk); this.n = 0; this.pk = 0; this.f0 = null;
      if (this.out.length >= 64) { this.port.postMessage(this.out); this.out = []; } }
    return true;
  }
}
registerProcessor('peak-tap', PeakTap);`;

const S = window.__lagscope = {
    engine: null, ctx: null, t0wall: performance.now(),
    media: [], seeks: [], rates: [], longtasks: [], ticks: [], events: [], windows: [], notes: [],
    taps: {}, tapped: false, tickGaps: [], loads: [], frames: 0, firstSoundWall: null, firstSoundCtx: null,
};
const now = () => (S.ctx ? S.ctx.currentTime : null);
S.plansSeen = []; S.pitch = []; S.layerRows = []; S.fx = []; S.peaks = {};
// --strip-perform (the 2-deck baseline): the plan without effects, layers, key shifts and jumps
const PERFORM_TRACK = ['effects', 'layers', 'key_shift', 'key_moves', 'jumps'], PERFORM_TR = ['effects', 'layers'];
S.capturePlan = (plan, how) => {
    try {
        if (window.__lagscopeStrip && plan && Array.isArray(plan.tracks)) {
            for (const tr of plan.tracks) {
                for (const k of PERFORM_TRACK) delete tr[k];
                if (tr.transition) { for (const k of PERFORM_TR) delete tr.transition[k]; if (tr.transition.shape === 'double_drop') delete tr.transition.shape; }
            }
        }
        if (plan && Array.isArray(plan.tracks)) S.plansSeen.push({ how, t: now(), plan: JSON.parse(JSON.stringify(plan)) });
    } catch (err) { S.notes.push('plan capture failed: ' + err); }
};
const pitchOf = d => { const el = d && d.el; return el ? (el._pitch != null ? el._pitch : (el.pitch || 0)) : 0; };
const ranges = tr => { const o = []; try { for (let i = 0; i < tr.length; i++) o.push([+tr.start(i).toFixed(2), +tr.end(i).toFixed(2)]); } catch (e) { /* none */ } return o; };

// 1. Find the engine: wrap the class the view constructs.
let Real = null;
Object.defineProperty(window, 'DJEngine', {
    configurable: true,
    get() { return Real; },
    set(C) {
        Real = class extends C {
            constructor(hooks) {
                const emit = hooks.emit;
                hooks = Object.assign({}, hooks, {
                    emit: (type, f) => { S.events.push(Object.assign({ type, t: now(), wall: performance.now() }, f || {}));
                                         if (type === 'transition_start' && S.injectDip) { try { S.injectDip(); } catch (err) { S.notes.push('inject failed: ' + err); } }
                                         return emit(type, f); },
                });
                super(hooks);
                S.engine = this;
            }
            start(plan) { S.capturePlan(plan, 'start'); return super.start(plan); }
            applyPlan(plan) { S.capturePlan(plan, 'apply'); return super.applyPlan(plan); }
        };
    },
});

// 2. Long tasks on the main thread (the engine's tick and the visuals share it).
try {
    new PerformanceObserver(list => {
        for (const e of list.getEntries()) S.longtasks.push([e.startTime, e.duration, now()]);
    }).observe({ type: 'longtask', buffered: true });
} catch (e) { S.notes.push('no longtask observer'); }

// 3. Once the engine has its decks: media events, seeks, rates, the tick log, the taps.
function instrumentDeck(d) {
    const el = d.el;
    const evs = ['loadstart', 'loadedmetadata', 'canplay', 'canplaythrough', 'play', 'playing', 'pause', 'waiting', 'stalled',
                 'seeking', 'seeked', 'suspend', 'emptied', 'ended', 'error', 'ratechange'];
    for (const type of evs) el.addEventListener(type, () => {
        S.media.push({ deck: d.name, type, t: now(), wall: performance.now(), cur: el.currentTime, rs: el.readyState,
                       ns: el.networkState, buf: ranges(el.buffered), src: (el.currentSrc || '').split('/').pop(),
                       fader: d.params ? d.params.fader.value : null, paused: el.paused });
    });
    // every seek the engine makes, with how loud the deck was at that moment. The deck may be a media
    // element or the engine's own exact player (StretchPlayer / BufferPlayer): take currentTime from
    // wherever its prototype chain defines it, and log seekAt too.
    let proto = null;
    for (let o = Object.getPrototypeOf(el); o && !proto; o = Object.getPrototypeOf(o)) proto = Object.getOwnPropertyDescriptor(o, 'currentTime') || null;
    const logSeek = (from, to, extra) => S.seeks.push(Object.assign({ deck: d.name, t: now(), wall: performance.now(), from, to,
        fader: d.params ? d.params.fader.value : null, rs: el.readyState, buffered: el.buffered ? ranges(el.buffered) : [] }, extra || {}));
    if (proto && proto.get && proto.set) {
        Object.defineProperty(el, 'currentTime', {
            configurable: true,
            get() { return proto.get.call(el); },
            set(v) { try { logSeek(proto.get.call(el), v); } catch (e) { /* logging only */ } proto.set.call(el, v); },
        });
    }
    if (typeof el.seekAt === 'function') {
        const orig = el.seekAt.bind(el);
        el.seekAt = (when, pos) => { try { logSeek(el.currentTime, pos, { when }); } catch (e) { /* logging only */ } return orig(when, pos); };
    }
    // track load: from load() to canplay (fetch + decode on the exact decks)
    if (typeof el.load === 'function') {
        const origLoad = el.load.bind(el);
        el.load = () => {
            const rec = { deck: d.name, src: String(el.src || '').split('/').pop(), wall: performance.now(), t: now() };
            const done = () => { rec.ms = Math.round(performance.now() - rec.wall); S.loads.push(rec); el.removeEventListener('canplay', done); };
            el.addEventListener('canplay', done);
            return origLoad();
        };
    }
    S.deckKind = el instanceof HTMLMediaElement ? 'media' : (el.constructor && el.constructor.name) || 'other';
}

// the first moment the master carries sound (after Start): start-to-first-sound
function firstSound(data) {
    if (S.firstSoundWall != null) return;
    for (let i = 0; i < data.length; i += 8) if (Math.abs(data[i]) > 0.003) { S.firstSoundWall = performance.now(); S.firstSoundCtx = now(); return; }
}

function startTaps(engine) {
    const ctx = engine.ctx;
    const sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
    const [dA, dB] = engine.decks;
    const plan = [['rawA', [dA.trim], 2], ['rawB', [dB.trim], 2], ['master', [engine.analyser], 1]];
    S.tapKind = ctx.audioWorklet ? 'worklet' : 'scriptprocessor';
    if (!ctx.audioWorklet) {
        // An insecure origin (plain http to an IP) has no AudioWorklet, the
        // engine falls back to ScriptProcessorNodes too: record the same way,
        // on the main thread. Lost buffers show as gaps in the frame numbers.
        for (const [name, nodes, dec] of plan) {
            const sp = ctx.createScriptProcessor(4096, 2, 1);
            const t = S.taps[name] = { dec, chunks: [] };
            sp.onaudioprocess = e => {
                const b = e.inputBuffer, l = b.getChannelData(0), r = b.numberOfChannels > 1 ? b.getChannelData(1) : l;
                const n = Math.floor(l.length / dec), out = new Float32Array(n);
                for (let i = 0; i < n; i++) { let a = 0; for (let k = 0; k < dec; k++) a += l[i * dec + k] + r[i * dec + k]; out[i] = a / (2 * dec); }
                t.chunks.push([Math.round(e.playbackTime * ctx.sampleRate), out, performance.now()]);
                if (name === 'master') firstSound(out);
            };
            for (const n of nodes) n.connect(sp);
            sp.connect(sink);
            t.node = sp;
        }
        return Promise.resolve();
    }
    // each deck after its own gain, EQ, filters and fader, before the sum (a side branch: the heard path is unchanged)
    const inj = window.__lagscopeInject;
    if (inj) {
        // TEST ONLY (--inject-dip): a gain after each fader, so a known level fault can be put into a mix
        for (const d of [dA, dB]) {
            const g = ctx.createGain();
            d.fader.disconnect(); d.fader.connect(g); g.connect(engine.volume);
            d.injGain = g;
        }
        S.injected = [];
        // at each mix's start: the incoming deck held at inj.value for inj.beats beats, inj.at of the way into the mix
        S.injectDip = () => {
            const e = engine, tw = e.tw, t = ctx.currentTime;
            if (!tw || !e.nxt || !e.nxt.injGain || !tw.durationWall) return;
            const b = e.cur.grid && e.cur.grid.beats, n = b ? b.length : 0;
            const beat = n > 8 ? (b[n >> 1] - b[(n >> 1) - 4]) / 4 / (e.cur.rate || 1) : 0.47;
            const t0 = t + inj.at * tw.durationWall, t1 = t0 + inj.beats * beat, g = e.nxt.injGain.gain;
            g.setValueAtTime(1, t0 - 0.001); g.linearRampToValueAtTime(inj.value, t0 + 0.005);
            g.setValueAtTime(inj.value, t1 - 0.005); g.linearRampToValueAtTime(1, t1);
            S.injected.push({ t0, t1, deck: e.nxt.name, value: inj.value, at: t });
        };
    }
    plan.push(['postA', [inj ? dA.injGain : dA.fader], 2], ['postB', [inj ? dB.injGain : dB.fader], 2]);
    const tap = (name, nodes, dec) => {
        const node = new AudioWorkletNode(ctx, 'lag-tap', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], processorOptions: { dec } });
        const t = S.taps[name] = { dec, chunks: [] };
        node.port.onmessage = e => { t.chunks.push([e.data.frame, e.data.data, performance.now()]); if (name === 'master') firstSound(e.data.data); };
        for (const n of nodes) n.connect(node);
        node.connect(sink);
    };
    return ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([TAP_JS], { type: 'text/javascript' }))).then(() => {
        for (const [name, nodes, dec] of plan) tap(name, nodes, dec);
        // HOOK(B3): layer decks C and D (dj_decks.js) appear later, only for a plan with layers: the same raw and post taps,
        // added on the next drain (rawC, postC, rawD, postD). Stored like the others; per-deck analysis of them is B9's.
        S.tapFx = () => {
            const r = engine.rack;
            if (!r || !r.units) return;
            for (const n of Object.keys(r.units)) if (!S.taps['fxin' + n]) { tap('fxin' + n, [r.units[n].beat.input], 2); tap('fxout' + n, [r.units[n].beat.output], 2);
                if (r.units[n].color) { tap('fxcin' + n, [r.units[n].color.input], 2); tap('fxcout' + n, [r.units[n].color.output], 2); } }
            if (r.master && !S.taps.fxinM) { tap('fxinM', [r.master.input], 2); tap('fxoutM', [r.master.output], 2); }
            const peak = (name, node) => {
                if (S.peaks[name] || !node) return;
                const pn = new AudioWorkletNode(ctx, 'peak-tap', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1] });
                S.peaks[name] = []; pn.port.onmessage = ev => { S.peaks[name].push(...ev.data); };
                node.connect(pn); pn.connect(sink);
            };
            peak('out', engine.analyser); peak('masterIn', engine.masterIn);
        };
        S.tapLater = () => { for (const d of engine.decks.slice(2)) if (!S.taps['raw' + d.name]) { tap('raw' + d.name, [d.trim], 2); tap('post' + d.name, [d.fader], 2); } };
    });
}

function wrapTick(engine) {
    const orig = engine.tick.bind(engine);
    let lastWall = null, lastTw = null;
    engine.tick = () => {
        const w0 = performance.now();
        if (lastWall != null) { const gap = w0 - lastWall; if (gap > 60) S.tickGaps.push([w0, gap, now()]); }
        lastWall = w0;
        orig();
        const e = engine, t = e.ctx.currentTime, tw = e.tw;
        if (tw && tw !== lastTw) {
            lastTw = tw;

            S.windows.push({ t, technique: tw.technique, bars: tw.bars, tempo: tw.tempo, startOut: tw.startOut, endOut: tw.endOut,
                             startIn: tw.startIn, endIn: tw.endIn, durationWall: tw.durationWall, outDeck: e.cur.name,
                             outTrack: e.cur.entry && e.cur.entry.track_id, inTrack: e.nxt.entry && e.nxt.entry.track_id,
                             gridOut: e.cur.grid ? { beats: e.cur.grid.beats, downbeats: e.cur.grid.downbeats, bpm: e.cur.grid.bpm } : null,
                             gridIn: e.nxt.grid ? { beats: e.nxt.grid.beats, downbeats: e.nxt.grid.downbeats, bpm: e.nxt.grid.bpm } : null });
        }
        const row = [t, w0, performance.now() - w0];
        for (const d of e.decks.slice(0, 2)) {   // HOOK(B3): A and B only; layer decks C/D would shift the columns of tickCols
            row.push(d.started ? d.pos(t) : null, d.el.currentTime, d.rate, d.params.fader.value, d.lag, d.lagN, d.el.readyState == null ? null : d.el.readyState, d.el.paused ? 1 : 0, d.params.low.value);
        }
        for (const d of e.decks) {                // key shifts as they happen (any deck)
            const st = pitchOf(d), last = S.lastPitch ? S.lastPitch[d.name] : undefined;
            if (st !== last) { (S.lastPitch = S.lastPitch || {})[d.name] = st; S.pitch.push([t, d.name, st]); }
        }
        if (e.layers && typeof e.layers.readState === 'function' && (!S.lastLayerT || t - S.lastLayerT >= 0.25)) {
            S.lastLayerT = t;
            try {
                for (const L of e.layers.readState(t) || []) {
                    const host = e.decks.find(x => x.name === L.host), ld = e.decks.find(x => x.name === L.deck);
                    S.layerRows.push([t, L.deck, L.id, L.kind, L.role, L.track_id, L.state, L.host, host && host.entry ? host.entry.track_id : null,
                                      L.phaseErrMs, L.gain, pitchOf(ld), ld && ld.started ? ld.pos(t) : null]);
                }
            } catch (err) { /* layers busy */ }
        }
        if (e.rack && !e.rack.__lagscope) wrapRack(e.rack);
        row.push(e.cur.name, e.inTransition ? 1 : 0, e.inTransition || (e.nxt && e.nxt.started) ? (e.lastPhaseError == null ? null : e.lastPhaseError) : null,
                 e.audioOffset, tw ? (tw.audioCorr || 0) : null, tw && tw.rescue ? 1 : 0);
        S.ticks.push(row);
    };
}

// Every effect the rack arms: when it plays and how (its handle's times are read again at each drain: a stop moves them).
function wrapRack(rack) {
    rack.__lagscope = true;
    const arm = rack.arm.bind(rack);
    S.fxHandles = [];
    rack.arm = (deck, move, clock) => {
        const h = arm(deck, move, clock);
        const rec = { deck: deck === 'master' ? 'master' : (deck && deck.name) || String(deck), type: move && move.type, recipe: move && move.recipe,
                      unit: h && h.unit ? h.unit.kind : null, armed: now(), dropped: !h, params: move && move.params, tail_beats: move && move.tail_beats };
        S.fx.push(rec);
        if (h) S.fxHandles.push([rec, h]);
        return h;
    };
}
function fxRefresh() {
    for (const [rec, h] of S.fxHandles || []) {
        Object.assign(rec, { t0: h.t0, t1: h.t1, tailEnd: h.tailEnd, beats: h.beats, tail: h.tail, beatSec: h.beatSec0, stopped: !!h.stopped,
                             p: h.p ? JSON.parse(JSON.stringify(h.p)) : null });
    }
}

S.tickCols = ['t', 'wall', 'tickMs', ...['A', 'B'].flatMap(d => ['pos', 'el', 'rate', 'fader', 'lag', 'lagN', 'rs', 'paused', 'low'].map(c => c + d)),
              'cur', 'inTr', 'phaseErr', 'audioOffset', 'audioCorr', 'rescue'];

const iv = setInterval(() => {
    const e = S.engine;
    if (!e || !e.ctx || !e.decks || S.tapped) return;
    S.tapped = true; S.ctx = e.ctx;
    for (const d of e.decks) { try { instrumentDeck(d); } catch (err) { S.notes.push('instrument failed: ' + err); } }
    try { wrapTick(e); } catch (err) { S.notes.push('tick wrap failed: ' + err); }
    try { startTaps(e).catch(err => S.notes.push('taps failed: ' + err)); } catch (err) { S.notes.push('taps failed: ' + err); }
    S.notes.push('secure context ' + window.isSecureContext + ', audioWorklet ' + !!e.ctx.audioWorklet + ', decks ' + S.deckKind);
    clearInterval(iv);
}, 50);

// 3b. Frames the page paints (the visuals and the decks view draw on requestAnimationFrame).
(function countFrames() { S.frames++; requestAnimationFrame(countFrames); })();

// 4. The driver drains this about once a second.
const b64 = pcm => { let s = ''; const bytes = new Uint8Array(pcm.buffer); for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000)); return btoa(s); };
S.drain = () => {
    const out = { taps: {} };
    if (S.tapLater && S.engine && S.engine.decks && S.engine.decks.length > 2) { try { S.tapLater(); } catch (err) { S.notes.push('layer taps failed: ' + err); } }   // HOOK(B3)
    if (S.tapFx && S.engine && S.engine.rack) { try { S.tapFx(); } catch (err) { S.notes.push('fx taps failed: ' + err); } }
    for (const k of ['media', 'seeks', 'longtasks', 'ticks', 'events', 'windows', 'notes', 'tickGaps', 'loads', 'plansSeen', 'pitch', 'layerRows']) { out[k] = S[k]; S[k] = []; }
    fxRefresh(); out.fx = S.fx;          // the whole list each time (times move on a stop); the driver keeps the last
    out.peaks = {}; for (const k of Object.keys(S.peaks)) { out.peaks[k] = S.peaks[k]; S.peaks[k] = []; }
    try {
        const e2 = S.engine;
        out.perf = { pluginErrors: e2 && e2.pluginErrors || 0,
                     rackTick: e2 && e2.rack && e2.rack.tickMs ? e2.rack.tickMs.slice(-400) : null, rackDropped: e2 && e2.rack ? e2.rack.dropped : null,
                     rackDrops: e2 && e2.rack ? (e2.rack.drops || []).slice(-10) : null,
                     layers: e2 && e2.layers && e2.layers.stats ? e2.layers.stats() : null, nDecks: e2 && e2.decks ? e2.decks.length : 0 };
    } catch (err) { /* stats are optional */ }
    if (S.injected) { out.injected = S.injected; S.injected = []; }
    out.frames = S.frames; out.wall = performance.now(); out.firstSoundWall = S.firstSoundWall; out.firstSoundCtx = S.firstSoundCtx;
    try { const m = performance.memory; if (m) out.heap = [m.usedJSHeapSize, m.totalJSHeapSize]; } catch (e) { /* not Chrome */ }
    for (const [name, tp] of Object.entries(S.taps)) {
        const ch = tp.chunks; tp.chunks = [];
        out.taps[name] = ch.map(([f, data, w]) => {
            const pcm = new Int16Array(data.length);
            for (let i = 0; i < data.length; i++) pcm[i] = Math.max(-32767, Math.min(32767, Math.round(data[i] * 16384)));
            return [f, tp.dec, w, b64(pcm)];
        });
    }
    const e = S.engine;
    if (e && e.ctx) {
        out.ctx = { t: e.ctx.currentTime, sr: e.ctx.sampleRate, baseLatency: e.ctx.baseLatency, outputLatency: e.ctx.outputLatency,
                    state: e.ctx.state, mode: e.mode, inTransition: e.inTransition, nxtReady: e.nxtReady, idx: e.idx,
                    queueLen: e.queue.length, cur: e.cur && e.cur.name,
                    curTrack: e.cur && e.cur.entry ? e.cur.entry.track_id : null, nxtTrack: e.nxt && e.nxt.entry ? e.nxt.entry.track_id : null,
                    toMix: e.tw && e.cur ? (e.tw.startOut - e.cur.pos(e.ctx.currentTime)) / (e.cur.rate || 1) : null,
                    lastRescue: e.lastRescue };
        try { const ts = e.ctx.getOutputTimestamp(); out.ctx.outTs = [ts.contextTime, ts.performanceTime, performance.now()]; } catch (err) { /* old browser */ }
    }
    return out;
};
})();
