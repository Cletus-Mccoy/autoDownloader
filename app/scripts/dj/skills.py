"""Transition skills per genre: how DJs of a genre get from one track into the next.

The rulebook (rulebook.py) orders the moves per broad style. A skill is finer:
one named way of making a transition in one genre, with the parameters the
Resident DJ needs to play it (the rulebook technique it is, its length, where
the lows swap, what the EQ, filter, effect and loop do) and the evidence behind
it. Skills are distilled from mixes (dj/tools/mix_ingest.py): transitions that
a mix's own cues name and show, and transitions measured in plain sets.

Marks, on every skill and every number:

  D  described: named and shown by cues in mixes; counts say in how many
     transitions and from how many sources. A description, not a measurement.
  C  measured on the cue clips: a length or a position taken from the cue
     times and the clip's own tempo. Few transitions: a hint.
  M  measured in sets (dj/setstats.py), with the count behind it.
  E  estimated: no evidence yet, a reasoned default.

Nothing here is a rule from three transitions: `evidence` carries the counts,
and `profile()` only lets a skill lead once MIN_LEAD transitions stand behind
it. The per-source records (with links) are a deployment's own evidence in
data/dj/mixes/, never in the repository; this file holds only the distilled
skills.

GENRES names the skill genres and the rulebook style each falls back on for
everything a skill does not say (moves, densities, bans: rulebook.RULEBOOK,
taste.DENSITY, taste.BANS keyed by that style or its sub-profile).
"""

from dataclasses import dataclass

from . import rulebook

MIN_LEAD = 5              # transitions behind a skill before it may lead a genre's order (E)

# genre -> (rulebook style it falls back on, taste / fx sub-profile)
GENRES = {
    "house": ("house", "house"),
    "tech_house": ("house", "tech_house"),
    "melodic_house": ("house", "deep_house"),
    "ukg": ("house", "house"),
    "techno": ("techno", "techno"),
    "hard_techno": ("hard_techno", "hard_techno"),
    "bounce": ("trance", "trance"),          # hard bounce, neo rave: 140-155 BPM, long blends
    "trance": ("trance", "trance"),
    # hard trance (about 150 BPM) is a genre of its own, apart from trance and from bounce; it
    # plays by the rulebook's trance rows where its skills say nothing.
    "hard_trance": ("trance", "trance"),
}


@dataclass(frozen=True)
class Skill:
    name: str
    technique: str            # the rulebook technique it is played as
    bars: tuple               # (shortest, usual, longest) overlap in bars
    bars_mark: str
    swap: str                 # where the lows change hands: "on_phrase", "late" (last third), "none"
    lows: str                 # what happens to the lows
    mids_highs: str
    effect: tuple = ()        # fx.py recipes that belong to it
    loop: str = ""            # "out" (the outgoing is held in a loop), "in" (the incoming starts in one), ""
    when: tuple = ()          # rulebook tags or phases it fits: "peak", "calm", "breakdown", "build"
    engine: str = "yes"       # "yes": the planner can play it today; "partly"; "no": a proposal
    note: str = ""


@dataclass(frozen=True)
class Evidence:
    transitions: int          # transitions that show it
    sources: int              # mixes they come from
    mark: str                 # D, C, M or E


