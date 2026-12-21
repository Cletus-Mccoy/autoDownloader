"""The mix-made hole rule (deckkicks.mix_holes): a hole is excused only when the outgoing
track, played on by itself, would be that quiet too."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import deckkicks  # noqa: E402

NAN = float("nan")


def test_following_the_outgoing_breakdown_is_no_hole():
    # the master 10 dB down where the outgoing track breaks down by itself (fader already down)
    level = [0, -10, -10, 0]
    out_cont = [0, -11, -10, 0]
    intro = [-12, -12, -12, -12]
    assert not deckkicks.mix_holes(level, out_cont, intro, [False] * 4).any()


def test_loud_outgoing_left_for_a_quiet_intro_is_a_hole():
    # the outgoing would have played on loud; the DJ cut to a near-silent intro
    level = [0, -10, -10, 0]
    out_cont = [0, 0, -1, 0]
    intro = [-12, -11, -10, 0]
    assert deckkicks.mix_holes(level, out_cont, intro, [False] * 4).tolist() == [False, True, True, False]


def test_while_both_play_the_louder_solo_decides():
    level = [-10, -10]
    # outgoing quiet by itself but the incoming loud: the dip is the mix's
    assert deckkicks.mix_holes(level, [-10, -10], [0, 0], [True, True]).all()
    # both quiet by themselves: excused
    assert not deckkicks.mix_holes(level, [-10, -10], [-9, -11], [True, True]).any()


def test_outgoing_past_its_end_excuses_and_unknown_does_not():
    level = [-10, -10]
    assert not deckkicks.mix_holes(level, [-120.0, -120.0], [0, 0], [False, False]).any()
    assert deckkicks.mix_holes(level, [NAN, NAN], [NAN, NAN], [False, False]).all()


def test_injected_dip_in_a_steady_mix_is_a_hole():
    assert deckkicks.mix_holes([0, -9, 0], [0, 0, 0], [0, 0, 0], [True, True, True]).tolist() == [False, True, False]
