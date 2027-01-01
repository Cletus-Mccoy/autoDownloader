"""Extra decks C and D: when a third or fourth deck fits the music, and what goes on it
(dj-perform-contract.md sections 2.1, 3 and 4; research: ~/platform-work/dj-perform-research.md
sections 2, 5 and 6.3; measured: dj-perform-setstats.md sections 2 and 4).

Multi-deck is an option the DJ picks when it fits the music, never a quota (the listener: "it's up
to the DJ"). Restraint is pro taste: a deep house dinner gets nothing, a peak-time techno or
hardcore set gets the measured rates. What a pro reaches for (research 2.1-2.5):

  tool      (C) DJ Rush: a second kick or low pattern from another record for a few bars
                (measured: ~14 an hour, 2-32 bars, median 6, more in the build than at the peak)
  perc      (C) a percussion loop under the groove (hats, shakers), low off, high-passed
  tool bed  (C) DVS1's hopscotch / Sims: a percussive tool across a whole A -> B transition
  carpet    (C) Liebing/Hawtin: a loop of the outgoing's groove held under the new track
  acapella  (D) a vocal hook (the stems pass: 315 hooks) over an instrumental groove, or the
                next record's vocal teasing it (tech house: a 1-bar loop; hardcore: a vocal
                intro over the outgoing's last phrase); "mashup" when the hook comes from a
                record outside the set (a showpiece)
  double_drop (C) the 3-deck build into a double drop (dnb, hardcore): a third record's build
                and drums, its bass off, landing with both drops
  rapid     (C) hardcore: the outgoing's 1-bar kick loop held over the incoming's beatless
                intro, cut on the one where its kicks come in (short, never minutes)

Band rules (research 2.3): exactly one deck owns the low band, one the vocal or lead; layers
sit at -3..-6 dB (3 decks) or -6..-9 dB (4 decks) with a high-pass; the master rises at most
+1 dB. Entry low-off highs-first on a phrase one, exit by EQ extraction (Mills): highs
killed, then mids, then the fader.

Every number carries its mark: (S) sourced, (M) measured on the allowed sets, (E) estimated.
plan_layers(ctx) places; check(ctx) is the critic (notes "<RULE>: cost id reason"; a fault
over a hard limit removes the layer); plan_stats(...) measures a plan per style.
"""

import math
import re

from . import critic, keys, rulebook, taste, tricks

# ── deck roles (research 2.2; contract 2.1) ──────────────────────────────
DECK_OF = {"tool": "C", "perc": "C", "carpet": "C", "double_drop": "C", "rapid": "C",
           "acapella": "D", "mashup": "D", "bed": "D", "noise": "D"}
VOCAL_ROLES = ("acapella", "mashup")
PITCHED_ROLES = ("acapella", "mashup", "bed", "carpet")      # key gate (research 2.3.5); drums need none
SHOWPIECE_ROLES = ("mashup", "double_drop")                  # taste.SHOWPIECES (plus "four_deck")

# ── per-style rates per hour of a peak-ish phase: (lo, hi, mark) ─────────
# accent: short tool layers inside a track (DJ Rush); moment: 3-deck moments (research 6.1 / 2.4);
# four: 4-deck moments. A range is a ceiling for taste: the planner draws inside it, the critic
# removes what goes over `hi` in an hour (contract 4.4 "overuse"). Setstats replaces (E) by (M).
RATES = {
    "techno": {"accent": (6, 14, "M setstats 2: DJ Rush 13.6 +-5.5/h extra low patterns"),
               "moment": (2, 6, "E research 6.1"), "four": (0, 1, "E research 6.1")},
    "hard_techno": {"accent": (0, 3, "M setstats 2: Brutalismus 0 extra low; E"),
                    "moment": (2, 5, "E research 6.1"), "four": (0, 2, "E research 6.1")},
    "hardcore": {"accent": (0, 0, "M setstats 2: Thunderdome 0 extra low"),
                 "moment": (1, 4, "M low setstats 2: third source in 4 transitions / 0.92 h; E research 1-3"),
                 "four": (0, 0, "E research 6.1")},
    "tech_house": {"accent": (0, 2, "E"), "moment": (2, 4, "E research 6.1"), "four": (0, 1, "E research 6.1")},
    "house": {"accent": (0, 0, "E"), "moment": (0, 2, "E research 6.1"), "four": (0, 0, "E")},
    "deep_house": {"accent": (0, 0, "E"), "moment": (0, 0, "E research 6.1: deep / dinner 0"), "four": (0, 0, "E")},
    "trance": {"accent": (0, 0, "E"), "moment": (0, 2, "E research 6.1"), "four": (0, 0, "E")},
    "dnb": {"accent": (0, 0, "E"), "moment": (2, 5, "S TR: double drops 2-5"), "four": (0, 1, "E research 6.1")},
    "hiphop": {"accent": (0, 0, "E"), "moment": (1, 3, "E research 6.1"), "four": (0, 0, "E")},
    "pop": {"accent": (0, 0, "E"), "moment": (1, 3, "E research 6.1"), "four": (0, 1, "E research 6.1")},
    "disco": {"accent": (0, 0, "E"), "moment": (0, 1, "E research 6.1"), "four": (0, 0, "E")},
    "funk_soul": {"accent": (0, 0, "E"), "moment": (0, 1, "E research 6.1"), "four": (0, 0, "E")},
    "afro": {"accent": (0, 0, "E"), "moment": (0, 2, "E research 6.1: a percussion layer"), "four": (0, 0, "E")},
    "latin_club": {"accent": (0, 0, "E"), "moment": (0, 1, "E research 6.1"), "four": (0, 0, "E")},
}
# Acapella / mashup moments an hour at most (research 6.1, the acapella column; E): they count inside the
# moments above, and these keep the vocal ones rare where the research says 0-1.
VOCAL_PER_HOUR = {"techno": 1, "hard_techno": 1, "hardcore": 3, "tech_house": 1, "house": 1, "trance": 1, "dnb": 1,
                  "hiphop": 2, "pop": 2, "disco": 1, "funk_soul": 1, "afro": 1, "latin_club": 1}
# research 6.5: downtempo and the full-song styles are never multi-deck; reggae dub 0 (6.1)
NO_LAYER_STYLES = ("reggae", "downtempo", "ambient", "jazz", "classical", "songs", "world", "rock", "metal_punk",
                   "country", "latin_live", "other")

# The moments a style reaches for, with weights (research 2.4 table, 2.5 templates, 5.4 signatures; E).
MOMENTS = {
    "techno": (("carpet", 3), ("toolbed", 3), ("perc", 2), ("double_drop", 1), ("acapella", 0.5), ("tease", 0.5)),
    "hard_techno": (("toolbed", 3), ("acapella", 2), ("carpet", 1), ("double_drop", 1)),
    "hardcore": (("rapid", 3), ("tease", 3), ("double_drop", 2)),
    "tech_house": (("tease", 3), ("perc", 2), ("acapella", 1)),
    "house": (("acapella", 3), ("perc", 2)),
    "trance": (("acapella", 2), ("carpet", 1)),
    "dnb": (("double_drop", 4), ("acapella", 1)),
    "hiphop": (("acapella", 3),),
    "pop": (("acapella", 3),),
    "disco": (("perc", 1), ("acapella", 1)),
    "funk_soul": (("acapella", 1),),
    "afro": (("perc", 3),),
    "latin_club": (("acapella", 1),),
}

# Phase scaling (research 6 / taste.PHASE_SCALE) and the measured accent shape: DJ Rush stacks more in
# the build than at the peak (setstats 4: 21 / 10 / 9 an hour, low / mid / peak energy) (M).
PHASE_SCALE = {"warm-up": 0.4, "build": 0.8, "peak": 1.0, "wind-down": 0.6, "cool-down": 0.6, "close": 0.6,
               "late": 0.6, "deeper": 0.6, "end": 0.6, "high": 1.0}                   # (E research 5.2, 6)
ACCENT_SCALE = {"warm-up": 1.0, "build": 1.0, "peak": 0.75}     # (M setstats 4); other phases 0.8
FRONT_ACCENT = 2.0              # HOOK(B2): techno accents in the set's first FRONT_SECONDS (M setstats 4: 24/h vs 12/h)
FRONT_SECONDS = 15 * 60.0
# The measured time profile of all layer events an hour (accents and moments together), per style:
# (front, after, peak). "front" = the first FRONT_SECONDS of the set where layering may happen (its
# first non-calm stretch), "after" = later non-peak stretches, "peak" = phases at PEAK_ENERGY or more.
# Techno: DJ Rush stacks tools and percussion at the start and plays cleaner at the peak (M setstats 2/4:
# 24/h in the first 15 min, 12/h after; 21 / 10 / 9 an hour at low / mid / peak energy). The accents fill
# what the moments leave: B2's front x2 and peak x0.75 are this table's ratios. Other styles: no time
# profile measured (Thunderdome / Brutalismus: no extra low patterns), they keep the phase scaling.
PROFILE = {"techno": (24.0, 12.0, 9.0)}
PROFILE_SPREAD = (0.85, 1.15)   # one set's own factor on the profile (E)
ACCENTS_PER_TRACK = 3           # at most this many accents in one record (E: 24/h over ~3 min records)
ACCENT_STEP = 4                 # an accent starts on a 4-bar line of the phrase grid (E: a tool is a short punctuation)
PERC_ACCENT = 0.3               # techno: share of accents that are a short percussion loop instead of the low pattern (E)
PERC_ACCENT_BARS = (4, 8, 8)    # as short as DJ Rush's patterns (M setstats 2: p25-50-75 4.5-6-10 bars)
# where an accent enters (E research 2.2 / 2.5): its record's groove, its last phrase before the mix
# (on the outgoing), the bars before a drop (percussion through the breakdown, out on the drop) or the
# first phrase after the mix (on the incoming)
ENTRIES = (("groove", 3), ("outgoing", 2), ("breakdown", 1.5), ("incoming", 1.5))
PEAK_ACCENT_BARS = 8            # at the peak an accent stays short (M setstats 2: median 6 bars; critic 12-22)
PEAK_GAP_S = 120.0              # ... sounds alone, and the next layer waits this long (E, critic 12-22: no clusters)
BREAKDOWN_BARS = (4, 8)         # a percussion loop through the last bars of a breakdown, out on the drop (E)
DD_CREDIT = 0.5                 # a planned double drop takes the third deck at this much moment credit (E)
CREDIT_CAP = 1.6                # carried credit never builds a burst (E)

