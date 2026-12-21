"""What the master of a mix measures, beat by beat: the level model of the critic.

The engine's knob curves (a port of dj_core.js techniqueCurves, below) applied to
what the two tracks really hold at the beats that play: their per-beat
K-weighted loudness and low band (dj/bands.py, `beat_k_db` / `beat_low_db`),
each deck trimmed as the engine trims it (LOUD_TARGET_DB - energy), summed,
through the master compressor. Then lagscope's own level checks on the result
(tests/lagscope/lagscope.py level_checks): the largest beat-to-beat step in
loudness and in the low band, holes (beats 8 dB under the 8 beats before the
mix), silence and two full basslines at once.

Tracks without measured bands fall back to bar_energy (a coarser guess: the
same level on every beat of a bar, a fixed bass share).
"""
import functools
import json
import math

import numpy as np

from . import rulebook

BEATS = 4
LOUD_TARGET_DB = -20.0     # dj_core.js: a deck's loud part after its trim
TRIM_LO, TRIM_HI = -15.0, 6.0
DEFAULT_TRIM = -7.0
KILL_DB = -26.0
HP_OFF, LP_OFF = 10.0, 22000.0
# the master: +4 dB makeup into a compressor (threshold -10 dB, ratio 4, knee 6).
# Its detector follows peaks, a beat's loudness is a mean: CREST_DB is how far a
# beat's peaks sit over its mean, fitted on lagscope's recordings (calibrate()).
MAKEUP_DB, THRESHOLD_DB, RATIO, KNEE_DB = 4.0, -10.0, 4.0, 6.0
CREST_DB = 10.0
FALLBACK_BASS_SHARE = 0.45  # low band share of a beat's power when no bands are measured

# lagscope's limits
STEP_DB = 2.5
BASS_STEP_DB = 6.0
HOLE_DB = 8.0
SILENCE_DB = 30.0           # a beat this far under the level before the mix: silence in the master
CLASH_BEATS = 4
PRE, POST = 8, 8            # beats measured before the mix and after its end
STEP_AFTER = 2              # steps count up to this many beats after the mix end


# ── the engine's knob curves (port of dj_core.js techniqueCurves) ─────────
def _interp(v0, v1, f, kind):
    f = min(1.0, max(0.0, f))
    if kind in ("step", "hold"):
        return v0
    if kind == "exp":
        return v0 * (v1 / v0) ** f if v0 > 0 and v1 > 0 else v0 + (v1 - v0) * f
    if kind == "eqp":
        return v0 + (v1 - v0) * math.sin(f * math.pi / 2) if v1 >= v0 else v1 + (v0 - v1) * math.cos(f * math.pi / 2)
    return v0 + (v1 - v0) * f


def value_at(points, bar, default):
    """dj_core.js valueAt: the curve's value at `bar`, after any step on that bar."""
    if not points:
        return default
    pb, pv = points[0][0], default if points[0][2] == "step" else points[0][1]
    if bar < pb:
        return pv
    for b, v, kind in points:
        if bar < b:
            return _interp(pv, v, (bar - pb) / (b - pb), kind)
        pb, pv = b, v
    return pv


DEFAULTS = {"fader": 1.0, "low": 0.0, "mid": 0.0, "high": 0.0, "hp": HP_OFF, "lp": LP_OFF}

# HOOK(B5): the chop's quick-cut patterns (transition fx.chop), as dj_core.js
# CHOP_PATTERNS: the last beats of the mix as (deck, beats) stays.
CHOP_PATTERNS = {
    "double": lambda B: (("in", 1), ("out", 3)),
    "quick": lambda B: ((("in", 2), ("out", 2), ("in", 1), ("out", 1), ("in", 1), ("out", 1)) if B >= 2
                        else (("in", 1), ("out", 1), ("in", 1), ("out", 1))),
}


def chop_pattern(name, B):
    """(out fader, in fader) of chop pattern `name` over B bars (dj_core.js chopPattern)."""
    stays = CHOP_PATTERNS[name](B)
    b = B * BEATS - sum(x[1] for x in stays)
    of, inf = [[0, 1, "step"]], [[0, 0, "step"]]
    for deck, beats in stays:
        of.append([b / BEATS, 0 if deck == "in" else 1, "step"])
        inf.append([b / BEATS, 1 if deck == "in" else 0, "step"])
        b += beats
    of.append([B, 0, "step"])
    inf.append([B, 1, "step"])
    return of, inf


