"""#827: a responder restart kept none of the event answers it had stored.

Livechecks session A: the responders were restarted three times (a watch restart and the
switch to the commander profile). Each restart forgot ``answers`` and ``every_time``, so the
next firing of an answered event was recorded as "taken by the game's AI (no answer stood)"
while the mod's steer rows still held the LLM's answer, and the question was asked again.
"""

from __future__ import annotations

from test_477_full_llm_decisions import FakeEvents, _rows, line, make_desk
from test_667_event_afterwards import Hold


def _desk(tmp_path, answers):
    desk, asked, delivered = make_desk(tmp_path, answers, settings="all=game_ai,events=llm")
    desk.windows.events = FakeEvents()
    desk.clock_hold = Hold()
    return desk, asked, delivered


def test_827_a_restarted_responder_keeps_the_answers_it_stored(tmp_path):
    first, asked, _ = _desk(tmp_path, [{"answers": [{"event": "x.1", "option": 2}]}])
    first.feed([line("1939-09-02", "event|id=x.1|opt=1|tag=GER")])
    assert first.step() and first.every_time == {"x.1": 2}

    again, asked_again, delivered = _desk(tmp_path, [])            # the restart
    assert again.every_time == {"x.1": 2} and again.answers.get("x.1") == 2
    again.feed([line("1939-10-02", "event|id=x.1|opt=2|tag=GER")])
    last = [r for r in _rows(tmp_path) if "event" in r][-1]
    assert last["event"] == "x.1" and last["llm"] == 2 and last["followed"] is True
    assert asked_again == []                                       # not asked again
    assert delivered[-1] == {"name": "answer_events", "arguments": {"events": {"x.1": 2}}}


def test_827_a_restart_does_not_ask_again_about_an_event_already_asked(tmp_path):
    first, asked, _ = _desk(tmp_path, [None])                       # no usable answer
    first.feed([line("1939-09-02", "event|id=x.2|opt=1|tag=GER")])
    assert first.step() and len(asked) == 1
    again, asked_again, _ = _desk(tmp_path, [])
    again.feed([line("1939-09-09", "event|id=x.2|opt=1|tag=GER")])
    assert again.pending() == [] and asked_again == []


def test_827_a_save_loaded_while_no_responder_ran_drops_the_kept_answers(tmp_path):
    first, _, _ = _desk(tmp_path, [{"answers": [{"event": "x.1", "option": 2}]}])
    first.feed([line("1940-03-02", "event|id=x.1|opt=1|tag=GER")])
    assert first.step() and first.every_time == {"x.1": 2}
    again, _, _ = _desk(tmp_path, [])
    again.feed([line("1939-09-01", "focus|tag=ITA|id=q")])          # an earlier date: a load
    assert again.every_time == {} and again.answers == {}


# --- (b) one firing counted once; single-option events are not counted ----------------------


class OneOption:
    def __init__(self):
        from types import SimpleNamespace

        def opt(n):
            return SimpleNamespace(n=n, whole="", script="", name=None)
        two = [opt(1), opt(2)]
        self.catalog = {"news.289": SimpleNamespace(id="news.289", hidden=False, options=two),
                        "ace_promoted.1": SimpleNamespace(id="ace_promoted.1", hidden=False,
                                                          options=[opt(1)])}

    def view(self, ident, known=None):
        return {"id": ident}


def test_827_one_firing_that_logs_several_options_is_recorded_once(tmp_path):
    desk, _, _ = _desk(tmp_path, [])
    desk.windows.events = OneOption()
    desk.feed([line("1939-10-22", "event|id=news.289|opt=1|tag=GER"),
               line("1939-10-22", "event|id=news.289|opt=3|tag=GER"),
               line("1939-10-22", "event|id=news.289|opt=4|tag=GER")])
    taken = [r for r in _rows(tmp_path) if r.get("event") == "news.289"]
    assert len(taken) == 1 and taken[0]["option"] == 1


def test_827_speed5_leaves_out_single_option_events_and_counts_a_firing_once(tmp_path):
    from hoi4_harness import speed5

    desk, _, _ = _desk(tmp_path, [])
    desk.windows.events = OneOption()
    for day in ("1939-10-01", "1939-11-01", "1939-12-01"):
        desk.feed([line(day, "event|id=ace_promoted.1|opt=1|tag=GER")])
    rows = _rows(tmp_path)
    assert all(r.get("choice") is False for r in rows if r.get("event") == "ace_promoted.1")
    ai = "option 1 taken by the game's AI (no answer stood)"
    old_log = [{"kind": "events", "event": "news.289", "date": "1939-10-22", "what": ai, "llm": None},
               {"kind": "events", "event": "news.289", "date": "1939-10-22", "what": ai, "llm": None},
               {"kind": "events", "event": "news.289", "date": "1940-02-04", "what": ai, "llm": None}]
    got = speed5.event_counts(rows + old_log)
    assert got["fired"] == 2 and got["repeat"] == 1 and got["ai"] == 2


# --- (c) the command route's give-up row says the mod's answers stand ---------------------------


def test_827_the_command_routes_give_up_row_says_the_answers_stand(tmp_path):
    from test_502_event_diplomacy_commands import Game, answer, events

    game = Game(tmp_path)
    r = events(game, unproven=False)
    r(answer(x__1=2))
    r.player = "GER"
    assert r.retry() == []
    assert r.unsettled and r.unsettled[0][0] == "given up"
    assert "the answers stand through the mod's route" in r.unsettled[0][1]
