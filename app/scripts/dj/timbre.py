"""What a record sounds like, stretch by stretch: heavy and distorted, or clean and light.

The planner's energy number (loudness, danceability and tempo ranked) says how loud and
fast a record is. Two club masters at the same loudness and tempo get the same number
whether one is a distorted wall and the other a clean kick with room around it, and the
order search then puts them side by side ("from heavy distortion to a clean light beat").
A record also changes: one techno record opens dark and bare and ends as a dense noisy wall,
so one number per record is not enough either. This module measures every SLICE_SECONDS of
a record and gives the order search the distance between what the outgoing record sounds
like before its mix-out and what the incoming one sounds like after its entry:

    features(audio, sr)      a dozen cheap numbers of one stretch of audio (numpy only)
    measure(path, ...)       ffmpeg decode + features per 30 s slice: the timbre curve
    load(path) / attach()    the sidecar file (DJ_TIMBRE_FILE) onto the pool: track["timbre"]
    distance(a, b, ...)      0 = the same kind of sound, 1 = two random records of the crate
    drop(a, b, ...)          how much lighter b comes in than a went out (0 when b is heavier)
    cost(a, b, ...)          what the order search pays for a -> b

The features (per slice, mono 22.05 kHz):
    rms_db       level (dBFS)
    crest_db     peak (99.9th percentile) over RMS: low = squashed/saturated
    kurt         sample kurtosis: ~1.5-2.5 clipped/saturated, 3 noise, higher = sparse hits
    dyn_db       p95 - p10 of the 23 ms frame level: the room between the hits
    duty         share of frames within 6 dB of the loud frames: a wall of sound is ~1
    sub_db, bass_db, lowmid_db, mid_db, himid_db, high_db
                 band power relative to the whole (20-60, 60-150, 150-500, 500-2k, 2k-5k, 5k-11k Hz)
    tilt_db_oct  slope of the mean spectrum, dB per octave from 100 Hz to 10 kHz (flatter = harsher)
    centroid_oct spectral centroid above 150 Hz, in octaves above 150 Hz (brightness)
    flat_db      spectral flatness 300 Hz - 8 kHz (median frame, dB): near 0 = noise/distortion
    low_mod_db   p95 - p20 of the low band's frame level: how deep the kick pumps
    low_duty     share of frames with the low band within 6 dB of its loud level: rumble vs short kick
    flux_hi      mean rise of the log spectrum above 2 kHz per frame: hats, noise, percussion
    onsets_beat  onsets per beat (peaks of the whole-band flux; needs the tempo)

Only the slices in the groove count (level within GROOVE_DB of the record's loud slices): a
breakdown is the level model's business (dj/levels.py), this module compares groove with groove.

Nothing here is trained and nobody listened: the features are proxies, checked against
playlist names and nearest neighbours (see the v9 timbre report).
"""
import json
import math
import os
import subprocess

import numpy as np

VERSION = 2
SR = 22050
N_FFT = 2048
HOP = 512
SLICE_SECONDS = 30.0
MIN_SLICE_SECONDS = 15.0    # a shorter last slice is left out
MAX_SECONDS = 900.0         # no more of a file than this is read
GROOVE_DB = 4.0             # a slice this close to the record's loud slices (their 80th percentile) is groove
OUT_SECONDS = 75.0          # the outgoing record: its groove slices in this long before the mix-out ...
IN_SECONDS = 75.0           # ... the incoming one: in this long after its entry
BANDS = (("sub_db", 20, 60), ("bass_db", 60, 150), ("lowmid_db", 150, 500), ("mid_db", 500, 2000),
         ("himid_db", 2000, 5000), ("high_db", 5000, 11000))
NAMES = ("rms_db", "crest_db", "kurt", "dyn_db", "duty", "sub_db", "bass_db", "lowmid_db", "mid_db", "himid_db",
         "high_db", "tilt_db_oct", "centroid_oct", "flat_db", "low_mod_db", "low_duty", "flux_hi", "onsets_beat")

