"""#545: live sight while the harness holds the game clock.

Rehearsal 9 (12-25): the clock was held about 86% of the wall time, so a person's question nearly
always found the game paused. The mailbox runs on the game's hourly pulse, the look was refused
with ``game paused``, the turn's prompt carried ``no live answer (not live)`` and the reply was
"I don't know" about Minsk and about Hessen, which the save of that month answered for.

Two things are tested here, each with the old behaviour as its control:

* a look that asks for it lets the held game run for the hours it needs (``clock.ClockPeek``),
  on the fake game's real mailbox: the channel says ``game paused`` until it sees the clock move;
* a look that still cannot be answered live is answered from the newest save, for every state
  asked, with that save's date, and the turn's prompt says so: never silently nothing."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import clock, memchannel, prelook, world_sight
from hoi4_harness.clock import Clock, ClockHold, ClockPeek
from test_481_clock_hold import FakeGame as ClockGame
from test_481_clock_hold import Timer, channel
from test_496_live_sight import Index, make_game


class Wired(ClockGame):
    """The DLL's side of a fake mailbox game: its pause flag is that game's."""

    def __init__(self, mem_game, **kw):
        self.mem_game = mem_game
        super().__init__(**kw)

    @property
    def paused(self):
        return self.mem_game.paused

    @paused.setter
    def paused(self, value):
        self.mem_game.paused = bool(value)


def held_game(tmp_path, **peek_kw):
    """A game the harness holds paused for a plan job, long enough for the channel to know it."""
    g, s = make_game(tmp_path)
    dll = Wired(g, speed=4)
    c = Clock(channel(dll), clock.HARNESS, sleep=lambda sec: None)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    assert hold.begin("took Katowice") and g.paused
    sleep = g.sleeper()

    def wait(seconds):
        sleep(seconds)
        s.poll()                                                   # the session's poll thread

    for _ in range(int(memchannel.PAUSE_S / 0.5) + 4):
        wait(0.5)
    assert s.status("GER") == "game paused"

    def post(name, args, timeout_s):
        return s.post("GER", name, args, timeout_s=timeout_s)

    sight = world_sight.LiveSight("GER", post, s.channels["GER"].sight, index=Index(),
                                  why_not=lambda: None if s.ready("GER") else
                                  f"the live channel is not ready: {s.status('GER')}",
                                  clock=lambda: g.t + 1000.0, sleep=wait, monotonic=g.clock())
    sight.peek = ClockPeek(c, "ger-peek", tmp_path / "clock", timer=Timer, **peek_kw)
    return SimpleNamespace(g=g, s=s, dll=dll, clock=c, hold=hold, sight=sight)


SAVE = {206: {"view": "state", "state": 206, "name": "Minsk", "owner": "SOV", "held_by": "SOV",
              "own": [], "enemy_seen": [{}, {}], "save_date": "1940.06.01"},
        207: {"view": "state", "state": 207, "name": "Vitebsk", "owner": "SOV", "held_by": "you",
              "own": [{}], "enemy_seen": [], "save_date": "1940.06.01"}}


def save_screen(view, ident):
    if view == "state" and int(ident) in SAVE:
        return dict(SAVE[int(ident)])
    if view == "country":
        return {"view": "country", "tag": ident, "divisions_seen": 12, "save_date": "1940.06.01"}
    return {"view": view, "state": int(ident), "held_by": "?", "save_date": "1940.06.01"}


# --- a look lets the held game run for the hours it needs -----------------------------------------

def test_545_a_look_under_a_held_clock_is_answered_live_and_the_game_stands_again(tmp_path):
    w = held_game(tmp_path)
    hour = w.g.vm.hour
    out = w.sight.look("Minsk", fallback=save_screen, peek=True)
    assert out.get("live", True) is not False and out["source"].startswith("live query")
    assert out["states"][0]["controller"] == "SOV" and "game hour" in out["as_of"]
    assert w.g.paused and w.dll.speed == 0                         # paused again, at the slowest speed
    assert 1 <= w.g.vm.hour - hour <= 4                            # what the look cost in game time
    assert w.sight.peeks == 1
    w.hold.end()                                                   # the decision ends as before
    assert not w.g.paused and w.dll.speed == 4


def test_545_negative_without_the_peek_the_same_look_is_not_live(tmp_path):
    w = held_game(tmp_path)
    hour = w.g.vm.hour
    out = w.sight.look("Minsk", fallback=save_screen)              # the watch list's kind of look
    assert out["live"] is False and "game paused" in out["why"]
    assert w.g.vm.hour == hour and w.g.paused                      # and no game time was spent
    assert w.dll.posts() == [("pause", clock.cmdchannel.FLAG_IF_RUNNING, 1)]   # the hold's own only


def test_545_a_look_that_cannot_be_live_says_what_it_is_as_of(tmp_path):
    w = held_game(tmp_path, budget_s=0.0)                          # the peeks' game time is used up
    out = w.sight.look("Minsk, Vitebsk", fallback=save_screen, peek=True)
    assert out["live"] is False
    assert "game paused" in out["why"] and "have used the 0 s of game time" in out["why"]
    assert out["as_of"] == "the save of 1940.06.01 (not live)"
    assert [sc["state"] for sc in out["screens"]] == [206, 207]    # every state asked, not the first
    assert w.g.paused and w.sight.peeks == 0
    # and with no save either, the answer still says what it is: nothing
    bare = w.sight.look("Minsk", peek=True)
    assert bare["live"] is False and bare["as_of"].startswith("nothing")


def test_545_several_looks_of_one_turn_share_one_peek(tmp_path):
    marks = []
    w = held_game(tmp_path)
    w.sight.peek.mark_fn = lambda kind, **f: marks.append(f["step"])
    looks = prelook.TurnLooks(w.sight, "GER", index=Index(), fallback=save_screen)
    looks.before(["who holds minsk, and how is SOV doing?"])
    assert [look.live for look in looks.looks] == [True, True]
    assert marks == ["peek", "peek_end"]                           # one resume, one pause
    assert w.g.paused
    assert "Minsk (state 206): controlled by SOV" in looks.prompt() and "NOT LIVE" not in looks.prompt()


def test_545_a_turn_whose_peek_ran_out_does_not_open_another(tmp_path):
    """Rig, 25 Dec: the watchdog shut a turn's peek, every later look of that turn opened its own,
    and one question cost 45 game hours. The rest of the turn is answered from the save."""
    Timer.made.clear()
    marks = []
    w = held_game(tmp_path)
    w.sight.peek.mark_fn = lambda kind, **f: marks.append(f["step"])
    with w.sight.peeking("chat") as opened:
        assert opened
        first = w.sight.look("Minsk", fallback=save_screen, peek=True)
        assert first["source"].startswith("live query")
        Timer.made[-1].fn()                                        # the peek's watchdog: time is up
        assert w.g.paused
        hour = w.g.vm.hour
        second = w.sight.look("Vitebsk", fallback=save_screen, peek=True)
    assert second["live"] is False and second["as_of"] == "the save of 1940.06.01 (not live)"
    assert "had used the game time one peek may" in second["why"]
    assert w.g.vm.hour == hour and w.g.paused                      # no second run of the clock
    assert marks == ["peek", "peek_end"] and w.sight.peeks == 1


def test_545_negative_outside_a_turn_each_look_opens_its_own_peek(tmp_path):
    w = held_game(tmp_path)
    assert w.sight.look("Minsk", fallback=save_screen, peek=True)["source"].startswith("live query")
    assert w.sight.look("Vitebsk", fallback=save_screen, peek=True)["source"].startswith("live query")
    assert w.sight.peeks == 2 and w.g.paused


# --- the peek itself --------------------------------------------------------------------------------

def peek_on(game, tmp_path, **kw):
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    kw.setdefault("timer", Timer)
    return c, ClockPeek(c, "ger-peek", tmp_path / "clock", **kw)


def test_545_a_peek_only_runs_a_game_this_session_holds_paused(tmp_path):
    game = ClockGame(paused=True, speed=3)                         # the game's own pause
    c, peek = peek_on(game, tmp_path)
    assert peek.open() is False and game.posts() == [] and peek.refused == ""
    game.paused = False                                            # a game that runs
    assert peek.open() is False and game.posts() == []
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    hold.begin()
    hold.applying()                                                # orders going out: it runs already
    sent = len(game.posts())
    assert peek.open() is False and len(game.posts()) == sent
    hold.end()
    theirs = Clock(channel(game), clock.PLAYER)                    # a person's clock
    assert ClockPeek(theirs, "ger-peek", tmp_path / "clock", timer=Timer).open() is False


def test_545_a_peek_runs_at_its_own_speed_and_hands_the_clock_back(tmp_path):
    game = ClockGame(speed=4)
    c, peek = peek_on(game, tmp_path)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    hold.begin()
    # speed 3: the mod runs one mailbox op a game hour, 2 s an op at speed 1 (rig: a chat turn's
    # three looks took 29 s there and 0.95 s at speed 3)
    assert peek.open("look states") and not game.paused and game.speed == clock.PEEK_SPEED - 1 == 2
    assert peek.open() and peek._open == 2                         # a second look inside the first
    peek.shut()
    assert not game.paused
    peek.shut()
    assert game.paused and game.speed == 0                         # paused again, at the hold's speed 1
    hold.applying()
    hold.end()
    assert not game.paused and game.speed == 4                     # the speed the hold found


def test_545_a_hold_that_ends_under_a_peek_leaves_the_clock_to_it(tmp_path):
    game = ClockGame(speed=4)
    c, peek = peek_on(game, tmp_path)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    hold.begin()
    peek.open()
    hold.end()                                                     # decided meanwhile, nothing to deliver
    assert not game.paused and game.speed == 2                     # the look still gets its hours
    peek.shut()
    assert not game.paused and game.speed == 4                     # and then the game runs as found
    assert not (tmp_path / "clock" / "state.json").exists()


def test_545_a_decision_that_begins_under_a_peek_does_not_starve_the_look(tmp_path):
    game = ClockGame(speed=4)
    c, peek = peek_on(game, tmp_path)
    plan = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    desk = ClockHold(c, "ger-desk", tmp_path / "clock", timer=Timer)
    plan.begin()
    peek.open()
    desk.begin()
    assert game.paused                                             # the new decision's pause
    peek.keep()
    assert not game.paused                                         # the look goes on
    peek.shut()
    assert game.paused
    desk.end()
    plan.end()
    assert not game.paused and game.speed == 4


def test_545_a_peek_left_open_is_shut_by_its_watchdog_and_the_budget_is_kept(tmp_path):
    Timer.made.clear()
    game = ClockGame(speed=4)
    now = [0.0]
    c, peek = peek_on(game, tmp_path, mono=lambda: now[0], budget_s=20.0, window_s=300.0, turn_s=60.0)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    hold.begin()
    assert peek.open()
    assert Timer.made[-1].seconds == clock.PEEK_MAX_S
    now[0] = 12.0
    Timer.made[-1].fn()                                            # nobody shut it
    assert game.paused and peek._open == 0 and peek.left_s() == pytest.approx(8.0)
    assert peek.open()
    now[0] = 21.0
    peek.shut()
    assert peek.open() is False and "have used the 20 s" in peek.refused and game.paused
    now[0] = 400.0                                                 # the window moved on
    assert peek.open()
    peek.close()
    assert game.paused


# --- what the review of the first version found ------------------------------------------------------

class LosesAcks(ClockGame):
    """``lose = "resume"`` / ``"pause"``: the ack of the next such command does not come (the
    command itself lands)."""
    lose = ""

    def send(self, message):
        n = len(self.sent)
        super().send(message)
        last = self.sent[n] if len(self.sent) > n else None
        if last and last[0] == "pause" and self.lose == ("pause" if last[2] else "resume"):
            self.lose = ""
            self._acks.pop()


def quick_peek(game, tmp_path, **kw):
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None, timeout=0.05, settle_s=0.05)
    c.state()
    kw.setdefault("timer", Timer)
    hold = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    return c, hold, ClockPeek(c, "ger-peek", tmp_path / "clock", **kw)


def test_545_a_peek_that_fails_to_open_after_its_command_went_out_hands_the_clock_back(tmp_path):
    """Review: the resume landed, its ack did not, and the game ran at speed 3 under the hold
    until the hold ended."""
    game = LosesAcks(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    game.lose = "resume"
    assert peek.open("look") is False and "could not be run" in peek.refused
    assert game.paused and game.speed == 0                         # paused again, at the hold's speed
    assert not (tmp_path / "clock" / "ger-peek.hold").exists()
    hold.applying()
    assert not game.paused and game.speed == 0                     # the orders go out at speed 1
    hold.end()
    assert game.speed == 4


def test_545_a_hand_back_that_fails_is_tried_again(tmp_path):
    """Review: a pause whose ack was late left the peek closed, the speed at 3 and nothing to
    retry."""
    Timer.made.clear()
    marks = []
    game = LosesAcks(speed=4)
    c, hold, peek = quick_peek(game, tmp_path, mark=lambda kind, **f: marks.append(f))
    hold.begin()
    assert peek.open("look")
    game.lose = "pause"
    peek.shut()
    assert game.paused and game.speed == 2                         # paused; the speed did not follow
    assert marks[-1]["step"] == "peek_end" and marks[-1]["back"] is False
    assert Timer.made[-1].seconds == clock.PEEK_RETRY_S
    assert peek.open("the next look") is True                      # an open settles what is owed first
    peek.shut()
    assert game.paused and game.speed == 0
    # and without another look, the timer does it
    assert peek.open("look")
    game.lose = "pause"
    peek.shut()
    assert game.speed == 2
    Timer.made[-1].fn()
    assert game.paused and game.speed == 0 and not (tmp_path / "clock" / "ger-peek.hold").exists()


def test_545_orders_that_start_going_out_under_a_peek_still_go_at_speed_1(tmp_path):
    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    assert peek.open("a chat turn's looks")
    hold.applying()                                                # the plan thread decided meanwhile
    peek.shut()
    assert not game.paused and game.speed == 0                     # review: it stayed at speed 3
    hold.end()
    assert not game.paused and game.speed == 4


def test_545_a_peek_does_not_lift_a_pause_that_is_not_a_new_decisions(tmp_path):
    """Review: keep() resumed any pause made while the peek was open, a person's too."""
    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    assert peek.open("look")
    game.paused = True                                             # a person's space bar, a menu
    peek.keep()
    assert game.paused
    desk = ClockHold(c, "ger-desk", tmp_path / "clock", timer=Timer)
    desk.begin()                                                   # a decision that began under the peek
    game.paused = True
    peek.keep()
    assert not game.paused                                         # run on for the look, once
    game.paused = True
    peek.keep()
    assert game.paused                                             # not again for the same hold
    peek.shut()
    assert game.paused


