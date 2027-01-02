"""Sub-groups inside a playlist, found by sound, kept as extra playlists.

A broad playlist often holds several sounds: "Hiphop" can be UK rap, 90s
gangsta and jazzy boom-bap at once. overlap.split_summary asks whether a
playlist is secretly two; this asks how many it is, lets the owner name the
groups, and turns every confirmed group into a playlist file.

The groups are a layer on top of the sorter, never part of it:

- The sorter still files every track into exactly one playlist. Nothing here
  changes a YouTube playlist, a file on disk or the model (split_apply.py
  does, when the owner asks for it).
- A track joins a group only when it is clearly nearer that group than any
  other kept group of its playlist (MARGIN_PERCENTILE). Tracks between two
  sounds join none and stay only in their playlist: precision over coverage.
  With VIBE_GROUP_MARGIN_PERCENTILE=0 a track between two sounds joins both,
  as before.
- Playlists point at tracks, never at folders (PLAN_music_player: file layout
  and playlist membership are separate concerns). The output is plain .m3u
  with paths relative to the file, which any player reads.

Steps, each its own command in vibe_groups.py:

1. discover   k-means with 2..MAX_K groups per playlist on the effnet vectors
              (cosine). k-means always finds groups, even in one shapeless
              cloud, so a split counts only when every group has MIN_GROUP
              tracks and its silhouette beats chance: the same playlist
              redrawn as one Gaussian cloud with the same spread, cut the
              same way, by MIN_GAIN. Otherwise the playlist is "one sound".
              The split must also come back on random 80% samples
              (MIN_STABILITY), else it is reported "unstable", not proposed.
              Writes groups.json, a proposal only.
2. name       optional: an OpenAI-compatible LLM proposes a short name per
              group from its most typical tracks. The page can ask for another
              name for one group (another_name): never one offered before.
3. confirm    the owner keeps groups under names of their choice. A confirmed
              group stores its centroid and cutoff, so it stays the same group
              when the library grows: later runs never re-cluster it.
4. playlists  writes one .m3u per confirmed group from the downloaded files.
5. nightly    the scheduler's step after the downloads: computes the members
              of every confirmed group (never re-clusters), YouTube tracks and,
              when configured, local files, and writes group_playlists.json in
              one piece. Readers (the .m3u export, the player) only read that
              file. On failure the previous file stays.
"""

import datetime
import glob
import json
import os
import re

import numpy as np

from . import config
from .overlap import _unit
from .typical import _single_label

GROUPS_FILE = os.path.join(config.DATA_DIR, "groups.json")
CONFIRMED_FILE = os.path.join(config.DATA_DIR, "groups_confirmed.json")
GROUP_PLAYLISTS_FILE = os.path.join(config.DATA_DIR, "group_playlists.json")
GROUP_PLAYLISTS_VERSION = 1
# Folder for one .m3u per group, written from group_playlists.json; empty = no export.
GROUP_PLAYLISTS_M3U_DIR = os.getenv("GROUP_PLAYLISTS_M3U_DIR", "").strip()
# Where the downloads appear for the .m3u files, when the player sees them at
# another place than this container does. Example: the downloads are a folder
# inside the local library on the NAS, but mounted separately here; then
# <library>/youtube gives .m3u lines like ../youtube/... that the media server
# can follow. Empty: the downloads dir itself.
GROUP_PLAYLISTS_M3U_YOUTUBE_DIR = os.getenv("GROUP_PLAYLISTS_M3U_YOUTUBE_DIR", "").strip()

MIN_TRACKS = 30          # a playlist smaller than this is not split
MIN_GROUP = 10           # every group must have at least this many tracks
MAX_K = 6
MIN_GAIN = 0.03          # the split must beat chance (one cloud of the same
                         # spread, cut the same way) by this much silhouette
NULL_DRAWS = 3
MIN_STABILITY = 0.6      # the split must come back on random 80% samples:
                         # mean adjusted Rand index over STABILITY_RUNS
STABILITY_RUNS = 5
CUTOFF_PERCENTILE = 25   # a track joins a group when it is at least as close
                         # as the group's own 25th-percentile member
