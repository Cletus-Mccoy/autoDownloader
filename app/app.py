from flask import Flask, jsonify, send_from_directory, request, redirect, Response, render_template
import os
import json
import threading
import subprocess
import sys
import datetime
import re
from types import SimpleNamespace
from croniter import croniter
# The vibe modules import their siblings as top-level modules (library.py
# does `from ytmusic_auth import ...`), which is how the CLI entry points run
# them. The web app must offer the same import path, or the first endpoint to
# touch library.py fails with ModuleNotFoundError — as /api/sort/duplicates
# did in production while passing every test (conftest adds the path).
_SCRIPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from scripts.timer import get_next_run_safe
from scripts.runner import run_scheduler_stream
from scripts.scheduler import log_run as _cron_log_run
from scripts.musiclib import default_library
from musiclib_api import bp as musiclib_bp
from dj_api import bp as dj_bp
from dj_view import bp as dj_view_bp
import sort_api
from sort_api import _move_between_playlists, _playlist_ids, _read_json, _relocate_download
from scripts.dj.store import Store as DjStore, default_path as dj_db_path

app = Flask(__name__)

DATA_DIR = "/app/data"
RUNS_FILE = f"{DATA_DIR}/runs.json"
DOWNLOAD_DIR = "/app/downloads"
MUSIC_DIR = "/app/music"
LOG_DIR = f"{DATA_DIR}/logs"
AUTH_DIR = f"{DATA_DIR}/auth"
HEADERS_AUTH_FILE = f"{AUTH_DIR}/headers_auth.json"
OAUTH_FILE = f"{AUTH_DIR}/oauth.json"
OAUTH_CLIENT_FILE = f"{AUTH_DIR}/oauth_client.json"
CRON_FILE        = "/etc/cron.d/ytmusic"
# Log to the bind mount, not /var/log: that path is in the writable layer
# too, so a recreate destroys the only record that the job ever ran. An
# absent cron.log then looks identical to "never fired".
# Absolute interpreter, not `python`: Debian's cron runs jobs with
# PATH=/usr/bin:/bin, and the image's python lives in /usr/local/bin. The bare
# name resolved only while cron happened to be (re)started from the app's
# environment; a freshly created container fired at 03:00 and logged
# "python: not found" instead of running. Whole-line comparison in
# _cron_file_matches means existing containers pick this up on startup.
# cron_run.py, not scheduler.py: cron drops the container's environment, so the
# nightly settings (DJ_ANALYZE_NIGHTLY, ...) have to be put back first.
CRON_SUFFIX      = ("root /usr/local/bin/python3 /app/scripts/cron_run.py "
                    ">> /app/data/logs/cron.log 2>&1")
# The schedule's home is here, on the bind mount. /etc/cron.d lives in the
# container's writable layer, so every `docker compose up` that recreates the
# container silently discards it — the schedule vanishes, cron has nothing to
# fire, and the UI shows an empty box because it reads the file back. That is
# exactly how three deploys in one day left the 03:00 job never running.
SCHEDULE_FILE    = f"{DATA_DIR}/schedule.json"
DEFAULT_CRON     = "0 3 * * *"
SELECTION_FILE   = f"{DATA_DIR}/playlist_selection.json"
VIBE_DIR         = f"{DATA_DIR}/vibe"
SORT_QUEUE_FILE  = f"{VIBE_DIR}/sort_queue.json"
VIBE_LIBRARY_FILE = f"{VIBE_DIR}/library.json"
DECISIONS_FILE   = f"{VIBE_DIR}/reports/decisions.jsonl"
REMODEL_REVIEW_FILE    = f"{VIBE_DIR}/reports/remodel_review.csv"
REMODEL_DECISIONS_FILE = f"{VIBE_DIR}/remodel_decisions.json"
MOVES_LEDGER_FILE      = f"{VIBE_DIR}/reports/moves.jsonl"
DUPES_DECISIONS_FILE   = f"{VIBE_DIR}/dupes_decisions.json"
REMOVALS_LEDGER_FILE   = f"{VIBE_DIR}/reports/removals.jsonl"
MUSIC_EXTENSIONS = {".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav", ".aac", ".wma"}
UNSUPPORTED_TITLES = {"Liked Music", "Episodes for Later"}


