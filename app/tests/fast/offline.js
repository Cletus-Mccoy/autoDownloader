/* Tier 1 of the fast DJ tests, the in-page half: one planned mix rendered by the REAL engine
 * (dj_engine.js and its plugins, the stretch decks' AudioWorklets, the limiter) in an
 * OfflineAudioContext, faster than real time, recorded by lagscope's own probe.js.
 *
 * The engine's AudioContext is an OfflineAudioContext (window.AudioContext is swapped before
 * unlock). Its clock only moves while it renders: the loop below renders a few render quanta,
 * suspends, runs the engine's tick when 25 ms (TICK_MS) of context time have passed (the
 * engine's own ticker is replaced through the marked test hook root.__djFastTicker), lets the
 * page take its messages (worklet timelines, recorders, the probe's taps), and goes on.
 * While a fetch or a decode is under way the clock is held: the network is tier 2's, not this.
 * Driven by render.py: window.__fast.run(plan, opts) -> {notes, simS, wallS}.
 */
(function () {
'use strict';
const F = window.__fast = { notes: [], done: false, error: null, pending: 0, events: [] };
let ctx = null, tickFn = null;
// The stretch decks decode MP3 with an AudioDecoder where there is one (dj_engine.js mp3Support, v8 stream2): this
// page holds its clock and hands each track's samples to lagscope only around decodeAudioData, so without this the
// next deck's decode ran unheld and unseen and no mix was rendered ("no transition rendered", every tier 1 mix on
// 1b69268). The engine falls back to decodeAudioData, bit-exact to it (dj_stream_test); tier 2 plays the AudioDecoder.
try { Object.defineProperty(window, 'AudioDecoder', { value: undefined, configurable: true }); } catch (e) { window.AudioDecoder = undefined; }

// the engine's ticker: the loop calls it on the context clock (HOOK(fasttest) in dj_engine.js start())
window.__djFastTicker = fn => { tickFn = fn; return { stop: () => { if (tickFn === fn) tickFn = null; } }; };

// held clock while the page loads or decodes something (fetch -> body, decodeAudioData)
const hold = p => { F.pending++; const done = () => { F.pending--; }; p.then(done, done); return p; };
const realFetch = window.fetch.bind(window);
const streamIds = new WeakMap();       // a track's fetched bytes -> its id: the decode below hands the samples to render.py
F.uploads = []; F.posted = new Set();
window.fetch = (...a) => hold(realFetch(...a).then(r => {
    const m = /\/api\/stream\/(\d+)/.exec(String(a[0] && a[0].url || a[0]));
    for (const k of ['arrayBuffer', 'json', 'text', 'blob']) {
        const o = r[k].bind(r);
        r[k] = () => hold(o().then(v => { if (m && k === 'arrayBuffer') streamIds.set(v, +m[1]); return v; }));
    }
    return r;
}));
// each track as this page decoded it (the deck's own samples, mono int16): lagscope's templates and solo levels
const PCM_CHUNK = 1 << 21;      // samples per upload piece (4 MB)

function keepTrack(id, buf) {
    if (id == null || F.posted.has(id)) return;
    F.posted.add(id);
    const L = buf.getChannelData(0), R = buf.numberOfChannels > 1 ? buf.getChannelData(1) : L, pcm = new Int16Array(L.length);
    for (let i = 0; i < L.length; i++) pcm[i] = Math.max(-32767, Math.min(32767, Math.round((L[i] + R[i]) * 0.5 * 32767)));
    // in 4 MB pieces: Playwright copies each request body into its protocol events, and a 16-minute track
    // (hip hop 1621, 986 s) in one body passed node's 512 MB string limit and closed the browser (v8 tier 1)
    for (let o = 0; o < pcm.length; o += PCM_CHUNK)
        F.uploads.push(realFetch(`/fast/pcm/${id}?sr=${buf.sampleRate}&off=${o}&n=${pcm.length}`, { method: 'POST', body: pcm.slice(o, o + PCM_CHUNK).buffer }).catch(() => {}));
}

const yieldTask = () => new Promise(res => { const ch = new MessageChannel(); ch.port1.onmessage = () => res(); ch.port2.postMessage(0); });
const sleep = ms => new Promise(res => setTimeout(res, ms));

async function settle(capMs) {
    await yieldTask(); await yieldTask();          // worklet port messages posted in the last quanta
    const t0 = performance.now();
    while (F.pending > 0 && performance.now() - t0 < capMs) await sleep(2);
    if (F.pending > 0) F.notes.push(`clock moved on with ${F.pending} loads pending after ${capMs} ms`);
}

F.run = async (plan, opts) => {
    const o = Object.assign({ sr: 48000, seconds: 120, after: 8, stepQuanta: 3, tick: 0.025, wallCapS: 600 }, opts || {});
    const sr = o.sr, Q = 128 / sr;
    ctx = new OfflineAudioContext({ numberOfChannels: 2, length: Math.ceil(o.seconds * sr), sampleRate: sr });
    const realResume = OfflineAudioContext.prototype.resume.bind(ctx), realSuspend = OfflineAudioContext.prototype.suspend.bind(ctx);
    ctx.resume = () => Promise.resolve();          // the loop drives this clock, not the engine
    ctx.suspend = () => Promise.resolve();
    const dec = ctx.decodeAudioData.bind(ctx);
    ctx.decodeAudioData = (data, ok, bad) => {
        const id = streamIds.get(data);
        return hold(dec(data).then(b => { keepTrack(id, b); if (ok) ok(b); return b; }, e => { if (bad) bad(e); throw e; }));
    };
    window.AudioContext = window.webkitAudioContext = function () { return ctx; };

    const grids = new Map();
    const loadGrid = async entry => {
        if (grids.has(entry.track_id)) return grids.get(entry.track_id);
        const r = await fetch(`/api/dj/tracks/${entry.track_id}`);
        const a = r.ok ? await r.json() : null;
        grids.set(entry.track_id, a);
        return a;
    };
    const engine = new window.DJEngine({ emit: (type, f) => F.events.push(Object.assign({ type, t: ctx.currentTime }, f || {})), onState: () => {}, loadGrid });
    engine.unlock();
    // the probe instruments the engine from its own 50 ms timer: wait for its taps (worklets)
    const w0 = performance.now();
    while (!(window.__lagscope && window.__lagscope.tapped && Object.keys(window.__lagscope.taps).length >= 5) && performance.now() - w0 < 20000) await sleep(10);
    if (engine.masterReady) await engine.masterReady;
    await settle(20000);
    const wallStart = performance.now();
    let started = false, endAt = null;
    const fail = err => { F.error = String(err && err.stack || err); };
    const startP = engine.start(plan).catch(fail);
    // start() loads and starts track A; it needs no audio thread. Rendering begins once it is in.
    await startP;
    await settle(30000);
    let nextTick = 0, wRender = 0, wTick = 0, wSettle = 0, steps = 0;
    try {
        while (!F.error) {
            const target = (Math.floor(ctx.currentTime / Q + 1e-6) + o.stepQuanta) * Q;
            if (target >= o.seconds - Q) { F.notes.push('render length reached'); break; }
            const p = realSuspend(target);
            if (!started) { started = true; ctx.startRendering().catch(fail); } else realResume();
            const a0 = performance.now();
            await p;
            const a1 = performance.now(); wRender += a1 - a0; steps++;
            if (ctx.currentTime + 1e-9 >= nextTick) {
                nextTick += o.tick;
                if (nextTick < ctx.currentTime) nextTick = ctx.currentTime + o.tick;
                if (tickFn) { try { tickFn(); } catch (err) { F.notes.push('tick threw: ' + err); } }
            }
            const a2 = performance.now(); wTick += a2 - a1;
            await settle(30000);
            wSettle += performance.now() - a2;
            if (endAt == null && F.events.some(e => e.type === 'transition_end')) endAt = ctx.currentTime;
            if (endAt != null && ctx.currentTime >= endAt + o.after) break;
            if (endAt == null && engine.mode !== 'playing' && ctx.currentTime > 5) { F.notes.push('engine stopped: ' + engine.mode); break; }
            if ((performance.now() - wallStart) / 1000 > o.wallCapS) { F.notes.push('wall cap reached'); break; }
        }
    } catch (err) { fail(err); }
    // the mix's effect as the engine played it (an FX technique that fell back to a bare cut is a finding)
    { const f = engine.lastFx;
      if (f) F.notes.push(`fx ${f.kind} ${f.state}${f.why ? ' (' + f.why + ')' : ''} beats ${f.spec && f.spec.beats}` +
                          (f.source ? ` source ${f.source}` : '') + (f.patternSource ? ` pattern ${f.patternSource}` : '') +
                          (f.lateStart ? ` late ${f.lateStart.toFixed(3)} s` : '')); }
    try { engine.stop(true); } catch (err) { /* done anyway */ }
    await Promise.all(F.uploads);
    F.done = true;
    return { notes: F.notes, error: F.error, simS: ctx.currentTime, wallS: (performance.now() - wallStart) / 1000,
             transitionEnd: endAt, profile: { steps, renderS: wRender / 1000, tickS: wTick / 1000, settleS: wSettle / 1000 }, events: F.events.map(e => e.type) };
};
})();
