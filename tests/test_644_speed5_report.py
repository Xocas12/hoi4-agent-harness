"""#644: the speed-5 report pairs holds by name, and the grader fails a run that misses the target.

The timelines here are written by hand in the shape Responder.mark and ClockHold write them:
``clock_hold`` rows with ``hold``, ``step`` and the log's ``hour``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hoi4_harness import rehearsal_grade as RG
from hoi4_harness import speed5

FIX = Path(__file__).parent / "fixtures" / "r9_grade"
T0 = 1_798_000_000.0


def hold(name: str, begin: float, end: float, why: str, *, apply: float | None = None,
         hour: str = "1939.09.01.02") -> list[dict]:
    rows = [{"ts": T0 + begin, "kind": "clock_hold", "hold": name, "step": "begin", "why": why,
             "hour": hour}]
    if apply is not None:
        rows.append({"ts": T0 + apply, "kind": "clock_hold", "hold": name, "step": "apply", "hour": hour})
    rows.append({"ts": T0 + end, "kind": "clock_hold", "hold": name, "step": "end", "hour": hour})
    return rows


def nested() -> list[dict]:
    """A plan hold from 100 to 400 s with a desk hold from 150 to 200 s inside it, in a run of
    1000 wall seconds that covers ten game days."""
    rows = ([{"ts": T0, "kind": "wake", "hour": "1939.09.01.00"}]
            + hold("ger-plan", 100, 400, "something happened in the game: war", apply=390)
            + hold("ger-desk", 150, 200, "decision: focus")
            + [{"ts": T0 + 1000, "kind": "wake", "hour": "1939.09.11.00"}])
    return sorted(rows, key=lambda r: r["ts"])


def old_pairing(rows: list[dict]) -> float:
    """The grader's pairing before #644: one open hold, whatever its name."""
    spans, cur = [], None
    for row in rows:
        if row.get("kind") != "clock_hold":
            continue
        if row["step"] == "begin":
            cur = [row["ts"], None]
            spans.append(cur)
        elif cur is not None and row["step"] == "end":
            cur[1] = row["ts"]
            cur = None
    return speed5.total([(a, b) for a, b in spans if b is not None])


def test_644_a_desk_hold_inside_a_plan_hold_counts_as_the_union_of_both():
    m = speed5.measure(nested())
    assert m["holds"] == 2
    assert m["held_s"] == 300.0 and m["held_share"] == 0.3
    assert m["paused_s"] == 290.0 and m["slowed_s"] == 10.0
    assert m["longest_s"] == 300.0


def test_644_the_old_pairing_undercounts_the_same_timeline():
    # the negative control: the pairing the grader used reads 50 s where 300 s were held
    assert old_pairing(nested()) == 50.0


def test_644_free_running_rate_leaves_the_holds_out():
    m = speed5.measure(nested())
    # ten game days in the 700 s the clock was free (the stamps inside the hold do not move)
    assert m["game_days"] == 10.0
    assert m["free_s"] == 700.0
    assert m["free_days_per_s"] == pytest.approx(10 / 700, abs=1e-3)


def test_644_a_carried_hold_stands_again_and_a_model_pause_is_not_the_harness():
    rows = ([{"ts": T0, "kind": "wake", "hour": "1939.09.01.00"}]
            + [{"ts": T0 + 10, "kind": "clock_hold", "hold": "ger-plan", "step": "begin", "why": "x"},
               {"ts": T0 + 20, "kind": "clock_hold", "hold": "ger-plan", "step": "apply"},
               {"ts": T0 + 22, "kind": "clock_hold", "hold": "ger-plan", "step": "carry", "why": "y"},
               {"ts": T0 + 30, "kind": "clock_hold", "hold": "ger-plan", "step": "apply"},
               {"ts": T0 + 31, "kind": "clock_hold", "hold": "ger-plan", "step": "end"}]
            + hold("ger-tool", 100, 160, "asked for by the model")
            + [{"ts": T0 + 1000, "kind": "wake", "hour": "1939.09.03.00"}])
    m = speed5.measure(rows)
    assert m["holds"] == 1 and m["held_s"] == 21.0
    assert m["paused_s"] == 18.0 and m["slowed_s"] == 3.0
    assert m["own_pauses"]["n"] == 1 and m["own_pauses"]["sum"] == 60.0
    assert "the model's own pause" in m["by_reason"]


def test_644_rows_without_a_hold_name_pair_innermost_first():
    rows = nested()
    for r in rows:
        r.pop("hold", None)
    m = speed5.measure(rows)
    assert m["held_s"] == 300.0
    assert set(m["by_reason"]) == {"plan: something happened in the game", "decision: focus"}


