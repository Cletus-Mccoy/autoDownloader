"""Render every trick of dj_tricks_demo.html on a real track, headless, and
write one WAV per trick (a listening check, not a test). Same pipe protocol
as run_page.py.

    python3 tricks_demo_render.py <chrome> <audio file> <bpm> <downbeat s> <out dir>
"""

import base64
import fcntl
import json
import os
import subprocess
import sys
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    chrome, audio, bpm, at, out = sys.argv[1:6]
    os.makedirs(out, exist_ok=True)
    url = "file://" + os.path.join(HERE, "dj_tricks_demo.html") + "?" + urllib.parse.urlencode(
        {"src": "file://" + os.path.abspath(audio), "bpm": bpm, "at": at})
    r_in, w_in = os.pipe()
    r_out, w_out = os.pipe()

    def child_fds():
        a, b = fcntl.fcntl(r_in, fcntl.F_DUPFD, 10), fcntl.fcntl(w_out, fcntl.F_DUPFD, 10)
        os.dup2(a, 3)
        os.dup2(b, 4)

    proc = subprocess.Popen([chrome, "--headless", "--no-sandbox", "--disable-gpu", "--allow-file-access-from-files",
                             "--remote-debugging-pipe", "--no-first-run", "--mute-audio", "about:blank"],
                            preexec_fn=child_fds, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=False)
    os.close(r_in)
    os.close(w_out)
    buf, ids = b"", [0]

    def call(method, params=None, session=None, timeout=60):
        nonlocal buf
        ids[0] += 1
        msg = {"id": ids[0], "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        os.write(w_in, json.dumps(msg).encode() + b"\0")
        end = time.time() + timeout
        while time.time() < end:
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                m = json.loads(raw)
                if m.get("id") == ids[0]:
                    return m
            buf += os.read(r_out, 1 << 20)
        raise TimeoutError(method)

    def evaluate(expr, session):
        return call("Runtime.evaluate", {"expression": expr, "returnByValue": True}, session)["result"]["result"].get("value")

    try:
        target = call("Target.createTarget", {"url": "about:blank"})["result"]["targetId"]
        session = call("Target.attachToTarget", {"targetId": target, "flatten": True})["result"]["sessionId"]
        call("Page.navigate", {"url": url}, session)
        deadline, text = time.time() + 900, "RUNNING"
        while time.time() < deadline:
            time.sleep(1)
            text = evaluate("document.getElementById('result').textContent", session) or "RUNNING"
            if not text.startswith("RUNNING"):
                break
        print(text)
        n = evaluate("window.demo.length", session) or 0
        for i in range(n):
            item = evaluate(f"JSON.stringify({{label: window.demo[{i}].label, ok: window.demo[{i}].ok, wav: window.demo[{i}].wav}})", session)
            d = json.loads(item)
            with open(os.path.join(out, f"{i:02d}_{d['label']}.wav"), "wb") as f:
                f.write(base64.b64decode(d["wav"]))
            print(f"{i:02d}_{d['label']}.wav{'' if d['ok'] else ' (skipped: plain track)'}")
    finally:
        try:
            call("Browser.close", timeout=5)
        except (OSError, TimeoutError):
            pass
        proc.kill()


if __name__ == "__main__":
    main()