EXAMPLES = 10
BORDER = 0.02            # a track also joins a group this close to its nearest
                         # (only without a margin rule, see MARGIN_PERCENTILE)
MARGIN_PERCENTILE = int(os.getenv("VIBE_GROUP_MARGIN_PERCENTILE", "30"))
                         # a track joins a group only when its lead over the
                         # next group is at least that of the group's own
                         # 30th-percentile member; 0 = old rule (BORDER). On a
                         # test that pools two real playlists and splits them
                         # again, 30 put 96% of members in the right group
                         # (91% in the house family) against 93.5% (86%), with
                         # 60% of the tracks in a group instead of 75%.
MARKER = "#VIBE-GROUPS"  # first comment line of every playlist file we write


# ---------------------------------------------------------------- vectors ---

def track_vectors(raw):
    """{videoId: unit vector}; a piece cache (n, dim) is averaged first."""
    out = {}
    for vid, v in raw.items():
        v = np.asarray(v, dtype=np.float32)
        if v.ndim == 2:
            v = _unit(v).mean(axis=0)
        n = float(np.linalg.norm(v))
        if n > 0:
            out[vid] = v / n
    return out


def playlist_tracks(lib, vectors, exclude=(), min_tracks=MIN_TRACKS):
    """{title: (rows, unit matrix)} of single-label tracks with a vector."""
    out = {}
    for title, tracks in sorted(_single_label(lib, exclude).items()):
        if title in config.EXCLUDED_TITLES:
            continue
        rows = [t for t in tracks if t["videoId"] in vectors]
        if len(rows) < min_tracks:
            continue
        out[title] = (rows, np.vstack([vectors[t["videoId"]] for t in rows]))
    return out


# --------------------------------------------------------------- discover ---

def _kmeans(M, k, seed):
    from sklearn.cluster import KMeans
    km = KMeans(n_clusters=k, n_init=10, random_state=seed).fit(M)
    return km.labels_, _unit(km.cluster_centers_)


def _silhouette(M, labels):
    from sklearn.metrics import silhouette_score
    return float(silhouette_score(M, labels, metric="cosine"))


def null_silhouette(M, k, draws=NULL_DRAWS, seed=0):
    """Silhouette k-means reaches on one cloud with M's mean and covariance."""
    rng = np.random.default_rng(seed)
    centred = M - M.mean(axis=0)
    n = len(M)
    scores = []
    for _ in range(draws):
        fake = _unit(M.mean(axis=0) + rng.standard_normal((n, n)) @ centred / np.sqrt(n))
        labels, _ = _kmeans(fake, k, seed)
        if len(set(labels)) < 2:
            continue
        scores.append(_silhouette(fake, labels))
    return float(np.mean(scores)) if scores else 0.0


def stability(M, labels, k, runs=STABILITY_RUNS, share=0.8, seed=0):
    """How well the split survives losing a fifth of the tracks (adjusted Rand, 0..1).

    Beating chance says the groups are real somewhere; this says they are the
    same groups each time. A split that reshuffles on a random 80% sample
    would give playlists that change with every new like.
    """
    from sklearn.metrics import adjusted_rand_score
    rng = np.random.default_rng(seed + 1)
    labels = np.asarray(labels)
    scores = []
    for r in range(runs):
        idx = rng.choice(len(M), int(len(M) * share), replace=False)
        sub, _ = _kmeans(M[idx], k, seed + r + 1)
        scores.append(adjusted_rand_score(labels[idx], sub))
    return float(np.mean(scores))


def split(M, max_k=MAX_K, min_group=MIN_GROUP, min_gain=MIN_GAIN, seed=0):
    """(labels, centroids, silhouette, chance) of the best split, or None for one sound."""
    best = None
    for k in range(2, max_k + 1):
        if len(M) < k * min_group:
            break
        labels, centres = _kmeans(M, k, seed)
        if np.bincount(labels, minlength=k).min() < min_group:
            continue
        sil = _silhouette(M, labels)
        gain = sil - null_silhouette(M, k, seed=seed)
        if best is None or gain > best[4]:
            best = (labels, centres, sil, sil - gain, gain)
    if best is None or best[4] < min_gain:
        return None
    return best[:4]


