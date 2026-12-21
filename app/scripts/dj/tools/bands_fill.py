"""Add the per-beat band loudness (dj/bands.py) to stored analyses that lack it.

    python -m dj.tools.bands_fill --store /app/data/dj/dj.db [--track-id 12 --track-id 13] [--limit 0]

Reads each file once (ffmpeg at 11025 Hz, mono), keeps the analysis
version as it is (only two fields are added), writes per track. Safe to stop
and start again: done tracks are skipped.
"""
import argparse
import json
import os
import sqlite3
import time

from dj import bands


def todo(con, wanted=None):
    rows = con.execute("SELECT track_id, root, relpath FROM analysis "
                       "WHERE json_extract(data, '$.beat_k_db') IS NULL ORDER BY track_id").fetchall()
    return [r for r in rows if not wanted or r[0] in wanted]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--track-id", type=int, action="append", default=[])
    ap.add_argument("--ids-file", help="track ids to do, one per line, in this order")
    ap.add_argument("--worker", default="0/1", help="i/n: this worker takes every n-th track from the i-th")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args(argv)
    con = sqlite3.connect(args.store, timeout=30)
    wanted = list(args.track_id)
    if args.ids_file:
        wanted += [int(x) for x in open(args.ids_file).read().split() if x.strip().isdigit()]
    rows = todo(con, set(wanted))
    if wanted:
        order = {tid: i for i, tid in reversed(list(enumerate(wanted)))}
        rows.sort(key=lambda r: order.get(r[0], len(order)))
    i, n = (int(x) for x in args.worker.split("/"))
    rows = rows[i::n]
    if args.limit:
        rows = rows[:args.limit]
    done = failed = 0
    for track_id, root, relpath in rows:
        started = time.time()
        try:
            path = os.path.realpath(os.path.join(root, relpath))
            audio = bands.load(path)
            data = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (track_id,)).fetchone()[0])
            data = bands.add_bands(data, audio, bands.BAND_SR)
            with con:
                con.execute("UPDATE analysis SET data=? WHERE track_id=?", (json.dumps(data), track_id))
            done += 1
            print(f"  {track_id:>6}  {len(data['beat_k_db'])} beats  {time.time() - started:4.1f}s", flush=True)
        except Exception as e:      # one bad file must not stop the batch
            failed += 1
            print(f"  {track_id:>6}  FAILED {type(e).__name__}: {e}", flush=True)
    print(f"bands: {done} done, {failed} failed, {len(todo(con)) } left", flush=True)


if __name__ == "__main__":
    main()