# What the cues of the ingested mixes described, per genre. Lengths come from the cue times at
# the clip's own tempo (C): the first move on the incoming to the outgoing's last fader move.
# Across all genres: 10 shown transitions from 10 mixes; the lows changed hands in 9 of them,
# within 0.35 beat of a bar's first beat in 4 of the 9 (C).
_LOWS_SWAP = "outgoing's lows cut (low EQ or a low cut), then the incoming's lows brought in on the one"
SKILLS = {
    "house": (
        (Skill("chop_tease_swap", "bass_swap", (16, 24, 32), "C", "late", _LOWS_SWAP,
               "the incoming is cut in and out on the fader for single bars before it stays, highs raised after "
               "the swap", effect=("echo_out",), loop="in", when=("peak", "build"), engine="partly",
               note="the fader teases and the incoming's loop have no counterpart yet; the swap and the echo do"),
         Evidence(1, 1, "D")),
    ),
    "tech_house": (
        (Skill("swap_then_wash_out", "bass_swap", (16, 20, 24), "C", "on_phrase", _LOWS_SWAP + ", early in the mix",
               "the incoming's low mids raised; the outgoing high-passed and faded under a reverb",
               effect=("filter_out", "reverb_out"), when=("peak",)),
         Evidence(1, 1, "D")),
    ),
    "melodic_house": (
        (Skill("long_filter_blend", "filter", (24, 30, 32), "C", "none",
               "no swap shown: the outgoing thins out under a high-pass filter",
               "the outgoing faded out in steps over the whole blend, a reverb on its tail",
               effect=("filter_out", "reverb_out"), when=("calm", "build")),
         Evidence(1, 1, "D")),
    ),
    "ukg": (
        (Skill("loop_hold_swap", "loop_bass", (32, 42, 48), "C", "late", _LOWS_SWAP + " after a filter on both",
               "the outgoing's EQ taken down band by band (lows, low mids, high mids, highs), trims traded, "
               "then filter, reverb and fade", effect=("filter_out", "reverb_out"), loop="out",
               when=("peak", "build"), engine="partly",
               note="the incoming is held in a loop until the swap; the planner loops the outgoing only"),
         Evidence(1, 1, "D")),
    ),
    "techno": (
        (Skill("three_band_trade", "blend", (32, 37, 48), "C", "late",
               "the outgoing's lows taken down slowly from the start, cut near the end",
               "the incoming's mids and highs raised while the outgoing's fall, band by band; no effects",
               when=("calm", "build"), note="shown on turntables, the tempo held by hand"),
         Evidence(1, 1, "D")),
        (Skill("own_build_swap", "bass_swap", (16, 25, 32), "C", "late", "the incoming's lows raised at the swap",
               "a third deck cut in and out; loops and a delay send make a build before the swap",
               effect=("echo_throw", "hp_sweep"), loop="in", when=("peak", "build"), engine="partly",
               note="the build from a loop, a delay send and noise is a layer, not a transition technique"),
         Evidence(1, 1, "D")),
    ),
    "hard_techno": (
        (Skill("stepwise_swap", "bass_swap", (16, 20, 24), "C", "late", "the incoming's lows brought in at once "
               "while the outgoing is high-passed", "the incoming's mids and highs raised in small steps before "
               "the swap, the outgoing filtered and faded after it", effect=("filter_out",), when=("peak",)),
         Evidence(1, 1, "D")),
        (Skill("deck_chops_into_drop", "chop", (4, 8, 16), "E", "none",
               "the outgoing's lows cut and returned around the chops",
               "fader cuts between three decks, a loop build, half-beat loops and a spinback into the drop",
               loop="out", when=("peak",), engine="partly",
               note="chop and spinback exist; the three-deck juggle and the half-beat loop roll into the drop "
                    "are tricks.loop_roll and a layer"),
         Evidence(1, 1, "D")),
    ),
    "hard_trance": (
        (Skill("eq_swap_reverb_out", "bass_swap", (16, 27, 40), "C", "on_phrase", _LOWS_SWAP + " after a short "
               "high-pass on the outgoing", "the outgoing's mids taken down in steps first; after the swap it is "
               "looped, filtered and sent out under a reverb", effect=("filter_out", "reverb_out"), loop="out",
               when=("peak", "build")),
         Evidence(2, 2, "D")),
    ),
}

# What the skills use that the code has no place for yet (proposals, nothing is built for them):
PROPOSALS = (
    ("incoming_loop", "the incoming starts in a loop and leaves it at the swap (4 of 10 shown transitions)"),
    ("fader_tease", "the incoming cut in and out on the fader for single bars before the mix (2 of 10)"),
    ("master_filter", "a short high-pass or low cut on the master just before the swap (2 of 10)"),
    ("band_by_band", "the EQ bands of the outgoing taken down one after the other, not all at once (3 of 10)"),
)


def genres():
    return tuple(GENRES)


def style_of(genre):
    """The rulebook style a genre falls back on; the genre itself when it is one already."""
    if genre in GENRES:
        return GENRES[genre][0]
    return genre if genre in rulebook.STYLES else "other"


def fx_profile(genre):
    """The taste.DENSITY / BANS / fx.STYLE_RECIPES row for a genre."""
    return GENRES[genre][1] if genre in GENRES else style_of(genre)


