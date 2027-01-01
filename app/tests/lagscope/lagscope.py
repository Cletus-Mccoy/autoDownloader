"""lagscope: what a listener of the Resident DJ hears, measured on a running
player (the real page, its visuals and its network path), not on a test bench.

    python lagscope.py --base http://127.0.0.1:8099 --out /out/run1 \
        --plan "techno warehouse 1 hour" --transitions 8 [--throttle 20,30] [--no-visuals]
    python lagscope.py --analyze-only --out /out/run1

It opens the player in headless Chromium (muted), starts a set from the
Resident DJ form, and presses Skip after a few seconds of steady play, so a
transition comes every ~25 s. The page's learning posts (/api/dj/event*,
/api/dj/notes*) are blocked: a measuring run never teaches the learner.
probe.js records media events, seeks, long tasks, the engine's beliefs and
the decks' raw sound; the network (MP3 range requests) comes from CDP.

Per transition it reports from the SOUND: the kick offset between the decks
on every beat both are heard (median, max, share over 10 ms = flam), drift
over the mix, stalls (waiting/stalled events), starved audio (digital zero
inside loud audio while the deck is heard), gaps in the master, clicks, long
tasks and the HTTP timing of the stream requests. The acceptance numbers:
median and max heard kick offset, drift, stall count.
"""

import argparse
import asyncio
import base64
import json
import os
import sys
import time

import numpy as np
from scipy import signal

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.path.join(HERE, "..", "audit"), "/audit"):
    if os.path.exists(os.path.join(p, "analyze.py")):
        sys.path.insert(0, p)
        break
import analyze  # noqa: E402  (the audit's measurements: onset envelopes, sound_beats, clicks)
import deckkicks  # noqa: E402  (per-deck channels + each track's own template)
import perform_measures  # noqa: E402  (B9: layer lock, effects, clipping, the plan's performance)

PREROLL = 4.0
BLOCK = ("/api/dj/event", "/api/dj/notes")


# ── playing ────────────────────────────────────────────────────────────────
async def forward_local(base):
    """Listen on 127.0.0.1 (a free port) and pipe every connection to `base`'s host:port."""
    from urllib.parse import urlparse
    u = urlparse(base)
    host, port = u.hostname, u.port or 80

    async def pipe(r, w):
        try:
            while True:
                b = await r.read(65536)
                if not b:
                    break
                w.write(b)
                await w.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            try:
                w.close()
            except Exception:
                pass

    async def handle(cr, cw):
        try:
            ur, uw = await asyncio.open_connection(host, port)
        except OSError:
            cw.close()
            return
        asyncio.ensure_future(pipe(cr, uw))
        asyncio.ensure_future(pipe(ur, cw))

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return f"http://127.0.0.1:{srv.sockets[0].getsockname()[1]}"


def firefox_procs():
    """Firefox's processes in this container: CPU seconds per process (proc_cpu, as Chrome's process list gives it)
    and resident MB by kind (rss_by_type_mb; content processes with "tab" = renderer, as Chrome's tab)."""
    cpu, by = {}, {}
    tck = os.sysconf("SC_CLK_TCK")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            if not cmd or b"firefox" not in cmd[0]:
                continue
            if b"-contentproc" in cmd:
                kind = next((c.decode() for c in reversed(cmd) if c in (b"tab", b"rdd", b"socket", b"utility", b"gpu", b"gmplugin", b"forkserver")), "content")
                kind = "renderer" if kind == "tab" else kind
            else:
                kind = "browser"
            st = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
            cpu[f"{kind}-{pid}"] = (int(st[11]) + int(st[12])) / tck
            pages = int(open(f"/proc/{pid}/statm").read().split()[1])
            by[kind] = by.get(kind, 0) + pages * os.sysconf("SC_PAGE_SIZE") // 2**20
        except (OSError, ValueError, IndexError):
            continue
    return {"proc_cpu": cpu, "rss_by_type_mb": by, "rss_mb": dict(by, total=sum(by.values()))}


def chrome_rss():
    """Resident memory (MB) of the browser's processes in this container, by kind (renderer, gpu, ...):
    the decoded tracks of the stretch decks live outside the JS heap, so this is the real client memory."""
    out = {}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            cmd = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
            # children of the zygote start as /proc/self/exe: count every process with a chrome --type too
            if not cmd or (b"chrom" not in cmd[0] and not any(c.startswith(b"--type=") for c in cmd)):
                continue
            kind = next((c.split(b"=", 1)[1].decode() for c in cmd if c.startswith(b"--type=")), "browser")
            rss = next(int(ln.split()[1]) for ln in open(f"/proc/{pid}/status") if ln.startswith("VmRSS:"))
            out[kind] = out.get(kind, 0) + rss // 1024
        except (OSError, StopIteration, ValueError):
            continue
    out["total"] = sum(out.values())
    return out


async def ev(page, js, arg=None, timeout=30):
    """page.evaluate with a timeout: a stuck page must fail loudly, not hang the run."""
    try:
        return await asyncio.wait_for(page.evaluate(js, arg) if arg is not None else page.evaluate(js), timeout)
    except asyncio.TimeoutError:
        raise RuntimeError(f"page did not answer in {timeout} s: {js[:60]}")


