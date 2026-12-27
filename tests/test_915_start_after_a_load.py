"""#915, after a load: the start's bulk questions and an empty answer.

Livechecks B4 (2026-12-27) reloaded a 1939 save in a run folder whose desk state came from a run
that had reached 1941. The start's three bulk questions were asked before the game had loaded,
with that state restored: every event the earlier run had asked counted as asked, so the 30
start slots went to events from the bottom of the list (mexico.8, DOD_romania.152, ...), and
generic.2 and GER_inner_circle.03 (fired in 21 and 17 earlier games) were first asked 43 s after
the resume, 2 and 5 s before they fired. On the first dated line the restored state was then
dropped (#827), and with it the start's own answers. And SOV's model answered ``{"answers": []}``
(leave them all to the game's AI, as the question offers) nine times: each was taken as a
refusal and the same ten events asked again.
"""

from __future__ import annotations

from test_477_full_llm_decisions import _rows, line
from test_915_standing_event_answers import _desk, _ids, table  # noqa: F401 - the fixture


def _restored_run(tmp_path, table):  # noqa: F811
    """A run folder whose desk asked and answered ger.2 and ger.1 in a timeline that reached
    1941, as B2's had."""
    first, _, _, _ = _desk(tmp_path, [], [{"answers": [{"event": "ger.2", "option": 1},
                                                        {"event": "ger.1", "option": 2}]}])
    first.feed([line("1941-03-01", "focus|tag=ITA|id=q")])
    first.preanswer("a new month", 1)
    assert first.step() and first.answers == {"ger.2": 1, "ger.1": 2}


def test_915_the_start_after_a_load_asks_the_likeliest_events_not_the_restored_runs_leftovers(
        tmp_path, table):  # noqa: F811
    _restored_run(tmp_path, table)
    again, _, bulk, delivered = _desk(tmp_path, [], [{"answers": [{"event": "ger.2", "option": 2}]}])
    assert again.answers == {"ger.2": 1, "ger.1": 2}       # #827: restored, not yet known to hold
    again.begin()                                          # before any dated line
    assert again.step()
    assert _ids(bulk[0])[:2] == ["ger.2", "ger.1"]         # the likeliest, asked again
    assert {"name": "answer_events", "arguments": {"events": {"ger.2": 2}}} in delivered
    # the first dated line: an earlier date, so the restored answers do not hold (#827); what
    # this run asked and was answered before it does
    again.feed([line("1939-11-11", "focus|tag=ITA|id=q")])
    assert again.answers == {"ger.2": 2} and again.every_time == {"ger.2": 2}
    assert "ger.1" in again.asked_events                   # asked by this run: not asked again


def test_915_a_restart_without_a_load_keeps_the_restored_answers(tmp_path, table):  # noqa: F811
    _restored_run(tmp_path, table)
    again, _, _, _ = _desk(tmp_path, [])
    again.feed([line("1941-03-02", "focus|tag=ITA|id=q")])  # the same timeline, a day on
    assert again.answers == {"ger.2": 1, "ger.1": 2}


def test_915_an_empty_answer_leaves_the_batch_to_the_game_and_asks_the_next_events(
        tmp_path, table):  # noqa: F811
    desk, _, bulk, delivered = _desk(tmp_path, [], [{"answers": []}, None])
    desk.feed([line("1939-09-01", "focus|tag=ITA|id=q")])
    desk.preanswer("a new month", 1)
    assert desk.step()
    first = set(_ids(bulk[0]))
    rows = _rows(tmp_path)
    assert any(r.get("what") == "left to the game's AI" and set(r["events"]) == first for r in rows)
    assert not any(r.get("what") == "answer refused" for r in rows)
    assert first <= desk.asked_events and not any(o["name"] == "answer_events" for o in delivered)
    assert desk.preanswer("a war involving you began", 1) == 0  # nothing left: not the same again
