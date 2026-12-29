"""The DJ rulebook: styles, key relations, which moves a DJ allows when, and how
the planner uses it (the learner only reorders what the rulebook allows)."""
import random

import json
import pytest

from dj import learning, planner, rulebook
from dj.rulebook import Situation

# Every folder playlist of the real library (2026-12-20) and the style it gets.
REAL_STYLES = {
    "-input genre- techno -": "techno", "-van Core tot stevige Tek": "hard_techno", "0 Euro dance trance 0": "trance",
    "0 commerciële pop Indië electronica 0": "pop", "0 pop electronica 0": "pop", "0 shreddings 0": "metal_punk",
    "Acid": "techno", "Acid rave techno": "techno", "Blok": "other", "Breakbeatys": "other", "Checke": "other",
    "Classic country rock": "country", "Classic techno": "techno", "Commercieel": "pop", "DNB": "dnb",
    "Disco funky jazzy groove house": "house", "Disco jazzy piano house": "house", "Dubbel Dick": "other",
    "EDX house deep phonk": "house", "Future deep and other house": "house", "Gabber": "hard_techno",
    "Garage": "house", "H": "other", "Hard bounce": "hard_techno", "Hiphop RnB Rap": "hiphop",
    "House music": "house", "Jazz": "jazz", "Latino": "latin_club", "Movie songs": "songs", "Music To NAS": "other",
    "Old harcore": "hard_techno", "Oldies": "songs", "Oldies jazz ect": "jazz", "Original s": "other", "Oth": "other",
    "Phonky tunes": "hiphop", "Rally house": "house", "Rock punk metal Indie stoner": "rock", "Set rock": "rock",
    "Setjes in de mix": "other", "Shranz": "hard_techno", "Something unknown": "other", "Speed UK garage": "house",
    "Techno": "techno", "To research": "other", "To sort": "other", "UNK": "other", "Unnamed for now": "other",
    "Video To NAS": "other", "Whoop": "other", "Zware Techno House": "hard_techno",
    "lo-fi hip-hop downtempo and chillout Ish": "downtempo",
    # names the library may get, and the test fixtures
    "Hard_techno_Industrial": "hard_techno", "Hiphop_RnB_Rap": "hiphop", "Drum & Bass": "dnb",
}
# Genre names beyond the library: every kind of music gets a style.
GENRE_STYLES = {
    "Hip-Hop": "hiphop", "R&B": "hiphop", "UK Drill": "hiphop", "K-Pop": "pop", "Top 40 hits": "pop",
    "Classic Rock": "rock", "Indie": "rock", "Heavy Metal": "metal_punk", "Punk": "metal_punk",
    "Hardcore punk": "metal_punk", "Reggaeton": "latin_club", "Latin trap": "latin_club", "Salsa": "latin_live",
    "Bachata": "latin_live", "Cumbia": "latin_live", "Regional Mexican": "latin_live", "Tech house": "house",
    "Afro house": "house", "Deep house": "house", "Country": "country", "Bluegrass": "country",
    "Classical piano": "classical", "Baroque": "classical", "Opera": "classical", "Jazz standards": "jazz",
    "Bossa nova": "jazz", "Soul classics": "funk_soul", "Funk": "funk_soul", "Motown": "funk_soul",
    "Reggae": "reggae", "Dancehall": "reggae", "Afrobeats": "afro", "Amapiano": "afro", "Ambient": "ambient",
    "World music": "world", "Flamenco": "world", "Singer-songwriter": "songs", "Acoustic ballads": "songs",
    "Dubstep": "dnb", "Nu disco": "disco", "Psytrance": "trance",
}


@pytest.mark.parametrize("name,style", sorted(GENRE_STYLES.items()))
def test_genre_names_map_to_styles(name, style):
    assert rulebook.playlist_style(name) == style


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


