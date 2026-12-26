"""Resident DJ view: the player carries the view, its scripts are served, and
the mixing maths and the real engine pass their browser test pages.

The browser pages (tests/js/) need a Chromium binary. The image has none, so
there they skip; set DJ_TEST_CHROME to a chrome or chrome-headless-shell to
run them anywhere else (Playwright's download in ~/.cache/ms-playwright is
found by itself)."""
import glob
import importlib.util
import os
import shutil
import subprocess

import pytest

_JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")


# ── the view in the player ───────────────────────────────────────────────
def test_player_has_the_dj_view(client):
    html = client.get("/").get_data(as_text=True)
    assert 'data-view="dj"' in html and ">Resident DJ<" in html          # sidebar entry
    assert 'id="dj-view"' in html                                          # the partial is included
    assert "Describe the evening or event" in html
    assert "dj:'Resident DJ'" in html                                      # page title, same name as the button
    for name in ("dj_core.js", "dj_engine.js", "dj_stretch.js", "dj_tricks.js", "dj_scenes.js", "dj_visual.js", "dj_deckview.js", "dj_view.js"):
        assert f"/dj/assets/{name}" in html


def test_dj_hooks_are_served_read_only(client, flask_app):
    """The stems pass's manifest and cut audio, from data/dj/hooks; nothing else."""
    folder = os.path.join(os.path.dirname(flask_app.config["get_dj_store"]().path), "hooks")
    os.makedirs(os.path.join(folder, "hooks"), exist_ok=True)
    os.makedirs(os.path.join(folder, "oneshots"), exist_ok=True)
    with open(os.path.join(folder, "manifest.json"), "w") as f:
        f.write('{"version": 1, "items": []}')
    with open(os.path.join(folder, "hooks", "12.opus"), "wb") as f:
        f.write(b"OggS-hook")
    with open(os.path.join(folder, "oneshots", "12_0.opus"), "wb") as f:
        f.write(b"OggS-shot")
    with open(os.path.join(os.path.dirname(folder), "secret.txt"), "w") as f:
        f.write("no")
    r = client.get("/dj/hooks/manifest.json")
    assert r.status_code == 200 and r.get_json() == {"version": 1, "items": []}
    r = client.get("/dj/hooks/hooks/12.opus")
    assert r.status_code == 200 and r.data == b"OggS-hook" and r.mimetype == "audio/ogg"
    assert client.get("/dj/hooks/oneshots/12_0.opus").data == b"OggS-shot"
    for bad in ("../secret.txt", "hooks/../../secret.txt", "hooks/%2e%2e/manifest.json", "hooks/12.wav", "secret.txt",
                "hooks/13.opus", "..%2fsecret.txt"):
        assert client.get(f"/dj/hooks/{bad}").status_code == 404, bad


@pytest.mark.parametrize("name, marker", [
    ("dj_core.js", "root.DJCore"), ("dj_engine.js", "class DJEngine"), ("dj_stretch.js", "root.DJStretch"), ("dj_tricks.js", "root.DJTricks"), ("dj_scenes.js", "root.DJScenes"), ("dj_visual.js", "root.DJVisual"), ("dj_deckview.js", "root.DJDeckView"), ("dj_view.js", "/api/dj/plan"),
])
def test_dj_scripts_are_served(client, name, marker):
    resp = client.get(f"/dj/assets/{name}")
    assert resp.status_code == 200
    assert resp.mimetype == "text/javascript"
    assert resp.headers["Cache-Control"] == "no-cache"
    assert marker in resp.get_data(as_text=True)


def test_minutes_field_allows_what_the_planner_allows(client):
    import re
    from dj import planner
    html = client.get("/").get_data(as_text=True)
    field = re.search(r'<input id="dj-minutes"[^>]*>', html).group(0)
    assert f'max="{planner.MAX_MINUTES}"' in field and 'min="10"' in field


def _asset(name):
    return open(os.path.join(os.path.dirname(_JS_DIR), "..", "templates", "dj", name), encoding="utf-8").read()


