"""Make the kept groups of a playlist real: what has to move, and how far it is.

groups.py finds the sounds inside a playlist and remembers the ones the owner
keeps. This plans the step after that: a playlist per group on YouTube Music
with its songs moved out of the source, and, when the owner's own files are
configured, a folder per group inside the playlist's own folder.

Only planning and the job file live here, so all of it can be tested without
YouTube. sort_api.py runs the job, with the same move the review pages use.

Job (split_jobs.json, one per source playlist):

    {"state": "running|stopped|done|undone", "direction": "apply|undo",
     "playlists": {group name: playlist id},
     "moves": [{"videoId", "artist", "title", "target", "done"}],
     "files": [{"from", "to", "done"}],        # relative to the local library
     "waiting": songs without a sound analysis, "error", "started", "finished"}

"done" is where the item is now, so apply works on the items that are not done
and undo on the ones that are: a job can stop anywhere and be continued or
turned round.
"""

import datetime
import os

from . import groups

JOBS_FILE = "split_jobs.json"


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def plan_moves(lib, vectors, title, gs, exclude=()):
    """(moves, waiting): the songs that belong to a kept group, by the membership
    rule of groups.members, and how many songs have no sound analysis yet."""
    source = next((p for p in lib.get("playlists", []) if p["title"] == title), None)
    if source is None:
        raise ValueError(f"unknown playlist {title!r}")
    waiting = sum(t["videoId"] not in vectors for t in source.get("tracks", []))
    rows, M = groups.playlist_tracks(lib, vectors, exclude, min_tracks=1).get(title, ([], None))
    if not rows:
        return [], waiting
    moves, seen = [], set()
    for name, tracks in groups.members(rows, M, gs).items():
        for t in tracks:
            if t["videoId"] in seen:    # groups without a margin may share a track
                continue
            seen.add(t["videoId"])
            moves.append({"videoId": t["videoId"], "artist": t.get("artist"), "title": t.get("title"),
                          "target": name, "done": False})
    return moves, waiting


def plan_files(library_dir, folder, title, gs, local_vectors, downloads_dir=None):
    """The owner's own files that go into <folder>/<group>/. Only files directly in
    the folder: one in a folder below it was put there, by the owner or by us.
    Downloads are never own files, also when the library holds them (downloads_dir)."""
    import numpy as np
    rows = groups.local_tracks(library_dir, {title: folder}, local_vectors, downloads_dir).get(title, [])
    base = os.path.normpath(os.path.join(library_dir, folder))
    rows = [r for r in rows if os.path.dirname(os.path.normpath(r["_path"])) == base]
    if not rows:
        return []
    M = np.vstack([local_vectors[r["videoId"]] for r in rows])
    files, seen = [], set()
    for name, tracks in groups.members(rows, M, gs).items():
        for t in tracks:
            if t["_path"] in seen:
                continue
            seen.add(t["_path"])
            target = os.path.join(base, groups.safe_name(name), os.path.basename(t["_path"]))
            files.append({"from": os.path.relpath(t["_path"], library_dir),
                          "to": os.path.relpath(target, library_dir), "done": False})
    return files


def check_names(lib, title, names, folder_name, own=()):
    """ValueError when a group cannot become a playlist: YouTube allows two
    playlists with one title, but here a title is also the download folder."""
    taken = {folder_name(p["title"]).lower(): p["title"] for p in lib.get("playlists", [])
             if p["title"] not in own}
    seen = {}
    for name in names:
        folder = folder_name(name).lower()
        if not folder:
            raise ValueError(f"{name!r} needs letters or numbers to be a playlist name")
        if folder in taken:
            raise ValueError(f"there is already a playlist {taken[folder]!r}; give the group another name")
        if folder in seen:
            raise ValueError(f"{name!r} and {seen[folder]!r} would share one download folder")
        seen[folder] = name


def merged(old, moves, files, waiting):
    """The job for a new pass: what an earlier pass did stays known, for undo."""
    old = old or {}
    moves_done = [m for m in old.get("moves", []) if m["done"]]
    files_done = [f for f in old.get("files", []) if f["done"]]
    ids = {m["videoId"] for m in moves}
    paths = {f["to"] for f in files}
    return {"state": "running", "direction": "apply", "playlists": dict(old.get("playlists") or {}),
            "moves": [m for m in moves_done if m["videoId"] not in ids] + moves,
            "files": [f for f in files_done if f["to"] not in paths] + files,
            "waiting": waiting, "error": None, "started": now(), "finished": None}


def todo(job, kind):
    """The items of "moves" or "files" the job still has to handle."""
    want = job["direction"] == "undo"
    return [i for i in job[kind] if i["done"] == want and not i.get("gone")]


def holds(job):
    """Whether songs or files are at their group now, or on their way."""
    return bool(job) and (job["state"] == "running" or any(i["done"] for i in job["moves"] + job["files"]))


def summary(job):
    """What the page shows."""
    moves = [m for m in job["moves"] if not m.get("gone")]
    return {**{k: job.get(k) for k in ("state", "direction", "waiting", "error", "started", "finished")},
            "songs": len(moves), "songs_moved": sum(m["done"] for m in moves),
            "files": len(job["files"]), "files_moved": sum(f["done"] for f in job["files"]),
            "per_group": {n: sum(m["done"] and m["target"] == n for m in moves)
                          for n in sorted({m["target"] for m in moves})},
            "holds": holds(job)}


def move_file(library_dir, item, undo=False):
    """Rename one own file to its group's folder, or back. Never overwrites: False
    when the file is not there or the other place is taken."""
    src, dst = (item["to"], item["from"]) if undo else (item["from"], item["to"])
    src, dst = os.path.join(library_dir, src), os.path.join(library_dir, dst)
    if not os.path.isfile(src) or os.path.exists(dst):
        return False
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.rename(src, dst)
    if undo and not os.listdir(os.path.dirname(src)):
        os.rmdir(os.path.dirname(src))
    return True
