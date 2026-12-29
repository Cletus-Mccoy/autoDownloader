"""Learning from real DJ mixes: which of your tracks a mix plays, and how the DJ
got from one into the next.

Two steps, both plain numpy on a magnitude spectrogram (no models, no new
dependencies):

1. **Find your tracks in the mix** by landmark fingerprinting. Every library
   track is reduced once to hashes of three nearby spectral peaks: the octave
   band of the first peak, the frequency ratios of the other two to it, and
   where the middle peak sits in time between the outer two. Ratios survive what
   DJs do to a record: speeding it up a few percent with the pitch moving along
   (frequencies all scale by the same factor) or with key lock (time scales,
   frequencies stay). The index lives in data/dj/sets/, never in library.db.
   Scanning a mix looks up its hashes, and for each track finds the straight
   line track_time = speed * mix_time + offset that most hashes agree on (a
   Hough vote over speeds of +-8%, then a least-squares fit on the agreeing
   hashes). One line per track: its slope is the tempo change the DJ used, and
   the agreeing hashes say where in the mix the track plays.

2. **Look at each transition.** Both source tracks are mapped onto the mix
   through their lines (time, and frequency when the pitch moved), and per beat
   and per band (low < 200 Hz, mid, high > 2 kHz) the mix is fitted as
   gain_a * a + gain_b * b. That gives when each track is audible, so the
   overlap in seconds and bars, the cue points in both tracks, and a rough
   technique: "cut" (under a bar), "bass_swap" (the lows hand over within a bar
   while the rest overlaps longer), "short_blend" or "long_blend" (16+ bars).

The method follows the published research on mix-to-track alignment (Kim et
al., ISMIR 2020, paper CC BY 4.0; Sonnleitner et al., ISMIR 2016) as ideas
only; no code was copied. The line fit replaces their DTW: it is cheaper and
exact when the DJ keeps the tempo of a track constant, which is the usual case.

What comes out is a JSON report per mix and evidence for dj/learning.py:
positive pair evidence (weighted far below what the user says himself), a mild
technique preference, and overlap lengths per playlist and bpm band.
"""

import math
import os
import re
import json
import time
from dataclasses import asdict, dataclass

import numpy as np

from .analysis import camelot_compatible

SETS_VERSION = 1


@dataclass(frozen=True)
class Params:
    """Front-end settings. The index remembers them; a scan with other settings is refused."""
    sample_rate: int = 11025
    n_fft: int = 1024
    hop: int = 512
    fmin: float = 150.0             # below this, kicks and bass repeat too much to tell tracks apart
    fmax: float = 3500.0
    peaks_per_second: float = 8.0
    peak_time: int = 3              # a peak is the loudest point within +-3 frames ...
    peak_freq: int = 6              # ... and +-6 bins
    fan_out: int = 4                # partners per anchor peak: the next 4 peaks at least one frame later
    min_span: int = 5               # frames from first to third peak, so the time ratio means something
    max_span: float = 2.0           # seconds

    @property
    def fps(self):
        return self.sample_rate / self.hop


# Hash layout: octave band (3 bits), two frequency ratios in semitones (7 bits each), time ratio.
_RATIO_STEPS = 12               # per octave: a peak moving by a fraction of a bin keeps its semitone
_U_LEVELS = 6                   # where the middle peak sits between the outer two, in sixths

MAX_PER_HASH = 400              # hashes this common say nothing; skipped at lookup
MAX_SPEED_DEV = 0.08            # DJs rarely push a track more than 8% (most stay within 5%)
SPEED_STEP = 0.0025
OFFSET_BIN = 0.5                # seconds
MAX_GAP = 45.0                  # seconds without agreeing hashes that split one track into two plays
MIN_INLIERS = 12
MIN_SECONDS = 6.0
MIN_CONFIDENCE = 0.3
RUNNER_UP_EXCLUDE = 2.0         # seconds: lines this close to the found one are the found one
TRIM_BIN = 1.0                  # seconds per density bin when trimming the ends of a play
TRIM_SHARE = 0.08               # ends thinner than this share of the play's typical density are chance
                                # (in a blend both tracks share the peaks, so real ends thin out too)

BANDS = {"low": (20.0, 200.0), "mid": (200.0, 2000.0), "high": (2000.0, 1e9)}
PRESENT = 0.06                  # a track is audible when a band's gain is above ~ -24 dB of its own level
LOW_ON = 0.3                    # the low band counts as playing from ~ -10 dB: kicks and basslines of
                                # beat-matched tracks look alike, so a faint low is no proof
BAND_SHARE = 0.05               # bands holding less of a track's energy than this are too thin to judge
LONG_BLEND_BARS = 16
LEARNER_TECHNIQUE = {"cut": "cut", "bass_swap": "bass_swap", "short_blend": "blend", "long_blend": "blend"}

# Evidence weights. The user's own "good"/"bad" weighs learning.W_SAID (3); a mix by
# someone else is their taste, not his, so one appearance counts for a sixth of that.
W_MIX_PAIR = 0.5
W_MIX_TECHNIQUE = 0.3
MIX_TECHNIQUE_VALUE = 0.5
MIN_EVIDENCE_CONFIDENCE = 0.4


