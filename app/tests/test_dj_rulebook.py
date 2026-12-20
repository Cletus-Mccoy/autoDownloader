"""The DJ rulebook: styles, key relations, which moves a DJ allows when, and how
the planner uses it (the learner only reorders what the rulebook allows)."""
import random

import pytest

from dj import learning, planner, rulebook
from dj.rulebook import Situation

# The folder playlists of the real library (2026-12-20) and the style each one gets.
REAL_STYLES = {
    "Disco funky jazzy groove house": "disco", "0 Euro dance trance 0": "trance",
    "Zware Techno House": "hard_techno", "Rock punk metal Indie stoner": "pop",
    "EDX house deep phonk": "house", "Hiphop RnB Rap": "hiphop", "Rally house": "house",
    "Techno": "techno", "DNB": "dnb", "Commercieel": "pop", "Disco jazzy piano house": "disco",
    "House music": "house", "Old harcore": "hard_techno", "lo-fi hip-hop downtempo and chillout Ish": "downtempo",
    "Oldies jazz ect": "disco", "Future deep and other house": "house", "Latino": "pop", "Garage": "house",
    "Acid rave techno": "techno", "-van Core tot stevige Tek": "hard_techno", "Gabber": "hard_techno",
    "Shranz": "hard_techno", "Hard bounce": "hard_techno", "Speed UK garage": "house", "0 pop electronica 0": "pop",
    "Hard_techno_Industrial": "hard_techno", "Hiphop_RnB_Rap": "hiphop", "Drum & Bass": "dnb",
    "H": "other", "Unnamed for now": "other", "Phonky tunes": "other",
}


@pytest.mark.parametrize("name,style", sorted(REAL_STYLES.items()))
def test_playlist_names_map_to_styles(name, style):
    assert rulebook.playlist_style(name) == style


def test_fast_techno_is_hard_and_hard_meets_others_as_techno():
    assert rulebook.track_style("Techno", 138) == "techno"
    assert rulebook.track_style("Techno", 152) == "hard_techno"
    assert rulebook.track_style("House music", 152) == "house"           # tempo alone makes no hard house
    assert rulebook.pair_style("house", "house") == "house"
    assert rulebook.pair_style("house", "house", hard=True) == "hard_techno"
    assert rulebook.pair_style("hard_techno", "house") == "techno"
    assert rulebook.pair_style("hiphop", "house") == "hiphop"
    assert rulebook.pair_style("house", "techno") == "techno"
    assert rulebook.pair_style("nonsense", "house") == "house"


def test_key_relations_on_the_camelot_wheel():
    rel = rulebook.key_relation
    assert rel("8A", "8A") == "same" and rel("8A", "8B") == "relative"
    assert rel("8A", "9A") == "adjacent" and rel("12B", "1B") == "adjacent" and rel("1A", "12A") == "adjacent"
    assert rel("8A", "10A") == "boost" and rel("8A", "3A") == "boost"       # +2 and +7 (a semitone up)
    assert rel("8A", "9B") == "diagonal"
    assert rel("8A", "2B") == "clash" and rel("8A", "6A") == "clash"       # -2 is no energy boost
    assert rel(None, "8A") == "unknown" and rel("13A", "8A") == "unknown" and rel("x", "8A") == "unknown"
    assert [rulebook.key_class("8A", k) for k in ("9A", "10A", None, "2B")] == ["ok", "near", "near", "clash"]


def test_hard_words_are_whole_words():
    assert rulebook.says_hard("industrial warehouse") and rulebook.says_hard("Hard-techno night")
    assert not rulebook.says_hard("brave new world rave") and not rulebook.says_hard("techno warehouse 2h")
    assert not rulebook.says_hard("hardware store opening")


