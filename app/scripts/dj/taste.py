"""Shared taste constants for everything the DJ performs on top of the set
(effects, layers, moves, tricks): the global rules of
~/platform-work/dj-perform-research.md section 6.4, each marked with its
source: (S) sourced, (M) measured on the allowed sets, (E) estimated.

Owner after step 0: the FX placement builder (fx.py). The per-style densities
(research 6.1) and bans (6.5) go in DENSITY and BANS; measured rates
(dj-perform-setstats.md) replace (E) values by editing the numbers and marks
here, never the code that reads them (contract section 4.5).
"""

FX_ON_DROP_BARS = 2              # no wet FX above FX_ON_DROP_WET in the first bars after a drop (E)
FX_ON_DROP_WET = 0.10            # (E)
IMPACT_TAIL_BEATS = 1            # an impact's tail may reach this far into the drop (E)
MAX_TIME_FX_PER_CHANNEL = 1      # echo/delay/reverb/spiral family (E, hardware: DJM-900NXS2)
MAX_COLOUR_FX_PER_CHANNEL = 1    # (E, hardware)
MAX_CHANNELS_WITH_FX = 2         # the master unit counts as a channel (E, hardware)
SAME_FAMILY_CONSECUTIVE = False  # not on two transitions in a row; low-wet techno reverb throws exempt (E)
SAME_RECIPE_PER_15MIN = 3        # (E)
SHOWPIECE_MIN_GAP_MIN = 8        # at peak (E)
SHOWPIECE_MIN_GAP_MIN_CALM = 15  # warm-up and house (E)
SHOWPIECE_MIN_GAP_TRACKS = 2     # (E)
SHOWPIECES = ("double_drop", "mashup", "juggle", "four_deck", "roll_build", "impact")
BREATH_BEFORE_TOP_MOMENT = 1     # tracks with <= 1 FX and 2 decks before the top moment (E)
BREAKDOWN_TRANSITIONS_IN_A_ROW = 2   # (S RBMA Hixxy, value E)
TAIL_OVER_VOCAL_BEATS = 2        # an FX tail into the next track's vocal (E)
TAIL_OVER_INSTRUMENTAL_BEATS = 8     # (E)
TAIL_OVER_VOCAL_DB = -24.0       # a tail above this (relative) over a vocal counts (E)
REVERB_SEND_HP_HZ = 200          # 150-600 (S musicradar, value E)
WET_MUD_HP_HZ = 150              # a reverb send without at least this high-pass on a kick-heavy style (E)
ECHO_THROW_WET_MAX = 0.5         # 0.3-0.4 typical (S digitaldjtips)
FLANGER_MIN_CYCLE_BEATS = 8      # (S thomann)
FX_IN_FLOW_PER_MIN = 5           # house/deep/disco: at most one reasonless mid-phrase FX per this many minutes (E)
KEY_SHIFT_MAX_SEMITONES = 1      # (S 1-2 safe range)
KEY_SHIFT_MAX_ACAPELLA = 2       # an acapella over drums only (S)
ENERGY_BOOST_PER_HOUR = 2        # +1/+2 Camelot at a lift, never in a blend > 8 bars (S mixedinkey, value E)
TEMPO_RAMP_MAX_PCT_PER_BAR = 1.0     # while both decks are heard (S crossfader, M HARD_MATCH_GAP)
REWIND_PER_HOUR = {"dnb": 2, "dubstep": 2, "reggae": 2, "hiphop": 1}   # others 0; only after the peak drop so far (E)
SCRATCH_TURNS_AUDIBLE_MAX = 0.3  # (S Hansen 2004)
SCRATCH_FADER_CLICKS_PER_S = (3, 6)  # (S Hansen 2004)
SCRATCH_OPEN_MAX_S = 0.5         # (S Hansen 2004)
NO_FX_DESERT_MIN = 15            # peak techno/hard/hardcore/EDM: this long with no FX or tricks is flat (E)
CALM_DENSITY_SHARE = 0.3         # calm phases at most this share of the peak density (E)
OVERUSE_SHARE = 0.35             # one family over this share of the set's effects (E)
PHASE_SCALE = {"warm-up": 0.4, "build": 0.8, "peak": 1.0, "wind-down": 0.6}   # research 6 (E)

