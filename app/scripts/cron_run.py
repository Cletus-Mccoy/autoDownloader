"""Start the nightly scheduler from cron with the container's environment.

Debian's cron gives a job an almost empty environment, so every setting the
deploy passes to the container (DJ_ANALYZE_NIGHTLY, DJ_LEARN_NIGHTLY,
VIBE_LLM_URL, LOCAL_IMPORT_NIGHTLY, ...) was missing at 03:00 and the scheduler
ran on its defaults. PID 1 still holds the environment the container was
started with: read it from there, so no value is written to disk.
"""
import os
import sys

SCHEDULER = "/app/scripts/scheduler.py"
CONTAINER_ENV = "/proc/1/environ"


def container_env(path=CONTAINER_ENV):
    """The environment of PID 1 as a dict; empty when it cannot be read."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as e:
        print(f"[cron] container environment not readable, using defaults: {e}", flush=True)
        return {}
    pairs = (item.partition(b"=") for item in raw.split(b"\0") if b"=" in item)
    return {os.fsdecode(k): os.fsdecode(v) for k, _, v in pairs if k}


def main():
    env = {**os.environ, **container_env()}
    os.execve(sys.executable, [sys.executable, SCHEDULER], env)


if __name__ == "__main__":
    main()
