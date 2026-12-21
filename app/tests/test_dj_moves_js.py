"""The performance moves in a real browser (tests/js/dj_moves_test.html): planned
beat jumps and a cue juggle on stretch decks land sample-exact on the beat (1 ms,
measured from the deck's own output, each beat from the bar jumped to), a jump
too close to the mix is refused, a double drop puts both drops' first kicks
within 2 ms, the chop's quick-cut curves, and the loop-halving ladders exact to
the sample."""

from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def test_dj_moves_in_a_browser(chrome):
    result = _run_page(chrome, "dj_moves_test.html", 180)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result[:3000]