PHASE_ALIASES = {"cool-down": "wind-down", "cooldown": "wind-down", "late": "wind-down", "deeper": "wind-down",
                 "close": "wind-down", "end": "wind-down", "warmup": "warm-up", "opening": "warm-up", "high": "peak"}

# Occasion scale when a phase's name says nothing: research 5.2's multipliers placed on the planner's phase
# energies (planner.SHAPES): dinner/lounge 0.1 at 0.25-0.3, warm-up 0.4 at 0.35-0.4, build 0.8 at 0.55,
# peak 1.0 at 0.8, hardcore event / hard rave 1.2 at 0.95. Linear in between.   (E, research 5.2)
SCALE_BY_ENERGY = ((0.0, 0.05), (0.3, 0.1), (0.4, 0.4), (0.55, 0.8), (0.8, 1.0), (0.95, 1.2))
HARD_PHASE_SCALE = 1.2           # hard techno rave / hardcore event, research 5.2 (E)
CALM_EVENT_ENERGY = 0.45         # a whole event below this is a dinner/lounge/background set ... (E)
CALM_EVENT_SCALE = 0.1           # ... and gets research 5.2's 0.1x everywhere (E)

# research 6.1, as ceilings per hour of a peak-ish phase (scaled by the occasion and phase above):
# DENSITY[style][family] = (lo, hi, mark). The planner draws a rate in [lo, hi] per set; the critic flags above hi
# and, only for NO_FX_DESERT styles, a desert. Families: fx.py places echo, space (reverb), filter, gate,
# riser (noise, spiral, pitch), mod (flanger/phaser), crush, stop (tape stop); the rest is for the other steps
# (roll: tricks/moves, scratch: scratch.py, vocal/acapella/three_deck/four_deck: layers.py) and the stats.
# (M) rows: dj-perform-setstats.md section 5, the DJ-attributable rate (set minus plain produced tracks):
#   techno = DJ Rush, Awakenings 2018 (1.7 h); hard_techno = Brutalismus 3000 live (13 min, a hint);
#   hardcore = Thunderdome 25 years, DJ Promo (0.92 h). Where the set measured 0 above the records the
#   ceiling is 0 or 1 (one rare option, never a habit).
_COLUMNS = ("echo", "space", "filter", "gate", "riser", "mod", "crush", "stop", "roll", "scratch", "vocal",
            "acapella", "three_deck", "four_deck")


def _row(mark="E", **cells):
    row = {c: (0, 0, mark) for c in _COLUMNS}
    for c, v in cells.items():
        row[c] = (v[0], v[1], v[2] if len(v) > 2 else mark)
    return row


