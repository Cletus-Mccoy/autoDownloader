"""Transition audit, the driver: plans sets on a running player, plays each
planned transition through the real engine in headless Chromium (tap.js),
saves the recordings and writes the report (analyze.py).

    python run_audit.py --base http://127.0.0.1:18123 --out /rec/run1 \
        --plan "techno warehouse 1 hour" --plan "deep house sunset" [--n 15] [--parallel 3]
    python run_audit.py --base ... --out ... --plan-file plan.json   # replay a saved plan exactly
    python run_audit.py --analyze-only --out /rec/run1               # re-measure saved recordings

One transition = a fresh page with its own engine: track A starts shortly
before its planned mix (enough for the pre-roll, the tempo glide and a loop's
bars), B follows as planned, recording stops `post` seconds after the mix.
"""

import argparse
import asyncio
import base64
import json
import os
import re
import sys
import time
import urllib.request

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import analyze  # noqa: E402

PRE_MEASURE = 12.0        # seconds of the outgoing track before the mix that get measured
PREROLL = 4.0             # the engine's pre-roll (dj_engine.js PREROLL)


def post_json(url, body, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Requested-With": "fetch"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def minutes_of(text):
    m = re.search(r"(\d+(?:\.\d+)?)\s*(h|hour|hours|uur)\b", text)
    if m:
        return max(10, min(240, int(float(m.group(1)) * 60)))
    m = re.search(r"(\d+)\s*(m|min|minutes)\b", text)
    return max(10, min(240, int(m.group(1)))) if m else 60


def lead_seconds(a):
    """How long before its mix track A starts: the pre-roll, the 4-bar tempo
    glide, a loop's bars plus one, and PRE_MEASURE of steady playing."""
    bar = 240.0 / float(a.get("bpm") or 120)
    tr = a.get("transition") or {}
    loop = int(tr.get("loop_bars") or 0)
    return max(PRE_MEASURE + PREROLL + 6.0, (loop + 1 + 4) * bar + PREROLL + 4.0, PRE_MEASURE + 4 * bar + 2.0)


def jobs_from_plan(plan, n, label):
    tracks = plan.get("tracks") or []
    out = []
    for i in range(len(tracks) - 1):
        a, b = dict(tracks[i]), dict(tracks[i + 1])
        if not a.get("transition"):
            continue
        a["play_from"] = round(max(float(a.get("play_from") or 0), float(a["mix_out"]) - lead_seconds(a)), 3)
        out.append({"id": f"{label}-{i:02d}", "plan": label, "index": i, "plan_text": plan.get("_text", ""),
                    "A": a, "B": b, "planned": {"technique": a["transition"].get("technique"),
                                                "bars": a["transition"].get("bars"),
                                                "tempo": a["transition"].get("tempo"),
                                                "mix_out": tracks[i]["mix_out"], "play_from_in": b.get("play_from"),
                                                "loop_bars": a["transition"].get("loop_bars"),
                                                "key_ok": a["transition"].get("key_ok"),
                                                "explore": a["transition"].get("explore"),
                                                "fx": a["transition"].get("fx")}})
    return out[:n] if n else out


# Self-test: made-up tracks with a known beat and a known analysis error (tap.js
# synthTrack). Expected beat offset of B against A = shift A - shift B (the
# engine lines up the grids, the sound sits -shift from its grid).
SELFTEST = [
    # id, technique, bars, bpm A, bpm B, tempo, shift A ms, shift B ms, B entry bars, extras
    ("s1-blend-exact", "blend", 16, 124, 124, 124, 0, 0, 8, {}),
    ("s2-blend-B15", "blend", 16, 124, 124, 124, 0, -15, 8, {}),
    ("s3-bassswap-stretch30", "bass_swap", 8, 124, 120, 122, 10, -20, 8, {}),
    ("s4-echo-acid-25", "echo_out", 4, 128, 128, 128, 0, 25, 8, {"acid": True}),
    ("s5-cut-coldstart", "cut", 1, 126, 126, 126, 0, 0, 0, {}),
    ("s6-quiet-intro", "bass_swap", 8, 124, 124, 124, 0, 0, 8, {"silentBars": 20}),
    # s3 again without key lock (vinyl style: pitch follows tempo, no time-stretch in the browser)
    ("s7-bassswap-stretch30-vinyl", "bass_swap", 8, 124, 120, 122, 10, -20, 8, {"keyLock": False}),
    # only the outgoing deck stretched (an echo out runs at the incoming's tempo): with and without key lock
    ("s8-echo-outgoing-stretched", "echo_out", 4, 124, 120, 120, 0, 0, 8, {}),
    ("s9-echo-outgoing-stretched-vinyl", "echo_out", 4, 124, 120, 120, 0, 0, 8, {"keyLock": False}),
    ("s10-blend-outgoing-stretched", "blend", 8, 126, 120, 120, 0, 0, 8, {}),
]


def selftest_jobs():
    jobs = []
    for k, (sid, tech, bars, ba, bb, tempo, sa, sb, entry_bars, extra) in enumerate(SELFTEST):
        bar_a, bar_b = 240.0 / ba, 240.0 / bb
        mix_out = 64 * bar_a
        a = {"track_id": 990001 + 2 * k, "title": sid + " A", "artist": "selftest", "bpm": ba, "camelot": "8A",
             "play_from": 0.0, "mix_out": round(mix_out, 4),
             "transition": {"technique": tech, "bars": bars, "tempo": tempo, "key_ok": True, "explore": False}}
        b = {"track_id": 990002 + 2 * k, "title": sid + " B", "artist": "selftest", "bpm": bb, "camelot": "8A",
             "play_from": round(entry_bars * bar_b, 4), "mix_out": round(entry_bars * bar_b + 48 * bar_b, 4), "transition": None}
        a["play_from"] = round(max(0.0, mix_out - lead_seconds(a)), 3)
        spec_a = {"bpm": ba, "gridShiftMs": sa, "seed": 3 + k, "acid": bool(extra.get("acid"))}
        spec_b = {"bpm": bb, "gridShiftMs": sb, "seed": 101 + k, "acid": bool(extra.get("acid")),
                  "silentBars": extra.get("silentBars", 0)}
        jobs.append({"id": sid, "plan": "selftest", "index": k, "plan_text": "self-test", "A": a, "B": b,
                     "keyLock": extra.get("keyLock", True),
                     "synth": {"A": spec_a, "B": spec_b},
                     "expect": {"lag_ms": sa - sb, "grid_err_A_ms": -sa, "grid_err_B_ms": -sb,
                                "near_silence": bool(extra.get("silentBars"))},
                     "planned": {"technique": tech, "bars": bars, "tempo": tempo, "mix_out": a["mix_out"],
                                 "play_from_in": b["play_from"], "loop_bars": None, "key_ok": True, "explore": False, "fx": None}})
    return jobs


def save_recording(job, res, rec_dir):
    arrays = {}
    for name, tp in (res.pop("taps") or {}).items():
        if not tp:
            continue
        pcm = np.frombuffer(base64.b64decode(tp.pop("b64")), dtype=np.int16)
        arrays[name] = pcm
        res.setdefault("tap_meta", {})[name] = tp
    np.savez_compressed(os.path.join(rec_dir, job["id"] + ".npz"), **arrays)
    res["job"] = job
    with open(os.path.join(rec_dir, job["id"] + ".json"), "w") as f:
        json.dump(res, f)


async def play_all(base, jobs, rec_dir, parallel, post):
    from playwright.async_api import async_playwright
    tap_js = open(os.path.join(HERE, "tap.js")).read()
    queue = asyncio.Queue()
    for j in jobs:
        queue.put_nowait(j)

    async with async_playwright() as p:
        browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio",
                                                "--disable-background-timer-throttling",
                                                "--disable-renderer-backgrounding",
                                                "--disable-backgrounding-occluded-windows"])

        async def worker(k):
            while not queue.empty():
                job = queue.get_nowait()
                t0 = time.time()
                ctx = await browser.new_context()
                page = await ctx.new_page()
                errs = []
                page.on("pageerror", lambda e: errs.append(str(e)))
                try:
                    await page.goto(base + "/", wait_until="load", timeout=60000)
                    await page.add_script_tag(content=tap_js)
                    # the page has its own timeout; this one catches a page that hangs outright
                    res = await asyncio.wait_for(page.evaluate(
                        "([a, b, o]) => window.DJAudit.run(a, b, o)",
                        [job["A"], job["B"], {"post": post, "timeout": 300, "synth": job.get("synth"),
                                              "keyLock": job.get("keyLock", True)}]), timeout=420)
                    res["page_errors"] = errs[:10]
                    res["wall_seconds"] = round(time.time() - t0, 1)
                    save_recording(job, res, rec_dir)
                    print(f"[w{k}] {job['id']} {job['planned']['technique']} done in {res['wall_seconds']} s"
                          f"{' errors: ' + ', '.join(res['errors']) if res['errors'] else ''}", flush=True)
                except Exception as e:      # one broken transition must not stop the run
                    print(f"[w{k}] {job['id']} FAILED: {e}", flush=True)
                    with open(os.path.join(rec_dir, job["id"] + ".failed"), "w") as f:
                        f.write(str(e) + "\n" + "\n".join(errs))
                finally:
                    await ctx.close()

        await asyncio.gather(*(worker(k) for k in range(parallel)))
        await browser.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8080")
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", action="append", default=[], help="a set description; repeat for more")
    ap.add_argument("--plan-file", action="append", default=[], help="a saved plan JSON to replay exactly")
    ap.add_argument("--plan-list", help="a text file, one set description per line")
    ap.add_argument("--n", type=int, default=0, help="transitions per plan (0 = all)")
    ap.add_argument("--parallel", type=int, default=3)
    ap.add_argument("--post", type=float, default=12.0)
    ap.add_argument("--label", default="")
    ap.add_argument("--analyze-only", action="store_true")
    ap.add_argument("--selftest", action="store_true", help="also play the made-up tracks with known errors")
    a = ap.parse_args()
    rec_dir = os.path.join(a.out, "rec")
    os.makedirs(rec_dir, exist_ok=True)
    started = time.time()
    if a.plan_list:
        with open(a.plan_list) as f:
            a.plan += [ln.strip() for ln in f if ln.strip()]
    if not a.analyze_only:
        plans = []
        for k, text in enumerate(a.plan):
            plan = post_json(a.base + "/api/dj/plan", {"text": text, "minutes": minutes_of(text)})
            plan["_text"] = text
            plans.append((f"p{k + 1}", plan))
        for k, path in enumerate(a.plan_file):
            with open(path) as f:
                plan = json.load(f)
            plan.setdefault("_text", plan.get("_text") or os.path.basename(path))
            plans.append((f"f{k + 1}", plan))
        jobs = []
        for label, plan in plans:
            with open(os.path.join(a.out, f"plan-{label}.json"), "w") as f:
                json.dump(plan, f, indent=1)
            jobs += jobs_from_plan(plan, a.n, label)
        if a.selftest:
            jobs = selftest_jobs() + jobs
        print(f"{len(jobs)} transitions from {len(plans)} plan(s){' + self-test' if a.selftest else ''}, "
              f"{a.parallel} at a time", flush=True)
        asyncio.run(play_all(a.base, jobs, rec_dir, a.parallel, a.post))
    play_seconds = time.time() - started
    old_run = {}
    if a.analyze_only:          # keep what the playing run knew (its time, its plans)
        try:
            with open(os.path.join(a.out, "report.json")) as f:
                old_run = json.load(f).get("run") or {}
        except (OSError, ValueError):
            old_run = {}
        if not old_run.get("plans"):
            import glob as _glob
            old_run["plans"] = [json.load(open(p)).get("_text", "") for p in sorted(_glob.glob(os.path.join(a.out, "plan-*.json")))]
    report = analyze.analyze_dir(rec_dir, label=a.label)
    report["run"] = {"play_seconds": round(play_seconds, 1), "parallel": a.parallel, "label": a.label,
                     "plans": a.plan + a.plan_file}
    if a.analyze_only:
        report["run"].update({k: v for k, v in old_run.items() if k in ("play_seconds", "parallel", "plans") and v})
    with open(os.path.join(a.out, "report.json"), "w") as f:
        json.dump(report, f, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    with open(os.path.join(a.out, "report.md"), "w") as f:
        f.write(analyze.markdown(report))
    print(f"report: {os.path.join(a.out, 'report.md')} ({len(report['transitions'])} transitions, "
          f"{play_seconds:.0f} s)", flush=True)


if __name__ == "__main__":
    main()