def _lead(S, j):
    """How much nearer each track is to group j than to the nearest other group."""
    if S.shape[1] < 2:
        return np.full(len(S), np.inf)
    return S[:, j] - np.delete(S, j, axis=1).max(axis=1)


def _describe(rows, M, labels, centres, examples=EXAMPLES):
    groups = []
    S = M @ centres.T
    for c in range(len(centres)):
        idx = np.where(labels == c)[0]
        sims = M[idx] @ centres[c]
        ranked = idx[np.argsort(-sims)]
        margin = None
        if MARGIN_PERCENTILE > 0:
            margin = round(float(np.percentile(_lead(S, c)[idx], MARGIN_PERCENTILE)), 4)
        groups.append({
            "number": c + 1,
            "size": int(len(idx)),
            "cohesion": round(float(sims.mean()), 3),
            "cutoff": round(float(np.percentile(sims, CUTOFF_PERCENTILE)), 4),
            "margin": margin,
            "centroid": [round(float(x), 6) for x in centres[c]],
            "examples": [{"videoId": rows[i]["videoId"],
                          "artist": rows[i].get("artist"),
                          "title": rows[i].get("title"),
                          "source": rows[i].get("_source", "youtube")} for i in ranked[:examples]],
            "proposed_name": None,
        })
    # Biggest first, so group 1 is the playlist's main sound.
    groups.sort(key=lambda g: -g["size"])
    for n, g in enumerate(groups, 1):
        g["number"] = n
    return groups


def _with_local(lib, vectors, exclude=(), local=None, local_vectors=None, min_tracks=MIN_TRACKS):
    """playlist_tracks plus the local files of each playlist (local_tracks), counted together."""
    tracks = playlist_tracks(lib, vectors, exclude, min_tracks=1)
    local, local_vectors = local or {}, local_vectors or {}
    out = {}
    for title in sorted(set(tracks) | set(local)):
        if title in config.EXCLUDED_TITLES or title in exclude:
            continue
        rows = list(tracks.get(title, ([], None))[0])
        mats = [vectors[r["videoId"]] for r in rows]
        for r in local.get(title, []):
            rows.append(r)
            mats.append(local_vectors[r["videoId"]])
        if len(rows) >= min_tracks:
            out[title] = (rows, np.vstack(mats))
    return out


def _proposal(rows, M, **kw):
    found = split(M, **kw)
    if found is None:
        return {"tracks": len(rows), "verdict": "one sound", "groups": []}
    labels, centres, sil, chance = found
    stab = stability(M, labels, len(centres))
    if stab < MIN_STABILITY:
        return {"tracks": len(rows), "verdict": "unstable", "stability": round(stab, 3), "groups": []}
    return {"tracks": len(rows), "verdict": f"{len(centres)} groups",
            "silhouette": round(sil, 3), "chance": round(chance, 3), "stability": round(stab, 3),
            "groups": _describe(rows, M, labels, centres)}


def discover(lib, vectors, exclude=(), skip=(), local=None, local_vectors=None, **kw):
    """{title: proposal} for every playlist big enough to split.

    With local (local_tracks) a playlist's local files are clustered with its
    YouTube tracks: one library, so the groups and their centres describe both.
    A playlist with few YouTube tracks but many local files in its folder can
    split only this way.
    """
    return {title: _proposal(rows, M, **kw)
            for title, (rows, M) in _with_local(lib, vectors, exclude, local, local_vectors).items()
            if title not in skip}


# A playlist is looked at again once this share of its songs, and at least
# CHANGED_MIN of them, came or went. Less than that keeps the groups and the
# names the owner may be looking at.
CHANGED_SHARE = 0.1
CHANGED_MIN = 5


def _changed(before, now):
    moved = len(set(before) ^ set(now))
    return moved >= max(CHANGED_MIN, CHANGED_SHARE * len(now))


