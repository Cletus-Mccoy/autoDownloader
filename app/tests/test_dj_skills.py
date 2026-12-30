"""Resident DJ, transition skills per genre (dj/skills.py) and the vibe to genre mapping
(dj/vibes.py): the skills name things the code has, evidence decides what may lead, two
genres share only what both know, and a vibe name maps to a genre by table or by its words."""
import json

from dj import fx, rulebook, skills, vibes
from dj.rulebook import Situation

TECHNIQUES = {m.technique for style in rulebook.RULEBOOK.values() for m in style.moves + style.fallbacks}


def test_every_genre_falls_back_on_a_rulebook_style():
    for genre, (style, profile) in skills.GENRES.items():
        assert style in rulebook.RULEBOOK and skills.style_of(genre) == style
        assert skills.fx_profile(genre) == profile
    assert skills.style_of("dnb") == "dnb" and skills.style_of("no such genre") == "other"
    assert set(skills.SKILLS) <= set(skills.GENRES)


def test_skills_name_techniques_and_effects_the_code_has():
    names = set()
    for genre in skills.SKILLS:
        for skill, evidence in skills.skills(genre):
            assert skill.technique in TECHNIQUES, skill.name
            assert all(recipe in fx.RECIPES for recipe in skill.effect), skill.name
            assert skill.bars[0] <= skill.bars[1] <= skill.bars[2] and skill.bars_mark in "DCME"
            assert skill.swap in ("on_phrase", "late", "none") and skill.loop in ("", "in", "out")
            assert skill.engine in ("yes", "partly", "no") and (skill.engine == "yes" or skill.note)
            assert evidence.mark in "DCME" and evidence.sources <= evidence.transitions
            names.add((genre, skill.name))
    assert len(names) == sum(len(v) for v in skills.SKILLS.values())      # no name twice in a genre


def test_nothing_leads_on_a_handful_of_transitions():
    for genre in skills.SKILLS:
        thin = all(e.transitions < skills.MIN_LEAD for _, e in skills.skills(genre))
        assert skills.profile(genre)["lead"] == [] or not thin
        sit = Situation(gap=1.0, direct=1.0)
        if thin:
            assert skills.moves(genre, genre, sit) == rulebook.moves(skills.style_of(genre), sit)


def test_an_evidenced_skill_goes_first(monkeypatch):
    skill = skills.Skill("swap", "bass_swap", (8, 16, 24), "M", "on_phrase", "swap", "blend")
    monkeypatch.setitem(skills.SKILLS, "house", ((skill, skills.Evidence(12, 4, "M")),))
    sit = Situation(gap=1.0, direct=1.0)
    assert skills.profile("house")["lead"] == [("bass_swap", 16)]
    order = skills.moves("house", "house", sit)
    assert order[0] == ("bass_swap", 16) and sorted(order) == sorted(rulebook.moves("house", sit))


def test_two_genres_share_only_what_both_know(monkeypatch):
    swap = skills.Skill("swap", "bass_swap", (8, 16, 24), "M", "on_phrase", "swap", "blend")
    long_swap = skills.Skill("long", "bass_swap", (16, 32, 48), "M", "late", "swap", "blend")
    chop = skills.Skill("juggle", "chop", (4, 8, 16), "D", "none", "cut", "cuts")
    monkeypatch.setitem(skills.SKILLS, "house", ((swap, skills.Evidence(9, 3, "M")),))
    monkeypatch.setitem(skills.SKILLS, "ukg", ((long_swap, skills.Evidence(9, 3, "M")), (chop, skills.Evidence(9, 3, "D"))))
    assert [s.name for s, _ in skills.shared("ukg", "ukg")] == ["long", "juggle"]
    assert [s.name for s, _ in skills.shared("ukg", "house")] == ["swap"]         # the shorter of the two swaps
    assert skills.shared("ukg", "dnb") == []
    p = skills.profile("ukg", "house")
    assert p["style"] == "house" and p["lead"] == [("bass_swap", 16)]
    assert skills.profile("ukg", "hard_techno")["style"] == rulebook.pair_style("house", "hard_techno")


