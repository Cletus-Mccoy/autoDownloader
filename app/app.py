from flask import Flask, jsonify, send_from_directory, request, redirect, Response, render_template, send_file
import os
import json
import mimetypes
import shutil
import threading
import subprocess
import sys
import datetime
import re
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
app.register_blueprint(musiclib_bp)


def get_dj_store():
    return DjStore(dj_db_path(DATA_DIR))


app.config["get_dj_store"] = get_dj_store
app.register_blueprint(dj_bp)
app.register_blueprint(dj_view_bp)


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


# ── Vibe sorter: review queue for tracks the model wasn't confident about ────

def _json_safe(obj):
    """NaN/inf -> None, recursively. Python's json module emits bare NaN,
    which is not JSON: the browser's parser throws and the stats page sat on
    "Loading…" the night a playlist trained with zero accepted tracks."""
    if isinstance(obj, float):
        return obj if obj == obj and obj not in (float("inf"), float("-inf")) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_queue(payload):
    """Atomic write — same reason as _persist_run: bind mounts drop in-place
    overwrites, and a half-written queue would lose pending tracks."""
    os.makedirs(VIBE_DIR, exist_ok=True)
    tmp = SORT_QUEUE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    os.replace(tmp, SORT_QUEUE_FILE)


def _sorter_excludes():
    """The exclusion patterns the model was trained with.

    Kept in step with training so the UI can't offer a destination the sorter
    doesn't know about — and so it never offers YouTube's own generated mixes,
    whose items have no setVideoId and can't be edited at all.
    """
    meta = _read_json(f"{VIBE_DIR}/thresholds.json", {})
    return [p.lower() for p in meta.get("exclude", ["recap", "hotlist"])]


def _playlist_ids():
    """Title -> playlistId, from the cached library; falls back to the API."""
    excludes = _sorter_excludes()

    def usable(title):
        return not any(p in title.lower() for p in excludes)

    lib = _read_json(VIBE_LIBRARY_FILE, None)
    if lib:
        return {p["title"]: p["id"] for p in lib.get("playlists", [])
                if usable(p["title"])}
    # No cached library: ask YouTube, but never let that failure take the queue
    # page down with it. Without auth the page should still list what's
    # pending, just with no destinations to offer.
    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        return {p["title"]: p["playlistId"]
                for p in headers_to_ytmusic().get_library_playlists(limit=200)
                if p.get("playlistId") and p.get("title") and usable(p["title"])}
    except Exception:
        return {}


def _log_decision(record):
    os.makedirs(os.path.dirname(DECISIONS_FILE), exist_ok=True)
    with open(DECISIONS_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(
            {**record, "at": datetime.datetime.utcnow().isoformat()},
            ensure_ascii=False) + "\n")


def _drop_from_queue(video_id):
    queue = _read_json(SORT_QUEUE_FILE, {"tracks": []})
    before = len(queue.get("tracks", []))
    queue["tracks"] = [t for t in queue.get("tracks", [])
                       if t.get("videoId") != video_id]
    _write_queue(queue)
    return before != len(queue["tracks"])


@app.route("/sort")
def sort_page():
    return render_template("sort.html")


@app.route("/api/sort/queue")
def sort_queue():
    queue = _read_json(SORT_QUEUE_FILE, {"tracks": [], "generated_at": None})
    return jsonify({
        "generated_at": queue.get("generated_at"),
        "tracks": _mark_playable(queue.get("tracks", [])),
        "playlists": sorted(_playlist_ids().keys()),
    })


@app.route("/sort/misfiled")
def sort_misfiled_page():
    return render_template("sort_misfiled.html")


@app.route("/sort/duplicates")
def sort_duplicates_page():
    return render_template("sort_duplicates.html")


@app.route("/sort/stats")
def sort_stats_page():
    return render_template("sort_stats.html")


