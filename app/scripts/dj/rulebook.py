"""The DJ rulebook: how a professional DJ picks a transition, written down as data.

The knowledge lives here, not in training: a fresh install mixes like a DJ who
knows the genre. The learner (learning.py) only reorders what this file allows.
The reasoning and the sources are in app/docs/dj-rulebook.md.

Pure data and small pure functions; the planner (choose_transition) places the
moves on the tracks (grids, intros, loops) and asks the learner.
"""
import re
from dataclasses import dataclass

STYLES = ("house", "disco", "techno", "hard_techno", "trance", "hiphop", "dnb", "pop", "downtempo", "other")

# Techniques that need no shared beat grid: the incoming plays at its own tempo.
NO_GRID = ("cut", "echo_out", "echo_throw", "spinback", "brake", "scratch_in", "reverb_wash")
# Accents: the new no-grid moves with their own sound (the engine falls back to a cut).
ACCENTS = ("echo_throw", "spinback", "brake", "scratch_in", "reverb_wash")

# ── tempo and key limits ────────────────────────────────────────────────
LONG_GAP = 3.0         # a blend of 32 bars or more: tempos within 3% (the glide stays inaudible)
MAX_GAP = 6.0          # any beat-matched mix: within 6% (past this the tempo bend and key shift show)
LONG_CONF = 0.7        # downbeat confidence for the 64-bar blends
MIN_CONF = 0.5         # below this the grid is not trusted for any beat-matched mix ...
LOW_CONF = 0.3         # ... except the short techno moves (chop, 8-bar swap) on regular beats: in a
                       # straight 4/4 groove the kicks still meet when the bar estimate is shaky

# The phase energy (0..1) under which a phase is calm, and from which it is the peak.
CALM_ENERGY = 0.4
PEAK_ENERGY = 0.75
ENERGY_STEP = 0.2      # an energy01 step this big (up or down) is a clear lift or drop


# ── key relations on the Camelot wheel ──────────────────────────────────
def _camelot(code):
    m = re.fullmatch(r"\s*(\d{1,2})([ABab])\s*", str(code or ""))
    if not m or not 1 <= int(m.group(1)) <= 12:
        return None
    return int(m.group(1)), m.group(2).upper()


def key_relation(a, b):
    """How key b follows key a: 'same', 'relative' (same number, A<->B), 'adjacent'
    (+-1, same letter), 'boost' (+2 or +7, same letter: a whole tone or a semitone
    up, the energy-boost moves), 'diagonal' (+-1 with the letter switched),
    'clash', or 'unknown' when a key is missing."""
    ka, kb = _camelot(a), _camelot(b)
    if not ka or not kb:
        return "unknown"
    (na, la), (nb, lb) = ka, kb
    step = (nb - na) % 12
    if na == nb:
        return "same" if la == lb else "relative"
    if la == lb and step in (1, 11):
        return "adjacent"
    if la == lb and step in (2, 7):
        return "boost"
    if la != lb and step in (1, 11):
        return "diagonal"
    return "clash"


def key_class(a, b):
    """'ok' (same, relative, adjacent: any blend), 'near' (boost, diagonal, or not
    known: short and medium blends), 'clash' (no long melodic overlap)."""
    rel = key_relation(a, b)
    if rel in ("same", "relative", "adjacent"):
        return "ok"
    if rel in ("boost", "diagonal", "unknown"):
        return "near"
    return "clash"


