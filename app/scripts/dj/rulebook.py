"""The DJ rulebook: how a professional DJ picks a transition, written down as data.

The knowledge lives here, not in training: a fresh install mixes like a DJ who
knows the genre. The learner (learning.py) only reorders what this file allows.
The reasoning and the sources are in app/docs/dj-rulebook.md.

Pure data and small pure functions; the planner (choose_transition) places the
moves on the tracks (grids, intros, loops) and asks the learner.
"""
import bisect
import json
import os
import re
import zlib
from dataclasses import dataclass, replace

STYLES = ("house", "disco", "funk_soul", "techno", "hard_techno", "trance", "hiphop", "dnb", "afro", "latin_club",
          "reggae", "pop", "rock", "metal_punk", "country", "latin_live", "downtempo", "ambient", "jazz", "classical",
          "songs", "world", "other")

# Techniques that need no shared beat grid: the incoming plays at its own tempo.
# "segue": the song plays to its real end, then a crossfade over its fade-out or a
# short gap after a hard ending (radio style); in time, not on the beat grid.
# "breakdown_swap" and "drop_in" use the beatless parts (critic.breakdown_spots): no
# beat sounds on both decks at once, so no shared grid is needed either.
NO_GRID = ("cut", "echo_out", "echo_throw", "spinback", "brake", "scratch_in", "reverb_wash", "segue",
           "breakdown_swap", "drop_in")
BREAKDOWN_MOVES = ("breakdown_swap", "drop_in")
# Accents: the new no-grid moves with their own sound (the engine falls back to a cut).
ACCENTS = ("echo_throw", "spinback", "brake", "scratch_in", "reverb_wash", "segue")

# ── the two mixing styles ────────────────────────────────────────────────
# DJ_SET_STYLE: "show" (the default: every rule in this file as it was before there was a second style) or "clean"
# (planner.clean_set tells its story). Where the clean style plays by other rules, those sit next to the show ones
# under a CLEAN_ name, and the readers below pick by the style: play_rule, play_scale, floating, style_of,
# key_relation. Read at call time: a test, or a second player next to the first, can run the other style.
def clean_set():
    """True in a clean set (DJ_SET_STYLE=clean). The default style is show."""
    return os.getenv("DJ_SET_STYLE", "show").strip().lower() == "clean"