def refresh(old, lib, vectors, at, exclude=(), skip=(), local=None, local_vectors=None, force=False, **kw):
    """(the proposals brought up to date, the titles looked at again).

    Playlists that are gone, renamed, too small or skipped (kept groups) drop
    out. One whose songs hardly changed keeps its proposal as it is. force looks
    at every playlist again."""
    out, again = {}, []
    for title, (rows, M) in _with_local(lib, vectors, exclude, local, local_vectors).items():
        if title in skip:
            continue
        songs = sorted(r["videoId"] for r in rows)
        prop = old.get(title)
        if force or not prop or "songs" not in prop or _changed(prop["songs"], songs):
            prop = {**_proposal(rows, M, **kw), "at": at, "songs": songs}
            again.append(title)
        out[title] = prop
    return out, again


# ------------------------------------------------------------- membership ---

def _centres(gs):
    C = np.vstack([np.asarray(g["centroid"], dtype=np.float32) for g in gs])
    return _unit(C)


def members(rows, M, gs):
    """{group name: [track]} for the confirmed groups of one playlist.

    A track joins a group when it is at least as close as the group's own
    CUTOFF_PERCENTILE member (cutoff) and leads the next kept group of the
    playlist by at least the group's margin (its own MARGIN_PERCENTILE
    member's lead at discovery). So it joins at most one group, and a track
    between two sounds joins none. A group without a margin (confirmed before
    the rule, or discovered with VIBE_GROUP_MARGIN_PERCENTILE=0) keeps the old
    rule: the group is the track's nearest one, or within BORDER of it, so a
    track between two sounds joins both. Either way a loose group (low
    cutoff) cannot swallow tracks of a tighter neighbour. A track below every
    cutoff joins none and stays only in its playlist.

    The lead is measured against the kept groups only: when one group of a
    playlist is kept, the cutoff alone decides.
    """
    S = M @ _centres(gs).T
    best = S.max(axis=1)
    out = {}
    for j, g in enumerate(gs):
        sims = S[:, j]
        if g.get("margin") is not None:
            ok = _lead(S, j) >= g["margin"]
        else:
            ok = sims >= best - BORDER
        keep = np.where((sims >= g["cutoff"]) & ok)[0]
        out[g["name"]] = [rows[i] for i in keep[np.argsort(-sims[keep])]]
    return out


def plot_groups(ids, vectors, gs, kept):
    """{track id: index into gs} for the plot of one playlist.

    Kept groups follow the membership rule (members), so a track in none of
    them is left out. Proposed groups show the split itself: every track goes
    to its nearest centre. Empty when the vectors are from another backend.
    """
    ids = [i for i in ids if i in vectors]
    if not ids or not gs:
        return {}
    M, C = np.vstack([vectors[i] for i in ids]), _centres(gs)
    if M.shape[1] != C.shape[1]:
        return {}
    if not kept:
        return {i: int(j) for i, j in zip(ids, (M @ C.T).argmax(axis=1))}
    found = members([{"videoId": i} for i in ids], M, gs)
    return {t["videoId"]: j for j, g in enumerate(gs) for t in found[g["name"]]}


def memberships(lib, vectors, confirmed, exclude=()):
    """{group name: [track]} for every confirmed group."""
    tracks = playlist_tracks(lib, vectors, exclude, min_tracks=1)
    out = {}
    for title, gs in confirmed.items():
        if title in tracks and gs:
            rows, M = tracks[title]
            out.update(members(rows, M, gs))
    return out


# ---------------------------------------------------------------- nightly ---

def _tag_label(path):
    """(artist, title) from the file's tags, else from an 'Artist - Title' file name."""
    artist = title = None
    try:
        import mutagen
        tags = mutagen.File(path, easy=True)
        if tags:
            artist = (tags.get("artist") or [None])[0]
            title = (tags.get("title") or [None])[0]
    except Exception:       # an unreadable tag must not stop the step
        pass
    if not (artist and title):
        stem = os.path.splitext(os.path.basename(path))[0]
        a, sep, t = stem.partition(" - ")
        artist, title = (artist or (a.strip() if sep else None)), (title or (t.strip() if sep else stem))
    return artist, title