@app.route("/api/sort/stats")
def sort_stats():
    """What the sorter knows and what it has done.

    The number worth watching is the automation rate — placed unattended
    against total placed. It should climb as queue decisions accumulate,
    because every pick is a training label for the playlists the model is
    currently worst at.
    """
    meta = _read_json(f"{VIBE_DIR}/thresholds.json", {})
    thresholds = meta.get("thresholds", {})
    queue = _read_json(SORT_QUEUE_FILE, {"tracks": []})

    counts = {"auto": 0, "manual": 0, "skipped": 0}
    by_playlist = {}
    by_day = {}
    if os.path.exists(DECISIONS_FILE):
        with open(DECISIONS_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                kind = d.get("kind", "auto")
                counts[kind] = counts.get(kind, 0) + 1
                playlist = d.get("playlist")
                if playlist and kind in ("auto", "manual"):
                    slot = by_playlist.setdefault(playlist, {"auto": 0, "manual": 0})
                    slot[kind] += 1
                day = (d.get("at") or "")[:10]
                if day:
                    slot = by_day.setdefault(day, {"auto": 0, "manual": 0,
                                                   "skipped": 0})
                    slot[kind] = slot.get(kind, 0) + 1

    placed = counts["auto"] + counts["manual"]

    # Pipeline state: what's been fetched and embedded. An .npz is a zip of
    # "<videoId>.npy" entries, so the names can be listed without numpy and
    # without decompressing anything.
    audio_dir = os.path.join(VIBE_DIR, "audio")
    audio_files = audio_bytes = 0
    if os.path.isdir(audio_dir):
        with os.scandir(audio_dir) as entries:
            for entry in entries:
                if entry.is_file():
                    audio_files += 1
                    audio_bytes += entry.stat().st_size

    embedded = {}
    embed_dir = os.path.join(VIBE_DIR, "embeddings")
    if os.path.isdir(embed_dir):
        import zipfile
        for name in sorted(os.listdir(embed_dir)):
            if not name.endswith(".npz"):
                continue
            try:
                with zipfile.ZipFile(os.path.join(embed_dir, name)) as z:
                    embedded[name[:-4]] = len(z.namelist())
            except Exception:
                embedded[name[:-4]] = None

    lib = _read_json(VIBE_LIBRARY_FILE, None) or {}
    excludes = _sorter_excludes()
    filed = {t["videoId"] for p in lib.get("playlists", [])
             if not any(x in p["title"].lower() for x in excludes)
             for t in p.get("tracks", [])}
    liked = [t["videoId"] for t in lib.get("liked", [])]
    unsorted = [v for v in liked if v not in filed]

    backend = meta.get("backend")
    have_vectors = embedded.get(backend)
    pipeline = {
        "audio_files": audio_files,
        "audio_mb": round(audio_bytes / 1e6, 1),
        "embedded": embedded,
        "backend": backend,
        "liked": len(liked),
        "filed": len(filed),
        "unsorted": len(unsorted),
        "queue_generated_at": queue.get("generated_at"),
        # Tracks still needing work before they could be placed at all.
        "awaiting_embedding": max(0, len(unsorted) - len(queue.get("tracks", []))),
        # Same variable the scheduler reads, so the page can say how many
        # nights a backlog takes to drain.
        "nightly_cap": _int_env("VIBE_MAX_NEW_AUDIO", 50),
        "vectors": have_vectors,
    }
    rows = []
    for playlist, rule in sorted(thresholds.items()):
        activity = by_playlist.get(playlist, {})
        rows.append({
            "playlist": playlist,
            "threshold": rule.get("threshold"),
            "precision": rule.get("precision"),
            "recall": rule.get("recall"),
            "support": rule.get("support"),
            "revoked": rule.get("revoked"),
            "auto": activity.get("auto", 0),
            "manual": activity.get("manual", 0),
        })

    return jsonify(_json_safe({
        "model": {
            "trained_at": meta.get("trained_at"),
            "n_train": meta.get("n_train"),
            "top1": meta.get("top1"),
            "top3": meta.get("top3"),
            "backend": meta.get("backend"),
            "target_precision": meta.get("target_precision"),
            "routable": sum(1 for r in rows if r["threshold"] is not None),
            "playlists": len(rows),
        },
        "activity": {
            "queued": len(queue.get("tracks", [])),
            "auto": counts["auto"],
            "manual": counts["manual"],
            "skipped": counts["skipped"],
            "moved": counts.get("remodel", 0),
            "kept": counts.get("remodel_keep", 0),
            "deduped": counts.get("dedupe", 0),
            "placed": placed,
            "automation_rate": (counts["auto"] / placed) if placed else None,
        },
        "pipeline": pipeline,
        "by_day": [{"day": d, **v} for d, v in sorted(by_day.items())][-14:],
        "playlists": rows,
        "nested": meta.get("nested"),
    }))


def _int_env(name, default):
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


_typical_cache = {"key": None, "value": None}
_overlap_cache = {"key": None, "value": None, "vectors": None}


@app.route("/api/sort/typical")
def sort_typical():
    """The most and least typical tracks per playlist, by embedding.

    Cached on the (library, embeddings) mtimes: the vectors only change when
    the nightly run embeds something, and the page is opened far more often
    than that.
    """
    meta = _read_json(f"{VIBE_DIR}/thresholds.json", {})
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    npz = os.path.join(VIBE_DIR, "embeddings", f"{backend}.npz")
    if not os.path.exists(npz) or not os.path.exists(VIBE_LIBRARY_FILE):
        return jsonify({"backend": backend, "playlists": {}})

    key = (os.path.getmtime(npz), os.path.getmtime(VIBE_LIBRARY_FILE),
           tuple(_sorter_excludes()))
    if _typical_cache["key"] != key:
        import numpy as np
        from scripts.vibe.typical import typical_tracks
        lib = _read_json(VIBE_LIBRARY_FILE, {})
        with np.load(npz) as data:
            vectors = {k: data[k] for k in data.files}
        result = typical_tracks(lib, vectors, exclude=_sorter_excludes())
        _typical_cache.update(key=key, value=result)
    _mark_playable(t for info in _typical_cache["value"].values()
                   for t in info["typical"] + info["atypical"])

    return jsonify({"backend": backend, "playlists": _typical_cache["value"]})


_local_finder = {"key": None, "finder": None}


def _local_files():
    """Finds the owner's own files by key (local_train.FileFinder), or None when no
    local library and folder map are set."""
    from scripts.vibe import local_import, local_train
    base = local_import.LIBRARY_DIR
    try:
        folder_map = local_import.load_folder_map(local_import.FOLDER_MAP) if base else {}
    except (OSError, ValueError, SystemExit):   # the nightly import reports a bad map
        return None
    if not folder_map or not os.path.isdir(base):
        return None
    key = (base, tuple(sorted(set(folder_map.values()))))
    if _local_finder["key"] != key:
        _local_finder.update(key=key, finder=local_train.FileFinder(base, list(key[1])))
    return _local_finder["finder"]


def _mark_playable(tracks):
    """Set on each track what /api/sort/preview can play for it: `full_song` when the
    song is downloaded or one of the owner's own files, `has_preview` when there is
    that or a snippet. Returns the list.

    Looked up per request, never cached with an analysis: a song can be
    downloaded, or a snippet fetched, after the analysis was made."""
    tracks = list(tracks)
    songs = get_library().video_ids()
    audio_dir = os.path.join(VIBE_DIR, "audio")
    try:
        snippets = {name.rsplit(".", 1)[0] for name in os.listdir(audio_dir)
                    if name.endswith((".m4a", ".wav"))}
    except OSError:
        snippets = set()
    # Own files are only looked up when played: that reads the network share.
    local = any(t.get("source") == "local" for t in tracks) and _local_files() is not None
    for t in tracks:
        t["full_song"] = t.get("videoId") in songs or (local and t.get("source") == "local")
        t["has_preview"] = t["full_song"] or t.get("videoId") in snippets
    return tracks


@app.route("/api/sort/preview/<video_id>")
def sort_preview(video_id):
    """Play a track on the sorter pages: the whole downloaded song, the owner's own
    file for a local track's key (lf-...), else the snippet.

    The 60s snippet from the middle is what the embedding was computed from.
    It is the fallback for tracks that are not downloaded, such as new likes
    that are in no playlist yet; the sorter itself keeps using it. Both answer
    range requests, so the browser can seek.

    Returns 404 when there is neither (snippet pruned with --prune-audio, or
    never fetched); the UI falls back to a link out to YouTube Music.
    """
    if not re.fullmatch(r"[A-Za-z0-9_-]{5,20}", video_id or ""):
        return jsonify({"error": "bad id"}), 400
    if video_id.startswith("lf-"):
        finder = _local_files()
        song = finder.find(video_id) if finder else None
    else:
        song = get_library().path_for_video(video_id)
    if song:
        return send_file(song, conditional=True,
                         mimetype=mimetypes.guess_type(song)[0] or "application/octet-stream")
    audio_dir = os.path.join(VIBE_DIR, "audio")
    # m4a is what new fetches store; wav is the older format, still readable.
    for extension, mime in (("m4a", "audio/mp4"), ("wav", "audio/wav")):
        name = f"{video_id}.{extension}"
        if os.path.exists(os.path.join(audio_dir, name)):
            return send_from_directory(audio_dir, name, mimetype=mime)
    return jsonify({"error": "no preview"}), 404


@app.route("/api/sort/assign", methods=["POST"])
def sort_assign():
    """Place one queued track. The pick is also a training label: the track
    joins the playlist, and playlists are what the next training run reads."""
    body = request.json or {}
    video_id, playlist = body.get("videoId"), body.get("playlist")
    if not video_id or not playlist:
        return jsonify({"error": "videoId and playlist are required"}), 400

    playlist_id = _playlist_ids().get(playlist)
    if not playlist_id:
        return jsonify({"error": f"unknown playlist {playlist!r}"}), 400

    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        headers_to_ytmusic().add_playlist_items(
            playlist_id, [video_id], duplicates=False)
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    _drop_from_queue(video_id)
    _log_decision({"kind": "manual", "videoId": video_id,
                   "playlist": playlist,
                   "title": body.get("title"), "artist": body.get("artist")})
    return jsonify({"ok": True})


@app.route("/api/sort/skip", methods=["POST"])
def sort_skip():
    """Leave a track unsorted. It stays liked and reappears on a later run
    once the model has learned more."""
    video_id = (request.json or {}).get("videoId")
    if not video_id:
        return jsonify({"error": "videoId is required"}), 400
    _drop_from_queue(video_id)
    _log_decision({"kind": "skipped", "videoId": video_id})
    return jsonify({"ok": True})


# ── Misfiled tracks: the remodel proposals, reviewed one at a time ──────────
#
# /sort handles likes that are in no playlist. This handles the opposite: a
# track that is filed, but whose playlist the model scores badly while another
# scores well. The nightly `vibe_remodel.py plan` writes the proposals; here
# they are served minus the ones already decided, and a decision either moves
# the track (add to target, then remove from source) or keeps it, which hides
# it while it stays in that playlist.

def _overlap_inputs():
    """(library, vectors, exclude, cache key), or None before anything is embedded."""
    meta = _read_json(f"{VIBE_DIR}/thresholds.json", {})
    backend = meta.get("vectors_backend") or meta.get("backend") or "effnet"
    npz = os.path.join(VIBE_DIR, "embeddings", f"{backend}.npz")
    if not os.path.exists(npz) or not os.path.exists(VIBE_LIBRARY_FILE):
        return None
    key = (os.path.getmtime(npz), os.path.getmtime(VIBE_LIBRARY_FILE),
           tuple(_sorter_excludes()))
    return npz, key


def _overlap_state():
    """The overlap analysis and the vectors behind it, recomputed only when
    the embeddings or the library change."""
    inputs = _overlap_inputs()
    if inputs is None:
        return None
    npz, key = inputs
    if _overlap_cache["key"] != key:
        import numpy as np
        from scripts.vibe import overlap
        lib = _read_json(VIBE_LIBRARY_FILE, {})
        with np.load(npz) as data:
            vectors = {k: data[k] for k in data.files}
        exclude = _sorter_excludes()
        result = overlap.analyse(lib, vectors, exclude=exclude)
        if result is not None:
            result["splits"] = overlap.split_summary(lib, vectors, exclude=exclude)
        _overlap_cache.update(key=key, value=result,
                              vectors=(lib, vectors, exclude))
    return _overlap_cache


@app.route("/api/sort/overlap")
def sort_overlap():
    """How the playlists overlap in sound: confusion matrix, entangled pairs,
    tracks worth a second look, and which playlists look like two."""
    state = _overlap_state()
    if state is None or state["value"] is None:
        return jsonify({"playlists": [], "stats": {}, "matrix": {},
                        "centroid_similarity": {}, "pairs": [], "tracks": [],
                        "splits": {}, "destinations": []})
    _mark_playable(state["value"]["tracks"])
    # Every playlist a review move may target, embedded or not yet.
    return jsonify({**_json_safe(state["value"]), "destinations": sorted(_playlist_ids())})


@app.route("/api/sort/split")
def sort_split():
    """One playlist's plot: coordinates, its two halves, and the groups in it.

    A point's g is its group: the index in the kept groups (groups: "kept") or
    in the proposal ("proposed"); null for a track in none of them. groups is
    null when the playlist has neither.
    """
    title = request.args.get("playlist", "")
    state = _overlap_state()
    if state is None:
        return jsonify({"error": "nothing embedded yet"}), 404
    from scripts.vibe import groups, overlap
    lib, vectors, exclude = state["vectors"]
    detail = overlap.split_detail(lib, vectors, title, exclude=exclude)
    if detail is None:
        return jsonify({"error": f"unknown playlist {title!r}"}), 404
    proposals_file, confirmed_file = _groups_files()
    kept = groups.load(confirmed_file, {}).get(title)
    gs = kept or ((groups.load(proposals_file, {}).get("playlists") or {}).get(title) or {}).get("groups")
    ids = [pt["videoId"] for pt in detail["points"]]
    of = groups.plot_groups(ids, groups.track_vectors({i: vectors[i] for i in ids}), gs or [], bool(kept))
    for pt in detail["points"]:
        pt["g"] = of.get(pt["videoId"])
    detail["groups"] = ("kept" if kept else "proposed") if of else None
    _mark_playable(ex for cluster in detail["clusters"] for ex in cluster["examples"])
    return jsonify(_json_safe(detail))


# ── Sub-groups inside a playlist (vibe/groups.py) from the Sorter page ──────
# The groups layer: discover proposes how many sounds a playlist holds, the
# owner names and confirms them here instead of on the command line. Nothing
# here changes a YouTube playlist, a file or the sorter model; writing the
# group playlists stays the separate `vibe_groups.py playlists` step.

GROUP_NAME_MAX = 60
_groups_job = {"state": "idle", "steps": [], "started": None, "finished": None,
               "error": None}
_groups_job_lock = threading.Lock()
_groups_name_lock = threading.Lock()
_groups_thread = None


def _groups_files():
    return f"{VIBE_DIR}/groups.json", f"{VIBE_DIR}/groups_confirmed.json"


def _groups_llm_configured():
    return bool(os.getenv("VIBE_LLM_URL") and os.getenv("VIBE_LLM_MODEL"))


def _save_confirmed(confirmed):
    from scripts.vibe import groups
    groups.save(_groups_files()[1], confirmed)


def _clean_group_name(value):
    name = re.sub(r"\s+", " ", str(value or "")).strip()
    if not name:
        raise ValueError("a group needs a name")
    if len(name) > GROUP_NAME_MAX:
        raise ValueError(f"a group name is at most {GROUP_NAME_MAX} characters")
    return name


def _groups_job_run(steps):
    """Run vibe_groups.py steps one after the other, at idle priority."""
    script = os.path.join(_SCRIPTS_DIR, "vibe_groups.py")
    env = {**os.environ, "VIBE_DATA_DIR": VIBE_DIR,
           # The NAS is shared: a few threads, lowest priority.
           "OMP_NUM_THREADS": "2", "OPENBLAS_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"}
    error = None
    for step in steps:
        with _groups_job_lock:
            _groups_job["step"] = step
        try:
            nice = ["nice", "-n", "19"] if shutil.which("nice") else []
            proc = subprocess.run(
                [*nice, sys.executable, script, *step.split()], env=env, cwd=_SCRIPTS_DIR,
                capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            error = f"{step}: took longer than an hour"
            break
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
            error = f"{step}: " + (" / ".join(tail) or f"exit {proc.returncode}")
            break
    with _groups_job_lock:
        _groups_job.update(state="failed" if error else "done", error=error, step=None,
                           finished=datetime.datetime.now().isoformat(timespec="seconds"))


def _groups_job_start(steps):
    """Start a background run; False when one is already running."""
    global _groups_thread
    with _groups_job_lock:
        if _groups_job["state"] == "running":
            return False
        _groups_job.update(state="running", steps=list(steps), step=None, error=None,
                           started=datetime.datetime.now().isoformat(timespec="seconds"),
                           finished=None)
    _groups_thread = threading.Thread(target=_groups_job_run, args=(list(steps),), daemon=True)
    _groups_thread.start()
    return True


@app.route("/api/sort/groups")
def sort_groups():
    """The proposed groups per playlist, the confirmed ones, and the background run."""
    from scripts.vibe import groups
    proposals_file, confirmed_file = _groups_files()
    proposals = groups.load(proposals_file, {})
    confirmed = groups.load(confirmed_file, {})
    playlists = {}
    for title, prop in (proposals.get("playlists") or {}).items():
        gs = []
        for g in prop.get("groups") or []:
            gs.append({**{k: v for k, v in g.items() if k != "centroid"},
                       "examples": [dict(e) for e in g.get("examples") or []]})
        playlists[title] = {**prop, "groups": gs}
    _mark_playable(e for p in playlists.values() for g in p["groups"] for e in g["examples"])
    with _groups_job_lock:
        job = dict(_groups_job)
    return jsonify(_json_safe({
        "at": proposals.get("at"),
        "playlists": playlists,
        "confirmed": {t: [{"name": g["name"], "confirmed_at": g.get("confirmed_at")} for g in gs]
                      for t, gs in confirmed.items()},
        "job": job,
        "llm": _groups_llm_configured(),
    }))


@app.route("/api/sort/groups/members")
def sort_groups_members():
    """The tracks of each confirmed group of one playlist, nearest first."""
    from scripts.vibe import groups
    title = request.args.get("playlist", "")
    confirmed = groups.load(_groups_files()[1], {})
    if title not in confirmed:
        return jsonify({"error": f"no confirmed groups for {title!r}"}), 404
    state = _overlap_state()
    if state is None:
        return jsonify({"error": "nothing embedded yet"}), 404
    lib, raw, exclude = state["vectors"]
    found = groups.memberships(lib, groups.track_vectors(raw), {title: confirmed[title]},
                               exclude=exclude)
    members = {name: [{"videoId": t["videoId"], "artist": t.get("artist"), "title": t.get("title")}
                      for t in tracks] for name, tracks in found.items()}
    _mark_playable(t for tracks in members.values() for t in tracks)
    return jsonify({"playlist": title, "groups": members})


@app.route("/api/sort/groups/confirm", methods=["POST"])
def sort_groups_confirm():
    """Keep the named groups of one playlist: {playlist, names: {number: name}}.

    Groups left out are not kept. Replaces earlier confirmed groups of that
    playlist, as the command line does.
    """
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title = body.get("playlist") or ""
    try:
        names = {}
        for num, name in (body.get("names") or {}).items():
            if not str(num).isdigit():
                raise ValueError(f"group number expected, got {num!r}")
            names[int(num)] = _clean_group_name(name)
        if not names:
            raise ValueError("keep at least one group, or reject the proposal")
        proposals_file, confirmed_file = _groups_files()
        confirmed = groups.confirm((groups.load(proposals_file, {}).get("playlists") or {}),
                                   groups.load(confirmed_file, {}), title, names)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed.get(title, [])]})