async def play(a):
    from playwright.async_api import async_playwright
    probe = open(os.path.join(HERE, "probe.js")).read()
    acc = {"media": [], "seeks": [], "longtasks": [], "ticks": [], "events": [], "windows": [], "notes": [], "tickGaps": [],
           "ctx": [], "skips": [], "blocked": [], "net": {}, "console": [], "loads": [], "frames": [], "client": [], "plans": {}}
    taps = {}
    async with async_playwright() as p:
        if a.secure:
            # a secure context (AudioWorklet on, as https would give): the page through a local forwarder,
            # http://127.0.0.1 counts as secure. Local to this container/host only.
            a.base = await forward_local(a.base)
            acc["notes"].append("secure via local forward " + a.base)
        ff = a.browser == "firefox"
        if ff:      # the listener's browser: autoplay on, output muted; no CDP (network, heap and process data come from elsewhere)
            browser = await p.firefox.launch(firefox_user_prefs={"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0,
                                                                 "media.volume_scale": "0.0", "dom.timeout.enable_budget_timer_throttling": False})
        else:
            browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio",
                                                    "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                                                    "--disable-backgrounding-occluded-windows"])
        acc["notes"].append(f"browser {a.browser} {browser.version}")
        ctx = await browser.new_context(viewport={"width": 1400, "height": 900})
        page = await ctx.new_page()
        if a.strip_perform:   # the 2-deck baseline: plans without effects, layers, key shifts and jumps
            await page.add_init_script("window.__lagscopeStrip = true;")
        if a.inject_dip:      # TEST ONLY: a known level fault in each mix (value,beats,at)
            v, nb, at = (float(x) for x in a.inject_dip.split(","))
            await page.add_init_script(f"window.__lagscopeInject = {{ value: {v}, beats: {nb}, at: {at} }};")
        await page.add_init_script(probe)

        async def block(route):
            acc["blocked"].append([route.request.method, route.request.url.split("/api/")[-1][:40], time.time()])
            await route.fulfill(status=204, body="")

        for pat in BLOCK:
            await page.route(f"**{pat}*", lambda route: block(route) if route.request.method == "POST" else route.continue_())
        page.on("console", lambda m: acc["console"].append(m.text[:200]) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: acc["console"].append("pageerror: " + str(e)[:200]))

        cdp = None if ff else await ctx.new_cdp_session(page)
        if cdp is not None:
            await cdp.send("Network.enable")
        if a.throttle and cdp is not None:
            lat, mbit = (float(x) for x in a.throttle.split(","))
            await cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": lat,
                                                                "downloadThroughput": mbit * 1e6 / 8, "uploadThroughput": mbit * 1e6 / 8})
        net = acc["net"]

        def on_req(e):
            u = e["request"]["url"]
            if "/api/dj/plan" in u and e["request"]["method"] == "POST":
                acc["plans"][e["requestId"]] = {"ts": e["timestamp"]}
                return
            if "/api/stream/" not in u:
                return
            net[e["requestId"]] = {"track": int(u.split("/api/stream/")[1].split("?")[0]), "range": e["request"]["headers"].get("Range", ""),
                                   "wall": e["wallTime"], "ts": e["timestamp"], "bytes": 0, "chunks": []}

        def on_resp(e):
            if e["requestId"] in acc["plans"]:
                tm = e["response"].get("timing") or {}
                acc["plans"][e["requestId"]].update({"status": e["response"]["status"], "ms": round(tm.get("receiveHeadersEnd", 0) - tm.get("sendEnd", 0), 1)})
                return
            r = net.get(e["requestId"])
            if r is None:
                return
            tm = e["response"].get("timing") or {}
            r.update({"status": e["response"]["status"], "content_range": e["response"]["headers"].get("Content-Range", e["response"]["headers"].get("content-range", "")),
                      "ttfb_ms": round(tm["receiveHeadersEnd"], 1) if tm.get("receiveHeadersEnd") is not None else None,
                      "send_ms": tm.get("sendStart"), "resp_ts": e["timestamp"]})

        def on_data(e):
            r = net.get(e["requestId"])
            if r is not None:
                r["bytes"] += e.get("dataLength", 0)
                r["chunks"].append([round(e["timestamp"] - r["ts"], 3), e.get("dataLength", 0)])

        def on_end(e, failed=False):
            if failed and e["requestId"] in acc["plans"]:
                acc["plans"][e["requestId"]]["failed"] = e.get("errorText", "failed")
            r = net.get(e["requestId"])
            if r is not None:
                r["end_ts"] = e["timestamp"]
                if failed:
                    r["failed"] = e.get("errorText", "failed") + (" (canceled)" if e.get("canceled") else "")

        if cdp is not None:
            cdp.on("Network.requestWillBeSent", on_req)
            cdp.on("Network.responseReceived", on_resp)
            cdp.on("Network.dataReceived", on_data)
            cdp.on("Network.loadingFinished", on_end)
            cdp.on("Network.loadingFailed", lambda e: on_end(e, True))

        if a.visuals_mode == "none":      # older builds open the visuals by themselves; they remember "closed"
            await page.add_init_script("try { localStorage.setItem('dj-visual-v1', JSON.stringify({ closed: true })); } catch (e) {}")
        bcdp = None
        if cdp is not None:
            await cdp.send("Performance.enable")
            bcdp = await browser.new_browser_cdp_session()
        for attempt in range(3):          # a network change on the host (a container starting) can abort the load
            try:
                await page.goto(a.base + "/", wait_until="load", timeout=60000)
                break
            except Exception as ex:
                if attempt == 2:
                    raise
                acc["notes"].append(f"page load failed, again: {str(ex)[:80]}")
                await asyncio.sleep(3)
        acc["timeOrigin"] = await page.evaluate("performance.timeOrigin")
        await page.click('button.nav-btn[data-view="dj"]')
        if not a.keylock:
            await page.evaluate("() => { const c = document.getElementById('dj-keylock'); c.checked = false; c.dispatchEvent(new Event('change')); }")
        replay = load_replay(a) if a.replay else None
        if replay:
            # the view's own engine, unlocked as a click would; each pair = one tiny plan (A just before its mix, then B)
            await page.wait_for_function("window.__lagscope && window.__lagscope.engine", timeout=30000)
            await ev(page, "window.__lagscope.engine.unlock()")
        else:
            await page.fill("#dj-text", a.plan)
            if a.minutes:
                await page.fill("#dj-minutes", str(a.minutes))
            acc["start_click_wall"] = await page.evaluate("performance.now()")
            await page.click("#dj-start")
        t_start = time.time()
        start_tries = [1, time.time()]

        async def retry_start(why):
            """The plan request can die (net::ERR_NETWORK_CHANGED when a container starts on the host):
            press Start again, up to 3 times, instead of giving up on the run."""
            if start_tries[0] >= 3:
                return False
            start_tries[0] += 1
            start_tries[1] = time.time()
            acc["notes"].append(f"start again (try {start_tries[0]}): {why}")
            print(f"  start again (try {start_tries[0]}): {why}", flush=True)
            try:
                await ev(page, "window.__lagscope.engine && window.__lagscope.engine.stop(true)")
            except Exception:
                pass
            try:
                await page.fill("#dj-text", a.plan, timeout=10000)
                await page.click("#dj-start", timeout=10000)
            except Exception as ex:           # still busy: try again on the next round, do not end the run
                acc["notes"].append(f"start again failed: {str(ex)[:60]}")
            return True

        async def open_views():
            """The client load cases: the visuals window on a look, the decks view (both only read the engine)."""
            await asyncio.sleep(3)
            if a.visuals_mode != "none":
                await ev(page, """m => { const w = document.getElementById('dj-vis');
                    if (!w || w.classList.contains('hidden')) document.getElementById('dj-visuals').click();
                    setTimeout(() => { const b = document.querySelector(`#dj-vis [data-look="${m}"]`); if (b) b.click(); }, 300); }""", a.visuals_mode)
            if a.decks_view:
                await ev(page, "() => { const d = document.getElementById('dj-decks'); if (!d || d.classList.contains('hidden')) document.getElementById('dj-decks-btn').click(); }")
            acc["notes"].append(f"views: visuals {a.visuals_mode}, decks view {'on' if a.decks_view else 'off'}")

        last_metrics = [0.0]

        async def metrics():
            """Every 5 s: the page's CPU and heap (CDP Performance) and each browser process's CPU time."""
            if time.time() - last_metrics[0] < 5:
                return
            last_metrics[0] = time.time()
            if cdp is None:     # Firefox: CPU time and memory of its processes from /proc
                row = {"wall": time.time()}
                row.update(firefox_procs())
                acc["client"].append(row)
                return
            try:
                m = {x["name"]: x["value"] for x in (await asyncio.wait_for(cdp.send("Performance.getMetrics"), 10))["metrics"]}
                row = {"wall": time.time(), "heap_used": m.get("JSHeapUsedSize"), "heap_total": m.get("JSHeapTotalSize"),
                       "task_s": m.get("TaskDuration"), "script_s": m.get("ScriptDuration"), "layout_s": m.get("LayoutDuration"),
                       "nodes": m.get("Nodes")}
                try:
                    pi = await asyncio.wait_for(bcdp.send("SystemInfo.getProcessInfo"), 10)
                    row["proc_cpu"] = {f"{p['type']}-{p['id']}": p["cpuTime"] for p in pi["processInfo"]}
                except Exception as e:      # not every build has it
                    row["proc_err"] = str(e)[:80]
                row["rss_mb"] = chrome_rss()
                # the same by Chrome's own process list (renderers may not show as chrome in /proc cmdline)
                by = {}
                for k in row.get("proc_cpu") or {}:
                    kind, pid = k.rsplit("-", 1)
                    try:
                        pages = int(open(f"/proc/{pid}/statm").read().split()[1])
                        by[kind] = by.get(kind, 0) + pages * os.sysconf("SC_PAGE_SIZE") // 2**20
                    except (OSError, ValueError, IndexError):
                        by["unreadable"] = by.get("unreadable", 0) + 1
                if by:
                    row["rss_by_type_mb"] = by
                acc["client"].append(row)
            except Exception as e:
                acc["notes"].append("metrics failed: " + str(e)[:80])

        def merge(d):
            for k in ("media", "seeks", "longtasks", "ticks", "events", "windows", "notes", "tickGaps", "loads", "plansSeen", "pitch", "layerRows"):
                acc.setdefault(k, []).extend(d.get(k) or [])
            if d.get("fx") is not None:
                acc["fx"] = d["fx"]
            for k, v in (d.get("peaks") or {}).items():
                acc.setdefault("peaks", {}).setdefault(k, []).extend(v)
            if d.get("perf"):
                acc["perf_last"] = d["perf"]
                acc.setdefault("rack_tick_ms", []).extend((d["perf"].get("rackTick") or [])[-50:])
            if d.get("wall") is not None:
                acc["frames"].append([d["wall"], d.get("frames"), (d.get("heap") or [None])[0]])
            if d.get("firstSoundWall") is not None:
                acc["first_sound_wall"] = d["firstSoundWall"]
            if d.get("ctx"):
                acc["ctx"].append(d["ctx"])
            acc.setdefault("injected", []).extend(d.get("injected") or [])
            for name, chunks in (d.get("taps") or {}).items():
                taps.setdefault(name, []).extend(chunks)

        ends, last_end_wall, last_skip = 0, time.time(), 0.0
        state = {}
        if not replay:
            await open_views()
        if replay:
            await open_views()
            for k, pl in enumerate(replay):
                print(f"  pair {k + 1}/{len(replay)} {pl['tracks'][0]['track_id']}->{pl['tracks'][1]['track_id']} starting", flush=True)
                await ev(page, "p => { const e = window.__lagscope.engine; e.stop(true); e.start(p).catch(err => window.__lagscope.notes.push('start failed: ' + err)); }", pl)
                acc["replay_pairs"] = acc.get("replay_pairs", []) + [[pl["tracks"][0]["track_id"], pl["tracks"][1]["track_id"]]]
                t_pair, done_at = time.time(), None
                while time.time() - t_pair < 150:
                    await asyncio.sleep(1.0)
                    d = await ev(page, "window.__lagscope.drain()")
                    merge(d)
                    await metrics()
                    for n in d.get("notes") or []:
                        print("  note:", n, flush=True)
                    if any("start failed" in n for n in d.get("notes") or []) and not pl.get("_retried"):
                        pl["_retried"] = True
                        acc["notes"].append(f"pair {k + 1}: start failed, starting it again")
                        await ev(page, "p => { const e = window.__lagscope.engine; e.stop(true); e.start(p).catch(err => window.__lagscope.notes.push('start failed again: ' + err)); }", pl)
                        t_pair = time.time()
                        continue
                    if time.time() - t_pair > 45 and not any(e["type"] == "transition_start" for e in acc["events"][-50:]) and not acc["ticks"]:
                        acc["notes"].append(f"pair {k + 1}: no ticks and no transition after 45 s")
                    n_end = sum(1 for e in acc["events"] if e["type"] == "transition_end")
                    if n_end > k and done_at is None:
                        done_at = time.time()
                        print(f"  pair {k + 1} {acc['replay_pairs'][-1]} done ({time.time() - t_start:.0f} s)", flush=True)
                    if done_at and time.time() - done_at > 6:
                        break
                if done_at is None:
                    acc["notes"].append(f"pair {k + 1} never finished its transition")
            a.transitions = 0
        while not replay:
            await asyncio.sleep(1.0)
            d = await ev(page, "window.__lagscope.drain()")
            merge(d)
            await metrics()
            for n in d.get("notes") or []:
                print("  note:", n, flush=True)
            state = d.get("ctx") or state
            new_ends = sum(1 for e in acc["events"] if e["type"] == "transition_end")
            if new_ends != ends:
                ends, last_end_wall = new_ends, time.time()
                print(f"  transition {ends} done ({time.time() - t_start:.0f} s)", flush=True)
            if ends >= a.transitions or time.time() - t_start > a.timeout:
                break
            # the hourly cool-down (no heavy jobs :50-:00): stop between mixes from end_by_minute, hard 2 minutes later
            mnow = time.localtime().tm_min
            if a.end_by_minute and (a.end_by_minute <= mnow < 50 or mnow >= 50) and (not state.get("inTransition") or mnow >= a.end_by_minute + 2):
                acc["notes"].append(f"stopped at minute {mnow} for the cool-down after {ends} transitions")
                print(f"  cool-down: stopping after {ends} transitions", flush=True)
                break
            plan_failed = [v.get("failed") for v in acc["plans"].values() if v.get("failed") and v["ts"] and not v.get("retried")]
            if plan_failed and state.get("mode") != "playing":
                for v in acc["plans"].values():
                    v["retried"] = True
                if await retry_start("plan request failed: " + plan_failed[-1]):
                    continue
            if state.get("mode") not in ("playing", None) and time.time() - start_tries[1] > 45:
                busy = await ev(page, "(() => { const b = document.getElementById('dj-start'); return !!(b && b.disabled); })()")
                if busy and time.time() - start_tries[1] < 240:
                    continue                  # Start is greyed out: the plan is still being made
                if state.get("mode") == "idle" and not busy and await retry_start("engine still idle 45 s after Start"):
                    continue
                acc["notes"].append(f"engine mode {state.get('mode')}")
                break
            # a skip: steady play for a while after the last mix, the next track loaded, not mixing
            steady = time.time() - max(last_end_wall, t_start + 5)
            if (a.skip and state.get("mode") == "playing" and not state.get("inTransition") and state.get("nxtReady")
                    and steady >= a.steady and time.time() - last_skip > 12
                    and (state.get("toMix") is None or state["toMix"] > PREROLL + 8)):
                await page.click("#dj-skip")
                last_skip = time.time()
                acc["skips"].append({"wall": last_skip, "t": state.get("t")})
        await asyncio.sleep(0.5)
        merge(await ev(page, "window.__lagscope.drain()"))
        await ev(page, "window.__lagscope.engine && window.__lagscope.engine.stop(true)")
        if a.kicktime or a.secure:
            # each mixed track as Chrome decodes it (the deck's own samples): its template for the per-deck kick
            # measurement, and its solo levels for the mix-made level rule
            acc["_tracks"] = {}
            ids = {tid for w in acc["windows"] for tid in (w.get("outTrack"), w.get("inTrack")) if tid is not None}
            ids |= {r[5] for r in acc.get("layerRows") or [] if r[5] is not None and r[3] in ("loop", "track")}   # layer sources
            try:      # vocal activity (stems pass) for the tails-over-vocal check
                acc["hooks_manifest"] = await ev(page, "fetch('/dj/hooks/manifest.json').then(r => r.ok ? r.text() : null).catch(() => null)", timeout=60)
            except Exception as ex:
                acc["notes"].append(f"no hooks manifest: {str(ex)[:60]}")
            for tid in sorted(ids):
                try:
                    acc["_tracks"][tid] = await ev(page, deckkicks.TRACK_JS, tid, timeout=180)
                except Exception as ex:
                    acc["notes"].append(f"track {tid} not fetched for its template: {str(ex)[:80]}")
        await browser.close()
    acc["play_seconds"] = round(time.time() - t_start, 1)
    acc["args"] = vars(a)
    return acc, taps


LOOP_LEAD_SPARE_BARS = 6     # a loop's bars end 1 bar before the mix, the tempo glide ends 4 bars before them, 1 bar spare


def replay_start(A, lead):
    """Where track A starts in a replay: `lead` seconds before its planned mix_out (never before its play_from),
    and for a loop technique (loop_blend, loop_bass) early enough that the engine has recorded the loop's bars
    at one tempo (dj_engine.js armLoop: the bars ending one bar before the mix, the glide ending before them).
    With 10 s the bars were never recorded, the loop was given up and the mix ran over the outgoing's own
    next bars (tier 1 goloco:8 loop_bass 1328 -> 1759, 2026-12-23: its outro, -7 dB, read as the mix's hole and step)."""
    mix_out = float(A["mix_out"])
    tr = A.get("transition") or {}
    lb = int(round(float(tr.get("loop_bars") or 0)))
    if tr.get("technique") in ("loop_blend", "loop_bass") and lb:
        bar = 240.0 / float(A.get("bpm") or tr.get("tempo") or 120)
        lead = max(lead, (lb + LOOP_LEAD_SPARE_BARS) * bar)
    return round(max(float(A.get("play_from") or 0), mix_out - lead), 3)


def load_replay(a):
    """Pairs from a stored plan: --replay plan.json --pairs 1860-1915,1915-1783 (default: every pair).
    Track A starts `lead` seconds before its planned mix_out; B as planned."""
    with open(a.replay) as f:
        plan = json.load(f)
    tracks = plan.get("tracks") or plan.get("plan", {}).get("tracks")
    want = [tuple(int(x) for x in p.split("-")) for p in a.pairs.split(",")] if a.pairs else None
    out = []
    for i in range(len(tracks) - 1):
        A, Bt = dict(tracks[i]), dict(tracks[i + 1])
        if not A.get("transition") or (want and (A["track_id"], Bt["track_id"]) not in want):
            continue
        A["play_from"] = replay_start(A, a.lead)
        out.append({"plan_id": "lagscope-replay", "tracks": [A, Bt]})
    return out


def save(out, acc, taps):
    tracks = acc.pop("_tracks", None) or {}
    if tracks:
        z = {}
        for tid, d in tracks.items():
            z[f"pcm_{tid}"] = np.frombuffer(base64.b64decode(d["pcm"]), dtype=np.int16)
            z[f"beats_{tid}"] = np.asarray(d["beats"], dtype=float)
            z[f"sr_{tid}"] = np.array([d["sr"]])
        np.savez(os.path.join(out, "tracks.npz"), **z)
    arrays, meta = {}, {}
    sr = float(next((c["sr"] for c in acc["ctx"] if c.get("sr")), 48000))
    for name, chunks in taps.items():
        if not chunks:
            continue
        chunks.sort(key=lambda c: c[0])
        dec = chunks[0][1]
        f0 = chunks[0][0]
        datas = [np.frombuffer(base64.b64decode(c[3]), dtype=np.int16) for c in chunks]
        n = (chunks[-1][0] - f0) // dec + len(datas[-1])
        pcm = np.zeros(n, dtype=np.int16)
        gaps, end = [], None
        for c, x in zip(chunks, datas):
            i = (c[0] - f0) // dec
            if end is not None and i > end + 2:       # buffers the recorder never got (main thread too late)
                gaps.append([round((f0 + end * dec) / sr, 4), round((f0 + i * dec) / sr, 4)])
            pcm[i:i + len(x)] = x[: max(0, n - i)]
            end = i + len(x)
        arrays[name] = pcm
        meta[name] = {"frame0": f0, "dec": dec, "scale": 16384, "gaps_frames": gaps}
    np.savez_compressed(os.path.join(out, "taps.npz"), **arrays)
    acc["tap_meta"] = meta
    with open(os.path.join(out, "raw.json"), "w") as f:
        json.dump(acc, f)