def _done(**payload):
    """JSON for the player UI (fetch sends X-Requested-With), redirect home for a plain form post."""
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify({"ok": True, **payload})
    return redirect("/")


def get_library():
    return default_library(DATA_DIR, DOWNLOAD_DIR, MUSIC_DIR)


app.config["get_library"] = get_library
app.config["get_group_playlists_file"] = lambda: f"{VIBE_DIR}/group_playlists.json"
app.register_blueprint(musiclib_bp)


def get_dj_store():
    return DjStore(dj_db_path(DATA_DIR))


app.config["get_dj_store"] = get_dj_store
app.register_blueprint(dj_bp)
app.register_blueprint(dj_view_bp)


def sorter_paths():
    """The sorter's files and folders, for sort_api. Read on every call: the tests point these names elsewhere."""
    return SimpleNamespace(
        DOWNLOAD_DIR=DOWNLOAD_DIR, VIBE_DIR=VIBE_DIR, SORT_QUEUE_FILE=SORT_QUEUE_FILE,
        VIBE_LIBRARY_FILE=VIBE_LIBRARY_FILE, DECISIONS_FILE=DECISIONS_FILE,
        REMODEL_REVIEW_FILE=REMODEL_REVIEW_FILE, REMODEL_DECISIONS_FILE=REMODEL_DECISIONS_FILE,
        MOVES_LEDGER_FILE=MOVES_LEDGER_FILE, DUPES_DECISIONS_FILE=DUPES_DECISIONS_FILE,
        REMOVALS_LEDGER_FILE=REMOVALS_LEDGER_FILE)


# The sorter pages and /api/sort/... live in sort_api.py.
sort_api.register(app, sorter_paths, get_library)


def _persist_run(status, log_file, trigger="manual"):
    """Write a run entry to runs.json using an atomic temp-file rename.

    Avoids partial-write corruption and sidesteps Windows/WSL2 in-place
    file-overwrite locking that silently drops writes on bind mounts.
    """
    run = {
        "timestamp": datetime.datetime.utcnow().isoformat(),
        "status": status,
        "trigger": trigger,
        "log": log_file,
    }
    try:
        with open(RUNS_FILE) as f:
            runs = json.load(f)
    except Exception:
        runs = []
    runs.insert(0, run)
    tmp = RUNS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(runs[:50], f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, RUNS_FILE)


from threading import Lock
run_lock = Lock()
run_thread = None
run_active = False
_current_proc = None


def load_runs():
    if not os.path.exists(RUNS_FILE):
        return []
    try:
        with open(RUNS_FILE) as f:
            return json.load(f)
    except (json.JSONDecodeError, ValueError):
        return []


@app.route("/")
def player():
    return render_template("player.html")


@app.route("/downloads")
def legacy_dashboard():
    """The old dashboard is archived (archive/old_dashboard.html); its
    controls live in the player's Downloads view."""
    return redirect("/")


def _is_music(filename):
    return os.path.splitext(filename)[1].lower() in MUSIC_EXTENSIONS


def get_files():
    result = []
    for root, dirs, files in os.walk(DOWNLOAD_DIR):
        # Hidden directories are bookkeeping (quarantined orphans, archives),
        # not part of the library, and must not inflate the count or size.
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if _is_music(f):
                result.append(os.path.join(root, f).replace(DOWNLOAD_DIR.rstrip("/") + "/", ""))
    return result