@app.route("/api/sort/groups/rename", methods=["POST"])
def sort_groups_rename():
    """Rename one confirmed group: {playlist, name, new_name}."""
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, old = body.get("playlist") or "", body.get("name") or ""
    confirmed = groups.load(_groups_files()[1], {})
    group = next((g for g in confirmed.get(title, []) if g["name"] == old), None)
    if group is None:
        return jsonify({"error": f"{title!r} has no confirmed group {old!r}"}), 404
    try:
        new = _clean_group_name(body.get("new_name"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    taken = {g["name"].lower() for gs in confirmed.values() for g in gs if g is not group}
    if new.lower() in taken:
        return jsonify({"error": f"group name {new!r} is already used"}), 400
    group["name"] = new
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed[title]]})


@app.route("/api/sort/groups/remove", methods=["POST"])
def sort_groups_remove():
    """Drop one confirmed group ({playlist, name}) or all of a playlist ({playlist})."""
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, name = body.get("playlist") or "", body.get("name")
    confirmed = groups.load(_groups_files()[1], {})
    if title not in confirmed:
        return jsonify({"error": f"no confirmed groups for {title!r}"}), 404
    if name is None:
        confirmed.pop(title)
    else:
        kept = [g for g in confirmed[title] if g["name"] != name]
        if len(kept) == len(confirmed[title]):
            return jsonify({"error": f"{title!r} has no confirmed group {name!r}"}), 404
        if kept:
            confirmed[title] = kept
        else:
            confirmed.pop(title)
    _save_confirmed(confirmed)
    return jsonify({"playlist": title, "groups": [g["name"] for g in confirmed.get(title, [])]})


