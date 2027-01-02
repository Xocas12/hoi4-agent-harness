"""#1235 P10R4: the fixed reader on the fleets of the P10R4 saves, and regions out of reach.

The fixtures are fleets 912 and 5950 cut from P10R4's three FAIL_*_fleet2 saves (ship blocks
removed, nothing else changed). Fleet 5950 took set_regions 206 and add_region 174, but the AI had
moved its home to province 1130 and its task forces list accessible_regions_in_fleet={ no no }:
the regions are its mission area, out of reach of its home base, which a player sees on the map.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc

FIX = Path(__file__).parent / "fixtures" / "p10r4_fleets"
INDEX = SimpleNamespace(states={})


def saved(step: str) -> anc.World:
    return anc.world((FIX / f"FAIL_{step}_fleet2.txt").read_text(encoding="utf-8"), "GER")


@pytest.mark.parametrize("step, fleet_5950", [("set_regions", [206]), ("add_region", [174, 206]),
                                               ("remove_region", [174, 206])])
def test_1235_the_fixed_reader_shows_both_fleets_regions_in_the_p10r4_saves(step, fleet_5950):
    w = saved(step)
    by_fleet = {}
    for t in w.task_forces.values():
        by_fleet.setdefault(t.fleet, set()).add(tuple(t.regions))
    assert by_fleet == {912: {(207,)}, 5950: {tuple(fleet_5950)}}
    assert {t.home for t in w.task_forces.values() if t.fleet == 5950} == {1130}


def test_1235_regions_out_of_reach_of_the_home_base_are_read_per_task_force():
    w = saved("add_region")
    assert all(t.out_of_reach == (174, 206) for t in w.task_forces.values() if t.fleet == 5950)
    assert all(t.out_of_reach == () for t in w.task_forces.values() if t.fleet == 912)


def test_1235_the_fleet_view_names_the_regions_out_of_reach():
    text = (FIX / "FAIL_add_region_fleet2.txt").read_text(encoding="utf-8")
    ctx = SimpleNamespace(tag="GER", text=lambda: text, index=INDEX)
    lines = anc.command_view(ctx, None)["task_forces"]
    far = [line for line in lines if "OUT OF REACH" in line]
    assert far and all("(fleet 5950" in line and "174" in line.split("OUT OF REACH")[1]
                       and "206" in line.split("OUT OF REACH")[1] for line in far)
    assert not any("(fleet 912" in line for line in far)


def test_1235_set_and_add_regions_warn_with_the_regions_named_and_still_post():
    w = saved("add_region")
    plan = anc.plan_fleet({"action": "set_regions", "task_force": 590, "region": 206}, w, INDEX)
    assert plan.command == "CNavalMissionSetRegionsCommand" and plan.values["tf_id"] == 5950
    assert "region(s) 206 are out of reach" in plan.warn and "1130" in plan.warn
    plan = anc.plan_fleet({"action": "add_region", "task_force": 590, "region": 207}, w, INDEX)
    assert plan.command == "CNavalMissionAddRegionCommand"
    assert "174, 206" in plan.warn and "posted all the same" in plan.warn
    plan = anc.plan_fleet({"action": "set_regions", "task_force": 585, "region": 207}, w, INDEX)
    assert plan.warn == ""


def test_1235_after_the_save_the_region_out_of_reach_is_named():
    from test_1084_airnavy_route import route

    text = (FIX / "FAIL_add_region_fleet2.txt").read_text(encoding="utf-8")
    r, _ch = route([text], [])
    plan = anc.Plan("CNavalMissionAddRegionCommand", {"tf_id": 5950, "region": 174}, "x",
                    "task_force", (590,), ("has_region", 174))
    # #1557: the order's answer does not wait for the save. The standing pass reads the order
    # back from the next one, and what that save adds is told to the LLM (the route's news)
    assert "it is read back from the next save" in r._after(None, plan, "fleet_order")  # noqa: SLF001
    (said,) = r.keep()
    assert said.startswith("fleet_order x: the save of ") and " shows it; " in said
    assert "region(s) 174, 206 are out of reach" in said
    assert r.take_news() == ["F" + said[1:]]
