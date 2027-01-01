"""One lock between the nightly run and a split that is moving songs.

The run reads the playlists one by one. A song that moves in between can be
missing from both, and the sorter would file it again. So the run holds this
lock while it reads, sorts and downloads, and a split takes its side of it for
one edit at a time: the run waits for that one edit, the split for the run.

The system drops the lock when a process ends, so a crash never leaves one.
Standard library only: the web app and the scheduler both import this.
"""

import os
import time

from . import config

FILE = "nightly.lock"


def take(data_dir=None, exclusive=False):
    """The open lock file (close it to let go), or None while the other side has
    it. Where files cannot be locked everything goes on as without a lock."""
    folder = data_dir or config.DATA_DIR
    os.makedirs(folder, exist_ok=True)
    f = open(os.path.join(folder, FILE), "a", encoding="utf-8")
    try:
        import fcntl
        fcntl.flock(f, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    except (ImportError, OSError):
        pass
    return f


def for_the_run(wait=300):
    """The nightly run's side. One edit takes seconds; a run never waits longer
    than `wait` for it, so a hung request cannot cost a night."""
    until = time.monotonic() + wait
    while True:
        lock = take(exclusive=True)
        if lock is not None or time.monotonic() >= until:
            return lock
        time.sleep(1)
