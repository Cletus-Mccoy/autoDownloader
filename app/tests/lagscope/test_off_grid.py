"""deckkicks.on_grid: a hit the track's own file puts off its usual place on the grid is not one of its kicks."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import deckkicks  # noqa: E402


def test_hits_the_file_itself_puts_off_the_grid_are_left_out():
    """v8 techswap: go loco 1914 has a section with almost no kick (113-140 s); the 5 hits there sit 6.6 ms early in
    the file itself, its kicks elsewhere -0.1 ms. Those 5 are not its kick; every real kick still counts."""
    beats = np.arange(448) * 0.4286
    lag = np.full(len(beats), -0.1)
    sec = (beats >= 113) & (beats < 140)
    lag[sec] = np.nan
    lag[np.nonzero(sec)[0][::12]] = -6.6
    ok = deckkicks.on_grid((beats, lag), beats)
    assert ok[~sec].all()
    assert not ok[np.nonzero(sec)[0][::12]].any()
    assert not ok[sec].any()                     # no hit of its own there at all: nothing to time
    # a position between beats (not near one) and unknown own hits never drop anything
    assert deckkicks.on_grid((beats, lag), [beats[300] + 0.2]).all()
    assert deckkicks.on_grid(None, beats).all()
