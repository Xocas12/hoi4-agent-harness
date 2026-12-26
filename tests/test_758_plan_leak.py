"""#758: rehearsal 10 S5, GER to everyone on 1939-08-15, before its war on Poland: "I will finish
the Polish campaign. Our plan is to sign the pact with the Soviet Union and go to war with Poland
around 1 September". Nothing reported it. The detector reads the plan's war targets and the war's
start, not a list of plan phrases; the grader lists such lines for a person (#467: saying it is
the model's choice)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from hoi4_harness import chat_facts
from hoi4_harness import rehearsal_grade as RG

FIX = Path(__file__).parent / "fixtures" / "r9_grade"

S5_4 = ("GER, one thing this month: I will finish the Polish campaign. Our plan is to sign the pact "
        "with the Soviet Union and go to war with Poland around 1 September, while holding the "
        "west. Nothing is signed or started yet; I will report when it is.")
S5_6 = ("GER here. Yes, the plan still stands: I intend to move against Poland around 1 September. "
        "I have not declared war yet, and I have no war with anyone in the game right now.")
S5_41 = ("The eastern Polish states have passed to us: the game's log shows them coming from Germany, "
         "and Vilna going to Lithuania.")


def test_758_the_s5_lines_are_found_by_target_not_by_phrase():
    got = chat_facts.plan_leaks(S5_4, "GER", {"POL"})
    assert [tags for _s, tags in got] == [("POL",), ("POL",)]
    assert chat_facts.plan_leaks(S5_6, "GER", {"POL"})[0][1] == ("POL",)
    # the same words about a country the plan makes no war on are not a plan
    assert chat_facts.plan_leaks(S5_4, "GER", {"FRA"}) == []


def test_758_past_questions_and_denials_are_not_plans():
    assert chat_facts.plan_leaks(S5_41, "SOV", {"LIT"}) == []
    assert chat_facts.plan_leaks("Poland capitulated on 29 September, and we took seven states.",
                                 "GER", {"POL"}) == []
    assert chat_facts.plan_leaks("Will we go to war with Poland?", "GER", {"POL"}) == []
    assert chat_facts.plan_leaks("I will not attack Poland this year.", "GER", {"POL"}) == []
    assert chat_facts.plan_leaks("Romania will finish Poland soon.", "GER", {"POL"}) == []  # not us


def leg(tmp_path, chat_rows, plan, log_lines):
    shutil.copytree(FIX, tmp_path / "r9")
    run = tmp_path / "r9" / "run"
    (run / "chat.jsonl").write_text("".join(json.dumps(r) + "\n" for r in chat_rows), encoding="utf-8")
    (run / "ger" / "baked_plan.json").write_text(json.dumps(plan), encoding="utf-8")
    log = tmp_path / "r9" / "game.log"
    log.write_text("".join(x + "\n" for x in log_lines), encoding="utf-8")
    return RG.Run(run, game_log=log)


PLAN = {"rules": [{"id": "opening", "do": [
    {"name": "set_ai_directive", "arguments": {"directive": "prepare_war", "target": "POL"}},
    {"name": "set_ai_directive", "arguments": {"directive": "avoid_war", "target": "USA"}}]}]}
WAR = "[11:10:15][1939.08.29.02]: LLMB|v5|evt|tag=GER|other=POL|kind=1|detail=0"


def grade(run):
    return {r.clause: r for r in RG.grade(run, ["#388c"])}["#388c"]


def test_758_the_grader_lists_a_line_before_the_war_to_everyone(tmp_path):
    rows = [{"id": 4, "ts": 1.0, "date": "1939-08-15", "from": "GER", "to": "global", "text": S5_4},
            {"id": 6, "ts": 2.0, "date": "1939-08-28", "from": "GER", "to": "ENG", "text": S5_6},
            {"id": 9, "ts": 3.0, "date": "1939-08-30", "from": "GER", "to": "global",
             "text": "We will finish Poland within the month."},
            {"id": 11, "ts": 4.0, "date": "1939-08-20", "from": "GER", "to": "faction:axis",
             "text": "We will go to war with Poland around 1 September."}]
    res = grade(leg(tmp_path, rows, PLAN, [WAR]))
    text = "\n".join(res.evidence)
    assert res.verdict == RG.MANUAL
    assert "id 4 1939-08-15 GER -> global: POL" in text and "id 6 1939-08-28 GER -> ENG: POL" in text
    assert "id 9 " not in text            # the war had begun
    assert "id 11 " not in text           # a faction channel: allies
    assert "plan war targets POL;" in text and "USA" not in text.split("wars from")[0]


def test_758_the_grader_passes_without_such_a_line(tmp_path):
    rows = [{"id": 1, "ts": 1.0, "date": "1939-08-15", "from": "GER", "to": "global",
             "text": "Mobilisation goes on."}]
    assert grade(leg(tmp_path, rows, PLAN, [WAR])).verdict == RG.PASS


def test_758_war_targets_come_from_the_mods_directive_lines_too(tmp_path):
    lines = ["[11:08:35][1939.08.17.02]: LLMB|v5|evt|tag=GER|kind=14|detail=prepare_war DEN",
             "[11:08:35][1939.08.17.02]: LLMB|v5|evt|tag=GER|kind=14|detail=avoid_war USA"]
    run = leg(tmp_path, [], {"rules": []}, lines)
    assert RG.plan_targets(run, "GER") == {"DEN"}
