"""#419, rehearsal 8: prefer_special_project acked ok=1 for GER's sp_land_flamethrower_tank, a
project GER had completed in 1939 (the save's program_status: start=yes completed=yes). The live
leaf set ok=1 before it called the pick effect, which set the flag with no guard, so the ack said
the steer was stored for a project no facility can start. Now the pick answers the mailbox itself:
ok=2 unless the project is neither completed nor being researched, ok=1 after the flag."""

from __future__ import annotations

import re

from hoi4_harness import mb_ops, projects_raids

PROJECTS = ("sp_a", "sp_land_flamethrower_tank", "sp_z")


def _prefer(text: str) -> str:
    return text.split(f"{projects_raids.PICK_PREFER} = {{", 1)[1].split("\n}", 1)[0]


def _row(body: str, row: int) -> str:
    found = re.findall(rf"llmb_mb_a0 = {row} \}} \}} (.*) \}}$", body, re.M)
    assert len(found) == 1, row
    return found[0]


def test_419_the_prefer_pick_refuses_a_completed_or_running_project_and_acks_inside_the_guard():
    body = _prefer(projects_raids.pick_text(PROJECTS, {}))
    # the effect answers 2 first: a row no branch matches, or a guard that says no, acks 2
    first = body.strip().splitlines()[0].strip()
    assert first == "set_variable = { llmb_mb_ok = 2 }"
    line = _row(body, 2)
    assert line == ("if = { limit = { NOT = { is_special_project_completed = "
                    "sp:sp_land_flamethrower_tank } NOT = { is_special_project_being_researched = "
                    "sp:sp_land_flamethrower_tank } } set_country_flag = "
                    "llmb_sp_sp_land_flamethrower_tank set_variable = { llmb_mb_ok = 1 } }")
    # ok=1 only after the flag, inside the guard, on every row
    for row, project in enumerate(PROJECTS, 1):
        got = _row(body, row)
        assert got.index(f"set_country_flag = llmb_sp_{project}") < got.index("llmb_mb_ok = 1")
        assert got.startswith("if = { limit = { NOT = { is_special_project_completed")


def test_419_the_live_leaf_ok_is_overwritten_by_the_pick():
    """The leaf is ``ok=1`` then the call (mb_ops.ran_body: no marker in a one-line call); the
    pick's own first line sets 2, so the leaf's 1 never stands for a refused pick."""
    leaf = mb_ops.ran_body(f"{projects_raids.PICK_PREFER} = yes")
    assert leaf.index("llmb_mb_ok = 1") < leaf.index(projects_raids.PICK_PREFER)
    assert "llmb_mb_ok = 2" in _prefer(projects_raids.pick_text(PROJECTS, {})).splitlines()[1]


def test_419_the_plan_order_carries_the_same_guard():
    line, = projects_raids.prefer_special_project({"project": "sp_z"}, "GER", None)
    assert line == ("if = { limit = { NOT = { is_special_project_completed = sp:sp_z } "
                    "NOT = { is_special_project_being_researched = sp:sp_z } } "
                    "set_country_flag = llmb_sp_sp_z }")
    # clear is never refused: dropping a steer always runs
    assert projects_raids.prefer_special_project({"project": "sp_z", "clear": True}, "GER", None) == \
        ["clr_country_flag = llmb_sp_sp_z"]


def test_419_the_committed_pick_file_is_the_generators():
    from pathlib import Path

    mod = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
    text = (mod / projects_raids.PICK_FILE).read_text(encoding="utf-8")
    assert text == projects_raids.mod_texts()[projects_raids.PICK_FILE]
    assert "is_special_project_completed = sp:sp_land_flamethrower_tank" in text
