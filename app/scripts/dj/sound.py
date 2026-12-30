"""An experiment (card 31): how two records sound, from the sorter's audio vectors.

The planner orders a set on tempo, key, energy and what the learner knows. It
never hears what a record sounds like. The vibe sorter does: it keeps one
vector per track (vibe/embed.py, vibe/local_train.py). This module is a
read-only bridge from the planner's tracks to those vectors, and one extra
score for "b after a":

  close     the more alike two records sound, the better (a smooth set).
  contrast  a middle distance is best: a near-twin in sound costs, and so
            does a far jump. The band comes from this library's own pairs
            (percentiles of the similarity inside a playlist), not from a
            fixed number.
  drift     stay in one of the playlist's kept groups (vibe/groups.py) for
            DRIFT_STAY records, then move to the nearest other group. Where
            a record has no kept group it scores as `contrast`.

Off by default. DJ_SOUND_WEIGHT (0 = off) and DJ_SOUND_SHAPE turn it on;
DJ_SOUND_DIR names the sorter's data folder when it is not vibe's own.

A pair scores nothing (the planner decides as before) when either record has
no vector, or the two vectors come from different models (another backend or
another length). Nothing here writes a file, and no model code is loaded: the
vectors are read from the .npz caches with numpy.

Known limit: the sorter's vector is one 60 s snippet from the middle of the
track. A transition plays an outro over an intro, which may sound different.

dj may read vibe; vibe never imports dj.
"""

import hashlib
import json
import os
import sqlite3

import numpy as np

SHAPES = ("close", "contrast", "drift")
DEFAULT_SHAPE = "contrast"
CONTRAST_BAND = (0.35, 0.70)    # contrast: the best pairs sit between these percentiles of the library's own pairs
DRIFT_STAY = 3                  # drift: this many records in one kept group, then on to the next
DRIFT_LEAVE = 0.5               # drift: what leaving a group early, or staying past DRIFT_STAY, costs (x weight)
MIN_PAIRS = 10                  # fewer pairs than this: no distribution, so close and contrast say nothing
SAMPLE_PER_PLAYLIST = 150       # at most this many records a playlist go into the distribution (evenly picked)


def settings(weight=None, shape=None):
    """(weight, shape) from the arguments or DJ_SOUND_WEIGHT / DJ_SOUND_SHAPE. Weight 0: the term is off."""
    if weight is None:
        try:
            weight = float(os.getenv("DJ_SOUND_WEIGHT", "0") or 0)
        except ValueError:
            weight = 0.0
    if shape is None:
        shape = os.getenv("DJ_SOUND_SHAPE", DEFAULT_SHAPE)
    shape = str(shape or "").strip().lower()
    if shape not in SHAPES or not weight or weight < 0:
        return 0.0, shape if shape in SHAPES else DEFAULT_SHAPE
    return float(weight), shape


def vibe_dir(path=None):
    """The sorter's data folder: the argument, DJ_SOUND_DIR, or vibe's own setting."""
    path = path or os.getenv("DJ_SOUND_DIR", "").strip()
    if path:
        return path
    return _vibe("config").DATA_DIR


def _vibe(name):
    """A module of the vibe package, under either name the app imports it by."""
    import importlib
    if __package__ and "." in __package__:          # scripts.dj -> scripts.vibe
        return importlib.import_module(__package__.rsplit(".", 1)[0] + ".vibe." + name)
    return importlib.import_module("vibe." + name)


