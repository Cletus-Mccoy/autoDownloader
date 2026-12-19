"""Open a test page in headless Chromium and wait for its #result to finish.

Talks to the browser over --remote-debugging-pipe (JSON messages split by NUL
bytes on fds 3 and 4), so it needs nothing beyond the standard library. Not
--dump-dom: that dumps on page load (or on a --timeout that pauses the page's
clock), before async work such as an OfflineAudioContext render is done.

    python3 run_page.py <chrome binary> <page.html> [timeout seconds]
prints the final text of #result (PASS ... / FAIL ...).
"""

import fcntl
import json
import os
import subprocess
import sys
import time


def run_page(chrome, page, timeout=60, extra_args=()):
    r_in, w_in = os.pipe()      # we write -> chrome reads fd 3
    r_out, w_out = os.pipe()    # chrome writes fd 4 -> we read
    args = [chrome, "--headless", "--no-sandbox", "--disable-gpu", "--allow-file-access-from-files",
            "--autoplay-policy=no-user-gesture-required", "--remote-debugging-pipe",
            "--no-first-run", "--mute-audio", *extra_args, "about:blank"]

    def child_fds():
        # Move both ends out of the way first: either may already be fd 3 or 4.
        a, b = fcntl.fcntl(r_in, fcntl.F_DUPFD, 10), fcntl.fcntl(w_out, fcntl.F_DUPFD, 10)
        os.dup2(a, 3)
        os.dup2(b, 4)

    proc = subprocess.Popen(args, preexec_fn=child_fds,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=False)
    os.close(r_in)
    os.close(w_out)
    buf = b""
    msg_id = 0

    def send(method, params=None, session=None):
        nonlocal msg_id
        msg_id += 1
        m = {"id": msg_id, "method": method, "params": params or {}}
        if session:
            m["sessionId"] = session
        os.write(w_in, json.dumps(m).encode() + b"\0")
        return msg_id

    def wait_for(want_id, deadline):
        nonlocal buf
        while time.time() < deadline:
            while b"\0" in buf:
                raw, buf = buf.split(b"\0", 1)
                m = json.loads(raw)
                if m.get("id") == want_id:
                    return m
            chunk = os.read(r_out, 1 << 16)
            if not chunk:
                raise RuntimeError("chromium closed the pipe")
            buf += chunk
        raise TimeoutError("no answer from chromium")

    deadline = time.time() + timeout
    try:
        target = wait_for(send("Target.createTarget", {"url": "about:blank"}), deadline)["result"]["targetId"]
        session = wait_for(send("Target.attachToTarget", {"targetId": target, "flatten": True}), deadline)["result"]["sessionId"]
        url = "file://" + os.path.abspath(page)
        wait_for(send("Page.navigate", {"url": url}, session), deadline)
        text = "RUNNING"
        while time.time() < deadline:
            time.sleep(0.25)
            res = wait_for(send("Runtime.evaluate", {
                "expression": "(document.getElementById('result') || {}).textContent || 'RUNNING'",
                "returnByValue": True}, session), deadline)
            text = res.get("result", {}).get("result", {}).get("value", "RUNNING")
            if not text.startswith("RUNNING"):
                return text
        return "FAIL timeout, last: " + text
    finally:
        try:
            send("Browser.close")
        except OSError:
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        os.close(w_in)
        os.close(r_out)


if __name__ == "__main__":
    print(run_page(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 60))
