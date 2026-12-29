"""Learn transition skills from a mix, with or without cues.

    python -m dj.tools.mix_ingest fetch URL [URL ...] --out /work [--video]
    python -m dj.tools.mix_ingest sheets /work/clip.mp4 --out /work/sheets
    python -m dj.tools.mix_ingest read /work/clip.mp4 --out /work/cues --vision-url URL --vision-model NAME
    python -m dj.tools.mix_ingest measure /work/set.m4a --genre tech_house
    python -m dj.tools.mix_ingest measure /work/clip.mp4 --cues /work/clip.cues.json --genre ukg
    python -m dj.tools.mix_ingest references /work/set.m4a      # scan against the set's own listed tracks
    python -m dj.tools.mix_ingest summary                       # per genre, from the saved records

One path for any mix. `measure` uses whatever guidance the recording carries:

- cues read off the picture (`sheets` lays the frames with burned-in text out as numbered
  contact sheets; a person or a vision model reads them into a cues file: a JSON object with
  "fps" and "cues": [{"from": frame, "to": frame, "text": ..., "colour" or "deck": ...,
  "kind": "label" | "caption" | "comment"}]),
- chapter marks or a time-stamped track list (from the downloader's .info.json next to the
  file, or --changes): the track changes are then known instead of searched,
- nothing at all: the set is measured blind (dj/setstats.py).

Every transition becomes one record of the same shape: where it is, the measured numbers, the
technique detected, the label a cue gave it, the genre, and which evidence each part came
from. Records go to data/dj/mixes/ (numbers and public cue texts, never audio); the audio and
the frames are not needed again. The genre is what --genre says; without it the genre stays
unset, nothing is guessed from who uploaded the mix. Inputs are given at run time; a list of
sources is the user's own file, outside the repository.
"""

import argparse
import collections
import json
import os
import re
import subprocess
import sys
import time

import numpy as np

from dj import cue_reader
from dj import cues as cuelib
from dj import setstats

DATA_DIR = os.getenv("DATA_DIR", "/app/data")
CLIP_SECONDS = 6 * 60            # a file this short with cues is one shown transition, not a set
CLIP_REF_BARS = 4
CLIP_REF_GAP = (2, 4, 6, 8, 12)


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:80] or "mix"


def mixes_dir(data_dir):
    return os.path.join(data_dir, "dj", "mixes")


def fetch(sources, out_dir, video=False, pause=(4, 9), run=subprocess.run, width=480):
    """Download with the service's own yt-dlp: audio only, or a small picture for reading cues.
    Local paths are passed through. Returns the yt-dlp exit code."""
    urls = [s for s in sources if re.match(r"https?://", s)]
    if not urls:
        return 0
    os.makedirs(out_dir, exist_ok=True)
    fmt = f"bv*[width<={width}]+ba/b[width<={width}]/b" if video else "140/bestaudio"
    cmd = ["yt-dlp", "--no-playlist", "--write-info-json", "--sleep-interval", str(pause[0]),
           "--max-sleep-interval", str(pause[1]), "-f", fmt, "-o", os.path.join(out_dir, "%(id)s.%(ext)s")]
    if video:
        cmd += ["--merge-output-format", "mp4"]
    return run(cmd + ["--"] + urls).returncode


def read_cues(path, out_dir, ask, out=print):
    """Read one video's cues with a vision model: writes <name>.readings.json (every answer) and
    <name>.cues.json (what `measure --cues` takes). Returns the cues."""
    began = time.time()
    stem = os.path.splitext(os.path.basename(path))[0]
    readings = cue_reader.read_video(path, ask, out=out)
    found = cue_reader.merge(readings)
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, stem + ".readings.json"), "w") as f:
        json.dump({"fps": found["fps"], "seconds_taken": round(time.time() - began, 1), "readings": readings}, f)
    with open(os.path.join(out_dir, stem + ".cues.json"), "w") as f:
        json.dump(found, f)
    out(f"{stem}: {len(readings)} pictures read, {len(found['cues'])} cues, {time.time() - began:.0f}s")
    return found


