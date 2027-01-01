"""Tier 2's throttled link: a TCP proxy that makes a local player look like the listener's remote Tailscale path.

    python shaper.py --listen 127.0.0.1:18118 --to 127.0.0.1:8118 --mbit 10 --rtt 60 --jitter 15 [--log stats.json]

Both directions get half the round trip (rtt/2 ms) plus jitter (normal, sd `jitter` ms, per chunk, order kept);
the way down (player -> browser) is one shared bottleneck of `mbit` Mbit/s for every connection together,
as one home uplink is. Runs in a throwaway container on the test host (host network, loopback only).
"""

import argparse
import asyncio
import json
import random
import time


class Link:
    def __init__(self, mbit, rtt, jitter, seed):
        self.rate = mbit * 1e6 / 8          # bytes per second, the way down
        self.one_way = rtt / 2000.0
        self.jitter = jitter / 1000.0
        self.free_at = 0.0                  # when the bottleneck has sent everything queued
        self.rng = random.Random(seed)
        self.stats = {"conns": 0, "down_bytes": 0, "up_bytes": 0, "max_queue_s": 0.0}

    def delay(self):
        return max(0.0, self.one_way + self.rng.gauss(0, self.jitter))


async def pipe(reader, writer, link, down):
    """Copy reader -> writer, each chunk delivered at its shaped time (never before the previous one)."""
    q = asyncio.Queue()
    last = [0.0]

    async def deliver():
        while True:
            item = await q.get()
            if item is None:
                break
            at, data = item
            wait = at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                writer.write(data)
                await writer.drain()
            except (ConnectionError, RuntimeError):
                break
        try:
            writer.close()
        except Exception:
            pass

    task = asyncio.ensure_future(deliver())
    try:
        while True:
            data = await reader.read(16384)
            if not data:
                break
            now = time.monotonic()
            if down:
                start = max(now, link.free_at)
                link.free_at = start + len(data) / link.rate
                link.stats["max_queue_s"] = max(link.stats["max_queue_s"], round(link.free_at - now, 2))
                link.stats["down_bytes"] += len(data)
                at = link.free_at + link.delay()
            else:
                link.stats["up_bytes"] += len(data)
                at = now + link.delay()
            at = max(at, last[0])
            last[0] = at
            await q.put((at, data))
    except (ConnectionError, asyncio.CancelledError):
        pass
    await q.put(None)
    await task


async def main(a):
    link = Link(a.mbit, a.rtt, a.jitter, a.seed)
    th, tp = a.to.rsplit(":", 1)

    async def handle(cr, cw):
        link.stats["conns"] += 1
        try:
            ur, uw = await asyncio.open_connection(th, int(tp))
        except OSError:
            cw.close()
            return
        await asyncio.gather(pipe(cr, uw, link, False), pipe(ur, cw, link, True))

    lh, lp = a.listen.rsplit(":", 1)
    srv = await asyncio.start_server(handle, lh, int(lp))
    print(f"shaper {a.listen} -> {a.to}: {a.mbit} Mbit/s down, {a.rtt} ms RTT, jitter {a.jitter} ms", flush=True)
    while True:
        await asyncio.sleep(5)
        if a.log:
            with open(a.log, "w") as f:
                json.dump(dict(link.stats, mbit=a.mbit, rtt=a.rtt, jitter=a.jitter), f)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", required=True)
    ap.add_argument("--to", required=True)
    ap.add_argument("--mbit", type=float, default=10)
    ap.add_argument("--rtt", type=float, default=60)
    ap.add_argument("--jitter", type=float, default=15)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--log", default="")
    asyncio.run(main(ap.parse_args()))