def frame_seconds(frames, params):
    """Centre time of STFT frames, the same convention for tracks and mixes."""
    return (np.asarray(frames, dtype=np.float64) * params.hop + params.n_fft / 2) / params.sample_rate


def load_audio(path, sample_rate):
    """Mono float32 at `sample_rate`. Needs essentia (in the image); tests pass arrays instead."""
    import essentia.standard as es

    return es.MonoLoader(filename=path, sampleRate=sample_rate)()


# ── spectrogram and peaks ───────────────────────────────────────────────
def spectrogram(signal, params):
    """(frames, bins) magnitude with a Hann window; frame i starts at sample i * hop."""
    x = np.asarray(signal, dtype=np.float32)
    n = params.n_fft
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::params.hop]
    window = np.hanning(n).astype(np.float32)
    out = np.empty((len(frames), n // 2 + 1), dtype=np.float32)
    for start in range(0, len(frames), 2048):
        chunk = frames[start:start + 2048] * window
        out[start:start + len(chunk)] = np.abs(np.fft.rfft(chunk, axis=1))
    return out


def _max_filter(a, size, axis):
    pad = [(0, 0)] * a.ndim
    pad[axis] = (size, size)
    padded = np.pad(a, pad, constant_values=-np.inf)
    return np.lib.stride_tricks.sliding_window_view(padded, 2 * size + 1, axis=axis).max(axis=-1)


def find_peaks(spec, params, chunk_frames=8192):
    """Spectral peaks as (frame, bin) sorted by frame: local maxima in a
    time-frequency neighbourhood, the strongest few per second. The bin is refined
    with a parabola through the log magnitudes, so frequency ratios stay accurate
    to a fraction of a bin."""
    lo = max(2, int(params.fmin * params.n_fft / params.sample_rate))
    hi = min(spec.shape[1] - 1, int(params.fmax * params.n_fft / params.sample_rate) + 1)
    if hi - lo < 3 or len(spec) == 0:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float64)
    per_second = max(1, int(round(params.peaks_per_second)))
    second = max(1, int(round(params.fps)))
    m = params.peak_time
    all_frames, all_bins = [], []
    for c0 in range(0, len(spec), chunk_frames):
        a0, a1 = max(0, c0 - m), min(len(spec), c0 + chunk_frames + m)
        # one extra bin each side: the parabola needs neighbours, and they are never peaks themselves
        logm = np.log(spec[a0:a1, lo - 1:hi + 1].astype(np.float64) + 1e-9)
        local = _max_filter(_max_filter(logm, m, 0), params.peak_freq, 1)
        floor = max(np.log(1e-3), float(np.percentile(logm, 99)) - 7.0)     # 60 dB under the loud part
        mask = (logm == local) & (logm > floor)
        mask[:, 0] = mask[:, -1] = False
        mask[:c0 - a0] = False                                               # margins belong to neighbours
        mask[c0 - a0 + chunk_frames:] = False
        rows, cols = np.nonzero(mask)
        if not len(rows):
            continue
        strength = logm[rows, cols]
        frames = rows + a0
        sec = frames // second
        order = np.lexsort((-strength, sec))              # by second, strongest first
        ranked = sec[order]
        rank = np.arange(len(order)) - np.searchsorted(ranked, ranked, side="left")
        keep = order[rank < per_second]
        rows, cols = rows[keep], cols[keep]
        left, mid, right = logm[rows, cols - 1], logm[rows, cols], logm[rows, cols + 1]
        denom = left - 2 * mid + right
        safe = np.where(np.abs(denom) > 1e-12, denom, -1.0)
        delta = np.where(np.abs(denom) > 1e-12, 0.5 * (left - right) / safe, 0.0)
        all_frames.append(rows + a0)
        all_bins.append(lo - 1 + cols + np.clip(delta, -0.5, 0.5))
    if not all_frames:
        return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float64)
    frames = np.concatenate(all_frames).astype(np.int64)
    bins = np.concatenate(all_bins).astype(np.float64)
    order = np.lexsort((bins, frames))
    return frames[order], bins[order]


