"""#481, rehearsal 9: the pause landed up to a game day after its trigger.

Measured on the scored run (timeline.jsonl against game.log): from the wake being seen to the game
standing took 714 ms at the median (2.6 s at the 90th percentile), and the game ran 12 to 22 game
hours a second at speed 5, so the 82 holds whose trigger line carries its own hour (a state
changing hands) landed 10 game hours late at the median and 40 at the 90th percentile. A hold
began with four round trips to the DLL and each waits for a frame.

``FramedGame`` is that game: every message the DLL takes costs one frame, during which a running
game goes on. The tests that pass here fail on the old order of things, and each says how."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import clock
from hoi4_harness.chat import log_hour
from hoi4_harness.clock import Clock, ClockHold, ClockRefused
from test_481_clock_hold import RATE, FakeGame, Timer, channel

#: Speed 5 in the rehearsal 9 game (1939 to 1941): game hours per second, the slow end.
SPEED5 = 15.0


class FramedGame(FakeGame):
    """Each recipe is taken on the next frame: ``frame_s`` of a running game passes first."""

    def __init__(self, frame_s=0.06, rate=SPEED5, **kw):
        super().__init__(speed=4, **kw)
        self.frame_s, self.rate = frame_s, rate

    def send(self, message):
        if not self.paused:
            self.hours += (self.rate if self.speed == 4 else RATE[self.speed]) * self.frame_s
        super().send(message)


def primed(game, tmp_path, name="ger-plan", **kw):
    """A hold on a clock whose DLL has already reported the clock once (every hold but the very
    first of a game)."""
    kw.setdefault("timer", Timer)
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    c.state()
    game.sent.clear()
    game.hours = 0.0
    return ClockHold(c, name, tmp_path / "clock", **kw)


# --- the pause is the first thing a hold does -----------------------------------------------------

def test_481_a_hold_posts_the_pause_before_it_reads_anything(tmp_path):
    game = FramedGame()
    h = primed(game, tmp_path)
    assert h.begin("took Katowice") and game.paused
    assert game.sent[0][0] == "pause"                              # not a state read
    assert game.sent[0][1] & clock.cmdchannel.FLAG_IF_RUNNING      # and only into a running game
    # one frame at speed 5: under one game hour
    assert game.hours <= 1.0
    h.end()
    assert not game.paused and game.speed == 4                     # the speed came from the ack


def test_481_negative_reading_first_costs_the_game_hours(tmp_path):
    """The order before: state, state, post. Same game, same frames."""
    game = FramedGame()
    h = primed(game, tmp_path)
    h.clock.reports = False                                        # the long way round
    assert h.begin("took Katowice") and game.paused
    assert [s[0] for s in game.sent[:3]] == ["state", "pause", "state"]
    assert game.hours > 1.0                                        # the hold landed late
    h.end()


def test_481_the_first_pause_of_a_game_still_reads_the_clock_first(tmp_path):
    """A DLL from before #481 ignores the only-if flag: nothing is posted through one that has
    not said what the clock is. And the answer is per game: a relaunch starts over."""
    game = FakeGame()
    pid = [1]
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None, game=lambda: pid[0])
    assert c.reports is False
    before, posted = c.pause_now()
    assert game.sent[0][0] == "state" and posted and not before.paused and c.reports
    c.resume()
    game.sent.clear()
    assert c.pause_now()[1] and game.sent[0][0] == "pause"         # now the short way
    c.resume()
    pid[0] = 2                                                     # another game process
    game.sent.clear()
    c.pause_now()
    assert game.sent[0][0] == "state"


def test_481_a_pause_into_a_paused_game_does_nothing_and_says_so(tmp_path):
    game = FakeGame(paused=True)
    h = primed(game, tmp_path)
    assert h.begin() and h.stopped is False
    assert game.posts() == []                                      # only-if-running: skipped
    assert not (tmp_path / "clock" / "state.json").exists()        # the game's own pause: no record
    h.end()
    assert game.paused                                             # and it is left paused


class LateAck(FakeGame):
    """``late = True``: the acks of the next command come only after ``arrive()`` (frames
    stalled longer than the clock waits). ``never = True``: that command is not taken at all."""
    late = never = False

    def __init__(self, **kw):
        super().__init__(**kw)
        self.kept, self.out = [], []

    def send(self, message):
        if self.never:
            self.never = False
            return
        super().send(message)

    def acks(self):
        got = super().acks()
        if self.late and got:
            self.late = False
            self.kept += got
            return []
        out, self.out = self.out + got, []
        return out

    def arrive(self):
        self.out, self.kept = self.kept, []


def record(tmp_path):
    path = tmp_path / "clock" / "state.json"
    return json.loads(path.read_text()) if path.exists() else None


def short_way(game, tmp_path, name="ger-plan", **kw):
    c = Clock(channel(game), clock.HARNESS, timeout=0.05, sleep=lambda s: None)
    c.state()
    return ClockHold(c, name, tmp_path / "clock", timer=Timer, **kw)


def test_481_a_pause_whose_ack_is_late_is_undone_once_the_ack_says_it_paused(tmp_path):
    game = LateAck(speed=4)
    h = short_way(game, tmp_path)
    game.late = True
    assert h.begin("wake") is False and game.paused                # the pause went out; its ack did not
    assert "ours" not in record(tmp_path) and record(tmp_path)["pending"] is not None
    assert h.sweep() is False and game.paused                      # nobody knows yet what it did
    assert h.begin("again") is False                               # and nothing is posted over it
    game.arrive()
    assert h.begin("the job's own begin")                          # it paused a running game: ours
    assert record(tmp_path)["ours"] is True and record(tmp_path)["speed"] == 5
    h.applying()
    assert not game.paused and game.speed == 0                     # the orders go out at speed 1
    h.end()
    assert not game.paused and game.speed == 4 and record(tmp_path) is None


def test_481_negative_a_late_ack_on_a_game_paused_by_itself_lifts_nothing(tmp_path):
    """Review of the first version: the record written before the post said "ours" whatever the
    post did, and the sweep then resumed a game that a person or its own load had paused."""
    game = LateAck(paused=True)
    h = short_way(game, tmp_path)
    game.late = True
    assert h.begin("wake") is False
    assert h.sweep() is False and game.paused
    game.arrive()
    assert h.sweep() is False and game.paused and record(tmp_path) is None   # the post did nothing
    assert h.begin() and h.stopped is False
    h.applying()
    h.end()
    assert game.paused                                             # left as it was found


def test_481_a_late_ack_in_one_process_does_not_let_another_lift_a_persons_pause(tmp_path):
    game = LateAck(paused=True)
    a = short_way(game, tmp_path, "ger-plan")
    b = short_way(game, tmp_path, "sov-plan")
    assert a.begin("a") and a.stopped is False
    game.late = True
    assert b.begin("b") is False
    a.end()
    assert game.paused                                             # b's record is not a's to act on
    game.arrive()
    assert b.sweep() is False and game.paused and record(tmp_path) is None


def test_481_a_pause_that_was_never_taken_leaves_no_record(tmp_path):
    now = [100.0]
    game = LateAck(speed=3)
    h = short_way(game, tmp_path, now=lambda: now[0])
    game.never = True
    assert h.begin("wake") is False and not game.paused
    assert h.begin("again") is False and record(tmp_path)["pending"] is not None
    now[0] += clock.PENDING_S + 1                                  # the game answers, that post never will
    assert h.begin("the next wake") and game.paused and record(tmp_path)["speed"] == 4
    h.end()
    assert not game.paused


def test_481_a_first_hold_that_cannot_read_the_clock_leaves_no_record(tmp_path):
    class Blind(FakeGame):
        blind = True

        def acks(self):
            out = super().acks()
            return [line.split("|paused=")[0] for line in out] if self.blind else out

    game = Blind(paused=True)                                      # the load pause, no game on screen
    c = Clock(channel(game), clock.HARNESS, timeout=0.05, sleep=lambda s: None)
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    assert h.begin("wake") is False and record(tmp_path) is None
    game.blind = False
    assert h.begin("wake")
    h.applying()
    h.end()
    assert game.paused                                             # the game's own pause, left


def test_481_a_pending_record_settles_when_the_channel_was_made_again(tmp_path):
    """Second review: same process, another channel object for the same game (the link dropped
    it for a moment). The record never settled, and every hold was refused for good."""
    now = [100.0]
    game = LateAck(speed=4)
    chan = [channel(game)]
    c = Clock(lambda: chan[0], clock.HARNESS, timeout=0.05, sleep=lambda s: None)
    c.state()
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer, now=lambda: now[0])
    game.late = True
    assert h.begin("wake") is False and game.paused
    chan[0] = channel(game)                                        # made again
    game.arrive()                                                  # the ack, to nobody
    assert h.begin("again") is False                               # not yet: PENDING_S
    now[0] += clock.PENDING_S + 1
    assert h.begin("the next wake") and record(tmp_path)["ours"] is True
    assert record(tmp_path)["speed"] == 5
    h.applying()
    h.end()
    assert not game.paused and game.speed == 4 and record(tmp_path) is None


def test_481_negative_a_remade_channel_on_a_game_that_runs_leaves_no_record(tmp_path):
    now = [100.0]
    game = LateAck(speed=4)
    chan = [channel(game)]
    c = Clock(lambda: chan[0], clock.HARNESS, timeout=0.05, sleep=lambda s: None)
    c.state()
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer, now=lambda: now[0])
    game.never = True                                              # the pause was never taken
    assert h.begin("wake") is False and not game.paused
    chan[0] = channel(game)
    now[0] += clock.PENDING_S + 1
    assert h.sweep() is False and record(tmp_path) is None and not game.paused


def test_481_a_pending_record_of_a_dead_process_is_taken_as_a_pause_of_ours(tmp_path):
    game = LateAck(speed=4)
    h = short_way(game, tmp_path, alive=lambda pid: False)
    game.late = True
    assert h.begin("wake") is False and game.paused
    row = record(tmp_path)
    (tmp_path / "clock" / "state.json").write_text(json.dumps({**row, "pid": 1}))   # its poster died
    assert h.begin("the next wake") and record(tmp_path)["speed"] == 5   # read off the ack, not None
    h.applying()
    assert game.speed == 0
    h.end()
    assert not game.paused and game.speed == 4


def test_481_a_dll_that_stops_reporting_is_not_trusted_again(tmp_path):
    class GoesBlind(FakeGame):
        blind = False

        def acks(self):
            out = super().acks()
            return [line.split("|paused=")[0] for line in out] if self.blind else out

    game = GoesBlind()
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    c.state()
    game.blind = True
    with pytest.raises(ClockRefused):
        c.pause_now()
    assert c.reports is False


# --- posted from the trigger ----------------------------------------------------------------------

def test_481_an_early_hold_is_taken_over_by_the_decision_it_was_for(tmp_path):
    Timer.made.clear()
    marks = []
    game = FramedGame()
    h = primed(game, tmp_path, mark=lambda kind, **f: marks.append(f))
    assert h.begin("took Katowice", early=True) and game.paused    # where the trigger is seen
    assert Timer.made[-1].seconds == clock.EARLY_S
    sent = len(game.sent)
    assert h.begin("took Katowice")                                # the plan job starts
    assert len(game.sent) == sent                                  # nothing more is posted
    assert Timer.made[-1].seconds == h.max_s and Timer.made[-2].cancelled
    h.end()                                                        # one end ends it: not nested
    assert not game.paused and not h.holding
    assert [m["step"] for m in marks] == ["begin", "adopt", "end"]
    assert marks[0]["early"] is True and marks[0]["post_ms"] <= marks[0]["held_ms"]


def test_481_negative_an_early_hold_nobody_takes_over_is_let_go(tmp_path):
    Timer.made.clear()
    said = []
    game = FramedGame()
    h = primed(game, tmp_path, log=said.append)
    h.begin("a trigger", early=True)
    assert game.paused
    Timer.made[-1].fn()                                            # EARLY_S later
    assert not game.paused and not h.holding and "no decision took it over" in said[-2]
    # and a dropped question lets it go at once
    h.begin("a question", early=True)
    h.drop_early()
    assert not game.paused and not h.holding
    h.begin("a decision")
    h.drop_early()                                                 # not early: left alone
    assert game.paused and h.holding
    h.end()


def test_481_a_trigger_seen_while_orders_go_out_keeps_the_clock_for_the_next_decision(tmp_path):
    marks = []
    game = FakeGame(speed=4)
    h = primed(game, tmp_path, mark=lambda kind, **f: marks.append(f["step"]))
    h.begin("first")
    h.applying()
    assert not game.paused and game.speed == 0                     # the orders get their ticks
    assert h.begin("second trigger", early=True)
    assert not game.paused                                         # they still do
    h.end()                                                        # the first decision is done
    assert game.paused and game.speed == 0 and h.holding           # never back to speed 5 in between
    assert game.run(1.0) == 0.0
    h.begin("second")                                              # the queued job takes it over
    h.applying()
    h.end()
    assert not game.paused and game.speed == 4 and not h.holding
    assert marks == ["begin", "apply", "carry", "adopt", "apply", "end"]


def test_481_negative_without_the_early_call_the_game_runs_between_two_decisions(tmp_path):
    game = FakeGame(speed=4)
    h = primed(game, tmp_path)
    h.begin("first")
    h.applying()
    h.end()
    assert not game.paused and game.speed == 4                     # speed 5 until the next begin
    assert game.run(0.413) > 3.0                                   # rehearsal 9's median gap


def test_481_a_carried_hold_that_is_not_ours_stays_the_games_own_pause(tmp_path):
    game = FakeGame(paused=True)
    h = primed(game, tmp_path)
    h.begin("first")
    h.begin("second", early=True)
    h.end()
    assert h.holding and game.paused and game.posts() == []
    h.begin("second")
    h.end()
    assert game.paused and not h.holding                           # left as it was found


# --- the responder ---------------------------------------------------------------------------------

class Order:
    """A ClockHold stand-in that writes down what was called, in order."""

    def __init__(self, into):
        self.into, self.mark_fn, self.holding, self.mode = into, None, False, "pause"

    def begin(self, why="", *, early=False):
        self.into.append("early" if early else "begin")
        self.holding = True
        return True

    def applying(self):
        self.into.append("applying")

    def end(self):
        self.into.append("end")
        self.holding = False

    def sweep(self):
        return False

    def close(self):
        pass


def _alert(text="took 1 state from POL: Katowice (762)"):
    from hoi4_harness import alerts

    return alerts.Alert("control", alerts.WAKE, "GER", text, "1939-09-09", key="ctl|POL|GER|762")


def test_481_the_fast_path_holds_the_clock_before_it_marks_or_queues(tmp_path, monkeypatch):
    from test_baked_chat import World

    order: list[str] = []
    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV", clock_hold=Order(order))
    real_mark, real_queue = sov.mark, sov.queue_plan
    monkeypatch.setattr(sov, "mark",
                        lambda kind, **f: (order.append(f"mark:{kind}"), real_mark(kind, **f))[1])
    monkeypatch.setattr(sov, "queue_plan", lambda *a, **kw: (order.append("queue"), real_queue(*a, **kw))[1])
    sov.fast_wake([_alert()])
    assert order[0] == "early" and order.index("early") < order.index("queue")
    assert "mark:wake" in order[1:]
    order.clear()
    sov.run_pending_job()
    assert order[0] == "begin" and order[-1] == "end"              # the job's own begin takes it over


def test_481_the_tick_path_holds_the_clock_before_it_marks_too(tmp_path, monkeypatch):
    from test_baked_chat import World

    order: list[str] = []
    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV", clock_hold=Order(order))
    real_mark = sov.mark
    monkeypatch.setattr(sov, "mark",
                        lambda kind, **f: (order.append(f"mark:{kind}"), real_mark(kind, **f))[1])
    monkeypatch.setattr(sov.debounce, "wake", lambda found, level: [_alert()])
    assert sov.tick()["woke"]
    assert "early" in order and order.index("early") < order.index("mark:wake")


def test_481_the_wake_row_carries_the_hour_before_the_pause_not_the_holds(tmp_path, monkeypatch):
    """Review: the wake row was written after the game stood, so its hour was the hold's and a
    late landing read as none. The hour is read before the pause is posted."""
    from hoi4_harness.responder import TIMELINE_FILE
    from test_baked_chat import World

    log = _game_log(tmp_path / "logs" / "game.log", "1939.09.09.18")
    news = SimpleNamespace(path=log, date="1939-09-09", month=None, lines=[], read=lambda: [])

    class Slow(Order):
        def begin(self, why="", *, early=False):                   # the game ran two hours on
            _game_log(log, "1939.09.09.18", "1939.09.09.20")
            return super().begin(why, early=early)

    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV", news=news, clock_hold=Slow([]))
    sov.fast_wake([_alert()])
    rows = [json.loads(line) for line in (sov.run_dir / TIMELINE_FILE).read_text().splitlines()]
    assert next(r for r in rows if r["kind"] == "wake")["hour"] == "1939.09.09.18"


def test_481_negative_an_alert_that_wakes_nobody_holds_nothing(tmp_path, monkeypatch):
    from hoi4_harness import alerts
    from test_baked_chat import World

    order: list[str] = []
    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV", clock_hold=Order(order))
    sov.fast_wake([alerts.Alert("note", alerts.WAKE - 1, "GER", "a note", "1939-09-09")])
    assert order == []
    none = w.responder("SOV")                                      # and with no hold: as before
    none.fast_wake([_alert()])


def _game_log(path, *stamps):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"[10:35:06][{s}]: LLMB|v5|mb|b|tag=GER\n" for s in stamps), encoding="utf-8")
    return path


def test_481_the_log_hour_is_the_newest_stamp(tmp_path):
    log = _game_log(tmp_path / "game.log", "1939.09.09.18", "1939.09.09.19")
    assert log_hour(log) == "1939.09.09.19"
    assert log_hour(tmp_path / "none.log") is None
    (tmp_path / "plain.log").write_text("no stamps here\n", encoding="utf-8")
    assert log_hour(tmp_path / "plain.log") is None


def test_481_plan_start_and_decided_carry_the_hour_the_game_stands_at(tmp_path, monkeypatch):
    """Rehearsal 9: the rows' ``date`` is the last tick's, and differed between plan_start and
    decided in 12 of 19 cycles of a game that stood still. ``hour`` is the log's own stamp."""
    from hoi4_harness.responder import TIMELINE_FILE, Job
    from test_baked_chat import World

    log = _game_log(tmp_path / "logs" / "game.log", "1939.09.09.19")
    news = SimpleNamespace(path=log, date="1939-09-07", month=None, lines=[], read=lambda: [])
    w = World(tmp_path, monkeypatch)

    def plan(text, session, **_):
        news.date = "1939-09-09"                                   # a tick caught up meanwhile
        return {"rules": [], "summary": "hold", "messages": []}

    sov = w.responder("SOV", plan=plan, news=news, clock_hold=Order([]))
    sov.plan_job(Job(reasons=["took Katowice"]))
    rows = [json.loads(line) for line in (sov.run_dir / TIMELINE_FILE).read_text().splitlines()]
    start = next(r for r in rows if r["kind"] == "plan_start")
    decided = next(r for r in rows if r["kind"] == "decided")
    assert start["hour"] == decided["hour"] == "1939.09.09.19"
    assert start["date"] != decided["date"]                        # the negative: what was compared
    assert "Planning turn for SOV (1939-09-09)" in sov.plan_session.prompts[0]   # not the tick's 09-07
    sov.mark("looks", role="chat")                                 # other rows are left as they were
    assert "hour" not in json.loads((sov.run_dir / TIMELINE_FILE).read_text().splitlines()[-1])


