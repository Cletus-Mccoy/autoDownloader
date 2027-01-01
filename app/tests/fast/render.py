"""Tier 1 of the fast DJ tests: each planned mix rendered offline by the real engine, then lagscope's
own analysis on the recording (kick offsets per deck, mix-made level steps, holes, clicks, bass clash).

    python render.py --bundle /bundle --app /app --out /out [--shard 0/3] [--lead 12] [--after 8] [--only KEY,...]
    python render.py --merge --out /out DIR...        (one tier1.json + tier1.md from shard dirs)

Needs playwright + Chromium, numpy, scipy (the djpro-audit-runner image). No player, no network:
every request of the page is answered from the bundle (bundle.py) by a small HTTP server inside the
container, on an origin that counts as secure (http://127.0.0.1), so AudioWorklets work as on the real page.
Each pair = one fresh page: track A from `lead` seconds before its planned mix (as lagscope --replay),
B as planned; offline.js renders it (OfflineAudioContext, the engine's tick on the context clock),
lagscope's probe.js records it, lagscope.save + analyze_run judge it exactly as a real-time run.
"""

import argparse
import asyncio
import base64
import copy
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = ["dj_core.js", "dj_stretch.js", "dj_engine.js", "dj_tricks.js", "dj_fx.js", "dj_decks.js", "dj_moves.js", "dj_keys.js"]
# lagscope's TRACK_JS (deckkicks.py), the same decode, but the samples go back as one binary POST
# (routed, never leaves the page) instead of a base64 string through the debugger: 10x faster
TRACK_JS = r"""async (id) => {
  const g = await (await fetch(`/api/dj/tracks/${id}`)).json();
  const buf = await (await fetch(`/api/stream/${id}`)).arrayBuffer();
  const off = new OfflineAudioContext(1, 44100, 44100);
  const ab = await off.decodeAudioData(buf);
  const L = ab.getChannelData(0), R = ab.numberOfChannels > 1 ? ab.getChannelData(1) : L;
  const pcm = new Int16Array(L.length);
  for (let i = 0; i < L.length; i++) pcm[i] = Math.max(-32767, Math.min(32767, Math.round((L[i] + R[i]) * 0.5 * 32767)));
  const C = 1 << 21;    // in 4 MB pieces (offline.js keepTrack)
  for (let o = 0; o < pcm.length; o += C)
    await fetch(`/fast/pcm/${id}?sr=${ab.sampleRate}&off=${o}&n=${pcm.length}`, { method: 'POST', body: pcm.slice(o, o + C).buffer });
  return { id, beats: g.beats, bpm: g.bpm, version: g.analysis_version || null, sr: ab.sampleRate };
}"""
KEYS = ("media", "seeks", "longtasks", "ticks", "events", "windows", "notes", "tickGaps", "loads", "plansSeen", "pitch", "layerRows")


def put(path, data):
    """Write atomically (shards on one host share the decoded tracks)."""
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def pair_plan(p, lead):
    """The pair as a plan: track A from `lead` s before its mix, a loop mix earlier (lagscope.replay_start:
    the engine has to record the loop's bars first, or the mix runs without its loop)."""
    import lagscope  # noqa: E402  (sys.path set in main)
    A, B = copy.deepcopy(p["tracks"][0]), copy.deepcopy(p["tracks"][1])
    A["play_from"] = lagscope.replay_start(A, lead)
    return {"plan_id": "fast-" + p["key"].replace(":", "-"), "tracks": [A, B]}


def seconds_for(plan, after):
    A = plan["tracks"][0]
    tr = A["transition"]
    lead = float(A["mix_out"]) - float(A["play_from"])
    beat = 60.0 / float(tr.get("tempo") or A.get("bpm") or 120)
    mix = int(tr.get("bars") or 1) * 4 * beat
    return lead + 8 * beat + mix * 1.3 + after + 25