# ── measuring ──────────────────────────────────────────────────────────────
class View:
    """The recording seen from one transition: rawA = outgoing deck, rawB = incoming."""

    def __init__(self, base, out_deck):
        self.base = base
        self.sr = base.sr
        o, i = out_deck, "B" if out_deck == "A" else "A"
        self.taps = {"rawA": base.taps["raw" + o], "rawB": base.taps["raw" + i], "master": base.taps["master"]}
        if "post" + o in base.taps and "post" + i in base.taps:     # each deck after its EQ and fader (secure pages)
            self.taps.update(postA=base.taps["post" + o], postB=base.taps["post" + i])

    def tap(self, name, t0, t1):
        x, sr, start = self.taps[name]
        i0, i1 = max(0, int((t0 - start) * sr)), max(0, int((t1 - start) * sr))
        return x[i0:i1], sr, start + i0 / sr


class Base:
    def __init__(self, out):
        with open(os.path.join(out, "raw.json")) as f:
            self.raw = json.load(f)
        z = np.load(os.path.join(out, "taps.npz"))
        ctxs = self.raw.get("ctx") or [{}]
        self.sr = float(next((c["sr"] for c in ctxs if c.get("sr")), 48000))
        self.taps = {}
        self.gaps = {}
        for name, tm in self.raw["tap_meta"].items():
            self.taps[name] = (z[name].astype(np.float32) / tm["scale"], self.sr / tm["dec"], tm["frame0"] / self.sr)
            self.gaps[name] = tm.get("gaps_frames") or []
        cols = ["t", "wall", "tickMs"] + [c + d for d in ("A", "B") for c in ("pos", "el", "rate", "fader", "lag", "lagN", "rs", "paused", "low")] + \
               ["cur", "inTr", "phaseErr", "audioOffset", "audioCorr", "rescue"]
        self.col = {c: k for k, c in enumerate(cols)}
        self.ticks = self.raw["ticks"]

    def in_gap(self, t, pad=0.06):
        """True when any tap lost its buffers around t (a ScriptProcessor recorder ran late)."""
        return any(g0 - pad <= t <= g1 + pad for gs in self.gaps.values() for g0, g1 in gs)

    def gap_ms(self, name, t0, t1):
        return round(sum(max(0.0, min(g1, t1) - max(g0, t0)) for g0, g1 in self.gaps.get(name, [])) * 1000)

    def series(self, name):
        k = self.col[name]
        return np.array([r[k] if isinstance(r[k], (int, float)) and r[k] is not None else np.nan for r in self.ticks], dtype=float)

    def perf_to_ctx(self):
        """perf.now (ms) -> context time, from the drains' paired readings."""
        pts = [(c["outTs"][2], c["t"]) for c in self.raw["ctx"] if c.get("outTs")]
        if len(pts) < 2:
            t, w = self.series("t"), self.series("wall")
            pts = list(zip(w, t))
        w = np.array([p[0] for p in pts]); t = np.array([p[1] for p in pts])
        return lambda ms: float(np.interp(ms, w, t))


def silence_runs(x, sr, t0, ref_db, below=20.0, min_len=0.08):
    """Runs where the 20 ms RMS falls more than `below` dB under `ref_db`."""
    if len(x) < sr * 0.1:
        return []
    e = analyze.moving_mean(x ** 2, sr * 0.02)
    hop = int(sr * 0.005)
    lv = 10 * np.log10(e[::hop] + 1e-12)
    low = lv < ref_db - below
    return [(round(t0 + i * hop / sr, 3), round(ln, 3)) for ln, i in analyze.runs(low, hop / sr) if ln >= min_len]


def _rms_db(x):
    return 10 * np.log10(np.mean(np.asarray(x, dtype=np.float64) ** 2) + 1e-12) if len(x) else float("nan")


def gap_cause(B, view, od, idk, tt, ln, fader_at, w, t):
    """Why the master went silent at tt for ln s: compare its dip with the heard deck's own signal
    (raw tap before EQ and fader, and the decoded file at the deck's position) over the same span."""
    mid = tt + ln / 2
    dk = od if fader_at[od](mid) >= fader_at[idk](mid) else idk
    b0, b1 = tt - 0.55, tt - 0.05
    def dip(name):
        x, sr, st = B.taps[name]
        seg = lambda a, b: x[max(0, int((a - st) * sr)):max(0, int((b - st) * sr))]
        return _rms_db(seg(b0, b1)) - _rms_db(seg(tt, tt + ln)), float(np.max(np.abs(seg(tt, tt + ln)))) if len(seg(tt, tt + ln)) else 0.0
    m_dip, _ = dip("master")
    r_dip, r_peak = dip("raw" + dk)
    s_dip = float("nan")
    tid = w.get("outTrack") if dk == od else w.get("inTrack")
    pos = B.series("pos" + dk)
    sel = np.isfinite(pos) & (t >= tt - 3) & (t <= tt + ln + 3)
    if solo_filtered(tid) is not None and sel.sum() >= 2:
        pt, pp = t[sel], pos[sel]
        span = lambda a, b: solo_span(tid, np.array([np.interp(a, pt, pp)]), np.array([np.interp(b, pt, pp)]), np.array([True]), b - a)[0][0]
        s_dip = span(b0, b1) - span(tt, tt + ln)
    cause = deckkicks.classify_gap(m_dip, r_dip, r_peak, s_dip)
    return {"cause": cause, "deck": "out" if dk == od else "in", "master_dip_db": round(m_dip, 1),
            "deck_raw_dip_db": round(r_dip, 1), "solo_dip_db": None if s_dip != s_dip else round(s_dip, 1)}


def starved(x, sr, t0, fader_at):
    """Digital-zero runs inside loud audio while the deck is heard: the media element ran dry."""
    lvl = analyze.moving_mean(np.abs(x), sr * 0.05)
    z = (np.abs(x) < 1e-5) & (lvl > 0.01)
    out = []
    for ln, i in analyze.runs(z, 1 / sr):
        j = i + int(ln * sr)
        if ln >= 0.004 and i > 0 and j < len(x) and abs(x[i - 1]) > 0.02 and abs(x[j]) > 0.02:
            tt = t0 + i / sr
            if fader_at(tt) > 0.1:
                out.append((round(tt, 3), round(ln * 1000, 1)))
    return out


def level_checks(B, view, od, idk, T0, T1, beat_wall, t, fader, technique, w=None):
    """Per beat from 2 bars before the mix to 2 bars after: master loudness
    (K-weighted, one-beat windows), the largest beat-to-beat step, holes
    (> 8 dB under the 8 beats before the mix), and a bass clash (both decks'
    bass, after fader and low EQ, within 6 dB of their own full bass)."""
    out = {}
    xm, srm, sm = view.tap("master", T0 - 12 * beat_wall, T1 + 8 * beat_wall)
    if len(xm) < srm * 2:
        return out
    y = signal.sosfilt(analyze.k_weighting(srm), xm)
    edges = np.arange(T0 - 8 * beat_wall, T1 + 8 * beat_wall, beat_wall)
    L, tt = [], []
    for e0 in edges:
        i0, i1 = int((e0 - sm) * srm), int((e0 + beat_wall - sm) * srm)
        if i0 < 0 or i1 > len(y) or B.in_gap(e0 + beat_wall / 2, beat_wall / 2):
            L.append(np.nan); tt.append(e0); continue
        L.append(10 * np.log10(np.mean(y[i0:i1] ** 2) + 1e-12)); tt.append(e0)
    L, tt = np.array(L), np.array(tt)
    ref = np.nanmedian(L[:8]) if np.isfinite(L[:8]).any() else np.nanmedian(L)
    st = np.diff(L)
    ok = np.isfinite(st) & (tt[1:] >= T0 - beat_wall) & (tt[1:] <= T1 + 2 * beat_wall)
    if ok.any():
        k = int(np.nanargmax(np.where(ok, np.abs(st), -1)))
        out["step_db_max"] = round(float(st[k]), 1)
        out["step_at"] = round(float(tt[k + 1] - T0), 2)
        out["step_db_min"] = round(float(np.nanmin(np.where(ok, st, np.inf))), 1)     # worst drop on its own
    hole = (L < ref - 8) & (tt >= T0) & (tt <= T1 + 8 * beat_wall)
    # the low end on its own (< 150 Hz): a bass cut the loudness (K-weighted, compressed) hardly shows
    lo = signal.sosfilt(signal.butter(4, 150, btype="low", fs=srm, output="sos"), xm)
    LB = []
    for e0 in edges:
        i0, i1 = int((e0 - sm) * srm), int((e0 + beat_wall - sm) * srm)
        LB.append(10 * np.log10(np.mean(lo[i0:i1] ** 2) + 1e-12) if 0 <= i0 < i1 <= len(lo) else np.nan)
    sb = np.diff(np.array(LB))
    okb = np.isfinite(sb) & (tt[1:] >= T0 - beat_wall) & (tt[1:] <= T1 + 2 * beat_wall)
    if okb.any():
        k = int(np.nanargmax(np.where(okb, np.abs(sb), -1)))
        out["bass_step_db_max"] = round(float(sb[k]), 1)
        out["bass_step_at"] = round(float(tt[k + 1] - T0), 2)
        out["bass_step_db_min"] = round(float(np.nanmin(np.where(okb, sb, np.inf))), 1)
    out["hole_beats"] = int(np.nansum(hole))
    out["level_per_beat_db"] = [None if not np.isfinite(v) else round(float(v - ref), 1) for v in L]
    # bass: raw low band per beat + fader + low EQ (the shelf moves the low band by about its gain)
    lowq = {d: B.series("low" + d) for d in (od, idk)}
    sos = signal.butter(4, 120, btype="low", fs=view.taps["rawA"][1], output="sos")
    heard, full = {}, {}
    for role, d in (("rawA", od), ("rawB", idk)):
        x, sr, s0 = view.tap(role, T0 - 8 * beat_wall, T1 + 8 * beat_wall)
        if len(x) < sr:
            return out
        lo = signal.sosfilt(sos, x)
        db_raw = []
        for e0 in edges:
            i0, i1 = int((e0 - s0) * sr), int((e0 + beat_wall - s0) * sr)
            db_raw.append(10 * np.log10(np.mean(lo[i0:i1] ** 2) + 1e-12) if 0 <= i0 < i1 <= len(lo) else np.nan)
        db_raw = np.array(db_raw)
        mid = edges + beat_wall / 2
        fd = np.interp(mid, t, np.nan_to_num(fader[d]))
        lq = np.interp(mid, t, np.nan_to_num(lowq[d]))
        heard[d] = db_raw + 20 * np.log10(np.maximum(fd, 1e-4)) + lq
        full[d] = np.nanpercentile(db_raw, 75)
    clash = (heard[od] >= full[od] - 6) & (heard[idk] >= full[idk] - 6) & (edges >= T0) & (edges <= T1)
    out["bass_clash_beats"] = int(np.nansum(clash))
    if w is not None and "postA" in view.taps:
        out.update(mix_made(B, view, od, idk, T0, T1, beat_wall, t, w, edges, tt, L, np.array(LB), ref, ok, okb))
    return out


FX_EXITS = ("spinback", "brake", "echo_throw", "scratch_in", "reverb_wash")   # dj_core.js FX_TECHNIQUES
BASS_FLOOR_DB = 26.0     # mix_made: the low band this far under its full level is a killed bass (the engine's KILL_DB)