def curves(technique, bars, swap_at=None, chop=None):
    """(out, inn): knob -> [[bar, value, shape]], as dj_core.js techniqueCurves
    (chop: the transition's fx.chop pattern, HOOK(B5))."""
    B = max(1, int(round(bars)))
    mid = max(1, B // 2)
    q = max(1, int(round(B / 4)))
    out, inn = {}, {}
    if technique in ("spinback", "brake", "echo_throw", "echo_out", "scratch_in", "reverb_wash"):
        out["fader"] = [[B, 0, "step"]]
        inn["fader"] = [[0, 0, "step"], [B, 1, "step"]]
    elif technique in ("cut", "drop_in", "segue"):
        out["fader"] = [[0, 0, "step"]]
        inn["fader"] = [[0, 1, "step"]]
    elif technique == "breakdown_swap":
        out["fader"] = [[0, 1, "hold"], [B, 0, "eqp"]]
        inn["fader"] = [[0, 0, "step"], [B, 1, "eqp"]]
    elif technique == "bass_swap":
        sa = swap_at if swap_at and 0 < swap_at < 1 else 0.5
        sw = min(B - 1, max(1, int(round(B * sa)))) if B > 1 else 1
        inn["fader"] = [[0, 0, "step"], [min(sw, q), 1, "eqp"]]
        inn["low"] = [[0, KILL_DB, "step"], [sw, 0, "step"]]
        out["low"] = [[sw, KILL_DB, "step"]]
        out["high"] = [[sw, 0, "hold"], [B, KILL_DB, "lin"]]
        out["mid"] = [[sw, 0, "hold"], [B, -18, "lin"]]
        out["lp"] = [[max(sw, B - max(2, q)), LP_OFF, "hold"], [B, 700, "exp"]]
        out["fader"] = [[sw, 1, "hold"], [B, 0, "eqp"]]
    elif technique == "filter":
        out["hp"] = [[0, HP_OFF, "step"], [mid, 300, "exp"], [B, 1500, "exp"]]
        out["fader"] = [[max(0, B - q), 1, "hold"], [B, 0, "lin"]]
        inn["lp"] = [[0, 250, "step"], [B, LP_OFF, "exp"]]
        inn["fader"] = [[0, 0, "step"], [q, 1, "lin"]]
        inn["low"] = [[0, KILL_DB, "step"], [mid, 0, "step"]]
    elif technique == "loop_bass":
        out["lp"] = [[0, LP_OFF, "step"], [1, 180, "exp"]]
        out["fader"] = [[mid, 0, "step"]]
        inn["fader"] = [[0, 0, "step"], [q, 1, "lin"]]
        inn["low"] = [[0, KILL_DB, "step"], [mid, 0, "step"]]
    elif technique == "chop" and chop in CHOP_PATTERNS:        # HOOK(B5)
        out["fader"], inn["fader"] = chop_pattern(chop, B)
    elif technique == "chop":
        of, inf, b, on = [], [], 0.0, True
        while b < B - 1e-9:
            of.append([b, 0 if on else 1, "step"])
            inf.append([b, 1 if on else 0, "step"])
            b += 0.5 if (B <= 4 or b >= B / 2) else 1.0
            on = not on
        of.append([B, 0, "step"])
        inf.append([B, 1, "step"])
        out["fader"], inn["fader"] = of, inf
    else:       # blend, loop_blend
        inn["fader"] = [[0, 0, "step"], [max(1, int(round(B * 3 / 4))), 1, "eqp"]]
        out["fader"] = [[min(B - 1, q), 1, "hold"], [B, 0, "eqp"]]
        inn["low"] = [[0, KILL_DB, "step"], [B, 0, "lin"]]
        out["low"] = [[0, 0, "hold"], [B, KILL_DB, "lin"]]
    return out, inn


def _band_gains(knob):
    """(fader, low band power gain, rest power gain) from knob values."""
    gl = 10 ** (knob["low"] / 10)               # power: the 200 Hz shelf covers the whole low band
    gm, gh = 10 ** (knob["mid"] / 10), 10 ** (knob["high"] / 10)
    rest = 0.2 * gl + 0.5 * gm + 0.3 * gh       # 150 Hz - 11 kHz: the shelf's tail, the mids, the presence
    hp, lp = knob["hp"], knob["lp"]
    if hp > 20:
        gl *= 1.0 / (1.0 + (hp / 100.0) ** 4)
        rest *= min(1.0, max(0.02, 1 - math.log2(max(hp, 150.0) / 150.0) / 6.2))
    if lp < 20000:
        rest *= min(1.0, max(0.0, math.log2(max(lp, 150.0) / 150.0) / 6.2))
        if lp < 150:
            gl *= (lp / 150.0) ** 4
    return knob["fader"] ** 2, gl, rest


@functools.lru_cache(maxsize=512)
def knob_table(technique, bars, swap_at=None, chop=None):
    """Per beat of the mix (beat centres): arrays (fader², low gain, rest gain) for
    the outgoing and the incoming deck, power gains."""
    B = max(1, int(round(bars)))
    out, inn = curves(technique, B, swap_at, chop)
    rows = []
    for deck in (out, inn):
        f, lo, re = [], [], []
        for j in range(B * BEATS):
            x = (j + 0.5) / BEATS
            g = _band_gains({k: value_at(deck.get(k, []), x, d) for k, d in DEFAULTS.items()})
            f.append(g[0]); lo.append(g[1]); re.append(g[2])
        rows.append((np.array(f), np.array(lo), np.array(re)))
    return rows[0], rows[1]


def mix_beats(technique, bars):
    """Beats the mix runs (the knob curves); the segue-like moves switch at once."""
    if technique in ("cut", "drop_in", "segue"):
        return 0
    return max(1, int(round(bars))) * BEATS


# ── the tracks ──────────────────────────────────────────────────────────
def _array(track, key, json_key):
    v = track.get(key)
    if v is None and track.get(json_key):
        try:
            v = json.loads(track[json_key])
        except (TypeError, ValueError):
            v = None
    return v


def trim_db(track):
    e = track.get("energy")
    if isinstance(e, (int, float)) and e > -60:
        return min(TRIM_HI, max(TRIM_LO, LOUD_TARGET_DB - e))
    rg = track.get("replay_gain")
    return min(TRIM_HI, max(TRIM_LO, rg if isinstance(rg, (int, float)) else DEFAULT_TRIM))


def beats_of(track):
    """The track's beats (an array); without them four even beats per downbeat."""
    b = track.get("_beats")
    if b is None:
        raw = _array(track, "beats", "beats_json") or []
        if not raw:
            downs = np.asarray(_array(track, "downbeats", "downbeats_json") or [], dtype=float)
            if len(downs) > 1:
                bar = np.append(np.diff(downs), np.median(np.diff(downs)))
                raw = (downs[:, None] + bar[:, None] * np.arange(BEATS) / BEATS).ravel()
        b = track["_beats"] = np.asarray(raw, dtype=float)
    return b


def powers(track):
    """(K, L, measured): per beat the trimmed K-weighted power and low band power
    (linear), and whether they were measured (False: a bar_energy guess)."""
    cached = track.get("_powers")
    if cached is not None:
        return cached
    beats = beats_of(track)
    k = _array(track, "beat_k_db", "beat_k_json")
    lo = _array(track, "beat_low_db", "beat_low_json")
    if (k is None or lo is None) and callable(track.get("_bands")):     # the planner's pool reads them on demand
        got = track["_bands"](track.get("track_id"))
        if got:
            k, lo = got
    g = trim_db(track)
    if k and lo and len(k) == len(lo) and len(k) == len(beats):
        K = 10 ** ((np.asarray(k, dtype=float) + g) / 10)
        L = 10 ** ((np.asarray(lo, dtype=float) + g) / 10)
        res = (K, L, True)
    else:
        energy = track.get("bar_energy") or []
        downs = rulebook._energy_downbeats(track)
        if len(beats) and energy and downs:
            idx = np.searchsorted(np.asarray(downs, dtype=float), beats + 1e-6, side="right") - 1    # the bar holding the beat
            e = np.asarray(energy, dtype=float)[np.clip(idx, 0, len(energy) - 1)]
        elif len(beats) and energy:
            idx = np.array([rulebook.bar_index(track, float(t) - float(track.get("bar_seconds") or 0) / 2) for t in beats])
            e = np.asarray(energy, dtype=float)[np.clip(idx, 0, len(energy) - 1)]
        else:
            e = np.ones(max(1, len(beats)))
        K = np.maximum(e, 1e-3) ** 2 * 10 ** (LOUD_TARGET_DB / 10)
        res = (K, K * FALLBACK_BASS_SHARE, False)
    track["_powers"] = res
    return res


STEADY_BEATS = 5           # running median over this many beats: the track's level without its own beat pattern


def steady(track):
    """(K, L) of powers(), each beat the louder of it and the next, then a running
    median of STEADY_BEATS beats: a bassline on every other beat or a one-beat stop
    is the music, not the mix, and goes; a lasting change (an intro ending, a fader
    move) stays sharp."""
    p = powers(track)
    cached = track.get("_steady")
    if cached is not None and cached[0] is p:      # made from these powers (a test may reset them)
        return cached[1]
    K, L, _ = p
    h = STEADY_BEATS // 2

    def med(x):
        if len(x) < STEADY_BEATS:
            return x
        x = np.maximum(x, np.concatenate([x[1:], x[-1:]]))      # a pattern on every other beat: its loud beats
        padded = np.concatenate([np.full(h, x[0]), x, np.full(h, x[-1])])
        return np.median(np.lib.stride_tricks.sliding_window_view(padded, STEADY_BEATS), axis=1)
    res = (med(K), med(L))
    track["_steady"] = (p, res)
    return res


def beat_index(track, t):
    beats = beats_of(track)
    if not len(beats):
        bar = float(track.get("bar_seconds") or 2.0)
        return int(round(t / (bar / BEATS)))
    i = int(np.searchsorted(beats, t))
    if i > 0 and (i == len(beats) or t - beats[i - 1] < beats[i] - t):
        i -= 1
    return i


def _take(arr, lo, n):
    """arr[lo:lo + n] with silence outside the track."""
    if lo >= 0 and lo + n <= len(arr):
        return arr[lo:lo + n]
    out = np.zeros(n)
    a, b = max(0, lo), min(len(arr), lo + n)
    if b > a:
        out[a - lo:b - lo] = arr[a:b]
    return out


def _compress(db):
    """The master compressor's gain in dB (static curve on the detector level)."""
    x = db + MAKEUP_DB + CREST_DB
    over = x - THRESHOLD_DB
    gain = np.where(over <= -KNEE_DB / 2, 0.0,
                    np.where(over >= KNEE_DB / 2, over / RATIO - over,
                             (1 / RATIO - 1) * (over + KNEE_DB / 2) ** 2 / (2 * KNEE_DB)))
    return MAKEUP_DB + gain


@functools.lru_cache(maxsize=512)
def _gains(technique, bars, swap_at, chop=None):
    """Knob gains over the whole measured span (PRE before, the mix, POST after):
    fo, glo, gro, fi, gli, gri, and the mix length in beats."""
    n = mix_beats(technique, bars)
    span = PRE + n + POST
    fo, glo, gro = np.ones(span), np.ones(span), np.ones(span)
    fi, gli, gri = np.zeros(span), np.ones(span), np.ones(span)
    if n:
        (a, b, c), (d, e, f) = knob_table(technique, int(round(bars)), swap_at, chop)
        s = slice(PRE, PRE + n)
        fo[s], glo[s], gro[s], fi[s], gli[s], gri[s] = a, b, c, d, e, f
    fo[PRE + n:], fi[PRE + n:] = 0.0, 1.0
    for arr in (fo, glo, gro, fi, gli, gri):
        arr.flags.writeable = False
    return fo, glo, gro, fi, gli, gri, n


def _full_bass(track):
    """The track's own full low band (75th percentile, dB), as lagscope's clash check."""
    v = track.get("_full_bass")
    if v is None:
        L = powers(track)[1]
        v = track["_full_bass"] = float(np.percentile(10 * np.log10(np.maximum(L, 1e-12)), 75)) if len(L) else -90.0
    return v


def master(out, inc, technique, bars, start, entry, swap_at=None, loop_bars=None, raw=False, chop=None):
    """(master dB, bass dB, out bass power heard, in bass power heard, n) per beat from
    PRE beats before the mix to POST beats after it (index PRE = the mix start). From
    the tracks' steady levels (steady()); raw: their measured beats as they are."""
    fo, glo, gro, fi, gli, gri, n = _gains(technique, int(round(bars)), swap_at if technique == "bass_swap" else None,
                                           chop if technique == "chop" else None)     # HOOK(B5): chop pattern
    span = PRE + n + POST
    bo, bi = beat_index(out, start), beat_index(inc, entry)
    Ko, Lo = powers(out)[:2] if raw else steady(out)
    Ki, Li = powers(inc)[:2] if raw else steady(inc)
    if loop_bars and technique in ("loop_blend", "loop_bass") and n:
        lb = int(loop_bars) * BEATS
        j = np.arange(-PRE, n + POST)
        io = np.where(j >= 0, bo - lb + (j % lb), bo + j)
        ok = (io >= 0) & (io < len(Ko))
        ko, lo = np.where(ok, Ko[np.clip(io, 0, len(Ko) - 1)], 0.0), np.where(ok, Lo[np.clip(io, 0, len(Lo) - 1)], 0.0)
    else:
        ko, lo = _take(Ko, bo - PRE, span), _take(Lo, bo - PRE, span)
    ki, li = _take(Ki, bi - PRE, span), _take(Li, bi - PRE, span)
    bass_o, bass_i = fo * glo * lo, fi * gli * li
    p = bass_o + bass_i + fo * gro * np.maximum(ko - lo, 0) + fi * gri * np.maximum(ki - li, 0)
    m = 10 * np.log10(np.maximum(p, 1e-12))
    g = _compress(m)
    return m + g, 10 * np.log10(np.maximum(bass_o + bass_i, 1e-12)) + g, bass_o, bass_i, n


def checks(out, inc, technique, bars, start, entry, swap_at=None, loop_bars=None, curve=False, raw=False, chop=None):
    """lagscope's level checks on the modelled master: a dict with step (largest
    beat step, signed), step_min (worst drop), bass, bass_min, hole (beats),
    silence (beats), clash (beats with both basslines full), and `faults`: the
    kinds that fail as lagscope would fail them. On the steady levels: what the mix
    does, not the tracks' own beat pattern (raw: both, as lagscope hears it)."""
    m, b, bo, bi, n = master(out, inc, technique, bars, start, entry, swap_at, loop_bars, raw, chop)
    ref = sorted(m[:PRE].tolist())[PRE // 2]
    a, z = PRE - 1, PRE + n + STEP_AFTER + 1        # steps onto beats -1 .. n + STEP_AFTER
    st, sb = np.diff(m[a - 1:z]), np.diff(b[a - 1:z])
    i, k = int(np.argmax(np.abs(st))), int(np.argmax(np.abs(sb)))
    res = {"step": float(st[i]), "step_min": float(st.min()), "bass": float(sb[k]), "bass_min": float(sb.min())}
    # holes and silence as measured: a two-beat stop in the music is still a gap in the mix
    mr = m if raw else master(out, inc, technique, bars, start, entry, swap_at, loop_bars, True, chop)[0]
    ref_r = ref if raw else sorted(mr[:PRE].tolist())[PRE // 2]
    res["hole"] = int(np.count_nonzero(mr[PRE:] < ref_r - HOLE_DB))
    res["silence"] = int(np.count_nonzero(mr < ref_r - SILENCE_DB))
    if n:
        fo_db = _full_bass(out) - 6
        fi_db = _full_bass(inc) - 6
        s = slice(PRE, PRE + n)
        res["clash"] = int(np.count_nonzero((bo[s] >= 10 ** (fo_db / 10)) & (bi[s] >= 10 ** (fi_db / 10))))
    else:
        res["clash"] = 0
    faults = []
    rise_ok = technique in ("drop_in", "breakdown_swap")
    if technique not in ("cut", "segue"):        # a cut is heard on purpose; a segue joins two songs in time
        if (res["step_min"] < -STEP_DB) if rise_ok else abs(res["step"]) > STEP_DB:
            faults.append("step")
        if (res["bass_min"] < -BASS_STEP_DB) if rise_ok else abs(res["bass"]) > BASS_STEP_DB:
            faults.append("bass")
    if res["hole"]:
        faults.append("hole")
    if res["silence"] and technique != "segue":    # a segue's pause between two songs is meant
        faults.append("silence")
    if res["clash"] >= CLASH_BEATS:
        faults.append("clash")
    res["faults"] = faults
    if curve:
        res["curve"] = m - ref
    return res