def triplet_hashes(frames, bins, params):
    """(hash, anchor frame, anchor bin) for triplets of peaks. A speed change of a
    few percent keeps most hashes, because nothing absolute is hashed except the
    octave band of the anchor."""
    frames = np.asarray(frames, dtype=np.int64)
    bins = np.asarray(bins, dtype=np.float64)
    n = len(frames)
    empty = (np.zeros(0, dtype=np.uint32), np.zeros(0, dtype=np.int32), np.zeros(0, dtype=np.float32))
    if n < 3:
        return empty
    max_span = int(round(params.max_span * params.fps))
    k_lo = max(1.0, params.fmin * params.n_fft / params.sample_rate)
    start = np.searchsorted(frames, frames + 1, side="left")     # first peak at least one frame later
    out_h, out_t, out_k = [], [], []
    for a in range(params.fan_out):
        for b in range(a + 1, params.fan_out):
            i3 = start + b
            ok = i3 < n
            i1 = np.nonzero(ok)[0]
            i2, i3 = start[ok] + a, i3[ok]
            t1, t2, t3 = frames[i1], frames[i2], frames[i3]
            span = t3 - t1
            good = (span >= params.min_span) & (span <= max_span)
            i1, i2, i3, t1, t2, span = i1[good], i2[good], i3[good], t1[good], t2[good], span[good]
            if not len(i1):
                continue
            k1, k2, k3 = bins[i1], bins[i2], bins[i3]
            r2 = np.clip(np.round(np.log2(k2 / k1) * _RATIO_STEPS), -63, 63).astype(np.int64) + 64
            r3 = np.clip(np.round(np.log2(k3 / k1) * _RATIO_STEPS), -63, 63).astype(np.int64) + 64
            u = np.minimum(_U_LEVELS - 1, ((t2 - t1) * _U_LEVELS) // span).astype(np.int64)
            octave = np.clip(np.floor(np.log2(k1 / k_lo)), 0, 7).astype(np.int64)
            h = ((octave * 128 + r2) * 128 + r3) * _U_LEVELS + u
            out_h.append(h.astype(np.uint32))
            out_t.append(t1.astype(np.int32))
            out_k.append(k1.astype(np.float32))
    if not out_h:
        return empty
    h, t, k = np.concatenate(out_h), np.concatenate(out_t), np.concatenate(out_k)
    order = np.argsort(t, kind="stable")
    return h[order], t[order], k[order]


def fingerprint(signal, params, spec=None):
    spec = spectrogram(signal, params) if spec is None else spec
    return triplet_hashes(*find_peaks(spec, params), params)


# ── the index ───────────────────────────────────────────────────────────
class FingerprintIndex:
    """Hashes of every library track, sorted for lookup. Two files in data/dj/sets/:
    fingerprints.npz (the arrays) and fingerprints.json (settings and per-track
    size/mtime, so only changed files are fingerprinted again)."""

    ARRAYS = "fingerprints.npz"
    META = "fingerprints.json"

    def __init__(self, params=None):
        self.params = params or Params()
        self.tracks = {}
        self._pending = []
        self._hash = np.zeros(0, dtype=np.uint32)
        self._track = np.zeros(0, dtype=np.int32)
        self._time = np.zeros(0, dtype=np.int32)
        self._bin = np.zeros(0, dtype=np.float32)

    def __len__(self):
        return len(self._hash) + sum(len(p[1]) for p in self._pending)

    def needs(self, track):
        info = self.tracks.get(int(track["id"]))
        return not (info and info.get("size") == track.get("size") and info.get("mtime") == track.get("mtime")
                    and info.get("version", 0) >= SETS_VERSION)

    def add(self, track_id, signal, info=None):
        track_id = int(track_id)
        if track_id in self.tracks:
            self.remove([track_id])
        h, t, k = fingerprint(signal, self.params)
        self._pending.append((track_id, h, t, k))
        self.tracks[track_id] = {**(info or {}), "version": SETS_VERSION, "entries": int(len(h)),
                                 "duration": round(len(signal) / float(self.params.sample_rate), 3)}
        return len(h)

    def remove(self, track_ids):
        ids = {int(t) for t in track_ids} & set(self.tracks)
        if not ids:
            return 0
        self._pending = [p for p in self._pending if p[0] not in ids]
        if len(self._hash):
            keep = ~np.isin(self._track, np.array(sorted(ids), dtype=np.int32))
            self._hash, self._track = self._hash[keep], self._track[keep]
            self._time, self._bin = self._time[keep], self._bin[keep]
        for track_id in ids:
            del self.tracks[track_id]
        return len(ids)

    def prune(self, existing_ids):
        """Drop tracks that left the library."""
        existing = {int(i) for i in existing_ids}
        return self.remove([t for t in self.tracks if t not in existing])

    def _merge(self):
        if not self._pending:
            return
        parts_h = [self._hash] + [p[1] for p in self._pending]
        parts_track = [self._track] + [np.full(len(p[1]), p[0], dtype=np.int32) for p in self._pending]
        parts_t = [self._time] + [p[2] for p in self._pending]
        parts_k = [self._bin] + [p[3] for p in self._pending]
        h = np.concatenate(parts_h)
        order = np.argsort(h, kind="stable")
        self._hash = h[order]
        self._track = np.concatenate(parts_track)[order]
        self._time = np.concatenate(parts_t).astype(np.int32)[order]
        self._bin = np.concatenate(parts_k).astype(np.float32)[order]
        self._pending = []

    def lookup(self, hashes, max_per_hash=MAX_PER_HASH):
        """Every stored entry with one of these hashes: (query index, track, track frame, track bin)."""
        self._merge()
        q = np.asarray(hashes, dtype=np.uint32)
        lo = np.searchsorted(self._hash, q, side="left")
        hi = np.searchsorted(self._hash, q, side="right")
        n = hi - lo
        n[n > max_per_hash] = 0
        total = int(n.sum())
        qi = np.repeat(np.arange(len(q)), n)
        idx = np.repeat(lo - (np.cumsum(n) - n), n) + np.arange(total)
        return qi, self._track[idx], self._time[idx], self._bin[idx]

    def save(self, directory):
        self._merge()
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, self.ARRAYS)
        with open(path + ".part", "wb") as f:
            np.savez(f, hash=self._hash, track=self._track, time=self._time, bin=self._bin)
        os.replace(path + ".part", path)
        meta = {"version": SETS_VERSION, "params": asdict(self.params),
                "tracks": {str(k): v for k, v in sorted(self.tracks.items())}}
        meta_path = os.path.join(directory, self.META)
        with open(meta_path + ".part", "w") as f:
            json.dump(meta, f)
        os.replace(meta_path + ".part", meta_path)

    @classmethod
    def load(cls, directory, params=None):
        """The saved index, or an empty one. Refuses an index built with other settings."""
        meta_path = os.path.join(directory, cls.META)
        if not os.path.exists(meta_path):
            return cls(params)
        with open(meta_path) as f:
            meta = json.load(f)
        saved = Params(**meta["params"])
        if params is not None and params != saved:
            raise ValueError("the index was built with other settings; rebuild it")
        index = cls(saved)
        index.tracks = {int(k): v for k, v in meta.get("tracks", {}).items()}
        with np.load(os.path.join(directory, cls.ARRAYS)) as arrays:
            index._hash, index._track = arrays["hash"], arrays["track"]
            index._time, index._bin = arrays["time"], arrays["bin"]
        return index

    def stats(self):
        return {"tracks": len(self.tracks), "entries": len(self), "version": SETS_VERSION}