# ── hard switches (clean sets; v8, the listener 2026-12-23: "transition just cut away the music", "full on cut away") ──
# A cut or a drop-in switches the master from one deck to the other on one downbeat. In the blend styles
# below it is played only where it lands musically (critic.switch_lands): the outgoing ends a phrase (or
# its own breakdown or ending), the incoming hits its drop on that downbeat, the energies match, and an
# effect leads into it (fx: a cut recipe or the outgoing's own build). Never a dry mid-phrase switch, and
# HARD_SWITCH_HOUR_MAX an hour at most: where no beat-matched mix fits, the way out is an effect exit
# (EXITS: echo throw, reverb wash, echo out, spinback), not a dry cut. The measured pro shares (PRO below:
# cuts in half the hardcore and festival techno mixes) are kept as data, not as a target: to this listener a
# DJ's hard cut sounds like the music was cut off.
HARD_SWITCHES = ("cut", "drop_in")
SWITCH_STYLES = ("house", "techno", "hard_techno", "trance", "dnb", "afro", "other")
# v8 (clean sets): loop mixes only where tier 1 measured them clean (techno, hard techno, trance: 22 of 22); elsewhere
# (deep house, dnb, hardcore, hip hop, house, lounge, rnb) 10 of 11 failed: flams of 52-61 ms, dips at the loop start.
# The show style loops wherever its rulebook has a loop move, as before.
LOOP_STYLES = ("techno", "hard_techno", "trance")
HARD_SWITCH_HOUR_MAX = 2
HARD_SWITCH_GAP_S = 25 * 60      # ... and this long after the last one (a 30-minute set gets one or two)
EXITS = ("echo_throw", "reverb_wash", "echo_out", "spinback")
# Chops (fast fader cuts between two beat-matched tracks): hard techno and hardcore only, this often an hour at most.
CHOP_STYLES = ("hard_techno",)
CHOP_HOUR_MAX = 3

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
    'clash', or 'unknown' when a key is missing.
    In a clean set +7 is a clash (v10: blended long, the semitone grinds, as far_key_clash always said)."""
    ka, kb = _camelot(a), _camelot(b)
    if not ka or not kb:
        return "unknown"
    (na, la), (nb, lb) = ka, kb
    step = (nb - na) % 12
    if na == nb:
        return "same" if la == lb else "relative"
    if la == lb and step in (1, 11):
        return "adjacent"
    if la == lb and step in ((2,) if clean_set() else (2, 7)):
        return "boost"
    if la != lb and step in (1, 11):
        return "diagonal"
    return "clash"


FAR_KEY_STEPS = 2       # Camelot numbers further apart than this (and not relative major/minor) clash audibly


def far_key_clash(a, b):
    """True for a far key clash: the two Camelot numbers more than FAR_KEY_STEPS apart
    on the wheel (relative major/minor shares the number, so it never clashes). Unknown
    keys: False. The one key guard for the set order (setflow) and the transition choice
    (planner.choose_transition): a far clash is never mixed with a long overlap
    (bass swap, blend, chop, loop), only cut or thrown (NO_GRID)."""
    ka, kb = _camelot(a), _camelot(b)
    if not ka or not kb:
        return False
    step = (kb[0] - ka[0]) % 12
    return min(step, 12 - step) > FAR_KEY_STEPS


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
# groove house" is disco, "Zware Techno House" is hard techno, "Rock punk metal" is
# rock, "Oldies jazz" is jazz. Words are whole words; a few phrases come first.
STYLE_WORDS = (
    ("metal_punk", ("hardcore punk", "punk hardcore", "metalcore", "grindcore")),
    # a house playlist with disco or funk in its name is mixed as house (long blends), not as disco (cuts, scratches)
    ("house", ("afro house", "tech house", "deep house", "groove house", "disco house", "funky house", "jazzy house",
               "nu disco house", "french house", "piano house")),
    ("classical", ("classical", "klassiek", "klassieke", "orchestra", "orchestral", "symphony", "symphonic",
                   "opera", "baroque", "chamber", "string quartet", "concerto", "sonata")),
    ("ambient", ("ambient", "drone", "new age", "meditation", "sleep")),
    ("downtempo", ("lofi", "downtempo", "chillout", "chill out", "lounge", "trip hop")),
    ("jazz", ("jazz", "bebop", "swing", "big band", "bossa", "bossa nova", "smooth jazz")),
    ("hard_techno", ("industrial", "hard techno", "hardtechno", "schranz", "shranz", "zware", "hardgroove",
                     "hard groove", "gabber", "hardcore", "harcore", "hardstyle", "hard bounce", "tek", "core")),
    ("dnb", ("dnb", "drum and bass", "drum n bass", "drumnbass", "jungle", "neurofunk", "liquid", "dubstep",
             "riddim")),
    ("trance", ("trance", "euro", "eurodance", "psy", "psytrance")),
    ("latin_live", ("salsa", "bachata", "cumbia", "merengue", "mariachi", "regional mexican", "banda", "norteno",
                    "corridos", "tango", "son cubano", "bolero", "kizomba")),
    ("latin_club", ("reggaeton", "dembow", "latin trap", "perreo", "urbano", "latino", "latin", "moombahton")),
    ("afro", ("amapiano", "afrobeats", "afrobeat", "afropop", "afro", "afroswing", "gqom")),
    ("reggae", ("reggae", "dancehall", "dub", "ska", "rocksteady", "soca", "roots")),
    ("hiphop", ("hiphop", "rap", "rnb", "trap", "grime", "boom bap", "drill")),
    ("disco", ("disco", "nu disco", "funky", "boogie", "italo")),
    ("funk_soul", ("funk", "soul", "motown", "northern soul", "rare groove", "gospel")),
    ("techno", ("techno", "acid", "minimal")),
    ("house", ("house", "garage", "edm")),
    ("hiphop", ("phonk", "phonky")),
    ("country", ("country", "bluegrass", "americana", "western", "honky tonk")),
    ("rock", ("rock", "indie", "stoner", "grunge", "alternative", "britpop", "blues")),
    ("metal_punk", ("metal", "punk", "thrash", "shreddings", "shredding", "emo", "screamo")),
    ("pop", ("pop", "kpop", "k pop", "jpop", "j pop", "commercieel", "commercial", "top 40", "hits",
             "electronica", "dance pop", "synthpop")),
    ("songs", ("singer songwriter", "acoustic", "ballad", "ballads", "folk", "chanson", "oldies", "movie",
               "soundtrack", "schlager", "levenslied", "nederlandstalig", "unplugged", "live", "piano ballads")),
    ("world", ("world", "fado", "flamenco", "celtic", "bollywood", "arabic", "turkish", "balkan", "indian")),
)
HARD_TECHNO_BPM = 148.0   # a techno track from this tempo on is mixed the hard, fast way

# How a style's tracks are played (planner.mix_points asks play_rule):
#   club: mixed out on a phrase near the phase's play target (DJ edit length)
#   song: played up to its analysed outro, then mixed (the whole song, a DJ's mix out)
#   full: played to its real ending (natural_ending), then a segue: no phrase cut
PLAY_RULES = {
    "house": "club", "disco": "club", "techno": "club", "hard_techno": "club", "trance": "club", "hiphop": "club",
    "dnb": "club", "afro": "club", "latin_club": "club", "pop": "club", "downtempo": "club", "other": "club",
    "funk_soul": "song", "reggae": "song",
    "rock": "full", "metal_punk": "full", "country": "full", "latin_live": "full", "ambient": "full",
    "jazz": "full", "classical": "full", "songs": "full", "world": "full",
}
# The clean style: downtempo (trip hop, neo soul, live grooves) and funk/soul play out and segue, like jazz. Their grids
# are not steady enough to beat-match the way a clean set blends everything (renders flammed 19-86 ms, a soul evening
# opened with a bare cut, 2026-12-26).
CLEAN_PLAY_RULES = {**PLAY_RULES, "downtempo": "full", "funk_soul": "full"}
# Styles with a floating tempo (live players, rubato): never beat-matched, also not
# when a club track comes in or goes out next to them.
FLOATING = tuple(s for s, rule in PLAY_RULES.items() if rule == "full")
CLEAN_FLOATING = tuple(s for s, rule in CLEAN_PLAY_RULES.items() if rule == "full")
# A segue per full-song style: (most seconds of crossfade over a fade-out, seconds
# of gap after a hard ending). Classical never crossfades: a pause between pieces.
SEGUE = {
    "classical": (0.0, 2.5), "jazz": (4.0, 1.5), "ambient": (20.0, 0.0), "songs": (5.0, 1.0), "downtempo": (8.0, 0.8), "funk_soul": (8.0, 0.8),
    "world": (5.0, 1.0), "country": (4.0, 0.8), "rock": (3.0, 0.5), "metal_punk": (1.5, 0.3),
    "latin_live": (4.0, 0.8),
}
DEFAULT_SEGUE = (4.0, 1.0)
MEASURED_FADE_OVERLAP = 8.0   # a measured fade-out (endings.json) crossfades over up to this many seconds of its fall

# ── segue tails ──────────────────────────────────────────────────────────
# The listener (2026-12-25, rock night): "for rock that kind of gap could work, but you are going to have to distort the
# last piece of sound of one track and blend it, effect wise, into the other, like some of the pros do". A full song
# with a hard ending leaves through an effect that rings on under the next song (dj_engine.js segueTailOpen): an
# echo out (a tempo-synced feedback echo on its last bars; the dry song plays to its real end, the repeats ring on
# and thin out under the next intro; gritty: each repeat soft-clipped a little more), a reverb out (the room
# swallows the last hit), and now and then the plain gap for contrast. Picked per pair, stable for the pair (a
# re-plan keeps it), spread over the flavours (segue_tail). Only between two songs of a tail style: a piece of
# classical or jazz keeps its breath; a fade-out keeps its crossfade (planner: overlap).
TAIL_FLAVOURS = {
    "rock": (("echo", True), ("reverb", False), ("echo", False), (None, False), ("echo", True)),
    "metal_punk": (("echo", True), ("echo", True), ("reverb", False), (None, False)),
    "country": (("echo", False), ("reverb", False), (None, False)),
    "latin_live": (("echo", False), (None, False), ("reverb", False)),
    "songs": (("echo", False), ("reverb", False), (None, False)),
    "world": (("echo", False), (None, False), ("reverb", False)),
    "downtempo": (("reverb", False), ("echo", False), (None, False), ("reverb", False)),   # a room, never grit
    "funk_soul": (("reverb", False), (None, False), ("echo", False), ("reverb", False)),
}
TAIL_SECONDS = {"echo": 3.0, "reverb": 3.5}   # the ring-out under the next song
TAIL_DELAY_BEATS = 0.75                        # a dotted eighth at the song's tempo: the echo runs with the song, off its beats
TAIL_GAP_S = 0.2                               # the gap after the ending with a tail: the tail bridges it


def segue_tail(out_style, in_style, out_id, in_id):
    """The tail of a full song's segue into the next: {"kind": "echo"|"reverb", "seconds", "delay_beats", "grit"},
    None for the plain gap (also for every pair outside TAIL_FLAVOURS)."""
    flavours = TAIL_FLAVOURS.get(out_style)
    if not flavours or in_style not in TAIL_FLAVOURS:
        return None
    kind, grit = flavours[zlib.crc32(f"{out_id}:{in_id}".encode()) % len(flavours)]
    if kind is None:
        return None
    return {"kind": kind, "seconds": TAIL_SECONDS[kind], "delay_beats": TAIL_DELAY_BEATS, "grit": bool(grit)}


# A club style whose tracks a DJ plays shorter than the phase's play target: hip hop
# DJs play a track's best verse and hook (1-2 minutes at a party), not the whole song.
PLAY_SCALE = {"hiphop": 0.45}
# The clean style (the listener 2026-12-25: "let hip hop play out more so you at least get the total sections of lyrics
# in"): a verse and its hook before the record leaves (planner._mix_points)
CLEAN_PLAY_SCALE = {"hiphop": 0.75}


def play_scale(style):
    """How much of the phase's play target a track of this style gets (1.0: all)."""
    return (CLEAN_PLAY_SCALE if clean_set() else PLAY_SCALE).get(style, 1.0)


