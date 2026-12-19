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

ANALYSIS_VERSION = 1           # bump when results change, so the nightly step redoes them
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


def build_grid(beats, downbeats, beat_energy, duration):
    """Everything on top of the beat grid. Pure numpy, no audio.

    beats / downbeats: times in seconds from the tracker. beat_energy: mean
    energy from each beat to the next.
    """
    beats = np.asarray(beats, dtype=float)
    beat_energy = np.asarray(beat_energy, dtype=float)
    idx, regular = downbeat_indices(beats, downbeats)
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
        "bpm": round(tempo_from_beats(beats), 2),
        "downbeat_confidence": round(regular, 3),
        "phrase_offset": offset,
        "phrase_confidence": round(phrase_conf, 3),
        "beats": [round(float(t), 3) for t in beats],
        "downbeats": [round(float(t), 3) for t in downbeats],
        "phrases": [round(bar_time(b), 3) for b in phrase_bars],
        "bar_seconds": round(bar_seconds, 3),
        "bar_energy": [round(float(e / peak), 3) if peak else 0.0 for e in bar_energy],
        "intro_end": round(bar_time(intro_bar), 3),
        "outro_start": round(bar_time(outro_bar), 3),
        "mix_in": round(bar_time(0), 3),
        "mix_out": round(bar_time(mix_out_bar), 3),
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


# ── the whole track ──────────────────────────────────────────────────────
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

    times, rms = frame_rms(audio, sample_rate)
    grid = build_grid(beats, downbeats, per_beat_energy(beats, times, rms, duration), duration)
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
