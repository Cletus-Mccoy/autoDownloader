"""Kick offsets from each deck's own channel, found with each track's own template.

The mix is recorded per deck (after that deck's gain, EQ and fader, before the
sum) and on the master. Each deck channel holds one track only, so its beats
are found with that track's template (kicktime.track_template, built from the
isolated file as Chrome decodes it, the same samples the deck plays) and
kicktime.find_beats around where the engine believes the beats are. Pairing
the two decks' hits gives the flam (incoming minus outgoing); each deck's hits
against its own believed beats give the engine's scheduling error, separately.

run_synthetic() checks the measurement itself: two real tracks played in the
browser with a known offset between their grids, recorded through the same
taps, read back with the same code.
"""

import base64

import numpy as np

# One track as the deck has it: its grid (the analysis) and its sound, decoded by Chrome at 44.1 kHz, mono.
TRACK_JS = r"""async (id) => {
  const g = await (await fetch(`/api/dj/tracks/${id}`)).json();
  const buf = await (await fetch(`/api/stream/${id}`)).arrayBuffer();
  const off = new OfflineAudioContext(1, 44100, 44100);
  const ab = await off.decodeAudioData(buf);
  const L = ab.getChannelData(0), R = ab.numberOfChannels > 1 ? ab.getChannelData(1) : L;
  const pcm = new Int16Array(L.length);
  for (let i = 0; i < L.length; i++) pcm[i] = Math.max(-32767, Math.min(32767, Math.round((L[i] + R[i]) * 0.5 * 32767)));
  let s = ''; const bytes = new Uint8Array(pcm.buffer);
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return { id, beats: g.beats, bpm: g.bpm, version: g.analysis_version || null, sr: ab.sampleRate, pcm: btoa(s) };
}"""


def track_from_page(d):
    """(audio float mono, beats, sample rate) from TRACK_JS's answer."""
    audio = np.frombuffer(base64.b64decode(d["pcm"]), dtype=np.int16).astype(np.float64) / 32767.0
    return audio, np.asarray(d["beats"], dtype=float), float(d["sr"])


OFF_GRID_MS = 3.0     # a hit its own file puts this far from the track's usual place on its grid is not its kick


def own_hits(kt, audio, beats, sr, tpl):
    """(beats, lag ms): where the track's own file has each grid beat's hit, with its own template, against the beat
    (NaN where the file has none), or None."""
    if tpl is None or not len(beats):
        return None
    times, _score = kt.find_beats(audio, sr, tpl, np.asarray(beats, dtype=float))
    return np.asarray(beats, dtype=float), (times - np.asarray(beats, dtype=float) - tpl["attack"]) * 1000.0


def on_grid(own, positions):
    """Per track position (s): True where its own file has a hit on the track's usual place on its grid (within
    OFF_GRID_MS of its median), so a match there is the track's kick. v8 techswap (2026-12-24): go loco 1914 has a
    section with almost no kick (113-140 s: 5 hits in 63 beats, all 6.6 ms early in the file itself; its kicks
    elsewhere sit -0.1 ms); a mix there read those 5 hits against the incoming's kicks as a 7 ms flam, in both
    browsers, although the engine played the file exactly on its grid. No own hits known: every position counts."""
    pos = np.asarray(positions, dtype=float)
    if own is None:
        return np.ones(len(pos), dtype=bool)
    beats, lag = own
    ok = np.isfinite(lag)
    if ok.sum() < 16:
        return np.ones(len(pos), dtype=bool)
    med = float(np.median(lag[ok]))
    k = np.clip(np.searchsorted(beats, pos), 1, len(beats) - 1)
    k = np.where(np.abs(beats[k - 1] - pos) < np.abs(beats[k] - pos), k - 1, k)
    near = np.abs(beats[k] - pos) < 0.05
    return ~near | (np.isfinite(lag[k]) & (np.abs(lag[k] - med) <= OFF_GRID_MS))


class Templates:
    """Per track id: its kicktime template (cached), from the isolated decode, and where its own file has its hits."""

    def __init__(self, kt):
        self.kt = kt
        self.tpl = {}
        self.info = {}
        self.own = {}

    def add(self, tid, audio, beats, sr):
        tpl = self.kt.track_template(audio, beats, sr)
        self.tpl[tid] = tpl
        self.own[tid] = own_hits(self.kt, audio, beats, sr, tpl)
        own = self.kt.grid_offsets(audio, beats, sr)        # the grid against the file itself (should be ~0)
        self.info[tid] = {"attack_ms": None if tpl is None else round(tpl["attack"] * 1000, 2),
                          "grid_vs_own_file_ms": None if own is None else own["median_ms"],
                          "grid_vs_own_file_iqr_ms": None if own is None else own["iqr_ms"]}
        return tpl