def test_545_a_record_without_a_speed_is_not_given_one_by_a_peek(tmp_path):
    import json

    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    path = tmp_path / "clock" / "state.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "speed": None}))
    assert peek.open("look") and not game.paused and game.speed == 4   # runs as it is
    peek.shut()
    hold.end()
    assert not game.paused and game.speed == 4                     # review: it was left at speed 1


def test_545_a_shut_that_comes_late_does_not_close_a_later_peek(tmp_path):
    Timer.made.clear()
    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    assert peek.open("thread a")
    first = peek.session
    Timer.made[-1].fn()                                            # the watchdog closed it
    assert peek.open("thread b") and peek.session != first
    peek.shut(first)                                               # thread a's late shut
    assert peek.is_open() and not game.paused
    peek.shut(peek.session)
    assert game.paused


def test_545_a_peek_closed_as_the_process_ends_leaves_no_timer_and_no_file(tmp_path):
    """Second review: close() with the ack lost armed a retry timer the ending process would
    never run, and kept the peek's file."""
    Timer.made.clear()
    game = LosesAcks(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    hold.begin()
    assert peek.open("look")
    made = len(Timer.made)
    game.lose = "pause"
    peek.close()
    assert len(Timer.made) == made and not (tmp_path / "clock" / "ger-peek.hold").exists()
    hold.close()
    assert not game.paused and game.speed == 4                     # the hold's end puts the speed back


def test_545_another_countrys_open_peek_is_not_taken_for_orders_going_out(tmp_path):
    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    other = ClockPeek(c, "sov-peek", tmp_path / "clock", timer=Timer)
    hold.begin()
    assert peek.open() and other.open()
    hold.end()                                                     # the last hold ends under both
    peek.shut()
    assert not game.paused and game.speed == 2                     # second review: it dropped to speed 1
    other.shut()
    assert not game.paused and game.speed == 4


def test_545_a_peeks_watchdog_is_what_is_left_of_the_budget(tmp_path):
    Timer.made.clear()
    now = [0.0]
    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path, mono=lambda: now[0], budget_s=4.0)
    hold.begin()
    assert peek.open() and Timer.made[-1].seconds == clock.PEEK_MAX_S
    now[0] = 2.5
    peek.shut()
    assert peek.open() and Timer.made[-1].seconds == pytest.approx(1.5)   # not another 3 s
    peek.close()