def test_space_and_media_keys_pause_the_set_instead_of_ending_it():
    view, engine = _asset("dj_view.js"), _asset("dj_engine.js")
    # a capture-phase key handler on document runs before the player's own space handler
    assert "engine.togglePause();\n}, true);" in view and "e.stopPropagation()" in view
    assert "setActionHandler('play', ours ? () => engine.resume()" in view
    for method in ("pause() {", "resume() {", "togglePause() {"):
        assert method in engine
    assert "this.ctx.suspend()" in engine and "this.paused) return;" in engine


def test_the_view_shows_what_the_dj_learned(client):
    assert 'id="dj-learned"' in client.get("/").get_data(as_text=True)
    assert "fetch('/api/dj/learned')" in _asset("dj_view.js")


def test_a_broken_stream_is_an_error_event_not_a_skip():
    from dj import learning
    js = open(os.path.join(os.path.dirname(_JS_DIR), "..", "templates", "dj", "dj_engine.js"), encoding="utf-8").read()
    assert "emit('error', { track_id: bad.track_id, value: 'stream failed' })" in js
    assert "emit('skip', { track_id: bad.track_id" not in js
    assert "error" in learning.EVENT_TYPES


def test_the_view_reports_sound_drops_and_page_gaps():
    """A listen tells what happened: the view's sound watch posts starve (the audio clock fell
    behind) and gap (the page was held up) events, rate-limited, through the same event path."""
    from dj import learning
    js = _asset("dj_view.js")
    assert "setInterval(watchSound, WATCH_MS)" in js
    assert "sendEvent(type, {" in js and "['starve', 'gap']" in js
    assert "WATCH_EVERY_MS" in js and "WATCH_MAX" in js
    assert {"starve", "gap"} <= set(learning.EVENT_TYPES)


def test_a_track_goes_to_the_worklet_in_pieces():
    """One message with a whole decoded track held Firefox's audio thread 0.4-0.7 s (silence on
    every deck at each track load): the stretch deck sends it in short pieces."""
    js = open(os.path.join(os.path.dirname(_JS_DIR), "..", "templates", "dj", "dj_stretch.js"), encoding="utf-8").read()
    assert "type: 'chunk'" in js and "LOAD_IN_FLIGHT" in js
    assert "type: 'load', channels" not in js


@pytest.mark.parametrize("name", ["view.html", "crontab", "player.html", "..%2Fplayer.html", "nope.js"])
def test_only_the_dj_scripts_are_served(client, name):
    assert client.get(f"/dj/assets/{name}").status_code == 404


