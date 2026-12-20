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

ANALYSIS_VERSION = 3           # bump when results change, so the nightly step redoes them
                               # 2: beats repaired like the player does, regular 4/4 downbeats,
                               #    beats placed below the 20 ms frame (refine_beats)
                               # 3: every beat on its kick's attack (lock_to_kicks), times to 0.1 ms,
                               #    grid_confidence and grid_error_ms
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


# ── kick-locked beat grid ───────────────────────────────────────────────
# refine_beats moves whole 8-bar windows, so each beat keeps the tracker's
# 10-20 ms frame jitter, and its full-band onsets land a few ms off the kick
# depending on hats and claps. Here every beat is placed on the kick itself:
# the track's kick is learned as a template (most dance tracks use one kick
# sample), each beat's kick is found by matching that template in the kick band
# (sub-sample), and a robust local tempo fit through those kicks gives the grid.
# The kick's attack start (a quarter of the way up the kick band's envelope,
# averaged over its clearest kicks) is the moment a beat stands for.
KICK_BAND = (30.0, 160.0)      # Hz: the kick's body; hats, claps and vocals stay out
KICK_REACH = 0.05              # s: a beat's kick is looked for this far around the tracker's beat
KICK_RATE = 4410               # Hz: the kick band is matched at this rate (20x its top), sub-sample by interpolation
TEMPLATE_PRE, TEMPLATE_POST = 0.012, 0.05   # s of the template before / after the kick's steepest rise
ONSET_PRE = 0.045              # s before the steepest rise where the attack start is looked for
CLICK_HZ = 2000.0              # a kick's click (and the hats and claps on its beat) are looked for above this
CLICK_BEFORE = 0.03            # s: ... at most this long before the body's attack (further back is the hat before it)
FILTER_LEAD = 0.0017           # s the zero-phase kick band lets an attack start early (measured on synthetic kicks: 1.6-1.9)
TEMPLATE_KICKS = 64            # the clearest kicks that make the template
MATCH_MIN = 0.6                # normalised match a beat needs to count as a clear kick
KICK_LIFT = 2.0                # ... and its kick band this many times louder than just before it
ATTACK_SHARE = 0.25            # the attack starts this share of the way up the template's rise
GRID_HALF = 12                 # beats either side in the local tempo fit (about 6 bars)
KICK_SHARE_MIN = 0.15          # fewer clear kicks than this share of beats: no kick lock (refine_beats instead)
GRID_TOLERANCE = 0.005         # s: a clear kick this close to the grid counts towards grid_confidence
LOCK_MIN_CONFIDENCE = 0.5      # below this grid_confidence the kick lock is not used
LOCK_MAX_ERROR_MS = 5.0        # ... nor above this grid_error_ms


def _band_filter(n, sample_rate, band):
    """Zero-phase band-pass gains for an rfft of n samples: raised-cosine edges,
    so a kick's start is not smeared to one side."""
    f = np.fft.rfftfreq(n, 1.0 / sample_rate)
    lo, hi = band
    h = np.ones(len(f))
    rise = (f >= 0.6 * lo) & (f < lo)
    h[f < 0.6 * lo] = 0.0
    h[rise] = 0.5 - 0.5 * np.cos(np.pi * (f[rise] - 0.6 * lo) / (0.4 * lo))
    fall = (f > hi) & (f <= 1.6 * hi)
    h[fall] = 0.5 + 0.5 * np.cos(np.pi * (f[fall] - hi) / (0.6 * hi))
    h[f > 1.6 * hi] = 0.0
    return h


