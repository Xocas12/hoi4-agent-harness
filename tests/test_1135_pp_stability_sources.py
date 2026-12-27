"""#1135: the political power and stability tooltips' lists of sources (rows C2 and C4), rebuilt
from what the save holds and what each does in the playset's files, shown only when they add up to
the live total. The save and playset are small and synthetic, in the layout a 1.20 save writes (the
leader and advisor blocks as in test_misc_projects)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import country_screens as C
from hoi4_harness import hooks, pp_sources
from hoi4_harness.identifiers import IdentifierIndex, Playset

SAVE = """HOI4txt
date="1937.3.1.12"
countries={
\tSWE={
\t\tcharacters={
\t\t\tappointed_advisors={
\t\t\t\t{
\t\t\t\t\tslot="political_advisor"
\t\t\t\t\tcharacter={ id=501 type=73 }
\t\t\t\t}
\t\t\t}
\t\t}
\t\tpolitics={
\t\t\tideas={
\t\t\t\tpartial_mob swe_unity swe_variable no_effect_spirit
\t\t\t}
\t\t\tparties={
\t\t\t\tneutrality={
\t\t\t\t\tpopularity=60
\t\t\t\t\tcountry_leader={
{
\t\t\t\t\t\t\tideology="despotism"
\t\t\t\t\t\t\tcharacter={ id=500 type=73 }
\t\t\t\t\t\t}
 \t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t\truling_party=neutrality
\t\t\tpolitical_power=40
\t\t}
\t}
}
character_manager={
\tcharacter={
\t\tid={ id=500 type=73 }
\t\ttoken="SWE_per_albin_hansson"
\t\tname="SWE_per_albin_hansson"
\t\tcountry_leaders={
\t\t\tcountry_leader={
\t\t\t\tideology=despotism
\t\t\t\ttraits={ popular_figure }
\t\t\t}
\t\t}
\t}
\tcharacter={
\t\tid={ id=501 type=73 }
\t\ttoken="SWE_rickard_sandler"
\t\tname="SWE_rickard_sandler"
\t\tadvisors={
\t\t\tadvisor={
\t\t\t\tslot="political_advisor"
\t\t\t\tpolitical_power=150
\t\t\t\ttraits={
"silent_workhorse"
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""

GAME = {
    "common/ideas/_laws.txt": """ideas = {
\tmobilization_laws = {
\t\tlaw = yes
\t\tpartial_mob = {
\t\t\tmodifier = { stability_factor = -0.10 conscription = 0.03 }
\t\t}
\t}
}
""",
    "common/ideas/swe.txt": """ideas = {
\tcountry = {
\t\tswe_unity = {
\t\t\tmodifier = {
\t\t\t\tpolitical_power_gain = 0.25
\t\t\t}
\t\t\tresearch_bonus = { infantry_weapons = 0.1 }
\t\t}
\t\tswe_variable = {
\t\t\tmodifier = { political_power_factor = swe_pp_var }
\t\t}
\t\tno_effect_spirit = {
\t\t\tallowed = { always = no }
\t\t}
\t}
}
""",
    "common/dynamic_modifiers/swe_dyn.txt": """swe_dyn = {
\ticon = GFX_idea_generic
\tstability_weekly = swe_dyn_var
\tpolitical_power_gain = 0
}
""",
    "common/country_leader/00_traits.txt": """leader_traits = {
\tpopular_figure = {
\t\tstability_factor = 0.15
\t\tai_will_do = { factor = 1 }
\t}
\tsilent_workhorse = {
\t\tmodifier = { political_power_gain = 0.15 }
\t\ttargeted_modifier = { tag = GER political_power_gain = 9 }
\t}
}
""",
    "localisation/english/swe_l_english.yml": """l_english:
 partial_mob:0 "Partial Mobilization"
 swe_unity:0 "Swedish Unity"
 popular_figure:0 "Popular Figurehead"
 silent_workhorse:0 "Silent Workhorse"
 SWE_rickard_sandler:0 "Rickard Sandler"
 SWE_per_albin_hansson:0 "Per Albin Hansson"
""",
}

#: The mod's copy of the law: half the game's stability malus. Read from the playset, this wins.
MOD = {
    "descriptor.mod": 'name="test mod"\nsupported_version="1.20.*"\n',
    "common/ideas/_laws.txt": GAME["common/ideas/_laws.txt"].replace("-0.10", "-0.05"),
}

STAMP = "[20:17:30][1937.3.2.12][effect.cpp:1]: "


def politics(**values: str) -> str:
    return (STAMP + "LLMB|v5|cmod|tag=SWE|cat=politics|"
            + "|".join(f"{k}={v}" for k, v in values.items()))


def end() -> str:
    return STAMP + "LLMB|v5|scrend|tag=SWE|n=1|date=12:00, 2 March, 1937"


@pytest.fixture(autouse=True)
def _fresh():
    C.reset()
    yield
    C.reset()


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, body in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")


@pytest.fixture
def ctx(tmp_path):
    _write(tmp_path / "game", GAME)
    _write(tmp_path / "mod", MOD)
    index = IdentifierIndex(playset=Playset.from_paths(tmp_path / "game", [tmp_path / "mod"]))
    save = tmp_path / "SWE_1937_03_01.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    return hooks.ViewContext(index, "SWE", "SWE", save, None)


def ask(ctx, ident: str | None = None) -> dict:
    hooks.load()
    out = hooks.VIEWS["modifiers"].fn(ctx, ident)
    json.dumps(out)
    return out


def live(**values: str) -> None:
    hooks.notes(politics(**values), "SWE")
    hooks.notes(end(), "SWE")


def test_1135_sources_that_add_up_are_listed_with_the_mods_values(ctx):
    live(political_power_gain="0.400", stability_factor="0.100")
    out = ask(ctx)
    gain = out["sources"]["political_power_gain"]
    assert gain["total"] == 0.4
    assert gain["sources"] == [
        {"from": "spirit: Swedish Unity", "adds": 0.25},
        {"from": "political advisor: Rickard Sandler (Silent Workhorse)", "adds": 0.15}]
    # the mod's law (-0.05), not the game's (-0.10): -0.05 + 0.15 = 0.10
    stability = out["sources"]["stability_factor"]
    assert stability["sources"] == [
        {"from": "law: Partial Mobilization", "adds": -0.05},
        {"from": "leader: Per Albin Hansson (Popular Figurehead)", "adds": 0.15}]
    assert "incomplete" not in gain and "incomplete" not in stability
    assert out["sources_save_date"] == "1937-03-01"
    assert str(pp_sources.TOLERANCE) in out["sources_note"]


def test_1135_a_total_the_sources_do_not_explain_stands_alone_marked_incomplete(ctx):
    live(political_power_gain="0.500", stability_factor="0.101")
    out = ask(ctx)
    gain = out["sources"]["political_power_gain"]
    assert gain == {"total": 0.5, "incomplete": True,
                    "why": "the sources the save names add +0.400; +0.100 comes from something "
                           "the save does not name (a focus or decision modifier, occupation, war, "
                           "or a change since the save)"}
    # 0.001 off is inside the tolerance: still the list
    assert "sources" in out["sources"]["stability_factor"]
    live(political_power_gain="0.400", stability_factor="0.103")
    assert ask(ctx)["sources"]["stability_factor"]["incomplete"] is True


def test_1135_a_value_the_files_do_not_fix_is_never_summed(ctx):
    live(political_power_factor="0.100")
    entry = ask(ctx)["sources"]["political_power_factor"]
    assert entry["incomplete"] is True and "sources" not in entry
    assert "set by a variable the files do not fix: spirit: swe_variable" in entry["why"]


def test_1135_dynamic_modifiers_add_their_current_values(ctx):
    ctx.world = SimpleNamespace(countries={"SWE": SimpleNamespace(dynamic={"swe_dyn": [0.004, 0.0]})})
    live(stability_weekly="0.004", political_power_gain="0.400")
    out = ask(ctx)
    assert out["sources"]["stability_weekly"]["sources"] == [{"from": "spirit: swe_dyn", "adds": 0.004}]
    assert {"from": "spirit: swe_dyn", "adds": 0.0} in out["sources"]["political_power_gain"]["sources"]


def test_1135_targeted_modifiers_and_other_tokens_are_not_counted():
    trait = ("stability_factor = 0.05 targeted_modifier: tag = GER political_power_gain = 9 "
             "modifier: political_power_gain = 0.15 equipment_bonus: political_power_gain = 4")
    assert pp_sources._values(trait, None) == {"political_power_gain": 0.15, "stability_factor": 0.05}
    idea = "modifier: political_power_gain_x = 3 stability_factor = 0.1 | research_bonus: x = 1"
    assert pp_sources._values(idea, "modifier:") == {"stability_factor": 0.1}


def test_1135_no_live_line_or_no_save_leaves_the_view_as_it_was(ctx):
    assert "sources" not in ask(ctx)
    live(political_power_gain="0.400")
    assert pp_sources.held_sources(SimpleNamespace(text=""), ctx.index, "SWE") == []
