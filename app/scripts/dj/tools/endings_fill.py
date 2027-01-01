"""Measure where each full song really ends (its audio, not its beat grid) into a sidecar file.

    python -m dj.tools.endings_fill --library /app/data/library.db --store /app/data/dj/dj.db \
        --out /app/data/dj/endings.json [--styles rock,metal_punk] [--limit 200] [--track-id 12]

The planner's natural ending sat where the beat grid stops (rulebook.natural_ending): over 161
rock records the sound end was 1.2 s early at the median, over 8 s early for one in ten, and a
fade-out's start up to 13 s off (2026-12-25). A crossfade placed there starts over full music,
an echo tail's send opens far too early. This tool decodes the last 90 s of every full-song
record (rulebook PLAY_RULES "full": rock, metal and punk, country, Latin live, jazz, classical,
songs, world, ambient; ffmpeg at 11.025 kHz mono, RMS per 0.25 s) and writes, per track:

    sound_start the start of the first 0.25 s above SOUND_DB in the song's first 30 s (planner.song_points
                starts the song there: a file that opens with 1-3 s of silence left a hole after the song before)
    sound_end   the end of the last 0.25 s above SOUND_DB (-40 dBFS)
    fade_start  the last time the level was within 3 dB of the song's level before its ending
                (the median over the first half of the window)
    down6       the last time it was within 6 dB of it: where a fade-out is clearly fading and the
                next song may come in (rulebook.natural_ending returns this as the fade start)
    kind        "fade" when the fall from fade_start to sound_end takes FADE_SECONDS (6 s) or more,
                else "hard" (a last hit with its ring-out leaves through a tail and the engine's own
                end detection; fade_start and down6 then equal sound_end)

planner.attach_endings reads the file from next to the DJ store (or DJ_ENDINGS_FILE) at pool load.
Done tracks are skipped (same file size and VERSION), files that failed rest for a month
(tools/failures.py; ten in a row stop the run), the file is rewritten every --every tracks (atomic), so
it is safe to stop and start again. Pauses between minute :50 and :00 of every hour
(--no-cooldown runs through). Reads the stores read-only; writes only --out.
"""
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time

import numpy as np

from dj import planner, rulebook
from dj.tools import failures
from dj.tools.bands_fill import cooldown

VERSION = 2            # 2: sound_start
WINDOW_S = 90.0        # seconds of the end that are decoded
HEAD_S = 30.0          # seconds of the start that are decoded (sound_start)
HOP_S = 0.25           # one RMS value per this many seconds
SOUND_DB = -40.0       # a window above this is sound
NEAR_DB, DOWN_DB = 3.0, 6.0
FADE_SECONDS = 6.0     # a fall over this long or more is a fade-out


def read(path):
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        if isinstance(doc, dict):
            return doc
    return {}


def write(path, doc):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    os.replace(tmp, path)