def get_download_size():
    total = 0
    for root, dirs, files in os.walk(DOWNLOAD_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for f in files:
            if not _is_music(f):
                continue
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    if total == 0:
        return None
    for unit in ("B", "KB", "MB", "GB"):
        if total < 1024:
            return f"{total:.1f} {unit}"
        total /= 1024
    return f"{total:.2f} TB"

@app.route("/api/status")
def api_status():
    files = get_files()
    runs = load_runs()
    last_run = runs[0] if runs else None
    next_run, delta = get_next_run_safe()
    global run_thread
    return jsonify({
        "tracks": len(files),
        "size": get_download_size(),
        "last_run": last_run["status"] if last_run else "never",
        "next_run": delta or next_run,
        "running": run_thread is not None and run_thread.is_alive(),
    })

@app.route("/run-stream")
def run_stream():
    return Response(run_scheduler_stream(), mimetype="text/event-stream")


def run_target(extra_args=()):
    global run_active, _current_proc
    run_active = True
    ts = datetime.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    log_file = f"{LOG_DIR}/run_{ts}.log"
    status = "failed"
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(log_file, "w") as lf:
            _current_proc = subprocess.Popen(
                [sys.executable, "/app/scripts/download.py", *extra_args],
                stdout=lf, stderr=lf
            )
            _current_proc.wait()
        rc = _current_proc.returncode
        if rc is not None and rc < 0:
            status = "stopped"
        elif rc == 0:
            status = "success"
    except Exception as e:
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            with open(log_file, "a") as lf:
                lf.write(f"\n[runner error: {e}]\n")
        except Exception:
            pass
    finally:
        try:
            _persist_run(status, log_file, trigger="manual")
        except Exception as persist_err:
            try:
                with open(log_file, "a") as lf:
                    lf.write(f"\n[_persist_run failed: {persist_err}]\n")
            except Exception:
                pass
        _current_proc = None
        run_active = False
        try:
            get_library().scan_async()
        except Exception:
            pass

def _start_run(extra_args=()):
    """Start a download run in the background. Returns False if one is already running."""
    global run_thread
    if run_lock.locked() or (run_thread and run_thread.is_alive()):
        return False
    run_thread = threading.Thread(target=run_target, args=(extra_args,), daemon=True)
    run_lock.acquire()
    try:
        run_thread.start()
    finally:
        run_lock.release()
    return True


@app.route("/run-now", methods=["POST"])
def run_now():
    return _done(started=_start_run())


@app.route("/api/download-url", methods=["POST"])
def download_url():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not re.match(r"^https?://\S+$", url):
        return jsonify({"error": "Enter a valid http(s) URL"}), 400
    if not _start_run(("--url", url)):
        return jsonify({"error": "A download is already running"}), 409
    return jsonify({"ok": True, "started": True}), 202


@app.route("/stop-now", methods=["POST"])
def stop_now():
    global run_active, _current_proc
    run_active = False
    if _current_proc and _current_proc.poll() is None:
        _current_proc.terminate()
    return _done()

@app.route("/download-status", methods=["GET"])
def download_status():
    global run_thread
    if run_thread and run_thread.is_alive():
        return jsonify({"status": "running"})
    return jsonify({"status": "idle"})
    
 
@app.route("/auth/status")
def auth_status():
    from scripts.ytmusic_auth import has_oauth, has_headers, headers_to_ytmusic
    # Match headers_to_ytmusic()'s precedence: headers win when both present.
    method = "headers" if has_headers() else ("oauth" if has_oauth() else None)
    if method is None:
        return jsonify({"authenticated": False, "reason": "no_credentials", "method": None})
    try:
        ytmusic = headers_to_ytmusic()
        # Revoked cookies don't raise: YouTube serves the signed-out page and
        # get_library_playlists() just returns [], which read as "authenticated".
        # get_account_info() fails loudly when signed out, so it's the only
        # reliable check.
        ytmusic.get_account_info()
        return jsonify({"authenticated": True, "method": method})
    except Exception:
        return jsonify({"authenticated": False, "reason": "expired", "method": method})


# Case-insensitive: Chrome copies names in lowercase ("cookie"), Firefox's
# non-raw copy keeps their capitals ("Cookie", "X-Goog-AuthUser") with each
# value on the next line, indented by a tab.
_HEADER_NAME_RE = re.compile(r"^:?[a-z][a-z0-9\-]*$", re.IGNORECASE)


def _normalize_headers_raw(raw: str) -> str:
    """Convert Chrome DevTools alternating name/value lines to 'Name: Value' format.

    Chrome DevTools "Copy request headers" gives lines like:
        header-name
        header-value
        ...
    but also injects a multi-line "Decoded:" block after x-client-data that
    shifts the naive i+=2 pairing. We detect genuine header names with a regex
    (lowercase letters/digits/hyphens only) and skip any lines that don't match,
    so the Decoded block is transparently ignored.

    Input that already has ': ' separators (Firefox's Raw view) is kept as is,
    line for line, but trimmed: a browser submits a textarea with CRLF line
    endings, ytmusicapi splits on '\\n' only, and the '\\r' left on every value
    made requests refuse to send anything ("Invalid ... return character(s) in
    header value"), which the auth check reported as expired credentials.
    HTTP/2 pseudo-headers (:authority, :method, …) are dropped.

    Several Cookie lines are joined into one (see _join_cookie_lines).
    """
    lines = [l for l in raw.splitlines() if l.strip()]
    if any(": " in line for line in lines):
        return "\n".join(_join_cookie_lines([l.strip() for l in lines]))
    result = []
    i = 0
    while i < len(lines):
        name = lines[i].strip()
        if _HEADER_NAME_RE.match(name) and i + 1 < len(lines):
            value = lines[i + 1].strip()
            if not name.startswith(":"):
                result.append(f"{name}: {value}")
            i += 2
        else:
            i += 1
    return "\n".join(_join_cookie_lines(result))


def _join_cookie_lines(lines):
    """Join every 'Cookie: ...' line into one, at the place of the first.

    Over HTTP/2 a browser may send the cookies as several cookie headers, and
    Firefox then lists one Cookie entry per header in its (non-raw) copy.
    ytmusicapi builds a dict from the lines, so only the last Cookie line
    survived: the sign-in cookies (SID, SAPISID, ...) were often in an earlier
    one, and the login failed although the paste looked complete.
    """
    crumbs, out, at, label = [], [], None, None
    for line in lines:
        name, sep, value = line.partition(":")
        if sep and name.strip().lower() == "cookie":
            if at is None:
                at, label = len(out), name.strip()
                out.append(None)
            crumbs += [c.strip() for c in value.split(";") if c.strip()]
        else:
            out.append(line)
    if at is not None:
        out[at] = f"{label}: " + "; ".join(crumbs)
    return out


@app.route("/auth/headers", methods=["POST"])
def auth_headers():
    headers_raw = request.form.get("headers_raw", "").strip()
    if not headers_raw:
        return "No headers provided", 400
    os.makedirs(AUTH_DIR, exist_ok=True)
    try:
        from ytmusicapi import setup
        setup(filepath=HEADERS_AUTH_FILE, headers_raw=_normalize_headers_raw(headers_raw))
    except Exception as e:
        return f"Failed to parse headers: {e}", 400
    return _done()


@app.route("/auth/revoke", methods=["POST"])
def auth_revoke():
    for path in (HEADERS_AUTH_FILE, OAUTH_FILE, OAUTH_CLIENT_FILE):
        if os.path.exists(path):
            os.remove(path)
    return _done()


@app.route("/auth/oauth/setup", methods=["POST"])
def auth_oauth_setup():
    """Start device flow. Persists client credentials and returns a user_code
    + verification URL for the frontend to display."""
    client_id = (request.json or {}).get("client_id", "").strip()
    client_secret = (request.json or {}).get("client_secret", "").strip()
    if not client_id or not client_secret:
        return jsonify({"error": "client_id and client_secret required"}), 400
    try:
        from ytmusicapi.auth.oauth import OAuthCredentials
        creds = OAuthCredentials(client_id=client_id, client_secret=client_secret)
        code = creds.get_code()
    except Exception as e:
        return jsonify({"error": f"Failed to start OAuth flow: {e}"}), 400
    os.makedirs(AUTH_DIR, exist_ok=True)
    tmp = OAUTH_CLIENT_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"client_id": client_id, "client_secret": client_secret}, f)
    os.replace(tmp, OAUTH_CLIENT_FILE)
    return jsonify({
        "device_code": code["device_code"],
        "user_code": code["user_code"],
        "verification_url": code["verification_url"],
        "interval": code.get("interval", 5),
        "expires_in": code.get("expires_in", 1800),
    })


