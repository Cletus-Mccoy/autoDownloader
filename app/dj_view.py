"""Resident DJ view: serves its scripts. The view itself is a partial included
by player.html (templates/dj/view.html); its JavaScript lives next to it in
templates/dj/, because the image copies templates/ whole and has no static/."""

import os

from flask import Blueprint, abort, current_app, send_from_directory

bp = Blueprint("dj_view", __name__)

# Only these are served: templates/ also holds the crontab and page templates.
ASSETS = {"dj_core.js", "dj_engine.js", "dj_stretch.js", "dj_tricks.js", "dj_scenes.js", "dj_scenes_retro.js", "dj_scenes_worlds.js", "dj_scenes_organic.js", "dj_scenes_club.js", "dj_scenes_dancers.js", "dj_scenes_trippy.js", "dj_visual.js", "dj_deckview.js", "dj_view.js"}


@bp.route("/dj/assets/<name>")
def asset(name):
    if name not in ASSETS:
        abort(404)
    folder = os.path.join(current_app.root_path, current_app.template_folder, "dj")
    # no-cache: a new image must not leave an old engine running against a new view
    resp = send_from_directory(folder, name, mimetype="text/javascript", max_age=0)
    resp.headers["Cache-Control"] = "no-cache"
    return resp
