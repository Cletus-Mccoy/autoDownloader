"""What a DJ knows about a track before mixing it.

One pass per track: tempo and beat grid, which beat starts a bar (downbeat),
where the 8-bar phrases start, key (and its Camelot code, the wheel DJs use for
harmonic mixing), loudness, danceability, the energy of every bar, where the
intro ends and the outro starts, and from that a mix-in and a mix-out point.

Beats and downbeats come from Beat This! (dj/beats.py, see there for why not
Essentia's). Essentia (already in the image for the sorter) gives key,
danceability and replay gain. Everything after that is plain numpy on the
beat grid, so it can be tested without audio files.

Mixing happens on phrase boundaries, which is why downbeats and phrases
matter. Both come with a confidence, so the planner can avoid long blends on
tracks whose grid is irregular (meter changes, breaks without drums).
"""

import numpy as np

from . import bands, streamcheck

ANALYSIS_VERSION = 7           # bump when results change, so the nightly step redoes them
                               # 2: beats repaired like the player does, regular 4/4 downbeats,
                               #    beats placed below the 20 ms frame (refine_beats)
                               # 3: every beat on its kick's attack (lock_grid), times to 0.1 ms,
                               #    grid_confidence and grid_error_ms
                               # 4: re-locked on the average hit's attack (stored v2/v3 regridded)
SAMPLE_RATE = 44100
BEATS_PER_BAR = 4
BARS_PER_PHRASE = 8
FULL_ENERGY = 0.7              # a bar at 70% of the track's loud level counts as "in the track proper"