@app.route("/auth/oauth/poll", methods=["POST"])
def auth_oauth_poll():
    """Poll Google for the token. Returns pending until the user completes
    the code entry, then saves the token in ytmusicapi's expected format
    (Token dataclass fields including computed `expires_at`)."""
    import time
    device_code = (request.json or {}).get("device_code", "").strip()
    if not device_code:
        return jsonify({"error": "device_code required"}), 400
    from scripts.ytmusic_auth import load_oauth_client
    client = load_oauth_client()
    if not client:
        return jsonify({"error": "no client credentials — run setup first"}), 400
    try:
        from ytmusicapi.auth.oauth import OAuthCredentials
        creds = OAuthCredentials(
            client_id=client["client_id"],
            client_secret=client["client_secret"],
        )
        raw = creds.token_from_code(device_code)
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 400
    if isinstance(raw, dict) and raw.get("error"):
        err = raw["error"]
        if err in ("authorization_pending", "slow_down"):
            return jsonify({"status": "pending"})
        return jsonify({"status": "error", "error": err}), 400
    if not isinstance(raw, dict) or "access_token" not in raw:
        return jsonify({"status": "pending"})
    # Match ytmusicapi's on-disk shape: include all Token dataclass fields
    # plus a computed expires_at so OAuthToken.is_expiring works on load.
    token_file = {
        "access_token":  raw["access_token"],
        "refresh_token": raw.get("refresh_token", ""),
        "scope":         raw.get("scope", "https://www.googleapis.com/auth/youtube"),
        "token_type":    raw.get("token_type", "Bearer"),
        "expires_in":    raw.get("expires_in", 3600),
        "expires_at":    int(time.time()) + raw.get("expires_in", 3600),
    }
    os.makedirs(AUTH_DIR, exist_ok=True)
    tmp = OAUTH_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(token_file, f)
    os.replace(tmp, OAUTH_FILE)
    return jsonify({"status": "success"})


