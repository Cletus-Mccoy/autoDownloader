"""Which artists a track is by, for grouping in the player only: tags and file names are never changed.

YouTube Music's own artist list comes first (library.json, written by vibe/library.py). Text is split only
where that is safe, because a wrong split invents artists: "Earth, Wind & Fire", "Tyler, The Creator" and
"Simon & Garfunkel" are one artist each. When in doubt a text stays whole.
"""

import json
import re

UNKNOWN = "Unknown Artist"

_COMMA = re.compile(r",\s+")
_ALWAYS = re.compile(r"\s*;\s*|\s+[(\[]?(?:feat\.?|ft\.?|featuring)\s+", re.IGNORECASE)
_JOINER = re.compile(r"\s(?:&|and|und|y|et|\+)\s", re.IGNORECASE)
_THE = re.compile(r"the(?:\s|$)", re.IGNORECASE)
_SUFFIX = re.compile(r"(?:jr|sr|inc|ltd|llc|ii|iii|iv)\.?$", re.IGNORECASE)


def split_artists(text, known=frozenset()):
    """The artists in one text. `known`: casefolded names that are certainly one artist.

    - "feat." and ";" always separate two artists; a "&" or "and" never does.
    - ", " separates, except inside a known name, before "Jr." and the like, before "The ..." ("Tyler, The
      Creator") unless that is a known artist itself, and in "X, Y & Z", which may be one band.
    """
    names = []
    for part in _ALWAYS.split((text or "").strip()):
        names += _split_commas(part, known)
    return unique(names)


def _split_commas(part, known):
    tokens = [t.strip() for t in _COMMA.split(part) if t.strip()]
    out, open_from = [], 0        # out[open_from:] may still turn out to be the start of an "X, Y & Z"
    i = 0
    while i < len(tokens):
        # the longest known name that needs its comma or "&"
        end = next((j for j in range(len(tokens), i, -1)
                    if (j - i > 1 or _JOINER.search(tokens[i])) and ", ".join(tokens[i:j]).casefold() in known), None)
        if end:
            out.append(", ".join(tokens[i:end]))
            open_from, i = len(out), end
            continue
        token = tokens[i]
        i += 1
        if _JOINER.search(token):
            out[open_from:] = [", ".join([*out[open_from:], token])]
            open_from = len(out)
        elif out and (_SUFFIX.match(token) or (_THE.match(token) and token.casefold() not in known)):
            out[-1] += ", " + token
        else:
            out.append(token)
    return out


def unique(names):
    """The names once each, in order, whatever their case; brackets left by "(feat. X)" removed."""
    seen = {}
    for name in names:
        name = name.strip()
        if name.endswith((")", "]")) and not re.search(r"[(\[]", name):
            name = name[:-1].strip()
        if name:
            seen.setdefault(name.casefold(), name)
    return list(seen.values())


def youtube_artists(path):
    """{videoId: [{"name", "id"}]} from the cached YouTube Music library; {} without one.

    A cache from before the lists were kept has only the joined text and gives nothing here."""
    try:
        with open(path, encoding="utf-8") as f:
            library = json.load(f)
        lists = [library.get("liked") or [], *(p.get("tracks") or [] for p in library.get("playlists") or [])]
        return {t["videoId"]: t["artists"] for tracks in lists for t in tracks if t.get("artists")}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def known_names(texts, youtube):
    """Casefolded names that are certainly one artist: those YouTube links to an artist page, and texts
    with nothing in them to split on."""
    known = {a["name"].casefold() for listed in youtube.values() for a in listed if a.get("id") and a.get("name")}
    return known | {t.strip().casefold() for t in texts
                    if t and not (_COMMA.search(t) or _ALWAYS.search(t) or _JOINER.search(t))}


def track_artists(artist, album_artist, listed, known):
    """Every artist one track belongs under: YouTube's list, else the artist tag, plus the album artist."""
    names = []
    if listed:
        for a in listed:        # a name without an artist page can be several names in one text
            names += [a["name"]] if a.get("id") else split_artists(a.get("name"), known)
    else:
        names += split_artists(artist, known)
    return unique([*names, *split_artists(album_artist, known)]) or [UNKNOWN]