def file_key(name, size, mtime):
    """vibe.local_train.file_key from what the player's index already knows (no file is opened)."""
    raw = f"{os.path.basename(name)}|{int(size)}|{int(mtime)}"
    return "lf-" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def track_keys(library_db):
    """{track id: [vector keys to try]} from the player's index: the YouTube id of a download
    (tracks.ext_id, read from the file's tags at scan time) first, then the file key the sorter
    gives an own file. {} when the index cannot be read or is older than the ext_id column."""
    try:
        lib = sqlite3.connect(f"file:{library_db}?mode=ro", uri=True)
    except sqlite3.Error:
        return {}
    try:
        cols = {r[1] for r in lib.execute("PRAGMA table_info(tracks)")}
        if not {"id", "relpath"} <= cols:
            return {}
        ext = "ext_provider, ext_id" if {"ext_provider", "ext_id"} <= cols else "NULL, NULL"
        stat = "size, mtime" if {"size", "mtime"} <= cols else "NULL, NULL"
        out = {}
        for tid, relpath, provider, ext_id, size, mtime in lib.execute(
                f"SELECT id, relpath, {ext}, {stat} FROM tracks"):
            keys = []
            if provider == "youtube" and ext_id:
                keys.append(ext_id)
            if relpath and size is not None and mtime is not None:
                keys.append(file_key(relpath, size, mtime))
            if keys:
                out[tid] = keys
        return out
    except sqlite3.Error:
        return {}
    finally:
        lib.close()


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _unit(v):
    """A unit vector, or None. A piece cache (n, dim) is averaged first, as vibe.groups.track_vectors does."""
    v = np.asarray(v, dtype=np.float32)
    if v.ndim == 2 and len(v):
        norms = np.linalg.norm(v, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        v = (v / norms).mean(axis=0)
    if v.ndim != 1 or not v.size or not np.all(np.isfinite(v)):
        return None
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else None


def load_vectors(wanted, path=None):
    """{key: (space, unit vector)} for the keys in `wanted` that the sorter has a vector for.
    `space` is (backend, length): two vectors compare only inside one space. Reads the playlist
    model's cache (embeddings/<vectors_backend>.npz) and the local folder model's
    (local/vectors.npz); only the wanted arrays are unpacked."""
    path = vibe_dir(path)
    wanted = set(wanted)
    out = {}
    meta = _read_json(os.path.join(path, "thresholds.json"))
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    local_meta = _read_json(os.path.join(path, "local", "thresholds.json"))
    local_backend = local_meta.get("vectors_backend") or local_meta.get("backend") or "effnet"
    for file, name in ((os.path.join(path, "embeddings", f"{backend}.npz"), backend),
                       (os.path.join(path, "local", "vectors.npz"), local_backend)):
        if not os.path.exists(file):
            continue
        try:
            with np.load(file, allow_pickle=False) as data:
                for key in wanted.intersection(data.files):
                    if key in out:
                        continue
                    v = _unit(data[key])
                    if v is not None:
                        out[key] = ((name, int(v.shape[0])), v)
        except (OSError, ValueError):
            continue        # a cache being rewritten, or not an npz: as if it was not there
    return out


def folder_name(title):
    """download.folder_name: the folder (and so the player's playlist) a YouTube playlist is saved as."""
    safe = "".join(c if c.isalnum() or c in (" ", "-", "_") else "_" for c in str(title))
    safe = safe.strip().replace(" ", "_")
    while "__" in safe:
        safe = safe.replace("__", "_")
    return safe.strip("_")


def load_groups(tracks, vectors, path=None):
    """({track id: group name}, {group name: unit centroid}) for the kept groups (groups_confirmed.json)
    of the playlists in `tracks`, by the sorter's own membership rule (vibe.groups.members). A track
    between two sounds is in no group. ({}, {}) when nothing is kept."""
    try:
        groups = _vibe("groups")
    except Exception:
        return {}, {}
    confirmed = _read_json(os.path.join(vibe_dir(path), os.path.basename(groups.CONFIRMED_FILE)))
    if not isinstance(confirmed, dict):
        return {}, {}
    by_playlist = {}
    for t in tracks:
        if t["track_id"] in vectors:
            by_playlist.setdefault(t.get("playlist") or "", []).append(t)
    member, centres = {}, {}
    for title, gs in confirmed.items():
        rows = by_playlist.get(title) or by_playlist.get(folder_name(title))
        if not rows or not gs:
            continue
        try:
            dim = {len(g["centroid"]) for g in gs}
            rows = [t for t in rows if vectors[t["track_id"]][1].shape[0] in dim]
            if len(dim) != 1 or not rows:
                continue        # centroids of another model than the vectors: no groups for this playlist
            M = np.vstack([vectors[t["track_id"]][1] for t in rows])
            found = groups.members(rows, M, gs)
            C = {g["name"]: _unit(g["centroid"]) for g in gs}
        except Exception:
            continue
        best = {}
        for name, items in found.items():
            if C.get(name) is None:
                continue
            centres[name] = C[name]
            for t in items:     # the old rule lets a track join two groups: the nearer one counts here
                sim = float(vectors[t["track_id"]][1] @ C[name])
                if t["track_id"] not in best or sim > best[t["track_id"]][0]:
                    best[t["track_id"]] = (sim, name)
        member.update({tid: name for tid, (_, name) in best.items()})
    return member, centres


class Sound:
    """The sound score for one pool. `vectors`: {track id: (space, unit vector)}; `playlists`:
    {track id: playlist} (the distribution is taken inside playlists, where a set finds its next
    record); `groups` / `centres`: load_groups (drift only)."""

    def __init__(self, vectors, weight=1.0, shape=DEFAULT_SHAPE, playlists=None, groups=None, centres=None):
        self.vectors = vectors
        self.weight = float(weight)
        self.shape = shape
        self.playlists = playlists or {}
        self.groups = groups or {}
        self.centres = centres or {}
        self._dist = {}
        self._near = {}
        self._rank = {}         # the search and the polish ask for the same pairs many times
        # how many places back a score looks (the path polish re-scores that far after a change)
        self.reach = DRIFT_STAY if shape == "drift" and self.groups else 1

    def similarity(self, a, b):
        """Cosine similarity of two track ids, or None (no vector, or vectors of two models)."""
        va, vb = self.vectors.get(a), self.vectors.get(b)
        if va is None or vb is None or va[0] != vb[0]:
            return None
        return float(va[1] @ vb[1])

    def distribution(self, space):
        """The sorted similarities of this library's pairs inside one playlist (all pairs when
        the playlists give fewer than MIN_PAIRS), or None when there are too few to say."""
        if space not in self._dist:
            by_playlist = {}
            for tid in sorted(self.vectors, key=str):
                if self.vectors[tid][0] == space:
                    by_playlist.setdefault(self.playlists.get(tid, ""), []).append(tid)

            def pairs(ids):
                if len(ids) > SAMPLE_PER_PLAYLIST:
                    ids = [ids[int(i * len(ids) / SAMPLE_PER_PLAYLIST)] for i in range(SAMPLE_PER_PLAYLIST)]
                if len(ids) < 2:
                    return np.zeros(0, dtype=np.float32)
                M = np.vstack([self.vectors[i][1] for i in ids])
                return (M @ M.T)[np.triu_indices(len(ids), 1)]

            sims = np.concatenate([pairs(ids) for ids in by_playlist.values()] or [np.zeros(0, dtype=np.float32)])
            if len(sims) < MIN_PAIRS:
                sims = pairs([i for ids in by_playlist.values() for i in ids])
            self._dist[space] = np.sort(sims) if len(sims) >= MIN_PAIRS else None
        return self._dist[space]

    def rank(self, a, b):
        """Where this pair's similarity stands among the library's own pairs: 0 (the least
        alike) .. 1 (the most alike), or None."""
        key = (a, b) if str(a) <= str(b) else (b, a)
        if key not in self._rank:
            sim = self.similarity(a, b)
            dist = None if sim is None else self.distribution(self.vectors[a][0])
            self._rank[key] = None if dist is None else float(
                (np.searchsorted(dist, sim, "left") + np.searchsorted(dist, sim, "right")) / 2.0 / len(dist))
        return self._rank[key]

    def band(self, space):
        """The similarities contrast likes best (low, high), from the distribution; None without one."""
        dist = self.distribution(space)
        if dist is None:
            return None
        return tuple(float(np.quantile(dist, q)) for q in CONTRAST_BAND)

    def _close(self, a, b):
        r = self.rank(a, b)
        return None if r is None else 2.0 * r - 1.0

    def _contrast(self, a, b):
        r = self.rank(a, b)
        if r is None:
            return None
        lo, hi = CONTRAST_BAND
        if r > hi:
            return 1.0 - 2.0 * (r - hi) / (1.0 - hi)       # down to -1 for the library's nearest twins
        if r < lo:
            return 1.0 - 2.0 * (lo - r) / lo               # down to -1 for its farthest jumps
        return 1.0

    def _nearest(self, group):
        """The other kept groups, the nearest in sound first."""
        if group not in self._near:
            c = self.centres.get(group)
            others = [(float(c @ v), name) for name, v in self.centres.items()
                      if name != group and c is not None and v.shape == c.shape]
            self._near[group] = [name for _, name in sorted(others, key=lambda o: (-o[0], o[1]))]
        return self._near[group]

    def _drift(self, seq, track):
        prev = seq[-1]
        here, there = self.groups.get(prev["track_id"]), self.groups.get(track["track_id"])
        if here is None or there is None:
            return self._contrast(prev["track_id"], track["track_id"])
        run = 0
        for t in reversed(seq[-DRIFT_STAY:]):
            if self.groups.get(t["track_id"]) != here:
                break
            run += 1
        if run < DRIFT_STAY:
            return 1.0 if there == here else -DRIFT_LEAVE
        if there == here:
            return -DRIFT_LEAVE
        order = self._nearest(here)
        return 1.0 / (1 + order.index(there)) if there in order else 0.0

    def raw(self, seq, track):
        """The unweighted score (-1..1) of `track` after the records in `seq`, or None."""
        if not seq:
            return None
        if self.shape == "drift":
            return self._drift(seq, track)
        a, b = seq[-1]["track_id"], track["track_id"]
        return self._close(a, b) if self.shape == "close" else self._contrast(a, b)

    def score(self, seq, track):
        """What the planner adds for `track` after `seq`: weight x raw, 0.0 where there is nothing to say."""
        raw = self.raw(seq, track)
        return 0.0 if raw is None else self.weight * raw

    def neighbours(self, ids):
        """The similarity of each pair of neighbours in an order of track ids (None where unknown)."""
        return [self.similarity(a, b) for a, b in zip(ids, ids[1:])]


def pool_vectors(pool, library_db, path=None):
    """{track id: (space, unit vector)} for the records of the pool the sorter has a vector for."""
    keys = track_keys(library_db)
    wanted = {k for t in pool for k in keys.get(t["track_id"], ())}
    if not wanted:
        return {}
    found = load_vectors(wanted, path)
    vectors = {}
    for t in pool:
        for k in keys.get(t["track_id"], ()):
            if k in found:
                vectors[t["track_id"]] = found[k]
                break
    return vectors


def track_groups(pool, library_db, path=None):
    """{track id: name of the kept group it is in}: the one lookup of a record's kept group, for
    the drift shape here and for the genre of a record (dj/vibes.py). {} when nothing is kept."""
    vectors = pool_vectors(pool, library_db, path)
    return load_groups(pool, vectors, path)[0] if vectors else {}


def build(pool, library_db, path=None, weight=None, shape=None):
    """A Sound for this pool, or None when the term is off or no record of the pool has a vector."""
    weight, shape = settings(weight, shape)
    if not weight:
        return None
    vectors = pool_vectors(pool, library_db, path)
    if not vectors:
        return None
    groups, centres = load_groups(pool, vectors, path) if shape == "drift" else ({}, {})
    return Sound(vectors, weight, shape, {t["track_id"]: t.get("playlist") or "" for t in pool}, groups, centres)


def attach(pool, model):
    """Hand every record of the pool the model (None: take it away), where the planner finds it."""
    for t in pool:
        if model is None:
            t.pop("_sound", None)
        else:
            t["_sound"] = model
    return model
