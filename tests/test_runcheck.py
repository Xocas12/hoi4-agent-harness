"""runcheck.py: the patterns that lost the 12-15 runs, found by script in a run folder."""

from __future__ import annotations

import json

from hoi4_harness import bench as BN
from hoi4_harness import runcheck as RC

CHECK = "Economy check (the economy pass is where you act on these): no fighter line while at war: air"


def _write(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def _turn(date, brief, calls=(), results=()):
    return [{"kind": "observe", "date": date, "brief": brief, "is_delta": False},
            {"kind": "llm", "tool_calls": [{"name": n, "arguments": a} for n, a in calls]},
            {"kind": "actions", "results": [
                {"name": n, "is_error": not ok, "content": json.dumps({"ok": ok, "message": m})}
                for n, ok, m in results]}]


def test_the_12_15_patterns_are_found(tmp_path):
    run = tmp_path / "spr-model-1"
    run.mkdir()
    rows = []
    law = ("change_law", {"law": "partial_mobilisation"})
    for i, (date, order) in enumerate([("1936-10-24", "push"), ("1936-11-07", "hold"),
                                        ("1936-11-21", "push"), ("1937-05-05", "hold")]):
        brief = (f"PP 15 | manpower {300_000 + i:,}\n  {CHECK} superiority comes first\n")
        rows += _turn(date, brief, [("set_front_order", {"state": "Sevilla", "order": order}), law],
                      [("set_front_order", True, "order set"), ("change_law", False, "not enough PP")])
    _write(run / "transcript.jsonl", rows)
    results = [
        {"key": "spr", "arm": "ai", "rep": 1, "end": {"controlled_states": 19, "divisions": 57,
                                                      "manpower": 90_000}},
        {"key": "spr", "arm": "model", "rep": 1, "end": {"controlled_states": 17, "divisions": 48,
                                                         "manpower": 376_000}}]
    found = RC.check_run(run, results)
    kinds = [f.kind for f in found]
    for kind in ("refused again", "order flips", "standing check", "repeated call",
                 "manpower unspent", "against the AI"):
        assert kind in kinds, kind
    text = RC.render(run, found)
    assert "`change_law` refused or failed 4 times" in text
    assert "Sevilla: 4 orders, 2 changed within 21 days" in text
    assert "in 4 briefs in a row (1936-10-24 to 1937-05-05)" in text
    assert "376,000 manpower at the end against the AI's 90,000" in text


def test_a_clean_run_has_nothing(tmp_path):
    run = tmp_path / "spr-model-2"
    run.mkdir()
    _write(run / "transcript.jsonl", _turn("1936-10-01", "PP 15", [("note", {"text": "x"})],
                                           [("note", True, "Noted.")]))
    assert RC.check_run(run, []) == []
    assert "nothing found" in RC.render(run, [])


def test_repeats_continue_past_the_folders_of_an_earlier_round(tmp_path):
    assert BN.next_rep(tmp_path, "spr", "model") == 1
    (tmp_path / "spr-model-1").mkdir()
    (tmp_path / "spr-model-2").mkdir()
    assert BN.next_rep(tmp_path, "spr", "model") == 3
    assert BN.next_rep(tmp_path, "spr", "ai") == 1