DENSITY = {
    # setstats: echo throw 0.6/h (n=1), reverb tail 0, gate/roll/riser/brake 0 above the records, hp sweeps 0-30
    # (excess within the baseline noise), extra low layer ~14/h (more in the build than the peak)
    "techno": _row("M", echo=(0, 2), space=(0, 2), filter=(2, 10), gate=(0, 1), riser=(0, 1), mod=(0, 2, "E"),
                   stop=(0, 1), roll=(0, 2), vocal=(0, 2, "E"), acapella=(0, 1, "E"), three_deck=(2, 14),
                   four_deck=(0, 1, "E")),
    # setstats: echo throw ~12/h (3/4 or 1/2 beat, 4-7 repeats, at a stop before a drop); filter, loop, gate,
    # riser 0 above the records; crush from research 1.3 (not measurable)
    "hard_techno": _row("M", echo=(2, 12), space=(0, 2), filter=(0, 4), gate=(0, 1), riser=(0, 1), mod=(0, 1, "E"),
                        crush=(0, 2, "E"), stop=(0, 1), roll=(0, 2), vocal=(2, 6, "S"), acapella=(0, 1, "E"),
                        three_deck=(2, 5, "E"), four_deck=(0, 2, "E")),
    # setstats: echo throw ~2/h inside transitions, gate ~1, riser ~2, spinback ~1-2, filter a small excess at
    # transitions, rolls 0 above the records (the tracks bring their own); no crush (research 1.3: in the kick)
    "hardcore": _row("M", echo=(1, 3), space=(0, 1), filter=(2, 8), gate=(0, 1), riser=(0, 2), stop=(0, 2),
                     roll=(0, 1), vocal=(1, 3, "E"), acapella=(1, 3, "S"), three_deck=(1, 3, "E")),
    "house": _row(echo=(3, 6, "S"), space=(2, 4), filter=(4, 8), riser=(0, 1), mod=(0, 2), roll=(0, 1), vocal=(0, 2),
                  acapella=(0, 1), three_deck=(0, 2)),
    # "2-4 (EQ mostly)": the EQ is the transitions' own; as an effect at most 2
    "deep_house": _row(echo=(0, 2), space=(0, 1), filter=(0, 2), mod=(0, 1)),
    "tech_house": _row(echo=(4, 8), space=(2, 4), filter=(4, 8), gate=(1, 3), riser=(1, 2), mod=(0, 1), crush=(0, 1),
                       roll=(3, 6, "S"), vocal=(3, 6, "S"), acapella=(0, 1), three_deck=(2, 4), four_deck=(0, 1)),
    # gate 0: research 6.5 bans it in trance (6.1 said 0-1)
    "trance": _row(echo=(2, 4), space=(3, 6, "S"), filter=(4, 8), riser=(2, 4), mod=(0, 2), roll=(1, 2), vocal=(0, 1),
                   acapella=(0, 1), three_deck=(0, 2)),
    "dnb": _row(echo=(3, 6), space=(0, 2), filter=(4, 8, "S"), gate=(0, 1), riser=(0, 1), roll=(1, 3), stop=(1, 3),
                scratch=(0, 2), vocal=(0, 2), acapella=(0, 1), three_deck=(2, 5, "S"), four_deck=(0, 1)),
    "hiphop": _row(echo=(6, 10, "S"), space=(0, 1), filter=(1, 3), roll=(0, 1), stop=(3, 6, "S"), scratch=(6, 12, "S"),
                   vocal=(2, 4), acapella=(0, 2), three_deck=(1, 3)),
    "pop": _row(echo=(4, 8, "S"), space=(2, 4), filter=(2, 4), riser=(0, 1), roll=(0, 2), stop=(1, 2), scratch=(0, 2),
                vocal=(1, 3), acapella=(0, 2), three_deck=(1, 3), four_deck=(0, 1)),
    "open_format": _row(echo=(6, 10), space=(2, 4), filter=(3, 6), gate=(0, 2), riser=(0, 2), roll=(1, 3), stop=(2, 4),
                        scratch=(8, 15, "S"), vocal=(2, 6), acapella=(1, 3), three_deck=(2, 4), four_deck=(0, 2)),
    "disco": _row(echo=(1, 3), space=(0, 1), filter=(2, 4), mod=(0, 2), acapella=(0, 1), three_deck=(0, 1)),
    "afro": _row(echo=(3, 6, "S"), space=(1, 2), filter=(3, 6), vocal=(0, 2), acapella=(0, 1), three_deck=(0, 2)),
    "latin_club": _row(echo=(4, 8), space=(0, 2), filter=(1, 3), riser=(0, 1), roll=(0, 1), stop=(1, 3), scratch=(0, 2),
                       vocal=(1, 3), acapella=(0, 1), three_deck=(0, 1)),
    "reggae": _row(echo=(4, 8), space=(2, 4), filter=(2, 4), mod=(0, 1), stop=(0, 2)),
    # downtempo, songs and the play-to-the-end styles: an exit aid at most
    "full": _row(echo=(0, 2), space=(0, 2), filter=(0, 2)),
}

# research 6.5: what a style never gets. Entries are effect families, effect types, fx.py recipe names or these
# named habits: "reverb_long" (a reverb decay over REVERB_LONG_S), "vocal_line" (an effect longer than a beat
# over its own deck's vocal), "climax" (an effect in the first 8 bars after a drop), "resonant_long" (a filter
# with q over 2 for more than 8 bars).
REVERB_LONG_S = 2.5              # (E)
BANS = {
    "techno": frozenset(),
    "hard_techno": frozenset({"reverb_long", "reverb_breakdown"}),               # tracks are reverbed already (E)
    "hardcore": frozenset({"crush", "mod", "reverb_long", "reverb_breakdown"}),
    "house": frozenset({"vocal_line", "crush"}),
    "deep_house": frozenset({"gate", "crush", "roll", "riser", "stop", "vocal_line"}),
    "tech_house": frozenset(),
    "trance": frozenset({"gate", "crush", "climax", "resonant_long"}),
    "dnb": frozenset({"reverb_long", "reverb_breakdown"}),
    "hiphop": frozenset({"reverb_out", "reverb_impact", "reverb_breakdown"}),
    "pop": frozenset({"crush"}),
    "open_format": frozenset(),
    "disco": frozenset({"gate", "roll", "riser", "crush", "vocal_line"}),
    "afro": frozenset({"gate", "roll", "crush"}),
    "latin_club": frozenset({"crush"}),
    "reggae": frozenset({"gate", "crush"}),
    "full": frozenset({"gate", "mod", "riser", "crush", "stop", "roll", "filter"}),
}

