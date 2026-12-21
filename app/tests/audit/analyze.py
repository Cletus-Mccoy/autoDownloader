"""Transition audit, the judge: measures one recorded transition (tap.js output
saved by run_audit.py) and scores it. Plain numpy/scipy, no product code.

Time base: every tap sample and every log row is on the AudioContext clock
(seconds). T0 = the engine's transition_start, T1 = transition_end.

What is measured (see README.md for the reasoning and thresholds):
  beat   per-bar offset between the two decks' kicks, from their raw (pre-EQ,
         pre-fader) sound: cross-correlation of low-band onset envelopes
  grid   each deck's kicks against its own analysed beat grid (diagnosis:
         a wrong analysis grid vs a lock that does not hold)
  bars   incoming downbeat on the outgoing downbeat (grid based)
  level  K-weighted short-term loudness (400 ms) of the master: dips,
         near-silence, bumps, an incoming that lands much quieter
  bass   low band (< 120 Hz) of each deck's output: both basslines at full
         level at once; master low end above either track alone
  steps  each deck's effective gain (output over raw) jumping outside the
         planned knob steps; clicks in the master that neither deck has
  plan   technique, length, mix point, entry point, rescues
"""

import glob
import json
import os
import statistics

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

NO_GRID = {"spinback", "brake", "echo_throw", "scratch_in", "reverb_wash"}   # no shared beat grid by design
CUT_LIKE = {"cut"}                                   # matched but not heard together: half weight
HOP = 0.1                                            # loudness hop (s)


# ── small helpers ──────────────────────────────────────────────────────────
def db(x, floor=1e-9):
    return 10 * np.log10(np.maximum(x, floor))


def moving_mean(x, n):
    n = max(1, int(n))
    c = np.cumsum(np.concatenate([[0.0], x.astype(np.float64)]))
    out = (c[n:] - c[:-n]) / n
    pad = n // 2
    return np.concatenate([np.full(pad, out[0] if len(out) else 0.0), out, np.full(n - 1 - pad, out[-1] if len(out) else 0.0)])


def phase(arr, pos):
    """Fractional index of `pos` in a sorted grid, linear past both ends (like DJCore.beatPhase)."""
    arr = np.asarray(arr, dtype=float)
    if len(arr) < 2:
        return np.nan
    if pos <= arr[0]:
        return (pos - arr[0]) / (arr[1] - arr[0])
    if pos >= arr[-1]:
        return len(arr) - 1 + (pos - arr[-1]) / (arr[-1] - arr[-2])
    return float(np.interp(pos, arr, np.arange(len(arr))))


def at_phase(arr, ph):
    arr = np.asarray(arr, dtype=float)
    if ph <= 0:
        return arr[0] + ph * (arr[1] - arr[0])
    if ph >= len(arr) - 1:
        return arr[-1] + (ph - len(arr) + 1) * (arr[-1] - arr[-2])
    return float(np.interp(ph, np.arange(len(arr)), arr))


def runs(mask, hop):
    """Lengths (s) and start indices of True runs."""
    out, start = [], None
    for i, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            out.append(((i - start) * hop, start))
            start = None
    return out


