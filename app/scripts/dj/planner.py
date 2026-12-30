"""The Resident DJ's set planner: a description of the evening in, an ordered,
mixable set out.

1. **Event:** the text becomes phases (minutes, target energy 0..1, BPM range,
   playlists to draw from, what to avoid). An OpenAI-compatible LLM does this
   when one is configured (see llm_config); otherwise, or when its answer
   is unusable, a keyword reader does a simpler job (an energy shape from the
   words, 'X then Y' as phases in that order). Either way the result is
   checked and clamped, so a bad answer cannot produce a broken plan, and a
   phase without a BPM range gets one from what its playlists play.
2. **Pool:** analysed tracks with their playlist (the player's folder
   playlists), an energy score 0..1 ranked across the library, mix points, a
   working tempo (an octave error of the analysis read at its playlist's
   tempo) and, judged lazily where a mix would run, how regular the beats are.
3. **Order:** the set is planned as a path, the way a DJ does: a small beam
   search over the phases scores the candidates on phase fit (playlist,
   energy, BPM, a tempo that rides with the phases), how they follow the
   previous track (tempo steps of 1-3 %, harmonic Camelot moves, no tempo
   wobble), whether the transition can be beat-matched (choose_transition is
   asked for the best candidates), how the two records sound next to each
   other (an experiment, off by default: sound.py), what the learner knows
   (pair and track scores; skips weigh more than plays, and a skipped track
   does not open the set), and variety (no artist twice in a row of six). A
   phase stays in its
   playlists while any are left (a close genre may step in where none of them
   mixes any more). The peak's hottest tracks are kept for the peak. The
   result is polished as a whole (swaps, moves, trades: refine_path); liked
   pairs are put back in order.
4. **Transitions:** length and technique per pair from tempo gap, key, grid
   confidence and the room the outro/intro leave (to the last beat; a long
   blend may start on an earlier phrase). A beat-matched mix also needs regular
   beats over the whole mix in both tracks (no extra beats, at most one hole):
   else the incoming starts on a clean later phrase of its intro, or the mix is
   an echo out or a cut. A loop technique (loop_blend, loop_bass) loops the
   outgoing's last groove bars before the mix and mixes over the loop; it leads
   when the outgoing drops into a breakdown at the mix start. The learner can
   tip the choice, and now and then explores a different technique on purpose.

The output format is the contract the DJ view plays (see /api/dj/plan).
"""

import bisect
import collections
import json
import math
import os
import random
import re
import sqlite3
import sys
import time
import uuid

import numpy as np

from . import critic
from . import levels
from . import occasions
from . import rulebook
from . import setflow
from . import sound
from . import skills, vibes
from . import taste
from . import perform
from . import tricks as dj_tricks
from .analysis import ANALYSIS_VERSION, camelot_compatible

DEFAULT_MINUTES = 60
MAX_MINUTES = 8 * 60
BEAM_WIDTH = 6
EXPAND = 10
MAX_TRACK_SECONDS = 6 * 60         # a long track is mixed out at a phrase near this point
MIN_MIX_SECONDS = 60             # shorter than this between mix-in and mix-out: left out of sets
# A DJ seldom plays a track whole: he lets it play through its first main part,
# then leaves on a phrase, best where the track drops back into a breakdown.
PLAY_CALM_SECONDS = 5 * 60         # how long a track plays in a calm phase (energy 0)...
PLAY_PEAK_SECONDS = 3 * 60         # ...and at the peak (energy 1); in between, linear
PLAY_NEUTRAL_SECONDS = 4 * 60      # no phase known
MIN_PLAY_SECONDS = 150             # never mixed out before this, from where it started
MAIN_BARS = 32                     # nor before this many bars after its intro: the first main part
BREAKDOWN_DROP = 0.75              # the next 8 bars under this share of the last 16: a breakdown starts
JUST_DROPPED = 0.8                 # what a mix-out under 8 bars after a drop (or re-entry) costs
# Hard / industrial techno is mixed fast: short plays, chops (cutting back and forth
# between the two beat-matched tracks on the bar), cuts on the phrase, short swaps.
HARD_WORDS = rulebook.HARD_WORDS        # the words live in the rulebook (whole words only)
PLAY_HARD_CALM_SECONDS = 120       # a hard phase: about 2 minutes a track...
PLAY_HARD_PEAK_SECONDS = 90        # ...down to 1.5 at its peak
MIN_PLAY_HARD_SECONDS = 70
MAIN_BARS_HARD = 16
ARTIST_GAP = 6
CONFIDENT = 0.7                    # downbeat confidence for the long (32/64-bar) blends
SOME_CONFIDENCE = 0.5              # below this the grid is not trusted for any beat-matched mix
EARLY_BARS = 32                    # a mix may start up to this many bars before mix_out, on a phrase
PREF_WEIGHT = 0.6                  # at most this much fit score from what earlier, similar evenings liked
LEARNED_LENGTHS = (8, 16, 32, 64)  # bar sizes a learned overlap length snaps to
VOCALS = ("any", "less", "more")      # read and kept, not acted on: no vocal analysis yet (event "unsupported")
TECHNIQUES = ("blend", "bass_swap", "filter", "echo_out", "cut", "loop_blend", "loop_bass", "chop",
              "spinback", "brake", "echo_throw", "scratch_in", "reverb_wash", "segue", "breakdown_swap", "drop_in")

PLANS_SCHEMA = """
CREATE TABLE IF NOT EXISTS dj_plans (
    plan_id    TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    request    TEXT NOT NULL,
    plan       TEXT NOT NULL
);
"""


# ── words → playlists ────────────────────────────────────────────────────
_SYNONYMS = {
    "hiphop": {"hiphop", "hip", "hop", "rap", "rnb"}, "rap": {"hiphop", "rap"},
    "dnb": {"dnb", "drum", "bass", "jungle"}, "drum": {"dnb"},
    "techno": {"techno"}, "house": {"house"}, "disco": {"disco", "funky", "funk"},
    "funk": {"funky", "disco"}, "rock": {"rock", "punk", "metal", "indie", "stoner"},
    "trance": {"trance", "euro"}, "garage": {"garage"}, "jazz": {"jazz", "jazzy"},
    "lofi": {"lofi", "downtempo"}, "downtempo": {"downtempo", "chillout"},
    "hardcore": {"hardcore", "harcore", "gabber"}, "gabber": {"gabber"},
    "latin": {"latin", "latino"}, "latino": {"latin", "latino"}, "pop": {"pop", "commercieel"},
    "techno": {"techno", "schranz", "shranz"}, "industrial": {"industrial", "techno", "schranz", "shranz"},
    "schranz": {"schranz", "shranz"}, "shranz": {"schranz", "shranz"},
    "classical": {"classical", "klassiek", "klassieke", "orchestral"}, "klassiek": {"classical", "klassiek", "klassieke"},
    "klassieke": {"classical", "klassiek", "klassieke"}, "orchestral": {"classical", "orchestral"},
    "reggaeton": {"reggaeton", "latin", "latino"}, "salsa": {"salsa", "latin", "latino"},
    "country": {"country"}, "soul": {"soul"}, "reggae": {"reggae"}, "ambient": {"ambient"},
    "afro": {"afro", "afrobeat", "afrobeats"}, "hardstyle": {"hardstyle", "hardcore", "gabber"},
}
# Words that narrow a genre ("deep house", "hard techno"): a playlist whose name says
# them is the first choice, the genre's other playlists only welcome (see match_playlists_tiered).
_QUALIFY = {"hard": {"hard", "zware", "schranz", "shranz", "industrial"}, "zware": {"zware", "hard"},
            "industrial": {"industrial", "zware", "schranz", "shranz"}, "deep": {"deep"}}

# The genre a word names, to tell a playlist's own genre from a word it only shares:
# in "Zware Techno House" the genre is techno, house only describes it.
GENRE_OF = {
    "techno": "techno", "house": "house", "trance": "trance", "euro": "trance", "dnb": "dnb", "jungle": "dnb",
    "hiphop": "hiphop", "rap": "hiphop", "rnb": "hiphop", "disco": "disco", "funk": "disco", "funky": "disco",
    "rock": "rock", "punk": "rock", "metal": "rock", "indie": "rock", "stoner": "rock", "pop": "pop",
    "commercieel": "pop", "gabber": "hardcore", "hardcore": "hardcore", "harcore": "hardcore",
    "garage": "garage", "jazz": "jazz", "jazzy": "jazz", "lofi": "lofi", "downtempo": "downtempo",
    "chillout": "downtempo", "latin": "latin", "latino": "latin", "industrial": "techno", "schranz": "techno",
    "shranz": "techno", "classical": "classical", "klassiek": "classical", "klassieke": "classical",
    "orchestral": "classical", "reggaeton": "latin", "salsa": "latin", "country": "country", "soul": "soul",
    "reggae": "reggae", "ambient": "ambient", "afro": "afro", "hardstyle": "hardcore",
}
# Genres close enough that a playlist of one belongs at a night of the other (disco house at a house party).
RELATED = {"house": {"disco", "garage"}, "disco": {"house", "jazz"}, "jazz": {"disco", "lofi"},
           "lofi": {"downtempo", "jazz"}, "downtempo": {"lofi"}, "garage": {"house"}}


# Words that say nothing about a genre; "chill" is a mood (handled by _CALM), not a playlist.
_STOP = {"a", "an", "and", "the", "to", "of", "on", "in", "at", "for", "with", "then", "up", "it", "is",
         "my", "me", "we", "some", "bit", "start", "end", "set", "music", "songs", "tracks", "night",
         "other", "ish", "s", "chill", "chilled", "minutes", "hours", "hour", "min"}


def _normalise(text):
    return (str(text).lower().replace("hip-hop", "hiphop").replace("hip hop", "hiphop")
            .replace("drum and bass", "dnb").replace("drum & bass", "dnb").replace("d&b", "dnb")
            .replace("lo-fi", "lofi").replace("lo fi", "lofi"))


def _words(text):
    """The words of `text` in order (genre spellings joined: hip-hop -> hiphop, lo-fi -> lofi)."""
    return re.findall(r"[a-z0-9]+", _normalise(text))


def _tokens(text):
    return set(_words(text))


def playlist_genre(name):
    """The genre a playlist name starts with (its first genre word), or None."""
    for word in _words(name):
        if word in GENRE_OF:
            return GENRE_OF[word]
    return None


def match_playlists_tiered(words, playlists):
    """(primary, secondary): playlists whose name shares a whole word (or a synonym)
    with `words`. Primary when the playlist's own genre is one that was asked for
    (or close to it); secondary when the shared word only describes another genre,
    e.g. "house" in "Zware Techno House" when house was asked."""
    text = " ".join(words) if isinstance(words, (list, tuple, set)) else words
    wanted, asked = set(), set()
    for word in _tokens(text):
        if word not in _STOP and not word.isdigit():
            wanted |= _SYNONYMS.get(word, {word})
            if word in GENRE_OF:
                asked.add(GENRE_OF[word])
    near = set(asked)
    for genre in asked:
        near |= RELATED.get(genre, set())
    primary, secondary = [], []
    for name in playlists:
        if not (_tokens(name) - _STOP) & wanted or name in primary or name in secondary:
            continue
        own = playlist_genre(name)
        (primary if not asked or own is None or own in near else secondary).append(name)
    # a playlist of the asked genre itself leads one of a close genre that only shares a
    # synonym ("Jazz classics" before "Disco funky jazzy groove house" when jazz was asked)
    exact = [n for n in primary if playlist_genre(n) in asked]
    if exact and len(exact) < len(primary):
        said = {w for w in _tokens(text) if w in GENRE_OF}
        keep = [n for n in primary if n in exact or _tokens(n) & said]
        secondary = [n for n in primary if n not in keep] + secondary
        primary = keep
    # the most specific match leads: "deep house" asks for the playlists that say deep,
    # the genre's other playlists are welcome (also) but not the first choice
    # (a qualifier is the word right before a genre word: "deep house", "hard techno";
    # "build up hard" says energy, not a playlist)
    qualifiers = set()
    seq = _words(text)
    for word, after in zip(seq, seq[1:]):
        if after in GENRE_OF and word not in _STOP and not word.isdigit() and word not in GENRE_OF:
            qualifiers |= _QUALIFY.get(word, {word})
    if qualifiers and len(primary) > 1:
        hits = {name: len(_tokens(name) & qualifiers) for name in primary}
        best = max(hits.values())
        if best > 0:
            secondary = [n for n in primary if hits[n] < best] + secondary
            primary = [n for n in primary if hits[n] == best]
    return primary, secondary


def match_playlists(words, playlists):
    """Playlists whose name shares a word (or a synonym) with `words`: the ones of
    the asked genre first, then those where the word only describes another genre."""
    primary, secondary = match_playlists_tiered(words, playlists)
    return primary + secondary


# ── event: LLM or keywords, always normalised ───────────────────────────
def _clamp(value, lo, hi, default):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(value):
        return default
    return max(lo, min(hi, value))


def normalize_event(raw, playlists, minutes=None):
    """A checked event: phases that add up to `minutes`, energy 0..1, sane BPM
    ranges, only playlists that exist. Raises ValueError when nothing usable is left.

    A phase's `bpm` of [60, 200] means "not said": plan() narrows it to what the
    phase's playlists play (bpm_bands). `also`: playlists welcome but not the first
    choice. `vocals` is read and kept, but nothing analyses vocals yet, so the
    planner does not act on it; the event lists it under `unsupported`."""
    if not isinstance(raw, dict):
        raise ValueError("event is not an object")
    names = {p.lower(): p for p in playlists}

    def known(items, wish=True):
        """Playlists for the names given; a loose word ("house") is matched, and
        for a wish only on the asked genre's own playlists when there are any."""
        if isinstance(items, str):      # "House" instead of ["House"]: one playlist, not five letters
            items = [items]
        out = []
        for item in items or []:
            if not isinstance(item, str):
                continue
            hit = names.get(item.strip().lower())
            primary, secondary = match_playlists_tiered([item], playlists) if not hit else ([hit], [])
            for name in (primary or secondary if wish else primary + secondary):
                if name not in out:
                    out.append(name)
        return out

    total = int(_clamp(minutes or raw.get("minutes"), 10, MAX_MINUTES, DEFAULT_MINUTES))
    phases = []
    for p in raw.get("phases") or []:
        if not isinstance(p, dict):
            continue
        bpm = p.get("bpm") if isinstance(p.get("bpm"), (list, tuple)) and len(p.get("bpm")) == 2 else [0, 300]
        lo, hi = sorted((_clamp(bpm[0], 50, 220, 60), _clamp(bpm[1], 50, 220, 200)))
        genres = known(p.get("genres"))
        phases.append({
            "name": str(p.get("name") or f"part {len(phases) + 1}")[:40],
            "minutes": _clamp(p.get("minutes"), 1, MAX_MINUTES, 15),
            "energy": round(_clamp(p.get("energy"), 0, 1, 0.5), 2),
            "bpm": [round(lo), round(max(hi, lo + 8))],
            "genres": genres,
            "also": [g for g in known(p.get("also")) if g not in genres],
            "vocals": p.get("vocals") if p.get("vocals") in VOCALS else "any",
        })
    if not phases:
        raise ValueError("no phases")
    scale = total / sum(p["minutes"] for p in phases)
    for p in phases:
        p["minutes"] = round(p["minutes"] * scale, 1)
    event = {"title": str(raw.get("title") or "Tonight")[:80], "minutes": total, "phases": phases,
             "avoid": known(raw.get("avoid"), wish=False), "source": raw.get("source", "llm")}
    return _mark_unsupported(event)


def _mark_unsupported(event):
    """List the wishes the planner reads but cannot act on yet (vocals: no vocal analysis)."""
    asked = any(p.get("vocals", "any") != "any" for p in event["phases"])
    event["unsupported"] = ["vocals"] if asked else []
    return event


def _minutes_from_text(text):
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(hours?|hrs?|h\b|uur)", text)
    if m:
        return float(m.group(1).replace(",", ".")) * 60
    m = re.search(r"(\d+)\s*(minutes?|mins?|m\b)", text)
    return float(m.group(1)) if m else None


_CALM = {"chill", "dinner", "relax", "relaxed", "lounge", "background", "sunday",
         "brunch", "cosy", "cozy", "quiet", "study", "work", "focus", "rustig"}
# Relaxed but not flat: people talk, eat and now and then dance (a mild arc).
_MILD = {"bbq", "barbecue", "barbeque", "garden", "picnic", "afternoon", "borrel", "drinks", "birthday"}
_HOT = {"party", "club", "rave", "peak", "banging", "hard", "dance", "dancing", "wild", "festival", "feest",
        "loco", "crazy", "insane", "mental", "nuts", "bangers", "banger", "raving", "losgaan", "knallen"}
# "go loco", "go crazy", "go off", "full power", "all out": a peak request in so many words
_GO_HARD = r"\b(?:go(?:ing)? (?:loco|crazy|nuts|wild|mental|off|hard|all out)|full (?:power|gas|on)|all out|no warm[- ]?up)\b"
PEAK_START_MINUTES = 120     # a hot request up to this long starts at or near the peak (a short warm-up) ...
PEAK_START_OPENER_MIN = 5    # a peak-start set: the opener and the lift take about this long (E) ...
PEAK_START_LIFT_MIN = 7
SHORT_SET_MINUTES = 60       # ... and so does any dancefloor set this short: no time for a slow arc (E)

# Energy shapes: (phase name, share of the time, energy). The keyword reader picks one from the words.
SHAPES = {
    "arc": [("warm-up", 0.25, 0.35), ("build", 0.25, 0.55), ("peak", 0.35, 0.82), ("cool-down", 0.15, 0.5)],
    "flat-low": [("easy", 0.3, 0.25), ("main", 0.5, 0.32), ("close", 0.2, 0.25)],
    "mild": [("easy", 0.3, 0.3), ("main", 0.5, 0.45), ("close", 0.2, 0.35)],
    "warm-up": [("warm-up", 0.5, 0.3), ("build", 0.5, 0.5)],          # opening for someone else: no peak
    "rising": [("warm-up", 0.3, 0.35), ("build", 0.35, 0.6), ("peak", 0.35, 0.82)],
    "rising-hard": [("warm-up", 0.25, 0.5), ("build", 0.3, 0.72), ("peak", 0.45, 0.95)],
    # a peak request ("go loco", "banging", a 1 h party): one opener, a short build, then the peak to the end;
    # the final energies, no hot shift on top (E: research 5.3, a peak-time slot starts hot)
    "peak-start": [("warm-up", 0.08, 0.68), ("build", 0.12, 0.8), ("peak", 0.8, 0.9)],
    # a short set (an hour or less) with no hot words: no time for a slow arc; a short opener, then the arc's peak
    "short": [("warm-up", 0.1, 0.6), ("build", 0.1, 0.72), ("peak", 0.8, 0.82)],
    # longer hot sets: a short warm-up and build, a long peak, a short close (E)
    "hot-arc": [("warm-up", 0.1, 0.62), ("build", 0.15, 0.76), ("peak", 0.6, 0.9), ("cool-down", 0.15, 0.7)],
    "steady": [("start", 0.25, 0.4), ("main", 0.55, 0.5), ("end", 0.2, 0.4)],       # occasions: a steady level
    "wind-down": [("high", 0.35, 0.8), ("deeper", 0.4, 0.62), ("late", 0.25, 0.45)],  # after-party, sunset
}
# An occasion's arc hint (occasions.TABLE) -> a shape; its energy range then scales the shape.
ARC_SHAPES = {"peak": "arc", "steady": "steady", "rise": "rising", "warm-up": "warm-up", "wind-down": "wind-down"}
_PRE = r"\b(?:pre[- ]?party|preparty|pre[- ]?drinks|indrinken|voorfeest)\b"
_LOW = r"\b(?:keep it (?:low|down|easy|mellow)|low[- ]?key|low energy|background|laid[- ]back|mellow)\b"
_WARM = r"\b(?:warm[- ]?up|warming up|opening|opener)\b"
_BUILD = r"\b(?:build(?:s|ing)?(?: it)? up|build[- ]up|building)\b"
_HARD = r"\b(?:hard|harder|banging|hardcore|intense|peak[- ]time)\b"
_THEN = r"\b(?:and then|then|followed by|after that)\b"
TEMPO_STEP = 0.05                    # "slower" / "faster": the BPM band moves this much
TEMPO_ENERGY = 0.05                  # ... and the energy targets only this much (slower is not calmer)


def pick_shape(text):
    """The energy shape a description asks for (see SHAPES)."""
    low = text.lower()
    words = _tokens(low)
    calm, hot = bool(words & _CALM), bool(words & _HOT)
    if re.search(_BUILD, low) or re.search(_PRE, low):
        return "rising-hard" if re.search(_HARD, low) else "rising"
    if re.search(_WARM, low) and not hot and "peak" not in words:
        return "warm-up"
    if re.search(_LOW, low) or (calm and not hot):
        return "flat-low"
    if words & _MILD and not hot:
        return "mild"
    if (hot and not calm) or re.search(_GO_HARD, low):
        return "hot"            # keyword_event picks peak-start or hot-arc from the length; "start chill": arc
    return "arc"


_SLOWER = r"\b(?:slower|slow(?:er)? (?:it )?down|lower tempo|less bpm|down-?tempo|langzamer)\b"
_FASTER = r"\b(?:faster|speed (?:it )?up|higher tempo|more bpm|up-?tempo|sneller)\b"