# ── finding tracks in a mix ─────────────────────────────────────────────
def _hough(tm, tt, speeds):
    """Best (speed, offset, votes, accumulator) for track_time = speed * mix_time + offset.
    The accumulator (speed x offset bin, neighbouring bins summed) and its first
    offset are returned too, so the runner-up line can be measured."""
    b = tt[None, :] - speeds[:, None] * tm[None, :]
    lo = math.floor(float(b.min()) / OFFSET_BIN)
    cells = (np.floor(b / OFFSET_BIN) - lo).astype(np.int64)
    n_bins = int(cells.max()) + 2
    flat = (np.arange(len(speeds), dtype=np.int64)[:, None] * n_bins + cells).ravel()
    counts = np.bincount(flat, minlength=len(speeds) * n_bins).reshape(len(speeds), n_bins)
    pair = counts[:, :-1] + counts[:, 1:]              # neighbouring bins: a peak on a bin edge is not split
    si, bi = np.unravel_index(int(np.argmax(pair)), pair.shape)
    return float(speeds[si]), (lo + bi + 1) * OFFSET_BIN, int(pair[si, bi]), (pair, lo)


def _runner_up(accumulator, speeds, speed, offset, mid):
    """Votes of the best line that is not the found one: lines within RUNNER_UP_EXCLUDE
    seconds of it in the middle of the play are the same line at another speed."""
    pair, lo = accumulator
    centres = (lo + np.arange(pair.shape[1]) + 1) * OFFSET_BIN
    same = offset + (speed - speeds) * mid                     # the found line's offset at each speed
    near = np.abs(centres[None, :] - same[:, None]) <= RUNNER_UP_EXCLUDE
    rest = np.where(near, 0, pair)
    return int(rest.max()) if rest.size else 0


def _trim(times, seconds=TRIM_BIN):
    """Drop thin ends of a run of agreeing hashes: chance matches on the same line
    trail a real play, but at a small fraction of its density."""
    if len(times) < 4:
        return times
    edges = np.arange(times[0], times[-1] + seconds, seconds)
    counts = np.histogram(times, bins=np.append(edges, edges[-1] + seconds))[0].astype(float)
    if len(counts) < 3:           # a run under two bins has no ends to trim (and "same" would widen it)
        return times
    smooth = np.convolve(counts, np.ones(3) / 3, mode="same")
    level = TRIM_SHARE * float(np.median(smooth[smooth > 0]))
    dense = np.nonzero(smooth >= level)[0]
    if not len(dense):
        return times
    first, last = edges[dense[0]], edges[dense[-1]] + seconds
    return times[(times >= first) & (times <= last)]


def _fit_line(tm, tt, speed, offset, tolerances):
    """Least-squares refit on the hashes near the line, tightening the tolerance each round."""
    for tol in tolerances:
        inl = np.abs(tt - (speed * tm + offset)) <= tol
        if inl.sum() < 3 or np.ptp(tm[inl]) < 1.0:
            continue
        s, b = np.polyfit(tm[inl], tt[inl], 1)
        if abs(s - 1.0) <= MAX_SPEED_DEV + SPEED_STEP:
            speed, offset = float(s), float(b)
    inl = np.abs(tt - (speed * tm + offset)) <= tolerances[-1]
    return speed, offset, inl