def test_545_a_peek_needs_a_pause_of_ours_not_only_a_deciding_hold(tmp_path):
    import json

    game = ClockGame(paused=True, speed=4)                         # the game's own pause
    c, hold, peek = quick_peek(game, tmp_path)
    assert hold.begin() and hold.stopped is False                  # a decision under it: no record
    assert peek.open() is False and game.posts() == []
    # nor under a pause nobody can vouch for yet (a late ack: #481)
    (tmp_path / "clock" / "state.json").write_text(json.dumps(
        {"pending": 7, "pid": 1, "chan": 0, "t": 0, "mode": "pause", "game": c.game_id()}))
    peek._alive = lambda pid: True
    assert peek.open() is False and game.posts() == []


def test_545_a_channel_that_is_not_ready_for_another_reason_is_not_waited_for(tmp_path):
    """Review: under a peek any why_not was waited out for 2.5 s with the game running."""
    w = held_game(tmp_path)
    w.sight.why_not = lambda: "the live channel is not ready: write breaker until 21:40"
    hour = w.g.vm.hour
    out = w.sight.look("Minsk", fallback=save_screen, peek=True)
    assert out["live"] is False and "write breaker" in out["why"]
    assert w.g.vm.hour - hour <= 1 and w.g.paused
    assert out["as_of"] == "the save of 1940.06.01 (not live)"