def test_644_roles_tokens_and_per_year_counts():
    usage = [{"role": "planner", "model": "sonnet", "model_id": "claude-sonnet-5-6", "input": 2,
              "cache_read": 1000, "cache_write": 100, "output": 50, "elapsed_s": 6.0},
             {"role": "planner", "model": "sonnet", "model_id": "claude-sonnet-5-6", "input": 2,
              "cache_read": 1000, "cache_write": 100, "output": 50, "elapsed_s": 40.0, "timed_out": True},
             {"role": "decide", "model": "sonnet", "model_id": "claude-sonnet-5-6", "elapsed_s": 2.5}]
    decisions = [{"kind": "focus", "what": "answered"}, {"kind": "focus", "what": "delivered"}]
    m = speed5.measure(nested(), usage, decisions)
    assert m["model_s"]["planner (claude-sonnet-5-6)"]["n"] == 2
    assert m["model_s"]["decide (claude-sonnet-5-6)"]["median"] == 2.5
    assert m["tokens"] == 2304 and m["turn_errors"] == 1
    assert m["desk_answers"] == {"focus": 1}


def test_644_the_report_text_and_exit_code(tmp_path, capsys):
    folder = tmp_path / "run" / "ger"
    folder.mkdir(parents=True)
    (folder / "timeline.jsonl").write_text("".join(json.dumps(r) + "\n" for r in nested()), encoding="utf-8")
    assert speed5.main([str(tmp_path / "run")]) == 1            # 30% held misses the target
    out = capsys.readouterr().out
    assert "GER: 16.7 wall minutes, 10 game days" in out
    assert "= 30.0% of the wall time" in out and "target: missed" in out
    quiet = [r for r in nested() if r["kind"] != "clock_hold"]
    (folder / "timeline.jsonl").write_text("".join(json.dumps(r) + "\n" for r in quiet), encoding="utf-8")
    assert speed5.main([str(tmp_path / "run")]) == 0
    assert "target: met" in capsys.readouterr().out
    assert speed5.main([str(tmp_path / "nothing")]) == 2


def _run(tmp_path: Path, rows: list[dict]) -> dict[str, RG.Result]:
    shutil.copytree(FIX, tmp_path / "r")
    path = tmp_path / "r" / "run" / "ger" / "timeline.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    run = RG.Run(tmp_path / "r" / "run", span="all")    # rows stamped before the fixture's start (#742)
    return {r.clause: r for r in RG.grade(run, ["#644", "clock"])}


def test_644_the_grader_fails_a_run_held_too_long_and_counts_the_union(tmp_path):
    got = _run(tmp_path, nested())
    assert got["#644a"].verdict == RG.FAIL and "30.0%" in got["#644a"].evidence[0]
    assert got["#644b"].verdict == RG.FAIL and "longest 300 s" in got["#644b"].evidence[0]
    # the clock clause prints the union too: 5 of 5 minutes, where the old pairing gave 1 of 5
    assert "held 5 of 5 wall minutes" in got["clock"].evidence[0]


def test_644_the_grader_passes_short_rare_holds_and_a_run_with_none(tmp_path):
    rows = ([{"ts": T0, "kind": "wake", "hour": "1939.09.01.00"}]
            + hold("ger-plan", 100, 115, "something happened in the game: war", apply=114)
            + [{"ts": T0 + 500, "kind": "wake", "hour": "1939.09.06.00"},
               {"ts": T0 + 1000, "kind": "wake", "hour": "1939.09.11.00"}])
    got = _run(tmp_path, rows)
    assert got["#644a"].verdict == RG.PASS and got["#644b"].verdict == RG.PASS
    none = _run(tmp_path / "b", [r for r in rows if r["kind"] != "clock_hold"])
    assert none["#644a"].verdict == RG.PASS and none["#644b"].verdict == RG.PASS
    assert none["clock"].verdict == RG.NOT_EXERCISED


def test_644_one_long_hold_fails_only_the_length_clause(tmp_path):
    rows = ([{"ts": T0, "kind": "wake", "hour": "1939.09.01.00"}]
            + hold("ger-plan", 100, 130, "something happened in the game: war")
            + [{"ts": T0 + 1000, "kind": "wake", "hour": "1939.09.11.00"}])
    got = _run(tmp_path, rows)
    assert got["#644a"].verdict == RG.PASS and got["#644b"].verdict == RG.FAIL


def test_644_no_timeline_is_not_exercised(tmp_path):
    shutil.copytree(FIX, tmp_path / "r")
    (tmp_path / "r" / "run" / "ger" / "timeline.jsonl").write_text("", encoding="utf-8")
    got = {r.clause: r for r in RG.grade(RG.Run(tmp_path / "r" / "run"), ["#644"])}
    assert got["#644a"].verdict == RG.NOT_EXERCISED and got["#644b"].verdict == RG.NOT_EXERCISED