def find_segments(index, hashes, frames, bins, min_inliers=MIN_INLIERS,
                  min_seconds=MIN_SECONDS, min_confidence=MIN_CONFIDENCE):
    """Library tracks heard in a mix, sorted by where they start.

    Each: track_id, start/end (mix seconds of the first/last agreeing hash),
    speed (track seconds per mix second: 1.03 = played 3% faster), offset,
    pitch (frequency ratio: equals speed without key lock, 1.0 with it),
    inliers, votes (hashes on the found line, 1 s wide), noise (votes of the best
    other line) and a confidence from their contrast: 2:1 gives 0.33, 4:1 0.6, 10:1 0.82.
    """
    params = index.params
    qi, track, tt_f, kt = index.lookup(hashes)
    if not len(qi):
        return []
    tm = frame_seconds(np.asarray(frames)[qi], params)
    tt = frame_seconds(tt_f, params)
    km = np.asarray(bins, dtype=np.float64)[qi]
    kt = kt.astype(np.float64)
    speeds = 1.0 + np.arange(-MAX_SPEED_DEV, MAX_SPEED_DEV + 1e-9, SPEED_STEP)
    tol = 3.0 / params.fps
    order = np.argsort(track, kind="stable")
    ids, starts, counts = np.unique(track[order], return_index=True, return_counts=True)
    found = []
    for track_id, s0, count in zip(ids, starts, counts):
        if count < min_inliers:
            continue
        sel = order[s0:s0 + count]
        x, y = tm[sel], tt[sel]
        speed, offset, votes, accumulator = _hough(x, y, speeds)
        speed, offset, inl = _fit_line(x, y, speed, offset, (OFFSET_BIN, 2 * tol, tol))
        if inl.sum() < min_inliers:
            continue
        # one play per track: the longest run of agreeing hashes without a long gap, thin ends cut off
        times = np.sort(x[inl])
        cuts = np.nonzero(np.diff(times) > MAX_GAP)[0]
        run = _trim(max(np.split(times, cuts + 1), key=len))
        window = (x >= run[0] - tol) & (x <= run[-1] + tol)
        speed, offset, inl_w = _fit_line(x[window], y[window], speed, offset, (2 * tol, tol))
        n_in = int(inl_w.sum())
        if n_in < min_inliers:
            continue
        start, end = float(x[window][inl_w].min()), float(x[window][inl_w].max())
        if end - start < min_seconds:
            continue
        # Chance matches are not random in time (music sits on a beat grid), so the
        # noise level is measured, not assumed: the votes of the best other line.
        runner = _runner_up(accumulator, speeds, speed, offset, (start + end) / 2)
        ratio = votes / max(runner, 1)
        confidence = max(0.0, (ratio - 1) / (ratio + 1))
        if confidence < min_confidence:
            continue
        noise = runner
        ratio = km[sel][window][inl_w] / np.maximum(kt[sel][window][inl_w], 1e-6)
        pitch = float(np.median(ratio)) if len(ratio) else 1.0
        found.append({"track_id": int(track_id), "start": round(start, 3), "end": round(end, 3),
                      "speed": round(speed, 5), "offset": round(offset, 4), "pitch": round(pitch, 4),
                      "inliers": n_in, "votes": votes, "noise": noise, "confidence": round(confidence, 3),
                      "track_from": round(speed * start + offset, 3), "track_to": round(speed * end + offset, 3)})
    # The same recording twice in the library (or a radio edit next to the extended
    # mix) matches the same stretch of the mix: keep the stronger, name the other.
    found.sort(key=lambda s: -s["inliers"])
    kept = []
    for seg in found:
        length = seg["end"] - seg["start"]
        twin = next((k for k in kept if min(k["end"], seg["end"]) - max(k["start"], seg["start"]) > 0.6 * length),
                    None)
        if twin is None:
            kept.append({**seg, "also_matches": []})
        else:
            twin["also_matches"].append(seg["track_id"])
    kept.sort(key=lambda s: s["start"])
    return kept


# ── one transition ──────────────────────────────────────────────────────
def _warp(spec, seg, mix_frames, params):
    """The source spectrogram as heard at these mix frames: time through the fitted
    line, frequency through the pitch ratio. Zero where the track has no audio."""
    tt = seg["speed"] * frame_seconds(mix_frames, params) + seg["offset"]
    f = (tt * params.sample_rate - params.n_fft / 2) / params.hop
    i0 = np.floor(f).astype(np.int64)
    w = (f - i0)[:, None]
    valid = (i0 >= 0) & (i0 + 1 < len(spec))
    out = np.zeros((len(mix_frames), spec.shape[1]), dtype=np.float32)
    iv = i0[valid]
    out[valid] = spec[iv] * (1 - w[valid]) + spec[iv + 1] * w[valid]
    pitch = seg.get("pitch") or 1.0
    if abs(pitch - 1.0) > 0.002:
        src = np.arange(spec.shape[1]) / pitch            # mix bin k holds source bin k / pitch
        k0 = np.floor(src).astype(np.int64)
        wk = src - k0
        ok = k0 + 1 < spec.shape[1]
        warped = np.zeros_like(out)
        warped[:, ok] = out[:, k0[ok]] * (1 - wk[ok]) + out[:, k0[ok] + 1] * wk[ok]
        out = warped
    return out


def two_gains(y, a, b):
    """Non-negative least squares for y ~ ga * a + gb * b (flattened magnitudes)."""
    aa, bb, ab = float(a @ a), float(b @ b), float(a @ b)
    ya, yb = float(y @ a), float(y @ b)
    det = aa * bb - ab * ab
    if aa > 0 and bb > 0 and det > 1e-9 * aa * bb:
        ga, gb = (ya * bb - yb * ab) / det, (yb * aa - ya * ab) / det
        if ga >= 0 and gb >= 0:
            return ga, gb
    ga = max(0.0, ya / aa) if aa > 0 else 0.0
    gb = max(0.0, yb / bb) if bb > 0 else 0.0
    # the better of the two single-track fits (residual minus |y|^2)
    return (ga, 0.0) if -ga * ya <= -gb * yb else (0.0, gb)


def _bar_seconds(analysis):
    analysis = analysis or {}
    if analysis.get("bar_seconds"):
        return float(analysis["bar_seconds"])
    if analysis.get("bpm"):
        return 240.0 / float(analysis["bpm"])
    return None