@app.route("/api/sort/groups/another-name", methods=["POST"])
def sort_groups_another_name():
    """Ask the model for another name for one proposed group.

    {playlist, number, avoid: [name]}: avoid is what the page shows for the
    other groups. The new name is stored as the group's proposal; nothing is
    kept until the owner confirms.
    """
    from scripts.vibe import groups
    body = request.get_json(silent=True) or {}
    title, number, avoid = body.get("playlist") or "", body.get("number"), body.get("avoid") or []
    if not str(number).isdigit() or not isinstance(avoid, list):
        return jsonify({"error": "expected {playlist, number, avoid: [name]}"}), 400
    if not _groups_llm_configured():
        return jsonify({"error": "naming needs VIBE_LLM_URL and VIBE_LLM_MODEL"}), 400
    proposals_file, confirmed_file = _groups_files()
    # One at a time, and never while a run rewrites the same file.
    with _groups_name_lock:
        with _groups_job_lock:
            if _groups_job["state"] == "running":
                return jsonify({"error": "a run is already going"}), 409
        proposals = groups.load(proposals_file, {})
        kept = [g["name"] for t, gs in groups.load(confirmed_file, {}).items() if t != title for g in gs]
        try:
            llm = groups.llm_config()
            name = groups.another_name(
                proposals.get("playlists") or {}, title, int(number),
                lambda prompt: groups.ask_llm(prompt, *llm, timeout=45, temperature=0.9),
                avoid=[*(str(a)[:GROUP_NAME_MAX] for a in avoid[:20]), *kept])
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:  # gateway down, timeout, unreadable key file
            app.logger.warning("another group name failed: %s", type(exc).__name__)
            return jsonify({"error": "the model did not answer, try again in a moment"}), 502
        if not name:
            return jsonify({"error": "the model had no new name, type your own"}), 502
        # A run may have rewritten the file while the model was thinking: store the
        # name only on the same proposal, and leave the file to a run still going.
        with _groups_job_lock:
            fresh = groups.load(proposals_file, {})
            if _groups_job["state"] != "running" and fresh.get("at") == proposals.get("at"):
                for g in fresh["playlists"][title]["groups"]:
                    if g["number"] == int(number):
                        groups.offer_name(g, name)
                groups.save(proposals_file, fresh)
    return jsonify({"playlist": title, "number": int(number), "name": name})


