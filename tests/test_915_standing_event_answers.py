"""#915: the LLM answers its country's events ahead of time, so its answer stands when they fire.

At speed 5 the game's AI answers an event on the hour it opens, before anyone can be asked. In
the L1 soak (GER, 0 of 10) and livechecks sessions A (0 of 77) and B1 (0 of 32) not one event
that fired had the LLM's answer standing: the desk asked only about announced events and focus
rewards, and after the fact. Now it asks the fast lane for standing answers at the start, when
the situation changes (a war, a capitulation, a faction change, a focus done) and each month,
for the events the country can receive, the likeliest first; the answers survive a restart.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import decisions, rehearsal_grade, role_models, speed5, steer_patch
from test_477_full_llm_decisions import _rows, line, make_desk


def _opt(n):
    return SimpleNamespace(n=n, whole="", script="", name=None)


def _event(ident, options=2, hidden=False, triggered_only=True):
    return SimpleNamespace(id=ident, hidden=hidden, triggered_only=triggered_only,
                           options=[_opt(n) for n in range(1, options + 1)])


class Events:
    def __init__(self, events):
        self.catalog = {e.id: e for e in events}

    def view(self, ident, known=None):
        return {"id": ident}


#: event id -> the tags its text names (steer_patch._event_scan)
NAMED = {"ger.1": {"GER"}, "ger.2": {"GER"}, "pol.1": {"POL"}, "news.1": set(),
         "news.2": set(), "ger.hidden": {"GER"}, "ger.one": {"GER"}, "sov.1": {"SOV"}}


@pytest.fixture
def table(monkeypatch):
    """The weight table. GER's rows are in ger.txt and news.txt; sov.1, which names only SOV, is
    in ger.txt too, so its copy is installed and it can be answered; pol.1 is in pol.txt, a file
    GER's table does not install."""
    files = {"pol.1": "pol.txt", "news.1": "news.txt", "news.2": "news.txt"}
    items = [steer_patch.Item("event", f"{e}#1", i, files.get(e, "ger.txt"), parent=e)
             for i, e in enumerate(sorted(NAMED), 1)]
    mine = [i for i in items if i.parent not in ("pol.1", "sov.1")]
    monkeypatch.setattr(steer_patch, "tag_rows", lambda index, tag: mine)
    monkeypatch.setattr(steer_patch, "build", lambda index: SimpleNamespace(items=items))
    monkeypatch.setattr(steer_patch, "_event_scan",
                        lambda index, catalog: {k: frozenset(v) for k, v in NAMED.items()})


def _desk(tmp_path, answers, bulk_answers=None, history=None, seed=None):
    bulk: list[str] = []
    bulk_answers = list(bulk_answers or [])

    def ask_bulk(prompt):
        bulk.append(prompt)
        return bulk_answers.pop(0) if bulk_answers else None

    desk, asked, delivered = make_desk(tmp_path, answers, settings="all=game_ai,events=llm",
                                       ask_bulk=ask_bulk, history=history, seed=seed)
    desk.windows.events = Events([
        _event("ger.1"), _event("ger.2", triggered_only=False), _event("pol.1"),
        _event("news.1", options=3), _event("news.2"), _event("ger.hidden", hidden=True),
        _event("ger.one", options=1), _event("sov.1")])
    return desk, asked, bulk, delivered


def _ids(prompt: str) -> list[str]:
    return [part.split(" ", 1)[0] for part in prompt.split("\n## ")[1:]]


def test_915_at_the_start_the_bulk_lane_is_asked_for_the_likeliest_events(tmp_path, table):
    desk, asked, bulk, _ = _desk(tmp_path, [])
    desk.begin()
    assert desk.step()
    assert asked == [] and len(bulk) == 1                       # the bulk lane, not the decide one
    ids = _ids(bulk[0])
    # naming GER and firing on its own first, then naming GER, then the rest; never a hidden or
    # one-option event, nor one outside GER's table
    assert ids[:2] == ["ger.2", "ger.1"]
    assert set(ids) == {"ger.1", "ger.2", "news.1", "news.2", "sov.1"}
    assert "answered ahead (the game has started)" in bulk[0]
    rows = [r for r in _rows(tmp_path) if r.get("what") == "no answer"]
    assert rows and rows[-1]["lane"] == "preanswer"