def local_tracks(library_dir, folder_map, local_vectors, downloads_dir=None):
    """{playlist: [row]} of local files that have a vector, by the folder map read in reverse.

    A row is a track dict like the library's, with the file key as videoId
    and two extras: "_source" ("local") and "_path" (absolute). A folder that
    several playlists map to offers its files to the groups of each.

    One song counts once. The downloads can sit inside the library with the
    folder map pointing at them; such a file is a YouTube track already, so it
    is left out here. It is recognised by its file key (name, size, time), not
    by its path: the library and the downloads may be two mounts of one share.
    """
    from .local_train import file_key, scan
    if not library_dir or not folder_map or not local_vectors:
        return {}
    downloaded = set()
    # <downloads>/<playlist>/<file>, no deeper: a library kept below the downloads is not a download.
    for path in glob.glob(os.path.join(glob.escape(downloads_dir), "*", "*")) if downloads_dir else ():
        try:
            downloaded.add(file_key(path))
        except OSError:
            continue
    by_folder = {}
    for playlist, folder in folder_map.items():
        by_folder.setdefault(folder, []).append(playlist)
    out = {}
    for folder, paths in scan(library_dir, sorted(by_folder)).items():
        rows, seen = [], set(downloaded)
        for path in paths:
            try:
                key = file_key(path)
            except OSError:
                continue
            if key not in local_vectors or key in seen:
                continue
            seen.add(key)
            artist, title = _tag_label(path)
            rows.append({"videoId": key, "artist": artist, "title": title,
                         "_source": "local", "_path": path})
        for playlist in by_folder[folder]:
            out.setdefault(playlist, []).extend(rows)
    return out


def _rel(path, root):
    return os.path.relpath(path, root) if path and root else path


def group_playlists(lib, vectors, confirmed, downloaded, roots, local=None,
                    local_vectors=None, exclude=(), now=None):
    """The group_playlists.json document for every confirmed group.

    vectors / local_vectors are {id: unit vector}; downloaded is {videoId:
    absolute path}; local is local_tracks(...). Only membership is computed
    here: a confirmed group keeps its centroid, cutoff (and margin), nothing
    is clustered again.
    """
    tracks = _with_local(lib, vectors, exclude, local, local_vectors, min_tracks=1)
    out = []
    for title in sorted(confirmed):
        gs = confirmed[title]
        if not gs:
            continue
        rows, M = tracks.get(title, ([], None))
        found = {g["name"]: [] for g in gs}
        sims = {}
        if rows:
            found = members(rows, M, gs)
            S = M @ _centres(gs).T
            for j, g in enumerate(gs):
                for i, r in enumerate(rows):
                    sims[(g["name"], r["videoId"])] = float(S[i, j])
        for g in sorted(gs, key=lambda g: g["name"].lower()):
            items = []
            for r in found[g["name"]]:
                source = r.get("_source", "youtube")
                path = r.get("_path") if source == "local" else downloaded.get(r["videoId"])
                items.append({"id": r["videoId"], "source": source,
                              "artist": r.get("artist"), "title": r.get("title"),
                              "path": _rel(path, roots.get(source)),
                              "similarity": round(sims[(g["name"], r["videoId"])], 3)})
            out.append({"name": g["name"], "playlist": title,
                        "confirmed_at": g.get("confirmed_at"), "tracks": items})
    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"version": GROUP_PLAYLISTS_VERSION, "computed_at": stamp,
            "roots": {k: v for k, v in roots.items() if v}, "groups": out}