# ── Camelot wheel ────────────────────────────────────────────────────────
# Number = position on the wheel, A = minor, B = major. Neighbours (same
# number, or one step with the same letter) mix without clashing.
_ALIASES = {"Db": "C#", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb"}
_MAJOR = {"B": 1, "F#": 2, "C#": 3, "Ab": 4, "Eb": 5, "Bb": 6,
          "F": 7, "C": 8, "G": 9, "D": 10, "A": 11, "E": 12}
_MINOR = {"Ab": 1, "Eb": 2, "Bb": 3, "F": 4, "C": 5, "G": 6,
          "D": 7, "A": 8, "E": 9, "B": 10, "F#": 11, "C#": 12}


def camelot(key, scale):
    """'A', 'minor' -> '8A'. None for anything unrecognised."""
    if not key:
        return None
    key = _ALIASES.get(key, key)
    minor = str(scale).lower() == "minor"
    number = (_MINOR if minor else _MAJOR).get(key)
    if number is None:
        return None
    return f"{number}{'A' if minor else 'B'}"


def camelot_compatible(a, b):
    """True when two Camelot codes mix cleanly: same, ±1 with the same letter, or relative major/minor."""
    if not a or not b:
        return False
    na, la, nb, lb = int(a[:-1]), a[-1], int(b[:-1]), b[-1]
    if na == nb:
        return True
    return la == lb and (na - nb) % 12 in (1, 11)


# ── beat grid → bars, phrases, sections ─────────────────────────────────
def _novelty(series, width):
    """|mean of the next `width` values - mean of the previous `width`| at each index.
    High where something enters or drops out, which is where bars and phrases start."""
    series = np.asarray(series, dtype=float)
    out = np.zeros(len(series))
    for i in range(width, len(series) - width + 1):
        out[i] = abs(series[i:i + width].mean() - series[i - width:i].mean())
    return out


def tempo_from_beats(beats):
    """BPM from the beat times. Median of 8-beat spans, so the 20 ms frame grid
    of the tracker does not round every tempo to a few values."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 9:
        return float(60.0 / np.median(np.diff(beats))) if len(beats) > 2 else 0.0
    return float(60.0 * 8 / np.median(beats[8:] - beats[:-8]))


def downbeat_indices(beats, downbeats):
    """Index into `beats` of each downbeat, and the share of bars that are 4 beats long."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) == 0 or len(downbeats) == 0:
        return np.array([], dtype=int), 0.0
    idx = np.unique([int(np.argmin(np.abs(beats - d))) for d in downbeats])
    gaps = np.diff(idx)
    regular = float(np.mean(gaps == BEATS_PER_BAR)) if len(gaps) else 0.0
    return idx, regular


# ── beat repair (the player's dropExtraBeats + fillBeatGaps, dj_core.js) ──
EXTRA_BEAT = 0.6        # an interval shorter than this many local beats holds a beat the model made up
OFF_GRID = 0.15         # a beat this far off whole beats on both sides is one too


def _local_periods(beats):
    iv = np.diff(beats)
    whole = float(np.median(iv))
    plain = np.where((iv >= EXTRA_BEAT * whole) & (iv <= 1.5 * whole), iv, np.nan)
    out = np.empty(len(iv))
    for i in range(len(iv)):
        near = plain[max(0, i - 16):i + 17]
        near = near[~np.isnan(near)]
        out[i] = float(np.median(near)) if len(near) >= 4 else whole
    return out


def drop_extra_beats(beats):
    """The beats without the ones the model made up (a hi-hat or vocal chop just
    after a real beat): the same rule as the player's dropExtraBeats, so the
    analysis counts bars on the grid the player plays."""
    beats = [float(b) for b in beats]
    n = len(beats)
    if n < 4:
        return beats
    period = _local_periods(np.asarray(beats))

    def T(i):
        return period[min(max(i, 0), n - 2)]

    def g(i):
        return (beats[i + 1] - beats[i]) / T(i)

    def off(i):
        return abs(g(i) - round(g(i))) > OFF_GRID
    contested = [(i > 0 and g(i - 1) < EXTRA_BEAT) or (i < n - 1 and g(i) < EXTRA_BEAT)
                 or (0 < i < n - 1 and off(i - 1) and off(i)) for i in range(n)]
    if not any(contested):
        return beats
    DROP, HOLE, FIT = 0.3, 0.5, 12.0
    keep = [not c for c in contested]
    i = 0
    while i < n:
        if not contested[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and contested[j + 1]:
            j += 1
        nodes = ([i - 1] if i > 0 else []) + list(range(i, j + 1)) + ([j + 1] if j < n - 1 else [])
        start_anchor, end_anchor = i > 0, j < n - 1
        cost, came = [float("inf")] * len(nodes), [-1] * len(nodes)
        for a in range(len(nodes)):
            begin = (0.0 if a == 0 else float("inf")) if start_anchor else a * DROP
            if begin < cost[a]:
                cost[a], came[a] = begin, -1
            if cost[a] == float("inf"):
                continue
            for b in range(a + 1, len(nodes)):
                span = (beats[nodes[b]] - beats[nodes[a]]) / T(nodes[a])
                if span < EXTRA_BEAT:
                    continue
                whole = max(1, round(span))
                c = cost[a] + FIT * (span - whole) ** 2 + HOLE * (whole - 1) + DROP * (b - a - 1)
                if c < cost[b]:
                    cost[b], came[b] = c, a
        best, best_cost = -1, float("inf")
        for b in range(len(nodes)):
            if end_anchor and b != len(nodes) - 1:
                continue
            c = cost[b] + (0 if end_anchor else (len(nodes) - 1 - b) * DROP)
            if c < best_cost:
                best, best_cost = b, c
        b = best
        while b >= 0:
            keep[nodes[b]] = True
            b = came[b]
        i = j + 1
    return [t for t, k in zip(beats, keep) if k]


def fill_beat_gaps(beats):
    """Missed beats put back: an interval over 1.5x the local median beat is split
    evenly (the player's fillBeatGaps)."""
    beats = [float(b) for b in beats]
    if len(beats) < 3:
        return beats
    iv = np.diff(beats)
    out = [beats[0]]
    for i, x in enumerate(iv):
        med = float(np.median(iv[max(0, i - 8):i + 9]))
        parts = max(2, int(round(x / med))) if x > 1.5 * med else 1
        out.extend(beats[i] + x * k / parts for k in range(1, parts))
        out.append(beats[i + 1])
    return out


def repair_beats(beats):
    return fill_beat_gaps(drop_extra_beats(beats))


# ── regular 4/4 bars ────────────────────────────────────────────────────
SEGMENT_BARS = 8        # the bar phase may change only on these block borders (never more often)
SWITCH_COST = 4.0       # votes a phase change has to win by (a dropped beat in a breakdown is real; noise is not)
LIFT_WEIGHT = 0.5       # an energy lift (a kick or bass coming in) votes for its beat, this much at most
LOW_BAND_HZ = 150.0     # the kick and bass band whose lifts vote for bar one
WALTZ_SHARE = 0.6       # this share of model bars 3 beats long: not 4/4, the model's bars are kept


def _nearest_index(beats, t):
    i = int(np.searchsorted(beats, t))
    if i <= 0:
        return 0
    if i >= len(beats):
        return len(beats) - 1
    return i if beats[i] - t < t - beats[i - 1] else i - 1


def model_downbeat_indices(beats, downbeats):
    """Beat index of each model downbeat that sits on a beat (within a quarter beat)."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 2:
        return []
    beat = float(np.median(np.diff(beats)))
    idx = []
    for d in downbeats:
        i = _nearest_index(beats, float(d))
        if abs(beats[i] - d) < 0.25 * beat and (not idx or i > idx[-1]):
            idx.append(i)
    return idx


def is_four_four(model_idx):
    """False when the model clearly hears 3-beat bars (a waltz)."""
    steps = np.diff(model_idx)
    if len(steps) < 8:
        return True
    return float(np.mean(steps == 3)) < WALTZ_SHARE


def energy_lifts(beat_energy):
    """0..1 per beat: how much the energy rises at that beat against the 4 before.
    A kick or bass entering lands on bar one far more often than elsewhere."""
    e = np.asarray(beat_energy, dtype=float)
    if len(e) < 8 or e.max() <= 0:
        return np.zeros(len(e))
    lift = np.zeros(len(e))
    for i in range(4, len(e)):
        lift[i] = max(0.0, e[i] - e[i - 4:i].mean())
    top = np.percentile(lift, 99)
    return np.clip(lift / top, 0, 1) if top > 0 else lift


def bar_phases(n_beats, model_idx, lifts=None):
    """The bar phase (0..3: downbeat = beat index % 4 == phase) per SEGMENT_BARS
    block, chosen by votes (model downbeats, energy lifts), with a phase change
    costing SWITCH_COST: a Viterbi path over the blocks. Returns a phase per beat."""
    block = SEGMENT_BARS * BEATS_PER_BAR
    blocks = max(1, -(-n_beats // block))
    votes = np.zeros((blocks, BEATS_PER_BAR))
    for i in model_idx:
        votes[i // block, i % BEATS_PER_BAR] += 1.0
    if lifts is not None and len(lifts):
        for i, v in enumerate(lifts[:n_beats]):
            votes[i // block, i % BEATS_PER_BAR] += LIFT_WEIGHT * v
    score = votes[0].copy()
    back = np.zeros((blocks, BEATS_PER_BAR), dtype=int)
    for b in range(1, blocks):
        stay = score
        move = score.max() - SWITCH_COST
        back[b] = np.where(stay >= move, np.arange(BEATS_PER_BAR), int(score.argmax()))
        score = np.maximum(stay, move) + votes[b]
    path = [int(score.argmax())]
    for b in range(blocks - 1, 0, -1):
        path.append(int(back[b, path[-1]]))
    path.reverse()
    return [path[i // block] for i in range(n_beats)]


def regular_downbeat_indices(beats, downbeats, beat_energy=None):
    """(indices into beats of the downbeats, trust 0..1).

    4/4 music: every 4th beat, on the bar phase the evidence picks (bar_phases);
    trust = the share of model downbeats on that grid. Not 4/4 (is_four_four):
    the model's own downbeats and the share of 4-beat bars, as before."""
    model = model_downbeat_indices(beats, downbeats)
    if not is_four_four(model):
        return downbeat_indices(beats, downbeats)
    n = len(beats)
    if n < BEATS_PER_BAR:
        return np.array([], dtype=int), 0.0
    lifts = energy_lifts(beat_energy) if beat_energy is not None and len(beat_energy) == n else None
    phases = bar_phases(n, model, lifts)
    idx, last = [], -BEATS_PER_BAR
    for i in range(n):
        # a phase change shortens or stretches one bar; never two downbeats closer than 2 beats
        if i % BEATS_PER_BAR == phases[i] and i - last >= 2:
            idx.append(i)
            last = i
    agree = sum(1 for i in model if i % BEATS_PER_BAR == phases[i])
    trust = agree / len(model) if model else 0.0
    return np.array(idx, dtype=int), float(trust)


# ── sub-frame beat phase ────────────────────────────────────────────────
# Beat This works in 20 ms frames; the audit measured analysed beats up to 35 ms
# off the real onsets. Per 8-bar window the grid is shifted by the offset that
# best fits the onset strength at the beats, smoothed across windows.
ONSET_RATE = 1000.0     # onset envelope samples per second (1 ms steps)
REFINE_MS = 30          # search +-30 ms
REFINE_WINDOW = 32      # beats per window (8 bars)
REFINE_GAIN = 1.15      # the best offset must beat no shift by this much, else no shift


def onset_envelope(audio, sample_rate=SAMPLE_RATE, rate=ONSET_RATE):
    """(rate, envelope): the positive change of the signal's level at 1 ms steps,
    where a kick or snare starts. Feed it the low band for kick onsets."""
    x = np.abs(np.asarray(audio, dtype=np.float64))
    step = max(1, int(round(sample_rate / rate)))
    usable = len(x) // step * step
    if usable < 2 * step:
        return rate, np.zeros(0)
    level = x[:usable].reshape(-1, step).mean(axis=1)
    # no smoothing: a centred one would move every onset a few ms early
    env = np.maximum(0.0, np.diff(level, prepend=level[0]))
    return sample_rate / step, env


def refine_beats(beats, onsets):
    """Beats moved by the per-window offset (+-REFINE_MS) that puts the most onset
    strength on them; offsets median-smoothed over three windows and blended
    linearly between window centres. onsets: (rate, envelope)."""
    beats = np.asarray(beats, dtype=float)
    rate, env = onsets
    if len(beats) < 8 or len(env) == 0:
        return beats
    # a symmetric blur (no bias) so beats with frame jitter still count near their onset
    k = np.arange(-12, 13)
    kernel = np.exp(-0.5 * (k / 4.0) ** 2)
    env = np.convolve(env, kernel / kernel.sum(), mode="same")
    offsets = np.arange(-REFINE_MS, REFINE_MS + 1) / 1000.0
    windows = range(0, len(beats), REFINE_WINDOW)
    found, centres = [], []
    for w in windows:
        part = beats[w:w + REFINE_WINDOW]
        idx = np.floor((part[:, None] + offsets[None, :]) * rate + 1e-9).astype(int)   # the bin the time falls in
        valid = (idx >= 0) & (idx < len(env))
        score = np.where(valid, env[np.clip(idx, 0, len(env) - 1)], 0.0).sum(axis=0)
        zero = score[REFINE_MS]
        best = int(score.argmax())
        found.append(offsets[best] if score[best] > REFINE_GAIN * zero + 1e-12 else 0.0)
        centres.append(float(part.mean()))
    found = np.array(found)
    if len(found) >= 3:
        padded = np.concatenate([found[:1], found, found[-1:]])
        found = np.median(np.stack([padded[:-2], padded[1:-1], padded[2:]]), axis=0)
    shift = np.interp(beats, centres, found) if len(found) > 1 else np.full(len(beats), found[0])
    out = beats + shift
    return np.maximum.accumulate(out)          # never out of order


# ── beat-template grid ──────────────────────────────────────────────────
# refine_beats moves whole 8-bar windows, so each beat keeps the tracker's
# 10-20 ms frame jitter, and the tempo comes out a few tenths of a percent off
# (a 30-45 ms drift over an 8-bar mix). Here the grid is fitted to the sound
# itself: the track's average beat (the full sound of a whole beat window,
# averaged over hundreds of beats on the grid) is cross-correlated with every
# beat, sub-sample, which works on distorted and sidechained kicks where a
# low-band onset does not; a robust straight line over 16 bars (tempo and
# phase together) through those positions is the new grid, and three rounds
# sharpen the template. The beat then stands for the template's attack: where
# its sound rises fastest near the beat, a quarter of the way up that rise.
LOCK_RATE = 11025              # Hz the matching runs at (the sound up to 5 kHz: kick, clap, hat bodies)
LOCK_REACH = (0.06, 0.03, 0.015, 0.01)   # s searched around the grid in each round
LOCK_PRE, LOCK_LEN = 0.15, 0.5  # the beat window: this share of a beat before the beat, this long in all
                               # (the hit and its tail; the offbeat would tie the match to the tempo)
MATCH_MIN = 0.5                # normalised match a beat needs to count
GRID_HALF = 32                 # beats either side in the tempo and phase fit (16 bars)
BAR_GROUP = 4                  # beats per unit when the track's average bar is matched instead
STRAIGHT_RANGE = 0.04          # straight_beats looks for the period this share around the tracker's
STRAIGHT_MIN_PEAK = 1.5        # ... and takes it when the onsets fold this much above their mean
GRID_MIN_COVER = 0.15         # a beat is fitted when matched beats carry this share of its window
GRID_EDGE = 32                 # beats whose tempo carries an intro or outro without matches
ATTACK_STEPS = 4               # re-centre the template on its attack until it stays put
ATTACK_STARTS = (-0.05, -0.025, 0.0, 0.025, 0.05)   # s: where around the beat that starts
ATTACK_RIVAL = 0.8             # a resting point this strong next to the attack counts as doubt about it
ATTACK_OSCILLATION = 0.008     # s: a start stepping back and forth this close rests between the two
ATTACK_STRETCH = 32            # beats: the attack is measured per stretch this long, the median kept
ATTACK_STRETCH_WEAK = 0.5      # a stretch whose hit rises less than this share of the track's does not count
ATTACK_SETTLED = 0.0005        # s: the attack has settled when a step moves it less
ATTACK_WINDOW = 0.06           # s around the beat where the template's hit is looked for
ATTACK_PRIOR = 0.025           # s: the hit is looked for this close to the beat (a gaussian weight)
ATTACK_BANDS = ((20, 200), (200, 2000), (2000, 8000))   # Hz: kick body, mid, click
ATTACK_BAND_SHARE = 0.01       # a band with less of the sound than this does not count to a hit's strength
ATTACK_BAND_TIE = 0.8          # bands rising this share of the most are tied; the loudest of them times the hit
ATTACK_SHARE = 0.25            # the attack starts this share of the way up the hit's rise
ENVELOPE_LEAD = 0.0016         # s the envelope rises before the hit starts (synthetic kicks: 1.5-1.8)
# the same per band of ATTACK_BANDS. Measured on synthetic hits that start at a
# known sample, timed by the band named: low, a 909 kick 0.2 ms early with
# ENVELOPE_LEAD; click band, a distorted kick needs 1.6 ms, a hat or a click on
# a kick 0.8 ms: 1.2 ms puts both within 0.45 ms. (The lead depends on the
# sound, not only the band: a snare or tom timed by the mid band reads 0.9 ms
# late with ENVELOPE_LEAD; on the beat that times a grid the kick is the usual hit.)
ATTACK_BAND_LEAD = (ENVELOPE_LEAD, ENVELOPE_LEAD, 0.0012)
LOCK_SHARE_MIN = 0.3           # fewer matching beats than this share: no lock (refine_beats instead)
GRID_TOLERANCE = 0.003         # s: a matching beat this close to the grid counts towards grid_confidence
LOCK_MIN_CONFIDENCE = 0.3      # below this grid_confidence the lock is not used
LOCK_MAX_ERROR_MS = 3.0        # a lock holds when the matching units' 90th percentile is this close (ms)
LOCK_GROUPS = (1, 4, 8)        # beats per matched unit, tried in turn: a beat, a bar, two bars


def _envelope(x):
    """Hilbert envelope of each row (analytic signal by FFT, zero-padded): smooth
    even for a 50 Hz kick, where a short RMS window would follow each cycle."""
    x = np.atleast_2d(np.asarray(x, dtype=float))
    n = x.shape[-1]
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    h = np.zeros(nfft)
    h[0] = h[nfft // 2] = 1.0
    h[1:nfft // 2] = 2.0
    return np.abs(np.fft.ifft(np.fft.fft(x, nfft, axis=-1) * h, axis=-1)[:, :n])


def _lowpass_resample(audio, sample_rate, rate):
    """audio at `rate` (a whole divisor of sample_rate), zero-phase low-passed
    below 0.45 of the new rate, block by block (no long FFTs)."""
    step = max(1, int(round(sample_rate / rate)))
    x = np.asarray(audio, dtype=np.float64)
    if step == 1:
        return x
    block, pad = 1 << 18, 4096
    nfft = block + 2 * pad
    f = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    edge = 0.45 * sample_rate / step
    h = np.clip((1.1 * edge - f) / (0.2 * edge), 0.0, 1.0)
    out = []
    for start in range(0, len(x), block):
        seg = x[max(0, start - pad):start + block + pad]
        lead = start - max(0, start - pad)
        y = np.fft.irfft(np.fft.rfft(seg, nfft) * h, nfft)[lead:lead + min(block, len(x) - start)]
        out.append(y)
    y = np.concatenate(out) if out else x[:0]
    return y[::step]


def _match_beats(x, rate, times, template, pre, reach):
    """Per time: (lag s, normalised match) of `template` (whose beat sits at
    index pre) against x within +-reach, sub-sample. FFT correlation in blocks."""
    n, r = len(template), int(round(reach * rate))
    t = template - template.mean()
    tn = np.sqrt((t ** 2).sum()) or 1.0
    span = n + 2 * r
    nfft = 1 << int(np.ceil(np.log2(span + n)))
    tf = np.conj(np.fft.rfft(t, nfft))
    lags, score = np.full(len(times), np.nan), np.zeros(len(times))
    starts = np.round(np.asarray(times) * rate).astype(int) - pre - r
    ok = (starts >= 0) & (starts + span <= len(x))
    idx = np.nonzero(ok)[0]
    for b in range(0, len(idx), 256):
        part = idx[b:b + 256]
        seg = x[starts[part][:, None] + np.arange(span)[None, :]]
        num = np.fft.irfft(np.fft.rfft(seg, nfft, axis=1) * tf[None, :], nfft, axis=1)[:, :2 * r + 1]
        c1 = np.concatenate([np.zeros((len(part), 1)), np.cumsum(seg, axis=1)], axis=1)
        c2 = np.concatenate([np.zeros((len(part), 1)), np.cumsum(seg ** 2, axis=1)], axis=1)
        mean = (c1[:, n:n + 2 * r + 1] - c1[:, :2 * r + 1]) / n
        energy = np.maximum(c2[:, n:n + 2 * r + 1] - c2[:, :2 * r + 1] - n * mean ** 2, 1e-20)
        ncc = num / (tn * np.sqrt(energy))
        k = ncc.argmax(axis=1)
        rows = np.arange(len(part))
        frac = np.zeros(len(part))
        inner = (k > 0) & (k < 2 * r)
        y0, y1, y2 = ncc[rows, np.maximum(k - 1, 0)], ncc[rows, k], ncc[rows, np.minimum(k + 1, 2 * r)]
        den = y0 - 2 * y1 + y2
        good = inner & (den < 0)
        frac[good] = 0.5 * (y0[good] - y2[good]) / den[good]
        lags[part] = (k + frac - r) / rate
        score[part] = y1
    return lags, score


def _rise_onset(env, k0, top_span, ms):
    """Sub-sample index ATTACK_SHARE of the way up the rise at k0: from the
    lowest level in the 15 ms before it to its peak within top_span samples
    after it. None when the rise is not clear."""
    top = k0 + int(np.argmax(env[k0:k0 + top_span + 1]))
    floor = float(env[max(0, k0 - int(15 * ms)):k0 + 1].min())
    if env[top] < 1.2 * max(floor, 1e-12):
        return None
    thr = floor + ATTACK_SHARE * (env[top] - floor)
    k = top
    while k > 1 and env[k - 1] >= thr:
        k -= 1
    return k - 1 + (thr - env[k - 1]) / max(env[k] - env[k - 1], 1e-20)


def _template_attack(audio, times, sample_rate):
    """(seconds from the beat to the attack of the track's average hit, how
    strong that hit's rise is: the summed dB rise of the bands that carry
    sound there, doubt). The
    sound around the beats is averaged (aligned, so only what comes with
    every beat stays) and split in ATTACK_BANDS. The hit is where the bands
    jump together the most (the sum of each band's level rise in dB, 8 ms
    after against 15 ms before), weighted towards the beat (the tracker is
    within a few tens of ms of the hit; further out lie the 16th notes); the
    attack is ATTACK_SHARE of the way up the rise of the loudest band among
    those that jump nearly the most (ATTACK_BAND_TIE). Third: the doubt (s),
    how far another band, as good by rise and loudness, puts the start.
    (None, 0.0, 0.0) without a clear rise."""
    w = int((ATTACK_WINDOW + 0.03) * sample_rate)
    audio = np.asarray(audio, dtype=np.float64)
    c = np.round(np.asarray(times) * sample_rate).astype(int)
    c = c[(c - w >= 0) & (c + w <= len(audio))]
    if len(c) < 8:
        return None, 0.0, 0.0
    avg = np.zeros(2 * w)
    for b in range(0, len(c), 256):
        avg += audio[c[b:b + 256, None] + np.arange(-w, w)[None, :]].sum(axis=0)
    avg /= len(c)
    ms = sample_rate / 1000.0
    nfft = 1 << int(np.ceil(np.log2(4 * w)))
    f = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    spec = np.fft.rfft(avg, nfft)
    k2 = max(1, int(2 * ms))
    after, before = int(8 * ms), int(15 * ms)
    lo, hi = int(w - ATTACK_WINDOW * sample_rate), int(w + ATTACK_WINDOW * sample_rate)
    idx = np.arange(lo, hi)
    envs, rises, energy = [], [], []
    for low, high in ATTACK_BANDS:
        band = np.fft.irfft(spec * ((f >= low) & (f < high)), nfft)[:2 * w]
        env = np.convolve(_envelope(band)[0], np.ones(k2) / k2, mode="same")
        cs = np.concatenate(([0.0], np.cumsum(env ** 2)))
        e_after = (cs[idx + after] - cs[idx]) / after
        e_before = (cs[idx] - cs[idx - before]) / before
        rises.append(np.maximum(10 * np.log10((e_after + 1e-20) / (e_before + 1e-20)), 0.0))
        envs.append(env)
        energy.append(e_after)
    rises = np.array(rises)
    t = (idx - w) / sample_rate
    score = rises.sum(axis=0) * np.exp(-0.5 * (t / ATTACK_PRIOR) ** 2)
    p = int(np.argmax(score))
    if score[p] <= 0:
        return None, 0.0, 0.0
    # its strength: the bands' dB rises together (a hit jumps in all of them;
    # a bass swell only in the low band), leaving out a band that holds less
    # than ATTACK_BAND_SHARE of the sound there (a rise out of near silence)
    e = np.array(energy)[:, p]
    counts = e >= ATTACK_BAND_SHARE * max(float(e.sum()), 1e-20)
    strength = float((rises[:, p] * counts).sum())
    # which band times it: of the bands that rise nearly as much as the most
    # (ATTACK_BAND_TIE), the loudest. Not simply the one that rises most: a
    # kick whose click and mid jump by the same dB but start 4 ms apart would
    # put the attack on either by a tenth of a dB, depending on which beats
    # were averaged; their loudness rarely ties
    top = float(rises[:, p].max())
    tied = [b for b in range(len(envs)) if rises[b, p] >= ATTACK_BAND_TIE * top]
    tied.sort(key=lambda b: -e[b])
    starts = {}
    for b in tied:
        o = _rise_onset(envs[b], lo + p, after, ms)
        if o is not None:
            starts[b] = (o - w) / sample_rate + ATTACK_BAND_LEAD[b]
    if tied[0] not in starts:
        return None, 0.0, 0.0
    onset = starts[tied[0]]
    # doubt: a band as good by both measures that starts elsewhere
    doubt = max([abs(starts[b] - onset) for b in tied[1:]
                 if b in starts and e[b] >= ATTACK_BAND_TIE * e[tied[0]]] or [0.0])
    return onset, strength, doubt


def _fill_gaps(grid, anchored, edge=GRID_EDGE):
    """Beats with no matched beat near them (an intro or breakdown without the
    track's hit): between two anchored stretches the grid is interpolated over
    beat index; before the first and after the last it goes on at the tempo of
    the nearest GRID_EDGE anchored beats (a track keeps its tempo; the
    tracker's beats there are guesses)."""
    grid = grid.copy()
    a = np.nonzero(anchored)[0]
    if not len(a):
        return grid
    idx = np.arange(len(grid))
    inner = (idx > a[0]) & (idx < a[-1]) & ~anchored
    grid[inner] = np.interp(idx[inner], a, grid[a])
    for ends, side in ((a[:edge], idx < a[0]), (a[-edge:], idx > a[-1])):
        if side.any() and len(ends) >= 2:     # (one anchor only: the tracker's beats stay)
            slope, icpt = np.polyfit(ends, grid[ends], 1)
            grid[side] = icpt + slope * idx[side]
    return grid


def _settled_attack(audio, times, sample_rate):
    """(attack, spread): the template's attack, chosen so it does not depend
    on where the tracker happened to put the beat. From each of ATTACK_STARTS
    around the beat the template is re-centred on its attack until that stays
    put (the hit picked near the beat is also the hit picked near itself); of
    the hits found that way the one with the strongest rise wins (a softer
    hit next to the kick can be such a resting point too). A start that keeps
    stepping between two places close together (two bands timing the same
    hit) rests between them instead of being dropped: dropping it once left
    only a faint hit 60 ms away to win. spread (s): how far a nearly as
    strong one (ATTACK_RIVAL) lies within ATTACK_WINDOW, or the template's
    own doubt about the winner (_template_attack), the larger. (None, None)
    when nothing settles."""
    times = np.asarray(times, dtype=float)
    found = []
    for start in ATTACK_STARTS:
        total, seen = start, []
        for _ in range(ATTACK_STEPS):
            step, strength, doubt = _template_attack(audio, times + total, sample_rate)
            if step is None:
                break
            total += step
            seen.append((total, strength, doubt))
            if abs(step) < ATTACK_SETTLED:
                found.append((strength, total, doubt))
                break
        else:
            if len(seen) >= 2 and abs(seen[-1][0] - seen[-2][0]) <= ATTACK_OSCILLATION:
                (t1, s1, d1), (t2, s2, d2) = seen[-2], seen[-1]
                found.append((min(s1, s2), 0.5 * (t1 + t2), max(d1, d2, 0.5 * abs(t1 - t2))))
    if not found:
        return None, None
    best, attack, doubt = max(found)
    spread = max([abs(t - attack) for s_, t, _d in found
                  if s_ >= ATTACK_RIVAL * best and abs(t - attack) <= ATTACK_WINDOW] or [0.0])
    return attack, max(spread, doubt)


def fit_grid(beats, kicks, match, half=GRID_HALF, edge=GRID_EDGE):
    """(grid, residual): beat times from a robust local parabola over beat index
    through the matched positions (`kicks`, NaN where none): tempo and phase
    fitted together over GRID_HALF beats either side, tricube weights,
    bisquare rounds so a stray hit cannot pull it. Only matched beats steer
    it; where they cover little of the window the curve is held straight, and
    beats with nothing matched near them are filled in by _fill_gaps.
    residual = position - grid."""
    beats = np.asarray(beats, dtype=float)
    kicks = np.asarray(kicks, dtype=float)
    n = len(beats)
    if n == 0:
        return beats, beats
    clear = np.isfinite(kicks)
    if not clear.any():
        return beats.copy(), np.full(n, np.nan)
    bias = float(np.median(kicks[clear] - beats[clear]))
    y = np.where(clear, kicks, beats + bias)
    base = np.where(clear, np.clip((np.asarray(match) - MATCH_MIN) / (1 - MATCH_MIN), 0.05, 1.0), 0.0)
    robust = np.ones(n)
    idx = np.arange(n)
    grid = y.copy()
    for _ in range(4):
        S = np.zeros((n, 5))
        R = np.zeros((n, 3))
        cover, full = np.zeros(n), np.zeros(n)       # matched (kept) beats' share of the window
        for o in range(-half, half + 1):
            j = idx + o
            ok = (j >= 0) & (j < n)
            jj = np.clip(j, 0, n - 1)
            tri = np.where(ok, (1 - (abs(o) / (half + 1.0)) ** 3) ** 3, 0.0)
            w = tri * base[jj] * robust[jj]
            # around the beat's own value and in window units, so the sums stay small numbers
            d = np.where(ok, y[jj] - y, 0.0)
            u = o / float(half)
            S += w[:, None] * u ** np.arange(5)[None, :]
            R += (w * d)[:, None] * u ** np.arange(3)[None, :]
            cover += np.where(clear[jj] & (robust[jj] > 0), tri, 0.0)
            full += tri
        share = cover / full
        M = np.stack([S[:, 0:3], S[:, 1:4], S[:, 2:5]], axis=1)
        # a parabola (a tempo that wanders is followed without lag), held to a
        # straight line where matched beats cover little of the window (a
        # breakdown edge), so it cannot swing out of it
        hold = 0.001 + 5.0 * np.clip(0.8 - share, 0.0, 1.0) ** 2
        scale0 = np.maximum(S[:, 0], 1e-12)
        M += (np.array([0.0, 0.0, 1.0])[None, :] * (hold * scale0)[:, None])[:, None, :] * np.eye(3)[None] \
            + (1e-9 * scale0)[:, None, None] * np.eye(3)[None]
        sol = np.linalg.solve(M, R[:, :, None])[:, :, 0]
        anchored = share >= GRID_MIN_COVER
        grid = _fill_gaps(np.where(anchored, y + sol[:, 0], y), anchored, edge)
        r = y - grid
        scale = max(0.0005, 1.4826 * float(np.median(np.abs(r[clear]))))
        u = r / (6 * scale)
        robust = np.where(clear, np.where(np.abs(u) < 1, (1 - u ** 2) ** 2, 0.0), 0.0)
        if not (robust > 0).any():
            robust = clear.astype(float)
    grid = np.maximum.accumulate(grid)
    return grid, np.where(clear, kicks - grid, np.nan)


def _stretches(residual, span=16, least=8):
    """(first beat, median residual in s) of every span-beat stretch (half
    overlapping) with at least `least` matched beats."""
    r = np.asarray(residual, dtype=float)
    out = []
    for i in range(0, max(1, len(r) - span + 1), span // 2):
        part = r[i:i + span]
        part = part[np.isfinite(part)]
        if len(part) >= least:
            out.append((i, float(np.median(part))))
    return out


def local_error_ms(residual, span=16, least=8):
    """The worst stretch: the largest |median residual| (ms) over any span
    beats with at least `least` matched beats. A stretch of real hits the
    grid misses (a part on its own timing) shows here even when the track's
    90th percentile is tiny. 0.0 without such a stretch."""
    return max([abs(m) * 1000.0 for _i, m in _stretches(residual, span, least)] or [0.0])


def off_spans(times, residual, span=16, least=8):
    """[[start s, end s, median ms], ...]: the parts of the track where the
    matched hits sit more than GRID_TOLERANCE off the grid (+ = the grid
    late), overlapping stretches merged. Mixing there is not to the ms."""
    times = np.asarray(times, dtype=float)
    out = []
    for i, m in _stretches(residual, span, least):
        if abs(m) <= GRID_TOLERANCE:
            continue
        j = min(i + span, len(times)) - 1
        if out and i <= out[-1][3]:
            out[-1][1], out[-1][3] = float(times[j]), j
            out[-1][2].append(m)
        else:
            out.append([float(times[i]), float(times[j]), [m], j])
    return [[round(a, 2), round(b, 2), round(-float(np.median(ms)) * 1000.0, 1)] for a, b, ms, _j in out]


def _stretch_attack(audio, positions, matched, group, sample_rate, grid=None):
    """(attack, spread) over the track: _settled_attack on all matched units,
    then re-measured on each ATTACK_STRETCH beats (16 units at least) on
    their own (one re-centring from the track's attack), at the matched
    places and, where a unit did not match, at the fitted grid (`grid`): a
    part with another sound that the template does not match still has its
    hits where the grid is laid. The attack is the median of the stretches (a
    section with another hit, or a choice between two bands that flips with
    the beats averaged, cannot steer it); spread adds how far the hit
    strays from it for two stretches running to _settled_attack's spread. Stretches whose hit is
    much weaker than the track's (a breakdown, ATTACK_STRETCH_WEAK) do not
    count. With fewer than 3 stretches the track's own attack stands."""
    if matched.sum() < 8:
        return None, None
    attack, spread = _settled_attack(audio, positions[matched], sample_rate)
    if attack is None:
        return None, None
    _step, strength, _doubt = _template_attack(audio, positions[matched] + attack, sample_rate)
    times = positions if grid is None else np.where(matched, positions, grid)
    size = max(16, ATTACK_STRETCH // group)       # bars: 16 of them (the average needs 8 hits)
    local = []
    for i in range(0, len(times), size):
        part = times[i:i + size]
        part = part[np.isfinite(part)]
        if len(part) < max(8, size // 2):
            continue
        step, s_, _d = _template_attack(audio, part + attack, sample_rate)
        if step is not None and s_ >= ATTACK_STRETCH_WEAK * strength and abs(step) <= ATTACK_WINDOW:
            local.append((i // size, attack + step))
    if len(local) < 3:
        return attack, spread
    middle = float(np.median([a for _k, a in local]))
    # how far the hit strays for two stretches running (64 beats): one odd
    # stretch (the track's last beats, past its end) is not a part on other timing
    stray = [min(abs(a - middle), abs(b - middle)) for (k, a), (k2, b) in zip(local, local[1:]) if k2 == k + 1]
    return middle, max([spread] + stray)


def fit_to_sound(beats, audio, sample_rate=SAMPLE_RATE, group=1):
    """The rounds of lock_grid, without its verdict: a dict with grid (fitted,
    at the template's zero), positions (each unit's matched place, NaN where
    it does not match), score, residual (positions - grid), template, pre,
    rate (of the template), attack (s from the zero to the hit, or None),
    attack_spread, group and beat_grid (grid spread back over every beat);
    None when too few units match. dj.kicktime measures with it.
    group=1: the unit is a beat, the template the track's average beat.
    group=BAR_GROUP: the unit is a bar (every group-th beat starts one) and
    the template the track's average bar, kick, snare, swing and all: music
    whose beats differ (hip hop's kick and backbeat, a shuffle, a soft kick
    under a loud groove) still repeats bar by bar. The beats inside a bar
    are spread evenly between its fitted start and the next."""
    beats = np.asarray(beats, dtype=float)
    if group > 1:
        grid = beats[::group]
        pre_share, len_share, half, least_units = LOCK_PRE / group, 1.0, max(4, GRID_HALF // group), 16
    else:
        grid = beats
        pre_share, len_share, half, least_units = LOCK_PRE, LOCK_LEN, GRID_HALF, 32
    if len(grid) < least_units:
        return None
    x = _lowpass_resample(audio, sample_rate, LOCK_RATE)
    rate = sample_rate / max(1, int(round(sample_rate / LOCK_RATE)))
    score = np.ones(len(grid))
    least = -1.0
    for round_, reach in enumerate(LOCK_REACH):
        period = float(np.median(np.diff(grid)))
        pre, n = int(pre_share * period * rate), int(len_share * period * rate)
        starts = np.round(grid * rate).astype(int) - pre
        use = (starts >= 0) & (starts + n <= len(x)) & (score >= least)
        if use.sum() < least_units // 2:
            return None
        weights = np.clip(score[use], 0.05, 1.0)
        template = np.zeros(n)
        idx = np.nonzero(use)[0]
        for b in range(0, len(idx), 256):
            part = idx[b:b + 256]
            template += (x[starts[part][:, None] + np.arange(n)[None, :]] * weights[b:b + 256, None]).sum(axis=0)
        template /= weights.sum()
        before = grid
        lags, score = _match_beats(x, rate, grid, template, pre, reach)
        # a first template from a jittery grid is blurred, so its matches score
        # low everywhere: early rounds take the better part of the beats, the
        # last round only real matches
        last = round_ == len(LOCK_REACH) - 1
        least = MATCH_MIN if last else min(MATCH_MIN, max(0.15, float(np.percentile(score[np.isfinite(lags)], 40))))
        matched = np.isfinite(lags) & (score >= least)
        if matched.mean() < LOCK_SHARE_MIN:
            return None
        positions = np.where(matched, before + np.nan_to_num(lags), np.nan)
        grid, residual = fit_grid(before, positions, score, half, max(2, GRID_EDGE // group))
    matched = np.isfinite(residual)
    # the attack of the sound averaged at each unit's own matched place, not
    # at the smooth grid: hits scattered a few ms around the grid would
    # otherwise smear the average's rise and put the attack early
    attack, spread = _stretch_attack(audio, positions, matched, group, sample_rate, grid)
    return {"grid": grid, "positions": positions, "score": score, "residual": residual,
            "template": template, "pre": pre, "rate": rate, "attack": attack, "attack_spread": spread,
            "group": group, "beat_grid": grid if group == 1 else _spread_bars(grid, len(beats), group)}


def _spread_bars(bars, n_beats, group):
    """Beat times from bar starts (beat i*group starts bar i): evenly spaced
    inside each bar, and on at the tempo of the nearest bars past either end."""
    k = np.arange(len(bars)) * group
    idx = np.arange(n_beats)
    out = np.interp(idx, k, bars)
    for ends, side in ((slice(0, 4), idx < k[0]), (slice(-4, None), idx > k[-1])):
        if side.any() and len(bars) >= 2:
            slope, icpt = np.polyfit(k[ends], bars[ends], 1)
            out[side] = icpt + slope * idx[side]
    return out


def straight_beats(beats, audio, sample_rate=SAMPLE_RATE):
    """A constant-tempo grid over the span of `beats`, its period and phase
    folded out of the sound's onsets (the onset envelope summed modulo the
    period, sharpest fold wins, searched within STRAIGHT_RANGE of the beats'
    median spacing). For tracks whose tracker beats jitter too much to build
    a template from (20 ms frames, +-100 ms phase slips) while the music
    keeps one tempo. None when no period folds clearly (STRAIGHT_MIN_PEAK)."""
    beats = np.asarray(beats, dtype=float)
    if len(beats) < 32:
        return None
    x = _lowpass_resample(audio, sample_rate, LOCK_RATE)
    hop = max(1, int(round(LOCK_RATE / 1000.0)))
    fr = LOCK_RATE / hop
    e = np.sqrt(np.convolve(x * x, np.ones(4 * hop) / (4 * hop), mode="same")[::hop]) + 1e-9
    flux = np.maximum(np.diff(np.log(e), prepend=np.log(e[0])), 0.0)
    flux = np.convolve(flux, np.ones(5) / 5, mode="same")
    lo, hi = max(0, int(beats[0] * fr)), min(len(flux), int(beats[-1] * fr))
    if hi - lo < 16 * fr:
        return None
    t = np.arange(lo, hi) / fr
    w = flux[lo:hi]
    p0 = float(np.median(np.diff(beats)))

    def fold(period):
        bins = max(8, int(round(period * 1000)))
        h = np.bincount((np.mod(t, period) / period * bins).astype(int) % bins, weights=w, minlength=bins)
        h = np.convolve(np.concatenate([h[-3:], h, h[:3]]), np.ones(7) / 7, mode="same")[3:-3]
        k = int(np.argmax(h))
        return h[k] / max(float(h.mean()), 1e-12), (k + 0.5) / bins * period

    best = None
    for step, span in ((0.0002, STRAIGHT_RANGE * p0), (0.00001, 0.0003)):
        centre = p0 if best is None else best[2]
        for period in np.arange(centre - span, centre + span + step / 2, step):
            peak, phase = fold(period)
            if best is None or peak > best[0]:
                best = (peak, phase, period)
    peak, phase, period = best
    if peak < STRAIGHT_MIN_PEAK:
        return None
    k = np.arange(int(np.round((beats[0] - phase) / period)), int(np.round((beats[-1] - phase) / period)) + 1)
    return phase + k * period


def settle_ms(grid, audio, sample_rate=SAMPLE_RATE):
    """How far (ms) a locked grid moves when it is fitted to the sound again beat by beat
    (about 0 for a settled lock), or None when the beats cannot be matched."""
    fit = fit_to_sound(grid, audio, sample_rate, 1)
    if fit is None or fit["attack"] is None:
        return None
    return abs(float(fit["attack"])) * 1000


def lock_grid(beats, audio, sample_rate=SAMPLE_RATE):
    """(beats, stats), or (None, stats) when no lock holds. Tried in turn:
    the tracker's beats matched beat by beat (the track's average beat), then
    bar by bar (its average bar, fit_to_sound group BAR_GROUP: hip hop,
    shuffles, soft kicks); then the same on a straight grid folded from the
    onsets (straight_beats) when the tracker's beats are too rough to start
    from. Each at LOCK_GROUPS: a beat, a bar, two bars (patterns that
    repeat every other bar). The first attempt whose matching units sit
    within LOCK_MAX_ERROR_MS (90th percentile) wins. No looser tier: on
    loosely played music the fitted grid drifts several ms from the hits
    while its residuals still look small. The returned beats can then differ
    in number from `beats`.
    stats: grid_lock ("beat", "bar" or "8 beats"), grid_source ("tracker" or "onsets"),
    grid_confidence (share of the units, beats or bars, matching within
    GRID_TOLERANCE of the grid), grid_error_ms (the largest of: the matching
    units' 90th percentile distance to the grid; the worst 16-beat stretch's
    median, so a part on other timing cannot hide behind the rest; the doubt
    about where the hit starts, fit_to_sound's attack_spread) and
    grid_off_spans (off_spans: where the hits sit more than GRID_TOLERANCE
    off). The lock is refused on the track-wide numbers only: one bad
    stretch does not throw away a grid that holds everywhere else."""
    none = {"grid_confidence": 0.0, "grid_error_ms": None, "grid_off_spans": None, "grid_lock": None,
            "grid_source": None, "grid_ambiguous_ms": None}
    sources = (("tracker", lambda: np.asarray(beats, dtype=float)),
               ("onsets", lambda: straight_beats(beats, audio, sample_rate)))
    for source, make in sources:
        start = make()
        if start is None:
            continue
        for group in LOCK_GROUPS:
            fit = fit_to_sound(start, audio, sample_rate, group)
            if fit is None or fit["attack"] is None:
                continue
            residual = fit["residual"]
            matched = np.isfinite(residual)
            p90 = float(np.percentile(np.abs(residual[matched]), 90)) * 1000
            confidence = float(np.mean(matched & (np.abs(np.nan_to_num(residual, nan=1.0)) <= GRID_TOLERANCE)))
            if confidence < LOCK_MIN_CONFIDENCE or p90 > LOCK_MAX_ERROR_MS:
                continue
            span, least = max(2, 16 // group), max(2, 8 // group)
            units = np.maximum.accumulate(fit["grid"] + fit["attack"])
            grid = np.maximum.accumulate(fit["beat_grid"] + fit["attack"])
            error = max(p90, local_error_ms(residual, span, least), fit["attack_spread"] * 1000)
            if group > 1:
                # the bar says where the bars are; where the beats can be
                # matched one by one too, they say how far each sits from it
                # (a bar's place averages its hits, so hits scattered around
                # the grid would leave its attack early) and the grid is theirs
                beat = fit_to_sound(grid, audio, sample_rate, 1)
                if beat is not None and beat["attack"] is not None:
                    r1 = beat["residual"][np.isfinite(beat["residual"])]
                    grid = np.maximum.accumulate(beat["beat_grid"] + beat["attack"])
                    error = max(error, float(np.percentile(np.abs(r1), 90)) * 1000,
                                local_error_ms(beat["residual"]), beat["attack_spread"] * 1000)
            # the lock must be a fixed point: fitted again beat by beat, it stays. A beat with two
            # hits the fit can take for its attack (a click, and the kick's body ~90 ms later) flips
            # from one to the other on every fit; the grid is kept (nothing better), but nothing
            # beat-matched leans on it (one such grid once flammed a whole bass swap by 89 ms)
            moved = settle_ms(grid, audio, sample_rate)
            ambiguous = moved is not None and moved > LOCK_MAX_ERROR_MS
            if ambiguous:
                confidence, error = 0.0, max(error, moved)
            return grid, {"grid_lock": {1: "beat", BAR_GROUP: "bar"}.get(group, f"{group} beats"),
                          "grid_source": source, "grid_confidence": round(confidence, 3),
                          "grid_error_ms": round(error, 1),
                          "grid_off_spans": off_spans(units, residual, span, least),
                          "grid_ambiguous_ms": round(moved, 1) if ambiguous else None}
    return None, none


def pick_phrase_offset(bar_energy):
    """Which bar (0..7) the 8-bar phrase grid starts on: (offset, confidence 0..1)."""
    bar_energy = np.asarray(bar_energy, dtype=float)
    if len(bar_energy) < 2 * BARS_PER_PHRASE:
        return 0, 0.0
    nov = _novelty(bar_energy, 4)
    scores = np.array([nov[o::BARS_PER_PHRASE].mean() for o in range(BARS_PER_PHRASE)])
    best = int(np.argmax(scores))
    # Against the median of the other offsets, not the runner-up: the bars next
    # to a real boundary always score close to it, which says nothing about doubt.
    others = np.median(np.delete(scores, best))
    peak = scores[best]
    confidence = (peak - others) / peak if peak > 1e-12 else 0.0
    return best, float(confidence)


def sections(bar_energy, phrase_bars):
    """(intro_end_bar, outro_start_bar) on phrase boundaries.

    Intro ends at the first phrase whose bars average FULL_ENERGY of the loud
    level; the outro starts at the phrase after the last such phrase. A track
    with no quiet start gets intro 0; no quiet end gets outro at the last phrase.
    """
    bar_energy = np.asarray(bar_energy, dtype=float)
    n = len(bar_energy)
    if n == 0 or not phrase_bars:
        return 0, n
    loud = np.percentile(bar_energy, 90) or 1.0
    level = bar_energy / loud
    bounds = list(phrase_bars) + [n]
    full = [level[s:e].mean() >= FULL_ENERGY for s, e in zip(bounds[:-1], bounds[1:]) if e > s]
    if not any(full):
        return 0, phrase_bars[-1]
    first = full.index(True)
    last = len(full) - 1 - full[::-1].index(True)
    intro_end = phrase_bars[first] if first > 0 else 0
    outro_start = bounds[last + 1] if last + 1 < len(phrase_bars) else phrase_bars[-1]
    return intro_end, outro_start


def build_grid(beats, downbeats, beat_energy, duration, frames=None, low_frames=None, onsets=None,
               audio=None, sample_rate=SAMPLE_RATE):
    """Everything on top of the beat grid. Pure numpy.

    beats / downbeats: times in seconds from the tracker. beat_energy: mean
    energy from each beat to the next. frames: (times, rms) of the signal, to
    measure the energy of beats the repair puts back. low_frames: (times, rms)
    of the low band (kick and bass): its lifts vote for bar one. onsets: (rate,
    envelope) from onset_envelope, to place the beats below the 20 ms frame.
    audio: the mono signal, to fit the beats to the sound (lock_grid); a
    track with too few clear kicks falls back to onsets.

    The beats are repaired as the player repairs them (repair_beats); 4/4 music
    then gets a downbeat on every 4th beat (regular_downbeat_indices), and
    downbeat_confidence says how many model downbeats agree with that grid.
    """
    raw = np.asarray(beats, dtype=float)
    beat_energy = np.asarray(beat_energy, dtype=float)
    beats = np.asarray(repair_beats(raw), dtype=float) if len(raw) >= 4 else raw
    if len(beats) != len(raw) or not np.allclose(beats, raw):
        if frames is not None:
            beat_energy = per_beat_energy(beats, frames[0], frames[1], duration)
        elif len(beat_energy) == len(raw) and len(raw):
            # each repaired beat takes the energy of the analysed beat it falls in
            beat_energy = beat_energy[np.clip(np.searchsorted(raw, beats + 1e-6) - 1, 0, len(raw) - 1)]
    evidence = beat_energy
    if low_frames is not None and len(low_frames[0]):
        evidence = per_beat_energy(beats, low_frames[0], low_frames[1], duration)
    idx, regular = regular_downbeat_indices(beats, downbeats, evidence)
    locked, kick_stats = (lock_grid(beats, audio, sample_rate) if audio is not None
                          else (None, {"grid_confidence": None, "grid_error_ms": None, "grid_off_spans": None,
                                       "grid_lock": None, "grid_source": None, "grid_ambiguous_ms": None}))
    if locked is not None and len(locked) != len(beats):
        # a grid folded from the onsets: other beats, so the bars and the
        # energy per beat are carried over by time
        downs = beats[idx] if len(idx) else np.array([])
        beat_energy = beat_energy[np.clip(np.searchsorted(beats, locked + 1e-6) - 1, 0, len(beats) - 1)] \
            if len(beat_energy) == len(beats) else beat_energy
        idx = np.unique([_nearest_index(locked, float(d)) for d in downs]).astype(int) if len(downs) else idx
        beats = locked
    elif locked is not None:
        beats = locked
    elif onsets is not None:
        beats = refine_beats(beats, onsets)
    downbeats = beats[idx] if len(idx) else np.array([])
    ends = np.append(idx[1:], min(len(beats), idx[-1] + BEATS_PER_BAR)) if len(idx) else []
    bar_energy = np.array([beat_energy[a:b].mean() if b > a else 0.0 for a, b in zip(idx, ends)])

    offset, phrase_conf = pick_phrase_offset(bar_energy)
    phrase_bars = list(range(offset, len(bar_energy), BARS_PER_PHRASE))
    if offset and phrase_bars and phrase_bars[0] != 0:
        phrase_bars = [0] + phrase_bars          # bar 0 is always a usable start
    intro_bar, outro_bar = sections(bar_energy, phrase_bars)

    def bar_time(bar):
        if len(downbeats) == 0:
            return 0.0
        return float(downbeats[bar]) if bar < len(downbeats) else float(duration)

    # Mix out where the outro starts, but leave at least 8 bars to blend over;
    # fall back to the last phrase start that does.
    bar_seconds = float(np.median(np.diff(downbeats))) if len(downbeats) > 1 else 0.0
    mix_out_bar = outro_bar
    while mix_out_bar > 0 and len(bar_energy) - mix_out_bar < BARS_PER_PHRASE:
        earlier = [b for b in phrase_bars if b < mix_out_bar]
        if not earlier:
            break
        mix_out_bar = earlier[-1]

    peak = np.percentile(bar_energy, 90) if len(bar_energy) else 0.0
    return {
        "bpm": round(tempo_from_beats(beats), 3),
        "downbeat_confidence": round(regular, 3),
        # how far the beats can be trusted to sit on the kicks: 0 = not locked
        # (onset refinement as in v2), None = no audio given
        "grid_confidence": kick_stats["grid_confidence"],
        "grid_error_ms": kick_stats["grid_error_ms"],
        "grid_off_spans": kick_stats["grid_off_spans"],
        "grid_lock": kick_stats["grid_lock"],
        "grid_source": kick_stats["grid_source"],
        "grid_ambiguous_ms": kick_stats.get("grid_ambiguous_ms"),
        "phrase_offset": offset,
        "phrase_confidence": round(phrase_conf, 3),
        "beats": [round(float(t), 4) for t in beats],
        "downbeats": [round(float(t), 4) for t in downbeats],
        "phrases": [round(bar_time(b), 4) for b in phrase_bars],
        "bar_seconds": round(bar_seconds, 3),
        "bar_energy": [round(float(e / peak), 3) if peak else 0.0 for e in bar_energy],
        "intro_end": round(bar_time(intro_bar), 4),
        "outro_start": round(bar_time(outro_bar), 4),
        "mix_in": round(bar_time(0), 4),
        "mix_out": round(bar_time(mix_out_bar), 4),
    }


# ── signal → per-beat energy ─────────────────────────────────────────────
_FEATURE_SR = SAMPLE_RATE // 4     # 11025 Hz is plenty for an energy curve
_FRAME, _HOP = 1024, 256


def frame_rms(audio, sample_rate=SAMPLE_RATE):
    """(frame_times, rms) at ~23 ms resolution."""
    audio = np.asarray(audio, dtype=np.float32)
    factor = max(1, int(round(sample_rate / _FEATURE_SR)))
    usable = len(audio) // factor * factor
    x = audio[:usable].reshape(-1, factor).mean(axis=1) if factor > 1 else audio
    rate = sample_rate / factor
    if len(x) < _FRAME:
        return np.zeros(0), np.zeros(0)
    frames = np.lib.stride_tricks.sliding_window_view(x, _FRAME)[::_HOP]
    rms = np.empty(len(frames))
    for start in range(0, len(frames), 4096):
        chunk = frames[start:start + 4096].astype(np.float64)
        rms[start:start + len(chunk)] = np.sqrt((chunk ** 2).mean(axis=1))
    times = (np.arange(len(frames)) * _HOP + _FRAME / 2) / rate
    return times, rms


def per_beat_energy(beats, times, rms, duration):
    """Mean rms from each beat to the next."""
    beats = np.asarray(beats, dtype=float)
    ends = np.append(beats[1:], duration)
    out = np.zeros(len(beats))
    for i, (start, end) in enumerate(zip(beats, ends)):
        span = (times >= start) & (times < end)
        out[i] = rms[span].mean() if span.any() else 0.0
    return out


# ── re-lock a stored analysis ───────────────────────────────────────────
REGRID_FROM = (2, 3, 4, 5, 6)         # stored versions whose beats only need lock_grid to become current


def regrid(data, audio, sample_rate=SAMPLE_RATE):
    """A stored REGRID_FROM analysis brought to this version without the beat
    tracker: its beats locked to the kicks, and every time that sits on a beat
    (downbeats, phrases, sections, mix points) moved with its beat. Bars,
    phrases, key and energy stay as they were: only the timing changes.
    About a tenth of the time of a full analysis."""
    old = np.asarray(data.get("beats") or [], dtype=float)
    locked, stats = lock_grid(old, audio, sample_rate) if len(old) >= 16 else (None, {
        "grid_confidence": 0.0, "grid_error_ms": None, "grid_off_spans": None, "grid_lock": None,
        "grid_source": None, "grid_ambiguous_ms": None})
    out = {**data, **stats, "version": ANALYSIS_VERSION}
    if locked is None:
        return bands.add_bands(out, audio, sample_rate)

    same = len(locked) == len(old)
    half = 0.5 * float(np.median(np.diff(locked))) if len(locked) > 1 else 0.0

    def move(t):
        i = _nearest_index(old, float(t))
        if abs(old[i] - t) >= 0.002:
            return t                                     # not on a beat: the track's end
        if same:
            return round(float(locked[i]), 4)
        j = _nearest_index(locked, float(t))             # a grid folded from the onsets: by time
        return round(float(locked[j]), 4) if abs(locked[j] - t) <= half else t

    out["beats"] = [round(float(t), 4) for t in locked]
    for key in ("downbeats", "phrases"):
        out[key] = sorted(set(move(t) for t in data.get(key) or []))
    for key in ("intro_end", "outro_start", "mix_in", "mix_out"):
        if data.get(key) is not None:
            out[key] = move(data[key])
    out["bpm"] = round(tempo_from_beats(locked), 3)
    downs = np.asarray(out["downbeats"], dtype=float)
    if len(downs) > 1:
        out["bar_seconds"] = round(float(np.median(np.diff(downs))), 3)
    return bands.add_bands(out, audio, sample_rate)      # the level model's per-beat bands, on the new beats


# ── the whole track ──────────────────────────────────────────────────────
def grid_of_signal(audio, beats, downbeats, sample_rate=SAMPLE_RATE):
    """build_grid with everything it measures from the signal. Needs essentia."""
    import essentia.standard as es

    audio = np.asarray(audio, dtype=np.float32)
    duration = len(audio) / float(sample_rate)
    times, rms = frame_rms(audio, sample_rate)
    low = es.LowPass(cutoffFrequency=LOW_BAND_HZ, sampleRate=sample_rate)(audio)
    return build_grid(beats, downbeats, per_beat_energy(beats, times, rms, duration), duration,
                      frames=(times, rms), low_frames=frame_rms(low, sample_rate),
                      onsets=onset_envelope(audio, sample_rate),       # full band: no filter delay
                      audio=audio, sample_rate=sample_rate)


def analyze_signal(audio, tracker, sample_rate=SAMPLE_RATE):
    """Full analysis of a mono float signal at 44.1 kHz. `tracker` maps a
    22050 Hz signal to (beats, downbeats), normally dj.beats.BeatThis. Needs essentia."""
    import essentia.standard as es

    audio = np.asarray(audio, dtype=np.float32)
    duration = len(audio) / float(sample_rate)
    half = es.Resample(inputSampleRate=sample_rate, outputSampleRate=sample_rate // 2)(audio)
    beats, downbeats = tracker(half)
    key, scale, key_strength = es.KeyExtractor(profileType="edma", sampleRate=sample_rate)(audio)
    danceability, _ = es.Danceability(sampleRate=sample_rate)(audio)
    replay_gain = es.ReplayGain(sampleRate=sample_rate)(audio)

    grid = grid_of_signal(audio, beats, downbeats, sample_rate)
    times, rms = frame_rms(audio, sample_rate)
    loud_rms = float(np.percentile(rms, 90)) if len(rms) else 0.0
    k_db, low_db = bands.beat_bands(audio, sample_rate, grid.get("beats") or [])
    return {
        "version": ANALYSIS_VERSION,
        "beat_tracker": getattr(tracker, "name", "custom"),
        "duration": round(duration, 3),
        "key": key,
        "scale": scale,
        "camelot": camelot(key, scale),
        "key_strength": round(float(key_strength), 3),
        "danceability": round(float(danceability), 3),
        "replay_gain": round(float(replay_gain), 2),
        # dBFS of the loud part: comparable between tracks, used for the energy curve of a set
        "energy": round(float(20 * np.log10(loud_rms)) if loud_rms > 0 else -120.0, 2),
        **grid,
        "beat_k_db": k_db,        # per-beat loudness for the level model (dj/bands.py)
        "beat_low_db": low_db,
    }


class Analyzer:
    """Loads the beat tracker once (download on first use) and analyses files."""

    def __init__(self, data_dir="/app/data"):
        from .beats import BeatThis, model_dir

        self.tracker = BeatThis(model_dir(data_dir))

    def __call__(self, path):
        import essentia.standard as es

        audio = es.MonoLoader(filename=path, sampleRate=SAMPLE_RATE)()
        # holes in the MP3 stream (dj/streamcheck.py): the planner leaves the track out
        return {**analyze_signal(audio, self.tracker, SAMPLE_RATE), "stream_damaged": streamcheck.check(path)}

    def regrid(self, path, data):
        """regrid() of a stored analysis of this same file."""
        import essentia.standard as es

        audio = es.MonoLoader(filename=path, sampleRate=SAMPLE_RATE)()
        return {**regrid(data, audio, SAMPLE_RATE), "stream_damaged": streamcheck.check(path)}
