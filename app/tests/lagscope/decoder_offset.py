"""Decoder offset per file: where Chrome puts a track's kicks against the
analysed beat grid, two ways, next to what the MP3 header says.

    python decoder_offset.py --base http://127.0.0.1:8099 --library /data/library.db \
        --secure --tracks 1860,1915,... --out /out/decoder.json

- decodeAudioData: the whole file decoded by Chrome; the analysed beats of a
  steady stretch (middle of the track) against the kick starts in that
  audio (low band < 150 Hz: per beat the kick attack at half its peak; median over up to 160 beats).
- the audio element: the file played (muted graph, AudioWorklet recorder)
  from the middle of the track for 8 s; positions from el.currentTime polled
  against the context clock (a straight-line fit), the same beats against
  the recorded kicks. This is the path the decks use.
- the header: Xing/Info + LAME tag (encoder delay and padding), ID3v2 size.
  ffmpeg (the analysis) skips encoder delay + 529 decoder samples when the
  LAME tag is there; a decoder that does not starts that much later.
"""

import argparse
import asyncio
import json
import os
import sqlite3
import statistics

PAGE_JS = r"""
async ([id, secure]) => {
  // Kick attack per beat in a low band (< 150 Hz): within +-60 ms of the beat the
  // peak of a 2 ms envelope, then back to the first sample at half that peak.
  // No "clear kick" threshold: the median over many beats carries it.
  const lowBand = async (l, r, sr) => {
    const oc = new OfflineAudioContext(1, l.length, sr);
    const b = oc.createBuffer(1, l.length, sr); const m = b.getChannelData(0);
    for (let i = 0; i < l.length; i++) m[i] = 0.5 * (l[i] + r[i]);
    const s = oc.createBufferSource(); s.buffer = b;
    const f1 = oc.createBiquadFilter(); f1.type = 'lowpass'; f1.frequency.value = 150;
    const f2 = oc.createBiquadFilter(); f2.type = 'lowpass'; f2.frequency.value = 150;
    s.connect(f1).connect(f2).connect(oc.destination); s.start();
    const y = (await oc.startRendering()).getChannelData(0);
    const env = new Float32Array(y.length), a = Math.exp(-1 / (0.002 * sr));
    let e = 0; for (let i = 0; i < y.length; i++) { e = Math.max(Math.abs(y[i]), e * a); env[i] = e; }
    return env;
  };
  const votes = (env, sr, beatFrames) => {
    const w = Math.round(0.06 * sr), v = [];
    for (const f of beatFrames) {
      if (f - 2 * w < 0 || f + w >= env.length) continue;
      let pk = f - w; for (let i = f - w; i <= f + w; i++) if (env[i] > env[pk]) pk = i;
      const floor = Math.min(...[f - 2 * w, f - w].map(i => env[i]));
      if (env[pk] < 2 * floor + 1e-6) continue;          // no rise at all here (a break)
      let k = Math.max(f - 2 * w, pk - w); while (k < pk && env[k] < 0.5 * env[pk]) k++;
      v.push((k - f) / sr * 1000);
    }
    v.sort((x, y) => x - y);
    return v;
  };
  const stat = v => v.length >= 8 ? { ms: v[v.length >> 1], iqr: v[Math.floor(v.length * 0.75)] - v[Math.floor(v.length * 0.25)], n: v.length } : { ms: null, n: v.length };
  const grid = await (await fetch(`/api/dj/tracks/${id}`)).json();
  const beats = (grid.beats || []).map(Number);
  const dur = grid.duration || beats[beats.length - 1];
  const mid = beats.filter(b => b > dur * 0.35 && b < dur * 0.65);
  const out = { id, bpm: grid.bpm, n_beats: beats.length, analysis_version: grid.analysis_version || grid.version || null };
  // 1. decodeAudioData
  const buf = await (await fetch(`/api/stream/${id}`)).arrayBuffer();
  const off = new OfflineAudioContext(2, 44100, 44100);
  const ab = await off.decodeAudioData(buf.slice(0));
  const sr = ab.sampleRate, L = ab.getChannelData(0), R = ab.numberOfChannels > 1 ? ab.getChannelData(1) : L;
  out.decoded = { sr, seconds: ab.duration };
  const midBeats = mid.slice(0, 160);
  const f0 = Math.max(0, Math.round((midBeats[0] - 1) * sr)), f1 = Math.min(L.length, Math.round((midBeats[midBeats.length - 1] + 1) * sr));
  const envD = await lowBand(L.subarray(f0, f1), R.subarray(f0, f1), sr);
  const d = stat(votes(envD, sr, midBeats.map(b => Math.round(b * sr) - f0)));
  out.decode_ms = d.ms; out.decode_iqr_ms = d.iqr; out.decode_votes = d.n;
  // 2. the audio element (only where AudioWorklet exists: a secure origin)
  if (secure) {
    const ctx = new AudioContext({ latencyHint: 'playback' });
    const el = new Audio(); el.preload = 'auto'; el.src = `/api/stream/${id}`;
    const src = ctx.createMediaElementSource(el);
    const W = `class T extends AudioWorkletProcessor { constructor(){super(); this.b=[]; this.f=null; this.port.onmessage=()=>{this.port.postMessage({f:this.f,b:this.b}); this.b=[];};}
      process(i){ const x=i[0]; if(x&&x.length){ if(this.f===null) this.f=currentFrame; const l=x[0], r=x.length>1?x[1]:x[0]; const a=new Float32Array(l.length*2); a.set(l,0); a.set(r,l.length); this.b.push(a);} return true; } }
      registerProcessor('t', T);`;
    await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([W], { type: 'text/javascript' })));
    const node = new AudioWorkletNode(ctx, 't'); src.connect(node); const g = ctx.createGain(); g.gain.value = 0; node.connect(g).connect(ctx.destination);
    await new Promise(r => { el.addEventListener('canplay', r, { once: true }); el.load(); });
    const b0 = mid[Math.floor(mid.length / 2)] || dur / 2;
    el.currentTime = b0 - 1.5;
    await new Promise(r => el.addEventListener('seeked', r, { once: true }));
    await ctx.resume(); await el.play();
    const pairs = [];
    const t0 = performance.now();
    await new Promise(r => { const iv = setInterval(() => { pairs.push([ctx.currentTime, el.currentTime]); if (performance.now() - t0 > 14000) { clearInterval(iv); r(); } }, 20); });
    el.pause();
    const data = await new Promise(r => { node.port.onmessage = e => r(e.data); node.port.postMessage(0); });
    ctx.close();
    // pos = a + t: fit only the offset (rate 1), skipping the first 0.5 s after play
    const ps = pairs.filter(([t]) => t > pairs[0][0] + 0.5);
    const offs = ps.map(([t, p]) => p - t).sort((x, y) => x - y);
    const a = offs[offs.length >> 1];
    const csr = ctx.sampleRate, chunks = data.b, n = chunks.reduce((s, c) => s + c.length / 2, 0);
    const l = new Float32Array(n), r = new Float32Array(n); let k = 0;
    for (const c of chunks) { const h = c.length / 2; l.set(c.subarray(0, h), k); r.set(c.subarray(h), k); k += h; }
    const fr0 = data.f;              // context frame of l[0]
    const bs = beats.filter(b => b > ps[0][1] + 0.2 && b < ps[ps.length - 1][1] - 0.2).map(b => Math.round((b - a) * csr) - fr0);
    const envE = await lowBand(l, r, csr);
    const st = stat(votes(envE, csr, bs));
    out.element_ms = st.ms; out.element_iqr_ms = st.iqr; out.element_votes = st.n;
    out.element_poll_jitter_ms = (offs[Math.floor(offs.length * 0.9)] - offs[Math.floor(offs.length * 0.1)]) * 1000;
  }
  return out;
}
"""