def export_m3u(doc, out_dir, youtube_dir=None):
    """One .m3u per group of a group_playlists.json document; returns {name: tracks written}.

    youtube_dir replaces roots["youtube"] for the .m3u paths only (see
    GROUP_PLAYLISTS_M3U_YOUTUBE_DIR); the document keeps the real root.
    """
    roots = dict(doc.get("roots") or {})
    if youtube_dir:
        roots["youtube"] = youtube_dir
    files, by_group = {}, {}
    for g in doc.get("groups") or []:
        rows = []
        for t in g.get("tracks") or []:
            root = roots.get(t.get("source"))
            if t.get("path") and root:
                files[t["id"]] = os.path.join(root, t["path"])
            rows.append({"videoId": t["id"], "artist": t.get("artist"), "title": t.get("title")})
        by_group[g["name"]] = rows
    return write_playlists(by_group, files, out_dir)


# ---------------------------------------------------------------- confirm ---

def parse_names(spec):
    """"1=Jazzy boom-bap,3=90s gangsta" -> {1: "Jazzy boom-bap", 3: "90s gangsta"}."""
    out = {}
    for part in (spec or "").split(","):
        if not part.strip():
            continue
        num, sep, name = part.partition("=")
        if not sep or not num.strip().isdigit() or not name.strip():
            raise ValueError(f"expected number=name, got {part.strip()!r}")
        out[int(num)] = name.strip()
    return out


def confirm(proposals, confirmed, title, names):
    """Keep the named groups of one playlist; returns the new confirmed dict.

    Replaces earlier confirmed groups of that playlist. A group name must be
    unique across all playlists: it is the playlist file's name.
    """
    prop = proposals.get(title)
    if not prop or not prop.get("groups"):
        raise ValueError(f"no groups proposed for {title!r}")
    by_number = {g["number"]: g for g in prop["groups"]}
    taken = {g["name"].lower() for t, gs in confirmed.items() if t != title for g in gs}
    kept = []
    for num, name in sorted(names.items()):
        if num not in by_number:
            raise ValueError(f"{title!r} has no group {num}")
        if name.lower() in taken or name.lower() in {k["name"].lower() for k in kept}:
            raise ValueError(f"group name {name!r} is already used")
        g = by_number[num]
        kept.append({"name": name, "centroid": g["centroid"], "cutoff": g["cutoff"],
                     "margin": g.get("margin"),
                     "confirmed_at": datetime.date.today().isoformat()})
    new = dict(confirmed)
    if kept:
        new[title] = kept
    else:
        new.pop(title, None)
    return new


# --------------------------------------------------------------- playlists ---