# ── the browser pages ────────────────────────────────────────────────────
def _chrome():
    candidates = [os.environ.get("DJ_TEST_CHROME")]
    candidates += [shutil.which(n) for n in ("chrome-headless-shell", "chromium", "chromium-browser", "google-chrome", "chrome")]
    home = os.path.expanduser("~/.cache/ms-playwright")
    candidates += sorted(glob.glob(f"{home}/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
    candidates += sorted(glob.glob(f"{home}/chromium-*/chrome-linux*/chrome"))
    for path in candidates:
        if not path or not os.path.exists(path):
            continue
        try:   # a binary that cannot start (missing system libraries) counts as absent
            if subprocess.run([path, "--headless", "--no-sandbox", "--version"], capture_output=True, timeout=20).returncode == 0:
                return path
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None


@pytest.fixture(scope="module")
def chrome():
    path = _chrome()
    if not path:
        pytest.skip("no runnable Chromium for the browser test pages")
    return path


def _run_page(chrome, page, timeout, extra_args=()):
    spec = importlib.util.spec_from_file_location("dj_run_page", os.path.join(_JS_DIR, "run_page.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.run_page(chrome, os.path.join(_JS_DIR, page), timeout, extra_args)


def test_dj_maths_in_a_browser(chrome):
    """Beat grids, alignment, tempo, phase lock, technique curves, and the
    curves rendered on an OfflineAudioContext (steps on the downbeat sample)."""
    result = _run_page(chrome, "dj_core_test.html", 60)
    assert result.startswith("PASS"), result


def test_dj_tricks_in_a_browser(chrome):
    """Performance tricks (dj_tricks.js) on an OfflineAudioContext: every
    scratch pattern's record position, speed (pitch follows it like vinyl)
    and fader; loop rolls whose repeats sit on the beat grid and whose drop
    lands on its exact sample with no clicks; vocal chops on the grid; the
    acapella layer on the grid with its pitch kept; the sample finder; and
    the plan entry point. About 10 seconds."""
    result = _run_page(chrome, "dj_tricks_test.html", 120)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_key_lock_stretch_in_a_browser(chrome):
    """The key-lock deck (dj_stretch.js): clicks at 128 -> 130 / 124 bpm land on
    the sample its timeline names (no drift over 60 s, through tempo changes, a
    seek and a late event), kicks of a techno loop stay exact copies, a sine
    keeps its pitch, tempo changes do not click, rate 1 is the file unchanged,
    stop is sample-exact, and three decks fit the real-time budget easily."""
    result = _run_page(chrome, "dj_stretch_test.html", 400)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_deck_view_follows_a_mix_in_a_browser(chrome):
    """The decks and mixer view (dj_deckview.js) drawing while the real engine
    mixes two kick tracks: waveforms load and scroll at the view speed, the
    beat lines of both decks coincide during the beat-matched mix, the EQ and
    faders it draws move like the bass swap, the countdown names it, and a
    frame draws in well under 4 ms. About 25 s."""
    result = _run_page(chrome, "dj_deckview_test.html", 120)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_engine_mixes_in_a_browser(chrome):
    """The real engine mixing two click tracks in real time: beats of both
    decks line up in the recorded audio, both run at the transition tempo,
    a broken stream is dropped, Skip mixes early, and a mix whose grid
    breaks halfway is rescued without a gap. About four minutes (more on a
    busy machine)."""
    result = _run_page(chrome, "dj_engine_test.html", 480)
    print(result.replace(" | ", "\n"))      # the page's log, shown with pytest -rP
    assert result.startswith("PASS"), result


def test_dj_set_opens_at_the_record_start_in_a_browser(chrome):
    """The listener 12-23 ("starting your dj set half way a song"): the real engine opens a set on the planner's
    play_from 0 (not snapped before the file start), and starts a record after one that ran out from the
    record's start (not from its planned entry in the body); the full plan that replaces the quick head keeps the opener playing on (no seek) and never
    queues a record that already played. About fifteen seconds."""
    result = _run_page(chrome, "dj_open_test.html", 120)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_track_loader_in_a_browser(chrome):
    """v8 STREAM: every whole-track fetch and decode goes through one queue (one decode at a time, most
    urgent first, a more urgent download never waits, cancelled jobs stop and are never decoded, a layer's
    decode waits while a mix runs), and a head plan waits for the full plan before it loads a next track.
    About 25 s."""
    result = _run_page(chrome, "dj_loader_test.html", 120)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_mp3_stream_in_a_browser(chrome):
    """v8 STREAM2: a stretch deck decodes an MP3 with WebCodecs piece by piece straight into its worklet,
    sample for sample what decodeAudioData gives (stereo, mono, 44.1 kHz), and falls back to decodeAudioData
    for a file that does not qualify or a deck that needs the whole file. About 10 seconds."""
    result = _run_page(chrome, "dj_stream_test.html", 120)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_dj_loops_in_a_browser(chrome):
    """Loop techniques in the real engine: the outgoing track goes silent a bar
    before the mix, so every kick deck A plays in the mix comes from the loop
    it recorded. The loop is armed, its kicks sit on the incoming deck's, its
    period is loop_bars bars at the transition tempo, loop_bass filters it to
    its bass, a skip drops an armed loop, and a loop that cannot be armed falls
    back to the plain technique, and a skip that beat-jumps towards an 8-bar
    loop lands before the loop's bars. About three and a half minutes."""
    result = _run_page(chrome, "dj_loops_test.html", 360)
    print(result.replace(" | ", "\n"))      # the page's log, shown with pytest -rP
    assert result.startswith("PASS"), result


def test_dj_fx_in_a_browser(chrome):
    """FX techniques in the real engine (spinback, brake, echo throw, scratch
    in, reverb wash): the incoming downbeat lands on the outgoing track's beat,
    the dry outgoing cuts on the drop, no NaN or clipping, the brake and
    spinback follow their turntable programs, the echoes repeat on the beat
    grid and thin out, the scratch follows its strokes, the reverb tail rings
    and decays, and stop or skip during an effect cleans every node up.
    About two minutes."""
    result = _run_page(chrome, "dj_fx_test.html", 300)
    print(result.replace(" | ", "\n"))      # the page's log, shown with pytest -rP
    assert result.startswith("PASS"), result


def test_dj_segue_and_file_end_in_a_browser(chrome):
    """Full songs in the real engine: a segue gap (after the outgoing goes
    silent, or after its file ends) starts the incoming at its play_from at
    full level gap seconds later; a segue crossfade crosses equal-power in
    seconds from mix_out with both decks at rate 1 and no level bump; a blend
    or a brake whose outgoing file ends mid-mix finishes with no error, no
    rescue and no seek of the incoming deck, the brake's drop on the beat.
    About a minute and a half."""
    result = _run_page(chrome, "dj_segue_test.html", 240)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_fx_techniques_are_known_to_the_engine():
    core, engine = _asset("dj_core.js"), _asset("dj_engine.js")
    for name in ("spinback", "brake", "echo_throw", "scratch_in", "reverb_wash"):
        assert f"'{name}'" in core and f"case '{name}':" in core
    assert "case 'segue':" in core and "segueWindow(" in core and "segueTick(" in engine
    assert "registerProcessor('dj-fx', DJFx);" in engine
    # every way out of a window drops its effect; stop drops them all
    assert engine.count("this.dropFx(") >= 6 and "this.dropAllFx();" in engine


def test_loop_techniques_have_a_base_and_a_recorder():
    core, engine = _asset("dj_core.js"), _asset("dj_engine.js")
    assert "const LOOP_BASE = { loop_blend: 'blend', loop_bass: 'bass_swap' };" in core
    assert "case 'loop_bass':" in core and "case 'loop_blend':" in core
    assert "loop_blend: 'blend over a loop'" in core and "loop_bass: 'bass loop'" in core
    # every way out of a window takes its loop off, so the deck gets its own sound back
    for call in ("this.dropLoop(tw, t);", "if (old && !this.inTransition) { this.dropLoop(old);"):
        assert call in engine
    assert engine.count("this.dropLoop(this.tw)") >= 4
    assert "registerProcessor('dj-recorder', DJRecorder);" in engine and "createScriptProcessor(2048, 2, 2)" in engine


def test_dj_visuals_in_a_browser(chrome):
    """The visuals window open and drawing during a real mix on Upgraded:
    the beats still line up as tightly as without it (key lock off limits),
    the visuals read the sound and the beat grid, every scene shader compiles,
    and the director behaves: Upgraded skips use many transitions and hard
    scenes, the DJ's mix is one scene change that follows it, Flow only
    crossfades to soft scenes, Classic draws no WebGL, Auto rolls the level;
    drawing stops when the window is closed. Without WebGL only Classic runs
    (the page checks that fallback instead). About 40 seconds."""
    # Software WebGL (SwiftShader) so Flow and Upgraded can run without a GPU.
    result = _run_page(chrome, "dj_visual_test.html", 180,
                       ("--enable-unsafe-swiftshader", "--use-gl=angle", "--use-angle=swiftshader"))
    print(result.replace(" | ", "\n"))      # the page's log, shown with pytest -rP
    assert result.startswith("PASS"), result


def test_geoflow_scene_pack_is_served(client):
    """The geometric flow pack: served like the other assets, loaded before dj_scenes.js, 16 scenes."""
    resp = client.get("/dj/assets/dj_scenes_geoflow.js")
    assert resp.status_code == 200 and resp.mimetype == "text/javascript"
    src = resp.get_data(as_text=True)
    assert "root.DJScenePacks" in src and src.count("{ name: '") == 16
    html = client.get("/").get_data(as_text=True)
    assert html.index("/dj/assets/dj_scenes_geoflow.js") < html.index("/dj/assets/dj_scenes.js")