def merge(acc, taps, d):
    for k in KEYS:
        acc.setdefault(k, []).extend(d.get(k) or [])
    if d.get("fx") is not None:
        acc["fx"] = d["fx"]
    for k, v in (d.get("peaks") or {}).items():
        acc.setdefault("peaks", {}).setdefault(k, []).extend(v)
    if d.get("perf"):
        acc["perf_last"] = d["perf"]
        acc.setdefault("rack_tick_ms", []).extend((d["perf"].get("rackTick") or [])[-50:])
    if d.get("wall") is not None:
        acc["frames"].append([d["wall"], d.get("frames"), None])
    if d.get("ctx"):
        acc["ctx"].append(d["ctx"])
    acc.setdefault("injected", []).extend(d.get("injected") or [])
    for name, chunks in (d.get("taps") or {}).items():
        taps.setdefault(name, []).extend(chunks)


def serve(bundle, uploads):
    """A local HTTP server for the page (127.0.0.1 is a secure origin: AudioWorklets work). Inside the
    container only; answers from the bundle, takes the decoded tracks' samples as POST /fast/pcm/<id>."""
    import http.server
    import threading

    parts, lock = {}, threading.Lock()      # chunked uploads being put together
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            st, ct, body = bundle.answer(self.path)
            self.send_response(st)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            data = self.rfile.read(n)
            if self.path.startswith("/fast/pcm/"):
                tid, _, q = self.path[len("/fast/pcm/"):].partition("?")
                arg = dict(kv.split("=", 1) for kv in q.split("&") if "=" in kv)
                sr = float(arg.get("sr", 44100.0))
                if "n" not in arg:
                    uploads[int(tid)] = (data, sr)
                else:                    # one piece of a chunked upload (samples off .. off + len/2 of n)
                    with lock:
                        buf = parts.setdefault(int(tid), [bytearray(2 * int(arg["n"])), 0])
                        o = 2 * int(arg["off"])
                        buf[0][o:o + len(data)] = data
                        buf[1] += len(data)
                        if buf[1] >= len(buf[0]):
                            uploads[int(tid)] = (bytes(parts.pop(int(tid))[0]), sr)
            self.send_response(204)
            self.end_headers()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}"


class Bundle:
    def __init__(self, root, app):
        self.root, self.app = root, app

    def page_html(self):
        tags = "".join(f'<script src="/dj/assets/{s}"></script>' for s in SCRIPTS)
        return f"<!DOCTYPE html><html><body><div id=result>RUNNING</div>{tags}<script src=\"/fast/offline.js\"></script></body></html>"

    def answer(self, path):
        """(status, content type, body) for a path of the page."""
        p = path.split("?")[0]
        if p in ("/", "/fast.html"):
            return 200, "text/html", self.page_html().encode()
        if p == "/fast/offline.js":
            return 200, "text/javascript", open(os.path.join(HERE, "offline.js"), "rb").read()
        if p.startswith("/dj/assets/"):
            f = os.path.join(self.app, "templates", "dj", os.path.basename(p))
            return (200, "text/javascript", open(f, "rb").read()) if os.path.exists(f) else (404, "text/plain", b"")
        if p.startswith("/api/stream/"):
            f = os.path.join(self.root, "audio", p.rsplit("/", 1)[1] + ".bin")
            return (200, "audio/mpeg", open(f, "rb").read()) if os.path.exists(f) else (404, "text/plain", b"")
        if p.startswith("/api/dj/tracks/"):
            f = os.path.join(self.root, "grids", p.rsplit("/", 1)[1] + ".json")
            return (200, "application/json", open(f, "rb").read()) if os.path.exists(f) else (404, "application/json", b"null")
        if p.startswith("/dj/hooks/"):
            rel = os.path.normpath(p[len("/dj/hooks/"):])
            f = os.path.join(self.root, "hooks", rel)
            if not rel.startswith("..") and os.path.isfile(f):
                return 200, "audio/ogg" if f.endswith(".opus") else "application/json", open(f, "rb").read()
            return 404, "text/plain", b""
        if p.startswith("/api/dj/"):
            return 204, "text/plain", b""
        return 404, "text/plain", b""