def test_a_phase_is_hard_by_its_own_playlists_not_an_also():
    # "deep house dinner" got Zware Techno House as an "also" playlist and was mixed as hard techno
    assert not rulebook.phase_is_hard("easy", ["House music", "Rally house"], 0.25)
    assert rulebook.phase_is_hard("peak", ["Hard_techno_Industrial"], 0.9)
    assert not rulebook.phase_is_hard("main", ["Techno", "Zware Techno House"], 0.6)     # not most of them
    assert rulebook.phase_is_hard("main", ["Techno"], 0.6, said=True)
    assert not rulebook.phase_is_hard("warm up", ["Techno"], 0.3, said=True)            # a chill start stays chill
    assert rulebook.phase_is_hard("hard techno hour", [], 0.3)
    ev = {"phases": [{"name": "easy", "energy": 0.25, "genres": ["House music"], "also": ["Zware Techno House"]}]}
    assert planner.mark_hard_phases(ev, "deep house dinner 90 min")["phases"][0]["hard"] is False


def _techs(style, **kw):
    return [t for t, _ in rulebook.moves(style, Situation(**kw))]


def test_tempo_limits_beat_matching():
    assert _techs("house", gap=2.0, direct=2.0)[:2] == ["bass_swap", "blend"]
    medium = rulebook.moves("house", Situation(gap=4.5, direct=4.5))
    assert medium and all(bars <= 16 for _, bars in medium)                  # past 3%: no long blend
    assert _techs("house", gap=8.0, direct=8.0) == []                        # past 6%: nothing beat-matched
    assert _techs("house", gap=0.5, direct=100.0) == []                      # half time: no shared grid
    assert _techs("hiphop", gap=8.0, direct=8.0) == ["cut"]                  # a cut on the one is native there


def test_a_key_clash_keeps_overlaps_short_or_filtered():
    clash = rulebook.moves("house", Situation(key="clash"))
    assert clash[0] == ("filter", 16) and all(bars <= 16 for _, bars in clash)
    assert all(t not in planner.LOOPS for t, _ in clash)
    assert ("bass_swap", 16) in rulebook.moves("house", Situation(key="near"))      # an energy boost: medium mixes
    assert ("bass_swap", 32) not in rulebook.moves("house", Situation(key="near"))


def test_grid_confidence():
    assert _techs("house", conf=0.45) == []
    assert _techs("techno", conf=0.45) == ["bass_swap", "chop"]                 # short 4/4 moves only
    assert _techs("hard_techno", conf=0.35)[:2] == ["chop", "bass_swap"]
    assert _techs("techno", conf=0.2) == []
    assert ("blend", 64) not in rulebook.moves("house", Situation(conf=0.6, tags=frozenset({"long_room"})))


def test_long_room_brings_the_64_bar_blend_but_not_at_the_peak():
    assert rulebook.moves("house", Situation(tags=frozenset({"long_room"})))[0] == ("blend", 64)
    assert ("blend", 64) not in rulebook.moves("house", Situation(tags=frozenset({"long_room", "peak"})))
    assert rulebook.moves("trance", Situation(tags=frozenset({"long_room", "peak"})))[0] == ("blend", 64)
    assert ("blend", 64) not in rulebook.moves("hard_techno", Situation(tags=frozenset({"long_room"})))


def test_fallbacks_and_accents():
    for name in rulebook.STYLES:
        style = rulebook.RULEBOOK[name]
        assert style.moves and style.fallbacks
        assert all(not m.grid for m in style.fallbacks)
        assert all(not m.grid and 0 < share <= 0.5 for m, share in style.accents)
        lo, hi = style.lengths
        assert 8 <= lo <= hi <= 64
        for m in style.moves + style.fallbacks + tuple(m for m, _ in style.accents):
            assert m.technique in planner.TECHNIQUES and m.technique in learning.TECHNIQUES
    up = Situation(tags=frozenset({"energy_up"}))
    assert rulebook.fallbacks("hiphop", up)[0] == ("spinback", 1)
    assert rulebook.fallbacks("disco", up)[0] == ("scratch_in", 1)
    assert rulebook.fallbacks("disco", Situation())[0] == ("echo_throw", 2)
    down = Situation(tags=frozenset({"energy_down"}))
    assert rulebook.fallbacks("pop", down)[0] == ("brake", 1)
    calm = Situation(tags=frozenset({"calm"}))
    assert "scratch_in" not in rulebook.allowed("hiphop", calm) and "spinback" not in rulebook.allowed("disco", calm)
    assert rulebook.fallbacks("hard_techno", Situation())[0] == ("cut", 1)
    assert ("echo_out", 4) not in rulebook.fallbacks("house", Situation())     # echo throws replace the long echo
    assert rulebook.accents("house", up) == [] and rulebook.accents("techno", up) == []