@app.route("/logs/<path:name>")
def get_log(name):
    return send_from_directory(LOG_DIR, name)


@app.route("/api/runs")
def api_runs():
    # If runs.json exists and is valid JSON, use it (even if empty — user may have cleared it)
    if os.path.exists(RUNS_FILE):
        try:
            with open(RUNS_FILE) as f:
                runs = json.load(f)
            for run in runs:
                if "log" in run:
                    run.setdefault("log_name", os.path.basename(run["log"]))
            return jsonify(runs)
        except (json.JSONDecodeError, ValueError):
            pass
    # Fallback only when file is missing or corrupt: synthesise from log files on disk
    if not os.path.exists(LOG_DIR):
        return jsonify([])
    files = sorted(
        [f for f in os.listdir(LOG_DIR) if f.endswith(".log")],
        reverse=True
    )[:50]
    synthetic = []
    for fname in files:
        try:
            ts_part = fname.replace("run_", "").replace(".log", "")
            ts = datetime.datetime.strptime(ts_part, "%Y%m%d_%H%M%S").isoformat()
        except ValueError:
            ts = fname
        synthetic.append({
            "timestamp": ts,
            "status": "unknown",
            "log": os.path.join(LOG_DIR, fname),
            "log_name": fname,
        })
    return jsonify(synthetic)


@app.route("/api/playlists")
def api_playlists():
    if not os.path.exists(HEADERS_AUTH_FILE):
        return jsonify({"error": "not authenticated"}), 401
    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        ytmusic = headers_to_ytmusic()
        raw = ytmusic.get_library_playlists(limit=200)
        if not raw:
            try:
                ytmusic.get_account_info()      # signed-out sessions list nothing without erroring
            except Exception:
                return jsonify({"error": "YouTube does not recognise this session; re-copy fresh headers"}), 401
        playlists = []
        for pl in raw:
            pid   = pl.get("playlistId")
            title = pl.get("title", "")
            if not pid or not title:
                continue
            playlists.append({
                "id":          pid,
                "title":       title,
                "count":       pl.get("count"),
                "unsupported": title in UNSUPPORTED_TITLES,
            })
        return jsonify(playlists)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/playlists/selection", methods=["GET"])