def test_481_a_held_job_waits_for_the_log_to_stand_before_it_reads_the_hour(tmp_path, monkeypatch):
    from hoi4_harness import responder as responder_mod
    from test_baked_chat import World

    log = _game_log(tmp_path / "logs" / "game.log", "1939.09.09.17")
    news = SimpleNamespace(path=log, date="1939-09-07", month=None, lines=[], read=lambda: [])
    w = World(tmp_path, monkeypatch)
    hold = Order([])
    sov = w.responder("SOV", news=news, clock_hold=hold)
    late = iter(["1939.09.09.18", "1939.09.09.19"])                # the log trails the paused game

    def sleep(_s):
        stamp = next(late, None)
        if stamp:
            with log.open("a", encoding="utf-8") as handle:
                handle.write(f"[10:35:06][{stamp}]: LLMB|v5|mb|b|tag=GER\n")

    monkeypatch.setattr(responder_mod.time, "sleep", sleep)
    hold.holding = True
    assert sov._hold_hour() == "1939.09.09.19"
    hold.holding = False                                           # negative: no hold, no wait
    _game_log(log, "1939.09.09.17")
    late = iter(["1939.09.09.18"])
    assert sov._hold_hour() == "1939.09.09.17"


# --- the decision desk ------------------------------------------------------------------------------