# The distance: these features, each as a robust z-score across the measured groove slices, weighted.
# Left out on purpose: rms_db (the level is the level model's job and the player's gain evens it out),
# sub_db (MP3s and masters differ there for no audible reason at 22 kHz mono), onsets_beat (needs a
# trusted tempo; kept in the file for later).
DIST = {"crest_db": 1.0, "kurt": 0.5, "dyn_db": 1.0, "duty": 0.5, "bass_db": 1.0, "lowmid_db": 0.75,
        "mid_db": 0.75, "himid_db": 1.0, "high_db": 0.75, "tilt_db_oct": 0.5, "centroid_oct": 0.5,
        "flat_db": 1.0, "low_mod_db": 0.75, "low_duty": 0.75, "flux_hi": 0.75}
# Heaviness: one axis, + = heavier (a squashed, full, harsh groove), - = lighter (clean, roomy).
HEAVY = {"crest_db": -1.0, "dyn_db": -1.0, "duty": 1.0, "kurt": -0.5, "flat_db": 1.0, "lowmid_db": 0.5,
         "mid_db": 0.75, "himid_db": 0.75, "low_duty": 0.75, "tilt_db_oct": 0.5}
Z_CLIP = 3.0            # one wild feature never decides a pair alone

# What the order search pays (planner.mix_score subtracts cost(a, b)):
FREE = 0.5              # a distance up to this costs nothing (the closest tenth of a crate's pairs sit under ~0.65)
COST = 1.5              # per unit of distance past FREE: two random records (1.0) cost 0.75 ...
DROP_FREE = 0.5         # ... and a fall in heaviness past this many spreads of the crate costs extra, per spread:
DROP_COST = 1.0         # heavy -> light kills a build; light -> heavy is a build
COST_MAX = 4.0          # never more than a tempo step that cannot be beat-matched
JUMP = 1.25             # a distance from here on is reported as a jump in sound (about one random pair in five) ...
FALL = 1.5              # ... and a heaviness drop from here on as a fall (the 1905 -> 2564 complaint measures 1.5)
MIN_FAMILY = 30         # a family with fewer measured records takes UNIT instead of its own median pair
UNIT = 1.2              # ... the raw distance of two random records (measured: techno family, 419 records)


def _db(power):
    return 10.0 * math.log10(max(float(power), 1e-12))


