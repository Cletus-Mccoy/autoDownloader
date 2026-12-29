"""Reference tracks for a set scan: the set's own tracks, when they are not in the library.

The fingerprint path (dj/sets.py) only knows the tracks of the library, and a DJ's set holds
few of those: no transition has both sides known, so nothing can be measured. When a set comes
with a track list (chapter marks with titles, or a list in its description), the listed tracks
can be fetched once, fingerprinted and analysed, and used as temporary references:

- each listed track is looked up with the downloader the service already uses (yt-dlp's own
  search, the first hit of sensible length), into a folder under data/dj/sets/references/,
  outside the library and outside the sorter;
- it is fingerprinted and analysed (beats, key, phrases) with the existing code, into a
  reference index of that set, apart from the library index: the player, the sorter and the
  planner never see these tracks, and nothing is written to library.db. Reference ids are
  negative, library ids are not;
- the set is scanned against the library index plus its reference index (merged in memory);
  with both sides of a transition known, the per-band fit of dj/sets.py measures the overlap,
  the cue points and the technique;
- the audio is deleted after the scan unless it is asked to stay.

A wrong match is worse than none: a reference counts only when the fingerprint line holds
(the thresholds of sets.find_segments, unchanged). A reference that was fetched but is not
found in the set (a wrong search hit, another version) is counted on its own.

Limits (settings): DJ_REF_MAX_TRACKS references a set (40), DJ_REF_MAX_MB of audio held for
one set (1500).
"""

import json
import os
import re
import subprocess
import time

import numpy as np

from . import cues as cuelib
from . import sets

REF_DIR = "references"
AUDIO_DIR = "audio"
ANALYSES = "analyses.json"
MIN_TRACK_SECONDS = 90          # a search hit shorter than this is a preview or a clip
MAX_TRACK_SECONDS = 900         # ... longer: another mix, not a track
_URL = re.compile(r"https?://\S+")
_LABEL = re.compile(r"\[[^\]]*\]\s*$")
_NUMBER = re.compile(r"^\s*(?:\d{1,3}\s*[./)]|#\d+)\s*")
_STAMP_LEAD = re.compile(r"^\s*[\[(]?(?:\d{1,2}:)?\d{1,2}:\d{2}[\])]?\s*[-–—:|]*\s*")


def max_tracks():
    return int(os.getenv("DJ_REF_MAX_TRACKS", "40") or 40)


def max_mb():
    return float(os.getenv("DJ_REF_MAX_MB", "1500") or 1500)


def pool_dir(data_dir, set_name):
    return os.path.join(data_dir, "dj", "sets", REF_DIR, sets.slug(set_name))


def clean(name):
    """A track name as a search would want it: no link, no label in brackets, no number or
    time stamp in front, one kind of dash. "" when nothing that looks like a track is left."""
    text = _URL.sub("", str(name or ""))
    text = _STAMP_LEAD.sub("", text)
    text = _NUMBER.sub("", text)
    text = re.sub(r"\s*(?:--+|–|—)\s*", " - ", text)
    text = re.sub(r"\s+-\s*$", "", text.strip())
    text = _LABEL.sub("", text).strip(" -")
    text = " ".join(text.split())
    if not re.search(r"[^\W\d_]{2}", text) or re.fullmatch(r"(?i)(id|unknown|intro|outro|track ?list)( - (id|unknown))?", text):
        return ""
    return text


def entries(info):
    """[{name, time}] of the tracks a set lists, from its downloader metadata: chapter marks
    with titles first, else the lines of the description that carry a time stamp, else its
    numbered lines. [] when there is no list of at least three tracks."""
    info = info or {}
    found = [{"name": clean(c.get("title")), "time": float(c.get("start_time") or 0.0)}
             for c in info.get("chapters") or [] if c.get("title")]
    found = [e for e in found if e["name"] and " - " in e["name"]]
    if len(found) >= 3:
        return found
    stamped, numbered = [], []
    for line in str(info.get("description") or "").splitlines():
        m = cuelib._STAMP.search(line)
        if m and m.start() < 4:
            name = clean(line)
            if name:
                stamped.append({"name": name, "time": float(int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60
                                                            + int(m.group(3)))})
        elif _NUMBER.match(line):
            name = clean(line)
            if name and " - " in name:
                numbered.append({"name": name, "time": None})
    best = stamped if len(stamped) >= 3 else numbered
    return best if len(best) >= 3 else []