def mp3_header(path):
    """ID3v2 size, Xing/Info + LAME tag: encoder delay and padding (samples)."""
    with open(path, "rb") as f:
        head = f.read(200000)
    info = {"id3v2_bytes": 0}
    i = 0
    if head[:3] == b"ID3":
        sz = head[6:10]
        i = 10 + ((sz[0] << 21) | (sz[1] << 14) | (sz[2] << 7) | sz[3])
        info["id3v2_bytes"] = i
    while i < len(head) - 4 and not (head[i] == 0xFF and (head[i + 1] & 0xE0) == 0xE0):
        i += 1
    info["first_frame_at"] = i
    fr = head[i:i + 2000]
    for tag in (b"Xing", b"Info"):
        j = fr.find(tag)
        if 0 <= j < 200:
            info["xing"] = tag.decode()
            k = fr.find(b"LAME", j)
            if k < 0:
                k = fr.find(b"Lavc", j)
            if 0 <= k < j + 200:
                info["encoder"] = fr[k:k + 9].decode("latin1", "replace").strip("\x00 ")
                d = fr[k + 21:k + 24]
                info["enc_delay"] = (d[0] << 4) | (d[1] >> 4)
                info["enc_padding"] = ((d[1] & 0x0F) << 8) | d[2]
            break
    if "xing" not in info and fr.find(b"VBRI") >= 0:
        info["xing"] = "VBRI"
    return info


async def main_async(a):
    from playwright.async_api import async_playwright
    con = sqlite3.connect(f"file:{a.library}?mode=ro&immutable=1", uri=True)
    cols = [r[1] for r in con.execute("pragma table_info(tracks)")]
    res = []
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
        page = await b.new_page()
        await page.route("**/api/dj/event*", lambda r: r.fulfill(status=204, body="") if r.request.method == "POST" else r.continue_())
        base = a.base
        if a.secure:
            import sys
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from lagscope import forward_local
            base = await forward_local(a.base)
        await page.goto(base + "/", wait_until="load")
        secure = await page.evaluate("window.isSecureContext")
        for tid in [int(x) for x in a.tracks.split(",")]:
            row = dict(zip(cols, con.execute("select * from tracks where id=?", (tid,)).fetchone()))
            rel = row.get("relpath") or row.get("path")
            r = {"id": tid, "relpath": rel, "secure": secure}
            path = os.path.join(row["root"], rel) if rel else None   # mount the music at the app's roots (read only)
            if path and os.path.exists(path):
                r["header"] = mp3_header(path)
            for attempt in (1, 2):
                try:
                    r.update(await page.evaluate(PAGE_JS, [tid, secure]))
                    r.pop("error", None)
                    break
                except Exception as e:     # one bad file must not stop the list
                    r["error"] = str(e)[:200]
            print(json.dumps({k: v for k, v in r.items() if k != "relpath"}), flush=True)
            res.append(r)
        await b.close()
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--library", required=True)
    ap.add_argument("--secure", action="store_true", help="via a local 127.0.0.1 forward: AudioWorklet on, the element path is measured too")
    ap.add_argument("--tracks", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = asyncio.run(main_async(a))
    d = [r["decode_ms"] for r in res if r.get("decode_ms") is not None]
    e = [r["element_ms"] for r in res if r.get("element_ms") is not None]
    summary = {"decode_ms": {"median": statistics.median(d), "min": min(d), "max": max(d)} if d else None,
               "element_ms": {"median": statistics.median(e), "min": min(e), "max": max(e)} if e else None}
    print("SUMMARY", json.dumps(summary))
    with open(a.out, "w") as f:
        json.dump({"tracks": res, "summary": summary}, f, indent=1)


if __name__ == "__main__":
    main()