def reference_scan(path, data_dir, name=None, keep_audio=False, limit=None, mb=None, library=True, out=print):
    """Scan one set against the library index plus its own listed tracks (dj/references.py):
    fetch and fingerprint the tracks of its track list, scan, write the report next to the
    other set reports, and delete the fetched audio. Returns the report, or None when the set
    lists no tracks."""
    from dj import references, sets

    name = name or os.path.splitext(os.path.basename(path))[0]
    try:
        with open(os.path.splitext(path)[0] + ".info.json") as f:
            listed = references.entries(json.load(f))
    except (OSError, ValueError):
        listed = []
    if not listed:
        out(f"{name}: no track list next to the file (chapter titles or a list in the description): nothing to "
            "fetch. Without a list a set can only be measured blind.")
        return None
    out(f"{name}: {len(listed)} listed tracks")
    analyse = None
    try:
        from dj.analysis import Analyzer

        analyse = Analyzer(data_dir)
    except Exception as e:
        out(f"  no analysis of the references ({type(e).__name__}): bars are estimated")
    pool = references.build(name, listed, data_dir, setstats.load_audio, analyse=analyse, limit=limit, mb=mb, out=out)
    if not pool["fetched"]:
        out("  no reference could be fetched")
        return None
    own = None
    directory = os.path.join(data_dir, "dj", "sets")
    if library and os.path.isfile(os.path.join(directory, sets.FingerprintIndex.META)):
        own = sets.FingerprintIndex.load(directory)
    signal = setstats.load_audio(path, pool["index"].params.sample_rate)
    report = references.scan(signal, pool, library=own, load=setstats.load_audio, name=name)
    report["listed"] = len(listed)
    reports = os.path.join(directory, "reports")
    os.makedirs(reports, exist_ok=True)
    with open(os.path.join(reports, f"{slug(name)}-references.json"), "w") as f:
        json.dump(report, f, indent=1)
    if not keep_audio:
        freed = references.drop_audio(data_dir, name)
        out(f"  reference audio deleted ({freed:.0f} MB); fingerprints and analyses kept")
    r = report["references"]
    out(f"{name}: {len(report['tracks'])} tracks found ({r['found']} references of {r['fetched']} fetched, "
        f"{r['library_found']} of the library), {report['coverage']:.0%} of {report['duration'] / 60:.0f} min covered; "
        f"{r['not_found']} fetched but not in the set; {r['both_known']} transitions with both sides known, "
        f"{r['measured']} measured")
    for t in report["transitions"]:
        if t["adjacent"] and t["technique"] != "unknown":
            out(f"  {t['in_at'] / 60:6.1f} min  {t['technique']:<10} {t['overlap_bars']:5.1f} bars  "
                f"lows together {t['low_overlap_bars'] if t['low_overlap_bars'] is not None else '-'} bars")
    return report


def sidecar_changes(path):
    """Known change times from the downloader's metadata next to a file: chapters first, then a
    time-stamped track list in the description. ([], None) when there is neither."""
    info = os.path.splitext(path)[0] + ".info.json"
    if not os.path.exists(info):
        return [], None
    try:
        with open(info) as f:
            meta = json.load(f)
    except (OSError, ValueError):
        return [], None
    times = cuelib.chapter_times(meta.get("chapters"))
    if times:
        return times, "chapters"
    times = cuelib.tracklist_times(meta.get("description"))
    return (times, "track list") if times else ([], None)


