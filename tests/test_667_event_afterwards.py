"""#667: an event the game's AI answered with no answer standing gets one background desk
question, with the game running, that stores an answer for its next firing.

Rehearsal 10 S1: all 49 events that fired for GER were taken by the game's AI; the desk had
answered none of them.
"""

from __future__ import annotations

from test_477_full_llm_decisions import FakeEvents, line, make_desk


class Hold:
    def __init__(self):
        self.calls: list[str] = []

    def begin(self, why, early=False):
        self.calls.append("begin")
        return True

    def end(self):
        self.calls.append("end")

    def applying(self):
        self.calls.append("applying")

    def drop_early(self):
        self.calls.append("drop_early")


def _desk(tmp_path, answers):
    desk, asked, delivered = make_desk(tmp_path, answers, settings="all=game_ai,events=llm")
    desk.windows.events = FakeEvents()
    desk.clock_hold = Hold()
    return desk, asked, delivered


def test_667_an_event_the_ai_took_is_asked_for_its_next_firing_without_a_hold(tmp_path):
    desk, asked, delivered = _desk(tmp_path, [{"answers": [{"event": "x.1", "option": 2}]}])
    desk.feed([line("1939-09-02", "event|id=x.1|opt=1|tag=GER")])
    assert desk.pending() and desk.clock_hold.calls == []          # queued, nothing held
    assert desk.step()
    assert "## x.1 (fired just now; the game's AI took option 1)" in asked[0]
    assert delivered == [{"name": "answer_events", "arguments": {"events": {"x.1": 2}}}]
    assert desk.clock_hold.calls == []                             # asked with the game running
    assert desk.every_time["x.1"] == 2
    # its next firing: the stored answer stood, and it is posted again for the one after
    desk.feed([line("1939-10-02", "event|id=x.1|opt=2|tag=GER")])
    assert delivered[-1] == {"name": "answer_events", "arguments": {"events": {"x.1": 2}}}
    assert len(asked) == 1


def test_667_asked_once_per_event_id_not_once_per_firing(tmp_path):
    desk, asked, delivered = _desk(tmp_path, [None])               # no usable answer
    desk.feed([line("1939-09-02", "event|id=x.2|opt=1|tag=GER")])
    assert desk.step() and len(asked) == 1
    desk.feed([line("1939-09-09", "event|id=x.2|opt=1|tag=GER"),
               line("1939-09-10", "event|id=x.2|opt=2|tag=GER")])
    assert desk.pending() == [] and not desk.step() and len(asked) == 1


def test_667_hidden_unknown_and_other_countries_events_are_not_asked(tmp_path):
    desk, asked, _ = _desk(tmp_path, [])
    desk.feed([line("1939-09-02", "event|id=h.1|opt=1|tag=GER"),
               line("1939-09-02", "event|id=zz.9|opt=1|tag=GER"),
               line("1939-09-02", "event|id=x.1|opt=1|tag=ITA")])
    assert desk.pending() == []


def test_667_off_when_events_are_the_game_ais(tmp_path):
    desk, asked, _ = make_desk(tmp_path, [], settings="all=game_ai")
    desk.windows.events = FakeEvents()
    desk.feed([line("1939-09-02", "event|id=x.1|opt=1|tag=GER")])
    assert desk.pending() == []


def test_667_the_speed5_report_counts_events_by_who_answered():
    from hoi4_harness import speed5

    ai = "option 1 taken by the game's AI (no answer stood)"
    rows = [{"kind": "events", "event": "x.1", "what": f"x.1: {ai}", "llm": None},
            {"kind": "events", "what": "answered"},
            {"kind": "events", "event": "x.1", "what": "x.1: option 2 taken", "llm": 2, "followed": True},
            {"kind": "events", "event": "x.2", "what": f"x.2: {ai}", "llm": None}]
    got = speed5.event_counts(rows)
    assert got == {"fired": 3, "llm": 1, "followed": 1, "ai": 2, "repeat": 1, "repeat_llm": 1, "repeat_ai": 0}
    m = speed5.measure([], decisions=rows)
    assert m["events"]["fired"] == 3