# ── lengths in bars (research 6.3; setstats 2) ───────────────────────────
TOOL_BARS = (4, 4, 6, 8, 16)            # techno accent, median 6 (M setstats 2: p25-50-75 4.5-6-10, a lower bound)
HARD_TOOL_BARS = (4, 8, 8, 16)          # hard techno 8-16 (E research 6.3)
PERC_BARS = (8, 16, 16, 32)             # tool/perc 16-32 (E research 6.3), 8 for short phases
CARPET_HOLD_BARS = (8, 16, 16, 32)      # a carpet under the new track 8-32 (E research 2.2)
ACAPELLA_BARS = (8, 16)                 # a hook phrase, at most 2 passes, capped at 16 (lead decision)
TEASE_BARS = 8                          # tech house: a <= 1-bar vocal loop teasing the next track (S pioneer)
DD_AFTER_BARS = (8, 16)                 # a double drop partner 8-16 bars after the drop (E research 6.3)
RAPID_BARS = (2, 4, 8)                  # hardcore: short loops over a cut, never minutes (S RBMA O'Sullivan)
TOOLBED_MIN_BARS = 16                   # a tool across a transition (E research 2.5 hopscotch)
LENGTH = {"tool": (2, 32), "perc": (3, 32), "carpet": (8, 32), "acapella": (4, 16), "mashup": (4, 16),
          "bed": (4, 16), "double_drop": (8, 24), "rapid": (1, 8)}        # (E research 6.3; perc from 4 bars
#                                                                            as a DJ Rush accent, M setstats 2; a real
#                                                                            grid's 4 bars measure ~3.7 average bars)

# ── levels and EQ (research 2.2, 2.3, 6.3) ───────────────────────────────
KILL = -26.0                            # levels.KILL_DB / dj_core.js
LEVEL_3 = (-6.0, -3.0)                  # layer level with 3 decks heard (E research 6.3)
LEVEL_4 = (-9.0, -6.0)                  # ... with 4 (E research 6.3)
LEVEL_WIDE = {"perc": (-9.0, -3.0), "bed": (-12.0, -6.0), "acapella": (-3.0, 0.0), "mashup": (-3.0, 0.0),
              "rapid": (-6.0, 0.0)}     # research 2.2 table: perc -6..-9, bed -6..-12, vocal 0..-3 (E)
GAIN = {"tool": -4.5, "perc": -6.0, "carpet": -4.5, "acapella": -3.0, "mashup": -3.0, "bed": -9.0,
        "double_drop": -4.5, "rapid": -3.0}                                  # (E)
EQ = {"tool": {"low": KILL, "mid": -3.0, "high": 0.0}, "perc": {"low": KILL, "mid": -3.0, "high": 0.0},
      "carpet": {"low": KILL, "mid": 0.0, "high": 0.0}, "acapella": {"low": KILL, "mid": 0.0, "high": 0.0},
      "mashup": {"low": KILL, "mid": 0.0, "high": 0.0}, "bed": {"low": KILL, "mid": 0.0, "high": -3.0},
      "double_drop": {"low": KILL, "mid": -3.0, "high": 0.0},
      "rapid": {"low": 0.0, "mid": -3.0, "high": -3.0}}                      # (E research 2.3.3)
HP = {"tool": 250, "perc": 300, "carpet": 200, "acapella": 140, "mashup": 140, "bed": 200, "double_drop": 200,
      "rapid": 0}                       # tool/perc 200-400, vocal 120-150, bed 200 (E research 2.3.3)
HP_MIN = {"tool": 200, "perc": 200, "carpet": 150, "acapella": 120, "mashup": 120, "bed": 150, "double_drop": 150,
          "rapid": 0}
# DJ Rush's second low pattern: the techno tool keeps a low tint 13 dB under the host's kick, so the
# host still owns the low band (E; the pattern itself M setstats 2). Hard techno: one kick only (6.5).
TINT = {"gain": -4.0, "low": -9.0, "hp": 70}
LOW_OWNER_DB = -12.0                    # gain + low EQ above this (and no HP >= LOW_HP_CUT) owns the low band (E)
LOW_HP_CUT = 100                        # an HP from this frequency removes the low band (E)
BAND_SHARE = (0.45, 0.40, 0.15)         # low/mid/high share of a full track's power (levels.FALLBACK_BASS_SHARE; E)
VOCAL_POWER = 0.3                       # a vocal stem's power against a full track (E)
MASTER_RISE_DB = 1.0                    # (E research 2.3.2)

# ── gates and spacing (research 6.3, taste) ──────────────────────────────
GRID_MIN = rulebook.LONG_CONF           # grid_confidence on every deck involved: layers expose drift (E)
FIRST_USE = 0.25                        # no layer before this share of the set (E research 6.3) ...
FIRST_SHOWPIECE = 0.35                  # ... no showpiece or 4-deck before this (E research 5.3)


def first_use(event, showpiece=False):
    """HOOK(B2, front density): a set that starts hot (taste.starts_hot: "go loco", a 1 h party) may layer
    from its first mixes; others wait for FIRST_USE / FIRST_SHOWPIECE of the set."""
    if taste.starts_hot(event):
        return taste.HOT_FIRST_SHOWPIECE if showpiece else taste.HOT_FIRST_USE
    return FIRST_SHOWPIECE if showpiece else FIRST_USE
SPACING_TRACKS = {"house": 3, "trance": 3, "deep_house": 3, "disco": 3, "funk_soul": 3, "afro": 3}  # (E research 6.3)
PEAK_SPACING_TRACKS = 2                 # peak techno/hard/hardcore/dnb: up to every 2nd transition (E research 6.3)
ACAPELLA_GAP_S = 600.0                  # acapellas >= 10 minutes apart (E research 6.3)
ACCENT_GAP_S = 60.0                     # two tool accents (E; DJ Rush stacks 24/h at the front: one per ~2.5 min, some closer)
DECK_GAP_S = 30.0                       # one layer per deck at a time, 30 s apart (contract 4.4)
SHOWPIECE_GAP_S = 8 * 60.0              # taste.SHOWPIECE_MIN_GAP_MIN at peak (E) ...
SHOWPIECE_GAP_CALM_S = 15 * 60.0        # ... 15 in warm-up and house (E)
DROP_CLEAR_BARS = 2                     # nothing enters, no vocal/carpet sounds in a drop's first bars (taste.FX_ON_DROP_BARS)
MAX_FULL = {"techno": 3, "hard_techno": 3}   # full-range tracks at once at peak; 2 elsewhere (E research 6.3)
HARDCORE_WORDS = ("gabber", "hardcore", "harcore", "frenchcore", "hardstyle", "uptempo", "terror")
HARDCORE_BPM = 160.0                    # a hard track from this tempo on is mixed as hardcore (M setstats 4: median 164)
DEEP_WORDS = ("deep", "lounge", "dinner", "chill")
DRUM_STYLES = ("techno", "hard_techno", "hardcore", "dnb")     # drum-led: an acapella may shift 2 st (E)


# ── small helpers ────────────────────────────────────────────────────────
def _words(text):
    return " " + re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()) + " "