def test_481_the_desk_holds_the_clock_where_the_question_arises(tmp_path):
    from test_477_full_llm_decisions import line, make_desk

    order: list[str] = []
    desk, _asked, _delivered = make_desk(tmp_path, [{"focus": "c", "why": "x"}],
                                         settings="all=game_ai,focus=llm")
    desk.clock_hold = Order(order)
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])          # the trigger line
    assert order == ["early"]                                      # before the question's turn comes
    assert desk.step() is True
    assert order[:2] == ["early", "begin"] and order[-1] == "end"


def test_481_negative_a_question_the_budget_keeps_waiting_does_not_hold_the_game(tmp_path):
    from test_477_full_llm_decisions import line, make_desk

    game = FakeGame(speed=4)
    desk, _asked, _delivered = make_desk(tmp_path, [{"focus": "c", "why": "x"}],
                                         settings="all=game_ai,focus=llm")
    desk.clock_hold = primed(game, tmp_path, "ger-desk")
    desk.calls_per_hour = 0
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    assert not game.paused and not desk.clock_hold.holding
    # and one held early whose question is gone is let go by the next step
    desk.clock_hold.begin("decision: focus", early=True)
    assert game.paused
    assert desk.step() is False
    assert not game.paused and not desk.clock_hold.holding


def test_481_the_desk_keeps_the_clock_between_two_questions_that_wait(tmp_path):
    from test_477_full_llm_decisions import line, make_desk

    game = FakeGame(speed=4)
    desk, _asked, _delivered = make_desk(tmp_path, [{"focus": "c", "why": "x"}, {"focus": "d", "why": "y"}],
                                         settings="all=game_ai,focus=llm")
    desk.clock_hold = primed(game, tmp_path, "ger-desk")
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    desk._put("production", "production", "DECISION: production.", lambda answer: [])
    assert desk.step() is True
    assert game.paused and desk.clock_hold.holding                 # kept for the question that waits
    assert desk.step() is True
    assert not game.paused and not desk.clock_hold.holding and game.speed == 4


