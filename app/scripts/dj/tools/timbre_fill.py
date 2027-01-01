"""Measure the groove timbre (dj/timbre.py) of analysed tracks into a sidecar file.

    python -m dj.tools.timbre_fill --library /app/data/library.db --store /app/data/dj/dj.db \
        --out /app/data/dj/timbre.json [--styles techno,hard_techno] [--limit 200] [--track-id 12]

One process, one file at a time (ffmpeg at 22.05 kHz mono, a feature set per 30 s; a few seconds a
track). Done tracks are skipped (same timbre.VERSION, same file size), files that failed rest
for a month (tools/failures.py; ten in a row stop the run), the file is rewritten
every --every tracks (atomic), so it is safe to stop and start again: a nightly run with
--limit measures the library in small portions. Pauses between minute :50 and :00 of every
hour (--no-cooldown runs through). Reads the stores read-only; writes only --out.
"""
import argparse
import json
import os
import sqlite3
import sys
import time

from dj import planner, timbre
from dj.tools import failures
from dj.tools.bands_fill import cooldown


def read(path):
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if doc.get("version") == timbre.VERSION:
            return doc
    return {"version": timbre.VERSION, "names": list(timbre.NAMES), "tracks": {}}


def write(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--library", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--music", default=None, help="the folder the tracks' relpaths are under (default: the row's root)")
    ap.add_argument("--styles", default="", help="comma list of planner.track_style values (default: all)")
    ap.add_argument("--track-id", type=int, action="append")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--every", type=int, default=25)
    ap.add_argument("--no-cooldown", action="store_true")
    args = ap.parse_args(argv)
    styles = {s.strip() for s in args.styles.split(",") if s.strip()}
    pool = planner.load_pool(args.library, args.store)
    wanted = [t for t in pool if (not styles or planner.track_style(t) in styles)
              and (not args.track_id or t["track_id"] in args.track_id)]
    doc = read(args.out)
    bad = doc.setdefault("failed", {})
    con = sqlite3.connect(f"file:{args.store}?mode=ro", uri=True)
    run = failures.Run(bad)
    done = failed = absent = 0
    started = time.time()
    for t in sorted(wanted, key=lambda t: t["track_id"]):
        key = str(t["track_id"])
        row = con.execute("SELECT root, relpath, size FROM analysis WHERE track_id=?", (t["track_id"],)).fetchone()
        if not row:
            continue
        root, relpath, size = row
        if key in doc["tracks"] and doc["tracks"][key].get("size") == size:
            continue
        if failures.resting(bad, key, size):
            continue
        path = os.path.join(args.music or root, relpath)
        if not os.path.isfile(path):
            absent += 1
            continue
        if args.limit and done + failed >= args.limit:
            break
        cooldown(not args.no_cooldown)
        error = None
        try:
            f = timbre.measure(path, t.get("bpm"))
        except Exception as e:          # one bad file must not stop the batch
            f, error = None, e
            print(f"timbre: {t['track_id']} failed: {type(e).__name__}: {str(e)[:200]}", flush=True)
        if f is None:
            failed += 1
            if run.failed(key, size, error):
                break
        else:
            f["size"] = size
            doc["tracks"][key] = f
            run.worked(key)
            done += 1
        if (done + failed) % args.every == 0:
            write(args.out, doc)
            print(f"timbre: {done} done, {failed} failed, {time.time() - started:.0f} s", flush=True)
    run.settle()
    write(args.out, doc)
    print(f"timbre: finished, {done} measured, {failed} failed, {absent} not there, {len(doc['tracks'])} in {args.out}, "
          f"{time.time() - started:.0f} s", flush=True)
    if run.why:
        print(f"timbre: stopped, {run.why}: not the files' fault, so none of them is set aside", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
