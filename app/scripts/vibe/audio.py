"""Fetch and cache a short audio snippet per track via yt-dlp.

One 60s mono 16kHz WAV from the middle of each track, keyed by videoId, so a
track is never downloaded twice. This is the slow stage; everything after it
runs off the cache in seconds.

Auth reuses the service's existing cookie path (headers_auth.json -> Netscape
cookies file) rather than introducing a second credential route.
"""

import datetime
import json
import os
import shutil
import subprocess
import sys
import threading

from concurrent.futures import ThreadPoolExecutor
from itertools import zip_longest

from download import get_cookie_header, player_client_args, write_cookies_file

from . import config

_print_lock = threading.Lock()


def yt_dlp_binary():
    """Prefer the yt-dlp installed alongside this interpreter.

    Whatever is first on PATH is often an unrelated, much older install (a
    stale conda one here), and an out-of-date yt-dlp fails YouTube's signature
    challenge — it reports "Requested format is not available" and only
    storyboard images remain. The venv copy is the one kept current alongside
    yt-dlp-ejs, so resolve that first.
    """
    scripts_dir = os.path.dirname(sys.executable)
    for name in ("yt-dlp.exe", "yt-dlp"):
        candidate = os.path.join(scripts_dir, name)
        if os.path.exists(candidate):
            return candidate
    found = shutil.which("yt-dlp")
    if not found:
        raise RuntimeError("yt-dlp not found next to the interpreter or on PATH")
    return found


def snippet_path(video_id):
    """Where this track's snippet is, or would be written.

    Returns an existing cached file in any supported format, so a cache full
    of the older WAVs keeps working; falls back to the current format for
    anything not yet fetched.
    """
    for extension in config.SNIPPET_EXTENSIONS:
        candidate = os.path.join(config.AUDIO_DIR, f"{video_id}.{extension}")
        if os.path.exists(candidate) and os.path.getsize(candidate) > 0:
            return candidate
    return os.path.join(config.AUDIO_DIR,
                        f"{video_id}.{config.SNIPPET_FORMAT}")


def is_cached(video_id):
    return any(
        os.path.exists(p) and os.path.getsize(p) > 0
        for p in (os.path.join(config.AUDIO_DIR, f"{video_id}.{ext}")
                  for ext in config.SNIPPET_EXTENSIONS))


def _window(duration_seconds):
    """Centre window of SNIPPET_SECONDS. Short/unknown tracks start at 0."""
    length = config.SNIPPET_SECONDS
    if not duration_seconds or duration_seconds <= length:
        return 0, length
    start = int(duration_seconds / 2 - length / 2)
    return start, start + length


def _prepare_cookies():
    cookie = get_cookie_header()
    if not cookie:
        print("⚠ No auth cookies found — snippet downloads will likely fail. "
              "Authenticate via the web UI first.")
        return None
    # The downloader's jar, not a second one: two jars for one session drift
    # apart as yt-dlp rotates tokens in whichever it used last.
    return write_cookies_file(cookie)


# Videos YouTube reports as unavailable (removed, private, region-locked) are
# remembered here with a retry date. Without it every one of them burned a
# slot of the nightly --max-new-audio cap again the next night, forever: 12 of
# the 50 slots on 2026-09-18 went to tracks that can never be fetched.
UNAVAILABLE_FILE = "unavailable.json"
RETRY_AFTER_DAYS = int(os.getenv("VIBE_UNAVAILABLE_RETRY_DAYS", "30"))


def _unavailable_path():
    return os.path.join(config.DATA_DIR, UNAVAILABLE_FILE)


def load_unavailable():
    try:
        with open(_unavailable_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def skip_until_retry(tracks):
    """Split tracks into (worth trying, skipped-as-unavailable)."""
    now = datetime.datetime.utcnow().isoformat()
    marks = load_unavailable()
    go, skipped = [], []
    for t in tracks:
        retry = marks.get(t["videoId"], {}).get("retry_after")
        (skipped if retry and retry > now else go).append(t)
    return go, skipped


def mark_unavailable(video_ids):
    if not video_ids:
        return
    marks = load_unavailable()
    now = datetime.datetime.utcnow()
    retry = (now + datetime.timedelta(days=RETRY_AFTER_DAYS)).isoformat()
    for vid in video_ids:
        marks[vid] = {"failed_at": now.isoformat(), "retry_after": retry}
    config.ensure_dirs()
    tmp = _unavailable_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(marks, f, indent=2)
    os.replace(tmp, _unavailable_path())


def fetch_one(track, cookies_path=None):
    """Download one snippet. Returns the path, or None on failure."""
    video_id = track["videoId"]
    if is_cached(video_id):
        return snippet_path(video_id)

    start, end = _window(track.get("duration_seconds"))
    cmd = [
        yt_dlp_binary(),
        "-f", "bestaudio/best",
        "--no-playlist",
        "--download-sections", f"*{start}-{end}",
        "--force-keyframes-at-cuts",
        # Keep stereo at the source rate: the embedder downmixes and resamples
        # on load, and storing the embedder's input instead made previews
        # sound broken for no saving in size.
        "-x", "--audio-format", config.SNIPPET_FORMAT,
        "--audio-quality", config.SNIPPET_BITRATE,
        "--output", os.path.join(config.AUDIO_DIR, "%(id)s.%(ext)s"),
        *player_client_args(),
        "--no-warnings",
        "--ignore-errors",
        "--no-abort-on-error",
        "--sleep-interval", "1",
        "--max-sleep-interval", "3",
        f"https://music.youtube.com/watch?v={video_id}",
    ]
    if shutil.which("node"):
        cmd.extend(["--js-runtimes", "node"])
    if cookies_path:
        cmd.extend(["--cookies", cookies_path])

    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return None

    return snippet_path(video_id) if is_cached(video_id) else None


# Songs cut out of the downloads per run. No YouTube request, so far above the
# fetch cap; it only keeps a first night from embedding a whole library at once.
MAX_FROM_DOWNLOADS = int(os.getenv("VIBE_MAX_NEW_FROM_DOWNLOADS", "400"))


def cut_from_file(path, video_id):
    """The snippet fetch_one would download, cut out of the song's own file. None when unreadable."""
    out = os.path.join(config.AUDIO_DIR, f"{video_id}.{config.SNIPPET_FORMAT}")
    tmp = os.path.join(config.AUDIO_DIR, f"{video_id}.part.{config.SNIPPET_FORMAT}")
    try:
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "csv=p=0", path], capture_output=True, text=True, timeout=60)
        start, end = _window(float(probe.stdout.strip() or 0))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-t", str(end - start),
                        "-i", path, "-vn", "-b:a", config.SNIPPET_BITRATE, tmp],
                       capture_output=True, check=True, timeout=120)
        os.replace(tmp, out)
        return out
    except (OSError, ValueError, subprocess.SubprocessError):
        try:
            os.remove(tmp)
        except OSError:
            pass
        return None