def clip_record(signal, tracker, cue_file, sample_rate=setstats.SAMPLE_RATE):
    """One shown transition: what the cues say, measured on the clip's own audio, and what the
    blind detection makes of the same bars."""
    fps = float(cue_file.get("fps") or cuelib.SHEET_FPS)
    acts = cuelib.actions(cue_file.get("cues") or [], fps)
    told = cuelib.describe(acts)
    beats, downbeats = tracker(signal)
    onsets = setstats.low_onsets(signal, sample_rate)
    times, band, _ = setstats.frame_features(signal, sample_rate)
    _, centres = setstats.band_edges(sample_rate)
    groups = setstats.band_groups(centres)
    bands_db = {k: 10 * np.log10(np.maximum(band[:, cols].sum(axis=1), 1e-12)) for k, cols in groups.items()}
    duration = len(signal) / float(sample_rate)
    level = band.sum(axis=1)
    beats, idx = setstats.bar_grid(beats, downbeats, lambda b: setstats.per_span(
        times, level[:, None], np.append(b, duration))[:, 0], onsets)
    record = {"time": told.get("swap") or told.get("start"), "label": told["label"], "told": told,
              "evidence": {"label": "cue", "told": "cue"}}
    record.update(cuelib.align(told, acts, beats, idx, times, bands_db))
    if "bpm" in record:
        record["evidence"].update({k: "audio" for k in ("bpm", "bars", "swap_after_bars", "swap_low_step_db")})
    borders = setstats.bar_times(beats, idx)
    centre = told.get("swap") if told.get("swap") is not None else (
        (told["start"] + told["end"]) / 2 if told.get("start") is not None and told.get("end") is not None else None)
    if centre is not None and len(borders) >= 3 * CLIP_REF_BARS:
        bar_band = setstats.per_span(times, band, borders)
        no_kick = setstats.beatless(setstats.kick_strength(onsets, beats, idx))
        change = int(np.clip(np.searchsorted(borders, centre), 1, len(borders) - 2))
        found = setstats.measure_transition(bar_band, centres, change, no_kick, ref_bars=CLIP_REF_BARS,
                                            ref_gap=CLIP_REF_GAP, reach=32)
        if found:
            record["detected"] = {k: found[k] for k in ("technique", "bars", "contrast", "fit_error", "low", "mid",
                                                        "high", "breakdown_in_mix", "after_breakdown")}
            record["technique"] = found["technique"]
            record["evidence"]["technique"] = "audio"
            record["agrees"] = agree(told["label"], found["technique"])
    return record, acts


def agree(label, technique):
    """A cue label and a detected technique name the same thing ('chop' is heard as cuts)."""
    same = {"chop": ("cut",), "cut": ("cut",), "bass_swap": ("bass_swap",), "filter": ("filter",),
            "blend": ("blend",)}
    return technique in same.get(label, ())


def measure(path, tracker, load, name=None, genre=None, cue_file=None, changes=None, out_dir=None, out=print,
            blind=False):
    """The record of one mix, saved to out_dir. Cues and known changes are used when given;
    `blind` leaves a track list or chapter marks next to the file unused (to compare)."""
    name = name or os.path.splitext(os.path.basename(path))[0]
    started = time.time()
    signal = load(path)
    duration = len(signal) / float(setstats.SAMPLE_RATE)
    guidance = []
    if cue_file is not None and duration <= CLIP_SECONDS:
        transition, acts = clip_record(signal, tracker, cue_file)
        guidance.append("cues")
        record = {"version": setstats.STATS_VERSION, "kind": "clip", "duration": round(duration, 1),
                  "transitions": [transition], "cue_actions": acts}
    else:
        source = None
        if blind:
            changes = None
        elif changes is None:
            changes, source = sidecar_changes(path)
            changes = changes or None
        else:
            source = "track list"
        if source:
            guidance.append(source)
        report = setstats.measure_set(signal, tracker, name=name, style=genre, changes=changes, out=out)
        for t in report["transitions"]:
            t["evidence"] = {"technique": "audio", "bars": "audio", "change": source or "audio"}
        record = {"kind": "set", **report}
    record.update({"name": name, "genre": genre, "genre_from": "argument" if genre else None,
                   "guidance": guidance or ["none"], "seconds_taken": round(time.time() - started, 1)})
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
        target = os.path.join(out_dir, f"{slug(name)}.json")
        with open(target + ".part", "w") as f:
            json.dump(record, f, indent=1)
        os.replace(target + ".part", target)
    for line in table(record):
        out(line)
    return record


