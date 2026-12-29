"""Measuring a recorded DJ set blind: what the pros do, in numbers.

The pro reference (app/docs/dj-pro-reference.md) was first measured by a
one-off script. This is that method as a module, so more sets and more styles
can be measured the same way. No track list and no library are needed: the
set is its own reference. Only numbers come out, never audio.

1. Beats and downbeats from the service's tracker (dj/beats.py) over the whole
   set, repaired and made into regular 4/4 bars the way the analysis does, the
   beats moved onto the kick attacks of the low band.
2. Per bar a 48-band spectrum and a chroma vector. A change of track is where
   the 16 bars before and the 16 after (also 8 and 8) are unlike each other
   but each alike within, and the bars after do not return to the earlier
   sound (that would be a breakdown); plus every tempo step of 5% or more.
   Known change times (a published track list) can be given instead.
3. Per change the bars around it are fitted as a * outgoing + c * incoming
   (the two tracks' own bars before and after), in full band and in low, mid
   and high bands. From the incoming share per bar: where the mix starts (15%)
   and ends (85%), its length in bars, the order in which the bands hand over,
   and the technique: cut, bass swap, filter or EQ blend.
4. Context (a breakdown in or just before the mix, the place in the set),
   phrase (the outgoing's 8-bar grid), tempo before and after, the key
   relation, and how tight the two kicks sit in the overlap.

Doubts, as in the reference: changes found blind may be section changes
inside one track, and slow blends may be missed; a hi-hat intro under a full
groove is heard later than it starts, so long blends read a little short.
Every transition carries `contrast` (how unlike the two tracks sound) and
`fit_error`; `measured` is true only when both are good enough to trust.
"""

import math

import numpy as np

from . import analysis

STATS_VERSION = 1
SAMPLE_RATE = 22050            # the tracker's rate; the spectrum up to 10 kHz is plenty
N_FFT = 4096
HOP = 1024
N_BANDS = 48
BAND_FMIN = 40.0
BAND_FMAX = 10000.0
CHROMA_FMIN = 65.0
CHROMA_FMAX = 2100.0
LOW_HZ = 150.0                 # kick and bass
HIGH_HZ = 2500.0               # hats, air
BEATS_PER_BAR = 4
PHRASE_BARS = 8

# track changes
WINDOWS = (16, 8)              # bars either side
CHANGE_SCORE = 2.2             # between-windows distance over the spread within them
RETURN_SHARE = 0.55            # the sound comes back this close to the earlier one: a breakdown, no change
MIN_TRACK_BARS = 12            # two changes are at least this far apart
TEMPO_STEP = 0.05              # a tempo step this big between two stable stretches is a change by itself
CHROMA_WEIGHT = 1.5

# the fit
START_SHARE = 0.15
END_SHARE = 0.85
REF_BARS = 16                  # bars of each track taken as its own sound
REF_GAP = (8, 16, 24, 32, 40)  # how far from the change the references start; moved out while the mix reaches them
WEIGHT_FLOOR = 0.1
BAND_NEAR = 16                 # a band's own hand-over belongs to the mix when it is this close (bars)
REACH = 48                     # bars either side that are fitted
MIN_CONTRAST = 0.04            # 1 - cosine of the two references: under this the two tracks sound alike, no verdict
MAX_FIT_ERROR = 0.45           # the two-track fit leaves this share of the bars' spectrum unexplained at most
CUT_BARS = 1
SWAP_BARS = 2                  # the low band hands over within this many bars ...
SWAP_MIN_OVERLAP = 4           # ... while the rest overlaps at least this long
FILTER_APART = 4               # the outgoing's highs leave this many bars apart from its lows ...
FILTER_MIN_BARS = 8            # ... in a mix at least this long
BEATLESS_SHARE = 0.25          # a bar whose kick strength is under this share of the set's usual has no kick
BREAKDOWN_BEFORE = 8           # bars before the mix that count as "right after a breakdown"
TEMPO_FIT_BARS = 8
ONSET_RATE = 1102.5            # low-band onset envelope, about 1 ms steps
KICK_REACH = 0.03              # s around a beat where its kick attack is looked for
FLAM_MS = (3, 35)
FLAM_GAIN = 0.8                # a second attack counts when it fits with 20% less error than both kicks together
TECHNIQUES = ("cut", "bass_swap", "filter", "blend")
LENGTH_BUCKETS = ((1, "1"), (4, "2-4"), (8, "5-8"), (16, "9-16"), (32, "17-32"), (10 ** 6, "33+"))


def load_audio(path, sample_rate=SAMPLE_RATE):
    """Mono float32, decoded by ffmpeg (any container a downloader writes, video files too)."""
    import subprocess

    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sample_rate),
                           "-f", "f32le", "-"], capture_output=True)
    if done.returncode or not done.stdout:
        raise RuntimeError(f"ffmpeg could not read the audio: {done.stderr.decode(errors='replace')[:200]}")
    return np.frombuffer(done.stdout, dtype=np.float32)


