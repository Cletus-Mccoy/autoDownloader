"""File local audio files into the playlist folders, by the same model as the nightly sort.

Drop files (any folder depth) into the import dir and run this. A file whose best
playlist clears that playlist's threshold moves into the playlist's folder in the
library, next to the downloaded tracks; the player picks it up on its next scan.
Anything the model is not sure about moves to the review dir for a manual pass.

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
        embed_fn=None, shortlist=3, log=print):
    """Score every new file in import_dir and file it. Returns the counts."""
    from download import BASE_DIR, folder_name
    from . import route

    import_dir = import_dir or IMPORT_DIR
    review_dir = review_dir or REVIEW_DIR
    library_dir = library_dir or BASE_DIR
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

    existing = [tags(p) for p in audio_files(library_dir, skip=(import_dir, review_dir))]
    log(f"{len(todo)} new or changed file(s); library has {len(existing)} tracks; "
        f"model {bundle.get('backend', '?')} trained {bundle.get('trained_at', '?')}")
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
        placed, queued = route.decide({vid: vector}, [track], bundle, thresholds, shortlist)
        ext = os.path.splitext(path)[1].lower()
        if placed:
            p = placed[0]
            dest = os.path.join(library_dir, folder_name(p["playlist"]),
                                _safe_name(f"{artist} - {title}" if artist else title) + ext)
            status, options = "filed", p["options"]
            log(f"  + {label} -> {p['playlist']} ({p['confidence']:.0%} >= {p['threshold']:.0%})")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--execute", action="store_true", help="move the files; otherwise only report")
    parser.add_argument("--import-dir", default=None)
    parser.add_argument("--review-dir", default=None)
    args = parser.parse_args()
    from . import route
    bundle, thresholds = route.load_bundle()
    counts = run(bundle, thresholds, execute=args.execute, import_dir=args.import_dir, review_dir=args.review_dir)
    print(f"\n{counts['filed']} filed, {counts['review']} to review, {counts['duplicate']} duplicate, "
          f"{counts['failed']} failed, {counts['unchanged']} already handled")
    if not args.execute:
        print("DRY RUN: nothing moved. Run again with --execute.")
