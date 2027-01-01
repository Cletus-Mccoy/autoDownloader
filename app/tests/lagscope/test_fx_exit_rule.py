"""v8 exits: lagscope's mix-made bass floor (BASS_FLOOR_DB) and the FX exits' step up onto the drop."""
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
import lagscope  # noqa: E402


def test_fx_exits_mirror_the_engine():
    js = open(os.path.join(os.path.dirname(__file__), "..", "..", "templates", "dj", "dj_core.js")).read()
    line = next(x for x in js.splitlines() if x.startswith("const FX_TECHNIQUES"))
    assert all(f"'{t}'" in line for t in lagscope.FX_EXITS)


def test_the_bass_floor_is_the_engines_kill():
    js = open(os.path.join(os.path.dirname(__file__), "..", "..", "templates", "dj", "dj_core.js")).read()
    assert "const KILL_DB = -26;" in js and lagscope.BASS_FLOOR_DB == 26.0