def k_weighting(sr):
    """BS.1770 K-weighting as two biquads (shelf + RLB highpass) for any rate."""
    f0, G, Q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    K = np.tan(np.pi * f0 / sr)
    Vh, Vb = 10 ** (G / 20), (10 ** (G / 20)) ** 0.4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    f0, Q = 38.13547087602444, 0.5003270373238773
    K = np.tan(np.pi * f0 / sr)
    a0 = 1 + K / Q + K * K
    b2 = [1, -2, 1]
    a2 = [1, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    return np.array([b1 + a1, b2 + a2])


class Rec:
    """One recorded transition: taps as float arrays on the context clock."""

    def __init__(self, base):
        with open(base + ".json") as f:
            self.meta = json.load(f)
        z = np.load(base + ".npz")
        self.sr = float(self.meta["sampleRate"])
        self.taps = {}
        for name, tm in (self.meta.get("tap_meta") or {}).items():
            if name in z:
                x = z[name].astype(np.float32) / tm["scale"]
                self.taps[name] = (x, self.sr / tm["dec"], tm["frame0"] / self.sr)
        cols = self.meta["logCols"]
        self.col = {c: i for i, c in enumerate(cols)}
        self.log = self.meta["log"]

    def tap(self, name, t0, t1):
        x, sr, start = self.taps[name]
        i0, i1 = max(0, int((t0 - start) * sr)), max(0, int((t1 - start) * sr))
        return x[i0:i1], sr, start + i0 / sr

    def series(self, name):
        return np.array([r[self.col[name]] if r[self.col[name]] is not None else np.nan for r in self.log], dtype=float)


# ── measurements ───────────────────────────────────────────────────────────
BANDS = {"high": (2000, 7000), "low": (40, 150)}     # transients (kick click, claps, hats) / kick body


def onset_env(x, sr, lo=40, hi=150, rate=1000, smooth=4):
    """Onset strength of one band at `rate` Hz: band-pass, energy over 10 ms,
    rise only, a few ms of smoothing."""
    if len(x) < sr * 0.2:
        return np.zeros(0)
    sos = signal.butter(4, [lo, min(hi, sr * 0.45)], btype="band", fs=sr, output="sos")
    e = moving_mean(signal.sosfilt(sos, x) ** 2, sr * 0.010)
    hop = sr / rate
    e = np.sqrt(e[(np.arange(int(len(e) / hop)) * hop).astype(int)])
    d = np.maximum(np.diff(e, prepend=e[:1]), 0)
    if smooth:
        g = signal.windows.gaussian(smooth * 4 + 1, smooth)
        d = np.convolve(d, g / g.sum(), mode="same")
    return d


def best_lag(ea, eb, max_lag):
    """Lag (samples, + = b later) maximizing the normalized cross-correlation, and that correlation."""
    n = min(len(ea), len(eb))
    ea, eb = ea[:n] - ea[:n].mean(), eb[:n] - eb[:n].mean()
    if n < 3 * max_lag or ea.std() < 1e-9 or eb.std() < 1e-9:
        return None, 0.0, 0.0
    full = signal.correlate(eb, ea, mode="full", method="fft")
    mid = n - 1
    seg = full[mid - max_lag: mid + max_lag + 1]
    k = int(np.argmax(seg))
    norm = np.sqrt((ea ** 2).sum() * (eb ** 2).sum())
    coef = seg[k] / norm if norm > 0 else 0.0
    off = 0.0
    if 0 < k < len(seg) - 1:
        y0, y1, y2 = seg[k - 1], seg[k], seg[k + 1]
        den = y0 - 2 * y1 + y2
        off = 0.5 * (y0 - y2) / den if den != 0 else 0.0
    contrast = (seg[k] - np.median(seg)) / norm if norm > 0 else 0.0
    return k - max_lag + off, float(coef), float(contrast)


def band_lag(xa, xb, sr, max_lag):
    """Best (lag ms, coef, band) over the bands: the transient band wins on most
    tracks; the kick band helps where the top end is thin. A rolling bassline
    misleads the kick band (its 16ths beat the kick), so the clearer band wins."""
    best = (None, 0.0, None)
    for name, (lo, hi) in BANDS.items():
        ea, eb = onset_env(xa, sr, lo, hi), onset_env(xb, sr, lo, hi)
        if not len(ea) or not len(eb):
            continue
        lag, coef, contrast = best_lag(ea, eb, max_lag)
        if lag is None or abs(lag) > 0.93 * max_lag or contrast < 0.1:
            continue
        if coef > best[1]:
            best = (float(lag), float(coef), name)
    return best


def sound_beats(rec, deck, t0, t1, beat_times, win=0.06):
    """Where a deck's beats really sound: for each beat the engine believed
    (grid beat mapped through the deck's position), the nearest clear onset
    within `win` s, kick band first, else transient band. A wider miss is not
    matched (an offbeat hat is half a beat away, a 16th a quarter): no pattern
    can be mistaken for the beat. Returns [(believed t, sound t)]."""
    x, sr, start = rec.tap("raw" + deck, t0 - 0.3, t1 + 0.3)
    if len(x) < sr:
        return []
    peaks = {}
    for name, (lo, hi) in BANDS.items():
        env = onset_env(x, sr, lo, hi, smooth=2)
        if not len(env) or env.max() <= 0:
            continue
        pk, _ = signal.find_peaks(env, height=np.percentile(env, 90) * 0.5, distance=40)
        peaks[name] = start + pk / 1000.0
    out = []
    for g in beat_times:
        if not (t0 <= g <= t1):
            continue
        for name in ("low", "high"):
            pt = peaks.get(name)
            if pt is None or not len(pt):
                continue
            j = np.searchsorted(pt, g)
            cand = [pt[k] for k in (j - 1, j) if 0 <= k < len(pt) and abs(pt[k] - g) <= win]
            if cand:
                out.append((g, min(cand, key=lambda v: abs(v - g))))
                break
    return out


def beat_alignment(rec, bar_times, beat_wall, beatsA=None, beatsB=None):
    """Per bar: offset (ms, + = incoming late) between the two decks' beats.
    Primary ("beats"): each deck's sounding beats (sound_beats) paired with the
    other deck's nearest one, median per 2-bar window. Fallback ("xcorr"):
    cross-correlation of onset envelopes, only where it is unambiguous (the
    kick band, or a transient correlation >= 0.6), for grids that miss their
    kicks by more than 60 ms."""
    out = []
    rate = 1000
    max_lag = int(0.45 * beat_wall * rate)
    for k in range(len(bar_times) - 1):
        t0 = bar_times[k]
        t1 = bar_times[min(len(bar_times) - 1, k + 2)] if k + 2 < len(bar_times) else bar_times[k + 1]
        if t1 - t0 < 4 * beat_wall * 0.9:
            t1 = t0 + 2 * 4 * beat_wall
        row = {"bar": k, "lag_ms": None, "coef": 0.0, "band": None, "t": round(t0, 3), "method": None}
        if beatsA is not None and beatsB is not None:
            sa = sound_beats(rec, "A", t0, t1, beatsA)
            sb = sound_beats(rec, "B", t0, t1, beatsB)
            row["matched"] = [len(sa), len(sb)]
            iqr = lambda xs: float(np.percentile(xs, 75) - np.percentile(xs, 25)) * 1000 if len(xs) >= 3 else 99.0
            spread = [iqr([v - g for g, v in sa]), iqr([v - g for g, v in sb])]
            row["deck_spread_ms"] = [round(x, 1) for x in spread]
            # a deck whose onsets scatter around its beats has no clear beat there (an intro, a
            # breakdown, loose percussion): its "nearest onset" is noise, so the bar is not judged on it
            if len(sa) >= 3 and len(sb) >= 3 and max(spread) <= 20:
                ta = np.array([v for _, v in sa])
                lags = []
                for _, v in sb:
                    d = v - ta[np.argmin(np.abs(ta - v))]
                    if abs(d) < 0.45 * beat_wall:
                        lags.append(d)
                if len(lags) >= 3:
                    row.update({"lag_ms": round(float(np.median(lags)) * 1000, 1), "method": "beats",
                                "spread_ms": round(float(np.percentile(lags, 75) - np.percentile(lags, 25)) * 1000, 1)})
                    out.append(row)
                    continue
        xa, sr, _ = rec.tap("rawA", t0, t1)
        xb, srb, _ = rec.tap("rawB", t0, t1)
        if len(xa) < sr * 0.5 or len(xb) < srb * 0.5:
            out.append(row)
            continue
        n = min(len(xa), len(xb))
        lag, coef, band = band_lag(xa[:n], xb[:n], sr, max_lag)
        ok = lag is not None and ((band == "low" and coef >= 0.35) or coef >= 0.6)
        row.update({"lag_ms": round(lag, 1) if ok else None, "coef": round(coef, 2), "band": band,
                    "method": "xcorr" if ok else None})
        out.append(row)
    return out


def grid_error(rec, deck, t0, t1, pos_to_t, beats):
    """Median offset (ms, + = the sound after the grid) of a deck's beats against its own
    analysed grid: for each grid beat the nearest clear onset within 60 ms, per band;
    the band whose offsets agree best wins. None when too few beats have an onset."""
    x, sr, start = rec.tap("raw" + deck, t0, t1)
    if len(x) < sr * 2:
        return None
    ts = np.array([v for v in (pos_to_t(b) for b in beats) if v is not None and np.isfinite(v)])
    ts = ts[(ts >= start + 0.07) & (ts <= start + len(x) / sr - 0.07)]
    if len(ts) < 6:
        return None
    best = None
    for lo, hi in BANDS.values():
        env = onset_env(x, sr, lo, hi, smooth=2)
        if not len(env) or env.max() <= 0:
            continue
        floor = np.percentile(env, 90) * 0.5
        pk, _ = signal.find_peaks(env, height=max(floor, 1e-9), distance=40)
        if len(pk) < 4:
            continue
        pt = start + pk / 1000.0
        offs = []
        for g in ts:
            j = np.searchsorted(pt, g)
            cand = [pt[k] - g for k in (j - 1, j) if 0 <= k < len(pt) and abs(pt[k] - g) <= 0.06]
            if cand:
                offs.append(min(cand, key=abs))
        if len(offs) < 0.5 * len(ts):
            continue
        offs = np.array(offs) * 1000
        med = float(np.median(offs))
        mad = float(np.median(np.abs(offs - med)))
        if best is None or mad < best[1]:
            best = (med, mad)
    if best is None or best[1] > 15:
        return None
    return round(best[0], 1)


def short_term(x, sr, win=0.4, hop=HOP, k=True):
    if k:
        x = signal.sosfilt(k_weighting(sr), x)
    e = moving_mean(x.astype(np.float64) ** 2, sr * win)
    idx = (np.arange(int(len(e) / (sr * hop))) * sr * hop + sr * win / 2).astype(int)
    idx = idx[idx < len(e)]
    return -0.691 + db(e[idx])


def low_band(x, sr, win=0.4, hop=HOP, fc=120):
    sos = signal.butter(4, fc, btype="low", fs=sr, output="sos")
    y = signal.sosfilt(sos, x)
    e = moving_mean(y.astype(np.float64) ** 2, sr * win)
    idx = (np.arange(int(len(e) / (sr * hop))) * sr * hop + sr * win / 2).astype(int)
    idx = idx[idx < len(e)]
    return db(e[idx])


def rms_db(x, sr, win):
    e = moving_mean(x.astype(np.float64) ** 2, sr * win)
    hop = int(sr * win / 2)
    return db(e[::max(1, hop)]), win / 2


def curve_steps(points, default):
    """Bars where a planned knob curve jumps (step/hold points whose value changes)."""
    steps, prev = [], None
    for i, (bar, val, kind) in enumerate(points):
        before = (default if kind == "step" else val) if i == 0 else prev
        if kind in ("step", "hold") and abs(val - before) > 0.2:
            steps.append(bar)
        prev = val
    return steps


AUDIBLE_ON_PURPOSE = {"cut", "chop", "echo_out", "segue", "brake", "spinback", "echo_throw", "scratch_in", "reverb_wash"}
ABRUPT_DB = 4.0     # master loudness step (dB, beat to beat) a smooth mix must stay under
KNOB_JUMP = {"fader": 0.3, "low": 9, "mid": 9, "high": 9, "hp": 1.3, "lp": 1.3, "echo": 0.3}   # per tick; hp/lp in octaves
KNOB_DEFAULT = {"fader": 1.0, "low": 0.0, "mid": 0.0, "high": 0.0, "hp": 10.0, "lp": 22000.0, "echo": 0.0}


def knob_jumps(rec, deck, t0, t1):
    """Tick-to-tick jumps of a deck's knobs as the engine applied them (AudioParam values)."""
    t = rec.series("t")
    out = []
    for knob, lim in KNOB_JUMP.items():
        v = rec.series(knob + deck)
        if knob in ("hp", "lp"):
            v = np.log2(np.maximum(v, 1))
        d = np.diff(v)
        for i in np.where(np.abs(np.nan_to_num(d)) > lim)[0]:
            if t0 <= t[i + 1] <= t1:
                out.append({"deck": deck, "knob": knob, "t": float(t[i + 1]), "from": float(v[i]), "to": float(v[i + 1])})
    return out


def clicks(rec, t0, t1):
    """Clicks the mix made: a sharp top-end spike in the master that neither deck's raw sound has."""
    xm, srm, sm = rec.tap("master", t0, t1)
    if len(xm) < srm:
        return []

    def spikes(x, sr, start, fc):
        sos = signal.butter(4, fc, btype="high", fs=sr, output="sos")
        y = np.abs(signal.sosfilt(sos, x))
        fr = int(sr / 1000)
        nfr = len(y) // fr
        pk = y[:nfr * fr].reshape(nfr, fr).max(axis=1)
        base = median_filter(pk, size=101, mode="nearest") + 1e-6
        return pk / base, pk, fr

    rm, pm, frm = spikes(xm, srm, sm, 6000)
    # the decks run at half rate: compare in the band both have (6 kHz up to their Nyquist)
    found = []
    for i in np.where((rm > 25) & (pm > 0.01))[0]:
        # a "1 ms" frame is int(sr / 1000) samples: at 44.1 kHz that is 0.998 ms, so
        # frame i is at i * fr / sr, not i / 1000 (that drifted 2.3 ms per second and
        # looked for the deck's own spike tens of ms away from the master's)
        t = sm + i * frm / srm
        musical = False
        for d in ("A", "B"):
            x, sr, s = rec.tap("raw" + d, t - 0.06, t + 0.06)
            if len(x) > sr * 0.05:
                r, p, fr = spikes(x, sr, s, 6000)
                j = int(round((t - s) * sr / fr))
                # the master sounds after the decks by its own latency (the limiter's
                # lookahead 3.2 ms, the old compressor's 6 ms): look that far back too
                back = int(round(0.012 * sr / fr))
                if r[max(0, j - back): j + 5].max(initial=0) > 5:
                    musical = True
        if not musical and (not found or t - found[-1] > 0.05):
            found.append(round(t, 3))
    return found


def health(rec, T0=None, T1=None):
    """Was the browser fast enough to trust this run? Audio clock vs wall clock, tick gaps,
    dropouts in an audible deck during the measured part."""
    t = rec.series("t")
    wall = rec.series("wall") / 1000
    notes = []
    if len(t) > 10:
        slope = (t[-1] - t[0]) / max(1e-6, wall[-1] - wall[0])
        if slope < 0.97:
            notes.append(f"audio clock ran at {slope:.2f}x wall time")
        gaps = np.diff(wall)
        if gaps.max(initial=0) > 0.25:
            notes.append(f"tick stalled {gaps.max():.2f} s ({int((gaps > 0.25).sum())}x)")
    if T0 is None:
        return notes
    fader = {d: rec.series("fader" + d) for d in ("A", "B")}
    for d in ("A", "B"):
        if "raw" + d not in rec.taps:
            continue
        x, sr, s = rec.tap("raw" + d, T0 - 10, T1 + 10)
        if len(x) < sr:
            continue
        lvl = moving_mean(np.abs(x), sr * 0.05)
        z = (np.abs(x) < 1e-5) & (lvl > 0.01)
        # a run of exact zeros inside loud audio while the deck is heard = the media element starved
        r = []
        for ln, i in runs(z, 1 / sr):
            tt = s + i / sr
            j = i + int(ln * sr)
            # music fades into silence; a starved element drops to digital zero and back at once
            abrupt = i > 0 and j < len(x) and abs(x[i - 1]) > 0.02 and abs(x[j]) > 0.02
            if ln >= 0.004 and abrupt and np.interp(tt, t, np.nan_to_num(fader[d])) > 0.1 and tt < (T1 if d == "A" else T1 + 10) - 0.05:
                r.append((ln, tt - T0))
        if r:
            notes.append(f"deck {d}: {len(r)} dropout(s) while heard (longest {max(r)[0] * 1000:.0f} ms at "
                         f"{max(r)[1]:+.1f} s)")
    return notes


# ── one transition ─────────────────────────────────────────────────────────
RT_SLIP_MS = 50.0     # the audio clock may fall this far behind the wall clock over a run


def realtime(m):
    """Real-time health of the page's audio: clock slip (ms) and the browser's underruns during the run."""
    rt = m.get("realtime") or {}
    p0, p1 = rt.get("playout_start") or {}, rt.get("playout_end") or {}
    under = None
    if p0 and p1 and p1.get("underrunDuration") is not None:
        under = round((p1["underrunDuration"] - (p0.get("underrunDuration") or 0)) * 1000, 1)
    return {"clock_slip_ms": rt.get("clock_slip_ms"), "underrun_ms": under, "decks": rt.get("decks"),
            "ok": (rt.get("clock_slip_ms") is None or rt["clock_slip_ms"] <= RT_SLIP_MS) and (under is None or under <= RT_SLIP_MS)}


def analyze_one(base):
    rec = Rec(base)
    m = rec.meta
    job = m["job"]
    plan = job["planned"]
    A, B = job["A"], job["B"]
    res = {"id": job["id"], "plan": job["plan"], "index": job["index"], "plan_text": job.get("plan_text", ""),
           "from": f"{A.get('artist', '')} - {A.get('title', '')}"[:70], "to": f"{B.get('artist', '')} - {B.get('title', '')}"[:70],
           "from_id": A["track_id"], "to_id": B["track_id"], "bpm": [A.get("bpm"), B.get("bpm")],
           "key": [A.get("camelot"), B.get("camelot")], "planned": plan, "errors": m.get("errors", []),
           "page_errors": m.get("page_errors", []), "wall_seconds": m.get("wall_seconds"),
           "realtime": realtime(m)}
    ev = {e["type"]: e for e in reversed(m["events"])}          # first of each type
    start = next((e for e in m["events"] if e["type"] == "transition_start"), None)
    end = next((e for e in m["events"] if e["type"] == "transition_end"), None)
    rescued = any(e["type"] == "error" and e.get("value") == "mix rescued" for e in m["events"])
    pen = []

    def penalize(points, text, kind):
        pen.append({"points": round(float(points), 1), "reason": text, "kind": kind})

    if not start or not end:
        # not scored: a stream that never started on the test host says nothing about the mix
        res.update({"score": None, "error": "the transition never happened (" + ", ".join(m.get("errors") or ["no events"]) + ")",
                    "reasons": [], "technique": plan["technique"], "measurable": False, "penalties": [], "health": health(rec)})
        return res
    T0, T1 = start["t"], end["t"]
    w = [x for x in m["windows"] if x["t"] <= T0 + 0.05][-1] if m["windows"] else None
    tech = w["technique"] if w else plan["technique"]
    res["technique"] = tech
    res["bars"] = w["bars"] if w else plan["bars"]
    gA, gB = m.get("gridA") or {}, m.get("gridB") or {}

    # position <-> context time, from the engine's own smoothed positions
    t = rec.series("t")
    posA, posB = rec.series("posA"), rec.series("posB")
    curcol = [r[rec.col["cur"]] for r in rec.log]
    selA = np.isfinite(posA) & np.array([c == "A" for c in curcol]) & (t <= T1 + 0.01)
    selB = np.isfinite(posB) & (t >= T0 - 6)

    def mapper(sel, pos):
        tt, pp = t[sel], pos[sel]
        if len(tt) < 5:
            return lambda p: None
        o = np.argsort(pp)
        tt, pp = tt[o], pp[o]
        def f(p):
            if p < pp[0] - 2 or p > pp[-1] + 2:
                return None
            return float(np.interp(p, pp, tt))
        return f
    tA, tB = mapper(selA, posA), mapper(selB, posB)

    bars = int(res["bars"])
    dA = gA.get("downbeats") or []
    bar_times = []
    if w and len(dA) >= 2:
        ph0 = round(phase(dA, w["startOut"]))
        for k in range(-2, bars + 1):
            tt = tA(at_phase(dA, ph0 + k))
            bar_times.append(tt)
    bar_times = [x for x in bar_times if x is not None]
    bar_wall = (T1 - T0) / max(1, bars)
    beat_wall = bar_wall / 4
    res["duration"] = round(T1 - T0, 2)

    # ── plan conformance ──
    conf = {}
    if w:
        conf["technique_changed"] = tech != plan["technique"]
        conf["bars_changed"] = int(w["bars"]) != int(round(plan["bars"] or 0))
        a_bar = 240.0 / float(A.get("bpm") or 120)
        b_bar = 240.0 / float(B.get("bpm") or 120)
        conf["start_moved_bars"] = round((w["startOut"] - float(plan["mix_out"])) / a_bar, 2)
        conf["entry_moved_bars"] = round((w["startIn"] - float(plan["play_from_in"] or 0)) / b_bar, 2)
        conf["duration_err_s"] = round((T1 - T0) - w["durationWall"], 2)
        conf["replans"] = len(m["windows"]) - 1
    conf["rescued"] = rescued
    res["conformance"] = conf
    if rescued:
        r = m.get("lastRescue") or {}
        penalize(40, f"mix rescued: beat match lost ({r.get('why', '?')}) at bar {r.get('bar', 0):.1f}, phase error "
                     f"{(r.get('error') or 0) * 1000:.0f} ms", "plan")
    if conf.get("technique_changed"):
        penalize(5, f"engine played {tech} instead of the planned {plan['technique']}", "plan")
    if abs(conf.get("start_moved_bars", 0)) >= 1:
        penalize(5, f"mix started {conf['start_moved_bars']:+.0f} bars from the planned point", "plan")
    if abs(conf.get("entry_moved_bars", 0)) >= 1:
        penalize(5, f"incoming entered {conf['entry_moved_bars']:+.0f} bars from its planned entry", "plan")

    # ── beats ──
    measured_beats = tech not in NO_GRID
    beatsA_t = [v for v in (tA(b) for b in (gA.get("beats") or []) if w and w["startOut"] - 30 <= b <= w["endOut"] + 1) if v is not None]
    beatsB_t = [v for v in (tB(b) for b in (gB.get("beats") or []) if w and w["startIn"] - 30 <= b <= w["endIn"] + 30) if v is not None]
    beats = beat_alignment(rec, bar_times, beat_wall, beatsA_t, beatsB_t) if len(bar_times) >= 3 else []
    # bar index k in bar_times starts 2 bars before the mix: the pre-roll (muted) bars
    for b in beats:
        b["bar"] -= 2
    # how much both decks are heard in each bar (the quieter fader): a flam only matters when both are
    fa, fb = np.nan_to_num(rec.series("faderA")), np.nan_to_num(rec.series("faderB"))
    for b in beats:
        sel = (t >= b["t"]) & (t < b["t"] + bar_wall)
        b["both"] = round(float(np.minimum(fa[sel], fb[sel]).mean()), 2) if sel.any() else 0.0
    heard = [b for b in beats if b["lag_ms"] is not None and b["bar"] >= 0 and b["both"] >= 0.1]
    if not heard:      # never heard together (cut, echo out): the lock as such, every bar of the mix
        heard = [b for b in beats if b["lag_ms"] is not None and b["bar"] >= 0]
    lags = [b["lag_ms"] for b in heard]
    pre_lags = [b["lag_ms"] for b in beats if b["lag_ms"] is not None and b["bar"] < 0]
    beat = {"per_bar": beats, "n": len(lags)}
    # the incoming deck's pre-roll: how long it ran (muted, locking) before the mix
    pb_all = rec.series("posB")
    first_b = t[np.isfinite(pb_all)]
    beat["preroll_s"] = round(float(T0 - first_b[0]), 2) if len(first_b) else None
    if lags:
        al = np.abs(lags)
        beat.update({"mean_abs_ms": round(float(al.mean()), 1), "max_abs_ms": round(float(al.max()), 1),
                     "mean_ms": round(float(np.mean(lags)), 1), "share_over_20ms": round(float((al > 20).mean()), 2)})
        if len(lags) >= 3:
            xs = [b["bar"] for b in heard]
            slope = np.polyfit(xs, lags, 1)[0]
            beat["drift_ms_per_bar"] = round(float(slope), 2)
            beat["drift_span_ms"] = round(float(slope * (max(xs) - min(xs))), 1)
    if pre_lags:
        beat["preroll_mean_abs_ms"] = round(float(np.mean(np.abs(pre_lags))), 1)
    # engine's own belief
    pe = rec.series("phaseErr")
    pe = pe[np.isfinite(pe)]
    if len(pe):
        beat["engine_phase_err_ms"] = {"mean_abs": round(float(np.mean(np.abs(pe)) * 1000), 1),
                                       "max_abs": round(float(np.max(np.abs(pe)) * 1000), 1)}
    # grid vs kicks per deck (diagnosis)
    if w and gA.get("beats"):
        beat["grid_err_A_ms"] = grid_error(rec, "A", T0 - 10, T0 + bar_wall * min(bars, 4), tA,
                                           [b for b in gA["beats"] if w["startOut"] - 30 <= b <= w["endOut"]])
    if w and gB.get("beats"):
        beat["grid_err_B_ms"] = grid_error(rec, "B", T0, T1 + 10, tB,
                                           [b for b in gB["beats"] if w["startIn"] - 2 <= b <= w["endIn"] + 30])
    res["beat"] = beat
    weight = 0.0 if not measured_beats else 0.5 if tech in CUT_LIKE else 1.0
    if weight and lags:
        mabs = beat["mean_abs_ms"]
        if mabs > 8:
            penalize(weight * min(35, (mabs - 8) * 1.2),
                     f"beats off by {mabs:.0f} ms on average (max {beat['max_abs_ms']:.0f} ms, incoming "
                     f"{'late' if beat['mean_ms'] > 0 else 'early'})", "beat")
        if beat.get("share_over_20ms", 0) >= 0.25 and mabs <= 8:
            penalize(weight * 8, f"{beat['share_over_20ms'] * 100:.0f}% of bars flam (> 20 ms)", "beat")
        if abs(beat.get("drift_span_ms", 0)) > 15:
            penalize(weight * 10, f"beats drift {beat['drift_span_ms']:+.0f} ms over the mix", "beat")
    elif weight and not lags:
        beat["note"] = "not measurable: no clear beat in both decks during the overlap"
    if weight and beat.get("preroll_s") is not None and beat["preroll_s"] < 1.0:
        beat["cold_start"] = True

    # bars: incoming downbeat on outgoing downbeat (grid based, at T0)
    dB = gB.get("downbeats") or []
    if w and len(dB) >= 2 and tB(w["startIn"]) is not None:
        # where B was when A crossed its mix downbeat
        selb = np.isfinite(posB)
        pb = float(np.interp(T0, t[selb], posB[selb])) if selb.sum() > 3 else None
        if pb is not None:
            frac = phase(dB, pb)
            off_beats = ((frac + 0.5) % 1 - 0.5) * 4
            res["bars_off_beats"] = round(float(off_beats), 2)
            entry_frac = phase(dB, w["startIn"])
            res["entry_on_downbeat"] = abs(((entry_frac + 0.5) % 1) - 0.5) < 0.05
            if measured_beats and abs(off_beats) >= 0.5:
                penalize(30, f"incoming bars off by {abs(off_beats):.0f} beat(s) (downbeat on beat {int(round(off_beats)) % 4 + 1})", "beat")

    # ── level ──
    xm, srm, sm = rec.tap("master", T0 - 12, T1 + 14)
    L = short_term(xm, srm)
    tl = sm + 0.2 + np.arange(len(L)) * HOP
    def med(a, b, arr=L, tt=tl):
        s = arr[(tt >= a) & (tt <= b)]
        return float(np.median(s)) if len(s) else np.nan
    L_pre, L_post = med(T0 - 10, T0 - 0.5), med(T1 + 1, T1 + 11)
    L_land = med(T1, T1 + 8)
    lvl = {"pre_lufs": round(L_pre, 1), "post_lufs": round(L_post, 1), "land_lufs": round(L_land, 1)}
    scan = (tl >= T0) & (tl <= T1 + 8)
    ref = L_pre
    if np.isfinite(ref) and scan.any():
        Ls = L[scan]
        ns = runs(Ls < ref - 12, HOP)
        dips = runs(Ls < min(ref, L_post if np.isfinite(L_post) else ref) - 6, HOP)
        longest_ns = max([r[0] for r in ns], default=0)
        longest_dip = max([r[0] for r in dips], default=0)
        lvl["near_silence_s"] = round(longest_ns, 1)
        lvl["dip_s"] = round(longest_dip, 1)
        lvl["min_lufs"] = round(float(Ls.min()), 1)
        def why_quiet(st, ln):
            """Is the incoming track itself quiet there (its intro/breakdown), or did the mix turn things down?"""
            xb_, srb_, _ = rec.tap("rawB", st, st + ln)
            xb2, _, _ = rec.tap("rawB", T1 + 8, T1 + 14)
            if len(xb_) > srb_ * 0.2 and len(xb2) > srb_:
                d = 10 * np.log10((xb_ ** 2).mean() + 1e-12) - 10 * np.log10((xb2 ** 2).mean() + 1e-12)
                if d < -8:
                    return f"; the incoming track itself is {-d:.0f} dB quieter there (entry in its intro/breakdown)"
            return "; both decks turned down by the mix"
        if longest_ns >= 0.8:
            st = tl[scan][[r[1] for r in ns if r[0] == longest_ns][0]]
            where = "after the mix" if st >= T1 - 0.05 else f"at bar {(st - T0) / bar_wall:.0f}"
            penalize(min(40, 10 + 8 * longest_ns), f"{longest_ns:.1f} s near-silence {where} "
                     f"({Ls.min() - ref:+.0f} LU below the outgoing){why_quiet(st, longest_ns)}", "level")
        elif longest_dip >= 1.0:
            penalize(min(20, 4 * longest_dip), f"level dips > 6 LU for {longest_dip:.1f} s", "level")
        dur = (tl >= T0) & (tl <= T1)
        if dur.any():
            bump = float(np.percentile(L[dur], 95)) - max(L_pre, L_post if np.isfinite(L_post) else L_pre)
            lvl["bump_lu"] = round(bump, 1)
            if bump > 2.5:
                penalize(min(15, 3 * (bump - 2.5) + 3), f"level bump +{bump:.1f} LU during the mix", "level")
        # abruptness: the master's loudness beat by beat through the mix; outside the techniques
        # meant to be heard (cut, chop, echo, effects, segue) no step from one beat to the next
        if tech not in AUDIBLE_ON_PURPOSE and len(xm) > srm:
            beat_w = bar_wall / 4
            edges = np.arange(T0, T1 + beat_w, beat_w)
            db = []
            for a in edges:
                i0, i1 = int((a - sm) * srm), int((a + beat_w - sm) * srm)
                seg = xm[max(0, i0):max(0, i1)]
                db.append(10 * np.log10((seg ** 2).mean() + 1e-12) if len(seg) > srm * beat_w * 0.5 else np.nan)
            db = np.array(db)
            steps_db = np.abs(np.diff(db))
            if np.isfinite(steps_db).any():
                k = int(np.nanargmax(steps_db))
                lvl["abrupt_db"] = round(float(steps_db[k]), 1)
                if steps_db[k] > ABRUPT_DB:
                    penalize(min(20, 4 * (steps_db[k] - ABRUPT_DB) + 6),
                             f"loudness step {steps_db[k]:.1f} dB from one beat to the next at bar {(edges[k + 1] - T0) / bar_wall:.1f} (the mix is heard)", "level")
        if np.isfinite(L_land) and L_land - ref < -5:
            d = ref - L_land
            penalize(min(20, 2 * (d - 5) + 5), f"incoming lands {d:.0f} LU quieter than the outgoing (quiet intro)", "level")
        lvl["land_minus_pre_lu"] = round(float(L_land - ref), 1) if np.isfinite(L_land) else None
        if np.isfinite(L_post) and L_post - ref > 4:
            penalize(min(10, 2 * (L_post - ref - 4) + 3), f"incoming plays {L_post - ref:.0f} LU louder than the outgoing", "level")
    res["level"] = lvl

    # ── bass ──
    # Each deck's bass after its EQ and fader against its own bass before them, at the
    # same moment: a breakdown in either track is not mistaken for a bass that was cut.
    bass = {}
    lowM = low_band(xm, srm)
    lm_pre, lm_post = med(T0 - 10, T0 - 0.5, lowM, tl[:len(lowM)]), med(T1 + 1, T1 + 11, lowM, tl[:len(lowM)])
    durm = (tl[:len(lowM)] >= T0) & (tl[:len(lowM)] <= T1)
    if durm.any() and np.isfinite(lm_pre):
        bass["master_low_excess_db"] = round(float(np.percentile(lowM[durm], 90)) -
                                             max(lm_pre, lm_post if np.isfinite(lm_post) else lm_pre), 1)
    sig = {}
    for k in ("outA", "outB", "rawA", "rawB"):
        x_, sr_, s_ = rec.tap(k, T0 - 1, T1 + 1)
        sig[k] = (x_, sr_, s_)
    if all(len(v[0]) > v[1] for v in sig.values()):
        n = min(len(v[0]) for v in sig.values())
        sr_ = sig["outA"][1]
        lv = {k: low_band(v[0][:n], sr_) for k, v in sig.items()}
        lsum = low_band(sig["outA"][0][:n] + sig["outB"][0][:n], sr_)
        tt = sig["outA"][2] + 0.2 + np.arange(len(lsum)) * HOP
        inmix = (tt >= T0) & (tt <= T1)
        ref = max(np.median(lv["rawA"][inmix]), np.median(lv["rawB"][inmix])) if inmix.any() else -99
        fullA = (lv["outA"] > lv["rawA"] - 6) & (lv["rawA"] > ref - 20)
        fullB = (lv["outB"] > lv["rawB"] - 6) & (lv["rawB"] > ref - 20)
        both = fullA & fullB & inmix
        dbl = both.sum() * HOP / bar_wall
        loud = np.maximum(lv["outA"], lv["outB"])
        comparable = inmix & (np.minimum(lv["outA"], lv["outB"]) > loud - 6) & (loud > ref - 20)
        # piled = the summed low end above the louder track's own full bass (a crossfade
        # where both sit at -13 dB sums to less than one track alone: not piled)
        full = np.maximum(lv["rawA"], lv["rawB"])
        piled = float(np.median((lsum - full)[comparable])) if comparable.sum() >= 5 else 0.0
        piled_bars = comparable.sum() * HOP / bar_wall
        hole = inmix & (lsum < ref - 20)
        hol = max([r[0] for r in runs(hole[inmix], HOP)], default=0) / bar_wall
        bass.update({"doubled_bars": round(float(dbl), 1), "piled_bars": round(float(piled_bars), 1),
                     "piled_db": round(piled, 1), "hole_bars": round(float(hol), 1)})
        if dbl >= 1:
            penalize(min(25, 3 * dbl), f"bass doubled for {dbl:.0f} bar{'s' if dbl >= 1.5 else ''} (both basslines through at full)", "bass")
        elif piled_bars >= 2 and piled > 1.5:
            penalize(min(15, 2 * piled_bars), f"two basslines at once for {piled_bars:.0f} bars (+{piled:.1f} dB low end)", "bass")
        if hol >= 2 and tech not in NO_GRID | {"echo_out"}:
            a_gone = float(np.median(lv["rawA"][hole])) < ref - 20 if hole.any() else False
            b_cut = float(np.median((lv["outB"] - lv["rawB"])[hole])) < -12 if hole.any() else False
            why = (" (the outgoing has no bass there and the incoming bass is still cut)" if a_gone and b_cut else "")
            penalize(5, f"no bass at all for {hol:.0f} bars mid-mix{why}", "bass")
    res["bass"] = bass

    # ── steps and clicks ──
    # every knob jump the engine made, against the jumps the plan's curves have
    planned = []
    if w and len(dA) >= 2:
        ph0 = round(phase(dA, w["startOut"]))
        for side, deck in (("out", "A"), ("in", "B")):
            for knob in KNOB_JUMP:
                # the incoming deck waits with its fader down: its "default" before the first point is 0
                default = 0.0 if (side == "in" and knob == "fader") else KNOB_DEFAULT[knob]
                for bar in curve_steps(w["curves"][side][knob], default) if knob != "hp" and knob != "lp" else \
                        [p[0] for i, p in enumerate(w["curves"][side][knob]) if p[2] in ("step", "hold")]:
                    tt = tA(at_phase(dA, ph0 + bar))
                    if tt is not None:
                        planned.append((deck, knob, tt))
    steps = []
    for deck in ("A", "B"):
        for j in knob_jumps(rec, deck, T0 - 2, T1 + 0.5):
            near = min([abs(j["t"] - p[2]) for p in planned if p[0] == deck and p[1] == j["knob"]], default=9)
            at_end = abs(j["t"] - T1) < 0.1
            j.update({"t": round(j["t"] - T0, 3), "planned": near < 0.1, "at_end": at_end,
                      "from": round(j["from"], 2), "to": round(j["to"], 2)})
            steps.append(j)
    res["steps"] = steps
    # the outgoing deck stops at the end anyway; the incoming one is heard: a jump there is abrupt
    unplanned = [s_ for s_ in steps if not s_["planned"] and not (s_["at_end"] and s_["deck"] == "A")
                 and not (rescued and s_["t"] >= (m.get("lastRescue") or {}).get("at", 9e9) - T0 - 0.05)]
    if unplanned and tech not in NO_GRID:
        s_ = unplanned[0]
        unit = {"fader": "", "echo": ""}.get(s_["knob"], " dB") if s_["knob"] not in ("hp", "lp") else " oct"
        where = "when the mix ends" if s_["at_end"] else f"at bar {s_['t'] / bar_wall:.1f}"
        penalize(min(24, 8 * len(unplanned)), f"{len(unplanned)} unplanned knob jump(s): deck {s_['deck']} {s_['knob']} "
                 f"{s_['from']:g} -> {s_['to']:g}{unit} {where}", "steps")
    ck = clicks(rec, T0 - 2, T1 + 4)
    res["clicks"] = [round(c - T0, 3) for c in ck]
    # a click only counts against the mix where the engine did something at that instant
    # (a knob jump, a seek, the loop splice, the end of the mix); elsewhere it is listed only
    actions = [T0 + s_["t"] for s_ in steps] + [x["t"] for x in m.get("seeks", [])] + [T0, T1]
    made = [c for c in ck if min(abs(c - a_) for a_ in actions) < 0.03]
    res["clicks_engine"] = [round(c - T0, 3) for c in made]
    if made:
        penalize(min(12, 4 * len(made)), f"{len(made)} click(s) where the engine changed something, first at "
                 f"{made[0] - T0:+.2f} s", "steps")

    # seeks of an audible deck (should never happen)
    loud_seeks = [s for s in m.get("seeks", []) if s.get("fader", 0) > 0.05 and T0 - 1 <= s["t"] <= T1]
    if loud_seeks:
        penalize(10, f"deck {loud_seeks[0]['deck']} jumped (seek) while audible", "steps")

    res["health"] = health(rec, T0, T1)
    if beat.get("cold_start"):
        res["diagnosis"] = res.get("diagnosis", []) + [f"incoming started cold: {beat['preroll_s']:.1f} s pre-roll "
                                                        f"(entry {w['startIn']:.1f} s into the file, nothing before it to lock on)"]
    if beat.get("grid_err_A_ms") is not None and beat.get("grid_err_B_ms") is not None:
        gd = beat["grid_err_B_ms"] - beat["grid_err_A_ms"]
        beat["grid_diff_ms"] = round(gd, 1)
        if abs(gd) > 15:
            res["diagnosis"] = res.get("diagnosis", []) + [f"analysis grids disagree by {gd:+.0f} ms (B vs A, kicks against their grids)"]
    if job.get("expect"):
        e = job["expect"]
        res["selftest"] = {"expect": e, "lag_ms": beat.get("mean_ms"), "grid_err_A_ms": beat.get("grid_err_A_ms"),
                           "grid_err_B_ms": beat.get("grid_err_B_ms"),
                           "near_silence_s": lvl.get("near_silence_s"), "engine_phase_err_ms": beat.get("engine_phase_err_ms")}
    res["penalties"] = sorted(pen, key=lambda p: -p["points"])
    res["score"] = max(0, round(100 - sum(p["points"] for p in pen)))
    res["reasons"] = [p["reason"] for p in res["penalties"]]
    res["measurable"] = True
    return res


# ── a whole run ────────────────────────────────────────────────────────────
def analyze_dir(rec_dir, label=""):
    out = []
    selftest = []
    for base in sorted(glob.glob(os.path.join(rec_dir, "*.json"))):
        base = base[:-5]
        try:
            out.append(analyze_one(base))
        except Exception as e:      # report it, keep going
            import traceback
            out.append({"id": os.path.basename(base), "score": None, "error": f"{e}", "trace": traceback.format_exc()[-800:]})
    failed = [os.path.basename(p)[:-7] for p in glob.glob(os.path.join(rec_dir, "*.failed"))]
    selftest = [r for r in out if r.get("selftest")]
    out = [r for r in out if not r.get("selftest") and r.get("plan") != "selftest"]
    by = {}
    for r in out:
        if r.get("score") is None:
            continue
        by.setdefault(r.get("technique", "?"), []).append(r)
    summary = {}
    for tech, rs in sorted(by.items()):
        bm = [r["beat"]["mean_abs_ms"] for r in rs if r.get("beat", {}).get("mean_abs_ms") is not None]
        summary[tech] = {
            "n": len(rs), "score_mean": round(statistics.mean(r["score"] for r in rs), 1),
            "score_min": min(r["score"] for r in rs),
            "beat_mean_abs_ms_median": round(statistics.median(bm), 1) if bm else None,
            "tight_share": round(sum(1 for x in bm if x <= 10) / len(bm), 2) if bm else None,
            "near_silence": sum(1 for r in rs if r.get("level", {}).get("near_silence_s", 0) >= 0.8),
            "bass_doubled": sum(1 for r in rs if r.get("bass", {}).get("doubled_bars", 0) >= 1),
            "rescued": sum(1 for r in rs if r.get("conformance", {}).get("rescued")),
            "clicks": sum(len(r.get("clicks_engine", [])) for r in rs),
        }
    scored = [r for r in out if r.get("score") is not None]
    matched = [r for r in scored if r.get("technique") not in NO_GRID | {"cut", "echo_out"}]
    return {"label": label, "transitions": out, "failed": failed, "by_technique": summary, "selftest": selftest,
            "overall": {"n": len(scored), "score_mean": round(statistics.mean(r["score"] for r in scored), 1) if scored else None,
                        "beatmatched_share": round(len(matched) / len(scored), 2) if scored else None,
                        "unreliable": sum(1 for r in scored if r.get("health")),
                        "realtime": {"runs": sum(1 for r in out if (r.get("realtime") or {}).get("clock_slip_ms") is not None),
                                     "not_real_time": sum(1 for r in out if not (r.get("realtime") or {}).get("ok", True)),
                                     "worst_clock_slip_ms": max([r["realtime"]["clock_slip_ms"] for r in out if (r.get("realtime") or {}).get("clock_slip_ms") is not None], default=None),
                                     "worst_underrun_ms": max([r["realtime"]["underrun_ms"] for r in out if (r.get("realtime") or {}).get("underrun_ms") is not None], default=None),
                                     "decks": next((r["realtime"]["decks"] for r in out if (r.get("realtime") or {}).get("decks")), None)}}}


def markdown(rep):
    L = []
    run = rep.get("run", {})
    L.append(f"# DJ transition audit {rep.get('label') or ''}".rstrip())
    L.append("")
    L.append(f"Plans: {'; '.join(run.get('plans', []))}  ")
    ov = rep["overall"]
    L.append(f"Transitions: {ov['n']} (failed to record: {len(rep['failed'])}), mean score **{ov['score_mean']}**, "
             f"beat-matched techniques {int((ov['beatmatched_share'] or 0) * 100)}% (blend/bass_swap/filter/loop/chop), "
             f"play time {run.get('play_seconds', '?')} s, runs with a health warning: {ov['unreliable']}")
    rt = ov.get("realtime") or {}
    if rt.get("runs"):
        L.append("")
        L.append(f"Real time ({', '.join(rt.get('decks') or [])} decks): worst audio-clock slip {rt['worst_clock_slip_ms']} ms, "
                 f"worst underrun {rt['worst_underrun_ms']} ms, runs over {RT_SLIP_MS:g} ms: {rt['not_real_time']} of {rt['runs']}")
    L.append("")
    L.append("## Per technique")
    L.append("")
    L.append("| technique | n | score mean | min | beat offset median (ms) | tight (<=10 ms) | near-silence | bass doubled | rescued | clicks |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for t, s in rep["by_technique"].items():
        L.append(f"| {t} | {s['n']} | {s['score_mean']} | {s['score_min']} | {s['beat_mean_abs_ms_median']} | "
                 f"{'' if s['tight_share'] is None else str(int(s['tight_share'] * 100)) + '%'} | {s['near_silence']} | "
                 f"{s['bass_doubled']} | {s['rescued']} | {s['clicks']} |")
    L.append("")
    scored = sorted([r for r in rep["transitions"] if r.get("score") is not None], key=lambda r: r["score"])
    L.append("## Worst 10")
    L.append("")
    for r in scored[:10]:
        L.append(f"- **{r['score']}** `{r['id']}` {r.get('technique')} {r.get('bars', '')} bars, "
                 f"{r['bpm'][0]} -> {r['bpm'][1]} bpm, {r['key'][0]} -> {r['key'][1]}: {r['from']} -> {r['to']}  ")
        L.append(f"  {'; '.join(r['reasons']) or 'no problems found'}"
                 f"{'  (health: ' + '; '.join(r['health']) + ')' if r.get('health') else ''}  ")
        if r.get("diagnosis"):
            L.append(f"  why: {'; '.join(r['diagnosis'])}")
    L.append("")
    L.append("## All transitions")
    L.append("")
    L.append("| id | technique | bars | bpm | score | beat mean/max (ms) | drift | grid A/B (ms) | bars off | pre->land LUFS | near-sil (s) | bass dbl (bars) | reasons |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in sorted(scored, key=lambda r: r["id"]):
        b, lv, bs = r.get("beat", {}), r.get("level", {}), r.get("bass", {})
        L.append(f"| {r['id']}{'*' if r.get('health') else ''} | {r.get('technique')} | {r.get('bars')} | {r['bpm'][0]}->{r['bpm'][1]} | {r['score']} | "
                 f"{b.get('mean_abs_ms', '-')}/{b.get('max_abs_ms', '-')} ({b.get('n', 0)} bars) | {b.get('drift_span_ms', '-')} | "
                 f"{b.get('grid_err_A_ms', '-')}/{b.get('grid_err_B_ms', '-')} | {r.get('bars_off_beats', '-')} | "
                 f"{lv.get('pre_lufs', '-')}->{lv.get('land_lufs', '-')} | {lv.get('near_silence_s', '-')} | "
                 f"{bs.get('doubled_bars', '-')} | {'; '.join(r['reasons'])[:160]} |")
    if rep.get("selftest"):
        L.append("")
        L.append("## Self-test (made-up tracks with a known error)")
        L.append("")
        L.append("| case | technique | expected B-vs-A (ms) | measured (ms) | grid A exp/meas | grid B exp/meas | engine believed (mean abs ms) | near-silence | score | reasons |")
        L.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in rep["selftest"]:
            st = r["selftest"]; e = st["expect"]
            L.append(f"| {r['id']} | {r.get('technique')} | {e['lag_ms']:+d} | {st['lag_ms']} | {e['grid_err_A_ms']}/{st['grid_err_A_ms']} | "
                     f"{e['grid_err_B_ms']}/{st['grid_err_B_ms']} | {(st.get('engine_phase_err_ms') or {}).get('mean_abs')} | "
                     f"{'expected' if e['near_silence'] else 'none expected'}: {st['near_silence_s']} s | {r['score']} | {'; '.join(r['reasons'])[:140]} |")
    bad = [r for r in rep["transitions"] if r.get("score") is None]
    if bad or rep["failed"]:
        L.append("")
        L.append("## Not measured")
        for r in bad:
            L.append(f"- `{r['id']}`: {r.get('error')}")
        for f in rep["failed"]:
            L.append(f"- `{f}`: recording failed (see rec/{f}.failed)")
    L.append("")
    L.append("Scores: 100 minus penalties (see app/tests/audit/README.md). Beat offsets come from the decks' "
             "recorded sound, not from the engine's own phase estimate. `*` = a health note (the browser was "
             "short of time: audio clock behind wall time, stalls, dropouts): read those numbers with care.")
    return "\n".join(L) + "\n"
