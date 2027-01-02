"""Sorter endpoints: the review queue, stats, typical tracks, overlap and splits, groups, misfiled tracks
and duplicates, with the helpers only they use. app.py registers them with register()."""

import datetime
import functools
import json
import mimetypes
import os
import random
import re
import shutil
import subprocess
import sys
import threading

from flask import Blueprint, current_app, jsonify, render_template, request, send_file, send_from_directory

bp = Blueprint("sort", __name__)

_SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts")

# Set by register(). app.py owns the paths and the library; both are asked on every use, never kept,
# because the tests point them somewhere else per test.
_paths = None
get_library = None


def register(app, paths, library):
    """Add the sorter routes to the app.

    paths() returns the sorter's files and folders by their app.py names (app.sorter_paths),
    library() the music library (app.get_library)."""
    global _paths, get_library
    _paths, get_library = paths, library
    app.register_blueprint(bp)


# ── Vibe sorter: review queue for tracks the model wasn't confident about ────

def _json_safe(obj):
    """NaN/inf -> None, recursively. Python's json module emits bare NaN,
    which is not JSON: the browser's parser throws and the stats page sat on
    "Loading…" the night a playlist trained with zero accepted tracks."""
    if isinstance(obj, float):
        return obj if obj == obj and obj not in (float("inf"), float("-inf")) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):   # missing or unreadable, or not JSON
        return default


def _write_queue(payload):
    """Atomic write — same reason as _persist_run: bind mounts drop in-place
    overwrites, and a half-written queue would lose pending tracks."""
    os.makedirs(_paths().VIBE_DIR, exist_ok=True)
    tmp = _paths().SORT_QUEUE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp, _paths().SORT_QUEUE_FILE)


def _sorter_excludes():
    """The exclusion patterns the model was trained with.

    Kept in step with training so the UI can't offer a destination the sorter
    doesn't know about — and so it never offers YouTube's own generated mixes,
    whose items have no setVideoId and can't be edited at all.
    """
    meta = _read_json(f"{_paths().VIBE_DIR}/thresholds.json", {})
    return [p.lower() for p in meta.get("exclude", ["recap", "hotlist"])]


def _playlist_ids():
    """Title -> playlistId, from the cached library; falls back to the API."""
    excludes = _sorter_excludes()

    def usable(title):
        return not any(p in title.lower() for p in excludes)

    lib = _read_json(_paths().VIBE_LIBRARY_FILE, None)
    if lib:
        return {p["title"]: p["id"] for p in lib.get("playlists", [])
                if usable(p["title"])}
    # No cached library: ask YouTube, but never let that failure take the queue
    # page down with it. Without auth the page should still list what's
    # pending, just with no destinations to offer.
    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        return {p["title"]: p["playlistId"]
                for p in headers_to_ytmusic().get_library_playlists(limit=200)
                if p.get("playlistId") and p.get("title") and usable(p["title"])}
    except Exception:
        return {}


def _marked_ids():
    """The playlists the owner marked as "to sort out" (vibe/review.py)."""
    from scripts.vibe import review
    return review.load(_paths().VIBE_DIR)


def _log_decision(record):
    os.makedirs(os.path.dirname(_paths().DECISIONS_FILE), exist_ok=True)
    with open(_paths().DECISIONS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(
            {**record, "at": datetime.datetime.utcnow().isoformat()},
            ensure_ascii=False) + "\n")


def _drop_from_queue(video_id):
    queue = _read_json(_paths().SORT_QUEUE_FILE, {"tracks": []})
    before = len(queue.get("tracks", []))
    queue["tracks"] = [t for t in queue.get("tracks", [])
                       if t.get("videoId") != video_id]
    _write_queue(queue)
    return before != len(queue["tracks"])


@bp.route("/sort")
def sort_page():
    return render_template("sort.html")


@bp.route("/api/sort/queue")
def sort_queue():
    queue = _read_json(_paths().SORT_QUEUE_FILE, {"tracks": [], "generated_at": None})
    return jsonify({
        "generated_at": queue.get("generated_at"),
        "tracks": _mark_playable(queue.get("tracks", [])),
        "playlists": sorted(_playlist_ids().keys()),
    })


@bp.route("/sort/misfiled")
def sort_misfiled_page():
    return render_template("sort_misfiled.html")


@bp.route("/sort/duplicates")
def sort_duplicates_page():
    return render_template("sort_duplicates.html")


@bp.route("/sort/stats")
def sort_stats_page():
    return render_template("sort_stats.html")


