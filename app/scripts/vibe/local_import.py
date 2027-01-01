"""File local audio files into the playlist folders, by the same model as the nightly sort.

Drop files (any folder depth) into the import dir and run this. A file whose best
playlist clears that playlist's threshold moves into the playlist's folder in the
library, next to the downloaded tracks; the player picks it up on its next scan.
Anything the model is not sure about moves to the review dir for a manual pass.

  own folders    by default a file goes to the playlist's download folder. With a
                 library dir (LOCAL_IMPORT_LIBRARY_DIR, --library-dir) and a folder map
                 (LOCAL_IMPORT_FOLDER_MAP, --folder-map: a JSON file of playlist title ->
                 folder below the library dir) local files go to folders of their own,
                 e.g. a genre layout next to the downloads. With a map, a playlist that
                 has no entry sends its files to review.
  small batches  --limit N handles at most N new files per run (the rest wait).
  folder model   when a local-folder model exists (vibe_local_train.py: trained on
                 labelled local folders), it is used instead of the playlist model and
                 a sure pick goes straight to the folder of that name (--model picks).
  undo           --undo moves the files of the last --execute run back to where they
                 were in the import dir (--undo-run picks an older run by its stamp).

  same model     route.decide with the bundle and thresholds of the last training
                 run, piece model or one-vector model, whichever won. A piece
                 model scores the whole file (its 9 loudest pieces); a one-vector
                 model scores the middle snippet, the way its training snippets
                 were cut.
  YouTube-free   nothing is looked up or uploaded. A local file has no videoId, so
                 housekeeping counts it as unreadable and never moves it.
  re-runnable    a state file keeps the sha256 of every handled file; repeat runs
                 only touch new or changed files. Files that failed are retried.
  no overwrite   a near-duplicate of a library track (same title, similar artist,
                 duration within 3 s) stays in the import dir; a name clash gets a
                 numbered name.

    python app/scripts/vibe_local_import.py            # dry run
    python app/scripts/vibe_local_import.py --execute  # move the files
    python app/scripts/vibe_local_import.py --undo     # move the last run's files back
"""

import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile

from . import config

IMPORT_DIR = os.getenv("LOCAL_IMPORT_DIR", "/app/import")
REVIEW_DIR = os.getenv("LOCAL_REVIEW_DIR", "/app/local-review")
LIBRARY_DIR = os.getenv("LOCAL_IMPORT_LIBRARY_DIR", "")
FOLDER_MAP = os.getenv("LOCAL_IMPORT_FOLDER_MAP", "")
STATE_FILE = "local_import_state.json"
PIECES_BACKEND = "effnet-loud9"   # pieces.BACKEND, without importing essentia here
AUDIO_EXTS = {".mp3", ".m4a", ".flac", ".opus", ".ogg", ".oga", ".wav", ".mka", ".webm", ".aac"}
DUP_SECONDS = 3.0


def state_path():
    return os.path.join(config.DATA_DIR, STATE_FILE)


def load_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            state = json.load(f)
        return state if isinstance(state.get("files"), dict) else {"files": {}}
    except (OSError, ValueError, AttributeError):
        return {"files": {}}


def save_state(state):
    os.makedirs(os.path.dirname(state_path()), exist_ok=True)
    tmp = state_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    os.replace(tmp, state_path())


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def audio_files(base, skip=()):
    """Audio files under base, sorted; hidden folders and the skip dirs left out."""
    skip = {os.path.abspath(s) for s in skip if s}
    found = []
    if not os.path.isdir(base):
        return found
    for root, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and os.path.abspath(os.path.join(root, d)) not in skip)
        for name in sorted(files):
            if os.path.splitext(name)[1].lower() in AUDIO_EXTS:
                found.append(os.path.join(root, name))
    return found


