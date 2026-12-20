"""Entrypoint: analyse library tracks for the Resident DJ (see dj/analysis.py).

    python app/scripts/dj_analyze.py                    # up to 50 tracks that need it
    python app/scripts/dj_analyze.py --limit 200        # the nightly batch size
    python app/scripts/dj_analyze.py --track-id 12 --track-id 40 --force
    python app/scripts/dj_analyze.py --status

Reads the player's library.db read-only and writes only data/dj/ (dj.db and,
on first use, the beat model in data/dj/models, ~190 MB).
Never moves, renames or tags a file.
"""

import argparse
import os
import sqlite3
import sys
import time

from dj import analysis
from dj.store import Store, default_path

DATA_DIR = os.getenv("DATA_DIR", "/app/data")
MAX_SECONDS = 20 * 60       # longer files are DJ mixes or podcasts, not tracks to mix


def library_tracks(library_db):
    """Every track row of the player's index, read-only."""
    if not os.path.exists(library_db):
        return []
    conn = sqlite3.connect(f"file:{library_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(
            "SELECT id, root, relpath, title, artist, duration, size, mtime FROM tracks ORDER BY id")]
    finally:
        conn.close()


def track_path(track):
    """Absolute path of a row, or None if it escapes its root."""
    root = os.path.realpath(track["root"])
    full = os.path.realpath(os.path.join(root, track["relpath"]))
    return full if os.path.commonpath([root, full]) == root else None


PRUNE_MAX_SHARE = 0.2      # never drop more than this share of analyses in one run


def safe_to_prune(tracks, store):
    """Pruning drops analyses of tracks that left the library. An empty or
    half-read index (missing library.db, a rescan in progress) would otherwise
    wipe hours of work in one night, so prune only when it looks like normal churn."""
    if not tracks:
        return False
    analysed = store.stats()["analyzed"]
    if not analysed:
        return True
    present = {t["id"] for t in tracks}
    gone = sum(1 for s in store.summaries() if s["track_id"] not in present)
    return gone <= PRUNE_MAX_SHARE * analysed


def run(tracks, store, analyze, limit=50, track_ids=None,
        force=False, max_seconds=MAX_SECONDS, out=print):
    """Analyse what needs it. Returns {done, failed, skipped_long, left}."""
    wanted = set(track_ids or ())
    needs = store.checker()
    todo = []
    for track in tracks:
        if wanted and track["id"] not in wanted:
            continue
        if not wanted and track.get("duration") and track["duration"] > max_seconds:
            continue
        if force or needs(track):
            todo.append(track)
    skipped_long = sum(1 for t in tracks if not wanted and (t.get("duration") or 0) > max_seconds)
    batch = todo[:limit] if limit else todo
    done = failed = 0
    for track in batch:
        name = f"{track.get('artist') or '?'} - {track.get('title') or track['relpath']}"
        path = track_path(track)
        started = time.time()
        try:
            if not path or not os.path.isfile(path):
                raise FileNotFoundError("file missing")
            # an older analysis of the same file whose beats only need re-locking: no beat tracker
            previous = None if force or not hasattr(analyze, "regrid") else \
                store.reusable(track, analysis.REGRID_FROM)
            result = analyze.regrid(path, previous) if previous else analyze(path)
            store.save(track, result)
            done += 1
            out(f"  {track['id']:>6}  {result['bpm']:6.1f} bpm  {result.get('camelot') or '--':>3}  "
                f"downbeat {result['downbeat_confidence']:.2f}  {time.time() - started:4.1f}s  {name}")
        except Exception as e:      # one bad file must not stop the batch
            store.fail(track, e)
            failed += 1
            out(f"  {track['id']:>6}  FAILED {type(e).__name__}: {e}  {name}")
    if not wanted and safe_to_prune(tracks, store):
        store.prune(t["id"] for t in tracks)
    return {"done": done, "failed": failed, "skipped_long": skipped_long, "left": len(todo) - len(batch)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=50, help="tracks per run (0 = all)")
    parser.add_argument("--track-id", type=int, action="append", help="only these track ids")
    parser.add_argument("--force", action="store_true", help="analyse again even if current")
    parser.add_argument("--status", action="store_true", help="print counts and exit")
    parser.add_argument("--data-dir", default=DATA_DIR)
    args = parser.parse_args(argv)

    store = Store(default_path(args.data_dir))
    tracks = library_tracks(os.path.join(args.data_dir, "library.db"))
    if args.status:
        stats = store.stats()
        print(f"library {len(tracks)} tracks, analysed {stats['analyzed']} "
              f"(current {stats['current']}), failed {stats['failed']}, analysis v{stats['version']}")
        return 0
    print(f"DJ analysis: {len(tracks)} tracks in the library")
    try:
        analyze = analysis.Analyzer(args.data_dir)     # downloads the beat model on first use
    except Exception as e:
        print(f"cannot start the beat tracker, nothing analysed: {type(e).__name__}: {e}")
        return 1
    result = run(tracks, store, analyze, limit=args.limit, track_ids=args.track_id, force=args.force)
    print(f"done {result['done']}, failed {result['failed']}, left {result['left']}, "
          f"skipped (longer than {MAX_SECONDS // 60} min) {result['skipped_long']}")
    return 0 if result["done"] or not result["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())