def _f(x, default=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _bar(track):
    return _f(track.get("bar_seconds"), 0.0) or 240.0 / (_f(track.get("bpm"), 120.0) or 120.0)


def _bpm(track):
    return _f(track.get("bpm_work") or track.get("bpm"), 0.0)


def tempo_gap(a, b):
    """% gap between two tempos, half/double time allowed (a hook at 87 over 174)."""
    if not a or not b:
        return 100.0
    return min(abs(a * r - b) / b * 100 for r in (1.0, 2.0, 0.5))


def camelot_after(key, st):
    """keys.camelot_after (B6): the Camelot key moved by `st` semitones, or None."""
    return keys.camelot_after(key, int(st or 0))


def key_fits(layer_key, host_key):
    """Pitched layers keyed same, adjacent or relative (research 2.3.5)."""
    return rulebook.key_relation(layer_key, host_key) in ("same", "adjacent", "relative")


def hook_key(hook, track=None):
    """A hook's Camelot key (the manifest's "key" is a name like "G major": the camelot field first)."""
    for k in ((hook or {}).get("camelot"), (hook or {}).get("key"), (track or {}).get("camelot")):
        if camelot_after(k, 0):
            return camelot_after(k, 0)
    return None


def hook_bars(hook):
    if hook.get("bars"):
        return int(hook["bars"])
    bpm = _f(hook.get("bpm"))
    span = _f(hook.get("end")) - _f(hook.get("start"))
    return max(1, int(round(span * bpm / 240.0))) if bpm and span > 0 else 8


def shift_for(layer_key, host_key, max_st):
    """keys.shift_for (B6), with the layer's key first: the smallest shift of the layer to sit
    same, relative or adjacent with the host, or None."""
    return keys.shift_for(host_key, layer_key, max_st)


def grid_ok(track, t0=None, t1=None):
    """grid_confidence (or the older downbeat_confidence) high enough, and no grid_off_spans in [t0, t1]."""
    conf = track.get("grid_confidence", track.get("downbeat_confidence"))
    if conf is not None and _f(conf, 1.0) < GRID_MIN:
        return False
    if t0 is not None:
        for span in track.get("grid_off_spans") or []:
            try:
                a, b = float(span[0]), float(span[1])
            except (TypeError, ValueError, IndexError):
                continue
            if a < t1 and b > t0:
                return False
    return True


def _calm_event(event):
    phases = (event or {}).get("phases") or []
    return bool(phases) and max(_f(p.get("energy"), 0.5) for p in phases) < rulebook.CALM_ENERGY


def _peak_event(event):
    phases = (event or {}).get("phases") or []
    return bool(phases) and max(_f(p.get("energy"), 0.5) for p in phases) >= rulebook.PEAK_ENERGY


def sub_style(track, phase=None, event=None):
    """The layering style of a track: rulebook's, with hardcore, deep house and tech house split off."""
    playlist = track.get("playlist")
    words = _words(playlist)
    style = rulebook.track_style(playlist, _bpm(track))
    if (phase or {}).get("hard") and style in ("techno", "house"):
        style = "hard_techno"
    if style == "hard_techno" and (any(f" {w} " in words for w in HARDCORE_WORDS) or _bpm(track) >= HARDCORE_BPM):
        return "hardcore"
    if style == "house":
        if any(f" {w} " in words for w in DEEP_WORDS) or _calm_event(event):
            return "deep_house"
        if any(f" {w} " in words for w in tricks.EDM_WORDS):
            return "tech_house"
    return style


def set_style(ctx):
    """The style most of the set's records play in (sub_style per record)."""
    n = min(len(ctx.tracks), len(ctx.sequence))
    counts = {}
    for i in range(n):
        st = sub_style(ctx.sequence[i], ctx.phase(i), ctx.event)
        counts[st] = counts.get(st, 0) + 1
    return max(counts, key=counts.get) if counts else None


def rate_style(ctx, i, style=None):
    """The style whose rates, time profile and ceilings a record's layers follow: its own, except a
    hard techno record inside a techno set, which stays in the set's techno profile (one DJ, one habit;
    E: setstats measures the habit per set, not per record)."""
    style = style or sub_style(ctx.sequence[i], ctx.phase(i), ctx.event)
    if style == "hard_techno" and set_style(ctx) == "techno":
        return "techno"
    return style


def _phase_key(phase):
    return str((phase or {}).get("name") or "").split(" ")[0].lower()


def phase_scale(phase, accent=False):
    """How much of a style's hourly rate a phase gets; 0 in a calm phase (contract 4.3)."""
    energy = _f((phase or {}).get("energy"), 0.5)
    if energy < rulebook.CALM_ENERGY:
        return 0.0
    key = _phase_key(phase)
    if accent:
        return ACCENT_SCALE.get(key, 0.8)
    if key in PHASE_SCALE:
        return PHASE_SCALE[key]
    return 1.0 if energy >= rulebook.PEAK_ENERGY else 0.8 if energy >= 0.55 else 0.6


def layer_power(layer):
    """The layer's share of a full track's power: the level model behind the +1 dB rule."""
    eq, gain = layer.get("eq") or {}, _f(layer.get("gain_db"), 0.0)
    lo = 0.0 if _f(layer.get("hp"), 0.0) >= LOW_HP_CUT else 10 ** (_f(eq.get("low"), 0.0) / 10)
    p = (BAND_SHARE[0] * lo + BAND_SHARE[1] * 10 ** (_f(eq.get("mid"), 0.0) / 10)
         + BAND_SHARE[2] * 10 ** (_f(eq.get("high"), 0.0) / 10))
    if layer.get("role") in VOCAL_ROLES:
        p *= VOCAL_POWER
    return 10 ** (gain / 10) * p


def master_rise_db(layers_now):
    """dB the master rises over the host alone with these layers heard."""
    return 10 * math.log10(1.0 + sum(layer_power(x) for x in layers_now if not x.get("host_beatless")))


def owns_low(layer):
    if _f(layer.get("hp"), 0.0) >= LOW_HP_CUT:
        return False
    return _f(layer.get("gain_db"), 0.0) + _f((layer.get("eq") or {}).get("low"), 0.0) > LOW_OWNER_DB


def full_range(layer):
    return _f(layer.get("hp"), 0.0) < 150 and _f((layer.get("eq") or {}).get("low"), 0.0) > -20


def level_range(role, decks):
    """(lo, hi) dB for a layer of `role` with `decks` decks heard (research 6.3, 2.2)."""
    if role in LEVEL_WIDE:
        lo, hi = LEVEL_WIDE[role]
        return (min(lo, LEVEL_4[0]), min(hi, LEVEL_4[1])) if decks >= 4 else (lo, hi)
    return LEVEL_4 if decks >= 4 else LEVEL_3


def _auto(role, bars, step_in=False):
    """Fader/EQ points, beats from the layer's start (params of C.PARAMS: fader, low, mid, high).
    Entry low-off highs-first; exit by extraction: highs, then mids, then the fader (Mills)."""
    beats = 4 * bars
    eq = EQ[role]
    ent = 1 if step_in or bars <= 4 else min(16, max(4, beats // 4))
    ext = 1 if bars <= 4 else min(16, max(4, beats // 4))
    mid_in = ent + max(1, ent // 2)
    x0 = beats - ext
    pts = [[0, "fader", 0.0, "step"], [0, "mid", KILL, "step"], [0, "high", eq["high"], "step"],
           [ent, "fader", 1.0, "lin"], [ent, "mid", KILL, "hold"], [mid_in, "mid", eq["mid"], "lin"],
           [x0, "high", eq["high"], "hold"], [x0, "mid", eq["mid"], "hold"], [x0, "fader", 1.0, "hold"]]
    if ext <= 1:
        pts += [[beats - 0.5, "high", KILL, "lin"], [beats - 0.25, "mid", KILL, "lin"], [beats, "fader", 0.0, "lin"]]
    else:
        pts += [[x0 + ext / 2, "high", KILL, "lin"], [x0 + 3 * ext / 4, "mid", KILL, "lin"],
                [x0 + 3 * ext / 4, "fader", 1.0, "hold"], [beats, "fader", 0.0, "lin"]]
    pts.sort(key=lambda p: p[0])
    return [[round(float(p[0]), 3), p[1], round(float(p[2]), 2), p[3]] for p in pts]


def _layer(role, src_track, src_from, bars, loop_bars, why, gain=None, eq=None, hp=None, key_shift=0, hook=None,
           step_in=False):
    """A LAYER dict (contract 3) without its id and its times."""
    src = {"track_id": (hook or src_track or {}).get("track_id"), "from": round(float(src_from), 3),
           "file": (hook or {}).get("file"), "bpm": round(_f((hook or {}).get("bpm")) or _bpm(src_track or {}), 2),
           "bars": int(hook_bars(hook) if hook else (loop_bars or bars))}
    if hook:
        src["camelot"] = hook_key(hook, src_track)
    for k in ("title", "artist"):
        if (src_track or {}).get(k):
            src[k] = src_track[k]
    return {"deck": DECK_OF[role], "kind": "hook" if hook else "loop" if loop_bars else "track", "role": role,
            "source": src, "loop": {"bars": int(loop_bars)} if loop_bars else None,
            "gain_db": round(GAIN[role] if gain is None else gain, 1),
            "eq": dict(EQ[role] if eq is None else eq), "hp": int(HP[role] if hp is None else hp),
            "auto": _auto(role, bars, step_in), "key_shift": int(key_shift), "bars": int(bars), "why": why}


# ── the set walk ─────────────────────────────────────────────────────────
class _Walk:
    """What plan_layers knows while it walks the set."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.rng = ctx.rng("layers")
        self.n = min(len(ctx.tracks), len(ctx.sequence))
        last = ctx.tracks[self.n - 1] if self.n else {}
        first = _f(ctx.tracks[0].get("set_time")) if self.n else 0.0
        self.start = first
        self.total = max(1.0, _f(last.get("set_time")) + _f(last.get("mix_out")) - _f(last.get("play_from")) - first)
        self.credit = {"accent": 0.0, "moment": 0.0, "four": 0.0}
        self.target = {}
        self.last_moment_track = -99
        self.last_accent = -1e9
        self.last_acapella = -1e9
        self.last_showpiece = -1e9
        self.last_showpiece_track = -99
        self.ids = 0
        self.counts = {}
        # the front starts with the first record outside a calm phase (contract 4.3: nothing in calm phases)
        self.front_from = next((_f(ctx.tracks[i].get("set_time")) for i in range(self.n)
                                if _f(ctx.phase(i).get("energy"), 0.5) >= rulebook.CALM_ENERGY), first)
        self.accent_not_before = -1e9
        self.roles = []           # every placed layer's role, in time: no role three times in a row

    def rate(self, style, family):
        """This set's own rate for a family: drawn once inside the style's range."""
        key = (style, family)
        if key not in self.target:
            lo, hi, _ = RATES.get(style, {}).get(family, (0, 0, ""))
            self.target[key] = lo + (hi - lo) * self.rng.uniform(0.4, 0.8)
        return self.target[key]

    def profile_rate(self, style, phase, set_t, seconds=0.0):
        """All layer events an hour here, by the style's measured profile (PROFILE). Accents draw on it and
        every moment placed takes one from it too, so the accents fill what the moments leave. The front
        runs FRONT_SECONDS from the first non-calm record."""
        front, after, peak_rate = PROFILE[style]
        if "factor" not in self.__dict__:
            self.factor = self.rng.uniform(*PROFILE_SPREAD)
        energy = _f((phase or {}).get("energy"), 0.5)
        rest = peak_rate if energy >= rulebook.PEAK_ENERGY else after
        # a record that runs past the front's end gets the front's rate only for its part inside it
        inside = min(max(0.0, self.front_from + FRONT_SECONDS - set_t), max(seconds, 1e-6)) / max(seconds, 1e-6)
        return (front * inside + rest * (1.0 - inside)) * self.factor

    def clean(self, style, phase, set_t):
        """The profile's cleaner stretch: after the front, at the peak (setstats 4: 9/h at the peak)."""
        return style in PROFILE and set_t - self.front_from >= FRONT_SECONDS and \
            _f((phase or {}).get("energy"), 0.5) >= rulebook.PEAK_ENERGY

    def seq(self, i):
        return self.ctx.sequence[i]

    def entry(self, i):
        return self.ctx.tracks[i]

    def phase(self, i):
        return self.ctx.phase(i)

    def style(self, i):
        return sub_style(self.seq(i), self.phase(i), self.ctx.event)

    def pos(self, t):
        return (t - self.start) / self.total

    def ledger_free(self, t0, t1, deck):
        return not self.ctx.ledger.overlapping(t0 - DECK_GAP_S, t1 + DECK_GAP_S, deck)

    def others(self, t0, t1):
        return [s.ref for s in self.ctx.ledger.overlapping(t0, t1) if s.kind == "layer" and s.ref]

    def add(self, layer, t0, t1, i, where, family, showpiece=False):
        self.ids += 1
        layer = {"id": f"L{self.ids}", **layer, "family": family}
        if where == "track":
            self.entry(i).setdefault("layers", []).append(layer)
        else:
            self.entry(i)["transition"].setdefault("layers", []).append(layer)
        self.ctx.ledger.add(t0, t1, layer["deck"], "layer", "layer", big=showpiece, track=i, ref=layer)
        if layer["role"] in VOCAL_ROLES:   # the vocal band is taken: no vocal trick on the host deck meanwhile
            self.ctx.ledger.add(t0, t1, f"t{i}", "layer_vocal", "layer", track=i, ref=layer)
        for k in ("layers", family, layer["role"]):
            self.counts[k] = self.counts.get(k, 0) + 1
        self.roles.append(layer["role"])
        self.entry(i).setdefault("reasons", []).append(f"deck {layer['deck']}: {layer['why']}")
        return layer


def _anchor(track):
    s = critic.sections(track)
    return s["rises"][0] if s["rises"] else 0


def _phrase_ones(track, k_lo, k_hi, step=8):
    a = _anchor(track)
    k = k_lo + (a - k_lo) % step
    while k <= k_hi:
        yield k
        k += step


def _groove(track, k0, k1):
    e = track.get("bar_energy") or []
    return 0 <= k0 and k1 <= len(e) and all(e[k] >= critic.LOUD for k in range(k0, k1))


def _near_drop(track, k0, k1):
    """A drop (a rise) at the entry, in the bars before it that its first bars would cover, or inside."""
    return any(k0 - DROP_CLEAR_BARS < r < k1 for r in critic.sections(track)["rises"])


def _jump_inside(entry, t0, t1):
    return any(t0 - 0.01 <= _f(j.get(k), -1) <= t1 + 0.01 for j in entry.get("jumps") or [] for k in ("at", "to"))


def _sings(track, t0, t1, hooks, vocals, style):
    """True when the host may sing there (not known counts as singing in vocal styles)."""
    v = tricks.vocal_in(track, t0, t1, hooks, vocals)
    if v is None:
        return style in critic.VOCAL_STYLES or style in ("pop", "hiphop")
    return v


def _host_key(walk, i):
    """The key a listener hears from track i (keys.heard_key: its own key moved by its shift)."""
    return keys.heard_key({**walk.seq(i), **walk.entry(i), "camelot": walk.seq(i).get("camelot")
                           or walk.entry(i).get("camelot")})


def _source_loop(walk, host_i, kind, exclude=()):
    """A loop from another track of the set for deck C: (track, from, loop_bars) or None.
    'groove': its groove after a drop; 'perc': its intro bars before the drop (drums without
    the full drop: hats, percussion). No vocal: deck C never takes the vocal band."""
    host = walk.seq(host_i)
    cands = [j for j in range(max(0, host_i - 3), min(walk.n, host_i + 4)) if j != host_i and j not in exclude]
    walk.rng.shuffle(cands)
    cands.sort(key=lambda j: abs(j - host_i))
    for j in cands:
        s = walk.seq(j)
        if tempo_gap(_bpm(s), _bpm(host)) > rulebook.MAX_GAP or not grid_ok(s):
            continue
        e = s.get("bar_energy") or []
        rises = critic.sections(s)["rises"]
        loop = 2 if kind == "perc" else walk.rng.choice((1, 2))
        if kind == "groove":
            spots = [k for r in rises for k in (r + 8, r + 16) if _groove(s, k, k + max(loop, 4))]
        else:
            first = rises[0] if rises else len(e)
            spots = [k for k in range(0, max(0, first - loop) + 1, 2)
                     if all(0.3 <= e[x] < critic.LOUD for x in range(k, k + loop))]
        for k in spots:
            t0 = rulebook.bar_time(s, k)
            t1 = t0 + loop * _bar(s)
            if not grid_ok(s, t0, t1) or tricks.vocal_in(s, t0, t1, walk.ctx.hooks, walk.ctx.vocals):
                continue
            return s, t0, loop
    return None


def _spacing_ok(walk, i, style, t0, showpiece=False, peak=False):
    gap = PEAK_SPACING_TRACKS if peak and style in ("techno", "hard_techno", "hardcore", "dnb") else \
        SPACING_TRACKS.get(style, 2)
    if i - walk.last_moment_track < gap:
        return False
    if showpiece:
        calm = style in ("house", "deep_house", "trance") or not peak
        if t0 - walk.last_showpiece < (SHOWPIECE_GAP_CALM_S if calm else SHOWPIECE_GAP_S):
            return False
        if i - walk.last_showpiece_track < 2 or walk.pos(t0) < first_use(walk.ctx.event, True):
            return False
    return True


# ── in-track layers (host = track i's deck; at/until in its file seconds) ──
def _track_slot(walk, i, bars, vocal=False, style=None, entry="groove", not_before=None, step=8):
    """A phrase one in track i's groove where a layer of `bars` fits: (k, t0, t1) file seconds, or None.
    entry "outgoing" takes the latest phrase before the mix, "incoming" the first after it, else any."""
    s, e = walk.seq(i), walk.entry(i)
    play_from, mix_out = _f(e.get("play_from")), _f(e.get("mix_out"))
    k_lo = rulebook.bar_index(s, play_from) + _edge_bars(walk, i)
    k_hi = rulebook.bar_index(s, mix_out) - tricks.TAIL_BARS - bars
    opts = list(_phrase_ones(s, k_lo, k_hi, step))
    walk.rng.shuffle(opts)
    if entry == "outgoing":
        opts.sort(reverse=True)
        opts = opts[:2]
    elif entry == "incoming":
        opts.sort()
        opts = opts[:2]
    for k in opts:
        if not _groove(s, k, k + bars) or _near_drop(s, k, k + (bars if vocal else min(bars, DROP_CLEAR_BARS + 1))):
            continue
        t0, t1 = rulebook.bar_time(s, k), rulebook.bar_time(s, k + bars)
        if t0 < play_from or t1 > mix_out or not grid_ok(s, t0, t1) or _jump_inside(e, t0, t1):
            continue
        if not _in_host_life(s, e, t0, t1):
            continue
        if not_before is not None and walk.ctx.set_time(i, t0) < not_before:
            continue
        if vocal and _sings(s, t0, t1, walk.ctx.hooks, walk.ctx.vocals, style):
            continue
        if not walk.ledger_free(walk.ctx.set_time(i, t0), walk.ctx.set_time(i, t1), "D" if vocal else "C"):
            continue
        return k, t0, t1
    return None


def _in_host_life(s, e, t0, t1):
    """The critic's LAYER_HOST test (average bar length): after the edge bars, before the tail bars."""
    return t0 >= _f(e.get("play_from")) + tricks.EDGE_BARS * _bar(s) - 0.05 and \
        t1 <= _f(e.get("mix_out")) - tricks.TAIL_BARS * _bar(s) + 0.05


def _edge_bars(walk, i):
    """Bars after track i comes in before an in-track layer: the edge bars, or the whole transition from
    the record before when that runs longer (setstats 2: 22 of 23 extra patterns outside transitions)."""
    prev = (walk.entry(i - 1).get("transition") or {}) if i > 0 else {}
    return max(tricks.EDGE_BARS, int(math.ceil(_f(prev.get("bars")))))


def _breakdown_slot(walk, i, bars, not_before=None):
    """The last `bars` before one of track i's drops, over its breakdown (most bars under LOUD): (k, t0, t1)."""
    s, e = walk.seq(i), walk.entry(i)
    play_from, mix_out = _f(e.get("play_from")), _f(e.get("mix_out"))
    k_lo = rulebook.bar_index(s, play_from) + _edge_bars(walk, i)
    k_hi = rulebook.bar_index(s, mix_out) - tricks.TAIL_BARS
    en = s.get("bar_energy") or []
    rises = [r for r in critic.sections(s)["rises"] if k_lo + bars <= r <= k_hi and r <= len(en)]
    walk.rng.shuffle(rises)
    for r in rises:
        k0 = r - bars
        if sum(1 for k in range(k0, r) if en[k] < critic.LOUD) * 2 < bars or _near_drop(s, k0, r):
            continue
        t0, t1 = rulebook.bar_time(s, k0), rulebook.bar_time(s, r)
        if t0 < play_from or t1 > mix_out or not grid_ok(s, t0, t1) or _jump_inside(e, t0, t1):
            continue
        if not _in_host_life(s, e, t0, t1):
            continue
        if not_before is not None and walk.ctx.set_time(i, t0) < not_before:
            continue
        if not walk.ledger_free(walk.ctx.set_time(i, t0), walk.ctx.set_time(i, t1), "C"):
            continue
        return k0, t0, t1
    return None


def _length_ok(s, layer, t0, t1):
    """The critic's LAYER_LENGTH test on set seconds and the average bar (a real grid's bars vary)."""
    lo, hi = LENGTH.get(layer.get("role"), (1, 32))
    bars = (t1 - t0) / _bar(s)
    return lo - 0.25 <= bars <= hi + 0.25


def _clean_ok(walk, t0, t1):
    """The cleaner peak (setstats 4): a layer sounds alone, and no other layer starts within PEAK_GAP_S."""
    return not any(s_.kind == "layer" and (s_.t0 < t1 and s_.t1 > t0 or abs(s_.t0 - t0) < PEAK_GAP_S)
                   for s_ in walk.ctx.ledger.spans)


def _role_run_ok(walk, role, t0):
    """No role three times in a row among the set's layers in time order (taste.VARIETY_RUN)."""
    seq = sorted([(s_.t0, (s_.ref or {}).get("role")) for s_ in walk.ctx.ledger.spans if s_.kind == "layer"]
                 + [(t0, role)])
    k = next(n for n, x in enumerate(seq) if x == (t0, role))
    roles = [r for _, r in seq[max(0, k - 2):k + 3]]
    return not any(roles[j] == roles[j + 1] == roles[j + 2] == role for j in range(len(roles) - 2))


def _want_perc(walk):
    """A percussion accent instead of the low pattern: PERC_ACCENT of the time, and always after two low
    patterns in a row, never after two percussion ones (a performing DJ varies the move, taste.VARIETY_RUN)."""
    last = walk.roles[-2:]
    if last == ["tool", "tool"]:
        return True
    if last == ["perc", "perc"]:
        return False
    return walk.rng.random() < PERC_ACCENT


def _accent(walk, i, style, entry="groove", clean=False):
    """DJ Rush: a second kick or low pattern from another record for a few bars; in techno sometimes a
    short percussion loop instead, or percussion through the bars before a drop, out on the drop."""
    name_of = lambda s: s.get("title") or "a set record"
    if entry == "breakdown":
        bars = walk.rng.choice(BREAKDOWN_BARS)
        slot = _breakdown_slot(walk, i, bars, walk.accent_not_before)
        src = _source_loop(walk, i, "perc") if slot else None
        if not src:
            return None
        s, frm, loop = src
        layer = _layer("perc", s, frm, bars, loop, f"a {loop}-bar percussion loop of {name_of(s)} keeps the "
                       f"pulse through the last {bars} bars of the breakdown, out on the drop")
    elif style == "techno" and _want_perc(walk):
        bars = walk.rng.choice(PERC_ACCENT_BARS)
        slot = _track_slot(walk, i, bars, entry=entry, not_before=walk.accent_not_before, step=ACCENT_STEP)
        src = _source_loop(walk, i, "perc") if slot else None
        if not src:
            return None
        s, frm, loop = src
        layer = _layer("perc", s, frm, bars, loop, f"a {loop}-bar percussion loop of {name_of(s)} rides {bars} bars "
                       f"of the groove ({entry})")
    else:
        bars = walk.rng.choice([b for b in (TOOL_BARS if style == "techno" else HARD_TOOL_BARS)
                                if not clean or b <= PEAK_ACCENT_BARS])
        slot = _track_slot(walk, i, bars, entry=entry, not_before=walk.accent_not_before, step=ACCENT_STEP)
        src = _source_loop(walk, i, "groove") if slot else None
        if not src:
            return None
        s, frm, loop = src
        if style == "techno":     # the second low pattern rides 13 dB under the host's kick: the host owns the low
            layer = _layer("tool", s, frm, bars, loop, f"a {loop}-bar low pattern of {name_of(s)} rides {bars} bars on "
                           f"the groove ({entry}, DJ Rush)", gain=TINT["gain"],
                           eq={"low": TINT["low"], "mid": -3.0, "high": 0.0}, hp=TINT["hp"], step_in=True)
        else:                     # hard techno: one distorted kick only (research 6.5): low off
            layer = _layer("tool", s, frm, bars, loop, f"a {loop}-bar percussive tool from {name_of(s)} for {bars} "
                           f"bars, low off ({entry})", step_in=True)
    _, t0, t1 = slot
    layer.update(at=round(t0, 3), until=round(t1, 3), entry=entry)
    return layer, walk.ctx.set_time(i, t0), walk.ctx.set_time(i, t1)


def _perc(walk, i, style):
    """A percussion loop from another record's intro under the groove (research 2.2)."""
    bars = walk.rng.choice(PERC_BARS)
    slot = _track_slot(walk, i, bars)
    src = _source_loop(walk, i, "perc") if slot else None
    if not src:
        return None
    s, frm, loop = src
    _, t0, t1 = slot
    layer = _layer("perc", s, frm, bars, loop, f"a {loop}-bar percussion loop from the intro of "
                   f"{s.get('title') or 'a set record'} under {bars} bars of the groove")
    layer.update(at=round(t0, 3), until=round(t1, 3))
    return layer, walk.ctx.set_time(i, t0), walk.ctx.set_time(i, t1)


def acapella_max_shift(style, role="acapella"):
    """1 semitone (taste.KEY_SHIFT_MAX_SEMITONES); 2 only for an acapella over a drum-led style
    (taste.KEY_SHIFT_MAX_ACAPELLA), never on a known hook in a mashup (research 6.5 pop)."""
    return 2 if role == "acapella" and style in DRUM_STYLES else 1


def _hook_for(walk, i, prefer, style=None):
    """(candidate, role, why, source track) for a hook over track i, through keys.acapella_candidates
    (B6: tempo gap, key after the shift, bars and passes): the neighbours' hooks first (callback /
    tease: role acapella), else a hook from a record outside the set (a mashup: a known hook, so at
    most 1 semitone, research 6.5). Hooks of other set tracks stay for their own moment."""
    host = {**walk.entry(i), "track_id": walk.seq(i).get("track_id"), "bpm": _bpm(walk.seq(i))}
    hk = _host_key(walk, i)
    in_set = {walk.seq(j).get("track_id") for j in range(walk.n)}
    drums = acapella_max_shift(style, "acapella") > 1
    cands = keys.acapella_candidates(host, walk.ctx.hooks, host_key=hk, over_drums=drums)
    by_tid = {}
    for c in cands:
        by_tid.setdefault(c["track_id"], c)
    for j, why in prefer:
        if 0 <= j < walk.n and j != i and walk.seq(j).get("track_id") in by_tid:
            src = walk.seq(j)
            return by_tid[src.get("track_id")], "acapella", why.format(title=src.get("title") or "a set record"), src
    foreign = [c for c in keys.acapella_candidates(host, walk.ctx.hooks, host_key=hk, over_drums=False)
               if c["track_id"] not in in_set]
    if foreign:
        c = foreign[walk.rng.randrange(min(3, len(foreign)))]
        return c, "mashup", "a hook from outside the set over the groove (mashup)", {"track_id": c["track_id"]}
    return None


def _hook_layer(walk, cand, role, at, bar_seconds, why, passes=None, loop_bars=None, src=None):
    """keys.acapella_layer (B6: deck D, whole passes up to 16 bars, HP 140, key_shift, a 1/16 gate on
    the ones) with this step's role, why and the fields the critic reads."""
    layer = keys.acapella_layer(cand, at, bar_seconds, passes=passes)
    layer.pop("id", None)
    layer["role"] = role
    layer["source"]["camelot"] = hook_key(cand["hook"])
    for k in ("title", "artist"):
        if (src or {}).get(k):
            layer["source"][k] = src[k]
    if loop_bars:                         # a tease: one short loop of the hook (tech house <= 1 bar)
        layer["loop"] = {"bars": int(loop_bars)}
    layer["bars"] = int(round((layer["until"] - layer["at"]) / bar_seconds))
    layer["why"] = f"{why} ({layer['bars']} bars{', ' + format(layer['key_shift'], '+d') + ' st' if layer['key_shift'] else ''})"
    return layer


def _acapella(walk, i, style):
    """A vocal hook over an instrumental groove: the host does not sing there (one vocal owner)."""
    found = _hook_for(walk, i, ((i - 1, "the hook of {title} comes back over the groove"),
                                (i + 1, "the hook of {title} teased over the groove")), style)
    if not found:
        return None
    cand, role, why, src = found
    hb = max(1, int(cand["bars"]))
    passes = max(1, min(int(cand.get("passes") or 1), keys.ACAPELLA_MAX_BARS // hb))
    if passes > 1 and walk.rng.random() < 0.35:
        passes = 1                        # one pass is often enough (research 3.6: 1-2 phrases)
    bars = hb * passes
    slot = _track_slot(walk, i, bars, vocal=True, style=style)
    if not slot:
        return None
    _, t0, t1 = slot
    layer = _hook_layer(walk, cand, role, t0, _bar(walk.seq(i)), why, passes=passes, src=src)
    return layer, walk.ctx.set_time(i, t0), walk.ctx.set_time(i, layer["until"])


def _tease(walk, i, style):
    """The next record's vocal over the outgoing's last bars before the transition: tech
    house a <= 1-bar loop for 8 bars (S pioneer); hardcore the vocal intro over the outgoing's
    last phrase (research 2.5). It belongs to the transition: it ends where the mix starts."""
    if not walk.entry(i).get("transition") or i + 1 >= walk.n:
        return None
    s, e = walk.seq(i), walk.entry(i)
    mix_out = _f(e.get("mix_out"))
    bars = TEASE_BARS if style == "tech_house" else 4 if _bar(s) * 8 > 25 else 8
    k1 = rulebook.bar_index(s, mix_out)
    k0 = k1 - bars
    t0, t1 = rulebook.bar_time(s, k0), rulebook.bar_time(s, k1)
    if t0 < _f(e.get("play_from")) + 4 * _bar(s) or not grid_ok(s, t0, t1) or _jump_inside(e, t0, t1):
        return None
    if _sings(s, t0, t1, walk.ctx.hooks, walk.ctx.vocals, style) or _near_drop(s, k0, k1):
        return None
    st0, st1 = walk.ctx.set_time(i, t0), walk.ctx.set_time(i, t1)
    if not walk.ledger_free(st0, st1, "D"):
        return None
    nxt = walk.seq(i + 1)
    host = {**e, "track_id": s.get("track_id"), "bpm": _bpm(s)}
    mine = {nxt.get("track_id"): (walk.ctx.hooks or {}).get(nxt.get("track_id"), [])}
    cands = keys.acapella_candidates(host, mine, host_key=_host_key(walk, i), over_drums=False)
    if not cands:
        return None
    cand = cands[0]
    loop = 1 if style == "tech_house" else None
    if not loop and cand["bars"] < bars:
        return None
    name = nxt.get("title") or "the next record"
    why = (f"a 1-bar vocal loop of {name} teases it" if loop else f"the vocal of {name} over the last bars before the cut")
    c = dict(cand, bars=bars if loop else cand["bars"])       # the tease's length: its bars, the loop 1 bar
    layer = _hook_layer(walk, c, "acapella", t0, _bar(s), why, passes=1, loop_bars=loop, src=nxt)
    layer["source"]["bars"] = int(cand["bars"])
    g, beats = keys.ACAPELLA_GATE_BEATS, 4 * bars
    layer.update(until=round(t1, 3), bars=bars, belongs="transition",
                 auto=[[0, "fader", 0, "step"], [g, "fader", 1, "lin"], [beats - g, "fader", 1, "hold"],
                       [beats, "fader", 0, "lin"]])
    return layer, st0, st1


# ── transition layers (at_beat / until_beat from the transition's first downbeat) ──
def _tr_times(walk, i):
    """(set second of beat 0, beat seconds, beats in the transition)."""
    e, s = walk.entry(i), walk.seq(i)
    return walk.ctx.set_time(i, _f(e.get("mix_out"))), _bar(s) / 4, 4 * int(_f(e["transition"].get("bars"), 0))


def _in_after(walk, i, beat_from, beat_to):
    """The incoming's bars at transition beats [beat_from, beat_to): (track, k0, k1, t0, t1)."""
    inc, ein = walk.seq(i + 1), walk.entry(i + 1)
    b = _bar(inc) / 4
    t0, t1 = _f(ein.get("play_from")) + beat_from * b, _f(ein.get("play_from")) + beat_to * b
    return inc, rulebook.bar_index(inc, t0), rulebook.bar_index(inc, t1), t0, t1


def _inside_incoming(walk, i, until_beat):
    """A layer rehosted onto the incoming ends inside its life (before its own tail bars)."""
    inc, ein = walk.seq(i + 1), walk.entry(i + 1)
    t1 = _in_after(walk, i, 0, until_beat)[4]
    return t1 <= _f(ein.get("mix_out")) - tricks.TAIL_BARS * _bar(inc)


def _incoming_clear(walk, i, beat_from, beat_to, drops=True):
    """research 2.3.7: no third layer through the incoming's breakdown; its grid trusted; no drop under it."""
    inc, k0, k1, t0, t1 = _in_after(walk, i, beat_from, beat_to)
    e = inc.get("bar_energy") or []
    if any(e[k] < critic.QUIET for k in range(max(0, k0), min(len(e), k1))):
        return False
    if drops and _near_drop(inc, k0, k1):
        return False
    return grid_ok(inc, t0, t1)


GRADUAL = ("blend", "bass_swap", "loop_blend", "filter", "loop_bass", "chop")


def _carpet(walk, i, style):
    """Liebing: the outgoing's last bars looped under the new track, its low off, extracted by EQ."""
    tr = walk.entry(i)["transition"]
    if tr.get("technique") not in GRADUAL:
        return None
    t_start, beat, n = _tr_times(walk, i)
    if n < 32:
        return None
    out, e = walk.seq(i), walk.entry(i)
    loop = walk.rng.choice((2, 4))
    hold = walk.rng.choice(CARPET_HOLD_BARS)
    frm = _f(e.get("mix_out")) + (n - 4 * loop) * beat
    k = rulebook.bar_index(out, frm)
    if not _groove(out, k, k + loop) or not grid_ok(out, frm, frm + loop * _bar(out)):
        return None
    if tricks.vocal_in(out, frm, frm + loop * _bar(out), walk.ctx.hooks, walk.ctx.vocals):
        return None
    if not key_fits(_host_key(walk, i), _host_key(walk, i + 1)):
        return None                          # the outgoing's harmony under the new track: keys must fit
    at_beat, until_beat = n, n + 4 * hold
    if not _inside_incoming(walk, i, until_beat) or not _incoming_clear(walk, i, at_beat, until_beat):
        return None
    st0, st1 = t_start + at_beat * beat, t_start + until_beat * beat
    if not walk.ledger_free(st0, st1, "C"):
        return None
    layer = _layer("carpet", out, frm, hold, loop, f"the last {loop} bars of {out.get('title') or 'the outgoing'} "
                   f"looped under the new record for {hold} bars, low off (carpet)",
                   key_shift=int(_f(e.get("key_shift"), 0)))
    layer.update(at_beat=at_beat, until_beat=until_beat)
    return layer, st0, st1


def _toolbed(walk, i, style):
    """DVS1's hopscotch: a percussive tool from a third record held across the whole swap."""
    tr = walk.entry(i)["transition"]
    if tr.get("technique") not in GRADUAL:
        return None
    t_start, beat, n = _tr_times(walk, i)
    if n < 32:
        return None
    bars = max(TOOLBED_MIN_BARS, min(32, n // 4 + 8))
    at_beat, until_beat = 0, 4 * bars
    if not _inside_incoming(walk, i, until_beat) or not _incoming_clear(walk, i, n, until_beat, drops=False):
        return None
    st0, st1 = t_start, t_start + until_beat * beat
    mo = _f(walk.entry(i).get("mix_out"))
    if not walk.ledger_free(st0, st1, "C") or not grid_ok(walk.seq(i), mo, mo + n * beat):
        return None
    src = _source_loop(walk, i, "groove", exclude=(i + 1,))
    if not src:
        return None
    s, frm, loop = src
    layer = _layer("tool", s, frm, bars, loop, f"a {loop}-bar tool from {s.get('title') or 'a third record'} holds "
                   f"the groove across the swap ({bars} bars, low off)", gain=-6.0)
    layer.update(at_beat=at_beat, until_beat=until_beat)
    return layer, st0, st1


def _double_drop(walk, i, style):
    """The 3-deck build into a double drop (moves.py set shape "double_drop" + drop_beat):
    a third record's build lands with both drops, then its drums, bass off, 8-16 bars."""
    tr = walk.entry(i)["transition"]
    if tr.get("shape") != "double_drop" or tr.get("drop_beat") is None:
        return None
    d = int(_f(tr.get("drop_beat")))
    t_start, beat, n = _tr_times(walk, i)
    build = min(8, d // 4)
    if build < 4:
        return None
    after = walk.rng.choice(DD_AFTER_BARS)
    at_beat, until_beat = d - 4 * build, d + 4 * after
    if until_beat > n and (not _inside_incoming(walk, i, until_beat)
                           or not _incoming_clear(walk, i, max(n, d), until_beat, drops=False)):
        return None
    st0, st1 = t_start + at_beat * beat, t_start + until_beat * beat
    if not walk.ledger_free(st0, st1, "C"):
        return None
    host = walk.seq(i)
    for j in sorted((j for j in range(max(0, i - 3), min(walk.n, i + 4)) if j not in (i, i + 1)),
                    key=lambda j: abs(j - i)):
        s = walk.seq(j)
        if tempo_gap(_bpm(s), _bpm(host)) > rulebook.MAX_GAP or not grid_ok(s):
            continue
        for r in critic.sections(s)["rises"]:
            if r - build < 0 or not _groove(s, r, r + after):
                continue
            frm = rulebook.bar_time(s, r - build)
            if not grid_ok(s, frm, rulebook.bar_time(s, r + after)):
                continue
            layer = _layer("double_drop", s, frm, build + after, None,
                           f"a third record ({s.get('title') or 'set record'}) builds {build} bars and drops with "
                           f"both, its bass off: a 3-deck double drop")
            layer.update(at_beat=at_beat, until_beat=until_beat, drop_beat=d)
            return layer, st0, st1
    return None


def _rapid(walk, i, style):
    """Hardcore: the outgoing's 1-bar kick loop held over the incoming's beatless intro,
    cut on the one where its kicks come in (research 2.1, 2.5). Its kick is then the only
    one: the layer owns the low band only while the host is beatless."""
    tr = walk.entry(i)["transition"]
    if tr.get("technique") not in ("cut", "drop_in", "echo_out"):
        return None
    t_start, beat, n = _tr_times(walk, i)
    d = tricks.drop_beat(tr)
    at_beat = int(d) if d is not None else n
    inc = walk.seq(i + 1)
    e = inc.get("bar_energy") or []
    k_in = _in_after(walk, i, at_beat, at_beat)[1]
    quiet = 0
    while k_in + quiet < len(e) and e[k_in + quiet] < critic.QUIET and quiet < max(RAPID_BARS):
        quiet += 1
    if quiet not in RAPID_BARS or k_in + quiet >= len(e) or e[k_in + quiet] < critic.LOUD:
        return None                          # the kicks must come in on a 2-, 4- or 8-bar one
    out, eo = walk.seq(i), walk.entry(i)
    frm = _f(eo.get("mix_out")) + at_beat * beat - _bar(out)     # the outgoing's last full bar before the cut
    k = rulebook.bar_index(out, frm)
    if not _groove(out, k, k + 1) or not grid_ok(out, frm, frm + _bar(out)):
        return None
    until_beat = at_beat + 4 * quiet
    if not _inside_incoming(walk, i, until_beat):
        return None
    st0, st1 = t_start + at_beat * beat, t_start + until_beat * beat
    if not walk.ledger_free(st0, st1, "C"):
        return None
    layer = _layer("rapid", out, frm, quiet, 1, f"the outgoing's kick looped 1 bar over {quiet} beatless bars of the "
                   f"new record, cut where its kicks come in", step_in=True)
    layer["auto"] = [[0, "fader", 1.0, "step"], [4 * quiet - 0.25, "fader", 1.0, "hold"],
                     [4 * quiet, "fader", 0.0, "lin"]]
    layer.update(at_beat=at_beat, until_beat=until_beat, host_beatless=True)
    return layer, st0, st1


IN_TRACK_MOMENTS = {"perc": _perc, "acapella": _acapella, "tease": _tease}
TRANSITION_MOMENTS = {"carpet": _carpet, "toolbed": _toolbed, "double_drop": _double_drop, "rapid": _rapid}


def _decks_heard(walk, t0, t1, in_transition, layer=None):
    return (1 if layer and layer.get("host_beatless") else 2 if in_transition else 1) + 1 + len(walk.others(t0, t1))


def _level_for_decks(walk, layer, t0, t1, in_transition):
    """Level the layer (and the ones heard with it) for the decks heard; None when the
    master would rise more than +1 dB even at the range's bottom."""
    decks = _decks_heard(walk, t0, t1, in_transition, layer)
    others = walk.others(t0, t1)
    for x in [layer] + others:
        if x.get("host_beatless"):
            continue
        lo, hi = level_range(x["role"], decks)
        x["gain_db"] = round(min(hi, max(lo, x["gain_db"])), 1)
    lo = level_range(layer["role"], decks)[0]
    while master_rise_db(others + [layer]) > MASTER_RISE_DB and layer["gain_db"] - 1.5 >= lo - 1e-6 \
            and not layer.get("host_beatless"):
        layer["gain_db"] = round(layer["gain_db"] - 1.5, 1)
    if master_rise_db(others + [layer]) > MASTER_RISE_DB:
        return None
    return decks


def _full_ok(walk, layer, t0, t1, style, peak, where):
    """Max full-range tracks at once (research 6.3): 3 in techno/hard techno at peak, 2 elsewhere."""
    hosts = 1 if layer.get("host_beatless") or where == "track" else 2
    full = hosts + (1 if full_range(layer) else 0) + sum(1 for x in walk.others(t0, t1) if full_range(x))
    return full <= (MAX_FULL.get(style, 2) if peak else 2)


def _ceiling(style, fam, total):
    """Layers of a family allowed in any hour (the critic's overuse limit)."""
    hi = RATES.get(style, {}).get(fam, (0, 0, ""))[1]
    return max(1, math.ceil(hi * min(1.0, total / 3600.0))) if hi else 0


def _under_ceiling(walk, style, fam, t0):
    want = "accent" if fam == "accent" else "moment"
    n = sum(1 for s in walk.ctx.ledger.overlapping(t0 - 3600.0, t0 + 1e-6) if s.kind == "layer" and s.ref
            and ("accent" if _family(s.ref) == "accent" else "moment") == want and s.t0 > t0 - 3600.0)
    return n + 1 <= _ceiling(style, fam, walk.total)


def _vocals_in_hour(ledger, t0):
    return sum(1 for s in ledger.overlapping(t0 - 3600.0, t0 + 1e-6)
               if s.kind == "layer" and s.ref and s.ref.get("role") in VOCAL_ROLES and t0 - 3600.0 < s.t0 <= t0)


def _vocal_busy(walk, t0, t1):
    return any(s.kind in ("acapella", "vocal_chop", "word_cut", "layer_vocal") or (s.deck == "D" and s.kind == "layer")
               for s in walk.ctx.ledger.overlapping(t0, t1))


def plan_layers(ctx):
    """Walk the set in time. Per track: maybe a tool accent (DJ Rush), then maybe one
    3-deck moment, inside the track or on its transition. Nothing in calm phases (contract
    4.3), nothing before FIRST_USE of the set (DJ Rush's techno accents excepted: M)."""
    walk = _Walk(ctx)
    if walk.n < 2:
        return {}
    for i in range(walk.n):
        e, s = walk.entry(i), walk.seq(i)
        phase = walk.phase(i)
        style = walk.style(i)
        rstyle = rate_style(walk.ctx, i, style)      # whose rates, profile and ceilings apply
        hours = max(0.0, _f(e.get("mix_out")) - _f(e.get("play_from"))) / 3600.0
        if style in NO_LAYER_STYLES or style not in RATES:
            continue
        if not s.get("bar_energy") or not grid_ok(s):
            if rstyle in PROFILE and phase_scale(phase, accent=True):   # a record without a trusted grid: the DJ
                walk.credit["accent"] = min(CREDIT_CAP, walk.credit["accent"]      # layers on the next one instead
                                            + walk.profile_rate(rstyle, phase, _f(e.get("set_time")), hours * 3600.0) * hours)
            continue
        # HOOK(B2, front density): a hot start begins with taste.HOT_PRELOAD_MIN of credit
        pre = taste.HOT_PRELOAD_MIN / 60.0 if not walk.counts.get("_pre") and taste.starts_hot(walk.ctx.event) else 0.0
        walk.counts["_pre"] = 1
        energy = _f(phase.get("energy"), 0.5)
        peak = energy >= rulebook.PEAK_ENERGY
        # ── accents: DJ Rush's short tool layers ──
        acc_scale = phase_scale(phase, accent=True)
        rate = walk.rate(rstyle, "accent")
        if rstyle in PROFILE and acc_scale:
            rate = walk.profile_rate(rstyle, phase, _f(e.get("set_time")), hours * 3600.0)
            acc_scale = 1.0
        if rate and acc_scale:
            if rstyle not in PROFILE:
                # HOOK(B2): DJ Rush layers twice as much in the first 15 minutes (M setstats 4: 24/h, then 12/h)
                front = FRONT_ACCENT if style == "techno" and _f(e.get("set_time")) - walk.start < FRONT_SECONDS else 1.0
            else:
                front = 1.0       # the profile carries the front
            cap = CREDIT_CAP + ACCENTS_PER_TRACK - 1
            if rstyle in PROFILE and _f(e.get("set_time")) - walk.front_from >= FRONT_SECONDS:
                cap = CREDIT_CAP      # the front's unspent layers are not carried into the cleaner stretch
            walk.credit["accent"] = min(cap, walk.credit["accent"] + rate * acc_scale * (hours * front + pre))
            early = rstyle != "techno" and walk.pos(_f(e.get("set_time"))) < first_use(walk.ctx.event)   # only DJ Rush's are early (M)
            clean = walk.clean(rstyle, phase, _f(e.get("set_time")))
            placed, tries = 0, 0
            while walk.credit["accent"] >= 1.0 and not early and placed < ACCENTS_PER_TRACK and tries < 6:
                tries += 1
                walk.accent_not_before = walk.last_accent + ACCENT_GAP_S
                entry = tricks._pick(walk.rng, list(ENTRIES)) if rstyle == "techno" else "groove"
                got = _accent(walk, i, style, entry, clean)
                if got and got[1] - walk.last_accent >= ACCENT_GAP_S and _under_ceiling(walk, rstyle, "accent", got[1]) \
                        and _length_ok(s, got[0], got[1], got[2]) and _role_run_ok(walk, got[0]["role"], got[1]) \
                        and (not clean or _clean_ok(walk, got[1], got[2])) \
                        and _level_for_decks(walk, got[0], got[1], got[2], False) is not None:
                    walk.add(got[0], got[1], got[2], i, "track", "accent")
                    walk.credit["accent"] -= 1.0
                    walk.last_accent = got[1]
                    placed += 1
        # ── 3-deck (and 4-deck) moments ──
        scale = phase_scale(phase)
        mrate = walk.rate(rstyle, "moment")
        if not mrate or not scale:
            continue
        walk.credit["moment"] = min(CREDIT_CAP, walk.credit["moment"] + mrate * scale * (hours + pre))
        walk.credit["four"] = min(CREDIT_CAP, walk.credit["four"] + walk.rate(rstyle, "four") * scale * hours)
        planned_dd = (e.get("transition") or {}).get("shape") == "double_drop"
        # a double drop moves.py planned is an opening a DJ takes at half the credit: it fits the music there
        if walk.credit["moment"] < (DD_CREDIT if planned_dd else 1.0) or walk.pos(_f(e.get("set_time"))) < first_use(walk.ctx.event):
            continue
        choices, order = [(name, w) for name, w in MOMENTS.get(style, ()) if w > 0], []
        while choices:
            pick = tricks._pick(walk.rng, choices)
            order.append(pick)
            choices = [(n_, w) for n_, w in choices if n_ != pick]
        if "double_drop" in order and planned_dd:
            order.remove("double_drop")       # moves.py planned a double drop here: the third deck builds into it
            order.insert(0, "double_drop")
        for name in order:
            where = "track" if name in IN_TRACK_MOMENTS else "transition"
            if where == "transition":
                if not e.get("transition") or i + 1 >= walk.n:
                    continue
                if walk.style(i + 1) in NO_LAYER_STYLES + ("deep_house",):
                    continue
            got = (IN_TRACK_MOMENTS.get(name) or TRANSITION_MOMENTS[name])(walk, i, style)
            if not got:
                continue
            layer, t0, t1 = got
            if not _role_run_ok(walk, layer["role"], t0):
                continue                  # a third layer of one role in a row reads as a loop (taste.VARIETY_RUN)
            if walk.clean(rstyle, phase, _f(e.get("set_time"))) and (layer["role"] in VOCAL_ROLES
                                                                     or not _clean_ok(walk, t0, t1)):
                continue                  # the peak stays clean: one layer at a time, no outside vocal (critic 12-22)
            if where == "track" and not _length_ok(s, layer, t0, t1):
                continue
            showpiece = layer["role"] in SHOWPIECE_ROLES
            if not _spacing_ok(walk, i, style, t0, showpiece, peak) or not _under_ceiling(walk, rstyle, "moment", t0):
                continue
            if layer["role"] in VOCAL_ROLES and (t0 - walk.last_acapella < ACAPELLA_GAP_S or _vocal_busy(walk, t0, t1)
                                                 or _vocals_in_hour(walk.ctx.ledger, t0) >= VOCAL_PER_HOUR.get(rstyle, 0)):
                continue
            heard_with_mix = where == "transition" or layer.get("belongs") == "transition"
            if _decks_heard(walk, t0, t1, heard_with_mix, layer) >= 4:
                if walk.credit["four"] < 1.0 or walk.pos(t0) < first_use(walk.ctx.event, True) or _phase_key(phase) == "warm-up" \
                        or not _spacing_ok(walk, i, style, t0, True, peak):
                    continue
            if not _full_ok(walk, layer, t0, t1, style, peak, where):
                continue
            decks = _level_for_decks(walk, layer, t0, t1, heard_with_mix)
            if decks is None:
                continue
            family = "four" if decks >= 4 else "moment"
            if family == "four":
                walk.credit["four"] -= 1.0
                showpiece = True
            walk.add(layer, t0, t1, i, where, family, showpiece)
            walk.credit["moment"] = max(0.0, walk.credit["moment"] - 1.0)
            if rstyle in PROFILE:          # the profile counts every layer: a moment leaves one accent fewer
                walk.credit["accent"] = max(-1.0, walk.credit["accent"] - 1.0)
            walk.last_moment_track = i
            if layer["role"] in VOCAL_ROLES:
                walk.last_acapella = t0
            if showpiece:
                walk.last_showpiece, walk.last_showpiece_track = t0, i
            break
    return {k: v for k, v in walk.counts.items() if not k.startswith("_")}


# ── the critic (contract 4.4, layers) ────────────────────────────────────
def _all_layers(ctx):
    """[(set t0, set t1, layer, host index, 'track'|'transition', its list)] for every placed layer, in time."""
    out = []
    n = min(len(ctx.tracks), len(ctx.sequence))
    for i in range(n):
        e, s = ctx.tracks[i], ctx.sequence[i]
        for layer in list(e.get("layers") or []):
            if layer.get("at") is not None:
                out.append((ctx.set_time(i, layer["at"]), ctx.set_time(i, layer["until"]), layer, i, "track",
                            e["layers"]))
        tr = e.get("transition") or {}
        if tr.get("layers"):
            t_start, beat = ctx.set_time(i, _f(e.get("mix_out"))), _bar(s) / 4
            for layer in list(tr["layers"]):
                out.append((t_start + _f(layer.get("at_beat")) * beat, t_start + _f(layer.get("until_beat")) * beat,
                            layer, i, "transition", tr["layers"]))
    return sorted(out, key=lambda x: x[0])


def _drops_near(ctx, i):
    """Set seconds of the drops around track i: its rises, its transition's drop, the incoming's rises."""
    n = min(len(ctx.tracks), len(ctx.sequence))
    s, e = ctx.sequence[i], ctx.tracks[i]
    tr = e.get("transition") or {}
    heard_until = _f(e.get("mix_out")) + 4 * _f(tr.get("bars")) * _bar(s) / 4      # the outgoing is gone after its mix
    drops = [ctx.set_time(i, rulebook.bar_time(s, r)) for r in critic.sections(s)["rises"]
             if _f(e.get("play_from")) <= rulebook.bar_time(s, r) <= heard_until]
    if tr:
        d = tr.get("drop_beat", tricks.drop_beat(tr))
        if d is not None:
            drops.append(ctx.set_time(i, _f(e.get("mix_out"))) + float(d) * _bar(s) / 4)
    if i + 1 < n:
        si, ei = ctx.sequence[i + 1], ctx.tracks[i + 1]
        drops += [ctx.set_time(i + 1, rulebook.bar_time(si, r)) for r in critic.sections(si)["rises"]
                  if rulebook.bar_time(si, r) >= _f(ei.get("play_from"))]
    return drops


def _host_span(ctx, item):
    """(host track index, file t0, file t1) of what a layer sounds over."""
    _, _, layer, i, where, _ = item
    if where == "track":
        return i, layer["at"], layer["until"]
    e, s = ctx.tracks[i], ctx.sequence[i]
    n = 4 * _f(e["transition"].get("bars"))
    if (_f(layer.get("at_beat")) >= n or layer.get("host_beatless")) and i + 1 < min(len(ctx.tracks), len(ctx.sequence)):
        ei, si = ctx.tracks[i + 1], ctx.sequence[i + 1]
        b, p = _bar(si) / 4, _f(ei.get("play_from"))
        return i + 1, p + _f(layer["at_beat"]) * b, p + _f(layer["until_beat"]) * b
    beat, m = _bar(s) / 4, _f(e.get("mix_out"))
    return i, m + _f(layer["at_beat"]) * beat, m + _f(layer["until_beat"]) * beat


def _family(layer):
    return layer.get("family") or "moment"


def check(ctx):
    """The layer rules (contract 4.4): mud, vocal clash, overuse, a layer over the drop, plus
    deck roles, levels and HP, keys, tempo, booking, length, grid, calm, first use and host
    life. Each fault removes the layer (all are hard limits here). Notes: '<RULE>: cost id reason'."""
    notes = []
    items = _all_layers(ctx)
    if not items:
        return notes
    removed = set()

    def drop(item, rule, cost, reason):
        notes.append(f"{rule}: {cost:.2f} {item[2].get('id')} {reason}")
        if id(item[2]) not in removed:
            removed.add(id(item[2]))
            if item[2] in item[5]:
                item[5].remove(item[2])

    def alive():
        return [x for x in items if id(x[2]) not in removed]

    n = min(len(ctx.tracks), len(ctx.sequence))
    first = _f(ctx.tracks[0].get("set_time"))
    total = max(1.0, _f(ctx.tracks[n - 1].get("set_time")) + _f(ctx.tracks[n - 1].get("mix_out"))
                - _f(ctx.tracks[n - 1].get("play_from")) - first)
    # ── one layer at a time ──
    for item in items:
        t0, t1, layer, i, where, _ = item
        role, s, e = layer.get("role"), ctx.sequence[i], ctx.tracks[i]
        phase = ctx.phase(i)
        style = sub_style(s, phase, ctx.event)
        bars = (t1 - t0) / _bar(s)
        lo, hi = LENGTH.get(role, (1, 32))
        if bars < lo - 0.25 or bars > hi + 0.25:
            drop(item, "LAYER_LENGTH", 0.5, f"{role} {bars:.0f} bars, limits {lo}-{hi}")
        elif layer.get("deck") != DECK_OF.get(role):
            drop(item, "LAYER_DECK_ROLE", 1.0, f"{role} belongs on deck {DECK_OF.get(role)}")
        elif _f(layer.get("hp")) < HP_MIN.get(role, 0) and not (role == "tool" and layer.get("hp") == TINT["hp"]
                                                                  and style == "techno"):
            drop(item, "LAYER_HP", 0.4, f"high-pass {layer.get('hp')} Hz, at least {HP_MIN.get(role)}")
        elif style in NO_LAYER_STYLES or style not in RATES or \
                not (RATES[style]["moment"][1] or RATES[style]["accent"][1]):
            drop(item, "LAYER_STYLE", 1.0, f"{style} is never multi-deck")
        elif _f(phase.get("energy"), 0.5) < rulebook.CALM_ENERGY:      # contract 4.3: nothing in calm phases
            drop(item, "LAYER_CALM", 0.8, "a calm phase")
        elif (t0 - first) / total < first_use(ctx.event) - 1e-6 and not (_family(layer) == "accent"
                                                                         and rate_style(ctx, i, style) == "techno"):
            drop(item, "LAYER_FIRST_USE", 0.3, f"at {100 * (t0 - first) / total:.0f}% of the set")
        elif not grid_ok(s):
            drop(item, "LAYER_GRID", 0.6, "the host grid is not trusted")
        else:
            src = layer.get("source") or {}
            gap = tempo_gap(_f(src.get("bpm")), _bpm(s))
            if gap > (tricks.MAX_HOOK_GAP if layer.get("kind") == "hook" else rulebook.MAX_GAP):
                drop(item, "LAYER_TEMPO", 0.6, f"{gap:.1f}% tempo gap")
                continue
            if abs(int(layer.get("key_shift") or 0) - (int(_f(e.get("key_shift"), 0)) if role == "carpet" else 0)) > \
                    (acapella_max_shift(style, role) if role in VOCAL_ROLES else 1):
                drop(item, "LAYER_KEY_SHIFT", 0.5, f"shift {layer.get('key_shift')} st")
                continue
            if role in PITCHED_ROLES:
                host_i = _host_span(ctx, item)[0]
                hk = camelot_after(ctx.sequence[host_i].get("camelot"), int(_f(ctx.tracks[host_i].get("key_shift"), 0)))
                base = src.get("camelot") if layer.get("kind") == "hook" else s.get("camelot")
                lk = camelot_after(base, int(layer.get("key_shift") or 0))
                if lk and hk and not key_fits(lk, hk):
                    drop(item, "LAYER_KEY", 0.6, f"{lk} over {hk}")
                    continue
            if where == "track" and layer.get("belongs") != "transition":
                edge = _f(e.get("play_from")) + tricks.EDGE_BARS * _bar(s)
                tail = _f(e.get("mix_out")) - tricks.TAIL_BARS * _bar(s)
                if layer["at"] < edge - 0.05 or layer["until"] > tail + 0.05:
                    drop(item, "LAYER_HOST", 0.5, "outside its host's life (edge or tail bars)")
                    continue
            if where == "track" and layer.get("belongs") == "transition" and layer["until"] > _f(e.get("mix_out")) + 0.05:
                drop(item, "LAYER_HOST", 0.5, "runs past the mix start")
                continue
            if where == "transition" and _f(layer.get("until_beat")) > 4 * _f(e["transition"].get("bars")):
                if i + 1 >= n or t1 > ctx.set_time(i + 1, _f(ctx.tracks[i + 1].get("mix_out"))) + 0.05:
                    drop(item, "LAYER_HOST", 0.5, "runs past the incoming's life")
                    continue
            if role in ("double_drop", "rapid"):
                continue
            for d in _drops_near(ctx, i):
                enters = d - 0.05 <= t0 < d + DROP_CLEAR_BARS * _bar(s) - 0.05
                covers = role in ("acapella", "mashup", "carpet", "bed") and t0 < d + DROP_CLEAR_BARS * _bar(s) \
                    and t1 > d + 0.05
                if enters or covers:
                    drop(item, "LAYER_ON_DROP", 0.6, "over a drop's first bars")
                    break
    # ── what sounds together: booking, mud, vocal clash, full range, levels ──
    live = alive()
    for k, a in enumerate(live):
        for b in live[k + 1:]:
            if id(a[2]) in removed or id(b[2]) in removed or b[0] >= a[1] + DECK_GAP_S:
                continue
            if a[2].get("deck") == b[2].get("deck"):
                drop(b, "LAYER_BOOKING", 0.5, f"deck {b[2].get('deck')} within {DECK_GAP_S:.0f} s of {a[2].get('id')}")
            elif b[0] < a[1] and owns_low(a[2]) and owns_low(b[2]):
                drop(b, "LAYER_MUD", 1.0, f"two basslines with {a[2].get('id')}")
            elif b[0] < a[1] and a[2].get("role") in VOCAL_ROLES and b[2].get("role") in VOCAL_ROLES:
                drop(b, "LAYER_VOCAL_CLASH", 1.0, f"two vocals with {a[2].get('id')}")
    live = alive()
    for item in live:
        t0, t1, layer, i, where, _ = item
        if layer.get("host_beatless"):
            hi_ = _host_span(ctx, item)
            hs, ek = ctx.sequence[hi_[0]], ctx.sequence[hi_[0]].get("bar_energy") or []
            k0, k1 = rulebook.bar_index(hs, hi_[1]), rulebook.bar_index(hs, hi_[2])
            if any(ek[k] >= critic.QUIET for k in range(max(0, k0), min(len(ek), k1))):
                drop(item, "LAYER_MUD", 1.0, "a kick loop over the host's own kick")
                continue
        elif owns_low(layer):
            drop(item, "LAYER_MUD", 1.0, "the layer owns the low band over the host's bassline")
            continue
        if layer.get("role") in VOCAL_ROLES:
            host_i, a_, b_ = _host_span(ctx, item)
            hs = ctx.sequence[host_i]
            if _sings(hs, a_, b_, ctx.hooks, ctx.vocals, sub_style(hs, ctx.phase(host_i), ctx.event)):
                drop(item, "LAYER_VOCAL_CLASH", 1.0, "the host sings under the vocal")
                continue
            if any(sp.kind in ("acapella", "vocal_chop", "word_cut") for sp in ctx.ledger.overlapping(t0, t1)):
                drop(item, "LAYER_VOCAL_CLASH", 1.0, "a vocal trick at the same time")
                continue
        with_ = [o[2] for o in live if o is not item and id(o[2]) not in removed and o[0] < t1 and o[1] > t0]
        hosts = 1 if layer.get("host_beatless") or (where == "track" and layer.get("belongs") != "transition") else 2
        decks = hosts + 1 + len(with_)
        lo, hi = level_range(layer.get("role"), decks)
        g = _f(layer.get("gain_db"))
        if not layer.get("host_beatless") and (g < lo - 0.05 or g > hi + 0.05):
            drop(item, "LAYER_LEVEL", 0.4, f"{g:+.1f} dB with {decks} decks, range {lo:+.0f}..{hi:+.0f}")
            continue
        rise = master_rise_db([layer] + with_)
        if rise > MASTER_RISE_DB + 0.05:
            drop(item, "LAYER_LEVEL", 0.5, f"master +{rise:.1f} dB")
            continue
        style = sub_style(ctx.sequence[i], ctx.phase(i), ctx.event)
        peak = _f(ctx.phase(i).get("energy"), 0.5) >= rulebook.PEAK_ENERGY
        full = hosts + sum(1 for x in [layer] + with_ if full_range(x) and not x.get("host_beatless"))
        if full > (MAX_FULL.get(style, 2) if peak else 2):
            drop(item, "LAYER_FULL", 0.6, f"{full} full-range tracks at once")
            continue
        if decks >= 4 and RATES.get(style, {}).get("four", (0, 0))[1] == 0:
            drop(item, "LAYER_FOUR", 0.6, f"4 decks in {style}")
    # ── overuse: any hour over the style's ceiling; acapellas 10 minutes apart ──
    live = alive()
    for item in live:
        t0, _, layer, i, _, _ = item
        if id(layer) in removed:
            continue
        style = rate_style(ctx, i)
        fam = "accent" if _family(layer) == "accent" else "moment"
        allowed = _ceiling(style, fam, total)
        same = [o for o in live if id(o[2]) not in removed and t0 - 3600 < o[0] <= t0
                and ("accent" if _family(o[2]) == "accent" else "moment") == fam]
        if len(same) > allowed:
            drop(item, "LAYER_OVERUSE", 0.5, f"{len(same)} {fam} layers in an hour, ceiling {allowed} ({style})")
            continue
        if layer.get("role") in VOCAL_ROLES and sum(
                1 for o in live if id(o[2]) not in removed and o[2].get("role") in VOCAL_ROLES
                and t0 - 3600 < o[0] <= t0) > VOCAL_PER_HOUR.get(style, 0):
            drop(item, "LAYER_OVERUSE", 0.4, f"more than {VOCAL_PER_HOUR.get(style, 0)} acapellas in an hour ({style})")
            continue
        if layer.get("role") in VOCAL_ROLES and any(
                o is not item and id(o[2]) not in removed and o[2].get("role") in VOCAL_ROLES
                and 0 <= t0 - o[0] < ACAPELLA_GAP_S for o in live):
            drop(item, "LAYER_OVERUSE", 0.4, "acapellas under 10 minutes apart")
    return notes


# ── measures ─────────────────────────────────────────────────────────────
def plan_stats(tracks, sequence=None, notes=None, event=None, phase_at=None):
    """Per style: hours, layers per hour (accents, 3-deck and 4-deck moments), lengths (bars
    p25/50/75), roles, decks; per set: the share of the set with a layer heard and the
    critic's faults by rule."""
    seq = sequence or tracks
    n = min(len(tracks), len(seq))
    if not n:
        return {}
    first = _f(tracks[0].get("set_time"))
    last = tracks[n - 1]
    total = max(1.0, _f(last.get("set_time")) + _f(last.get("mix_out")) - _f(last.get("play_from")) - first)
    per, spans = {}, []
    for i in range(n):
        e, s = tracks[i], seq[i]
        phase = phase_at(event, _f(e.get("set_time"))) if phase_at and event else {}
        style = sub_style(s, phase, event)
        d = per.setdefault(style, {"seconds": 0.0, "bars": [], "roles": {}, "decks": {},
                                   "accent": 0, "moment": 0, "four": 0, "dd": 0, "dd3": 0})
        if (e.get("transition") or {}).get("shape") == "double_drop":      # moves.py's double drops ...
            d["dd"] += 1
            d["dd3"] += any(x.get("role") == "double_drop" for x in e["transition"].get("layers") or [])  # ... built on 3 decks
        d["seconds"] += max(0.0, _f(e.get("mix_out")) - _f(e.get("play_from")))
        bar = _bar(s)
        ts = _f(e.get("set_time")) - _f(e.get("play_from"))
        for layer in e.get("layers") or []:
            spans.append((ts + _f(layer.get("at")), ts + _f(layer.get("until"))))
            d["bars"].append(round((_f(layer.get("until")) - _f(layer.get("at"))) / bar, 2))
            d[_family(layer)] += 1
            d["roles"][layer.get("role")] = d["roles"].get(layer.get("role"), 0) + 1
            d["decks"][layer.get("deck")] = d["decks"].get(layer.get("deck"), 0) + 1
        tr = e.get("transition") or {}
        tstart = ts + _f(e.get("mix_out"))
        for layer in tr.get("layers") or []:
            spans.append((tstart + _f(layer.get("at_beat")) * bar / 4, tstart + _f(layer.get("until_beat")) * bar / 4))
            d["bars"].append(round((_f(layer.get("until_beat")) - _f(layer.get("at_beat"))) / 4, 2))
            d[_family(layer)] += 1
            d["roles"][layer.get("role")] = d["roles"].get(layer.get("role"), 0) + 1
            d["decks"][layer.get("deck")] = d["decks"].get(layer.get("deck"), 0) + 1
    spans.sort()
    heard, end = 0.0, -1e9
    for a, b in spans:
        heard += max(0.0, b - max(a, end))
        end = max(end, b)
    faults = {}
    for note in notes or []:
        rule = str(note).split(":", 1)[0]
        if rule.startswith("LAYER_"):
            faults[rule] = faults.get(rule, 0) + 1
    out = {}
    for style, d in per.items():
        h = d["seconds"] / 3600.0 or 1e-9
        bars = sorted(d["bars"])
        q = (lambda p: bars[min(len(bars) - 1, int(p * len(bars)))] if bars else 0)
        count = d["accent"] + d["moment"] + d["four"]
        out[style] = {"hours": round(h, 2), "layers": count, "per_hour": round(count / h, 2),
                      "accents_per_hour": round(d["accent"] / h, 2), "moments_per_hour": round(d["moment"] / h, 2),
                      "four_per_hour": round(d["four"] / h, 2), "bars_p25_50_75": [q(0.25), q(0.5), q(0.75)],
                      "roles": d["roles"], "decks": d["decks"], "double_drops": d["dd"],
                      "double_drops_3_deck": d["dd3"]}
    out["_set"] = {"minutes": round(total / 60, 1), "layer_heard_share": round(heard / total, 3), "faults": faults}
    return out
