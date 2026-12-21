"""Add stream_damaged (dj/streamcheck.py: holes in the MP3 stream) to stored
analyses that lack it.

    python -m dj.tools.stream_fill --store /app/data/dj/dj.db [--workers 2] [--track-id 12] [--ids-file f] [--limit 0]

New and regridded analyses get the flag on their own (dj/analysis.py
Analyzer); this fills the rows made before that. Reads each file once (no
decoding: the frame headers only), keeps the analysis version as it is (one
field is added) and writes each track as it is done, so it is safe to stop and
start again: done tracks are skipped. Pauses between minute :50 and :00 of
every hour (--no-cooldown runs through). Prints every damaged track and a
progress line about every --every tracks.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor

from dj import streamcheck
from dj.tools.bands_fill import cooldown


def todo(con, wanted=None):
    rows = con.execute("SELECT track_id, root, relpath FROM analysis "
                       "WHERE json_extract(data, '$.stream_damaged') IS NULL ORDER BY track_id").fetchall()
    return [r for r in rows if not wanted or r[0] in wanted]


def measure(job):
    """(track_id, stream_damaged, error) for one file."""
    track_id, path = job
    try:
        return track_id, streamcheck.check(path), None
    except Exception as e:      # one bad file must not stop the batch
        return track_id, None, f"{type(e).__name__}: {e}"


def save(con, track_id, damaged):
    data = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (track_id,)).fetchone()[0])
    with con:
        con.execute("UPDATE analysis SET data=? WHERE track_id=?",
                    (json.dumps({**data, "stream_damaged": damaged}), track_id))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--track-id", type=int, action="append", default=[])
    ap.add_argument("--ids-file", help="only these track ids, whitespace separated")
    ap.add_argument("--workers", type=int, default=2, help="files read at once")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--every", type=int, default=100, help="a progress line about every this many tracks")
    ap.add_argument("--no-cooldown", dest="cooldown", action="store_false")
    args = ap.parse_args(argv)
    con = sqlite3.connect(args.store, timeout=30)
    wanted = set(args.track_id)
    if args.ids_file:
        wanted |= {int(x) for x in open(args.ids_file).read().split() if x.isdigit()}
    rows = todo(con, wanted)
    if args.limit:
        rows = rows[:args.limit]
    workers = max(1, args.workers)
    batch = workers * 8
    total, done, failed, damaged, shown, started = len(rows), 0, 0, 0, 0, time.time()
    print(f"stream: {total} tracks to check, {workers} workers", flush=True)
    with ProcessPoolExecutor(workers) as pool:
        for at in range(0, total, batch):
            cooldown(args.cooldown)
            jobs = [(tid, os.path.realpath(os.path.join(root, rel))) for tid, root, rel in rows[at:at + batch]]
            for track_id, result, error in pool.map(measure, jobs):
                if error:
                    failed += 1
                    print(f"  {track_id:>6}  FAILED {error}", flush=True)
                    continue
                save(con, track_id, result)
                done += 1
                if result["blocks"]:
                    damaged += 1
                    print(f"  {track_id:>6}  damaged: {result['zero_blocks']} zero block(s), {result['junk']} junk, "
                          f"first at {result['first_s']} s, {result['bytes']} bytes", flush=True)
            n = done + failed
            if n - shown >= args.every or n == total:
                shown = n
                rate = n / max(1e-6, time.time() - started)
                print(f"stream: {n}/{total} ({done} done, {damaged} damaged, {failed} failed), "
                      f"{rate * 60:.0f}/min", flush=True)
    print(f"stream: {done} checked, {damaged} damaged, {failed} failed, {len(todo(con))} left in the store", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