def test_lengths_and_tags():
    assert rulebook.clamp_length("hard_techno", 64) == 16 and rulebook.clamp_length("house", 8) == 8
    assert rulebook.clamp_length("trance", 8) == 16
    tags = rulebook.tags_for(phase_energy=0.2, energy_step=0.3, room_bars=64, intro_bars=16, gap=1.0, direct=1.0)
    assert tags == {"calm", "energy_up", "long_room", "intro"}
    assert rulebook.tags_for(phase_energy=0.9, energy_step=-0.3, gap=0.5, direct=99.0) == {"peak", "energy_down",
                                                                                           "half_double"}
    assert rulebook.tags_for() == frozenset()


def test_new_techniques_are_registered_for_the_learner():
    for t in rulebook.ACCENTS:
        assert t in learning.TECHNIQUES and learning.TECHNIQUE_BASE[t] in ("cut", "echo_out")
    assert rulebook.fx_for("echo_throw") == {"delay_beats": 0.75, "feedback": 0.55}
    assert rulebook.fx_for("blend") is None
    a = {"bpm": 124.0, "camelot": "8A"}
    assert learning.check_transition(a, {"bpm": 90.0, "camelot": "2B"}, technique="spinback")["score"] \
        == learning.check_transition(a, {"bpm": 90.0, "camelot": "2B"}, technique="cut")["score"]


# ── the planner on top of the rulebook ──────────────────────────────────
def _t(track_id=1, bpm=124.0, camelot="8A", conf=0.9, playlist="House", **extra):
    base = {"track_id": track_id, "bpm": bpm, "camelot": camelot, "downbeat_confidence": conf,
            "bar_seconds": 240 / bpm, "duration": 400.0, "mix_in": 0.5, "mix_out": 300.0,
            "intro_end": 60.0, "energy01": 0.5, "playlist": playlist, "artist": f"a{track_id}", "title": "t"}
    return {**base, **extra}


class Rng:
    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value

    def choice(self, seq):
        return seq[0]


class Loves(planner.NeutralLearner):
    def __init__(self, technique, score=1.0):
        super().__init__()
        self.technique, self.score = technique, score

    def technique_score(self, technique, context=None):
        return self.score if technique == self.technique else 0.0


def test_the_learner_never_picks_what_the_rulebook_leaves_out():
    out, inc = _t(1), _t(2, bpm=125, camelot="9A")
    for loved in ("cut", "echo_out", "echo_throw", "spinback", "chop"):
        t = planner.choose_transition(out, inc, Loves(loved, 50.0), explore_allowed=False, rng=Rng(0.99))
        assert t["technique"] in planner.BEAT_MATCHED and t["technique"] != "chop"


def test_weak_learner_evidence_leaves_the_rulebook_first_choice():
    out, inc = _t(1), _t(2, bpm=125, camelot="9A")
    rule = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    weak = planner.choose_transition(out, inc, Loves("filter", 0.15), explore_allowed=False, rng=Rng(0.99))
    assert weak["technique"] == rule["technique"] == "bass_swap"
    strong = planner.choose_transition(out, inc, Loves("filter", 0.9), explore_allowed=False, rng=Rng(0.99))
    assert strong["technique"] == "filter"
    assert planner.learner_bonus(5.0) == planner.LEARNER_WEIGHT and planner.learner_bonus("x") == 0.0


