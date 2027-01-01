"""A replay (lagscope --replay, tier 1 render.py) starts track A early enough for a loop mix: the engine
records the loop's bars (ending one bar before the mix) at one tempo before it can arm the loop. With the
old 10 s lead it never could, and tier 1 measured loop mixes without their loop (goloco:8, 2026-12-23)."""
import os
import sys

import pytest

pytest.importorskip("scipy")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "lagscope"))
import lagscope  # noqa: E402


def entry(tech, loop_bars=None, bpm=144.0, play_from=25.099, mix_out=213.849):
    tr = {"technique": tech, "bars": 16, "tempo": bpm}
    if loop_bars:
        tr["loop_bars"] = loop_bars
    return {"bpm": bpm, "play_from": play_from, "mix_out": mix_out, "transition": tr}


def test_a_loop_mix_starts_before_its_loop_bars_and_the_glide():
    bar = 240.0 / 144
    start = lagscope.replay_start(entry("loop_bass", 8), 10.0)
    region_start = 213.849 - 9 * bar             # dj_core.js: loop_bars bars ending one bar before the mix
    glide_start = region_start - 4 * bar         # the tempo glide's 4 bars end before them
    assert start <= glide_start - 0.5 * bar
    assert lagscope.replay_start(entry("loop_blend", 4), 10.0) <= 213.849 - 9 * bar


def test_other_mixes_keep_the_lead_and_never_start_before_play_from():
    assert lagscope.replay_start(entry("blend"), 10.0) == pytest.approx(203.849)
    assert lagscope.replay_start(entry("loop_bass", 8, play_from=200.0), 10.0) == 200.0