def mix_made(B, view, od, idk, T0, T1, bw, t, w, edges, tt, L, LB, ref, ok, okb):
    """The level faults the MIX makes, not the tracks' own dynamics. Per beat: the master's step,
    each deck's own level after its fader (postA/postB), and the step the solo track would make at
    the same source position (tracks.npz). A step counts as the mix's when the master moves more than
    the solo track that dominates the master at that beat would have moved by itself (the part of the
    master step not explained by that track's solo step, never more than the step heard). A hole counts only where that track on its own
    would not be that quiet: (master - ref) - min(0, solo - the track's own full level) < -8 dB.
    The pre-compressor bus (both decks summed) is reported next to it."""
    res = {}
    P, PB = {}, {}
    sos = signal.butter(4, 150, btype="low", fs=view.taps["postA"][1], output="sos")
    for role, d in (("postA", od), ("postB", idk)):
        x, sr, s0 = view.tap(role, T0 - 12 * bw, T1 + 8 * bw)
        if len(x) < sr:
            return res
        yk = signal.sosfilt(analyze.k_weighting(sr), x)
        yl = signal.sosfilt(sos, x)
        pk, pl = [], []
        for e0 in edges:
            i0, i1 = int((e0 - s0) * sr), int((e0 + bw - s0) * sr)
            good = 0 <= i0 < i1 <= len(x)
            pk.append(np.mean(yk[i0:i1] ** 2) if good else np.nan)
            pl.append(np.mean(yl[i0:i1] ** 2) if good else np.nan)
        P[d], PB[d] = np.array(pk), np.array(pl)
    tid = {od: w.get("outTrack"), idk: w.get("inTrack")}
    S, SB, typ = {}, {}, {}
    for d in (od, idk):
        pos = B.series("pos" + d)
        sel = np.isfinite(pos) & (t >= T0 - 14 * bw) & (t <= T1 + 10 * bw)
        S[d], SB[d], typ[d] = solo_beats(tid[d], t[sel], pos[sel], edges, bw)
        if d == od:
            # v8 exits: the outgoing's positions end a few ms before an FX drop (its fader shuts FX_EDGE_LEAD early),
            # so its last whole beat had no solo and the whole master step there counted as the mix's: hip hop
            # 1618 -> 2451, the record's own every-4th-beat bass dip (-6.5 dB, excused on beats -1 and 3) failed on
            # beat 7. The beats it played up to the mix end take the solo of the track played on at its last speed.
            Se, SBe, _ = solo_beats(tid[d], t[sel], pos[sel], edges, bw, extend=True)
            fill = ~np.isfinite(S[d]) & (edges + bw <= T1 + 0.02)
            S[d], SB[d] = np.where(fill, Se, S[d]), np.where(fill, SBe, SB[d])
    # the dominant deck: the louder after its fader over both beats of a step (K for loudness, low band for bass)
    def dom(Pw):
        a, b = np.nan_to_num(Pw[od][:-1] + Pw[od][1:]), np.nan_to_num(Pw[idk][:-1] + Pw[idk][1:])
        return np.where(a >= b, od, idk)
    dk, db = dom(P), dom(PB)
    solo_st = np.array([S[d][j + 1] - S[d][j] for j, d in enumerate(dk)])
    # v8 exits: a low band BASS_FLOOR_DB under its own full level is as gone as the engine's own bass kill (KILL_DB,
    # -26 dB): a step between two such beats is no bass step anyone hears. The outgoing's own two-beat stop went 54 dB
    # down in the master, 41 dB in its solo (trance 1025 -> 939, before the mix began, no knob moved) and the 11 dB
    # between two silences counted as a mix-made bass step; a bass the mix takes away from a playing track still
    # counts in full (the solo stays up, the master floors 26 dB under it)
    SBf = {d: np.maximum(SB[d], np.nanpercentile(SB[d], 75) - BASS_FLOOR_DB) if np.isfinite(SB[d]).any() else SB[d] for d in SB}
    solo_sb = np.array([SBf[d][j + 1] - SBf[d][j] for j, d in enumerate(db)])
    # v8 tier 2 (2026-12-24): both decks' own steps, each weighed by its share of the heard level on the beat
    # before (its post power), where both are known: hip hop 1652 -> 1621 mid-blend had the two basses within
    # 1 dB, the incoming's own every-4th-beat bass gap (-16 dB in its file) pulled the master bass 6 dB down, and
    # the louder-deck rule took only the outgoing's own step (-3.6 dB) off: -6.3 dB 'mix-made'. The solo levels
    # are the files' own at each deck's position, so a loop or a knob that changes the sound still counts in full.
    def weighed(Pw, Sw, fallback):
        out = fallback.copy()
        for j in range(len(out)):
            pw = np.array([Pw[d][j] for d in (od, idk)], dtype=float)
            dS = np.array([Sw[d][j + 1] - Sw[d][j] for d in (od, idk)], dtype=float)
            if not np.isfinite(pw).all() or pw.sum() <= 0:
                continue
            share = pw / pw.sum()
            use = np.isfinite(dS)              # a deck whose own level is unknown may be left out only while it is faint
            if not use.any() or share[~use].sum() >= 0.1:
                continue
            out[j] = 10 * np.log10(np.sum(share[use] * 10 ** (dS[use] / 10)) / np.sum(share[use]))
        return out
    solo_st = weighed(P, S, solo_st)
    solo_sb = weighed(PB, SB, solo_sb)     # the files' own lows unfloored: the weights are the measured powers (a bass entering from near silence)
    known = np.isfinite(solo_st)
    res["mix_solo_known_share"] = round(float(np.mean(known[ok])) if ok.any() else 0.0, 2)
    LBv = np.asarray(LB, dtype=float)
    ref_b = np.nanmedian(LBv[:8]) if np.isfinite(LBv[:8]).any() else np.nanmedian(LBv)
    st_m, sb_m = np.diff(L), np.diff(np.maximum(LBv, ref_b - BASS_FLOOR_DB))
    bus = 10 * np.log10(np.nan_to_num(P[od]) + np.nan_to_num(P[idk]) + 1e-12)
    busb = 10 * np.log10(np.nan_to_num(PB[od]) + np.nan_to_num(PB[idk]) + 1e-12)
    def made(step, solo):
        """The part of an audible step the mix made: the step itself when the solo track would not have
        moved that way, at most the step (a mix that only softens a track's own jump made nothing),
        0 when the mix moved against the track. Unknown solo: the whole step counts."""
        rest = step - solo
        eff = np.where(np.sign(step) == np.sign(rest), np.sign(step) * np.minimum(np.abs(step), np.abs(rest)), 0.0)
        return np.where(np.isfinite(solo), eff, step)
    for name, st, solo, mask in (("mix_step", made(st_m, solo_st), solo_st, ok),
                                 ("mix_bass_step", made(sb_m, solo_sb), solo_sb, okb),
                                 ("mix_bus_step", made(np.diff(bus), solo_st), solo_st, ok),
                                 ("mix_bus_bass_step", made(np.diff(busb), solo_sb), solo_sb, okb)):
        m = mask & np.isfinite(st)
        if name in ("mix_step", "mix_bass_step"):      # per step, at the start of its later beat (s from T0)
            res[name + "_per_beat"] = [[round(float(tt[j + 1] - T0), 2), round(float(st[j]), 1)] for j in np.nonzero(m)[0]]
        if m.any():
            k = int(np.nanargmax(np.where(m, np.abs(st), -1)))
            res[name + "_db_max"] = round(float(st[k]), 1)
            res[name + "_at"] = round(float(tt[k + 1] - T0), 2)
            res[name + "_db_min"] = round(float(np.nanmin(np.where(m, st, np.inf))), 1)
            res[name + "_solo_at_max"] = None if not np.isfinite(solo[k]) else round(float(solo[k]), 1)
    # holes: the master far under the level before the mix, excused only where the outgoing track,
    # played on by itself, would be that quiet too (while it still plays: the louder of the two solos)
    pos = B.series("pos" + od)
    sel = np.isfinite(pos) & (t >= T0 - 14 * bw) & (t <= T1)
    S_cont, _, _ = solo_beats(tid[od], t[sel], pos[sel], edges, bw, extend=True)
    fo = np.interp(edges + bw / 2, t, np.nan_to_num(B.series("fader" + od)))
    out_playing = (fo >= 0.05) & (edges <= T1)
    shortfall = lambda x, d: x - typ[d] if typ[d] is not None else np.full(len(x), np.nan)
    hole = deckkicks.mix_holes(L - ref, shortfall(S_cont, od), shortfall(S[idk], idk), out_playing) & (tt >= T0) & (tt <= T1 + 8 * bw)
    dk1 = np.where(np.nan_to_num(P[od]) >= np.nan_to_num(P[idk]), od, idk)
    res["mix_hole_beats"] = int(np.nansum(hole))
    res["mix_hole_at"] = [round(float(x - T0), 2) for x in tt[hole]]
    res["mix_dominant"] = ["out" if d == od else "in" for d in dk1]
    res["mix_out_solo_db"] = [None if not np.isfinite(v) or typ[od] is None else round(float(v - typ[od]), 1) for v in S_cont]
    res["mix_solo_db"] = [None if not np.isfinite(S[d][j]) else round(float(S[d][j] - (typ[d] or 0)), 1) for j, d in enumerate(dk1)]
    return res


def kick_offsets(view, beats_out, beats_in, t0, t1, beat_wall):
    """Per beat: incoming kick onset minus the nearest outgoing kick onset (s),
    from each deck's raw sound around its believed beats (audit sound_beats)."""
    so = analyze.sound_beats(view, "A", t0, t1, beats_out)
    si = analyze.sound_beats(view, "B", t0, t1, beats_in)
    if len(so) < 3 or len(si) < 3:
        return [], so, si
    to = np.array([v for _, v in so])
    res = []
    for g, v in si:
        k = int(np.argmin(np.abs(to - v)))
        d = v - to[k]
        if abs(d) < 0.3 * beat_wall:
            res.append((float(v), float(d)))
    return res, so, si


KT = None          # the grid agent's template detector (scripts/dj/kicktime.py), when --kicktime points at it


def load_kicktime(path):
    global KT
    if not path:
        return None
    sys.path.insert(0, path)
    try:
        from scripts.dj import kicktime as kt   # noqa: E402
        KT = kt
    except Exception as ex:
        print("kicktime not usable:", ex, flush=True)
        KT = None
    return KT


def kick_offsets_template(view, beats_out, beats_in, t0, t1, beat_wall):
    """As kick_offsets, but each deck's beats found with its own track's
    average-beat template (kicktime.real_beats on the deck's raw recording,
    which holds that deck alone)."""
    def deck(role, beats):
        beats = [b for b in beats if t0 - 30 <= b <= t1 + 30]
        if len(beats) < 16:
            return []
        x, sr, st = view.tap(role, beats[0] - 0.5, beats[-1] + 0.5)
        got = KT.real_beats(x.astype(np.float64), np.array(beats) - st, sample_rate=sr)
        if got is None:
            return []
        times, score = got
        return [(g, st + v) for g, v in zip(beats, times) if np.isfinite(v) and t0 <= g <= t1]
    so, si = deck("rawA", beats_out), deck("rawB", beats_in)
    if len(so) < 3 or len(si) < 3:
        return [], so, si
    to = np.array([v for _, v in so])
    res = []
    for g, v in si:
        k = int(np.argmin(np.abs(to - v)))
        if abs(v - to[k]) < 0.3 * beat_wall:
            res.append((float(v), float(v - to[k])))
    return res, so, si


def load_templates(out):
    """deckkicks.Templates for the run's tracks (tracks.npz, saved at the end of the run), or None."""
    path = os.path.join(out, "tracks.npz")
    if KT is None or not os.path.exists(path):
        return None
    z = np.load(path)
    tm = deckkicks.Templates(KT)
    for k in z.files:
        if k.startswith("pcm_"):
            tid = int(k[4:])
            try:
                tm.add(tid, z[k].astype(np.float64) / 32767.0, z[f"beats_{tid}"], float(z[f"sr_{tid}"][0]))
            except Exception as ex:
                print(f"template for track {tid} failed: {ex}", flush=True)
    return tm


SOLO = None    # the run's tracks as Chrome decodes them (tracks.npz): what each track does on its own
_SOLO_CACHE = {}


def solo_filtered(tid):
    """(K-weighted, low band < 150 Hz, sample rate, typical K level dB) of track tid on its own, or None.
    Kept for the last three tracks only (a whole track filtered is large)."""
    if SOLO is None or f"pcm_{tid}" not in SOLO.files:
        return None
    if tid not in _SOLO_CACHE:
        if len(_SOLO_CACHE) >= 3:
            _SOLO_CACHE.pop(next(iter(_SOLO_CACHE)))
        x = SOLO[f"pcm_{tid}"].astype(np.float32) / 32767.0
        sr = float(SOLO[f"sr_{tid}"][0])
        k = signal.sosfilt(analyze.k_weighting(sr), x).astype(np.float32)
        lo = signal.sosfilt(signal.butter(4, 150, btype="low", fs=sr, output="sos"), x).astype(np.float32)
        beats = SOLO[f"beats_{tid}"]
        per = [10 * np.log10(np.mean(k[int(b0 * sr):int(b1 * sr)] ** 2) + 1e-12) for b0, b1 in zip(beats[:-1], beats[1:]) if b1 * sr <= len(k)]
        typ = float(np.percentile(per, 75)) if per else None      # the track's own full level
        _SOLO_CACHE[tid] = (k, lo, sr, typ)
    return _SOLO_CACHE[tid]


def solo_span(tid, p0, p1, valid, bw):
    """The solo track's K and low-band level (dB) over source spans [p0, p1] (NaN where not valid;
    silent past the end of the file: the track has ended there)."""
    f = solo_filtered(tid)
    n = len(p0)
    K, LB = np.full(n, np.nan), np.full(n, np.nan)
    if f is None:
        return K, LB, None
    k, lo, sr, typ = f
    for j in range(n):
        if not valid[j] or not 0.3 * bw < p1[j] - p0[j] < 2.0 * bw:     # not playing, or a seek inside the beat
            continue
        i0, i1 = int(p0[j] * sr), int(p1[j] * sr)
        if i0 >= len(k):
            K[j] = LB[j] = -120.0
        elif 0 <= i0 < i1:
            i1 = min(i1, len(k))
            K[j] = 10 * np.log10(np.mean(k[i0:i1].astype(np.float64) ** 2) + 1e-12)
            LB[j] = 10 * np.log10(np.mean(lo[i0:i1].astype(np.float64) ** 2) + 1e-12)
    return K, LB, typ


def solo_beats(tid, pos_t, pos_p, edges, bw, extend=False):
    """Per beat window (context time): the solo track's K level and low-band level (dB) over the
    source span the deck played in that window (from the engine's positions); NaN where unknown.
    extend: past the last position, the track played on by itself at its last speed."""
    n = len(edges)
    if solo_filtered(tid) is None or len(pos_t) < 2:
        return np.full(n, np.nan), np.full(n, np.nan), None
    p0, p1 = np.interp(edges, pos_t, pos_p), np.interp(edges + bw, pos_t, pos_p)
    valid = (edges >= pos_t[0]) & (edges + bw <= pos_t[-1])
    if extend:
        m = min(20, len(pos_t) - 1)
        speed = float(np.median(np.diff(pos_p[-m - 1:]) / np.maximum(np.diff(pos_t[-m - 1:]), 1e-6)))
        if 0.5 < speed < 1.5:
            late = edges + bw > pos_t[-1]
            p0 = np.where(late & (edges > pos_t[-1]), pos_p[-1] + (edges - pos_t[-1]) * speed, p0)
            p1 = np.where(late, pos_p[-1] + (edges + bw - pos_t[-1]) * speed, p1)
            valid = valid | (late & (edges >= pos_t[0]))
    return solo_span(tid, p0, p1, valid, bw)