def tags(path):
    """(artist, title, duration or None), the player's own tag reader with its filename fallback."""
    from musiclib import read_tags
    t = read_tags(path)
    return t.get("artist") or "", t.get("title") or "", (t.get("duration") or None)


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def is_duplicate(track, existing):
    """True when existing holds the same title, a similar (or unknown) artist and, when both
    durations are known, a length within DUP_SECONDS."""
    artist, title, dur = _norm(track[0]), _norm(track[1]), track[2]
    for other_artist, other_title, other_dur in existing:
        if dur and other_dur and abs(dur - other_dur) > DUP_SECONDS:
            continue
        if difflib.SequenceMatcher(None, title, _norm(other_title)).ratio() < 0.85:
            continue
        oa = _norm(other_artist)
        if not artist or not oa or difflib.SequenceMatcher(None, artist, oa).ratio() >= 0.6:
            return True
    return False


def _safe_name(s):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", s).strip(" .") or "track"


def _unique(path):
    base, ext = os.path.splitext(path)
    n = 1
    while os.path.exists(path):
        path = f"{base} ({n}){ext}"
        n += 1
    return path


def load_folder_map(path):
    """{playlist title: folder below the library dir} from a JSON object, or None without a path.

    A folder must stay inside the library dir: absolute paths and '..' are refused."""
    if not path:
        return None
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise SystemExit(f"Folder map {path}: expected a JSON object of playlist -> folder")
    out = {}
    for playlist, folder in data.items():
        if playlist.startswith("_"):          # room for comments: "_note": "..."
            continue
        raw = str(folder).strip()
        folder = raw.rstrip("/")
        if not folder or os.path.isabs(raw) or ".." in folder.split("/"):
            raise SystemExit(f"Folder map {path}: {playlist!r} -> {folder!r} must be a folder below the library dir")
        out[playlist] = folder
    return out


def mid_window(path, out_path, seconds=None):
    """The middle `seconds` of a file as mono WAV (ffmpeg), like the training snippets."""
    seconds = seconds or config.SNIPPET_SECONDS
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60)
    try:
        total = float(probe.stdout.strip() or 0)
    except ValueError:
        total = 0.0
    start = max(0.0, (total - seconds) / 2.0)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", str(seconds), "-i", path,
                    "-vn", "-c:a", "pcm_s16le", "-ar", str(config.ANALYSIS_RATE), "-ac", "1", out_path],
                   capture_output=True, timeout=300)
    return os.path.exists(out_path) and os.path.getsize(out_path) > 0


def embedder(backend):
    """path -> vector (one-vector model) or (pieces, dim) array (piece model), or None."""
    if backend == PIECES_BACKEND:
        from . import pieces
        return pieces.embed_file

    from . import embed
    if backend not in embed.BACKENDS:
        raise SystemExit(f"Unknown model backend {backend!r}")
    embed_fn = embed.BACKENDS[backend]

    def one_vector(path):
        with tempfile.TemporaryDirectory() as tmp:
            window = os.path.join(tmp, "window.wav")
            return embed_fn(window) if mid_window(path, window) else None
    return one_vector


