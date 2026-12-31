"""Files a fill tool could not measure, so a nightly run with --limit does not try the same ones first every night.

The sidecar file keeps them under a key of its own, {track_id: {"size", "at"}}, which its readers do not look at.
A failed file is tried again when it changed (another size) or after RETRY_DAYS (a disk that had a bad night).
A file that is not there at all is no failure of the file: nothing is recorded for it, or one night without the
music folder would put the whole library on this list.
"""
import time

RETRY_DAYS = 30


def resting(failures, key, size, now=None):
    """True while this file's last failure still counts."""
    last = failures.get(key)
    return isinstance(last, dict) and last.get("size") == size and (now or time.time()) - last.get("at", 0) < RETRY_DAYS * 86400


def record(failures, key, size, now=None):
    failures[key] = {"size": size, "at": round(now or time.time())}
