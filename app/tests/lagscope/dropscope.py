"""dropscope: does the Resident DJ's sound drop out (the music stops for a moment)?

    python dropscope.py --base http://<player>:8080 --out /out --plan "trance set 30 min" --minutes 15 \
        [--visuals auto] [--decks-view] [--assets /assets] [--netem "50ms 20ms"]

Plays a real set on a running player in Firefox (the listener's browser) and records two things side by side:
  - what reached the sound card: the PulseAudio null sink's monitor (parec), so a late audio thread
    (an underrun the page never sees) counts as well as silence the page itself made;
  - inside the page: a tap on the engine's master (per 10 ms block peak, by the audio clock), the
    audio clock against the wall clock (getOutputTimestamp), main-thread gaps, and the engine's own
    "starve" / "gap" events when it has them.
A drop = the output below -60 dBFS for more than 50 ms while the engine plays a track. Each drop is
labelled "graph" (the master tap was silent too: the page made the silence) or "device" (the master
had sound: it never reached the output in time). Runs in a throwaway container (dropscope.sh).
--assets: a directory of dj/*.js files served instead of the player's own (test a fix on the live player).
--netem: tc netem delay on the container's own interface (needs NET_ADMIN and bridge networking).
The page's learning posts are blocked: a measuring run never teaches the learner.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time

import numpy as np

SR = 48000
BLOCK = ("/api/dj/event", "/api/dj/notes")

INIT = r"""
(() => {
  const S = window.__ds = { rows: [], tap: [], gaps: [], events: [], notes: [], engine: null };
  let real;
  const wrap = E => class extends E { constructor(...a) { super(...a); S.engine = this; } };
  Object.defineProperty(window, 'DJEngine', { configurable: true, get() { return real; }, set(v) { real = v && !v.__ds ? wrap(v) : v; if (real) real.__ds = true; } });
  const TAP = `class DsTap extends AudioWorkletProcessor {
    constructor() { super(); this.b = []; this.pk = 0; this.n = 0; this.f0 = -1; }
    process(inp) {
      const ch = inp[0];
      if (this.f0 < 0) this.f0 = currentFrame;
      const n = ch && ch[0] ? ch[0].length : 128;
      let pk = this.pk;
      if (ch && ch[0]) for (const c of ch) for (let i = 0; i < c.length; i++) { const v = c[i] < 0 ? -c[i] : c[i]; if (v > pk) pk = v; }
      this.pk = pk; this.n += n;
      if (this.n >= 480) { this.b.push(this.pk); this.pk = 0; this.n = 0; }
      if (this.b.length >= 50) { this.port.postMessage({ f0: this.f0, pk: this.b }); this.b = []; this.f0 = currentFrame + n; }
      return true;
    } }
  registerProcessor('ds-tap', DsTap);`;
  let tapped = false, last = performance.now();
  setInterval(() => {
    const now = performance.now();
    if (now - last > 150) S.gaps.push([now, now - last]);
    last = now;
    const e = S.engine;
    if (!e || !e.ctx) return;
    if (!tapped && e.masterOut) {
      tapped = true;
      const url = URL.createObjectURL(new Blob([TAP], { type: 'application/javascript' }));
      e.ctx.audioWorklet.addModule(url).then(() => {
        const n = new AudioWorkletNode(e.ctx, 'ds-tap', { numberOfInputs: 1, numberOfOutputs: 0 });
        n.port.onmessage = m => S.tap.push([m.data.f0, m.data.pk]);
        e.masterOut.connect(n);
      }).catch(err => S.notes.push('tap failed ' + err));
    }
    let ts = null; try { ts = e.ctx.getOutputTimestamp(); } catch (err) { /* old */ }
    const cur = e.cur, playing = e.mode === 'playing' && !e.paused && cur && cur.entry && !cur.el.paused;
    S.rows.push([performance.timeOrigin + now, e.ctx.currentTime, ts ? ts.contextTime : null, ts ? performance.timeOrigin + ts.performanceTime : null,
                 playing ? 1 : 0, cur && cur.entry ? cur.entry.track_id : null, e.inTransition ? 1 : 0, e.ctx.state]);
  }, 100);
  S.drain = () => { const o = { rows: S.rows, tap: S.tap, gaps: S.gaps, events: S.events, notes: S.notes, sr: S.engine && S.engine.ctx ? S.engine.ctx.sampleRate : null,
                                origin: performance.timeOrigin }; S.rows = []; S.tap = []; S.gaps = []; S.events = []; S.notes = []; return o; };
})();
"""


BENCH = r"""
async ({ kind, every }) => {
  const ctx = new AudioContext(), g = ctx.createGain();
  g.connect(ctx.destination); await ctx.resume();
  await window.DJStretch.loadStretchModule(ctx);
  const get = id => fetch('/api/stream/' + id, { cache: 'no-store' }).then(r => r.arrayBuffer()).then(b => ctx.decodeAudioData(b));
  const A = new window.DJStretch.StretchDeck(ctx, { channels: 2 }), B = new window.DJStretch.StretchDeck(ctx, { channels: 2 });
  A.connect(g); B.connect(g);
  const first = await get(840);
  const chans = b => [b.getChannelData(0).slice(), b.getChannelData(b.numberOfChannels > 1 ? 1 : 0).slice()];
  await A.loadChannels(chans(first));
  A.start(ctx.currentTime + 0.1, 30);
  window.__ds.engine = { ctx, masterOut: g, mode: 'playing', paused: false, cur: { entry: { track_id: 840 }, el: { paused: false } } };
  const SINK = `class DsSink extends AudioWorkletProcessor {
    constructor() { super(); this.port.onmessage = e => { const d = e.data;
      if (d.t === 'big') { this.src = d.ch; }
      else if (d.t === 'alloc') { this.src = [new Float32Array(d.n), new Float32Array(d.n)]; }
      else if (d.t === 'chunk') { if (d.at === 0) this.src = [new Float32Array(d.n), new Float32Array(d.n)]; this.src[0].set(d.ch[0], d.at); this.src[1].set(d.ch[1], d.at); }
      else if (d.t === 'parts') { if (d.at === 0) this.parts = []; this.parts.push(d.ch); }
      else if (d.t === 'drop') { this.src = null; this.parts = null; }
      this.port.postMessage(d.id); }; }
    process() { return true; } }
  registerProcessor('ds-sink', DsSink);`;
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([SINK], { type: 'application/javascript' })));
  const sink = new AudioWorkletNode(ctx, 'ds-sink', { numberOfInputs: 0, numberOfOutputs: 1 });
  sink.connect(g);
  let mid = 0;
  const ask = (m, tr) => new Promise(res => { const id = m.id = ++mid; const h = e => { if (e.data === id) { sink.port.removeEventListener('message', h); res(); } }; sink.port.addEventListener('message', h); sink.port.start(); sink.port.postMessage(m, tr || []); });
  const ids = [1029, 955, 968, 1134];
  let k = 0, other = null;
  const S = window.__ds;
  const step = async () => {
    const t0 = performance.now(), id = ids[k++ % ids.length];
    if (kind === 'decode') { await get(id); }
    else if (kind === 'fetch') { await fetch('/api/stream/' + id, { cache: 'no-store' }).then(r => r.arrayBuffer()); }
    else if (kind === 'transfer') { if (!other) other = await get(1029); const t1 = performance.now(); await B.loadChannels(chans(other)); S.notes.push('transfer ms ' + Math.round(performance.now() - t1)); }
    else if (kind.startsWith('sink-')) {
      if (!other) other = await get(1029);
      const c = chans(other), n = c[0].length, t1 = performance.now();
      if (kind === 'sink-big') await ask({ t: 'big', ch: c }, c.map(x => x.buffer));
      else if (kind === 'sink-alloc') await ask({ t: 'alloc', n });
      else { const step = other.sampleRate * 2;
        for (let at = 0; at < n; at += step) { const ch = c.map(x => x.slice(at, Math.min(n, at + step)));
          await ask(kind === 'sink-chunks' ? { t: 'chunk', at, n, ch } : { t: 'parts', at, ch }, ch.map(x => x.buffer)); } }
      S.notes.push(kind + ' ms ' + Math.round(performance.now() - t1));
      await ask({ t: 'drop' });
    }
    else if (kind === 'full') { const b = await get(id); const t1 = performance.now(); await B.loadChannels(chans(b)); S.notes.push('load ms ' + Math.round(performance.now() - t1)); }
    S.notes.push(kind + ' ' + id + ' ' + Math.round(performance.now() - t0) + ' ms');
    if (A.sourceTimeAt(ctx.currentTime) > 150) { A.seek(ctx.currentTime + 0.1, 30); }
    setTimeout(step, every * 1000);
  };
  setTimeout(step, 4000);
}
"""


def tab_rss_mb():
    """Resident MB of Firefox's tab processes in this container (the page, its worklets, its decoded tracks)."""
    tot = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            if open(f"/proc/{pid}/comm").read().strip() not in ("Isolated Web Co", "Web Content"):
                continue
            tot += int(open(f"/proc/{pid}/statm").read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError, IndexError):
            continue
    return round(tot / 2**20)