def camelot_shift(code, semitones):
    """Camelot code after transposing: one semitone up is 7 steps round the wheel."""
    if not code or not semitones:
        return code
    number, letter = int(code[:-1]), code[-1]
    return f"{(number - 1 + 7 * int(semitones)) % 12 + 1}{letter}"


def _key_shift(semitones):
    """Whole semitones the key moved. Up to 0.7 counts as none: +3% without key lock
    is half a semitone, which ears and key detectors still hear as the same key."""
    return int(round(semitones)) if abs(semitones) >= 0.7 else 0


def _on_phrase(analysis, t, tol):
    phrases = (analysis or {}).get("phrases") or []
    if t is None or not phrases:
        return None
    return bool(min(abs(p - t) for p in phrases) <= tol)


def _nearest_phrase_bars(bars):
    if bars is None or bars < 1:
        return 0
    return min((1, 2, 4, 8, 16, 32, 64), key=lambda b: abs(math.log2(b) - math.log2(bars)))


def analyse_transition(mix_spec, a, b, spec_a=None, spec_b=None, analysis_a=None, analysis_b=None,
                       params=None):
    """How the DJ went from segment a into segment b. Without the source spectrograms
    only the fingerprint bounds are used and the technique stays unknown."""
    params = params or Params()
    analysis_a, analysis_b = analysis_a or {}, analysis_b or {}
    bar_track = _bar_seconds(analysis_a)
    bar = bar_track / a["speed"] if bar_track else 2.0        # one bar of the outgoing track in the mix
    result = {"from": a["track_id"], "to": b["track_id"], "bars_estimated": bar_track is None,
              "bar_seconds_in_mix": round(bar, 3)}
    in_at, out_at = b["start"], a["end"]        # fingerprint bounds, used when nothing better is known
    technique, low, measured = "unknown", None, None
    if spec_a is not None and spec_b is not None and len(mix_spec):
        measured = _measure(mix_spec, a, b, spec_a, spec_b, analysis_a, bar, params)
    if measured:
        in_at, out_at, low = measured["in_at"], measured["out_at"], measured["low"]
        technique = _technique(out_at - in_at, in_at, out_at, low, bar)
    overlap = out_at - in_at
    mix_out_at = min(in_at, out_at)
    mix_out = a["speed"] * mix_out_at + a["offset"]
    play_from = b["speed"] * in_at + b["offset"]
    beat_a = (bar_track or 2.0) / 4
    beat_b = (_bar_seconds(analysis_b) or 2.0) / 4

    bpm_a, bpm_b = analysis_a.get("bpm"), analysis_b.get("bpm")
    cam_a, cam_b = analysis_a.get("camelot"), analysis_b.get("camelot")
    semis_a = 12 * math.log2(a.get("pitch") or 1.0)
    semis_b = 12 * math.log2(b.get("pitch") or 1.0)
    shift_a, shift_b = _key_shift(semis_a), _key_shift(semis_b)
    played_a, played_b = camelot_shift(cam_a, shift_a), camelot_shift(cam_b, shift_b)
    result.update({
        "in_at": round(in_at, 3), "out_at": round(out_at, 3),
        "overlap_seconds": round(max(0.0, overlap), 3),
        "overlap_bars": round(max(0.0, overlap) / bar, 2),
        "gap_seconds": round(max(0.0, -overlap), 3),
        "phrase_bars": _nearest_phrase_bars(overlap / bar),
        "low_overlap_bars": round(low["overlap"] / bar, 2) if low and low.get("overlap") is not None else None,
        "technique": technique,
        "learner_technique": LEARNER_TECHNIQUE.get(technique),
        "mix_out": round(mix_out, 3),              # where in the outgoing track the transition starts
        "play_from": round(play_from, 3),          # where in the incoming track it comes in
        "mix_out_on_phrase": _on_phrase(analysis_a, mix_out, beat_a),
        "play_from_on_phrase": _on_phrase(analysis_b, play_from, beat_b),
        "speed_from": a["speed"], "speed_to": b["speed"],
        "bpm_from": bpm_a, "bpm_to": bpm_b,
        "bpm_from_played": round(bpm_a * a["speed"], 2) if bpm_a else None,
        "bpm_to_played": round(bpm_b * b["speed"], 2) if bpm_b else None,
        "tempo_ratio": round(bpm_b * b["speed"] / (bpm_a * a["speed"]), 4) if bpm_a and bpm_b else None,
        "bpm_gap_pct": round(abs(bpm_b - bpm_a) / bpm_a * 100, 2) if bpm_a and bpm_b else None,
        "camelot_from": cam_a, "camelot_to": cam_b,
        "camelot_from_played": played_a, "camelot_to_played": played_b,
        "pitch_semitones_from": round(semis_a, 2), "pitch_semitones_to": round(semis_b, 2),
        "key_shift_from": shift_a, "key_shift_to": shift_b,
        "key_compatible": camelot_compatible(played_a, played_b) if played_a and played_b else None,
        "key_compatible_original": camelot_compatible(cam_a, cam_b) if cam_a and cam_b else None,
        "confidence": round(min(a["confidence"], b["confidence"]) * (1.0 if technique != "unknown" else 0.5), 3),
    })
    return result