# ── styles from playlist names ──────────────────────────────────────────
# First match wins, so the order matters: "lo-fi hip-hop" is downtempo, "Disco ...
# groove house" is disco, "Zware Techno House" is hard techno.
STYLE_WORDS = (
    ("downtempo", ("lofi", "downtempo", "chillout", "chill out", "ambient", "lounge")),
    ("hard_techno", ("industrial", "hard techno", "hardtechno", "schranz", "shranz", "zware", "hardgroove",
                     "hard groove", "gabber", "hardcore", "harcore", "hardstyle", "hard bounce", "tek", "core")),
    ("dnb", ("dnb", "drum and bass", "drum n bass", "drumnbass", "jungle", "neurofunk", "liquid")),
    ("trance", ("trance", "euro", "eurodance", "psy", "psytrance")),
    ("hiphop", ("hiphop", "rap", "rnb", "trap", "grime", "boom bap")),
    ("disco", ("disco", "nu disco", "funk", "funky", "jazz", "jazzy", "soul", "boogie")),
    ("techno", ("techno", "acid", "minimal")),
    ("house", ("house", "garage", "edm")),
    ("pop", ("pop", "commercieel", "commercial", "rock", "punk", "metal", "indie", "stoner", "latino", "latin",
             "oldies", "country", "movie", "schlager", "electronica", "reggaeton")),
)
HARD_TECHNO_BPM = 148.0   # a techno track from this tempo on is mixed the hard, fast way


def _words(name):
    text = str(name or "").lower().replace("_", " ")
    text = re.sub(r"hip[\s-]*hop", "hiphop", text)
    text = re.sub(r"lo[\s-]*fi", "lofi", text)
    text = re.sub(r"r\s*&\s*b|r\s*n\s*b", "rnb", text)
    text = re.sub(r"drum\s*(?:&|and|n)\s*bass", "dnb", text)
    return " " + " ".join(re.findall(r"[a-z0-9]+", text)) + " "


def playlist_style(name):
    """The style a playlist name says, or 'other'."""
    text = _words(name)
    for style, words in STYLE_WORDS:
        if any(f" {w} " in text for w in words):
            return style
    return "other"


def track_style(playlist, bpm=None):
    """A track's style: its playlist's, a fast techno track as hard techno."""
    style = playlist_style(playlist)
    if style == "techno" and bpm and float(bpm) >= HARD_TECHNO_BPM:
        return "hard_techno"
    return style


# The more cut-minded style wins when two styles meet: a hip hop track into a
# house track is mixed the hip hop way (short), house into techno the techno way.
CUT_ORDER = ("hard_techno", "hiphop", "dnb", "pop", "disco", "other", "techno", "downtempo", "trance", "house")


def pair_style(out_style, in_style, hard=False):
    """The style a transition from out_style into in_style is mixed in. A hard
    phase (planner.mark_hard_phases) is always mixed the hard techno way; outside
    one, only two hard tracks are: one hard track next to another style is mixed
    as techno (fast techno into house is still a techno blend, not a chop)."""
    if hard:
        return "hard_techno"
    styles = [s if s in STYLES else "other" for s in (out_style, in_style)]
    if styles[0] == styles[1]:
        return styles[0]
    if "other" in styles:          # an unknown playlist: the known side says how to mix
        return next(s for s in styles if s != "other")
    styles = ["techno" if s == "hard_techno" else s for s in styles]
    return min(styles, key=CUT_ORDER.index)


# ── hard phases: where a set is mixed fast ──────────────────────────────
# Words in an event description (or a nudge) that ask for fast, hard mixing.
# Whole words only ("rave" is not hard mixing, and must not match "brave").
HARD_WORDS = ("industrial", "hard techno", "hardtechno", "schranz", "hardgroove", "hard groove",
              "fast mixing", "quick cuts", "zware techno", "peak time techno", "hardcore", "gabber")
HARD_TEXT_ENERGY = 0.55   # said in the description: phases from this energy on (a chill start stays chill)


def says_hard(text):
    text = " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower().replace("_", " ").replace("-", " ")))
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in HARD_WORDS)


def phase_is_hard(name, genres, energy, said=False):
    """A phase is mixed fast when its name says so, when most of its own playlists
    are hard techno (an 'also' playlist does not count), or when the description
    said so and the phase is not a calm one."""
    if says_hard(name):
        return True
    styles = [playlist_style(g) for g in genres or []]
    if styles and sum(s == "hard_techno" for s in styles) * 2 > len(styles):
        return True
    return bool(said) and float(energy if energy is not None else 0.5) >= HARD_TEXT_ENERGY


# ── the moves ───────────────────────────────────────────────────────────
ALL_KEYS = ("ok", "near", "clash")