async def forward_local(base):
    """127.0.0.1 is a secure context (AudioWorklet on), as the listener's http://localhost tunnel is."""
    from urllib.parse import urlparse
    u = urlparse(base)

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
            ur, uw = await asyncio.open_connection(u.hostname, u.port or 80)
        except OSError:
            cw.close()
            return
        asyncio.ensure_future(pipe(cr, uw))
        asyncio.ensure_future(pipe(ur, cw))

    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return f"http://127.0.0.1:{srv.sockets[0].getsockname()[1]}"


async def play(a):
    from playwright.async_api import async_playwright
    acc = {"rows": [], "tap": [], "gaps": [], "events": [], "notes": [], "posts": [], "console": [], "rss": []}
    os.makedirs(a.out, exist_ok=True)
    rec_path = os.path.join(a.out, "out.s16")
    rec = subprocess.Popen(["parec", "-d", "null.monitor", "--format=s16le", f"--rate={SR}", "--channels=2", "--latency-msec=20", rec_path])
    await asyncio.sleep(0.5)
    rec_wall = time.time()             # first byte of out.s16 at about this wall time (refined from the first sound)
    base = await forward_local(a.base)
    async with async_playwright() as p:
        browser = await p.firefox.launch(firefox_user_prefs={"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0,
                                                             "dom.timeout.enable_budget_timer_throttling": False})
        acc["notes"].append(f"firefox {browser.version}")
        ctx = await browser.new_context(viewport={"width": 1400, "height": 900})
        page = await ctx.new_page()
        await page.add_init_script(INIT)
        if a.visuals == "none":
            await page.add_init_script("try { localStorage.setItem('dj-visual-v1', JSON.stringify({ closed: true })); } catch (e) {}")

        async def block(route):
            req = route.request
            if req.method == "POST":
                try:
                    body = json.loads(req.post_data or "null")
                except ValueError:
                    body = None
                acc["posts"].append([time.time(), req.url.split("/api/")[-1][:40], body])
                await route.fulfill(status=204, body="")
            else:
                await route.continue_()
        for pat in BLOCK:
            await page.route(f"**{pat}*", block)
        if a.assets:
            files = set(os.listdir(a.assets))

            async def asset(route):
                name = route.request.url.split("/dj/assets/")[1].split("?")[0]
                if name in files:
                    await route.fulfill(status=200, content_type="text/javascript", body=open(os.path.join(a.assets, name), "rb").read())
                else:
                    await route.continue_()
            await page.route("**/dj/assets/*", asset)
            acc["notes"].append(f"assets from {a.assets}: {sorted(files)}")
        page.on("console", lambda m: acc["console"].append(m.text[:200]) if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: acc["console"].append("pageerror: " + str(e)[:200]))
        await page.goto(base + "/", wait_until="load", timeout=60000)
        print("  page loaded", flush=True)
        if a.bench:        # one part of a track load, again and again, while a stretch deck plays: which part stalls the audio
            await page.wait_for_function("window.DJStretch", timeout=30000)
            await page.evaluate(BENCH, {"kind": a.bench, "every": a.bench_every})
            a.plan = ""
        elif a.baseline:     # the same browser and output with a plain tone: drops the environment makes by itself
            await page.evaluate("""() => { const ctx = new AudioContext(), g = ctx.createGain(), o = ctx.createOscillator();
                g.gain.value = 0.3; o.connect(g).connect(ctx.destination); o.start(); ctx.resume();
                window.__ds.engine = { ctx, masterOut: g, mode: 'playing', paused: false, cur: { entry: { track_id: 1 }, el: { paused: false } } }; }""")
            a.plan = ""
        else:
            await page.click('button.nav-btn[data-view="dj"]')
        if a.plan:
            await page.fill("#dj-text", a.plan)
        if a.plan and a.set_minutes:
            await page.fill("#dj-minutes", str(a.set_minutes))
        if a.plan:
            await page.click("#dj-start")
        t0 = time.time()
        print("  started", flush=True)
        await asyncio.sleep(3)
        if a.visuals != "none" and a.plan:
            await page.evaluate("""m => { const w = document.getElementById('dj-vis');
                if (!w || w.classList.contains('hidden')) document.getElementById('dj-visuals').click();
                setTimeout(() => { const b = document.querySelector(`#dj-vis [data-look="${m}"]`); if (b) b.click(); }, 300); }""", a.visuals)
        if a.decks_view and a.plan:
            await page.evaluate("() => { const d = document.getElementById('dj-decks'); if (!d || d.classList.contains('hidden')) document.getElementById('dj-decks-btn').click(); }")
        last_print = 0
        while time.time() - t0 < a.minutes * 60:
            await asyncio.sleep(2)
            d = await asyncio.wait_for(page.evaluate("window.__ds.drain()"), 60)
            for k in ("rows", "tap", "gaps", "events", "notes"):
                acc[k].extend(d[k])
            acc["sr"] = d.get("sr") or acc.get("sr")
            acc["rss"].append([time.time(), tab_rss_mb()])
            if time.time() - last_print > 60:
                last_print = time.time()
                pl = sum(r[4] for r in d["rows"])
                print(f"  {time.time() - t0:.0f} s, playing rows {pl}/{len(d['rows'])}, gaps {len(acc['gaps'])}, tab {acc['rss'][-1][1]} MB", flush=True)
        await browser.close()
    rec.terminate()
    rec.wait()
    acc["rec_wall"] = rec_wall
    json.dump(acc, open(os.path.join(a.out, "raw.json"), "w"))


