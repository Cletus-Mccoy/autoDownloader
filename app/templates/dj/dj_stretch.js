/* Resident DJ key lock: a time-stretching deck that plays an AudioBuffer at
 * any tempo with the pitch unchanged, on the AudioContext clock, sample-exact.
 *
 * Own code (no third-party parts). The method is WSOLA (waveform-similarity
 * overlap-add) locked to transients:
 *   - output is built from Hann frames of N samples, a new frame every N/4;
 *     each frame is an unchanged copy of the file, so the pitch never moves;
 *   - each frame's place in the file follows a timeline p(n): output sample n
 *     (AudioContext sample frame) -> file position, piecewise linear in n
 *     (start, seek, tempo changes are points on it, each at an exact sample);
 *   - between transients a frame may move up to TOL samples from p(n) to the
 *     spot that continues the previous frame best (no phasey smear);
 *   - a frame that holds a transient (kick, hat, click) is placed so that the
 *     transient sounds exactly at the output sample n where p(n) = its file
 *     position. Every frame holding it agrees, so a kick is one clean copy
 *     at the right sample: no flam, no drift, no pre-echo;
 *   - given the track's beats (setAnchors: a grid that sits on the kicks'
 *     attacks), a frame holding a beat locks to the beat itself: the kick is
 *     then on time even where the transient detector misses it (a soft or
 *     rolling kick under a bassline).
 * The node owns the whole file, so frames may read ahead: there is no
 * algorithmic latency. Output sample n is the file around p(n), always.
 *
 * Interface: see dj_stretch.md next to this file.
 */