def _technique(overlap, in_at, out_at, low, bar):
    if overlap < bar:
        return "cut"
    if low and low.get("overlap") is not None and low["overlap"] <= bar and overlap >= 2 * bar \
            and (low["b_start"] >= in_at + bar or low["a_end"] <= out_at - bar) \
            and low["rise"] <= bar and low["fall"] <= bar:
        return "bass_swap"
    return "short_blend" if overlap < LONG_BLEND_BARS * bar else "long_blend"


def _measure(mix_spec, a, b, spec_a, spec_b, analysis_a, bar, params):
    """Per-beat, per-band gains of both tracks in the mix around the hand-over."""
    total = len(mix_spec) * params.hop / params.sample_rate
    lo_edge, hi_edge = min(a["end"], b["start"]), max(a["end"], b["start"])
    pad = 32 * bar
    r0 = max(a["start"], lo_edge - pad, 0.0)
    r1 = min(b["end"], hi_edge + pad, total)
    if r1 - r0 < 2 * bar:
        return None
    # beat blocks on the outgoing track's grid as it lies in the mix, when there is one
    block = bar / 4
    anchor = r0
    downbeats = analysis_a.get("downbeats") or []
    if downbeats:
        mapped = (np.asarray(downbeats, dtype=np.float64) - a["offset"]) / a["speed"]
        anchor = float(mapped[np.argmin(np.abs(mapped - r0))])
    k0 = math.floor((r0 - anchor) / block)
    edges = anchor + block * np.arange(k0, math.ceil((r1 - anchor) / block) + 2)
    edges = edges[(edges >= r0 - block) & (edges <= r1 + block)]
    if len(edges) < 3:
        return None
    centres = frame_seconds(np.arange(len(mix_spec)), params)
    f0 = int(np.searchsorted(centres, edges[0]))
    f1 = int(np.searchsorted(centres, edges[-1]))
    frames = np.arange(f0, f1)
    if len(frames) < 4:
        return None
    y = mix_spec[f0:f1].astype(np.float64)
    wa = _warp(spec_a, a, frames, params).astype(np.float64)
    wb = _warp(spec_b, b, frames, params).astype(np.float64)
    bounds = np.searchsorted(centres[f0:f1], edges)        # block j = rows bounds[j]..bounds[j+1]
    freqs = np.arange(mix_spec.shape[1]) * params.sample_rate / params.n_fft
    n_blocks = len(edges) - 1
    gains = {}
    for name, (flo, fhi) in BANDS.items():
        cols = (freqs >= flo) & (freqs < fhi)
        if not cols.any():
            continue
        ga, gb = np.zeros(n_blocks), np.zeros(n_blocks)
        alive_a, alive_b = np.zeros(n_blocks, bool), np.zeros(n_blocks, bool)
        for j in range(n_blocks):
            s, e = bounds[j], bounds[j + 1]
            if e <= s:
                continue
            # the beat's average spectrum: a few ms of misalignment between the fitted
            # line and the real audio would otherwise leak one track into the other
            yy, aa, bb = y[s:e, cols].mean(axis=0), wa[s:e, cols].mean(axis=0), wb[s:e, cols].mean(axis=0)
            alive_a[j], alive_b[j] = aa.any(), bb.any()
            ga[j], gb[j] = two_gains(yy, aa, bb)
        energy_a = float((wa[:, cols] ** 2).sum())
        energy_b = float((wb[:, cols] ** 2).sum())
        gains[name] = {"a": ga, "b": gb, "alive_a": alive_a, "alive_b": alive_b,
                       "energy_a": energy_a, "energy_b": energy_b}
    total_a = sum(g["energy_a"] for g in gains.values()) or 1.0
    total_b = sum(g["energy_b"] for g in gains.values()) or 1.0

    def normalised(g, side):
        values, alive = g[side], g["alive_" + side]
        if not alive.any():
            return np.zeros_like(values)
        ref = float(np.percentile(values[alive], 90))
        return values / ref if ref > 0 else np.zeros_like(values)

    present_a, present_b = np.zeros(n_blocks, bool), np.zeros(n_blocks, bool)
    norm = {}
    for name, g in gains.items():
        norm[name] = (normalised(g, "a"), normalised(g, "b"))
        if g["energy_a"] / total_a >= BAND_SHARE:
            present_a |= (norm[name][0] >= PRESENT) & g["alive_a"]
        if g["energy_b"] / total_b >= BAND_SHARE:
            present_b |= (norm[name][1] >= PRESENT) & g["alive_b"]
    if not present_a.any() or not present_b.any():
        return None
    b_first = _first_steady(present_b)
    a_last = _last_run_end(present_a, b_first)
    starts, ends = edges[:-1], edges[1:]
    low = None
    g = gains.get("low")
    if g and g["energy_a"] / total_a >= BAND_SHARE and g["energy_b"] / total_b >= BAND_SHARE:
        la, lb = norm["low"]
        on_a, on_b = (la >= LOW_ON) & g["alive_a"], (lb >= LOW_ON) & g["alive_b"]
        if on_a.any() and on_b.any():
            ja, jb = _last_steady(on_a), _first_steady(on_b)
            full_b = np.nonzero((lb >= 0.5) & (np.arange(n_blocks) >= jb))[0]
            full_a = np.nonzero((la >= 0.5) & (np.arange(n_blocks) <= ja))[0]
            low = {"a_end": float(ends[ja]), "b_start": float(starts[jb]),
                   "overlap": float(ends[ja] - starts[jb]),
                   "rise": float(starts[full_b[0]] - starts[jb]) if len(full_b) else float("inf"),
                   "fall": float(ends[ja] - ends[full_a[-1]]) if len(full_a) else float("inf")}
    return {"in_at": float(starts[b_first]), "out_at": float(ends[a_last]), "low": low}