def deck_kicks(view, tm, w, beats_out, beats_in, rates, t0, t1, beat_wall, pos_out=None, pos_in=None):
    """Per channel kind (post = after each deck's EQ and fader, raw = before
    the EQ): each deck's hits found in its own channel with its own track's
    template, paired across decks. {kind: {pairs, so, si, found}}; so/si are
    (believed hit, found hit) like kick_offsets gives. pos_out / pos_in: each
    beat's place in its track; a beat whose hit the track's own file puts off its
    usual place on the grid is not one of its kicks and is left out
    (deckkicks.on_grid)."""
    tO, tI = tm.tpl.get(w["outTrack"]), tm.tpl.get(w["inTrack"])
    if tO is None or tI is None:
        return {}
    own = getattr(tm, "own", {})

    def kicks(beats, pos, tid):
        b = np.asarray(beats, dtype=float)
        keep = (b >= t0) & (b <= t1)
        if pos is not None and len(pos) == len(b):
            keep &= deckkicks.on_grid(own.get(tid), pos)
        return b[keep]
    if not any(t0 <= b <= t1 for b in beats_out) or not any(t0 <= b <= t1 for b in beats_in):
        return {}
    eo = kicks(beats_out, pos_out, w["outTrack"])
    ei = kicks(beats_in, pos_in, w["inTrack"])     # may be empty: no kick of that track there (judged below as none heard together)
    res = {}
    for kind in ("post", "raw"):
        if kind + "A" not in view.taps:
            continue
        xa, sra, sta = view.tap(kind + "A", t0 - 1, t1 + 1)
        xb, srb, stb = view.tap(kind + "B", t0 - 1, t1 + 1)
        fo = deckkicks.find_deck(KT, xa, sra, sta, tO, eo, rates[0])
        fi = deckkicks.find_deck(KT, xb, srb, stb, tI, ei, rates[1])
        so = [(float(e + tO["attack"] / rates[0]), float(f)) for e, f in zip(eo, fo) if np.isfinite(f)]
        si = [(float(e + tI["attack"] / rates[1]), float(f)) for e, f in zip(ei, fi) if np.isfinite(f)]
        res[kind] = {"pairs": deckkicks.pair(fo, fi, beat_wall), "so": so, "si": si,
                     "found": [len(so), len(eo), len(si), len(ei)]}
    return res


def client_load(raw, play_seconds):
    """The browser's own load: frame rate, JS heap over time and per track, CPU per process."""
    out = {}
    fr = [f for f in raw.get("frames") or [] if f[1] is not None]
    if len(fr) >= 2:
        out["fps"] = round((fr[-1][1] - fr[0][1]) / max(1e-3, (fr[-1][0] - fr[0][0]) / 1000), 1)
        # the worst 10 s
        worst = None
        for i in range(len(fr)):
            j = next((k for k in range(i, len(fr)) if fr[k][0] - fr[i][0] >= 10000), None)
            if j is None:
                break
            f = (fr[j][1] - fr[i][1]) / ((fr[j][0] - fr[i][0]) / 1000)
            worst = f if worst is None else min(worst, f)
        out["fps_worst_10s"] = round(worst, 1) if worst is not None else None
    cl = raw.get("client") or []
    heap = [c["heap_used"] for c in cl if c.get("heap_used")]
    if heap:
        out["heap_mb"] = {"start": round(heap[0] / 2**20), "max": round(max(heap) / 2**20), "end": round(heap[-1] / 2**20)}
    # heap at each track start: does it come back down (no leak)?
    starts = [e["wall"] for e in raw.get("events") or [] if e["type"] == "track_start" and e.get("wall")]
    fh = [f for f in raw.get("frames") or [] if f[2]]
    if len(starts) >= 4 and fh:
        hs = []
        for w in starts:
            k = min(range(len(fh)), key=lambda i: abs(fh[i][0] - w))
            hs.append(fh[k][2] / 2**20)
        out["heap_at_track_start_mb"] = [round(h) for h in hs]
        out["heap_slope_mb_per_track"] = round(float(np.polyfit(range(len(hs)), hs, 1)[0]), 1)
    rss = [c["rss_mb"]["total"] for c in cl if c.get("rss_mb")]
    if rss:
        out["browser_rss_mb"] = {"start": rss[0], "max": max(rss), "end": rss[-1]}
        # renderers fork from the zygote and keep its command line: renderer + zygote = the tab's processes;
        # Chrome's own process list (rss_by_type_mb) first, when the build has it
        tab = [c["rss_by_type_mb"].get("renderer", 0) if c.get("rss_by_type_mb") else
               c["rss_mb"].get("renderer", 0) + c["rss_mb"].get("zygote", 0) for c in cl if c.get("rss_mb")]
        bt = [c["rss_by_type_mb"] for c in cl if c.get("rss_by_type_mb")]
        if bt:
            out["rss_by_type_max_mb"] = {k: max(b.get(k, 0) for b in bt) for k in sorted({k for b in bt for k in b})}
        tab = [v for v in tab if v]
        out["rss_kinds_max_mb"] = {k: max(c["rss_mb"].get(k, 0) for c in cl if c.get("rss_mb"))
                                   for k in sorted({k for c in cl if c.get("rss_mb") for k in c["rss_mb"]})}
        if tab:       # the tab's own processes (B9: tab memory with 4 decks <= 1.5 GB)
            out["tab_rss_mb"] = {"start": tab[0], "max": max(tab), "end": tab[-1]}
        tw = [e["wall"] for e in raw.get("events") or [] if e["type"] == "track_start"]
        if len(tw) >= 4 and raw.get("timeOrigin"):
            # perf-clock track starts -> epoch, then the nearest sample
            ep = [raw["timeOrigin"] / 1000 + w / 1000 for w in tw]
            at = [min(cl, key=lambda c: abs(c["wall"] - x)) for x in ep]
            hs = [c["rss_mb"]["total"] for c in at if c.get("rss_mb")]
            if len(hs) >= 4:
                out["rss_at_track_start_mb"] = hs
                out["rss_slope_mb_per_track"] = round(float(np.polyfit(range(len(hs)), hs, 1)[0]), 1)
    if len(cl) >= 2:
        dt = cl[-1]["wall"] - cl[0]["wall"]
        if cl[-1].get("task_s") is not None and cl[0].get("task_s") is not None:
            out["main_thread_busy_pct"] = round(100 * (cl[-1]["task_s"] - cl[0]["task_s"]) / dt, 1)
        p0, p1 = cl[0].get("proc_cpu") or {}, cl[-1].get("proc_cpu") or {}
        per = {}
        for k, v in p1.items():
            if k in p0:
                kind = k.split("-")[0]
                per[kind] = per.get(kind, 0) + (v - p0[k])
        if per:
            out["cpu_pct_by_process"] = {k: round(100 * v / dt, 1) for k, v in sorted(per.items())}
            out["cpu_pct_total"] = round(100 * sum(per.values()) / dt, 1)
    return out


TM = None     # deckkicks.Templates of the run's tracks, when --kicktime and tracks.npz are there