def run(bundle, thresholds, execute=False, import_dir=None, review_dir=None, library_dir=None,
        embed_fn=None, shortlist=3, log=print, folder_map=None, limit=None):
    """Score every new file in import_dir and file it. Returns the counts.

    folder_map: {playlist: folder below library_dir}; a placed file whose playlist is not in
    it goes to review. Without a map the playlist's download folder is used.
    limit: handle at most this many new files; the rest stay for the next run."""
    from download import BASE_DIR, folder_name
    from . import review, route

    import_dir = import_dir or IMPORT_DIR
    review_dir = review_dir or REVIEW_DIR
    library_dir = library_dir or LIBRARY_DIR or BASE_DIR
    embed_fn = embed_fn or embedder(bundle.get("backend", "mfcc"))
    if not os.path.isdir(import_dir):
        raise SystemExit(f"Import dir not found: {import_dir}")

    state = load_state()
    done = state["files"]
    counts = {"filed": 0, "review": 0, "duplicate": 0, "failed": 0, "unchanged": 0}

    todo = []
    for path in audio_files(import_dir):
        try:
            digest, size = sha256_of(path), os.path.getsize(path)
        except OSError as e:
            log(f"  x unreadable, skipped: {path} ({e})")
            counts["failed"] += 1
            continue
        prev = done.get(digest)
        if prev and prev.get("status") in ("filed", "review", "duplicate") and prev.get("size") == size:
            counts["unchanged"] += 1
            continue
        todo.append((path, digest, size))
    if not todo:
        log(f"Nothing new in {import_dir}.")
        return counts
    if limit is not None and len(todo) > limit:
        log(f"{len(todo)} new file(s); this run handles {limit}, the rest wait for the next run.")
        counts["waiting"] = len(todo) - limit
        todo = todo[:limit]

    existing = [tags(p) for p in audio_files(library_dir, skip=(import_dir, review_dir))]
    log(f"{len(todo)} new or changed file(s); library has {len(existing)} tracks; "
        f"model {bundle.get('backend', '?')} trained {bundle.get('trained_at', '?')}")
    never = review.cached_titles()   # a playlist "to sort out" is never a place to file into
    decisions = []
    stamp = datetime.datetime.utcnow().isoformat()

    for path, digest, size in todo:
        artist, title, dur = tags(path)
        label = f"{artist or '?'} - {title}"
        record = {"path": os.path.relpath(path, import_dir), "label": label, "size": size, "at": stamp}

        if is_duplicate((artist, title, dur), existing):
            log(f"  = {label}: already in the library, left in the import dir")
            done[digest] = {**record, "status": "duplicate"}
            counts["duplicate"] += 1
            continue

        try:
            vector = embed_fn(path)
        except Exception as e:   # one bad file must not stop the batch
            log(f"  x {label}: embedding failed ({e})")
            vector = None
        if vector is None:
            done[digest] = {**record, "status": "failed"}
            counts["failed"] += 1
            continue

        vid = "local-" + digest[:16]
        track = {"videoId": vid, "artist": artist, "title": title}
        placed, queued = route.decide({vid: vector}, [track], bundle, thresholds, shortlist, never=never)
        ext = os.path.splitext(path)[1].lower()
        folder = None
        if placed:
            p = placed[0]
            folder = folder_name(p["playlist"]) if folder_map is None else folder_map.get(p["playlist"])
            if folder is None:
                log(f"  ? {label} -> review (sure of {p['playlist']} {p['confidence']:.0%}, "
                    f"but the folder map has no folder for it)")
        if folder is not None:
            dest = os.path.join(library_dir, folder,
                                _safe_name(f"{artist} - {title}" if artist else title) + ext)
            status, options = "filed", p["options"]
            log(f"  + {label} -> {folder} ({p['playlist']} {p['confidence']:.0%} >= {p['threshold']:.0%})")
        elif placed:
            dest = os.path.join(review_dir, os.path.basename(path))
            status, options = "review", p["options"]
        else:
            dest = os.path.join(review_dir, os.path.basename(path))
            status, options = "review", (queued[0]["options"] if queued else [])
            best = options[0] if options else None
            log(f"  ? {label} -> review" + (f" (best {best['playlist']} {best['confidence']:.0%})" if best else ""))

        if execute:
            dest = _unique(dest)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                os.replace(path, dest)
            except OSError:
                shutil.move(path, dest)   # another filesystem
        done[digest] = {**record, "status": status, "target": dest, "options": options}
        decisions.append({**track, "status": status, "target": dest, "options": options})
        counts[status] += 1
        if status == "filed":
            existing.append((artist, title, dur))   # a second copy in this batch is a duplicate

    if execute:
        save_state(state)
        if decisions:
            os.makedirs(config.REPORT_DIR, exist_ok=True)
            route.log_decisions(decisions, "local-import")
    return counts