def _kick_band_pieces(audio, centres, sample_rate, half):
    """(pieces, step): the kick band around each centre sample at KICK_RATE,
    centre at index half*KICK_RATE. Each piece is filtered on its own (FFT,
    zero phase) with tapered ends far from the middle."""
    step = max(1, int(round(sample_rate / KICK_RATE)))
    rate = sample_rate / step
    m = int(round(half * rate))
    span = 2 * m * step + step
    pad = int(0.06 * sample_rate)               # taper zone, outside what is used
    length = span + 2 * pad
    nfft = 1 << int(np.ceil(np.log2(length)))
    h = _band_filter(nfft, sample_rate, KICK_BAND)
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(pad) / pad)
    taper = np.concatenate([ramp, np.ones(length - 2 * pad), ramp[::-1]])
    audio = np.asarray(audio, dtype=np.float64)
    out = np.zeros((len(centres), 2 * m + 1))
    for start in range(0, len(centres), 128):
        block = np.asarray(centres[start:start + 128], dtype=int)
        first = block - m * step - pad
        idx = first[:, None] + np.arange(length)[None, :]
        ok = (idx >= 0) & (idx < len(audio))
        x = np.where(ok, audio[np.clip(idx, 0, len(audio) - 1)], 0.0) * taper
        y = np.fft.irfft(np.fft.rfft(x, nfft, axis=1) * h, nfft, axis=1)[:, pad:pad + span]
        out[start:start + len(block)] = y[:, ::step][:, :2 * m + 1]
    return out, step


def _match(pieces, template, lo, hi):
    """Per piece: (position of the best normalised match of `template` with its
    start in [lo, hi), sub-sample; the match 0..1)."""
    t = template - template.mean()
    tn = np.sqrt((t ** 2).sum()) or 1.0
    n = len(t)
    pos = np.full(len(pieces), np.nan)
    score = np.zeros(len(pieces))
    for i, p in enumerate(pieces):
        seg = p[lo:hi + n - 1]
        if len(seg) < n + 2:
            continue
        num = np.correlate(seg, t, mode="valid")
        c1 = np.concatenate([[0.0], np.cumsum(seg)])
        c2 = np.concatenate([[0.0], np.cumsum(seg ** 2)])
        mean = (c1[n:] - c1[:-n]) / n
        energy = np.maximum(c2[n:] - c2[:-n] - n * mean ** 2, 1e-20)
        ncc = num / (tn * np.sqrt(energy))
        k = int(np.argmax(ncc))
        frac = 0.0
        if 0 < k < len(ncc) - 1:
            y0, y1, y2 = ncc[k - 1], ncc[k], ncc[k + 1]
            den = y0 - 2 * y1 + y2
            frac = 0.5 * (y0 - y2) / den if den < 0 else 0.0
        pos[i] = lo + k + frac
        score[i] = float(ncc[k])
    return pos, score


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


def _attack(env, rise, rate):
    """Sub-sample index where the kick's envelope (one row of _envelope) passes
    ATTACK_SHARE of the way from what plays before it to its peak, walking back
    from the peak found near `rise`. Relative to the rise, so a loud bass under
    the kick does not push it late. None without a clear rise."""
    ms = rate / 1000.0
    lo, hi = int(rise - 10 * ms), int(rise + 40 * ms)
    top = lo + int(np.argmax(env[lo:hi]))
    floor = float(np.median(env[:max(1, int(rise - 25 * ms))]))
    peak = float(env[top])
    if peak <= 1.5 * floor:
        return None
    thr = floor + ATTACK_SHARE * (peak - floor)
    k = top
    while k > 0 and env[k - 1] >= thr:
        k -= 1
    if k == 0:
        return None
    return k - 1 + (thr - env[k - 1]) / (env[k] - env[k - 1])


