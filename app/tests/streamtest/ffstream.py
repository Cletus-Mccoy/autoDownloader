"""streamtest driver (test only): a real Resident DJ set in headless Firefox, as the listener plays it.

Runs inside a throwaway container (see streamtest.sh): Firefox with a pulseaudio null sink (a real-time
audio clock), the player at --base (plain http to an address, as the listener's: no secure context, unless the
base is http://127.0.0.1). The link is slowed outside, by tc netem on the player's container.
Counts the page's own sound-health events (starve, gap: caught from POST /api/dj/events, not stored),
main-thread stalls, lasting audio-clock steps, stream fetch and decode times, and the Firefox memory.
"""
import argparse
import asyncio
import json
import os
import statistics
import time

from playwright.async_api import async_playwright


def ff_rss():
    """MB resident per Firefox process (the biggest content process = the tab)."""
    out = []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace")
            if "firefox" not in cmd:
                continue
            for line in open(f"/proc/{pid}/status"):
                if line.startswith("VmRSS:"):
                    out.append((int(line.split()[1]) // 1024, "tab" if "-isForBrowser" in cmd or "tab" in cmd else "other"))
        except OSError:
            pass
    return out


def steps(ots, min_ms=20):
    """Lasting steps of (wall - audio clock): the output went silent for that long. Median of 2 s before vs after."""
    pts = [(t, d) for t, d, _, playing in ots if playing]
    found, i = [], 0
    while i < len(pts):
        t, _ = pts[i]
        before = [d for tt, d in pts if t - 2000 <= tt < t]
        after = [d for tt, d in pts if t <= tt < t + 2000]
        if len(before) >= 4 and len(after) >= 4:
            jump = statistics.median(after) - statistics.median(before)
            if jump > min_ms:
                found.append({"t": round(t / 1000, 2), "ms": round(jump)})
                while i < len(pts) and pts[i][0] < t + 2000:
                    i += 1
                continue
        i += 1
    return found


async def main(a):
    acc = {"events": [], "marks": [], "stalls": [], "slips": [], "ots": [], "fetches": [], "decodes": [], "notes": [], "rss": [], "args": vars(a)}
    probe = open(os.path.join(os.path.dirname(__file__), "probe.js")).read()
    async with async_playwright() as p:
        b = await p.firefox.launch(firefox_user_prefs={"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0})
        ctx = await b.new_context(viewport={"width": 1400, "height": 900})
        page = await ctx.new_page()
        await page.add_init_script(probe)
        await page.add_init_script("try { localStorage.setItem('dj-visual-v1', JSON.stringify({ closed: true })); } catch (e) {}")

        async def events(route):
            if route.request.method == "POST":
                try:
                    acc["events"].append(dict(json.loads(route.request.post_data or "{}"), wall=time.time()))
                except ValueError:
                    pass
                await route.fulfill(status=204, body="")
            else:
                await route.continue_()
        await page.route("**/api/dj/events*", events)
        page.on("pageerror", lambda e: acc["notes"].append("pageerror: " + str(e)[:200]))
        await page.goto(a.base + "/", wait_until="load", timeout=120000)
        acc["secure"] = await page.evaluate("window.isSecureContext")
        acc["timeOrigin"] = await page.evaluate("performance.timeOrigin")
        await page.click('button.nav-btn[data-view="dj"]')
        t0 = time.time()
        if a.control:      # the host's own noise: a plain oscillator, no DJ
            await page.evaluate("""() => { const ctx = new AudioContext(); const o = ctx.createOscillator(), g = ctx.createGain(); g.gain.value = 0.01;
                o.connect(g).connect(ctx.destination); o.start(); window.__st.engine = { ctx, mode: 'playing', paused: false }; }""")
        else:
            await page.fill("#dj-text", a.plan)
            await page.fill("#dj-minutes", str(a.minutes))
            await page.click("#dj-start")
        while time.time() - t0 < a.seconds:
            await asyncio.sleep(2)
            d = await page.evaluate("window.__st.drain()")
            for k in ("stalls", "slips", "ots", "fetches", "decodes", "notes", "marks"):
                acc[k].extend(d.get(k) or [])
            if int(time.time() - t0) % 10 < 2:
                acc["rss"].append([round(time.time() - t0), ff_rss()])
        acc["kind"] = await page.evaluate("(() => { const e = window.__st.engine; return e && e.decks && e.decks[0] && e.decks[0].el.constructor.name; })()")
        acc["loader"] = await page.evaluate("(() => { const e = window.__st.engine; return e && e.loader ? e.loader.stats : null; })()")
        acc["warning"] = await page.evaluate("(() => { const e = window.__st.engine; return e && e.warning || ''; })()")
        await b.close()

    ev = acc["events"]
    starve = [e for e in ev if e.get("type") == "starve"]
    gap = [e for e in ev if e.get("type") == "gap"]
    tabs = [max((r for r, k in rows), default=0) for _, rows in acc["rss"]]
    tot = [sum(r for r, k in rows) for _, rows in acc["rss"]]
    loads = [f for f in acc["fetches"] if f.get("t1") is not None and "/api/stream/" in f["url"] and not f.get("range")]
    big = [s for s in acc["stalls"] if s["ms"] >= 100]
    summary = {
        "label": a.label, "secure": acc["secure"], "deck_kind": acc["kind"], "warning": acc["warning"][:120],
        "transitions": sum(1 for e in ev if e.get("type") == "transition_end"),
        "starve": len(starve), "starve_ms": [e.get("value") for e in starve],
        "gap": len(gap), "gap_ms": [e.get("value") for e in gap],
        "stalls_100ms": len(big), "stall_max_ms": max((s["ms"] for s in acc["stalls"]), default=0),
        "stalls": [f"{round(s['t'] / 1000, 1)}s {s['ms']}ms {s['what']}" for s in big][:30],
        "clock_steps": steps(acc["ots"]),
        "loads": [{"url": f["url"], "MB": round((f.get("bytes") or 0) / 1e6, 1), "s": round((f["t1"] - f["t0"]) / 1000, 1),
                   "at": round(f["t0"] / 1000, 1)} for f in loads],
        "decode_ms": [round(d["t1"] - d["t0"]) for d in acc["decodes"]],
        "tab_mb_max": max(tabs, default=0), "firefox_mb_max": max(tot, default=0),
        "notes": acc["notes"][:10],
        "loader": acc.get("loader"),
        "events": [f"{round(e['wall'] - t0)}s {e.get('type')} {e.get('track_id')}->{e.get('next_track_id')} {e.get('technique') or ''} {e.get('value') or ''}"
                   for e in ev if e.get("type") not in ("volume",)],
    }
    os.makedirs(a.out, exist_ok=True)
    json.dump(acc, open(os.path.join(a.out, "raw.json"), "w"))
    json.dump(summary, open(os.path.join(a.out, "summary.json"), "w"), indent=1)
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--plan", default="techno warehouse 1 hour")
    ap.add_argument("--minutes", type=int, default=60)
    ap.add_argument("--seconds", type=float, default=600)
    ap.add_argument("--label", default="")
    ap.add_argument("--control", action="store_true")
    ap.add_argument("--out", default="/out")
    args = ap.parse_args()
    asyncio.run(asyncio.wait_for(main(args), args.seconds + 240))