# --- what a hold does before its post (rig session of 25 Dec: 200 ms at the median in the responder,
# --- 25 to 44 ms from an idle process; a file read next to two busy threads took 140 to 250 ms) ----

class Counted(FakeGame):
    asked = 0

    def signatures_matched(self):
        self.asked += 1
        return super().signatures_matched()


def test_481_a_hold_asks_whether_the_dll_is_ready_once_before_its_post(tmp_path):
    game = Counted()
    pids = []
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None, game=lambda: pids.append(1) or 7)
    c.state()
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    game.asked, before = 0, None

    real_send = game.send

    def send(message):
        nonlocal before
        if before is None:
            before = game.asked
        real_send(message)

    game.send = send
    assert h.begin("took Katowice")
    # the hold's own check, and the channel's own before it sends: not a second why_not() as well
    assert before == 2
    h.end()


def test_481_negative_a_stale_ready_answer_is_not_used(tmp_path, monkeypatch):
    """The answer stands for one post, and only while it is fresh: a DLL gone in between refuses."""
    game = FakeGame()
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    c.state()
    assert c.why_not() is None
    game.matched = False
    c._ready()                                                     # the fresh answer, used once
    with pytest.raises(ClockRefused):
        c._ready()                                                 # asked again: not ready
    game.matched = True
    assert c.why_not() is None
    monkeypatch.setattr(clock, "CHECK_GOOD_S", -1.0)               # too old
    game.matched = False
    with pytest.raises(ClockRefused):
        c._ready()


