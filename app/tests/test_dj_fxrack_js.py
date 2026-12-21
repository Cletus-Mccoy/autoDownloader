"""The FX rack (dj_fx.js, dj-perform-contract.md sections 2.3 and 6, builder B1)
in a headless browser: every effect type measured against its beat grid on an
OfflineAudioContext (echo repeats, gate edges, pump dips, filter sweeps, LFO
cycles, crush bits, noise level, reverb tails, tape stop rate, pitch cents,
roll and masher), the rack's limits and cleanup, no clipping, bypass
bit-identical, CPU per unit, then the real engine with and without the rack
(kick timing unchanged, a planned transition echo and track gate)."""

from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def test_fx_rack_page(chrome):
    result = _run_page(chrome, "dj_fxrack_test.html", 300)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result[:4000]