def _click_lead(audio, starts, sample_rate):
    """Seconds (<= 0) from the kick-band attack at `starts` back to where the
    same kicks hit above the kick band: above CLICK_HZ, averaged over the kicks
    (aligned, so only what comes with every kick stays), the steepest rise of
    its envelope within CLICK_BEFORE before the body (or 3 ms after), and its
    attack start. A layered kick's click, or a body that swells late (a
    sidechained bass coming back after the kick), would otherwise put the beat
    late. 0 without a clear hit."""
    pre, post = int((CLICK_BEFORE + 0.02) * sample_rate), int(0.02 * sample_rate)
    audio = np.asarray(audio, dtype=np.float64)
    parts = [audio[s - pre:s + post] for s in starts if s - pre >= 0 and s + post <= len(audio)]
    if len(parts) < 8:
        return 0.0
    n = pre + post
    nfft = 1 << int(np.ceil(np.log2(2 * n)))
    f = np.fft.rfftfreq(nfft, 1.0 / sample_rate)
    h = np.clip((f - 0.5 * CLICK_HZ) / (0.5 * CLICK_HZ), 0.0, 1.0)
    high = np.fft.irfft(np.fft.rfft(np.mean(parts, axis=0), nfft) * h, nfft)[:n]
    ms = sample_rate / 1000.0
    w = max(1, int(ms))
    env = np.convolve(_envelope(high)[0], np.ones(w) / w, mode="same")
    lo, hi = int(pre - CLICK_BEFORE * sample_rate), int(pre + 3 * ms)
    d3 = int(3 * ms)
    rise = env[lo + d3:hi + d3] - env[lo:hi]
    k0 = lo + int(np.argmax(rise))
    top = k0 + int(np.argmax(env[k0:k0 + 2 * d3]))
    floor = float(env[max(0, k0 - int(10 * ms)):k0 + 1].min())
    if env[top] < 2 * max(floor, 1e-12):
        return 0.0
    thr = floor + ATTACK_SHARE * (env[top] - floor)
    k = top
    while k > lo and env[k - 1] >= thr:
        k -= 1
    return min(0.0, (k - pre) / sample_rate)