def test_481_the_dll_log_is_read_from_where_the_last_read_ended(tmp_path):
    from hoi4_harness.cmdchannel import DllLog

    path = tmp_path / "llmb_cmd.log"
    path.write_text("an earlier game: ready: signatures matched; pipe llmb-cmd-7\n", encoding="utf-8")
    log = DllLog(path, pid=7)
    assert log.signatures_matched() is None and log.recipe_version() == 2      # the old line is not ours
    with path.open("a", encoding="utf-8") as fh:
        fh.write("llmb_cmd recipe v3 (pid 7)\nready: signatures matched; pipe llmb-cmd-7")   # no newline yet
    assert log.signatures_matched() is True and log.recipe_version() == 3
    with path.open("a", encoding="utf-8") as fh:
        fh.write("\n" + "LLMB|v5|dll|ack|seq=1|posted=1\n" * 5000)
    assert log.signatures_matched() is True
    size = path.stat().st_size
    assert log._scanned == size                                    # all of it judged, once
    reads = []
    real_open = open

    def counting_open(file, *a, **kw):
        fh = real_open(file, *a, **kw)
        # builtins.open is process-wide: a thread another test left running reads its own files
        # through it too, and those reads are not this log's (#596). Count this log's reads only.
        if not isinstance(file, (str, os.PathLike)) or Path(file) != path:
            return fh
        real_read = fh.read
        fh.read = lambda *x: reads.append(len(out := real_read(*x))) or out
        return fh

    import builtins

    builtins.open = counting_open
    try:
        assert log.signatures_matched() is True and log.recipe_version() == 3
    finally:
        builtins.open = real_open
    assert reads == [0, 0]                                         # nothing new: nothing read
    # the verdicts still follow the log: another copy standing down changes nothing, a refusal does
    with path.open("a", encoding="utf-8") as fh:
        fh.write("already loaded (pid 7)\n")
    assert log.signatures_matched() is True
    with path.open("a", encoding="utf-8") as fh:
        fh.write("signatures did not match; doing nothing (pid 7)\n")
    assert log.signatures_matched() is False
    assert DllLog(tmp_path / "none.log", pid=7).signatures_matched() is None