def get_playlist_selection():
    try:
        with open(SELECTION_FILE) as f:
            return jsonify(json.load(f))
    except Exception:
        return jsonify({"ids": []})


@app.route("/api/playlists/selection", methods=["POST"])
def set_playlist_selection():
    ids = request.json.get("ids", [])
    tmp = SELECTION_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"ids": ids}, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, SELECTION_FILE)
    return jsonify({"ok": True})


@app.route("/api/next-run")
def api_next_run():
    next_run, delta = get_next_run_safe()
    return jsonify({"next_run": next_run, "delta": delta})


@app.route("/api/logs")
def api_logs():
    if not os.path.exists(LOG_DIR):
        return jsonify([])
    files = sorted(
        [f for f in os.listdir(LOG_DIR) if f.endswith(".log")],
        reverse=True
    )
    return jsonify(files)


def _cron_line(expression):
    return f"{expression} {CRON_SUFFIX}\n"


def _cron_file_matches(expression):
    """Whether the installed file is exactly what we'd write today.

    Compares the whole line, not just the schedule: the command changed once
    (the log path moved to persistent storage) and comparing expressions alone
    would have left every existing container on the old one forever.
    """
    try:
        with open(CRON_FILE) as f:
            return f.read() == _cron_line(expression)
    except Exception:
        return False


def _expression_from_cron_file():
    """Read the 5-field expression out of /etc/cron.d/ytmusic, if it's there."""
    try:
        with open(CRON_FILE) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split()
                if len(parts) >= 5:
                    return " ".join(parts[:5])
    except Exception:
        pass
    return None


def read_schedule():
    """The persisted expression, migrating an older container's if needed."""
    try:
        with open(SCHEDULE_FILE, encoding="utf-8") as f:
            expression = json.load(f).get("expression")
            if expression:
                return expression
    except Exception:
        pass
    # Nothing persisted yet: adopt whatever the container is currently running
    # so upgrading doesn't silently reset someone's schedule.
    return _expression_from_cron_file()


def write_schedule(expression):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SCHEDULE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"expression": expression,
                   "updated_at": datetime.datetime.utcnow().isoformat()}, f,
                  indent=2)
    os.replace(tmp, SCHEDULE_FILE)


def write_cron_file(expression):
    """Materialise /etc/cron.d/ytmusic from an expression.

    Debian's cron silently ignores entries in cron.d that are group- or
    world-writable, and wants a trailing newline — both failures are quiet, so
    they're worth being explicit about rather than trusting the default umask.
    """
    os.makedirs(os.path.dirname(CRON_FILE), exist_ok=True)
    with open(CRON_FILE, "w") as f:
        f.write(f"{expression} {CRON_SUFFIX}\n")
    os.chmod(CRON_FILE, 0o644)


def ensure_cron():
    """Rebuild the cron file from persistent storage. Safe to call repeatedly.

    Called at startup because the container's writable layer doesn't survive a
    recreate. Without this, the schedule only exists between someone saving it
    in the UI and the next deploy.
    """
    expression = read_schedule() or DEFAULT_CRON
    try:
        if not _cron_file_matches(expression):
            write_cron_file(expression)
            subprocess.run(["service", "cron", "reload"], capture_output=True)
        write_schedule(expression)
    except Exception as e:
        print(f"[cron] could not restore schedule {expression!r}: {e}")
        return None
    return expression


@app.route("/api/cron", methods=["GET"])
def get_cron():
    try:
        expression = read_schedule()
        if not expression:
            return jsonify({"expression": ""})
        # Self-heal: if the container was recreated since the schedule was
        # saved, the cron file is gone even though we still know the schedule.
        if not _cron_file_matches(expression):
            write_cron_file(expression)
            subprocess.run(["service", "cron", "reload"], capture_output=True)
        return jsonify({"expression": expression})
    except Exception as e:
        return jsonify({"expression": "", "error": str(e)})