def play_rule(style):
    """'club', 'song' or 'full' (PLAY_RULES, in a clean set CLEAN_PLAY_RULES); unknown styles play club-style."""
    return (CLEAN_PLAY_RULES if clean_set() else PLAY_RULES).get(style, "club")


def floating():
    """The styles with a floating tempo in the style that plays (FLOATING, in a clean set CLEAN_FLOATING)."""
    return CLEAN_FLOATING if clean_set() else FLOATING


def segue_params(style):
    return SEGUE.get(style, DEFAULT_SEGUE)


# ── natural endings ─────────────────────────────────────────────────────
SOUND_LEVEL = 0.05      # bar energy (1.0 = the track's loud level) under this is silence
FULL_LEVEL = 0.6        # ... from this on the track is still going
FADE_MIN_BARS = 3       # a fall from full to silence over at least this many bars is a fade-out


def _energy_downbeats(track):
    """The analysed downbeats when bar_energy has one value per downbeat (it is built
    that way), else None. Old analyses have uneven downbeats: there the n-th energy
    value is NOT at mix_in + n bars, so a lookup by time must go through them."""
    downs = track.get("downbeats")
    if downs is None and track.get("downbeats_json"):
        try:
            downs = track["downbeats"] = json.loads(track["downbeats_json"])
        except (TypeError, ValueError):
            downs = track["downbeats"] = []
    energy = track.get("bar_energy") or []
    if downs and len(downs) == len(energy):
        return downs
    return None