# ── features ────────────────────────────────────────────────────────────
def band_edges(sample_rate=SAMPLE_RATE, n_fft=N_FFT):
    """FFT bin borders of the log-spaced bands (each at least one bin wide) and their centre Hz."""
    hz = np.geomspace(BAND_FMIN, min(BAND_FMAX, sample_rate / 2 * 0.95), N_BANDS + 1)
    bins = np.round(hz * n_fft / sample_rate).astype(int)
    for i in range(1, len(bins)):
        bins[i] = max(bins[i], bins[i - 1] + 1)
    centres = np.sqrt(bins[:-1] * bins[1:]) * sample_rate / n_fft
    return bins, centres


def frame_features(signal, sample_rate=SAMPLE_RATE):
    """(frame_times, band power (frames, N_BANDS), chroma power (frames, 12))."""
    x = np.asarray(signal, dtype=np.float32)
    if len(x) < N_FFT:
        x = np.pad(x, (0, N_FFT - len(x)))
    frames = np.lib.stride_tricks.sliding_window_view(x, N_FFT)[::HOP]
    window = np.hanning(N_FFT).astype(np.float32)
    bins, _ = band_edges(sample_rate)
    freqs = np.arange(N_FFT // 2 + 1) * sample_rate / N_FFT
    tonal = np.nonzero((freqs >= CHROMA_FMIN) & (freqs <= CHROMA_FMAX))[0]
    pitch_class = np.round(12 * np.log2(freqs[tonal] / 440.0)).astype(int) % 12
    fold = np.zeros((len(tonal), 12), dtype=np.float32)
    fold[np.arange(len(tonal)), pitch_class] = 1.0
    band = np.empty((len(frames), N_BANDS), dtype=np.float32)
    chroma = np.empty((len(frames), 12), dtype=np.float32)
    for start in range(0, len(frames), 1024):
        power = np.abs(np.fft.rfft(frames[start:start + 1024] * window, axis=1)) ** 2
        band[start:start + len(power)] = np.add.reduceat(power[:, :bins[-1]], bins[:-1], axis=1)
        chroma[start:start + len(power)] = power[:, tonal] @ fold
    times = (np.arange(len(frames)) * HOP + N_FFT / 2) / sample_rate
    return times, band, chroma


def per_span(times, values, borders):
    """Mean of the frame rows between consecutive borders (seconds): one row per span."""
    values = np.asarray(values, dtype=np.float64)
    which = np.searchsorted(borders, times, side="right") - 1
    ok = (which >= 0) & (which < len(borders) - 1)
    out = np.zeros((len(borders) - 1,) + values.shape[1:])
    count = np.bincount(which[ok], minlength=len(borders) - 1).astype(float)
    np.add.at(out, which[ok], values[ok])
    shape = (-1,) + (1,) * (values.ndim - 1)
    return out / np.maximum(count, 1).reshape(shape)


def low_band(signal, sample_rate=SAMPLE_RATE):
    """(rate, low-passed signal): the sound under LOW_HZ, by a linear-phase filter (no delay)."""
    x = np.asarray(signal, dtype=np.float32)
    factor = max(1, int(sample_rate // 4000))
    usable = len(x) // factor * factor
    x = x[:usable].reshape(-1, factor).mean(axis=1)
    rate = sample_rate / factor
    taps = int(rate / LOW_HZ * 4) | 1
    n = np.arange(taps) - taps // 2
    kernel = np.sinc(2 * LOW_HZ / rate * n) * np.hanning(taps)
    return rate, np.convolve(x, kernel / kernel.sum(), mode="same").astype(np.float32)


def low_onsets(signal, sample_rate=SAMPLE_RATE):
    """(rate, envelope): where the low band's level rises, in about 1 ms steps."""
    rate, low = low_band(signal, sample_rate)
    step = max(1, int(round(rate / ONSET_RATE)))
    usable = len(low) // step * step
    level = np.abs(low[:usable]).reshape(-1, step).mean(axis=1).astype(np.float64)
    return rate / step, np.maximum(0.0, np.diff(level, prepend=level[:1]))


# ── the grid ────────────────────────────────────────────────────────────
def bar_grid(beats, downbeats, beat_energy=None, onsets=None):
    """(beats on the kick attacks, index of each bar's first beat). Bars are regular 4/4
    the way the analysis makes them; the last bar is complete."""
    beats = np.asarray(analysis.repair_beats(beats), dtype=float)
    if onsets is not None and len(beats) >= 8:
        beats = analysis.refine_beats(beats, onsets)
    energy = beat_energy(beats) if callable(beat_energy) else beat_energy
    idx, _ = analysis.regular_downbeat_indices(beats, downbeats, energy)
    idx = np.asarray(idx, dtype=int)
    return beats, idx


def bar_times(beats, idx):
    """Start time of every bar plus the end of the last one."""
    if len(idx) == 0:
        return np.zeros(0)
    last = idx[-1] + BEATS_PER_BAR
    end = beats[last] if last < len(beats) else beats[-1] + (beats[-1] - beats[-2] if len(beats) > 1 else 0.5)
    return np.append(beats[idx], end)


def bar_tempo(borders):
    """BPM of every bar, median-smoothed over 5 bars."""
    length = np.diff(borders)
    bpm = 60.0 * BEATS_PER_BAR / np.maximum(length, 1e-3)
    if len(bpm) < 5:
        return bpm
    padded = np.pad(bpm, 2, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(padded, 5), axis=1)


def kick_strength(onsets, beats, idx):
    """Per bar: the low band's onset strength on its beats (the peak within KICK_REACH of each)."""
    rate, env = onsets
    reach = max(1, int(KICK_REACH * rate))
    centre = np.clip(np.round(np.asarray(beats) * rate).astype(int), 0, max(0, len(env) - 1))
    offsets = np.arange(-reach, reach + 1)
    at = np.clip(centre[:, None] + offsets[None, :], 0, max(0, len(env) - 1))
    per_beat = env[at].max(axis=1) if len(env) else np.zeros(len(beats))
    out = np.zeros(len(idx))
    for k, i in enumerate(idx):
        out[k] = per_beat[i:i + BEATS_PER_BAR].mean()
    return out


def beatless(strength):
    """True per bar without a kick: its strength under BEATLESS_SHARE of the set's usual."""
    strength = np.asarray(strength, dtype=float)
    usual = float(np.median(strength[strength > 0])) if (strength > 0).any() else 0.0
    return strength < BEATLESS_SHARE * usual


# ── track changes ───────────────────────────────────────────────────────
def bar_vectors(band, chroma):
    """One vector per bar for comparing sound: the spectrum's shape in dB (level taken
    out) and the chroma (unit length, weighted)."""
    db = 10 * np.log10(np.maximum(band, 1e-12))
    floor = np.percentile(db, 5)
    db = np.maximum(db, floor)
    shape = (db - db.mean(axis=1, keepdims=True)) / 10.0
    norm = np.linalg.norm(chroma, axis=1, keepdims=True)
    return np.hstack([shape, CHROMA_WEIGHT * chroma / np.maximum(norm, 1e-12) * math.sqrt(12)])


def change_scores(vectors, width):
    """Per bar border: (score, between). score = how unlike the `width` bars before and after
    are, over how much the bars differ within each window."""
    n = len(vectors)
    score, between = np.zeros(n), np.zeros(n)
    if n < 2 * width:
        return score, between
    csum = np.vstack([np.zeros(vectors.shape[1]), np.cumsum(vectors, axis=0)])
    csq = np.concatenate([[0.0], np.cumsum((vectors ** 2).sum(axis=1))])
    for b in range(width, n - width + 1):
        before = (csum[b] - csum[b - width]) / width
        after = (csum[b + width] - csum[b]) / width
        within_b = max(0.0, (csq[b] - csq[b - width]) / width - before @ before)
        within_a = max(0.0, (csq[b + width] - csq[b]) / width - after @ after)
        d = float(np.linalg.norm(after - before))
        between[b] = d
        score[b] = d / (math.sqrt((within_b + within_a) / 2) + 0.05 * math.sqrt(vectors.shape[1]))
    return score, between


def _returns(vectors, b, width):
    """The sound after bar b comes back to the one before it within 4 windows: a breakdown."""
    before = vectors[b - width:b].mean(axis=0)
    after = vectors[b:b + width].mean(axis=0)
    gap = np.linalg.norm(after - before)
    for k in range(width, 4 * width + 1, max(1, width // 2)):
        later = vectors[b + k:b + k + width]
        if len(later) < width:
            break
        if np.linalg.norm(later.mean(axis=0) - before) < RETURN_SHARE * gap:
            return True
    return False


def tempo_steps(bpm, stable=8):
    """Bar borders where the tempo steps TEMPO_STEP or more between two stable stretches."""
    out = []
    for b in range(stable, len(bpm) - stable + 1):
        before, after = bpm[b - stable:b], bpm[b:b + stable]
        mb, ma = float(np.median(before)), float(np.median(after))
        steady = np.ptp(before) < 0.02 * mb and np.ptp(after) < 0.02 * ma
        if steady and abs(ma - mb) / mb >= TEMPO_STEP:
            out.append((abs(ma - mb) / mb, b))
    picked = []
    for _, b in sorted(out, reverse=True):
        if all(abs(b - p) >= stable for p in picked):
            picked.append(b)
    return sorted(picked)


def find_changes(vectors, bpm=None, threshold=CHANGE_SCORE):
    """Bar borders where another track takes over, sorted."""
    found = {}
    for width in WINDOWS:
        score, _ = change_scores(vectors, width)
        for b in np.argsort(-score):
            if score[b] < threshold:
                break
            b = int(b)
            if any(abs(b - other) < MIN_TRACK_BARS for other in found):
                continue
            if _returns(vectors, b, width):
                continue
            found[b] = float(score[b])
    for b in (tempo_steps(bpm) if bpm is not None else ()):
        near = [other for other in found if abs(b - other) < PHRASE_BARS]
        if not near:
            found[b] = float("inf")
    return sorted(found)


# ── one transition ──────────────────────────────────────────────────────
def _two_gains(spectrum, out_ref, in_ref):
    """Non-negative (a, c) with spectrum ~ a * out_ref + c * in_ref, rows at once."""
    aa, cc, ac = out_ref @ out_ref, in_ref @ in_ref, out_ref @ in_ref
    sa, sc = spectrum @ out_ref, spectrum @ in_ref
    det = aa * cc - ac * ac
    if det <= 1e-12 * max(aa * cc, 1e-30):
        det = 0.0
    a = (sa * cc - sc * ac) / det if det else np.full(len(spectrum), np.nan)
    c = (sc * aa - sa * ac) / det if det else np.full(len(spectrum), np.nan)
    only_a = np.maximum(sa / max(aa, 1e-30), 0.0)
    only_c = np.maximum(sc / max(cc, 1e-30), 0.0)
    bad = ~np.isfinite(a) | ~np.isfinite(c)
    a, c = np.where(bad, only_a, a), np.where(bad, 0.0, c)
    neg_a, neg_c = a < 0, c < 0
    a = np.where(neg_c, only_a, np.where(neg_a, 0.0, a))
    c = np.where(neg_a & ~neg_c, only_c, np.where(neg_c, 0.0, c))
    return a, c


def band_weight(out_ref, in_ref):
    """Per band: one over the references' own level, with a floor of a tenth of their average
    band, so bands where neither track has sound do not decide the fit."""
    level = (out_ref + in_ref) / 2
    return 1.0 / (level + WEIGHT_FLOOR * max(float(level.mean()), 1e-12))


def fit_bars(band, lo, hi, out_ref, in_ref, cols=None):
    """Gains (a, c), incoming share and fit error per bar lo..hi. Bands are weighted by the
    references' own level, so the bass does not decide alone."""
    cols = slice(None) if cols is None else cols
    weight = band_weight(out_ref, in_ref)[cols]
    a_ref, c_ref = out_ref[cols] * weight, in_ref[cols] * weight
    rows = band[lo:hi, cols] * weight
    a, c = _two_gains(rows, a_ref, c_ref)
    model = a[:, None] * a_ref[None, :] + c[:, None] * c_ref[None, :]
    error = np.linalg.norm(rows - model, axis=1) / np.maximum(np.linalg.norm(rows, axis=1), 1e-12)
    share = c / np.maximum(a + c, 1e-9)
    return a, c, share, error


def _crossing(share, centre):
    """(start, end, mid): the bar where the incoming share last was under START_SHARE before
    it passes 50% (the mix starts after it), the first bar from which it stays over
    END_SHARE, and the 50% bar itself. Indices into `share`; None when it never crosses."""
    over = share >= 0.5
    flips = [i for i in range(1, len(share)) if over[i] and not over[i - 1]]
    if not flips:
        return None
    mid = min(flips, key=lambda i: abs(i - centre))
    start = mid
    while start > 0 and share[start - 1] >= START_SHARE:
        start -= 1
    end = mid
    while end < len(share) - 1 and not (share[end] >= END_SHARE and share[end + 1] >= END_SHARE * 0.9):
        end += 1
    return start, end, mid


def _reference(band, bars, usable):
    """A track's own sound: the median spectrum of its full bars (kick on) in a window."""
    bars = [b for b in bars if 0 <= b < len(band)]
    full = [b for b in bars if usable[b]]
    rows = band[full if len(full) >= max(4, len(bars) // 3) else bars]
    return np.median(rows, axis=0) if len(rows) else None


def band_groups(centres):
    return {"low": np.nonzero(centres < LOW_HZ)[0], "mid": np.nonzero((centres >= LOW_HZ) & (centres < HIGH_HZ))[0],
            "high": np.nonzero(centres >= HIGH_HZ)[0]}


def measure_transition(band, centres, change, no_kick, left=0, right=None, ref_bars=REF_BARS, ref_gap=REF_GAP,
                       reach=REACH):
    """The mix around one change (a bar border), or None when no reference bars exist.

    left/right: the neighbouring changes (the references stay inside this play). A short
    clip of one transition is measured with fewer reference bars closer to the change."""
    n = len(band)
    right = n if right is None else right
    usable = ~np.asarray(no_kick, dtype=bool)
    groups = band_groups(centres)
    result = None
    least = min(4, ref_bars)
    for gap in ref_gap:
        out_bars = range(max(left, change - gap - ref_bars), max(left, change - gap))
        in_bars = range(min(right, change + gap), min(right, change + gap + ref_bars))
        if len(out_bars) < least or len(in_bars) < least:
            break
        out_ref, in_ref = _reference(band, out_bars, usable), _reference(band, in_bars, usable)
        if out_ref is None or in_ref is None:
            break
        lo, hi = max(0, change - reach), min(n, change + reach)
        a, c, share, error = fit_bars(band, lo, hi, out_ref, in_ref)
        cross = _crossing(share, change - lo)
        w = band_weight(out_ref, in_ref)
        cos = float((out_ref * w) @ (in_ref * w) / (np.linalg.norm(out_ref * w) * np.linalg.norm(in_ref * w) + 1e-30))
        result = {"lo": lo, "hi": hi, "a": a, "c": c, "share": share, "error": error, "cross": cross,
                  "out_ref": out_ref, "in_ref": in_ref, "contrast": 1.0 - cos, "gap": gap,
                  "out_bars": (out_bars.start, out_bars.stop), "in_bars": (in_bars.start, in_bars.stop)}
        if cross is None:
            continue
        start, end = lo + cross[0], lo + cross[1]
        if start >= out_bars.stop and end < in_bars.start:
            break                       # the mix lies between the references: they are clean
    if result is None or result["cross"] is None:
        return None
    lo = result["lo"]
    start, end, mid = (lo + v for v in result["cross"])
    out = {"bar": int(mid), "start_bar": int(start), "end_bar": int(end), "bars": int(max(1, end - start + 1)),
           "contrast": round(result["contrast"], 4),
           "fit_error": round(float(np.median(result["error"][start - lo:end - lo + 1])), 3),
           "clean_refs": bool(start >= result["out_bars"][1] and end < result["in_bars"][0])}
    per = {}
    for name, cols in groups.items():
        if len(cols) < 2:
            continue
        a, c, share, _ = fit_bars(band, lo, result["hi"], result["out_ref"], result["in_ref"], cols)
        per[name] = {"a": a, "c": c, "share": share, "cross": _crossing(share, mid - lo)}
    # the mix lasts from the first band that starts to hand over to the last one that is done: the
    # full-band share alone flips where the lows swap and would call a long blend short
    near = [g["cross"] for g in per.values() if g["cross"] is not None and abs(lo + g["cross"][2] - mid) <= BAND_NEAR]
    if near:
        start = min([start] + [lo + c[0] for c in near])
        end = max([end] + [lo + c[1] for c in near])
        out.update({"start_bar": int(start), "end_bar": int(end), "bars": int(max(1, end - start + 1)),
                    "fit_error": round(float(np.median(result["error"][start - lo:end - lo + 1])), 3),
                    "clean_refs": bool(start >= result["out_bars"][1] and end < result["in_bars"][0])})
    for name, g in per.items():
        if g["cross"] is None:
            out[name] = None
            continue
        s, e, m = (lo + v for v in g["cross"])
        out[name] = {"start": int(s - start), "end": int(e - start), "swap": int(m - start),
                     "bars": int(max(1, e - s + 1))}
        # where the outgoing leaves this band (its gain under START_SHARE for good) and the incoming
        # arrives (its gain over half), in bars from the start of the mix
        a, c = g["a"], g["c"]
        gone = [i for i in range(len(a)) if (a[i:i + 2] < START_SHARE).all()]
        gone = [i for i in gone if i >= max(0, start - lo - 2)]
        here = [i for i in range(len(c)) if c[i] >= 0.5 and i >= max(0, start - lo - 2)]
        out[name]["out_gone"] = int(gone[0] + lo - start) if gone else None
        out[name]["in_here"] = int(here[0] + lo - start) if here else None
        both = (a[max(0, start - lo):end - lo + 1] >= 0.5) & (c[max(0, start - lo):end - lo + 1] >= 0.5)
        out[name]["both_bars"] = int(both.sum())
    out["technique"] = technique(out)
    out["breakdown_in_mix"] = bool(np.asarray(no_kick)[start:end + 1].any()) if end > start else False
    before = np.asarray(no_kick)[max(0, start - BREAKDOWN_BEFORE):start]
    out["after_breakdown"] = bool(before.sum() >= 2)
    return out


def technique(t):
    """cut, bass_swap, filter or blend, from one measured transition."""
    bars, low, high = t["bars"], t.get("low"), t.get("high")
    if bars <= CUT_BARS:
        return "cut"
    if low and low["bars"] <= SWAP_BARS and bars >= SWAP_MIN_OVERLAP:
        return "bass_swap"
    if (bars >= FILTER_MIN_BARS and low and high and low.get("out_gone") is not None
            and high.get("out_gone") is not None and abs(high["out_gone"] - low["out_gone"]) >= FILTER_APART):
        return "filter"
    return "blend"


# ── phrase, tempo, downbeat ─────────────────────────────────────────────
def phrase_offset(vectors, level, lo, hi):
    """Where the 8-bar phrases of the play lo..hi start (bar index modulo 8), from where its
    timbre and level change; None when the play is too short to tell."""
    if hi - lo < 3 * PHRASE_BARS:
        return None
    novelty = np.zeros(hi - lo)
    for b in range(lo + 2, hi - 2):
        timbre = np.linalg.norm(vectors[b:b + 2].mean(axis=0) - vectors[b - 2:b].mean(axis=0))
        loud = abs(level[b:b + 2].mean() - level[b - 2:b].mean())
        novelty[b - lo] = timbre + loud
    votes = [novelty[[i for i in range(len(novelty)) if (lo + i) % PHRASE_BARS == p]].sum() for p in range(PHRASE_BARS)]
    return int(np.argmax(votes))


def on_phrase(bar, offset):
    """(exactly, within one bar) on the 8-bar grid."""
    if offset is None:
        return None, None
    d = (bar - offset) % PHRASE_BARS
    return d == 0, d in (0, 1, PHRASE_BARS - 1)


def tempo_at(beats, idx, bar, bars=TEMPO_FIT_BARS, after=False):
    """BPM from a line through the beats of `bars` bars before (or after) a bar."""
    lo, hi = (bar, bar + bars) if after else (bar - bars, bar)
    lo, hi = max(0, lo), min(len(idx) - 1, hi)
    if hi - lo < 2:
        return None
    t = np.asarray(beats[idx[lo]:idx[hi] + 1], dtype=float)
    if len(t) < 8:
        return None
    slope = np.polyfit(np.arange(len(t)), t, 1)[0]
    return 60.0 / slope if slope > 0 else None


def model_phase(beats, downbeats, idx, lo, hi):
    """The beat of the bar (0-3, counted on the regular grid) the tracker hears as the one in
    bars lo..hi, or None."""
    if hi <= lo or lo < 0 or hi >= len(idx):
        return None
    first, last = idx[lo], idx[hi]
    model = [i for i in analysis.model_downbeat_indices(beats, downbeats) if first <= i < last]
    if len(model) < 3:
        return None
    votes = np.bincount([(i - first) % BEATS_PER_BAR for i in model], minlength=BEATS_PER_BAR)
    return int(votes.argmax()) if votes.max() >= 0.6 * votes.sum() else None


# ── tightness ───────────────────────────────────────────────────────────
def kick_attacks(onsets, beats):
    """(attack time per beat, its strength): the steepest low-band rise within KICK_REACH."""
    rate, env = onsets
    reach = max(1, int(KICK_REACH * rate))
    centre = np.round(np.asarray(beats, dtype=float) * rate).astype(int)
    offsets = np.arange(-reach, reach + 1)
    at = np.clip(centre[:, None] + offsets[None, :], 0, max(0, len(env) - 1))
    window = env[at] if len(env) else np.zeros((len(beats), len(offsets)))
    best = window.argmax(axis=1)
    return (centre + offsets[best]) / rate, window.max(axis=1)


def grid_spread_ms(times, strength, floor):
    """RMS of the kick attacks around a straight grid, fitted per 8 bars; None with too few kicks."""
    times, strength = np.asarray(times, dtype=float), np.asarray(strength, dtype=float)
    residual = []
    for w in range(0, len(times), 32):
        t, s = times[w:w + 32], strength[w:w + 32]
        ok = s >= floor
        if ok.sum() < 8:
            continue
        k = np.arange(len(t))[ok]
        slope, base = np.polyfit(k, t[ok], 1)
        r = t[ok] - (slope * k + base)
        r = r[np.abs(r) <= 3 * max(np.std(r), 1e-4)]
        residual.extend(r)
    return float(np.sqrt(np.mean(np.square(residual))) * 1000.0) if len(residual) >= 8 else None


def _average_hit(onsets, beats, reach=0.06):
    rate, env = onsets
    n = int(reach * rate)
    centre = np.round(np.asarray(beats, dtype=float) * rate).astype(int)
    centre = centre[(centre - n >= 0) & (centre + n < len(env))]
    if len(centre) < 8:
        return None
    return env[centre[:, None] + np.arange(-n, n + 1)[None, :]].mean(axis=0)


def flam_ms(onsets, overlap_beats, out_beats, in_beats):
    """Offset (ms) of a second kick attack in the overlap, or None for none: the overlap's
    average hit fitted as the outgoing's hit plus the incoming's shifted by 3-35 ms, taken
    only when that fits FLAM_GAIN better than both kicks together."""
    rate = onsets[0]
    over, a, c = (_average_hit(onsets, b) for b in (overlap_beats, out_beats, in_beats))
    if over is None or a is None or c is None:
        return None

    def error(shift):
        moved = np.roll(c, shift)
        if shift > 0:
            moved[:shift] = 0
        elif shift < 0:
            moved[shift:] = 0
        basis = np.stack([a, moved], axis=1)
        gains, *_ = np.linalg.lstsq(basis, over, rcond=None)
        gains = np.maximum(gains, 0)
        return float(np.linalg.norm(over - basis @ gains)), gains

    together, _ = error(0)
    best, best_shift = together, 0
    lo, hi = (max(1, int(round(ms / 1000.0 * rate))) for ms in FLAM_MS)
    for shift in list(range(lo, hi + 1)) + list(range(-hi, -lo + 1)):
        e, gains = error(shift)
        if e < best and gains.min() > 0.2 * gains.max():
            best, best_shift = e, shift
    if best_shift and best < FLAM_GAIN * together:
        return round(best_shift / rate * 1000.0, 1)
    return None


# ── key ─────────────────────────────────────────────────────────────────
_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_NAMES = ("A", "Bb", "B", "C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab")


def chroma_key(chroma):
    """(Camelot code, strength) from a chroma vector (pitch class 0 = A): the best of the 24
    key profiles. Rough on a mix (the pitch moves with the tempo): a hint, marked as such."""
    v = np.asarray(chroma, dtype=float)
    if v.sum() <= 0:
        return None, 0.0
    v = v / v.sum()
    best, code = -2.0, None
    for tonic in range(12):
        for profile, scale in ((_MAJOR, "major"), (_MINOR, "minor")):
            r = float(np.corrcoef(np.roll(profile, tonic), v)[0, 1])
            if r > best:
                best, code = r, analysis.camelot(_NAMES[tonic], scale)
    return code, round(best, 3)


def key_relation(a, b):
    """same, adjacent (one step, same letter), relative (same number), or clash; None unknown."""
    if not a or not b:
        return None
    if a == b:
        return "same"
    na, la, nb, lb = int(a[:-1]), a[-1], int(b[:-1]), b[-1]
    if na == nb:
        return "relative"
    if la == lb and (na - nb) % 12 in (1, 11):
        return "adjacent"
    return "clash"


# ── the whole set ───────────────────────────────────────────────────────
def measure_set(signal, tracker, sample_rate=SAMPLE_RATE, name=None, style=None, changes=None, out=None):
    """The report for one recorded set. `tracker` maps the signal to (beats, downbeats);
    `changes`: known change times in seconds (a published track list) instead of the search."""
    say = out or (lambda *_: None)
    duration = len(signal) / float(sample_rate)
    beats, downbeats = tracker(signal)
    say(f"  {len(beats)} beats")
    onsets = low_onsets(signal, sample_rate)
    times, band, chroma = frame_features(signal, sample_rate)
    level = band.sum(axis=1)

    def beat_energy(b):
        return per_span(times, level[:, None], np.append(b, duration))[:, 0]

    beats, idx = bar_grid(beats, downbeats, beat_energy, onsets)
    borders = bar_times(beats, idx)
    if len(borders) < 2 * WINDOWS[0]:
        raise ValueError("too few bars to measure: is this a DJ set?")
    bar_band = per_span(times, band, borders)
    bar_chroma = per_span(times, chroma, borders)
    _, centres = band_edges(sample_rate)
    vectors = bar_vectors(bar_band, bar_chroma)
    bar_level = np.log10(np.maximum(bar_band.sum(axis=1), 1e-12))
    bpm = bar_tempo(borders)
    strength = kick_strength(onsets, beats, idx)
    no_kick = beatless(strength)
    if changes is None:
        found = find_changes(vectors, bpm)
        source = "blind"
    else:
        found = sorted({int(np.clip(np.searchsorted(borders, t), 1, len(borders) - 2)) for t in changes
                        if borders[0] < t < borders[-1]})
        source = "track list"
    say(f"  {len(borders) - 1} bars, {len(found)} changes ({source})")
    attack_t, attack_s = kick_attacks(onsets, beats)
    floor = 0.5 * float(np.median(attack_s[attack_s > 0])) if (attack_s > 0).any() else 0.0
    transitions = []
    for k, change in enumerate(found):
        left = found[k - 1] if k else 0
        right = found[k + 1] if k + 1 < len(found) else len(bar_band)
        t = measure_transition(bar_band, centres, change, no_kick, left, right)
        if t is None:
            continue
        start, end = t["start_bar"], t["end_bar"]
        t["time"] = round(float(borders[t["bar"]]), 1)
        t["position"] = round(float(borders[t["bar"]]) / duration, 3)
        t["measured"] = bool(t["contrast"] >= MIN_CONTRAST and t["fit_error"] <= MAX_FIT_ERROR)
        offset = phrase_offset(vectors, bar_level, left, start)
        low_bar = start + t["low"]["swap"] if t.get("low") else t["bar"]
        t["swap_on_phrase"], t["swap_near_phrase"] = on_phrase(low_bar, offset)
        t["start_on_phrase"], t["start_near_phrase"] = on_phrase(start, offset)
        t["end_on_phrase"], t["end_near_phrase"] = on_phrase(end + 1, offset)
        before, after = tempo_at(beats, idx, start), tempo_at(beats, idx, end + 1, after=True)
        t["bpm_before"] = round(before, 2) if before else None
        t["bpm_after"] = round(after, 2) if after else None
        t["tempo_step_pct"] = round(abs(after - before) / before * 100, 2) if before and after else None
        pa = model_phase(beats, downbeats, idx, max(left, start - 16), start)
        pb = model_phase(beats, downbeats, idx, end + 1, min(right, end + 17))
        t["downbeat_kept"] = (pa == pb) if pa is not None and pb is not None else None
        ka, _ = chroma_key(bar_chroma[max(left, start - 32):start].sum(axis=0)) if start > left else (None, 0)
        kb, _ = chroma_key(bar_chroma[end + 1:min(right, end + 33)].sum(axis=0)) if end + 1 < right else (None, 0)
        t["key_relation"] = key_relation(ka, kb)
        t["loudness_rank"] = round(float((bar_level < bar_level[max(0, start - 8):start].mean()).mean()), 2) \
            if start > 0 else None
        if end - start >= 2 and end + 1 < len(idx) and start - 8 >= 0 and end + 9 < len(idx):
            b0, b1 = idx[start], idx[end + 1]
            ob, ib = slice(idx[start - 8], b0), slice(b1, idx[end + 9])
            over = grid_spread_ms(attack_t[b0:b1], attack_s[b0:b1], floor)
            alone = [grid_spread_ms(attack_t[s], attack_s[s], floor) for s in (ob, ib)]
            alone = [v for v in alone if v is not None]
            if over is not None and alone:
                t["kick_spread_ms"] = round(over, 2)
                t["kick_spread_alone_ms"] = round(float(np.mean(alone)), 2)
                t["flam_ms"] = flam_ms(onsets, beats[b0:b1], beats[ob], beats[ib])
        transitions.append(t)
    ends = [borders[min(t["end_bar"] + 1, len(borders) - 1)] for t in transitions]
    for t, a, b in zip(transitions[1:], ends, ends[1:]):
        t["play_minutes"] = round(float(b - a) / 60.0, 2)
    report = {"version": STATS_VERSION, "name": name, "style": style, "duration": round(duration, 1),
              "changes_from": source, "bars": int(len(borders) - 1), "changes": len(found),
              "bpm": [round(float(v), 1) for v in np.percentile(bpm, [5, 50, 95])],
              "beatless_share": round(float(no_kick.mean()), 3), "transitions": transitions}
    report["summary"] = summary([report])
    return report


# ── summaries ───────────────────────────────────────────────────────────
def _share(items, test):
    known = [x for x in items if test(x) is not None]
    return (round(sum(1 for x in known if test(x)) / len(known), 2), len(known)) if known else (None, 0)


def _quartiles(values):
    values = [v for v in values if v is not None]
    return [round(float(v), 2) for v in np.percentile(values, [25, 50, 75])] if values else None


def length_bucket(bars):
    return next(label for top, label in LENGTH_BUCKETS if bars <= top)


def summary(reports):
    """The numbers of one or more sets of one style, over the transitions marked measured."""
    all_t = [t for r in reports for t in r["transitions"]]
    ts = [t for t in all_t if t.get("measured")]
    hours = sum(r["duration"] for r in reports) / 3600.0
    out = {"sets": len(reports), "hours": round(hours, 2), "changes": sum(r["changes"] for r in reports),
           "transitions": len(all_t), "measured": len(ts),
           "tracks_per_hour": round(sum(r["changes"] for r in reports) / hours, 1) if hours else None}
    if not ts:
        return out
    n = len(ts)
    out["technique"] = {k: round(sum(1 for t in ts if t["technique"] == k) / n, 2) for k in TECHNIQUES}
    out["mix_bars"] = _quartiles([t["bars"] for t in ts])
    out["length"] = {label: round(sum(1 for t in ts if length_bucket(t["bars"]) == label) / n, 2)
                     for _, label in LENGTH_BUCKETS}
    out["play_minutes"] = _quartiles([t.get("play_minutes") for t in ts])
    out["breakdown"] = round(sum(1 for t in ts if t["breakdown_in_mix"] or t["after_breakdown"]) / n, 2)
    for key in ("swap_on_phrase", "swap_near_phrase", "start_on_phrase", "start_near_phrase", "end_near_phrase",
                "downbeat_kept"):
        out[key], out[key + "_n"] = _share(ts, lambda t, key=key: t.get(key))
    steps = [t["tempo_step_pct"] for t in ts if t.get("tempo_step_pct") is not None]
    if steps:
        out["tempo_step_median_pct"] = round(float(np.median(steps)), 2)
        out["tempo_gap_over_3pct"] = round(sum(1 for s in steps if s > 3) / len(steps), 2)
    keys = [t["key_relation"] for t in ts if t.get("key_relation")]
    if keys:
        out["key"] = {k: round(keys.count(k) / len(keys), 2) for k in ("same", "adjacent", "relative", "clash")}
    blends = [t for t in ts if t["bars"] > CUT_BARS]
    if blends:
        # the order of the hand-over, over the mixes that overlap: how many bars into the mix the incoming's
        # highs, mids and lows arrive and the outgoing's leave, and how long two basslines sound together
        bands = {}
        for name in ("low", "mid", "high"):
            rows = [t[name] for t in blends if t.get(name)]
            bands[name] = {"in_here": _quartiles([r["in_here"] for r in rows]),
                           "out_gone": _quartiles([r["out_gone"] for r in rows]),
                           "handover_bars": _quartiles([r["bars"] for r in rows]),
                           "both_bars": _quartiles([r["both_bars"] for r in rows])}
        out["bands"] = bands
        lows_last = [t for t in blends if t.get("low") and t.get("high") and t["low"]["in_here"] is not None
                     and t["high"]["in_here"] is not None]
        if lows_last:
            out["lows_in_last"] = round(sum(1 for t in lows_last if t["low"]["in_here"] > t["high"]["in_here"])
                                        / len(lows_last), 2)
    tight = [t for t in ts if t.get("kick_spread_ms") is not None]
    if tight:
        over = float(np.sqrt(np.mean([t["kick_spread_ms"] ** 2 for t in tight])))
        alone = float(np.sqrt(np.mean([t["kick_spread_alone_ms"] ** 2 for t in tight])))
        out["kick_spread_ms"], out["kick_spread_alone_ms"] = round(over, 1), round(alone, 1)
        out["kick_spread_added_ms"] = round(math.sqrt(max(0.0, over ** 2 - alone ** 2)), 1)
        out["flams"], out["overlaps"] = sum(1 for t in tight if t.get("flam_ms") is not None), len(tight)
    # by place in the set and by context: what is used when
    for label, pick in (("first_third", lambda t: t["position"] < 1 / 3),
                        ("middle_third", lambda t: 1 / 3 <= t["position"] < 2 / 3),
                        ("last_third", lambda t: t["position"] >= 2 / 3),
                        ("at_breakdown", lambda t: t["breakdown_in_mix"] or t["after_breakdown"]),
                        ("in_groove", lambda t: not (t["breakdown_in_mix"] or t["after_breakdown"]))):
        part = [t for t in ts if pick(t)]
        if part:
            out[label] = {"n": len(part), "mix_bars_median": float(np.median([t["bars"] for t in part])),
                          **{k: round(sum(1 for t in part if t["technique"] == k) / len(part), 2)
                             for k in TECHNIQUES}}
    return out
