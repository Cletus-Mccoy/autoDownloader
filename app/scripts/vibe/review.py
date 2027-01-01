"""Playlists the owner marked as "to sort out": a pile, not a sound.

Some owners keep a playlist where songs wait until they pick a real one. The
sorter must not learn it as a class, and every song in it belongs on the
Misfiled page, whatever the model thinks. Whether a playlist is such a pile is
never guessed from its name: the owner marks it on the Misfiled page, and with
nothing marked the sorter works as before.

The choice is a list of playlist ids, so a renamed playlist stays marked.
Standard library only: the web app imports this too.
"""

import json
import os

from . import config

FILE = "review_playlists.json"


def load(data_dir=None):
    """The marked playlist ids."""
    try:
        with open(os.path.join(data_dir or config.DATA_DIR, FILE), encoding="utf-8") as f:
            return set(json.load(f)["ids"])
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def save(ids, data_dir=None):
    path = os.path.join(data_dir or config.DATA_DIR, FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"ids": sorted(ids)}, f, indent=2)
    os.replace(tmp, path)


def without(lib, ids):
    """The library minus the marked playlists, for everything that learns from
    or compares playlists. The given library is not changed."""
    if not ids:
        return lib
    return {**lib, "playlists": [p for p in lib.get("playlists", []) if p.get("id") not in ids]}


def titles(lib, ids):
    """The marked playlists' titles: what a model calls them."""
    return {p["title"] for p in lib.get("playlists", []) if p.get("id") in ids}


def cached_titles():
    """The same from the cached library, for a step that does not read the library itself."""
    ids = load()
    if not ids:
        return set()
    try:
        with open(os.path.join(config.DATA_DIR, os.path.basename(config.LIBRARY_FILE)), encoding="utf-8") as f:
            return titles(json.load(f), ids)
    except (OSError, ValueError):
        return set()


def waiting(lib, ids):
    """Every song in a marked playlist, with that playlist as `current`."""
    return [{**t, "current": p["title"]}
            for p in lib.get("playlists", []) if p.get("id") in ids
            for t in p.get("tracks", [])]
