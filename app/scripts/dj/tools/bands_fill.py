"""Add the per-beat band loudness (dj/bands.py) to stored analyses that lack it.

    python -m dj.tools.bands_fill --store /app/data/dj/dj.db [--workers 2] [--track-id 12] [--limit 0]

New and regridded analyses get the bands on their own (dj/analysis.py); this
fills the rows made before that. Reads each file once (ffmpeg at 11025 Hz,
mono) in `--workers` processes, keeps the analysis version as it is (only two
fields are added) and writes each track as it is done, so it is safe to stop
and start again: done tracks are skipped. Pauses between minute :50 and :00
of every hour (the host's cooldown; --no-cooldown runs through) and prints a
progress line about every --every tracks.
"""
import argparse
import json
import os
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor

from dj import bands

COOL_FROM = 50          # minute of the hour from which the fill pauses until the hour is over


def todo(con, wanted=None):
    rows = con.execute("SELECT track_id, root, relpath FROM analysis "
                       "WHERE json_extract(data, '$.beat_k_db') IS NULL ORDER BY track_id").fetchall()
    return [r for r in rows if not wanted or r[0] in wanted]


def measure(job):
    """(track_id, beat_k_db, beat_low_db, error) for one file and its stored beats."""
    track_id, path, beats = job
    try:
        audio = bands.load(path)
        k, low = bands.beat_bands(audio, bands.BAND_SR, beats)
        return track_id, k, low, None
    except Exception as e:      # one bad file must not stop the batch
        return track_id, None, None, f"{type(e).__name__}: {e}"


def cooldown(enabled, sleep=time.sleep, now=time.localtime):
    """Waits out minutes COOL_FROM..59 when enabled; True when it waited."""
    if not enabled:
        return False
    t = now()
    if t.tm_min < COOL_FROM:
        return False
    wait = (60 - t.tm_min) * 60 - t.tm_sec + 5
    print(f"bands: cooldown, pausing {wait // 60 + 1} min", flush=True)
    sleep(wait)
    return True


def save(con, track_id, k, low):
    """Writes the bands into the row; False when its beats changed meanwhile."""
    data = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (track_id,)).fetchone()[0])
    if len(data.get("beats") or []) != len(k):
        return False
    with con:
        con.execute("UPDATE analysis SET data=? WHERE track_id=?",
                    (json.dumps({**data, "beat_k_db": k, "beat_low_db": low}), track_id))
    return True


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--track-id", type=int, action="append", default=[])
    ap.add_argument("--ids-file", help="track ids to do, one per line, in this order")
    ap.add_argument("--workers", type=int, default=2, help="files measured at once (one CPU each)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--every", type=int, default=25, help="a progress line about every this many tracks")
    ap.add_argument("--no-cooldown", dest="cooldown", action="store_false")
    args = ap.parse_args(argv)
    con = sqlite3.connect(args.store, timeout=30)
    wanted = list(args.track_id)
    if args.ids_file:
        wanted += [int(x) for x in open(args.ids_file).read().split() if x.strip().isdigit()]
    rows = todo(con, set(wanted))
    if wanted:
        order = {tid: i for i, tid in reversed(list(enumerate(wanted)))}
        rows.sort(key=lambda r: order.get(r[0], len(order)))
    if args.limit:
        rows = rows[:args.limit]
    workers = max(1, args.workers)
    batch = workers * 4
    total, done, failed, started, shown = len(rows), 0, 0, time.time(), 0
    print(f"bands: {total} tracks to do, {workers} workers", flush=True)
    with ProcessPoolExecutor(workers) as pool:
        for at in range(0, total, batch):
            cooldown(args.cooldown)
            jobs = []
            for track_id, root, relpath in rows[at:at + batch]:
                data = json.loads(con.execute("SELECT data FROM analysis WHERE track_id=?", (track_id,)).fetchone()[0])
                jobs.append((track_id, os.path.realpath(os.path.join(root, relpath)), data.get("beats") or []))
            for track_id, k, low, error in pool.map(measure, jobs):
                if error is None and not k:
                    error = "no beats or too short"
                if error is None and not save(con, track_id, k, low):
                    error = "beats changed while measuring"
                if error:
                    failed += 1
                    print(f"  {track_id:>6}  FAILED {error}", flush=True)
                else:
                    done += 1
            n = done + failed
            if n - shown >= args.every or n == total:
                shown = n
                rate = n / max(1e-6, time.time() - started)
                print(f"bands: {n}/{total} ({done} done, {failed} failed), {rate * 60:.0f}/min, "
                      f"about {(total - n) / max(rate, 1e-6) / 60:.0f} min left", flush=True)
    print(f"bands: {done} done, {failed} failed, {len(todo(con))} left in the store", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
