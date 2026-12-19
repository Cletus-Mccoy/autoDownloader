"""Resident DJ endpoints. Read-only for now: what the nightly analysis found."""

from flask import Blueprint, abort, current_app, jsonify, request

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