def from_downloads(tracks):
    """({videoId: snippet}, the ids left for a later run) for the tracks that are
    downloaded already: no reason to ask YouTube for a minute of a song on the disk."""
    from . import pieces
    sources = pieces.downloaded_files() if tracks else {}
    own = [t for t in tracks if t["videoId"] in sources]
    todo = spread_over_labels(own)[:MAX_FROM_DOWNLOADS]
    made = {}
    for t in todo:
        path = cut_from_file(sources[t["videoId"]], t["videoId"])
        if path:
            made[t["videoId"]] = path
    if own:
        print(f"  {len(made)} cut from the downloaded files"
              + (f", {len(own) - len(todo)} left for a later run" if len(own) > len(todo) else ""))
    return made, {t["videoId"] for t in own} - {t["videoId"] for t in todo}


def spread_over_labels(tracks):
    """Reorder tracks so the playlists ("label") take turns.

    The labelled tracks come playlist by playlist, so cutting the list at the
    nightly cap gave a first run 50 tracks of the first playlist only, and
    training needs at least two. Order within a playlist is kept; tracks
    without a label form one group and keep their order too.
    """
    groups = {}
    for track in tracks:
        groups.setdefault(track.get("label"), []).append(track)
    return [t for turn in zip_longest(*groups.values())
            for t in turn if t is not None]


def fetch_many(tracks, workers=3, max_new=None):
    """Fetch snippets for many tracks. Returns {videoId: path} for successes.

    Only videoIds without a cached snippet are fetched, so a repeat run costs
    nothing for material already seen — steady state is one download per newly
    liked track, ever.

    max_new caps how many new downloads a single run may make, so a scheduled
    job can't balloon. What gets skipped is reported rather than silently
    dropped; the next run picks it up. A capped run spreads the cap over the
    playlists, so training can start on a partly filled cache.

    Workers default low on purpose: YouTube throttles parallel clients, and a
    rate-limited run poisons the cache with failures rather than going faster.
    """
    binary = yt_dlp_binary()
    version = subprocess.run([binary, "--version"], capture_output=True,
                             text=True).stdout.strip()
    print(f"Using {binary} ({version})")

    config.ensure_dirs()
    cookies_path = _prepare_cookies()

    pending = [t for t in tracks if not is_cached(t["videoId"])]
    cached = {t["videoId"]: snippet_path(t["videoId"])
              for t in tracks if is_cached(t["videoId"])}
    # A file that cannot be read still gets its chance at YouTube below.
    own, waiting = from_downloads(pending)
    cached.update(own)
    pending = [t for t in pending if t["videoId"] not in own and t["videoId"] not in waiting]
    pending, unavailable = skip_until_retry(pending)
    if unavailable:
        print(f"  {len(unavailable)} skipped as unavailable (retried after "
              f"{RETRY_AFTER_DAYS} days)")

    deferred = 0
    if max_new is not None and len(pending) > max_new:
        deferred = len(pending) - max_new
        pending = spread_over_labels(pending)[:max_new]

    print(f"Audio: {len(cached)} cached, {len(pending)} to fetch "
          f"({workers} workers)")
    if deferred:
        print(f"  {deferred} deferred by --max-new-audio; a later run picks "
              "them up")

    results = dict(cached)
    done = 0
    failed_ids = []

    def work(track):
        nonlocal done
        path = fetch_one(track, cookies_path)
        with _print_lock:
            done += 1
            mark = "✓" if path else "✗"
            print(f"  [{done}/{len(pending)}] {mark} "
                  f"{track.get('artist') or '?'} — {track.get('title') or '?'}")
        return track["videoId"], path

    if pending:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for video_id, path in pool.map(work, pending):
                if path:
                    results[video_id] = path
                else:
                    failed_ids.append(video_id)
        # A run where nothing at all succeeded is a broken run (dead session,
        # yt-dlp outdated), not 50 dead videos: don't blacklist on it.
        if failed_ids and len(failed_ids) < len(pending):
            mark_unavailable(failed_ids)

    failed = len(tracks) - len(results)
    print(f"Audio ready for {len(results)}/{len(tracks)} tracks "
          f"({failed} unavailable)")
    return results