def test_545_a_responder_gives_its_live_sight_the_peek(tmp_path, monkeypatch):
    from test_baked_chat import World

    game = ClockGame(speed=4)
    c, hold, peek = quick_peek(game, tmp_path)
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", clock_peek=peek)
    if r.live_sight is not None:
        assert r.live_sight.peek is peek and peek.mark_fn == r.mark
    closed = []
    monkeypatch.setattr(peek, "close", lambda: closed.append(1))
    r.close()
    assert closed == [1]


def test_545_looks_that_fail_outright_still_leave_a_line_in_the_prompt(tmp_path, monkeypatch):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER")

    r.live_sight = PausedSight()
    monkeypatch.setattr(prelook.TurnLooks, "before", lambda self, texts: 1 / 0)
    text = r._look_first("chat", ["is vitebsk lost?"])
    assert "The looks for this turn failed" in text and "ZeroDivisionError" in text


def test_545_a_live_answer_with_nothing_in_it_is_not_called_a_failure():
    looks = prelook.TurnLooks(PausedSight(), "GER", index=Index(), fallback=save_screen)
    looks.looks.append(prelook.Look("states 206", [], "game hour 1940.06.02.3 (live)", True, 0.2))
    text = looks.prompt()
    assert "the game answered with nothing to show" in text and "could not be looked at" not in text


