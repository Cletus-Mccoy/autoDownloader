"""Per-beat loudness of a track in two bands, for the transition critic's level model.

What lagscope (and the ear) checks in a mix is the master's loudness per beat
(K-weighted, as in loudness meters) and its low end under 150 Hz (kick and
bass). The analysis' bar_energy is a plain full-band average per bar, which
hides a fill on the last beat and says nothing about the bass. This module
measures, for every beat of a stored grid:

    beat_k_db    K-weighted loudness of the beat, dBFS
    beat_low_db  power under 150 Hz, dBFS

Both are absolute, so two tracks can be compared once each deck's trim is
known (dj_core.js: LOUD_TARGET_DB - energy). Pure numpy: the weighting is
applied as a magnitude response in the frequency domain (power is all we need).
"""
import numpy as np

BAND_SR = 11025          # load rate: what K-weighting counts above 5.5 kHz is a few percent
LOW_HZ = 150.0           # the low band, as lagscope's bass check
LOW_ORDER = 4            # Butterworth order of the low band
K_HP_HZ = 38.0           # K-weighting: a highpass under the audible bass ...
K_SHELF_HZ = 1500.0      # ... and a +4 dB shelf for the presence range
K_SHELF_DB = 4.0
FLOOR_DB = -90.0


def low_weight(freqs):
    """Power response of the low band (Butterworth)."""
    return 1.0 / (1.0 + (np.asarray(freqs) / LOW_HZ) ** (2 * LOW_ORDER))


def k_weight(freqs):
    """Power response close to the K-weighting of loudness meters."""
    f = np.asarray(freqs, dtype=float)
    hp = f ** 4 / (f ** 4 + K_HP_HZ ** 4)
    r = (f / K_SHELF_HZ) ** 2
    shelf = 1.0 + (10 ** (K_SHELF_DB / 10) - 1.0) * r / (1.0 + r)
    return hp * shelf


def _db(power):
    return np.maximum(10 * np.log10(np.maximum(power, 1e-12)), FLOOR_DB)


FRAME, HOP = 2048, 512     # spectrum frames for the band powers (46 ms hop at 11025 Hz)


def beat_bands(audio, sample_rate, beats, duration=None):
    """(beat_k_db, beat_low_db): lists of one value per beat, the mean power
    from each beat to the next (the last beat: one beat long). Band powers come
    from short spectra weighted by the bands' power responses (Parseval)."""
    x = np.asarray(audio, dtype=np.float32)
    beats = np.asarray(beats, dtype=float)
    # any rate (the analysis loads 44.1 kHz): frames of the same length in time, and
    # only what BAND_SR keeps (under its Nyquist), so every rate gives the same values
    scale = max(1, int(round(sample_rate / BAND_SR)))
    frame, hop = FRAME * scale, HOP * scale
    if len(x) < frame or len(beats) == 0:
        return [], []
    frames = np.lib.stride_tricks.sliding_window_view(x, frame)[::hop]
    window = np.hanning(frame).astype(np.float32)
    norm = 2.0 / (frame * float(np.sum(window ** 2)))
    freqs = np.fft.rfftfreq(frame, 1.0 / sample_rate)
    keep = freqs <= BAND_SR / 2
    wk, wl = k_weight(freqs) * norm * keep, low_weight(freqs) * norm * keep
    pk, pl = np.empty(len(frames)), np.empty(len(frames))
    chunk = max(1, 2048 // scale)
    for i in range(0, len(frames), chunk):
        spec = np.abs(np.fft.rfft(frames[i:i + chunk] * window, axis=1)) ** 2
        pk[i:i + len(spec)] = spec @ wk
        pl[i:i + len(spec)] = spec @ wl
    times = (np.arange(len(frames)) * hop + frame / 2) / sample_rate
    step = float(np.median(np.diff(beats))) if len(beats) > 1 else 0.5
    ends = np.append(beats[1:], beats[-1] + step)
    ck, cl = np.concatenate([[0.0], np.cumsum(pk)]), np.concatenate([[0.0], np.cumsum(pl)])
    i0, i1 = np.searchsorted(times, beats), np.searchsorted(times, ends)
    n = np.maximum(i1 - i0, 1)
    empty = i1 <= i0
    k, low = (ck[i1] - ck[i0]) / n, (cl[i1] - cl[i0]) / n
    k[empty], low[empty] = 0.0, 0.0
    return [round(float(v), 1) for v in _db(k)], [round(float(v), 1) for v in _db(low)]


def load(path, sample_rate=None):
    """Mono float32 at BAND_SR (ffmpeg, the fast way), else essentia's MonoLoader."""
    import subprocess
    sr = sample_rate or BAND_SR
    try:
        raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-ac", "1", "-ar", str(sr),
                              "-f", "s16le", "-"], capture_output=True, check=True, timeout=120).stdout
        return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    except (OSError, subprocess.SubprocessError):
        import essentia.standard as es
        return es.MonoLoader(filename=path, sampleRate=sr)()


def add_bands(data, audio, sample_rate=BAND_SR):
    """The stored analysis `data` with beat_k_db and beat_low_db for its beats."""
    k, low = beat_bands(audio, sample_rate, data.get("beats") or [])
    return {**data, "beat_k_db": k, "beat_low_db": low}