async def render_pair(browser, bundle, p, a, lagscope):
    out = os.path.join(a.out, "pairs", p["key"].replace(":", "-"))
    os.makedirs(out, exist_ok=True)
    acc = {"media": [], "seeks": [], "longtasks": [], "ticks": [], "events": [], "windows": [], "notes": [], "tickGaps": [],
           "ctx": [], "skips": [], "blocked": [], "net": {}, "console": [], "loads": [], "frames": [], "client": [], "plans": {}}
    taps = {}
    uploads = a.uploads
    ctx = await browser.new_context()
    page = await ctx.new_page()
    page.on("console", lambda m: acc["console"].append(m.text[:200]) if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: acc["console"].append("pageerror: " + str(e)[:200]))

    await page.add_init_script(open(os.path.join(a.app, "tests", "lagscope", "probe.js")).read())
    t_setup = time.time()
    await page.goto(a.origin + "/fast.html", wait_until="load")
    acc["timeOrigin"] = await page.evaluate("performance.timeOrigin")
    plan = pair_plan(p, a.lead)
    opts = {"seconds": seconds_for(plan, a.after), "after": a.after, "stepQuanta": a.step_quanta}
    t0 = time.time()
    t_setup = t0 - t_setup
    task = asyncio.ensure_future(page.evaluate("([p, o]) => window.__fast.run(p, o)", [plan, opts]))
    while not task.done():
        await asyncio.wait([task], timeout=2.0)
        merge(acc, taps, await page.evaluate("window.__lagscope.drain()"))
    res = task.result()
    merge(acc, taps, await page.evaluate("window.__lagscope.drain()"))
    wall = time.time() - t0
    acc["notes"] += [f"offline render: {res['simS']:.1f} s of sound in {res['wallS']:.1f} s, profile {res.get('profile')}"] + (res.get("notes") or [])
    if res.get("error"):
        acc["notes"].append("error: " + res["error"][:300])
    t_dec = time.time()
    # each mixed track as Chrome decodes it (lagscope's TRACK_JS): templates and solo levels
    ids = {tid for w in acc["windows"] for tid in (w.get("outTrack"), w.get("inTrack")) if tid is not None}
    ids |= {r[5] for r in acc.get("layerRows") or [] if r[5] is not None and r[3] in ("loop", "track")}
    acc["_tracks"] = {}
    cdir = os.path.join(a.out, "pcm")
    os.makedirs(cdir, exist_ok=True)
    for tid in sorted(ids):
        f = os.path.join(cdir, f"{tid}.json")
        if tid in uploads and not os.path.exists(f):     # the page's own decode of the track (offline.js keepTrack)
            data, sr = uploads.pop(tid)
            grid = json.load(open(os.path.join(a.bundle, "grids", f"{tid}.json")))
            put(f + ".pcm", data)
            put(f, json.dumps({"id": tid, "beats": grid.get("beats"), "bpm": grid.get("bpm"), "version": grid.get("analysis_version"), "sr": sr}).encode())
        if not os.path.exists(f):        # not decoded by the page (a layer read another way): lagscope's way
            try:
                meta = await page.evaluate(TRACK_JS, tid)
                data, _sr = uploads.pop(tid)
                put(f + ".pcm", data)
                put(f, json.dumps(meta).encode())
            except Exception as ex:
                acc["notes"].append(f"track {tid} not decoded: {str(ex)[:80]}")
                continue
        meta = json.load(open(f))
        acc["_tracks"][tid] = dict(meta, pcm=base64.b64encode(open(f + ".pcm", "rb").read()).decode())
    try:
        acc["hooks_manifest"] = await page.evaluate("fetch('/dj/hooks/manifest.json').then(r => r.ok ? r.text() : null).catch(() => null)")
    except Exception:
        pass
    t_dec = time.time() - t_dec
    await ctx.close()
    acc["play_seconds"] = round(res["simS"], 1)
    acc["args"] = {"base": "offline", "plan": p.get("text"), "label": p["key"], "transitions": 1, "keylock": True, "secure": True,
                   "notes": "", "strip_perform": False, "inject_dip": "", "replay": "tier1", "browser": "chromium-offline",
                   "visuals": False, "visuals_mode": "none", "throttle": ""}
    t_tr = time.time()
    lagscope.save(out, acc, taps)
    rep = lagscope.analyze_run(out)
    with open(os.path.join(out, "report.json"), "w") as f:
        json.dump(rep, f, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    t_an = time.time() - t_tr
    for name in ("taps.npz", "tracks.npz"):          # big; the report is what stays (KEEP_RAW=1 keeps them)
        if not a.keep_raw and os.path.exists(os.path.join(out, name)):
            os.remove(os.path.join(out, name))
    trs = rep["transitions"]
    r = {"key": p["key"], "set": p["set"], "n": p["n"], "technique": p["technique"], "out": p["out"], "in": p["in"],
         "realtime": p.get("realtime"), "sim_s": round(res["simS"], 1), "render_wall_s": round(res["wallS"], 1), "wall_s": round(time.time() - t0, 1),
         "times_s": {"page": round(t_setup, 1), "render": round(wall, 1), "decode": round(t_dec, 1), "analyze": round(t_an, 1)},
         "notes": acc["notes"][-6:], "error": res.get("error")}
    if trs:
        t = trs[0]
        r.update({k: t.get(k) for k in ("pass", "reasons", "kick_med_ms", "kick_max_ms", "drift_ms", "kick_method", "mix_step_db_max",
                                        "mix_step_db_min", "mix_bass_step_db_max", "mix_hole_beats", "hole_beats", "bass_clash_beats",
                                        "level_rule", "level_faults_mix", "beats_used")})
        r["clicks"] = len(t.get("clicks") or [])
        r["starved"] = len(t.get("starved") or [])
        r["master_gaps"] = len(t.get("master_gaps") or [])
        r["out_vs_belief_ms"] = ((t.get("deck_channels") or {}).get("post") or {}).get("out_vs_belief")
    else:
        r["pass"] = None
        r["reasons"] = ["no transition rendered"]
    with open(os.path.join(out, "result.json"), "w") as f:
        json.dump(r, f)
    return r


def cache_templates(lagscope, deckkicks, cache_dir):
    """lagscope.load_templates, but each track's kicktime template made once: kept in memory and on disk
    (cache_dir, keyed by the track, its beats and the code of kicktime.py + analysis.py), so the next run
    of the same library and grids reuses it. A template costs ~5 s of CPU per track."""
    import hashlib
    import pickle
    import numpy as np
    code = hashlib.sha1(b"".join(open(os.path.join(os.path.dirname(lagscope.KT.__file__), f), "rb").read()
                                 for f in ("kicktime.py", "analysis.py"))
                       + open(deckkicks.__file__, "rb").read()).hexdigest()[:12] if lagscope.KT else "none"
    keep = {}

    def load_templates(out):
        path = os.path.join(out, "tracks.npz")
        if lagscope.KT is None or not os.path.exists(path):
            return None
        z = np.load(path)
        tm = deckkicks.Templates(lagscope.KT)
        for k in z.files:
            if not k.startswith("pcm_"):
                continue
            tid = int(k[4:])
            beats = z[f"beats_{tid}"]
            key = f"{tid}-{code}-{int(z[f'sr_{tid}'][0])}-{hashlib.sha1(beats.tobytes()).hexdigest()[:10]}"
            f = os.path.join(cache_dir, key + ".pkl") if cache_dir else None
            if key not in keep and f and os.path.exists(f):
                try:
                    keep[key] = pickle.load(open(f, "rb"))
                except Exception:
                    pass
            if key in keep and len(keep[key]) == 3:
                tm.tpl[tid], tm.info[tid], tm.own[tid] = keep[key]
                continue
            try:
                tpl = lagscope.KT.track_template(z[k].astype(np.float64) / 32767.0, beats, float(z[f"sr_{tid}"][0]))
                # (deckkicks.Templates.add also fits the grid to the file for the report's info line: skipped, half the cost)
                tm.tpl[tid] = tpl
                tm.info[tid] = {"attack_ms": None if tpl is None else round(tpl["attack"] * 1000, 2), "grid_vs_own_file_ms": None, "grid_vs_own_file_iqr_ms": None}
                tm.own[tid] = deckkicks.own_hits(lagscope.KT, z[k].astype(np.float64) / 32767.0, beats, float(z[f"sr_{tid}"][0]), tpl)
                keep[key] = (tm.tpl[tid], tm.info[tid], tm.own[tid])
                if f:
                    with open(f + ".tmp", "wb") as fh:
                        pickle.dump(keep[key], fh)
                    os.replace(f + ".tmp", f)
            except Exception as ex:
                print(f"template for track {tid} failed: {ex}", flush=True)
        while len(keep) > 12:
            keep.pop(next(iter(keep)))
        return tm
    lagscope.load_templates = load_templates


async def run(a):
    from playwright.async_api import async_playwright
    sys.path.insert(0, os.path.join(a.app, "tests", "lagscope"))
    import deckkicks  # noqa: E402
    import lagscope  # noqa: E402
    lagscope.load_kicktime(a.app)
    if a.cache:
        os.makedirs(a.cache, exist_ok=True)
    cache_templates(lagscope, deckkicks, a.cache)
    pairs = json.load(open(os.path.join(a.bundle, "pairs.json")))
    if a.only:
        pairs = [p for p in pairs if p["key"] in a.only.split(",")]
    i, n = (int(x) for x in a.shard.split("/"))
    pairs = pairs[i::n]
    bundle = Bundle(a.bundle, a.app)
    a.uploads = {}
    a.origin = serve(bundle, a.uploads)
    results, cache = [], {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio",
                                                 "--disable-background-timer-throttling", "--disable-renderer-backgrounding"])
        for k, p in enumerate(pairs):
            if a.end_by_minute and a.end_by_minute <= time.localtime().tm_min:
                results.append({"key": p["key"], "set": p["set"], "n": p["n"], "technique": p["technique"], "pass": None,
                                "reasons": ["not rendered: the host's cool-down (:50-:00)"], "realtime": p.get("realtime")})
                continue
            try:
                r = await render_pair(browser, bundle, p, a, lagscope)
            except Exception as ex:
                r = {"key": p["key"], "set": p["set"], "n": p["n"], "technique": p["technique"], "pass": None,
                     "reasons": [f"render failed: {type(ex).__name__}: {str(ex)[:200]}"], "realtime": p.get("realtime")}
            results.append(r)
            print(f"  [{i}] {k + 1}/{len(pairs)} {p['key']} {p['technique']}: pass {r.get('pass')} {r.get('reasons')} "
                  f"(sim {r.get('sim_s')} s, render {r.get('render_wall_s')} s, {r.get('times_s')})", flush=True)
        await browser.close()
    with open(os.path.join(a.out, f"shard-{i}.json"), "w") as f:
        json.dump(results, f)