# --- never silently nothing: the turn's prompt -------------------------------------------------------

class PausedSight:
    """A live sight on a paused game with no peek: every look gets the save's screens."""

    index = Index()

    def __init__(self, fallback_ok=True):
        self.fallback_ok, self.asked = fallback_ok, []

    def look(self, ident, fallback=None, facets=None):
        self.asked.append(ident)
        inner = world_sight.LiveSight("GER", None, None, index=self.index,
                                      why_not=lambda: "the live channel is not ready: game paused")
        return inner.look(ident, fallback=fallback if self.fallback_ok else None)


def test_545_a_chat_turns_prompt_carries_the_saves_answer_with_its_date():
    looks = prelook.TurnLooks(PausedSight(), "GER", index=Index(), fallback=save_screen)
    looks.before(["is vitebsk lost? and who holds minsk"])
    text = looks.prompt()
    assert "NOT LIVE, from the save of 1940.06.01 (not live): Vitebsk (state 207): controlled by you" in text
    assert "Minsk (state 206): controlled by SOV" in text and "enemy seen 2" in text
    assert "say what it is as of" in text and "game paused" in looks.log_line()
    assert "not live: the save of 1940.06.01" in looks.log_line()
    # the save's rows are shown, never used to call a drafted line wrong, and not asked for twice
    asked = len(looks.sight.asked)
    assert looks.check("we lost vitebsk.") == ([], [])
    assert len(looks.sight.asked) == asked