def safe_name(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", name).strip(" .")
    return re.sub(r"\s+", " ", name) or "group"


def write_playlists(groups, files, out_dir):
    """Write <name>.m3u per group; returns {name: tracks written}.

    files is {videoId: absolute path}; a track without a file is left out.
    Paths are relative to out_dir, so the files work wherever the library is
    mounted. Earlier files of ours (MARKER line) that no group owns any more
    are removed; any other .m3u in out_dir is never touched.
    """
    os.makedirs(out_dir, exist_ok=True)
    written, keep = {}, set()
    for name, tracks in sorted(groups.items()):
        lines = ["#EXTM3U", f"{MARKER} {name}"]
        count = 0
        for t in tracks:
            path = files.get(t["videoId"])
            if not path:
                continue
            label = f"{t.get('artist') or '?'} - {t.get('title') or '?'}"
            lines += [f"#EXTINF:-1,{label}", os.path.relpath(path, out_dir)]
            count += 1
        fname = safe_name(name) + ".m3u"
        keep.add(fname)
        tmp = os.path.join(out_dir, fname + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
        os.replace(tmp, os.path.join(out_dir, fname))
        written[name] = count
    for fname in os.listdir(out_dir):
        if not fname.endswith(".m3u") or fname in keep:
            continue
        path = os.path.join(out_dir, fname)
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(200).splitlines()
        if len(head) > 1 and head[1].startswith(MARKER):
            os.remove(path)
    return written


# -------------------------------------------------------------------- name ---

def _songs(group, count=None):
    return "; ".join(f"{e.get('artist') or '?'} - {e.get('title') or '?'}"
                     for e in group["examples"][:count])


def name_prompt(title, groups):
    lines = [f'A music playlist called "{title}" splits by sound into these groups. '
             "For each group give a short English name (2 to 4 words) for its sub-genre "
             "or vibe, different from the others. Answer with JSON only, like "
             '{"1": "name", "2": "name"}.', ""]
    for g in groups:
        lines.append(f"Group {g['number']} ({g['size']} songs): {_songs(g)}")
    return "\n".join(lines)


NAME_CANDIDATES = 5


def parse_candidates(text):
    """The names of a {"names": [...]} reply; an unusable reply gives none."""
    match = re.search(r"\{.*\}", text or "", re.S)
    try:
        names = json.loads(match.group(0)).get("names") if match else None
    except ValueError:
        return []
    if not isinstance(names, list):
        return []
    return [n.strip()[:60] for n in names if isinstance(n, str) and n.strip()]


def another_name_prompt(title, groups, number, avoid):
    others = [g for g in groups if g["number"] != number]
    group = next(g for g in groups if g["number"] == number)
    lines = [f'One group of songs inside the music playlist "{title}" needs a new name. '
             f"Give {NAME_CANDIDATES} different short English names (2 to 4 words) for its sub-genre "
             'or vibe, best first. Answer with JSON only, like {"names": ["name", "name"]}.', "",
             f"The group ({group['size']} songs): {_songs(group)}"]
    if others:
        lines += ["", "The other groups of the playlist, only for contrast:"]
        lines += [f"- {_songs(g, 4)}" for g in others]
    if avoid:
        lines += ["", "Do not use these names or a small variation of them; take another angle "
                  "(era, mood, instrument, scene, place): " + "; ".join(avoid)]
    return "\n".join(lines)


def offer_name(group, name):
    """Make name the group's proposal and remember every name offered so far."""
    offered = list(group.get("names_offered") or [])
    for n in (group.get("proposed_name"), name):
        if n and n not in offered:
            offered.append(n)
    group["proposed_name"], group["names_offered"] = name, offered


def another_name(proposals, title, number, ask, avoid=(), tries=3):
    """A name for one proposed group that was not offered before.

    ask(prompt) returns the model's text. avoid holds names in use elsewhere;
    the proposals of the playlist's other groups are avoided too. What was offered is kept on the group itself (names_offered), so a
    rejected name does not come back after a reload either. Returns the name
    without storing it (offer_name does), or None when the model gave nothing new.
    """
    gs = (proposals.get(title) or {}).get("groups") or []
    group = next((g for g in gs if g["number"] == number), None)
    if group is None:
        raise ValueError(f"{title!r} has no group {number}")
    seen, names = set(), []
    for name in [*(group.get("names_offered") or []), *(g.get("proposed_name") for g in gs), *avoid]:
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    for _ in range(tries):
        for name in parse_candidates(ask(another_name_prompt(title, gs, number, names))):
            if name.lower() not in seen:
                return name
    return None


def parse_name_reply(text, numbers):
    """{number: name} from an LLM reply; missing or bad entries are left out."""
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return {}
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return {}
    out = {}
    for key, value in data.items():
        if str(key).strip().isdigit() and int(key) in numbers and isinstance(value, str):
            name = value.strip()[:60]
            if name:
                out[int(key)] = name
    return out


def llm_config():
    """(url, model, key) from VIBE_LLM_URL, VIBE_LLM_MODEL and VIBE_LLM_KEY_FILE, or None."""
    url, model = os.getenv("VIBE_LLM_URL"), os.getenv("VIBE_LLM_MODEL")
    if not url or not model:
        return None
    key_file = os.getenv("VIBE_LLM_KEY_FILE")
    if not key_file:
        return url, model, None
    with open(key_file, encoding="utf-8") as fh:
        return url, model, fh.read().strip()


def ask_llm(prompt, url, model, key=None, timeout=120, temperature=0.2):
    """One chat completion from an OpenAI-compatible endpoint; returns the text."""
    import urllib.request
    body = json.dumps({"model": model, "temperature": temperature,
                       "messages": [{"role": "user", "content": prompt}]}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    if key:
        req.add_header("Authorization", f"Bearer {key}")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return data["choices"][0]["message"]["content"]


# ------------------------------------------------------------------- files ---

def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, path)