def _rms_db(path, ss, seconds):
    """RMS in dBFS per HOP_S over `seconds` of the file from `ss`; None when ffmpeg gives nothing usable."""
    sr = 11025
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{ss:.3f}", "-i", path] + (["-t", f"{seconds:.3f}"] if seconds else [])
    pcm = subprocess.run(cmd + ["-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True).stdout
    x = np.frombuffer(pcm, dtype=np.float32)
    hop = int(sr * HOP_S)
    if len(x) < 4 * hop:
        return None
    return np.array([20 * np.log10(max(1e-9, float(np.sqrt(np.mean(x[k:k + hop] ** 2))))) for k in range(0, len(x) - hop + 1, hop)])


def rms_tail(path, duration):
    """(times, rms_db, duration) over the last WINDOW_S of the file; None when ffmpeg gives nothing usable."""
    if not duration:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                               capture_output=True, text=True)
        duration = float(probe.stdout.strip() or 0)
    ss = max(0.0, duration - WINDOW_S)
    rms = _rms_db(path, ss, 0)
    if rms is None:
        return None
    return ss + np.arange(len(rms)) * HOP_S, rms, duration


def start_of_sound(rms):
    """Where the song's sound starts: the start of the first HOP_S window above SOUND_DB (0.0 when the file opens
    with sound, or when nothing in the window is that loud)."""
    loud = np.nonzero(rms > SOUND_DB)[0]
    return round(float(loud[0]) * HOP_S, 2) if len(loud) else 0.0


def measure(path, duration):
    """The whole measurement of one file: ending() plus sound_start; None when the file cannot be decoded."""
    tail = rms_tail(path, duration)
    if tail is None:
        return None
    e = ending(*tail)
    head = _rms_db(path, 0.0, HEAD_S)
    e["sound_start"] = start_of_sound(head) if head is not None else 0.0
    return e


def ending(times, rms, duration):
    """The measured ending from an RMS tail: {"fade_start", "down6", "sound_end", "kind", "level_db", "duration"}."""
    loud = rms > SOUND_DB
    sound_end = float(times[np.nonzero(loud)[0][-1]] + HOP_S) if loud.any() else float(duration)
    ref = float(np.median(rms[: max(8, len(rms) // 2)]))
    near, down = rms >= ref - NEAR_DB, rms >= ref - DOWN_DB
    fade_start = min(sound_end, float(times[np.nonzero(near)[0][-1]] + HOP_S) if near.any() else sound_end)
    down6 = min(sound_end, max(fade_start, float(times[np.nonzero(down)[0][-1]] + HOP_S) if down.any() else sound_end))
    kind = "fade" if sound_end - fade_start >= FADE_SECONDS else "hard"
    if kind == "hard":
        fade_start = down6 = sound_end
    return {"fade_start": round(fade_start, 2), "down6": round(down6, 2), "sound_end": round(sound_end, 2), "kind": kind,
            "level_db": round(ref, 1), "duration": round(float(duration), 2)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--library", required=True)
    ap.add_argument("--store", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--music", default=None, help="the folder the tracks' relpaths are under (default: the row's root)")
    ap.add_argument("--styles", default="", help="comma list of planner.track_style values (default: every full-song style)")
    ap.add_argument("--track-id", type=int, action="append")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--every", type=int, default=25)
    ap.add_argument("--no-cooldown", action="store_true")
    args = ap.parse_args(argv)
    styles = {s.strip() for s in args.styles.split(",") if s.strip()}
    pool = planner.load_pool(args.library, args.store)
    wanted = [t for t in pool if (planner.track_style(t) in styles if styles else rulebook.play_rule(planner.track_style(t)) == "full")
              and (not args.track_id or t["track_id"] in args.track_id)]
    doc = read(args.out)
    if doc.get("_version") != VERSION:
        doc.pop("_failed", None)          # another way to measure: they get another try
    doc["_version"] = VERSION
    bad = doc.setdefault("_failed", {})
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
        if isinstance(doc.get(key), dict) and doc[key].get("size") == size and doc[key].get("v") == VERSION:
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
            e = measure(path, float(t.get("duration") or 0.0))
        except Exception as ex:          # one bad file must not stop the batch
            e, error = None, ex
            print(f"endings: {t['track_id']} failed: {type(ex).__name__}: {str(ex)[:200]}", flush=True)
        if e is None:
            failed += 1
            if run.failed(key, size, error):
                break
        else:
            e["size"], e["v"] = size, VERSION
            doc[key] = e
            run.worked(key)
            done += 1
        if (done + failed) % args.every == 0:
            write(args.out, doc)
            print(f"endings: {done} done, {failed} failed, {time.time() - started:.0f} s", flush=True)
    run.settle()
    write(args.out, doc)
    kinds = {}
    for k, v in doc.items():
        if isinstance(v, dict) and v.get("kind"):
            kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    print(f"endings: finished, {done} measured, {failed} failed, {absent} not there, {kinds} in {args.out}, {time.time() - started:.0f} s", flush=True)
    if run.why:
        print(f"endings: stopped, {run.why}: not the files' fault, so none of them is set aside", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