def runs(mask):
    """[start, end) index pairs of the True runs in a boolean array."""
    m = np.concatenate([[False], mask, [False]])
    d = np.diff(m.astype(int))
    return list(zip(np.where(d == 1)[0], np.where(d == -1)[0]))


def analyze(out, min_ms=50, db=-60):
    acc = json.load(open(os.path.join(out, "raw.json")))
    pcm = np.fromfile(os.path.join(out, "out.s16"), dtype="<i2").reshape(-1, 2).astype(np.float32) / 32768
    blk = SR // 100                    # 10 ms blocks
    nb = len(pcm) // blk
    pk = np.abs(pcm[:nb * blk]).reshape(nb, blk * 2).max(axis=1)
    thr = 10 ** (db / 20)
    loud = pk >= thr
    rows = np.array([[r[0] / 1000, r[1], r[4]] for r in acc["rows"]]) if acc["rows"] else np.zeros((0, 3))
    if not len(rows) or not loud.any():
        print("no sound recorded", {"tab_rss_max_mb": max([r[1] for r in acc.get("rss") or []] or [0])})
        return {}
    # the recording's clock: the first loud block = the first time the engine sounded (the context's first
    # sound after play starts); refine: map block i to wall rec_wall + i/100
    rec_wall = acc["rec_wall"]
    playing_wall = rows[rows[:, 2] > 0, 0]
    first_play = playing_wall.min() if len(playing_wall) else None
    first_loud = rec_wall + np.argmax(loud) / 100
    # master tap (per 10 ms by context frame)
    sr = acc.get("sr") or SR
    tap_f, tap_pk = [], []
    for f0, arr in acc["tap"]:
        for i, v in enumerate(arr):
            tap_f.append(f0 + i * 480)
            tap_pk.append(v)
    tap_f, tap_pk = np.array(tap_f), np.array(tap_pk)
    # context time -> wall: from rows (wall, currentTime)
    ctx_w = rows[:, 0] - rows[:, 1]
    drops = []
    # only the span where the engine plays: from the first loud block after play started to the end
    start_i = int(max(0, (first_loud - rec_wall) * 100)) + 100
    for s, e in runs(~loud):
        if s < start_i or e >= nb - 5:
            continue
        ms = int(e - s) * 10
        if ms <= min_ms:
            continue
        w0 = rec_wall + s / 100
        k = np.searchsorted(rows[:, 0], w0)
        if k <= 0 or k >= len(rows):
            continue
        if not (rows[k - 1, 2] > 0 and rows[min(k + 1, len(rows) - 1), 2] > 0):
            continue
        # the master by the audio clock around then
        c0 = w0 - np.median(ctx_w[max(0, k - 50):k + 1])
        kind = "device"
        if len(tap_f):
            sel = (tap_f / sr >= c0 - 0.3) & (tap_f / sr <= c0 + ms / 1000 + 0.3)
            if sel.any():
                quiet = tap_pk[sel] < thr
                # the master went quiet for at least half the drop: the page made the silence
                if quiet.sum() * 10 >= 0.5 * ms:
                    kind = "graph"
        drops.append({"wall": round(w0, 2), "t": round(w0 - first_loud, 1), "ms": ms, "kind": kind})
    played_s = (nb - start_i) / 100
    # graph-side silences from the tap alone (independent of the device recording)
    gsil = []
    if len(tap_f):
        q = tap_pk < thr
        for s, e in runs(q):
            if (e - s) * 10 > min_ms and s > 300 and e < len(q) - 5:
                gsil.append(int((e - s) * 10))
    # audio clock against wall clock: an audio thread that was late shows as currentTime lagging the wall
    drift = rows[:, 0] - rows[:, 1]
    jumps = np.diff(drift)
    clock_slips = [round(float(j) * 1000) for j in jumps if j > 0.04]
    gaps = acc["gaps"]
    # tab memory: max, and at each track start (flat per track = no copies kept)
    rss = acc.get("rss") or []
    starts = [p[0] for p in acc["posts"] if isinstance(p[2], dict) and p[2].get("type") == "track_start"]
    for p in acc["posts"]:
        if isinstance(p[2], list):
            starts += [p[0] for e in p[2] if isinstance(e, dict) and e.get("type") == "track_start"]
    at_start = [min(rss, key=lambda r: abs(r[0] - w))[1] for w in sorted(starts)] if rss else []
    mem = {"tab_rss_max_mb": max([r[1] for r in rss] or [0]), "tab_rss_at_track_start_mb": at_start,
           "tab_rss_slope_mb_per_track": round(float(np.polyfit(range(len(at_start)), at_start, 1)[0]), 1) if len(at_start) >= 3 else None}
    starve = [p for p in acc["posts"] if isinstance(p[2], dict) and p[2].get("type") in ("starve", "gap")]
    rep = {"played_min": round(played_s / 60, 1), "drops": drops, "drops_per_hour": round(len(drops) / (played_s / 3600), 1) if played_s > 0 else None,
           "device_drops": sum(1 for d in drops if d["kind"] == "device"), "graph_drops": sum(1 for d in drops if d["kind"] == "graph"),
           "graph_silences_ms": gsil[:50], "clock_slips_ms": clock_slips[:50], "clock_slip_count": len(clock_slips),
           "main_gaps_over_250": sum(1 for g in gaps if g[1] > 250), "main_gap_max_ms": round(max([g[1] for g in gaps] or [0])),
           "telemetry_posts": [[p[2].get("type"), p[2].get("value"), p[2].get("position")] for p in starve][:50],
           "first_play_vs_loud_s": round(first_loud - first_play, 2) if first_play else None,
           "notes": acc["notes"], "console": acc["console"][:20], **mem}
    json.dump(rep, open(os.path.join(out, "report.json"), "w"), indent=1)
    print(json.dumps({k: v for k, v in rep.items() if k not in ("console",)}, indent=1))
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", default="trance set 30 min")
    ap.add_argument("--set-minutes", type=int, default=0)
    ap.add_argument("--minutes", type=float, default=15)
    ap.add_argument("--visuals", default="none", help="none or a look (auto, studio, classic, flow, upgraded)")
    ap.add_argument("--decks-view", action="store_true")
    ap.add_argument("--assets", default="")
    ap.add_argument("--analyze-only", action="store_true")
    ap.add_argument("--bench", default="", help="decode, fetch, transfer or full: one part of a track load, repeated while a deck plays")
    ap.add_argument("--bench-every", type=float, default=8)
    ap.add_argument("--baseline", action="store_true", help="a plain tone instead of the DJ: the environment's own drops")
    a = ap.parse_args()
    if not a.analyze_only:
        asyncio.run(play(a))
    analyze(a.out)


if __name__ == "__main__":
    sys.exit(main())
