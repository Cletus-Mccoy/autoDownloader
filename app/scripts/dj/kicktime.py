"""Where a track's beats really sound, measured on the sound itself.

The same measurement the analysis fits its grid with (analysis.fit_to_sound):
the track's average beat (the full sound of a beat window, averaged over
hundreds of beats) is cross-correlated with every beat, and a beat's moment
is that template's attack (where its sound rises fastest near the beat).

Two uses:
  grid_offsets(audio, beats)        how far a stored grid sits from the real
                                    beats of the isolated track (median, IQR,
                                    drift): the acceptance number for a grid.
  track_template(audio, beats) +    each deck's beats in a recorded mix, found
  find_beats(recording, ...)        with its own track's template, so hats and
                                    the other deck do not count as its kicks.
Pure numpy; audio is a mono float signal (44.1 kHz unless sample_rate says).
"""

import numpy as np

from . import analysis

SAMPLE_RATE = analysis.SAMPLE_RATE


def _fit(audio, beats, sample_rate):
    """fit_to_sound at the first unit that matches, as lock_grid tries them
    (analysis.LOCK_GROUPS: a beat, a bar, two bars): hip hop and soft-kick
    house often match only bar by bar. None when no unit matches."""
    for group in analysis.LOCK_GROUPS:
        fit = analysis.fit_to_sound(beats, audio, sample_rate, group)
        if fit is not None and fit["attack"] is not None:
            return fit
    return None


def real_beats(audio, beats, sample_rate=SAMPLE_RATE):
    """(times, score): where each beat of `beats` really sounds (its matched
    place plus the template's attack; NaN where it does not match), and how
    well it matches. With a bar unit only the beats that start a unit (every
    group-th, from the first) are measured; the rest are NaN. None when the
    track has no beat to match."""
    fit = _fit(audio, beats, sample_rate)
    if fit is None:
        return None
    if fit["group"] == 1:
        return fit["positions"] + fit["attack"], fit["score"]
    times, score = np.full(len(beats), np.nan), np.zeros(len(beats))
    times[::fit["group"]] = fit["positions"] + fit["attack"]
    score[::fit["group"]] = fit["score"]
    return times, score


def _drift_ms_per_min(times, offsets_ms):
    """Robust slope of the offsets over time (Theil-Sen on up to 200 points)."""
    if len(times) < 16:
        return None
    pick = np.linspace(0, len(times) - 1, min(200, len(times))).astype(int)
    t, o = np.asarray(times)[pick], np.asarray(offsets_ms)[pick]
    i, j = np.triu_indices(len(t), 1)
    dt = t[j] - t[i]
    keep = dt > 20.0
    if not keep.any():
        return None
    return float(np.median((o[j] - o[i])[keep] / dt[keep]) * 60.0)


def grid_offsets(audio, beats, sample_rate=SAMPLE_RATE, real=None):
    """How far `beats` sit from where the beats really sound (+ = the grid
    late). Returns {n, median_ms, iqr_ms, p95_abs_ms, drift_ms_per_min,
    drift_ms_per_8_bars, offsets_ms}, or None. `real` (from real_beats) can be
    given to measure several grids against the same real beats."""
    beats = np.asarray(beats, dtype=float)
    real = real if real is not None else real_beats(audio, beats, sample_rate)
    if real is None:
        return None
    times, _score = real
    if len(times) != len(beats):
        # another grid: each beat against the nearest real beat within 60 ms
        ok_real = times[np.isfinite(times)]
        if not len(ok_real):
            return None
        k = np.clip(np.searchsorted(ok_real, beats), 1, len(ok_real) - 1)
        cand = np.stack([ok_real[k - 1], ok_real[k]])
        nearest = cand[np.argmin(np.abs(cand - beats[None, :]), axis=0), np.arange(len(beats))]
        times = np.where(np.abs(nearest - beats) <= 0.06, nearest, np.nan)
    ok = np.isfinite(times)
    if ok.sum() < 16:
        return None
    off = (beats[ok] - times[ok]) * 1000.0
    q1, q3 = np.percentile(off, [25, 75])
    drift = _drift_ms_per_min(beats[ok], off)
    bar = 4 * float(np.median(np.diff(beats))) if len(beats) > 1 else 0.0
    return {"n": int(ok.sum()), "median_ms": round(float(np.median(off)), 2), "iqr_ms": round(float(q3 - q1), 2),
            "p95_abs_ms": round(float(np.percentile(np.abs(off), 95)), 2),
            "drift_ms_per_min": None if drift is None else round(drift, 2),
            "drift_ms_per_8_bars": None if drift is None else round(drift * 8 * bar / 60.0, 2),
            "offsets_ms": off}


def track_template(audio, beats, sample_rate=SAMPLE_RATE):
    """A track's template for find_beats: {template, pre, rate, attack, group}
    (the template sampled at `rate`, its beat at index pre, the attack in s
    after that beat; group: the beats one template spans, 1 or a bar or two
    of them, whose template only matches where such a unit starts), or None."""
    fit = _fit(audio, beats, sample_rate)
    if fit is None:
        return None
    return {k: fit[k] for k in ("template", "pre", "rate", "attack", "group")}


def find_beats(recording, sample_rate, template, expected, playback_rate=1.0, reach=0.06):
    """(times, score): where a deck's beats sound in a recording (mono, any
    sample rate), looked for within +-reach of `expected` (s, the recording's
    clock) with that track's own template (track_template), stretched for a
    deck played at playback_rate. NaN where nothing matches (score < 0.5)."""
    rate = template["rate"]
    tpl = np.asarray(template["template"], dtype=float)
    pre = template["pre"]
    if abs(playback_rate - 1.0) > 1e-6:          # the deck's beat is shorter: squeeze the template
        n = max(8, int(round(len(tpl) / playback_rate)))
        tpl = np.interp(np.arange(n) * playback_rate, np.arange(len(tpl)), tpl)
        pre = int(round(pre / playback_rate))
    x = np.asarray(recording, dtype=np.float64)
    if abs(sample_rate - rate) > 1e-6:
        step = sample_rate / rate
        if abs(step - round(step)) < 1e-9 and step >= 1:
            x = analysis._lowpass_resample(x, sample_rate, rate)
        else:
            x = np.interp(np.arange(int(len(x) / step)) * step, np.arange(len(x)), x)
    lags, score = analysis._match_beats(x, rate, np.asarray(expected, dtype=float), tpl, pre, reach)
    times = np.asarray(expected, dtype=float) + lags + template["attack"] / playback_rate
    return np.where(np.isfinite(lags) & (score >= analysis.MATCH_MIN), times, np.nan), score