def test_915_answers_given_ahead_stand_when_the_events_fire_and_the_share_counts_them(tmp_path, table):
    answer = {"answers": [{"event": "ger.1", "option": 2}, {"event": "news.1", "option": 3,
                                                             "every_time": False}]}
    desk, _, bulk, delivered = _desk(tmp_path, [], [answer])
    desk.begin()
    assert desk.step()
    # one order per event: an event that cannot go live does not stop the others
    assert {"name": "answer_events", "arguments": {"events": {"ger.1": 2}}} in delivered
    assert {"name": "answer_events", "arguments": {"events": {"news.1": 3}}} in delivered
    assert desk.every_time == {"ger.1": 2}                     # every_time false: the next time only
    desk.feed([line("1939-09-02", "event|id=ger.1|opt=2|tag=GER"),
               line("1939-09-03", "event|id=news.1|opt=3|tag=GER"),
               line("1939-09-04", "event|id=ger.2|opt=1|tag=GER")])
    counts = speed5.event_counts(_rows(tmp_path))
    assert counts["fired"] == 3 and counts["llm"] == 2 and counts["ai"] == 1


def test_915_an_event_the_model_leaves_out_gets_no_answer_from_the_harness(tmp_path, table):
    desk, _, _, delivered = _desk(tmp_path, [], [{"answers": [{"event": "ger.2", "option": 1}]}])
    desk.begin()
    desk.step()
    sent = [o["arguments"]["events"] for o in delivered if o["name"] == "answer_events"]
    assert sent == [{"ger.2": 1}]
    assert desk.answers == {"ger.2": 1} and desk.every_time == {"ger.2": 1}


def test_915_events_that_fired_in_earlier_runs_are_asked_first(tmp_path, table):
    history = tmp_path / "home" / decisions.HISTORY_FILE
    first, _, _, _ = _desk(tmp_path / "a", [], history=history)
    first.feed([line("1939-09-02", "event|id=sov.1|opt=1|tag=GER"),
                line("1939-10-02", "event|id=sov.1|opt=2|tag=GER")])
    assert json.loads(history.read_text(encoding="utf-8")) == {"GER": {"sov.1": 2}}

    later, _, bulk, _ = _desk(tmp_path / "b", [], history=history)      # another run
    later.begin()
    later.step()
    assert _ids(bulk[0])[0] == "sov.1"
    assert "fired for you in earlier games (2)" in bulk[0]


def test_915_the_shipped_seed_ranks_the_events_earlier_games_saw_first(tmp_path, table):
    seed = tmp_path / "seed.json"
    seed.write_text(json.dumps({"GER": {"news.2": 3}, "SOV": {"ger.1": 9}}), encoding="utf-8")
    desk, _, bulk, _ = _desk(tmp_path, [], seed=seed)
    desk.begin()
    desk.step()
    assert _ids(bulk[0])[0] == "news.2"


def test_915_the_shipped_seed_is_built_from_real_runs():
    got = json.loads(decisions.SEED_FILE.read_text(encoding="utf-8"))
    assert len(got.get("GER", {})) >= 50 and len(got.get("SOV", {})) >= 10
    assert all(isinstance(n, int) and n >= 1 for ids in got.values() for n in ids.values())


def test_915_a_war_involving_the_country_asks_another_batch_once_a_month(tmp_path, table):
    # no answer at all (None): the events can be asked again (an empty answers list is the
    # model leaving them all to the game's AI, and they are not, test_915_start_after_a_load)
    desk, _, bulk, _ = _desk(tmp_path, [], [None] * 5)
    desk.feed([line("1939-09-01", "focus|tag=ITA|id=q")])
    desk.feed([line("1939-09-02", "evt|tag=ITA|other=ETH|kind=1")])       # not ours
    assert desk.pending() == []
    desk.feed([line("1939-09-03", "evt|tag=GER|other=POL|kind=1")])
    assert len(desk.pending()) == 1 and desk.pending()[0].startswith("events-ahead:")
    desk.step()                     # no answer: the events can be asked again
    assert "a war involving you began" in bulk[0]
    desk.feed([line("1939-09-05", "evt|tag=ENG|other=GER|kind=1")])       # within 30 days
    assert desk.pending() == []
    desk.feed([line("1939-09-20", "diplo|k=faction_join|tag=GER|other=ITA|on=1")])
    assert len(desk.pending()) == 1                                         # another kind
    desk.step()
    assert "your faction changed" in bulk[1]


def test_915_answers_asked_ahead_are_not_asked_again_after_a_restart(tmp_path, table):
    first, _, _, _ = _desk(tmp_path, [], [{"answers": [{"event": "ger.1", "option": 2}]}])
    first.begin()
    first.step()
    again, _, bulk, _ = _desk(tmp_path, [])
    assert again.every_time == {"ger.1": 2}
    again.begin()
    again.step()
    assert bulk == [] or "## ger.1 " not in bulk[0]