def bar_index(track, t):
    """Index into bar_energy of the bar that holds time `t` (nearest bar start)."""
    downs = _energy_downbeats(track)
    if downs:
        i = bisect.bisect_left(downs, t)
        if i > 0 and (i == len(downs) or t - downs[i - 1] < downs[i] - t):
            i -= 1
        return max(0, min(i, len(downs) - 1))
    bar = float(track.get("bar_seconds") or 0.0)
    if bar <= 0:
        return 0
    return int(round((t - float(track.get("mix_in") or 0.0)) / bar))


def phrase_anchor(track, every=8):
    """Bar index the track's phrase grid runs from: of the analysed phrase starts, the earliest one in the
    residue class (mod `every` bars) that holds the most of them. The first listed phrase is often the mix-in
    itself, a bar or two off the grid the verses and hooks run on (hip hop 1645: 0.2 s, then 2.8 + n * 8 bars).
    Remembered on the track."""
    key = ("_phrase_anchor", every)
    if key in track:
        return track[key]
    ks = [bar_index(track, float(p)) for p in track.get("phrases") or []]
    if not ks:
        anchor = bar_index(track, float(track.get("mix_in") or 0.0))
    else:
        counts = {}
        for k in ks:
            counts[k % every] = counts.get(k % every, 0) + 1
        best = max(counts.values())
        anchor = min(k for k in ks if counts[k % every] == best)
    track[key] = anchor
    return anchor


def bar_time(track, k):
    """Start time of bar_energy[k] (k may be one past the end: the end of the last bar)."""
    downs = _energy_downbeats(track)
    bar = float(track.get("bar_seconds") or 0.0)
    if downs:
        if k < len(downs):
            return float(downs[max(0, k)])
        return float(downs[-1]) + (k - len(downs) + 1) * bar
    return float(track.get("mix_in") or 0.0) + k * bar


def natural_ending(track):
    """(fade_start, sound_end, kind) in seconds from the track's bar energy:
    kind 'fade' when the energy falls from FULL_LEVEL to silence over
    FADE_MIN_BARS or more (fade_start: the first bar of the fall), 'hard' when it
    stops within a bar or two (fade_start == sound_end). Without bar energy: the
    duration, 'hard'."""
    duration = float(track.get("duration") or 0.0)
    measured = track.get("ending")
    if isinstance(measured, dict) and measured.get("sound_end"):
        # measured from the audio itself (planner.attach_endings: endings.json next to the DJ store, made by
        # tools/dj_endings): the beat grid often stops seconds before the song does (161 rock records, 2026-12-25:
        # median 1.2 s early, one in ten over 8 s; a fade-out's start up to 13 s off), and a crossfade or an echo
        # tail placed on the grid's end lands over music
        end = float(measured["sound_end"])
        if duration:
            end = min(end, duration)
        # a measured fade-out: the crossfade may start where the song is clearly fading (6 dB down, "down6"), not
        # at its last audible second; the job marks a fall under 6 s as a hard ending with a ring-out
        fade = min(end, float(measured.get("down6") or measured.get("fade_start") or end))
        if measured.get("kind") == "fade" and end - fade >= 0.5:
            return fade, end, "fade"
        return end, end, "hard"
    energy = list(track.get("bar_energy") or [])
    bar = float(track.get("bar_seconds") or 0.0)
    start = float(track.get("mix_in") or 0.0)
    if not energy or bar <= 0:
        return duration, duration, "hard"
    loud = [k for k, e in enumerate(energy) if e >= SOUND_LEVEL]
    if not loud:
        return duration, duration, "hard"
    last = loud[-1]
    sound_end = min(duration, bar_time(track, last + 1)) if duration else bar_time(track, last + 1)
    full = [k for k in range(last + 1) if energy[k] >= FULL_LEVEL]
    if not full:
        return sound_end, sound_end, "hard"
    k0 = full[-1]
    fall = energy[k0:last + 1]
    falling = sum(1 for a, b in zip(fall, fall[1:]) if b <= a + 0.05) >= 0.7 * max(1, len(fall) - 1)
    if last - k0 >= FADE_MIN_BARS and falling:
        return bar_time(track, k0 + 1), sound_end, "fade"
    return sound_end, sound_end, "hard"


def segue_point(track, style):
    """(mix_out, overlap_seconds, gap_seconds) for a full-song track: the overlap
    runs over the fade-out (at most the style's), else a gap after the ending."""
    fade_start, sound_end, kind = natural_ending(track)
    max_overlap, gap = segue_params(style)
    measured = isinstance(track.get("ending"), dict)
    if kind == "fade" and max_overlap > 0 and measured:
        # a measured fade-out (endings.json): the next song comes in while this one is still heard, over up to
        # MEASURED_FADE_OVERLAP seconds of the fall (the style's few seconds suited the grid's guess of a fade)
        max_overlap = max(max_overlap, MEASURED_FADE_OVERLAP)
    overlap = min(max_overlap, sound_end - fade_start) if kind == "fade" else 0.0
    if overlap < 0.5:
        return sound_end, 0.0, gap
    if measured:
        # the crossfade starts where the song is 6 dB down (natural_ending) and runs over the next seconds of
        # its fall; what is left of the fall after that is under the next song anyway
        return fade_start, round(overlap, 2), 0.0
    return sound_end - overlap, round(overlap, 2), 0.0