def skills(genre):
    """[(Skill, Evidence)] of a genre; [] for one without any."""
    return list(SKILLS.get(genre, ()))


def shared(genre_a, genre_b):
    """The skills two genres may use between them. The same genre: its own. Two genres: only
    what both know (the same rulebook technique), at the shorter usual length; nothing
    genre-specific crosses over. That is the careful choice: a genre's signature move is
    where it sounds wrong on a record from elsewhere, and the plain moves are in every
    rulebook style anyway (rulebook.pair_style still decides the style of the pair)."""
    if genre_a == genre_b:
        return skills(genre_a)
    other = {s.technique: s for s, _ in skills(genre_b)}
    out = []
    for skill, evidence in skills(genre_a):
        twin = other.get(skill.technique)
        if twin is None or skill.engine != "yes" or twin.engine != "yes":
            continue
        short = skill if skill.bars[1] <= twin.bars[1] else twin
        out.append((short, evidence))
    return out


def profile(genre_a, genre_b=None):
    """What a transition between two genres draws on: the rulebook style, the taste / fx row,
    the skills, and `lead`: the (technique, bars) pairs with enough evidence to go first.
    Bars are snapped to the lengths the rulebook knows (8, 16, 32, 64)."""
    genre_b = genre_a if genre_b is None else genre_b
    style = rulebook.pair_style(style_of(genre_a), style_of(genre_b))
    known = shared(genre_a, genre_b)
    lead = []
    for skill, evidence in known:
        if evidence.transitions >= MIN_LEAD and skill.engine != "no":
            bars = min((8, 16, 32, 64), key=lambda b: abs(b - skill.bars[1]))
            lead.append((skill.technique, rulebook.clamp_length(style, bars)))
    fx = fx_profile(genre_a) if genre_a == genre_b else style
    return {"style": style, "fx_profile": fx, "skills": known, "lead": lead}


_WHEN_TAGS = {"peak": "peak", "calm": "calm", "build": "energy_up"}


def lead_first(base, genre_a, genre_b, style, tags=()):
    """`base` (rulebook.moves for the pair, best first) with the proven skills of the two
    genres in front. A skill leads only with MIN_LEAD transitions behind it, when the rulebook
    allows its technique in this situation at all (it is in `base`), and when the phase is not
    one it does not belong to (`tags`: the Situation's). Its length is the skill's usual one,
    kept inside the style's range. Anything else: `base` as it is."""
    allowed = {tech for tech, _ in base}
    tags = set(tags or ())
    front = []
    for skill, evidence in shared(genre_a, genre_b):
        if evidence.transitions < MIN_LEAD or skill.engine == "no" or skill.technique not in allowed:
            continue
        fits = {_WHEN_TAGS[w] for w in skill.when if w in _WHEN_TAGS}
        if fits and tags & {"peak", "calm"} and not (tags & fits):
            continue
        bars = min((8, 16, 32, 64), key=lambda b: abs(b - skill.bars[1]))
        move = (skill.technique, rulebook.clamp_length(style, bars))
        if move not in front:
            front.append(move)
    return front + [m for m in base if m not in front]


def lead(base, out, inc, style, tags=()):
    """The planner's one call: lead_first for two records, by the genres their vibes gave them
    ("_genre", dj/vibes.py). `base` as it is when either has none (DJ_SKILLS off, or unplaced)."""
    if not (out.get("_genre") and inc.get("_genre")):
        return base
    return lead_first(base, out["_genre"], inc["_genre"], style, tags)


def moves(genre_a, genre_b, sit):
    """rulebook.moves for the pair, the evidenced skills first. With little evidence (today)
    this is the rulebook's own order: skills are described, not yet proven."""
    p = profile(genre_a, genre_b)
    base = rulebook.moves(p["style"], sit)
    front = [m for m in p["lead"] if m in base]
    return front + [m for m in base if m not in front]


def lead(base, out, inc, style, tags=()):
    """The planner's one call: lead_first for two records, by the genres their vibes gave them
    ("_genre", dj/vibes.py). `base` as it is when either has none (DJ_SKILLS off, or unplaced)."""
    if not (out.get("_genre") and inc.get("_genre")):
        return base
    return lead_first(base, out["_genre"], inc["_genre"], style, tags)
