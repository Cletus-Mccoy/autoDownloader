"""The key shift in the browser (dj-perform-contract.md section 6, B6): dj_pitch_test.html renders through
the real dj_stretch.js worklet. Pitch 0 is bit for bit 5ca0153's stretcher; a shift of +-1/+-2 semitones
is within 5 cents, keeps kicks within 1 ms of the timeline with the kick's shape, moves on a downbeat
without a click, costs at most 1.5x the unshifted deck; an acapella takes opts.semitones on its grid."""

from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def test_key_shift_in_a_browser(chrome):
    result = _run_page(chrome, "dj_pitch_test.html", 600)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result


def test_key_plugin_in_a_browser(chrome):
    result = _run_page(chrome, "dj_keys_test.html", 300)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result
