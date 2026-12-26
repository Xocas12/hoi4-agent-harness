"""#546, rehearsal 10 S1: the grader failed two 'pick not started' rows for
GER_ascension_of_speer because the start save lists it as completed. By then the game had taken it
back: GER replaced Speer in its inner circle, and ``GER_remove_speer_effects`` calls
``uncomplete_national_focus``. The later save no longer lists it, so offering it was right. The
game refused it on its own condition (an AI country does not ascend the same advisor again).

The fixture (tests/fixtures/r10_s1) is cut from that session: GER's focus block of the start save
(1939-08-15) and of a save of 1940-06-03, and the four decision rows of the two picks.
"""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import decisions
from hoi4_harness import rehearsal_grade as RG
from hoi4_harness.identifiers import Focus

FIX = Path(__file__).parent / "fixtures" / "r10_s1"
START, LATER = FIX / "start_1939_8_15.hoi4", FIX / "later_1940_6_3.hoi4"
SPEER, TODT = "GER_ascension_of_speer", "GER_ascension_of_todt"


@pytest.fixture
def s1(tmp_path) -> Path:
    shutil.copytree(FIX / "run", tmp_path / "run")
    return tmp_path / "run"


def clause(run: Path, **kw) -> RG.Result:
    graded = RG.grade(RG.Run(run, start_save=START, **kw))
    return next(r for r in graded if r.clause == "#546")


def add_row(run: Path, at: int, **row) -> None:
    log = run / "ger" / "decisions.jsonl"
    lines = log.read_text(encoding="utf-8").splitlines()
    lines.insert(at, json.dumps({"tag": "GER", **row}))
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")


def stuck(run: Path) -> list[int]:
    lines = (run / "ger" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
    return [i for i, x in enumerate(lines) if json.loads(x)["what"] == "pick not started"]


def test_546_the_rehearsal_10_saves_show_the_game_took_the_focus_back():
    completed, _ = decisions.save_focus(START, "GER")
    later, _ = decisions.save_focus(LATER, "GER")
    assert SPEER in completed and len(completed) == 43 and SPEER not in later


def test_546_a_later_save_without_the_focus_is_not_a_plain_fail(s1):
    """The 06-03 save is after the first pick (04-10) and before the second (06-15)."""
    assert clause(s1).verdict == RG.FAIL                        # no save given: nothing shows it
    got = clause(s1, saves=[LATER])
    assert got.verdict == RG.MANUAL
    text = " ".join(got.evidence)
    assert f"GER 1940-04-10: {SPEER}: the save of 1940-06-03" in text
    assert "the game had opened it again: the save of 1940-06-03" in text


def test_546_the_desks_reopened_row_passes_the_clause(s1):
    add_row(s1, 0, date="1940-04-07", kind="focus", what="open again", reopened=SPEER)
    assert clause(s1).verdict == RG.PASS


def test_546_a_reopened_row_after_the_pick_or_before_a_load_does_not_excuse_it(s1):
    add_row(s1, stuck(s1)[-1] + 1, date="1940-06-16", kind="focus", what="open again",
            reopened=SPEER)
    assert clause(s1).verdict == RG.FAIL
    add_row(s1, 0, date="1940-04-01", kind="focus", what="open again", reopened=SPEER)
    add_row(s1, 1, date="1939-08-15", kind="all",
            what="the log's date went back (a save was loaded): asking again")
    assert clause(s1).verdict == RG.FAIL


def test_546_the_desk_records_a_focus_the_game_took_back_and_offers_it(tmp_path):
    before, _ = decisions.save_focus(START, "GER")
    after, _ = decisions.save_focus(LATER, "GER")
    picture = [(before, None)]
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return {"focus": TODT} if len(asked) == 1 else {"focus": SPEER}

    delivered = []

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    tree = {SPEER: Focus(SPEER, cost=2), TODT: Focus(TODT, cost=2)}
    desk = decisions.Desk("GER", decisions.parse("all=game_ai,focus=llm"), ask=ask, deliver=deliver,
                          index=SimpleNamespace(focuses_for=lambda tag: tree), run_dir=tmp_path,
                          focus_state=lambda: picture[0])
    desk.seen_done.append(SPEER)            # the desk saw it complete earlier in this session
    desk._ask_focus("your focus slot is empty")
    desk.step()
    picture[0] = (after, None)
    desk._ask_focus("your focus slot is empty")
    desk.step()
    assert f"- {SPEER}" not in asked[0] and f"- {SPEER}" in asked[1]
    rows = [json.loads(x) for x in
            (tmp_path / decisions.LOG_FILE).read_text(encoding="utf-8").splitlines()]
    assert [r["reopened"] for r in rows if r.get("reopened")] == [SPEER]