def test_a_tempo_jump_gets_an_echo_throw_not_a_bare_cut():
    t = planner.choose_transition(_t(1), _t(2, bpm=140), explore_allowed=False)
    assert t["technique"] == "echo_throw" and t["tempo"] == 140.0 and t["fx"]["delay_beats"] == 0.75


def test_hip_hop_scratches_now_and_then_and_cuts_into_other_tempos():
    out, inc = _t(1, bpm=92.0, playlist="Hiphop RnB Rap"), _t(2, bpm=93.0, camelot="9A", playlist="Hiphop RnB Rap")
    plain = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    assert plain["technique"] == "bass_swap" and plain["bars"] == 8
    accent = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0))
    assert accent["technique"] == "scratch_in" and accent["tempo"] == 93.0 and "fx" in accent
    calm = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0), phase_energy=0.2)
    assert calm["technique"] != "scratch_in"
    far = planner.choose_transition(out, _t(2, bpm=100.0, playlist="Hiphop RnB Rap"), explore_allowed=False,
                                    rng=Rng(0.99))
    assert far["technique"] == "scratch_in"


def test_house_and_techno_get_no_accents():
    for playlist in ("House music", "Techno"):
        out, inc = _t(1, playlist=playlist), _t(2, bpm=125, camelot="9A", playlist=playlist, energy01=0.9)
        for value in (0.0, 0.99):
            t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(value))
            assert t["technique"] in planner.BEAT_MATCHED


def test_a_hard_phase_chops_even_on_a_shaky_bar_estimate():
    out, inc = _t(1, conf=0.4, playlist="Techno"), _t(2, bpm=125, conf=0.4, playlist="Techno")
    assert planner.choose_transition(out, inc, explore_allowed=False, hard=True, rng=Rng(0.99))["technique"] == "chop"
    house = planner.choose_transition(_t(1, conf=0.4), _t(2, bpm=125, conf=0.4), explore_allowed=False, rng=Rng(0.99))
    assert house["technique"] in planner.NO_GRID


def test_real_style_sets_stay_beat_matched():
    rng = random.Random(4)
    for playlist, bpm in (("House music", 124.0), ("Techno", 138.0), ("Disco funky jazzy groove house", 120.0)):
        seq = [_t(i, bpm=bpm + rng.uniform(-1.5, 1.5), camelot=rng.choice(["8A", "9A", "8B", "7A"]), playlist=playlist,
                  energy01=0.5 + rng.uniform(-0.1, 0.1)) for i in range(1, 25)]
        tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 120, "genres": [], "energy": 0.6}]},
                                    seq, rng=random.Random(1))
        techs = [t["transition"]["technique"] for t in tracks[:-1]]
        assert sum(t in planner.BEAT_MATCHED for t in techs) / len(techs) >= 0.85, (playlist, techs)


def test_a_key_clash_without_a_grid_still_gets_the_styles_fallback():
    # a clash with a shaky grid in hip hop came out as a bare cut: the fallbacks had the default keys
    clash = Situation(key="clash", conf=0.1)
    assert rulebook.fallbacks("hiphop", clash)[0] == ("scratch_in", 1)
    assert rulebook.fallbacks("house", clash)[0] == ("echo_throw", 2)
    out = _t(1, bpm=87.3, conf=0.1, camelot="5A", playlist="Hiphop RnB Rap")
    inc = _t(2, bpm=87.6, camelot="1A", playlist="Hiphop RnB Rap")
    assert planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))["technique"] == "scratch_in"


def test_hip_hop_varies_its_way_out():
    out = _t(1, bpm=92.0, playlist="Hiphop RnB Rap")
    inc = _t(2, bpm=100.0, playlist="Hiphop RnB Rap")
    assert planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))["technique"] == "scratch_in"
    assert planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.0))["technique"] != "scratch_in"
    seen = {planner.choose_transition(out, inc, explore_allowed=False, rng=random.Random(s))["technique"]
            for s in range(30)}
    assert len(seen) >= 2 and seen <= set(planner.NO_GRID)
    assert rulebook.variety("house") == 0.0
