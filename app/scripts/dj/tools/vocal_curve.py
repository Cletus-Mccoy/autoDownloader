"""Whole-track vocal presence per beat, from the Spleeter 2-stems separation (sherpa-onnx).

The stems pass (data/dj/hooks/manifest.json) measured vocal activity only in three
16-bar windows per track (around its hooks). A transition needs the whole track: is
somebody singing or rapping in the bars where the mix runs? This tool separates the
whole track and writes one `vocal_activity` window per track, beat by beat, in the
manifest's own format ({"start", "end", "beats", "vocal"}), so tricks.load_hooks and
everything after it read it without a change.

Per beat it measures the vocal stem's level against the mix (`rel_db`) and against
the track's own loud vocal level (`peak_db`); vocal.presence turns the two into 0..1.

Usage (a throwaway container with the music, ffmpeg, numpy and sherpa-onnx 2.0.4):
  python -m dj.tools.vocal_curve --db dj.db --model DIR --root-map /app/downloads=/m \
      --ids 1552,1662 --out curves.json [--threads 2]
`--merge manifest.json` writes the curves into a copy of the manifest instead
(`--out` is then the new manifest): the measured windows of a track are replaced.
"""
import argparse
import json
import sqlite3
import subprocess
import sys
import time

import numpy as np

from .. import vocal

SR = 44100


def decode(path):
    """(2, n) float32 stereo at 44.1 kHz via ffmpeg."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy()


def separator(model_dir, threads):
    import sherpa_onnx
    cfg = sherpa_onnx.OfflineSourceSeparationConfig(model=sherpa_onnx.OfflineSourceSeparationModelConfig(
        spleeter=sherpa_onnx.OfflineSourceSeparationSpleeterModelConfig(
            vocals=f"{model_dir}/vocals.onnx", accompaniment=f"{model_dir}/accompaniment.onnx"),
        num_threads=threads, provider="cpu"))
    if not cfg.validate():
        raise SystemExit("bad spleeter model dir")
    return sherpa_onnx.OfflineSourceSeparation(cfg)


def beat_levels(mix, voc, sr, beats):
    """[(mix_db, vocal_db)] per beat interval (beat i to beat i+1; the last one a beat long)."""
    out = []
    n = mix.shape[1]
    for i, b in enumerate(beats):
        e = beats[i + 1] if i + 1 < len(beats) else b + (b - beats[i - 1] if i else 0.5)
        a, z = int(b * sr), min(n, int(e * sr))
        if z - a < 64:
            out.append((-120.0, -120.0))
            continue
        m = float(np.mean(mix[:, a:z] ** 2))
        v = float(np.mean(voc[:, a:z] ** 2))
        if not (np.isfinite(m) and np.isfinite(v)):
            out.append((-120.0, -120.0))
            continue
        out.append((10 * np.log10(m + 1e-12), 10 * np.log10(v + 1e-12)))
    return out


def measure(sep, path, beats):
    mix = decode(path)
    t = time.time()
    res = sep.process(sample_rate=SR, samples=np.ascontiguousarray(mix))
    voc = res.stems[0].data
    if res.sample_rate != SR:
        raise SystemExit(f"separator rate {res.sample_rate}")
    secs = time.time() - t
    levels = beat_levels(mix[:, :voc.shape[1]], voc, SR, beats)
    return levels, secs, mix.shape[1] / SR


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--root-map", action="append", default=[])
    ap.add_argument("--ids", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--merge")
    ap.add_argument("--threads", type=int, default=2)
    a = ap.parse_args(argv)
    roots = dict(m.split("=", 1) for m in a.root_map)
    ids = [int(x) for x in a.ids.split(",") if x.strip()]
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    sep = separator(a.model, a.threads)
    curves = {}
    if not a.merge:
        try:                                  # resume: the ids already measured in --out stay
            with open(a.out, encoding="utf-8") as f:
                curves = json.load(f)
        except (OSError, ValueError):
            curves = {}
    for tid in ids:
        if str(tid) in curves:
            continue
        row = con.execute("select root, relpath, data from analysis where track_id=?", (tid,)).fetchone()
        if not row:
            continue
        root, rel, data = row
        beats = [float(b) for b in (json.loads(data).get("beats") or [])]
        if len(beats) < 8:
            continue
        try:
            levels, secs, dur = measure(sep, f"{roots.get(root, root)}/{rel}", beats)
        except (subprocess.CalledProcessError, OSError) as e:
            print(f"{tid}: {e}", file=sys.stderr)
            continue
        curve = vocal.presence_curve(levels)
        curves[str(tid)] = {"start": beats[0], "end": beats[-1], "beats": [round(b, 3) for b in beats],
                            "vocal": curve, "mix_db": [round(m, 1) for m, _ in levels],
                            "vocal_db": [round(v, 1) for _, v in levels], "whole": True}
        if not a.merge and len(curves) % 5 == 0:
            _write(a.out, curves)
        print(f"{tid}: {dur:.0f} s, separated in {secs:.1f} s, sung share {sum(c >= vocal.ON for c in curve) / len(curve):.2f}",
              file=sys.stderr, flush=True)
    if a.merge:
        with open(a.merge, encoding="utf-8") as f:
            manifest = json.load(f)
        va = manifest.setdefault("vocal_activity", {})
        for tid, c in curves.items():
            va[tid] = [{k: c[k] for k in ("start", "end", "beats", "vocal", "whole")}]
        manifest.setdefault("notes", "")
        result = manifest
    else:
        result = curves
    _write(a.out, result)


def _write(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    import os
    os.replace(path + ".tmp", path)


if __name__ == "__main__":
    main()
