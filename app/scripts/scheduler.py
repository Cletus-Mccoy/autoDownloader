import json
import subprocess
import sys
import datetime
import os

RUNS_FILE = "/app/data/runs.json"
LOG_DIR = "/app/data/logs"

os.makedirs(LOG_DIR, exist_ok=True)
os.makedirs("/app/data", exist_ok=True)

def log_run(status, log_file, trigger="cron", failed_steps=None):
    run = {
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "status": status,
        "trigger": trigger,
        "log": log_file
    }
    if failed_steps:
        run["failed_steps"] = list(failed_steps)

    if os.path.exists(RUNS_FILE):
        try:
            with open(RUNS_FILE) as f:
                runs = json.load(f)
        except (json.JSONDecodeError, ValueError):
            runs = []
    else:
        runs = []

    runs.insert(0, run)

    with open(RUNS_FILE, "w") as f:
        json.dump(runs[:50], f, indent=2)  # keep last 50 runs


# The sorter files liked tracks into playlists; the downloader then collects
# whatever is in those playlists. Order matters — sorting after downloading
# would leave every newly filed track waiting a full day.
SORTER_ENABLED = os.getenv("VIBE_SORTER", "true").lower() == "true"
# Caps the nightly download of preview snippets. A backlog just drains over
# several nights rather than one run fetching thousands of files.
SORTER_MAX_NEW_AUDIO = os.getenv("VIBE_MAX_NEW_AUDIO", "50")
# Local import as a nightly step (scripts/vibe_local_import.py), after the
# retrain so it files with the newest model: "off" (default), "dry-run" (only
# report in the run log) or "execute". LOCAL_IMPORT_NIGHTLY_LIMIT caps the
# files per night, so a big import folder drains over several nights.
LOCAL_IMPORT_NIGHTLY = os.getenv("LOCAL_IMPORT_NIGHTLY", "off").strip().lower()
LOCAL_IMPORT_NIGHTLY_LIMIT = os.getenv("LOCAL_IMPORT_NIGHTLY_LIMIT", "200")
LOCAL_IMPORT_DIR = os.getenv("LOCAL_IMPORT_DIR", "/app/import")


LOCAL_TRAIN_FOLDERS = os.getenv("LOCAL_TRAIN_FOLDERS", "").strip()

# Resident DJ track analysis (scripts/dj_analyze.py) as a nightly step, after
# the library rescan so tonight's downloads are included: "off" (default) or
# "on". DJ_ANALYZE_NIGHTLY_LIMIT caps tracks per night (20-50 s each on a
# 4-core box with half the cores),
# so a big library drains over several nights.
DJ_ANALYZE_NIGHTLY = os.getenv("DJ_ANALYZE_NIGHTLY", "off").strip().lower()
DJ_ANALYZE_NIGHTLY_LIMIT = os.getenv("DJ_ANALYZE_NIGHTLY_LIMIT", "100")


def dj_analyze_argv():
    """The nightly DJ analysis command, or None when it is off."""
    if DJ_ANALYZE_NIGHTLY not in ("on", "true", "1", "yes"):
        return None
    return [sys.executable, "/app/scripts/dj_analyze.py", "--limit", str(DJ_ANALYZE_NIGHTLY_LIMIT)]


# Resident DJ learning (scripts/dj_learn.py) as a nightly step, after the DJ
# analysis so mixes of freshly analysed tracks get their self-check: "off"
# (default) or "on". Cheap: it touches nothing but dj.db.
DJ_LEARN_NIGHTLY = os.getenv("DJ_LEARN_NIGHTLY", "off").strip().lower()


def dj_learn_argv():
    """The nightly DJ learning command, or None when it is off."""
    if DJ_LEARN_NIGHTLY not in ("on", "true", "1", "yes"):
        return None
    return [sys.executable, "/app/scripts/dj_learn.py"]


def local_train_argv():
    """The nightly local-folder training command, or None when no folders are configured.
    Folder and batch size come from LOCAL_TRAIN_DIR/LOCAL_TRAIN_FOLDERS/LOCAL_TRAIN_MAX_NEW."""
    if not LOCAL_TRAIN_FOLDERS:
        return None
    return [sys.executable, "/app/scripts/vibe_local_train.py", "--nested"]


def local_import_argv():
    """The nightly local import command, or None when it is off or has no import folder."""
    if LOCAL_IMPORT_NIGHTLY not in ("dry-run", "execute") or not os.path.isdir(LOCAL_IMPORT_DIR):
        return None
    argv = [sys.executable, "/app/scripts/vibe_local_import.py", "--limit", str(LOCAL_IMPORT_NIGHTLY_LIMIT)]
    return argv + ["--execute"] if LOCAL_IMPORT_NIGHTLY == "execute" else argv


# Far above a normal night (it reads the tags of every download, about a third
# of a second per file on a NAS), so only a hung read ever reaches it.
GROUP_PLAYLISTS_TIMEOUT = 2 * 3600


def group_playlists_argv():
    """The nightly group membership command (writes data/vibe/group_playlists.json,
    and the .m3u export when GROUP_PLAYLISTS_M3U_DIR is set)."""
    return [sys.executable, "/app/scripts/vibe_groups.py", "nightly"]