def table(record):
    """One mix as text lines."""
    if record["kind"] == "clip":
        t = record["transitions"][0]
        found = t.get("detected") or {}
        heard = t.get("cues_heard")
        yield (f"  clip {record['duration']:.0f} s, {t.get('bpm', '?')} BPM: cues say {t['label']}, "
               f"{t.get('bars', '?')} bars, lows swap after {t.get('swap_after_bars', '?')} bars "
               f"({t.get('swap_low_step_db', '?')} dB); detected {found.get('technique', '-')} "
               f"{found.get('bars', '-')} bars; cues heard {heard[0]}/{heard[1]}" if heard else
               f"  clip {record['duration']:.0f} s: cues say {t['label']}; detected {found.get('technique', '-')}")
        return
    yield (f"  {record['duration'] / 60:.0f} min, {record['bpm'][1]:.0f} BPM ({record['bpm'][0]:.0f}-"
           f"{record['bpm'][2]:.0f}), {record['changes']} changes ({record['changes_from']}), "
           f"{record['summary'].get('measured', 0)} measured")
    for t in record["transitions"]:
        low = t.get("low") or {}
        ctx = "in breakdown" if t["breakdown_in_mix"] else "after breakdown" if t["after_breakdown"] else ""
        step = t.get("tempo_step_pct")
        yield (f"  {int(t['time']) // 60:>3}:{int(t['time']) % 60:02d}  {t['technique']:<9} {t['bars']:>3} bars  "
               f"low {low.get('bars', '-'):>2}  {'M' if t['measured'] else '?'}  contrast {t['contrast']:.2f} "
               f"err {t['fit_error']:.2f}  tempo {'' if step is None else f'{step:.1f}%':>5}  "
               f"key {t.get('key_relation') or '?':<8} {ctx}")


def load_records(directory):
    out = []
    for name in sorted(os.listdir(directory)) if os.path.isdir(directory) else []:
        if name.endswith(".json"):
            with open(os.path.join(directory, name)) as f:
                out.append(json.load(f))
    return out


def clip_summary(records):
    """The shown transitions of one genre together: labels, lengths, what was used, agreement."""
    ts = [r["transitions"][0] for r in records]
    n = len(ts)
    out = {"clips": n, "label": dict(collections.Counter(t["label"] for t in ts))}
    bars = [t["bars"] for t in ts if t.get("bars")]
    if bars:
        out["bars"] = [round(float(v), 1) for v in np.percentile(bars, [25, 50, 75])]
    swap = [t["swap_after_bars"] for t in ts if t.get("swap_after_bars") is not None]
    if swap:
        out["swap_after_bars"] = [round(float(v), 1) for v in np.percentile(swap, [25, 50, 75])]
    used = collections.Counter()
    for t in ts:
        u = t["told"]["used"]
        for key in ("filter_out", "filter_in", "loop_out", "loop_in", "spin", "brake"):
            used[key] += bool(u[key])
        used["fader_chops"] += u["fader_chops"] >= 2
        for fx in u["fx"]:
            used["fx_" + fx] += 1
    out["used"] = dict(used)
    heard = [t["cues_heard"] for t in ts if t.get("cues_heard")]
    if heard:
        out["cues_heard"] = [sum(h[0] for h in heard), sum(h[1] for h in heard)]
    judged = [t["agrees"] for t in ts if "agrees" in t]
    if judged:
        out["detection_agrees"] = [int(sum(judged)), len(judged)]
    return out