def markdown(results, wall=None):
    L = [f"# Tier 1: {len(results)} mixes rendered offline" + (f" in {wall:.0f} s" if wall else ""), "",
         "| mix | technique | pass | kick med/max ms | mix step dB | bass step dB | holes | clash | clicks | reasons | sim s / render s |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(results, key=lambda r: (r["set"], r["n"])):
        f = lambda v: "-" if v is None else v
        L.append(f"| {r['key']} | {r['technique']} | {f(r.get('pass'))} | {f(r.get('kick_med_ms'))}/{f(r.get('kick_max_ms'))} | "
                 f"{f(r.get('mix_step_db_min'))}..{f(r.get('mix_step_db_max'))} | {f(r.get('mix_bass_step_db_max'))} | {f(r.get('mix_hole_beats'))} | "
                 f"{f(r.get('bass_clash_beats'))} | {f(r.get('clicks'))} | {'; '.join(r.get('reasons') or [])[:160]} | {f(r.get('sim_s'))} / {f(r.get('render_wall_s'))} |")
    by = {}
    for r in results:
        by.setdefault(r["set"], []).append(r)
    L += ["", "| set | mixes | pass | fail | not measured |", "|---|---|---|---|---|"]
    for s, rs in sorted(by.items()):
        L.append(f"| {s} | {len(rs)} | {sum(1 for r in rs if r.get('pass'))} | {sum(1 for r in rs if r.get('pass') is False)} | {sum(1 for r in rs if r.get('pass') is None)} |")
    val = [r for r in results if r.get("realtime") and r.get("pass") is not None]
    if val:
        agree = sum(1 for r in val if bool(r["pass"]) == bool(r["realtime"]["pass"]))
        L += ["", f"## Against real time: {agree} of {len(val)} mixes agree on pass/fail", "",
              "| mix | technique | real time | tier 1 | real-time reasons | tier 1 reasons |", "|---|---|---|---|---|---|"]
        for r in sorted(val, key=lambda r: (r["set"], r["n"])):
            mark = "" if bool(r["pass"]) == bool(r["realtime"]["pass"]) else " **differs**"
            L.append(f"| {r['key']} | {r['technique']} | {r['realtime']['pass']} | {r['pass']}{mark} | {'; '.join(r['realtime'].get('reasons') or [])[:120]} | "
                     f"{'; '.join(r.get('reasons') or [])[:120]} |")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", default="")
    ap.add_argument("--app", default="/app")
    ap.add_argument("--out", required=True)
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--only", default="")
    ap.add_argument("--lead", type=float, default=10.0)
    ap.add_argument("--after", type=float, default=8.0)
    ap.add_argument("--step-quanta", type=int, default=6, help="render quanta (128 frames) between suspends")
    ap.add_argument("--keep-raw", action="store_true")
    ap.add_argument("--end-by-minute", type=int, default=0, help="start no pair from this minute of the hour (cool-down at :50)")
    ap.add_argument("--cache", default="", help="a directory kept between runs: kick templates per track")
    ap.add_argument("--merge", nargs="*", default=None)
    ap.add_argument("--wall", type=float, default=None)
    a = ap.parse_args()
    if a.merge is not None:
        res, seen = [], set()
        for d in a.merge:
            for f in sorted(os.listdir(d)):
                if f.startswith("shard-") and f.endswith(".json"):
                    for r in json.load(open(os.path.join(d, f))):
                        if r["key"] not in seen:
                            seen.add(r["key"]); res.append(r)
            pd = os.path.join(d, "pairs")      # a shard stopped early: its finished mixes are still there
            for k in sorted(os.listdir(pd)) if os.path.isdir(pd) else []:
                f = os.path.join(pd, k, "result.json")
                if os.path.exists(f):
                    r = json.load(open(f))
                    if r["key"] not in seen:
                        seen.add(r["key"]); res.append(r)
        with open(os.path.join(a.out, "tier1.json"), "w") as f:
            json.dump({"wall_s": a.wall, "mixes": res}, f)
        md = markdown(res, a.wall)
        with open(os.path.join(a.out, "tier1.md"), "w") as f:
            f.write(md)
        print(md)
        fails = sum(1 for r in res if r.get("pass") is False)
        unmeasured = sum(1 for r in res if r.get("pass") is None)
        sys.exit(1 if fails else (2 if unmeasured else 0))
    os.makedirs(a.out, exist_ok=True)
    asyncio.run(run(a))


if __name__ == "__main__":
    main()
