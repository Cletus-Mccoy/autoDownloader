"""Effect placement: which tempo-synced effect a DJ would use, where, for how
long and how wet, per genre, set phase and moment (builds, breakdowns,
drops, phrase ends, echo outs, transitions). It writes tracks[i]["effects"]
(track file seconds, deck "self") and transition["effects"] (beats from the
transition's first downbeat, deck "out"/"in"), in the EFFECT form of
dj-perform-contract.md section 3, for dj_fx.js to play.

Restraint is the point (research 1.2: "pick one or two go-to effects and use
them tastefully"; setstats: the pros add few audible effects beyond what the
records already hold). So:
- densities are ceilings (taste.DENSITY, research 6.1 with the measured rows
  of dj-perform-setstats.md), scaled by the occasion and the phase; the only
  floor is against NO_FX_DESERT in peak techno / hard / hardcore / EDM;
- the hardware limit of the DJM-900NXS2: one time effect plus one colour
  effect per channel, at most two channels with effects;
- every effect needs a moment and a purpose (a recipe of research 1.4), and
  passes the critic rules of research 1.5 before it is placed (check() runs
  the same rules again over the whole plan, after the other steps).

Numbers are marked (S) sourced, (M) measured, (E) estimated, as in the research.
"""

import bisect
import math
import re
from dataclasses import dataclass

from . import critic, levels, rulebook, taste, tricks

# The legacy DJTricks names this step places as effects instead (tricks.place_tricks skips them; contract 2.4).
TRICK_NAMES = ("echo_throw", "ping_pong", "ramp_delay", "gater", "flanger", "filter_dip", "noise_riser")
LEGACY = {"echo_throw": "echo", "ping_pong": "ping_pong", "ramp_delay": "spiral", "gater": "gate",
          "flanger": "flanger", "filter_dip": "filter", "noise_riser": "noise"}

# dj_fx.js (contract 2.3)
TYPES = ("echo", "ping_pong", "delay", "spiral", "filter", "flanger", "phaser", "gate", "roll", "masher", "crush",
         "noise", "reverb", "tape_stop", "pitch", "pump")
UNIT_OF = {"filter": "color", "noise": "color", "crush": "color"}          # the rest: "beat"
TIME_TYPES = ("echo", "ping_pong", "delay", "spiral", "reverb")
NEEDS_WORKLET = ("crush", "pitch", "tape_stop")
FAMILY = {"echo": "echo", "ping_pong": "echo", "delay": "echo", "spiral": "riser", "reverb": "space",
          "filter": "filter", "flanger": "mod", "phaser": "mod", "gate": "gate", "pump": "gate", "roll": "roll",
          "masher": "roll", "crush": "crush", "noise": "riser", "pitch": "riser", "tape_stop": "stop"}
FX_FAMILIES = ("echo", "space", "filter", "gate", "riser", "mod", "crush", "stop")
# transition techniques that already are an effect: they use up the family's budget and count for FX_REPEAT
TECHNIQUE_FAMILY = {"echo_out": "echo", "echo_throw": "echo", "reverb_wash": "space", "spinback": "stop",
                    "brake": "stop"}
NO_FX_TECHNIQUES = ("segue", "scratch_in", "breakdown_swap", "chop")    # leave these alone (E)
CUT_TECHNIQUES = ("cut",)
# v8 (rulebook.HARD_SWITCHES): a drop-in gets a lead-in too, on the outgoing's breakdown into the switch
# (a reverb impact on the drop, a ramp delay or a noise riser over the build); it was left alone until v8
LEAD_IN_TECHNIQUES = ("drop_in",)
LEAD_IN_WEIGHT = 0.3             # lead_ins: a cut recipe the style's taste leaves out still has this weight (E)
SWAP_TECHNIQUES = ("bass_swap",)
BLEND_TECHNIQUES = ("blend", "loop_blend", "loop_bass", "filter")

HARDCORE_BPM = 160.0             # research: hardcore/gabber 160-200 BPM (S)
HARDCORE_WORDS = ("gabber", "hardcore", "harcore", "hardstyle", "frenchcore", "thunderdome", "uptempo")
DEEP_WORDS = ("deep",)
FULL_STYLES = ("downtempo", "ambient", "jazz", "classical", "songs", "rock", "metal_punk", "country", "latin_live",
               "world")

VARIETY_REPEAT = 0.4             # the family just used weighs this much in the next pick (research 1.2: variety) (E)
CREDIT_CAP = 1.5                 # no burst of saved-up effects after a long dry stretch (E)
MAX_IN_TRACK = 2                 # in-track effects on one track, at most (calm phases: 1) (E)
FX_MIN_GAP_BEATS = 16            # an in-track effect this far from any other trick or effect on its deck (E)
GRID_TOL_S = 0.006               # FX_OFF_GRID: an in-track on/off within this of a beat of the track's grid (E)
WET_HOT_SUM = 1.2                # proxy for the gain model: time-effect wet summed over channels at once (E)
AUDIBLE_TAIL = 10 ** (taste.TAIL_OVER_VOCAL_DB / 20)   # a tail counts as heard over a vocal above this
SILENT = 0.001                   # -60 dB: a tail's natural end (E)
PROBE = 0.25                     # beats between the samples of the wet model (E)
AUDIBLE_DB = -12.0               # FX_ON_SILENT_DECK: a deck's fader at an effect's start at least this (E)
EPS_BEATS = 0.05                 # on/off within this of a drop counts as on it (file seconds are rounded to ms)


@dataclass(frozen=True)
class Recipe:
    name: str
    type: str
    where: str            # "track" (in-track), "cut", "swap" (up to a bass swap), "blend" (over a long blend)
    moment: str           # build | breakdown | phrase_end | echo_out | drop | transition
    max_beats: float      # research 6.2: the longest "on" (FX_LONG)
    showpiece: str = ""   # a taste.SHOWPIECES name

    @property
    def family(self):
        return FAMILY[self.type]


# research 6.2 max lengths: echo out 4 + tail; throw a 1-beat send; reverb wash 4; reverb in a breakdown 8-32 bars;
# filter ride 8-16 bars; filter dip 1-4 bars; trans/gate 2 bars (4 max); noise riser 8-16 bars; flanger/phaser
# 8-32 bars; spiral 8 bars; pitch riser 1 bar; crush 1-4 bars; tape stop / brake 4 beats
RECIPES = {r.name: r for r in (
    # around a cut (research 1.4 recipes 1, 2, 5, 6, 11; 10 is the rulebook's spinback technique)
    Recipe("echo_out", "echo", "cut", "echo_out", 4),             # 1/2 or 1 beat, ramp to max, cut on the one (S n1arash)
    Recipe("echo_freeze", "echo", "cut", "echo_out", 2),          # echo freeze on A, B slammed on the one (S djtt)
    Recipe("reverb_out", "reverb", "cut", "echo_out", 4),         # reverb wash, B after the breath (S n1arash)
    Recipe("reverb_impact", "reverb", "cut", "drop", 4, "impact"),  # wash, cut, B's drop on the one, tail <= 1 beat (S)
    Recipe("gate_cut", "gate", "cut", "build", 16),               # trans 1/8 -> 1/16 over the last bars (E)
    Recipe("spiral_cut", "spiral", "cut", "build", 32),           # ramp delay into the drop (TR 6.2, E)
    Recipe("noise_cut", "noise", "cut", "build", 64),             # noise riser in 8 bars before, cut on the one (S n1arash)
    Recipe("tape_stop_exit", "tape_stop", "cut", "echo_out", 4),  # exit with attitude (TR 2.7)
    # up to a bass swap (recipe 4: HP on A to ~2 o'clock over 8-16 bars, centre when B drops)
    Recipe("filter_swap", "filter", "swap", "build", 64),
    Recipe("noise_swap", "noise", "swap", "build", 64),
    Recipe("gate_swap", "gate", "swap", "build", 16),
    # over a long blend
    Recipe("filter_out", "filter", "blend", "transition", 64),    # HP ride out (S n1arash, TR 2.6)
    Recipe("filter_in", "filter", "blend", "transition", 64),     # LP 300-500 Hz -> open (TR 2.6)
    Recipe("phaser_blend", "phaser", "blend", "transition", 128),  # the 70s nod over a long blend (S pioneer)
    # in the track
    Recipe("echo_throw", "echo", "track", "phrase_end", 1),       # last word/snare of a phrase, 30-40 % (S digitaldjtips)
    Recipe("ping_pong_throw", "ping_pong", "track", "phrase_end", 1),
    Recipe("reverb_throw", "reverb", "track", "phrase_end", 1),   # recipe 3: the last clap of a phrase (E)
    Recipe("echo_stop", "echo", "track", "breakdown", 1),         # setstats: at a stop within 8 bars before a drop (M)
    Recipe("hp_sweep", "filter", "track", "phrase_end", 16),      # setstats: hp 1.5-5 bars ending on a phrase start (M)
    Recipe("filter_dip", "filter", "track", "phrase_end", 16),    # LP dip over the last bar(s), open on the one (S musicradar)
    Recipe("noise_build", "noise", "track", "build", 64),
    Recipe("spiral_build", "spiral", "track", "build", 32),
    Recipe("gate_build", "gate", "track", "build", 16),
    Recipe("crush_build", "crush", "track", "build", 16),         # grit 1-2 bars before a drop (S thomann)
    Recipe("pitch_riser", "pitch", "track", "build", 4),          # +12 st over the last bar (TR 6.2)
    Recipe("flanger_breakdown", "flanger", "track", "breakdown", 128),   # 16-32 beat cycles, quiet parts only (S thomann)
    Recipe("phaser_breakdown", "phaser", "track", "breakdown", 128),
    Recipe("reverb_breakdown", "reverb", "track", "breakdown", 128),     # trance: ~50 % in breakdowns (TR 2.6)
)}

# Which recipes a style reaches for, and how much (research 1.3 per genre; setstats for the measured styles). (E)
STYLE_RECIPES = {
    # Awakenings: the one throw was 1 beat at a stop; techno FX are single clear gestures, HP rides and
    # reverb throws on phrase ends, slow flanger/phaser over breakdowns, a ramp delay into a peak drop
    "techno": {"filter_swap": 3, "filter_out": 3, "hp_sweep": 3, "filter_dip": 1, "reverb_throw": 2,
               "echo_throw": 1, "reverb_impact": 1, "flanger_breakdown": 1, "phaser_breakdown": 1,
               "spiral_build": 0.5, "spiral_cut": 0.5, "noise_build": 0.3, "gate_build": 0.3, "echo_out": 0.5},
    # Brutalismus: echo throws 3/4 or 1/2 beat at a stop before a drop; short violent gestures (research 1.3)
    "hard_techno": {"echo_stop": 4, "echo_freeze": 3, "echo_throw": 1, "reverb_impact": 1, "hp_sweep": 1,
                    "filter_swap": 1, "crush_build": 1, "gate_build": 0.5, "gate_cut": 0.5, "noise_cut": 0.5,
                    "noise_build": 0.3},
    # Thunderdome: throws inside transitions on a phrase start, filter at cuts, a gate before a drop at the
    # peak, a riser, a spinback-like exit; reverb or echo on the last kick before a cut (research 1.3)
    "hardcore": {"echo_freeze": 3, "filter_swap": 2, "hp_sweep": 2, "filter_dip": 1, "reverb_impact": 1,
                 "gate_cut": 0.5, "gate_build": 0.5, "noise_swap": 0.5, "noise_cut": 0.5, "pitch_riser": 0.3,
                 "tape_stop_exit": 0.5},
    "house": {"filter_out": 3, "filter_in": 2, "filter_swap": 2, "filter_dip": 2, "echo_out": 2, "echo_throw": 2,
              "ping_pong_throw": 0.5, "reverb_throw": 1, "phaser_breakdown": 0.5, "noise_build": 0.2},
    "deep_house": {"filter_in": 2, "filter_out": 1, "echo_out": 1, "filter_dip": 0.5, "reverb_throw": 0.3},
    "tech_house": {"echo_throw": 2, "filter_dip": 2, "hp_sweep": 2, "gate_build": 2, "gate_swap": 1,
                   "noise_build": 1, "noise_swap": 1, "spiral_build": 1, "echo_out": 1, "reverb_throw": 1,
                   "filter_swap": 2, "crush_build": 0.3},
    "trance": {"filter_out": 2, "filter_in": 2, "filter_swap": 2, "reverb_breakdown": 2, "reverb_out": 1,
               "noise_swap": 2, "noise_build": 2, "spiral_build": 1, "echo_throw": 1, "reverb_impact": 0.5},
    "dnb": {"echo_out": 3, "filter_dip": 2, "hp_sweep": 1, "filter_swap": 2, "echo_throw": 1, "tape_stop_exit": 0.5,
            "gate_swap": 0.3},
    "hiphop": {"echo_out": 4, "echo_throw": 2, "ping_pong_throw": 1, "tape_stop_exit": 1, "filter_dip": 0.5},
    "pop": {"echo_out": 3, "echo_throw": 1, "reverb_out": 1, "reverb_impact": 0.5, "filter_out": 1, "filter_dip": 1,
            "filter_swap": 1, "tape_stop_exit": 0.3},
    "open_format": {"echo_out": 3, "echo_throw": 1, "reverb_out": 1, "reverb_impact": 0.5, "filter_dip": 1,
                    "gate_cut": 0.5, "tape_stop_exit": 0.5},
    "disco": {"echo_out": 1, "filter_dip": 1, "phaser_blend": 1, "filter_out": 1, "filter_in": 1},
    "afro": {"echo_out": 3, "filter_in": 1, "filter_dip": 1, "filter_out": 1, "reverb_throw": 0.5},
    "latin_club": {"echo_out": 3, "echo_throw": 1, "filter_dip": 0.5, "tape_stop_exit": 0.5},
    "reggae": {"echo_throw": 3, "echo_out": 2, "reverb_throw": 2, "filter_dip": 0.5},
    "full": {"echo_out": 1, "reverb_out": 1},
}


