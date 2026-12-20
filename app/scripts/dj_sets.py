"""Entrypoint: learn from real DJ mixes (see dj/sets.py).

    python app/scripts/dj_sets.py index                 # fingerprint up to 200 library tracks that need it
    python app/scripts/dj_sets.py index --limit 0       # all of them (once: ~1 s per track)
    python app/scripts/dj_sets.py scan /path/mix.m4a    # find your tracks in a mix, report + learn
    python app/scripts/dj_sets.py scan mix.m4a --name "Some DJ at some club" --no-learn
    python app/scripts/dj_sets.py status

Mix files must already be on disk: this command never downloads anything.
It reads the player's library.db read-only and writes only data/dj/:
sets/fingerprints.* (the index), sets/reports/<mix>.json (one report per mix)
and, unless --no-learn, the learner's dj_external table in dj.db. Keep the
reports, delete the mix audio when you are done: nothing here needs it again.
"""

import argparse
import json
import os
import sqlite3
import sys

from dj import sets
from dj.store import Store, default_path
from dj_analyze import MAX_SECONDS, PRUNE_MAX_SHARE, library_tracks, track_path

DATA_DIR = os.getenv("DATA_DIR", "/app/data")


def sets_dir(data_dir):
    return os.path.join(data_dir, "dj", "sets")


def safe_to_prune(tracks, index):
    """Same guard as the DJ analysis (dj_analyze.safe_to_prune): an empty or
    half-read library (library.db missing, a rescan running) must not wipe the
    fingerprint index, so prune only what looks like normal churn."""
    if not tracks:
        return False
    if not len(index.tracks):
        return True
    present = {int(t["id"]) for t in tracks}
    gone = sum(1 for track_id in index.tracks if track_id not in present)
    return gone <= PRUNE_MAX_SHARE * len(index.tracks)


def index_library(tracks, index, load, limit=200, save=None, out=print, max_seconds=MAX_SECONDS):
    """Fingerprint library tracks that are new or changed. Returns {done, failed, left}."""
    todo = [t for t in tracks
            if not (t.get("duration") and t["duration"] > max_seconds) and index.needs(t)]
    batch = todo[:limit] if limit else todo
    done = failed = 0
    for i, track in enumerate(batch, 1):
        path = track_path(track)
        try:
            if not path or not os.path.isfile(path):
                raise FileNotFoundError("file missing")
            n = index.add(track["id"], load(path), {"size": track.get("size"), "mtime": track.get("mtime")})
            done += 1
            out(f"  {track['id']:>6}  {n:>6} hashes  {track.get('artist') or '?'} - {track.get('title') or track['relpath']}")
        except Exception as e:        # one bad file must not stop the batch
            failed += 1
            out(f"  {track['id']:>6}  FAILED {type(e).__name__}: {e}")
        if save and i % 100 == 0:
            save()
    if safe_to_prune(tracks, index):
        index.prune(t["id"] for t in tracks)
    else:
        out(f"  not pruning: the library lists {len(tracks)} tracks, too few against "
            f"{len(index.tracks)} fingerprinted (empty or half-read library?)")
    if save:
        save()
    return {"done": done, "failed": failed, "left": len(todo) - len(batch)}


def library_genres(library_db):
    """{track_id: folder playlist}, the same 'genre' the planner uses."""
    if not os.path.exists(library_db):
        return {}
    conn = sqlite3.connect(f"file:{library_db}?mode=ro", uri=True)
    try:
        rows = conn.execute(
            "SELECT t.id, t.relpath, (SELECT p.name FROM playlist_tracks pt JOIN playlists p ON p.id = pt.playlist_id "
            " WHERE pt.track_id = t.id AND p.kind = 'folder' LIMIT 1) FROM tracks t").fetchall()
    except sqlite3.OperationalError:
        return {}
    finally:
        conn.close()
    return {r[0]: r[2] or (r[1].split("/")[0] if "/" in r[1] else "") for r in rows}