def _tempo_wish(text):
    """-1 for slower, +1 for faster, 0 otherwise."""
    low = text.lower()
    if re.search(_SLOWER, low):
        return -1
    if re.search(_FASTER, low):
        return 1
    return 0


def library_bpms(pool):
    """{playlist: [bpm, ...]} for bpm_bands."""
    out = {}
    for t in pool:
        if t.get("playlist") and t.get("bpm"):
            out.setdefault(t["playlist"], []).append(float(work_bpm(t)))
    return out


def _quantile(values, q):
    values = sorted(values)
    if not values:
        return None
    pos = max(0.0, min(1.0, q)) * (len(values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (pos - lo)


def bpm_band(bpms, genres, energy, scale=1.0):
    """A BPM band for a phase from what its playlists actually play: per playlist,
    around the tempo at the phase's energy (a warm-up sits low in the playlist's
    range, a peak high), +-5%, widened up to +-12% until it holds half the
    playlist; the phase band spans the playlists' bands. None when there is too
    little to go on (the phase keeps [60, 200])."""
    lows, highs = [], []
    for name in genres or []:
        values = sorted(bpms.get(name) or [])
        if len(values) < 3:
            continue
        centre = _quantile(values, 0.25 + 0.5 * energy) * scale
        half = 0.05
        while half < 0.12 and sum(centre * (1 - half) <= v * scale <= centre * (1 + half) for v in values) < len(values) / 2:
            half += 0.01
        lows.append(centre * (1 - half))
        highs.append(centre * (1 + half))
    if not lows:
        return None
    return [max(50, round(min(lows))), min(220, round(max(highs)))]


def bpm_bands(event, bpms, scale=1.0):
    """Narrow every phase whose BPM range was not said ([60, 200]) to bpm_band."""
    for p in event["phases"]:
        if list(p.get("bpm") or []) == [60, 200]:
            band = bpm_band(bpms, p["genres"], p["energy"], scale)
            if band and band[1] >= band[0] + 4:
                p["bpm"] = band
    return event


def _split_phases(shape, segments, total):
    """Shape phases cut where the description's 'X then Y' segments change.
    segments: [(minutes or None, genres, also)]. A piece keeps its phase's name
    (numbered when one phase is cut in two)."""
    known = [m for m, _, _ in segments if m]
    if len(known) == len(segments) and sum(known) > 0:
        shares = [m / sum(known) for m, _, _ in segments]
    else:
        shares = [1 / len(segments)] * len(segments)
    bounds, acc = [], 0.0
    for share in shares[:-1]:
        acc += share * total
        bounds.append(acc)
    phases, start = [], 0.0
    for name, share, energy in shape:
        end = start + share * total
        cuts = [start] + [b for b in bounds if start + 1.0 < b < end - 1.0] + [end]
        for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
            mid = (a + b) / 2
            seg = segments[sum(mid > x for x in bounds)]
            label = name if len(cuts) == 2 else f"{name} {i + 1}"
            phases.append({"name": label, "minutes": b - a, "energy": energy, "bpm": [60, 200],
                           "genres": list(seg[1]), "also": list(seg[2]), "vocals": "any"})
        start = end
    return phases


# Where a genre goes in the set: "peak with techno", "start with disco", "end on house",
# "fading into dark techno", "a pre-party to a hard techno event" (the event's genre is
# where the set ends up). "went to a house event" is context, not a wish.
_PLACE = (r"\b(start(?:ing)?|begin(?:ning)?|open(?:ing)?|warm[- ]?up|build(?:ing)?|peak(?:ing)?|climax|piek|"
          r"end(?:ing)?|finish(?:ing)?|clos(?:e|ing)|eindig(?:en)?)\s+(?:it\s+)?(?:with|on|in|at|met|op)\s+([^.,;!]+)")
_INTO = r"\b(?:fad\w*|go\w*|mov\w*|drift\w*|slid\w*|turn\w*|evolv\w*|morph\w*)(?:\s+out|\s+over)?\s+in\s?to\s+([^.,;!]+)"
_TOWARDS = (r"\b(?:pre[- ]?party|preparty|warm[- ]?up|opening|voorfeest|before)\s+(?:to|for|before|voor)\s+"
            r"(?:a|an|the|een|het|de)?\s*([^.,;!]*?)\s*(?:event|party|night|set|gig|feest|festival|rave)\b")
_CONTEXT = (r"\b(?:went|been|was|were|came|coming|ging|geweest)\s+(?:to|from|naar|van)\s+(?:a|an|the|een|het|de)?\s*"
            r"[^.,;!]*?\s*(?:event|party|festival|gig|feest|club|concert)\b")


def _role_phases(role, phases):
    """The phases a placement word points at."""
    role = role.lower()
    if role.startswith(("end", "finish", "clos", "eindig")):
        return [phases[-1]]
    if role.startswith(("start", "begin", "open", "warm")):
        return [phases[0]]
    if role.startswith("build"):
        hit = [p for p in phases if p["name"].startswith("build")]
        return hit or phases[len(phases) // 2:len(phases) // 2 + 1]
    hit = [p for p in phases if p["name"].startswith("peak")]
    return hit or [max(phases, key=lambda p: p["energy"])]


def _occasion_styles(text, playlists, phases, avoid=(), scale_energy=True):
    """The occasion and mood layer: when a request names no genre, fill every phase
    with the one or two styles the table (occasions.infer) finds best for it, the
    next ones as `also`. Returns (inferred, notes); phases are changed in place.
    A text asking for "a bit of everything" keeps the phases open."""
    if occasions.says_mixed(text):
        return None, ["a bit of everything asked: no genre limit"]
    found = occasions.infer(text)
    if not found:
        return None, []
    usable = [p for p in playlists if p not in avoid]
    main, also = occasions.styles_in_library(found["styles"], usable)
    if not main:
        return found, ["none of the styles that fit ({}) is in the library".format(", ".join(found["styles"][:3]))]
    lo, hi = found["energy"]
    for p in phases:
        if p["genres"]:
            continue            # a phase the text placed a genre in keeps it
        p["genres"], p["also"] = list(main), [a for a in also if a not in main]
        p["from_table"] = True
        if scale_energy:
            # the shape's 0.25..0.95 onto the occasion's range
            p["energy"] = round(max(0.05, min(0.95, lo + (p["energy"] - 0.25) / 0.7 * (hi - lo))), 2)
        else:
            p["energy"] = round(max(lo - 0.05, min(hi + 0.1, p["energy"])), 2)
    names = ", ".join(w for _, w in found["matched"][:4])
    return found, [f"read from the occasion ({names}): {', '.join(found['styles'][:2])}"]


def _near_styles(names):
    """The styles of these playlists and their closest styles (occasions.NEIGHBOURS)."""
    styles = [st for st in dict.fromkeys(occasions.playlist_style(n) for n in names) if st]
    return set(styles) | set(occasions.neighbours(styles))


def _missing_genres(text, playlists, avoid=()):
    """Genres the text names that the library has no playlist for (classical, country...):
    their closest styles that it does have, as (asked, main, also)."""
    asked = []
    for word in _tokens(text):
        genre = GENRE_OF.get(word)
        if genre and genre not in asked:
            asked.append("house" if genre == "garage" else genre)
    usable = [p for p in playlists if p not in avoid]
    missing = [g for g in asked if not match_playlists(g, usable)]
    if not missing or len(missing) < len(asked):
        return None
    main, also = occasions.styles_in_library(occasions.neighbours(missing), usable)
    return missing, main, also


def keyword_event(text, playlists, minutes=None, bpms=None):
    """The no-LLM reader: length, an energy shape from the words (SHAPES),
    playlists named in the text (sequential for 'X then Y'), placements ('peak
    with techno', 'start with disco', 'end on house', 'fading into techno', 'a
    pre-party to a hard techno event'), what to avoid, slower/faster. A text
    that names no genre is read by its occasion, mood, era, time and crowd
    (occasions.TABLE); a genre the library lacks is played by its closest
    styles. With `bpms` ({playlist: [bpm]}, library_bpms) every phase gets a BPM band."""
    text = str(text or "")
    words = _tokens(text)
    low = text.lower()
    shape_name = pick_shape(text)
    calm, hot = bool(words & _CALM), bool(words & _HOT) or bool(re.search(_GO_HARD, low))
    tempo = _tempo_wish(text)
    shift = (0.1 if hot and not calm and shape_name == "rising" else 0.0) + TEMPO_ENERGY * tempo
    negative = r"\b(?:no|without|avoid|not|geen|zonder)\s+([a-z0-9& -]+)"
    avoid = []
    for phrase in re.findall(negative, low):
        avoid += [p for p in match_playlists(phrase, playlists) if p not in avoid]
    main_text = re.sub(negative, " ", text, flags=re.I)
    main_text = re.sub(_CONTEXT, " ", main_text, flags=re.I)        # "went to a house event": context only

    def tiers(part):
        primary, secondary = match_playlists_tiered(part, playlists)
        primary = [p for p in primary if p not in avoid]
        secondary = [p for p in secondary if p not in avoid]
        if not primary:
            return secondary, []        # only "also" ones: they are what was asked
        # an "also" playlist must be of an asked style or a close one: "house" also finds
        # "Zware Techno House", which has no place at a deep house sunset
        near = _near_styles(primary)
        return primary, [p for p in secondary if occasions.playlist_style(p) in near]

    # placements first: their genres go to their phases, not to the whole set
    placed = []                                                       # (role, (genres, also))
    for pattern, role in ((_TOWARDS, "end"), (_INTO, "end"), (_PLACE, None)):
        for m in list(re.finditer(pattern, main_text, flags=re.I)):
            what = tiers(m.group(m.lastindex))
            if what[0]:
                placed.append((role or m.group(1), what))
                main_text = main_text.replace(m.group(0), " ")

    parts = [p for p in re.split(_THEN, main_text, flags=re.I) if p.strip()] or [main_text]
    segments = [(_minutes_from_text(p.lower()),) + tiers(p) for p in parts]
    named = [s for s in segments if s[1]]
    everything = tiers(main_text)
    if len(named) >= 2:
        # empty segments ("chill start then techno"): the genres named anywhere
        segments = [s if s[1] else (s[0],) + everything for s in segments]
        total = minutes or (sum(s[0] for s in segments) if all(s[0] for s in segments) else None)
    else:
        segments = [(None,) + everything]
        total = minutes
    total = total or _minutes_from_text(low) or DEFAULT_MINUTES

    notes, found, styles = [], None, None
    named_any = bool(everything[0])         # placed genres alone leave the rest to the occasion
    # the words say the shape themselves ("chill start", "peak at midnight", "build up")
    explicit = bool(re.search("|".join((_BUILD, _WARM, _LOW, _PRE)), low) or "peak" in words or hot or calm)
    said_length = bool(minutes or _minutes_from_text(low) or any(s[0] for s in segments))
    if shape_name == "arc" and not explicit and said_length and total <= SHORT_SET_MINUTES:
        shape_name = "short"    # a dancefloor hour has no time for a slow arc; an occasion may still say otherwise
    calm_arc = None
    if not named_any and not occasions.says_mixed(text):
        found = occasions.infer(text)
        if found and found.get("arc") and not explicit:
            shape_name, shift = ARC_SHAPES.get(found["arc"], shape_name), TEMPO_ENERGY * tempo
    elif named_any and not explicit:
        # a genre with a calm occasion ("deep house sunset", "techno dinner"): the genre
        # decides the music, the occasion the shape and level
        hint = occasions.infer(text)
        if hint and hint.get("arc") in ("wind-down", "steady"):
            shape_name, shift, calm_arc = ARC_SHAPES[hint["arc"]], TEMPO_ENERGY * tempo, hint["energy"]
    if shape_name == "hot":
        shape_name = "peak-start" if total <= PEAK_START_MINUTES else "hot-arc"
    base = SHAPES[shape_name]
    if shape_name in ("peak-start", "short"):
        # the opener and the lift last minutes, not a share: about 5 and 7 minutes, also in a 2 h set
        w, b = min(base[0][1], PEAK_START_OPENER_MIN / total), min(base[1][1], PEAK_START_LIFT_MIN / total)
        base = [(base[0][0], w, base[0][2]), (base[1][0], b, base[1][2]), (base[2][0], 1.0 - w - b, base[2][2])]
    shape = [(name, share, max(0.1, min(0.95, energy + shift))) for name, share, energy in base]
    if calm_arc:
        lo, hi = calm_arc
        shape = [(name, share, round(max(0.05, min(0.95, lo + (e - 0.25) / 0.7 * (hi - lo))), 2))
                 for name, share, e in shape]
    phases = _split_phases(shape, segments, total)
    for role, (genres, also) in placed:
        for p in _role_phases(role, phases):
            base = [g for g in p["genres"] if g not in genres]
            p["genres"], p["also"] = list(genres), list(dict.fromkeys(list(also) + base))
    if not named_any:
        missing = None if placed else _missing_genres(text, playlists, avoid)
        if missing and missing[1]:
            for p in phases:
                p["genres"], p["also"], p["from_table"] = list(missing[1]), list(missing[2]), True
            styles = list(missing[0])           # a top-up stays near classical, not near its stand-in
            notes.append(f"no {', '.join(missing[0])} in the library: playing the closest styles")
        else:
            if missing:
                notes.append(f"no {', '.join(missing[0])} in the library, nor anything close")
            found, more = _occasion_styles(text, playlists, phases, avoid, scale_energy=not explicit)
            notes += more
    if placed:
        # phases still unnamed ("peak with techno, hard"): the placed genres
        first = placed[0][1]
        for p in phases:
            if not p["genres"]:
                p["genres"], p["also"] = list(first[0]), list(first[1])
    title = re.split(r"[.,;!]", text.strip())[0][:60] or "Tonight"
    raw = {"title": title, "minutes": total, "phases": phases, "avoid": avoid, "source": "keywords"}
    event = normalize_event(raw, playlists, minutes=total)
    event["notes"] = notes
    event["shape"] = shape_name
    if found and not styles:
        styles = found["styles"][:2]
    # the styles a phase filled from the table stands for: a top-up stays near them
    for p, raw_phase in zip(event["phases"], phases):
        if styles and raw_phase.get("from_table"):
            p["styles"] = list(styles)
    if found:
        event["occasion"] = {"styles": found["styles"][:4], "matched": [w for _, w in found["matched"]]}
    if bpms:
        bpm_bands(event, bpms, 1.0 + TEMPO_STEP * tempo)
    return event


def event_prompt(text, playlists, minutes=None, previous=None, nudge=None):
    lines = [
        "You plan a DJ set. Turn the description into phases. Answer with JSON only, in this shape:",
        '{"title": "short title", "minutes": 120, "phases": [{"name": "warm-up", "minutes": 30, '
        '"energy": 0.3, "bpm": [100, 118], "genres": ["playlist name"], "vocals": "any"}], "avoid": ["playlist name"]}',
        "energy is 0 (very calm) to 1 (peak time). vocals is any, less or more.",
        "genres and avoid must be names from this list of the user's playlists, exactly as written:",
        ", ".join(playlists),
        "",
        "Pick like a professional DJ:",
        "- A genre named in the description always wins. Give each phase one or two main styles (genres) and",
        "  at most a few close ones (also); never fill a phase with an unrelated style (no jazz in a techno set).",
        "- \"deep house\" means the playlists that say deep first; disco house is only a neighbour.",
        "- Closest styles, used only when the asked ones run short:",
        *occasions.neighbour_lines(),
        "- When no genre is named, read the occasion and mood (styles best first; energy 0..1; arc):",
        *occasions.guidance(),
        "- Phases follow the words: 'peak with techno' puts techno in the peak only; 'a pre-party to a hard",
        "  techno event' ends near hard techno; 'went to a house event' is context, not a wish.",
        "",
        f"Description: {text}",
    ]
    if minutes:
        lines.append(f"Length: {int(minutes)} minutes.")
    if previous:
        lines += ["", "The current plan, to adjust rather than replace:", json.dumps(previous)]
    if nudge:
        lines.append(f"The listener just asked: {nudge}. Change only the phases still to come.")
    return "\n".join(lines)


def ask_llm(prompt, url, model, key=None, timeout=60):
    """One chat completion from an OpenAI-compatible endpoint (same call as the sorter's naming step)."""
    import urllib.request
    body = json.dumps({"model": model, "temperature": 0.3,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return data["choices"][0]["message"]["content"]


def _key_from_file(env_name):
    """The gateway key from the file named by env_name, or None. Keys are only ever
    read from a file (mounted read-only), never from an environment variable."""
    path = os.getenv(env_name, "").strip()
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    return None


def llm_config():
    """(url, model, key) or None. DJ_LLM_BASE_URL + DJ_LLM_MODEL, the gateway key
    from DJ_LLM_KEY_FILE: a key is a file, never an environment variable
    (as VIBE_LLM_KEY_FILE for the group names)."""
    url, model = os.getenv("DJ_LLM_BASE_URL", "").strip(), os.getenv("DJ_LLM_MODEL", "").strip()
    if not (url and model):
        return None
    return url, model, _key_from_file("DJ_LLM_KEY_FILE")


def parse_event(text, playlists, minutes=None, previous=None, nudge=None, llm=None, ask=ask_llm, bpms=None):
    """Event from the LLM when configured and sensible, from keywords otherwise.
    A re-plan without a nudge keeps the previous event as it is. `bpms`
    ({playlist: [bpm]}) narrows phases without a BPM range to what their playlists play."""
    if previous and not nudge:
        return previous
    config = llm if llm is not None else llm_config()
    if config:
        try:
            reply = ask(event_prompt(text, playlists, minutes, previous, nudge), *config)
            match = re.search(r"\{.*\}", reply or "", re.S)
            raw = json.loads(match.group(0)) if match else None
            event = normalize_event({**(raw or {}), "source": "llm"}, playlists, minutes)
            if not nudge and not any(p["genres"] for p in event["phases"]):
                # the LLM named no playlist: the occasion table, as the keyword reader does
                found, notes = _occasion_styles(text, playlists, event["phases"], event.get("avoid") or (),
                                                scale_energy=False)
                event["notes"] = notes
                for p in event["phases"]:
                    if p.pop("from_table", False) and found:
                        p["styles"] = found["styles"][:2]
            return bpm_bands(event, bpms) if bpms else event
        except Exception as e:
            # fall through: a dead or confused LLM must not stop the music. Only the
            # error's type is logged: a message can carry the URL, headers or the key.
            print(f"DJ planner: LLM answer unusable ({type(e).__name__}), using keywords", file=sys.stderr)
    if previous:
        return apply_nudge(previous, nudge, playlists, bpms)
    return keyword_event(text, playlists, minutes, bpms)


_NEGATE = r"\b(?:no more|no|less|fewer|without|stop(?: the)?|skip(?: the)?|enough)\s+"


def apply_nudge(event, nudge, playlists, bpms=None):
    """Keyword version of a mid-set instruction: energy up/down, slower/faster
    (moves the BPM bands by TEMPO_STEP and the energy only by TEMPO_ENERGY),
    more/less of a playlist. Negations are read first, so "no more vocals" is
    less vocals, and "no more house" never adds house. A phase whose playlists
    change gets its BPM band again from the new playlists ("more techno" in a
    house set must not keep the house band)."""
    event = json.loads(json.dumps(event))
    text = str(nudge).lower()
    negated = re.findall(_NEGATE + r"([a-z0-9& -]+)", text)
    positive = re.sub(_NEGATE + r"[a-z0-9& -]+", " ", text)
    tempo = _tempo_wish(text)
    # the tempo words ("slow it down", "speed it up") are not energy words
    plain = re.sub(_SLOWER + "|" + _FASTER, " ", text)
    positive = re.sub(_SLOWER + "|" + _FASTER, " ", positive)
    # whole words only: "up" must not fire on "supper", "down" not on "downtempo"
    delta = 0.15 if re.search(r"\b(?:more energy|harder|up|peak|bangers?)\b", positive) else \
        -0.15 if re.search(r"\b(?:less energy|calm|chill|down|softer|rustig)\b", plain) else \
        TEMPO_ENERGY * tempo
    more = re.search(r"\bmore\s+([a-z0-9& -]+)", positive)
    vocals = None
    if re.search(_NEGATE + r"vocals?\b|\binstrumentals?\b", text):
        vocals = "less"
    elif re.search(r"\b(?:more|with|some)\s+vocals?\b|\bvocals? please\b", positive):
        vocals = "more"
    before = {id(p): (list(p["genres"]), list(p.get("also") or [])) for p in event["phases"]}
    for p in event["phases"]:
        p["energy"] = round(max(0.05, min(1.0, p["energy"] + delta)), 2)
        if more:
            for name in match_playlists(more.group(1), playlists):
                if name not in p["genres"]:
                    p["genres"].insert(0, name)
                if name in p.get("also", []):
                    p["also"].remove(name)
        if vocals:
            p["vocals"] = vocals
    for phrase in negated:
        for name in match_playlists(phrase, playlists):
            if name not in event["avoid"]:
                event["avoid"].append(name)
            for p in event["phases"]:
                for key in ("genres", "also"):
                    if name in p.get(key, []):
                        p[key].remove(name)
    for p in event["phases"]:
        if bpms and (list(p["genres"]), list(p.get("also") or [])) != before[id(p)]:
            p["bpm"] = [60, 200]        # new playlists: bpm_bands below reads their band
        elif tempo and list(p.get("bpm") or []) != [60, 200]:
            factor = 1.0 + TEMPO_STEP * tempo
            p["bpm"] = [max(50, round(p["bpm"][0] * factor)), min(220, round(p["bpm"][1] * factor))]
    if bpms:
        bpm_bands(event, bpms, 1.0 + TEMPO_STEP * tempo)
    event["source"] = event.get("source", "keywords")
    return _mark_unsupported(event)


# ── the pool ─────────────────────────────────────────────────────────────
def load_pool(library_db, store_path, current_only=None):
    """Analysed tracks joined with the player's index: title, artist, folder playlist, mix points.
    With current_only (default: DJ_POOL_CURRENT_ONLY=on) only tracks analysed by the current
    ANALYSIS_VERSION: no set mixes on an older grid while the nightly step catches up. Off by
    default, because right after a version bump that pool is nearly empty."""
    if current_only is None:
        current_only = os.getenv("DJ_POOL_CURRENT_ONLY", "off").strip().lower() in ("on", "true", "1", "yes")
    lib = sqlite3.connect(f"file:{library_db}?mode=ro", uri=True)
    lib.row_factory = sqlite3.Row
    try:
        meta = {r["id"]: dict(r) for r in lib.execute(
            "SELECT t.id, t.title, t.artist, t.relpath, "
            "  (SELECT p.name FROM playlist_tracks pt JOIN playlists p ON p.id = pt.playlist_id "
            "   WHERE pt.track_id = t.id AND p.kind = 'folder' LIMIT 1) AS playlist "
            "FROM tracks t")}
    finally:
        lib.close()
    dj = sqlite3.connect(f"file:{store_path}?mode=ro", uri=True)
    dj.row_factory = sqlite3.Row
    try:
        rows = dj.execute(
            "SELECT track_id, duration, bpm, camelot, energy, danceability, replay_gain, "
            "json_extract(data, '$.mix_in') AS mix_in, json_extract(data, '$.mix_out') AS mix_out, "
            "json_extract(data, '$.intro_end') AS intro_end, json_extract(data, '$.outro_start') AS outro_start, "
            "json_extract(data, '$.bar_seconds') AS bar_seconds, json_extract(data, '$.phrases') AS phrases, "
            "json_extract(data, '$.bar_energy') AS bar_energy_json, "
            "json_extract(data, '$.downbeat_confidence') AS downbeat_confidence, "
            "json_extract(data, '$.beats[#-1]') AS last_beat, json_extract(data, '$.beats') AS beats_json, "
            "json_extract(data, '$.downbeats[#-1]') AS last_downbeat, json_extract(data, '$.downbeats') AS downbeats_json, "
            "json_extract(data, '$.stream_damaged.blocks') AS stream_damaged "
            "FROM analysis" + (" WHERE version >= ?" if current_only else ""),
            (ANALYSIS_VERSION,) if current_only else ()).fetchall()
    finally:
        dj.close()
    pool, bands = [], _BandSource(store_path)
    for r in rows:
        m = meta.get(r["track_id"])
        if not m or not r["bpm"] or not r["bar_seconds"]:
            continue
        if (r["mix_out"] or 0) - (r["mix_in"] or 0) < MIN_MIX_SECONDS:
            continue        # skits and intros: nothing to mix
        if r["stream_damaged"]:
            continue        # holes in the MP3 (dj/streamcheck.py): music missing, Firefox plays it late after them
        playlist = m["playlist"] or (m["relpath"].split("/")[0] if "/" in m["relpath"] else "")
        if rulebook.is_dj_mix(m["title"], playlist, r["duration"], m["relpath"]):
            continue        # a recorded DJ set or mixtape: never one "track" in a set
        track = {**dict(r), "title": m["title"], "artist": m["artist"], "playlist": playlist}
        track.pop("stream_damaged", None)
        track["phrases"] = json.loads(r["phrases"]) if r["phrases"] else []
        track["bar_energy"] = json.loads(track.pop("bar_energy_json")) if r["bar_energy_json"] else []
        track["_bands"] = bands
        pool.append(track)
    add_energy_scores(pool)
    return pool


class _BandSource:
    """A track's measured per-beat bands (beat_k_db, beat_low_db), read when the level
    model first asks for that track: a few hundred of a pool are ever heard, and all of
    them in memory would cost more than the rest of the pool together."""

    def __init__(self, store_path):
        self.path, self.conn = store_path, None

    def __call__(self, track_id):
        try:
            if self.conn is None:
                self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
            row = self.conn.execute("SELECT json_extract(data, '$.beat_k_db'), json_extract(data, '$.beat_low_db') "
                                    "FROM analysis WHERE track_id=?", (track_id,)).fetchone()
            return (json.loads(row[0]), json.loads(row[1])) if row and row[0] and row[1] else None
        except (sqlite3.Error, TypeError, ValueError):
            return None


def _ranks(values):
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    for position, i in enumerate(order):
        ranks[i] = position / max(1, len(values) - 1)
    return ranks


OCTAVE_ERROR = 0.7     # octaves from its playlist's median tempo past which a tempo is read as half/double


def add_work_bpm(pool):
    """bpm_work: the tempo the planner reasons with. The analysis sometimes hears
    a rock or pop track at half or double its tempo (57 or 207 BPM in a playlist
    around 120); such a tempo is moved by an octave towards its playlist's median.
    The stored analysis, the plan's bpm and the transition tempo stay as analysed
    (the player's grid is the analysed one)."""
    by_playlist = {}
    for t in pool:
        if t.get("bpm"):
            by_playlist.setdefault(t.get("playlist"), []).append(float(t["bpm"]))
    medians = {name: _quantile(values, 0.5) for name, values in by_playlist.items() if len(values) >= 4}
    for t in pool:
        bpm, median = t.get("bpm"), medians.get(t.get("playlist"))
        work = bpm
        if bpm and median and abs(math.log2(bpm / median)) > OCTAVE_ERROR:
            work = min((bpm * k for k in (0.5, 2.0)), key=lambda b: abs(math.log2(b / median)))
        t["bpm_work"] = round(float(work), 2) if work else work
    return pool


def work_bpm(track):
    """The planner's tempo for a track (add_work_bpm), the analysed one when unset."""
    return track.get("bpm_work") or track["bpm"]


def add_energy_scores(pool):
    """energy01: loudness, danceability and tempo ranked across the library and
    blended, so 0.3 means 'quieter than most of your music' whatever the genre.
    Tempo counts as bpm_work (octave errors moved, add_work_bpm)."""
    if not pool:
        return pool
    add_work_bpm(pool)
    loud = _ranks([t["energy"] or -60 for t in pool])
    dance = _ranks([t["danceability"] or 0 for t in pool])
    tempo = _ranks([min(work_bpm(t), 175) for t in pool])
    for t, a, b, c in zip(pool, loud, dance, tempo):
        t["energy01"] = round(0.45 * a + 0.3 * b + 0.25 * c, 3)
    return pool


# ── mixing maths ─────────────────────────────────────────────────────────
def tempo_gap(a, b):
    """Smallest relative BPM gap allowing half/double time, in percent."""
    if not a or not b:
        return 100.0
    return min(abs(b * k - a) / a * 100 for k in (0.5, 1.0, 2.0))


def mark_hard_phases(event, text=""):
    """Set phase["hard"] where the set should be mixed fast (rulebook.phase_is_hard):
    the phase's name says hard/industrial techno, most of its own playlists are hard
    techno, or the description says so and the phase is not a calm one (a "chill
    start" stays a chill start)."""
    said = rulebook.says_hard(text)
    for phase in event.get("phases") or []:
        phase["hard"] = rulebook.phase_is_hard(phase.get("name"), phase.get("genres"), phase.get("energy", 0.5), said)
    return event


def play_target(phase):
    """How long a track should play in this phase: shorter the hotter it is, much
    shorter in a hard phase."""
    if not phase:
        return PLAY_NEUTRAL_SECONDS
    e = min(1.0, max(0.0, float(phase.get("energy", 0.5))))
    scale = float(phase.get("play_scale") or 1.0)      # setflow.stretch_plays: a thin crate plays longer
    if phase.get("hard"):
        return scale * (PLAY_HARD_CALM_SECONDS + (PLAY_HARD_PEAK_SECONDS - PLAY_HARD_CALM_SECONDS) * e)
    return scale * (PLAY_CALM_SECONDS + (PLAY_PEAK_SECONDS - PLAY_CALM_SECONDS) * e)


def _breakdown_after(track, at):
    """True when the 8 bars from `at` are clearly quieter than the 16 before it."""
    energy, bar = track.get("bar_energy") or [], float(track.get("bar_seconds") or 0.0)
    if not energy or bar <= 0:
        return False
    k = rulebook.bar_index(track, at)
    before, after = energy[max(0, k - 16):k], energy[k:k + 8]
    if len(before) < 8 or len(after) < 4:
        return False
    return sum(after) / len(after) < BREAKDOWN_DROP * (sum(before) / len(before))


def mix_points(track, phase=None):
    """(play_from, mix_out), remembered on the track per phase energy and hardness
    (_mix_points: the planner asks for the same track thousands of times)."""
    key = (phase.get("energy"), bool(phase.get("hard")), phase.get("name"), phase.get("play_scale")) if phase else None
    memo = track.setdefault("_mix_points", {})
    if key not in memo:
        memo[key] = _mix_points(track, phase)
    return memo[key]


def _mix_points(track, phase=None):
    """(play_from, mix_out) in seconds. The track starts at its mix-in. It is
    mixed out on a phrase start (phrases sit on downbeats) near the phase's play
    target (play_target), never before MIN_PLAY_SECONDS nor before MAIN_BARS
    after its intro, at the latest at the analysed mix-out (the outro). Among
    the phrases near the target, one where a breakdown starts wins: that is
    where a DJ leaves a track. Without phrases: the analysed mix-out, a long
    track at the last 8-bar step before MAX_TRACK_SECONDS.

    The rulebook's play rule comes first (rulebook.play_rule, see song_points)."""
    # ── rulebook hook (rulebook agent, for the integrator): full songs and whole songs
    rule = rulebook.play_rule(track_style(track))
    if rule != "club":
        return song_points(track, rule)
    # ── end of hook
    play_from = float(track.get("mix_in") or 0.0)
    mix_out = float(track.get("mix_out") or track.get("duration") or 0.0)
    phrases = [float(p) for p in track.get("phrases") or []]
    if not phrases:
        return play_from, mix_out
    bar = float(track.get("bar_seconds") or 2.0)
    if mix_out - play_from > MAX_TRACK_SECONDS:
        earlier = [p for p in phrases if play_from + MIN_MIX_SECONDS <= p <= play_from + MAX_TRACK_SECONDS]
        if earlier:
            mix_out = earlier[-1]
    hard = bool(phase and phase.get("hard"))
    scale = rulebook.play_scale(track_style(track))
    earliest = max(play_from + (MIN_PLAY_HARD_SECONDS if hard else MIN_PLAY_SECONDS) * scale,
                   float(track.get("intro_end") or play_from) + (MAIN_BARS_HARD if hard else MAIN_BARS) * bar)
    options = [p for p in phrases if earliest - 1e-6 <= p < mix_out - 1e-6] + [mix_out]
    if mix_out < earliest:
        return play_from, mix_out           # a short track plays to its outro
    target = play_from + play_target(phase) * scale
    rises = critic.sections(track)["rises"] if track.get("bar_energy") else []

    def score(p):
        s = -abs(p - target) / (16 * bar)           # one point per 16 bars away from the target
        if _breakdown_after(track, p):
            s += 1.0
        k = rulebook.bar_index(track, p)
        if any(0 < k - r < 8 for r in rises):
            s -= JUST_DROPPED                        # a DJ never leaves a track a few bars after its drop
        if p == mix_out:
            s += 0.5                                  # its own outro is a natural way out too
        return s
    return play_from, max(options, key=score)


def track_style(track):
    """The rulebook style of a track (its playlist, its tempo), remembered on the track."""
    key = (track.get("playlist"), track.get("bpm_work") or track.get("bpm"))
    memo = track.get("_style")
    if memo is None or memo[0] != key:
        memo = track["_style"] = (key, rulebook.track_style(*key))
    return memo[1]


def song_points(track, rule):
    """(play_from, mix_out) for the rulebook's 'song' and 'full' play rules: no
    cut at a phrase near the phase's target. 'song' plays to the analysed outro
    (mix_out); 'full' plays from the very start to the real ending (a segue
    starts at the fade-out, or at the end of the sound before a gap)."""
    if rule == "full":
        mix_out, _, _ = rulebook.segue_point(track, track_style(track))
        return 0.0, max(1.0, mix_out)
    play_from = float(track.get("mix_in") or 0.0)
    return play_from, float(track.get("mix_out") or track.get("duration") or 0.0)


def least_play(track, phase=None):
    """The shortest a record that comes in late may play before its mix-out (mix_points' floor)."""
    hard = bool(phase and phase.get("hard"))
    return (MIN_PLAY_HARD_SECONDS if hard else MIN_PLAY_SECONDS) * rulebook.play_scale(track_style(track))


def playable_seconds(track, phase=None):
    """How long the track sounds in a set; the beam search and the set clock both use this."""
    play_from, mix_out = mix_points(track, phase)
    return max(1.0, mix_out - play_from)


def grid_end(track):
    """Where the beat grid stops: the last tracked beat (else the last downbeat
    plus a bar, else the duration). A mix must be over by then: past it there
    is no beat to match, often just a fade or silence."""
    duration = float(track.get("duration") or 0.0)
    end = track.get("last_beat")
    if not end and track.get("last_downbeat"):
        end = float(track["last_downbeat"]) + float(track.get("bar_seconds") or 0.0)
    end = float(end) if end else duration
    return min(end, duration) if duration else end


# A beat grid is only good for a beat-matched mix where its beats are regular: a
# hi-hat intro tracked as extra beats, or a break with missing ones, makes the
# decks drift although the track-wide downbeat confidence looks fine (real
# library: 40 of 150 tracks with confidence >= 0.5 had extra beats in a window
# a mix would use).
EXTRA_BEAT = 0.6        # an interval under this share of the local beat is an extra beat
MISSED_BEAT = 1.5       # over this share: a missed beat (a hole)
STEADY = 0.15           # a beat within this share of the local beat counts as steady
STEADY_SHARE = 0.9      # a mix window needs at least this share of steady beats
LEAD_BARS = 8           # bars before the mix (outgoing) or after it (incoming) that must be regular too


LOCAL_CONF = 0.6        # the confidence a track gets where its bars are regular around the mix
LOCAL_BARS_SHARE = 0.9  # share of bars that must be exactly one bar long there


def downbeats_regular(track, start, end):
    """True when the downbeats between `start` and `end` come one bar apart
    (LOCAL_BARS_SHARE of them, at least 4): the model was unsure about the
    track as a whole (low downbeat_confidence), but here its bars are steady,
    so a medium beat-matched mix is safe. Without downbeats: False."""
    downs = track.get("downbeats")
    if downs is None and track.get("downbeats_json"):
        try:
            downs = track["downbeats"] = json.loads(track["downbeats_json"])
        except (TypeError, ValueError):
            downs = track["downbeats"] = []
    bar = float(track.get("bar_seconds") or 0.0)
    if not downs or bar <= 0:
        return False
    lo, hi = bisect.bisect_left(downs, start), bisect.bisect_right(downs, end)
    steps = [b - a for a, b in zip(downs[lo:hi], downs[lo + 1:hi])]
    if len(steps) < 4:
        return False
    return sum(abs(v - bar) <= STEADY * bar for v in steps) / len(steps) >= LOCAL_BARS_SHARE


REPAIRED_SHARE = 1 / 8  # the player repairs a split beat or a whole-beat gap; at most one per 8 beats in a mix window


def beat_grid(track):
    """(median beat, extra-beat times, hole times, unsteady times, repaired times)
    from the track's beats, worked out once per track and cached on it; None
    without a grid (nothing to judge: the downbeat confidence decides alone).
    Each interval is judged against the median of the sane intervals of its 8
    bars, so a slow tempo drift is not an irregularity.

    The beats are judged as the player will play them: it merges a beat the
    tracker split in two (0.26 + 0.22 s for a 0.48 s beat) and fills a gap of
    whole beats (dropExtraBeats, fillBeatGaps in dj_core.js). Those count as
    repaired, not as irregular; only short intervals that add up to no whole
    beat are extra beats, only gaps of no whole number of beats are holes."""
    if "_grid" in track:
        return track["_grid"]
    beats = track.get("beats")
    if beats is None and track.get("beats_json"):
        try:
            beats = json.loads(track["beats_json"])
        except (TypeError, ValueError):
            beats = None
    grid = None
    if beats and len(beats) >= 16:
        intervals = [b - a for a, b in zip(beats, beats[1:])]
        median = sorted(intervals)[len(intervals) // 2]
        extras, holes, unsteady, repaired = [], [], [], []
        if median > 0:
            for first in range(0, len(intervals), 32):
                chunk = intervals[first:first + 32]
                sane = sorted(v for v in chunk if EXTRA_BEAT * median <= v <= MISSED_BEAT * median)
                local = sane[len(sane) // 2] if len(sane) >= len(chunk) / 2 else median
                acc, acc_at = 0.0, None             # short intervals added up, from where
                for j, v in enumerate(chunk):
                    at = beats[first + j]
                    if acc or v < EXTRA_BEAT * local:
                        acc_at = at if not acc else acc_at
                        acc += v
                        if acc < (1 - STEADY) * local:
                            continue                    # still short of one beat
                        (repaired if acc <= (1 + STEADY) * local else extras).append(acc_at)
                        acc = 0.0
                    elif v > MISSED_BEAT * local:
                        whole = round(v / local)
                        (repaired if abs(v - whole * local) <= STEADY * local else holes).append(at)
                    elif abs(v - local) > STEADY * local:
                        unsteady.append(at)
                if acc:
                    extras.append(acc_at)
            grid = (median, extras, holes, unsteady, repaired)
    track["_grid"] = grid
    return grid


def grid_regular(track, start, end):
    """True when the beats between `start` and `end` (seconds) are regular enough
    to beat-match on: no extra beat, at most one hole, STEADY_SHARE steady, and
    no more than REPAIRED_SHARE of beats the player has to repair.
    A track without an analysed grid counts as regular."""
    grid = beat_grid(track)
    if not grid:
        return True
    median, extras, holes, unsteady, repaired = grid
    lo = start - median           # the interval that starts just before the window ends inside it
    count = lambda times: bisect.bisect_right(times, end) - bisect.bisect_left(times, lo)
    n_extra, n_hole, n_unsteady, n_repaired = count(extras), count(holes), count(unsteady), count(repaired)
    beats = max(1.0, (end - start) / median)
    return (n_extra == 0 and n_hole < 2 and (n_extra + n_hole + n_unsteady) / beats <= 1 - STEADY_SHARE
            and n_repaired / beats <= REPAIRED_SHARE)


def energy_bucket(energy):
    """'low' / 'mid' / 'high' for an energy 0..1 (None without one); the learner's buckets too."""
    if isinstance(energy, bool) or not isinstance(energy, (int, float)):
        return None
    return "low" if energy < 0.4 else "mid" if energy < 0.7 else "high"


class NeutralLearner:
    """The learner interface with no opinions: every score 0, no preferences, no
    learned lengths. `explore_share` is how often it asks for an on-purpose
    experiment: 0 here (step 2 alone never explores); the real learner and its
    fallback pass dj.learning.EXPLORE_SHARE. build_plan keeps two experiments
    from following each other."""

    def __init__(self, explore_share=0.0):
        self.explore_share = explore_share

    def track_score(self, track_id):
        return 0.0

    def pair_score(self, a, b):
        return 0.0

    def technique_score(self, technique, context=None):
        return 0.0

    def event_preferences(self, kind):
        return {"playlists": {}, "energy": {}, "observations": 0}

    def transition_lengths(self, genre=None, bpm=None, min_count=None):
        return {"level": None, "count": 0, "median_bars": None, "bars": {}, "techniques": {}}

    def should_explore(self, rng):
        return self.explore_share > 0 and rng.random() < self.explore_share


def _call(learner, name, *args, default=0.0):
    fn = getattr(learner, name, None)
    if fn is None:
        return default
    try:
        return fn(*args)
    except Exception:
        return default


def phase_at(event, seconds):
    """The phase playing `seconds` into the set (the last one after the end)."""
    elapsed = 0.0
    for phase in event["phases"]:
        elapsed += phase["minutes"] * 60
        if seconds < elapsed:
            return phase
    return event["phases"][-1]


def pref_score(track, prefs):
    """What sets described with the same words liked: playlist and energy band
    scores (-1..1, shrunk by the learner), together at most PREF_WEIGHT either way."""
    if not prefs:
        return 0.0
    playlist = (prefs.get("playlists") or {}).get(track.get("playlist"), 0.0)
    energy = (prefs.get("energy") or {}).get(energy_bucket(track.get("energy01")), 0.0)
    clamp = lambda x: max(-1.0, min(1.0, float(x)))
    return PREF_WEIGHT * (0.6 * clamp(playlist) + 0.4 * clamp(energy))


def energy_weight(target):
    """How much missing the phase's energy costs: 2.5 per unit in the middle, up to
    three times that at the ends, so a peak (or a very calm stretch) gets what it
    asks for even where a cooler track would mix a little more smoothly (real
    evenings: peaks 0.06-0.09 below what the pool could give at twice). 2.5, not 2:
    with the stronger tempo, key and beat-match terms of mix_score the energy arc
    flattened (hard techno warm-up/build/peak 0.57/0.57/0.67 for 0.45/0.65/0.92)."""
    return 2.5 * (1.0 + 2.0 * abs(target - 0.5) / 0.5)


def fit_score(track, phase, prefs=None):
    """How well a track suits a phase on its own: playlist (`also` playlists count
    a little), energy, BPM range and a pull to its middle (TEMPO_PULL), plus a
    bounded nudge from earlier evenings like this one (pref_score)."""
    score = pref_score(track, prefs)
    if phase["genres"]:
        # the asked playlists clearly first (1.6, was 1.0: with the stronger mix terms the
        # welcome extras took half of a "deep house" set)
        score += 1.6 if track["playlist"] in phase["genres"] else \
            0.3 if track["playlist"] in (phase.get("also") or ()) else -1.5
    weight = phase.get("energy_weight") or energy_weight(phase["energy"])
    miss = track["energy01"] - phase["energy"]
    # a target past the edge of the pool (_reachable): anything further out is what was asked
    side = phase.get("energy_side", 0)
    if side * miss > 0:
        miss = 0.0
    score -= weight * abs(miss)
    lo, hi = phase["bpm"]
    bpm = work_bpm(track)
    if not (lo <= bpm <= hi or lo <= bpm * 2 <= hi or lo <= bpm / 2 <= hi):
        score -= 0.8
    # the tempo rides with the phases (the bands sit at the phase's energy): a pull to
    # the band's middle, so a set walks its tempo up into the peak instead of drifting
    if hi > lo and bpm:
        centre = phase.get("bpm_aim") or (lo + hi) / 2      # setflow.shape_peaks: the tempo climbs
        score -= TEMPO_PULL * min(abs(bpm * k - centre) / centre * 100 for k in (0.5, 1.0, 2.0))
    return score


TEMPO_PULL = 0.03     # fit lost per % a track's tempo is away from the middle of the phase's band


PAIR_BONUS = 2.0      # a clearly liked a -> b (learner pair score ~0.5) is worth about +1 when b follows a

# How a DJ picks the next record (the set as a path, not a list of good tracks):
# - tempo moves in small steps: up to ~2-3 % a record, riding the tempo up or
#   down over several records; a jump past 6 % cannot be beat-matched at all.
# - harmonic moves: same key, one step round the Camelot wheel, or the relative
#   major/minor; a whole step up (+2) costs a little, so it stays a rare energy lift;
#   anything else clashes.
# - the next record is one the transition can beat-match (choose_transition is
#   asked for the best candidates: it is what the transition will really be).
# (tempo step %, score), linear in between
TEMPO_STEPS = ((0.0, 0.9), (1.0, 0.8), (2.0, 0.6), (3.0, 0.35), (4.5, -0.3), (6.0, -0.9))
HARD_STEADY = 1.5     # a hard phase keeps the tempo steady: a step up to this % gains, ...
HARD_SHIFT = 3.0      # ... one over this costs extra (hard techno moves its tempo in small steps)
ZIGZAG = 1.5          # two steps of at least this % in opposite directions: the tempo wobbles
ZIGZAG_COST = 0.35


def tempo_step_score(gap, switching=False, hard=False):
    """What a tempo step of `gap` % between two records is worth: small steps
    gain, a step past 3 % costs, past 6 % (no beat match possible) much more,
    growing with the gap; except where the set changes genre on purpose
    (`switching`: 'hiphop then disco'), where the jump is the change."""
    score = None
    for (g0, s0), (g1, s1) in zip(TEMPO_STEPS, TEMPO_STEPS[1:]):
        if gap <= g1:
            score = s0 + (s1 - s0) * (max(gap, g0) - g0) / (g1 - g0)
            break
    if score is None:       # past 6 %: no beat match possible, a step down
        score = -1.0 if switching else -1.5 - 0.08 * (gap - 6) - (4.0 if gap > 25 else 0.0)
    if hard:
        score += 0.2 if gap <= HARD_STEADY else -0.3 if gap > HARD_SHIFT else 0.0
    return score


def harmonic_score(a, b):
    """Camelot move from key `a` to key `b`: same key, +-1 on the wheel and the
    relative major/minor gain; a diagonal move (+-1 and the other letter) and
    the whole step (+2, the 'energy boost') cost a little (the transition treats
    them as a clash and blends less); anything else is a clash. Unknown keys: 0."""
    if not a or not b:
        return 0.0
    try:
        na, la, nb, lb = int(a[:-1]), a[-1], int(b[:-1]), b[-1]
    except (TypeError, ValueError):
        return 0.0
    step = (nb - na) % 12
    if step == 0:
        return 0.45 if la == lb else 0.35
    if step in (1, 11):
        return 0.4 if la == lb else -0.2
    if step == 2 and la == lb:
        return -0.2
    return -1.2


def _signed_step(a, b):
    """Signed tempo step a -> b in % at the octave tempo_gap mixes them at."""
    ta, tb = work_bpm(a), work_bpm(b)
    if not ta or not tb:
        return 0.0
    tb = min((tb * k for k in (0.5, 1.0, 2.0)), key=lambda x: abs(x - ta))
    return (tb - ta) / ta * 100


def mix_score(prev, track, learner, switching=False, before=None, hard=False):
    """How well `track` follows `prev`: tempo step (tempo_step_score), key move
    (harmonic_score), grid confidence, what the learner has seen of exactly
    this order (prev -> track; the reverse is another pair). `before` (the
    record before `prev`): the tempo should ride one way for a while, not
    wobble up and down. `hard`: a hard phase keeps the tempo steady."""
    gap = tempo_gap(work_bpm(prev), work_bpm(track))
    score = tempo_step_score(gap, switching, hard)
    score += harmonic_score(prev.get("camelot"), track.get("camelot"))
    if before is not None:
        last, step = _signed_step(before, prev), _signed_step(prev, track)
        if abs(last) >= ZIGZAG and abs(step) >= ZIGZAG and last * step < 0:
            score -= ZIGZAG_COST
    pair = _call(learner, "pair_score", prev["track_id"], track["track_id"])
    score += PAIR_BONUS * pair if pair > 0 else pair
    conf = min(prev.get("downbeat_confidence") or 0, track.get("downbeat_confidence") or 0)
    score += 0.1 if conf >= CONFIDENT else 0.05 if conf >= SOME_CONFIDENCE else 0.0   # long blends need a grid
    if prev["playlist"] == track["playlist"]:
        score += 0.1
    return score


def sound_score(seq, track):
    """The experiment of sound.py: what the sorter's audio vectors say about `track` after the
    records in `seq`. 0.0 unless DJ_SOUND_WEIGHT turned it on (plan) and both records have a vector."""
    model = track.get("_sound")
    return model.score(seq, track) if model is not None and seq else 0.0


def _sound_reach(seq):
    """How many places back sound_score looks (1, or more for the drift shape); 0 when it is off."""
    model = seq[0].get("_sound") if seq else None
    return model.reach if model is not None else 0


UNSURE_GRID = 1.0     # a track whose downbeats are not trusted is never beat-matched, in or out:
                      # it waits until the beat-matchable ones of its phase are used up
MIX_CANDIDATES = 120  # per step, the tracks that fit the phase best on their own are scored as the next mix
PAIR_CHECK = 6        # this many best candidates per step are asked how the transition would go
UNMATCHED = 1.5       # what a pair costs when the transition cannot be beat-matched (echo out or cut)


def _points(cache, track, phase):
    """mix_points(track, phase), remembered in `cache` for one search (the search
    asks for the same track and phase thousands of times)."""
    key = ("points", track["track_id"], phase.get("energy"), bool(phase.get("hard")), phase.get("play_scale"))
    if key not in cache:
        cache[key] = mix_points(track, phase)
    return cache[key]


def _seconds(cache, track, phase):
    """playable_seconds(track, phase) through _points."""
    play_from, mix_out = _points(cache, track, phase)
    return max(1.0, mix_out - play_from)


def _pair_choice(cache, prev, track, phase):
    """(technique, critic score) of what choose_transition picks for prev -> track in
    `phase` (no learner, no experiment), cached per pair and phase: the ground truth
    of how the transition would go."""
    key = (prev["track_id"], track["track_id"], phase.get("name"), bool(phase.get("hard")))
    if key not in cache:
        play_from, mix_out = _points(cache, prev, phase)
        try:
            t = choose_transition(prev, track, NeutralLearner(), random.Random(0), explore_allowed=False,
                                  phase=phase.get("name"), mix_out=mix_out, play_from=play_from,
                                  hard=bool(phase.get("hard")), phase_energy=phase.get("energy"), quick=True)
            cache[key] = (t["technique"], float((t.get("critic") or {}).get("score") or 0.0))
        except Exception:
            cache[key] = ("cut", 0.0)
    return cache[key]


def _pair_technique(cache, prev, track, phase):
    """The technique choose_transition picks for prev -> track in `phase` (_pair_choice)."""
    return _pair_choice(cache, prev, track, phase)[0]


PAIR_CRITIC = 0.5     # a pair whose best transition the critic still faults costs this much per point


def _pair_cost(cache, prev, track, phase):
    """What the order search pays for prev -> track: UNMATCHED when it cannot be mixed
    smoothly (no beat match, no breakdown move), plus the critic's remaining faults."""
    technique, verdict = _pair_choice(cache, prev, track, phase)
    return (0.0 if technique in SMOOTH else UNMATCHED) + PAIR_CRITIC * max(0.0, -verdict)


def _related_genre(track, wanted):
    """True when the track's playlist is of a genre the wanted playlists' genres
    are close to (RELATED: disco house at a disco night)."""
    genre = playlist_genre(track.get("playlist") or "")
    if not genre:
        return False
    for name in wanted:
        own = playlist_genre(name)
        if own and (genre == own or genre in RELATED.get(own, ())):
            return True
    return False


def _neighbour_style(track, wanted, styles=None):
    """True when the track's playlist's own style is one of the closest styles
    (occasions.NEIGHBOURS) of the wanted playlists' styles, or one of them.
    `styles`: what the phase was asked for when its playlists only stand in for
    it (classical played from a downtempo playlist): the neighbours of those."""
    style = occasions.playlist_style(track.get("playlist") or "")
    if not style or not (wanted or styles):
        return False
    styles = list(styles or [s for s in (occasions.playlist_style(n) for n in wanted) if s])
    return style in styles or style in occasions.neighbours(styles)


def _phase_pool(phase, candidates):
    names = set(phase["genres"]) | set(phase.get("also") or ())
    inside = [t for t in candidates if t["playlist"] in names]
    return inside if len(inside) >= 5 else candidates


REACH_LOW, REACH_HIGH = 0.03, 0.95     # the share of the phase's pool a target is clamped between


def _reachable(phase, candidates):
    """The phase with its energy target moved inside what its playlists offer
    (3rd..95th percentile), so a peak above the pool picks the pool's hottest
    tracks and a dinner below it the calmest, instead of drifting to the middle.
    A clamped target is one-sided (energy_side): past it nothing is penalised,
    so the very calmest (or hottest) tracks win. The weight stays that of the
    asked target (energy_weight)."""
    energies = [t["energy01"] for t in _phase_pool(phase, candidates)]
    if not energies:
        return phase
    lo, hi = _quantile(energies, REACH_LOW), _quantile(energies, REACH_HIGH)
    asked = phase["energy"]
    side = -1 if asked < lo else 1 if asked > hi else 0
    return {**phase, "energy": min(max(asked, lo), hi), "energy_side": side, "energy_weight": energy_weight(asked)}


RESERVE = 1.5         # what an earlier, calmer phase pays for taking one of the peak's hottest tracks
LIKED_WEIGHT = 0.5    # a learned track score counts this much when positive ...
DISLIKED_WEIGHT = 1.25  # ... and this much when negative: three early skips must move a track
DISLIKED = -0.5       # a track scored this low (or lower) does not open the set ...
OPENING_SLOTS = 3     # ... in its first this many places, unless too few others are left


def learned_weight(score):
    """What a learner track score adds to a track's fit (skips weigh more than plays)."""
    return (LIKED_WEIGHT if score >= 0 else DISLIKED_WEIGHT) * score


def _reserved_for_peak(event, candidates):
    """(peak phase index, track ids): the hottest tracks the peak needs, so the
    warm-up and build leave them for it. Nothing when no phase asks for much energy."""
    phases = event["phases"]
    peak = max(range(len(phases)), key=lambda i: phases[i]["energy"])
    if phases[peak]["energy"] < 0.65 or peak == 0:
        return peak, set()
    pool = _phase_pool(phases[peak], candidates)
    lengths = sorted(playable_seconds(t, phases[peak]) for t in pool) or [240.0]
    need = int(math.ceil(phases[peak]["minutes"] * 60 / lengths[len(lengths) // 2]))
    # the hottest of what the peak will really pick: its own playlists in its BPM band
    # (an `also` playlist or an off-band tempo scores too low there to be played)
    lo, hi = phases[peak]["bpm"]
    own = [t for t in pool if (not phases[peak]["genres"] or t["playlist"] in phases[peak]["genres"])
           and any(lo <= work_bpm(t) * k <= hi for k in (0.5, 1.0, 2.0))]
    hottest = sorted(own if len(own) >= need else pool, key=lambda t: t["energy01"], reverse=True)[:need]
    return peak, {t["track_id"] for t in hottest}


def _song(t):
    """A record as a listener knows it: artist and title, case and spacing ignored (B2: one song kept
    as two files played twice in an hour)."""
    if "_song" in t:                      # setflow.mark_songs: remixes, uploads, two playlists
        return t["_song"]
    title = " ".join(str(t.get("title") or "").lower().split())
    if not title:
        return ("#", t.get("track_id"))
    return (" ".join(str(t.get("artist") or "").lower().split()), title)


def order_tracks(event, pool, learner=None, rng=None, start=None, start_seconds=0.0, exclude=(), prefs=None,
                 max_tracks=None):
    """Beam search for an order that fills event['minutes'].

    `start`: a track already playing (re-plans continue from it); `start_seconds`
    is how far into the set we already are; `prefs`: the learner's
    event_preferences for this description (see pref_score); `max_tracks`: stop
    at this many tracks (the head of a set, to start playing while the rest plans).
    """
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    avoid = set(event.get("avoid") or [])
    banned = set(exclude)
    setflow.mark_songs(pool)
    setflow.mark_heat(pool, work_bpm)
    gone = {_song(t) for t in pool if t["track_id"] in banned}      # a played song never comes back as another file
    candidates = [t for t in pool if t["playlist"] not in avoid and t["track_id"] not in banned and _song(t) not in gone]
    target = event["minutes"] * 60
    noise = {t["track_id"]: rng.uniform(-0.15, 0.15) for t in candidates}   # sets differ night to night
    learned = {t["track_id"]: _call(learner, "track_score", t["track_id"]) for t in candidates}
    base = {}           # phase index -> {track_id: what the track scores there on its own}
    peak, reserved = _reserved_for_peak(event, candidates)

    def own_scores(index):
        if index not in base:
            phase = _reachable(event["phases"][index], candidates)
            saving = index < peak and phase["energy"] < event["phases"][peak]["energy"] - 0.1
            base[index] = {t["track_id"]: fit_score(t, phase, prefs) + learned_weight(learned[t["track_id"]])
                           + noise[t["track_id"]] - (RESERVE if saving and t["track_id"] in reserved else 0.0)
                           - (UNSURE_GRID if (t.get("downbeat_confidence") or 0) < SOME_CONFIDENCE else 0.0)
                           for t in candidates}
        return base[index]

    first = [start] if start else []
    start_phase = _phase_index(event, start_seconds)
    beams = [(0.0, first, start_seconds + (playable_seconds(start, event["phases"][start_phase]) if start else 0.0),
              start_phase)]
    finished = []
    pairs = {}          # (prev, track, phase) -> the technique the transition would use
    while beams:
        grown = []
        for score, seq, elapsed, last_index in beams:
            if elapsed >= target or len(seq) > 200 or (max_tracks and len(seq) >= max_tracks):
                finished.append((score, seq, elapsed, last_index))
                continue
            index = _phase_index(event, elapsed)
            phase = event["phases"][index]
            own = own_scores(index)
            wanted = set(phase["genres"]) | set(phase.get("also") or ())
            # a change of genre on purpose ('hiphop then disco'); a record of a close genre
            # borrowed while the phase's own ran out (below) is no change of genre
            switching = bool(seq and wanted and seq[-1]["playlist"] not in wanted
                             and not _related_genre(seq[-1], wanted))
            used = {t["track_id"] for t in seq}
            songs = {_song(t) for t in seq}       # the same record twice in the library (two files) plays once
            recent = {t["artist"] for t in seq[-ARTIST_GAP:]}
            free = [t for t in candidates
                    if t["track_id"] not in used and _song(t) not in songs and not (t["artist"] and t["artist"] in recent)]
            # the phase's own playlists while any are left: a big tempo jump inside the
            # genre (echo or cut) beats a track from a genre nobody asked for. But when
            # nothing left inside can be mixed in from here (over 6 %), a record of a
            # close genre (RELATED) that can, may compete: its own fit pays for that.
            inside = [t for t in free if t["playlist"] in wanted]
            if inside and seq and not switching:
                prev_bpm = work_bpm(seq[-1])
                if not any(tempo_gap(prev_bpm, work_bpm(t)) <= 6 for t in inside):
                    inside += [t for t in free if t["playlist"] not in wanted and _related_genre(t, wanted)
                               and tempo_gap(prev_bpm, work_bpm(t)) <= 6]
            if not inside and wanted:
                # the asked playlists ran out: top up only from their closest styles; when
                # those run out too, the set ends here: a shorter set beats wrong music
                # a thin crate (setflow.stretch_plays) ends the set first; neighbours only when it would end far short
                inside = [] if phase.get("thin") and not event.get("borrow") else \
                    [t for t in free if _neighbour_style(t, wanted, phase.get("styles"))]
                if not inside:
                    finished.append((score, seq, elapsed, last_index))
                    continue
            if inside:
                free = inside
            # a track the listener keeps skipping does not open the set
            if not start and len(seq) < OPENING_SLOTS:
                liked = [t for t in free if learned[t["track_id"]] > DISLIKED]
                if len(liked) >= OPENING_SLOTS:
                    free = liked
            hard = bool(phase.get("hard"))
            before = seq[-2] if len(seq) >= 2 else None
            options = []
            if len(free) > MIX_CANDIDATES:
                # the mix score only for the tracks that fit this phase best on their own
                free = sorted(free, key=lambda t: own[t["track_id"]], reverse=True)[:MIX_CANDIDATES]
            for t in free:
                s = own[t["track_id"]]
                if seq:
                    s += mix_score(seq[-1], t, learner, switching, before, hard)
                    s -= setflow.flow_cost(seq, t, phase, work_bpm)
                    s += sound_score(seq, t)
                options.append((s, t))
            if not options:
                finished.append((score, seq, elapsed, last_index))
                continue
            options.sort(key=lambda o: o[0], reverse=True)
            if seq:
                # the best candidates are asked how the transition would really go: a
                # pair that cannot be beat-matched loses against one that can
                prev_phase = event["phases"][last_index]
                checked = [(s - _pair_cost(pairs, seq[-1], t, prev_phase), t) for s, t in options[:PAIR_CHECK]]
                options = sorted(checked, key=lambda o: o[0], reverse=True) + options[PAIR_CHECK:]
            for s, t in options[:EXPAND]:
                grown.append((score + s, seq + [t], elapsed + _seconds(pairs, t, phase), index))
        # judge beams by average step score so longer sequences are not favoured just for length
        grown.sort(key=lambda b: b[0] / max(1, len(b[1])), reverse=True)
        beams = grown[:BEAM_WIDTH]
    if not finished:
        return first
    finished.sort(key=lambda b: (b[2] >= target, b[0] / max(1, len(b[1]))), reverse=True)
    seq = finished[0][1]
    # the phase each place plays in, from where the search put it
    places, clock = [], start_seconds
    for t in seq:
        index = _phase_index(event, clock)
        places.append(index)
        clock += _seconds(pairs, t, event["phases"][index])
    skipped = None if start else {t["track_id"] for t in candidates if learned[t["track_id"]] <= DISLIKED}
    seq = refine_path(event, seq, places, own_scores, learner, pairs, candidates, keep_first=bool(start),
                      opening=skipped)
    return rechain(seq, learner, keep_first=bool(start))


REFINE_PASSES = 3     # rounds of the path polish (the same seed gives the same set) ...
REFINE_SECONDS = 1.0  # ... and a safety stop on a slow host
MOVE_REACH = 6        # a record may move this many places up or down


def refine_path(event, seq, places, own_scores, learner, pairs, candidates, keep_first=False, opening=None):
    """Polish the searched order as a whole path, like a DJ who looks over the
    crate list once more: swap two records, move one a few places, or trade one
    for an unused record of the same phase playlists, wherever that makes the
    path score better (phase fit, tempo step, key move, beat-matchable transition). The beam search
    decides step by step; this fixes what it could not see coming (a run into a
    record nothing mixes into, the last record of a small pool that clashes).
    Every record keeps its place's phase; artists stay ARTIST_GAP apart; a
    skipped record (`opening`) does not move into the first OPENING_SLOTS."""
    seq = list(seq)
    n = len(seq)
    if n < 3:
        return seq
    phases = event["phases"]
    wanted = [set(phases[i]["genres"]) | set(phases[i].get("also") or ()) for i in places]

    def step(k):
        """The score of place k: the record's own fit there plus how it follows k-1."""
        t, index = seq[k], places[k]
        score = own_scores(index)[t["track_id"]]
        if k:
            prev = seq[k - 1]
            phase = phases[index]
            switching = bool(wanted[k] and prev["playlist"] not in wanted[k]
                             and not _related_genre(prev, wanted[k]))
            score += mix_score(prev, t, learner, switching, seq[k - 2] if k >= 2 else None, bool(phase.get("hard")))
            score -= _pair_cost(pairs, prev, t, phases[places[k - 1]])
            score -= setflow.flow_cost(seq[:k], t, phase, work_bpm)
            score += sound_score(seq[:k], t)
        return score

    def fits(k, t):
        """May record t stand at place k (genre kept, artist gap, opening rule)?"""
        if opening and k < OPENING_SLOTS and t["track_id"] in opening:
            return False
        if t["artist"]:
            for j in range(max(0, k - ARTIST_GAP), min(n, k + ARTIST_GAP + 1)):
                if j != k and seq[j]["artist"] == t["artist"] and seq[j] is not t:
                    return False
        return True

    def allowed_at(t, k):
        """May record t play in place k's phase at all (its playlists or their closest styles)?"""
        return not wanted[k] or t["playlist"] in wanted[k] or \
            _neighbour_style(t, wanted[k], phases[places[k]].get("styles"))

    def flow(k):
        """The tempo step into place k."""
        return tempo_gap(work_bpm(seq[k - 1]), work_bpm(seq[k]))

    span = max(2, _sound_reach(seq))     # a place's score looks this many places back (the tempo wobble: 2)

    def touched(ks):
        return sorted({j for k in ks for j in range(k, k + span + 1) if j < n})

    first = 1 if keep_first else 0
    used = {t["track_id"] for t in seq}
    spare = [t for t in candidates if t["track_id"] not in used]
    deadline = time.time() + REFINE_SECONDS
    improved, passes = True, 0
    while improved and passes < REFINE_PASSES and time.time() < deadline:
        improved, passes = False, passes + 1
        for i in range(first, n):
            if time.time() > deadline:
                break
            # trade the record at i for an unused one of the same phase playlists that mixes
            # with both neighbours (a step under 6 %), when that scores better
            here = seq[i]
            inside = here["playlist"] in wanted[i]
            lo = work_bpm(seq[i - 1]) if i else None
            hi = work_bpm(seq[i + 1]) if i + 1 < n else None
            others = {_song(x) for j, x in enumerate(seq) if j != i}
            options = [t for t in spare if (t["playlist"] in wanted[i]) == inside and _song(t) not in others
                       and (inside or allowed_at(t, i))
                       and (lo is None or tempo_gap(lo, work_bpm(t)) <= 6)
                       and (hi is None or tempo_gap(work_bpm(t), hi) <= 6)]
            ks = touched([i])
            before = sum(step(k) for k in ks)
            best, best_gain = None, 1e-6
            for t in options:
                if not fits(i, t):
                    continue
                seq[i] = t
                gain = sum(step(k) for k in ks) - before
                seq[i] = here
                if gain > best_gain:
                    best, best_gain = t, gain
            if best is not None:
                seq[i] = best
                spare.remove(best)
                spare.append(here)
                improved = True
            # swap the record at i with a later one
            for j in range(i + 1, n):
                a, b = seq[i], seq[j]
                if (a["playlist"] in wanted[j]) != (a["playlist"] in wanted[i]) or \
                        (b["playlist"] in wanted[i]) != (b["playlist"] in wanted[j]) or \
                        not (allowed_at(a, j) and allowed_at(b, i)):
                    continue        # a swap never takes a record out of its genre
                seams = [k for k in {i, i + 1, j, j + 1} if 0 < k < n]
                worst = max(flow(k) for k in seams)
                seq[i], seq[j] = b, a
                smooth = all(flow(k) <= max(6.0, worst) for k in seams)
                seq[i], seq[j] = a, b
                if not smooth:
                    continue        # a seam a beat match cannot cross: not worth asking the transition
                ks = touched([i, j])
                before = sum(step(k) for k in ks)
                seq[i], seq[j] = b, a
                if fits(i, b) and fits(j, a) and sum(step(k) for k in ks) - before > 1e-6:
                    improved = True
                else:
                    seq[i], seq[j] = a, b
            # move the record at i to another place close by (the ones between shift up one)
            for j in range(max(first, i - MOVE_REACH), min(n, i + MOVE_REACH + 1)):
                if j == i:
                    continue
                lo_k, hi_k = min(i, j), max(i, j)
                if any((seq[k]["playlist"] in wanted[k]) != (seq[k]["playlist"] in wanted[k + (1 if j < i else -1)])
                       for k in range(lo_k, hi_k + 1) if k != i) or \
                        (seq[i]["playlist"] in wanted[i]) != (seq[i]["playlist"] in wanted[j]) or \
                        not allowed_at(seq[i], j):
                    continue        # a move never takes a record out of its genre
                ks = range(lo_k, min(n, hi_k + span + 1))
                old = list(seq)
                old_seams = [k for k in {i, i + 1} if 0 < k < n]
                worst = max([flow(k) for k in old_seams] or [0.0])
                seq.insert(j, seq.pop(i))
                new_seams = [k for k in {j, j + 1, i if j > i else i + 1} if 0 < k < n]
                if any(flow(k) > max(6.0, worst) for k in new_seams):
                    seq[:] = old
                    continue
                seq[:] = old
                before = sum(step(k) for k in ks)
                seq.insert(j, seq.pop(i))
                if all(fits(k, seq[k]) for k in range(lo_k, hi_k + 1)) and sum(step(k) for k in ks) - before > 1e-6:
                    improved = True
                    break
                seq[:] = old
    return seq


LIKED_PAIR = 0.3      # a learner pair score from here on counts as "play these two in this order again"


def rechain(seq, learner, keep_first=False):
    """Put b straight after a for every clearly liked pair a -> b that the search
    placed apart (b earlier, or a few tracks later), when the tempo still flows at
    every seam the move touches and no artist comes back too soon. Directional:
    a liked a -> b never pulls a behind b."""
    seq = list(seq)
    liked = []
    for a in seq:
        for b in seq:
            if a is not b:
                score = _call(learner, "pair_score", a["track_id"], b["track_id"])
                if score >= LIKED_PAIR:
                    liked.append((score, a["track_id"], b["track_id"]))
    flows = lambda x, y: tempo_gap(work_bpm(x), work_bpm(y))
    for _, a_id, b_id in sorted(liked, reverse=True):
        ids = [t["track_id"] for t in seq]
        ia, ib = ids.index(a_id), ids.index(b_id)
        if ib == ia + 1 or (keep_first and ib == 0):
            continue
        a, b = seq[ia], seq[ib]
        old = [flows(seq[i], seq[i + 1]) for i in {ib - 1, ib, ia} if 0 <= i < len(seq) - 1]
        moved = seq[:ib] + seq[ib + 1:]
        at = moved.index(a) + 1
        moved.insert(at, b)
        seams = [i for i in {at - 1, at, moved.index(seq[ib - 1]) if 0 < ib else -1} if 0 <= i < len(moved) - 1]
        if any(flows(moved[i], moved[i + 1]) > max([6.0] + old) for i in seams):
            continue
        window = [t["artist"] for t in moved[max(0, at - ARTIST_GAP):at] + moved[at + 1:at + 1 + ARTIST_GAP]]
        if b["artist"] and b["artist"] in window:
            continue
        seq = moved
    return seq


def _phase_index(event, seconds):
    elapsed = 0.0
    for i, phase in enumerate(event["phases"]):
        elapsed += phase["minutes"] * 60
        if seconds < elapsed:
            return i
    return len(event["phases"]) - 1


def mix_starts(track, mix_out, bar, play_from=None):
    """Where a mix out of `track` may start, latest first: mix_out itself, then the
    phrase starts up to EARLY_BARS before it (never in the first MIN_MIX_SECONDS
    after `play_from`, the analysed mix-in by default).
    Starting on an earlier phrase lets the outgoing track's last phrases run under
    the incoming intro when the grid ends soon after mix_out."""
    play_from = float(track.get("mix_in") or 0.0) if play_from is None else float(play_from)
    lowest = max(play_from + MIN_MIX_SECONDS, mix_out - EARLY_BARS * bar - 1e-6)
    phrases = track.get("phrases") or []
    if phrases:
        earlier = [float(p) for p in phrases if lowest <= float(p) < mix_out - 1e-6]
    else:           # no phrases analysed: every 8 bars back from mix_out
        earlier = [mix_out - k * 8 * bar for k in range(1, EARLY_BARS // 8 + 1) if mix_out - k * 8 * bar >= lowest]
    return [mix_out] + sorted(earlier, reverse=True)


LATE_ENTRY_BARS = 32     # the incoming may start up to this many bars after its mix-in, on a phrase


CUT_GROOVE = 0.6         # a cut or echo-out enters where the next 4 bars reach this share of the loud level


def groove_entry(track, entries):
    """For a cut or echo-out: the first entry whose next 4 bars carry the groove
    (CUT_GROOVE). A DJ cutting into a track with a quiet build drops in where it
    is already going, not into near silence. No entry that loud: the loudest one."""
    energy, bar = track.get("bar_energy") or [], float(track.get("bar_seconds") or 0.0)
    if not energy or bar <= 0:
        return entries[0]
    mix_in = float(track.get("mix_in") or 0.0)

    def level(entry):
        k = rulebook.bar_index(track, entry)
        part = energy[k:k + 4]
        return sum(part) / len(part) if part else 0.0
    return next((e for e in entries if level(e) >= CUT_GROOVE), max(entries, key=level))


def entry_points(track):
    """Where the incoming track may start, earliest first: its mix-in, then the
    phrase starts in its intro (or its first 16 bars when it has no intro), at
    most LATE_ENTRY_BARS in, and always leaving two minimum mixes of track.
    A later entry is used only when the earlier ones have an irregular grid."""
    if track.get("_entries") is not None:
        return list(track["_entries"])
    play_from, mix_out = mix_points(track)
    bar = float(track.get("bar_seconds") or 2.0)
    limit = min(max(float(track.get("intro_end") or 0.0), play_from + 16 * bar),
                play_from + LATE_ENTRY_BARS * bar, mix_out - 2 * MIN_MIX_SECONDS)
    later = sorted(float(p) for p in track.get("phrases") or [] if play_from + 1e-6 < float(p) <= limit + 1e-6)
    track["_entries"] = [play_from] + later
    return list(track["_entries"])


# Loop techniques: the outgoing's last `loop_bars` bars before the mix (ending one bar
# before it) are looped, beat exact, and the mix runs over that loop (loop_blend: blend
# curves) or over its bass only, swapped for the incoming bass halfway (loop_bass).
LOOPS = ("loop_blend", "loop_bass")
BEAT_MATCHED = ("blend", "bass_swap", "filter", "chop") + LOOPS
NO_GRID = rulebook.NO_GRID   # cut, echo-out and the accents: no shared grid, the incoming at its own tempo
# the breakdown moves need no shared grid but are phrase-exact: the beam search counts them as good as matched
SMOOTH = BEAT_MATCHED + rulebook.BREAKDOWN_MOVES
LOOP_BARS = (8, 4)          # loop lengths tried, longest first
LOOP_GLIDE_BARS = 4         # the engine ends its tempo glide this many bars before the loop region
LOOP_GROOVE = 0.6           # the loop region's mean bar energy (1.0 = the track's loud level) must reach this
LOOP_BASS_INTRO_BARS = 8    # an incoming intro this long makes loop_bass a strong option
LOOP_BASS_SHARE = 0.25      # how often a fitting loop_bass leads when no breakdown asks for loop_blend


def loop_ok(track, start, bars, loop_bars, play_from=None):
    """True when a `loop_bars` loop for a mix of `bars` starting at `start` can be
    built from `track` (the outgoing): it has played since the tempo glide before
    the region, its grid is regular from LEAD_BARS before the glide to the mix end,
    and the region (the loop_bars bars ending one bar before `start`) is groove,
    not a quiet part. The room after `start` is the caller's check, as for blend."""
    bar = float(track.get("bar_seconds") or 0.0)
    mix_in = float(track.get("mix_in") or 0.0)
    play_from = mix_in if play_from is None else float(play_from)
    if bar <= 0:
        return False
    lead = loop_bars + 1 + LOOP_GLIDE_BARS
    if start - lead * bar < play_from - 1e-6:
        return False
    if not grid_regular(track, start - (lead + LEAD_BARS) * bar, start + bars * bar):
        return False
    energy = track.get("bar_energy") or []
    k = rulebook.bar_index(track, start)
    first = k - loop_bars - 1
    region = energy[first:k - 1] if first >= 0 else []
    return len(region) == loop_bars and sum(region) / loop_bars >= LOOP_GROOVE


# Entry rules from the audit (app/tests/audit): the engine needs a run-up before a
# beat-matched entry, and the mix must not end before the incoming reaches its groove.
RUNUP_SECONDS = 5.0      # the engine's PREROLL (4 s) plus 1 s of file before a beat-matched entry
EXPLORE_NEAR = 2          # an experiment picks among the next this many options after the rule's first
BASSLESS = 0.45          # outgoing bar energy under this over the swap window: an outro without kick or bass


def _downbeat_list(track):
    downs = track.get("downbeats")
    if downs is None and track.get("downbeats_json"):
        try:
            downs = track["downbeats"] = json.loads(track["downbeats_json"])
        except (TypeError, ValueError):
            downs = track["downbeats"] = []
    return [float(d) for d in downs or []]


def _downbeat_at_or_after(track, t):
    """The first downbeat at or after `t` (the analysed ones, else the bar grid from mix_in)."""
    downs = _downbeat_list(track)
    i = bisect.bisect_left(downs, t - 1e-6)
    if i < len(downs):
        return downs[i]
    bar, mix_in = float(track.get("bar_seconds") or 0.0), float(track.get("mix_in") or 0.0)
    if bar <= 0:
        return t
    return mix_in + max(0, math.ceil((t - mix_in) / bar - 1e-6)) * bar


def groove_time(track):
    """Where the incoming reaches its groove: the first bar whose next 4 bars reach
    CUT_GROOVE of the loud level (as groove_entry). None without bar energy."""
    energy, bar = track.get("bar_energy") or [], float(track.get("bar_seconds") or 0.0)
    if not energy or bar <= 0:
        return None
    mix_in = float(track.get("mix_in") or 0.0)
    for k in range(len(energy)):
        part = energy[k:k + 4]
        if part and sum(part) / len(part) >= CUT_GROOVE:
            return rulebook.bar_time(track, k)
    return None


def _swap_at(out, inc, technique, bars, start, entry):
    """A bass swap's swap point (share of the mix, critic.swap_point); 0.5 otherwise."""
    if technique != "bass_swap":
        return 0.5
    return critic.swap_point(out, inc, bars, start, entry, _window_level(out, start, bars) < BASSLESS)


def _window_level(track, start, bars):
    """Mean bar energy of `track` over `bars` bars from `start` (1.0 without bar energy)."""
    energy, bar = track.get("bar_energy") or [], float(track.get("bar_seconds") or 0.0)
    if not energy or bar <= 0:
        return 1.0
    k = rulebook.bar_index(track, start)
    part = energy[k:k + max(1, int(bars))]
    return sum(part) / len(part) if part else 1.0


def runup_entry(track, entry):
    """A beat-matched entry at least RUNUP_SECONDS into the file: `entry` itself when
    it is, else the first downbeat from there, or the first phrase from there when
    it comes within 4 bars of that downbeat; `entry` when neither is in the intro.
    The mix length stays what the earliest entry allowed: the incoming then reaches
    its groove a few bars before the mix ends, which is the usual drop under the
    outgoing's last bars."""
    if entry >= RUNUP_SECONDS - 1e-6:
        return entry
    bar = float(track.get("bar_seconds") or 2.0)
    down = _downbeat_at_or_after(track, RUNUP_SECONDS)
    phrase = next((float(p) for p in sorted(track.get("phrases") or []) if float(p) >= RUNUP_SECONDS - 1e-6), None)
    pick = phrase if phrase is not None and phrase - down <= 4 * bar + 1e-6 else down
    intro = max(float(track.get("intro_end") or 0.0), entry + 16 * bar)
    return pick if pick <= intro + 1e-6 else entry


def groove_entry_for(track, entry, size, in_bar):
    """An entry no earlier than `entry` such that the mix (`size` bars) does not end
    before the incoming reaches its groove: else the outgoing has left while the
    incoming is still in its quiet intro (a level hole). The first phrase (else
    downbeat) from groove - size bars on, never past the groove itself."""
    g = groove_time(track)
    if g is None or entry + size * in_bar >= g - 0.01:
        return entry
    ideal = g - size * in_bar
    phrases = [float(p) for p in track.get("phrases") or [] if ideal - 1e-6 <= float(p) <= g + 1e-6]
    later = phrases[0] if phrases else _downbeat_at_or_after(track, ideal)
    return later if later <= g + 1e-6 else entry


PRUNE_PLACES = 4         # placements per move the whole critic hears (the rest: heard level only)
QUICK_PLACES = 3         # placements per move the order search's estimate tries
# Measured transition lengths (setstats 2026-12-20, rulebook.PRO): share of mixes per length bucket
# (1: a cut or a 1-2 bar no-grid move; 8: 3-8 bars; 16: 9-16; 32: 17 and longer). M setstats 4.
LENGTH_SHARES = {
    "techno": {1: 0.47, 8: 0.05, 16: 0.22, 32: 0.26},          # Awakenings: cut 47%, 17-32 bars 26%, 5-8 only 5%
    "industrial": {1: 0.6, 8: 0.1, 16: 0.3},                  # Brutalismus: 3 of 5 cuts, swaps of 9-10 bars
    "hardcore": {1: 0.52, 8: 0.08, 16: 0.07, 32: 0.33},       # Thunderdome: cut 52%, 17+ bars 33%
}
HOUR_ACCENT_MAX = 2      # an accent move (echo throw, spinback, reverb wash ...) this often an hour at most (fx.RECIPE_HOUR_MAX)
LENGTH_PULL = 1.5        # what the whole gap between the measured share and the set's own share is worth (E)
HARDCORE_BPM = 160       # a hard pair this fast is mixed by the Thunderdome lengths, slower by Brutalismus'


def _length_bucket(bars):
    b = int(bars or 0)
    return 1 if b <= 2 else 8 if b <= 8 else 16 if b <= 16 else 32


def _length_ref(style, out, inc):
    """The measured length shares a pair is pulled towards, or None (other styles keep their rulebook)."""
    if style == "techno":
        return LENGTH_SHARES["techno"]
    if style == "hard_techno":
        fast = max(float(out.get("bpm") or 0), float(inc.get("bpm") or 0)) >= HARDCORE_BPM
        return LENGTH_SHARES["hardcore" if fast else "industrial"]
    return None


RULE_STEP = 0.15         # what each place down the rulebook's order costs in the ranking
REPEAT = 0.3             # what a third same move in a row costs (not the style's everyday move)
# The everyday move (a techno bass swap) a third time in a row outside calm phases: at the same length it
# costs REPEAT_DEFAULT, at another length half of it; a DJ who performs varies move and length (E, research
# 2.1/5.3: Awakenings 19 transitions, bass swaps 21%, no run of three alike). Calm phases keep their habit.
REPEAT_DEFAULT = 0.45
REPEAT_SAME = 1.0         # any move at the same length a third time in a row, outside calm phases (E)
NOVELTY = 0.3             # a move not among the last NOVELTY_WINDOW mixes, in a lively phase (E: a performing DJ
NOVELTY_WINDOW = 3        # varies cut, swap, loop, filter and breakdown moves; setstats 3: 3-4 techniques per set)
NOVELTY_FRONT = 0.6       # ... in the first FRONT_MIXES mixes of a hot start: a performing DJ shows the range early (E)
FRONT_MIXES = 8
LIVELY_ENERGY = 0.5       # phases from this energy on get the variety push
CRITIC_WEIGHT = 1.0      # the transition critic's score (critic.py) counts this much (0: rules only)
LEARNER_WEIGHT = 0.6     # a learner technique score (-1..1) counts this much ...
LEARNER_CLEAR = 0.2      # ... and only from this size on: weaker evidence leaves the rulebook's order alone


def learner_bonus(score):
    """The learner's say in the ranking: bounded, and nothing for weak evidence,
    so the rulebook's first choice wins unless the listening clearly says otherwise."""
    try:
        s = max(-1.0, min(1.0, float(score or 0.0)))
    except (TypeError, ValueError):
        return 0.0
    return LEARNER_WEIGHT * s if abs(s) >= LEARNER_CLEAR else 0.0


LEVEL_NOTES = critic.LEVEL_NOTES


def _level_faulted(notes):
    """True when the critic's notes hold a level fault (critic.level_faults)."""
    return any(n.startswith(LEVEL_NOTES) for n in notes)


GROOVE_DB = 4.0       # a bar is in the groove when its next 4 bars are this close to the track's loud level
GROOVE_REPAIR_BARS = 96  # ... for a no-grid move the level repair looks this far (a long build-up intro)
GROOVE_BARS = 32      # how far into the incoming the groove start is looked for


def _groove_start(track, start, limit, bars=None):
    """The first downbeat from `start` (at most GROOVE_BARS bars on, before `limit`)
    whose next 4 bars play within GROOVE_DB of the track's loud level (its measured
    beats, steady), or None when that is already `start` or nowhere near."""
    downs = rulebook._energy_downbeats(track)
    if not downs:
        return None
    K = levels.steady(track)[0]
    if not len(K):
        return None
    kdb = 10 * np.log10(np.maximum(K, 1e-12))
    loud = float(np.percentile(kdb, 75))
    k0 = rulebook.bar_index(track, start)
    for k in range(k0, min(k0 + (bars or GROOVE_BARS), len(downs) - 4)):
        t = float(downs[k])
        if t > limit:
            return None
        b = levels.beat_index(track, t)
        part = kdb[b:b + 4 * levels.BEATS]
        if len(part) and float(np.mean(part)) >= loud - GROOVE_DB:
            return None if k == k0 else t
    return None


REPAIR_MOVES = 3      # moves (in rank order) the level repair tries other placements for


def _level_repair(ranked, placed, verdicts, level_only, places, critique, extra=()):
    """The ranked choice is level-faulted (a step, a hole, a bass drop the listener
    hears): the best-ranked placed move that is clean, else the first of the top
    moves (and a cut) at another start or entry that is clean. Updates placed and
    verdicts; returns the move, the original choice when nothing is clean."""
    for tb in ranked:
        if tb[0] != "segue" and not _level_faulted(verdicts[tb][1]):
            return tb
    tries = [tb for tb in ranked[:REPAIR_MOVES]]
    if ("cut", 1) not in tries:
        tries.append(("cut", 1))
    # the style's other no-grid moves last: an echo throw or reverb wash covers a quiet intro a cut leaves as a hole
    tries += [tb for tb in extra if tb not in tries]
    for tb in tries:
        for s, e, size in places(*tb):
            if level_only(tb[0], size, s, e) < 0:
                continue
            key = (tb[0], size)
            v = critique(key, (s, e))
            if not _level_faulted(v[1]):
                placed[key] = (s, e, None)
                verdicts[key] = v
                return key
    return ranked[0]


def choose_transition(out, inc, learner=None, rng=None, explore_allowed=True, phase=None, mix_out=None,
                      play_from=None, hard=False, phase_energy=None, recent=(), quick=False, recent_bars=(),
                      front=False, lengths=(), hour=(), no_clash=False):
    """Length (bars), technique, start and incoming entry for going from `out` into `inc`.

    `hour`: the techniques of the set's transitions in the last hour (an accent move such as an echo
    throw or a spinback at most fx.RECIPE_HOUR_MAX times an hour, as the effects).
    `lengths`: the bars of every transition so far in the set; in a lively techno, hard techno or hardcore
    phase the choice leans towards the measured length shares (LENGTH_SHARES, setstats).

    `mix_out`: where the planner mixes `out` out (mix_points; long tracks earlier
    than the analysed point); `play_from`: where `out` itself started. The
    result's `start` is where the mix begins: that mix_out, or an earlier phrase
    start when the grid after mix_out is too short for the chosen length.
    `play_from` in the result is where `inc` starts: its mix-in, or a later
    phrase of its intro when the beats before it are irregular.

    The rulebook (rulebook.py) says which moves a DJ would use for this pair: by
    the pair's style (playlists, tempo, a hard phase), tempo gap, key relation,
    grid confidence, room and energy. This function places them on the tracks: a
    beat-matched move only where both grids are regular over the whole mix plus
    LEAD_BARS (grid_regular), a loop only where loop_ok; the no-grid fallbacks
    (echo throw, cut, ...) only when no beat-matched move fits. The learner then
    reorders the placed moves, bounded (learner_bonus): it never adds a move the
    rulebook left out. Exploration picks among the same moves.

    `quick`: the order search's estimate (thousands of pairs): placements and
    moves are judged on the heard level alone (levels.checks), not the whole critic.
    """
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    gap = tempo_gap(work_bpm(out), work_bpm(inc))
    # beat matching runs on the analysed grids, so their own tempos must be close
    direct = abs(inc["bpm"] - out["bpm"]) / out["bpm"] * 100 if out["bpm"] else 100.0
    key_ok = camelot_compatible(out.get("camelot"), inc.get("camelot"))
    conf = min(out.get("downbeat_confidence") or 0, inc.get("downbeat_confidence") or 0)
    bar = out["bar_seconds"] or 2.0
    in_bar = inc.get("bar_seconds") or bar
    if mix_out is None:
        mix_out = out.get("mix_out") or out.get("duration") or 0.0
    mix_out = float(mix_out)
    end = grid_end(out)
    starts = mix_starts(out, mix_out, bar, play_from)
    out_room = max(0.0, (end - starts[-1]) / bar)       # the most an earlier start can give
    intro_end = float(inc.get("intro_end") or 0)

    def room_from(entry):
        in_room = max(0.0, (intro_end - entry) / in_bar)
        # no intro to blend over means the incoming starts at full energy: keep it short
        return min(out_room, in_room) if in_room else min(out_room, 16)

    out_style, in_style = track_style(out), track_style(inc)
    out_full = rulebook.play_rule(out_style) == "full"
    # a full song starts at its very beginning, never at a later phrase
    entries = [mix_points(inc)[0]] if rulebook.play_rule(in_style) == "full" else entry_points(inc)
    if conf < SOME_CONFIDENCE:
        # unsure model, but steady bars where this mix would run: medium mixes are safe
        # (the 64-bar blends keep asking for the track-wide confidence, see cap below)
        out_lo = min(starts) - LEAD_BARS * bar
        if (downbeats_regular(out, max(0.0, out_lo), end)
                and downbeats_regular(inc, entries[0], entries[0] + (32 + LEAD_BARS) * in_bar)):
            conf_mix = LOCAL_CONF
        else:
            conf_mix = conf
    else:
        conf_mix = conf
    style = rulebook.pair_style(out_style, in_style, hard)
    step = float(inc.get("energy01", 0.5) or 0.5) - float(out.get("energy01", 0.5) or 0.5)
    sit = rulebook.Situation(
        gap=gap, direct=direct, key=rulebook.key_class(out.get("camelot"), inc.get("camelot")), conf=conf_mix,
        tags=rulebook.tags_for(phase_energy, step, room_from(entries[0]), (intro_end - entries[0]) / in_bar,
                               gap, direct, from_club=not out_full, same_style=out_style == in_style))
    allowed = skills.lead(rulebook.moves(style, sit), out, inc, style, sit.tags)    # DJ_SKILLS: off = the rulebook's own
    place = min(rulebook.BREAKDOWN_PLACE, len(allowed))
    allowed[place:place] = rulebook.breakdown_moves(style, sit)
    # a grid that is only fairly regular gets medium-length blends, never the long ones
    cap = 64 if conf >= CONFIDENT else 16

    # never longer than the outro/intro leaves room for (cut and echo need almost none)
    def fit(bars, room):
        return max([b for b in (4, 8, 16, 32, 64) if b <= max(room, 8) and b <= min(bars, cap)] or [8])
    # how long DJs overlap in this playlist and tempo band (scanned mixes), once there
    # is enough of it: it replaces the rule's length for the beat-matched blends,
    # kept inside the style's range (rulebook.clamp_length)
    learned = _call(learner, "transition_lengths", out.get("playlist"), out.get("bpm"), default=None)
    median = learned.get("median_bars") if isinstance(learned, dict) and learned.get("level") else None
    if isinstance(median, (int, float)) and median > 0 and key_ok and gap <= 6:
        size = min(LEARNED_LENGTHS, key=lambda b: abs(math.log2(b) - math.log2(max(median, 1))))
        size = rulebook.clamp_length(style, size)
        allowed = [(tech, size if tech in ("blend", "bass_swap", "loop_blend") else bars) for tech, bars in allowed]

    heard = {}

    def level_only(tech, bars, start, entry):
        key = (tech, bars, start, entry)
        if key not in heard:
            swap = _swap_at(out, inc, tech, bars, start, entry)
            heard[key] = -critic.LEVEL_STEP * len(critic.level_faults(out, inc, tech, bars, start, entry, swap))
        return heard[key]

    def judge(tech, bars, start, entry):
        if quick:
            return level_only(tech, bars, start, entry) * CRITIC_WEIGHT
        swap = _swap_at(out, inc, tech, bars, start, entry)
        return critic.critique(out, inc, tech, bars, start, entry, swap, style)[0] * CRITIC_WEIGHT

    def place_no_grid(tech, bars, into):
        # the latest start with room, unless the critic hears a better one (not a few bars after a drop)
        entry = groove_entry(inc, entries)
        options = [s for s in starts if (end - s) / bar >= bars - 0.01] or starts[-1:]
        if quick:
            options = options[-QUICK_PLACES:]      # the search's estimate: the latest starts only
        best = max(enumerate(options), key=lambda o: (judge(tech, bars, o[1], entry), -o[0]))[1]
        into.setdefault((tech, bars), (best, entry, None))

    # the incoming's drop: entries that land it on the mix end (drop on the one)
    entry_options = list(entries)
    if inc.get("bar_energy") and rulebook.play_rule(in_style) != "full":
        k_in = rulebook.bar_index(inc, entries[0])
        drop = critic.drop_bar(inc, k_in + 1, k_in + LATE_ENTRY_BARS + 8)
        if drop is not None:
            for size in (8, 16, 32):
                t = rulebook.bar_time(inc, drop - size)
                if drop - size >= k_in and t >= entries[0] - 1e-6 and all(abs(t - e) > 0.05 for e in entry_options):
                    entry_options.append(t)

    # where each option can run: every start that leaves the grid room for the whole
    # mix, every entry, a beat-matched one only on regular beats; the first such
    # placement is the rule's, the critic may prefer another one
    placed = {}
    regular_out, regular_in = {}, {}

    def out_ok(s, size):
        if (s, size) not in regular_out:
            regular_out[(s, size)] = grid_regular(out, s - LEAD_BARS * bar, s + size * bar)
        return regular_out[(s, size)]

    def in_ok(e, size):
        if (e, size) not in regular_in:
            regular_in[(e, size)] = grid_regular(inc, e, e + (size + LEAD_BARS) * in_bar)
        return regular_in[(e, size)]
    spots = None
    for tech, bars in allowed:
        if quick and placed:
            break               # the search's estimate: the first move that fits is enough
        if tech in critic.BREAKDOWN_MOVES:
            if spots is None:
                in_end = mix_points(inc)[1] - 2 * MIN_MIX_SECONDS
                hi = min(float(out.get("mix_out") or end), end, mix_out + EARLY_BARS * bar)
                spots = critic.breakdown_spots(out, inc, starts[-1], hi, entries[0], in_end)
            if tech in spots:
                spot = spots[tech]
                size = spot[2] if len(spot) > 2 else bars
                placed.setdefault((tech, size), (spot[0], spot[1], None))
            continue
        if tech not in BEAT_MATCHED:
            place_no_grid(tech, bars, placed)
            continue
        if tech in LOOPS:
            for entry in entries:
                size = fit(bars, room_from(entry))
                entry = groove_entry_for(inc, runup_entry(inc, entry), size, in_bar)
                if not grid_regular(inc, entry, entry + (size + LEAD_BARS) * in_bar):
                    continue
                fitting = [s for s in starts if (end - s) / bar >= size - 0.01]
                # the latest start first (the planned mix point), then the longest loop there
                found = next(((s, lb) for s in fitting for lb in LOOP_BARS
                              if loop_ok(out, s, size, lb, play_from)), None)
                if found:
                    placed.setdefault((tech, size), (found[0], entry, found[1]))
                    break
            continue
        candidates = []
        for entry in entry_options:
            size = fit(bars, room_from(entry))
            entry = groove_entry_for(inc, runup_entry(inc, entry), size, in_bar)
            if not in_ok(entry, size):
                continue
            fitting = [s for s in starts if (end - s) / bar >= size - 0.01] or starts[-1:]
            for s in fitting:
                if out_ok(s, size):
                    candidates.append((size, s, entry))
        if candidates:
            if quick:
                candidates = candidates[:QUICK_PLACES]      # the search's estimate: the rule's first placements
            elif len(candidates) > PRUNE_PLACES:
                # the whole critic only for the placements the heard level likes best
                by_level = sorted(enumerate(candidates), key=lambda c: (-level_only(tech, *c[1]), c[0]))
                candidates = [c for _, c in sorted(by_level[:PRUNE_PLACES])]
            ranked_places = sorted(enumerate(candidates),
                                   key=lambda c: (-judge(tech, c[1][0], c[1][1], c[1][2]), c[0]))
            size, s, entry = ranked_places[0][1]
            placed.setdefault((tech, size), (s, entry, None))
    wide = [False]      # set below: the repair of a no-grid choice looks further for the groove

    def repair_places(tech, bars):
        # every placement of the move the grids allow: (start, entry, bars) latest start
        # first; the incoming may also come in where its groove starts (past a quiet intro;
        # a beat-matched move so that the groove arrives at the mix end)
        if tech in critic.BREAKDOWN_MOVES or tech in LOOPS or tech == "segue":
            return []
        # a cut into a long quiet intro (hardcore: 64 bars of build) may come in where the groove is (B2: hole fix)
        found, groove = [], _groove_start(inc, entries[0], mix_points(inc)[1] - 2 * MIN_MIX_SECONDS,
                                         GROOVE_REPAIR_BARS if tech not in BEAT_MATCHED and wide[0] else None)
        options = list(entry_options if tech in BEAT_MATCHED else entries)
        if groove is not None:
            lead = rulebook.bar_time(inc, rulebook.bar_index(inc, groove) - bars) if tech in BEAT_MATCHED else groove
            if lead >= entries[0] - 1e-6 and all(abs(lead - e) > 0.05 for e in options):
                options.append(lead)
        for entry in options:
            size = fit(bars, room_from(entry)) if tech in BEAT_MATCHED else bars
            if tech in BEAT_MATCHED:
                entry = groove_entry_for(inc, runup_entry(inc, entry), size, in_bar)
                if not in_ok(entry, size):
                    continue
            for s in reversed([s for s in starts if (end - s) / bar >= size - 0.01]):
                if tech not in BEAT_MATCHED or out_ok(s, size):
                    found.append((s, entry, size))
        return found

    matched = any(tech in BEAT_MATCHED or tech in critic.BREAKDOWN_MOVES for tech, _ in placed)
    if not matched:
        # no beat-matched move fits (tempo, key, confidence or irregular beats in a
        # window): the style's no-grid moves, in its order, before any it lists anyway
        fallback = {}
        order = rulebook.fallbacks(style, sit) or [("cut", 1)]
        # hip hop and disco DJs vary their way out (a scratch, then an echo, a spinback)
        if len(order) > 1 and rulebook.variety(style) and rng.random() < rulebook.variety(style):
            order.insert(0, order.pop(rng.choice(range(1, min(3, len(order))))))
        for tech, bars in order:
            place_no_grid(tech, bars, fallback)
        for k, v in placed.items():
            fallback.setdefault(k, v)
        placed = fallback
    allowed = list(placed)
    # a DJ who has a breakdown to work with uses it often, not every time: then the
    # breakdown moves lead (the critic still has its say)
    breaks = [k for k in allowed if k[0] in critic.BREAKDOWN_MOVES]
    if breaks and rng.random() < rulebook.BREAKDOWN_LEAD:
        allowed = breaks + [k for k in allowed if k not in breaks]
    # loop_blend leads when the outgoing drops into a breakdown at the mix start (a blend
    # over a breakdown is weak, over the groove loop strong); loop_bass comes right after
    # the leader when the incoming has an intro of LOOP_BASS_INTRO_BARS to lay the bass loop under
    loop_blend = next((k for k in allowed if k[0] == "loop_blend"), None)
    if loop_blend and _breakdown_after(out, placed[loop_blend][0]):
        allowed.remove(loop_blend)
        allowed.insert(0, loop_blend)
    loop_bass = next((k for k in allowed if k[0] == "loop_bass"), None)
    if loop_bass and (intro_end - placed[loop_bass][1]) / in_bar >= LOOP_BASS_INTRO_BARS - 0.01:
        allowed.remove(loop_bass)
        # A DJ does not do the same move every time: where no breakdown asks for the
        # loop blend, the bass loop leads now and then (LOOP_BASS_SHARE), else it is second.
        lead = allowed[0][0] != "loop_blend" and rng.random() < LOOP_BASS_SHARE
        allowed.insert(0 if lead else min(1, len(allowed)), loop_bass)
    if matched:
        # the style's accents (a scratch-in in hip hop, a spinback into a lift) lead now
        # and then even though a blend fits: at most one, by its share
        for tech, bars, share in rulebook.accents(style, sit):
            if rng.random() < share:
                place_no_grid(tech, bars, placed)
                if (tech, bars) in allowed:
                    allowed.remove((tech, bars))
                allowed.insert(0, (tech, bars))
                break
    # a bass swap out of an outro without kick or bass leaves bars with no bass at all:
    # a blend of the same length goes first then, and the swap itself comes early
    bassless = set()
    for key in [k for k in allowed if k[0] == "bass_swap"]:
        if _window_level(out, placed[key][0], key[1]) < BASSLESS:
            bassless.add(key)
            blend = ("blend", key[1])
            if blend in allowed and allowed.index(blend) > allowed.index(key):
                allowed.remove(blend)
                allowed.insert(allowed.index(key), blend)
    # the same move at the same length twice in a row in a lively phase: the style's no-grid moves (an echo
    # throw, a reverb wash, a cut) join the options, so a third one is never forced by the grid (REPEAT_SAME)
    if (not quick and len(recent) >= 2 and len(recent_bars) >= 2 and recent[-1] == recent[-2]
            and recent_bars[-1] == recent_bars[-2] and phase_energy is not None
            and float(phase_energy) >= rulebook.CALM_ENERGY + 0.1):
        for tb in rulebook.fallbacks(style, sit):
            if tb != (recent[-1], recent_bars[-1]) and tb not in placed:
                place_no_grid(tb[0], tb[1], placed)
                allowed.append(tb)
    # the measured length shares (LENGTH_SHARES): a set short of cuts gets a cut on the phrase among the options
    # (techno only at the peak: outside it techno keeps its long blends, rulebook TECHNO_PEAK_CUT_SHARE)
    ref = _length_ref(style, out, inc) if (not quick and phase_energy is not None and float(phase_energy) >= (
        rulebook.PEAK_ENERGY if style == "techno" else LIVELY_ENERGY)) else None
    done = collections.Counter(_length_bucket(b) for b in lengths)
    want = (lambda b: ref.get(b, 0.0) - done[b] / (len(lengths) + 1)) if ref else (lambda b: 0.0)
    if ref and want(1) > 0.1 and ("cut", 1) not in placed:
        place_no_grid("cut", 1, placed)
        if ("cut", 1) in placed:
            allowed.append(("cut", 1))
    if no_clash and rulebook.far_key_clash(out.get("camelot"), inc.get("camelot")):
        # a hot club set's order is fixed by its slots: a far key clash it could not avoid is never blended,
        # the style's cuts and throws join the options (rulebook.far_key_clash)
        for tb in rulebook.fallbacks(style, sit):
            if tb[0] in NO_GRID and tb not in placed:
                place_no_grid(tb[0], tb[1], placed)
            if tb in placed and tb not in allowed:
                allowed.append(tb)
    context = {"bpm_gap_pct": round(gap, 1) if out["bpm"] and inc["bpm"] else None,
               "key_ok": key_ok, "phase": phase or "?", "style": style,
               "energy_step": round(step, 2)}
    # the critic's verdict on each placed move joins the rulebook's order and the learner
    verdicts = {}
    for tb in allowed:
        s0, e0 = placed[tb][0], placed[tb][1]
        swap = _swap_at(out, inc, tb[0], tb[1], s0, e0)
        verdicts[tb] = ((level_only(tb[0], tb[1], s0, e0), []) if quick
                        else critic.critique(out, inc, tb[0], tb[1], s0, e0, swap, style))
    # never the same move three times in a row (`recent`: the last techniques of the set),
    # unless it is the style's everyday move (a techno bass swap, a hip hop blend)
    default = (rulebook.moves(style, sit) or [(None, 0)])[0][0]
    tired = {t for t in recent[-2:] if len(recent) >= 2 and recent[-1] == recent[-2] == t and t != default}
    # the everyday move a third time in a row, outside calm phases (REPEAT_DEFAULT)
    awake = phase_energy is not None and float(phase_energy) >= rulebook.CALM_ENERGY + 0.1
    lively = phase_energy is not None and float(phase_energy) >= LIVELY_ENERGY
    habit = awake and len(recent) >= 2 and recent[-1] == recent[-2] == default and default is not None
    last_bars = recent_bars[-1] if recent_bars else None
    same2 = (awake and len(recent) >= 2 and len(recent_bars) >= 2 and recent[-1] == recent[-2]
             and recent_bars[-1] == recent_bars[-2])
    window = set(recent[-NOVELTY_WINDOW:])

    def habit_cost(tb):
        cost = 0.0
        if same2 and (tb[0], tb[1]) == (recent[-1], recent_bars[-1]):
            cost += REPEAT_SAME
        elif habit and tb[0] == default:
            cost += REPEAT_DEFAULT if tb[1] == last_bars or last_bars is None else REPEAT_DEFAULT / 2
        if (awake and tb[0] in rulebook.BREAKDOWN_MOVES and len(recent) >= taste.BREAKDOWN_TRANSITIONS_IN_A_ROW
                and all(r in rulebook.BREAKDOWN_MOVES for r in recent[-taste.BREAKDOWN_TRANSITIONS_IN_A_ROW:])):
            cost += REPEAT_SAME      # taste.BREAKDOWN_TRANSITIONS_IN_A_ROW (moves.check BREAKDOWN_IN_A_ROW)
        if (lively and recent and tb[0] not in window and not _level_faulted(verdicts[tb][1])
                and not (tb[0] in rulebook.BREAKDOWN_MOVES and recent[-1] in rulebook.BREAKDOWN_MOVES)):
            cost -= NOVELTY_FRONT if front else NOVELTY          # never towards a move the heard level faults, nor a second breakdown move
        if tb[0] in rulebook.ACCENTS and tb[0] != "segue" and hour.count(tb[0]) >= HOUR_ACCENT_MAX:
            cost += REPEAT_SAME                                   # the same showy exit all hour is a habit
        if ref and not _level_faulted(verdicts[tb][1]):
            cost -= LENGTH_PULL * want(_length_bucket(tb[1]))     # towards the measured length shares
            if tb[1] >= 4 and len(recent_bars) >= 2 and recent_bars[-1] == recent_bars[-2] == tb[1]:
                cost += REPEAT_DEFAULT                            # one length three times in a row is the machine tell
        return cost
    ranked = sorted(allowed, key=lambda tb: -allowed.index(tb) * RULE_STEP + CRITIC_WEIGHT * verdicts[tb][0]
                    + learner_bonus(_call(learner, "technique_score", tb[0], context))
                    - (REPEAT if tb[0] in tired else 0.0) - habit_cost(tb), reverse=True)
    technique, bars = ranked[0]
    if not quick and technique != "segue" and _level_faulted(verdicts[(technique, bars)][1]):
        # a no-grid choice (a cut forced by a tempo step) that leaves a hole: the cut may come in at the groove of
        # a long build-up intro, or an echo throw / reverb wash may cover it (B2: hardcore holes)
        wide[0] = technique not in BEAT_MATCHED
        technique, bars = _level_repair(ranked, placed, verdicts, level_only, repair_places,
                                        lambda tb, p: critic.critique(out, inc, tb[0], tb[1], p[0], p[1],
                                                                      _swap_at(out, inc, tb[0], tb[1], p[0], p[1]), style),
                                        extra=tuple(rulebook.fallbacks(style, sit)) if wide[0] else ())
    if rulebook.far_key_clash(out.get("camelot"), inc.get("camelot")) and technique not in NO_GRID:
        # a far key clash is never mixed with a long overlap: the best cut or throw (rulebook.far_key_clash)
        # (and never one that leaves a level hole: then the repaired choice stays, B2)
        safe = [tb for tb in ranked if tb[0] in NO_GRID and tb in placed and not _level_faulted(verdicts[tb][1])]
        if safe:
            technique, bars = safe[0]
    explore = False
    # an experiment stays close to the rules: one of the next two options, and only
    # when the keys agree (a chop or loop into a clashing key is a test of nothing)
    if explore_allowed and key_ok and len(ranked) > 1 and _call(learner, "should_explore", rng, default=False):
        technique, bars = rng.choice(ranked[1:1 + EXPLORE_NEAR])
        explore = True
    start, entry, loop_bars = placed[(technique, bars)]
    # beat-matched techniques run both decks at the outgoing tempo; the no-grid ones
    # (echo, cut, spinback, ...) let the incoming play at its own tempo
    tempo = out["bpm"] if technique in BEAT_MATCHED else inc["bpm"]
    result = {"bars": int(bars), "technique": technique, "tempo": round(float(tempo), 2),
              "key_ok": bool(key_ok), "explore": explore, "start": round(float(start), 3),
              "play_from": round(float(entry), 3)}
    if loop_bars:
        result["loop_bars"] = int(loop_bars)
    score, notes = verdicts[(technique, bars)]
    if notes or score:
        result["critic"] = {"score": score, "notes": notes[:6]}
    if technique in BEAT_MATCHED and inc.get("bar_energy"):
        k_in = rulebook.bar_index(inc, entry)
        if critic.level(inc, k_in) < critic.QUIET and critic.drop_bar(inc, k_in + 1, k_in + bars) == k_in + int(bars):
            result["shape"] = "intro_layer"     # the outgoing's groove carries the beatless intro to its drop
    fx = rulebook.fx_for(technique)
    if technique == "bass_swap":
        sa = _swap_at(out, inc, technique, bars, start, entry)
        if sa != 0.5:
            fx = dict(fx or {}, swap_at=sa)    # the lows swap where the outgoing drops its kick
    if technique == "segue":
        # in time, not on the grid: a crossfade over the outgoing fade-out, or a gap
        if out_full:
            _, overlap, pause = rulebook.segue_point(out, out_style)
            max_overlap, gap_s = rulebook.segue_params(style)
            overlap = min(overlap, max_overlap)
            pause = 0.0 if overlap else max(pause, gap_s)
        else:
            overlap, pause = min(4.0, rulebook.segue_params(style)[0]), 0.0
        fx = {"gap_seconds": round(float(pause), 2), "overlap_seconds": round(float(overlap), 2)}
        result["bars"] = int(round(overlap / bar)) if overlap else 0
    if fx:
        result["fx"] = fx
    return result


def _reasons(prev, track, phase, transition_in):
    why = []
    if phase["genres"] and track["playlist"] in phase["genres"] + list(phase.get("also") or []):
        why.append(f"fits the {phase['name']} ({track['playlist'].replace('_', ' ')})")
    else:
        why.append(f"energy fits the {phase['name']}")
    if prev:
        why.append(f"{prev.get('camelot') or '?'} -> {track.get('camelot') or '?'}")
        diff = work_bpm(track) - work_bpm(prev)
        why.append(f"{diff:+.0f} bpm")
    if transition_in and transition_in.get("explore"):
        why.append("trying a different transition on purpose")
    return why


def build_plan(event, sequence, learner=None, rng=None, start_seconds=0.0):
    """The contract's response: set times, mix points and a transition per track.
    A track's mix_out is where its transition starts (choose_transition may move
    it to an earlier phrase); the next track's set_time follows from it. A track's
    play_from is its mix-in, or the later intro phrase its transition in chose
    because the beats before it are irregular."""
    learner = learner or NeutralLearner()
    rng = rng or random.Random()
    return _build_from(event, sequence, learner, rng, [], 0, start_seconds, None, False)


FIRST_MIX_SECONDS = 120   # a hot start mixes into the second record about this soon (coordinator 12-21: 1.5-2.5 min)


def _hot_first_start(t, play_from, mix_out):
    """Where the opening record of a peak request starts: on a phrase (8 bars) in its groove about
    FIRST_MIX_SECONDS before its mix-out, so the first mix comes at ~2 min, not after a 4-min intro;
    its own start when the record is that short already or no groove phrase is found."""
    if mix_out - play_from <= FIRST_MIX_SECONDS + 30:
        return play_from
    energy = t.get("bar_energy") or []
    k = rulebook.bar_index(t, mix_out - FIRST_MIX_SECONDS)
    k -= k % 8
    while k > 0:
        at = rulebook.bar_time(t, k)
        if at <= play_from + 1e-6:
            break
        if not energy or (k < len(energy) and energy[k] >= critic.QUIET):
            return round(at, 3)
        k -= 8
    return play_from


def _build_from(event, sequence, learner, rng, tracks, i0, clock, entry, last_explored, old=None, resume=None):
    """build_plan's walk from sequence[i0] on, after the built `tracks` (sequence[:i0]). With `old` (an
    earlier build of the same tracks from index `resume` on): once the walk reaches `resume` with the same
    entry and phase as before, the rest is that old build moved in time (vary_runs: only a window changes)."""
    for i in range(i0, len(sequence)):
        t = sequence[i]
        if old is not None and resume is not None and i >= resume and entry is not None:
            o = old[i]
            if (o["track_id"] == t["track_id"] and abs(float(o["play_from"]) - entry) < 1e-3
                    and all(phase_at(event, float(x["set_time"]) + clock - float(o["set_time"])) is
                            phase_at(event, float(x["set_time"])) for x in old[i:])):
                shift = clock - float(o["set_time"])
                for x in old[i:]:
                    y = dict(x)
                    y["set_time"] = round(float(x["set_time"]) + shift, 1)
                    tracks.append(y)
                return tracks
        nxt = sequence[i + 1] if i + 1 < len(sequence) else None
        phase = phase_at(event, clock)
        play_from, mix_out = mix_points(t, phase)
        if entry is not None:       # a late entry (on the drop) picks its mix-out again from there (setflow)
            play_from, mix_out = setflow.points_from(t, phase, entry, mix_out, _mix_points, least_play(t, phase))
        elif i == 0 and taste.starts_hot(event):
            play_from = _hot_first_start(t, play_from, mix_out)
        transition, entry = None, None
        if nxt:
            transition = choose_transition(t, nxt, learner, rng, explore_allowed=not last_explored,
                                           phase=phase["name"], mix_out=mix_out, play_from=play_from,
                                           hard=bool(phase.get("hard")), phase_energy=phase.get("energy"),
                                           recent=tuple(x["transition"]["technique"] for x in tracks[-NOVELTY_WINDOW:]),
                                           recent_bars=tuple(x["transition"]["bars"] for x in tracks[-NOVELTY_WINDOW:]),
                                           front=i < FRONT_MIXES and taste.starts_hot(event),
                                           no_clash=event.get("_slot_notes") is not None,     # a hot club set (_hot_set)
                                           lengths=tuple(x["transition"]["bars"] for x in tracks if x.get("transition")),
                                           hour=tuple(x["transition"]["technique"] for x in tracks
                                                      if x.get("transition") and float(x["set_time"]) > clock - 3600.0))
            mix_out = transition.pop("start")
            entry = transition.pop("play_from")
            last_explored = transition["explore"]
        prev_transition = tracks[-1]["transition"] if tracks else None
        tracks.append({
            "track_id": t["track_id"], "title": t["title"], "artist": t["artist"], "playlist": t["playlist"],
            "bpm": round(float(t["bpm"]), 2), "camelot": t.get("camelot"), "energy": t.get("energy01"),
            "set_time": round(clock, 1), "play_from": round(play_from, 3), "mix_out": round(mix_out, 3),
            "transition": transition,
            "reasons": _reasons(sequence[i - 1] if i else None, t, phase, prev_transition),
        })
        clock += max(1.0, mix_out - play_from)
        if transition and transition.get("technique") == "segue":      # a pause between two songs
            clock += float((transition.get("fx") or {}).get("gap_seconds") or 0.0)
    return tracks


def _rebuild_swapped(event, sequence, tracks, k, learner, seed, start_seconds, m=None):
    """The set with sequence[k] and sequence[m] (default k + 1, m > k) swapped: rebuilt from track k - 1
    (whose transition changes) until the walk joins the old build again, then the old build moved in time."""
    m = k + 1 if m is None else m
    seq2 = list(sequence)
    seq2[k], seq2[m] = seq2[m], seq2[k]
    j = max(0, k - 1)
    prefix = [dict(x) for x in tracks[:j]]
    if j == 0:
        built = _build_from(event, seq2, learner, random.Random(seed), [], 0, start_seconds, None, False,
                            old=tracks, resume=m + 2)
    else:
        built = _build_from(event, seq2, learner, random.Random(seed), prefix, j, float(tracks[j]["set_time"]),
                            float(tracks[j]["play_from"]), bool((tracks[j - 1].get("transition") or {}).get("explore")),
                            old=tracks, resume=m + 2)
    return seq2, built


VARY_TRIES = 8       # swaps the run repair tries per set (each rebuilds the set once)
VARY_SLACK = 0.3     # the set's summed critic score may fall at most this much for a broken run (E)


def _runs(event, tracks):
    """Indices i where transitions i-2, i-1, i are the same move at the same length in a lively phase."""
    out = []
    for i in range(2, len(tracks) - 1):
        keys = [((tracks[k].get("transition") or {}).get("technique"), (tracks[k].get("transition") or {}).get("bars"))
                for k in (i - 2, i - 1, i)]
        if keys[0] == keys[1] == keys[2] and keys[0][0] and \
                float(phase_at(event, tracks[i]["set_time"]).get("energy") or 0) >= LIVELY_ENERGY:
            out.append(i)
    return out


def _steps_ok(old, new):
    """A repair never makes the set's biggest tempo step worse than 6 % or than it already was."""
    big = lambda seq: max((tempo_gap(work_bpm(a), work_bpm(b)) for a, b in zip(seq, seq[1:])), default=0.0)
    return big(new) <= max(6.0, big(old)) + 1e-6


def _plan_verdict(tracks):
    """(level-faulted transitions, summed critic score) of a built set."""
    faulted, total = 0, 0.0
    for t in tracks[:-1]:
        c = (t.get("transition") or {}).get("critic") or {}
        faulted += _level_faulted(c.get("notes") or [])
        total += float(c.get("score") or 0.0)
    return faulted, total


def vary_runs(event, sequence, tracks, learner, seed, start_seconds=0.0):
    """REPEAT_SAME's last resort: a run of three same moves the grid forced (hardcore's tempo steps: only a
    cut is clean) is broken by swapping two neighbouring tracks, when the set gets no level fault more and
    its critic score falls at most VARY_SLACK. Returns (sequence, tracks)."""
    runs = _runs(event, tracks)
    tries = 0
    while runs and tries < VARY_TRIES:
        i = runs[0]
        base = _plan_verdict(tracks)
        best = None
        for k in (i, i + 1, i - 1):
            if tries >= VARY_TRIES or k < 1 or k + 1 >= len(sequence):
                continue
            tries += 1
            seq2, built = _rebuild_swapped(event, sequence, tracks, k, learner, seed, start_seconds)
            v = _plan_verdict(built)
            r2 = _runs(event, built)
            if v[0] <= base[0] and v[1] >= base[1] - VARY_SLACK and len(r2) < len(runs) and _steps_ok(sequence, seq2):
                best = (seq2, built, r2)
                break
        if not best:
            runs = runs[1:]
            continue
        sequence, tracks, runs = best
    return sequence, tracks


def _rebuild_dropped(event, sequence, tracks, d, learner, seed, start_seconds):
    """The set without sequence[d] (d >= 1): rebuilt from track d - 1, whose transition changes."""
    seq2 = sequence[:d] + sequence[d + 1:]
    j = d - 1
    prefix = [dict(x) for x in tracks[:j]]
    if j == 0:
        return seq2, _build_from(event, seq2, learner, random.Random(seed), [], 0, start_seconds, None, False)
    return seq2, _build_from(event, seq2, learner, random.Random(seed), prefix, j, float(tracks[j]["set_time"]),
                             float(tracks[j]["play_from"]),
                             bool((tracks[j - 1].get("transition") or {}).get("explore")))


def _rebuild_repicked(event, sequence, tracks, k, track, learner, seed, start_seconds):
    """The set with sequence[k] replaced by `track`: rebuilt from track k - 1 (setflow re-pick)."""
    seq2 = list(sequence)
    seq2[k] = track
    j = k - 1
    if j <= 0:
        return seq2, _build_from(event, seq2, learner, random.Random(seed), [], 0, start_seconds, None, False)
    prefix = [dict(x) for x in tracks[:j]]
    return seq2, _build_from(event, seq2, learner, random.Random(seed), prefix, j, float(tracks[j]["set_time"]),
                             float(tracks[j]["play_from"]),
                             bool((tracks[j - 1].get("transition") or {}).get("explore")))


REPICK_TRIES = 6      # spares tried per record of a level hole mend_levels left (setflow re-pick) ...
REPICK_SPAN = 4.0     # ... from the unused records within this many % of its tempo


def _repick_holes(event, sequence, tracks, spares, learner, seed, start_seconds):
    """A level hole mend_levels could not mend (no order of these records is clean): the incoming record is
    re-picked from the unused ones of its crate at the closest tempos, when the set gets fewer holes, ends
    as late and no tempo step grows. Returns (sequence, tracks)."""
    for f in list(_faulted_at(tracks)):
        done = False
        for k in (f + 1, f):                 # the incoming first, then the outgoing
            if done or k >= len(sequence) or k < 1 or k >= len(tracks):
                continue
            here = work_bpm(sequence[k])
            phase = setflow.phase_of(event, float(tracks[k]["set_time"]))
            taken = {_song(t) for t in sequence}
            near = sorted((t for t in spares if _song(t) not in taken and _in_crate(t, phase)
                           and tempo_gap(here, work_bpm(t)) <= REPICK_SPAN),
                          key=lambda t: tempo_gap(here, work_bpm(t)))[:REPICK_TRIES]
            base = len(_faulted_at(tracks))
            for t in near:
                seq2, built = _rebuild_repicked(event, sequence, tracks, k, t, learner, seed, start_seconds)
                if built and len(_faulted_at(built)) < base and _steps_ok(sequence, seq2) \
                        and _set_end(built) >= min(_set_end(tracks), float(event["minutes"]) * 60 - 60):
                    sequence, tracks, done = seq2, built, True
                    break
    return sequence, tracks


def _steps_kept(old, new):
    """A set-flow drop never makes the biggest tempo step bigger than setflow.BLOCK_STEP (or than it was)."""
    big = lambda seq: max((tempo_gap(work_bpm(a), work_bpm(b)) for a, b in zip(seq, seq[1:])), default=0.0)
    return big(new) <= max(setflow.BLOCK_STEP, big(old)) + 1e-6


LENGTH_SLACK = 180    # a shaped set ends within this many seconds of the asked length (a record out of a breath)
TRIM_TRIES = 8


def _trim_long(event, sequence, tracks, learner, seed, start_seconds):
    """A shaped set that runs over by more than LENGTH_SLACK leaves a record out, a breath's first (then the
    lift's, the tops'), when it keeps the arc rules, gets no level hole more and still ends in time."""
    if not any(p.get("moment") for p in event.get("phases") or []):
        return sequence, tracks
    want = float(event["minutes"]) * 60
    faults = lambda q, b: setflow.fault_count(setflow.arc_faults(event, q, b, work_bpm))
    order = {"breath": 0, "lift": 1, "top": 2}
    for _ in range(3):
        if _set_end(tracks) <= want + LENGTH_SLACK:
            break
        now, holes = faults(sequence, tracks), len(_faulted_at(tracks))
        places = [(order[m], i) for m, ix in setflow._segments(event, tracks) if m in order for i in ix
                  if 1 <= i < len(sequence) - 2]
        better = None
        for _, d in sorted(places)[:TRIM_TRIES]:
            seq2, built = _rebuild_dropped(event, sequence, tracks, d, learner, seed, start_seconds)
            if built and want - LENGTH_SLACK <= _set_end(built) and faults(seq2, built) <= now \
                    and len(_faulted_at(built)) <= holes and _steps_kept(sequence, seq2):
                better = (seq2, built)
                break
        if not better:
            break
        sequence, tracks = better
    return sequence, tracks


ARC_GATE_ROUNDS = 6   # repairs the arc gate tries on the finished plan
ARC_GATE_GIVE = 30    # s a repair may end the set earlier
HALF_TIME_GIVE = 120  # s past SHORT_OK a thin set may end short to keep half-time records out of the peak


def _arc_gate(event, sequence, tracks, learner, seed, start_seconds, pool, played, by_id, clash, keep_first=False):
    """The arc rules (setflow.arc_faults) checked on the finished plan, after every rebuild: a half-time
    record leaves a top or the final (the set may end SHORT_OK short), else setflow.arc_repair swaps or
    re-picks records; a change stays only when the rebuilt set breaks fewer rules, gets no level hole more
    and ends as late. Repeats until the plan passes or nothing helps. Returns (sequence, tracks)."""
    if not any(p.get("moment") for p in event.get("phases") or []):
        return sequence, tracks
    played = list(played or [])
    faults = lambda q, b: setflow.fault_count(setflow.arc_faults(event, q, b, work_bpm))
    want = float(event["minutes"]) * 60

    def weak(q, b):                  # the set ends on a drain (setflow.weak_ending)
        return setflow.weak_ending(event, b, lambda i: setflow.rank(q[i]), lambda i: work_bpm(q[i]),
                                   lambda i: setflow._half_time(q[i], work_bpm(q[i])))

    def ridden(q, built):            # the last record rides out, as in the finished plan
        if built:
            built[-1] = dict(built[-1])
            setflow.ride_out(event, built[-1], q[-1])
        return built
    for _ in range(ARC_GATE_ROUNDS):
        now = faults(sequence, tracks)
        if not now:
            break
        holes = len(_faulted_at(tracks))
        drained = weak(sequence, tracks)
        better = None
        for d in setflow.half_time_in_peak(event, sequence, tracks, work_bpm):
            if 1 <= d < len(sequence):
                seq2, built = _rebuild_dropped(event, sequence, tracks, d, learner, seed, start_seconds)
                built = ridden(seq2, built)
                if built and _set_end(built) >= want - setflow.SHORT_OK - HALF_TIME_GIVE and len(_faulted_at(built)) <= holes \
                        and faults(seq2, built) < now and _steps_kept(sequence, seq2) and (drained or not weak(seq2, built)):
                    better = (seq2, built)
                    break
        if not better:
            taken = {_song(t) for t in sequence} | {_song(by_id[i]) for i in played if i in by_id}
            spares = [t for t in pool if t["track_id"] not in played and _song(t) not in taken
                      and t["playlist"] not in (event.get("avoid") or [])]
            order = setflow.arc_repair(event, sequence, tracks, work_bpm, clash, keep_first=keep_first, spares=spares,
                                       fits=lambda t, i: _in_crate(t, setflow.phase_of(event, float(tracks[i]["set_time"]))))
            if order:
                built = ridden(order, build_plan(event, order, learner, random.Random(seed), start_seconds))
                if built and faults(order, built) < now and len(_faulted_at(built)) <= holes \
                        and _set_end(built) >= min(_set_end(tracks), want - 60) - ARC_GATE_GIVE \
                        and (drained or not weak(order, built)):
                    better = (order, built)
        if not better:
            break
        sequence, tracks = better
    return sequence, tracks


HOT_LENGTH_TRIES = 2  # rebuilds that bring a hot set's length to the asked minutes


def _hot_crate(event, pool, played):
    """The records a hot club set may play: its peak's playlists, unique songs (the hotter file),
    none already played; inside the peak's tempo band unless the crate is small (then all, but
    its slowest outliers)."""
    peak = max(event["phases"], key=lambda p: float(p.get("energy") or 0.0))
    names = set(peak.get("genres") or [])
    avoid = set(event.get("avoid") or [])
    gone = {_song(t) for t in pool if t["track_id"] in set(played)}
    best = {}
    for t in pool:
        if t["playlist"] in names and t["playlist"] not in avoid and t["track_id"] not in set(played) \
                and _song(t) not in gone:
            k = _song(t)
            if k not in best or setflow.rank(t) > setflow.rank(best[k]):
                best[k] = t
    crate = list(best.values())
    lo, hi = peak.get("bpm") or (0, 1e9)
    inside = [t for t in crate if lo * 0.97 <= work_bpm(t) <= hi * 1.03]
    if len(inside) >= 40:
        return inside
    crate.sort(key=work_bpm)
    return crate[int(len(crate) * setflow.OUTLIER_SHARE):] if len(crate) >= 10 else crate


def _hot_set(event, pool, played, start, learner, rng, seed, elapsed, head, said):
    """setflow.build_peak for a hot club request: the order by construction, then the
    transitions on that fixed order (build_plan), rebuilt once when the set's length is off by
    more than LENGTH_SLACK. Sets event["phases"] to the slots. Returns (sequence, tracks, slots)."""
    setflow.mark_songs(pool)
    setflow.mark_heat(pool, work_bpm)
    crate = _hot_crate(event, pool, played)
    keys = lambda a, b: harmonic_score(a.get("camelot"), b.get("camelot"))
    warm = not re.search(_GO_HARD, (said or "").lower())
    want = float(event["minutes"]) * 60
    minutes = float(event["minutes"])
    base = [dict(p) for p in event["phases"]]
    best = None
    for _ in range(HOT_LENGTH_TRIES):
        ev = dict(event, phases=[dict(p) for p in base], minutes=minutes)
        order, slots, phases, notes, heat = setflow.build_peak(ev, crate, work_bpm, keys, play_target, warm, start,
                                                       lambda a, b: rulebook.far_key_clash(a.get("camelot"), b.get("camelot")),
                                                       random.Random(seed))
        event["phases"], event["_shaped"], event["_slot_notes"] = phases, True, notes
        seq = order[:head] if head else order
        tracks = build_plan(event, seq, learner, random.Random(seed), elapsed)
        end = _set_end(tracks) if tracks else 0.0
        if best is None or abs(end - want) < abs(best[3] - want):
            best = (seq, tracks, slots, end, phases, notes, heat)
        if head or not tracks or abs(end - want) <= LENGTH_SLACK or notes:
            break
        minutes = minutes * want / max(60.0, end)
    seq, tracks, slots, _, phases, notes, heat = best
    depth = setflow.breath_depth(dict(event, phases=base))
    event["phases"], event["_slot_notes"], event["_slot_rules"] = phases, notes, {"breath_depth": depth}
    while tracks and not head and not warm and not start and slots[:2] == ["lift", "lift"]:
        # go loco: the first top starts by setflow.GO_LOCO_FIRST_TOP; plays ran long, so the lift loses its second
        # record (both open hot: GO_LOCO_FIRST; the hotter one goes, so every top still beats the lift)
        top_at = next((float(e["set_time"]) for e, m in zip(tracks, slots) if m == "top"), 0.0)
        if top_at <= setflow.GO_LOCO_FIRST_TOP:
            break
        seq, slots = seq[:1] + seq[2:], slots[:1] + slots[2:]
        tracks = build_plan(event, seq, learner, random.Random(seed), elapsed)
    if tracks and not head:
        seq, tracks = _hot_holes(event, seq, tracks, slots, crate, learner, seed, elapsed, heat)
    for entry, slot, rec in zip(tracks, slots, seq):
        entry["slot"] = slot
        entry["slot_heat"] = round(heat(rec), 4)       # the crate heat the slot rules were built on
    return seq, tracks, slots


HOT_HOLE_TRIES = 18    # rebuilds a hot club set may spend on its level holes
HOT_HOLE_SPAN = 3.0    # ... % its replacement may differ in tempo (the slot rules still check the climb)
HOT_HOLE_PICKS = 10    # ... the records nearest in heat it tries in a faulted record's place


def _hot_holes(event, seq, tracks, slots, crate, learner, seed, elapsed, heat=None):
    """A level hole in a hot club set (no technique joins two records cleanly) is mended by playing
    another record of the crate in the place of its incoming (else its outgoing): one at the same
    tempo (within setflow.SLOT_WINDOW), nearest in heat, and only when the set still keeps every slot
    rule (setflow.slot_faults) and adds no far key clash. Never the opener nor the last record.
    Returns (sequence, tracks)."""
    clash = lambda a, b: rulebook.far_key_clash(a.get("camelot"), b.get("camelot"))
    tries = 0
    while tries < HOT_HOLE_TRIES:
        faults = _faulted_at(tracks)
        if not faults:
            break
        used = set().union(*(setflow._tunes(t) for t in seq))
        heat_of = heat or setflow.rank
        better = None
        for f in faults:
            for k in (f + 1, f):
                if k <= 0 or k >= len(seq) - 1 or better or tries >= HOT_HOLE_TRIES:
                    continue
                old = seq[k]
                cands = [t for t in crate if not (setflow._tunes(t) & used)
                         and abs(setflow._signed(work_bpm(old), work_bpm(t))) <= HOT_HOLE_SPAN
                         and not clash(seq[k - 1], t) and not clash(t, seq[k + 1])]
                cands.sort(key=lambda t: abs(heat_of(t) - heat_of(old)))
                for t in cands[:HOT_HOLE_PICKS]:
                    seq2 = seq[:k] + [t] + seq[k + 1:]
                    if not all(
                            p == c for p, c in setflow.slot_faults(seq2, slots, work_bpm, heat_of,
                                                                    (event.get("_slot_rules") or {}).get("breath_depth", setflow.BREATH_DEPTH)).values()):
                        continue
                    tries += 1
                    built = build_plan(event, seq2, learner, random.Random(seed), elapsed)
                    if len(_faulted_at(built)) < len(faults) and abs(_set_end(built) - _set_end(tracks)) <= LENGTH_SLACK:
                        better = (seq2, built)
                        break
                    if tries >= HOT_HOLE_TRIES:
                        break
        if not better:
            break
        seq, tracks = better
    return seq, tracks


def _set_end(tracks):
    last = tracks[-1]
    return float(last["set_time"]) + float(last["mix_out"]) - float(last["play_from"])


LEVEL_TRIES = 16     # swaps the level repair tries per set (each rebuilds a window of the set once)
LEVEL_DROP_SLACK = 60  # ... and a set may end this much past SHORT_SET_SECONDS for a skipped record (E)
LEVEL_REACH = 3      # ... and how far away the track it trades the faulted incoming with may sit


def _faulted_at(tracks):
    """Indices of transitions whose critic heard a level fault (a hole, a step, a lost bassline)."""
    return [i for i, t in enumerate(tracks[:-1])
            if _level_faulted(((t.get("transition") or {}).get("critic") or {}).get("notes") or [])]


def mend_levels(event, sequence, tracks, learner, seed, start_seconds=0.0):
    """A transition the level check still faults (no move between those two tracks is clean, often late
    in a short set when the pool runs thin) is mended by swapping two neighbouring tracks, when the set
    gets fewer level faults and no more same-move runs; when no order is clean, by leaving the faulted
    incoming out if the set still ends within SHORT_SET_SECONDS (+ LEVEL_DROP_SLACK) of the asked length (a hole is a fault, a run
    of one move only a habit: the drop may add one run, which vary_runs gets a second go at). Returns (sequence, tracks)."""
    tries = 0
    todo = _faulted_at(tracks)
    while todo and tries < LEVEL_TRIES:
        f = todo[0]
        base, runs = _plan_verdict(tracks), len(_runs(event, tracks))
        best = None
        n = len(sequence)
        pairs = [(k, k + 1) for k in (f + 1, f, f - 1)]       # neighbours first, then the incoming trades places
        pairs += [(f + 1, f + 1 + d) for d in range(2, LEVEL_REACH + 1)] + [(f + 1 - d, f + 1) for d in range(2, LEVEL_REACH + 1)]
        for k, m in pairs:
            if tries >= LEVEL_TRIES or k < 1 or m >= n or m <= k:
                continue
            tries += 1
            seq2, built = _rebuild_swapped(event, sequence, tracks, k, learner, seed, start_seconds, m)
            if _plan_verdict(built)[0] < base[0] and len(_runs(event, built)) <= runs and _steps_ok(sequence, seq2):
                best = (seq2, built)
                break
        if not best and f + 1 < len(sequence) and tries < LEVEL_TRIES:
            # no order is clean: the DJ skips the record that leaves the hole, when the set still ends on time
            tries += 1
            seq2, built = _rebuild_dropped(event, sequence, tracks, f + 1, learner, seed, start_seconds)
            if built and _steps_ok(sequence, seq2) and _plan_verdict(built)[0] < base[0] and len(_runs(event, built)) <= runs + 1 \
                    and _set_end(built) >= float(event["minutes"]) * 60 - SHORT_SET_SECONDS - LEVEL_DROP_SLACK:
                best = (seq2, built)
        if not best:
            todo = todo[1:]
            continue
        sequence, tracks = best
        todo = [i for i in _faulted_at(tracks) if i > f - 2]
    return sequence, tracks


SHORT_SET_SECONDS = 180    # a set this much shorter than asked says why


HEAD_TRACKS = 5      # most tracks a head plan (plan(head=...)) holds


def _in_crate(track, phase):
    """setflow.stretch_plays: the track is of the phase's own playlists and in its tempo band."""
    lo, hi = phase.get("bpm") or (0, 1e9)
    bpm = work_bpm(track)
    return track["playlist"] in phase["genres"] and any(lo * 0.97 <= bpm * k <= hi * 1.03 for k in (0.5, 1.0, 2.0))


def plan(text, library_db, store_path, minutes=None, played=None, nudge=None, previous=None,
         learner=None, llm=None, ask=ask_llm, seed=None, head=None):
    """The whole planner: request in, contract response out. `head`: only the
    first few tracks of the set (fast, "partial": true), so the music starts
    while the whole set plans; the view then asks again with played = the track
    playing and applies the whole set."""
    pool = load_pool(library_db, store_path)
    if not pool:
        raise LookupError("no analysed tracks yet: run scripts/dj_analyze.py first")
    if sound.settings()[0]:                      # the sound experiment (DJ_SOUND_WEIGHT), off by default
        try:
            sound.attach(pool, sound.build(pool, library_db))
        except Exception as e:                   # an experiment never costs a set
            print(f"DJ planner: sound vectors not used ({type(e).__name__})", file=sys.stderr)
            sound.attach(pool, None)
    vibes.attach_pool(pool, store_path, library_db)    # DJ_SKILLS: a genre per record, off by default
    playlists = sorted({t["playlist"] for t in pool if t["playlist"]})
    rng = random.Random(seed)
    event = parse_event(text, playlists, minutes, previous, nudge, llm=llm, ask=ask, bpms=library_bpms(pool))
    mark_hard_phases(event, " ".join(str(x or "") for x in (text, nudge)))
    setflow.set_pace(event)                      # hard techno's own pace, before the moments are cut

    by_id = {t["track_id"]: t for t in pool}
    played = list(played or [])
    start = by_id.get(played[-1]) if played else None     # the raw last id: what is playing NOW
    before = played[:-1] if start else played
    elapsed = sum(playable_seconds(by_id[i]) if i in by_id else 240.0 for i in before)
    prefs = _call(learner, "event_preferences", text, default=None) if learner else None
    prefs = prefs if isinstance(prefs, dict) else None
    head = max(2, min(int(head), HEAD_TRACKS)) if head else None
    # a hot club request (go loco / peak: techno, hard techno, hardcore) is built by construction
    hot = setflow.hot_club(event) and not before
    if hot:
        sequence, tracks, slots = _hot_set(event, pool, played, start, learner, rng, seed, elapsed, head,
                                           " ".join(str(x or "") for x in (text, nudge)))
    else:
        setflow.shape_peaks(event, play_target)
        setflow.stretch_plays(event, pool, playable_seconds, _in_crate, work_bpm)
        setflow.aim_tempos(event, pool, _in_crate, work_bpm)
        sequence = order_tracks(event, pool, learner, rng, start=start, start_seconds=elapsed, exclude=played,
                                prefs=prefs, max_tracks=head)
        tracks = build_plan(event, sequence, learner, rng, elapsed)
    # mixes that start on an earlier phrase make the set a little shorter than the
    # search planned: top it up from the last track (a few rounds at most)
    for _ in range(0 if head or hot else 3):
        if not tracks:
            break
        last = tracks[-1]
        end = last["set_time"] + last["mix_out"] - last["play_from"]
        if end >= event["minutes"] * 60 - 1:
            break
        if end < event["minutes"] * 60 - setflow.SHORT_OK:
            event["borrow"] = True          # a thin crate ran out far too early: borrow from the closest styles
        more = order_tracks(event, pool, learner, rng, start=sequence[-1], start_seconds=last["set_time"],
                            exclude=played + [t["track_id"] for t in sequence], prefs=prefs)
        if event.get("borrow"):
            more = more[:1] + setflow.fitting(sequence, more[1:], work_bpm)      # borrowed records keep the tempo
        if len(more) <= 1:
            break
        sequence = sequence + more[1:]
        tracks = build_plan(event, sequence, learner, random.Random(seed), elapsed)
    if tracks and hot and not head:
        setflow.ride_out(event, tracks[-1], sequence[-1])
        for entry, t in zip(tracks, sequence):
            entry["bpm_work"] = round(float(work_bpm(t)), 2)
        for note in event.get("_slot_notes") or []:
            event.setdefault("notes", []).append(note)
            tracks[-1]["reasons"].append(note)
    if tracks and not head and not hot:
        # set flow (setflow): slower leftovers into the climb, each tempo block calm to hot, then the arc rules
        # on the built set (tops beat the lift, breaths cooler, the final rising, no half-time in the peak)
        keys = lambda a, b: harmonic_score(a.get("camelot"), b.get("camelot"))
        clash = lambda a, b: rulebook.far_key_clash(a.get("camelot"), b.get("camelot"))
        tucked = setflow.tuck_tail(event, sequence, work_bpm, keep_first=bool(start)) or sequence
        order = setflow.ripen(event, tucked, work_bpm, keys, keep_first=bool(start), seconds=playable_seconds,
                              start=elapsed) or (tucked if tucked is not sequence else None)
        for _ in range(3):
            if order:
                built = build_plan(event, order, learner, random.Random(seed), elapsed)
                if _set_end(built) >= min(_set_end(tracks), event["minutes"] * 60 - 60) \
                        and len(_faulted_at(built)) <= len(_faulted_at(tracks)):     # never a level hole more
                    sequence, tracks = order, built
            taken = {_song(t) for t in sequence} | {_song(by_id[i]) for i in played if i in by_id}
            spares = [t for t in pool if t["track_id"] not in played and _song(t) not in taken
                      and t["playlist"] not in (event.get("avoid") or [])]
            order = setflow.arc_repair(event, sequence, tracks, work_bpm, clash, keep_first=bool(start), spares=spares,
                                       fits=lambda t, i: _in_crate(t, setflow.phase_of(event, float(tracks[i]["set_time"]))))
            if not order:
                break
        for d in setflow.half_time_in_peak(event, sequence, tracks, work_bpm):
            if d < 1 or d >= len(sequence):
                continue
            seq2, built = _rebuild_dropped(event, sequence, tracks, d, learner, seed, elapsed)
            if built and _set_end(built) >= event["minutes"] * 60 - setflow.SHORT_OK \
                    and len(_faulted_at(built)) <= len(_faulted_at(tracks)):
                sequence, tracks = seq2, built
        sequence, tracks = vary_runs(event, sequence, tracks, learner, seed, elapsed)
        n_before = len(sequence)
        sequence, tracks = mend_levels(event, sequence, tracks, learner, seed, elapsed)
        if _faulted_at(tracks):
            taken = {_song(t) for t in sequence} | {_song(by_id[i]) for i in played if i in by_id}
            spares = [t for t in pool if t["track_id"] not in played and _song(t) not in taken
                      and t["playlist"] not in (event.get("avoid") or [])]
            sequence, tracks = _repick_holes(event, sequence, tracks, spares, learner, seed, elapsed)
        slack = LEVEL_DROP_SLACK if len(sequence) < n_before else 0.0     # a skipped record, not a thin pool
        if _runs(event, tracks):
            sequence, tracks = vary_runs(event, sequence, tracks, learner, seed, elapsed)
        # a shaped set ends on its anthem, not on a drain (setflow)
        def drop_last(q, b):
            q2, built = _rebuild_dropped(event, q, b, len(q) - 1, learner, seed, elapsed)
            return (q2, built) if built and len(_faulted_at(built)) <= len(_faulted_at(b)) else (q2, None)
        sequence, tracks = setflow.end_on_top(event, sequence, tracks, drop_last, _set_end)
        # the arc rules are a gate on the plan as it will play (after vary, mend and the ending)
        sequence, tracks = _arc_gate(event, sequence, tracks, learner, seed, elapsed, pool, played, by_id, clash,
                                     keep_first=bool(start))
        sequence, tracks = _trim_long(event, sequence, tracks, learner, seed, elapsed)
        sequence, tracks = setflow.end_on_top(event, sequence, tracks, drop_last, _set_end)   # still on the anthem
        setflow.ride_out(event, tracks[-1], sequence[-1])
        for entry, t in zip(tracks, sequence):       # the tempo the set is planned at (a half-time read folded)
            entry["bpm_work"] = round(float(work_bpm(t)), 2)
        last = tracks[-1]
        end = last["set_time"] + last["mix_out"] - last["play_from"]
        if end < event["minutes"] * 60 - SHORT_SET_SECONDS - slack:
            note = (f"the asked styles ran out: the set is {round(end / 60)} of {event['minutes']} minutes "
                    "(a shorter set rather than music nobody asked for)")
            event.setdefault("notes", []).append(note)
            last["reasons"].append(note)
        elif end < event["minutes"] * 60 - 60 and any(p.get("thin") for p in event.get("phases") or []):
            names = sorted({g for p in event["phases"] if p.get("thin") for g in p.get("genres") or []})
            note = (f"a small crate ({', '.join(names[:3])}): the set ends {round(event['minutes'] - end / 60)} "
                    "minutes early rather than drain the tempo, repeat a record or play half-time records in the peak")
            event.setdefault("notes", []).append(note)
            last["reasons"].append(note)
    # performance tricks (tricks.py), one step: in-track ones from a budget per hour per
    # style (track["tricks"]) and one per transition at most (transition["tricks"]), one
    # spacing; their own random stream, so the set itself stays the same
    hooks, vocals = dj_tricks.load_hooks(store_path)
    # perform.py: the one pass for everything performed on top (keys, moves, layers, tricks, effects);
    # with nothing new to place it adds exactly the tricks place_tricks added before
    performed = perform.place(event, sequence, tracks, seed, hooks, vocals, phase_at)
    plan_id = f"p-{time.strftime('%Y%m%d-%H%M')}-{uuid.uuid4().hex[:4]}"
    result = {"plan_id": plan_id, "event": event, "tracks": tracks}
    if any(performed["counts"].get(k) for k in ("keys", "moves", "layers", "fx")) or performed["notes"]:
        result["perform"] = performed
    if head:
        result["partial"] = True
    return result


def save_plan(store_path, request, result):
    conn = sqlite3.connect(store_path, timeout=30)
    try:
        conn.executescript(PLANS_SCHEMA)
        conn.execute("INSERT OR REPLACE INTO dj_plans VALUES (?, ?, ?, ?)",
                     (result["plan_id"], time.time(), json.dumps(request), json.dumps(result)))
        conn.commit()
    finally:
        conn.close()


def load_plan(store_path, plan_id):
    if not os.path.exists(store_path):
        return None
    conn = sqlite3.connect(store_path, timeout=30)
    try:
        conn.executescript(PLANS_SCHEMA)
        row = conn.execute("SELECT plan FROM dj_plans WHERE plan_id=?", (plan_id,)).fetchone()
    finally:
        conn.close()
    return json.loads(row[0]) if row else None