# Who needs a floor against NO_FX_DESERT (research 1.5: peak techno, hard techno, hardcore, EDM)   (E)
DESERT_STYLES = ("techno", "hard_techno", "hardcore", "tech_house")
DESERT_GUARD_MIN = 10            # the floor places one fitting effect once this long passed with none (E)
VOCAL_STYLES = ("house", "deep_house", "pop", "hiphop", "latin_club", "afro", "disco", "reggae", "full", "open_format")
KICK_HEAVY = ("techno", "hard_techno", "hardcore", "house", "deep_house", "tech_house", "trance", "dnb", "afro",
              "latin_club", "pop", "open_format")

# Set-level overuse (perform.set_checks): the largest share one performance family (an fx family, a trick
# family, "layer", "jump", ...) may take of everything performed in a genre's part of the set, before it reads
# as a one-trick DJ. OVERUSE_SHARE (E) for the rest.
OVERUSE_SHARE_BY_STYLE = {
    "hard_techno": (0.95, "M"),  # Brutalismus: the echo throw was the only DJ-attributable effect (setstats 1)
    "hardcore": (0.5, "M"),      # Thunderdome: echo, filter, gate, riser, spinback each ~1-3/h, none dominant
    "techno": (0.8, "M"),        # Awakenings: the extra layer 13.6/h against echo <=1/h and no gate/roll/riser
                                 # (setstats 1-2): layers are ~0.9 of what the DJ adds; 0.6 flagged 5 of 10 sets
    "hiphop": (0.5, "E"),        # scratches 6-12/h next to echo outs 6-10/h (research 6.1)
    "open_format": (0.5, "E"),
}
OVERUSE_MIN_ITEMS = 6            # judge a genre's share only from this many performed items on (E)
VARIETY_RUN = 3                  # at the peak: the same recipe this many times in a row reads as a loop (E)

# ── the front of a set (the listener 2026-12-21: "go loco" opened with three plain bass swaps) ─────────────
# A set whose first phase is this hot starts at or near the peak (planner SHAPES "peak-start"): layers,
# moves and effects may show from the first mixes instead of waiting for a share of the set (E, research 5.3:
# a peak-time slot plays like one from the first record).
HOT_START_ENERGY = 0.6
# A dancefloor set: its hottest phase reaches this (a dinner or chill set never does) (E).
DANCEFLOOR_ENERGY = 0.7
# A dancefloor set opens with at most this many plain mixes (a bass swap or blend with nothing on top) before
# something is heard: an FX throw or build, a layer, a quick cut, a double drop (lead decision 12-21, E).
OPENING_PLAIN_MAX = 1
# A hot start: the share of the set before the first layer / showpiece, instead of the layers' own (E).
HOT_FIRST_USE = 0.04
HOT_FIRST_SHOWPIECE = 0.15


def _energies(event):
    return [float(p.get("energy") or 0.0) for p in (event or {}).get("phases") or []]


def starts_hot(event):
    """The set starts at or near the peak: its first phase is HOT_START_ENERGY or hotter."""
    e = _energies(event)
    return bool(e) and e[0] >= HOT_START_ENERGY


def dancefloor(event):
    """A set for dancing: its hottest phase reaches DANCEFLOOR_ENERGY (dinner and chill sets never do)."""
    e = _energies(event)
    return bool(e) and max(e) >= DANCEFLOOR_ENERGY
# A hot start has its first moves ready: the effect, layer and move budgets start with this many minutes of
# credit instead of 0, so the first ones can come in the first mixes (they are not extra: the set's hourly
# rate is unchanged, only its first part is not empty) (E).
HOT_PRELOAD_MIN = 10