@dataclass(frozen=True)
class Situation:
    """What the DJ knows when picking the move for one pair of tracks.

    gap: tempo gap in % allowing half/double time (the set's view); direct: the gap
    between the analysed grids (what beat matching runs on); key: key_class();
    conf: the lower downbeat confidence; tags: 'calm', 'peak', 'energy_up',
    'energy_down', 'long_room' (64 bars of intro and outro), 'intro' (an incoming
    intro of 8+ bars), 'half_double' (close only at half or double time)."""
    gap: float = 0.0
    direct: float = 0.0
    key: str = "ok"
    conf: float = 1.0
    tags: frozenset = frozenset()


@dataclass(frozen=True)
class Move:
    technique: str
    bars: int
    max_gap: float = MAX_GAP          # beat-matched only: largest tempo gap (both views)
    keys: tuple = ("ok", "near")       # key classes it is allowed on
    min_conf: float = MIN_CONF         # beat-matched only
    when: tuple = ()                   # tags that must all hold
    unless: tuple = ()                 # tags that forbid it
    lead: tuple = ()                   # any of these tags moves it to the front

    @property
    def grid(self):
        return self.technique not in NO_GRID

    def allowed(self, sit):
        if sit.key not in self.keys:
            return False
        if any(t not in sit.tags for t in self.when) or any(t in sit.tags for t in self.unless):
            return False
        if self.grid:
            return max(sit.gap, sit.direct) <= self.max_gap + 1e-9 and sit.conf >= self.min_conf
        return True


def _m(technique, bars, **kw):
    # long blends and every loop: tempos within LONG_GAP and a clean key (the loop
    # repeats the outgoing's harmony under the whole mix)
    if (bars >= 32 or technique in ("loop_blend", "loop_bass")) and technique not in NO_GRID:
        kw.setdefault("max_gap", LONG_GAP)
        kw.setdefault("keys", ("ok",))
    if technique in NO_GRID:        # no overlap to clash in: the way out of a key clash
        kw.setdefault("keys", ALL_KEYS)
    return Move(technique, bars, **kw)


@dataclass(frozen=True)
class Style:
    name: str
    moves: tuple          # beat-matched (and a few native no-grid) moves, the style's order
    fallbacks: tuple      # no-grid moves, used only when no beat-matched move can be placed
    accents: tuple = ()   # (Move, share): put first now and then, even when a blend fits
    lengths: tuple = (8, 64)   # learned overlap lengths are kept inside this range
    variety: float = 0.0  # how often one of the next two fallbacks leads instead (no move every time)