def find_deck(kt, x, sr, start, tpl, expected, rate=1.0, reach=0.06):
    """Each expected beat (context seconds) -> where that deck's hit sounds in
    its channel x (sr, first sample at context time start), NaN where none."""
    exp = np.asarray(expected, dtype=float)
    if tpl is None or not len(exp):
        return np.full(len(exp), np.nan)
    times, _score = kt.find_beats(x, sr, tpl, exp - start, playback_rate=rate, reach=reach)
    return times + start


def pair(t_out, t_in, beat_s, tol=0.3):
    """[(t, incoming minus outgoing s)] for every incoming hit with an outgoing hit within tol beats."""
    to = np.sort(np.asarray(t_out)[np.isfinite(t_out)])
    res = []
    if not len(to):
        return res
    for v in np.asarray(t_in)[np.isfinite(t_in)]:
        k = int(np.argmin(np.abs(to - v)))
        if abs(v - to[k]) < tol * beat_s:
            res.append((float(v), float(v - to[k])))
    return res


def stat_ms(v):
    v = np.asarray(v, dtype=float) * 1000
    v = v[np.isfinite(v)]
    if not len(v):
        return {"n": 0}
    q1, q3 = np.percentile(v, [25, 75])
    return {"n": int(len(v)), "median_ms": round(float(np.median(v)), 2), "iqr_ms": round(float(q3 - q1), 2),
            "p95_abs_ms": round(float(np.percentile(np.abs(v), 95)), 2)}


def deck_vs_belief(found, expected, tpl, rate):
    """Hit minus where the engine believes the beat's hit is (its beat plus the template's attack)."""
    if tpl is None:
        return np.array([])
    return np.asarray(found) - (np.asarray(expected) + tpl["attack"] / rate)


# ── the synthetic check ────────────────────────────────────────────────────
TAP_JS = r"""class SynTap extends AudioWorkletProcessor {
  constructor(o) { super(); this.dec = o.processorOptions.dec; this.cap = Math.ceil(sampleRate / this.dec * 0.25);
    this.buf = new Float32Array(this.cap + 256); this.n = 0; this.acc = 0; this.k = 0; this.bufFrame = null; }
  process(inputs) {
    const inp = inputs[0]; const l = inp && inp.length ? inp[0] : null, r = inp && inp.length > 1 ? inp[1] : l;
    const len = l ? l.length : 128;
    for (let i = 0; i < len; i++) {
      if (this.k === 0 && this.bufFrame === null) this.bufFrame = currentFrame + i;
      this.acc += l ? (l[i] + r[i]) * 0.5 : 0;
      if (++this.k === this.dec) { this.buf[this.n++] = this.acc / this.dec; this.acc = 0; this.k = 0; }
    }
    if (this.n >= this.cap) { this.port.postMessage({ frame: this.bufFrame, data: this.buf.slice(0, this.n) }); this.n = 0; this.bufFrame = null; }
    return true;
  }
}
registerProcessor('syn-tap', SynTap);"""