def test_481_a_process_that_pauses_switches_threads_quickly():
    import sys

    was = sys.getswitchinterval()
    try:
        sys.setswitchinterval(0.005)
        assert clock.quick_threads() == pytest.approx(clock.SWITCH_S)
        sys.setswitchinterval(0.0001)
        assert clock.quick_threads() == pytest.approx(0.0001)      # never lengthened
    finally:
        sys.setswitchinterval(was)


def test_481_the_begin_row_says_what_came_before_the_post(tmp_path):
    marks = []
    game = FramedGame()
    h = primed(game, tmp_path, mark=lambda kind, **f: marks.append(f))
    assert h.begin("took Katowice")
    assert 0 <= marks[0]["pre_ms"] <= marks[0]["post_ms"] <= marks[0]["held_ms"]
    h.end()


# --- gaps the review's mutants found --------------------------------------------------------------

def test_481_a_kept_hold_whose_decision_never_comes_is_let_go_and_not_kept_again(tmp_path):
    Timer.made.clear()
    game = FakeGame(speed=4)
    h = primed(game, tmp_path)
    h.begin("first")
    h.applying()
    h.begin("second trigger", early=True)
    h.end()                                                        # kept for the queued decision
    assert game.paused and h.holding
    assert Timer.made[-1].seconds == clock.EARLY_S and not Timer.made[-1].cancelled
    h.begin("a third trigger", early=True)                         # early over early: no carry
    Timer.made[-1].fn()                                            # nobody took it over
    assert not h.holding and not game.paused and game.speed == 4