# "Work: I. Allegro", "Work - 2. Adagio", "Work, Op. 27: III. Presto": the text before
# the movement number names the work.
_MOVEMENT = re.compile(r"\s*[:,\u2013-]\s*(?:[ivx]{1,4}|\d{1,2})\s*[.)]\s", re.IGNORECASE)


def same_work(title_a, title_b):
    """True when two classical titles look like movements of one work (the same
    text before the movement number): a set keeps those together and in order.
    For track order (the set-flow part of the planner)."""
    def work(title):
        t = str(title or "").lower()
        m = _MOVEMENT.search(t)
        return re.sub(r"[^a-z0-9]+", " ", t[:m.start()]).strip() if m else ""
    a, b = work(title_a), work(title_b)
    return bool(a) and len(a) >= 6 and a == b


# ── whole DJ sets are not tracks ────────────────────────────────────────
# A recorded DJ set or mixtape in the library (the folder "Setjes in de mix": a 2-hour
# Awakenings set, a Thunderdome megamix, a 13-minute live set) must never be played
# as one "track" inside a set. Left out of the pool by length, or by a name that says
# it is a mix. "Original Mix" / "Extended Mix" are tracks: the words below never match them.
MAX_POOL_TRACK_SECONDS = 20 * 60
MIX_PLAYLIST_WORDS = ("setjes", "sets", "dj sets", "live sets", "liveset", "livesets", "mixes", "dj mixes",
                      "mixtape", "mixtapes", "podcast", "podcasts", "radio show", "radio shows")
MIX_TITLE_WORDS = ("liveset", "live set", "dj set", "djset", "mixtape", "megamix", "continuous mix", "mixed by",
                   "mix by", "full set", "boiler room", "essential mix", "podcast", "radio show", "playlist")


def is_dj_mix(title=None, playlist=None, duration=None, relpath=None):
    """True for a recorded DJ set or mixtape: longer than MAX_POOL_TRACK_SECONDS, in a
    playlist (or folder) named like a set collection, or titled like a set."""
    if duration and float(duration) > MAX_POOL_TRACK_SECONDS:
        return True
    folder = str(relpath or "").split("/")[0] if "/" in str(relpath or "") else ""
    for name in (playlist, folder):
        text = _words(name)
        if any(f" {w} " in text for w in MIX_PLAYLIST_WORDS):
            return True
    text = _words(title) + _words(str(relpath or "").rsplit("/", 1)[-1].rsplit(".", 1)[0])
    return any(f" {w} " in text for w in MIX_TITLE_WORDS)


def _words(name):
    text = str(name or "").lower().replace("_", " ")
    text = re.sub(r"hip[\s-]*hop", "hiphop", text)
    text = re.sub(r"lo[\s-]*fi", "lofi", text)
    text = re.sub(r"r\s*&\s*b|r\s*n\s*b", "rnb", text)
    text = re.sub(r"drum\s*(?:&|and|n)\s*bass", "dnb", text)
    text = re.sub(r"\bk[\s-]*pop\b", "kpop", text)
    text = re.sub(r"\bj[\s-]*pop\b", "jpop", text)
    text = re.sub(r"\bsinger[\s/-]*songwriter\b", "singer songwriter", text)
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
CUT_ORDER = ("hard_techno", "hiphop", "latin_club", "reggae", "dnb", "pop", "funk_soul", "disco", "afro", "other",
             "techno", "downtempo", "trance", "house")


def pair_style(out_style, in_style, hard=False):
    """The style a transition from out_style into in_style is mixed in.

    A floating-tempo style on either side (FLOATING: classical, jazz, rock, ...)
    decides, so nothing is beat-matched into or out of it; two of them: the
    gentler one (the longer pause). Else a hard phase (planner.mark_hard_phases)
    is mixed the hard techno way; outside one, only two hard tracks are: one hard
    track next to another style is mixed as techno. Otherwise the more
    cut-minded style decides; an unknown playlist follows the known side."""
    styles = [s if s in STYLES else "other" for s in (out_style, in_style)]
    free = [s for s in styles if s in floating()]
    if free:
        return max(free, key=lambda s: (segue_params(s)[1], -segue_params(s)[0]))
    if hard:
        return "hard_techno"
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
    breakdown: tuple = ()  # moves over the beatless parts (drop_in, breakdown_swap), only where they exist