# ── style, scale, budget ──────────────────────────────────────────────────

def _text(playlist):
    return " " + " ".join(re.findall(r"[a-z0-9]+", str(playlist or "").lower().replace("_", " "))) + " "


def _hardcore(playlist, bpm):
    return any(f" {w} " in _text(playlist) for w in HARDCORE_WORDS) or bool(bpm and float(bpm) >= HARDCORE_BPM)


def fx_style(style, playlist=None, bpm=None, hard=False):
    """The taste.DENSITY / BANS row for a rulebook style plus what the playlist says:
    hardcore and deep / tech house are sub-profiles (research 1.3, 6.1)."""
    if style == "hard_techno" or hard:
        return "hardcore" if _hardcore(playlist, bpm) else "hard_techno"
    if style == "house":
        text = _text(playlist)
        if any(f" {w} " in text for w in DEEP_WORDS):
            return "deep_house"
        if any(f" {w} " in text for w in tricks.EDM_WORDS):
            return "tech_house"
        return "house"
    if style == "funk_soul":
        return "disco"
    if style in FULL_STYLES:
        return "full"
    if style in taste.DENSITY:
        return style
    return "pop"                         # an unknown playlist: the moderate open-format middle (E)


def pair_fx_style(out, inc, hard=False):
    a = rulebook.track_style(out.get("playlist"), out.get("bpm_work") or out.get("bpm"))
    b = rulebook.track_style(inc.get("playlist"), inc.get("bpm_work") or inc.get("bpm"))
    style = rulebook.pair_style(a, b, hard)
    if style == "hard_techno" or hard:
        both = all(_hardcore(t.get("playlist"), t.get("bpm")) for t in (out, inc))
        return "hardcore" if both else "hard_techno"
    pl = f"{out.get('playlist') or ''} {inc.get('playlist') or ''}"
    return fx_style(style, pl, max(float(out.get("bpm") or 0), float(inc.get("bpm") or 0)), False)


def _interp(points, x):
    if x <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return points[-1][1]


def scale_for(event, phase):
    """How much of a style's peak density this moment gets: the phase (research 6: warm-up 0.4, build 0.8,
    peak 1.0, wind-down 0.6, or by its energy), a hard phase 1.2x, a calm event (dinner, lounge) 0.1x."""
    if not phase:
        return 1.0
    name = str(phase.get("name") or "").lower()
    name = taste.PHASE_ALIASES.get(name, name)
    energy = phase.get("energy")
    if name in taste.PHASE_SCALE:
        s = taste.PHASE_SCALE[name]
    elif energy is not None:
        s = _interp(taste.SCALE_BY_ENERGY, float(energy))
    else:
        s = 1.0
    if phase.get("hard"):
        s *= taste.HARD_PHASE_SCALE
    energies = [float(p["energy"]) for p in (event or {}).get("phases") or [] if p.get("energy") is not None]
    if energies and max(energies) < taste.CALM_EVENT_ENERGY:
        s = min(s, taste.CALM_EVENT_SCALE)
    return s


def density(style, family):
    return (taste.DENSITY.get(style) or taste.DENSITY["pop"]).get(family, (0, 0, "E"))


def banned(style, name):
    return name in (taste.BANS.get(style) or ())


# ── one effect on the set clock (placement and check use the same view) ──

class Item:
    """An effect seen on the set clock with what the rules need around it.
    Beats are relative to the effect's start (b = 0 is its on)."""
    __slots__ = ("eff", "owner", "i", "style", "t0", "wb", "channel", "drops", "vocal_next", "vocal_own", "hooks",
                 "grid_ok", "gain")

    def __init__(self, eff, owner, i, style, t0, wb, channel, drops=(), vocal_next=None, vocal_own=None, hooks=(),
                 grid_ok=True):
        self.eff, self.owner, self.i, self.style = eff, owner, i, style
        self.t0, self.wb, self.channel = t0, wb, channel
        self.drops, self.hooks, self.grid_ok = list(drops), list(hooks), grid_ok
        self.vocal_next = vocal_next or (lambda b0, b1: None)
        self.vocal_own = vocal_own or (lambda b0, b1: None)
        self.gain = 1.0                      # the deck's fader at the effect's start (transitions: levels curves)

    type = property(lambda s: s.eff["type"])
    family = property(lambda s: FAMILY.get(s.eff["type"], s.eff["type"]))
    unit = property(lambda s: s.eff.get("unit") or UNIT_OF.get(s.eff["type"], "beat"))
    recipe = property(lambda s: s.eff.get("recipe") or "")
    beats = property(lambda s: float(s.eff.get("beats") or 0))
    tail = property(lambda s: float(s.eff.get("tail_beats") or 0))
    is_time = property(lambda s: s.eff["type"] in TIME_TYPES)
    t_on = property(lambda s: s.t0 + s.beats * s.wb)
    t_end = property(lambda s: s.t0 + (s.beats + s.tail) * s.wb)

    def name(self):
        where = f"track {self.i}" if self.owner == "track" else f"transition {self.i}->{self.i + 1}"
        return f"{self.recipe or self.type} ({where}, {self.t0 / 60:.1f} min)"


def _param(eff, key, default=None):
    return (eff.get("params") or {}).get(key, default)


def _curve(eff, param, default):
    """Points of one automated parameter: [(beat, value, kind)]; a lone default when it has none."""
    pts = sorted(((float(a[0]), float(a[2]), a[3]) for a in eff.get("auto") or [] if a[1] == param),
                 key=lambda p: p[0])
    return pts or [(0.0, float(default), "step")]


def _value(pts, b):
    """The curve at beat b: each point's kind says how the value gets there (dj_core.js curves)."""
    v = pts[0][1]
    for (b0, v0, _), (b1, v1, kind) in zip(pts, pts[1:]):
        if b >= b1:
            v = v1
            continue
        if b > b0 and kind in ("lin", "exp", "eqp") and b1 > b0:
            v = v0 + (v1 - v0) * (b - b0) / (b1 - b0)
        break
    return v


def _peak(eff, default=0.4):
    return max(v for _, v, _ in _curve(eff, "wet", _param(eff, "wet", default)))


DEFAULT_WET = {"echo": 0.5, "ping_pong": 0.4, "delay": 0.4, "spiral": 0.4, "reverb": 0.4, "filter": 1.0,
               "flanger": 0.5, "phaser": 0.5, "gate": 1.0, "roll": 1.0, "masher": 1.0, "crush": 0.7, "noise": 1.0,
               "tape_stop": 1.0, "pitch": 0.5, "pump": 0.5}


def decay_per_beat(eff, wb):
    """How a time effect's tail falls per beat (amplitude factor), 0 for a non-time effect."""
    t = eff["type"]
    if t in ("echo", "ping_pong", "spiral"):
        beat = float(_param(eff, "beat_to" if t == "spiral" else "beat", 0.75) or 0.75)
        fb = min(0.95, float(_param(eff, "feedback", 0.5)))
        return fb ** (1.0 / max(beat, 1 / 32))
    if t == "reverb":
        decay = float(_param(eff, "decay", 3.0))
        return 10 ** (-3 * wb / max(decay, 0.1))           # T60 = decay seconds
    return 0.0


def natural_tail(eff, wb):
    """Beats until a time effect's tail falls to -60 dB (0 for the rest)."""
    if eff["type"] == "delay":
        return float(_param(eff, "beat", 0.75))
    k = decay_per_beat(eff, wb)
    if k <= 0 or k >= 1:
        return 0.0
    return math.log(SILENT) / math.log(k)


def wet_at(eff, b, wb):
    """The effect's wet level `b` beats after its start, as the engine plays it: the automated
    or set wet while on, then the tail's natural decay, faded to 0 over the tail's last beat
    (contract 2.3 Tails), 0 after."""
    beats, tail = float(eff.get("beats") or 0), float(eff.get("tail_beats") or 0)
    if b < 0 or b >= beats + tail:
        return 0.0
    pts = _curve(eff, "wet", _param(eff, "wet", DEFAULT_WET.get(eff["type"], 0.5)))
    if b < beats:
        return _value(pts, b)
    if eff["type"] not in TIME_TYPES:
        return 0.0
    w = _value(pts, beats) * (decay_per_beat(eff, wb) ** (b - beats) if eff["type"] != "delay" else 1.0)
    if b > beats + tail - 1:
        w *= max(0.0, beats + tail - b)
    return w


def audible_tail(eff, wb):
    """Beats of tail heard above TAIL_OVER_VOCAL_DB of where it starts, at most tail_beats."""
    tail = float(eff.get("tail_beats") or 0)
    if eff["type"] not in TIME_TYPES or tail <= 0:
        return 0.0
    if eff["type"] == "delay":
        return min(tail, float(_param(eff, "beat", 0.75)))
    k = decay_per_beat(eff, wb)
    heard = math.log(AUDIBLE_TAIL) / math.log(k) if 0 < k < 1 else tail
    return min(tail, heard)


# ── the rules (research 1.5 / 6.4 / 6.5), one function each ─────────────

def rule_on_drop(it):
    """FX_ON_DROP: wet above FX_ON_DROP_WET in the first FX_ON_DROP_BARS after a drop (an impact's
    tail of at most IMPACT_TAIL_BEATS is allowed). Returns the drop beat or None."""
    end = it.beats + it.tail
    span = 4 * taste.FX_ON_DROP_BARS
    r = RECIPES.get(it.recipe)
    impact = bool(r and r.showpiece == "impact")
    for d in it.drops:
        if d + span <= EPS_BEATS or d >= end - EPS_BEATS:
            continue
        if impact and end <= d + taste.IMPACT_TAIL_BEATS + EPS_BEATS:
            continue
        b = max(0.0, d + EPS_BEATS)
        while b < min(end - EPS_BEATS, d + span):
            if wet_at(it.eff, b, it.wb) > taste.FX_ON_DROP_WET:
                return d
            b += PROBE
    return None


def rule_tail_vocal(it):
    """TAIL_OVER_VOCAL: a heard tail of more than 2 beats over the next vocal (8 over an
    instrumental). Unknown vocals count as sung in the vocal styles. Returns (heard, limit) or None."""
    heard = audible_tail(it.eff, it.wb)
    if heard <= 0:
        return None
    sings = it.vocal_next(it.beats, it.beats + heard)
    if sings is None:
        sings = it.style in taste.VOCAL_STYLES
    limit = taste.TAIL_OVER_VOCAL_BEATS if sings else taste.TAIL_OVER_INSTRUMENTAL_BEATS
    return (round(heard, 2), limit) if heard > limit + 1e-6 else None


def rule_long(it):
    """FX_LONG: on longer than research 6.2 allows."""
    r = RECIPES.get(it.recipe)
    return it.beats > (r.max_beats if r else 64) + 1e-6