def test_481_a_hold_closed_while_another_decision_waits_lets_the_clock_go(tmp_path):
    game = FakeGame(speed=4)
    h = primed(game, tmp_path)
    h.begin("first")
    h.begin("second trigger", early=True)                          # noted as queued
    h.close()                                                      # the process is ending
    assert not h.holding and not game.paused


def test_481_negative_the_watchdog_of_a_decision_with_one_queued_does_not_keep_the_clock(tmp_path):
    Timer.made.clear()
    game = FakeGame(speed=4)
    h = primed(game, tmp_path)
    h.begin("first")
    h.begin("second trigger", early=True)
    Timer.made[-1].fn()                                            # the decision ran MAX_HOLD_S
    assert not h.holding and not game.paused                       # let go, not carried over


def test_481_the_dll_log_starts_over_when_it_is_another_log(tmp_path):
    from hoi4_harness.cmdchannel import DllLog

    path = tmp_path / "llmb_cmd.log"
    path.write_text("", encoding="utf-8")
    log = DllLog(path, pid=7)
    path.write_text("ready: signatures matched; pipe llmb-cmd-7\n" + "x" * 200 + "\n", encoding="utf-8")
    assert log.signatures_matched() is True
    path.write_text("signatures did not match; doing nothing (pid 7)\n", encoding="utf-8")   # shorter
    assert log.signatures_matched() is False
    path.write_text("ready: signatures matched; pipe llmb-cmd-7\n", encoding="utf-8")
    assert log.signatures_matched() is True
    log.start = log.pos = path.stat().st_size                      # WindowsTransport.fresh()
    assert log.signatures_matched() is None                        # only what comes from now on


def test_481_a_responder_that_pauses_sets_the_switch_interval(tmp_path, monkeypatch):
    from hoi4_harness import cli
    from test_481_clock_hold import _baked_args

    called = []
    monkeypatch.setattr(clock, "quick_threads", lambda: called.append(1))
    cli._clock_setup(_baked_args(tmp_path, clock_hold="pause"), "GER", None, tmp_path, tmp_path, print)
    assert called == [1]
    cli._clock_setup(_baked_args(tmp_path, clock_hold="slow"), "GER", None, tmp_path, tmp_path, print)
    assert called == [1]                                           # only where the hold is a pause