# Bars: 1 for a cut, spinback, brake, scratch-in or reverb wash (the change is on one
# downbeat); 2 for an echo throw (its tail runs into the incoming); 4 for the long echo-out.
# Over the beatless parts (critic.breakdown_spots; app/docs/dj-rulebook.md section 9):
# a drop-in (the incoming starts on its drop where the outgoing's breakdown would drop)
# and a breakdown swap (breakdown into breakdown, 4 bars; 2 in hard techno). Techno,
# house, trance and EDM DJs use them a lot; drum and bass the drop-in.
BREAKDOWN_4 = (_m("drop_in", 1, keys=ALL_KEYS, unless=("calm",)), _m("breakdown_swap", 4, keys=("ok", "near")))
BREAKDOWN_2 = (_m("drop_in", 1, keys=ALL_KEYS), _m("breakdown_swap", 2, keys=("ok", "near")))
BREAKDOWN_DROP = (_m("drop_in", 1, keys=ALL_KEYS),)
BREAKDOWN_PLACE = 1       # they join the style's order at this place (the critic decides from there) ...
BREAKDOWN_LEAD = 0.25     # ... and lead this share of the time when one can be placed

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
    ), breakdown=BREAKDOWN_4, lengths=(8, 64)),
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
    ), breakdown=BREAKDOWN_4, lengths=(8, 64)),
    # Hard / industrial techno, hardcore: fast. Chops and 8-bar swaps on matched beats,
    # hard cuts on the phrase; a clash hardly shows in a chop (no long overlap).
    "hard_techno": Style("hard_techno", (
        _m("chop", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
        _m("bass_swap", 8, min_conf=LOW_CONF),
        _m("cut", 1, keys=ALL_KEYS),
        _m("chop", 16),
    ), fallbacks=(
        _m("cut", 1), _m("echo_throw", 2), _m("reverb_wash", 1),
    ), breakdown=BREAKDOWN_2, lengths=(8, 16)),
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
    ), breakdown=BREAKDOWN_4, lengths=(16, 64)),
    # Hip hop, RnB: short. A quick 8-bar swap where tempos match, cuts on the one,
    # scratches, spinbacks and echo throws as the native moves.
    "hiphop": Style("hiphop", (
        # short: a 4-bar blend or swap on the one, or a cut into the next verse or hook;
        # rapper over rapper is the worst sin (the critic counts vocal over vocal bars)
        _m("blend", 4, keys=("ok",)),
        _m("bass_swap", 4),
        _m("cut", 1, keys=ALL_KEYS),
        _m("bass_swap", 8),
        _m("filter", 8, keys=ALL_KEYS),
        _m("loop_bass", 8),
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
    ), breakdown=BREAKDOWN_DROP, lengths=(8, 32)),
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
    # Funk and soul: short blends and cuts on the phrase; the song plays to its outro.
    "funk_soul": Style("funk_soul", (
        _m("bass_swap", 8),
        _m("blend", 8, keys=("ok",)),
        _m("filter", 8, keys=ALL_KEYS),
        _m("cut", 1),
    ), fallbacks=(
        _m("echo_throw", 2), _m("spinback", 1, unless=("calm",), lead=("energy_up",)), _m("cut", 1),
    ), lengths=(8, 16), variety=0.3),
    # Afrobeats, amapiano: longer blends; the log drum is the bass, so one at a time
    # (bass swaps first, a plain blend only in calm phases).
    "afro": Style("afro", (
        _m("bass_swap", 32),
        _m("bass_swap", 16),
        _m("blend", 32, when=("calm",)),
        _m("filter", 16, keys=ALL_KEYS),
        _m("loop_bass", 16),
        _m("blend", 16, keys=("ok",)),
        _m("bass_swap", 8, keys=ALL_KEYS),
    ), fallbacks=(
        _m("echo_throw", 2), _m("reverb_wash", 1), _m("cut", 1),
    ), lengths=(16, 64)),
    # Reggaeton, dembow, Latin trap (about 90-100 BPM): 8-16 bar blends, quick cuts
    # on the phrase, rewinds into a lift.
    "latin_club": Style("latin_club", (
        _m("bass_swap", 16),
        _m("blend", 8, keys=("ok",)),
        _m("bass_swap", 8, keys=ALL_KEYS),
        _m("filter", 8, keys=ALL_KEYS),
        _m("cut", 1),
    ), fallbacks=(
        _m("echo_throw", 2), _m("spinback", 1, unless=("calm",), lead=("energy_up",)), _m("cut", 1),
    ), accents=(
        (_m("spinback", 1, when=("energy_up",), unless=("calm",)), 0.15),
        (_m("cut", 1, when=("peak",)), 0.15),
    ), lengths=(8, 16), variety=0.3),
    # Reggae and dancehall, selector style: tunes on one riddim juggled with short
    # swaps, cuts, pull-ups (a rewind) and dub echoes.
    "reggae": Style("reggae", (
        _m("bass_swap", 8),
        _m("cut", 1),
        _m("blend", 8, keys=("ok",)),
    ), fallbacks=(
        _m("echo_throw", 2), _m("spinback", 1, unless=("calm",), lead=("energy_up",)), _m("cut", 1),
    ), accents=(
        (_m("spinback", 1, unless=("calm",)), 0.2),
        (_m("echo_throw", 2), 0.15),
    ), lengths=(8, 16), variety=0.4),
    # Full-song styles (PLAY_RULES "full"): rock, metal and punk, country, Latin live
    # (salsa, bachata), jazz, classical, songs, world, ambient. Live drums and rubato:
    # no beat matching. The song plays to its real end, then a segue (a crossfade over
    # its fade-out or a short gap, SEGUE); a club track going into one leaves on an
    # echo throw or reverb wash. Modern country-pop on steady drums may blend 8 bars.
    "rock": Style("rock", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "metal_punk": Style("metal_punk", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "country": Style("country", (_m("blend", 8, keys=("ok",), max_gap=2.0, min_conf=0.8, when=("same_style",)),), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "latin_live": Style("latin_live", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "jazz": Style("jazz", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "classical": Style("classical", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "songs": Style("songs", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "world": Style("world", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    "ambient": Style("ambient", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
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
# segue: {"gap_seconds": .., "overlap_seconds": ..} comes from the track (segue_point).


def _ordered(moves, sit):
    ok = [m for m in moves if m.allowed(sit)]
    # stable: the moves a tag asks for lead, in their own order; the rest keep theirs
    return [m for m in ok if set(m.lead) & sit.tags] + [m for m in ok if not set(m.lead) & sit.tags]


def style_of(name):
    book = CLEAN_RULEBOOK if clean_set() else RULEBOOK
    return book.get(name) or book["other"]


def moves(style, sit):
    """The style's moves allowed in this situation, best first: [(technique, bars)]."""
    return [(m.technique, m.bars) for m in _ordered(style_of(style).moves, sit)]


def breakdown_moves(style, sit):
    """Moves over beatless parts the style uses, best first: [(technique, bars)]."""
    return [(m.technique, m.bars) for m in _ordered(style_of(style).breakdown, sit)]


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
    found |= {t for t, _ in breakdown_moves(style, sit)}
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


def tags_for(phase_energy=None, energy_step=None, room_bars=None, intro_bars=None, gap=None, direct=None,
             from_club=None, same_style=None):
    """The Situation tags from the planner's numbers (None: unknown, no tag).
    from_club: the outgoing track does not play to its end (its play rule is not
    'full'); same_style: both tracks have the same style."""
    tags = set()
    if from_club:
        tags.add("from_club")
    if same_style:
        tags.add("same_style")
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


# ── learned from pro sets ───────────────────────────────────────────────
# Measured 2026-12-20 on recorded sets (method, numbers and doubts:
# app/docs/dj-pro-reference.md). Only the knowledge lives here, never audio or
# per-set data. Shares are of measured transitions; minutes are how long one track
# is heard (from the end of one mix to the end of the next).
PRO = {
    # hardcore: Thunderdome 25 years mix (DJ Promo), 55 min, 38 tracks found, 21 transitions measured
    "hardcore": {"tracks_per_hour": 40, "play_minutes": (0.6, 1.0, 1.4), "mix_bars": (1, 1, 17),
                 "cut": 0.52, "bass_swap": 0.33, "filter": 0.10, "blend": 0.05, "breakdown": 0.29,
                 "swap_on_phrase": 0.73, "downbeat_kept": 0.76, "tempo_gap_over_3pct": 0.56},
    # industrial techno: Brutalismus 3000 reworked live set, 13 min, 5 transitions (few: a hint, not a rule)
    "industrial": {"tracks_per_hour": 23, "play_minutes": (1.0, 1.7, 3.2), "mix_bars": (1, 1, 9),
                   "cut": 0.6, "bass_swap": 0.4, "breakdown": 0.6, "downbeat_kept": 1.0, "tempo_gap_over_3pct": 0.25},
    # techno: DJ Rush live at Awakenings 2018, 102 min at 134.3-134.8 BPM, 31 changes found (a lower
    # bound: long stretches hide changes), 19 measured. One DJ, known for fast Chicago-style cutting.
    "techno": {"tracks_per_hour": 18, "play_minutes": (0.6, 1.9, 4.6), "mix_bars": (1, 2, 17),
               "cut": 0.47, "bass_swap": 0.21, "filter": 0.16, "blend": 0.16, "breakdown": 0.27,
               "long_mix_17_32": 0.26, "mix_end_on_phrase": 0.69, "downbeat_kept": 0.89, "tempo_gap_over_3pct": 0.0},
}
# Beat-match tightness heard in the pro overlaps: the kick attacks in a mix are
# spread no more than in either track alone plus about 3 ms (RMS: techno 5.3 against
# 4.4 ms, hardcore 7.0 against 6.3), and no flam shows in 14 of 17 measured overlaps
# (the measurement resolves 3 ms; the three were 27-35 ms, layered or loose).
# The player's target: under this many ms heard offset between the two kicks.
PRO_KICK_SPREAD_MS = 3.0
BEAT_MATCH_TARGET_MS = 5.0
# Hard techno and hardcore DJs make a tempo step above this by a cut on the one,
# not by bending one track to the other (56% of the hardcore steps were over 3%).
# Not applied to the moves yet: the set-flow search still counts a cut as unmatched
# and would then trade the hottest peak tracks for close tempos (see the reference).
HARD_MATCH_GAP = LONG_GAP
# Share of hard-techno transitions where a cut on the phrase leads even though a
# beat-matched move fits (pros: half of the hardcore mixes; kept lower because a
# planned cut cannot yet hear the drop it lands on).
HARD_CUT_SHARE = 0.3


HARD_SPINBACK_SHARE = 0.04   # share of hard transitions led by a spinback (M setstats 1: ~2 an hour at 40-48 mixes)


def _pro_hard_techno(style):
    # long bass swaps: a third of the hardcore mixes and 40% of the industrial ones run
    # 9-33 bars, most of them over a breakdown of one of the two tracks
    # HOOK(B2): the long swap also at the peak (Thunderdome: 17+ bars in a third of the mixes, M setstats 4;
    # planner.LENGTH_SHARES pulls it in only where the measured share asks for it), and the hardcore spinback
    # ~2/h (M setstats 1: spinback-like 2.2/h, ends on a phrase start at a kick stop)
    moves = style.moves + (_m("bass_swap", 16, min_conf=LOW_CONF), _m("bass_swap", 32, min_conf=LOW_CONF))
    accents = style.accents + ((_m("cut", 1, unless=("calm",)), HARD_CUT_SHARE),
                               (_m("spinback", 1, unless=("calm",)), HARD_SPINBACK_SHARE))
    return replace(style, moves=moves, accents=accents, lengths=(8, 32))


RULEBOOK["hard_techno"] = _pro_hard_techno(RULEBOOK["hard_techno"])

# Techno at the peak: the pro cut on the one about half the time and otherwise blended
# long (a quarter of the mixes 17-32 bars, few of 5-8). A cut on the phrase leads this
# share of peak transitions; outside the peak techno keeps its long blends only.
TECHNO_PEAK_CUT_SHARE = 0.25
RULEBOOK["techno"] = replace(RULEBOOK["techno"], accents=RULEBOOK["techno"].accents + (
    (_m("cut", 1, when=("peak",)), TECHNO_PEAK_CUT_SHARE),))


# ── the clean style's own rules (DJ_SET_STYLE=clean) ─────────────────────
# No planned cut (v8, the listener 2026-12-23: a DJ's hard cut "just cut away the music"): the measured pro shares
# above stay as data and as the show style's targets. A cut only where it lands (HARD_SWITCHES), else an effect exit.
CLEAN_HARD_CUT_SHARE = 0.0           # show: HARD_CUT_SHARE
CLEAN_TECHNO_PEAK_CUT_SHARE = 0.0    # show: TECHNO_PEAK_CUT_SHARE; the peak keeps its blends
CLEAN_RULEBOOK = {
    **RULEBOOK,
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
    ), fallbacks=(
        _m("echo_throw", 2), _m("reverb_wash", 1), _m("echo_out", 4), _m("cut", 1),
    ), breakdown=BREAKDOWN_4, lengths=(8, 64)),
    # Hard / industrial techno, hardcore: fast. Tight 8-bar bass swaps on matched beats, a bass
    # loop or groove loop under the swap, a filter where the keys clash, a chop now and then (CHOP_HOUR_MAX); a cut only where it lands (v8:
    # HARD_SWITCHES), else an echo throw or reverb wash out.
    "hard_techno": Style("hard_techno", (
        _m("bass_swap", 8, min_conf=LOW_CONF),
        _m("loop_bass", 8),
        _m("filter", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
        _m("loop_blend", 16),
        _m("chop", 8, keys=ALL_KEYS, min_conf=LOW_CONF),
    ), fallbacks=(
        _m("echo_throw", 2), _m("reverb_wash", 1), _m("spinback", 1, unless=("calm",)), _m("echo_out", 4),
        _m("cut", 1),
    ), breakdown=BREAKDOWN_2, lengths=(8, 16)),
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
        _m("reverb_wash", 1), _m("echo_throw", 2), _m("echo_out", 4), _m("cut", 1),
    ), breakdown=BREAKDOWN_4, lengths=(16, 64)),
    # Downtempo (PLAY_RULES "full" since 2026-12-26): the song plays out, a segue over its measured ending; out of a club
    # record an echo throw or a reverb wash, never beat-matched (its grids flammed 26-86 ms).
    "downtempo": Style("downtempo", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
    # Funk and soul (PLAY_RULES "full" since 2026-12-26, like downtempo): the song plays out, a segue over its measured
    # ending; out of a club record an echo throw or a reverb wash, never beat-matched (live drums).
    "funk_soul": Style("funk_soul", (), fallbacks=(
        _m("echo_throw", 2, when=("from_club",), lead=("from_club",)),
        _m("reverb_wash", 1, when=("from_club",)),
        _m("segue", 0, unless=("from_club",)),
        _m("cut", 1),
    ), lengths=(8, 16)),
}


def _clean_hard_techno(style):
    """_pro_hard_techno for the clean style: the long swaps, the chop last (rare, CHOP_HOUR_MAX), and no cut accent."""
    chops = tuple(m for m in style.moves if m.technique == "chop")
    moves = (tuple(m for m in style.moves if m.technique != "chop")
             + (_m("bass_swap", 16, min_conf=LOW_CONF), _m("bass_swap", 32, min_conf=LOW_CONF)) + chops)
    accents = style.accents + (((_m("cut", 1, unless=("calm",)), CLEAN_HARD_CUT_SHARE),) if CLEAN_HARD_CUT_SHARE else ()) + (
        (_m("spinback", 1, unless=("calm",)), HARD_SPINBACK_SHARE),)
    return replace(style, moves=moves, accents=accents, lengths=(8, 32))


CLEAN_RULEBOOK["hard_techno"] = _clean_hard_techno(CLEAN_RULEBOOK["hard_techno"])
if CLEAN_TECHNO_PEAK_CUT_SHARE:
    CLEAN_RULEBOOK["techno"] = replace(CLEAN_RULEBOOK["techno"], accents=CLEAN_RULEBOOK["techno"].accents + (
        (_m("cut", 1, when=("peak",)), CLEAN_TECHNO_PEAK_CUT_SHARE),))


def pro_reference(style):
    """The measured pro numbers for a style ('hardcore', 'industrial', 'techno'), or None."""
    return PRO.get(style)
