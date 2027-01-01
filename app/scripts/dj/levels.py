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
# v8 techswap (2026-12-24): the floor was -15 dB, from before the limiter: 240 of 2512 tracks have a loud part over
# -5 dB and played up to 3.1 dB over LOUD_TARGET_DB (go loco 1914 at -2.5: +2.5 dB, a 2.6 dB drop on its bass swap
# into 2571); dj_core.js trimGain has the same floor
TRIM_LO, TRIM_HI = -20.0, 6.0
DEFAULT_TRIM = -7.0
KILL_DB = -26.0
HP_OFF, LP_OFF = 10.0, 22000.0
# the master (dj_engine.js startLimiter): volume 0.9, LIMITER_TRIM_DB (+7.3) into a lookahead limiter with its ceiling
# at -1 dBTP that only takes peaks over it (MASTER_GAIN_DB, CEILING_DB, _limit). The step checks still run through the
# old compressor's curve (+4 dB makeup, 4:1 from -10 dB, knee 6; the engine's master only without an AudioWorklet),
# because STEP_DB / BASS_STEP_DB / LOOP_*_DB / SWITCH_MARGIN_DB were fitted with it: on 68 tier 1 renders (v8
# techswap, 2026-12-24) steps through _limit caught 5 of 9 real level fails with 15 false alarms in 59 passes, through
# _compress 4 of 9 with 5. Holes are a depth under the level before the mix, which a compressor shrinks and the
# limiter does not: they are measured through _limit (go loco 1325 -> 1321: the incoming's own 3-beat stop as the
# outgoing faded, -8.9 dB raw, -6.5 through _compress; lagscope measured a hole).
MAKEUP_DB, THRESHOLD_DB, RATIO, KNEE_DB = 4.0, -10.0, 4.0, 6.0
MASTER_GAIN_DB = 20 * math.log10(0.9) + 7.3
CEILING_DB = -1.0
CREST_DB = 10.0
FALLBACK_BASS_SHARE = 0.45  # low band share of a beat's power when no bands are measured

# lagscope's limits
STEP_DB = 2.5
BASS_STEP_DB = 6.0
HOLE_DB = 8.0
SILENCE_DB = 30.0           # a beat this far under the level before the mix: silence in the master
CLASH_BEATS = 4
DIP_DB = 6.0                # a hard switch onto a beat this far under the beat before and under the deck left out
SWITCH_TECHNIQUES = ("chop", "drop_in")     # the faders jump from one deck to the other on single beats
# dj_core.js FX_TECHNIQUES (isFx): the incoming runs muted from `bars` bars before the drop and is heard from its
# play_from ON the drop (transitionWindow startIn), not `bars` bars after it as in a blend
FX_TECHNIQUES = ("spinback", "brake", "echo_throw", "scratch_in", "reverb_wash")
# v8 exits: an FX drop is one beat against one beat, where the analysis' per-beat level and the engine's heard
# level of two records disagree by up to ~2.5 dB (hip hop 1601 -> 1575: modelled -2.1 dB, heard -4.7): a fall
# onto the drop is judged this much inside lagscope's limits
SWITCH_MARGIN_DB = 1.0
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


ECHO_OUT_DRY = 0.5        # dj_core.js ECHO_OUT_DRY: the echo_out dry under its tail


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