def test_key_relations_on_the_camelot_wheel_in_a_clean_set(clean_set):
    rel = rulebook.key_relation
    assert rel("8A", "8A") == "same" and rel("8A", "8B") == "relative"
    assert rel("8A", "9A") == "adjacent" and rel("12B", "1B") == "adjacent" and rel("1A", "12A") == "adjacent"
    assert rel("8A", "10A") == "boost" and rel("8A", "3A") == "clash"       # +2; +7 (a semitone up) is a clash again
    # (v10: Mixed In Key calls the -5/+7 move "test carefully", far_key_clash always called it far)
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


def test_grid_confidence_in_a_clean_set(clean_set):
    assert _techs("house", conf=0.45) == []
    # v8 (changed on purpose): no chop in techno any more; hard techno leads with the tight bass swap
    assert _techs("techno", conf=0.45) == ["bass_swap"]                          # short 4/4 moves only
    assert _techs("hard_techno", conf=0.35)[0] == "bass_swap" and "chop" in _techs("hard_techno", conf=0.35)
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
        assert style.fallbacks and (style.moves or name in rulebook.FLOATING)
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


def test_fallbacks_and_accents_in_a_clean_set(clean_set):
    for name in rulebook.STYLES:
        style = rulebook.RULEBOOK[name]
        assert style.fallbacks and (style.moves or name in rulebook.FLOATING)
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
    # v8 (changed on purpose, was ("cut", 1)): where no mix fits, hard techno leaves on an effect exit; the cut is last
    assert rulebook.fallbacks("hard_techno", Situation())[0] == ("echo_throw", 2)
    for style in rulebook.SWITCH_STYLES:
        order = [t for t, _ in rulebook.fallbacks(style, Situation())]
        assert order[-1] == "cut" and any(t in rulebook.EXITS for t in order[:-1]), style
    assert ("echo_out", 4) not in rulebook.fallbacks("house", Situation())     # echo throws replace the long echo
    assert rulebook.accents("house", up) == [] and rulebook.accents("techno", up) == []


def test_lengths_and_tags():
    # hard techno reaches 32 bars since the pro sets (long bass swaps over a breakdown), never 64
    assert rulebook.clamp_length("hard_techno", 64) == 32 and rulebook.clamp_length("house", 8) == 8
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
    assert plain["technique"] == "blend" and plain["bars"] == 4      # short, on the one (no rapper over rapper)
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



# ── full songs: play to the end, then a segue ───────────────────────────
def test_play_rules():
    assert rulebook.play_rule("techno") == "club" and rulebook.play_rule("funk_soul") == "song"
    for style in ("classical", "jazz", "rock", "metal_punk", "country", "latin_live", "songs", "world", "ambient"):
        assert rulebook.play_rule(style) == "full" and style in rulebook.FLOATING
        beat_moves = [m for m in rulebook.RULEBOOK[style].moves if m.grid]
        assert all("same_style" in m.when for m in beat_moves)       # only country-pop into country-pop
    assert rulebook.play_rule("nonsense") == "club"
    assert rulebook.segue_params("classical") == (0.0, 2.5)             # never a crossfade between pieces


def test_play_rules_in_a_clean_set(clean_set):
    assert rulebook.play_rule("techno") == "club" and rulebook.play_rule("reggae") == "song" and rulebook.play_rule("funk_soul") == "full"
    for style in ("classical", "jazz", "rock", "metal_punk", "country", "latin_live", "songs", "world", "ambient"):
        assert rulebook.play_rule(style) == "full" and style in rulebook.FLOATING
        beat_moves = [m for m in rulebook.RULEBOOK[style].moves if m.grid]
        assert all("same_style" in m.when for m in beat_moves)       # only country-pop into country-pop
    assert rulebook.play_rule("nonsense") == "club"
    assert rulebook.segue_params("classical") == (0.0, 2.5)             # never a crossfade between pieces


def _song(energy, bar=2.0, duration=None, **extra):
    return {"bar_energy": energy, "bar_seconds": bar, "mix_in": 0.0,
            "duration": duration if duration is not None else len(energy) * bar, **extra}


