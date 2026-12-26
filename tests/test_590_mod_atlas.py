"""#590 The mod atlas: every scripted GUI, decision and window counter of a playset as pages the
LLM reads, with coverage and static checks that follow the mod's scripted triggers.

The fixture tests/fixtures/minigame_mod is an invented total-conversion-style minigame for SWE
on the small fixture game: an investigation window (counters, buttons with a cost, a suspects list
whose rows are buttons), a tribunal window drawn in a decision category with its decisions and a
mission, a window drawn on a selected state, and three scripted triggers (clean in country scope,
state only, wrong in every scope).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness import scope_check as C
from hoi4_harness import surface_ops
from hoi4_harness import surface_probe as P
from hoi4_harness.modcontext.atlas import Atlas, balanced, static_checks
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MOD = HERE / "fixtures" / "minigame_mod"


@pytest.fixture(scope="module")
def atlas():
    return Atlas(SurfaceCatalog.from_paths(GAME, [MOD]))


def _entries(atlas):
    return {e.key: e for e in atlas.entries()}


def test_590_every_window_button_counter_decision_and_mission_once_with_owners_and_verdict(atlas):
    wins = {w.id: w for w in atlas.windows()}
    assert set(wins) == {"SWE_investigation_gui", "SWE_tribunal_gui", "SWE_state_map_gui",
                         "SWE_tribunal_category", "swe_inquiry_palette"}
    assert all(w.source == "Minigame Test Mod" for w in wins.values())   # vanilla is left out
    assert wins["SWE_investigation_gui"].owners == ("SWE",)
    assert not wins["SWE_investigation_gui"].any_country
    keys = [e.key for e in atlas.entries()]
    assert len(keys) == len(set(keys))
    e = _entries(atlas)
    assert e["gui_button:SWE_investigation_gui.swe_question_click"].verdict == "pressable"
    accuse = e["gui_button:SWE_investigation_gui.swe_accuse_click"]
    assert accuse.verdict == "pressable" and accuse.item.args == ("row",)
    mark = e["gui_button:SWE_state_map_gui.swe_mark_click"]
    # drawn for a selected state: pressed with the state as its target since #643
    assert mark.verdict == "pressable" and mark.item.args == ("target",)
    mission = e["mission:SWE_verdict_deadline"]
    assert mission.verdict == "refused" and "mission" in mission.item.fidelity_reason
    assert e["decision:SWE_gather_witnesses"].verdict == "pressable"
    assert e["decision:SWE_gather_witnesses"].owners == ("SWE",)
    # counters: variables read by the probe, a getter (unverified), a list-row number read by row
    assert e["window_var:SWE_investigation_gui.SWE_evidence"].readable
    assert e["window_var:SWE_investigation_gui.SWE_suspicion"].verdict == "read_only"
    assert e["window_var:SWE_investigation_gui.SWE_GetChiefSuspect"].item.fidelity == "steered"
    guilt = e["window_var:SWE_investigation_gui.THIS.SWE_guilt"]
    # a list-row number: read row by row from the list's array since #662
    assert guilt.readable and guilt.verdict == "read_only"
    assert e["window_var:category:SWE_tribunal_category.SWE_tribunal_votes"].readable


def test_590_the_window_page_names_each_counter_and_button_with_what_it_does_and_costs(atlas):
    page = atlas.page(atlas.window("SWE_investigation_gui"))
    assert page.startswith("## The Investigation (`SWE_investigation_gui`)")
    assert "for SWE" in page
    assert "What the screen shows:" in page
    assert "- `SWE_evidence` (variable, in `swe_evidence_text`); read by the probe" in page
    assert "`THIS.SWE_guilt`" in page and "row by row from `SWE_suspects`" in page
    q = page[page.index("**Question a witness"):]
    q = q[:q.index("\n- **") if "\n- **" in q else len(q)]
    assert "does: add_political_power -15, SWE_add_evidence" in q
    assert "costs: its effect takes political power" in q
    assert "can be pressed when:" in q and "has_political_power > 15" in q and "SWE_has_evidence" in q
    assert "the LLM can press it" in q
    assert "needs: a list row (from `SWE_suspects`)" in page
    cat = atlas.page(atlas.window("SWE_tribunal_category"))
    assert "**Gather Witnesses (`SWE_gather_witnesses`)**" in cat
    assert "costs: 30 political power" in cat and "says: Bring the witnesses" in cat
    assert "[mission]" in cat and "the LLM cannot press it: a mission" in cat
    mark = atlas.page(atlas.window("SWE_state_map_gui"))
    assert "context selected_state_context" in mark and "the LLM can press it" in mark


def test_590_coverage_adds_up_to_the_definitions(atlas):
    cov = atlas.coverage()
    items, defs = cov["items"], cov["defined"]
    assert items["gui_button"]["total"] == defs["gui_button"] == 5
    assert items["decision"]["total"] == defs["decision"] == 3
    assert items["mission"]["total"] == defs["mission"] == 1
    assert cov["windows"]["decision_category"]["total"] == defs["decision_category"] == 1
    for kind, row in items.items():
        assert row["pressable"] + row["steered"] + row["read_only"] + row["refused"] == row["total"], kind
    assert items["gui_button"] == {"total": 5, "readable": 4, "pressable": 5, "steered": 0,
                                   "read_only": 0, "refused": 0}
    assert items["targeted_decision"]["total"] == defs["targeted_decision"] == 1
    assert items["mission"]["refused"] == 1
    assert cov["windows"]["scripted_gui"]["total"] == defs["scripted_gui"] == 3
    assert cov["definitions"]["scripted_gui"] > 3          # the whole playset, vanilla included
    assert "gui_button" not in cov["reasons"]          # the selected-state button is pressable (#643)


def test_590_scope_check_follows_a_mod_trigger_into_its_body():
    scripted = C.scripted_definitions([("trigger", "COUNTRY_ONLY = { has_political_power > 1 }\n"
                                                   "STATE_ONLY = { is_capital = yes }\n"
                                                   "NOWHERE = { is_capital = yes has_political_power > 1 }\n"
                                                   "DEEP = { STATE_ONLY = yes }\n")])
    text = ("p = {\n if = { limit = { 195 = { COUNTRY_ONLY = yes } } }\n"
            " if = { limit = { capital_scope = { STATE_ONLY = yes } } }\n"
            " if = { limit = { NOWHERE = yes } }\n"
            " if = { limit = { DEEP = yes } }\n}")
    found = C.check(text, definitions=True, scripted=scripted)
    by = {f.name: f for f in found}
    assert set(by) == {"COUNTRY_ONLY", "NOWHERE", "DEEP"}
    assert (by["COUNTRY_ONLY"].line, by["COUNTRY_ONLY"].scope, by["COUNTRY_ONLY"].supported,
            by["COUNTRY_ONLY"].mod_own) == (2, "STATE", ("COUNTRY",), False)
    assert "has_political_power" in by["COUNTRY_ONLY"].via
    assert by["NOWHERE"].mod_own and "the mod's own" in str(by["NOWHERE"])
    assert by["DEEP"].via.startswith("STATE_ONLY > ") and by["DEEP"].supported == ("STATE",)
    # without the playset's definitions the calls are not followed (the old behaviour)
    assert C.check(text, definitions=True) == []


def test_590_scope_check_reads_the_playset_definitions():
    cat = SurfaceCatalog.from_paths(GAME, [MOD])
    scripted = C.playset_scripted(cat.playset)
    assert "SWE_capital_ok" in scripted["trigger"] and "SWE_add_evidence" in scripted["effect"]


def test_590_every_press_has_balanced_braces_and_no_harness_finding(atlas):
    res = static_checks(atlas, ["SWE"])
    pressable = [e for e in atlas.entries() if e.verdict == "pressable"]
    assert res.pressed == len(pressable) == 9          # 8, and the selected-state button (#643)
    assert res.unbalanced == [] and res.failed == [] and res.harness == []
    own = dict(res.mod_own)
    assert "wrong in every scope" in own["SWE:decision:SWE_broken_trial"]
    assert "copied from the mod's own" in own["SWE:decision:SWE_capital_trial"]
    probe = res.probes["SWE"]
    assert not probe["unbalanced"] and probe["harness"] == [] and len(probe["mod_own"]) >= 2
    assert res.clean


def test_590_a_state_in_a_mixed_target_list_gets_no_exists_test():
    """The fixture game's swe_aid targets ``{ 1 FIN }``: the probe wrote ``1 = { exists = yes }``
    (exists is a country trigger), which the static check found."""
    cat = SurfaceCatalog.from_paths(GAME)
    text = P.probe_script(cat, "SWE")
    assert "1 = { exists = yes }" not in text and "FIN = { exists = yes }" in text
    assert [f for f in C.check(text, definitions=True) if f.name == "exists"] == []
    item = cat.item("SWE", "swe_aid")
    press = surface_ops.press_script(cat, item, "SWE", target="1")
    assert "1 = { exists = yes }" not in press and balanced(press)


def test_590_mod_atlas_command_writes_the_pages_coverage_and_checks(tmp_path, capsys):
    from hoi4_harness import cli

    out = tmp_path / "atlas"
    code = cli.main(["mod-atlas", "--game-dir", str(GAME), "--mod", str(MOD), "--out", str(out),
                     "--probe", "SWE"])
    assert code == 0
    assert "5 screens" in capsys.readouterr().out
    md = (out / "atlas.md").read_text(encoding="utf-8")
    assert md.startswith("# Mod atlas: Minigame Test Mod")
    assert "| gui_button | 5 | 4 | 5 | 0 | 0 | 0 |" in md
    assert "## The Investigation (`SWE_investigation_gui`)" in md
    data = json.loads((out / "atlas.json").read_text(encoding="utf-8"))
    assert data["coverage"]["items"]["gui_button"]["total"] == 5
    assert data["checks"]["pressed"] == 9 and data["checks"]["harness"] == []
    assert "Press scripts generated: 9" in (out / "checks.md").read_text(encoding="utf-8")


def test_590_a_state_target_keeps_the_harness_takes_as_state_flags(atlas):
    """KaiserreduX's state-targeted fire_only_once decisions (ARG_Integrate_Uruguay and 83 more)
    got ``has_country_flag`` / ``set_country_flag`` in the state's scope from the press."""
    item = _entries(atlas)["targeted_decision:SWE_seize_the_archive"].item
    press = surface_ops.press_script(atlas.cat, item, "SWE", target="1")
    assert "1 = { NOT = { has_state_flag = llmb_sf_once_SWE_SWE_seize_the_archive } }" in press
    assert "1 = { set_state_flag = llmb_sf_once_SWE_SWE_seize_the_archive }" in press
    assert "country_flag" not in press
    assert C.check(f"p = {{ {press} }}", definitions=True) == []