def analyze_run(out):
    global TM, SOLO
    TM = load_templates(out)
    SOLO = np.load(os.path.join(out, "tracks.npz")) if os.path.exists(os.path.join(out, "tracks.npz")) else None
    _SOLO_CACHE.clear()
    B = Base(out)
    raw = B.raw
    p2c = B.perf_to_ctx()
    t = B.series("t")
    ev = raw["events"]
    starts = [e for e in ev if e["type"] == "transition_start"]
    ends = [e for e in ev if e["type"] == "transition_end"]
    media = raw["media"]
    lt = [(p2c(s), d) for s, d, _ in raw["longtasks"]]
    gaps = [(g[2], g[1]) for g in raw["tickGaps"] if g[2] is not None]
    origin = raw.get("timeOrigin") or 0
    # network: CDP monotonic -> epoch -> perf -> ctx
    reqs = []
    for r in raw["net"].values():
        perf_ms = r["wall"] * 1000 - origin
        rec = {"track": r["track"], "range": r["range"], "status": r.get("status"), "ttfb_ms": r.get("ttfb_ms"),
               "bytes": r["bytes"], "failed": r.get("failed"), "t": round(p2c(perf_ms), 2)}
        if r.get("end_ts") and r.get("resp_ts"):
            dur = r["end_ts"] - r["resp_ts"]
            rec["dur_s"] = round(r["end_ts"] - r["ts"], 2)
            rec["mbit_s"] = round(r["bytes"] * 8 / 1e6 / dur, 1) if dur > 0.05 and r["bytes"] > 200000 else None
        # the slowest 1 s of delivery after the first byte (a stall in the pipe)
        reqs.append(rec)
    # waiting -> playing spans per deck
    stalls = []
    for d in ("A", "B"):
        open_w = None
        for m in [m for m in media if m["deck"] == d]:
            if m["type"] in ("waiting", "stalled") and open_w is None and not m["paused"]:
                open_w = m
            elif m["type"] in ("playing", "pause", "emptied", "loadstart") and open_w is not None:
                stalls.append({"deck": d, "type": open_w["type"], "t": open_w["t"], "ms": round((m["wall"] - open_w["wall"]), 0),
                               "rs": open_w["rs"], "fader": open_w["fader"], "track": open_w["src"], "buffered": open_w["buf"],
                               "cur": round(open_w["cur"], 2)})
                open_w = None
    fader = {d: B.series("fader" + d) for d in ("A", "B")}
    fader_at = {d: (lambda tt, d=d: float(np.interp(tt, t, np.nan_to_num(fader[d])))) for d in ("A", "B")}

    trans = []
    for k, s in enumerate(starts):
        T0 = s["t"]
        e = next((x for x in ends if x["t"] > T0), None)
        if e is None:
            continue
        T1 = e["t"]
        w = [x for x in raw["windows"] if x["t"] <= T0 + 0.05]
        w = w[-1] if w else None
        if not w or not w.get("gridOut") or not w.get("gridIn"):
            continue
        od = w["outDeck"]; idk = "B" if od == "A" else "A"
        view = View(B, od)
        cur = [r[B.col["cur"]] for r in B.ticks]
        posO, posI = B.series("pos" + od), B.series("pos" + idk)
        selO = np.isfinite(posO) & np.array([c == od for c in cur]) & (t >= T0 - 40) & (t <= T1 + 0.01)
        selI = np.isfinite(posI) & (t >= T0 - 8) & (t <= T1 + 20)

        def mapper(sel, pos):
            tt, pp = t[sel], pos[sel]
            if len(tt) < 5:
                return lambda q: None
            o = np.argsort(pp)
            tt, pp = tt[o], pp[o]
            return lambda q: float(np.interp(q, pp, tt)) if pp[0] - 1 <= q <= pp[-1] + 1 else None
        tO, tI = mapper(selO, posO), mapper(selI, posI)
        gO, gI = w["gridOut"], w["gridIn"]
        bars = int(w["bars"])
        bar_wall = (T1 - T0) / max(1, bars)
        beat_wall = bar_wall / 4
        pbO = [(v, b) for v, b in ((tO(b), b) for b in gO["beats"] if w["startOut"] - 20 <= b <= w["endOut"] + 1) if v is not None]
        pbI = [(v, b) for v, b in ((tI(b), b) for b in gI["beats"] if w["startIn"] - 20 <= b <= w["endIn"] + 20) if v is not None]
        beatsO, beatsI = [v for v, _ in pbO], [v for v, _ in pbI]
        posO, posI = [b for _, b in pbO], [b for _, b in pbI]       # each beat's place in its track
        offs, so, si = kick_offsets(view, beatsO, beatsI, T0 - 2 * bar_wall, T1, beat_wall)
        kick_method = "lagscope onsets"
        dk_res = {}
        def both_up(tt):
            # both kicks heard whole: both faders up from just before the hit to past its attack. A cut or
            # a chop steps the faders on the beat, so the deck going out loses that beat's kick (its channel
            # holds only what came before the step, which the template then finds tens of ms early)
            return all(min(fader_at[od](x), fader_at[idk](x)) >= 0.1 for x in (tt - 0.03, tt, tt + 0.06))
        if TM is not None:
            keylock = (raw.get("args") or {}).get("keylock", True)
            rates = [1.0, 1.0]
            # a key shift pitches the hit itself (resampled), with or without key lock (B9)
            rates = [2 ** (perform_measures.pitch_at(raw, dk, T0) / 12) for dk in (od, idk)]
            if not keylock:       # vinyl: the hit itself is squeezed; with key lock the stretcher keeps it as it is
                sel_w = (t >= T0) & (t <= T1)
                rates = [r0 * (float(np.nanmedian(B.series("rate" + dk)[sel_w])) if np.isfinite(B.series("rate" + dk)[sel_w]).any() else 1.0)
                         for r0, dk in zip(rates, (od, idk))]
            # an incoming that starts on the drop from its file's first beat (an FX throw onto a record with no
            # lead-in: 1306 -> 2553 at 4 Mbit, v8) has no beat before T1: its first two bars after the drop are
            # paired with the outgoing deck running on muted (raw channels), so the lock is still measured
            t1k = T1 if any(T0 - 2 * bar_wall <= b < T1 - beat_wall / 2 for b in beatsI) else T1 + 2 * bar_wall   # its first beat may sit on the drop itself
            try:
                dk_res = deck_kicks(view, TM, w, beatsO, beatsI, rates, T0 - 2 * bar_wall, t1k, beat_wall, posO, posI)
            except Exception as ex:
                kick_method = f"lagscope onsets (deck channels failed: {str(ex)[:60]})"
            for kind in ("post", "raw"):
                got = dk_res.get(kind)
                # after the faders only where both are heard whole; a cut or chop is read before them
                if got and len(got["pairs"]) >= 3 and (kind == "raw" or sum(1 for tt, _ in got["pairs"] if both_up(tt)) >= 3):
                    offs, so, si = got["pairs"], got["so"], got["si"]
                    kick_method = f"deck channels ({'after EQ and fader' if kind == 'post' else 'before EQ'}) + track templates"
                    break
            else:
                if dk_res:
                    kick_method = "lagscope onsets (deck channels found " + ", ".join(f"{k} {v['found']} pairs {len(v['pairs'])}" for k, v in dk_res.items()) + ")"
        if KT is not None and TM is None:
            try:
                o2, so2, si2 = kick_offsets_template(view, beatsO, beatsI, T0 - 2 * bar_wall, T1, beat_wall)
                if len(o2) >= 3:
                    offs, so, si, kick_method = o2, so2, si2, "kicktime template"
                else:                       # say why the template was not used
                    kick_method = f"lagscope onsets (kicktime found out {len(so2)}, in {len(si2)}, pairs {len(o2)})"
            except Exception as ex:         # fall back to the onsets, and say so
                kick_method = f"lagscope onsets (kicktime failed: {str(ex)[:60]})"
        offs = [(tt, dd) for tt, dd in offs if not B.in_gap(tt, 0.1)]

        heard = [(tt, dd) for tt, dd in offs if both_up(tt) and T0 <= tt <= T1]
        lock = [(tt, dd) for tt, dd in offs]          # every beat with both kicks, heard or not (pre-roll, cut)
        use = heard if len(heard) >= 3 else lock
        r = {"n": k + 1, "technique": w["technique"], "bars": bars, "tempo": w["tempo"], "out_deck": od,
             "out_track": w["outTrack"], "in_track": w["inTrack"], "T0": round(T0, 2), "dur_s": round(T1 - T0, 2),
             "skip": any(abs(sk.get("t", -99) - T0) < 30 for sk in raw["skips"] if sk.get("t") is not None),
             "heard_beats": len(heard), "beats_used": "heard" if use is heard else "locked (not heard together)",
             "matched_kicks": [len(so), len(si)], "kick_method": kick_method,
             # where each deck's kicks sound against where the engine believes its beats are (same constant on both = fine)
             "sound_vs_belief_ms": [round(float(np.median([v - g for g, v in so])) * 1000, 1) if so else None,
                                    round(float(np.median([v - g for g, v in si])) * 1000, 1) if si else None]}
        if dk_res:       # both channel kinds side by side, and each deck against where the engine believes its hits are
            r["deck_channels"] = {}
            for kind, got in dk_res.items():
                hp = [d for tt, d in got["pairs"] if both_up(tt) and T0 <= tt <= T1 and not B.in_gap(tt, 0.1)]
                r["deck_channels"][kind] = {"found_out_in": got["found"], "pairs": len(got["pairs"]),
                                            "heard_in_minus_out": deckkicks.stat_ms(hp),
                                            "all_in_minus_out": deckkicks.stat_ms([d for _, d in got["pairs"]]),
                                            "out_vs_belief": deckkicks.stat_ms([v - g for g, v in got["so"]]),
                                            "in_vs_belief": deckkicks.stat_ms([v - g for g, v in got["si"]])}
        alone = w["technique"] in FX_EXITS and not heard      # the outgoing left alone, no tempo shared (84 -> 174 bpm)
        if alone or dk_res and (len(heard) < 3 or kick_method.startswith("lagscope onsets")):
            # nothing heard together on the deck channels (a cut, a chop): no flam to measure, and the onset
            # detector's guess is not trusted; each deck against its own believed beats is judged instead
            use = []
            r["beats_used"] = "none heard together: each deck against its own beats"
        if use:
            d = np.array([x[1] for x in use]) * 1000
            ad = np.abs(d)
            r.update({"kick_med_ms": round(float(np.median(ad)), 1), "kick_p90_ms": round(float(np.percentile(ad, 90)), 1),
                      "kick_max_ms": round(float(ad.max()), 1), "kick_signed_med_ms": round(float(np.median(d)), 1),
                      "flam_share": round(float((ad > 10).mean()), 2)})
            if len(use) >= 4:
                tt = np.array([x[0] for x in use])
                slope = np.polyfit(tt - tt[0], d, 1)[0]
                r["drift_ms"] = round(float(slope * (tt[-1] - tt[0])), 1)
            r["per_beat_ms"] = [round(float(x), 1) for x in d]
        # the engine's own belief over the same span
        sel = (t >= T0) & (t <= T1)
        pe = B.series("phaseErr")[sel]
        pe = pe[np.isfinite(pe)]
        if len(pe):
            r["engine_phase_med_ms"] = round(float(np.median(np.abs(pe))) * 1000, 1)
        ao = B.series("audioOffset")[sel]
        ao = ao[np.isfinite(ao)]
        if len(ao):
            r["engine_audio_offset_ms"] = round(float(ao[-1]) * 1000, 1)
        lagO, lagI = B.series("lag" + od)[sel], B.series("lag" + idk)[sel]
        r["engine_lag_ms"] = [round(float(np.nanmedian(lagO)) * 1000, 1) if np.isfinite(lagO).any() else None,
                              round(float(np.nanmedian(lagI)) * 1000, 1) if np.isfinite(lagI).any() else None]
        # trouble in the window: pre-roll start to 4 s after
        a0, a1 = T0 - PREROLL - 3, T1 + 4
        r["stalls"] = [x for x in stalls if a0 <= (x["t"] or 0) <= a1]
        r["stall_count"] = len(r["stalls"])
        r["stall_ms_max"] = max([x["ms"] for x in r["stalls"]], default=0)
        r["seeks_in"] = [{"t": round(x["t"] - T0, 2), "from": round(x["from"], 3), "to": round(x["to"], 3), "fader": x["fader"], "rs": x["rs"]}
                         for x in raw["seeks"] if x["deck"] == idk and x["t"] is not None and a0 <= x["t"] <= T1]
        r["rate_changes_per_s"] = [round(sum(1 for m in media if m["deck"] == dk and m["type"] == "ratechange" and T0 <= (m["t"] or -1) <= T1) / max(1e-3, T1 - T0), 1)
                                   for dk in (od, idk)]
        r["kick_jitter_iqr_ms"] = [round(float(np.percentile([v - g for g, v in x], 75) - np.percentile([v - g for g, v in x], 25)) * 1000, 1) if len(x) > 3 else None
                                   for x in (so, si)]
        r["seeks_heard"] = sum(1 for x in raw["seeks"] if x["t"] is not None and a0 <= x["t"] <= T1 and (x["fader"] or 0) > 0.05)
        xs = []
        for dk in (od, idk):
            x, sr, st = B.taps["raw" + dk][0], B.taps["raw" + dk][1], B.taps["raw" + dk][2]
            i0, i1 = max(0, int((a0 - st) * sr)), max(0, int((a1 - st) * sr))
            xs += [(dk, tt, ms) for tt, ms in starved(x[i0:i1], sr, st + i0 / sr, fader_at[dk])]
        r["starved"] = [{"deck": dk, "t": round(tt - T0, 2), "ms": ms} for dk, tt, ms in xs if not B.in_gap(tt)]
        r["recorder_lost_ms"] = {k: B.gap_ms(k, a0, a1) for k in ("rawA", "rawB", "master")}
        xm, srm, sm = view.tap("master", T0 - 6, T1 + 4)
        if len(xm) > srm:
            ref = 10 * np.log10(np.median(analyze.moving_mean(xm ** 2, srm * 0.4)[:: int(srm * 0.1)]) + 1e-12)
            gaps_all = [(tt, ln) for tt, ln in silence_runs(xm, srm, sm, ref)
                        if tt >= T0 - 0.5 and not B.in_gap(tt) and not B.in_gap(tt + ln)]
            r["master_gaps"], r["quiet_in_track"] = [], []
            for tt, ln in gaps_all:
                g = {"t": round(tt - T0, 2), "s": ln}
                g.update(gap_cause(B, view, od, idk, tt, ln, fader_at, w, t))
                (r["quiet_in_track"] if g["cause"] == "quiet in the track" else r["master_gaps"]).append(g)
        try:
            r["clicks"] = [round(c - T0, 3) for c in analyze.clicks(view, T0 - 1, T1 + 3) if not B.in_gap(c)]
        except Exception as ex:      # the measurement must not stop the report
            r["clicks"] = [f"error {ex}"]
        lvl = level_checks(B, view, od, idk, T0, T1, beat_wall, t, fader, w["technique"], w)
        r.update(lvl)
        r["stalls_heard"] = [x for x in r["stalls"] if (x["fader"] or 0) > 0.05 or T0 <= (x["t"] or 0) <= T1]
        reasons = []
        km, kx = r.get("kick_med_ms"), r.get("kick_max_ms")
        dcp = (r.get("deck_channels") or {}).get("post") or (r.get("deck_channels") or {}).get("raw")
        if km is None and dcp:
            for side in ("out", "in"):
                st = dcp[side + "_vs_belief"]
                if st.get("n", 0) >= 3 and (abs(st["median_ms"]) >= 5 or st["p95_abs_ms"] >= 10):
                    reasons.append(f"{side} deck {st['median_ms']:+.0f} ms off its own beats (p95 {st['p95_abs_ms']:.0f})")
        elif km is None:
            if r.get("technique") != "segue" and not alone:     # a segue shares no beat grid: nothing to measure there
                reasons.append("kick offset not measurable")
        elif r.get("technique") == "segue":
            pass    # a crossfade over a song's fade-out: both songs at their own tempo, no beats to line up (rock:8, 2026-12-25)
        else:
            if km >= 5:
                reasons.append(f"kicks off by {km:.0f} ms median (flam)")
            if kx >= 10:
                reasons.append(f"worst beat {kx:.0f} ms off")
        if abs(r.get("drift_ms") or 0) > 10 and r.get("technique") != "segue":     # a segue matches no beats: no drift to hold
            reasons.append(f"drift {r['drift_ms']:+.0f} ms over the mix")
        if r["stalls_heard"]:
            reasons.append(f"{len(r['stalls_heard'])} stall(s) while heard")
        # a cut may step either way; a deliberate drop_in or breakdown_swap may only step UP (onto a drop)
        rise_ok = r["technique"] in ("drop_in", "breakdown_swap")
        def _level_fault(v, lim, worst_drop):
            if r["technique"] == "cut":
                return False
            if rise_ok:                                       # judge the worst drop, whatever the biggest rise was
                return (worst_drop or 0) < -lim
            return abs(v or 0) > lim
        # the raw rule (every master step) is kept for comparison; the mix-made rule decides where it can be measured
        raw_faults = []
        if _level_fault(r.get("step_db_max"), 2.5, r.get("step_db_min")):
            raw_faults.append(f"loudness step {(r['step_db_min'] if rise_ok else r['step_db_max']):+.1f} dB in one beat" + ("" if rise_ok else f" at {r['step_at']:+.1f} s") + " (cutaway)")
        if _level_fault(r.get("bass_step_db_max"), 6, r.get("bass_step_db_min")):
            raw_faults.append(f"bass step {(r['bass_step_db_min'] if rise_ok else r['bass_step_db_max']):+.1f} dB in one beat" + ("" if rise_ok else f" at {r['bass_step_at']:+.1f} s") + " (bass cutaway)")
        if r.get("hole_beats"):
            raw_faults.append(f"hole: {r['hole_beats']} beat(s) > 8 dB under the level before the mix")
        r["level_faults_raw"] = raw_faults
        inj = [x for x in raw.get("injected") or [] if T0 - 1 <= x["t0"] <= T1 + 1]
        if inj:
            d0, d1 = inj[0]["t0"] - T0, inj[0]["t1"] - T0
            near = lambda x: d0 - beat_wall - 0.05 <= x <= d1 + beat_wall + 0.05
            steps = [v for x, v in r.get("mix_step_per_beat") or [] if near(x)]
            bsteps = [v for x, v in r.get("mix_bass_step_per_beat") or [] if near(x)]
            holes = [x for x in r.get("mix_hole_at") or [] if near(x)]
            r["injected_dip"] = {"at_s": round(d0, 2), "len_s": round(d1 - d0, 2), "value": inj[0]["value"],
                                 "mix_steps_there": steps, "mix_bass_steps_there": bsteps, "mix_holes_there": holes,
                                 "caught": bool(any(abs(v) > 2.5 for v in steps) or any(abs(v) > 6 for v in bsteps) or holes)}
        if r.get("mix_step_db_max") is not None and (r.get("mix_solo_known_share") or 0) >= 0.5:
            r["level_rule"] = "mix-made (the part of each master step the dominant track's solo step does not explain)"
            mf = []
            if r["technique"] in FX_EXITS or r["technique"] == "segue":
                # v8 exits: an FX exit (echo throw, spinback, scratch-in ...) drops the incoming on the downbeat that ends
                # the mix, as a drop-in does: there it may step UP (its record hits fuller than the thrown-out outgoing,
                # hip hop 1605 -> 1624: bass +6.6 dB on the one); every fall, and a rise anywhere else, still counts.
                # A segue (full songs: the outgoing fades or plays to its ending, a breath, the next song starts) has
                # no beat-level step of its own to judge: the rises are the next song starting (rock, 2026-12-25:
                # +30..+47 dB "steps"), the falls its fade (-5 dB in the last beat of a 3 s fade). Its join is judged
                # on holes, master gaps and clicks alone
                at_drop = (lambda x, v: True) if r["technique"] == "segue" else \
                    (lambda x, v: v > 0 and abs(x - r["dur_s"]) <= 0.5 * beat_wall)
                for key in ("mix_step", "mix_bass_step"):
                    per = r.get(key + "_per_beat") or []
                    keep = [(x, v) for x, v in per if not at_drop(x, v)]
                    if len(keep) < len(per):
                        r[key + "_drop_rise"] = [v for x, v in per if at_drop(x, v)]
                        x, v = max(keep, key=lambda q: abs(q[1])) if keep else (None, 0.0)
                        r[key + "_db_max"], r[key + "_at"] = v, x
            if _level_fault(r.get("mix_step_db_max"), 2.5, r.get("mix_step_db_min")):
                v = r["mix_step_db_min"] if rise_ok else r["mix_step_db_max"]
                mf.append(f"mix-made loudness step {v:+.1f} dB in one beat" + ("" if rise_ok else f" at {r['mix_step_at']:+.1f} s") + f" (raw {r.get('step_db_max'):+.1f})")
            if _level_fault(r.get("mix_bass_step_db_max"), 6, r.get("mix_bass_step_db_min")):
                v = r["mix_bass_step_db_min"] if rise_ok else r["mix_bass_step_db_max"]
                mf.append(f"mix-made bass step {v:+.1f} dB in one beat" + ("" if rise_ok else f" at {r['mix_bass_step_at']:+.1f} s") + f" (raw {r.get('bass_step_db_max'):+.1f})")
            if r.get("mix_hole_beats"):
                mf.append(f"mix-made hole: {r['mix_hole_beats']} beat(s) > 8 dB under the level before the mix (raw {r.get('hole_beats')})")
            r["level_faults_mix"] = mf
            reasons += mf
        else:
            r["level_rule"] = "raw master steps (no deck channels or solo tracks for this mix)"
            reasons += raw_faults
        if r.get("master_gaps"):
            reasons.append(f"{len(r['master_gaps'])} silence gap(s) in the master")
        if (r.get("bass_clash_beats") or 0) >= 4:
            reasons.append(f"bass clash {r['bass_clash_beats']} beats (both basslines full)")
        r["pass"] = not reasons
        r["reasons"] = reasons
        r["longtasks"] = {"n": sum(1 for s0, dd in lt if a0 <= s0 <= a1), "max_ms": round(max([dd for s0, dd in lt if a0 <= s0 <= a1], default=0))}
        r["tick_gaps"] = {"n": sum(1 for s0, dd in gaps if a0 <= s0 <= a1), "max_ms": round(max([dd for s0, dd in gaps if a0 <= s0 <= a1], default=0))}
        r["requests"] = [q for q in reqs if q["track"] == w["inTrack"] and a0 - 100 <= q["t"] <= a1]
        trans.append(r)

    ctxs = [c for c in raw["ctx"] if c.get("sr")]
    perf = {"client": client_load(raw, raw.get("play_seconds") or 0)}
    loads = [l["ms"] for l in raw.get("loads") or [] if l.get("ms") is not None]
    if loads:
        perf["track_load_ms"] = {"median": int(np.median(loads)), "max": int(max(loads)), "n": len(loads)}
    if raw.get("first_sound_wall") is not None and raw.get("start_click_wall") is not None:
        perf["start_to_first_sound_s"] = round((raw["first_sound_wall"] - raw["start_click_wall"]) / 1000, 2)
    pm = [p["ms"] for p in (raw.get("plans") or {}).values() if p.get("ms") is not None]
    if pm:
        perf["plan_ms"] = pm
    sbytes = sum(r["bytes"] for r in raw["net"].values())
    if raw.get("play_seconds"):
        perf["stream_mb_per_hour"] = round(sbytes / 2**20 / (raw["play_seconds"] / 3600), 1)
    ntr = len({r["track"] for r in raw["net"].values()})
    if ntr:
        perf["stream_mb_per_track"] = round(sbytes / 2**20 / ntr, 1)
    tricks = {}
    for e in ev:
        if e["type"] == "trick":
            tricks[e.get("value") or "?"] = tricks.get(e.get("value") or "?", 0) + 1
    perf["tricks"] = tricks
    perf["techniques"] = [x["technique"] for x in raw["windows"] if x.get("technique")]
    run = {"args": raw["args"], "label": raw["args"].get("label"), "plan": raw["args"].get("plan"), "throttle": raw["args"].get("throttle"),
           "visuals": raw["args"].get("visuals"), "play_seconds": raw.get("play_seconds"),
           "baseLatency_ms": round(ctxs[-1]["baseLatency"] * 1000, 1) if ctxs and ctxs[-1].get("baseLatency") is not None else None,
           "outputLatency_ms": round(ctxs[-1]["outputLatency"] * 1000, 1) if ctxs and ctxs[-1].get("outputLatency") is not None else None,
           "stalls_total": len(stalls), "stalls": stalls, "longtasks_total": len(lt),
           "longtask_ms_max": round(max([d for _, d in lt], default=0)), "longtask_ms_sum": round(sum(d for _, d in lt)),
           "tick_gaps_total": len(gaps), "tick_gap_ms_max": round(max([d for _, d in gaps], default=0)),
           "requests": reqs, "blocked_posts": len(raw.get("blocked") or []), "console": raw.get("console", [])[:15],
           "notes": raw.get("notes"), "recorder_gaps": {k: len(v) for k, v in B.gaps.items()},
           "recorder_lost_s": {k: round(sum(g1 - g0 for g0, g1 in v), 2) for k, v in B.gaps.items()},
           "engine_lagN_max": [int(np.nanmax(B.series("lagN" + d))) if np.isfinite(B.series("lagN" + d)).any() else None for d in ("A", "B")],
           "engine_audio_offset_seen": int(np.isfinite(B.series("audioOffset")).sum()), "secure": raw["args"].get("secure"), "skips": len(raw.get("skips") or []), "rescues": sum(1 for e in ev if e["type"] == "error")}
    tt = [r.get("ttfb_ms") for r in reqs if r.get("ttfb_ms") is not None]
    if tt:
        run["ttfb_ms"] = {"median": round(float(np.median(tt)), 1), "max": round(float(max(tt)), 1), "n": len(tt)}
    mb = [r["mbit_s"] for r in reqs if r.get("mbit_s")]
    if mb:
        run["mbit_s"] = {"median": round(float(np.median(mb)), 1), "min": round(float(min(mb)), 1)}
    run["perf"] = perf
    rep = {"run": run, "transitions": trans}
    if TM is not None:      # per track: the template's hit against the grid in Chrome's decode, the grid against its own file
        rep["track_templates"] = {str(k): v for k, v in TM.info.items()}
    notes_arg = raw["args"].get("notes")
    if notes_arg:
        try:
            rep["listener_notes"] = json.load(open(notes_arg)) if os.path.exists(notes_arg) else json.loads(notes_arg)
        except (OSError, ValueError):
            pass
    rep["perform"] = perform_block(B, raw)
    meds = [r["kick_med_ms"] for r in trans if r.get("kick_med_ms") is not None]
    if meds:
        run["summary"] = {"transitions": len(trans), "kick_med_ms_median": round(float(np.median(meds)), 1),
                          "kick_max_ms_max": round(float(max(r["kick_max_ms"] for r in trans if r.get("kick_max_ms") is not None)), 1),
                          "drift_abs_ms_max": round(float(max([abs(r.get("drift_ms", 0)) for r in trans], default=0)), 1),
                          "stalls": sum(r["stall_count"] for r in trans), "starved": sum(len(r["starved"]) for r in trans),
                          "clicks": sum(len(r["clicks"]) for r in trans),
                          "pass_5ms": sum(1 for m in meds if m < 5), "measured": len(meds),
                          "pass": sum(1 for r in trans if r.get("pass"))}
    return rep