def _first_steady(flags):
    """First block that is on and stays on for the next one too (a lone blip is not an entry)."""
    idx = np.nonzero(flags[:-1] & flags[1:])[0]
    return int(idx[0]) if len(idx) else int(np.nonzero(flags)[0][0])


def _last_run_end(flags, before):
    """Last block of the last audible run that started before block `before`. After a
    silence the outgoing track has ended: a blip of it at the incoming track's first
    beat is the fit sharing out the new onset, not the old track coming back."""
    on = np.asarray(flags, dtype=bool)
    starts = np.nonzero(on & ~np.concatenate(([False], on[:-1])))[0]
    starts = starts[starts < before]
    if not len(starts):
        return _last_steady(on)
    first = int(starts[-1])
    off = np.nonzero(~on[first:])[0]
    return first + int(off[0]) - 1 if len(off) else len(on) - 1


def _last_steady(flags):
    idx = np.nonzero(flags[1:] & flags[:-1])[0]
    return int(idx[-1] + 1) if len(idx) else int(np.nonzero(flags)[0][-1])


# ── the whole mix ───────────────────────────────────────────────────────
def analyse_mix(index, mix_signal, track_signal=None, analyses=None, name="mix", **find_args):
    """Report for one mix. track_signal(track_id) -> mono signal at the index's sample
    rate (or None); analyses: {track_id: stored analysis}."""
    params = index.params
    started = time.time()
    analyses = {} if analyses is None else analyses      # may be a lazy mapping that looks empty
    mix_spec = spectrogram(mix_signal, params)
    duration = len(mix_signal) / float(params.sample_rate)
    hashes, frames, bins = triplet_hashes(*find_peaks(mix_spec, params), params)
    segments = find_segments(index, hashes, frames, bins, **find_args)
    specs = {}

    def source(track_id):
        if track_id not in specs:
            signal = track_signal(track_id) if track_signal else None
            specs[track_id] = spectrogram(signal, params) if signal is not None and len(signal) else None
        return specs[track_id]

    transitions = []
    for a, b in zip(segments, segments[1:]):
        transitions.append(analyse_transition(mix_spec, a, b, source(a["track_id"]), source(b["track_id"]),
                                              analyses.get(a["track_id"]), analyses.get(b["track_id"]), params))
        specs.pop(a["track_id"], None)        # keep at most two source spectrograms in memory
    covered = sum(s["end"] - s["start"] for s in segments)
    return {"version": SETS_VERSION, "name": name, "duration": round(duration, 2),
            "analysed_at": round(time.time(), 1), "seconds_taken": round(time.time() - started, 2),
            "mix_hashes": int(len(hashes)), "coverage": round(min(1.0, covered / duration), 3) if duration else 0.0,
            "tracks": segments, "transitions": transitions}


def slug(name):
    """A file name from a mix name."""
    text = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")
    return text[:80] or "mix"


# ── evidence for the learner ────────────────────────────────────────────
def evidence_items(report, genres=None, at=None, min_confidence=MIN_EVIDENCE_CONFIDENCE):
    """Turn a report into items for Learner.add_external_evidence.

    pair:      +1 for every A -> B the DJ played, weight W_MIX_PAIR x confidence
    technique: a mild +MIX_TECHNIQUE_VALUE for the technique in its coarse context
               (bpm gap and key fit; the set phase is unknown in someone else's mix)
    length:    the overlap in bars per playlist (genre) and bpm band, for
               Learner.transition_lengths
    genres: {track_id: playlist name} of the outgoing track.
    """
    from .learning import bpm_band, context_keys

    genres = genres or {}
    if at is None:
        at = report.get("analysed_at") or time.time()
    items = []
    for tr in report.get("transitions") or []:
        conf = float(tr.get("confidence") or 0.0)
        if conf < min_confidence:
            continue
        a, b = tr["from"], tr["to"]
        items.append({"kind": "pair", "key": f"{a}>{b}", "value": 1.0, "weight": round(W_MIX_PAIR * conf, 4),
                      "at": at, "reason": "played in a DJ mix"})
        technique = tr.get("learner_technique")
        if not technique:
            continue
        context = {"bpm_gap_pct": tr.get("bpm_gap_pct"), "key_ok": tr.get("key_compatible_original")}
        for key in context_keys(technique, context)[:3]:      # technique, + bpm gap, + key fit
            items.append({"kind": "technique", "key": key, "value": MIX_TECHNIQUE_VALUE,
                          "weight": round(W_MIX_TECHNIQUE * conf, 4), "at": at, "reason": "a DJ mixed like this"})
        genre = genres.get(a) or "?"
        items.append({"kind": "length", "key": f"{genre}|{bpm_band(tr.get('bpm_from'))}|{technique}",
                      "value": float(tr.get("overlap_bars") or 0.0), "weight": round(conf, 4),
                      "at": at, "reason": "a DJ mixed this long"})
    return items