def test_590_a_window_drawn_for_a_selected_state_is_not_probed_from_the_country(atlas):
    """KaiserreduX's ganus_warlord_window (selected_state_context) tests is_claimed_by and
    has_state_flag; the probe ran them in the country's scope."""
    layout = P.build_layout(atlas.cat, "SWE")
    key = "gui_button:SWE_state_map_gui.swe_mark_click"
    assert "selected_state_context" in layout.unprobed[key]
    text = P.probe_script(atlas.cat, "SWE", layout)
    assert "is_capital = no ROOT" not in text and "SWE_marked" not in text
    win = atlas.window("SWE_state_map_gui")
    assert not win.readable and "selected_state_context" in win.read_why


def test_590_a_cycle_does_not_make_the_findings_depend_on_the_order():
    scripted = C.scripted_definitions([("trigger", "A = { B = yes }\nB = { A = yes is_capital = yes }\n")])
    one = C.check("p = { if = { limit = { A = yes B = yes } } }", definitions=True, scripted=scripted)
    two = C.check("p = { if = { limit = { B = yes A = yes } } }", definitions=True, scripted=scripted)
    assert sorted(f.name for f in one) == sorted(f.name for f in two) == ["A", "B"]


def test_590_a_trigger_for_another_scope_kind_is_not_the_mods_own():
    """A body clean only in a scope other than country, state or character (an industrial
    organisation here) called from a country is the caller's error, not the mod's."""
    table = C.load_snapshot()
    word = next(k for k, v in table["trigger"].items() if v == ["INDUSTRIAL_ORG"])
    scripted = C.scripted_definitions([("trigger", f"MIO_ONLY = {{ {word} = yes }}\n")])
    (f,) = C.check("p = { if = { limit = { MIO_ONLY = yes } } }", definitions=True, scripted=scripted)
    assert not f.mod_own and f.supported == ("INDUSTRIAL_ORG",)