def perform_block(B, raw):
    """B9's measures (dj-perform-contract.md section 6); each part on its own so one failing leaves the rest."""
    res = {}

    def beats_of(tid):
        return None if SOLO is None or f"beats_{tid}" not in SOLO.files else np.asarray(SOLO[f"beats_{tid}"], dtype=float)

    parts = {"layer_lock": lambda: perform_measures.layer_lock(B, raw, KT, TM, beats_of) if TM is not None else None,
             "fx": lambda: perform_measures.fx_measures(B, raw, perform_measures.vocal_spans(
                 raw.get("hooks_manifest"), {w.get(k) for w in raw.get("windows") or [] for k in ("outTrack", "inTrack")})),
             "clipping": lambda: perform_measures.clipping(raw),
             "plan": lambda: perform_measures.perform_summary(raw),
             "ticks": lambda: perform_measures.tick_costs(raw)}
    for k, fn in parts.items():
        try:
            v = fn()
        except Exception as ex:
            v = {"error": f"{type(ex).__name__}: {str(ex)[:120]}"}
        if isinstance(v, tuple):
            res[k], res[k + "_skipped"] = v
        elif v is not None:
            res[k] = v
    # what the plan asked for in the tracks this run played (to tell "not placed" from "placed but not heard")
    try:
        played = [w.get("outTrack") for w in raw.get("windows") or []] + [w.get("inTrack") for w in raw.get("windows") or []]
        plans = [q["plan"] for q in raw.get("plansSeen") or [] if q.get("plan")]
        pl = max(plans, key=lambda q: len(q.get("tracks") or [])) if plans else {}
        asked = []
        for k, tr in enumerate(pl.get("tracks") or []):
            if tr.get("track_id") not in played:
                continue
            x = tr.get("transition") or {}
            for L in (tr.get("layers") or []) + (x.get("layers") or []):
                asked.append({"track": tr.get("track_id"), "kind": L.get("kind"), "role": L.get("role"), "deck": L.get("deck"),
                              "at": L.get("at", L.get("at_beat")), "until": L.get("until", L.get("until_beat")), "in_transition": L in (x.get("layers") or [])})
        res["played_tracks_plan"] = {"layers_asked": asked, "effects_asked": sum(len(tr.get("effects") or []) + len((tr.get("transition") or {}).get("effects") or [])
                                                                            for tr in pl.get("tracks") or [] if tr.get("track_id") in played),
                                     "layer_rows_logged": len(raw.get("layerRows") or []), "fx_armed_logged": len(raw.get("fx") or [])}
    except Exception as ex:
        res["played_tracks_plan"] = {"error": str(ex)[:120]}
    fx = [f for f in res.get("fx") or [] if isinstance(f, dict)]
    lk = [l for l in res.get("layer_lock") or [] if isinstance(l, dict) and "pass" in l]
    clip = res.get("clipping") or {}
    rep_err = [abs(f["repeat_error_ms"]) for f in fx if f.get("repeat_error_ms") is not None]
    gate = [f["gate_edges"]["max_abs_ms"] for f in fx if (f.get("gate_edges") or {}).get("n")]
    sync = rep_err + gate
    res["verdict"] = {
        "fx_armed": len(fx), "fx_failing": sum(1 for f in fx if f.get("fails")),
        "fx_sync_p90_ms": round(float(np.percentile(sync, 90)), 2) if sync else None,
        "fx_sync_max_ms": round(float(max(sync)), 2) if sync else None,
        "fx_sync_pass": None if not sync else bool(np.percentile(sync, 90) <= 1 and max(sync) <= 2),
        "layers_measured": len(lk), "layers_pass": sum(1 for l in lk if l["pass"]),
        "clip_pass": None if not clip else bool((clip.get("out") or {}).get("over_0999", 0) == 0
                                                and (clip.get("masterIn") or {}).get("max_dbfs", -99) <= -1),
    }
    return res


