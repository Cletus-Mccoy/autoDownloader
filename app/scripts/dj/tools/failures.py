"""Files a fill tool could not measure, so a nightly run with --limit does not try the same ones first every night.

The sidecar file keeps them under a key of its own, {track_id: {"size", "at"}}, which its readers do not look at.
A failed file is tried again when it changed (another size) or after RETRY_DAYS (a disk that had a bad night).
A file that is not there at all is no failure of the file: nothing is recorded for it, or one night without the
music folder would put the whole library on this list.
Nor is it the file's fault when nothing can be measured at all (no ffmpeg, a share that gives read errors): a Run
waits with its failures until a file works again, and after STOP_AFTER of them in a row it stops without recording them.
"""
import time

RETRY_DAYS = 30
STOP_AFTER = 10


def resting(failures, key, size, now=None):
    """True while this file's last failure still counts."""
    last = failures.get(key)
    return isinstance(last, dict) and last.get("size") == size and (now or time.time()) - last.get("at", 0) < RETRY_DAYS * 86400


def record(failures, key, size, now=None):
    failures[key] = {"size": size, "at": round(now or time.time())}


class Run:
    """The failures of one run of a fill tool, recorded in `failures` once it is clear that the files are to blame."""

    def __init__(self, failures):
        self.failures, self.waiting, self.why = failures, [], ""

    def failed(self, key, size, error=None):
        """One more failure; True when the run has to stop (`why` says it)."""
        if isinstance(error, FileNotFoundError) and error.filename in ("ffmpeg", "ffprobe"):
            self.why = f"{error.filename} is not there"
        else:
            self.waiting.append((key, size))
            if len(self.waiting) >= STOP_AFTER:
                self.why = f"{len(self.waiting)} files in a row could not be measured"
        if self.why:
            self.waiting = []
        return bool(self.why)

    def worked(self, key):
        """A file was measured: the failures before it were the files' own."""
        self.settle()
        self.failures.pop(key, None)

    def settle(self):
        for key, size in self.waiting:
            record(self.failures, key, size)
        self.waiting = []