def test_545_negative_what_the_prompt_said_before():
    """The control: the rows the old prompt was built from. A failed look had no lines, so the
    prompt said only "no live answer (not live)" and the save's screen was dropped."""
    out = PausedSight().look("206, 207", fallback=save_screen)
    assert not (out.get("states") or out.get("states_live"))      # all the old code read
    assert out["screens"][1]["held_by"] == "you"                   # what it left on the table


def test_545_with_nothing_to_show_the_prompt_says_so_and_why():
    looks = prelook.TurnLooks(PausedSight(fallback_ok=False), "GER", index=Index())
    looks.before(["who holds minsk? what about SOV"])
    text = looks.prompt()
    assert "states 206: could not be looked at (the live query could not run: the live channel is not " \
           "ready: game paused)" in text
    assert "SOV: could not be looked at" in text
    assert "say that you cannot see it at this moment and why" in text
    assert all(not look.live and look.as_of.startswith("nothing") for look in looks.looks)


def test_545_a_state_the_save_does_not_place_is_named_as_unseen():
    looks = prelook.TurnLooks(PausedSight(), "GER", index=Index(), fallback=save_screen)
    looks.before(["minsk and moscow"])                             # the save has no holder for 300
    text = looks.prompt()
    assert "NOT LIVE, from the save of 1940.06.01 (not live): Minsk" in text
    assert "states 300: could not be looked at" in text


def test_545_a_country_is_answered_from_the_save_too():
    looks = prelook.TurnLooks(PausedSight(), "GER", index=Index(), fallback=save_screen)
    looks.look_country("SOV")
    assert "NOT LIVE, from the save of 1940.06.01 (not live): SOV: divisions_seen 12" in looks.prompt()


# --- the responder and the session -------------------------------------------------------------------

def test_545_a_question_asked_during_a_hold_is_answered_from_the_save_with_its_date(tmp_path, monkeypatch):
    """Rehearsal 9's "is hessen lost?": the reply's prompt now has the save's answer and its date."""
    from test_baked_chat import World

    seen = []

    def chat(text, session, **_):
        seen.append(text)
        return {"messages": [{"to": "person", "text": "As of the 1 June save we hold Vitebsk; "
                                                       "I can't look live right now."}],
                "wants_plan_change": False}

    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", chat)
    r.live_sight = PausedSight()
    monkeypatch.setattr(r, "_screen_lookup", save_screen)
    logged: list[str] = []
    r._log = logged.append
    w.log.post("person", "GER", "is vitebsk lost?")
    result = r.tick()["chat"]
    assert result.sent and "Vitebsk (state 207): controlled by you" in seen[0]
    assert "the save of 1940.06.01" in seen[0]
    assert any("chat looks" in line and "not live: the save of 1940.06.01" in line for line in logged)


def test_545_the_models_own_look_asks_for_the_peek_and_the_watch_list_does_not(tmp_path, monkeypatch):
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", sight=SimpleNamespace(lookup=save_screen, tree=None))
    calls = []

    class Sight:
        index = Index()

        def look(self, ident, fallback=None, facets=None, peek=False):
            calls.append((ident, peek))
            return {"view": "now", "id": ident}

        def resolve(self, ident):
            return "states", [206], None

    r.live_sight = Sight()
    r.chat_host.look_fn("now", "Minsk")
    r.plan_host.look_fn("live", "Minsk")
    assert calls == [("Minsk", True), ("Minsk", True)]
    assert r.chat_host.look_fn("state", "206")["held_by"] == "SOV" and len(calls) == 2
    # a cadence never runs the clock: the watch list looks without asking for the peek
    from hoi4_harness import watch as watch_mod

    with open(watch_mod.__file__, encoding="utf-8") as handle:
        assert "peek" not in handle.read()


def test_545_a_session_gets_a_peek_only_where_the_harness_pauses_the_game(tmp_path):
    from hoi4_harness import cli
    from test_481_clock_hold import _baked_args

    said: list[str] = []
    args = _baked_args(tmp_path, clock_hold="pause")
    ours = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert isinstance(ours.peek, ClockPeek) and ours.peek.name == "ger-peek"
    assert ours.peek.folder == ours.plan.folder and ours.peek.speed == clock.PEEK_SPEED
    for person, mode in (("HAI", "pause"), (None, "slow"), (None, "off")):
        args.clock_hold = mode
        assert cli._clock_setup(args, "GER", person, tmp_path, tmp_path, said.append).peek is None
