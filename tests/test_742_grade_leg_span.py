"""#742 (rehearsal 10): a playthrough leg continued in S1's session folder was graded on S1's rows too
(#481b, #482b, #545, #546 and #558 quoted 1939-1940 dates). The grader now grades only the
launch it is given: rows from session.json's ``started`` on, and chat.out from where that
launch began."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hoi4_harness import rehearsal_grade as RG
from hoi4_harness.play_session import _size

FIX = Path(__file__).parent / "fixtures" / "r9_grade"


@pytest.fixture
def leg(tmp_path) -> Path:
    """The r9 fixture as an earlier session, then a second launch in the same folder that wrote
    one STALE page reply and nothing else."""
    shutil.copytree(FIX, tmp_path / "r9")
    run = tmp_path / "r9" / "run"
    session = json.loads((run / "session.json").read_text(encoding="utf-8"))
    rows = RG.read_jsonl(run / "chat.jsonl")
    later = max(float(r.get("ts") or 0) for r in rows) + 3600
    session["started"] = later
    (run / "session.json").write_text(json.dumps(session), encoding="utf-8")
    old_stale = ("STALE PAGE: as of 1939-10-01, 60 game days before the game's date (1939-11-30). "
                 "What it says may have changed.")
    new_stale = ("STALE PAGE: as of 1941-10-02, 62 game days before the game's date (1941-12-03). "
                 "What it says may have changed.")
    out = run / "ger" / "chat.out"
    plan = "wrote C:\\user\\mod\\llm_bridge\\common\\scripted_effects\\llm_bridge_plan_GER.txt\n"
    out.write_bytes((plan + out.read_bytes().decode("utf-8") + f'"text": "{old_stale}"\n' + plan
                     + f'"text": "{new_stale}"\n').encode("utf-8"))
    with (run / "chat.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"id": 900, "ts": later - 600, "date": "1939-11-30", "from": "GER",
                                 "to": "person", "text": old_stale}) + "\n")
        handle.write(json.dumps({"id": 901, "ts": later + 60, "date": "1941-12-03", "from": "GER",
                                 "to": "person", "text": new_stale}) + "\n")
    return run


def test_742_grade_a_launch_grades_only_its_own_rows(leg):
    run = RG.Run(leg)
    texts = [r.get("text", "") for r in run.chat()]
    assert any("1941-10-02" in t for t in texts)
    assert not any("1939-10-01" in t for t in texts)
    assert all(run.in_span(row) for tag in run.tags() for row in run.rows(tag, "timeline.jsonl"))
    assert run.rows("GER", "timeline.jsonl") == []          # every r9 row is of the earlier session
    res = {r.clause: r for r in RG.grade(run, ["#482b"])}["#482b"]
    assert res.verdict == RG.FAIL and "1941-10-02" in "\n".join(res.evidence)
    assert "1939-10-01" not in "\n".join(res.evidence)


def test_742_grade_span_all_grades_every_row(leg):
    run = RG.Run(leg, span="all")
    texts = [r.get("text", "") for r in run.chat()]
    assert any("1939-10-01" in t for t in texts) and any("1941-10-02" in t for t in texts)
    assert run.rows("GER", "timeline.jsonl")


def test_742_grade_chat_out_starts_where_the_launch_began(leg):
    out = leg / "ger" / "chat.out"
    first = out.read_bytes().decode("utf-8").rsplit("wrote C:", 1)[0]
    plan = "wrote C:\\user\\mod\\llm_bridge\\common\\scripted_effects\\llm_bridge_plan_GER.txt\n"
    out.write_bytes((plan + first + plan + "responder GER: chat looks (1.00 s): the leg's own\n")
                    .encode("utf-8"))
    lines = RG.Run(leg).chat_out("GER")
    assert lines[-1].endswith("the leg's own")
    assert not any(x in lines for x in first.splitlines() if x and not x.startswith("wrote "))
    # a session that noted the byte offset uses it
    session = json.loads((leg / "session.json").read_text(encoding="utf-8"))
    session["chat_out_at"] = {"GER": len((plan + first).encode("utf-8"))}
    (leg / "session.json").write_text(json.dumps(session), encoding="utf-8")
    assert RG.Run(leg).chat_out("GER")[0] == plan.strip()
    assert RG.Run(leg, span="all").chat_out("GER")[0] == plan.strip()
    assert len(RG.Run(leg, span="all").chat_out("GER")) > 2


def test_742_grade_rows_without_a_wall_time_are_kept(leg):
    run = RG.Run(leg)
    assert run.in_span({"t": 145608.5, "kind": "state"})      # memchannel's monotonic clock
    assert not run.in_span({"t": run.since - 1})
    assert run.in_span({"ts": run.since})


def test_742_grade_play_ai_notes_where_each_chat_out_starts(tmp_path):
    assert _size(tmp_path / "missing" / "chat.out") == 0
    path = tmp_path / "chat.out"
    path.write_bytes(b"abc\n")
    assert _size(path) == 4