def test_natural_endings():
    fade = _song([1.0] * 60 + [0.8, 0.6, 0.45, 0.3, 0.18, 0.08, 0.02, 0.0])
    assert rulebook.natural_ending(fade) == (124.0, 132.0, "fade")       # falls from bar 62, silent after 66
    hard = _song([1.0] * 60 + [0.9, 0.0, 0.0], duration=130.0)
    assert rulebook.natural_ending(hard) == (122.0, 122.0, "hard")
    assert rulebook.natural_ending({"duration": 200.0}) == (200.0, 200.0, "hard")
    assert rulebook.segue_point(fade, "rock") == (129.0, 3.0, 0.0)       # the last 3 s of the fade overlap
    assert rulebook.segue_point(fade, "classical") == (132.0, 0.0, 2.5)  # a pause, never a fade-over
    assert rulebook.segue_point(hard, "jazz") == (122.0, 0.0, 1.5)


def test_same_work_keeps_movements_together():
    assert rulebook.same_work("Beethoven - Symphony No. 5: I. Allegro con brio",
                              "Beethoven - Symphony No. 5: II. Andante con moto")
    assert not rulebook.same_work("Beethoven - Symphony No. 5: I. Allegro", "Beethoven - Symphony No. 6: I. Allegro")
    assert rulebook.same_work("Bach - Cello Suite No. 1 - 2. Allemande", "Bach - Cello Suite No. 1 - 3. Courante")
    assert not rulebook.same_work("Song A", "Song B")


def _rock(track_id, bpm=120.0, ending="hard", playlist="Rock punk metal Indie stoner", **extra):
    n = 100
    tail = [0.9, 0.0, 0.0] if ending == "hard" else [0.8, 0.6, 0.45, 0.3, 0.18, 0.08, 0.02, 0.0]
    energy = [0.3] * 4 + [1.0] * (n - 4 - len(tail)) + tail
    return _t(track_id, bpm=bpm, playlist=playlist, duration=n * 240 / bpm, mix_in=0.4, mix_out=150.0,
              intro_end=8.0, bar_energy=energy, phrases=[0.4 + 8 * k * 240 / bpm for k in range(12)], **extra)


def test_a_full_song_plays_from_its_start_to_its_end():
    t = _rock(1)
    play_from, mix_out = planner.mix_points(t, {"energy": 0.9, "hard": True})
    assert play_from == 0.0 and mix_out == pytest.approx(rulebook.natural_ending(t)[1])
    assert planner.playable_seconds(t) == pytest.approx(mix_out)


def test_a_measured_ending_beats_the_grid_end(tmp_path, monkeypatch):
    # endings.json (tools/dj_endings): the song's real fade and end from its audio; the grid's end is often early
    t = _rock(1)
    grid = rulebook.natural_ending(t)
    t["duration"] = max(float(t.get("duration") or 0.0), grid[1] + 20.0)
    t["ending"] = {"fade_start": grid[1] + 2.0, "down6": grid[1] + 4.0, "sound_end": grid[1] + 9.0, "kind": "fade"}
    assert rulebook.natural_ending(t) == (grid[1] + 4.0, grid[1] + 9.0, "fade")       # the crossfade may start 6 dB down
    assert rulebook.segue_point(t, "rock") == (grid[1] + 4.0, 5.0, 0.0)                # over the rest of the fall (<= 8 s)
    t["ending"] = {"fade_start": grid[1] + 9.0, "sound_end": grid[1] + 9.0, "kind": "hard"}
    assert rulebook.natural_ending(t) == (grid[1] + 9.0, grid[1] + 9.0, "hard")
    assert planner.mix_points(t, {"energy": 0.5})[1] == pytest.approx(grid[1] + 9.0)
    side = tmp_path / "endings.json"
    side.write_text(json.dumps({"1": {"fade_start": 100.0, "sound_end": 104.0, "kind": "fade"}, "7": {"sound_end": 50.0}}))
    fresh = [_rock(1), _rock(2)]
    assert planner.attach_endings(fresh, str(tmp_path / "dj.db")) == 1          # next to the store
    assert fresh[0]["ending"]["sound_end"] == 104.0 and "ending" not in fresh[1]
    monkeypatch.setenv("DJ_ENDINGS_FILE", str(tmp_path / "missing.json"))
    assert planner.attach_endings([_rock(1)], str(tmp_path / "dj.db")) == 0     # no file: nothing attached