def scan(mix_path, index, load, tracks, store=None, learner=None, genres=None, name=None,
         reports_dir=None, out=print):
    """Report on one mix file; hand the evidence to the learner when one is given."""
    paths = {t["id"]: track_path(t) for t in tracks}

    def track_signal(track_id):
        path = paths.get(track_id)
        return load(path) if path and os.path.isfile(path) else None

    name = name or os.path.splitext(os.path.basename(mix_path))[0]
    signal = load(mix_path)
    report = sets.analyse_mix(index, signal, track_signal, analyses=_LazyAnalyses(store, set(index.tracks)),
                              name=name)
    report["file"] = os.path.basename(mix_path)
    if reports_dir:
        os.makedirs(reports_dir, exist_ok=True)
        path = os.path.join(reports_dir, f"{sets.slug(name)}.json")
        with open(path + ".part", "w") as f:
            json.dump(report, f, indent=1)
        os.replace(path + ".part", path)
        report["report_path"] = path
    names = {t["id"]: f"{t.get('artist') or '?'} - {t.get('title') or t['relpath']}" for t in tracks}
    out(f"{name}: {len(report['tracks'])} of your tracks, {report['coverage']:.0%} of "
        f"{report['duration'] / 60:.0f} min covered, {report['seconds_taken']:.0f}s")
    for seg in report["tracks"]:
        out(f"  {_clock(seg['start'])}-{_clock(seg['end'])}  {seg['speed'] * 100 - 100:+.1f}%  "
            f"conf {seg['confidence']:.2f}  {names.get(seg['track_id'], seg['track_id'])}")
    for tr in report["transitions"]:
        bars = f"{tr['overlap_bars']:.1f} bars" if tr["overlap_seconds"] else f"gap {tr['gap_seconds']:.1f}s"
        out(f"  {tr['from']} -> {tr['to']}: {tr['technique']}, {bars}, "
            f"key {tr.get('camelot_from_played') or '?'} -> {tr.get('camelot_to_played') or '?'}")
    if learner is not None:
        items = sets.evidence_items(report, genres)
        stored = learner.add_external_evidence(f"mix:{sets.slug(name)}", items)
        learner.rebuild()           # a command, not a request: it may rebuild right away
        out(f"  learner: {stored} evidence items stored (replacing any earlier scan of this mix)")
    return report


class _LazyAnalyses(dict):
    """Reads a track's stored analysis only when a transition asks for it."""

    def __init__(self, store, ids):
        super().__init__()
        self.store, self.ids = store, ids

    def get(self, track_id, default=None):
        if self.store is None or track_id not in self.ids:
            return default
        if track_id not in self:
            self[track_id] = self.store.get(track_id)
        return dict.get(self, track_id) or default


def _clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    p_index = sub.add_parser("index", help="fingerprint library tracks")
    p_index.add_argument("--limit", type=int, default=200, help="tracks per run (0 = all)")
    p_index.add_argument("--rebuild", action="store_true", help="start the index from scratch")
    p_scan = sub.add_parser("scan", help="find your tracks in mix files already on disk")
    p_scan.add_argument("mix", nargs="+")
    p_scan.add_argument("--name", help="name for the report (one mix only)")
    p_scan.add_argument("--no-learn", action="store_true", help="write the report, do not feed the learner")
    sub.add_parser("status", help="print counts and exit")
    args = parser.parse_args(argv)

    directory = sets_dir(args.data_dir)
    library_db = os.path.join(args.data_dir, "library.db")
    tracks = library_tracks(library_db)
    if args.command == "index" and args.rebuild:
        index = sets.FingerprintIndex()
    else:
        index = sets.FingerprintIndex.load(directory)
    if args.command == "status":
        stats = index.stats()
        reports = os.path.join(directory, "reports")
        n_reports = len([f for f in os.listdir(reports) if f.endswith(".json")]) if os.path.isdir(reports) else 0
        print(f"library {len(tracks)} tracks, fingerprinted {stats['tracks']} ({stats['entries']} hashes), "
              f"{n_reports} mix reports")
        return 0

    def load(path):
        return sets.load_audio(path, index.params.sample_rate)

    if args.command == "index":
        print(f"DJ sets: fingerprinting, {len(tracks)} tracks in the library, {len(index.tracks)} done before")
        result = index_library(tracks, index, load, limit=args.limit, save=lambda: index.save(directory))
        print(f"done {result['done']}, failed {result['failed']}, left {result['left']}")
        return 0 if result["done"] or not result["failed"] else 1

    if not index.tracks:
        print("the fingerprint index is empty: run 'dj_sets.py index' first")
        return 1
    if args.name and len(args.mix) > 1:
        print("--name works with one mix only")
        return 2
    from dj.learning import Learner

    store = Store(default_path(args.data_dir))
    learner = None if args.no_learn else Learner(default_path(args.data_dir))
    genres = library_genres(library_db)
    failed = 0
    for mix in args.mix:
        try:
            scan(mix, index, load, tracks, store=store, learner=learner, genres=genres, name=args.name,
                 reports_dir=os.path.join(directory, "reports"))
        except Exception as e:
            failed += 1
            print(f"{mix}: FAILED {type(e).__name__}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