def test_a_vibe_name_maps_to_a_genre_by_its_words():
    assert vibes.guess("60 UK Garage") == "ukg" and vibes.guess("Speed garage bangers") == "ukg"
    assert vibes.guess("Tech House") == "tech_house" and vibes.guess("12. Deep House") == "house"
    assert vibes.guess("Hard Bounce") == "bounce" and vibes.guess("Schranz") == "hard_techno"
    assert vibes.guess("Hard Trance") == "hard_trance" and vibes.guess("Uplifting trance") == "trance"
    assert vibes.guess("Drum and Bass") == "dnb" and vibes.guess("Sunday jazz") == "jazz"   # the rulebook's own words
    assert vibes.guess("Sunday morning") is None and vibes.guess("") is None
    # whole genre names, the longest first; a name that lists several genres is a mixed vibe and stays unplaced
    assert vibes.guess("Industrial techno") == "hard_techno" and vibes.guess("Trance classics") == "trance"
    assert vibes.guess("Rnb chanson swing") is None and vibes.guess("Rap hiphop pop") is None
    assert vibes.guess("Jazz and swing") == "jazz" and vibes.guess("Swingers night") is None
    assert vibes.genre_of("Sunday morning") == (None, "unplaced")


def test_the_owner_table_wins_over_the_guess(tmp_path):
    (tmp_path / "dj").mkdir()
    (tmp_path / "dj" / "vibes.json").write_text(json.dumps({"Sunday Morning": "house", "UK Garage": "", "Odd": "bounce"}))
    table = vibes.load_table(str(tmp_path))
    assert vibes.genre_of("sunday morning", table) == ("house", "table")
    assert vibes.genre_of("UK Garage", table) == (None, "unplaced")          # left unplaced on purpose
    assert vibes.genre_of("Tech House", table) == ("tech_house", "guess")
    assert vibes.load_table(str(tmp_path / "nowhere")) == {}
    (tmp_path / "dj" / "vibes.json").write_text(json.dumps({
        "Sunday Morning": {"genre": "house", "mixed": True}, "UK Garage": "", "Odd": {"genre": "bounce", "assumed": True}}))
    table, marks = vibes.load_table(str(tmp_path)), vibes.load_marks(str(tmp_path))
    assert table["sunday morning"] == "house" and table["odd"] == "bounce" and table["uk garage"] is None
    assert marks == {"sunday morning": ("mixed",), "odd": ("assumed",)}
    marked = vibes.placement(["Sunday Morning", "Odd", "Mystery"], table, marks)
    assert marked["mixed"] == ["Sunday Morning"] and marked["assumed"] == ["Odd"] and marked["unplaced"] == ["Mystery"]
    got = vibes.placement(["Sunday Morning", "Tech House", "Mystery"], table)
    assert got["placed"] == {"Sunday Morning": ("house", "table"), "Tech House": ("tech_house", "guess")}
    assert got["unplaced"] == ["Mystery"]


def test_a_kept_group_decides_before_the_playlist():
    assert vibes.track_genre("Unsorted", groups=["dark speed garage"]) == "ukg"
    assert vibes.track_genre("Tech House", groups=["late night"]) == "tech_house"
    assert vibes.track_genre("Unsorted") is None


def test_an_unplaced_vibe_behaves_as_the_rulebook_does():
    plain = vibes.transition_profile({"playlist": "Hip hop"}, {"playlist": "Hip hop"})
    assert plain["style"] == "hiphop" and plain["skills"] == [] and plain["lead"] == []
    mixed = vibes.transition_profile({"playlist": "Whatever"}, {"playlist": "UK Garage", "groups": []})
    assert mixed["style"] == rulebook.pair_style("other", "house") and mixed["skills"] == []
    same = vibes.transition_profile({"playlist": "UK Garage"}, {"playlist": "x", "groups": ["ukg rollers"]})
    assert same["style"] == "house" and [s.name for s, _ in same["skills"]] == [s.name for s, _ in skills.skills("ukg")]