def test_rock_into_rock_is_a_segue_never_a_beatmatch():
    out, inc = _rock(1), _rock(2, bpm=120.5, camelot="9A")
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    assert t["technique"] == "segue" and t["fx"] == {"gap_seconds": 0.5, "overlap_seconds": 0.0} and t["bars"] == 0
    assert t["play_from"] == 0.0 and t["tempo"] == 120.5
    faded = planner.choose_transition(_rock(1, ending="fade"), inc, explore_allowed=False, rng=Rng(0.99))
    assert faded["technique"] == "segue" and faded["fx"]["overlap_seconds"] == 3.0 and faded["fx"]["gap_seconds"] == 0
    for loved in ("bass_swap", "blend", "cut"):      # the learner cannot turn it into a beatmatch
        t = planner.choose_transition(out, inc, Loves(loved, 50.0), explore_allowed=False, rng=Rng(0.99))
        assert t["technique"] in planner.NO_GRID


def test_rock_into_rock_is_a_segue_never_a_beatmatch_in_a_clean_set(clean_set):
    out, inc = _rock(1), _rock(2, bpm=120.5, camelot="9A")
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    assert t["technique"] == "segue" and t["fx"]["overlap_seconds"] == 0.0 and t["bars"] == 0
    assert t["fx"]["gap_seconds"] == (rulebook.TAIL_GAP_S if t["fx"].get("tail") else 0.5)   # a tail bridges its gap
    assert t["play_from"] == 0.0 and t["tempo"] == 120.5
    faded = planner.choose_transition(_rock(1, ending="fade"), inc, explore_allowed=False, rng=Rng(0.99))
    assert faded["technique"] == "segue" and faded["fx"]["overlap_seconds"] == 3.0 and faded["fx"]["gap_seconds"] == 0
    for loved in ("bass_swap", "blend", "cut"):      # the learner cannot turn it into a beatmatch
        t = planner.choose_transition(out, inc, Loves(loved, 50.0), explore_allowed=False, rng=Rng(0.99))
        assert t["technique"] in planner.NO_GRID


def test_a_rock_ending_leaves_through_a_tail_now_and_then(clean_set):
    # The listener 2026-12-25: "distort the last piece of sound of one track and blend it, effect wise, into the other"
    fxs = [planner.choose_transition(_rock(a), _rock(a + 1, bpm=120.5, camelot="9A"), explore_allowed=False, rng=Rng(0.99))["fx"]
           for a in range(1, 13)]
    kinds = {f.get("tail") for f in fxs}
    assert "echo" in kinds and "reverb" in kinds and None in kinds            # spread over the flavours, a plain gap too
    for f in fxs:
        if f.get("tail"):
            assert f["gap_seconds"] == rulebook.TAIL_GAP_S and f["tail_seconds"] >= 1.0 and f["overlap_seconds"] == 0.0
        else:
            assert f["gap_seconds"] == 0.5
    faded = planner.choose_transition(_rock(1, ending="fade"), _rock(2), explore_allowed=False, rng=Rng(0.99))
    assert faded["fx"]["overlap_seconds"] > 0 and not faded["fx"].get("tail")        # a fade-out crossfades
    piece = planner.choose_transition(_rock(1), _rock(2, playlist="Classical"), explore_allowed=False, rng=Rng(0.99))
    assert not piece["fx"].get("tail")                                                 # a piece keeps its breath


