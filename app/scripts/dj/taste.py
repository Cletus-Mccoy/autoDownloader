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

# research 6.1: DENSITY[style][family] = (lo, hi, mark), per hour of a peak-ish phase; filled by fx.py's owner
DENSITY = {}
# research 6.5: BANS[style] = (rule names or effect families never used); filled by fx.py's owner
BANS = {}