@app.route("/api/cron", methods=["POST"])
def set_cron():
    expression = request.json.get("expression", "").strip()
    parts = expression.split()
    if len(parts) != 5:
        return jsonify({"error": "Must be exactly 5 fields: min hour dom mon dow"}), 400
    try:
        croniter(expression)
    except Exception as e:
        return jsonify({"error": f"Invalid expression: {e}"}), 400
    try:
        # Persist first: the bind mount is the copy that survives a recreate,
        # and the cron file is derived from it rather than the other way round.
        write_schedule(expression)
        write_cron_file(expression)
        subprocess.run(["service", "cron", "reload"], capture_output=True)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    return jsonify({"ok": True})


# ── Player: move a downloaded track to another YouTube Music playlist ───────
#
# A download folder is one playlist (download.folder_name), and every file
# carries its watch URL (--embed-metadata), so a library row leads back to a
# videoId and the playlist it was downloaded for. The move is the same one the
# review pages make; the file then follows it into the new folder at once,
# instead of the nightly download fetching a second copy.

def _player_track(track_id):
    """(row, absolute path, videoId, folder) for a library track, or an error tuple."""
    lib = get_library()
    row = lib.get_track(track_id)
    path = lib.resolve(row) if row else None
    if not path or not os.path.exists(path):
        return None, ("track not found", 404)
    from scripts.housekeeping import video_id as file_video_id
    vid = file_video_id(path)
    if not vid:
        return None, ("this file has no YouTube id (not downloaded from YouTube Music)", 400)
    folder = row["relpath"].split("/", 1)[0] if "/" in row["relpath"] else None
    return (row, path, vid, folder), None


def _homes(video_id, folder):
    """Playlists the track is in: the cached library, plus the playlist its
    download folder belongs to (the cache can be older than the track)."""
    from scripts.download import folder_name
    titles = sorted(_playlist_ids())
    homes = [p["title"] for p in (_read_json(VIBE_LIBRARY_FILE, {}) or {}).get("playlists", [])
             if p["title"] in titles
             and any(t.get("videoId") == video_id for t in p.get("tracks", []))]
    by_folder = next((t for t in titles if folder and folder_name(t) == folder), None)
    if by_folder and by_folder not in homes:
        homes.append(by_folder)
    return homes, by_folder, titles


@app.route("/api/library/tracks/<int:track_id>/youtube")
def player_track_youtube(track_id):
    found, error = _player_track(track_id)
    if error:
        return jsonify({"error": error[0]}), error[1]
    row, _, vid, folder = found
    homes, by_folder, titles = _homes(vid, folder)
    return jsonify({"videoId": vid, "playlists": homes, "folder_playlist": by_folder,
                    "all": titles})


@app.route("/api/library/tracks/<int:track_id>/move", methods=["POST"])
def player_track_move(track_id):
    body = request.json or {}
    target = body.get("target")
    if not target:
        return jsonify({"error": "target is required"}), 400
    found, error = _player_track(track_id)
    if error:
        return jsonify({"error": error[0]}), error[1]
    row, _, vid, folder = found
    homes, by_folder, _ = _homes(vid, folder)
    current = body.get("from") or by_folder or (homes[0] if len(homes) == 1 else None)
    if target in homes:
        return jsonify({"error": f"already in {target}"}), 400
    if not current:
        return jsonify({"error": "the track is in several playlists; say which one to move it from",
                        "playlists": homes}), 409
    error = _move_between_playlists(vid, current, target, row["title"], row["artist"])
    if error:
        return jsonify({"error": error[0]}), error[1]

    from scripts.download import folder_name
    relpath = None
    if folder and folder == folder_name(current):
        relpath = _relocate_download(vid, current, target).get(row["relpath"])
    return jsonify({"ok": True, "from": current, "to": target, "relpath": relpath})


if __name__ == "__main__":
    # Before serving: the container may have just been recreated, in which case
    # /etc/cron.d/ytmusic is gone and nothing would ever fire.
    restored = ensure_cron()
    if restored:
        print(f"[cron] schedule active: {restored}")
    try:
        get_library().scan_async()
    except Exception as e:
        print(f"[library] startup scan failed: {e}")
    try:
        if sort_api.resume_splits(app):
            print("[sorter] going on with the split that was running")
    except Exception as e:
        print(f"[sorter] split not resumed: {e}")
    app.run(host="0.0.0.0", port=8080)