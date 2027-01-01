"""Library, streaming and artwork endpoints for the player."""

import mimetypes
import os
import subprocess
from collections import OrderedDict
from threading import BoundedSemaphore, Lock
from flask import Blueprint, Response, abort, current_app, jsonify, request, send_file

from scripts import group_playlists
from scripts.musiclib import download_name, extract_art

bp = Blueprint("library", __name__)

# slim images ship a minimal mime table; browsers need the right type to play audio
for _ext, _mime in ((".flac", "audio/flac"), (".opus", "audio/ogg"), (".ogg", "audio/ogg"),
                    (".m4a", "audio/mp4"), (".aac", "audio/aac"), (".wma", "audio/x-ms-wma")):
    mimetypes.add_type(_mime, _ext)


def _lib():
    return current_app.config["get_library"]()


def _int(name, default):
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


@bp.route("/api/library/tracks")
def tracks():
    return jsonify(_lib().list_tracks(
        q=request.args.get("q", ""),
        artist=request.args.get("artist"),
        album=request.args.get("album"),
        album_artist=request.args.get("album_artist"),
        source=request.args.get("source"),
        credit=request.args.get("credit"),
        by=request.args.get("by"),
        needs_tags=request.args.get("needs_tags") == "1",
        sort=request.args.get("sort", "artist"),
        direction=request.args.get("dir"),
        page=_int("page", 1),
        limit=_int("limit", 50),
    ))


@bp.route("/api/library/artists")
def artists():
    return jsonify(_lib().artists())


@bp.route("/api/library/albums")
def albums():
    return jsonify(_lib().albums(artist=request.args.get("artist")))


def _playlist_call(fn, *args):
    try:
        return fn(*args), None
    except ValueError as e:
        return None, (jsonify({"error": str(e)}), 400)
    except LookupError as e:
        return None, (jsonify({"error": str(e)}), 404)
    except PermissionError as e:
        return None, (jsonify({"error": str(e)}), 403)


@bp.route("/api/library/playlists", methods=["GET", "POST"])
def playlists():
    lib = _lib()
    if request.method == "GET":
        return jsonify(lib.playlists())
    pid, err = _playlist_call(lib.create_playlist, (request.get_json(silent=True) or {}).get("name"))
    if err:
        return err
    ids = (request.get_json(silent=True) or {}).get("track_ids") or []
    if ids:
        lib.add_to_playlist(pid, [i for i in ids if isinstance(i, int)])
    return jsonify({"id": pid}), 201


@bp.route("/api/library/playlists/<int:pid>", methods=["GET", "PATCH", "DELETE"])
def playlist(pid):
    lib = _lib()
    info = lib.get_playlist(pid)
    if info is None:
        return jsonify({"error": "No such playlist"}), 404
    if request.method == "GET":
        return jsonify({**info, "tracks": lib.playlist_tracks(pid)})
    if request.method == "PATCH":
        _, err = _playlist_call(lib.rename_playlist, pid, (request.get_json(silent=True) or {}).get("name"))
    else:
        _, err = _playlist_call(lib.delete_playlist, pid)
    return err or jsonify({"ok": True})


@bp.route("/api/library/playlists/<int:pid>/tracks", methods=["POST"])
def playlist_add(pid):
    ids = [i for i in ((request.get_json(silent=True) or {}).get("track_ids") or []) if isinstance(i, int)]
    n, err = _playlist_call(_lib().add_to_playlist, pid, ids)
    return err or jsonify({"added": n})


@bp.route("/api/library/playlists/<int:pid>/tracks/<int:track_id>", methods=["DELETE"])
def playlist_remove(pid, track_id):
    _, err = _playlist_call(_lib().remove_from_playlist, pid, track_id)
    return err or jsonify({"ok": True})


@bp.route("/api/library/group-playlists")
def groups():
    """The kept groups of the sorter; read-only here, they are renamed and removed on the sorter page."""
    return jsonify(group_playlists.overview(_lib(), current_app.config["get_group_playlists_file"]()))


@bp.route("/api/library/group-playlists/<gid>")
def group(gid):
    found = group_playlists.detail(_lib(), current_app.config["get_group_playlists_file"](), gid)
    return jsonify(found) if found else (jsonify({"error": "No such group"}), 404)


@bp.route("/api/library/roots")
def roots():
    return jsonify(_lib().roots_info())


@bp.route("/api/library/organize/preview")
def organize_preview():
    lib = _lib()
    return jsonify({**lib.organize_preview(request.args.get("source", "import")), "can_undo": lib.organize_can_undo()})