# Two tracks, B matched to A's tempo by playbackRate, B's grid set `off` ms after A's; recorded per deck and summed.
SYNTH_JS = r"""async ([idA, idB, offsets, seg, tapJs, rateForce]) => {
  const ctx = new AudioContext(); await ctx.resume();
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([tapJs], { type: 'text/javascript' })));
  const sink = ctx.createGain(); sink.gain.value = 0; sink.connect(ctx.destination);
  const taps = {};
  const mk = name => { const node = new AudioWorkletNode(ctx, 'syn-tap', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1], processorOptions: { dec: 2 } });
    taps[name] = []; node.port.onmessage = e => taps[name].push([e.data.frame, e.data.data]); node.connect(sink); return node; };
  const tA = mk('deckA'), tB = mk('deckB'), tM = mk('sum');
  const gA = ctx.createGain(), gB = ctx.createGain();
  gA.connect(tA); gB.connect(tB); gA.connect(tM); gB.connect(tM);
  const load = async id => ({ g: await (await fetch(`/api/dj/tracks/${id}`)).json(),
                              buf: await ctx.decodeAudioData(await (await fetch(`/api/stream/${id}`)).arrayBuffer()) });
  const A = await load(idA), B = await load(idB);
  const bA = A.g.beats.map(Number), bB = B.g.beats.map(Number);
  const per = b => { const d = []; for (let i = 1; i < b.length; i++) d.push(b[i] - b[i - 1]); d.sort((x, y) => x - y); return d[d.length >> 1]; };
  const cases = []; let T = ctx.currentTime + 1.5;
  offsets.forEach((c, i) => {
    const off = c[0] / 1000, rate = c[1] || rateForce || per(bB) / per(bA);
    const ia = Math.min(bA.length - 80, Math.floor(bA.length * 0.3) + i * 40), ib = Math.min(bB.length - 80, Math.floor(bB.length * 0.3) + i * 40);
    const a0 = bA[ia], b0 = bB[ib];
    const sA = ctx.createBufferSource(); sA.buffer = A.buf; sA.connect(gA); sA.start(T, a0 - 2.0); sA.stop(T + seg);
    const sB = ctx.createBufferSource(); sB.buffer = B.buf; sB.playbackRate.value = rate; sB.connect(gB);
    sB.start(T + off, b0 - 2.0 * rate); sB.stop(T + seg);
    // where each grid beat plays (context seconds), within the segment
    const expA = bA.map(b => T + 2.0 + (b - a0)).filter(x => x > T + 0.5 && x < T + seg - 0.5);
    const expB = bB.map(b => T + off + 2.0 + (b - b0) / rate).filter(x => x > T + 0.5 && x < T + seg - 0.5);
    cases.push({ off_ms: c[0], rate, T, seg, a0, b0, expA, expB });
    T += seg + 1.0;
  });
  await new Promise(r => setTimeout(r, (T - ctx.currentTime + 1.0) * 1000));
  const b64 = pcm => { let s = ''; const bytes = new Uint8Array(pcm.buffer); for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000)); return btoa(s); };
  const out = {};
  for (const [name, ch] of Object.entries(taps)) out[name] = ch.map(([f, d]) => { const p = new Int16Array(d.length);
    for (let i = 0; i < d.length; i++) p[i] = Math.max(-32767, Math.min(32767, Math.round(d[i] * 16384))); return [f, b64(p)]; });
  const v = { A: A.g.analysis_version || null, B: B.g.analysis_version || null };
  await ctx.close();
  return { sr: ctx.sampleRate, cases, taps: out, versions: v, ids: [idA, idB] };
}"""


def taps_to_arrays(taps, sr, dec=2):
    """{name: (x float, rate, start s)} from [[frame, b64 int16], ...] chunks."""
    res = {}
    for name, chunks in taps.items():
        if not chunks:
            continue
        chunks = sorted(chunks, key=lambda c: c[0])
        datas = [np.frombuffer(base64.b64decode(c[1]), dtype=np.int16) for c in chunks]
        f0 = chunks[0][0]
        n = (chunks[-1][0] - f0) // dec + len(datas[-1])
        x = np.zeros(n, dtype=np.float32)
        for c, d in zip(chunks, datas):
            i = (c[0] - f0) // dec
            x[i:i + len(d)] = d[: max(0, n - i)] / 16384.0
        res[name] = (x, sr / dec, f0 / sr)
    return res


async def run_synthetic(page, kt, ids, offsets, seg=22.0, ev=None):
    """Play the synthetic cases in `page`, read them back. offsets: [(ms, rate or None), ...]."""
    tracks = {}
    tm = Templates(kt)
    for tid in ids:
        d = await ev(page, TRACK_JS, tid, timeout=180)
        audio, beats, sr = track_from_page(d)
        tm.add(tid, audio, beats, sr)
        tracks[tid] = {"version": d.get("version"), "bpm": d.get("bpm"), **tm.info[tid]}
    res = await ev(page, SYNTH_JS, [ids[0], ids[1], [list(o) for o in offsets], seg, TAP_JS, None],
                   timeout=60 + len(offsets) * (seg + 2) + 120)
    arrs = taps_to_arrays(res["taps"], res["sr"])
    tA, tB = tm.tpl[ids[0]], tm.tpl[ids[1]]
    rows = []
    for c in res["cases"]:
        rate = c["rate"]
        expA, expB = np.array(c["expA"]), np.array(c["expB"])
        beat = float(np.median(np.diff(expA))) if len(expA) > 1 else 0.5
        # the true hit offset: the grids' offset plus where each track's hit sits on its own grid (attack)
        truth = c["off_ms"] / 1000 + (tB["attack"] / rate if tB else 0) - (tA["attack"] if tA else 0)
        row = {"set_ms": c["off_ms"], "rate_B": round(rate, 4), "truth_hits_ms": round(truth * 1000, 2)}
        for ch_a, ch_b, label in (("deckA", "deckB", "deck"), ("sum", "sum", "master")):
            xa, sra, sta = arrs[ch_a]
            xb, srb, stb = arrs[ch_b]
            fa = find_deck(kt, xa, sra, sta, tA, expA, 1.0)
            fb = find_deck(kt, xb, srb, stb, tB, expB, rate)
            pr = pair(fa, fb, beat)
            s = stat_ms([d for _, d in pr])
            row[label] = s
            if s["n"]:
                row[label + "_error_ms"] = round(s["median_ms"] - truth * 1000, 2)
            if label == "deck":
                row["deckA_vs_schedule"] = stat_ms(deck_vs_belief(fa, expA, tA, 1.0))
                row["deckB_vs_schedule"] = stat_ms(deck_vs_belief(fb, expB, tB, rate))
                row["found"] = [int(np.isfinite(fa).sum()), len(expA), int(np.isfinite(fb).sum()), len(expB)]
        rows.append(row)
    return {"sr": res["sr"], "tracks": tracks, "versions": res["versions"], "cases": rows}