def test_mixed_sets_never_beatmatch_into_a_floating_tempo():
    club, jazz = _t(1, bpm=120.0), _rock(2, bpm=120.0, playlist="Jazz")
    t = planner.choose_transition(club, jazz, explore_allowed=False, rng=Rng(0.99))
    assert t["technique"] == "echo_throw" and t["play_from"] == 0.0            # a club track leaves on an echo
    back = planner.choose_transition(jazz, _t(3, bpm=92.0, playlist="Hiphop RnB Rap"), explore_allowed=False,
                                     rng=Rng(0.99))
    assert back["technique"] == "segue" and back["fx"]["gap_seconds"] == 1.5  # jazz finishes, then the beat
    classical = planner.choose_transition(jazz, _rock(4, playlist="Classical"), explore_allowed=False, rng=Rng(0.99))
    assert classical["fx"]["gap_seconds"] == 2.5                               # the gentler side decides


def test_country_pop_on_steady_drums_may_blend_8_bars():
    a = _rock(1, playlist="Country", conf=0.95, ending="fade")
    b = _rock(2, playlist="Country", conf=0.95, bpm=120.5)
    t = planner.choose_transition(a, b, explore_allowed=False, rng=Rng(0.99))
    assert t["technique"] in ("blend", "segue")
    shaky = planner.choose_transition(_rock(1, playlist="Country", conf=0.6), b, explore_allowed=False, rng=Rng(0.99))
    assert shaky["technique"] == "segue"


def test_a_gap_moves_the_set_clock():
    seq = [_rock(1), _rock(2, playlist="Classical"), _rock(3)]
    tracks = planner.build_plan({"phases": [{"name": "x", "minutes": 60, "genres": [], "energy": 0.4}]}, seq,
                                rng=random.Random(1))
    first = tracks[0]
    assert first["transition"]["technique"] == "segue" and first["transition"]["fx"]["gap_seconds"] == 2.5
    assert tracks[1]["set_time"] == pytest.approx(first["mix_out"] - first["play_from"] + 2.5, abs=0.2)
    assert tracks[1]["play_from"] == 0.0


def test_new_club_styles_have_their_feel():
    reg = rulebook.moves("latin_club", Situation())
    assert reg[0] == ("bass_swap", 16) and all(bars <= 16 for _, bars in reg)
    afro = rulebook.moves("afro", Situation())
    assert afro[0] == ("bass_swap", 32) and ("blend", 32) not in afro           # one log drum at a time
    assert ("blend", 32) in rulebook.moves("afro", Situation(tags=frozenset({"calm"})))
    assert rulebook.moves("reggae", Situation(gap=9, direct=9)) == [("cut", 1)]
    assert ("spinback", 1, 0.2) in rulebook.accents("reggae", Situation())
    assert all(bars <= 8 for _, bars in rulebook.moves("funk_soul", Situation()))



# ── entry rules from the audit ──────────────────────────────────────────
def _intro_track(track_id, intro_bars=32, bpm=124.0, quiet=0.2, **extra):
    bar = 240 / bpm
    n = 200
    energy = [quiet] * intro_bars + [1.0] * (n - intro_bars)
    base = dict(mix_in=0.5, intro_end=0.5 + intro_bars * bar, duration=0.5 + n * bar, last_beat=0.5 + n * bar,
                bar_energy=energy, phrases=[0.5 + 8 * k * bar for k in range(25)],
                downbeats=[0.5 + k * bar for k in range(n)])
    return _t(track_id, bpm=bpm, **{**base, **extra})


def test_a_beat_matched_entry_leaves_the_engine_a_run_up():
    out = _intro_track(1, intro_bars=16, duration=800.0, mix_out=300.0, last_beat=790.0)
    inc = _intro_track(2, bpm=124.5, camelot="9A", intro_bars=40, quiet=0.7)        # intro already grooving
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    assert t["technique"] in planner.BEAT_MATCHED
    assert t["play_from"] >= planner.RUNUP_SECONDS
    bar = 240 / 124.5
    assert planner.runup_entry(inc, 0.5) == pytest.approx(0.5 + 3 * bar)          # the first downbeat from 5 s
    near = {**inc, "phrases": [0.5, 0.5 + 6 * bar]}
    assert planner.runup_entry(near, 0.5) == pytest.approx(0.5 + 6 * bar)         # a phrase 3 bars later: the phrase
    assert planner.runup_entry(inc, 7.0) == 7.0


