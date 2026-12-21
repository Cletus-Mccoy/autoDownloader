"""Turntablism in a browser (dj_scratch_test.html): the scratch vocabulary's
record positions, strokes on the grid, fader edges, no clicks, the research's
human numbers, the scratch level against the music, the beat juggle and the
backspin entry. The page's per-pattern counts must match scratch.PATTERN_STATS
(the planner's mirror of dj_tricks.js)."""
import json
import re

from scripts.dj import scratch
from tests.test_dj_view import _run_page, chrome  # noqa: F401  (chrome: the module fixture)


def test_scratch_page_measures(chrome):
    result = _run_page(chrome, "dj_scratch_test.html", 400)
    print(result.replace(" | ", "\n"))
    assert result.startswith("PASS"), result[:4000]
    m = re.search(r"STATS (\{.*\})", result)
    assert m, "no STATS in the page log"
    stats = json.loads(m.group(1))
    assert set(stats) == set(scratch.PATTERN_STATS), sorted(set(stats) ^ set(scratch.PATTERN_STATS))
    for name, js in stats.items():
        py = scratch.PATTERN_STATS[name]
        for k in ("clicks", "turns", "heard"):
            assert abs(js[k] - py[k]) <= 0.26, (name, k, js[k], py[k])