def curves(technique, bars, swap_at=None, chop=None, trim=0.0):
    """(out, inn): knob -> [[bar, value, shape]], as dj_core.js techniqueCurves
    (chop: the transition's fx.chop pattern, HOOK(B5))."""
    B = max(1, int(round(bars)))
    mid = max(1, B // 2)
    q = max(1, int(round(B / 4)))
    out, inn = {}, {}
    if technique == "echo_out":          # dj_core.js: the dry fades to half under the echo tail
        tail = min(2, B)
        out["fader"] = [[B - tail, 1, "hold"], [B, ECHO_OUT_DRY, "lin"], [B, 0, "step"]]
        inn["fader"] = [[0, 0, "step"], [B, 1, "step"]]
    elif technique in ("spinback", "brake", "echo_throw", "scratch_in", "reverb_wash"):
        out["fader"] = [[B, 0, "step"]]
        inn["fader"] = [[0, 0, "step"], [B, 1, "step"]]
    elif technique in ("cut", "drop_in", "segue"):
        out["fader"] = [[0, 0, "step"]]
        inn["fader"] = [[0, 1, "step"]]
    elif technique == "breakdown_swap":
        out["fader"] = [[0, 1, "hold"], [B, 0, "eqp"]]
        inn["fader"] = [[0, 0, "step"], [B, 1, "eqp"]]
        out["low"], inn["low"] = swap_lows(B)
    elif technique == "bass_swap":
        sa = swap_at if swap_at and 0 < swap_at < 1 else 0.5
        sw = min(B - 1, max(1, int(round(B * sa)))) if B > 1 else 1
        _eq_blend(out, inn, B, sw, q, trim)    # v10: the one EQ blend family (dj_core.js eqBlend)
    elif technique == "filter":
        out["hp"] = [[0, HP_OFF, "step"], [mid, 300, "exp"], [B, 1500, "exp"]]
        out["fader"] = [[max(0, B - q), 1, "hold"], [B, 0, "lin"]]
        inn["lp"] = [[0, 250, "step"], [B, LP_OFF, "exp"]]
        inn["fader"] = [[0, 0, "step"], [q, 1, "lin"]]
        inn["low"] = [[0, KILL_DB, "step"], [mid, 0, "step"]]
    elif technique == "loop_bass":
        out["lp"] = [[0, LP_OFF, "step"], [q, 180, "exp"]]
        out["fader"] = [[mid, 0, "step"]]
        inn["fader"] = [[0, 0, "step"], [q, 1, "eqp"]]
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
    elif B < 4:  # blend, loop_blend: a short one
        inn["fader"] = [[0, 0, "step"], [max(1, int(round(B * 3 / 4))), 1, "eqp"]]
        out["fader"] = [[min(B - 1, q), 1, "hold"], [B, 0, "eqp"]]
        inn["low"] = low_handover(B, True)
        out["low"] = low_handover(B, False)
    else:       # blend, loop_blend (v9: an EQ blend, dj_core.js)
        _eq_blend(out, inn, B, mid, q, trim)
    return out, inn


SWAP_LOW_FALL_DB = 40.0


def swap_lows(B):
    """A breakdown swap's low shelves (dj_core.js swapLowCurves): the outgoing's lows, fader and
    shelf together, fall SWAP_LOW_FALL_DB evenly over the swap; the incoming's rise as the rest of one."""
    def shelf(want, fader):
        if fader <= 1e-6:
            return 0.0 if want > 0 else KILL_DB
        return min(0.0, max(KILL_DB, 20 * math.log10(max(want, 1e-9) / fader)))
    step = min(0.25, B / 16)
    out, inn = [], []
    for k in range(int(round(B / step)) + 1):
        b = k * step
        x = b / B
        low_out = 0.0 if x >= 1 else 10 ** (-SWAP_LOW_FALL_DB * x / 20)     # at the end: all the incoming's
        kind = "lin" if k else "step"
        out.append([b, shelf(low_out, math.cos(x * math.pi / 2)), kind if k else "hold"])
        inn.append([b, shelf(1 - low_out, math.sin(x * math.pi / 2)), kind])
    return out, inn


TOP_IN_HIGH_DB, TOP_IN_MID_DB, TOP_OUT_HIGH_DB, TOP_OUT_MID_DB = -9, -4, -20, -12
FADER_IN_FIRST, FADER_IN_HOLD = 0.2, 0.8
SWAP_BEAT = 0.25               # bars: the beat round the swap in which the isolation filters and the quick swap's highs move


ISOLATE_HZ, ISOLATE_MID_HZ, ISOLATE_OUT_HZ = 220, 400, 1200


def _isolate_lows(out, inn, B, a, b, q):
    """v9/v10: the deck without the bass through its highpass too (dj_core.js isolateLows); the outgoing's
    tail thins on to a rising highpass."""
    opens, shut, e = max(0, a - SWAP_BEAT), min(B, b + SWAP_BEAT), min(B, b + q)
    inn["hp"] = ([[opens, ISOLATE_HZ, "hold"], [a, HP_OFF, "exp"]] if opens > 0
                 else [[0, ISOLATE_HZ, "step"], [a, HP_OFF, "exp"]])
    out["hp"] = [[b, HP_OFF, "hold"], [shut, ISOLATE_HZ, "exp"]]
    if e > shut + 1e-9:
        out["hp"].append([e, ISOLATE_MID_HZ, "exp"])
    if B > e + 1e-9:
        out["hp"].append([B, ISOLATE_OUT_HZ, "exp"])


def _rising(pts):
    return [p for i, p in enumerate(pts) if not i or p[0] > pts[i - 1][0] + 1e-9]


def _eq_blend(out, inn, B, sw, q, trim=0.0):
    """v10: the one EQ blend family behind bass_swap, blend and loop_blend (dj_core.js eqBlend). `trim`: dB the
    incoming's lows stay under full from the swap (fx.low_trim_db, low_trim), opened over the last eighth."""
    e8, hold = max(1, B / 8), max(1, sw / 2)
    t = -float(trim) if trim and trim > 0 else 0.0
    # the lows step on the swap downbeat (the engine: a 25 ms edge); a hotter incoming bass comes in `trim` dB under
    inn["low"] = (_rising([[0, KILL_DB, "step"], [sw, t, "step"], [max(sw, B - e8), t, "hold"], [B, 0, "lin"]]) if t
                  else [[0, KILL_DB, "step"], [sw, 0, "step"]])
    out["low"] = [[sw, KILL_DB, "step"]]
    _isolate_lows(out, inn, B, sw, sw, q)
    if B <= 8:
        inn["fader"] = [[0, 0, "step"], [1, 0.3, "lin"], [sw, 1, "eqp"]]
        inn["high"] = [[max(0, sw - SWAP_BEAT), -6, "hold"], [sw, 0, "lin"]]
        out["high"] = [[max(0, sw - SWAP_BEAT), 0, "hold"], [sw, -9, "lin"]]
        out["fader"] = [[sw, 1, "hold"], [B, 0, "eqp"]]
        return
    top = max(hold + 0.5, sw - e8)     # the tops trade over the eighth before the swap, equal power (dj_core.js eqBlend)
    inn["fader"] = _rising([[0, 0, "step"], [1, FADER_IN_FIRST, "lin"], [hold, FADER_IN_HOLD, "eqp"], [top, 1, "lin"]])
    inn["high"] = _rising([[top, TOP_IN_HIGH_DB, "hold"], [sw, -3, "lin"], [min(B, sw + e8), 0, "lin"]])
    inn["mid"] = _rising([[top, TOP_IN_MID_DB, "hold"], [sw, 0, "lin"]])
    out["high"] = _rising([[top, 0, "hold"], [sw, -6, "lin"], [min(B, sw + e8), -9, "lin"],
                           [min(B, max(sw + e8 + 0.5, B - e8)), TOP_OUT_HIGH_DB, "lin"]])
    out["mid"] = _rising([[top, 0, "hold"], [sw, -4, "lin"], [min(B, sw + q), -6, "lin"], [B, TOP_OUT_MID_DB, "lin"]])
    out["fader"] = [[min(sw + e8, B - 1), 1, "hold"], [B, 0, "eqp"]]


def low_handover(B, up, at=None):
    """A blend's low bands handed over with gains that add to one (dj_core.js lowHandover); with `at`
    within the two bars round that bar, killed before (incoming) or after (outgoing)."""
    if at is not None:
        pts = [[0, KILL_DB, "step"]] if up else []
        for k in range(5):
            g = k / 4 if up else 1 - k / 4
            pts.append([at - 1 + k * 0.5, max(KILL_DB, 20 * math.log10(g)) if g > 0 else KILL_DB, "lin" if k else "hold"])
        return pts
    step = min(0.5, B / 4)
    pts = []
    for k in range(int(round(B / step)) + 1):
        b = k * step
        g = b / B if up else 1 - b / B
        pts.append([b, max(KILL_DB, 20 * math.log10(g)) if g > 0 else KILL_DB, "lin" if k else ("step" if up else "hold")])
    return pts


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
    """The old master compressor's gain in dB (static curve on the detector level): the step checks' curve."""
    x = db + MAKEUP_DB + CREST_DB
    over = x - THRESHOLD_DB
    gain = np.where(over <= -KNEE_DB / 2, 0.0,
                    np.where(over >= KNEE_DB / 2, over / RATIO - over,
                             (1 / RATIO - 1) * (over + KNEE_DB / 2) ** 2 / (2 * KNEE_DB)))
    return MAKEUP_DB + gain


def _limit(db):
    """The engine's master gain in dB on a beat at `db`: its makeup, less what the limiter takes off the peaks."""
    return MASTER_GAIN_DB - np.maximum(0.0, db + MASTER_GAIN_DB + CREST_DB - CEILING_DB)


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


def _full_k(track):
    """The track's own full loudness (75th percentile of its beats, dB), as lagscope's solo_beats `typ`."""
    v = track.get("_full_k")
    if v is None:
        K = powers(track)[0]
        v = track["_full_k"] = float(np.percentile(10 * np.log10(np.maximum(K, 1e-12)), 75)) if len(K) else -90.0
    return v


def _loop_index(bo, loop_bars, n, span):
    """The outgoing's beat index per beat of master()'s span for a loop mix (dj_core.js transitionWindow: the
    loop_bars bars ending one bar before the mix, played on from its second bar), the track played on elsewhere."""
    lb = int(loop_bars) * BEATS
    j = np.arange(-PRE, span - PRE)
    return np.where(j >= 0, bo - lb - BEATS + ((j + BEATS) % lb), bo + j)


def hole_excuse(out, inc, technique, bars, start, entry, swap_at=None, chop=None, loop_bars=None):
    """Per beat of master() (dB <= 0): how far under its own full level the music itself is there, as lagscope's
    mix_holes excuses a hole: the outgoing played on by itself (its fader up or not: only its own breakdown or ending
    excuses a hole), and while its fader is still up (>= 0.05) the louder of it and the incoming. v8 techswap: without
    it the limiter master's depth (checks) called the outgoing's own break a hole (go loco 1914 ... loop_blend goloco-2)."""
    fo, _, _, fi, _, _, n = _gains(technique, int(round(bars)), swap_at if technique == "bass_swap" else None,
                                   chop if technique == "chop" else None)
    span = PRE + n + POST
    Ko, Ki = powers(out)[0], powers(inc)[0]
    bi = beat_index(inc, entry) - (n if technique in FX_TECHNIQUES else 0)
    db = lambda x: 10 * np.log10(np.maximum(x, 1e-12))
    bo = beat_index(out, start)
    if loop_bars and technique in ("loop_blend", "loop_bass") and n:     # its deck replays the loop (lagscope: the deck's position)
        io = _loop_index(bo, loop_bars, n, span)
        ko = np.where((io >= 0) & (io < len(Ko)), Ko[np.clip(io, 0, len(Ko) - 1)], 0.0)
    else:
        ko = _take(Ko, bo - PRE, span)
    o = db(ko) - _full_k(out)
    i = db(_take(Ki, bi - PRE, span)) - _full_k(inc)
    playing = np.asarray(fo) >= 0.05
    playing[PRE + n:] = False                    # lagscope: out_playing only up to the mix end
    return np.minimum(np.where(playing, np.fmax(o, i), o), 0.0)


def master(out, inc, technique, bars, start, entry, swap_at=None, loop_bars=None, raw=False, chop=None, limiter=False):
    """(master dB, bass dB, out bass power heard, in bass power heard, n) per beat from
    PRE beats before the mix to POST beats after it (index PRE = the mix start). From
    the tracks' steady levels (steady()); raw: their measured beats as they are."""
    fo, glo, gro, fi, gli, gri, n = _gains(technique, int(round(bars)), swap_at if technique == "bass_swap" else None,
                                           chop if technique == "chop" else None)     # HOOK(B5): chop pattern
    span = PRE + n + POST
    bo, bi = beat_index(out, start), beat_index(inc, entry)
    if technique in FX_TECHNIQUES:
        bi -= n         # v8 exits: the entry is what the drop plays (a hip hop echo throw onto a quiet intro bar was modelled 2 bars later)
    Ko, Lo = powers(out)[:2] if raw else steady(out)
    Ki, Li = powers(inc)[:2] if raw else steady(inc)
    if loop_bars and technique in ("loop_blend", "loop_bass") and n:
        # dj_core.js transitionWindow: the loop is the loop_bars bars ending one bar before the mix, played on
        # from where the track would be on the mix downbeat (its second bar), so its first bar comes back
        # after loop_bars - 1 bars; never the bar between the loop and the mix (that once read here as the
        # last bar of every pass: tier 1 goloco-s2:1, a 2-beat hole the model did not see, 2026-12-23)
        io = _loop_index(bo, loop_bars, n, span)
        ok = (io >= 0) & (io < len(Ko))
        ko, lo = np.where(ok, Ko[np.clip(io, 0, len(Ko) - 1)], 0.0), np.where(ok, Lo[np.clip(io, 0, len(Lo) - 1)], 0.0)
    else:
        ko, lo = _take(Ko, bo - PRE, span), _take(Lo, bo - PRE, span)
    ki, li = _take(Ki, bi - PRE, span), _take(Li, bi - PRE, span)
    bass_o, bass_i = fo * glo * lo, fi * gli * li
    p = bass_o + bass_i + fo * gro * np.maximum(ko - lo, 0) + fi * gri * np.maximum(ki - li, 0)
    m = 10 * np.log10(np.maximum(p, 1e-12))
    g = _limit(m) if limiter else _compress(m)
    return m + g, 10 * np.log10(np.maximum(bass_o + bass_i, 1e-12)) + g, bass_o, bass_i, n


def switch_dips(out, inc, technique, bars, start, entry, chop=None):
    """Beats where a hard switch (a chop's stay, a drop-in's first beat) hands the master to a
    deck on its own quiet beat: the heard level falls DIP_DB from the beat before, and the deck
    the faders left out would have been DIP_DB louder there, and the heard deck is DIP_DB under
    its own steady level (a short stop, not a lasting quieter part such as an intro). steady()
    smooths a one-beat stop away as the music's own, but on a switch the mix chose that beat. v6 run: chop 1834 -> 1348
    gave the outgoing its last one-beat stay on its own stop (-10 dB, bass -15); drop_in
    1804 -> 1313 entered one beat before the incoming's drop (-9.5 dB)."""
    if technique not in SWITCH_TECHNIQUES:
        return []
    fo, _, _, fi, _, _, n = _gains(technique, int(round(bars)), None, chop if technique == "chop" else None)
    span = PRE + n + POST
    Ko, Ki = powers(out)[0], powers(inc)[0]
    ko, ki = _take(Ko, beat_index(out, start) - PRE, span), _take(Ki, beat_index(inc, entry) - PRE, span)
    So, Si = steady(out)[0], steady(inc)[0]
    so, si = _take(So, beat_index(out, start) - PRE, span), _take(Si, beat_index(inc, entry) - PRE, span)
    heard = fo * ko + fi * ki
    own = fo * so + fi * si                           # the heard deck's steady level: quiet only on this beat?
    other = (1 - np.minimum(fo, 1)) * ko + (1 - np.minimum(fi, 1)) * ki     # the deck the faders left out
    db = lambda x: 10 * np.log10(np.maximum(x, 1e-12))
    # a lasting quieter part (a chop into an intro) is the chop heard on purpose; a one-beat stop is not
    return [k - PRE for k in range(PRE, min(PRE + n + 2, span))           # the switches and the beat after the last
            if db(heard[k]) < db(heard[k - 1]) - DIP_DB and db(heard[k]) < db(other[k]) - DIP_DB
            and db(heard[k]) < db(own[k]) - DIP_DB]


LOOP_TECHNIQUES = ("loop_blend", "loop_bass")
# A loop replays its bars out of their place: lagscope judges a step "mix-made" when the master moves more
# than the outgoing would have moved played on (its solo at the deck's position), so the loop's own short
# stops, its seam and its start against the bar before the mix all count, where steady() calls the same
# moves the music. loop_made() takes that part from the measured beats. The model's master is calmer than
# the rendered one (its compressor, its bands): fitted on tier 1 renders of 20 loop mixes with the loop
# armed (2026-12-23), every fail made >= 1.8 dB or a bass step >= 4.3 dB here, the passes up to 1.7 / 3.3
# (one pass at 2.0 / 6.5 is given up: the planner loses one loop, the listener no step).
LOOP_STEP_DB = 1.75
LOOP_BASS_DB = 4.0


def _made(step, solo):
    """lagscope.mix_made's rule: the part of a step the solo would not have made, never more than the step."""
    rest = step - solo
    return np.where(np.sign(step) == np.sign(rest), np.sign(step) * np.minimum(np.abs(step), np.abs(rest)), 0.0)


def loop_made(out, inc, technique, bars, start, entry, loop_bars):
    """(loudness, bass) dB: the largest step of a loop mix's master (measured beats, as heard) that the same
    mix with the outgoing played on would not make, over the steps lagscope counts (beat -1 .. the mix end + STEP_AFTER)."""
    ml, bl, _, _, n = master(out, inc, technique, bars, start, entry, None, loop_bars, True)
    mr, br, _, _, _ = master(out, inc, technique, bars, start, entry, None, None, True)
    a, z = PRE - 1, PRE + n + STEP_AFTER + 1
    sk = _made(np.diff(ml[a - 1:z]), np.diff(mr[a - 1:z]))
    sb = _made(np.diff(bl[a - 1:z]), np.diff(br[a - 1:z]))
    return float(sk[int(np.argmax(np.abs(sk)))]), float(sb[int(np.argmax(np.abs(sb)))])


def _made1(step, solo):
    """lagscope mix_made: the part of a heard step the solo track that dominates would not make by itself
    (the whole step when its solo step is unknown: nothing of it played the beat before)."""
    if solo is None or not np.isfinite(solo):
        return step
    rest = step - solo
    return math.copysign(min(abs(step), abs(rest)), step) if (step > 0) == (rest > 0) and step != 0 else 0.0


def switch_step(out, inc, technique, bars, start, entry):
    """(loudness, bass) dB the hard switch of an FX technique (FX_TECHNIQUES) makes on its drop (a fall there is a
    fault, a rise is the drop: lagscope FX_EXITS), as lagscope's mix-made rule judges it: the measured beats as they are (not steady(): on a switch the beat pattern of the
    two decks meets on one beat), less the dominant track's own step there (the incoming's from the beat before
    its entry: unknown before its first beat, then the whole step counts). None for other techniques.
    v8 exits: a spinback onto a record's quiet first beat (hip hop 1584 -> 2453) passed the steady model (-2.2 dB
    bass: the median smooths one beat away) and measured -25 dB on the drop."""
    if technique not in FX_TECHNIQUES:
        return None
    n = mix_beats(technique, bars)
    m, b, bo_, bi_, _ = master(out, inc, technique, bars, start, entry, raw=True)
    k = PRE + n
    if k >= len(m):
        return None
    Ko, Lo, _ = powers(out)
    Ki, Li, _ = powers(inc)
    io, ii = beat_index(out, start) + n, beat_index(inc, entry)
    db = lambda x: 10 * np.log10(max(float(x), 1e-12))

    def own(K, i):
        return db(K[i]) - db(K[i - 1]) if 1 <= i < len(K) else None
    Si = steady(inc)
    res = []
    for P, (Ao, Ai), Ss in ((m, (Ko, Ki), Si[0]), (b, (Lo, Li), Si[1])):
        o_heard = (Ao[io - 1] if 0 <= io - 1 < len(Ao) else 0.0)        # the outgoing's last beat (its fader shuts on the drop)
        i_heard = (Ai[ii] if 0 <= ii < len(Ai) else 0.0)                 # the incoming's first heard beat
        solo = own(Ai, ii) if i_heard >= o_heard else own(Ao, io)
        made = _made1(float(P[k] - P[k - 1]), solo)
        # v8 exits: the incoming lands at its full level on the drop, not on a pickup beat under it: hip hop
        # 1627 -> 1661 scratched onto a first beat whose bass came in one beat later (-39.8 dB against its own -24.4)
        # and measured -11.6 dB bass on the drop; the outgoing's own dip beat right before hid it from the step
        land = db(Ai[ii]) - db(Ss[ii]) if 0 <= ii < len(Ai) and ii < len(Ss) else 0.0
        res.append(round(min(made, land, 0.0) if land < 0 else made, 1))
    return tuple(res)


def swap_step(out, inc, bars, start, entry, swap_at=None):
    """(loudness, bass, land) dB on a bass swap's low swap beat (dj_core.js: the lows switch on one downbeat), from
    the measured beats as they are, as lagscope's mix-made rule judges the step there (the dominant track's own step
    taken off), and land = the incoming's bass on that beat against its own steady bass (a swap onto its quiet beat).
    None when the mix has no swap bar. v8 tier 2 (2026-12-24): steady() smoothed a pumping outgoing bass (-26 / -34 dB
    on alternate beats, go loco 1396 -> 1394) to +2.5 dB at the swap; the swap came after a quiet beat and measured
    +11.6 dB bass, +4.4 dB loudness; hip hop 2450 -> 1582 swapped onto the incoming's quiet beat (9 dB under its own)."""
    B = int(round(bars))
    if B < 2:
        return None
    sa = swap_at if swap_at and 0 < swap_at < 1 else 0.5
    sw = min(B - 1, max(1, int(round(B * sa)))) * BEATS
    m, b, _, _, _ = master(out, inc, "bass_swap", bars, start, entry, swap_at, raw=True)
    k = PRE + sw
    if k >= len(m):
        return None
    Ko, Lo, _ = powers(out)
    Ki, Li, _ = powers(inc)
    io, ii = beat_index(out, start) + sw, beat_index(inc, entry) + sw
    db = lambda x: 10 * np.log10(max(float(x), 1e-12))

    def own(A, i):
        return db(A[i]) - db(A[i - 1]) if 1 <= i < len(A) else None
    res = []
    for P, (Ao, Ai) in ((m, (Ko, Ki)), (b, (Lo, Li))):
        o_heard = Ao[io - 1] if 0 <= io - 1 < len(Ao) else 0.0
        i_heard = Ai[ii] if 0 <= ii < len(Ai) else 0.0
        solo = own(Ai, ii) if i_heard >= o_heard else own(Ao, io)
        res.append(round(_made1(float(P[k] - P[k - 1]), solo), 1))
    Sl = steady(inc)[1]
    res.append(round(float(db(Li[ii]) - db(Sl[ii])), 1) if 0 <= ii < min(len(Li), len(Sl)) else 0.0)
    return tuple(res)


LOW_TRIM_MAX = 4.0          # dB: the most the incoming's lows are trimmed on the swap (dj_core.js eqBlend, fx.low_trim_db)
LOW_TRIM_MIN = 1.5          # dB: a smaller mismatch between the two basslines is left alone
LOW_TRIM_BEATS = 16         # the basslines compared over these beats before (outgoing) and after (incoming) the swap


def low_trim(out, inc, bars, start, entry, swap_at=None):
    """dB taken off the incoming's low shelf from the swap downbeat (dj_core.js eqBlend: back to full over the
    mix's last eighth, once the outgoing is thin): the incoming's steady bass over the LOW_TRIM_BEATS after the
    swap against the outgoing's over the beats before it, when the incoming's comes in hotter; 0 when it does not,
    or by under LOW_TRIM_MIN. A DJ's hand on the gain at the swap: two records at the same loudness whose basslines
    sit 5 dB apart (v10 tier 1, techno 1747 -> 1795, an 8-bar swap at bar 2: +3.0 dB loudness and a 5.4 dB bass
    step on the swap beat, the one render of 18 that failed)."""
    B = int(round(bars))
    if B < 2:
        return 0.0
    sa = swap_at if swap_at and 0 < swap_at < 1 else 0.5
    sw = min(B - 1, max(1, int(round(B * sa)))) * BEATS
    Lo, Li = steady(out)[1], steady(inc)[1]
    io, ii = beat_index(out, start) + sw, beat_index(inc, entry) + sw
    before, after = Lo[max(0, io - LOW_TRIM_BEATS):io], Li[ii:ii + LOW_TRIM_BEATS]
    if len(before) < LOW_TRIM_BEATS // 2 or len(after) < LOW_TRIM_BEATS // 2:
        return 0.0
    db = lambda x: 10 * math.log10(max(float(x), 1e-12))
    diff = db(np.mean(after)) - db(np.mean(before))
    if diff < LOW_TRIM_MIN:
        return 0.0
    return float(min(LOW_TRIM_MAX, round(diff * 2) / 2))


MADE_TECHNIQUES = ("blend", "filter")       # gradual moves with no own mix-made check (bass_swap: swap_step, loops: loop_made)


def blend_made(out, inc, technique, bars, start, entry, chop=None):
    """(loudness, bass) dB: the largest step of the master on the measured beats (as heard) that the two decks'
    own steps (each weighed by its heard share) do not explain, over the steps lagscope counts: lagscope's mix-made rule on a gradual mix. None for
    other techniques. v8 tier 2 (2026-12-24): hip hop 1652 -> 1621 (blend, 4 bars at 90): the steady levels
    smoothed both tracks' uneven bass beats flat; mid-blend the beats met on the outgoing's weak bass beat while
    the incoming's lows were still down, measured -6.3 dB mix-made bass (raw model: -33 dB against -24)."""
    if technique not in MADE_TECHNIQUES:
        return None
    fo, glo, gro, fi, gli, gri, n = _gains(technique, int(round(bars)), None, chop)
    span = PRE + n + POST
    Ko, Lo = powers(out)[:2]
    Ki, Li = powers(inc)[:2]
    ko, lo = _take(Ko, beat_index(out, start) - PRE, span), _take(Lo, beat_index(out, start) - PRE, span)
    ki, li = _take(Ki, beat_index(inc, entry) - PRE, span), _take(Li, beat_index(inc, entry) - PRE, span)
    m, b, _, _, _ = master(out, inc, technique, bars, start, entry, raw=True, chop=chop)
    ho = fo * (glo * lo + gro * np.maximum(ko - lo, 0))
    hi = fi * (gli * li + gri * np.maximum(ki - li, 0))
    db = lambda x: 10 * np.log10(np.maximum(x, 1e-12))
    a, z = PRE - 1, PRE + n + STEP_AFTER + 1
    ks = np.arange(a, min(z, span))
    # lagscope (v8 tier 2): both decks' own steps, each weighed by its heard share on the beat before
    hbo, hbi = fo * glo * lo, fi * gli * li
    wsum = lambda w1, w2, r1, r2: db((w1 * r1 + w2 * r2) / np.maximum(w1 + w2, 1e-12))
    rat = lambda x: np.maximum(x[ks], 1e-12) / np.maximum(x[ks - 1], 1e-12)
    so = wsum(ho[ks - 1], hi[ks - 1], rat(ko), rat(ki))
    sbo = wsum(hbo[ks - 1], hbi[ks - 1], rat(lo), rat(li))
    sk = _made(m[ks] - m[ks - 1], so)
    sb = _made(b[ks] - b[ks - 1], sbo)
    return float(sk[int(np.argmax(np.abs(sk)))]), float(sb[int(np.argmax(np.abs(sb)))])


SPIN_BEATS = {"spinback": 1, "brake": 2}   # dj_core.js fxSpec defaults (the planner sets no spin_beats / brake_beats)


def spin_quiet(out, technique, bars, start):
    """Beats (mix beat numbers) a spinback or brake spins where the outgoing's own bass is DIP_DB under its steady
    bass: the spin starts from a weak beat and the low end falls away before the drop. v8 tier 1 hiphop:10
    (1679 -> 2449): the spun last beat was the outgoing's quiet bass beat (-33.7 dB against -24.9), measured as a
    -6.1 dB mix-made bass step (raw -17) on the spin; a DJ spins back from a full beat."""
    nb = SPIN_BEATS.get(technique)
    if not nb:
        return []
    n = mix_beats(technique, bars)
    L = powers(out)[1]
    S = steady(out)[1]
    bo = beat_index(out, start)
    db = lambda x: 10 * np.log10(max(float(x), 1e-12))
    return [j for j in range(max(0, n - nb), n)
            if 0 <= bo + j < min(len(L), len(S)) and db(L[bo + j]) < db(S[bo + j]) - DIP_DB]


def checks(out, inc, technique, bars, start, entry, swap_at=None, loop_bars=None, curve=False, raw=False, chop=None):
    """lagscope's level checks on the modelled master: a dict with step (largest
    beat step, signed), step_min (worst drop), bass, bass_min, hole (beats),
    silence (beats), clash (beats with both basslines full), and `faults`: the
    kinds that fail as lagscope would fail them. On the steady levels: what the mix
    does, not the tracks' own beat pattern (raw: both, as lagscope hears it).
    The checks added since (v8-v10: the step up onto an exit's drop allowed, a hole excused by the outgoing's own
    breakdown, a loop's own step, a switch onto a quiet beat, the swap beat, the made blend, the quiet beat under a
    spin) are the clean style's (rulebook.clean_set): the default style is judged as before."""
    clean = rulebook.clean_set()
    m, b, bo, bi, n = master(out, inc, technique, bars, start, entry, swap_at, loop_bars, raw, chop)
    ref = sorted(m[:PRE].tolist())[PRE // 2]
    a, z = PRE - 1, PRE + n + STEP_AFTER + 1        # steps onto beats -1 .. n + STEP_AFTER
    st, sb = np.diff(m[a - 1:z]), np.diff(b[a - 1:z])
    if clean and technique in FX_TECHNIQUES and n + 1 < len(st):
        # v8 exits (as lagscope's FX_EXITS): the incoming dropped on the downbeat may hit fuller than the thrown-out
        # outgoing (a step UP onto the drop is the drop); a fall there, or a step anywhere else, still counts
        st, sb = st.copy(), sb.copy()
        st[n + 1], sb[n + 1] = min(st[n + 1], 0.0), min(sb[n + 1], 0.0)
    i, k = int(np.argmax(np.abs(st))), int(np.argmax(np.abs(sb)))
    res = {"step": float(st[i]), "step_min": float(st.min()), "bass": float(sb[k]), "bass_min": float(sb.min())}
    # holes and silence as measured: a two-beat stop in the music is still a gap in the mix
    mr = master(out, inc, technique, bars, start, entry, swap_at, loop_bars, True, chop, limiter=True)[0]   # the depth as the limiter master plays it
    ref_r = sorted(mr[:PRE].tolist())[PRE // 2]
    if clean:
        exc = hole_excuse(out, inc, technique, bars, start, entry, swap_at, chop, loop_bars)[:len(mr)]
        res["hole"] = int(np.count_nonzero((mr - ref_r - exc)[PRE:] < -HOLE_DB))
    else:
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
    if clean and loop_bars and technique in LOOP_TECHNIQUES and n:
        res["loop_step"], res["loop_bass"] = loop_made(out, inc, technique, bars, start, entry, loop_bars)
        if abs(res["loop_step"]) > LOOP_STEP_DB and "step" not in faults:
            faults.append("step")
        if abs(res["loop_bass"]) > LOOP_BASS_DB and "bass" not in faults:
            faults.append("bass")
    if res["hole"] and not (clean and technique == "segue"):    # (clean) a segue's pause after a hard ending is meant (radio style), like its silence
        faults.append("hole")
    if res["silence"] and technique != "segue":    # a segue's pause between two songs is meant
        faults.append("silence")
    if res["clash"] >= CLASH_BEATS:
        faults.append("clash")
    if clean:
        res["dip"] = switch_dips(out, inc, technique, bars, start, entry, chop)
        if res["dip"]:
            faults.append("dip")
        res["switch"] = switch_step(out, inc, technique, bars, start, entry)
        if res["switch"] and res["switch"][0] < -(STEP_DB - SWITCH_MARGIN_DB) and "step" not in faults:
            faults.append("step")
        if res["switch"] and res["switch"][1] < -(BASS_STEP_DB - SWITCH_MARGIN_DB) and "bass" not in faults:
            faults.append("bass")
        res["swap"] = swap_step(out, inc, bars, start, entry, swap_at) if technique == "bass_swap" else None
        if res["swap"]:
            if abs(res["swap"][0]) > STEP_DB - SWITCH_MARGIN_DB and "step" not in faults:
                faults.append("step")
            if (abs(res["swap"][1]) > BASS_STEP_DB - SWITCH_MARGIN_DB or res["swap"][2] < -DIP_DB) and "bass" not in faults:
                faults.append("bass")
        res["made"] = blend_made(out, inc, technique, bars, start, entry, chop)
        if res["made"]:
            if abs(res["made"][0]) > STEP_DB - SWITCH_MARGIN_DB and "step" not in faults:
                faults.append("step")
            if abs(res["made"][1]) > BASS_STEP_DB - SWITCH_MARGIN_DB and "bass" not in faults:
                faults.append("bass")
        res["spin_quiet"] = spin_quiet(out, technique, bars, start)
        if res["spin_quiet"] and "bass" not in faults:
            faults.append("bass")
    res["faults"] = faults
    if curve:
        res["curve"] = m - ref
    return res
