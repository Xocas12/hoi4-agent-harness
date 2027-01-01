"""#1545: the LLM's share of events counts the answers the game followed, not the ones that stood."""

from __future__ import annotations

import json

from hoi4_harness import rehearsal_grade as RG
from hoi4_harness import speed5


def _fired(n: int, option: int, llm: int | None) -> dict:
    """A firing row as decisions.DecisionDesk writes it."""
    followed = None if llm is None else llm == option
    return {"kind": "events", "event": f"x.{n}", "date": "1939-02-26", "option": option,
            "what": f"x.{n}: option {option} taken", "llm": llm, "followed": followed}


#: Four fired: three answered, of which the game took the answer once; one unanswered.
ROWS = [_fired(1, 2, 2), _fired(2, 1, 2), _fired(3, 1, 2), _fired(4, 1, None)]


def test_1545_answered_and_followed_are_counted_apart():
    got = speed5.event_counts(ROWS)
    assert (got["fired"], got["llm"], got["followed"], got["ai"]) == (4, 3, 1, 1)
    text = speed5.text({"SOV": speed5.measure([], decisions=ROWS)})
    assert "answered by the LLM 3, its answer followed 1 (25%)" in text


def test_1545_the_graders_share_counts_followed_events_only(tmp_path):
    folder = tmp_path / "play-none-vs-sov" / "sov"
    folder.mkdir(parents=True)
    (folder / "decisions.jsonl").write_text("".join(json.dumps(r) + "\n" for r in ROWS), encoding="utf-8")
    (folder / "timeline.jsonl").write_text("", encoding="utf-8")        # how a Run finds its countries
    run = RG.Run(tmp_path / "play-none-vs-sov")
    got = next(r for r in RG.grade(run, only=["#915"]) if r.clause == "#915")
    assert got.verdict == RG.FAIL                       # 25%; the answers that stood were 75%
    assert "LLM share 25% (1 of 4 followed)" in got.evidence[0]
    assert "3 of 4 fired events answered by the LLM, 1 followed" in got.evidence[1]