def summary(records):
    """{genre: {sets: setstats.summary, clips: clip_summary}} over saved records."""
    by = collections.defaultdict(lambda: {"set": [], "clip": []})
    for r in records:
        by[r.get("genre") or "unset"][r["kind"]].append(r)
    out = {}
    for genre, kinds in sorted(by.items()):
        out[genre] = {}
        if kinds["set"]:
            out[genre]["sets"] = setstats.summary(kinds["set"])
        if kinds["clip"]:
            out[genre]["clips"] = clip_summary(kinds["clip"])
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default=DATA_DIR)
    sub = parser.add_subparsers(dest="command", required=True)
    p_fetch = sub.add_parser("fetch", help="download mixes (audio, or a small picture with --video)")
    p_fetch.add_argument("source", nargs="+", help="URLs, or @file with one URL per line")
    p_fetch.add_argument("--out", required=True)
    p_fetch.add_argument("--video", action="store_true")
    p_fetch.add_argument("--width", type=int, default=480, help="widest picture to download with --video")
    p_read = sub.add_parser("read", help="read the cues off the picture with a vision model (needs an endpoint)")
    p_read.add_argument("video", nargs="+")
    p_read.add_argument("--out", required=True, help="folder for <name>.cues.json and <name>.readings.json")
    p_read.add_argument("--vision-url", help="OpenAI-compatible endpoint (default: DJ_VISION_BASE_URL)")
    p_read.add_argument("--vision-model", help="model that takes pictures (default: DJ_VISION_MODEL)")
    p_sheets = sub.add_parser("sheets", help="contact sheets of the frames that carry text")
    p_sheets.add_argument("video", nargs="+")
    p_sheets.add_argument("--out", required=True)
    p_measure = sub.add_parser("measure", help="measure mixes already on disk")
    p_measure.add_argument("mix", nargs="+")
    p_measure.add_argument("--name", help="name for the record (one mix only)")
    p_measure.add_argument("--genre", help="the genre the mix stands for; unset when left out")
    p_measure.add_argument("--cues", help="cues file read off the picture (one mix only)")
    p_measure.add_argument("--changes", help="JSON list of known change times in seconds (one mix only)")
    p_measure.add_argument("--out", help="folder for the records (default: data/dj/mixes)")
    p_measure.add_argument("--blind", action="store_true", help="search the track changes even when a track list is known")
    p_refs = sub.add_parser("references", help="scan a set against its own listed tracks, fetched as references")
    p_refs.add_argument("mix")
    p_refs.add_argument("--name", help="name for the report and the reference folder")
    p_refs.add_argument("--keep-audio", action="store_true", help="leave the fetched reference audio on disk")
    p_refs.add_argument("--max-tracks", type=int, help="references for this set (default: DJ_REF_MAX_TRACKS, 40)")
    p_refs.add_argument("--max-mb", type=float, help="audio held for this set (default: DJ_REF_MAX_MB, 1500)")
    p_refs.add_argument("--no-library", action="store_true", help="leave the library's own index out")
    p_summary = sub.add_parser("summary", help="the numbers per genre of the saved records, as JSON")
    p_summary.add_argument("--records", help="folder of records (default: data/dj/mixes)")
    args = parser.parse_args(argv)

    if args.command == "fetch":
        sources = []
        for s in args.source:
            if s.startswith("@"):
                with open(s[1:]) as f:
                    sources += [line.strip() for line in f if line.strip() and not line.startswith("#")]
            else:
                sources.append(s)
        return fetch(sources, args.out, video=args.video, width=args.width)
    if args.command == "read":
        llm = cue_reader.config(args.vision_url, args.vision_model)
        if not llm:
            print("no vision endpoint: give --vision-url and --vision-model, or set DJ_VISION_BASE_URL and "
                  "DJ_VISION_MODEL. Without one, read the contact sheets of `sheets` yourself.")
            return 2
        for path in args.video:
            read_cues(path, args.out, lambda image: cue_reader.ask_vision(image, llm))
        return 0
    if args.command == "sheets":
        for path in args.video:
            frames = cuelib.read_frames(path)
            keep = cuelib.text_frames(frames)
            stem = os.path.splitext(os.path.basename(path))[0]
            made = cuelib.write_sheets(frames, keep, os.path.join(args.out, stem))
            with open(os.path.join(args.out, stem + ".frames.json"), "w") as f:
                json.dump({"fps": cuelib.SHEET_FPS, "frames": len(frames), "kept": keep,
                           "frozen": cuelib.frozen_spans(frames)}, f)
            print(f"{stem}: {len(frames)} frames, {len(keep)} with text, {len(made)} sheets")
        return 0
    if args.command == "references":
        return 0 if reference_scan(args.mix, args.data_dir, name=args.name, keep_audio=args.keep_audio,
                                   limit=args.max_tracks, mb=args.max_mb, library=not args.no_library) else 1
    if args.command == "summary":
        print(json.dumps(summary(load_records(args.records or mixes_dir(args.data_dir))), indent=1))
        return 0
    if (args.name or args.cues or args.changes) and len(args.mix) > 1:
        print("--name, --cues and --changes work with one mix only")
        return 2
    cue_file = changes = None
    if args.cues:
        with open(args.cues) as f:
            cue_file = json.load(f)
    if args.changes:
        with open(args.changes) as f:
            changes = [float(v) for v in json.load(f)]
    from dj.beats import BeatThis, model_dir

    tracker = BeatThis(model_dir(args.data_dir))
    out_dir = args.out or mixes_dir(args.data_dir)
    failed = 0
    for path in args.mix:
        try:
            print(f"{args.name or os.path.basename(path)}:")
            measure(path, tracker, setstats.load_audio, name=args.name, genre=args.genre, cue_file=cue_file,
                    changes=changes, out_dir=out_dir, blind=args.blind)
        except Exception as e:
            failed += 1
            print(f"{path}: FAILED {type(e).__name__}: {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
