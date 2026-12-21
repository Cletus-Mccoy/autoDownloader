"""Resident DJ view: serves its scripts. The view itself is a partial included
by player.html (templates/dj/view.html); its JavaScript lives next to it in
templates/dj/, because the image copies templates/ whole and has no static/."""

import os
import re

from flask import Blueprint, abort, current_app, send_from_directory

bp = Blueprint("dj_view", __name__)

# Only these are served: templates/ also holds the crontab and page templates.
ASSETS = {"dj_core.js", "dj_engine.js", "dj_stretch.js", "dj_tricks.js", "dj_scenes.js", "dj_scenes_retro.js", "dj_scenes_worlds.js", "dj_scenes_organic.js", "dj_scenes_club.js", "dj_scenes_dancers.js", "dj_scenes_trippy.js", "dj_scenes_wonder.js", "dj_scenes_curio.js", "dj_scenes_motion.js", "dj_visual.js", "dj_deckview.js", "dj_view.js",
          "dj_fx.js", "dj_decks.js", "dj_moves.js", "dj_keys.js"}
ASSETS |= {"dj_scenes_geoflow.js"}      # scene pack: geometric flow


@bp.route("/dj/assets/<name>")
def asset(name):
    if name not in ASSETS:
        abort(404)
    folder = os.path.join(current_app.root_path, current_app.template_folder, "dj")
    # no-cache: a new image must not leave an old engine running against a new view
    resp = send_from_directory(folder, name, mimetype="text/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# Vocal hooks from the stems pass (data/dj/hooks next to the DJ store): the
# manifest and the cut audio, read only. Only these names, so nothing else in
# the data directory can be reached.
HOOK_NAME = re.compile(r"^(manifest\.json|hooks/[0-9]+\.opus|oneshots/[0-9]+_[0-9]+\.opus)$")


@bp.route("/dj/hooks/<path:name>")
def hook(name):
    if not HOOK_NAME.match(name):
        abort(404)
    folder = os.path.join(os.path.dirname(current_app.config["get_dj_store"]().path), "hooks")
    sub, _, base = name.rpartition("/")
    mimetype = "application/json" if base.endswith(".json") else "audio/ogg"
    # send_from_directory refuses anything outside the folder; a missing file is a 404
    return send_from_directory(os.path.join(folder, sub) if sub else folder, base, mimetype=mimetype, max_age=3600)