def undo(import_dir=None, run_at=None, execute=False, log=print):
    """Move the files of one --execute run (the last one, or the one stamped run_at) back to
    their place in the import dir and forget them, so the next run sees them as new.
    A file that is gone or changed since is left alone and reported. Returns the counts."""
    import_dir = import_dir or IMPORT_DIR
    state = load_state()
    done = state["files"]
    moved = [(d, r) for d, r in done.items() if r.get("status") in ("filed", "review") and r.get("target")]
    if not moved:
        log("No filed or reviewed files in the state: nothing to undo.")
        return {"back": 0, "missing": 0}
    run_at = run_at or max(r["at"] for _, r in moved)
    counts = {"back": 0, "missing": 0}
    for digest, record in moved:
        if record["at"] != run_at:
            continue
        src, dest = record["target"], os.path.join(import_dir, record["path"])
        if not os.path.isfile(src) or os.path.getsize(src) != record.get("size"):
            log(f"  ! {record['label']}: not at {src} any more (or changed), left alone")
            counts["missing"] += 1
            continue
        log(f"  < {record['label']}: {src} -> {dest}")
        if execute:
            dest = _unique(dest)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                os.replace(src, dest)
            except OSError:
                shutil.move(src, dest)
            del done[digest]
        counts["back"] += 1
    if execute:
        save_state(state)
    log(f"Run {run_at}: {counts['back']} back to {import_dir}, {counts['missing']} left alone.")
    return counts


def pick_model(choice, folder_map_path):
    """(bundle, thresholds, folder map) for the import. The local-folder model files into the
    folder named by its class, so its map is the identity (the folder map is not used)."""
    from . import local_train, route
    local = local_train.load_local_bundle() if choice in ("auto", "local") else None
    if choice == "local" and local is None:
        raise SystemExit("No local-folder model yet. Run: python app/scripts/vibe_local_train.py")
    if local is not None:
        bundle, thresholds = local
        print(f"Using the local-folder model ({len(bundle['classes'])} folders, trained {bundle.get('trained_at', '?')})")
        return bundle, thresholds, {str(c): str(c) for c in bundle["classes"]}
    bundle, thresholds = route.load_bundle()
    return bundle, thresholds, load_folder_map(folder_map_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--execute", action="store_true", help="move the files; otherwise only report")
    parser.add_argument("--import-dir", default=None)
    parser.add_argument("--review-dir", default=None)
    parser.add_argument("--library-dir", default=None, help="where filed files go (default: the downloads)")
    parser.add_argument("--folder-map", default=None, help="JSON file: playlist title -> folder below the library dir")
    parser.add_argument("--limit", type=int, default=None, help="handle at most N new files this run")
    parser.add_argument("--model", choices=("auto", "local", "playlists"), default="auto",
                        help="auto: the local-folder model when it exists, else the playlist model")
    parser.add_argument("--undo", action="store_true", help="move the last --execute run's files back (with --execute)")
    parser.add_argument("--undo-run", default=None, help="with --undo: the run's stamp, from the state file")
    args = parser.parse_args()
    if args.undo:
        undo(import_dir=args.import_dir, run_at=args.undo_run, execute=args.execute)
        if not args.execute:
            print("DRY RUN: nothing moved. Run again with --execute.")
        return
    bundle, thresholds, folder_map = pick_model(args.model, args.folder_map or FOLDER_MAP)
    counts = run(bundle, thresholds, execute=args.execute, import_dir=args.import_dir, review_dir=args.review_dir,
                 library_dir=args.library_dir, folder_map=folder_map, limit=args.limit)
    print(f"\n{counts['filed']} filed, {counts['review']} to review, {counts['duplicate']} duplicate, "
          f"{counts['failed']} failed, {counts['unchanged']} already handled"
          + (f", {counts['waiting']} waiting for the next run" if counts.get("waiting") else ""))
    if not args.execute:
        print("DRY RUN: nothing moved. Run again with --execute.")
