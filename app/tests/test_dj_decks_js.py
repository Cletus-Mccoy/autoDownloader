"""Layer decks C and D (dj_decks.js, B3 of the perform push; dj-perform-contract.md 2.1, 2.5, 2.6, 6):
the real engine in a browser, measured from each deck's own sound."""

from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def test_dj_decks_in_a_browser(chrome):
    """A plan without layers: two decks, no extra node, kicks as before. A 3- and 4-deck set: a 68-bar track
    layer on C (sliced from a 300 s file), a carpet loop of the host on D (read from its worklet), a vocal hook
    on D over the mix (rehosted at handover). Every layer kick against its host's (median, p90, worst), no drift
    over 64 bars, start and stop on the beat, loop jumps on the beat without clicks, slices released, the plugin's
    tick cost, and the CPU of an extra stretch deck. Then three real layers from the layers planner (B4), re-timed. About 5 minutes."""
    result = _run_page(chrome, "dj_decks_test.html", 600)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result[:4000]