def test_590_a_mixed_target_list_press_checks_clean_for_either_kind_of_target():
    """swe_aid targets { 1 FIN }: a press on the state had tag and has_country_flag in its scope."""
    import dataclasses

    cat = SurfaceCatalog.from_paths(GAME)
    item = dataclasses.replace(cat.item("SWE", "swe_aid"),
                               extra={**cat.item("SWE", "swe_aid").extra, "fire_only_once": True})
    state = surface_ops.press_script(cat, item, "SWE", target="1")
    country = surface_ops.press_script(cat, item, "SWE", target="FIN")
    assert C.check(f"p = {{ {state} }}", definitions=True) == []
    assert "1 = { OR = { state = 1 } }" in state and "has_state_flag" in state
    assert "FIN = { OR = { tag = FIN } }" in country and "has_country_flag" in country
    assert C.check(f"p = {{ {country} }}", definitions=True) == []


def test_590_a_continuous_focus_one_country_can_take_is_listed_for_it(atlas):
    """_continuous drops a focus whose available rules out the country it builds for; the atlas
    built every palette for the alphabetically first tag."""
    e = _entries(atlas)["continuous_focus:swe_continuous_inquiry"]
    assert e.owners == ("SWE",) and e.verdict == "steered"
    assert atlas.coverage()["defined"]["continuous_focus"] == 1


def test_590_a_mod_target_trigger_wrong_for_its_own_targets_is_the_mods_own(tmp_path):
    """Europe in Flames' SOV_raid_trotskys_villa targets state 277 and its target_trigger tests
    FROM = { owns_state = 277 }, a country trigger, on that state: the press copies it verbatim,
    so the finding is the mod's, not the harness's."""
    import shutil

    mod = tmp_path / "mod"
    shutil.copytree(MOD, mod)
    path = mod / "common" / "decisions" / "swe_tribunal_decisions.txt"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.rstrip().rstrip("}") + """	SWE_raid_the_villa = {
		targets = { 1 }
		target_trigger = { FROM = { owns_state = 1 } }
		complete_effect = { add_stability = 0.01 }
	}
}
""", encoding="utf-8")
    res = static_checks(Atlas(SurfaceCatalog.from_paths(GAME, [mod])), [])
    assert res.harness == []
    own = dict(res.mod_own)
    assert "owns_state in STATE scope" in own["SWE:targeted_decision:SWE_raid_the_villa"]
    assert "copied from the mod's own" in own["SWE:targeted_decision:SWE_raid_the_villa"]