def features(audio, sr=SR, bpm=None):
    """The feature dict (NAMES) of one mono stretch; None when it is too short or silent."""
    x = np.asarray(audio, dtype=np.float64)
    if x.size < sr * 5:
        return None
    power = float(np.mean(x * x))
    if power < 1e-9:
        return None
    rms = math.sqrt(power)
    out = {"rms_db": _db(power)}
    out["crest_db"] = 20.0 * math.log10(max(float(np.percentile(np.abs(x), 99.9)), 1e-9) / rms)
    centred = x - x.mean()
    out["kurt"] = float(np.mean(centred ** 4) / max(np.mean(centred ** 2) ** 2, 1e-18))
    n = 1 + (x.size - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
    window = np.hanning(N_FFT)
    spec = np.empty((n, N_FFT // 2 + 1), dtype=np.float32)
    for a in range(0, n, 512):          # in blocks: all frames at once as float64 would be tens of MB
        spec[a:a + 512] = np.abs(np.fft.rfft(x[idx[a:a + 512]] * window, axis=1)) ** 2
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    frame = spec.sum(axis=1) + 1e-12
    frame_db = 10.0 * np.log10(frame)
    loud = float(np.percentile(frame_db, 95))
    out["dyn_db"] = loud - float(np.percentile(frame_db, 10))
    out["duty"] = float(np.mean(frame_db >= loud - 6.0))
    mean = spec.mean(axis=0).astype(np.float64) + 1e-15
    total = float(mean[(freqs >= 20) & (freqs < 11000)].sum())
    for name, lo, hi in BANDS:
        out[name] = _db(mean[(freqs >= lo) & (freqs < hi)].sum() / total)
    # the slope of the mean spectrum over third-octave bands, 100 Hz - 10 kHz
    edges = 100.0 * 2.0 ** (np.arange(0, 21) / 3.0)
    xs, ys = [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (freqs >= lo) & (freqs < hi)
        if m.any():
            xs.append(math.log2(math.sqrt(lo * hi)))
            ys.append(_db(mean[m].sum()))
    out["tilt_db_oct"] = float(np.polyfit(xs, ys, 1)[0])
    up = freqs >= 150
    out["centroid_oct"] = float(np.sum(np.log2(freqs[up] / 150.0) * mean[up]) / np.sum(mean[up]))
    band = (freqs >= 300) & (freqs < 8000)
    part = spec[:, band].astype(np.float64) + 1e-12
    flat = np.exp(np.mean(np.log(part), axis=1)) / np.mean(part, axis=1)
    out["flat_db"] = _db(float(np.median(flat)))
    low = 10.0 * np.log10(spec[:, (freqs >= 20) & (freqs < 150)].sum(axis=1) + 1e-12)
    low_loud = float(np.percentile(low, 95))
    out["low_mod_db"] = low_loud - float(np.percentile(low, 20))
    out["low_duty"] = float(np.mean(low >= low_loud - 6.0))
    logs = np.log10(spec + 1e-9)
    rise = np.maximum(logs[1:] - logs[:-1], 0.0)
    out["flux_hi"] = float(rise[:, freqs >= 2000].mean())
    flux = rise.mean(axis=1)
    out["onsets_beat"] = None
    if bpm and flux.size > 8:
        gate = float(np.median(flux)) + 0.5 * float(flux.std())
        peaks = (flux[1:-1] > flux[:-2]) & (flux[1:-1] >= flux[2:]) & (flux[1:-1] > gate)
        beats = (x.size / sr) * float(bpm) / 60.0
        out["onsets_beat"] = float(peaks.sum() / max(beats, 1.0))
    return {k: (None if v is None else round(float(v), 4)) for k, v in out.items()}


def decode(path, sr=SR, seconds=MAX_SECONDS):
    """Mono float32 of the file's first `seconds` (ffmpeg)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-t", f"{seconds:.0f}", "-i", path,
                          "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def curve(audio, sr=SR, bpm=None):
    """[{"t": start, features...}] one entry per SLICE_SECONDS of the audio (silent slices left out)."""
    step = int(SLICE_SECONDS * sr)
    out = []
    for a in range(0, len(audio), step):
        part = audio[a:a + step]
        if len(part) < MIN_SLICE_SECONDS * sr:
            break
        f = features(part, sr, bpm)
        if f is not None:
            out.append({"t": round(a / sr, 2), **f})
    return out


def measure(path, bpm=None):
    """{"slices": curve} of a file; None when nothing in it can be measured."""
    slices = curve(decode(path), SR, bpm)
    return {"slices": slices} if slices else None


# ── the sidecar file and the pool ─────────────────────────────────────────
def load(path=None):
    """{track_id: {"slices": [...]}} from the sidecar (DJ_TIMBRE_FILE when no path); {} without one."""
    path = path or os.getenv("DJ_TIMBRE_FILE", "").strip()
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if doc.get("version") != VERSION:
            return {}
        return {int(k): v for k, v in (doc.get("tracks") or {}).items() if isinstance(v, dict) and v.get("slices")}
    except (OSError, ValueError, TypeError):
        return {}


def groove(slices):
    """The slices in the groove: level within GROOVE_DB of the record's loud slices (80th percentile)."""
    levels = sorted(float(s["rms_db"]) for s in slices)
    if not levels:
        return []
    loud = levels[min(len(levels) - 1, int(0.8 * (len(levels) - 1) + 0.5))]
    return [s for s in slices if float(s["rms_db"]) >= loud - GROOVE_DB]


def scales(rows, names=None):
    """{feature: (median, robust spread)} across feature dicts: the spread is the inter-quartile
    range / 1.349 (a standard deviation for a normal feature, deaf to outliers)."""
    out = {}
    for name in names or sorted(set(DIST) | set(HEAVY)):
        values = sorted(float(r[name]) for r in rows if r.get(name) is not None)
        if len(values) < 8:
            continue
        q = lambda p: values[min(len(values) - 1, int(p * (len(values) - 1) + 0.5))]
        spread = (q(0.75) - q(0.25)) / 1.349
        if spread > 1e-9:
            out[name] = (q(0.5), spread)
    return out


def vector(row, scale):
    """{feature: z} of one feature dict, clipped to +-Z_CLIP."""
    return {name: max(-Z_CLIP, min(Z_CLIP, (float(row[name]) - mid) / spread))
            for name, (mid, spread) in scale.items() if row.get(name) is not None}


def _mean(zs):
    names = set().union(*zs) if zs else set()
    return {n: sum(z[n] for z in zs if n in z) / sum(1 for z in zs if n in z) for n in names}


def heaviness(z):
    """One number, + = heavier: the weighted mean of the HEAVY features' z-scores."""
    got = [(w, z[name]) for name, w in HEAVY.items() if name in z]
    return sum(w * v for w, v in got) / sum(abs(w) for w, _ in got) if got else 0.0


def raw_distance(za, zb):
    """Weighted RMS difference of two z-vectors over the DIST features both have."""
    got = [(w, za[name] - zb[name]) for name, w in DIST.items() if name in za and name in zb]
    if not got:
        return None
    return math.sqrt(sum(w * d * d for w, d in got) / sum(w for w, _ in got))


def _sound(tim, start, end, last):
    """The mean z-vector of a record's groove slices that overlap [start, end]; when none does, the
    nearest groove slice (`last`: the one before `end`, else the one after `start`)."""
    t, zs = tim["t"], tim["z"]
    if not t:
        return None
    key = (round(start, 1), last)
    seen = tim.setdefault("_seen", {})          # the order search asks for the same record and point thousands of times
    if key not in seen:
        hit = [z for a, z in zip(t, zs) if a < end and a + SLICE_SECONDS > start]
        if hit:
            z = _mean(hit)
        else:
            mid = (start + end) / 2
            z = zs[min(range(len(t)), key=lambda i: (abs(t[i] + SLICE_SECONDS / 2 - mid), -t[i] if last else t[i]))]
        seen[key] = dict(z, _heavy=heaviness(z))
    return seen[key]


def out_sound(track, mix_out=None):
    """What the record sounds like going out: its groove in the OUT_SECONDS before `mix_out`
    (default: its stored mix-out)."""
    tim = (track or {}).get("timbre")
    if not tim:
        return None
    at = float(mix_out if mix_out is not None else track.get("mix_out") or (tim["t"][-1] + SLICE_SECONDS if tim["t"] else 0.0))
    return _sound(tim, at - OUT_SECONDS, at, True)


def in_sound(track, entry=None):
    """What the record sounds like coming in: its groove in the IN_SECONDS after `entry` (default: its mix-in)."""
    tim = (track or {}).get("timbre")
    if not tim:
        return None
    at = float(entry if entry is not None else track.get("mix_in") or 0.0)
    return _sound(tim, at, at + IN_SECONDS, False)


def attach(pool, rows=None, path=None, family=None):
    """Tag the pool's measured records with "timbre": the z-scored groove slices ("t", "z"), the
    record's own sound ("body": the mean of its groove, "heavy": its heaviness) and "unit", which
    scales the distance so a random out -> in pair of the family sits 1.0 apart (the median).
    z-scores are taken across the groove slices of the measured records (`family(track)` given:
    inside each family apart, so techno is compared with techno). Returns the number of tagged
    records; the pool is unchanged without rows."""
    rows = load(path) if rows is None else rows
    if not rows:
        return 0
    groups = {}
    for t in pool:
        row = rows.get(t.get("track_id"))
        if row:
            g = groove(row["slices"])
            if g:
                groups.setdefault(family(t) if family else None, []).append((t, g))
    tagged = 0
    for name, members in groups.items():
        scale = scales([s for _, g in members for s in g])
        if not scale:
            continue
        for t, g in members:
            zs = [vector(s, scale) for s in g]
            t["timbre"] = {"t": [float(s["t"]) for s in g], "z": zs, "body": _mean(zs), "family": name}
        bodies = [heaviness(t["timbre"]["body"]) for t, _ in members]
        mid, spread = scales([{"h": h} for h in bodies], ("h",)).get("h", (0.0, 1.0))
        # the unit of distance: the median over a fixed, spread sample of out -> in pairs (the same for every plan)
        n = len(members)
        outs, ins = [out_sound(t) for t, _ in members], [in_sound(t) for t, _ in members]
        sample = sorted(d for d in (raw_distance(outs[i], ins[(i + k) % n]) for i in range(n)
                                    for k in (max(1, n // 2 - 1), n // 3 + 1, 7) if n > 8) if d)
        unit = sample[len(sample) // 2] if n >= MIN_FAMILY and sample else UNIT
        for (t, _), h in zip(members, bodies):
            t["timbre"].update(unit=unit, heavy=round((h - mid) / spread, 4), heavy_mid=mid, heavy_spread=spread)
            tagged += 1
    return tagged


def _same(a, b):
    ta, tb = (a or {}).get("timbre"), (b or {}).get("timbre")
    return ta and tb and ta.get("family") == tb.get("family") and ta.get("unit") == tb.get("unit")


def distance(a, b, mix_out=None, entry=None):
    """How different b comes in from how a goes out: 0 = the same kind of sound, 1 = two random
    records of the crate, JUMP or more = a jump. `mix_out` (in a) and `entry` (in b): where the mix is
    planned (default: the stored mix-out and mix-in). None when either has no measured timbre."""
    if not _same(a, b):
        return None
    raw = raw_distance(out_sound(a, mix_out), in_sound(b, entry))
    return None if raw is None else raw / (a["timbre"]["unit"] or 1.0)


def body_distance(a, b):
    """The same distance between the two records' whole grooves (which records sound alike)."""
    if not _same(a, b):
        return None
    raw = raw_distance(a["timbre"]["body"], b["timbre"]["body"])
    return None if raw is None else raw / (a["timbre"]["unit"] or 1.0)


def drop(a, b, mix_out=None, entry=None):
    """Heaviness lost from a going out to b coming in (in spreads of the family's records); 0 when b
    is as heavy or heavier."""
    if not _same(a, b):
        return 0.0
    spread = a["timbre"].get("heavy_spread") or 1.0
    return max(0.0, (out_sound(a, mix_out)["_heavy"] - in_sound(b, entry)["_heavy"]) / spread)


def cost(a, b, weight=1.0, mix_out=None, entry=None):
    """What a -> b costs the order search: nothing up to FREE, then COST per unit of distance, and
    DROP_COST per spread of heaviness lost past DROP_FREE; at most COST_MAX. 0 without measurements,
    so a library without the sidecar plans exactly as before."""
    if weight <= 0:
        return 0.0
    d = distance(a, b, mix_out, entry)
    if d is None:
        return 0.0
    c = COST * max(0.0, d - FREE) + DROP_COST * max(0.0, drop(a, b, mix_out, entry) - DROP_FREE)
    return weight * min(COST_MAX, c)


def weight():
    """DJ_TIMBRE_WEIGHT (default 1.0; 0 switches the cost off with the file still loaded)."""
    try:
        return max(0.0, float(os.getenv("DJ_TIMBRE_WEIGHT", "1.0")))
    except ValueError:
        return 1.0