# The Splits tab is made of stored proposals. Without this step they stayed as
# they were the last time somebody pressed the button: playlists that had been
# renamed or split since were still listed, with the old song counts.
SPLITS_TIMEOUT = 3600


def splits_steps():
    """Bring the proposed groups up to date: only playlists whose songs changed
    are looked at again, and only new groups get a name (when an LLM is set)."""
    script = "/app/scripts/vibe_groups.py"
    steps = [("Renewing the proposed groups", [sys.executable, script, "refresh"])]
    if os.getenv("VIBE_LLM_URL") and os.getenv("VIBE_LLM_MODEL"):
        steps.append(("Naming new groups", [sys.executable, script, "name", "--missing"]))
    return steps


# sys.executable, never a bare "python3": cron runs this with PATH=/usr/bin:/bin,
# where python3 is Debian's 3.13 with no packages. The 2026-09-17 03:00 run
# died in all three steps with ModuleNotFoundError that way.
def _step(name, argv, log, timeout=None):
    """Run one pipeline step. Returns True on success.

    Sorter failures are logged and stepped over: a broken model or expired
    auth must not stop the downloader from collecting what's already filed.
    """
    log.write(f"\n{'=' * 60}\n{name}\n{'=' * 60}\n")
    log.flush()
    try:
        proc = subprocess.run(argv, stdout=log, stderr=log, timeout=timeout)
    except subprocess.TimeoutExpired:
        log.write(f"\n{name} stopped after {timeout} s\n")
        log.flush()
        return False
    except Exception as e:
        log.write(f"\n{name} could not start: {e}\n")
        log.flush()
        return False
    if proc.returncode != 0:
        log.write(f"\n{name} exited {proc.returncode}\n")
        log.flush()
    return proc.returncode == 0


def _night_lock():
    """Keeps a split of a playlist from moving songs while this run reads and sorts
    them (vibe/nightlock.py). The run goes on without it when it cannot be had."""
    try:
        from vibe import nightlock
        return nightlock.for_the_run()
    except Exception as e:
        print(f"no lock for the nightly run: {e}")
        return None


def run_downloader():
    lock = _night_lock()
    ts = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    log_file = f"{LOG_DIR}/run_{ts}.log"

    with open(log_file, "w") as f:
        if SORTER_ENABLED:
            # Retrain first: tracks placed from the review queue since the last
            # run are new labels, and this is what turns your corrections into
            # a better model.
            # --nested is not optional here. Without it, thresholds are chosen
            # on the same data that scores them, and playlists that only look
            # good on their own data get to place tracks unattended: HARD TECH
            # measured 33% precision that way against a 90% target. It costs a
            # few extra minutes and it is the difference between a sorter you
            # can leave alone and one that quietly misfiles.
            _step("Retraining the sorter",
                  [sys.executable, "/app/scripts/vibe_train.py",
                   "--refresh-library", "--nested",
                   "--max-new-audio", SORTER_MAX_NEW_AUDIO], f)
            _step("Sorting liked tracks",
                  [sys.executable, "/app/scripts/vibe_route.py", "--execute",
                   "--no-refresh-library",
                   "--max-new-audio", SORTER_MAX_NEW_AUDIO], f)
            # Proposals for tracks already filed somewhere the model
            # disagrees with. Nothing moves here; the review page does that.
            _step("Finding misfiled tracks",
                  [sys.executable, "/app/scripts/vibe_remodel.py", "plan",
                   "--max-new-audio", SORTER_MAX_NEW_AUDIO], f)
            argv = local_train_argv()
            if argv:
                _step("Learning from local folders", argv, f)
            argv = local_import_argv()
            if argv:
                _step(f"Filing local files ({LOCAL_IMPORT_NIGHTLY})", argv, f)

        ok = _step("Downloading playlists",
                   [sys.executable, "/app/scripts/download.py"], f)

        failed = []
        if SORTER_ENABLED:
            # After the downloads, so tonight's new files get their path. Only
            # membership of the kept groups; it never splits again. A failure
            # keeps yesterday's group_playlists.json and does not fail the
            # download run: it shows in the log and in the run's failed_steps.
            # A hung NAS read must not hold up the rest of the night.
            if not _step("Updating group playlists", group_playlists_argv(), f, timeout=GROUP_PLAYLISTS_TIMEOUT):
                failed.append("group playlists")
            for name, argv in splits_steps():
                if not _step(name, argv, f, timeout=SPLITS_TIMEOUT):
                    failed.append(name.lower())
                    break

    if lock:
        lock.close()    # the DJ steps below can take hours and read no playlists
    log_run("success" if ok else "failed", log_file, failed_steps=failed)
    try:
        from musiclib import default_library
        default_library().scan()
    except Exception as e:
        print(f"library rescan failed: {e}")
    argv = dj_analyze_argv()
    if argv:
        with open(log_file, "a") as f:
            # a hung track or download must not keep the scheduler busy until the next night
            _step("Analysing tracks for the DJ", argv, f, timeout=int(DJ_ANALYZE_NIGHTLY_LIMIT) * 120 + 900)
    argv = dj_learn_argv()
    if argv:
        with open(log_file, "a") as f:
            _step("DJ learning from your feedback", argv, f, timeout=3600)


if __name__ == "__main__":
    run_downloader()