def test_the_mix_does_not_end_before_the_incoming_grooves():
    out = _intro_track(1, intro_bars=16, duration=800.0, mix_out=300.0, last_beat=790.0)
    inc = _intro_track(2, bpm=124.5, camelot="9A", intro_bars=40)                  # 40 quiet bars, then the groove
    t = planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))
    groove = planner.groove_time(inc)
    assert t["technique"] in planner.BEAT_MATCHED
    assert t["play_from"] + t["bars"] * inc["bar_seconds"] >= groove - 0.01
    assert t["play_from"] <= groove


def test_a_bass_swap_out_of_a_bassless_outro_comes_early_or_becomes_a_blend():
    bar = 240 / 124
    energy = [0.3] * 16 + [1.0] * 104 + [0.3] * 80                        # from bar 120 no kick, no bass
    out = _t(1, duration=800.0, mix_out=0.5 + 120 * bar, last_beat=790.0, bar_energy=energy,
             phrases=[0.5 + 8 * k * bar for k in range(25)])
    inc = _intro_track(2, bpm=124.5, camelot="9A", intro_bars=40, quiet=0.7)
    # the floor is never without bass: the swap comes early, or the critic moved the
    # whole swap before the outro (it then ends where the outro starts)
    for t in (planner.choose_transition(out, inc, Loves("bass_swap", 0.9), explore_allowed=False, rng=Rng(0.99)),
              planner.choose_transition(out, inc, explore_allowed=False, rng=Rng(0.99))):
        grooving = planner._window_level(out, t["start"], t["bars"]) >= planner.BASSLESS
        assert t["technique"] != "bass_swap" or t.get("fx") == {"swap_at": 0.25} or grooving


def test_bar_energy_lookup_follows_uneven_downbeats():
    # an old analysis: from 20 s on the model marked a downbeat every half bar,
    # so bar_energy[k] is NOT at mix_in + k bars. Time 60 s is in a loud part;
    # a lookup by bar count would land on the breakdown values further on.
    bar = 2.0
    downs = [i * bar for i in range(10)] + [20 + i * bar / 2 for i in range(60)]
    energy = [1.0] * len(downs)
    k60 = downs.index(60.0)
    for k in range(30, 40):                 # breakdown at 40-45 s (indexes 30-39)
        energy[k] = 0.2
    track = {"bar_seconds": bar, "mix_in": 0.0, "downbeats": downs, "bar_energy": energy}
    assert rulebook.bar_index(track, 60.0) == k60
    assert rulebook.bar_time(track, k60) == 60.0
    assert planner._window_level(track, 60.0, 8) == 1.0          # loud: not a bassless outro
    assert planner._window_level(track, 40.0, 8) < planner.BASSLESS
    # without downbeats, or with a count that does not match, the bar grid is used
    plain = {"bar_seconds": bar, "mix_in": 0.0, "bar_energy": energy}
    assert rulebook.bar_index(plain, 60.0) == 30


def test_recorded_sets_are_not_tracks():
    """The listener's set folder (2026-12-20) and the usual set names; real tracks with "mix" stay."""
    assert rulebook.is_dj_mix(duration=rulebook.MAX_POOL_TRACK_SECONDS + 1)
    assert rulebook.is_dj_mix("NA - Thunderdome_2017_25_years_mix_by_DJ_Promo", "Setjes in de mix", 3300)
    assert rulebook.is_dj_mix("NA - Birthday_Mixtape", None, 600)
    assert rulebook.is_dj_mix("NA - House_Rally_Playlist", None, 600)
    assert rulebook.is_dj_mix("Brutalismus 3000 - GOODBYE SALO REWORKED LIVESET", None, 773)
    assert rulebook.is_dj_mix("x", None, 300, relpath="Setjes_in_de_mix/x.mp3")
    for title in ("Chained to a Dead Camel (Original Mix)", "Samba De Bochum Extended Mix", "Set It Off",
                  "Live Forever", "Mixed Emotions", "Club Mix"):
        assert not rulebook.is_dj_mix(title, "Techno", 480), title
    assert not rulebook.is_dj_mix("Song", "Set rock", 240)