@bp.route("/api/library/organize/apply", methods=["POST"])
def organize_apply():
    return jsonify(_lib().organize_apply((request.get_json(silent=True) or {}).get("source", "import")))


@bp.route("/api/library/organize/undo", methods=["POST"])
def organize_undo():
    return jsonify(_lib().organize_undo())


@bp.route("/api/library/stats")
def stats():
    return jsonify(_lib().stats())


@bp.route("/api/library/rescan", methods=["POST"])
def rescan():
    """`?force=1` lets the scan remove most of a root in one go (see MASS_REMOVAL_SHARE in musiclib)."""
    started = _lib().scan_async(force=request.args.get("force") in ("1", "true"))
    return jsonify({"started": started}), 202 if started else 200


@bp.route("/api/library/scan-status")
def scan_status():
    return jsonify(_lib().scan_status())


def _track_file(track_id):
    """(row, absolute path, mime type) of a track that is on disk inside its library root; 404 for anything else."""
    lib = _lib()
    row = lib.get_track(track_id)
    path = lib.resolve(row) if row is not None else None
    if path is None or not os.path.isfile(path):
        abort(404)
    return row, path, mimetypes.guess_type(path)[0] or "application/octet-stream"


@bp.route("/api/stream/<int:track_id>")
def stream(track_id):
    _, path, mime = _track_file(track_id)
    # conditional=True enables HTTP Range so the browser can seek
    return send_file(path, mimetype=mime, conditional=True)


@bp.route("/api/download/<int:track_id>")
def download(track_id):
    """The same file as /api/stream, saved by the browser as "Artist - Title.ext"."""
    row, path, mime = _track_file(track_id)
    return send_file(path, mimetype=mime, conditional=True, as_attachment=True,
                     download_name=download_name(row))


# Embedded covers are often full size (up to ~1 MB). A list of tiles asks for
# ?s=<px>: a small JPEG made once by ffmpeg and kept in memory, so a page of
# covers does not fill a slow link the music streams also need.
_THUMBS = OrderedDict()
_THUMBS_LOCK = Lock()
_THUMBS_MAX = 4000
_THUMBS_MAX_BYTES = 64 * 1024 * 1024    # all kept covers together
_THUMBS_AT_ONCE = BoundedSemaphore(2)   # a page of new tiles asks for dozens at once: two ffmpegs, the rest wait
_thumbs_bytes = 0


def _kept_thumb(key):
    with _THUMBS_LOCK:
        if key in _THUMBS:
            _THUMBS.move_to_end(key)
            return _THUMBS[key]    # b"" = no smaller version
    return None


def _keep_thumb(key, out):
    global _thumbs_bytes
    with _THUMBS_LOCK:
        _thumbs_bytes += len(out) - len(_THUMBS.pop(key, b""))
        _THUMBS[key] = out
        while len(_THUMBS) > _THUMBS_MAX or _thumbs_bytes > _THUMBS_MAX_BYTES:
            _thumbs_bytes -= len(_THUMBS.popitem(last=False)[1])


def _thumb(path, data, size):
    try:
        key = (path, os.path.getmtime(path), size)
    except OSError:
        return None
    kept = _kept_thumb(key)
    if kept is not None:
        return kept
    with _THUMBS_AT_ONCE:
        kept = _kept_thumb(key)    # made by another request while this one waited
        if kept is not None:
            return kept
        try:
            out = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", "pipe:0", "-frames:v", "1",
                 "-vf", f"scale={size}:{size}:force_original_aspect_ratio=decrease",
                 "-c:v", "mjpeg", "-q:v", "4", "-f", "image2", "pipe:1"],
                input=data, capture_output=True, timeout=15).stdout
        except subprocess.TimeoutExpired:
            out = b""              # not tried again on every page load: it would hold one of the two places each time
        except (OSError, subprocess.SubprocessError):
            return None
        if not out or len(out) >= len(data):
            out = b""              # the cover is small already: send it as it is
        _keep_thumb(key, out)
    return out


@bp.route("/api/art/<int:track_id>")
def art(track_id):
    lib = _lib()
    row = lib.get_track(track_id)
    if row is None or not row["has_art"]:
        abort(404)
    path = lib.resolve(row)
    found = extract_art(path) if path else None
    if not found:
        abort(404)
    data, mime = found
    size = _int("s", 0)
    if size:
        thumb = _thumb(path, data, max(32, min(size, 640)))
        if thumb:
            data, mime = thumb, "image/jpeg"
    resp = Response(data, mimetype=mime)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp
