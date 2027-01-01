"""#759: the reaction to each wake, urgent wakes apart, with a target; where a planning turn waits.

The timelines are written by hand in the shape Responder.mark writes them; the responder tests
use test_baked_chat's World (fake model sessions, no game).
"""

from __future__ import annotations

import json
import threading
import time

import pytest

from hoi4_harness import alerts, speed5
from hoi4_harness import rehearsal_grade as RG

T0 = 1_798_000_000.0


def row(t: float, kind: str, hour: str, **kw) -> dict:
    return {"ts": T0 + t, "tag": "GER", "kind": kind, "hour": hour, **kw}


def one_turn_at_a_time() -> list[dict]:
    """A state changes hands (hour 0), its turn starts, a war is declared on the country during
    that turn (hour 50), the turn's orders are applied (hour 100), the next turn answers the war
    (hour 110)."""
    return [row(0, "wake", "1939.09.01.00", idents=["ctl|550|ENG|ITA"], urgent=False),
            row(10, "plan_start", "1939.09.01.04"),
            row(12, "wake", "1939.09.03.02", idents=["evt|1|POL|GER"], urgent=True),
            row(30, "applied", "1939.09.05.04"),
            row(31, "plan_start", "1939.09.05.04"),
            row(40, "applied", "1939.09.05.14")]


def old_pairing(rows: list[dict]) -> list[float]:
    """main's figure before #759: the first wake or plan_start after an applied row, to the next
    applied row."""
    react, wake = [], None
    for r in rows:
        if r["kind"] in ("wake", "plan_start") and wake is None:
            wake = speed5.game_hours(r["hour"])
        elif r["kind"] == "applied":
            react.append(float(speed5.game_hours(r["hour"]) - wake))
            wake = None
    return react


# --- (a) per wake, urgent apart ------------------------------------------------------------------

def test_759_a_wake_is_counted_to_the_orders_of_the_turn_that_started_after_it():
    got = speed5.reactions(one_turn_at_a_time())
    assert got["other"] == [100.0]
    assert got["urgent"] == [60.0]                 # hour 50 to hour 110: the turn after the one running
    m = speed5.measure(one_turn_at_a_time())
    assert m["react_urgent_hours"]["median"] == 60.0 and m["react_other_hours"]["n"] == 1


def test_759_negative_the_old_pairing_never_saw_the_wake_that_came_during_a_turn():
    old = old_pairing(one_turn_at_a_time())
    assert old == [100.0, 10.0]                    # the war wake's 60 hours are in neither figure
    assert 60.0 not in old
    assert speed5.measure(one_turn_at_a_time())["react_game_hours"]["n"] == 2      # kept as it was


def test_759_an_older_timeline_says_urgent_by_its_idents():
    def wake(idents):
        return {"kind": "wake", "tag": "GER", "idents": idents}

    assert speed5.urgent_wake(wake(["evt|1|GER|POL", "evt|21|GER|POL"]))            # declared by it
    assert speed5.urgent_wake(wake(["evt|1|POL|GER"])) and speed5.urgent_wake(wake(["contact|95"]))
    assert speed5.urgent_wake(wake(["core|SOV|Ostpreussen"])) and speed5.urgent_wake(wake(["evt|30|ENG|56"]))
    assert not speed5.urgent_wake(wake(["ctl|POL|GER|85"]))
    assert not speed5.urgent_wake(wake(["evt|1|ITA|ETH"])) and not speed5.urgent_wake(wake(["evt|2|POL|"]))
    assert not speed5.urgent_wake({**wake(["evt|1|POL|GER"]), "urgent": False})     # the row's word wins


def test_759_an_urgent_turn_beside_a_planning_turn_answers_the_urgent_wake_only():
    rows = [row(0, "wake", "1939.09.01.00", idents=["ctl|550|ENG|ITA"], urgent=False),
            row(10, "plan_start", "1939.09.01.04"),
            row(12, "wake", "1939.09.03.02", idents=["evt|1|POL|GER"], urgent=True),
            row(13, "plan_start", "1939.09.03.02", lane="urgent"),
            row(20, "decided", "1939.09.03.03", lane="urgent", seconds=6.5),
            row(21, "applied", "1939.09.03.04", lane="urgent"),
            row(50, "decided", "1939.09.09.00", seconds=39.0),
            row(51, "applied", "1939.09.09.04")]
    got = speed5.reactions(rows)
    assert got["urgent"] == [2.0]
    assert got["other"] == [196.0]                 # the planner's own orders, not the urgent turn's
    m = speed5.measure(rows)
    assert m["planner"]["turns"] == 1 and m["urgent_turns"]["seconds"]["median"] == 6.5
    assert "urgent turns, model seconds: n=1" in speed5.text({"GER": m})


def test_759_the_report_prints_both_and_a_wake_no_turn_answered():
    rows = one_turn_at_a_time() + [row(60, "wake", "1939.09.08.00", idents=["ctl|1|A|B"], urgent=False)]
    text = speed5.text({"GER": speed5.measure(rows)})
    assert "urgent wakes: n=1 median=60 h" in text and "target: median at most 48 h" in text
    assert "other wakes: n=1 median=100 h" in text
    assert "wakes no turn applied orders after: 1" in text
    assert "urgent wakes answered after a median of 60 game hours" in text          # the verdict


# --- (b) the grader's clause ---------------------------------------------------------------------

def _run(tmp_path, rows) -> RG.Run:
    folder = tmp_path / "play-hai-vs-ger" / "ger"
    folder.mkdir(parents=True)
    (folder / "timeline.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return RG.Run(tmp_path / "play-hai-vs-ger")


def _clause(run: RG.Run):
    return next(r for r in RG.grade(run, only=["#759a"]) if r.clause == "#759a")


def test_759_the_grader_fails_a_run_over_the_urgent_target_and_passes_one_under(tmp_path):
    late = _clause(_run(tmp_path / "late", one_turn_at_a_time()))
    assert late.verdict == RG.FAIL and "median 60 game hours" in " ".join(late.evidence)
    quick = [row(0, "wake", "1939.09.01.00", idents=["evt|1|POL|GER"], urgent=True),
             row(1, "plan_start", "1939.09.01.00"), row(9, "applied", "1939.09.01.03")]
    assert _clause(_run(tmp_path / "quick", quick)).verdict == RG.PASS


def test_759_the_grader_passes_a_run_with_no_urgent_wake(tmp_path):
    rows = [row(0, "wake", "1939.09.01.00", idents=["ctl|1|A|B"], urgent=False),
            row(1, "plan_start", "1939.09.01.00"), row(9, "applied", "1939.09.20.00")]
    got = _clause(_run(tmp_path, rows))
    assert got.verdict == RG.PASS and "no urgent wake" in " ".join(got.evidence)


# --- (c) where a planning turn waits -------------------------------------------------------------

def _timeline(responder) -> list[dict]:
    return speed5.read_jsonl(responder.run_dir / "timeline.jsonl")


def test_759_the_rows_say_urgent_and_the_turn_says_how_long_it_waited(tmp_path, monkeypatch):
    from hoi4_harness.responder import Job
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV")
    war = alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22",
                       "evt|1|GER|SOV")
    far = alerts.Alert("control", alerts.WAKE, "SOV", "state 550 went from ENG to ITA", "1940-08-04")
    assert sov.fast_wake([far]) == [far]
    assert sov.fast_wake([war]) == [war]
    sov.plan_job(Job(reasons=["something happened in the game: " + war.text], alerts=[war]))
    rows = _timeline(sov)
    assert [r["urgent"] for r in rows if r["kind"] == "wake"] == [False, True]
    assert [r["urgent"] for r in rows if r["kind"] == "plan_start"] == [True]
    decided = next(r for r in rows if r["kind"] == "decided")
    assert 0 <= decided["wait_s"] < 5
    assert not [r for r in rows if r["kind"] == "plan_stall"]       # the control: a turn that did not wait
    sov.close()


def test_759_a_turn_that_waits_before_its_model_call_says_where(tmp_path, monkeypatch):
    from hoi4_harness import responder as R
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV")
    monkeypatch.setattr(R, "PLAN_STALL_S", 0.05)
    tree_text = sov._tree_text

    def slow_tree_text(role):
        time.sleep(2.0)          # the timer thread has almost 2 s to be scheduled (#1181)
        return tree_text(role)

    monkeypatch.setattr(sov, "_tree_text", slow_tree_text)
    sov.plan_job(R.Job(reasons=["something happened in the game: news"]))
    rows = _timeline(sov)
    stalls = [r for r in rows if r["kind"] == "plan_stall"]
    assert len(stalls) == 1 and any("slow_tree_text" in frame for frame in stalls[0]["where"])
    assert next(r for r in rows if r["kind"] == "decided")["wait_s"] >= 0.3
    m = speed5.measure(rows)
    assert m["plan_stalls"] == 1 and m["plan_wait_s"]["max"] >= 0.3
    sov.close()


@pytest.mark.parametrize("wakes", ["never", "after the cancel"])
def test_1181_a_turn_that_waited_writes_one_stall_row_when_the_timer_is_late(tmp_path, monkeypatch, wakes):
    from hoi4_harness import responder as R
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV")
    monkeypatch.setattr(R, "PLAN_STALL_S", 0.05)
    tree_text = sov._tree_text
    armed = []

    class LateTimer(threading.Timer):
        """The stall timer's thread is not scheduled before the turn cancels it."""

        def __init__(self, interval, function):
            self.stall = interval == R.PLAN_STALL_S
            super().__init__(3600 if self.stall else interval, function)
            if self.stall:
                armed.append(self)

        def cancel(self):
            super().cancel()
            if self.stall and wakes == "after the cancel":
                self.function()

    def slow_tree_text(role):
        time.sleep(0.2)
        return tree_text(role)

    monkeypatch.setattr(R.threading, "Timer", LateTimer)
    monkeypatch.setattr(sov, "_tree_text", slow_tree_text)
    sov.plan_job(R.Job(reasons=["something happened in the game: news"]))
    stalls = [r for r in _timeline(sov) if r["kind"] == "plan_stall"]
    assert armed and len(stalls) == 1 and stalls[0]["where"] == ["the stall timer woke late"]
    sov.close()
