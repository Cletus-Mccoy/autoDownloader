"""Entrypoint: what clean DJ sets (DJ_SET_STYLE=clean) read next to dj.db, measured for new tracks only.

timbre.json (dj/tools/timbre_fill.py, about 2.5 s a track): how each record sounds, so the order avoids a jump.
endings.json (dj/tools/endings_fill.py, about 1 s, songs that play out only): where a song really starts and ends.
The nightly run starts it after the DJ analysis. Stop and start it as you like: measured tracks are skipped.
"""
import argparse
import os
import sys

from dj.tools import endings_fill, timbre_fill


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=0, help="tracks per file and run (0 = all)")
    ap.add_argument("--data-dir", default=os.getenv("DATA_DIR", "/app/data"))
    args = ap.parse_args(argv)
    dj = os.path.join(args.data_dir, "dj")
    store = os.path.join(dj, "dj.db")
    if not os.path.isfile(store):
        print("no DJ analysis yet: run dj_analyze.py first")
        return 1
    both = ["--library", os.path.join(args.data_dir, "library.db"), "--store", store, "--limit", str(args.limit), "--no-cooldown"]
    timbre = os.getenv("DJ_TIMBRE_FILE", "").strip() or os.path.join(dj, "timbre.json")
    endings = os.getenv("DJ_ENDINGS_FILE", "").strip() or os.path.join(dj, "endings.json")
    codes = [timbre_fill.main(both + ["--out", timbre]), endings_fill.main(both + ["--out", endings])]      # one that stops does not keep the other from its work
    return max(codes)


if __name__ == "__main__":
    sys.exit(main())
