"""Vocal presence: who sings or raps when, and the rule that two vocals are never heard together.

Measured per beat from the Spleeter 2-stems vocal stem (tools/vocal_curve.py): the vocal
stem's level against the mix (rel_db) and against the track's own loud vocal beats
(peak_db). Spleeter leaks hats, snares and synth leads into the vocal stem at a low level,
so a beat counts as sung only when the stem is a real share of the mix AND near the
track's own vocal level (calibration: research notes dj-vocals-research.md).
"""
import math

ON = 0.5                 # presence from this on: someone sings or raps on this beat
REL_MID = -12.0          # vocal stem vs mix (dB): the presence is 0.5 here on the rel side ...
REL_WIDTH = 2.5          # ... and moves over this many dB
PEAK_MID = -12.0         # vocal stem vs the track's loud vocal level (its 90th percentile beat)
PEAK_WIDTH = 2.5
PEAK_PCT = 0.9
SILENT_DB = -70.0        # a vocal stem under this (dBFS) is silence whatever the mix does


def _sig(x):
    return 1.0 / (1.0 + math.exp(-x))


def presence_curve(levels):
    """[0..1] per beat from [(mix_db, vocal_db)] per beat (tools/vocal_curve.py), smoothed over 3 beats."""
    if not levels:
        return []
    voc = sorted(v for _, v in levels if math.isfinite(v)) or [SILENT_DB]
    peak = voc[min(len(voc) - 1, int(PEAK_PCT * len(voc)))]
    raw = []
    for m, v in levels:
        if not (math.isfinite(m) and math.isfinite(v)) or v < SILENT_DB:      # past the audio's end: nothing
            raw.append(0.0)
            continue
        raw.append(_sig((v - m - REL_MID) / REL_WIDTH) * _sig((v - peak - PEAK_MID) / PEAK_WIDTH))
    out = []
    for i in range(len(raw)):            # a median of 3: one stray beat (a snare leak, a breath) does not count
        out.append(round(sorted(raw[max(0, i - 1):i + 2])[len(raw[max(0, i - 1):i + 2]) // 2], 2))
    return out


# ── reading a track's curve: [{"start", "end", "beats", "vocal"}] windows (the stems manifest's vocal_activity) ──
def windows(track):
    return track.get("vocal_curve") or []


def measured(track):
    """True when the track has a whole-track curve (not only the stems pass' hook windows)."""
    return any(w.get("whole") for w in windows(track))


def sung_at(track, t):
    """True / False: somebody sings or raps on the beat holding file second `t`; None: not measured there."""
    v = level_at(track, t)
    return None if v is None else v >= ON


def level_at(track, t):
    """The vocal presence (0..1) measured on the beat holding file second `t`; None: not measured there."""
    for w in windows(track):
        beats, vals = w.get("beats") or [], w.get("vocal") or []
        if not beats or t < beats[0] - 1e-6:
            continue
        step = (beats[-1] - beats[0]) / max(1, len(beats) - 1)
        if t > beats[-1] + step + 1e-6:
            continue
        lo, hi = 0, len(beats) - 1
        while lo < hi:                               # the last beat at or before t
            mid = (lo + hi + 1) // 2
            if beats[mid] <= t + 1e-6:
                lo = mid
            else:
                hi = mid - 1
        return float(vals[lo]) if lo < len(vals) else None
    return None


def sung_share(track, t0, t1, beat=None):
    """Share of the beats in [t0, t1) where somebody sings (None: any beat there not measured)."""
    beat = beat or float(track.get("bar_seconds") or 2.0) / 4
    n = max(1, int(round((t1 - t0) / beat)))
    hits = []
    for j in range(n):
        s = sung_at(track, t0 + (j + 0.5) * beat)
        if s is None:
            return None
        hits.append(s)
    return sum(hits) / n


def load_curves(store_path):
    """{track_id: windows} from data/dj/hooks/manifest.json next to the DJ store (vocal_activity), {} if missing."""
    import json
    import os
    path = os.path.join(os.path.dirname(store_path or ""), "hooks", "manifest.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    out = {}
    for tid, wins in ((data.get("vocal_activity") or {}) if isinstance(data, dict) else {}).items():
        try:
            out[int(tid)] = [w for w in wins if isinstance(w, dict) and w.get("beats") and w.get("vocal")]
        except (TypeError, ValueError):
            continue
    return out