def test_attach_gives_every_record_its_genre_and_takes_it_away(monkeypatch):
    pool = [{"track_id": 1, "playlist": "UK Garage"}, {"track_id": 2, "playlist": "Unsorted"},
            {"track_id": 3, "playlist": "Unsorted"}]
    vibes.attach(pool, {"unsorted": "house"}, {3: "tech house rollers"})
    assert [t.get("_genre") for t in pool] == ["ukg", "house", "tech_house"]      # the kept group before the playlist
    vibes.attach(pool, {}, {})
    assert [t.get("_genre") for t in pool] == ["ukg", None, None]
    vibes.attach(pool, False)
    assert all("_genre" not in t for t in pool)
    monkeypatch.delenv("DJ_SKILLS", raising=False)
    assert not vibes.enabled()
    monkeypatch.setenv("DJ_SKILLS", "1")
    assert vibes.enabled()


def test_hard_trance_is_its_own_genre_with_its_own_skills():
    assert "hard_trance" in skills.genres() and skills.style_of("hard_trance") == "trance"
    assert [s.technique for s, _ in skills.skills("hard_trance")] == ["bass_swap"]
    assert skills.skills("bounce") == [] and skills.skills("trance") == []           # nothing is borrowed either way
    assert skills.shared("hard_trance", "bounce") == [] and skills.shared("hard_trance", "trance") == []
    assert skills.profile("hard_trance")["style"] == "trance"


def test_a_mixed_vibe_places_each_track_by_itself(tmp_path):
    path = tmp_path / "vibes.json"
    path.write_text(json.dumps({
        "Mixed Bag": {"genre": "house", "mixed": True, "tracks": {"4": "techno"},
                      "artists": {"Ann": "tech_house", "Bo": "techno"}},
        "Plain": "house"}))
    table, fine = vibes.load_file(str(path)), vibes.load_fine(str(path))
    assert fine == {"mixed bag": {"mixed": True, "fallback": None, "tracks": {"4": "techno"}, "artists": {"ann": "tech_house", "bo": "techno"}}}
    pool = [{"track_id": 1, "playlist": "Mixed Bag", "artist": "Nobody"},            # mixed: not the playlist's genre
            {"track_id": 2, "playlist": "Mixed Bag", "artist": "Ann feat. Cy"},      # by its artist
            {"track_id": 3, "playlist": "Mixed Bag", "artist": "Ann & Bo"},          # two genres: unplaced
            {"track_id": 4, "playlist": "Mixed Bag", "artist": "Ann"},               # its own entry goes first
            {"track_id": 5, "playlist": "Mixed Bag", "artist": "Ann"},               # a kept group before the artist
            {"track_id": 6, "playlist": "Plain", "artist": "Ann"}]                   # artists count inside their vibe only
    vibes.attach(pool, table, {5: "deep house cuts"}, fine)
    assert [t.get("_genre") for t in pool] == [None, "tech_house", None, "techno", "house", "house"]
    assert vibes.artist_names("A & B feat. C, D x E") == ["a", "b", "c", "d", "e"]
    fine["mixed bag"]["fallback"] = "house"                                          # what the vibe mostly holds
    vibes.attach(pool, table, {5: "deep house cuts"}, fine)                          # only for the tracks nothing else places
    assert [t.get("_genre") for t in pool] == ["house", "tech_house", "house", "techno", "house", "house"]
    path.write_text(json.dumps({"Mixed Bag": {"mixed": True, "fallback": "techno"}}))
    assert vibes.load_fine(str(path))["mixed bag"]["fallback"] == "techno"
    vibes.attach(pool, table, {}, None)                                              # without the finer entries: as before
    assert [t.get("_genre") for t in pool] == ["house"] * 6


def test_the_planner_hooks_do_nothing_when_off(monkeypatch):
    monkeypatch.delenv("DJ_SKILLS", raising=False)
    pool = [{"track_id": 1, "playlist": "House"}]
    assert vibes.attach_pool(pool, "/nowhere/dj.db", "/nowhere/library.db") is pool and "_genre" not in pool[0]
    base = [("blend", 16)]
    assert skills.lead(base, {}, {"_genre": "house"}, "house") is base