def test_915_preanswer_is_a_role_on_the_fast_model_with_a_quick_session(tmp_path):
    assert "preanswer" in role_models.ROLES
    assert role_models.resolve("preanswer", "sonnet", "haiku") == "haiku"
    assert role_models.resolve("preanswer", "sonnet", "haiku",
                               role_models.parse("preanswer=sonnet")) == "sonnet"
    from hoi4_harness.responder import default_session_factory

    system = tmp_path / "system.md"
    system.write_text("x", encoding="utf-8")
    s = default_session_factory("haiku", "sonnet", lambda m: None, tag="GER")(
        "preanswer", system, tmp_path, {"type": "object"}, None)
    assert s.max_turns == 1 and not s.tools and s.role == "preanswer"


def _run(tmp_path, rows):
    folder = tmp_path / "play-hai-vs-ger"
    (folder / "ger").mkdir(parents=True)
    (folder / "ger" / "timeline.jsonl").write_text("", encoding="utf-8")
    (folder / "ger" / "decisions.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    (folder / "session.json").write_text(json.dumps({"me": "HAI", "ais": ["GER"]}),
                                         encoding="utf-8")
    return rehearsal_grade.Run(folder)


def _grade(run):
    check = next(fn for ident, _t, fn in rehearsal_grade.CHECKS if ident == "#915")
    return check(run)


def test_915_the_grader_passes_a_run_where_the_llm_answered_half_the_events(tmp_path):
    def fired(ident, day, llm):
        return {"kind": "events", "event": ident, "date": day, "what": f"{ident}: option 1 taken",
                "llm": llm, "option": 1}
    rows = [fired("a.1", "1939-09-01", 1), fired("a.2", "1939-09-02", None),
            {"kind": "events", "what": "answered", "lane": "preanswer"}]
    got = _grade(_run(tmp_path / "x", rows))
    assert got.verdict == rehearsal_grade.PASS and "1 of 2" in got.evidence[0]
    rows[0]["llm"] = None
    assert _grade(_run(tmp_path / "y", rows)).verdict == rehearsal_grade.FAIL
    assert _grade(_run(tmp_path / "z", rows[2:])).verdict == rehearsal_grade.NOT_EXERCISED


def test_915_an_answer_still_in_the_live_queue_is_not_counted_as_standing(tmp_path, table):
    """B2: the channel was found five minutes after the load. GER_inner_circle.03 fired with the
    LLM's answer still queued and the game's AI took another option; it was counted as the
    LLM's, not followed. A queued answer stands only once its weights are posted."""
    desk, _, _, _ = _desk(tmp_path, [], [{"answers": [{"event": "ger.1", "option": 2},
                                                      {"event": "ger.2", "option": 1}]}])
    items = iter(["q1", "q2"])
    desk.routes["events"] = lambda order: SimpleNamespace(channel="queued", ok=True, text="queued",
                                                          item=next(items))
    desk.begin()
    desk.step()
    assert desk.answers == {} and desk.events_queued == {"ger.1": 2, "ger.2": 1}
    desk.feed([line("1939-09-02", "event|id=ger.1|opt=4|tag=GER")])
    row = [r for r in _rows(tmp_path) if r.get("event") == "ger.1"][-1]
    assert row["llm"] is None and row["queued"] == 2
    desk.settled("q2", SimpleNamespace(channel="live", ok=True))      # ger.2's weights went in
    assert desk.answers == {"ger.2": 1} and "ger.2" not in desk.events_queued
    desk.settled("q1", SimpleNamespace(channel="plan", ok=False, text="lost"))
    assert "ger.1" not in desk.answers and desk.events_queued == {}
    desk.feed([line("1939-09-03", "event|id=ger.2|opt=1|tag=GER")])
    counts = speed5.event_counts(_rows(tmp_path))
    assert counts["fired"] == 2 and counts["llm"] == 1


def test_915_the_question_says_an_option_with_a_trigger_must_be_one_the_country_can_take(tmp_path, table):
    """B2: news.289 (every option has a trigger) was answered with an option whose trigger
    failed for ENG and SOV, so the game's AI took another one, twice, with the weights in."""
    desk, _, bulk, _ = _desk(tmp_path, [])
    desk.begin()
    desk.step()
    assert "can be taken only while its trigger holds" in bulk[0]
