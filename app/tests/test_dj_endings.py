"""dj.tools.endings_fill: the measured ending of a full song from its RMS tail (the planner reads it before the beat grid)."""
import json

import numpy as np

from dj import planner, rulebook
from dj.tools import endings_fill as ef


def _tail(levels):
    """times and RMS dB from a list of (seconds, dB) plateaus, HOP_S apart, starting at 100 s."""
    rms = np.concatenate([np.full(int(round(sec / ef.HOP_S)), db, dtype=float) for sec, db in levels])
    return 100.0 + np.arange(len(rms)) * ef.HOP_S, rms


def test_a_gradual_fall_is_a_fade_out_with_its_6_db_point():
    # 40 s at -10 dB, then a 12 s fall in 3 dB steps to silence
    t, r = _tail([(40, -10.0), (3, -14.0), (3, -18.0), (3, -24.0), (3, -32.0), (10, -60.0)])
    e = ef.ending(t, r, duration=t[-1] + ef.HOP_S)
    assert e["kind"] == "fade"
    assert e["fade_start"] == 140.0            # the last 0.25 s within 3 dB of -10
    assert e["down6"] == 143.0                 # the last 0.25 s within 6 dB (the -14 step)
    assert e["sound_end"] == 152.0             # the last 0.25 s above -40 dBFS (the -32 step ends there)
    assert e["level_db"] == -10.0


def test_a_last_hit_with_a_ring_out_is_a_hard_ending():
    t, r = _tail([(40, -8.0), (1, -14.0), (1, -22.0), (1, -30.0), (10, -70.0)])
    e = ef.ending(t, r, duration=t[-1] + ef.HOP_S)
    assert e["kind"] == "hard" and e["fade_start"] == e["down6"] == e["sound_end"] == 143.0


def test_the_sound_starts_after_the_leading_silence():
    _, r = _tail([(1.5, -70.0), (0.5, -45.0), (20, -12.0)])
    assert ef.start_of_sound(r) == 2.0
    _, r = _tail([(20, -12.0)])
    assert ef.start_of_sound(r) == 0.0


def test_the_planner_reads_the_tool_file(tmp_path):
    t, r = _tail([(40, -10.0), (3, -14.0), (3, -18.0), (3, -24.0), (3, -32.0), (10, -60.0)])
    e = dict(ef.ending(t, r, duration=t[-1] + ef.HOP_S), sound_start=1.75)
    (tmp_path / "endings.json").write_text(json.dumps({"_version": ef.VERSION, "5": e}))
    track = {"track_id": 5, "duration": e["duration"], "bar_seconds": 2.0, "mix_in": 0.0, "bar_energy": [1.0] * 70}
    assert planner.attach_endings([track], str(tmp_path / "dj.db")) == 1
    assert rulebook.natural_ending(track) == (143.0, 152.0, "fade")
    assert rulebook.segue_point(track, "rock") == (143.0, 8.0, 0.0)    # from the 6 dB point, over 8 s of the fall at most
    assert planner.song_points(track, "full") == (1.75, 143.0)        # from its first sound to the crossfade start
