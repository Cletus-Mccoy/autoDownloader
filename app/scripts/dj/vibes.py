"""From a vibe to a genre: which skill profile a track's transitions draw on.

The planner takes a track's style from its playlist name (rulebook.track_style).
The sorter knows more: the playlists, and the kept sub-groups inside a playlist
(vibe/groups.py), together the owner's "vibes". This module maps a vibe name to
a genre of dj/skills.py, so two tracks' vibes select the skills, densities and
bans of their transition (skills.profile).

The mapping is data the owner edits: data/dj/vibes.json, {vibe name: genre}
(a genre of skills.GENRES or a rulebook style; "" or null leaves a vibe
unplaced on purpose). Names not in the file get a first guess from the genre
names they state (GUESS_WORDS, then the rulebook's own style words). A name
that says nothing, or names several genres, stays unplaced and keeps the rulebook's behaviour: a playlist's role is never
inferred beyond what its name states.

Reading only: nothing here touches the sorter's files or needs its vectors.
dj/sound.py (the planner's sound score) also looks up a track's kept groups;
once both are merged the two should share that lookup.
"""

import json
import os

from . import rulebook, skills

VIBES_FILE = "vibes.json"

# First match wins; whole words or phrases, as rulebook.STYLE_WORDS. Only names that state a
# genre: anything vaguer falls through to the rulebook's words or stays unplaced.
GUESS_WORDS = (
    ("ukg", ("uk garage", "ukg", "speed garage", "garage", "bassline", "2 step", "2step")),
    ("tech_house", ("tech house", "techhouse")),
    ("melodic_house", ("melodic house", "melodic techno", "progressive house", "organic house", "afro house")),
    ("bounce", ("hard bounce", "bounce", "neo rave")),
    ("hard_trance", ("hard trance", "hardtrance")),
    ("trance", ("uplifting trance",)),
    ("hard_techno", ("hard tech", "hard techno", "hardtechno", "industrial techno", "schranz", "hardgroove")),
    ("house", ("retro house", "deep house", "house")),
    ("techno", ("acid tech", "acid techno", "peak time", "techno")),
)


def data_file(data_dir):
    return os.path.join(data_dir, "dj", VIBES_FILE)


def _read(path):
    try:
        with open(path) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def load_file(path):
    """The owner's {vibe name (lower case): genre or None} from a vibes file; {} when there is
    none. A value is a genre, or {"genre": ..., "mixed": true, "assumed": true} to say more
    about the choice."""
    out = {}
    for name, value in _read(path).items():
        genre = value.get("genre") if isinstance(value, dict) else value
        out[str(name).strip().lower()] = (str(genre).strip() or None) if genre else None
    return out


def load_table(data_dir):
    """load_file for the vibes file of a data folder."""
    return load_file(data_file(data_dir))


def load_marks(data_dir):
    """{vibe name (lower case): marks} for the entries that carry any: "mixed" (the vibe holds
    more than its genre: worth splitting into groups) and "assumed" (placed without the owner
    saying so)."""
    out = {}
    for name, value in _read(data_file(data_dir)).items():
        if isinstance(value, dict):
            marks = tuple(m for m in ("mixed", "assumed") if value.get(m))
            if marks:
                out[str(name).strip().lower()] = marks
    return out


def _phrases():
    """(phrase, genre), longest phrase first; a phrase of GUESS_WORDS goes before the same
    phrase of the rulebook."""
    seen, out = set(), []
    for genre, words in tuple(GUESS_WORDS) + tuple(rulebook.STYLE_WORDS):
        for w in words:
            if w not in seen:
                seen.add(w)
                out.append((w, genre))
    return sorted(out, key=lambda p: -len(p[0]))


def guess(name):
    """A genre from what a vibe name states, or None. Whole genre names only, the longest
    first ("industrial techno" is not also "techno"), and the name must state one genre: a
    name that lists several ("rnb chanson swing ragga") is a mixed vibe and stays unplaced
    instead of landing on whichever word comes first. Leading order numbers are ignored."""
    text = rulebook._words(name)
    found = set()
    for phrase, genre in _phrases():
        if f" {phrase} " in text:
            found.add(genre)
            text = text.replace(f" {phrase} ", " | ")
    return found.pop() if len(found) == 1 else None


def enabled():
    """DJ_SKILLS: the planner takes a record's genre from its vibe and lets the genre's proven
    skills lead a transition. Off by default."""
    return os.getenv("DJ_SKILLS", "").strip().lower() in ("1", "true", "yes", "on")


def attach(pool, table=None, groups=None):
    """Hand every record of the pool its genre ("_genre", where the planner finds it): from the
    kept group it is in (`groups`: {track id: group name}), else from its playlist. `table`
    False takes the genres away again."""
    for t in pool:
        genre = None
        if table is not False:
            group = (groups or {}).get(t["track_id"])
            genre = track_genre(t.get("playlist"), [group] if group else (), table)
        if genre:
            t["_genre"] = genre
        else:
            t.pop("_genre", None)
    return pool


def genre_of(name, table=None):
    """(genre or None, where it came from: 'table', 'guess' or 'unplaced')."""
    key = str(name or "").strip().lower()
    if table and key in table:
        return table[key], "table" if table[key] else "unplaced"
    found = guess(name)
    return (found, "guess") if found else (None, "unplaced")


def track_genre(playlist, groups=(), table=None):
    """A track's genre: a kept group it belongs to decides before its playlist (a group is the
    finer vibe), the first group that is placed; else the playlist; else None."""
    for name in list(groups or ()) + [playlist]:
        genre, _ = genre_of(name, table)
        if genre:
            return genre
    return None


def transition_profile(out, inc, table=None):
    """skills.profile for two tracks ({playlist, groups}); a track without a genre counts by
    its rulebook style, so an unplaced vibe behaves exactly as before."""
    def genre(track):
        found = track_genre(track.get("playlist"), track.get("groups"), table)
        return found or rulebook.track_style(track.get("playlist"), track.get("bpm"))

    return skills.profile(genre(out), genre(inc))


def placement(names, table=None, marks=None):
    """{placed: {name: (genre, source)}, unplaced: [names], mixed: [names], assumed: [names]}
    for a list of vibe names: what the owner still has to assign or check."""
    placed, unplaced = {}, []
    for name in names:
        genre, source = genre_of(name, table)
        if genre:
            placed[name] = (genre, source)
        else:
            unplaced.append(name)
    marks = marks or {}
    has = lambda name, mark: mark in marks.get(str(name).strip().lower(), ())  # noqa: E731
    return {"placed": placed, "unplaced": unplaced,
            "mixed": [n for n in names if has(n, "mixed")], "assumed": [n for n in names if has(n, "assumed")]}
