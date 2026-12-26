/* streamtest probe (init script, test only): what a slow link does to the Resident DJ.
 * - finds the engine (wraps the class the view constructs, as lagscope's probe does),
 * - main-thread stalls: a 10 ms timer, every late run over 60 ms with what the engine was doing,
 * - the audio clock against the wall clock from ctx.getOutputTimestamp() (a pair read together, so a
 *   stale main-thread copy of currentTime does not count): a lasting step = the output really went silent,
 * - every /api/stream fetch (start, headers, end, bytes) and every decodeAudioData (bytes, ms),
 * - the page's own sound-health events (starve, gap) are caught by the driver from /api/dj/events. */
(function () {
'use strict';
const S = window.__st = { engine: null, stalls: [], ots: [], fetches: [], decodes: [], notes: [], marks: [] };
const now = () => performance.now();

let Real = null;
Object.defineProperty(window, 'DJEngine', {
    configurable: true,
    get() { return Real; },
    set(C) { Real = class extends C { constructor(h) { super(h); S.engine = this; } }; },
});

const ofetch = window.fetch;
window.fetch = function (input, init) {
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (!/\/api\/stream\/|\/dj\/hooks\//.test(url)) return ofetch.apply(this, arguments);
    const rec = { url: url.replace(/^.*?(\/api\/|\/dj\/)/, '$1'), range: init && init.headers && init.headers.Range || '', t0: now(), th: null, t1: null, bytes: null };
    S.fetches.push(rec);
    return ofetch.apply(this, arguments).then(r => {
        rec.th = now(); rec.status = r.status;
        const ab = r.arrayBuffer.bind(r);
        r.arrayBuffer = () => ab().then(b => { rec.t1 = now(); rec.bytes = b.byteLength; return b; });
        return r;
    });
};

const BAC = window.BaseAudioContext || window.AudioContext;
if (BAC && BAC.prototype.decodeAudioData) {
    const od = BAC.prototype.decodeAudioData;
    BAC.prototype.decodeAudioData = function (data, ok, bad) {
        const rec = { bytes: data && data.byteLength, t0: now(), t1: null, seconds: null };
        S.decodes.push(rec);
        const done = b => { rec.t1 = now(); rec.seconds = b && b.duration; return b; };
        const p = od.call(this, data, b => { done(b); if (ok) ok(b); }, e => { rec.err = String(e); if (bad) bad(e); });
        return p && p.then ? p.then(done) : p;
    };
}

function state() {
    const e = S.engine;
    if (!e) return '';
    const d = (e.decks || []).filter(x => x.started && x.el && !x.el.paused).map(x => x.name).join('+');
    return `${e.mode || ''} decks ${d}${e.inTransition ? ' mix' : ''}${e.nxt && e.nxt.entry && !e.nxtReady ? ' loading' : ''}`;
}

let last = now();
setInterval(() => {
    const t = now(), dt = t - last;
    last = t;
    if (dt > 60 && document.visibilityState === 'visible') S.stalls.push({ t, ms: Math.round(dt - 10), what: state() });
}, 10);

// the view's own starve detector, replayed with its timing (100 ms timer, slip of wall - currentTime over 50 ms), timestamped
let vLast = null;
S.slips = [];
setInterval(() => {
    const e = S.engine, ctx = e && e.ctx;
    if (!ctx || ctx.state !== 'running' || e.mode !== 'playing') { vLast = null; return; }
    const t = now(), d = t / 1000 - ctx.currentTime;
    if (vLast != null && (d - vLast) * 1000 > 50) {
        const o = ctx.getOutputTimestamp ? ctx.getOutputTimestamp() : null;
        S.slips.push({ t, ms: Math.round((d - vLast) * 1000), ots: o ? o.performanceTime - o.contextTime * 1000 : null, what: state() });
    }
    vLast = d;
}, 100);

// the worklet feed: when a track's pieces go to a stretch deck (StretchDeck.loadChannels)
let wrapped = false, inLC = false;
setInterval(() => {
    if (wrapped || !window.DJStretch || !window.DJStretch.StretchDeck) return;
    wrapped = true;
    const P = window.DJStretch.StretchDeck.prototype, ol = P.loadChannels;
    P.loadChannels = function (chans, keep) {
        const rec = { kind: 'feed', t0: now(), t1: null, n: chans && (chans.length > 2 ? chans.length : chans[0] && chans[0].length) };
        S.marks.push(rec);
        inLC = true; let p;
        try { p = ol.call(this, chans, keep); } finally { inLC = false; }
        Promise.resolve(p).then(() => { rec.t1 = now(); S.marks.push({ kind: 'feed-end', t0: rec.t0, t1: rec.t1 }); });
        return p;
    };
    const os = P.loadStream;          // v8 STREAM2: an MP3 streamed in by the decoder (loadChannels then only for the fallback)
    if (os) P.loadStream = function (n, nch) {
        if (inLC) return os.call(this, n, nch);     // loadChannels' own (marked there)
        const rec = { kind: 'feed', t0: now(), t1: null, n, stream: true };
        S.marks.push(rec);
        const w = os.call(this, n, nch), end = w.end;
        w.end = () => end().then(r => { rec.t1 = now(); S.marks.push({ kind: 'feed-end', t0: rec.t0, t1: rec.t1 }); return r; });
        return w;
    };
}, 50);

// the output clock, 4 times a second
setInterval(() => {
    const e = S.engine, ctx = e && e.ctx;
    if (!ctx || ctx.state !== 'running' || !ctx.getOutputTimestamp) return;
    const o = ctx.getOutputTimestamp();
    if (!o || !(o.performanceTime > 0)) return;
    S.ots.push([now(), o.performanceTime - o.contextTime * 1000, ctx.currentTime, e.mode === 'playing' && !e.paused ? 1 : 0]);
}, 250);

S.drain = () => {
    const out = { stalls: S.stalls, slips: S.slips, ots: S.ots, notes: S.notes, marks: S.marks,
                  fetches: S.fetches.filter(f => f.t1 != null || f.done === false), decodes: S.decodes.filter(d => d.t1 != null),
                  state: state(), mem: performance.memory ? performance.memory.usedJSHeapSize : null };
    S.stalls = []; S.slips = []; S.ots = []; S.notes = []; S.marks = [];
    S.fetches = S.fetches.filter(f => f.t1 == null); S.decodes = S.decodes.filter(d => d.t1 == null);
    return out;
};
})();
