"""Resident DJ endpoints: what the nightly analysis found, set plans, and what the DJ learns from your sets."""

import json
import sqlite3

from flask import Blueprint, abort, current_app, jsonify, request

from scripts.dj import learning, planner

bp = Blueprint("dj", __name__)


def _store():
    return current_app.config["get_dj_store"]()


@bp.route("/api/dj/status")
def status():
    return jsonify(_store().stats())


@bp.route("/api/dj/tracks")
def tracks():
    """Short analysis columns (bpm, key, energy...); ?ids=1,2,3 for some, all otherwise."""
    raw = request.args.get("ids")
    ids = None
    if raw:
        try:
            ids = [int(x) for x in raw.split(",") if x.strip()]
        except ValueError:
            return jsonify({"error": "ids must be numbers"}), 400
    return jsonify(_store().summaries(ids))


@bp.route("/api/dj/tracks/<int:track_id>")
def track(track_id):
    """The full analysis of one track, beat grid included."""
    result = _store().get(track_id)
    if result is None:
        abort(404)
    return jsonify(result)


@bp.route("/api/dj/plan", methods=["POST"])
def plan():
    """A set from a description: {text, minutes?, played?, nudge?, plan_id?, head?} -> the plan (see
    dj/planner.py). head: only the first 2-5 tracks, fast ("partial": true), to start playing on."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):     # a list, a string or a number is not a request
        body = {}
    text = body.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > 2000:
        return jsonify({"error": "text: describe the evening (up to 2000 characters)"}), 400
    minutes = body.get("minutes")
    if minutes is not None and (not isinstance(minutes, (int, float)) or not 10 <= minutes <= planner.MAX_MINUTES):
        return jsonify({"error": f"minutes: 10 to {planner.MAX_MINUTES}"}), 400
    played = body.get("played") or []
    if not isinstance(played, list) or len(played) > 500 or not all(isinstance(i, int) for i in played):
        return jsonify({"error": "played: a list of track ids"}), 400
    head = body.get("head")
    if head is not None and (not isinstance(head, int) or isinstance(head, bool) or not 2 <= head <= planner.HEAD_TRACKS):
        return jsonify({"error": f"head: 2 to {planner.HEAD_TRACKS} tracks"}), 400
    nudge = body.get("nudge")
    if nudge is not None and (not isinstance(nudge, str) or len(nudge) > 300):
        return jsonify({"error": "nudge: up to 300 characters"}), 400

    store = _store()
    previous = None
    if body.get("plan_id"):
        old = planner.load_plan(store.path, str(body["plan_id"])[:64])
        previous = old["event"] if old else None
    try:
        result = planner.plan(text.strip(), current_app.config["get_library"]().db_path, store.path,
                              minutes=minutes, played=played, nudge=nudge, previous=previous,
                              learner=learning.load_learner(store.path), head=head)
    except LookupError as e:
        return jsonify({"error": str(e)}), 409
    planner.save_plan(store.path, {k: body.get(k) for k in ("text", "minutes", "played", "nudge", "plan_id", "head")}, result)
    return jsonify(result)


MAX_EVENTS_BODY = 64 * 1024     # a batch of 200 events is about 40 KB


def _events_learner():
    return learning.Learner(_store().path)


def _read_body(limit):
    """At most limit + 1 bytes of the body. Content-Length can be missing (chunked) or
    wrong, so the real length is what counts, and a huge body is never read whole."""
    stream = request.stream
    data = b""
    while len(data) <= limit:
        chunk = stream.read(limit + 1 - len(data))
        if not chunk:
            break
        data += chunk
    return data


@bp.route("/api/dj/events", methods=["POST"])
def events():
    """One event or a list of them from the player view. Append-only; junk gets a 400,
    a body over MAX_EVENTS_BODY a 413."""
    too_big = jsonify({"error": "too many events in one request"}), 413
    if (request.content_length or 0) > MAX_EVENTS_BODY:
        return too_big
    if not request.is_json:
        return jsonify({"error": "send JSON"}), 400
    data = _read_body(MAX_EVENTS_BODY)
    if len(data) > MAX_EVENTS_BODY:
        return too_big
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        body = None
    batch = body if isinstance(body, list) else [body]
    if not batch or len(batch) > learning.MAX_BATCH:
        return jsonify({"error": f"send 1..{learning.MAX_BATCH} events"}), 400
    clean = []
    for i, raw in enumerate(batch):
        event, error = learning.validate_event(raw)
        if error:
            return jsonify({"error": f"event {i}: {error}"}), 400
        clean.append(event)
    ids = _events_learner().add_events(clean)
    return jsonify({"stored": len(ids), "ids": ids})


@bp.route("/api/dj/learned")
def learned():
    """A short summary for the "what I learned" panel, in plain sentences. Reads only:
    rebuilding is the nightly job's (dj_learn.py)."""
    return jsonify(_events_learner().summary())


MAX_NOTES = 500


def _track_names(ids):
    """{track_id: (title, artist)} from the player's library, read-only; {} when it cannot be read."""
    ids = sorted({i for i in ids if isinstance(i, int)})
    if not ids:
        return {}
    try:
        path = current_app.config["get_library"]().db_path
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            names = {}
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                for r in conn.execute(f"SELECT id, title, artist FROM tracks WHERE id IN "
                                      f"({', '.join('?' * len(chunk))})", chunk):
                    names[r[0]] = (r[1], r[2])
            return names
        finally:
            conn.close()
    except (sqlite3.Error, AttributeError, KeyError, TypeError):
        return {}


@bp.route("/api/dj/notes")
def notes():
    """Your notes about transitions, newest first (?limit=1..500, default 100), with the
    tracks' titles, the technique and what the learner read in them. Reads only."""
    raw = request.args.get("limit", "100")
    try:
        limit = int(raw)
    except ValueError:
        return jsonify({"error": "limit must be a number"}), 400
    limit = max(1, min(MAX_NOTES, limit))
    rows = _events_learner().notes(limit)
    names = _track_names([r[k] for r in rows for k in ("track_id", "next_track_id")])
    out = []
    for r in rows:
        title, artist = names.get(r["track_id"], (None, None))
        next_title, next_artist = names.get(r["next_track_id"], (None, None))
        out.append({"id": r["id"], "at": r["at"], "plan_id": r["plan_id"],
                    "track_id": r["track_id"], "title": title, "artist": artist,
                    "next_track_id": r["next_track_id"], "next_title": next_title, "next_artist": next_artist,
                    "technique": r["technique"], "bars": r["bars"], "position": r["position"],
                    "text": r["text"], "verdict": r["verdict"], "tags": r["tags"]})
    return jsonify({"notes": out})