def rule_off_grid(it):
    """FX_OFF_GRID: on or off away from a beat (colour rides glide, but start and end on beats)."""
    if not it.grid_ok:
        return True
    if it.owner == "transition":
        ab = float(it.eff.get("at_beat") or 0)
        if abs(ab - round(ab)) > 1e-6:
            return True
    if abs(it.beats - round(it.beats)) > 1e-6:
        return True
    return any(a[3] == "step" and abs(float(a[0]) - round(float(a[0]))) > 1e-6 for a in it.eff.get("auto") or [])


def rule_mud(it):
    """WET_MUD: a reverb send without a high-pass of at least WET_MUD_HP_HZ on a kick-heavy style."""
    return (it.type == "reverb" and it.style in taste.KICK_HEAVY
            and float(_param(it.eff, "hp", 0) or 0) < taste.WET_MUD_HP_HZ)


def rule_hook(it):
    """FX_ON_VOCAL_HOOK: gate, crush or flanger (and phaser) over the deck's known main hook."""
    if it.type not in ("gate", "crush", "flanger", "phaser"):
        return False
    return any(a < it.beats and b > 0 for a, b in it.hooks)


def rule_bans(it):
    """research 6.5 per style: the taste.BANS names this effect is. Returns the list."""
    found = [n for n in dict.fromkeys((it.family, it.type, it.recipe)) if banned(it.style, n)]
    if (it.type == "reverb" and float(_param(it.eff, "decay", 0) or 0) > taste.REVERB_LONG_S
            and banned(it.style, "reverb_long")):
        found.append("reverb_long")
    if banned(it.style, "vocal_line") and it.beats > 1 and it.type != "filter" and it.vocal_own(0, it.beats):
        found.append("vocal_line")
    if banned(it.style, "climax") and any(d <= 0 < d + 32 for d in it.drops):
        found.append("climax")
    if (banned(it.style, "resonant_long") and it.type == "filter" and float(_param(it.eff, "q", 0.7)) > 2
            and it.beats > 32):
        found.append("resonant_long")
    return found


def rule_misc(it):
    """The small ones of contract 4.4: throws above ECHO_THROW_WET_MAX, flanger/phaser cycles under
    FLANGER_MIN_CYCLE_BEATS. Returns (rule, reason) or None."""
    if it.recipe.endswith("_throw") and it.is_time and _peak(it.eff) > taste.ECHO_THROW_WET_MAX + 1e-9:
        return "FX_THROW_WET", f"throw at {_peak(it.eff):.2f} wet"
    if it.type in ("flanger", "phaser") and float(_param(it.eff, "cycle", 16)) < taste.FLANGER_MIN_CYCLE_BEATS:
        return "FX_MOD_CYCLE", f"{it.type} cycle {_param(it.eff, 'cycle')} beats"
    return None


def fader_at(tr, deck, beat):
    """The engine's fader of a transition deck ("out"/"in") at a transition beat, from levels.curves
    (the dj_core.js techniqueCurves port): the outgoing is open before the mix, the incoming closed."""
    if deck not in ("out", "in"):
        return 1.0
    out, inn = levels.curves(tr.get("technique"), int(tr.get("bars") or 1), (tr.get("fx") or {}).get("swap_at"),
                             (tr.get("fx") or {}).get("chop"))
    pts = (out if deck == "out" else inn).get("fader")
    default = 1.0 if deck == "out" else 0.0
    return float(levels.value_at(pts, beat / 4.0, default)) if pts else default


def first_audible_beat(tr, deck, start=0, end=None):
    """The first whole beat from `start` where the deck's fader is at least AUDIBLE_DB, or None."""
    end = 4 * int(tr.get("bars") or 1) if end is None else end
    floor = 10 ** (AUDIBLE_DB / 20)
    for b in range(int(start), int(end) + 1):
        if fader_at(tr, deck, b) >= floor - 1e-9:
            return b
    return None


def rule_silent_deck(it):
    """FX_ON_SILENT_DECK: an effect starting on a deck whose fader is under AUDIBLE_DB there (B1's
    real-music check: a reverb on the outgoing after its fader was down). A throw that lands while the
    deck is heard and rings on after the fader closes is fine: only the start counts."""
    return it.gain < 10 ** (AUDIBLE_DB / 20) - 1e-9


def _overlap(a0, a1, b0, b1):
    return a0 < b1 - 1e-6 and b0 < a1 - 1e-6


def rule_stack(cand, others, extra_wet=()):
    """FX_STACK against the effects already there: the same unit busy, a second time effect sounding
    on the channel, or a third channel with effects (other steps' FX spans in `extra_wet` as
    (t0, t1, channel)). Returns a reason or None."""
    for o in others:
        if o is cand or o.channel != cand.channel:
            continue
        if o.unit == cand.unit and _overlap(o.t0, o.t_on, cand.t0, cand.t_on):
            return f"the {cand.unit} unit of {cand.channel} is busy"
        if o.is_time and cand.is_time and _overlap(o.t0, o.t_end, cand.t0, cand.t_end):
            return f"two time effects on {cand.channel}"
    spans = [(o.t0, o.t_end, o.channel) for o in others if o is not cand] + list(extra_wet)
    marks = sorted({cand.t0} | {s[0] for s in spans if cand.t0 <= s[0] < cand.t_end})
    for t in marks:
        chans = {c for a, b, c in spans if a <= t < b} | {cand.channel}
        if len(chans) > taste.MAX_CHANNELS_WITH_FX:
            return f"{len(chans)} channels with effects"
    return None


# ── where things are: drops, vocals, grid ──────────────────────────────────

def _beat_s(track):
    return float(track.get("bar_seconds") or 2.0) / 4


def _rises(track):
    return critic.sections(track)["rises"] if track.get("bar_energy") else []


def _vocal_fn(track, origin, beat, hooks, vocals):
    def sings(b0, b1):
        if b1 <= b0:
            return False
        return tricks.vocal_in(track, origin + b0 * beat, origin + b1 * beat, hooks, vocals)
    return sings


def _on_grid(track, t):
    beats = track.get("beats")
    if beats:
        j = bisect.bisect_left(beats, t)
        near = [abs(float(beats[k]) - t) for k in (j - 1, j) if 0 <= k < len(beats)]
        return bool(near) and min(near) <= GRID_TOL_S
    if track.get("downbeats"):
        k = rulebook.bar_index(track, t)
        frac = (t - rulebook.bar_time(track, k)) / _beat_s(track)
        return abs(frac - round(frac)) * _beat_s(track) <= GRID_TOL_S
    return True


def _track_item(ctx, i, eff, style):
    seq = ctx.sequence[i]
    beat = _beat_s(seq)
    at = float(eff["at"])
    drops = [(rulebook.bar_time(seq, r) - at) / beat for r in _rises(seq)]
    hooks = [((h["start"] - at) / beat, (h["end"] - at) / beat) for h in ctx.hooks.get(seq.get("track_id"), [])]
    sings = _vocal_fn(seq, at, beat, ctx.hooks, ctx.vocals)
    chan = "master" if eff.get("deck") == "master" else f"t{i}"
    return Item(eff, "track", i, style, ctx.set_time(i, at), beat, chan, drops, sings, sings, hooks,
                grid_ok=_on_grid(seq, at))


def _window(ctx, i):
    """What a transition's beats mean: (out, inc, mix_out, play_from_in, out_beat, in_beat, wall beat,
    drops in transition beats: the incoming's rises, the outgoing's inside the window, a bass swap)."""
    entry, nxt = ctx.tracks[i], ctx.tracks[i + 1]
    out, inc = ctx.sequence[i], ctx.sequence[i + 1]
    tr = entry["transition"]
    mix_out, pf_in = float(entry.get("mix_out") or 0), float(nxt.get("play_from") or 0)
    ob, ib = _beat_s(out), _beat_s(inc)
    tempo = float(tr.get("tempo") or out.get("bpm") or 120)
    wb = 60.0 / tempo if tempo > 0 else ob
    length = 4 * int(tr.get("bars") or 0)
    tech = tr.get("technique")
    # the incoming's drop is heard when its bass is: in a bass swap at the swap, in a blend from its middle
    # (setstats: the incoming's lows are held out in every blend); before that a rise of B lands on nothing
    held = (tricks.drop_beat(tr) or 0) if tech in SWAP_TECHNIQUES else length / 2 if tech in BLEND_TECHNIQUES else 0
    drops = set()
    for r in _rises(inc):
        b = (rulebook.bar_time(inc, r) - pf_in) / ib
        if -4 <= b <= length + 16 and b >= held - EPS_BEATS:
            drops.add(round(max(0.0, b), 3))
    for r in _rises(out):
        b = (rulebook.bar_time(out, r) - mix_out) / ob
        if 0 <= b <= length:
            drops.add(round(b, 3))
    if tech in SWAP_TECHNIQUES:
        d = tricks.drop_beat(tr)
        if d is not None:
            drops.add(float(d))
    return out, inc, mix_out, pf_in, ob, ib, wb, sorted(drops)


def _transition_item(ctx, i, eff, style):
    out, inc, mix_out, pf_in, ob, ib, wb, drops = _window(ctx, i)
    ab = float(eff.get("at_beat") or 0)
    deck = eff.get("deck", "out")
    chan = {"out": f"t{i}", "in": f"t{i + 1}"}.get(deck, "master")
    own, origin, beat = (inc, pf_in, ib) if deck == "in" else (out, mix_out, ob)
    hooks = [((h["start"] - origin) / beat - ab, (h["end"] - origin) / beat - ab)
             for h in ctx.hooks.get(own.get("track_id"), [])]
    nxt = _vocal_fn(inc, pf_in + ab * ib, ib, ctx.hooks, ctx.vocals)

    def next_sings(b0, b1):                  # B sounds from transition beat 0 on
        return nxt(max(b0, -ab), b1) if b1 > -ab else False
    t0 = ctx.set_time(i, mix_out) + ab * wb
    it = Item(eff, "transition", i, style, t0, wb, chan, [d - ab for d in drops], next_sings,
              _vocal_fn(own, origin + ab * beat, beat, ctx.hooks, ctx.vocals), hooks)
    it.gain = fader_at(ctx.tracks[i]["transition"], deck, ab)
    return it


def _track_style(ctx, i):
    seq = ctx.sequence[i]
    return fx_style(ctx.style(i), seq.get("playlist"), seq.get("bpm"), bool(ctx.phase(i).get("hard")))


def items(ctx):
    """Every effect of the plan as Items on the set clock (tracks' and transitions' effects)."""
    out = []
    n = min(len(ctx.tracks), len(ctx.sequence))
    for i in range(n):
        entry = ctx.tracks[i]
        style = _track_style(ctx, i)
        for e in entry.get("effects") or []:
            if e.get("at") is not None and e.get("type") in TYPES:
                out.append(_track_item(ctx, i, e, style))
        tr = entry.get("transition")
        if tr and i + 1 < n:
            pstyle = pair_fx_style(ctx.sequence[i], ctx.sequence[i + 1], bool(ctx.phase(i).get("hard")))
            for e in tr.get("effects") or []:
                if e.get("type") in TYPES:
                    out.append(_transition_item(ctx, i, e, pstyle))
    return sorted(out, key=lambda it: it.t0)


def _other_wet(ctx):
    """FX spans the other steps put on the ledger (layer effects, ...): (t0, t1, channel)."""
    return [(s.t0, s.t1, s.deck) for s in ctx.ledger.spans
            if s.ref and s.ref.get("effect") and s.ref.get("owner") != "fx"]


def faults(it, others=(), extra_wet=()):
    """Every rule this item breaks: [(RULE, reason)]."""
    found = []
    d = rule_on_drop(it)
    if d is not None:
        found.append(("FX_ON_DROP", f"wet over {taste.FX_ON_DROP_WET:.0%} in the drop at beat {d:g}"))
    tv = rule_tail_vocal(it)
    if tv:
        found.append(("TAIL_OVER_VOCAL", f"{tv[0]} beats of tail, {tv[1]} allowed"))
    if rule_long(it):
        found.append(("FX_LONG", f"{it.beats:g} beats on"))
    if rule_off_grid(it):
        found.append(("FX_OFF_GRID", "on or off away from a beat"))
    if rule_mud(it):
        found.append(("WET_MUD", f"reverb hp {_param(it.eff, 'hp', 0)} Hz"))
    if rule_hook(it):
        found.append(("FX_ON_VOCAL_HOOK", f"{it.type} over the hook"))
    for b in rule_bans(it):
        found.append(("FX_BANNED", f"{b} in {it.style}"))
    m = rule_misc(it)
    if m:
        found.append(m)
    s = rule_stack(it, others, extra_wet)
    if s:
        found.append(("FX_STACK", s))
    if rule_silent_deck(it):
        found.append(("FX_ON_SILENT_DECK", f"{it.channel} fader at {20 * math.log10(max(it.gain, 1e-6)):.0f} dB"))
    return found


# ── building one effect ────────────────────────────────────────────────────

def _r(rng, lo, hi, nd=2):
    return round(lo + (hi - lo) * rng.random(), nd)


def _pick(rng, weighted):
    total = sum(w for _, w in weighted)
    if total <= 0:
        return None
    x = rng.random() * total
    for item, w in weighted:
        x -= w
        if x <= 0:
            return item
    return weighted[-1][0]


def _ramp(beats, wet, over=None):
    over = min(beats, over if over is not None else beats)
    return [[0, "wet", 0.0, "step"], [over, "wet", wet, "lin"]]


def _effect(recipe, beats, params, auto=None, why=""):
    r = RECIPES[recipe]
    e = {"type": r.type, "unit": UNIT_OF.get(r.type, "beat"), "beats": int(beats), "params": params,
         "tail_beats": 0, "recipe": recipe, "big": bool(r.showpiece), "moment": r.moment, "why": why}
    if auto:
        e["auto"] = auto
    return e


def _echo_beat(style, bpm, rng, throw=False):
    """Delay time in beats (research 6.2: out 1/2 or 1, fast 1/4, syncopated 3/4; throws 1/2, 3/4, 1)."""
    if bpm >= 150:
        return rng.choice((0.5, 0.75)) if throw else rng.choice((0.25, 0.5))
    if style == "techno":
        return 1.0 if throw else rng.choice((0.75, 0.5))       # setstats: the Awakenings throw was 1 beat (M)
    if style == "hard_techno":
        return rng.choice((0.75, 0.5))                         # setstats: 3/4 or 1/2 (M)
    if style in ("hiphop", "pop", "latin_club", "open_format", "reggae"):
        return rng.choice((0.5, 0.75, 1.0)) if throw else rng.choice((0.5, 1.0, 1.0))
    return rng.choice((0.5, 1.0, 0.75))


def build(recipe, style, rng, bpm, size_bars=None):
    """The effect body for a recipe, without its timing: params and automation within research 6.2."""
    r = RECIPES[recipe]
    fast = bpm >= 150
    reverb_cap = taste.REVERB_LONG_S - 0.1 if banned(style, "reverb_long") else 4.0
    if recipe == "echo_out":
        wet = _r(rng, 0.85, 0.95)
        return _effect(recipe, 2, {"beat": _echo_beat(style, bpm, rng), "feedback": _r(rng, 0.6, 0.72),
                                   "hp": int(_r(rng, 250, 400, 0)), "lp": 8000, "wet": wet},
                       _ramp(2, wet, 1), "echo out of the outgoing, cut on the one")
    if recipe == "echo_freeze":
        beat = rng.choice((0.375, 0.5, 0.75)) if style == "hardcore" else _echo_beat(style, bpm, rng)
        return _effect(recipe, 1, {"beat": beat, "feedback": _r(rng, 0.62, 0.72), "hp": int(_r(rng, 300, 450, 0)),
                                   "lp": 7000, "wet": _r(rng, 0.45, 0.6)}, None,
                       "echo freeze on the last beat, the next track slams in on the one")
    if recipe in ("reverb_out", "reverb_impact"):
        impact = recipe == "reverb_impact"
        beats = 2 if impact else rng.choice((2, 4))
        decay = _r(rng, 2.0, min(reverb_cap, 3.0)) if impact else _r(rng, 2.5, min(reverb_cap, 4.0))
        decay = min(decay, reverb_cap)
        return _effect(recipe, beats, {"room": rng.choice(("hall", "plate")), "decay": decay,
                                       "predelay": int(_r(rng, 8, 20, 0)), "hp": int(_r(rng, 250, 450, 0)),
                                       "wet": 1.0}, _ramp(beats, 1.0),
                       "reverb impact: wash, cut, the drop lands dry" if impact
                       else "reverb wash out of the outgoing before the cut")
    if recipe in ("gate_cut", "gate_swap", "gate_build"):
        bars = size_bars or rng.choice((1, 2))
        beats = 4 * bars
        step = 0.25 if fast else 0.125
        return _effect(recipe, beats, {"step": step, "duty": 0.5, "depth": 1.0, "wet": 1.0},
                       [[beats - (4 if bars > 1 else 1), "step", step / 2, "step"]],
                       f"{bars}-bar gate, halving into the drop")
    if recipe in ("spiral_cut", "spiral_build"):
        bars = size_bars or rng.choice((2, 4))
        wet = _r(rng, 0.3, 0.5)
        return _effect(recipe, 4 * bars, {"beat": 1.0, "beat_to": 0.0625, "feedback": _r(rng, 0.75, 0.85),
                                          "hp": 300, "wet": wet}, _ramp(4 * bars, wet, 2 * bars),
                       f"{bars}-bar ramp delay into the drop")
    if recipe in ("noise_cut", "noise_swap", "noise_build"):
        bars = size_bars or rng.choice((4, 8, 8))
        # level: the riser's RMS where it peaks, before the fader. The decks play loudness-matched at
        # about -22 dBFS RMS (0.08): a riser there or above lifted the master 2-5 dB and left a hole
        # when it was cut on the one (v5 run, two bass swaps -4 and -6 dB); 4-8 dB under the music
        # it still builds, and its cut is not heard as a drop in level
        return _effect(recipe, 4 * bars, {"shape": "riser", "from": 200, "to": 8000, "level": _r(rng, 0.03, 0.05),
                                          "wet": 1.0}, None, f"{bars}-bar noise riser, cut on the one")
    if recipe == "tape_stop_exit":
        return _effect(recipe, 2, {"beats": 2, "wet": 1.0}, None, "tape stop exit, the next track on the one")
    if recipe in ("filter_swap", "filter_out"):
        bars = size_bars or 8
        q = _r(rng, 0.8, 1.6) if bars <= 8 else _r(rng, 0.7, 1.2)
        return _effect(recipe, 4 * bars, {"mode": "hp", "from": 100, "to": int(_r(rng, 700, 1400, 0)), "q": q,
                                          "wet": 1.0}, None,
                       f"high-pass ride on the outgoing over {bars} bars, open when the next one drops")
    if recipe == "filter_in":
        bars = size_bars or 8
        return _effect(recipe, 4 * bars, {"mode": "lp", "from": int(_r(rng, 350, 500, 0)), "to": 18000,
                                          "q": _r(rng, 0.7, 1.2), "wet": 1.0}, None,
                       f"low-pass on the incoming opening over {bars} bars")
    if recipe in ("phaser_blend", "phaser_breakdown", "flanger_breakdown"):
        bars = size_bars or 8
        params = {"cycle": rng.choice((16, 32)), "wet": _r(rng, 0.3, 0.45)}
        if r.type == "phaser":
            params.update(stages=rng.choice((4, 6)), feedback=_r(rng, 0.35, 0.45))
        else:
            params.update(depth_ms=2, feedback=_r(rng, 0.5, 0.7))
        return _effect(recipe, 4 * bars, params, None,
                       f"slow {r.type} over {bars} bars of the {'blend' if recipe == 'phaser_blend' else 'breakdown'}")
    if recipe == "reverb_breakdown":
        bars = size_bars or 8
        return _effect(recipe, 4 * bars, {"room": "hall", "decay": _r(rng, 3.0, min(reverb_cap, 4.5)),
                                          "predelay": 20, "hp": 300, "wet": _r(rng, 0.4, 0.55)}, None,
                       f"reverb over {bars} bars of the breakdown, dry before the drop")
    if recipe in ("echo_throw", "ping_pong_throw", "echo_stop"):
        hard = style in ("hard_techno", "hardcore")
        fb = _r(rng, 0.6, 0.7) if (hard or recipe == "echo_stop") else _r(rng, 0.45, 0.55)
        if recipe == "echo_stop":
            wet = _r(rng, 0.4, 0.5)
        else:
            wet = _r(rng, 0.3, 0.45) if r.type == "echo" else _r(rng, 0.25, 0.4)
        beat = _echo_beat(style, bpm, rng, throw=True) if r.type == "echo" else rng.choice((0.5, 1.0))
        return _effect(recipe, 1, {"beat": beat, "feedback": fb, "hp": int(_r(rng, 250, 400, 0)), "lp": 8000,
                                   "wet": wet}, None,
                       "echo on the last beat before the stop" if recipe == "echo_stop"
                       else f"{r.type.replace('_', ' ')} throw on the last beat of the phrase")
    if recipe == "reverb_throw":
        return _effect(recipe, 1, {"room": rng.choice(("plate", "hall")),
                                   "decay": min(reverb_cap, _r(rng, 2.0, 3.5)), "predelay": 10,
                                   "hp": int(_r(rng, 300, 500, 0)), "wet": _r(rng, 0.35, 0.5)}, None,
                       "reverb throw on the last clap of the phrase")
    if recipe in ("hp_sweep", "filter_dip"):
        bars = size_bars or 2
        if recipe == "hp_sweep":
            p = {"mode": "hp", "from": 100, "to": int(_r(rng, 600, 1200, 0)), "q": _r(rng, 0.8, 1.4), "wet": 1.0}
            why = f"{bars}-bar high-pass sweep, open on the phrase"
        else:
            p = {"mode": "lp", "from": 18000, "to": int(_r(rng, 400, 600, 0)), "q": _r(rng, 0.7, 1.0), "wet": 1.0}
            why = f"{bars}-bar low-pass dip, open on the one"
        return _effect(recipe, 4 * bars, p, None, why)
    if recipe == "crush_build":
        bars = size_bars or rng.choice((1, 2))
        return _effect(recipe, 4 * bars, {"bits": rng.choice((5, 6)), "down": rng.choice((4, 6)),
                                          "wet": _r(rng, 0.5, 0.7)}, None, f"{bars}-bar crush before the drop")
    if recipe == "pitch_riser":
        return _effect(recipe, 4, {"st": 12, "wet": 0.5}, [[0, "st", 0, "step"], [4, "st", 12, "lin"]],
                       "pitch riser over the last bar")
    raise KeyError(recipe)


def set_tail(it):
    """tail_beats: the natural tail, cut to the vocal / instrumental limit, never wet over the next
    drop (an impact may reach IMPACT_TAIL_BEATS into it), none after a build (cut on the one).
    Returns False when an effect that is all tail (echo, reverb, delay) has none left."""
    eff = it.eff
    nxt = [d for d in it.drops if d >= it.beats - EPS_BEATS]
    if eff["type"] not in TIME_TYPES:
        eff["tail_beats"] = 1 if eff["type"] in ("flanger", "phaser") and not (nxt and nxt[0] < it.beats + 2) else 0
        return True
    natural = natural_tail(eff, it.wb)
    sings = it.vocal_next(it.beats, it.beats + min(natural, taste.TAIL_OVER_INSTRUMENTAL_BEATS))
    if sings is None:
        sings = it.style in taste.VOCAL_STYLES
    limit = taste.TAIL_OVER_VOCAL_BEATS if sings else taste.TAIL_OVER_INSTRUMENTAL_BEATS
    tail = math.floor(min(natural, limit) + 1e-6)
    # the fade over the tail's last beat: one beat more may still be heard within the limit
    if tail < natural and audible_tail(dict(eff, tail_beats=tail + 1), it.wb) <= limit + 1e-6:
        tail = min(tail + 1, math.floor(natural + 1e-6))
    r = RECIPES.get(eff.get("recipe"))
    if nxt:
        room = nxt[0] - it.beats + (taste.IMPACT_TAIL_BEATS if r and r.showpiece == "impact" else 0)
        tail = min(tail, max(0, math.floor(room + EPS_BEATS)))
    if r and r.moment == "build":
        tail = 0
    eff["tail_beats"] = int(tail)
    return not (eff["type"] in ("echo", "ping_pong", "reverb", "delay") and tail < 1)


# ── the placement step ─────────────────────────────────────────────────────

