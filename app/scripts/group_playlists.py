"""The kept groups of the sorter as read-only playlists for the player.

vibe/groups.py writes group_playlists.json every night (its shape is in
vibe/README.md). This only reads that file and looks its tracks up in the music
library: a YouTube track by its id, so a file that moved since the night is still
found, and else by its path. A track the library does not have stays in the list,
marked as not available.
"""

import hashlib
import json
import os

VERSION = 1


def load(path):
    """(groups, roots) of the file; nothing when it is missing, unreadable or of another version."""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return [], {}
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        return [], {}
    groups = [g for g in doc.get("groups") or [] if isinstance(g, dict) and g.get("name") and g.get("playlist")]
    return groups, doc.get("roots") or {}


def group_id(group):
    """Stays the same as long as the group and its playlist keep their names."""
    return hashlib.sha1(f"{group['playlist']}\0{group['name']}".encode("utf-8")).hexdigest()[:16]


def _finder(library, roots):
    """A function from a track of the file to its library row, or None."""
    by_video, by_path = {}, {}
    for row in library.all_rows():                  # biggest file first, as path_for_video picks
        if row["ext_provider"] == "youtube":
            by_video.setdefault(row["ext_id"], row)
        by_path[os.path.join(row["root"], row["relpath"])] = row

    def find(track):
        row = by_video.get(track.get("id")) if track.get("source") == "youtube" else None
        root = roots.get(track.get("source"))
        if row is None and root and track.get("path"):
            row = by_path.get(os.path.abspath(os.path.join(root, track["path"])))
        return row
    return find


def _tracks(library, group, find):
    out = []
    for track in group.get("tracks") or []:
        row = find(track)
        out.append({**library.public(row), "available": True} if row is not None else
                   {"id": None, "title": track.get("title") or "Unknown title", "artist": track.get("artist") or "",
                    "album": "", "duration": 0, "has_art": 0, "source": track.get("source"), "available": False})
    return out


def _info(group):
    return {"id": group_id(group), "name": group["name"], "kind": "group", "playlist": group["playlist"]}


def overview(library, path):
    """Every group with its numbers and covers, like Library.playlists()."""
    groups, roots = load(path)
    if not groups:
        return []
    find = _finder(library, roots)
    out = []
    for group in groups:
        tracks = _tracks(library, group, find)
        here = [t for t in tracks if t["available"]]
        art = [t["id"] for t in here if t["has_art"]][:4]
        out.append({**_info(group), "tracks": len(here), "missing": len(tracks) - len(here),
                    "duration": sum(t["duration"] or 0 for t in here),
                    "art_track_id": art[0] if art else None, "art_track_ids": art})
    return sorted(out, key=lambda g: (g["playlist"].lower(), g["name"].lower()))


def detail(library, path, gid):
    """One group with its tracks, nearest to the group's sound first; None when there is no such group."""
    groups, roots = load(path)
    group = next((g for g in groups if group_id(g) == gid), None)
    return group and {**_info(group), "tracks": _tracks(library, group, _finder(library, roots))}