@bp.route("/api/sort/stats")
def sort_stats():
    """What the sorter knows and what it has done.

    The number worth watching is the automation rate — placed unattended
    against total placed. It should climb as queue decisions accumulate,
    because every pick is a training label for the playlists the model is
    currently worst at.
    """
    meta = _read_json(f"{_paths().VIBE_DIR}/thresholds.json", {})
    thresholds = meta.get("thresholds", {})
    queue = _read_json(_paths().SORT_QUEUE_FILE, {"tracks": []})

    counts = {"auto": 0, "manual": 0, "skipped": 0}
    by_playlist = {}
    by_day = {}
    if os.path.exists(_paths().DECISIONS_FILE):
        with open(_paths().DECISIONS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                kind = d.get("kind", "auto")
                counts[kind] = counts.get(kind, 0) + 1
                playlist = d.get("playlist")
                if playlist and kind in ("auto", "manual"):
                    slot = by_playlist.setdefault(playlist, {"auto": 0, "manual": 0})
                    slot[kind] += 1
                day = (d.get("at") or "")[:10]
                if day:
                    slot = by_day.setdefault(day, {"auto": 0, "manual": 0,
                                                   "skipped": 0})
                    slot[kind] = slot.get(kind, 0) + 1

    placed = counts["auto"] + counts["manual"]

    # Pipeline state: what's been fetched and embedded. An .npz is a zip of
    # "<videoId>.npy" entries, so the names can be listed without numpy and
    # without decompressing anything.
    audio_dir = os.path.join(_paths().VIBE_DIR, "audio")
    audio_files = audio_bytes = 0
    if os.path.isdir(audio_dir):
        with os.scandir(audio_dir) as entries:
            for entry in entries:
                if entry.is_file():
                    audio_files += 1
                    audio_bytes += entry.stat().st_size

    embedded = {}
    embed_dir = os.path.join(_paths().VIBE_DIR, "embeddings")
    if os.path.isdir(embed_dir):
        import zipfile
        for name in sorted(os.listdir(embed_dir)):
            if not name.endswith(".npz"):
                continue
            try:
                with zipfile.ZipFile(os.path.join(embed_dir, name)) as z:
                    embedded[name[:-4]] = len(z.namelist())
            except Exception:
                embedded[name[:-4]] = None

    lib = _read_json(_paths().VIBE_LIBRARY_FILE, None) or {}
    excludes = _sorter_excludes()
    filed = {t["videoId"] for p in lib.get("playlists", [])
             if not any(x in p["title"].lower() for x in excludes)
             for t in p.get("tracks", [])}
    liked = [t["videoId"] for t in lib.get("liked", [])]
    unsorted = [v for v in liked if v not in filed]

    backend = meta.get("backend")
    have_vectors = embedded.get(backend)
    pipeline = {
        "audio_files": audio_files,
        "audio_mb": round(audio_bytes / 1e6, 1),
        "embedded": embedded,
        "backend": backend,
        "liked": len(liked),
        "filed": len(filed),
        "unsorted": len(unsorted),
        "queue_generated_at": queue.get("generated_at"),
        # Tracks still needing work before they could be placed at all.
        "awaiting_embedding": max(0, len(unsorted) - len(queue.get("tracks", []))),
        # Same variable the scheduler reads, so the page can say how many
        # nights a backlog takes to drain.
        "nightly_cap": _int_env("VIBE_MAX_NEW_AUDIO", 50),
        "vectors": have_vectors,
    }
    songs = {p["title"]: len({t["videoId"] for t in p.get("tracks", [])}) for p in lib.get("playlists", [])}
    rows = []
    for playlist, rule in sorted(thresholds.items()):
        activity = by_playlist.get(playlist, {})
        rows.append({
            "playlist": playlist,
            "threshold": rule.get("threshold"),
            "precision": rule.get("precision"),
            "recall": rule.get("recall"),
            "support": rule.get("support"),
            "songs": songs.get(playlist),
            "revoked": rule.get("revoked"),
            "auto": activity.get("auto", 0),
            "manual": activity.get("manual", 0),
        })

    return jsonify(_json_safe({
        "model": {
            "trained_at": meta.get("trained_at"),
            "n_train": meta.get("n_train"),
            "top1": meta.get("top1"),
            "top3": meta.get("top3"),
            "backend": meta.get("backend"),
            "target_precision": meta.get("target_precision"),
            "routable": sum(1 for r in rows if r["threshold"] is not None),
            "playlists": len(rows),
        },
        "activity": {
            "queued": len(queue.get("tracks", [])),
            "auto": counts["auto"],
            "manual": counts["manual"],
            "skipped": counts["skipped"],
            "moved": counts.get("remodel", 0),
            "kept": counts.get("remodel_keep", 0),
            "deduped": counts.get("dedupe", 0),
            "placed": placed,
            "automation_rate": (counts["auto"] / placed) if placed else None,
        },
        "pipeline": pipeline,
        "by_day": [{"day": d, **v} for d, v in sorted(by_day.items())][-14:],
        "playlists": rows,
        "nested": meta.get("nested"),
    }))


def _int_env(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


_typical_cache = {"key": None, "value": None}
_overlap_cache = {"key": None, "value": None, "vectors": None}


@bp.route("/api/sort/typical")
def sort_typical():
    """The most and least typical tracks per playlist, by embedding.

    Cached on the (library, embeddings) mtimes: the vectors only change when
    the nightly run embeds something, and the page is opened far more often
    than that.
    """
    meta = _read_json(f"{_paths().VIBE_DIR}/thresholds.json", {})
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    npz = os.path.join(_paths().VIBE_DIR, "embeddings", f"{backend}.npz")
    if not os.path.exists(npz) or not os.path.exists(_paths().VIBE_LIBRARY_FILE):
        return jsonify({"backend": backend, "playlists": {}})

    key = (os.path.getmtime(npz), os.path.getmtime(_paths().VIBE_LIBRARY_FILE),
           tuple(_sorter_excludes()), tuple(sorted(_marked_ids())))
    if _typical_cache["key"] != key:
        import numpy as np
        from scripts.vibe import review
        from scripts.vibe.typical import typical_tracks
        lib = review.without(_read_json(_paths().VIBE_LIBRARY_FILE, {}), _marked_ids())
        with np.load(npz) as data:
            vectors = {k: data[k] for k in data.files}
        result = typical_tracks(lib, vectors, exclude=_sorter_excludes())
        _typical_cache.update(key=key, value=result)
    _mark_playable(t for info in _typical_cache["value"].values()
                   for t in info["typical"] + info["atypical"])

    return jsonify({"backend": backend, "playlists": _typical_cache["value"]})


_local_finder = {"key": None, "finder": None}


def _local_files():
    """Finds the owner's own files by key (local_train.FileFinder), or None when no
    local library and folder map are set."""
    from scripts.vibe import local_import, local_train
    base = local_import.LIBRARY_DIR
    try:
        folder_map = local_import.load_folder_map(local_import.FOLDER_MAP) if base else {}
    except (OSError, ValueError, SystemExit):   # the nightly import reports a bad map
        return None
    if not folder_map or not os.path.isdir(base):
        return None
    key = (base, tuple(sorted(set(folder_map.values()))))
    if _local_finder["key"] != key:
        _local_finder.update(key=key, finder=local_train.FileFinder(base, list(key[1])))
    return _local_finder["finder"]


def _mark_playable(tracks):
    """Set on each track what /api/sort/preview can play for it: `full_song` when the
    song is downloaded or one of the owner's own files, `has_preview` when there is
    that or a snippet. Returns the list.

    Looked up per request, never cached with an analysis: a song can be
    downloaded, or a snippet fetched, after the analysis was made."""
    tracks = list(tracks)
    songs = get_library().video_ids()
    audio_dir = os.path.join(_paths().VIBE_DIR, "audio")
    try:
        snippets = {name.rsplit(".", 1)[0] for name in os.listdir(audio_dir)
                    if name.endswith((".m4a", ".wav"))}
    except OSError:
        snippets = set()
    # Own files are only looked up when played: that reads the network share.
    local = any(t.get("source") == "local" for t in tracks) and _local_files() is not None
    for t in tracks:
        t["full_song"] = t.get("videoId") in songs or (local and t.get("source") == "local")
        t["has_preview"] = t["full_song"] or t.get("videoId") in snippets
    return tracks


@bp.route("/api/sort/preview/<video_id>")
def sort_preview(video_id):
    """Play a track on the sorter pages: the whole downloaded song, the owner's own
    file for a local track's key (lf-...), else the snippet.

    The 60s snippet from the middle is what the embedding was computed from.
    It is the fallback for tracks that are not downloaded, such as new likes
    that are in no playlist yet; the sorter itself keeps using it. Both answer
    range requests, so the browser can seek.

    Returns 404 when there is neither (snippet pruned with --prune-audio, or
    never fetched); the UI falls back to a link out to YouTube Music.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{5,20}", video_id or ""):
        return jsonify({"error": "bad id"}), 400
    if video_id.startswith("lf-"):
        finder = _local_files()
        song = finder.find(video_id) if finder else None
    else:
        song = get_library().path_for_video(video_id)
    if song:
        return send_file(song, conditional=True,
                         mimetype=mimetypes.guess_type(song)[0] or "application/octet-stream")
    audio_dir = os.path.join(_paths().VIBE_DIR, "audio")
    # m4a is what new fetches store; wav is the older format, still readable.
    for extension, mime in (("m4a", "audio/mp4"), ("wav", "audio/wav")):
        name = f"{video_id}.{extension}"
        if os.path.exists(os.path.join(audio_dir, name)):
            return send_from_directory(audio_dir, name, mimetype=mime)
    return jsonify({"error": "no preview"}), 404


@bp.route("/api/sort/assign", methods=["POST"])
def sort_assign():
    """Place one queued track. The pick is also a training label: the track
    joins the playlist, and playlists are what the next training run reads."""
    body = request.json or {}
    video_id, playlist = body.get("videoId"), body.get("playlist")
    if not video_id or not playlist:
        return jsonify({"error": "videoId and playlist are required"}), 400

    playlist_id = _playlist_ids().get(playlist)
    if not playlist_id:
        return jsonify({"error": f"unknown playlist {playlist!r}"}), 400

    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        from scripts.vibe import moves
        moves.add_tracks(headers_to_ytmusic(), playlist_id, [video_id])
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    _drop_from_queue(video_id)
    _log_decision({"kind": "manual", "videoId": video_id,
                   "playlist": playlist,
                   "title": body.get("title"), "artist": body.get("artist")})
    return jsonify({"ok": True})


@bp.route("/api/sort/skip", methods=["POST"])
def sort_skip():
    """Leave a track unsorted. It stays liked and reappears on a later run
    once the model has learned more."""
    video_id = (request.json or {}).get("videoId")
    if not video_id:
        return jsonify({"error": "videoId is required"}), 400
    _drop_from_queue(video_id)
    _log_decision({"kind": "skipped", "videoId": video_id})
    return jsonify({"ok": True})


# ── Misfiled tracks: the remodel proposals, reviewed one at a time ──────────
#
# /sort handles likes that are in no playlist. This handles the opposite: a
# track that is filed, but whose playlist the model scores badly while another
# scores well. The nightly `vibe_remodel.py plan` writes the proposals; here
# they are served minus the ones already decided, and a decision either moves
# the track (add to target, then remove from source) or keeps it, which hides
# it while it stays in that playlist.
#
# A playlist the owner marked as "to sort out" is a pile, not a sound: all its
# songs are listed here, straight from the cached library, with the plan's
# best guesses where it has them.

def _overlap_inputs():
    """(library, vectors, exclude, cache key), or None before anything is embedded."""
    meta = _read_json(f"{_paths().VIBE_DIR}/thresholds.json", {})
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    npz = os.path.join(_paths().VIBE_DIR, "embeddings", f"{backend}.npz")
    if not os.path.exists(npz) or not os.path.exists(_paths().VIBE_LIBRARY_FILE):
        return None
    key = (os.path.getmtime(npz), os.path.getmtime(_paths().VIBE_LIBRARY_FILE),
           tuple(_sorter_excludes()), tuple(sorted(_marked_ids())))
    return npz, key


def _overlap_state():
    """The overlap analysis and the vectors behind it, recomputed only when
    the embeddings or the library change."""
    inputs = _overlap_inputs()
    if inputs is None:
        return None
    npz, key = inputs
    if _overlap_cache["key"] != key:
        import numpy as np
        from scripts.vibe import overlap, review
        lib = review.without(_read_json(_paths().VIBE_LIBRARY_FILE, {}), _marked_ids())
        with np.load(npz) as data:
            vectors = {k: data[k] for k in data.files}
        exclude = _sorter_excludes()
        result = overlap.analyse(lib, vectors, exclude=exclude)
        if result is not None:
            result["splits"] = overlap.split_summary(lib, vectors, exclude=exclude)
        _overlap_cache.update(key=key, value=result,
                              vectors=(lib, vectors, exclude))
    return _overlap_cache


@bp.route("/api/sort/overlap")
def sort_overlap():
    """How the playlists overlap in sound: confusion matrix, entangled pairs,
    tracks worth a second look, and which playlists look like two."""
    state = _overlap_state()
    if state is None or state["value"] is None:
        return jsonify({"playlists": [], "stats": {}, "matrix": {},
                        "centroid_similarity": {}, "pairs": [], "tracks": [],
                        "splits": {}, "destinations": []})
    _mark_playable(state["value"]["tracks"])
    # Every playlist a review move may target, embedded or not yet.
    return jsonify({**_json_safe(state["value"]), "destinations": sorted(_playlist_ids())})


@bp.route("/api/sort/split")
def sort_split():
    """One playlist's plot: coordinates, its two halves, and the groups in it.

    A point's g is its group: the index in the kept groups (groups: "kept") or
    in the proposal ("proposed"); null for a track in none of them. groups is
    null when the playlist has neither.
    """
    title = request.args.get("playlist", "")
    state = _overlap_state()
    if state is None:
        return jsonify({"error": "nothing embedded yet"}), 404
    from scripts.vibe import groups, overlap
    lib, vectors, exclude = state["vectors"]
    detail = overlap.split_detail(lib, vectors, title, exclude=exclude)
    if detail is None:
        return jsonify({"error": f"unknown playlist {title!r}"}), 404
    proposals_file, confirmed_file = _groups_files()
    kept = groups.load(confirmed_file, {}).get(title)
    gs = kept or ((groups.load(proposals_file, {}).get("playlists") or {}).get(title) or {}).get("groups")
    ids = [pt["videoId"] for pt in detail["points"]]
    of = groups.plot_groups(ids, groups.track_vectors({i: vectors[i] for i in ids}), gs or [], bool(kept))
    for pt in detail["points"]:
        pt["g"] = of.get(pt["videoId"])
    detail["groups"] = ("kept" if kept else "proposed") if of else None
    _mark_playable(ex for cluster in detail["clusters"] for ex in cluster["examples"])
    return jsonify(_json_safe(detail))


# ── Sub-groups inside a playlist (vibe/groups.py) from the Sorter page ──────
# The groups layer: discover proposes how many sounds a playlist holds, the
# owner names and confirms them here instead of on the command line. Nothing
# here changes a YouTube playlist, a file or the sorter model; writing the
# group playlists stays the separate `vibe_groups.py playlists` step.

GROUP_NAME_MAX = 60
_groups_job = {"state": "idle", "steps": [], "started": None, "finished": None,
               "error": None}
_groups_job_lock = threading.Lock()
_groups_name_lock = threading.Lock()
_groups_thread = None


def _groups_files():
    return f"{_paths().VIBE_DIR}/groups.json", f"{_paths().VIBE_DIR}/groups_confirmed.json"


def _groups_llm_configured():
    return bool(os.getenv("VIBE_LLM_URL") and os.getenv("VIBE_LLM_MODEL"))


def _save_confirmed(confirmed):
    from scripts.vibe import groups
    groups.save(_groups_files()[1], confirmed)


def _clean_group_name(value):
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if not name:
        raise ValueError("a group needs a name")
    if len(name) > GROUP_NAME_MAX:
        raise ValueError(f"a group name is at most {GROUP_NAME_MAX} characters")
    return name


def _groups_job_run(steps):
    """Run vibe_groups.py steps one after the other, at idle priority."""
    script = os.path.join(_SCRIPTS_DIR, "vibe_groups.py")
    env = {**os.environ, "VIBE_DATA_DIR": _paths().VIBE_DIR,
           # The NAS is shared: a few threads, lowest priority.
           "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"}
    error = None
    for step in steps:
        with _groups_job_lock:
            _groups_job["step"] = step
        try:
            nice = ["nice", "-n", "19"] if shutil.which("nice") else []
            proc = subprocess.run(
                [*nice, sys.executable, script, *step.split()], env=env, cwd=_SCRIPTS_DIR,
                capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            error = f"{step}: took longer than an hour"
            break
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            error = f"{step}: " + (" / ".join(tail) or f"exit {proc.returncode}")
            break
    with _groups_job_lock:
        _groups_job.update(state="failed" if error else "done", error=error, step=None,
                           finished=datetime.datetime.now().isoformat(timespec="seconds"))


def _groups_job_start(steps):
    """Start a background run; False when one is already running."""
    global _groups_thread
    with _groups_job_lock:
        if _groups_job["state"] == "running":
            return False
        _groups_job.update(state="running", steps=list(steps), step=None, error=None,
                           started=datetime.datetime.now().isoformat(timespec="seconds"),
                           finished=None)
    _groups_thread = threading.Thread(target=_groups_job_run, args=(list(steps),), daemon=True)
    _groups_thread.start()
    return True


def _library_counts():
    """{title: songs} of every playlist as it is now, the ones the sorter leaves out not included."""
    from scripts.vibe import config, review
    lib = review.without(_read_json(_paths().VIBE_LIBRARY_FILE, None) or {}, _marked_ids())
    excludes = _sorter_excludes()
    return {p["title"]: len({t["videoId"] for t in p.get("tracks", [])}) for p in lib.get("playlists", [])
            if p["title"] not in config.EXCLUDED_TITLES and not any(x in p["title"].lower() for x in excludes)}


@bp.route("/api/sort/groups")
def sort_groups():
    """The proposed groups per playlist, the confirmed ones, the background run and the splits."""
    from scripts.vibe import groups, split_apply
    proposals_file, confirmed_file = _groups_files()
    proposals = groups.load(proposals_file, {})
    confirmed = groups.load(confirmed_file, {})
    playlists = {}
    for title, prop in (proposals.get("playlists") or {}).items():
        gs = []
        for g in prop.get("groups") or []:
            gs.append({**{k: v for k, v in g.items() if k != "centroid"},
                       "examples": [dict(e) for e in g.get("examples") or []]})
        playlists[title] = {**{k: v for k, v in prop.items() if k != "songs"}, "groups": gs}
    _mark_playable(e for p in playlists.values() for g in p["groups"] for e in g["examples"])
    with _groups_job_lock:
        job = dict(_groups_job)
    return jsonify(_json_safe({
        "at": proposals.get("at"),
        "playlists": playlists,
        "library": _library_counts(),
        "confirmed": {t: [{"name": g["name"], "confirmed_at": g.get("confirmed_at")} for g in gs]
                      for t, gs in confirmed.items()},
        "job": job,
        "splits": {t: split_apply.summary(j) for t, j in _split_jobs().items()},
        "llm": _groups_llm_configured(),
    }))


@bp.route("/api/sort/groups/members")
def sort_groups_members():
    """The tracks of each confirmed group of one playlist, nearest first."""
    from scripts.vibe import groups
    title = request.args.get("playlist", "")
    confirmed = groups.load(_groups_files()[1], {})
    if title not in confirmed:
        return jsonify({"error": f"no confirmed groups for {title!r}"}), 404
    state = _overlap_state()
    if state is None:
        return jsonify({"error": "nothing embedded yet"}), 404
    lib, raw, exclude = state["vectors"]
    found = groups.memberships(lib, groups.track_vectors(raw), {title: confirmed[title]},
                               exclude=exclude)
    members = {name: [{"videoId": t["videoId"], "artist": t.get("artist"), "title": t.get("title")}
                      for t in tracks] for name, tracks in found.items()}
    _mark_playable(t for tracks in members.values() for t in tracks)
    return jsonify({"playlist": title, "groups": members})


@bp.route("/api/sort/groups/confirm", methods=["POST"])
def sort_groups_confirm():
    """Keep the named groups of one playlist: {playlist, names: {number: name}}.

    Groups left out are not kept. Replaces earlier confirmed groups of that
    playlist, as the command line does.
    """
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title = body.get("playlist") or ""
    if _split_guard(title):
        return jsonify({"error": _split_guard(title)}), 409
    try:
        names = {}
        for num, name in (body.get("names") or {}).items():
            if not str(num).isdigit():
                raise ValueError(f"group number expected, got {num!r}")
            names[int(num)] = _clean_group_name(name)
        if not names:
            raise ValueError("keep at least one group, or reject the proposal")
        proposals_file, confirmed_file = _groups_files()
        confirmed = groups.confirm((groups.load(proposals_file, {}).get("playlists") or {}),
                                   groups.load(confirmed_file, {}), title, names)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed.get(title, [])]})


@bp.route("/api/sort/groups/rename", methods=["POST"])
def sort_groups_rename():
    """Rename one confirmed group: {playlist, name, new_name}."""
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, old = body.get("playlist") or "", body.get("name") or ""
    if _split_guard(title):
        return jsonify({"error": _split_guard(title)}), 409
    confirmed = groups.load(_groups_files()[1], {})
    group = next((g for g in confirmed.get(title, []) if g["name"] == old), None)
    if group is None:
        return jsonify({"error": f"{title!r} has no confirmed group {old!r}"}), 404
    try:
        new = _clean_group_name(body.get("new_name"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    taken = {g["name"].lower() for gs in confirmed.values() for g in gs if g is not group}
    if new.lower() in taken:
        return jsonify({"error": f"group name {new!r} is already used"}), 400
    group["name"] = new
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed[title]]})


@bp.route("/api/sort/groups/remove", methods=["POST"])
def sort_groups_remove():
    """Drop one confirmed group ({playlist, name}) or all of a playlist ({playlist})."""
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, name = body.get("playlist") or "", body.get("name")
    if _split_guard(title):
        return jsonify({"error": _split_guard(title)}), 409
    confirmed = groups.load(_groups_files()[1], {})
    if title not in confirmed:
        return jsonify({"error": f"no confirmed groups for {title!r}"}), 404
    if name is None:
        confirmed.pop(title)
    else:
        kept = [g for g in confirmed[title] if g["name"] != name]
        if len(kept) == len(confirmed[title]):
            return jsonify({"error": f"{title!r} has no confirmed group {name!r}"}), 404
        if kept:
            confirmed[title] = kept
        else:
            confirmed.pop(title)
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed.get(title, [])]})


@bp.route("/api/sort/groups/another-name", methods=["POST"])
def sort_groups_another_name():
    """Ask the model for another name for one proposed group.

    {playlist, number, avoid: [name]}: avoid is what the page shows for the
    other groups. The new name is stored as the group's proposal; nothing is
    kept until the owner confirms.
    """
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, number, avoid = body.get("playlist") or "", body.get("number"), body.get("avoid") or []
    if not str(number).isdigit() or not isinstance(avoid, list):
        return jsonify({"error": "expected {playlist, number, avoid: [name]}"}), 400
    if not _groups_llm_configured():
        return jsonify({"error": "naming needs VIBE_LLM_URL and VIBE_LLM_MODEL"}), 400
    proposals_file, confirmed_file = _groups_files()
    # One at a time, and never while a run rewrites the same file.
    with _groups_name_lock:
        with _groups_job_lock:
            if _groups_job["state"] == "running":
                return jsonify({"error": "a run is already going"}), 409
        proposals = groups.load(proposals_file, {})
        kept = [g["name"] for t, gs in groups.load(confirmed_file, {}).items() if t != title for g in gs]
        try:
            llm = groups.llm_config()
            name = groups.another_name(
                proposals.get("playlists") or {}, title, int(number),
                lambda prompt: groups.ask_llm(prompt, *llm, timeout=45, temperature=0.9),
                avoid=[*(str(a)[:GROUP_NAME_MAX] for a in avoid[:20]), *kept])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # gateway down, timeout, unreadable key file
            current_app.logger.warning("another group name failed: %s", type(exc).__name__)
            return jsonify({"error": "the model did not answer, try again in a moment"}), 502
        if not name:
            return jsonify({"error": "the model had no new name, type your own"}), 502
        # A run may have rewritten the file while the model was thinking: store the
        # name only on the same proposal, and leave the file to a run still going.
        with _groups_job_lock:
            fresh = groups.load(proposals_file, {})
            if _groups_job["state"] != "running" and fresh.get("at") == proposals.get("at"):
                for g in fresh["playlists"][title]["groups"]:
                    if g["number"] == int(number):
                        groups.offer_name(g, name)
                groups.save(proposals_file, fresh)
    return jsonify({"playlist": title, "number": int(number), "name": name})


@bp.route("/api/sort/groups/discover", methods=["POST"])
def sort_groups_discover():
    """Look for groups again in the background, then name them when an LLM is set.

    {redo: true} also re-splits playlists that already have confirmed groups
    (their confirmed groups stay until confirmed again). {only: "name"} only
    asks for names.
    """
    body = request.get_json(silent=True) or {}
    if body.get("only") == "name":
        if not _groups_llm_configured():
            return jsonify({"error": "naming needs VIBE_LLM_URL and VIBE_LLM_MODEL"}), 400
        steps = ["name"]
    else:
        steps = ["discover --redo" if body.get("redo") else "discover"]
        if _groups_llm_configured():
            steps.append("name")
    if not _groups_job_start(steps):
        return jsonify({"error": "a run is already going"}), 409
    return jsonify({"started": steps}), 202


# library.json is read, changed and saved by the split's worker and by clicks on
# the review pages, at the same moment when it happens to be.
_library_lock = threading.RLock()


def _alone_on_the_library(view):
    @functools.wraps(view)
    def wrapped(*args, **kwargs):
        with _library_lock:
            return view(*args, **kwargs)
    return wrapped


# ── Splits that take effect ────────────────────────────────────────────────
# A kept group is a layer on top; this makes it real: a private playlist per
# group, its songs moved out of the source with the same move the review pages
# use, and the owner's own files into a folder per group. Slowly, in the
# background: YouTube watches for bursts of edits. vibe/split_apply.py holds
# the planning and the job file; a job survives a restart (resume_splits).

SPLIT_PAUSE = (float(os.getenv("SPLIT_PAUSE_MIN", "45")), float(os.getenv("SPLIT_PAUSE_MAX", "90")))
SPLIT_MAX_ERRORS = 3
SPLIT_NIGHT_WAIT = 30          # seconds between looks whether the nightly run has ended
SPLIT_NEW_PLAYLIST_WAIT = 90   # a playlist made a moment ago cannot be read for about a minute
_split_lock = threading.RLock()
_split_stop = threading.Event()
_split_thread = None


def _split_jobs():
    from scripts.vibe import split_apply
    return _read_json(f"{_paths().VIBE_DIR}/{split_apply.JOBS_FILE}", {})


def _split_save(title, job):
    from scripts.vibe import groups, split_apply
    with _split_lock:
        jobs = _split_jobs()
        jobs[title] = job
        groups.save(f"{_paths().VIBE_DIR}/{split_apply.JOBS_FILE}", jobs)


def _first_line(exc):
    return str(exc).splitlines()[0][:300] if str(exc) else type(exc).__name__


def _split_running():
    return _split_thread is not None and _split_thread.is_alive()


def _split_guard(title):
    """The error for a change to groups that already are playlists, or None."""
    from scripts.vibe import split_apply
    if split_apply.holds(_split_jobs().get(title)):
        return (f"{title!r} is split on YouTube Music under these names; undo the split first")
    return None


def _split_local():
    """(library dir, folder map) of the owner's own files, or (None, {})."""
    from scripts.vibe import local_import
    try:
        folder_map = local_import.load_folder_map(local_import.FOLDER_MAP) if local_import.LIBRARY_DIR else {}
    except (OSError, ValueError, SystemExit):
        folder_map = {}
    if not folder_map or not os.path.isdir(local_import.LIBRARY_DIR):
        return None, {}
    return local_import.LIBRARY_DIR, folder_map


def _split_ytmusic():
    from scripts.vibe import library
    from scripts.ytmusic_auth import headers_to_ytmusic
    ytmusic = headers_to_ytmusic()
    library.check_auth(ytmusic)
    return ytmusic


def _split_pause(seconds=None):
    """Wait between two edits; True when the owner pressed Stop."""
    return _split_stop.wait(random.uniform(*SPLIT_PAUSE) if seconds is None else seconds)


def _split_plan_files(title, job):
    """Add the own files to a new job. Reads the network share, so in the worker."""
    from scripts.vibe import groups, local_train, split_apply
    library_dir, folder_map = _split_local()
    meta = _read_json(f"{_paths().VIBE_DIR}/thresholds.json", {})
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    # vectors of another embedding backend cannot be compared with the groups
    if library_dir and folder_map.get(title) and local_train.cache_backend() == backend:
        vectors = groups.track_vectors(local_train.load_cache()[0])
        gs = groups.load(_groups_files()[1], {}).get(title) or []
        files = split_apply.plan_files(library_dir, folder_map[title], title, gs, vectors,
                                       _paths().DOWNLOAD_DIR)
        known = {f["to"] for f in job["files"]}
        job["files"] += [f for f in files if f["to"] not in known]
    job["files_planned"] = True


def _split_turn(title, job):
    """This side of the nightly lock, for one edit (vibe/nightlock.py). Waits
    while the nightly run reads and sorts; None when the owner pressed Stop."""
    from scripts.vibe import nightlock
    while True:
        lock = nightlock.take(_paths().VIBE_DIR)
        if bool(job.get("paused")) != (lock is None):
            job["paused"] = lock is None
            _split_save(title, job)
        if lock is not None:
            return lock
        if _split_pause(SPLIT_NIGHT_WAIT):
            job["paused"] = False
            return None


def _split_listed(ytmusic):
    """{title: id} of the owner's playlists, as YouTube Music lists them now."""
    return {p.get("title"): p.get("playlistId") for p in ytmusic.get_library_playlists(limit=None)}


def _split_make_playlists(title, job):
    """The private playlists the job still needs, also added to the cached library."""
    from scripts.vibe import split_apply
    names = [n for n in dict.fromkeys(m["target"] for m in split_apply.todo(job, "moves"))
             if n not in job["playlists"]]
    if not names:
        return
    ytmusic = _split_ytmusic()
    for name in names:
        # Cut off between making it and saving its id: it is there already.
        made = _split_listed(ytmusic).get(name) if job.get("making") == name else None
        if not made:
            job["making"] = name
            _split_save(title, job)
            made = ytmusic.create_playlist(name, f"Split by sound from {title}", privacy_status="PRIVATE")
        if not isinstance(made, str):
            raise RuntimeError(f"YouTube Music did not make the playlist {name!r}")
        job["playlists"][name] = made
        job.pop("making", None)
        _split_save(title, job)
    _split_pause(SPLIT_NEW_PLAYLIST_WAIT)


def _split_deleted(ids):
    """Which of these playlist ids the owner deleted on YouTube Music.

    Missing from the cached library is not deleted: one failed read during a
    refresh leaves a playlist out of it as well. So YouTube is asked, by id and
    then by its list."""
    if not ids:
        return set()
    ytmusic, listed, deleted = _split_ytmusic(), None, set()
    for playlist_id in ids:
        try:
            ytmusic.get_playlist(playlist_id, limit=1)
            continue
        except Exception:  # noqa: BLE001 - deleted, or a failed read: the list tells
            pass
        listed = listed if listed is not None else set(_split_listed(ytmusic).values())
        if playlist_id not in listed:
            deleted.add(playlist_id)
    return deleted


def _split_still_there(job, lib):
    """The playlists earlier passes made, without the ones the owner deleted since."""
    made = (job or {}).get("playlists") or {}
    known = {p.get("id") for p in lib["playlists"]}
    deleted = _split_deleted([i for i in made.values() if i not in known])
    return {n: i for n, i in made.items() if i not in deleted}


def _split_let_go(job):
    """Before an undo: songs whose group playlist, or the source itself, was deleted
    cannot go back. Without this they would hold the playlist's groups for good."""
    from scripts.vibe import split_apply
    items = split_apply.todo(job, "moves")
    if not items:
        return
    deleted = _split_deleted([i for i in (job.get("source"), *job["playlists"].values()) if i])
    for item in items:
        if job.get("source") in deleted or job["playlists"].get(item["target"]) in deleted:
            item["gone"] = True
            item.pop("moving", None)
    job["playlists"] = {n: i for n, i in job["playlists"].items() if i not in deleted}


def _split_know_playlists(title, job):
    """The nightly refresh may have read YouTube before a new playlist was listed,
    or have failed to read one."""
    want = {**job["playlists"], **({title: job["source"]} if job.get("source") else {})}
    with _library_lock:
        lib = _read_json(_paths().VIBE_LIBRARY_FILE, {"playlists": []})
        have = {p["title"] for p in lib["playlists"]}
        missing = [(n, i) for n, i in want.items() if n not in have]
        if missing:
            lib["playlists"] += [{"id": i, "title": n, "tracks": []} for n, i in missing]
            _save_library(lib)


def _split_file(title, job, library_dir, item):
    """One own file to its group's folder, or back."""
    from scripts.vibe import split_apply
    undo = job["direction"] == "undo"
    if not item.get("moving"):
        item["moving"] = True
        _split_save(title, job)
    if split_apply.move_file(library_dir, item, undo):
        item["done"] = not undo
        _tell_player(library_dir, *((item["to"], item["from"]) if undo else (item["from"], item["to"])))
    else:
        item["gone"] = True
    item.pop("moving", None)
    _split_save(title, job)


def _tell_player(library_dir, old, new):
    """An own file moved: its row in the player's library keeps its id, so the
    local playlists and the history still find it. Nothing to do when the player
    does not have this folder."""
    library = get_library()
    old, new = (os.path.abspath(os.path.join(library_dir, p)) for p in (old, new))
    for root, _source in library.roots:
        if all(os.path.commonpath([root, p]) == root for p in (old, new)):
            try:
                library.note_moved(root, os.path.relpath(old, root), os.path.relpath(new, root))
            except Exception as exc:  # noqa: BLE001 - the file is moved; the next scan finds it
                current_app.logger.warning("split: player not told of a moved file: %s", exc)


def _split_song(title, job, item):
    """One song to its group, or back. None when it is where it belongs now,
    "gone" when the owner took it out, otherwise YouTube's error."""
    from scripts.vibe.moves import live_set_video_id
    undo, video_id = job["direction"] == "undo", item["videoId"]
    current, target = (item["target"], title) if undo else (title, item["target"])
    if item.get("moving"):
        try:
            ytmusic, ids = _split_ytmusic(), _playlist_ids()
            here, there = (bool(live_set_video_id(ytmusic, ids[p], video_id)) for p in (current, target))
        except Exception as exc:  # noqa: BLE001 - counted as a refusal
            return str(exc) or type(exc).__name__
        if there and not here:
            lib = _read_json(_paths().VIBE_LIBRARY_FILE, {"playlists": []})
            cached = {p["title"] for p in lib["playlists"] for t in p["tracks"] if t.get("videoId") == video_id}
            if target not in cached or current in cached:
                _record_move(video_id, current, target, item["title"], item["artist"])
            return None
        if not here:
            return "gone"
    else:
        item["moving"] = True
        _split_save(title, job)
    error = _move_between_playlists(video_id, current, target, item["title"], item["artist"])
    if error and error[0].startswith("the track is not in"):
        return "gone"       # the owner moved it meanwhile: leave it there
    return error[0] if error else None


def _split_work(title, job):
    from scripts.vibe import split_apply
    undo = job["direction"] == "undo"
    if not undo and not job.get("files_planned"):
        _split_plan_files(title, job)
        _split_save(title, job)
    if undo:
        _split_let_go(job)
        _split_save(title, job)
    else:
        _split_make_playlists(title, job)
    library_dir = _split_local()[0]
    files = split_apply.todo(job, "files") if library_dir else []
    for item in files:
        lock = None if _split_stop.is_set() else _split_turn(title, job)
        if lock is None:
            return "stopped", None
        with lock:
            _split_file(title, job, library_dir, item)
    if files:
        get_library().scan_async()       # rebuilds the folder playlists
    errors, first = 0, True
    for item in split_apply.todo(job, "moves"):
        if (_split_stop.is_set() if first else _split_pause()):
            return "stopped", None
        first = False
        lock = _split_turn(title, job)
        if lock is None:
            return "stopped", None
        with lock:
            _split_know_playlists(title, job)
            error = _split_song(title, job, item)
            if error and error != "gone":
                # It keeps "moving": the add may have worked and the remove not.
                errors += 1
                current_app.logger.warning("split %s: %s not moved: %s", title, item["videoId"], error)
                if errors >= SPLIT_MAX_ERRORS:
                    return "stopped", f"YouTube Music refused {errors} songs in a row: {error}"
                continue
            errors = 0
            if error:
                item["gone"] = True
            else:
                item["done"] = not undo
                _relocate_download(item["videoId"], *((item["target"], title) if undo else (title, item["target"])))
            item.pop("moving", None)
            _split_save(title, job)
    left = len(split_apply.todo(job, "moves"))
    if left:
        return "stopped", f"{left} songs could not be moved; Continue tries them again"
    return ("undone" if undo else "done"), None


def _split_run(app, title):
    from scripts.vibe import split_apply
    with app.app_context():
        job = _split_jobs()[title]
        try:
            state, error = _split_work(title, job)
        except Exception as exc:
            app.logger.exception("split %s failed", title)
            state, error = "stopped", _first_line(exc)
        job.update(state=state, error=error, paused=False, finished=split_apply.now())
        _split_save(title, job)


def _split_start(title, job):
    """Save the job and start its worker; False when another split is running."""
    global _split_thread
    with _split_lock:
        if _split_running():
            return False
        job.update(state="running", error=None, finished=None)
        _split_save(title, job)
        _split_stop.clear()
        _split_thread = threading.Thread(target=_split_run, daemon=True,
                                         args=(current_app._get_current_object(), title))
        _split_thread.start()
    return True


def resume_splits(app):
    """After a restart: go on with the split that was running."""
    with app.app_context():
        for title, job in _split_jobs().items():
            if job["state"] == "running":
                return _split_start(title, job)
    return False


@bp.route("/api/sort/groups/apply", methods=["POST"])
def sort_groups_apply():
    """Make the kept groups of one playlist real: {playlist}. Again later is a
    next pass, for songs analysed or added since. {dry_run: true} only counts and
    changes nothing.
    """
    from scripts.download import folder_name
    from scripts.vibe import groups, split_apply
    body = request.get_json(silent=True) or {}
    title = body.get("playlist") or ""
    if _split_running():
        return jsonify({"error": "another split is still running"}), 409
    state = _overlap_state()
    if state is None:
        return jsonify({"error": "nothing embedded yet"}), 404
    lib, raw, exclude = state["vectors"]
    # Names and ids come from the whole library: the one above can leave out
    # playlists the sorter does not compare.
    everything = _read_json(_paths().VIBE_LIBRARY_FILE, {"playlists": []})
    job = _split_jobs().get(title)
    gs = groups.load(_groups_files()[1], {}).get(title)
    if not gs:
        return jsonify({"error": f"keep the groups of {title!r} first"}), 400
    try:
        made = _split_still_there(job, everything)
    except Exception as exc:
        return jsonify({"error": f"YouTube Music: {_first_line(exc)}"}), 502
    try:
        split_apply.check_names(everything, title, [g["name"] for g in gs], folder_name, own=set(made.values()))
        hidden = [g["name"] for g in gs if any(p in g["name"].lower() for p in exclude)]
        if hidden:
            raise ValueError(f"the sorter leaves playlists named like {hidden[0]!r} alone; give the group another name")
        moves, waiting = split_apply.plan_moves(lib, groups.track_vectors(raw), title, gs, exclude)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    counts = {g["name"]: sum(m["target"] == g["name"] for m in moves) for g in gs}
    library_dir, folder_map = _split_local()
    report = {"playlist": title, "songs": counts, "waiting": waiting,
              "minutes": round(len(moves) * sum(SPLIT_PAUSE) / 120),
              "own_files": bool(library_dir and folder_map.get(title))}
    if body.get("dry_run"):
        return jsonify(report)
    source = next(p for p in lib["playlists"] if p["title"] == title)
    try:
        # YouTube refuses to take songs out of someone else's playlist, after
        # they were added to the new one: ask before anything is made.
        if moves and not _split_ytmusic().get_playlist(source["id"], limit=1).get("owned", True):
            return jsonify({"error": f"{title!r} is someone else's playlist, its songs cannot be moved"}), 400
    except Exception as exc:
        return jsonify({"error": f"YouTube Music: {_first_line(exc)}"}), 502
    new = split_apply.merged(job, moves, [], waiting)
    new.update(playlists=made, source=source["id"])
    if (job or {}).get("making"):
        new["making"] = job["making"]
    if not _split_start(title, new):
        return jsonify({"error": "another split is still running"}), 409
    return jsonify(report), 202


@bp.route("/api/sort/groups/apply/<action>", methods=["POST"])
def sort_groups_apply_action(action):
    """stop, continue or undo the split of one playlist: {playlist}."""
    title = (request.get_json(silent=True) or {}).get("playlist") or ""
    job = _split_jobs().get(title)
    if action not in ("stop", "continue", "undo"):
        return jsonify({"error": f"unknown action {action!r}"}), 404
    if not job:
        return jsonify({"error": f"{title!r} was not split"}), 404
    if action == "stop":
        if job["state"] == "running":
            _split_stop.set()
        return jsonify({"ok": True})
    if action == "undo":
        job["direction"] = "undo"
    if not _split_start(title, job):
        return jsonify({"error": "another split is still running"}), 409
    return jsonify({"ok": True}), 202


def _remodel_rows():
    import csv
    if not os.path.exists(_paths().REMODEL_REVIEW_FILE):
        return []
    with open(_paths().REMODEL_REVIEW_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _remodel_decisions():
    return _read_json(_paths().REMODEL_DECISIONS_FILE, {})


def _record_remodel_decision(video_id, **fields):
    decisions = _remodel_decisions()
    decisions[video_id] = {**fields,
                           "at": datetime.datetime.utcnow().isoformat()}
    os.makedirs(_paths().VIBE_DIR, exist_ok=True)
    tmp = _paths().REMODEL_DECISIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(decisions, f, indent=2, ensure_ascii=False)
    os.replace(tmp, _paths().REMODEL_DECISIONS_FILE)


def _kept_in(decision):
    """The playlists the owner said this song stays in. A record from before
    `kept` existed knows one, in `from`."""
    kept = set(decision.get("kept") or ())
    if decision.get("action") == "keep":
        kept.add(decision.get("from"))
    return kept


def _remodel_entry(row, waiting=False):
    return {
        "videoId": row.get("videoId"),
        "artist": row.get("artist"),
        "title": row.get("title"),
        "current": row.get("current"),
        "p_current": float(row.get("p_current") or 0),
        "suggested": row.get("suggested") or None,
        "p_suggested": float(row.get("p_suggested") or 0),
        "runner_up": row.get("runner_up") or None,
        "p_runner_up": float(row.get("p_runner_up") or 0),
        "waiting": waiting,
    }


@bp.route("/api/sort/remodel")
def sort_remodel():
    from scripts.vibe import review
    decided = _remodel_decisions()
    kept = {video_id: _kept_in(d) for video_id, d in decided.items()}
    lib = _read_json(_paths().VIBE_LIBRARY_FILE, None) or {}
    marked = _marked_ids()
    marked_titles = sorted(review.titles(lib, marked))
    rows = _remodel_rows()
    guesses = {r.get("videoId"): r for r in rows if r.get("waiting")}

    # Only "keep" hides a waiting song. One that was moved out and is back in
    # the pile was put there again to be sorted again. A song in two piles is
    # one question, so it is listed once.
    piles = {}
    for t in review.waiting(lib, marked):
        if t["current"] not in kept.get(t["videoId"], ()):
            piles.setdefault(t["videoId"], t)
    waiting = [{**guesses.get(t["videoId"], {}), "videoId": t["videoId"], "artist": t.get("artist"),
                "title": t.get("title"), "current": t["current"]} for t in piles.values()]
    waiting.sort(key=lambda r: -float(r.get("p_suggested") or 0))
    tracks = [_remodel_entry(row, waiting=True) for row in waiting]
    for row in rows:
        video_id, current = row.get("videoId"), row.get("current")
        if row.get("waiting") or current in marked_titles or video_id in piles:
            continue
        # A kept track stays hidden while it sits in that playlist; a moved
        # one reappears only if the next plan flags it in its new home.
        if decided.get(video_id, {}).get("from") == current or current in kept.get(video_id, ()):
            continue
        tracks.append(_remodel_entry(row))
    _mark_playable(tracks)
    generated_at = None
    if os.path.exists(_paths().REMODEL_REVIEW_FILE):
        generated_at = datetime.datetime.utcfromtimestamp(
            os.path.getmtime(_paths().REMODEL_REVIEW_FILE)).isoformat()
    return jsonify({"generated_at": generated_at, "tracks": tracks,
                    "playlists": sorted(_playlist_ids().keys()),
                    "to_sort_out": marked_titles})


@bp.route("/api/sort/remodel/playlist", methods=["POST"])
def sort_remodel_playlist():
    """Mark a playlist as "to sort out", or stop that: {playlist, on}. Changes
    nothing on YouTube Music; the sorter follows on the next nightly run."""
    from scripts.vibe import review
    body = request.get_json(silent=True) or {}
    playlist_id = _playlist_ids().get(body.get("playlist"))
    if not playlist_id or not isinstance(body.get("on"), bool):
        return jsonify({"error": "a known playlist and on (true or false) are required"}), 400
    ids = _marked_ids()
    (ids.add if body["on"] else ids.discard)(playlist_id)
    review.save(ids, _paths().VIBE_DIR)
    return jsonify({"ok": True})


@bp.route("/api/sort/remodel/move", methods=["POST"])
def sort_remodel_move():
    body = request.json or {}
    video_id, current, target = (body.get("videoId"), body.get("current"),
                                 body.get("target"))
    if not video_id or not current or not target:
        return jsonify({"error": "videoId, current and target are required"}), 400
    error = _move_between_playlists(video_id, current, target,
                                    body.get("title"), body.get("artist"))
    if error:
        return jsonify({"error": error[0]}), error[1]
    _relocate_download(video_id, current, target)
    return jsonify({"ok": True})


def _relocate_download(video_id, current, target):
    """Let the downloaded file follow a YouTube move into the target's folder.

    Without this a review move left the file in the old folder, and the nightly
    download fetched a second copy into the new one: the player then showed the
    track twice, and the duplicate finder, which reads the playlists, saw
    nothing (card 17). Returns {old relpath: new relpath}; empty when there was
    no file to move, or when the target folder already has the track (that
    leftover is housekeeping's to quarantine, never a second copy here)."""
    from scripts.download import folder_name
    from scripts.housekeeping import ARCHIVE, read_archive, relocate_one
    src, dst = folder_name(current), folder_name(target)
    if video_id in read_archive(os.path.join(_paths().DOWNLOAD_DIR, dst, ARCHIVE)):
        return {}
    try:
        moved = relocate_one(_paths().DOWNLOAD_DIR, video_id, src, dst)
    except OSError as e:  # the YouTube move stands; housekeeping catches up
        current_app.logger.warning("move %s: file not relocated: %s", video_id, e)
        return {}
    if moved:
        library = get_library()
        for old, new in moved.items():   # same ids, so a playing track keeps playing
            library.note_moved(_paths().DOWNLOAD_DIR, old, new)
        library.scan_async()             # rebuilds the folder playlists
    return moved


def _move_between_playlists(video_id, current, target, title=None, artist=None):
    """Move one track on YouTube Music and record it everywhere a move counts:
    the cached library, the moves ledger, the remodel decisions and the
    decision log (a move is a training label). Returns None, or (error, status).

    Shared by the misfiled review, the stats review and the player."""
    if target == current:
        return "target is the current playlist", 400
    if target not in _playlist_ids():
        return f"unknown playlist {target!r}", 400

    lib = _read_json(_paths().VIBE_LIBRARY_FILE, None)
    if not lib:
        return "no cached library", 500
    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        from scripts.vibe.moves import move_track
        move_track(headers_to_ytmusic(), lib, video_id, current, target)
    except Exception as e:
        return str(e), 500

    _record_move(video_id, current, target, title, artist)
    return None


def _record_move(video_id, current, target, title=None, artist=None):
    """A move YouTube Music has made, everywhere it counts."""
    from scripts.vibe.moves import relocate_in_library
    # Mirror the move in the cached library so the same track can't be moved
    # from a playlist it has just left, and the stats stay consistent. Read again
    # here: another move may have been saved while YouTube answered.
    with _library_lock:
        lib = _read_json(_paths().VIBE_LIBRARY_FILE, {"playlists": []})
        relocate_in_library(lib, video_id, current, target)
        _save_library(lib)

    record = {"videoId": video_id, "artist": artist,
              "title": title, "current": current, "target": target}
    os.makedirs(os.path.dirname(_paths().MOVES_LEDGER_FILE), exist_ok=True)
    with open(_paths().MOVES_LEDGER_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps({**record, "source": "ui",
                            "moved_at": datetime.datetime.utcnow().isoformat()},
                           ensure_ascii=False) + "\n")
    # What was kept elsewhere stays kept; the two playlists of this move start afresh.
    kept = _kept_in(_remodel_decisions().get(video_id, {})) - {current, target}
    _record_remodel_decision(video_id, action="move", **{"from": current},
                             to=target, **({"kept": sorted(kept)} if kept else {}))
    _log_decision({"kind": "remodel", "videoId": video_id, "playlist": target,
                   "from": current, "title": title, "artist": artist})


@bp.route("/api/sort/remodel/keep", methods=["POST"])
def sort_remodel_keep():
    body = request.json or {}
    video_id, current = body.get("videoId"), body.get("current")
    if not video_id or not current:
        return jsonify({"error": "videoId and current are required"}), 400
    # A song can be in more playlists than the card names. "Keep" on a pile's
    # card answers for every pile it is in, and an earlier keep is not forgotten.
    from scripts.vibe import review
    piles = {t["current"] for t in review.waiting(_read_json(_paths().VIBE_LIBRARY_FILE, None) or {}, _marked_ids())
             if t["videoId"] == video_id}
    kept = _kept_in(_remodel_decisions().get(video_id, {})) | {current} | (piles if current in piles else set())
    _record_remodel_decision(video_id, action="keep", **{"from": current}, kept=sorted(kept))
    _log_decision({"kind": "remodel_keep", "videoId": video_id,
                   "playlist": current})
    return jsonify({"ok": True})


# ── Duplicates: same track twice in a playlist (A), in several playlists (B),
# or the same song under different uploads (C). Computed from the cached
# library on request — no model involved — and resolved one group at a time.

def _dupes():
    from scripts.vibe.dedupe import find_duplicates
    lib = _read_json(_paths().VIBE_LIBRARY_FILE, None) or {"playlists": []}
    return lib, find_duplicates(lib, _sorter_excludes())


def _dupes_decisions():
    return _read_json(_paths().DUPES_DECISIONS_FILE, {})


def _dupes_hidden(decided, key):
    """Whether a decided group stays off the page.

    A skip hides it for good. A resolve (or keep) removed every copy but the
    kept one, so the group only exists again when a removed copy came back —
    the nightly sort re-filed one (#596), or it was added by hand. Then the
    decision no longer holds and the group is shown again."""
    decision = decided.get(key)
    return bool(decision) and decision.get("action") == "skip"


def _dupes_resurfaced(decided, key):
    decision = decided.get(key) or {}
    if decision.get("action") not in ("resolve", "keep"):
        return None
    return {"keep": decision.get("keep"), "at": decision.get("at")}


def _record_dupes_decision(key, **fields):
    decisions = _dupes_decisions()
    decisions[key] = {**fields, "at": datetime.datetime.utcnow().isoformat()}
    os.makedirs(_paths().VIBE_DIR, exist_ok=True)
    tmp = _paths().DUPES_DECISIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(decisions, f, indent=2, ensure_ascii=False)
    os.replace(tmp, _paths().DUPES_DECISIONS_FILE)


def _save_library(lib):
    """Read and save under _library_lock: a split and the review pages both write."""
    tmp = _paths().VIBE_LIBRARY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lib, f, indent=2, ensure_ascii=False)
    os.replace(tmp, _paths().VIBE_LIBRARY_FILE)


def _ledger_removals(removals, reason):
    os.makedirs(os.path.dirname(_paths().REMOVALS_LEDGER_FILE), exist_ok=True)
    stamp = datetime.datetime.utcnow().isoformat()
    with open(_paths().REMOVALS_LEDGER_FILE, "a", encoding="utf-8") as f:
        for r in removals:
            f.write(json.dumps({**r, "reason": reason, "source": "ui",
                                "removed_at": stamp}, ensure_ascii=False) + "\n")


def _quarantine_resolved(lib, removals, keep_of):
    """The file follows its playlist removal into housekeeping's quarantine.

    Without this the loser of a resolved duplicate stayed in its old folder
    (card 17). Only placements that really left the cached library count, so a
    failed YouTube call never touches a file. Returns response fields, each
    present only when it has something to say."""
    from scripts.housekeeping import new_run_folder, quarantine_removed
    still = {(p["title"], t.get("videoId"))
             for p in lib.get("playlists", []) for t in p.get("tracks", [])}
    gone = [pair for pair in dict.fromkeys((r["playlist"], r["videoId"]) for r in removals)
            if pair not in still]
    dest_root = new_run_folder()          # one run folder for the whole click
    moved, kept, errors = 0, [], []
    for title, video_id in gone:
        try:
            status, names = quarantine_removed(lib, video_id, title, keep_of(video_id),
                                               base=_paths().DOWNLOAD_DIR, dest_root=dest_root)
        except Exception as e:  # noqa: BLE001 - the removal stands; the user is told
            current_app.logger.warning("resolve %s in %s: file not quarantined: %s",
                               video_id, title, e)
            errors.append(f"{title}: {e}")
            continue
        if status == "moved":
            moved += len(names)
        elif status == "only_copy":
            kept += [f"{title}: {n}" for n in names]
    if moved or errors:
        get_library().scan_async()        # the player drops what left the folder
    fields = {"quarantined": moved, "files_kept": kept, "file_errors": errors}
    return {k: v for k, v in fields.items() if v}


@bp.route("/api/sort/duplicates")
def sort_duplicates():
    lib, dupes = _dupes()
    decided = _dupes_decisions()

    tier_a = [{"playlist": w["playlist"], "videoId": w["videoId"],
               "artist": w["track"].get("artist"), "title": w["track"].get("title"),
               "extra": w["count"] - 1}
              for w in dupes["within"]]

    groups = []
    for entry in dupes["across"]:
        key = f"B:{entry['videoId']}"
        if _dupes_hidden(decided, key):
            continue
        track = entry["track"]
        groups.append({
            "key": key, "tier": "B", "videoId": entry["videoId"],
            "artist": track.get("artist"), "title": track.get("title"),
            "options": [{"value": p, "label": p} for p in entry["playlists"]],
            "note": "in several playlists — keep it in which one?",
            "resurfaced": _dupes_resurfaced(decided, key),
        })
    for group in dupes["reuploads"]:
        ids = sorted(group["copies"])
        key = "C:" + ",".join(ids)
        if _dupes_hidden(decided, key):
            continue
        copies = group["copies"]
        all_playlists = {p for info in copies.values() for p in info["playlists"]}
        first = copies[ids[0]]["track"]
        groups.append({
            "key": key, "tier": "C", "videoId": ids[0],
            "artist": first.get("artist"), "title": first.get("title"),
            "options": [{"value": vid,
                         "label": f"{copies[vid]['track'].get('artist') or '?'} — "
                                  f"{copies[vid]['track'].get('title') or '?'}",
                         "playlists": copies[vid]["playlists"],
                         "videoId": vid}
                        for vid in ids],
            "note": ("same song uploaded twice in one playlist" if len(all_playlists) == 1
                     else "copies live in different playlists — the loser leaves its playlist entirely"),
            "resurfaced": _dupes_resurfaced(decided, key),
        })
    _mark_playable([*groups, *(o for g in groups for o in g["options"] if o.get("videoId"))])
    groups.sort(key=lambda g: (g["tier"], (g["artist"] or "").lower(), (g["title"] or "").lower()))
    return jsonify({"tier_a": tier_a, "tier_a_extra": sum(t["extra"] for t in tier_a),
                    "groups": groups, "playlists": dupes["playlists"]})


@bp.route("/api/sort/duplicates/resolve", methods=["POST"])
@_alone_on_the_library
def sort_duplicates_resolve():
    body = request.json or {}
    key, keep = body.get("key"), body.get("keep")
    if not key:
        return jsonify({"error": "key is required"}), 400
    lib, dupes = _dupes()
    placements = dupes["placements"]
    removals, reason = [], ""

    if key == "A":
        for w in dupes["within"]:
            for extra in w["entries"][1:]:
                removals.append({"tier": "A", "playlist": w["playlist"],
                                 "videoId": w["videoId"],
                                 "setVideoId": extra.get("setVideoId"),
                                 "label": f"{w['track'].get('artist')} — {w['track'].get('title')}"})
        reason = "listed twice in this playlist"
    elif key.startswith("B:"):
        video_id = key[2:]
        titles = sorted({t for t, _ in placements.get(video_id, [])})
        if keep not in titles:
            return jsonify({"error": f"keep must be one of {titles}"}), 400
        for title, track in placements.get(video_id, []):
            if title != keep:
                removals.append({"tier": "B", "playlist": title, "videoId": video_id,
                                 "setVideoId": track.get("setVideoId"),
                                 "label": f"{track.get('artist')} — {track.get('title')}"})
        reason = f"kept in {keep}"
    elif key.startswith("C:"):
        ids = key[2:].split(",")
        if keep not in ids:
            return jsonify({"error": "keep must be one of the copies"}), 400
        for video_id in ids:
            if video_id == keep:
                continue
            for title, track in placements.get(video_id, []):
                removals.append({"tier": "C", "playlist": title, "videoId": video_id,
                                 "setVideoId": track.get("setVideoId"),
                                 "label": f"{track.get('artist')} — {track.get('title')}"})
        reason = f"kept copy {keep}"
    else:
        return jsonify({"error": "unknown key"}), 400

    if not removals:
        if key != "A":
            _record_dupes_decision(key, action="keep", keep=keep)
        return jsonify({"ok": True, "removed": 0})

    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        from scripts.vibe.removals import remove_placements
        done, failed, errors = remove_placements(headers_to_ytmusic(), lib, removals)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    if done:
        _save_library(lib)
        _ledger_removals([r for r in removals], reason)
        _log_decision({"kind": "dedupe", "tier": key[0], "removed": done, "keep": keep})
    if key != "A" and not failed:
        _record_dupes_decision(key, action="resolve", keep=keep, removed=done)
    # Tier A keeps one placement in the same playlist, so its file stays.
    files = {}
    if done and key != "A":
        files = _quarantine_resolved(lib, removals,
                                     lambda vid: keep if key.startswith("C:") else vid)
    if failed:
        return jsonify({"error": "; ".join(errors), "removed": done, **files}), 500
    return jsonify({"ok": True, "removed": done, **files})


@bp.route("/api/sort/duplicates/skip", methods=["POST"])
def sort_duplicates_skip():
    key = (request.json or {}).get("key")
    if not key or key == "A":
        return jsonify({"error": "key is required"}), 400
    _record_dupes_decision(key, action="skip")
    return jsonify({"ok": True})