(function (root) {
'use strict';

// The timeline (output sample -> file position). Shared by the page and the
// worklet: its source text is copied into the worklet, so both sides compute
// exactly the same mapping from the same events.
function DJStretchTimeline() {
    let ev = [], segs = [];
    // Each event becomes a segment {n0, p0, r, epoch}: from output sample n0 on,
    // p(n) = p0 + (n - n0) * r. A seek starts a new epoch (no continuity across it).
    function build(from) {
        for (let i = Math.max(0, from); i < ev.length; i++) {
            const e = ev[i], prev = i > 0 ? segs[i - 1] : null;
            if (e.kind === 'seek') {
                segs[i] = { n0: e.at, p0: e.offset, r: e.r != null ? e.r : (prev ? prev.r : 1), epoch: (prev ? prev.epoch : 0) + 1 };
            } else {
                const p0 = prev && prev.epoch ? prev.p0 + (e.at - prev.n0) * prev.r : NaN;
                segs[i] = { n0: e.at, p0, r: e.r, epoch: prev ? prev.epoch : 0 };
            }
        }
    }
    function place(e) {
        let i = ev.length;
        while (i > 0 && ev[i - 1].at > e.at) i--;
        ev.splice(i, 0, e);
        segs.splice(i, 0, null);
        return i;
    }
    return {
        reset() { ev = []; segs = []; },
        insert(e) { build(place(e)); return e; },
        move(id, at, offset) {
            const i = ev.findIndex(e => e.id === id);
            if (i < 0) return;
            const e = ev[i];
            ev.splice(i, 1); segs.splice(i, 1);
            e.at = at;
            if (offset != null) e.offset = offset;
            build(Math.min(i, place(e)));
        },
        segAt(n) {
            for (let i = segs.length - 1; i >= 0; i--) if (segs[i].n0 <= n) return segs[i];
            return null;
        },
        // like segAt, but before the first segment that one is extended back (frames that
        // start before the first heard sample still read the file, so the start is exact)
        frameSeg(n) { return this.segAt(n) || (segs.length && segs[0].epoch ? segs[0] : null); },
        pos(n) {
            const s = this.segAt(n);
            return s && s.epoch ? s.p0 + (n - s.n0) * s.r : NaN;
        },
        // first output sample >= from at which file position p is heard (NaN: never, as scheduled)
        timeOf(p, from) {
            for (let i = 0; i < segs.length; i++) {
                const s = segs[i], end = i + 1 < segs.length ? segs[i + 1].n0 : Infinity;
                if (!s.epoch || end <= from || !(s.r > 0)) continue;
                const n = s.n0 + (p - s.p0) / s.r;
                if (n >= Math.max(from, s.n0) && n < end) return n;
            }
            return NaN;
        },
        // forget segments that ended before output sample n
        prune(n) {
            let k = 0;
            while (k + 1 < segs.length && segs[k + 1].n0 <= n) k++;
            if (k) { ev.splice(0, k); segs.splice(0, k); }
        },
        get size() { return ev.length; },
    };
}

// Free a typed array's memory now: detach its buffer (ArrayBuffer.prototype.transfer(0)), so the
// bytes go at once instead of at the next GC. Shared by the page and the worklet (its source is
// copied in). A buffer that cannot be detached (an AudioBuffer's in some browsers) waits for the GC.
function dropArray(a) {
    try { if (a && a.buffer && a.buffer.byteLength && typeof a.buffer.transfer === 'function') a.buffer.transfer(0); } catch (e) { /* not detachable */ }
}

// The AudioWorklet side. Never called on the page: its source text is put in
// a Blob and loaded with audioWorklet.addModule (no extra file to serve).
function djStretchProcessor() {
    const RING = 16384;            // output ring (samples), a power of two
    const drop = dropArray;

    class DJStretchProcessor extends AudioWorkletProcessor {
        constructor(options) {
            super();
            const po = options.processorOptions || {};
            const N = po.frame || (sampleRate > 64000 ? 4096 : 2048);
            this.N = N; this.H = N >> 2;
            this.TOL = po.tolerance || (N >> 2);     // 512 samples at N = 2048: room to jump one bass period (down to 43 Hz)
            this.win = new Float32Array(N);
            for (let i = 0; i < N; i++) this.win[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / N);   // periodic: 4 overlaps sum to 2
            this.nch = (options.outputChannelCount && options.outputChannelCount[0]) || 2;
            this.acc = []; this.ring = [];
            for (let c = 0; c < this.nch; c++) { this.acc.push(new Float32Array(N)); this.ring.push(new Float32Array(RING)); }
            this.src = null; this.L = 0;
            this.anchors = null;                     // the track's beats (file samples, ascending), or null
            this.tl = DJStretchTimeline();
            this.qNext = 0;
            this.stats = { frames: 0, anchored: 0, searched: 0 };
            this.trace = po.trace ? [] : null;      // tests: every frame's decision
            // key shift (setPitch): frames read the file resampled by f = 2^(st/12) through a
            // windowed-sinc kernel the page sends. f === 1 takes the original path untouched.
            this.f = 1; this.kern = null; this.pq = []; this.prevF = 1; this.prevFrac = false;
            this.glide = null;                       // {from, to, kern, k, n}: a heard move glides over n frames
            this.fsc = new Float64Array(13);
            this.reset();
            this.port.onmessage = e => this.onMessage(e.data);
        }

        reset() {
            this.playing = false; this.startAt = Infinity; this.stopAt = Infinity;
            this.nextO = 0; this.lastCenter = -Infinity;
            this.prevA = 0; this.prevEpoch = -1; this.lastAnchor = -1; this.ended = false;
            this.tl.reset();
            for (const a of this.acc) a.fill(0);
        }

        onMessage(d) {
            const reply = (extra, transfer) => this.port.postMessage(Object.assign({ type: 'ack', id: d.id }, extra || {}), transfer || []);
            if (d.type === 'load') {
                this.reset();
                this.free();                             // the last track goes now, not at the worklet's next GC
                // d.n: the track comes in pieces ('chunk', see loadChannels); the arrays are made here (cheap)
                this.src = d.channels || Array.from({ length: d.nch || 2 }, () => new Float32Array(d.n));
                this.L = this.src[0].length; this.anchors = null; this.loadK = d.k;
                const nb = Math.ceil(this.L / 64) + 8;
                this.ef = new Float32Array(nb).fill(-1); this.eh = new Float32Array(nb); this.el = new Float32Array(nb);
                this.riseC = new Float32Array(nb).fill(-1);
                this.onPos = new Int32Array(nb).fill(-2); this.onStr = new Float32Array(nb);
                this.d4 = new Float32Array(nb * 16);       // mono, averaged over 4 samples (filled with the energies)
                reply({ type: 'loaded' });
            } else if (d.type === 'chunk') {        // a piece of the track being loaded (an older load's pieces are dropped)
                if (d.k === this.loadK && this.src) for (let c = 0; c < this.src.length; c++) this.src[c].set(d.ch[Math.min(c, d.ch.length - 1)], d.at);
                for (const a of d.ch) drop(a);           // copied: freed now (a track's pieces would wait for a GC)
                reply();
            } else if (d.type === 'start' && !this.playing) {
                let at = d.at, offset = d.offset;
                const shifted = at < this.qNext;
                // arrived late (a busy main thread): start on the next sample still to come, the
                // file moved on by what was missed, so every sample from there on is where it was asked
                if (shifted) { offset += (this.qNext - at) * (d.r != null ? d.r : 1); at = this.qNext; }
                this.reset();
                this.tl.insert({ id: d.id, kind: 'seek', at, offset, r: d.r });
                this.playing = true; this.startAt = at;
                this.nextO = at - (this.N - this.H);     // full overlap from the first heard sample on
                if (shifted) this.port.postMessage({ type: 'shifted', id: d.id, kind: 'start', at, offset });
                reply();
            } else if (d.type === 'start' || d.type === 'seek' || d.type === 'rate') {
                if (!this.playing) { reply(); return; }
                let at = d.at, offset = d.offset;
                // frames up to lastCenter are already made with the old timeline
                if (at <= this.lastCenter) {
                    const was = at;
                    at = Math.floor(this.lastCenter) + 1;
                    // a late jump keeps its timing too: the file moved on at the rate it plays there
                    if (d.type !== 'rate') { const sg = this.tl.segAt(at); offset += (at - was) * (sg && sg.r > 0 ? sg.r : 1); }
                    this.port.postMessage({ type: 'shifted', id: d.id, kind: d.type, at, offset: d.type !== 'rate' ? offset : undefined });
                }
                if (d.type === 'rate') this.tl.insert({ id: d.id, kind: 'rate', at, r: d.r });
                else this.tl.insert({ id: d.id, kind: 'seek', at, offset });
                reply();
            } else if (d.type === 'stop') {
                this.stopAt = Math.max(d.at, this.qNext);
                reply();
            } else if (d.type === 'read') {        // a copy of part of the track (tricks: scratches, chops)
                const a = Math.max(0, Math.floor(d.from)), b = Math.min(this.L, a + Math.max(0, Math.floor(d.n)));
                const channels = this.src && b > a ? this.src.map(c => c.slice(a, b)) : [];
                reply({ channels, from: a }, channels.map(c => c.buffer));     // moved to the page: no copy left here
            } else if (d.type === 'anchors') {
                this.anchors = d.list && d.list.length ? d.list : null;
                reply();
            } else if (d.type === 'pitch') {       // key shift from output sample d.at on (-1: the next frame)
                const e = { at: d.at < 0 ? -Infinity : d.at, f: d.f, kern: d.kern, taps: d.taps, glide: d.glide == null ? 8 : d.glide };
                let i = this.pq.length;
                while (i > 0 && this.pq[i - 1].at > e.at) i--;
                this.pq.splice(i, 0, e);
                reply();
            } else if (d.type === 'stats') {
                reply({ stats: this.stats, trace: this.trace });
            } else if (d.type === 'unload') {
                this.f = 1; this.kern = null; this.pq = []; this.prevF = 1; this.prevFrac = false; this.glide = null;
                this.reset(); this.free(); this.L = 0; this.anchors = null; this.loadK = null;
                reply();
            }
        }

        // let go of the track and its analysis at once (detached: freed now, not at the worklet's next GC)
        free() {
            for (const a of this.src || []) drop(a);
            for (const a of [this.ef, this.eh, this.el, this.riseC, this.d4, this.onPos, this.onStr]) drop(a);
            this.src = null; this.ef = this.eh = this.el = this.riseC = this.d4 = this.onPos = this.onStr = null;
        }

        m(i) {          // mono sample of the file (0 outside)
            if (i < 0 || i >= this.L) return 0;
            const s = this.src;
            return s.length > 1 ? (s[0][i] + s[1][i]) * 0.5 : s[0][i];
        }

        // energies of 64-sample blocks, computed 32 blocks at a time when first needed:
        // full band (ef), first difference = highs (eh), below ~150 Hz = kick (el); also fills d4
        energy(b) {
            if (b < 0 || this.ef[b] >= 0) return;
            const c0 = (b >> 5) << 5, c1 = Math.min(c0 + 32, this.ef.length);
            const k = 1 - Math.exp(-2 * Math.PI * 150 / sampleRate), d4 = this.d4;
            let y1 = 0, y2 = 0, prev = 0;
            for (let i = Math.max(0, c0 * 64 - 512); i < c0 * 64; i++) {      // warm the lowpass up
                const v = this.m(i); y1 += k * (v - y1); y2 += k * (y1 - y2); prev = v;
            }
            for (let bb = c0; bb < c1; bb++) {
                let f = 0, h = 0, l = 0;
                for (let i = bb * 64, e = i + 64; i < e; i++) {
                    const v = this.m(i), d = v - prev;
                    y1 += k * (v - y1); y2 += k * (y1 - y2);
                    f += v * v; h += d * d; l += y2 * y2; prev = v;
                    d4[i >> 2] += v * 0.25;
                }
                this.ef[bb] = f; this.eh[bb] = h; this.el[bb] = l;
            }
        }

        // how sharply block b rises (0: not a transient start). A band counts when the block is
        // well above the 16 blocks before it (ending 2 back: ~1000 samples, steady for bass)
        // and clearly above the block just before.
        rise(b) {
            if (b < 1 || b >= this.riseC.length) return 0;
            if (this.riseC[b] >= 0) return this.riseC[b];
            for (let j = Math.max(0, b - 17); j <= b; j++) this.energy(j);
            const ef = this.ef, eh = this.eh, el = this.el;
            let bf = 0, bh = 0, bl = 0, n = 0;
            for (let j = Math.max(0, b - 17); j <= b - 2; j++) { bf += ef[j]; bh += eh[j]; bl += el[j]; n++; }
            if (n) { bf /= n; bh /= n; bl /= n; }
            let r = 0;
            if (ef[b] >= 6.4e-4) {          // quieter than about -50 dBFS: no transient
                const rf = ef[b] / (bf + 6.4e-5), rh = eh[b] / (bh + 6.4e-6), rl = el[b] / (bl + 6.4e-5);
                if (rf > 4 && ef[b] > 2 * ef[b - 1]) r = Math.max(r, rf);
                if (rh > 4 && eh[b] > 2 * eh[b - 1]) r = Math.max(r, rh);
                if (rl > 3 && el[b] > 1.4 * el[b - 1]) r = Math.max(r, rl * 4 / 3 * 4.5);    // a kick outranks a hat
            }
            this.riseC[b] = r;
            return r;
        }

        // transient of the strongest rise within 6 blocks around b: its file sample, or -1 (cached)
        onset(b) {
            if (this.onPos[b] !== -2) return this.onPos[b];
            let pos = -1;
            const rb = this.rise(b);
            if (rb > 0) {
                let top = true;
                for (let j = b - 6; j <= b + 6 && top; j++) {
                    if (j === b) continue;
                    const rj = this.rise(j);
                    if (rj > rb || (rj === rb && j < b)) top = false;
                }
                if (top) {
                    let j0 = b;          // the cluster starts at its first clear rise
                    for (let j = b - 6; j < b; j++) if (this.rise(j) >= 0.25 * rb) { j0 = j; break; }
                    let peak = 0;
                    for (let i = b * 64; i < Math.min(this.L, b * 64 + 64); i++) peak = Math.max(peak, Math.abs(this.m(i)));
                    pos = j0 * 64;       // where exactly hardly matters: an error d moves the hit by d * (1 - 1/rate)
                    for (let i = Math.max(0, j0 * 64 - 63); i < b * 64 + 64; i++) {
                        if (Math.abs(this.m(i)) > 0.3 * peak) { pos = i; break; }
                    }
                    this.onStr[b] = Math.log(rb);
                }
            }
            this.onPos[b] = pos;
            return pos;
        }

        // the beat (setAnchors) nearest the middle of a frame starting at file sample a, or -1
        pickAnchor(a, lo, hi, f) {
            const A = this.anchors;
            let i0 = 0, i1 = A.length;
            while (i0 < i1) { const m = (i0 + i1) >> 1; if (A[m] < lo) i0 = m + 1; else i1 = m; }
            let best = -1, bestScore = 0;
            for (let i = i0; i < A.length && A[i] <= hi; i++) {
                const s = Math.round(A[i]);
                let score = this.win[f ? this.wIdx(s - a, f) : s - a];
                if (s === this.lastAnchor) score *= 1.5;      // keep the beat the previous frames locked to
                if (score > bestScore) { bestScore = score; best = s; }
            }
            return best;
        }

        // the transient a frame starting at file sample a should lock to, or -1
        // (f: a key-shifted frame, which spans N * f file samples from a, a may be fractional)
        pickOnset(a, f) {
            const N = this.N, span = f ? N * f : N;
            const lo = Math.max(0, f ? Math.ceil(a + span * 0.05) : a + Math.round(N * 0.05)), hi = Math.min(this.L - 1, f ? Math.floor(a + span * 0.95) : a + Math.round(N * 0.95));
            if (hi <= lo) return -1;
            if (this.anchors) { const s = this.pickAnchor(a, lo, hi, f); if (s >= 0) return s; }
            let best = -1, bestScore = 0;
            for (let b = Math.floor(lo / 64); b <= Math.floor(hi / 64); b++) {
                const s = this.onset(b);
                if (s < lo || s > hi) continue;
                // the strongest transient wins unless it sits at the very edge of the frame
                let score = this.onStr[b] * Math.sqrt(this.win[f ? this.wIdx(s - a, f) : s - a]);
                if (s === this.lastAnchor) score *= 1.5;      // keep the transient the previous frames locked to
                if (score > bestScore) { bestScore = score; best = s; }
            }
            return best;
        }

        // window index of file offset d in a frame resampled by f
        wIdx(d, f) { return Math.min(this.N - 1, Math.max(0, Math.round(d / f))); }

        // the start near aNom (within TOL) whose sound continues best from nat:
        // coarse on the 4x averaged mono copy (every 2nd value), then fine at full rate
        // (len: the overlap in file samples; a key-shifted frame passes (N - H) * f)
        // (frac: refine the best start between samples, a parabola through its neighbours' scores)
        search(nat, aNom, len, frac) {
            if (len === undefined) len = this.N - this.H;
            const T = this.TOL, d4 = this.d4;
            const lo = Math.max(0, Math.min(nat, aNom - T)), hi = Math.min(this.L, Math.max(nat, aNom + T) + len);
            if (hi - lo < len) return aNom;
            for (let b = lo >> 6; b <= (hi - 1) >> 6; b++) this.energy(b);
            const len4 = len >> 2, t0 = nat >> 2, n4 = d4.length;
            if (t0 < 0 || t0 + len4 >= n4) return aNom;
            let best = -Infinity, bestA = aNom;
            for (let a = aNom - T; a <= aNom + T; a += 8) {
                const c0 = a >> 2;
                if (c0 < 0 || c0 + len4 >= n4) continue;
                let xy = 0, xx = 0, yy = 0;
                for (let j = 0; j < len4; j += 2) {
                    const x = d4[t0 + j], y = d4[c0 + j];
                    xy += x * y; xx += x * x; yy += y * y;
                }
                if (xx < 1e-12) return aNom;
                const dev = (a - aNom) / T, sc = xy / Math.sqrt(xx * yy + 1e-12) - 0.25 * dev * dev;
                if (sc > best) { best = sc; bestA = a; }
            }
            const src = this.src, two = src.length > 1, s0 = src[0], s1 = two ? src[1] : src[0], L = this.L;
            const c = bestA; best = -Infinity;
            const fl = frac ? this.fsc : null, a0 = Math.max(aNom - T, c - 6), a1 = Math.min(aNom + T, c + 6);
            for (let a = Math.max(aNom - T, c - 6); a <= Math.min(aNom + T, c + 6); a++) {
                let xy = 0, xx = 0, yy = 0;
                const j0 = Math.max(0, -a, -nat), j1 = Math.min(len, L - a, L - nat);
                for (let j = j0; j < j1; j += 2) {
                    const x = s0[nat + j] + s1[nat + j], y = s0[a + j] + s1[a + j];
                    xy += x * y; xx += x * x; yy += y * y;
                }
                const dev = (a - aNom) / T, sc = xy / Math.sqrt(xx * yy + 1e-12) - 0.25 * dev * dev;
                if (fl) fl[a - a0] = sc;
                if (sc > best) { best = sc; bestA = a; }
            }
            if (fl && bestA > a0 && bestA < a1) {
                const y0 = fl[bestA - a0 - 1], y1 = fl[bestA - a0], y2 = fl[bestA - a0 + 1], den = y0 - 2 * y1 + y2;
                if (den < 0) return bestA + Math.max(-0.5, Math.min(0.5, 0.5 * (y0 - y2) / den));
            }
            return bestA;
        }

        synth() {
            if (this.pq.length) {          // key shift events due by this frame's middle
                const cen = this.nextO + this.N / 2;
                while (this.pq.length && this.pq[0].at <= cen) {
                    const e = this.pq.shift();
                    if (this.prevEpoch < 0 || !(e.glide > 0) || e.f === this.f) {      // not sounding yet (or asked): at once
                        this.f = e.f; this.kern = e.kern; if (e.kern) this.taps = e.taps; this.glide = null;
                    } else {
                        // heard: glide over e.glide frames (geometric), so overlapping frames never hold two
                        // keys far apart (that beats and dips); the kernel with the lower cutoff meanwhile
                        const useNew = e.kern && (e.f >= this.f || !this.kern);
                        this.glide = { from: this.f, to: e.f, kern: e.kern, taps: e.taps, k: 0, n: e.glide };
                        if (useNew) { this.kern = e.kern; this.taps = e.taps; }
                    }
                }
            }
            if (this.glide) {
                const g = this.glide;
                g.k++;
                if (g.k >= g.n) { this.f = g.to; this.kern = g.kern; if (g.kern) this.taps = g.taps; this.glide = null; }
                else this.f = g.from * Math.pow(g.to / g.from, g.k / g.n);
            }
            if (this.f !== 1 && this.kern) return this.synthP(this.f);
            if (this.prevFrac) {           // back from a shifted frame: continue where it ended, on a whole sample
                this.prevA = Math.round(this.prevA + this.H * (this.prevF - 1));
                this.prevF = 1; this.prevFrac = false;
            }
            const N = this.N, H = this.H, o = this.nextO, center = o + N / 2;
            const seg = this.tl.frameSeg(center);
            let a = null;
            if (seg && seg.epoch > 0) {
                const r = seg.r, c = seg.p0 + (center - seg.n0) * r;
                const aNom = Math.round(c - N / 2);
                a = aNom;
                if (this.prevEpoch === seg.epoch) {
                    const nat = this.prevA + H;
                    if (nat !== aNom && Math.abs(nat - aNom) <= this.TOL && aNom < this.L) { a = this.search(nat, aNom); this.stats.searched++; }
                }
                const s = this.pickOnset(a);
                if (this.trace) this.trace.push([o, aNom, a, s]);
                if (s >= 0) {
                    a = Math.round(s - N / 2 - (s - c) / r);
                    this.lastAnchor = s; this.stats.anchored++;
                }
                this.prevA = a; this.prevEpoch = seg.epoch;
                if (a >= this.L && !this.ended) {
                    this.ended = true;
                    this.port.postMessage({ type: 'ended', at: this.tl.timeOf(this.L, 0) });
                }
            }
            const w = this.win, M = RING - 1;
            for (let c = 0; c < this.nch; c++) {
                const acc = this.acc[c], ring = this.ring[c];
                if (a !== null && a < this.L) {
                    const src = this.src[Math.min(c, this.src.length - 1)];
                    const lo = Math.max(0, -a), hi = Math.min(N, this.L - a);
                    for (let i = lo; i < hi; i++) acc[i] += w[i] * src[a + i];
                }
                for (let i = 0; i < H; i++) ring[(o + i) & M] = acc[i] * 0.5;
                acc.copyWithin(0, H);
                acc.fill(0, N - H);
            }
            this.stats.frames++;
            this.nextO = o + H;
            this.lastCenter = center;
            this.tl.prune(center);
        }

        // synth() for a key-shifted frame: the same WSOLA, but each frame reads N * f file samples
        // (resampled to N through the kernel), so the pitch moves by f and the timeline does not.
        // A transient still sounds on the output sample where the timeline names it.
        synthP(f) {
            const N = this.N, H = this.H, o = this.nextO, center = o + N / 2;
            const seg = this.tl.frameSeg(center);
            let a = null;
            if (seg && seg.epoch > 0) {
                const r = seg.r, c = seg.p0 + (center - seg.n0) * r;
                const aNom = c - f * N / 2;
                a = aNom;
                // the transient is picked on the nominal frame (the original path picks it on the searched
                // one): a frame that locks to it is placed by it, so its search is skipped
                const s = this.pickOnset(aNom, f);
                if (s < 0 && this.prevEpoch === seg.epoch) {
                    const nat = this.prevA + H * this.prevF;
                    if (Math.abs(nat - aNom) <= this.TOL && aNom < this.L) {
                        const ni = Math.round(nat);
                        a = this.search(ni, Math.round(aNom), Math.round((N - H) * f), true) + (nat - ni);
                        this.stats.searched++;
                    }
                }
                if (this.trace) this.trace.push([o, aNom, a, s]);
                if (s >= 0) {
                    a = s - f * (N / 2 + (s - c) / r);    // the transient at file s sounds at output center + (s - c) / r
                    this.lastAnchor = s; this.stats.anchored++;
                }
                this.prevA = a; this.prevF = f; this.prevFrac = true; this.prevEpoch = seg.epoch;
                if (a >= this.L && !this.ended) {
                    this.ended = true;
                    this.port.postMessage({ type: 'ended', at: this.tl.timeOf(this.L, 0) });
                }
            }
            const w = this.win, M = RING - 1, K = this.kern, TAPS = this.taps, P = (K.length / TAPS) - 1, L = this.L, B = TAPS / 2 - 1;
            if (a !== null && a < L) {
                // output sample i reads the file at x = a + i * f through kernel row round(frac(x) * P);
                // both channels in one pass (each row read once); 8 taps written out
                const s0 = this.src[0], s1 = this.src[Math.min(1, this.src.length - 1)];
                const a0 = this.acc[0], a1 = this.acc[Math.min(1, this.nch - 1)], two = this.nch > 1, lim = L - B - 1;
                for (let i = 0; i < N; i++) {
                    const x = a + i * f;
                    if (x < B || x >= lim) continue;
                    const n = x | 0, k = (((x - n) * P + 0.5) | 0) * TAPS, b = n - B;
                    let v0, v1;
                    if (TAPS === 8) {
                        const q0 = K[k], q1 = K[k + 1], q2 = K[k + 2], q3 = K[k + 3], q4 = K[k + 4], q5 = K[k + 5], q6 = K[k + 6], q7 = K[k + 7];
                        v0 = q0 * s0[b] + q1 * s0[b + 1] + q2 * s0[b + 2] + q3 * s0[b + 3] + q4 * s0[b + 4] + q5 * s0[b + 5] + q6 * s0[b + 6] + q7 * s0[b + 7];
                        v1 = q0 * s1[b] + q1 * s1[b + 1] + q2 * s1[b + 2] + q3 * s1[b + 3] + q4 * s1[b + 4] + q5 * s1[b + 5] + q6 * s1[b + 6] + q7 * s1[b + 7];
                    } else {
                        v0 = 0; v1 = 0;
                        for (let j = 0; j < TAPS; j++) { const q = K[k + j]; v0 += q * s0[b + j]; v1 += q * s1[b + j]; }
                    }
                    a0[i] += w[i] * v0;
                    if (two) a1[i] += w[i] * v1;
                }
            }
            for (let c = 0; c < this.nch; c++) {
                const acc = this.acc[c], ring = this.ring[c];
                for (let i = 0; i < H; i++) ring[(o + i) & M] = acc[i] * 0.5;
                acc.copyWithin(0, H);
                acc.fill(0, N - H);
            }
            this.stats.frames++;
            this.nextO = o + H;
            this.lastCenter = center;
            this.tl.prune(center);
        }

        process(inputs, outputs) {
            const out = outputs[0], n = out[0].length, q = currentFrame;
            this.qNext = q + n;
            if (!this.playing || !this.src) return true;
            while (this.nextO < q + n) this.synth();
            const M = RING - 1, s0 = this.startAt, s1 = this.stopAt;
            for (let c = 0; c < out.length; c++) {
                const o = out[c], ring = this.ring[Math.min(c, this.nch - 1)];
                for (let i = 0; i < n; i++) {
                    const k = q + i;
                    o[i] = k >= s0 && k < s1 ? ring[k & M] : 0;
                }
            }
            if (q + n >= s1) {
                this.reset();
                this.port.postMessage({ type: 'stopped', at: s1 });
            }
            return true;
        }
    }
    registerProcessor('dj-stretch', DJStretchProcessor);
}

// The resampling kernel of a key shift by ratio f: `taps` taps (file samples n-taps/2+1 .. n+taps/2
// around position n + frac), Kaiser-windowed sinc, rows for frac = 0, 1/P .. 1, each summing to 1.
// The cutoff sits below the lower Nyquist (no aliasing when shifting up). Made on the page, so the
// audio thread never computes it.
const PITCH_TAPS = 8, PITCH_PHASES = 2048, kernels = new Map();
function besselI0(x) { let s = 1, t = 1; for (let k = 1; k < 30; k++) { t *= (x / (2 * k)) * (x / (2 * k)); s += t; if (t < 1e-12 * s) break; } return s; }
function pitchKernel(f, taps = PITCH_TAPS) {
    const key = `${f}/${taps}`;
    if (kernels.has(key)) return kernels.get(key);
    const T = taps, P = PITCH_PHASES, fc = 0.94 * Math.min(1, 1 / f), beta = T >= 16 ? 5 : 4, half = T / 2, i0b = besselI0(beta);
    const K = new Float32Array((P + 1) * T);
    for (let p = 0; p <= P; p++) {
        const frac = p / P;
        let sum = 0;
        for (let k = 0; k < T; k++) {
            const d = k - (half - 1) - frac, u = d / half;
            const win = Math.abs(u) >= 1 ? 0 : besselI0(beta * Math.sqrt(1 - u * u)) / i0b;
            const x = Math.PI * fc * d, sinc = d === 0 ? 1 : Math.sin(x) / x;
            K[p * T + k] = fc * sinc * win; sum += K[p * T + k];
        }
        for (let k = 0; k < T; k++) K[p * T + k] /= sum;
    }
    kernels.set(key, K);
    return K;
}

// A track goes to the worklet in pieces (see StretchDeck.loadChannels).
const LOAD_CHUNK = 0.5;          // seconds of audio per message (~190 KB stereo at 48 kHz)
const LOAD_IN_FLIGHT = 4;        // messages on the way at once

const SOURCE = `${DJStretchTimeline.toString()}\n${dropArray.toString()}\n(${djStretchProcessor.toString()})();\n`;
const modules = new WeakMap();

// Register the worklet once per AudioContext (or OfflineAudioContext).
function loadStretchModule(ctx) {
    if (!modules.has(ctx)) {
        const url = URL.createObjectURL(new Blob([SOURCE], { type: 'application/javascript' }));
        modules.set(ctx, ctx.audioWorklet.addModule(url).finally(() => URL.revokeObjectURL(url)));
    }
    return modules.get(ctx);
}

class StretchDeck {
    // Use createStretchNode(ctx, opts): it loads the worklet first.
    constructor(ctx, opts = {}) {
        this.ctx = ctx;
        this.sampleRate = ctx.sampleRate;
        this.channels = opts.channels || 2;
        this.frame = opts.frame || (ctx.sampleRate > 64000 ? 4096 : 2048);
        this.node = new AudioWorkletNode(ctx, 'dj-stretch', {
            numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [this.channels],
            processorOptions: { frame: this.frame, tolerance: opts.tolerance, trace: !!opts.trace },
        });
        this.latencySeconds = 0;     // output at context time t is the file at sourceTimeAt(t): no delay to add
        // A start/seek/rate change must reach the worklet this long before its time, or it is
        // moved later (onshift tells, and the timeline here follows). Add message slack on top.
        this.minLeadSeconds = (this.frame / 2 + 256) / ctx.sampleRate;
        this.tl = DJStretchTimeline();
        this._rate = 1;
        this.length = 0; this.duration = 0;
        this.playing = false; this.startAt = Infinity; this.stopAt = Infinity;
        this.onended = null; this.onshift = null;
        this._id = 0; this._wait = new Map(); this._pending = new Set(); this._loadK = 0;
        this.node.port.onmessage = e => this._message(e.data);
    }

    _post(m, transfer) {
        if (m.type === 'unload') this._loadK++;        // a load still sending its pieces stops
        if (m.id == null) m.id = ++this._id;
        const p = new Promise(res => this._wait.set(m.id, res));
        try { this.node.port.postMessage(m, transfer || []); }
        catch (e) { this._wait.delete(m.id); throw e; }     // e.g. a buffer that cannot be moved: the caller copies it
        this._pending.add(p);
        p.then(() => this._pending.delete(p));
        return p;
    }

    _message(d) {
        if (d.type === 'shifted') {
            this.tl.move(d.id, d.at, d.offset);
            if (d.kind === 'start') this.startAt = d.at;
            if (this.onshift) this.onshift({ kind: d.kind, time: d.at / this.sampleRate });
        } else if (d.type === 'ended') {
            if (this.onended) this.onended({ time: d.at / this.sampleRate });
        } else if (d.type === 'stopped') {
            if (this.stopAt === d.at) { this.playing = false; this.startAt = this.stopAt = Infinity; }
        }
        if (d.type === 'ack' || d.type === 'loaded') {
            const res = this._wait.get(d.id);
            if (res) { this._wait.delete(d.id); res(d); }
        }
    }

    _sample(when) { return Math.round(when * this.sampleRate); }

    // Give the deck a decoded track (same sample rate as the context). Resolves when the worklet has it.
    // Read piece by piece with copyFromChannel: getChannelData on a freshly decoded buffer makes Firefox build
    // the whole track as JS arrays first (~140 MB, 160-270 ms of main thread, measured 2026-12-23); a piece costs a few ms.
    load(buffer) {
        if (buffer.sampleRate !== this.sampleRate) throw new Error(`buffer at ${buffer.sampleRate} Hz, context at ${this.sampleRate} Hz`);
        return this.loadChannels(buffer, true);
    }

    // Same with plain Float32Arrays (copied in pieces; the caller keeps them). Resolves when the
    // worklet has all of it (null when a newer load or an unload came first).
    // The track goes over in LOAD_CHUNK-second pieces, at most LOAD_IN_FLIGHT on the way at once:
    // one message with a whole track (~90 MB) holds the audio thread for 0.4-0.7 s in Firefox
    // (every deck of the context goes silent: the "music stops for half a second" at each track
    // load); a piece costs it about a millisecond.
    // `chans` may also be an AudioBuffer: then each piece is copied out of it (copyFromChannel), never all of it at once.
    loadChannels(chans, keep = false) {
        const buf = chans && typeof chans.copyFromChannel === 'function' && !Array.isArray(chans) ? chans : null;
        const n = buf ? buf.length : chans[0].length;
        const nch = Math.min(buf ? buf.numberOfChannels : chans.length, this.channels);
        const w = this.loadStream(n, nch), step = w.step;
        const run = async () => {
            for (let at = 0; at < n; at += step) {
                const ch = [];
                for (let c = 0; c < nch; c++) {
                    if (!buf) { ch.push(chans[c].slice(at, Math.min(n, at + step))); continue; }
                    const x = new Float32Array(Math.min(n, at + step) - at);
                    buf.copyFromChannel(x, c, at);
                    ch.push(x);
                }
                if (!await w.put(ch)) return null;
            }
            return w.end();
        };
        // the caller's arrays (a decoded track, ~130 MB) go as soon as the pieces are out: detached,
        // so freed at once rather than at a GC (keep: load(buffer) leaves the caller's AudioBuffer alone)
        const release = () => { if (!keep && !buf) for (const a of chans) dropArray(a); };
        return run().then(r => { release(); return r; }, e => { release(); throw e; });
    }

    // A track of n samples (nch channels) that the caller hands over piece by piece, in order (v8 STREAM2:
    // a streaming decoder, so no decoded copy of the whole track ever sits on the page). Returns a writer:
    // put(channels) sends the next piece (its arrays are moved, not copied; resolves true when the next piece
    // may go: at most LOAD_IN_FLIGHT on the way; false once a newer load or an unload came first);
    // end() resolves { type: 'loaded' } when the worklet has all n samples, null when superseded or short.
    // step: the piece length loadChannels uses (any length works).
    loadStream(n, nch) {
        const k = ++this._loadK;
        this.length = n; this.duration = n / this.sampleRate;
        this.tl.reset(); this.playing = false; this.startAt = this.stopAt = Infinity;
        nch = Math.max(1, Math.min(nch, this.channels));
        const sent = [this._post({ type: 'load', k, n, nch })];
        let at = 0;
        const live = () => k === this._loadK;
        return {
            step: Math.max(128, Math.round(this.sampleRate * LOAD_CHUNK)),
            get live() { return live(); },
            get at() { return at; },
            put: async ch => {
                if (!live()) { for (const a of ch) dropArray(a); return false; }
                while (sent.length >= LOAD_IN_FLIGHT) await sent.shift();
                if (!live()) { for (const a of ch) dropArray(a); return false; }
                const m = Math.min(ch[0].length, n - at);
                if (m <= 0) { for (const a of ch) dropArray(a); return true; }
                const part = ch.slice(0, nch).map(a => (a.length > m ? a.subarray(0, m) : a));
                sent.push(this._post({ type: 'chunk', k, at, ch: part }, [...new Set(part.map(a => a.buffer))]));
                at += m;
                return true;
            },
            end: async () => { await Promise.all(sent); return live() && at >= n ? { type: 'loaded' } : null; },
        };
    }

    // Start playing at context time `when`, file second `offset` heard at exactly that time.
    start(when, offset = 0) {
        if (this.active) return this.seek(when, offset);     // the worklet treats it the same
        const id = ++this._id, at = this._sample(when);
        this.tl.reset();
        this.tl.insert({ id, kind: 'seek', at, offset: offset * this.sampleRate, r: this._rate });
        this.playing = true; this.startAt = at; this.stopAt = Infinity;
        return this._post({ type: 'start', id, at, offset: offset * this.sampleRate, r: this._rate });
    }

    // Jump: from context time `when` on, file second `offset` is heard at `when`.
    // The jump is a crossfade of one frame (frame/sampleRate s, 46 ms at 44.1 kHz) centred on `when`.
    seek(when, offset) {
        if (!this.active) return Promise.resolve();
        const id = ++this._id, at = this._sample(when);
        this.tl.insert({ id, kind: 'seek', at, offset: offset * this.sampleRate });
        return this._post({ type: 'seek', id, at, offset: offset * this.sampleRate });
    }

    // Tempo ratio (1.0156 = 128 -> 130 bpm), pitch unchanged, from context time `when` on.
    setRate(ratio, when) {
        if (!(ratio >= 0.5 && ratio <= 2)) throw new Error(`rate ${ratio} outside 0.5..2`);
        this._rate = ratio;
        if (!this.active) return Promise.resolve();
        if (when == null) when = this.ctx.currentTime + this.minLeadSeconds + 0.02;
        const id = ++this._id, at = this._sample(when);
        this.tl.insert({ id, kind: 'rate', at, r: ratio });
        return this._post({ type: 'rate', id, at, r: ratio });
    }
    setRatio(ratio, when) { return this.setRate(ratio, when); }

    // The track's beats (file seconds, ascending), from a grid that sits on the kicks' attacks:
    // a frame holding one locks to it (null: transients only). Send after load(); load() clears them.
    setAnchors(beats) {
        const list = beats && beats.length ? Float64Array.from(beats, b => b * this.sampleRate) : null;
        return this._post({ type: 'anchors', list }, list ? [list.buffer] : []);
    }
    get rate() { return this._rate; }

    // Key shift: `st` semitones (fractions allowed; the DJ uses -2..2) from context time `when` on
    // (default: the next frame, about 12 ms on). The tempo and the timeline stay as they are: the
    // shift is a resampling of every frame, so a kick still sounds on its timeline sample. 0 = the
    // original path, bit for bit. Keeps across load, start, seek and stop (load sets nothing).
    // opts.glide: frames a heard move glides over (default 8 = 93 ms at 44.1 kHz; 0 = a hard switch);
    // opts.taps: the kernel length (8: flat to about 16 kHz, -3 dB at 18 kHz in the worst phase).
    setPitch(st, when, opts = {}) {
        const taps = opts.taps || PITCH_TAPS, glide = opts.glide == null ? 8 : opts.glide;
        st = Number(st) || 0;
        if (!(Math.abs(st) <= 12)) throw new Error(`key shift ${st} st outside -12..12`);
        const f = st === 0 ? 1 : Math.pow(2, st / 12);
        this._pitch = st;
        const at = when == null ? -1 : this._sample(when);
        const kern = f === 1 ? null : pitchKernel(f, taps).slice();
        return this._post({ type: 'pitch', at, f, kern, taps, glide }, kern ? [kern.buffer] : []).then(() => true);
    }
    get pitch() { return this._pitch || 0; }

    // Silence from context time `when` on (sample-exact gate).
    stop(when) {
        if (!this.active) return Promise.resolve();
        const at = Math.max(this._sample(when), 0);
        this.stopAt = at;
        return this._post({ type: 'stop', at });
    }

    // Resolves once the worklet has every message sent so far.
    sync() { return Promise.all([...this._pending]); }

    // Playing as far as this side knows (a scheduled stop that has passed counts as stopped).
    get active() {
        if (this.playing && this.stopAt <= this.ctx.currentTime * this.sampleRate) { this.playing = false; this.startAt = this.stopAt = Infinity; }
        return this.playing;
    }

    // File second heard at context time t (NaN when silent). Exact for transients; between them
    // the sound may sit up to the tolerance (512 samples, 11.6 ms at 44.1 kHz) off, never drifting.
    sourceTimeAt(t) {
        const n = t * this.sampleRate;
        if (n < this.startAt || n >= this.stopAt) return NaN;
        return this.tl.pos(n) / this.sampleRate;
    }

    // Context time at which file second `src` will be heard (first time at or after `after`),
    // with everything scheduled so far. NaN when it will not be heard.
    contextTimeAt(src, after = this.ctx.currentTime) {
        const n = this.tl.timeOf(src * this.sampleRate, Math.max(after * this.sampleRate, this.startAt));
        return n < this.stopAt ? n / this.sampleRate : NaN;
    }

    // A copy of the track from file second `from`, `seconds` long: Promise of [Float32Array per channel]
    // (the deck holds the only copy of the track; this is how tricks get at its audio).
    read(from, seconds) { return this._post({ type: 'read', from: from * this.sampleRate, n: seconds * this.sampleRate }).then(d => d.channels || []); }
    // The same in samples: `n` samples from sample `from` (whole numbers, no rounding on the way).
    readFrames(from, n) { return this._post({ type: 'read', from, n }).then(d => d.channels || []); }
    stats() { return this._post({ type: 'stats' }).then(d => d.stats); }
    trace() { return this._post({ type: 'stats' }).then(d => d.trace); }
    connect(...args) { return this.node.connect(...args); }
    disconnect(...args) { return this.node.disconnect(...args); }
    dispose() { this._post({ type: 'unload' }); this.node.disconnect(); this.node.port.onmessage = null; }
}

async function createStretchNode(ctx, opts = {}) {
    await loadStretchModule(ctx);
    return new StretchDeck(ctx, opts);
}

root.DJStretch = { createStretchNode, loadStretchModule, StretchDeck, Timeline: DJStretchTimeline, pitchKernel };
})(typeof window !== 'undefined' ? window : globalThis);