def perform_markdown(p):
    if not p:
        return []
    v = p.get("verdict") or {}
    L = ["## Performance (B9)", "",
         f"Effects armed {v.get('fx_armed')}, with a fault {v.get('fx_failing')}; sync from the sound p90 {v.get('fx_sync_p90_ms')} ms, "
         f"max {v.get('fx_sync_max_ms')} ms (target p90 <= 1, max <= 2): {v.get('fx_sync_pass')}. "
         f"Layers measured {v.get('layers_measured')}, locked {v.get('layers_pass')}. Clipping pass: {v.get('clip_pass')} {json.dumps(p.get('clipping'))}.",
         f"Ticks: {json.dumps(p.get('ticks'), default=str)}", ""]
    pl = p.get("plan") or {}
    if pl and "error" not in pl:
        L += [f"Plan ({pl.get('style')}, {pl.get('hours')} h, {pl.get('tracks')} tracks): per hour {json.dumps(pl.get('per_hour'))}; "
              f"double drops {pl.get('double_drops')}, scratches {pl.get('scratches')}, key shifts {pl.get('key_shifts')}, "
              f"key moves {pl.get('key_moves')}, jumps {pl.get('jumps')}; against taste {json.dumps(pl.get('vs_target'))}.", ""]
    if p.get("layer_lock") and isinstance(p["layer_lock"], list):
        L += ["| layer | deck | role | host | pitch st | beats | paired | median | p90 | max | drift/32 bars | engine phase | pass |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for l in p["layer_lock"]:
            o = l.get("offset") or {}
            L.append(f"| {l['layer']} | {l['deck']} | {l.get('role')} | {l['host']} {l['host_track']} | {l['layer_pitch_st']} | {l['beats']} | {l['paired']} | "
                     f"{o.get('median_ms', '-')} | {o.get('p90_abs_ms', '-')} | {o.get('max_abs_ms', '-')} | {l.get('drift_ms_per_32_bars', '-')} | "
                     f"{(l.get('engine_phase_err_ms') or {}).get('median_ms', '-')} | {l.get('pass', '-')} |")
        L += [""]
    if p.get("fx") and isinstance(p["fx"], list):
        L += ["| t0 | deck | type | beats | wet peak | repeat err | gate max | tail after end | over vocal | lows vs kick | step on/off | comp GR | faults |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for f in p["fx"]:
            L.append(f"| {f.get('t0')} | {f.get('deck')} | {f.get('type')} | {f.get('beats')} | {f.get('wet_peak_db', '-')} | {f.get('repeat_error_ms', '-')} | "
                     f"{(f.get('gate_edges') or {}).get('max_abs_ms', '-')} | {f.get('tail_after_end_db', '-')} | {f.get('tail_over_vocal_db', '-')} | "
                     f"{f.get('tail_lows_vs_other_kick_db', '-')} | {f.get('master_step_on_db', '-')}/{f.get('master_step_off_db', '-')} | "
                     f"{f.get('comp_extra_gr_db', '-')} | {'; '.join(f.get('fails') or []) or f.get('note', '')} |")
        L += [""]
    return L


def markdown(rep):
    r = rep["run"]
    raw_args = r.get("args") or {}
    L = [f"# lagscope: {r.get('label') or ''}", "",
         f"Plan \"{r['plan']}\", key lock {'off' if raw_args.get('keylock') is False else 'on'}, throttle {r.get('throttle') or 'none'}, visuals {'on' if r.get('visuals') else 'off'}, "
         f"{r.get('play_seconds')} s played, {r['skips']} skips, {r['blocked_posts']} learning posts blocked.",
         f"AudioContext baseLatency {r.get('baseLatency_ms')} ms, outputLatency {r.get('outputLatency_ms')} ms.",
         f"Stalls (waiting/stalled) over the whole run: {r['stalls_total']}. Long tasks: {r['longtasks_total']} "
         f"(max {r['longtask_ms_max']} ms, sum {r['longtask_ms_sum']} ms). Tick gaps > 60 ms: {r['tick_gaps_total']} (max {r['tick_gap_ms_max']} ms).",
         f"Secure origin flag: {r.get('secure')}; notes: {r.get('notes')}. Recorder gaps per tap: {r.get('recorder_gaps')}, lost s: {r.get('recorder_lost_s')}.",
         f"Engine heard-lag measurements (lagN max per deck): {r.get('engine_lagN_max')}; ticks with an audio offset: {r.get('engine_audio_offset_seen')}.",
         f"Stream requests: {len(r['requests'])}, TTFB {r.get('ttfb_ms')}, throughput Mbit/s {r.get('mbit_s')}. Rescues: {r['rescues']}.", ""]
    if r.get("perf"):
        L += ["Performance: " + json.dumps(r["perf"], default=str)[:1500], ""]
    if r.get("summary"):
        s = r["summary"]
        L += [f"**Acceptance**: {s['measured']} measured of {s['transitions']}; heard kick offset median of medians "
              f"{s['kick_med_ms_median']} ms (target < 5), worst beat {s['kick_max_ms_max']} ms, worst drift {s['drift_abs_ms_max']} ms, "
              f"stalls {s['stalls']}, starved {s['starved']}, clicks {s['clicks']}; {s['pass_5ms']}/{s['measured']} under 5 ms; PASS {s['pass']}/{s['transitions']}.", ""]
    notes = rep.get("listener_notes") or {}
    L += ["| # | pair | technique | listener said | lagscope | why |", "|---|---|---|---|---|---|"]
    for t in rep["transitions"]:
        key = f"{t['out_track']}-{t['in_track']}"
        L.append(f"| {t['n']} | {key} | {t['technique']} {t['bars']} | {notes.get(key, '')[:90]} | {'PASS' if t.get('pass') else 'FAIL'} | "
                 f"{'; '.join(t.get('reasons') or [])} |")
    L += [""]
    L += ["| # | technique | bars | beats | kick med | p90 | max | signed | flam>10ms | drift | engine phase | engine audioOff | lag out/in | stalls | starved | gaps | clicks | longtasks | seeks heard |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in rep["transitions"]:
        L.append(f"| {t['n']} | {t['technique']} | {t['bars']} | {t['heard_beats']}{'' if t['beats_used'] == 'heard' else '*'} | "
                 f"{t.get('kick_med_ms', '-')} | {t.get('kick_p90_ms', '-')} | {t.get('kick_max_ms', '-')} | {t.get('kick_signed_med_ms', '-')} | "
                 f"{t.get('flam_share', '-')} | {t.get('drift_ms', '-')} | {t.get('engine_phase_med_ms', '-')} | {t.get('engine_audio_offset_ms', '-')} | "
                 f"{t['engine_lag_ms'][0]}/{t['engine_lag_ms'][1]} | {t['stall_count']} ({t['stall_ms_max']} ms) | {len(t['starved'])} | "
                 f"{len(t.get('master_gaps', []))} | {len(t['clicks'])} | {t['longtasks']['n']} (max {t['longtasks']['max_ms']}) | {t['seeks_heard']} |")
    L += ["", "`*` = not heard together (cut/echo/FX): the lock's offset over all beats with both kicks.", ""]
    for t in rep["transitions"]:
        bits = []
        if t["stalls"]:
            bits.append("stalls: " + "; ".join(f"deck {s['deck']} {s['type']} {s['ms']:.0f} ms at {s['t'] - t['T0']:+.1f} s (readyState {s['rs']}, fader {s['fader']:.2f})" for s in t["stalls"]))
        if t["starved"]:
            bits.append("starved: " + ", ".join(f"{s['deck']} {s['ms']} ms at {s['t']:+.2f}" for s in t["starved"][:6]))
        if t.get("master_gaps"):
            bits.append("master gaps: " + ", ".join(f"{g['s']:.2f} s at {g['t']:+.2f}" for g in t["master_gaps"][:6]))
        if t.get("quiet_in_track"):
            bits.append("quiet in the track (not a fault): " + ", ".join(f"{g['s']:.2f} s at {g['t']:+.2f}" for g in t["quiet_in_track"][:6]))
        if t["clicks"]:
            bits.append("clicks at " + ", ".join(str(c) for c in t["clicks"][:6]))
        if any(t.get("recorder_lost_ms", {}).values()):
            bits.append(f"recorder lost (ms) {t['recorder_lost_ms']}")
        rq = t.get("requests") or []
        if rq:
            bits.append("incoming requests: " + ", ".join(f"{q['range'] or 'full'} ttfb {q.get('ttfb_ms')} ms {q.get('mbit_s') or '-'} Mbit/s{' ' + q['failed'] if q.get('failed') else ''}" for q in rq[:4]))
        bits.append(f"sound vs belief out/in {t.get('sound_vs_belief_ms')} ms, kick jitter IQR out/in {t.get('kick_jitter_iqr_ms')} ms, "
                    f"rate changes/s out/in {t.get('rate_changes_per_s')}")
        if t.get("per_beat_ms"):
            bits.append("per beat (ms, + = incoming late): " + " ".join(f"{x:+.0f}" for x in t["per_beat_ms"][:48]))
        if bits:
            L.append(f"- **{t['n']} {t['technique']}** ({t['out_track']} -> {t['in_track']}): " + " | ".join(bits))
    if r.get("stalls"):
        L += ["", "All stalls: " + "; ".join(f"{s['deck']} {s['type']} {s['ms']:.0f} ms at t={s['t']:.1f} rs={s['rs']} fader={s['fader']}" for s in r["stalls"][:20])]
    if r.get("console"):
        L += ["", "Console: " + " / ".join(r["console"])]
    L += [""] + perform_markdown(rep.get("perform"))
    return "\n".join(L) + "\n"


async def synthetic(a):
    from playwright.async_api import async_playwright
    ids = [int(x) for x in a.synthetic.split(",")]
    offs = []
    for o in a.offsets.split(","):
        ms, _, rate = o.partition("@")
        offs.append((float(ms), float(rate) if rate else None))
    async with async_playwright() as p:
        base = await forward_local(a.base) if a.secure else a.base
        browser = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        page = await browser.new_page()
        await page.route("**/api/dj/*", lambda r: r.fulfill(status=204, body="") if r.request.method == "POST" else r.continue_())
        await page.goto(base + "/", wait_until="load")
        if not await page.evaluate("window.isSecureContext"):
            sys.exit("--synthetic needs a secure page (--secure): AudioWorklet")
        rep = await deckkicks.run_synthetic(page, KT, ids, offs, ev=ev)
        await browser.close()
    rep["ids"] = ids
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="player url as seen from the browser")
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", default="techno warehouse 1 hour")
    ap.add_argument("--minutes", type=int, default=60)
    ap.add_argument("--transitions", type=int, default=8)
    ap.add_argument("--steady", type=float, default=8.0, help="seconds of steady play after a mix before Skip")
    ap.add_argument("--no-skip", dest="skip", action="store_false", help="let the set run as planned")
    ap.add_argument("--throttle", default="", help="latency_ms,mbit (CDP network emulation), e.g. 20,30")
    ap.add_argument("--no-visuals", dest="visuals", action="store_false", help="(kept for old commands) same as --visuals-mode none")
    ap.add_argument("--visuals-mode", default="none", help="open the visuals window on this look: none, auto, studio, classic, flow, upgraded")
    ap.add_argument("--decks-view", action="store_true", help="open the decks and mixer view")
    ap.add_argument("--kicktime", default="", help="a directory holding scripts/dj/kicktime.py (the grid agent's template detector)")
    ap.add_argument("--no-keylock", dest="keylock", action="store_false", help="untick Key lock (vinyl: pitch follows tempo)")
    ap.add_argument("--browser", default="chromium", choices=("chromium", "firefox"))
    ap.add_argument("--secure", action="store_true", help="treat the player's origin as secure (AudioWorklet on), as https would")
    ap.add_argument("--timeout", type=float, default=900)
    ap.add_argument("--end-by-minute", type=int, default=0, help="stop between mixes from this minute of the hour (cool-down at :50)")
    ap.add_argument("--label", default="")
    ap.add_argument("--analyze-only", action="store_true")
    ap.add_argument("--replay", default="", help="a stored plan JSON: play its planned transitions exactly (no Skip)")
    ap.add_argument("--pairs", default="", help="with --replay: only these pairs, e.g. 1860-1915,1915-1783")
    ap.add_argument("--lead", type=float, default=28.0, help="with --replay: seconds of track A before its mix")
    ap.add_argument("--notes", default="", help="JSON {\"A-B\": \"listener note\"} to print next to the verdicts")
    ap.add_argument("--strip-perform", action="store_true", help="the 2-deck baseline: play plans without effects, layers, key shifts and jumps")
    ap.add_argument("--inject-dip", default="", help="TEST ONLY: hold the incoming deck at VALUE for BEATS beats, AT of the way into each mix, e.g. 0.3,2,0.7")
    ap.add_argument("--synthetic", default="", help="check the per-deck kick measurement: two track ids, e.g. 1860,1915 (needs --secure, --kicktime)")
    ap.add_argument("--offsets", default="0,5,15", help="with --synthetic: grid offsets in ms, each optionally @rate for deck B, e.g. 0,5,15,5@1.03")
    a = ap.parse_args()
    if a.synthetic:
        os.makedirs(a.out, exist_ok=True)
        load_kicktime(a.kicktime)
        if KT is None:
            sys.exit("--synthetic needs --kicktime")
        rep = asyncio.run(synthetic(a))
        md = deckkicks.synthetic_markdown(rep)
        with open(os.path.join(a.out, "report.json"), "w") as f:
            json.dump(rep, f, indent=1, default=str)
        with open(os.path.join(a.out, "report.md"), "w") as f:
            f.write(md)
        print(md)
        return
    a.plan = a.plan.replace("_", " ")          # perf.sh passes plan texts without spaces
    if not a.visuals:
        a.visuals_mode = "none"
    a.visuals = a.visuals_mode != "none"
    os.makedirs(a.out, exist_ok=True)
    if not a.analyze_only:
        acc, taps = asyncio.run(play(a))
        save(a.out, acc, taps)
    load_kicktime(a.kicktime)
    rep = analyze_run(a.out)
    with open(os.path.join(a.out, "report.json"), "w") as f:
        json.dump(rep, f, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))
    md = markdown(rep)
    with open(os.path.join(a.out, "report.md"), "w") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