def fetch_track(name, out_dir, run=subprocess.run, pause=(4, 9)):
    """The first search hit of sensible length for a track name, as an audio file in out_dir,
    with the downloader the service uses. Returns (path, hit title), or (None, why not)."""
    os.makedirs(out_dir, exist_ok=True)
    cmd = ["yt-dlp", "--no-playlist", "--no-warnings", "-q", "--sleep-interval", str(pause[0]),
           "--max-sleep-interval", str(pause[1]), "-f", "140/bestaudio",
           "--match-filter", f"duration>{MIN_TRACK_SECONDS} & duration<{MAX_TRACK_SECONDS}",
           "-o", os.path.join(out_dir, "%(id)s.%(ext)s"), "--print", "after_move:%(filepath)s\t%(title)s",
           "--", f"ytsearch1:{name}"]
    why = "no hit of track length"
    for attempt in range(2):                          # a refused request often passes the second time
        done = run(cmd, capture_output=True, text=True)
        line = (done.stdout or "").strip().splitlines()[-1:]
        if done.returncode == 0 and line and "\t" in line[0]:
            path, title = line[0].split("\t", 1)
            if os.path.isfile(path):
                return path, title
        if done.returncode == 0:
            break
        why = ((done.stderr or "").strip().splitlines() or ["download failed"])[-1][:80]
        if attempt == 0 and pause[1]:
            time.sleep(pause[1])
    return None, why


def _folder_mb(folder):
    if not os.path.isdir(folder):
        return 0.0
    return sum(os.path.getsize(os.path.join(folder, f)) for f in os.listdir(folder)) / 1e6


def build(set_name, listed, data_dir, load, fetch=fetch_track, analyse=None, limit=None, mb=None, out=print,
          params=None):
    """Fetch, fingerprint and analyse the listed tracks of one set. Returns
    {index, analyses, paths, asked, fetched, skipped}; the index and the analyses are saved in
    the set's reference folder, the audio stays in its audio/ folder until drop_audio."""
    folder = pool_dir(data_dir, set_name)
    audio = os.path.join(folder, AUDIO_DIR)
    limit = max_tracks() if limit is None else limit
    mb = max_mb() if mb is None else mb
    index, analyses, paths = sets.FingerprintIndex(params), {}, {}
    names, skipped = [], 0
    for entry in listed:
        if entry["name"] and entry["name"].lower() not in {n.lower() for n in names}:
            names.append(entry["name"])
    for n, name in enumerate(names):
        if len(paths) >= limit or _folder_mb(audio) >= mb:
            skipped = len(names) - n
            out(f"  limit reached ({limit} tracks, {mb:.0f} MB): {skipped} listed tracks left out")
            break
        path, title = fetch(name, audio)
        if not path:
            out(f"  not fetched: {name}" + (f" ({title})" if title else ""))
            continue
        ref_id = -(len(paths) + 1)
        try:
            signal = load(path, index.params.sample_rate)
            index.add(ref_id, signal, {"name": name, "hit": title, "file": os.path.basename(path)})
        except Exception as e:
            out(f"  not readable: {name} ({type(e).__name__})")
            continue
        paths[ref_id] = path
        if analyse is not None:
            try:
                found = analyse(path)
                analyses[ref_id] = {k: found.get(k) for k in ("bpm", "bar_seconds", "camelot", "key", "scale", "phrases",
                                                             "duration", "mix_in", "mix_out")}
            except Exception as e:
                out(f"  not analysed: {name} ({type(e).__name__})")
        out(f"  reference {-ref_id}: {name}")
    if index.tracks:
        index.save(folder)
        with open(os.path.join(folder, ANALYSES), "w") as f:
            json.dump({str(k): v for k, v in analyses.items()}, f)
    return {"index": index, "analyses": analyses, "paths": paths, "asked": len(names), "fetched": len(paths),
            "skipped": skipped}