def test_hard_techno_follows_the_pro_sets():
    """Hardcore and industrial pros (app/docs/dj-pro-reference.md): cuts on the phrase now
    and then, long bass swaps over breakdowns."""
    same = Situation(gap=1.0, direct=1.0)
    techs = _techs("hard_techno", gap=1.0, direct=1.0)
    assert techs[:2] == ["chop", "bass_swap"] and ("bass_swap", 32) in rulebook.moves("hard_techno", same)
    # HOOK(B2): the long swap is allowed at the peak too (Thunderdome 17+ bars in a third of the mixes, M setstats 4)
    assert ("bass_swap", 32) in rulebook.moves("hard_techno", Situation(tags=frozenset({"peak"})))
    assert ("bass_swap", 32) not in rulebook.moves("hard_techno", Situation(gap=4.5, direct=4.5))  # 32 bars: within 3%
    assert ("cut", 1, rulebook.HARD_CUT_SHARE) in rulebook.accents("hard_techno", same)
    assert rulebook.accents("hard_techno", Situation(tags=frozenset({"calm"}))) == []
    assert rulebook.BEAT_MATCH_TARGET_MS <= 5 and rulebook.PRO_KICK_SPREAD_MS < rulebook.BEAT_MATCH_TARGET_MS
    assert rulebook.pro_reference("hardcore")["cut"] > 0.4 and rulebook.pro_reference("house") is None


def test_hard_techno_follows_the_pro_sets_in_a_clean_set(clean_set):
    """A clean set (v8, on purpose): long bass swaps over breakdowns, no planned cut accent (the measured
    cut share stays as data), the chop comes last, after the swaps and loops."""
    same = Situation(gap=1.0, direct=1.0)
    techs = _techs("hard_techno", gap=1.0, direct=1.0)
    assert techs[0] == "bass_swap" and techs[-1] == "chop" and ("bass_swap", 32) in rulebook.moves("hard_techno", same)
    assert ("bass_swap", 32) in rulebook.moves("hard_techno", Situation(tags=frozenset({"peak"})))
    assert ("bass_swap", 32) not in rulebook.moves("hard_techno", Situation(gap=4.5, direct=4.5))  # 32 bars: within 3%
    assert rulebook.CLEAN_HARD_CUT_SHARE == 0 and all(t != "cut" for t, _, _ in rulebook.accents("hard_techno", same))
    assert "cut" not in [t for t, _ in rulebook.moves("hard_techno", same)]
    assert rulebook.accents("hard_techno", Situation(tags=frozenset({"calm"}))) == []
    assert rulebook.pro_reference("hardcore")["cut"] > 0.4


def test_techno_cuts_on_the_phrase_at_the_peak_only():
    peak = Situation(tags=frozenset({"peak"}))
    assert ("cut", 1, rulebook.TECHNO_PEAK_CUT_SHARE) in rulebook.accents("techno", peak)
    assert rulebook.accents("techno", Situation()) == []
    assert rulebook.pro_reference("techno")["tempo_gap_over_3pct"] == 0.0


def test_techno_plans_no_cut_at_the_peak_in_a_clean_set(clean_set):
    # a clean set (v8, on purpose; the default style keeps its 0.25 cut accent at the peak): the peak keeps its
    # blends, no chops in techno
    peak = Situation(tags=frozenset({"peak"}))
    assert rulebook.CLEAN_TECHNO_PEAK_CUT_SHARE == 0 and rulebook.accents("techno", peak) == []
    assert rulebook.accents("techno", Situation()) == []
    assert "chop" not in [t for t, _ in rulebook.moves("techno", Situation(gap=1.0, direct=1.0))]
    assert rulebook.pro_reference("techno")["tempo_gap_over_3pct"] == 0.0