def synthetic_markdown(rep):
    L = ["# lagscope: synthetic check of the per-deck kick measurement", "",
         f"Tracks {rep['ids']} (analysis versions {rep['versions']}), context {rep['sr']} Hz, taps at half rate.", ""]
    for tid, info in rep["tracks"].items():
        L.append(f"- track {tid}: bpm {info.get('bpm')}, template attack {info.get('attack_ms')} ms after the grid beat "
                 f"(Chrome's decode), grid vs its own file {info.get('grid_vs_own_file_ms')} ms (IQR {info.get('grid_vs_own_file_iqr_ms')})")
    L += ["", "| set (ms) | B rate | true hit offset (ms) | read on deck channels (ms) | IQR | n | error | on master only | deck A vs schedule | deck B vs schedule | found A/B |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rep["cases"]:
        d, m = r.get("deck", {}), r.get("master", {})
        L.append(f"| {r['set_ms']} | {r['rate_B']} | {r['truth_hits_ms']} | {d.get('median_ms')} | {d.get('iqr_ms')} | {d.get('n')} | "
                 f"{r.get('deck_error_ms')} | {m.get('median_ms')} (err {r.get('master_error_ms')}, n {m.get('n')}) | "
                 f"{r['deckA_vs_schedule'].get('median_ms')} | {r['deckB_vs_schedule'].get('median_ms')} | "
                 f"{r['found'][0]}/{r['found'][1]}, {r['found'][2]}/{r['found'][3]} |")
    meas = [r for r in rep["cases"] if r.get("deck", {}).get("n", 0) >= 8]
    ok = bool(meas) and all(abs(r["deck_error_ms"]) <= 1.5 for r in meas)
    skipped = len(rep["cases"]) - len(meas)
    L += ["", f"**Verdict**: {'PASS' if ok else 'FAIL'}: {len(meas)} measurable cases, every one read back within 1.5 ms on the deck channels: {ok}"
          + (f"; {skipped} case(s) with fewer than 8 paired beats (the anchor fell in a break) not counted." if skipped else ".")]
    rep["pass"] = ok
    return "\n".join(L) + "\n"


def mix_holes(level_rel, out_short, in_short, out_playing, limit=8.0):
    """Which beats are holes the mix made. level_rel: the master per beat against its level before
    the mix (dB). out_short / in_short: how far each track, played on by itself at that spot, sits
    under its own full level (dB, <= 0; NaN unknown). The outgoing track's continuation is used
    even after its fader is down: a hole is excused only when the DJ follows the outgoing's own
    breakdown or ending. While the outgoing still plays, the louder of the two solos excuses
    (both must be quiet). A loud outgoing left for a quiet incoming intro is a hole."""
    o = np.asarray(out_short, dtype=float)
    i = np.asarray(in_short, dtype=float)
    both = np.where(np.isfinite(i), np.fmax(o, i), o)
    excuse = np.where(np.asarray(out_playing, dtype=bool), both, o)
    excuse = np.where(np.isfinite(excuse), np.minimum(excuse, 0.0), 0.0)
    return (np.asarray(level_rel, dtype=float) - excuse) < -limit


def classify_gap(master_dip_db, raw_dip_db, raw_peak, solo_dip_db=float("nan"), slack_db=6.0, zero=1e-6):
    """A silence in the master: "quiet in the track" when the heard deck's own signal (its raw tap,
    before EQ and fader, or the decoded file at the same position) dips by about as much and is not
    digital zero; otherwise "gap" (the engine or the mix made it: a fader, a starved buffer).
    Dips are dB under the level just before (positive = quieter)."""
    if not (raw_peak > zero):                 # digital zero on the deck itself: nothing was played
        return "gap"
    own = max(v for v in (raw_dip_db, solo_dip_db, -1e9) if v == v)
    return "quiet in the track" if own >= master_dip_db - slack_db else "gap"