def load_pool(data_dir, set_name, params=None):
    """(reference index, {id: analysis}) saved for a set; (None, {}) when there is none."""
    folder = pool_dir(data_dir, set_name)
    if not os.path.isfile(os.path.join(folder, sets.FingerprintIndex.META)):
        return None, {}
    index = sets.FingerprintIndex.load(folder, params)
    try:
        with open(os.path.join(folder, ANALYSES)) as f:
            analyses = {int(k): v for k, v in json.load(f).items()}
    except (OSError, ValueError):
        analyses = {}
    return index, analyses


def drop_audio(data_dir, set_name):
    """Delete the fetched audio of a set's references; the fingerprints and analyses stay."""
    audio = os.path.join(pool_dir(data_dir, set_name), AUDIO_DIR)
    freed = _folder_mb(audio)
    if os.path.isdir(audio):
        for f in os.listdir(audio):
            os.remove(os.path.join(audio, f))
        os.rmdir(audio)
    return freed


def merged(*indexes):
    """One index over several (the library's and a set's references), in memory only. The ids
    must not collide: reference ids are negative."""
    indexes = [i for i in indexes if i is not None and i.tracks]
    out = sets.FingerprintIndex(indexes[0].params if indexes else None)
    for index in indexes:
        index._merge()
        clash = set(out.tracks) & set(index.tracks)
        if clash:
            raise ValueError(f"track ids in two indexes: {sorted(clash)[:3]}")
        out.tracks.update(index.tracks)
    if indexes:
        h = np.concatenate([i._hash for i in indexes])
        order = np.argsort(h, kind="stable")
        out._hash = h[order]
        out._track = np.concatenate([i._track for i in indexes])[order]
        out._time = np.concatenate([i._time for i in indexes])[order]
        out._bin = np.concatenate([i._bin for i in indexes])[order]
    return out


def scan(mix_signal, pool, library=None, library_signal=None, library_analyses=None, load=None, name="mix"):
    """sets.analyse_mix over the library index plus a set's references (`pool`: build's result,
    or {index, analyses, paths}). Adds to the report: which tracks are references, how many
    references were not found in the set, and how many transitions have both sides known and
    measured."""
    index = merged(library, pool["index"])
    paths = pool.get("paths") or {}

    def signal(track_id):
        if track_id < 0:
            path = paths.get(track_id)
            return load(path, index.params.sample_rate) if path and load and os.path.isfile(path) else None
        return library_signal(track_id) if library_signal else None

    class Both(dict):
        def get(self, track_id, default=None):
            if track_id < 0:
                return pool["analyses"].get(track_id, default)
            return library_analyses.get(track_id, default) if library_analyses is not None else default

    began = time.time()
    report = sets.analyse_mix(index, mix_signal, signal, analyses=Both(), name=name)
    found = {s["track_id"] for s in report["tracks"]}
    for seg in report["tracks"]:
        seg["reference"] = seg["track_id"] < 0
        if seg["reference"]:
            seg["name"] = pool["index"].tracks[seg["track_id"]].get("name")
    refs = set(pool["index"].tracks)
    for t in report["transitions"]:                  # found tracks minutes apart are not a transition
        t["adjacent"] = bool(t["overlap_seconds"] > 0 or t["gap_seconds"] <= 30.0)
    adjacent = [t for t in report["transitions"] if t["adjacent"]]
    report["references"] = {
        "fetched": len(refs), "found": len(refs & found), "not_found": len(refs - found),
        "not_found_names": sorted(pool["index"].tracks[i].get("name") or "" for i in refs - found),
        "library_found": len([i for i in found if i >= 0]),
        "transitions": len(report["transitions"]),
        "both_known": len(adjacent),                 # the two tracks follow each other in the set
        "measured": len([t for t in adjacent if t["technique"] != "unknown"]),
        "seconds_taken": round(time.time() - began, 1)}
    return report