# Bars: 1 for a cut, spinback, brake, scratch-in or reverb wash (the change is on one
# downbeat); 2 for an echo throw (its tail runs into the incoming); 4 for the long echo-out.
RULEBOOK = {
    # House, deep house: long phrase-matched blends over intro and outro, one bassline
    # at a time (bass swap on a phrase), filters on busy or off-key pairs.
    "house": Style("house", (
        _m("blend", 64, min_conf=LONG_CONF, when=("long_room",), unless=("peak",)),
        _m("bass_swap", 32),
        _m("blend", 32),
        _m("bass_swap", 16),
        _m("filter", 16, keys=ALL_KEYS),
        _m("loop_blend", 32),
        _m("loop_bass", 16),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("echo_throw", 2), _m("reverb_wash", 1, when=("calm",)), _m("cut", 1),
    ), lengths=(8, 64)),
    # Disco, funk, disco house: tidy 8-16 bar mixes, rarely long; edits and cuts on
    # the phrase; scratches and spinbacks as accents where the energy jumps.
    "disco": Style("disco", (
        _m("bass_swap", 16),
        _m("blend", 16, keys=("ok",)),
        _m("filter", 16, keys=ALL_KEYS),
        _m("blend", 32, when=("calm",)),
        _m("loop_bass", 16),
        _m("bass_swap", 8, keys=ALL_KEYS),
        _m("loop_blend", 32),
    ), fallbacks=(
        _m("echo_throw", 2), _m("scratch_in", 1, unless=("calm",), lead=("energy_up",)),
        _m("brake", 1, when=("energy_down",), lead=("energy_down",)), _m("spinback", 1, unless=("calm",)),
        _m("cut", 1),
    ), accents=(
        (_m("scratch_in", 1, when=("energy_up",), unless=("calm",)), 0.2),
        (_m("echo_throw", 2, when=("energy_down",)), 0.15),
    ), lengths=(8, 32), variety=0.3),
    # Techno: long EQ blends and loops, the set as one long track.
    "techno": Style("techno", (
        _m("blend", 64, min_conf=LONG_CONF, when=("long_room",), unless=("peak",)),
        _m("bass_swap", 32),
        _m("loop_bass", 16),
        _m("loop_blend", 32),
        _m("bass_swap", 16),
        _m("filter", 16, keys=ALL_KEYS),
        _m("blend", 32),
        _m("bass_swap", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
        _m("chop", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
    ), fallbacks=(
        _m("echo_throw", 2), _m("reverb_wash", 1), _m("cut", 1),
    ), lengths=(8, 64)),
    # Hard / industrial techno, hardcore: fast. Chops and 8-bar swaps on matched beats,
    # hard cuts on the phrase; a clash hardly shows in a chop (no long overlap).
    "hard_techno": Style("hard_techno", (
        _m("chop", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
        _m("bass_swap", 8, min_conf=LOW_CONF),
        _m("cut", 1, keys=ALL_KEYS),
        _m("chop", 16),
    ), fallbacks=(
        _m("cut", 1), _m("echo_throw", 2), _m("reverb_wash", 1),
    ), lengths=(8, 16)),
    # Trance, progressive, euro: long harmonic blends; key matters most here.
    "trance": Style("trance", (
        _m("blend", 64, min_conf=LONG_CONF, when=("long_room",)),
        _m("blend", 32),
        _m("bass_swap", 32),
        _m("bass_swap", 16),
        _m("filter", 16, keys=ALL_KEYS),
        _m("loop_blend", 32),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("reverb_wash", 1), _m("echo_throw", 2), _m("cut", 1),
    ), lengths=(16, 64)),
    # Hip hop, RnB: short. A quick 8-bar swap where tempos match, cuts on the one,
    # scratches, spinbacks and echo throws as the native moves.
    "hiphop": Style("hiphop", (
        _m("bass_swap", 8),
        _m("blend", 8, keys=("ok",)),
        _m("loop_bass", 8),
        _m("filter", 8, keys=ALL_KEYS),
        _m("cut", 1, keys=ALL_KEYS),
    ), fallbacks=(
        _m("scratch_in", 1, unless=("calm",)), _m("echo_throw", 2),
        _m("spinback", 1, unless=("calm",), lead=("energy_up",)),
        _m("brake", 1, when=("energy_down",), lead=("energy_down",)), _m("cut", 1),
    ), accents=(
        (_m("scratch_in", 1, unless=("calm",)), 0.25),
        (_m("spinback", 1, when=("energy_up",)), 0.2),
        (_m("echo_throw", 2), 0.1),
    ), lengths=(8, 16), variety=0.5),
    # Drum and bass: decisive 16-bar mixes on the phrase, 32 where intros allow,
    # rewinds (spinbacks) now and then into a lift.
    "dnb": Style("dnb", (
        _m("bass_swap", 16),
        _m("bass_swap", 32),
        _m("filter", 16, keys=ALL_KEYS),
        _m("blend", 16, keys=("ok",)),
        _m("loop_bass", 16),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("echo_throw", 2), _m("spinback", 1, lead=("energy_up",)), _m("cut", 1),
    ), accents=(
        (_m("spinback", 1, when=("energy_up",)), 0.15),
    ), lengths=(8, 32)),
    # Pop, rock, commercial, latin: short mixes over the outro or a cut on the phrase;
    # songs have vocals almost throughout, so overlaps stay short.
    "pop": Style("pop", (
        _m("bass_swap", 8),
        _m("blend", 16, keys=("ok",)),
        _m("filter", 8, keys=ALL_KEYS),
        _m("cut", 1, keys=ALL_KEYS),
    ), fallbacks=(
        _m("echo_throw", 2), _m("brake", 1, when=("energy_down",), lead=("energy_down",)), _m("cut", 1),
        _m("echo_out", 4, when=("calm",)),
    ), accents=(
        (_m("echo_throw", 2), 0.1),
    ), lengths=(8, 16)),
    # Downtempo, lo-fi, chill-out: gentle long blends; a slow echo or reverb fade is fine here.
    "downtempo": Style("downtempo", (
        _m("blend", 32),
        _m("blend", 16),
        _m("filter", 16, keys=ALL_KEYS),
        _m("bass_swap", 16),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("reverb_wash", 1), _m("echo_out", 4), _m("cut", 1),
    ), lengths=(8, 32)),
    # Anything else: medium blends, safe fallbacks.
    "other": Style("other", (
        _m("bass_swap", 16),
        _m("bass_swap", 32),
        _m("blend", 16, keys=("ok",)),
        _m("filter", 16, keys=ALL_KEYS),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("echo_throw", 2), _m("cut", 1), _m("echo_out", 4, when=("calm",)),
    ), lengths=(8, 32)),
}

# Extra parameters the engine reads from a transition's "fx" field.
FX = {
    "echo_throw": {"delay_beats": 0.75, "feedback": 0.55},
    "reverb_wash": {"decay_seconds": 4.0},
    "spinback": {"beats": 1.0},
    "brake": {"beats": 2.0},
    "scratch_in": {"pattern": "baby", "beats": 1.0},
}


def _ordered(moves, sit):
    ok = [m for m in moves if m.allowed(sit)]
    # stable: the moves a tag asks for lead, in their own order; the rest keep theirs
    return [m for m in ok if set(m.lead) & sit.tags] + [m for m in ok if not set(m.lead) & sit.tags]


def style_of(name):
    return RULEBOOK.get(name) or RULEBOOK["other"]


def moves(style, sit):
    """The style's moves allowed in this situation, best first: [(technique, bars)]."""
    return [(m.technique, m.bars) for m in _ordered(style_of(style).moves, sit)]


def fallbacks(style, sit):
    """No-grid moves for when no beat-matched move can be placed, best first."""
    return [(m.technique, m.bars) for m in _ordered(style_of(style).fallbacks, sit)]


def accents(style, sit):
    """[(technique, bars, share)]: moves the style plays now and then even when a
    blend fits (a scratch in hip hop, a spinback into a lift)."""
    return [(m.technique, m.bars, share) for m, share in style_of(style).accents if m.allowed(sit)]


def allowed(style, sit):
    """Every technique the rulebook allows for this pair: the learner can only pick among these."""
    found = {t for t, _ in moves(style, sit)} | {t for t, _ in fallbacks(style, sit)}
    return found | {t for t, _, _ in accents(style, sit)}


def variety(style):
    """The share of no-grid transitions where one of the next two fallbacks leads."""
    return style_of(style).variety


def length_range(style):
    return style_of(style).lengths


def clamp_length(style, bars):
    """A learned overlap length kept inside the style's range (a hard techno set
    never gets a 64-bar blend from what a house mix taught)."""
    lo, hi = length_range(style)
    return max(lo, min(hi, int(bars)))


def tags_for(phase_energy=None, energy_step=None, room_bars=None, intro_bars=None, gap=None, direct=None):
    """The Situation tags from the planner's numbers (None: unknown, no tag)."""
    tags = set()
    if phase_energy is not None:
        if phase_energy < CALM_ENERGY:
            tags.add("calm")
        elif phase_energy >= PEAK_ENERGY:
            tags.add("peak")
    if energy_step is not None:
        if energy_step >= ENERGY_STEP:
            tags.add("energy_up")
        elif energy_step <= -ENERGY_STEP:
            tags.add("energy_down")
    if room_bars is not None and room_bars >= 64:
        tags.add("long_room")
    if intro_bars is not None and intro_bars >= 8:
        tags.add("intro")
    if gap is not None and direct is not None and gap <= MAX_GAP < direct:
        tags.add("half_double")
    return frozenset(tags)


def fx_for(technique):
    """The engine's FX parameters for a technique, or None."""
    fx = FX.get(technique)
    return dict(fx) if fx else None