@app.route("/api/sort/groups/discover", methods=["POST"])
def sort_groups_discover():
    """Look for groups again in the background, then name them when an LLM is set.

    {redo: true} also re-splits playlists that already have confirmed groups
    (their confirmed groups stay until confirmed again). {only: "name"} only
    asks for names.
    """
    body = request.get_json(silent=True) or {}
    if body.get("only") == "name":
        if not _groups_llm_configured():
            return jsonify({"error": "naming needs VIBE_LLM_URL and VIBE_LLM_MODEL"}), 400
        steps = ["name"]
    else:
        steps = ["discover --redo" if body.get("redo") else "discover"]
        if _groups_llm_configured():
            steps.append("name")
    if not _groups_job_start(steps):
        return jsonify({"error": "a run is already going"}), 409
    return jsonify({"started": steps}), 202


def _remodel_rows():
    import csv
    if not os.path.exists(REMODEL_REVIEW_FILE):
        return []
    with open(REMODEL_REVIEW_FILE, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _remodel_decisions():
    return _read_json(REMODEL_DECISIONS_FILE, {})


def _record_remodel_decision(video_id, **fields):
    decisions = _remodel_decisions()
    decisions[video_id] = {**fields,
                           "at": datetime.datetime.utcnow().isoformat()}
    os.makedirs(VIBE_DIR, exist_ok=True)
    tmp = REMODEL_DECISIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(decisions, f, indent=2, ensure_ascii=False)
    os.replace(tmp, REMODEL_DECISIONS_FILE)


@app.route("/api/sort/remodel")
def sort_remodel():
    decided = _remodel_decisions()
    tracks = []
    for row in _remodel_rows():
        video_id, current = row.get("videoId"), row.get("current")
        # A kept track stays hidden while it sits in that playlist; a moved
        # one reappears only if the next plan flags it in its new home.
        if decided.get(video_id, {}).get("from") == current:
            continue
        tracks.append({
            "videoId": video_id,
            "artist": row.get("artist"),
            "title": row.get("title"),
            "current": current,
            "p_current": float(row.get("p_current") or 0),
            "suggested": row.get("suggested"),
            "p_suggested": float(row.get("p_suggested") or 0),
            "runner_up": row.get("runner_up") or None,
            "p_runner_up": float(row.get("p_runner_up") or 0),
        })
    _mark_playable(tracks)
    generated_at = None
    if os.path.exists(REMODEL_REVIEW_FILE):
        generated_at = datetime.datetime.utcfromtimestamp(
            os.path.getmtime(REMODEL_REVIEW_FILE)).isoformat()
    return jsonify({"generated_at": generated_at, "tracks": tracks,
                    "playlists": sorted(_playlist_ids().keys())})


@app.route("/api/sort/remodel/move", methods=["POST"])
def sort_remodel_move():
    body = request.json or {}
    video_id, current, target = (body.get("videoId"), body.get("current"),
                                 body.get("target"))
    if not video_id or not current or not target:
        return jsonify({"error": "videoId, current and target are required"}), 400
    error = _move_between_playlists(video_id, current, target,
                                    body.get("title"), body.get("artist"))
    if error:
        return jsonify({"error": error[0]}), error[1]
    _relocate_download(video_id, current, target)
    return jsonify({"ok": True})


def _relocate_download(video_id, current, target):
    """Let the downloaded file follow a YouTube move into the target's folder.

    Without this a review move left the file in the old folder, and the nightly
    download fetched a second copy into the new one: the player then showed the
    track twice, and the duplicate finder, which reads the playlists, saw
    nothing (card 17). Returns {old relpath: new relpath}; empty when there was
    no file to move, or when the target folder already has the track (that
    leftover is housekeeping's to quarantine, never a second copy here)."""
    from scripts.download import folder_name
    from scripts.housekeeping import ARCHIVE, read_archive, relocate_one
    src, dst = folder_name(current), folder_name(target)
    if video_id in read_archive(os.path.join(DOWNLOAD_DIR, dst, ARCHIVE)):
        return {}
    try:
        moved = relocate_one(DOWNLOAD_DIR, video_id, src, dst)
    except OSError as e:  # the YouTube move stands; housekeeping catches up
        app.logger.warning("move %s: file not relocated: %s", video_id, e)
        return {}
    if moved:
        library = get_library()
        for old, new in moved.items():   # same ids, so a playing track keeps playing
            library.note_moved(DOWNLOAD_DIR, old, new)
        library.scan_async()             # rebuilds the folder playlists
    return moved


def _move_between_playlists(video_id, current, target, title=None, artist=None):
    """Move one track on YouTube Music and record it everywhere a move counts:
    the cached library, the moves ledger, the remodel decisions and the
    decision log (a move is a training label). Returns None, or (error, status).

    Shared by the misfiled review, the stats review and the player."""
    if target == current:
        return "target is the current playlist", 400
    if target not in _playlist_ids():
        return f"unknown playlist {target!r}", 400

    lib = _read_json(VIBE_LIBRARY_FILE, None)
    if not lib:
        return "no cached library", 500
    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        from scripts.vibe.moves import move_track, relocate_in_library
        move_track(headers_to_ytmusic(), lib, video_id, current, target)
    except Exception as e:
        return str(e), 500

    # Mirror the move in the cached library so the same track can't be moved
    # from a playlist it has just left, and the stats stay consistent.
    relocate_in_library(lib, video_id, current, target)
    _save_library(lib)

    record = {"videoId": video_id, "artist": artist,
              "title": title, "current": current, "target": target}
    os.makedirs(os.path.dirname(MOVES_LEDGER_FILE), exist_ok=True)
    with open(MOVES_LEDGER_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps({**record, "source": "ui",
                            "moved_at": datetime.datetime.utcnow().isoformat()},
                           ensure_ascii=False) + "\n")
    _record_remodel_decision(video_id, action="move", **{"from": current},
                             to=target)
    _log_decision({"kind": "remodel", "videoId": video_id, "playlist": target,
                   "from": current, "title": title, "artist": artist})
    return None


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


@app.route("/api/sort/remodel/keep", methods=["POST"])
def sort_remodel_keep():
    body = request.json or {}
    video_id, current = body.get("videoId"), body.get("current")
    if not video_id or not current:
        return jsonify({"error": "videoId and current are required"}), 400
    _record_remodel_decision(video_id, action="keep", **{"from": current})
    _log_decision({"kind": "remodel_keep", "videoId": video_id,
                   "playlist": current})
    return jsonify({"ok": True})


# ── Duplicates: same track twice in a playlist (A), in several playlists (B),
# or the same song under different uploads (C). Computed from the cached
# library on request — no model involved — and resolved one group at a time.

def _dupes():
    from scripts.vibe.dedupe import find_duplicates
    lib = _read_json(VIBE_LIBRARY_FILE, None) or {"playlists": []}
    return lib, find_duplicates(lib, _sorter_excludes())


def _dupes_decisions():
    return _read_json(DUPES_DECISIONS_FILE, {})


def _dupes_hidden(decided, key):
    """Whether a decided group stays off the page.

    A skip hides it for good. A resolve (or keep) removed every copy but the
    kept one, so the group only exists again when a removed copy came back —
    the nightly sort re-filed one (#596), or it was added by hand. Then the
    decision no longer holds and the group is shown again."""
    decision = decided.get(key)
    return bool(decision) and decision.get("action") == "skip"


def _dupes_resurfaced(decided, key):
    decision = decided.get(key) or {}
    if decision.get("action") not in ("resolve", "keep"):
        return None
    return {"keep": decision.get("keep"), "at": decision.get("at")}


def _record_dupes_decision(key, **fields):
    decisions = _dupes_decisions()
    decisions[key] = {**fields, "at": datetime.datetime.utcnow().isoformat()}
    os.makedirs(VIBE_DIR, exist_ok=True)
    tmp = DUPES_DECISIONS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(decisions, f, indent=2, ensure_ascii=False)
    os.replace(tmp, DUPES_DECISIONS_FILE)


def _save_library(lib):
    tmp = VIBE_LIBRARY_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(lib, f, indent=2, ensure_ascii=False)
    os.replace(tmp, VIBE_LIBRARY_FILE)


def _ledger_removals(removals, reason):
    os.makedirs(os.path.dirname(REMOVALS_LEDGER_FILE), exist_ok=True)
    stamp = datetime.datetime.utcnow().isoformat()
    with open(REMOVALS_LEDGER_FILE, "a", encoding="utf-8") as f:
        for r in removals:
            f.write(json.dumps({**r, "reason": reason, "source": "ui",
                                "removed_at": stamp}, ensure_ascii=False) + "\n")


def _quarantine_resolved(lib, removals, keep_of):
    """The file follows its playlist removal into housekeeping's quarantine.

    Without this the loser of a resolved duplicate stayed in its old folder
    (card 17). Only placements that really left the cached library count, so a
    failed YouTube call never touches a file. Returns response fields, each
    present only when it has something to say."""
    from scripts.housekeeping import new_run_folder, quarantine_removed
    still = {(p["title"], t.get("videoId"))
             for p in lib.get("playlists", []) for t in p.get("tracks", [])}
    gone = [pair for pair in dict.fromkeys((r["playlist"], r["videoId"]) for r in removals)
            if pair not in still]
    dest_root = new_run_folder()          # one run folder for the whole click
    moved, kept, errors = 0, [], []
    for title, video_id in gone:
        try:
            status, names = quarantine_removed(lib, video_id, title, keep_of(video_id),
                                               base=DOWNLOAD_DIR, dest_root=dest_root)
        except Exception as e:  # noqa: BLE001 - the removal stands; the user is told
            app.logger.warning("resolve %s in %s: file not quarantined: %s",
                               video_id, title, e)
            errors.append(f"{title}: {e}")
            continue
        if status == "moved":
            moved += len(names)
        elif status == "only_copy":
            kept += [f"{title}: {n}" for n in names]
    if moved or errors:
        get_library().scan_async()        # the player drops what left the folder
    fields = {"quarantined": moved, "files_kept": kept, "file_errors": errors}
    return {k: v for k, v in fields.items() if v}


@app.route("/api/sort/duplicates")
def sort_duplicates():
    lib, dupes = _dupes()
    decided = _dupes_decisions()

    tier_a = [{"playlist": w["playlist"], "videoId": w["videoId"],
               "artist": w["track"].get("artist"), "title": w["track"].get("title"),
               "extra": w["count"] - 1}
              for w in dupes["within"]]

    groups = []
    for entry in dupes["across"]:
        key = f"B:{entry['videoId']}"
        if _dupes_hidden(decided, key):
            continue
        track = entry["track"]
        groups.append({
            "key": key, "tier": "B", "videoId": entry["videoId"],
            "artist": track.get("artist"), "title": track.get("title"),
            "options": [{"value": p, "label": p} for p in entry["playlists"]],
            "note": "in several playlists — keep it in which one?",
            "resurfaced": _dupes_resurfaced(decided, key),
        })
    for group in dupes["reuploads"]:
        ids = sorted(group["copies"])
        key = "C:" + ",".join(ids)
        if _dupes_hidden(decided, key):
            continue
        copies = group["copies"]
        all_playlists = {p for info in copies.values() for p in info["playlists"]}
        first = copies[ids[0]]["track"]
        groups.append({
            "key": key, "tier": "C", "videoId": ids[0],
            "artist": first.get("artist"), "title": first.get("title"),
            "options": [{"value": vid,
                         "label": f"{copies[vid]['track'].get('artist') or '?'} — "
                                  f"{copies[vid]['track'].get('title') or '?'}",
                         "playlists": copies[vid]["playlists"],
                         "videoId": vid}
                        for vid in ids],
            "note": ("same song uploaded twice in one playlist" if len(all_playlists) == 1
                     else "copies live in different playlists — the loser leaves its playlist entirely"),
            "resurfaced": _dupes_resurfaced(decided, key),
        })
    _mark_playable([*groups, *(o for g in groups for o in g["options"] if o.get("videoId"))])
    groups.sort(key=lambda g: (g["tier"], (g["artist"] or "").lower(), (g["title"] or "").lower()))
    return jsonify({"tier_a": tier_a, "tier_a_extra": sum(t["extra"] for t in tier_a),
                    "groups": groups, "playlists": dupes["playlists"]})


@app.route("/api/sort/duplicates/resolve", methods=["POST"])
def sort_duplicates_resolve():
    body = request.json or {}
    key, keep = body.get("key"), body.get("keep")
    if not key:
        return jsonify({"error": "key is required"}), 400
    lib, dupes = _dupes()
    placements = dupes["placements"]
    removals, reason = [], ""

    if key == "A":
        for w in dupes["within"]:
            for extra in w["entries"][1:]:
                removals.append({"tier": "A", "playlist": w["playlist"],
                                 "videoId": w["videoId"],
                                 "setVideoId": extra.get("setVideoId"),
                                 "label": f"{w['track'].get('artist')} — {w['track'].get('title')}"})
        reason = "listed twice in this playlist"
    elif key.startswith("B:"):
        video_id = key[2:]
        titles = sorted({t for t, _ in placements.get(video_id, [])})
        if keep not in titles:
            return jsonify({"error": f"keep must be one of {titles}"}), 400
        for title, track in placements.get(video_id, []):
            if title != keep:
                removals.append({"tier": "B", "playlist": title, "videoId": video_id,
                                 "setVideoId": track.get("setVideoId"),
                                 "label": f"{track.get('artist')} — {track.get('title')}"})
        reason = f"kept in {keep}"
    elif key.startswith("C:"):
        ids = key[2:].split(",")
        if keep not in ids:
            return jsonify({"error": "keep must be one of the copies"}), 400
        for video_id in ids:
            if video_id == keep:
                continue
            for title, track in placements.get(video_id, []):
                removals.append({"tier": "C", "playlist": title, "videoId": video_id,
                                 "setVideoId": track.get("setVideoId"),
                                 "label": f"{track.get('artist')} — {track.get('title')}"})
        reason = f"kept copy {keep}"
    else:
        return jsonify({"error": "unknown key"}), 400

    if not removals:
        if key != "A":
            _record_dupes_decision(key, action="keep", keep=keep)
        return jsonify({"ok": True, "removed": 0})

    try:
        from scripts.ytmusic_auth import headers_to_ytmusic
        from scripts.vibe.removals import remove_placements
        done, failed, errors = remove_placements(headers_to_ytmusic(), lib, removals)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    if done:
        _save_library(lib)
        _ledger_removals([r for r in removals], reason)
        _log_decision({"kind": "dedupe", "tier": key[0], "removed": done, "keep": keep})
    if key != "A" and not failed:
        _record_dupes_decision(key, action="resolve", keep=keep, removed=done)
    # Tier A keeps one placement in the same playlist, so its file stays.
    files = {}
    if done and key != "A":
        files = _quarantine_resolved(lib, removals,
                                     lambda vid: keep if key.startswith("C:") else vid)
    if failed:
        return jsonify({"error": "; ".join(errors), "removed": done, **files}), 500
    return jsonify({"ok": True, "removed": done, **files})


@app.route("/api/sort/duplicates/skip", methods=["POST"])
def sort_duplicates_skip():
    key = (request.json or {}).get("key")
    if not key or key == "A":
        return jsonify({"error": "key is required"}), 400
    _record_dupes_decision(key, action="skip")
    return jsonify({"ok": True})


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
    app.run(host="0.0.0.0", port=8080)