def kick_times(audio, beats, sample_rate=SAMPLE_RATE):
    """(times, match): where each beat's kick starts (NaN without a clear kick)
    and how well it matches the track's kick (0..1)."""
    beats = np.asarray(beats, dtype=float)
    n = len(beats)
    nan = np.full(n, np.nan), np.zeros(n)
    if n < 16:
        return nan
    half = KICK_REACH + ONSET_PRE + TEMPLATE_POST + 0.01
    centres = np.round(beats * sample_rate).astype(int)
    pieces, step = _kick_band_pieces(audio, centres, sample_rate, half)
    rate = sample_rate / step
    mid = pieces.shape[1] // 2
    reach, pre, post, opre = (int(round(s * rate)) for s in (KICK_REACH, TEMPLATE_PRE, TEMPLATE_POST, ONSET_PRE))
    # 1. rough kick per beat: the steepest 5 ms rise of the band's envelope near the beat
    env = _envelope(pieces)
    d5 = max(1, int(round(0.005 * rate)))
    rise = env[:, mid - reach + d5:mid + reach + d5] - env[:, mid - reach:mid + reach]
    rough = mid - reach + rise.argmax(axis=1)
    strength = rise.max(axis=1)
    if not np.any(strength > 0):
        return nan
    # 2. the template: the clearest kicks, aligned on each other, averaged
    usable = (rough - pre - 2 * d5 >= 0) & (rough + post + 2 * d5 < pieces.shape[1])
    order = [i for i in np.argsort(-strength) if usable[i]][:TEMPLATE_KICKS]
    if len(order) < 16:
        return nan
    cut = lambda i, at: pieces[i, at - pre:at + post]
    template = np.median([cut(i, rough[i]) for i in order], axis=0)
    for _ in range(2):
        aligned = []
        for i in order:
            pos, _s = _match(pieces[i:i + 1], template, rough[i] - pre - 2 * d5, rough[i] - pre + 2 * d5)
            if np.isfinite(pos[0]):
                aligned.append(cut(i, int(round(pos[0])) + pre))
        if len(aligned) < 16:
            return nan
        template = np.mean(aligned, axis=0)
    # 3. every beat: where the template fits best within the reach (pos + pre = its rise)
    pos, score = _match(pieces, template, mid - reach - pre, mid + reach - pre)
    # 4. the moment a kick stands for: its attack start on the envelope of the
    #    best-matching kicks averaged (aligned, so what plays around them cancels out)
    best = [i for i in np.argsort(-score) if np.isfinite(pos[i])][:TEMPLATE_KICKS]
    longer = []
    for i in best:
        r = int(round(pos[i])) + pre
        if r - opre >= 0 and r + post <= pieces.shape[1]:
            longer.append(pieces[i, r - opre:r + post])
    onset = _attack(_envelope(np.mean(longer, axis=0))[0], opre, rate) if len(longer) >= 8 else None
    onset = (onset if onset is not None else opre) - opre          # kick-band samples from the template's rise
    shift = onset * step / sample_rate + FILTER_LEAD
    # 5. the hit above the kick band (a layered kick's click, the punch before a
    #    sidechained bass swells back): the beat is that hit, often 5-50 ms earlier
    shift += _click_lead(audio, [centres[i] + int(round((pos[i] + pre - mid) * step + shift * sample_rate))
                                 for i in best], sample_rate)
    times = beats + (pos + pre - mid) * step / sample_rate + shift
    # a clear kick also stands out: the band's envelope after its rise at least
    # KICK_LIFT times the level just before (a held bass note or pad matches any shape)
    lift = np.zeros(n)
    for i in np.nonzero(np.isfinite(pos))[0]:
        r = int(round(pos[i])) + pre
        before, after = env[i, max(0, r - pre):max(1, r - d5 // 2)], env[i, r:r + post]
        if len(before) and len(after):
            lift[i] = after.max() / max(before.min(), 1e-12)
    clear = np.isfinite(pos) & (score >= MATCH_MIN) & (lift >= KICK_LIFT)
    return np.where(clear, times, np.nan), np.where(np.isfinite(pos), score, 0.0)


def fit_grid(beats, kicks, match):
    """(grid, residual): beat times from a robust local straight line through
    the clear kicks: per beat a weighted least-squares line over beat index (a
    tempo that wanders slowly is followed), GRID_HALF beats either side,
    tricube weights, bisquare rounds so a stray hit cannot pull it. Beats with
    no kicks around them follow the tracker's beats, moved by the median kick
    offset. residual = kick - grid."""
    beats = np.asarray(beats, dtype=float)
    kicks = np.asarray(kicks, dtype=float)
    n = len(beats)
    clear = np.isfinite(kicks)
    bias = float(np.median(kicks[clear] - beats[clear])) if clear.any() else 0.0
    y = np.where(clear, kicks, beats + bias)
    base = np.where(clear, np.clip((np.asarray(match) - MATCH_MIN) / (1 - MATCH_MIN), 0.05, 1.0), 0.01)
    robust = np.ones(n)
    idx = np.arange(n)
    grid = y.copy()
    for _ in range(4):
        S = np.zeros((n, 3))
        R = np.zeros((n, 2))
        for o in range(-GRID_HALF, GRID_HALF + 1):
            j = idx + o
            ok = (j >= 0) & (j < n)
            jj = np.clip(j, 0, n - 1)
            w = np.where(ok, (1 - (abs(o) / (GRID_HALF + 1.0)) ** 3) ** 3 * base[jj] * robust[jj], 0.0)
            # around the beat's own value, so the sums stay small numbers
            d = np.where(ok, y[jj] - y, 0.0)
            S += w[:, None] * float(o) ** np.arange(3)[None, :]
            R += (w * d)[:, None] * float(o) ** np.arange(2)[None, :]
        M = np.stack([S[:, 0:2], S[:, 1:3]], axis=1)
        M += 1e-12 * np.eye(2)[None]                    # a window with no weight keeps its own value
        sol = np.linalg.solve(M, R[:, :, None])[:, :, 0]
        grid = y + sol[:, 0]
        r = y - grid
        scale = max(0.0015, 1.4826 * float(np.median(np.abs(r[clear])))) if clear.any() else 0.0015
        u = r / (6 * scale)
        # only kicks are judged: the tracker's beats in a breakdown are rough by nature
        robust = np.where(clear, np.where(np.abs(u) < 1, (1 - u ** 2) ** 2, 0.0), 1.0)
    grid = np.maximum.accumulate(grid)
    return grid, np.where(clear, kicks - grid, np.nan)


def lock_to_kicks(beats, audio, sample_rate=SAMPLE_RATE):
    """(beats, stats), or (None, stats) when the track has too few clear kicks
    or they do not sit on one grid (LOCK_MIN_CONFIDENCE, LOCK_MAX_ERROR_MS).
    stats: grid_confidence (share of beats with a clear kick within
    GRID_TOLERANCE of the grid) and grid_error_ms (90th percentile of the clear
    kicks' distance to the grid)."""
    kicks, match = kick_times(audio, beats, sample_rate)
    clear = np.isfinite(kicks)
    if len(beats) < 16 or clear.mean() < KICK_SHARE_MIN:
        return None, {"grid_confidence": 0.0, "grid_error_ms": None}
    grid, residual = fit_grid(beats, kicks, match)
    # never further from the tracker's beat than a kick can be looked for: a beat
    # that would be is a fit gone wrong, and a track with many of them is not locked
    far = np.abs(grid - np.asarray(beats, dtype=float)) > KICK_REACH + CLICK_BEFORE + 0.01
    if far.mean() > 0.01:
        return None, {"grid_confidence": 0.0, "grid_error_ms": None}
    if far.any():
        shift = float(np.median(grid - beats))
        grid = np.maximum.accumulate(np.where(far, np.asarray(beats) + shift, grid))
    r = np.abs(residual[clear])
    stats = {"grid_confidence": round(float(np.mean(clear & (np.abs(np.nan_to_num(residual, nan=1.0)) <= GRID_TOLERANCE))), 3),
             "grid_error_ms": round(float(np.percentile(r, 90)) * 1000, 1)}
    # loose kicks (live drums, swing, a kick that changes): the lock would move
    # the whole grid on weak evidence, so the track keeps the onset refinement
    if stats["grid_confidence"] < LOCK_MIN_CONFIDENCE or stats["grid_error_ms"] > LOCK_MAX_ERROR_MS:
        return None, {"grid_confidence": 0.0, "grid_error_ms": None}
    return grid, stats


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
    audio: the mono signal, to put every beat on its kick (lock_to_kicks); a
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
    locked, kick_stats = (lock_to_kicks(beats, audio, sample_rate) if audio is not None
                          else (None, {"grid_confidence": None, "grid_error_ms": None}))
    if locked is not None:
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
REGRID_FROM = (2,)             # stored versions whose beats only need lock_to_kicks to become current


def regrid(data, audio, sample_rate=SAMPLE_RATE):
    """A stored REGRID_FROM analysis brought to this version without the beat
    tracker: its beats locked to the kicks, and every time that sits on a beat
    (downbeats, phrases, sections, mix points) moved with its beat. Bars,
    phrases, key and energy stay as they were: only the timing changes.
    About a tenth of the time of a full analysis."""
    old = np.asarray(data.get("beats") or [], dtype=float)
    locked, stats = lock_to_kicks(old, audio, sample_rate) if len(old) >= 16 else (None, {
        "grid_confidence": 0.0, "grid_error_ms": None})
    out = {**data, **stats, "version": ANALYSIS_VERSION}
    if locked is None:
        return out

    def move(t):
        i = _nearest_index(old, float(t))
        return round(float(locked[i]), 4) if abs(old[i] - t) < 0.002 else t     # not on a beat: the track's end

    out["beats"] = [round(float(t), 4) for t in locked]
    for key in ("downbeats", "phrases"):
        out[key] = [move(t) for t in data.get(key) or []]
    for key in ("intro_end", "outro_start", "mix_in", "mix_out"):
        if data.get(key) is not None:
            out[key] = move(data[key])
    out["bpm"] = round(tempo_from_beats(locked), 3)
    downs = np.asarray(out["downbeats"], dtype=float)
    if len(downs) > 1:
        out["bar_seconds"] = round(float(np.median(np.diff(downs))), 3)
    return out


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
    }


class Analyzer:
    """Loads the beat tracker once (download on first use) and analyses files."""

    def __init__(self, data_dir="/app/data"):
        from .beats import BeatThis, model_dir

        self.tracker = BeatThis(model_dir(data_dir))

    def __call__(self, path):
        import essentia.standard as es

        audio = es.MonoLoader(filename=path, sampleRate=SAMPLE_RATE)()
        return analyze_signal(audio, self.tracker, SAMPLE_RATE)

    def regrid(self, path, data):
        """regrid() of a stored analysis of this same file."""
        import essentia.standard as es

        audio = es.MonoLoader(filename=path, sampleRate=SAMPLE_RATE)()
        return regrid(data, audio, SAMPLE_RATE)
