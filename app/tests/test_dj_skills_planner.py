"""Skills per genre in the planner (DJ_SKILLS): off is the plan of today, on lets a genre's
proven skill lead where the rulebook allows its technique, and the compare tool shows it."""
import json

import pytest

from dj import planner, skills, vibes
from dj.skills import Evidence, Skill
from dj.tools import skills_compare
from tests.test_dj_planner import _make_library

TEXT = "house night, 1 hour"
PROVEN = {"house": ((Skill("long_swap", "bass_swap", (24, 30, 32), "C", "late", "", "", when=("peak", "build")),
                     Evidence(9, 9, "D")),),
          "techno": ((Skill("short_swap", "bass_swap", (8, 14, 16), "C", "late", "", ""), Evidence(7, 5, "D")),
                     (Skill("few", "blend", (16, 32, 48), "C", "none", "", ""), Evidence(2, 2, "D")))}


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    for name in ("DJ_SKILLS", "DJ_SOUND_WEIGHT", "DJ_SOUND_SHAPE", "DJ_SOUND_DIR", "DJ_LLM_BASE_URL", "DJ_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    # the path polish stops on a clock: on a busy host two plans of one seed would differ by that alone
    monkeypatch.setattr(planner, "REFINE_SECONDS", 60.0)


def test_lead_first_puts_only_proven_allowed_skills_in_front(monkeypatch):
    monkeypatch.setattr(skills, "SKILLS", PROVEN)
    base = [("blend", 16), ("bass_swap", 16), ("cut", 1)]
    assert skills.lead_first(base, "house", "house", "house") == [("bass_swap", 32), ("blend", 16), ("bass_swap", 16), ("cut", 1)]
    assert skills.lead_first(base, "techno", "techno", "techno")[0] == ("bass_swap", 16)      # the unproven blend does not lead
    assert skills.lead_first([("cut", 1), ("echo_out", 4)], "house", "house", "house") == [("cut", 1), ("echo_out", 4)]
    assert skills.lead_first(base, "house", "house", "house", {"calm"}) == base             # not a move for a calm phase
    assert skills.lead_first(base, "house", "house", "house", {"peak"})[0] == ("bass_swap", 32)
    # two genres: only what both know, at the shorter usual length
    assert skills.lead_first(base, "house", "techno", "techno")[0] == ("bass_swap", 16)
    assert skills.lead_first(base, "house", "ukg", "house") == base and skills.lead_first(base, "house", "jazz", "house") == base


def test_off_is_the_plan_of_today(tmp_path, monkeypatch):
    lib, store = _make_library(tmp_path)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)
    # a vibes file and proven skills are there, the setting is not: nothing reads them
    (tmp_path / "dj" / "vibes.json").write_text(json.dumps({"House": "house", "Techno": "techno"}))
    monkeypatch.setattr(skills, "SKILLS", PROVEN)
    assert json.dumps(planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"], sort_keys=True) == \
        json.dumps(plain["tracks"], sort_keys=True)
    monkeypatch.setenv("DJ_SKILLS", "0")
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]


def test_on_without_a_proven_skill_is_the_plan_of_today_too(tmp_path, monkeypatch):
    lib, store = _make_library(tmp_path)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)
    monkeypatch.setenv("DJ_SKILLS", "1")
    few = {g: tuple((s, Evidence(1, 1, "D")) for s, _ in found) for g, found in PROVEN.items()}
    monkeypatch.setattr(skills, "SKILLS", few)
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain["tracks"]


def test_on_a_proven_skill_leads_the_transitions_of_its_genre(tmp_path, monkeypatch):
    lib, store = _make_library(tmp_path)
    monkeypatch.setattr(skills, "SKILLS", PROVEN)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"]
    monkeypatch.setenv("DJ_SKILLS", "1")
    led = planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"]
    moves = lambda ts: [(t["transition"]["technique"], t["transition"]["bars"]) for t in ts if t["transition"]]
    assert moves(led) != moves(plain)
    swaps = lambda ts: sum(1 for tech, _ in moves(ts) if tech == "bass_swap")      # the room decides the length
    assert swaps(led) > swaps(plain)
    # a playlist the owner left unplaced on purpose keeps the rulebook's choice
    (tmp_path / "dj" / "vibes.json").write_text(json.dumps({"House": "", "Disco_funky_jazzy_groove_house": ""}))
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain


def test_a_broken_vibes_lookup_never_costs_a_set(tmp_path, monkeypatch, capsys):
    lib, store = _make_library(tmp_path)
    plain = planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"]
    monkeypatch.setenv("DJ_SKILLS", "1")
    monkeypatch.setattr(skills, "SKILLS", PROVEN)
    monkeypatch.setattr(vibes, "load_file", lambda path: 1 / 0)
    assert planner.plan(TEXT, lib, store, llm=False, seed=3)["tracks"] == plain
    assert "skills not used" in capsys.readouterr().err


def test_the_compare_tool_lists_what_changes(tmp_path, monkeypatch):
    lib, store = _make_library(tmp_path)
    monkeypatch.setattr(skills, "SKILLS", PROVEN)
    result = skills_compare.compare(TEXT, lib, store, seed=3)
    assert result["technique"] + result["length"] > 0 and result["leading"]["house"][0][:2] == ("long_swap", "bass_swap")
    assert result["placed"] > 0 and len(result["rows"]) > 5
    text = skills_compare.render(TEXT, result, 3)
    assert "bass_swap" in text and "change technique" in text and "house > house" in text
    monkeypatch.setattr(skills, "SKILLS", {})
    quiet = skills_compare.compare(TEXT, lib, store, seed=3)
    assert quiet["technique"] == quiet["length"] == 0 and quiet["same_order"]
    assert "both plans are the rulebook's" in skills_compare.render(TEXT, quiet, 3)