class _Run:
    def __init__(self, ctx):
        self.ctx = ctx
        self.rng = ctx.rng("fx")
        self.rates, self.credit = {}, {f: 0.0 for f in FX_FAMILIES}
        self.placed = []
        self.counts = {"placed": 0, "track": 0, "transition": 0, "floor": 0, "refused": 0}
        self.leading = False         # lead_ins is running
        self.last_trans_family = None
        self.last_family = None
        self.recent = []
        self.recipe_times = {}
        self.extra_wet = _other_wet(ctx)
        self.activity = self._activity()
        self.anchors = {}             # track -> {bar before a section boundary: its anchor} (track_moments)
        self.showpieces = [(s.t0, s.track) for s in ctx.ledger.spans
                           if s.kind in taste.SHOWPIECES or (s.kind == "loop_roll" and s.big) or s.kind == "acapella"]

    def _activity(self):
        """Set times where something performed is heard (FX or tricks): the desert floor's memory."""
        ctx, times = self.ctx, [s.t0 for s in self.ctx.ledger.spans]
        for i, entry in enumerate(ctx.tracks[:len(ctx.sequence) - 1]):
            tr = entry.get("transition") or {}
            if tr.get("technique") in TECHNIQUE_FAMILY or tr.get("technique") in rulebook.ACCENTS or tr.get("tricks"):
                times.append(ctx.set_time(i, float(entry.get("mix_out") or 0)))
        return sorted(times)

    def rate(self, style, fam):
        """This set's rate for a family in a style: drawn once in [lo, hi] (research 6: "the planner draws")."""
        key = (style, fam)
        if key not in self.rates:
            lo, hi, _ = density(style, fam)
            self.rates[key] = lo + (hi - lo) * self.rng.random()
        return self.rates[key]

    def accrue(self, style, seconds, scale):
        for fam in FX_FAMILIES:
            self.credit[fam] = min(CREDIT_CAP, self.credit[fam] + self.rate(style, fam) * scale * seconds / 3600.0)

    def desert_due(self, t, style, phase):
        if style not in taste.DESERT_STYLES or float(phase.get("energy") or 0) < rulebook.PEAK_ENERGY:
            return False
        before = [a for a in self.activity if a <= t]
        last = before[-1] if before else float(self.ctx.tracks[0].get("set_time") or 0)
        return t - last >= taste.DESERT_GUARD_MIN * 60

    def recipe_ok(self, recipe, t):
        near = sum(1 for x in self.recipe_times.get(recipe, []) if abs(x - t) < 15 * 60)
        return near < taste.SAME_RECIPE_PER_15MIN

    def showpiece_ok(self, it, phase):
        calm = (float(phase.get("energy") or 0) < rulebook.PEAK_ENERGY
                or it.style in ("house", "deep_house", "disco", "afro"))
        gap = (taste.SHOWPIECE_MIN_GAP_MIN_CALM if calm else taste.SHOWPIECE_MIN_GAP_MIN) * 60
        return all(abs(it.t0 - t) >= gap and abs(it.i - k) >= taste.SHOWPIECE_MIN_GAP_TRACKS
                   for t, k in self.showpieces)

    def admit(self, it):
        """What the critic would say, asked before placing (contract 4.4), plus filling around
        what the earlier steps put on this channel (tricks, jumps, layers)."""
        if faults(it, self.placed, self.extra_wet):
            return False
        pad = FX_MIN_GAP_BEATS * it.wb if it.owner == "track" else 1e-3
        for s in self.ctx.ledger.overlapping(it.t0 - pad, it.t_end + pad, it.channel):
            if not (s.ref and s.ref.get("effect")):
                return False
        if it.owner == "track":
            if any(o.channel == it.channel and _overlap(o.t0 - pad, o.t_end + pad, it.t0, it.t_end) for o in self.placed):
                return False
            at = float(it.eff["at"])
            for j in self.ctx.tracks[it.i].get("jumps") or []:            # a jump would cut it short
                if at - 1e-3 <= float(j.get("at") or 0) <= at + (it.beats + it.tail) * it.wb + 1e-3:
                    return False
        return True

    def commit(self, it, floor=False):
        self.placed.append(it)
        self.last_family = it.family
        self.recent.append(it.recipe)
        self.recipe_times.setdefault(it.recipe, []).append(it.t0)
        self.credit[it.family] = self.credit.get(it.family, 0.0) - 1.0
        bisect.insort(self.activity, it.t0)
        if it.eff.get("big"):
            self.showpieces.append((it.t0, it.i))
        self.counts["placed"] += 1
        self.counts[it.owner] += 1
        self.counts["floor"] += 1 if floor else 0
        self.counts[it.family] = self.counts.get(it.family, 0) + 1
        self.ctx.ledger.add(it.t0, it.t_end, it.channel, it.type, it.family, big=bool(it.eff.get("big")),
                            track=it.i, ref={"effect": True, "owner": "fx", "unit": it.unit, "time": it.is_time,
                                             "on_end": it.t_on, "recipe": it.recipe, "eff": it.eff})

    def uncommit(self, it):
        self.placed = [p for p in self.placed if p is not it]
        self.recipe_times[it.recipe].remove(it.t0)
        self.counts["placed"] -= 1
        self.counts[it.owner] -= 1
        self.counts[it.family] -= 1
        self.ctx.ledger.spans = [s for s in self.ctx.ledger.spans if not (s.ref and s.ref.get("eff") is it.eff)]

    def pool(self, style, cands, t_of, due, reserve=()):
        """Candidates whose family has credit (or the desert floor is due), weighted by the style's taste.
        reserve: families the coming transition wants: in the track they need one credit more."""
        weights = STYLE_RECIPES.get(style) or {}
        out, capped = [], []
        for c in cands:
            r = RECIPES[c[0]]
            w = weights.get(c[0], 0.0)
            if self.leading and r.where == "cut":
                w = max(w, LEAD_IN_WEIGHT)              # lead_ins: any cut recipe the style does not ban
            if w <= 0 or any(banned(style, n) for n in (r.name, r.family, r.type)):
                continue
            t, credit = t_of(c), self.credit.get(r.family, 0.0) - (1.0 if r.family in reserve else 0.0)
            # the desert floor borrows at most one effect ahead of a family's budget
            if (credit < 1.0 and not (credit >= 0.0 and due(t))) or not self.recipe_ok(r.name, t):
                continue
            if self.makes_run(r.name, t):
                continue                                          # VARIETY: not a third time in a row
            fresh = 1.0 if r.family != self.last_family else VARIETY_REPEAT
            if self.hour_count(r.name, t) >= recipe_hour_max(style, r.name):
                if due(t):
                    capped.append((c, w * max(0.25, credit) * fresh))
                continue                                          # RECIPE_HOUR_MAX: only a due desert floor may break it
            out.append((c, w * max(0.25, credit) * fresh))
        return out or capped

    # in-track moments ────────────────────────────────────────────
    def track_moments(self, i):
        """(recipe, start bar, beat in the bar, size in bars) where the track's own form gives a reason:
        the last beat before a stop, a fill or a 16-bar phrase; the bars before a drop out of a quieter
        part; the first bars of a breakdown. Never in its first EDGE_BARS or last TAIL_BARS."""
        seq, entry = self.ctx.sequence[i], self.ctx.tracks[i]
        if not seq.get("bar_energy"):
            return []
        s = critic.sections(seq)
        lvl = lambda k: critic.level(seq, k)
        k_lo = rulebook.bar_index(seq, float(entry.get("play_from") or 0)) + tricks.EDGE_BARS
        k_hi = rulebook.bar_index(seq, float(entry.get("mix_out") or 0)) - tricks.TAIL_BARS
        if k_hi <= k_lo:
            return []
        rises, falls, fills = s["rises"], s["falls"], s["fills"]
        base = rises[0] if rises else 0
        n = len(seq["bar_energy"])
        phrase = [e for e in range(k_lo + 1, k_hi + 1) if (e - base) % 16 == 0 and e < n
                  and lvl(e - 1) >= critic.LOUD and lvl(e) >= critic.LOUD]
        out = []
        anchors = self.anchors.setdefault(i, {})
        for e in sorted(set(falls) | {f + 1 for f in fills} | set(phrase)):
            if not (k_lo <= e - 1 < k_hi) or e in rises or lvl(e - 1) < 0.2:
                continue
            # THROW_ANCHORS: the last beat before the outgoing's stop (a fall), its fill or its 16-bar line;
            # a stop with a drop within 8 bars after it is the measured throw moment (M setstats 1: 3 of 4)
            pre_drop = e in falls and any(e < r <= e + 8 for r in rises)
            anchors[e - 1] = ("stop_before_drop" if pre_drop else "stop" if e in falls
                              else "fill" if e - 1 in fills else "phrase")
            out += [(name, e - 1, 3.0, 1) for name in ("echo_throw", "ping_pong_throw", "reverb_throw")]
            if pre_drop:
                out.append(("echo_stop", e - 1, 3.0, 1))
        for p in sorted(set(phrase) | {f + 1 for f in fills}):
            for name, sizes in (("hp_sweep", (2, 4)), ("filter_dip", (1, 2))):
                size = self.rng.choice(sizes)
                # over the groove (a fill bar before the phrase is fine), never over a breakdown
                if p - size >= k_lo and p <= k_hi and all(lvl(p - j) >= critic.QUIET for j in range(1, size + 1)):
                    out.append((name, p - size, 0.0, size))
        for r in rises:
            if not (k_lo < r <= k_hi) or lvl(r - 1) >= critic.LOUD:
                continue                                    # builds only into a drop out of a quieter part
            quiet = 0
            while r - quiet - 1 >= 0 and lvl(r - quiet - 1) < critic.LOUD:
                quiet += 1
            for name, size in (("noise_build", min(8, quiet)), ("spiral_build", min(self.rng.choice((2, 4)), quiet)),
                               ("gate_build", self.rng.choice((1, 2))), ("crush_build", self.rng.choice((1, 2))),
                               ("pitch_riser", 1)):
                if size >= (4 if name == "noise_build" else 1) and r - size >= k_lo:
                    out.append((name, r - size, 0.0, size))
        for f in falls:
            nxt = [r for r in rises if r > f]
            room = min((nxt[0] - f - 1) if nxt else k_hi - f, k_hi - f)
            if f >= k_lo and room >= 8:
                for name in ("flanger_breakdown", "phaser_breakdown", "reverb_breakdown"):
                    out.append((name, f, 0.0, 16 if room >= 16 and self.rng.random() < 0.5 else 8))
        return out

    def track(self, i, accrue=True, limit=None):
        ctx = self.ctx
        entry, seq = ctx.tracks[i], ctx.sequence[i]
        phase = ctx.phase(i)
        style = _track_style(ctx, i)
        pf, mo = float(entry.get("play_from") or 0), float(entry.get("mix_out") or 0)
        if accrue:
            # a hot start (taste.starts_hot) begins with HOT_PRELOAD_MIN of credit: its first effect can come early
            pre = taste.HOT_PRELOAD_MIN * 60 if i == 0 and taste.starts_hot(ctx.event) else 0.0
            self.accrue(style, max(0.0, mo - pf) + pre, scale_for(ctx.event, phase))
        cands = self.track_moments(i)
        energy = phase.get("energy")
        if limit is None:
            limit = 1 if energy is not None and float(energy) < rulebook.CALM_ENERGY else MAX_IN_TRACK
        beat = _beat_s(seq)
        t_of = lambda c: ctx.set_time(i, rulebook.bar_time(seq, c[1]) + c[2] * beat)
        due = lambda t: self.desert_due(t, style, phase)
        reserve = self.wanted_by_transition(i)
        placed = 0
        while placed < limit and cands:
            c = _pick(self.rng, self.anchored(i, self.pool(style, cands, t_of, due, reserve)))
            if c is None:
                break
            cands.remove(c)
            name, k, b, size = c
            eff = build(name, style, self.rng, float(seq.get("bpm") or 120), size)
            eff["deck"] = "self"
            eff["at"] = round(rulebook.bar_time(seq, k) + b * beat, 3)
            if name in THROWS and k in self.anchors.get(i, {}):
                eff["anchor"] = self.anchors[i][k]
            it = _track_item(ctx, i, eff, style)
            floor = self.credit.get(it.family, 0.0) < 1.0
            if not set_tail(it) or not self.admit(it):
                self.counts["refused"] += 1
                continue
            entry.setdefault("effects", []).append(eff)
            self.commit(it, floor)
            placed += 1
            cands = [x for x in cands if abs(x[1] - k) >= 4]       # one moment per few bars

    def anchored(self, i, pool):
        """THROW_ANCHOR_WEIGHT: a throw leans to the measured moment (a stop shortly before a drop) and away
        from a bare 16-bar line; the other effects keep their weights (the rates do not change, only where)."""
        anchors = self.anchors.get(i, {})
        return [(c, w * THROW_ANCHOR_WEIGHT.get(anchors.get(c[1]), 1.0) if c[0] in THROWS else w) for c, w in pool]

    def wanted_by_transition(self, i):
        """The families the transition out of track i would reach for (a filter ride over a long blend or
        up to a bass swap is the house/techno/trance way: research 1.3), kept for it."""
        ctx = self.ctx
        tr = ctx.tracks[i].get("transition")
        if not tr or i + 1 >= min(len(ctx.tracks), len(ctx.sequence)):
            return ()
        style = pair_fx_style(ctx.sequence[i], ctx.sequence[i + 1], bool(ctx.phase(i).get("hard")))
        weights = STYLE_RECIPES.get(style) or {}
        return tuple({RECIPES[name].family for name, _ in self.transition_moments(tr, probe=True)
                      if weights.get(name, 0) >= 1})

    # transitions ─────────────────────────────────────────────────
    def transition_moments(self, tr, probe=False):
        tech, bars = tr.get("technique"), int(tr.get("bars") or 0)
        out = []
        if tech in CUT_TECHNIQUES:
            out += [(name, None) for name in ("echo_out", "echo_freeze", "reverb_out", "reverb_impact", "tape_stop_exit")]
            out += [(name, sizes[0] if probe else self.rng.choice(sizes)) for name, sizes in
                    (("gate_cut", (1, 2)), ("spiral_cut", (2, 4)), ("noise_cut", (4, 8)))]
        elif tech in LEAD_IN_TECHNIQUES:
            out += [(name, None) for name in ("reverb_impact", "echo_freeze", "reverb_out")]
            out += [(name, sizes[0] if probe else self.rng.choice(sizes)) for name, sizes in
                    (("spiral_cut", (2, 4)), ("noise_cut", (4, 8)), ("gate_cut", (1, 2)))]
        elif tech in SWAP_TECHNIQUES:
            d = tricks.drop_beat(tr)
            if d:
                ride = max([b for b in (8, 16) if 4 * b <= d] or [0])
                noise = max([b for b in (4, 8) if 4 * b <= d] or [0])
                if ride:
                    out.append(("filter_swap", ride))
                if noise:
                    out.append(("noise_swap", noise))
                out.append(("gate_swap", self.rng.choice((1, 2)) if d >= 8 and not probe else 1))
            if bars >= 16:
                out.append(("filter_in", 8))
        elif tech in BLEND_TECHNIQUES and bars >= 8:
            # the filter technique rides the filters itself; in a loop_bass the outgoing loop is the
            # only bass until the swap: a high-pass ride on it leaves no bass on either deck
            if tech not in ("filter", "loop_bass"):
                out.append(("filter_out", max(b for b in (8, 16) if b <= bars)))
            if bars >= 16:
                out += [("filter_in", min(16, bars // 2)), ("phaser_blend", min(16, bars // 2))]
        return out

    def timed(self, i, tr, name, size, style):
        """A transition recipe with its at_beat and deck."""
        seq = self.ctx.sequence[i]
        eff = build(name, style, self.rng, float(tr.get("tempo") or seq.get("bpm") or 120), size)
        r = RECIPES[name]
        length = 4 * int(tr.get("bars") or 0)
        if r.where == "cut":                                  # ends on the cut, the one
            eff.update(deck="out", at_beat=-eff["beats"], anchor="cut")
        elif r.where == "swap" and r.type == "filter" and eff["params"].get("mode") == "hp":
            # the incoming's lows are killed until the swap: a high-pass ride on the outgoing
            # before it leaves no bass on either deck; it thins the outgoing after the swap instead
            d = int(tricks.drop_beat(tr))
            if length - d < 4:
                return None
            eff.update(deck="out", at_beat=d, beats=min(eff["beats"], length - d), anchor="swap",
                       why=f"high-pass ride on the outgoing over {min(eff['beats'], length - d) // 4} bars "
                           "after the bass swap, the next one has the lows")
        elif r.where == "swap":                               # ends on the bass swap
            eff.update(deck="out", at_beat=int(tricks.drop_beat(tr)) - eff["beats"], anchor="swap")
        elif name == "filter_out":                            # ends with the blend
            eff.update(deck="out", at_beat=length - eff["beats"])
        elif name == "filter_in":                             # opens from where the incoming is first heard
            eff.update(deck="in", at_beat=0)
        else:                                                 # the phaser over the middle of the blend
            eff.update(deck=self.rng.choice(("in", "out")), at_beat=max(0, (length - eff["beats"]) // 8 * 4))
        if eff["deck"] == "in":
            # FX_ON_SILENT_DECK: start on the first bar the incoming's fader is up to AUDIBLE_DB, same end
            end = eff["at_beat"] + eff["beats"]
            first = first_audible_beat(tr, "in", eff["at_beat"], end)
            if first is None:
                return None
            start = -(-first // 4) * 4
            if end - start < 16:
                return None
            eff["at_beat"], eff["beats"] = start, end - start
            eff["why"] = re.sub(r"over \d+ bars", f"over {eff['beats'] // 4} bars", eff["why"])
        return eff

    def transition(self, i):
        ctx = self.ctx
        entry = ctx.tracks[i]
        tr = entry.get("transition")
        if not tr or i + 1 >= min(len(ctx.tracks), len(ctx.sequence)):
            return
        tech = tr.get("technique")
        phase = ctx.phase(i)
        style = pair_fx_style(ctx.sequence[i], ctx.sequence[i + 1], bool(phase.get("hard")))
        if tech in TECHNIQUE_FAMILY:            # the technique is the effect: it uses the budget, no second one
            fam = TECHNIQUE_FAMILY[tech]
            self.credit[fam] = max(-1.0, self.credit[fam] - 1.0)
            self.last_trans_family = fam
            return
        if tech in NO_FX_TECHNIQUES:
            self.last_trans_family = None
            return
        t_start = ctx.set_time(i, float(entry.get("mix_out") or 0))
        out_beat = _beat_s(ctx.sequence[i])
        due = lambda t: self.desert_due(t, style, phase)
        busy = [(float(k.get("at_beat") or 0), float(k.get("at_beat") or 0) + float(k.get("beats") or 4))
                for k in tr.get("tricks") or []]
        nxt = (ctx.tracks[i + 1].get("transition") or {}) if i + 2 < min(len(ctx.tracks), len(ctx.sequence)) else {}
        nxt_family = TECHNIQUE_FAMILY.get(nxt.get("technique"))      # the planner's next move, if it is an effect
        # an effect already on the next transition (the opening pass places out of order) counts the same
        nxt_fams = {nxt_family} | {RECIPES[e["recipe"]].family for e in nxt.get("effects") or [] if e.get("recipe") in RECIPES}
        cands = [c for c in self.transition_moments(tr)                                          # FX_REPEAT
                 if RECIPES[c[0]].family != self.last_trans_family and RECIPES[c[0]].family not in nxt_fams]
        placed = None
        while cands and not placed:
            c = _pick(self.rng, self.pool(style, cands, lambda c: t_start, due))
            if c is None:
                break
            cands.remove(c)
            eff = self.timed(i, tr, c[0], c[1], style)
            if eff is None:
                continue
            a0 = float(eff["at_beat"])
            if any(_overlap(a0, a0 + eff["beats"], b0, b1) for b0, b1 in busy):
                continue                                          # a transition trick plays there
            if float(entry.get("mix_out") or 0) + a0 * out_beat < float(entry.get("play_from") or 0) + 4 * out_beat:
                continue                                          # the outgoing is not playing yet that early
            it = _transition_item(ctx, i, eff, style)
            if c[0] == "reverb_impact" and not any(abs(d - it.beats) < 0.5 for d in it.drops):
                continue                                          # an impact needs B's drop on the one
            if RECIPES[c[0]].showpiece and not self.showpiece_ok(it, phase):
                continue
            floor = self.credit.get(it.family, 0.0) < 1.0
            if not set_tail(it) or not self.admit(it):
                self.counts["refused"] += 1
                continue
            tr.setdefault("effects", []).append(eff)
            self.commit(it, floor)
            placed = it
            if eff.get("big"):
                self.breath(i)
        self.last_trans_family = placed.family if placed else None

    def opening(self):
        """OPENING_PLAIN_MAX: a dancefloor set whose first mixes would all be plain (nothing heard on top
        from any step) gets one fitting effect there, ahead of its budget (it borrows one credit): in the
        second mix, the track between, the third mix, ..., the first mix. Every critic rule still applies."""
        ctx = self.ctx
        n = min(len(ctx.tracks), len(ctx.sequence)) - 1
        k = min(taste.OPENING_PLAIN_MAX + 1, n)
        if k < 1 or not opening_due(ctx) or any(heard_at(ctx, i) for i in range(k)):
            return
        saved = dict(self.credit)
        order = [x for x in ((1, "t"), (1, "x"), (2, "t"), (2, "x"), (0, "t"), (0, "x")) if x[0] < k]
        # only families with room left under the style's ceiling for this set (taste.DENSITY hi: the hour's ceiling holds)
        t0 = float(ctx.tracks[0].get("set_time") or 0)
        last = ctx.tracks[n]
        hours = max(0.1, (float(last.get("set_time") or 0) + float(last.get("mix_out") or 0)
                          - float(last.get("play_from") or 0) - t0) / 3600.0)
        style = _track_style(ctx, min(1, n))
        scale = scale_for(ctx.event, ctx.phase(min(1, n)))
        try:
            for fam in FX_FAMILIES:
                if self.counts.get(fam, 0) + 1 <= density(style, fam)[1] * max(1.0, scale) * hours:
                    self.credit[fam] = max(self.credit[fam], 1.0)
            for i, kind in order:
                before = self.counts["placed"]
                if kind == "t":
                    prev = (ctx.tracks[i - 1].get("transition") or {}) if i else {}
                    fams = [RECIPES[e["recipe"]].family for e in prev.get("effects") or [] if e.get("recipe") in RECIPES]
                    self.last_trans_family = fams[0] if fams else TECHNIQUE_FAMILY.get(prev.get("technique"))
                    self.transition(i)
                else:
                    self.track(i + 1, accrue=False, limit=1)        # the track the mix brought in
                if self.counts["placed"] > before and self._breaks_variety(self.placed[-1]):
                    self._take_back(self.placed[-1])
                if self.counts["placed"] > before:
                    fam = self.placed[-1].family
                    saved[fam] = saved.get(fam, 0.0) - 1.0
                    self.counts["opening"] = 1
                    break
        finally:
            self.credit = saved

    def vary_cuts(self):
        """SAME_VARIANT_MAX: a dancefloor set never plays the same transition variant (technique, length, chop,
        shape, effects, tricks) more than twice in a row; a third plain cut (hardcore's tempo steps force cuts)
        gets a fitting transition effect so it is heard as another cut (an echo-out cut, a freeze, a stop).
        Like the opening it borrows one credit, only under the style's ceiling; every critic rule still applies."""
        ctx = self.ctx
        if not taste.dancefloor(ctx.event):
            return
        n = min(len(ctx.tracks), len(ctx.sequence)) - 1
        if n < 3:
            return
        t0 = float(ctx.tracks[0].get("set_time") or 0)
        last = ctx.tracks[n]
        hours = max(0.1, (float(last.get("set_time") or 0) + float(last.get("mix_out") or 0)
                          - float(last.get("play_from") or 0) - t0) / 3600.0)
        keys = [variant_key(ctx.tracks[i].get("transition") or {}) for i in range(n)]
        for i in range(SAME_VARIANT_MAX, n):
            if any(keys[i - k] != keys[i] for k in range(1, SAME_VARIANT_MAX + 1)):
                continue
            if float(ctx.phase(i).get("energy") or 0) < rulebook.CALM_ENERGY:
                continue
            saved = dict(self.credit)
            style = _track_style(ctx, i)
            scale = scale_for(ctx.event, ctx.phase(i))
            before = self.counts["placed"]
            try:
                for fam in FX_FAMILIES:
                    if self.counts.get(fam, 0) + 1 <= density(style, fam)[1] * max(1.0, scale) * hours:
                        self.credit[fam] = max(self.credit[fam], 1.0)
                prev = ctx.tracks[i - 1].get("transition") or {}
                fams = [RECIPES[e["recipe"]].family for e in prev.get("effects") or [] if e.get("recipe") in RECIPES]
                self.last_trans_family = fams[0] if fams else TECHNIQUE_FAMILY.get(prev.get("technique"))
                self.transition(i)
                if self.counts["placed"] > before and self._breaks_variety(self.placed[-1]):
                    self._take_back(self.placed[-1])
                if self.counts["placed"] > before:
                    saved[self.placed[-1].family] = saved.get(self.placed[-1].family, 0.0) - 1.0
                    self.counts["varied"] = self.counts.get("varied", 0) + 1
                    keys[i] = variant_key(ctx.tracks[i].get("transition") or {})
            finally:
                self.credit = saved

    def lead_ins(self):
        """v8 (rulebook.HARD_SWITCHES): every cut and drop-in gets an effect that leads into it (an echo out, a
        freeze, a reverb impact on the incoming's drop, a ramp delay or riser over the last bars), never a dry
        switch. Like the opening it borrows one credit, under the style's ceiling for the set; in a set whose
        switches are rationed as the planner rations them (rulebook.HARD_SWITCH_HOUR_MAX an hour) the ceiling
        yields for them (two lead-ins an hour at most). Blend styles (rulebook.SWITCH_STYLES) and, since v8 polish,
        the vocal styles (critic.VOCAL_SWITCH_STYLES, under their ceilings); not in calm phases, where the planner
        plays no hard switch; every critic rule still applies. A transition trick (a loop
        roll, a scratch) already leads in. Counts lead_in (placed) and dry_switch (nothing fitted)."""
        ctx = self.ctx
        n = min(len(ctx.tracks), len(ctx.sequence)) - 1
        t0 = float(ctx.tracks[0].get("set_time") or 0) if n > 0 else 0.0
        last = ctx.tracks[n] if n > 0 else {}
        hours = max(0.1, (float(last.get("set_time") or 0) + float(last.get("mix_out") or 0)
                          - float(last.get("play_from") or 0) - t0) / 3600.0)
        switches = sum(1 for t in ctx.tracks[:n] if (t.get("transition") or {}).get("technique") in rulebook.HARD_SWITCHES)
        rationed = switches <= rulebook.HARD_SWITCH_HOUR_MAX * max(1.0, hours)
        for i in range(n):
            tr = ctx.tracks[i].get("transition") or {}
            if tr.get("technique") not in rulebook.HARD_SWITCHES or tr.get("effects") or tr.get("tricks"):
                continue
            if float(ctx.phase(i).get("energy") or 0) < rulebook.CALM_ENERGY:
                continue                    # a calm phase stays nearly dry (taste.CALM_DENSITY_SHARE; the planner
                                            # plays no hard switch there, planner.choose_transition switch_ok)
            hard = bool(ctx.phase(i).get("hard"))
            pair = rulebook.pair_style(ctx.style(i), ctx.style(i + 1), hard)
            if pair not in rulebook.SWITCH_STYLES and pair not in critic.VOCAL_SWITCH_STYLES:
                continue
            # v8 polish: the vocal styles too (critic.VOCAL_SWITCH_STYLES: hip hop, rnb, pop ...; a dry hip hop
            # cut "cut the music away", the listener 2026-12-23): there the cut is the native move, its lead-in (an echo
            # out of the last word, a stop, a filter) comes from the families the style's ceiling leaves room for
            saved = dict(self.credit)
            before = self.counts["placed"]
            self.leading = True
            style = _track_style(ctx, i)
            scale = scale_for(ctx.event, ctx.phase(i))
            try:
                for fam in FX_FAMILIES:       # under the style's ceiling for this set (taste.DENSITY hi) ...
                    if (rationed and pair in rulebook.SWITCH_STYLES) or self.counts.get(fam, 0) + 1 <= density(style, fam)[1] * max(1.0, scale) * hours:
                        self.credit[fam] = max(self.credit[fam], 1.0)     # ... unless the switches are rationed
                prev = (ctx.tracks[i - 1].get("transition") or {}) if i else {}
                fams = [RECIPES[e["recipe"]].family for e in prev.get("effects") or [] if e.get("recipe") in RECIPES]
                self.last_trans_family = fams[0] if fams else TECHNIQUE_FAMILY.get(prev.get("technique"))
                self.transition(i)
                if self.counts["placed"] > before:
                    fam = self.placed[-1].family
                    saved[fam] = saved.get(fam, 0.0) - 1.0
                    self.counts["lead_in"] = self.counts.get("lead_in", 0) + 1
                else:
                    self.counts["dry_switch"] = self.counts.get("dry_switch", 0) + 1
            finally:
                self.credit = saved
                self.leading = False

    def hour_count(self, name, t):
        """How often `name` is already placed within an hour either side of set time t (RECIPE_HOUR_MAX)."""
        return sum(1 for p in self.placed if p.recipe == name and abs(p.t0 - t) < 3600.0)

    def makes_run(self, name, t):
        """VARIETY_RUN in time order: placing `name` at set time t would make a run of one recipe."""
        timed = sorted(((p.t0, p.recipe) for p in self.placed), key=lambda x: x[0])
        names = [r for x, r in timed if x < t] + [name] + [r for x, r in timed if x >= t]
        k = sum(1 for x, _ in timed if x < t)
        run = taste.VARIETY_RUN
        return any(names[j:j + run] == [name] * run for j in range(max(0, k - run + 1), k + 1))

    def _breaks_variety(self, it):
        """VARIETY_RUN in time order: an effect placed out of order must not make a run of one recipe."""
        names = [p.recipe for p in sorted(self.placed, key=lambda p: p.t0)]
        run = taste.VARIETY_RUN
        return any(names[k:k + run] == [names[k]] * run for k in range(len(names) - run + 1))

    def _take_back(self, it):
        holder = self.ctx.tracks[it.i] if it.owner == "track" else (self.ctx.tracks[it.i].get("transition") or {})
        lst = holder.get("effects") or []
        if it.eff in lst:
            lst.remove(it.eff)
        if "effects" in holder and not lst:
            holder.pop("effects")
        self.uncommit(it)

    def breath(self, i):
        """breath_before_top_moment: the track before a showpiece keeps at most one effect of its own."""
        entry = self.ctx.tracks[i]
        effs = entry.get("effects") or []
        while len(effs) > taste.BREATH_BEFORE_TOP_MOMENT:
            gone = effs.pop()
            it = next((p for p in self.placed if p.eff is gone), None)
            if it:
                self.uncommit(it)
            self.counts["breath"] = self.counts.get("breath", 0) + 1
        if "effects" in entry and not effs:
            entry.pop("effects")


def place_effects(ctx):
    """The effects step (contract 4.2 step 5): last, so it fills around everything placed before
    and judges density over all of it. Returns a count dict (placed, per owner, per family, floor,
    refused); nothing placed: {}."""
    run = _Run(ctx)
    n = min(len(ctx.tracks), len(ctx.sequence))
    for i in range(n):
        run.track(i)
        run.transition(i)
    run.opening()
    run.vary_cuts()
    run.lead_ins()
    return {k: v for k, v in run.counts.items() if v} if run.counts["placed"] else {}


# ── the check (contract 4.4) ───────────────────────────────────────────────

# Throws and freezes sit on the last beat before a musical moment of the outgoing, never at a bare time:
# in a track the bar before its stop, fill or 16-bar line (track_moments), at a transition the beat before
# the cut or swap (timed). The measured moment leads (M setstats 1: 3 of 4 hard techno throws at a stop
# within 8 bars before a drop); a bare phrase line is the last choice (E).
THROWS = ("echo_throw", "ping_pong_throw", "reverb_throw", "echo_stop")
THROW_ANCHOR_WEIGHT = {"stop_before_drop": 4.0, "stop": 1.0, "fill": 1.0, "phrase": 0.5}


# One recipe at most this often in any hour (coordinator 12-21, critic: an hp sweep five times an hour is a habit),
# unless the allowed sets measured more of it (M setstats 1: Brutalismus echo throws ~12/h, 4 to 7 repeats each).
RECIPE_HOUR_MAX = 2
RECIPE_HOUR_MEASURED = {("hard_techno", "echo_throw"): 12,
                        ("techno", "echo_throw"): 1}        # M setstats 1: Awakenings echo throw <=1/h


def recipe_hour_max(style, name):
    return RECIPE_HOUR_MEASURED.get((style, name), RECIPE_HOUR_MAX)


PLAIN_TECHNIQUES = ("bass_swap", "blend")
SAME_VARIANT_MAX = 2     # the same transition variant at most this often in a row on a dancefloor (vary_cuts)


def variant_key(tr):
    """What a listener tells apart in a transition: technique, length, chop pattern, shape (a double drop, a
    slam after a riser), the transition's effect families and its tricks (a loop roll into the cut)."""
    fams = sorted(RECIPES[e["recipe"]].family if e.get("recipe") in RECIPES else str(e.get("recipe"))
                  for e in tr.get("effects") or [])
    return (tr.get("technique"), tr.get("bars"), (tr.get("fx") or {}).get("chop"), tr.get("shape"),
            tuple(fams), tuple(sorted(str(a.get("name")) for a in tr.get("tricks") or [])))


def heard_at(ctx, i):
    """What a listener hears performed at mix i+1 (track i -> i+1) and in the track it brings in, before
    the next mix: an effect technique, a quick cut, a double drop, transition effects, layers, tricks,
    and the incoming track's effects, layers, tricks and jumps. [] = a plain mix."""
    t = ctx.tracks[i]
    tr = t.get("transition") or {}
    nxt = ctx.tracks[i + 1] if i + 1 < len(ctx.tracks) else {}
    out = []
    if tr.get("technique") in TECHNIQUE_FAMILY or (tr.get("technique") in rulebook.ACCENTS
                                                    and tr.get("technique") != "segue"):
        out.append(tr["technique"])
    if (tr.get("fx") or {}).get("chop"):
        out.append("quick_cut")
    if tr.get("shape") == "double_drop":
        out.append("double_drop")
    for key in ("effects", "layers", "tricks"):
        out += [f"{key}:{x.get('recipe') or x.get('role') or x.get('name') or x.get('type')}" for x in tr.get(key) or []]
        out += [f"in:{key}:{x.get('recipe') or x.get('role') or x.get('name') or x.get('type')}"
                for x in nxt.get(key) or []]
    out += [f"jump:{j.get('kind')}" for j in nxt.get("jumps") or []]
    return out


def _remove(ctx, it):
    holder = ctx.tracks[it.i] if it.owner == "track" else (ctx.tracks[it.i].get("transition") or {})
    lst = holder.get("effects") or []
    if it.eff in lst:
        lst.remove(it.eff)
    if "effects" in holder and not lst:
        holder.pop("effects")
    ctx.ledger.spans = [s for s in ctx.ledger.spans if not (s.ref and s.ref.get("eff") is it.eff)]


def judge(ctx, remove=False):
    """All fx rule notes over the plan as it stands ("RULE: what: why"). remove: take out every effect
    over a hard limit (all rules but the soft FX_IN_FLOW and WET_HOT notes)."""
    notes, kept = [], []
    extra = _other_wet(ctx)
    for it in items(ctx):
        found = faults(it, kept, extra)
        notes += [f"{rule}: {it.name()}: {why}" for rule, why in found]
        if found and remove:
            _remove(ctx, it)
        else:
            kept.append(it)
    # FX_REPEAT: the same family on two transitions in a row; one recipe too often in 15 minutes
    n = min(len(ctx.tracks), len(ctx.sequence))
    fams = []
    for i in range(n - 1):
        tr = ctx.tracks[i].get("transition") or {}
        mine = [x for x in kept if x.owner == "transition" and x.i == i]
        fams.append((mine[0].family if mine else TECHNIQUE_FAMILY.get(tr.get("technique")), mine))
    for (fa, mine_a), (fb, mine_b) in zip(fams, fams[1:]):
        mine = mine_b or mine_a                     # ours goes; two planner techniques are the planner's
        if fa and fa == fb and mine:
            notes.append(f"FX_REPEAT: {mine[0].name()}: {fb} on two transitions in a row")
            if remove:
                _remove(ctx, mine[0])
                kept = [k for k in kept if k is not mine[0]]
    by_recipe = {}
    for it in kept:
        by_recipe.setdefault(it.recipe, []).append(it)
    for recipe, lst in by_recipe.items():
        for k, it in enumerate(lst):
            if sum(1 for o in lst[:k] if it.t0 - o.t0 < 15 * 60) >= taste.SAME_RECIPE_PER_15MIN:
                notes.append(f"FX_REPEAT: {it.name()}: {recipe} more than {taste.SAME_RECIPE_PER_15MIN} times in 15 min")
                if remove:
                    _remove(ctx, it)
    # FX_IN_FLOW (soft): effects with no moment, more than one per FX_IN_FLOW_PER_MIN in house, deep, disco
    moments = {r.moment for r in RECIPES.values()}
    flow = [it for it in kept if it.style in ("house", "deep_house", "disco") and it.eff.get("moment") not in moments]
    notes += [f"FX_IN_FLOW: {b.name()}: an effect with no reason mid-phrase"
              for a, b in zip(flow, flow[1:]) if b.t0 - a.t0 < taste.FX_IN_FLOW_PER_MIN * 60]
    # WET_HOT (soft, a proxy for the gain model): time-effect wet summed over the channels at once
    for it in kept:
        if it.is_time:
            w = _peak(it.eff) + sum(_peak(o.eff) for o in kept
                                    if o is not it and o.is_time and _overlap(o.t0, o.t_on, it.t0, it.t_on))
            if w > WET_HOT_SUM:
                notes.append(f"WET_HOT: {it.name()}: {w:.2f} wet summed")
    return notes


def check(ctx):
    """fx's critic step (contract 4.2 step 6): the notes, with effects over a hard limit removed."""
    return judge(ctx, remove=True)


# ── statistics: effects per hour by family, moment and recipe, and faults ──

def performed_times(ctx):
    """Set times where the plan itself (not the ledger) has a trick, a layer, a jump or an effect-like
    transition technique: what NO_FX_DESERT counts besides fx.py's own effects."""
    accents = rulebook.ACCENTS + ("echo_out",)
    out = []
    for i in range(min(len(ctx.tracks), len(ctx.sequence))):
        t = ctx.tracks[i]
        out += [ctx.set_time(i, float(k["at"])) for k in t.get("tricks") or [] if k.get("at") is not None]
        out += [ctx.set_time(i, float(k["at"])) for k in t.get("layers") or [] if k.get("at") is not None]
        out += [ctx.set_time(i, float(k["at"])) for k in t.get("jumps") or [] if k.get("at") is not None]
        tr = t.get("transition") or {}
        if tr and i + 1 < min(len(ctx.tracks), len(ctx.sequence)):
            start = ctx.set_time(i, float(t.get("mix_out") or 0))
            # a quick cut and a double drop are heard performance too (taste: lead decision 12-21), as the
            # desert floor's own memory (_activity: the ledger) already counts them
            if tr.get("technique") in accents or (tr.get("fx") or {}).get("chop") or tr.get("shape") == "double_drop":
                out.append(start)
            beat = 60.0 / float(tr.get("tempo") or ctx.sequence[i].get("bpm") or 120)
            out += [start + float(k.get("at_beat") or 0) * beat for k in (tr.get("tricks") or []) + (tr.get("layers") or [])]
    return out


def plan_stats(ctx):
    """plan_stats-style numbers for one placed plan: hours, effects per hour (all, per family, per
    moment), recipes, the largest family's share, calm vs peak density, the longest stretch with no
    FX or tricks (minutes), and the critic's faults per rule."""
    its = items(ctx)
    n = min(len(ctx.tracks), len(ctx.sequence))
    if not n:
        return {"hours": 0.0, "effects": 0, "per_hour": 0.0}
    first, last = ctx.tracks[0], ctx.tracks[n - 1]
    t_start = float(first.get("set_time") or 0)
    t_end = float(last.get("set_time") or 0) + float(last.get("mix_out") or 0) - float(last.get("play_from") or 0)
    hours = max(1e-6, (t_end - t_start) / 3600.0)
    fam, mom, rec = {}, {}, {}
    for it in its:
        fam[it.family] = fam.get(it.family, 0) + 1
        mom[it.eff.get("moment", "?")] = mom.get(it.eff.get("moment", "?"), 0) + 1
        rec[it.recipe] = rec.get(it.recipe, 0) + 1
    seg = {"calm": [0, 0.0], "peak": [0, 0.0]}
    for i in range(n):
        e = ctx.phase(i).get("energy")
        key = None if e is None else "calm" if e < rulebook.CALM_ENERGY else "peak" if e >= rulebook.PEAK_ENERGY else None
        if key:
            seg[key][1] += max(0.0, float(ctx.tracks[i].get("mix_out") or 0) - float(ctx.tracks[i].get("play_from") or 0))
            seg[key][0] += sum(1 for it in its if it.i == i)
    marks = performed_times(ctx) + [it.t0 for it in its]
    marks = [t_start] + sorted(a for a in marks if t_start <= a <= t_end) + [t_end]
    rules = {}
    for note in judge(ctx, remove=False):
        rules[note.split(":")[0]] = rules.get(note.split(":")[0], 0) + 1
    total = sum(fam.values())
    per = lambda d: {k: round(v / hours, 2) for k, v in sorted(d.items())}
    return {
        "hours": round(hours, 3), "effects": total, "per_hour": round(total / hours, 2),
        "family_per_hour": per(fam), "moment_per_hour": per(mom), "recipes": dict(sorted(rec.items())),
        "technique_fx": sum(1 for e in ctx.tracks[:n - 1] if (e.get("transition") or {}).get("technique") in TECHNIQUE_FAMILY),
        "largest_share": round(max(fam.values()) / total, 2) if total else 0.0,
        "calm_per_hour": round(seg["calm"][0] / (seg["calm"][1] / 3600), 2) if seg["calm"][1] else None,
        "peak_per_hour": round(seg["peak"][0] / (seg["peak"][1] / 3600), 2) if seg["peak"][1] else None,
        "longest_dry_min": round(max(b - a for a, b in zip(marks, marks[1:])) / 60.0, 1),
        "faults": rules,
    }


# ── set-level taste (perform.set_checks, HOOK(B2)) ──────────────────────────

def performed(ctx):
    """Everything performed on top of the set, from the whole ledger (effects, layers, in-track tricks and
    scratches, jumps and whatever the other steps add) plus what only the plan holds (transition tricks,
    effect-like transition techniques, jumps): [(set time, family, name, track index)], in time order."""
    out, seen = [], set()

    def add(t, fam, name, i):
        key = (round(t, 1), name, i)
        if key not in seen:
            seen.add(key)
            out.append((t, fam, name, i))
    for s in ctx.ledger.spans:
        name = (s.ref or {}).get("recipe") if (s.ref or {}).get("owner") == "fx" else s.kind
        if s.family == "layer" and (s.ref or {}).get("role"):
            name = f"layer:{s.ref['role']}"     # a tool, a perc loop and a hook are three moves (FX_VARIETY); the family stays "layer"
        add(s.t0, s.family, name or s.kind, s.track)
    n = min(len(ctx.tracks), len(ctx.sequence))
    accents = rulebook.ACCENTS + ("echo_out",)
    for i in range(n):
        t = ctx.tracks[i]
        for j in t.get("jumps") or []:
            if j.get("at") is not None:
                add(ctx.set_time(i, float(j["at"])), "jump", "jump", i)
        tr = t.get("transition") or {}
        if not tr or i + 1 >= n:
            continue
        start = ctx.set_time(i, float(t.get("mix_out") or 0))
        beat = 60.0 / float(tr.get("tempo") or ctx.sequence[i].get("bpm") or 120)
        for k in tr.get("tricks") or []:
            add(start + float(k.get("at_beat") or 0) * beat, tricks.family(k.get("name")), k.get("name"), i)
        if tr.get("technique") in accents:
            add(start, tricks.family(tr["technique"]), tr["technique"], i)
    return sorted(out)


def _track_at(ctx, t):
    n = min(len(ctx.tracks), len(ctx.sequence))
    k = 0
    for i in range(n):
        if float(ctx.tracks[i].get("set_time") or 0) <= t:
            k = i
    return k


def opening_due(ctx):
    """The opening rule applies: a dancefloor set that does not open in a calm phase (a warehouse
    warm-up at 0.35 may stay plain; contract 4.3: nothing in calm phases)."""
    e = ctx.phase(0).get("energy") if ctx.tracks else None
    return taste.dancefloor(ctx.event) and (e is None or float(e) >= rulebook.CALM_ENERGY)


def opening_note(ctx):
    """PLAIN_OPENING: a dancefloor set whose first OPENING_PLAIN_MAX + 1 mixes are all plain."""
    n = min(len(ctx.tracks), len(ctx.sequence)) - 1
    k = min(taste.OPENING_PLAIN_MAX + 1, n)
    if k > taste.OPENING_PLAIN_MAX and opening_due(ctx) and not any(heard_at(ctx, i) for i in range(k)):
        return [f"PLAIN_OPENING: the first {k} mixes have nothing heard on top"]
    return []


def set_notes(ctx):
    """Set-level taste over the whole performance (contract 4.4 "set"):
    NO_FX_DESERT (a peak block of a desert-prone style this long with nothing performed), FX_OVERUSE (one
    family over its genre's share, taste.OVERUSE_SHARE_BY_STYLE), FX_RESTRAINT (calm phases over
    CALM_DENSITY_SHARE of the peak density), FX_VARIETY (the same recipe VARIETY_RUN times in a row at the peak)."""
    n = min(len(ctx.tracks), len(ctx.sequence))
    if not n:
        return []
    notes = []
    items_ = performed(ctx)
    styles = [_track_style(ctx, i) for i in range(n)]
    energy = [ctx.phase(i).get("energy") for i in range(n)]
    peak = [e is not None and e >= rulebook.PEAK_ENERGY for e in energy]
    calm = [e is not None and e < rulebook.CALM_ENERGY for e in energy]
    # NO_FX_DESERT: a gap counts where it runs through peak tracks of a desert-prone style
    t0 = float(ctx.tracks[0].get("set_time") or 0)
    last = ctx.tracks[n - 1]
    t1 = float(last.get("set_time") or 0) + float(last.get("mix_out") or 0) - float(last.get("play_from") or 0)
    marks = [t0] + [x[0] for x in items_ if t0 <= x[0] <= t1] + [t1]
    for a, b in zip(marks, marks[1:]):
        if b - a < taste.NO_FX_DESERT_MIN * 60:
            continue
        span = [i for i in range(n) if float(ctx.tracks[i].get("set_time") or 0) < b
                and float(ctx.tracks[i].get("set_time") or 0) + float(ctx.tracks[i].get("mix_out") or 0)
                - float(ctx.tracks[i].get("play_from") or 0) > a]
        hot = [i for i in span if peak[i] and styles[i] in taste.DESERT_STYLES]
        if hot and len(hot) * 2 >= len(span):
            notes.append(f"NO_FX_DESERT: {(b - a) / 60:.0f} min with nothing performed from {a / 60:.1f} min "
                         f"({styles[hot[0]]}, peak)")
    # FX_OVERUSE per genre
    by_style = {}
    for t, fam, name, i in items_:
        by_style.setdefault(styles[i] if 0 <= i < n else styles[_track_at(ctx, t)], []).append(fam)
    for style, fams in sorted(by_style.items()):
        if len(fams) < taste.OVERUSE_MIN_ITEMS:
            continue
        top = max(set(fams), key=fams.count)
        share = fams.count(top) / len(fams)
        limit = taste.OVERUSE_SHARE_BY_STYLE.get(style, (taste.OVERUSE_SHARE, "E"))[0]
        if share > limit + 1e-9:
            notes.append(f"FX_OVERUSE: {style}: {top} is {share:.0%} of {len(fams)} performed moves ({limit:.0%} allowed)")
    # FX_RESTRAINT: calm against peak density, all performance counted
    secs = lambda flags: sum(max(0.0, float(ctx.tracks[i].get("mix_out") or 0) - float(ctx.tracks[i].get("play_from") or 0))
                             for i in range(n) if flags[i])
    count = lambda flags: sum(1 for x in items_ if 0 <= x[3] < n and flags[x[3]])
    cs, ps = secs(calm), secs(peak)
    if cs >= 600 and ps >= 600:
        c, p = count(calm) / cs * 3600, count(peak) / ps * 3600
        if c > taste.CALM_DENSITY_SHARE * p + 1e-9 and c > 1:
            notes.append(f"FX_RESTRAINT: calm phases {c:.1f}/h against {p:.1f}/h at the peak "
                         f"({taste.CALM_DENSITY_SHARE:.0%} allowed)")
    # FX_VARIETY: the same recipe (or trick) VARIETY_RUN times in a row at the peak
    run, prev = 0, None
    for t, fam, name, i in items_:
        if not (0 <= i < n and peak[i]):
            run, prev = 0, None
            continue
        run = run + 1 if name == prev else 1
        prev = name
        if run == taste.VARIETY_RUN:
            notes.append(f"FX_VARIETY: {name} {taste.VARIETY_RUN} times in a row at {t / 60:.1f} min")
    return notes + opening_note(ctx)
