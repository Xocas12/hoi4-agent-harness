"""#481: the game clock is held while an LLM country decides, through the command channel, and
only when no person owns the clock.

``FakeGame`` stands in for llmb_cmd.dll and the game behind it: it reads each recipe the channel
sends as the DLL does (the command, its flags, its fields), keeps a paused flag, a speed and a
clock that only runs while the test says time passes, and answers with the DLL's ack lines. The
pause command is a toggle there as in the game, so a resume posted without its only-if-paused flag
would pause a running game: the tests that pass depend on the flags really being sent."""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import pytest

from hoi4_harness import clock, cmdchannel, cmdmap, tools
from hoi4_harness.clock import Clock, ClockHold, ClockRefused, ClockTool
from hoi4_harness.cmdchannel import CommandChannel

LAYOUTS = cmdchannel.load_layouts()
PAUSE_CTOR = int(LAYOUTS["commands"]["CPauseGame"]["ctor_rva"], 16)
SPEED_FACTORY = int(LAYOUTS["commands"]["CSetGameSpeedCommand"]["factory_rva"], 16)
#: Game hours per second at speeds 0..4, as measured in the rig (2026-12-25).
RATE = (0.5, 1.62, 3.24, 5.37, 8.98)


class FakeGame:
    def __init__(self, paused=False, speed=3, matched=True):
        self.paused, self.speed, self.matched = paused, speed, matched
        self.hours = 0.0
        self.sent: list[tuple] = []          # (what, flags) of every recipe that reached the DLL
        self._acks: list[str] = []
        self.injected = 0

    # --- the transport ----------------------------------------------------------------------
    def inject(self, dll):
        self.injected += 1

    def signatures_matched(self):
        return self.matched

    def acks(self):
        out, self._acks = self._acks, []
        return out

    def send(self, message: bytes) -> None:
        magic, seq, ctor, _size, _argc, flags = struct.unpack_from("<6I", message, 0)
        assert magic == cmdchannel.RECIPE_MAGIC
        args = struct.unpack_from("<4Q", message, 32)
        blob = message[64:128]
        before = f"|paused={int(self.paused)}|speed={self.speed}"
        if flags & cmdchannel.FLAG_STATE:
            self.sent.append(("state", flags))
            self._acks.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x0|posted=0|guard=0|state=1{before}")
            return
        if (flags & cmdchannel.FLAG_IF_PAUSED and not self.paused) or (
                flags & cmdchannel.FLAG_IF_RUNNING and self.paused):
            self.sent.append(("skip", flags))
            self._acks.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x{ctor:x}|posted=0|guard=0|skip=1{before}")
            return
        guard = 0
        if ctor == PAUSE_CTOR:
            pause_only = args[2]
            self.sent.append(("pause", flags, pause_only))
            if not (pause_only and self.paused):
                self.paused = not self.paused           # a toggle, as in the game
        elif ctor == SPEED_FACTORY:
            offset, width, value = struct.unpack_from("<HBxI", blob, 0)
            assert (offset, width) == (0x28, 4)
            self.sent.append(("speed", flags, value))
            if value > 4:
                guard = 1                                # the command's own validity check
            else:
                self.speed = value
        else:
            raise AssertionError(f"unexpected command {ctor:#x}")
        self._acks.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x{ctor:x}|posted={1 - guard}|guard={guard}"
                          + before)

    # --- the game ---------------------------------------------------------------------------
    def run(self, seconds: float) -> float:
        """Let ``seconds`` of wall time pass; returns the game hours that went by."""
        gone = 0.0 if self.paused else RATE[self.speed] * seconds
        self.hours += gone
        return gone

    def posts(self) -> list[tuple]:
        return [s for s in self.sent if s[0] not in ("state", "skip")]


def channel(game: FakeGame) -> CommandChannel:
    ch = CommandChannel(game, Path("llmb_cmd.dll"))
    ch.open()
    return ch


class Timer:
    """threading.Timer that only fires when the test says so."""
    made: list[Timer] = []

    def __init__(self, seconds, fn):
        self.seconds, self.fn, self.cancelled, self.daemon = seconds, fn, False, False
        Timer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


def hold(game, tmp_path, name="ger-plan", owner=clock.HARNESS, **kw):
    kw.setdefault("timer", Timer)
    return ClockHold(Clock(channel(game), owner), name, tmp_path / "clock", **kw)


# --- who owns the clock ---------------------------------------------------------------------------

def test_481_the_clock_is_the_persons_unless_the_session_says_nobody_is_at_it():
    assert clock.owner_for("HAI") == clock.PLAYER
    assert clock.owner_for(None) == clock.HARNESS
    assert clock.owner_for("HAI", "harness") == clock.HARNESS     # a rehearsal, said so at the start
    assert clock.owner_for(None, "player") == clock.PLAYER
    with pytest.raises(ValueError):
        clock.owner_for(None, "llm")


def test_481_negative_a_persons_clock_is_never_touched():
    game = FakeGame()
    theirs = Clock(channel(game), clock.PLAYER)
    for act in (theirs.pause, theirs.resume, theirs.state, lambda: theirs.set_speed(1)):
        with pytest.raises(ClockRefused, match="a person owns the game clock"):
            act()
    assert game.sent == [] and not game.paused and game.speed == 3
    # the control: the same calls on a clock the harness owns do reach the game
    ours = Clock(channel(game), clock.HARNESS)
    assert ours.pause() is True and game.paused and game.posts()


def test_481_negative_no_owner_given_means_the_person():
    """A Clock made without an owner refuses: the safe side is the default, not an argument."""
    game = FakeGame()
    with pytest.raises(ClockRefused):
        Clock(channel(game)).pause()
    assert game.sent == []


# --- pause, resume, speed -------------------------------------------------------------------------

def test_481_pause_and_resume_post_only_into_the_other_state():
    game = FakeGame()
    c = Clock(channel(game), clock.HARNESS)
    assert c.pause() is True and game.paused
    assert c.pause() is False and game.paused                     # already paused: nothing posted
    assert c.resume() is True and not game.paused
    assert c.resume() is False and not game.paused                # a toggle would have paused it
    assert [p[0] for p in game.posts()] == ["pause", "pause"]
    assert c.state() == clock.ClockState(False, 4)                # people count 1 to 5


def test_481_negative_the_fake_game_toggles_like_the_real_one():
    """What the only-if flags protect against: the bare command on a running game pauses it."""
    game = FakeGame()
    ch = channel(game)
    ch.post_wait(cmdchannel.recipe_for("CPauseGame", pause_only=0))
    assert game.paused, "the fake must toggle, or the resume tests above prove nothing"


def test_481_speed_is_one_to_five_and_the_games_own_check_is_the_last_word():
    game = FakeGame()
    c = Clock(channel(game), clock.HARNESS)
    for speed in clock.SPEEDS:
        c.set_speed(speed)
        assert game.speed == speed - 1
    sent = len(game.sent)
    for bad in (0, 6, True, "3"):
        with pytest.raises(ClockRefused):
            c.set_speed(bad)
    assert len(game.sent) == sent and game.speed == 4
    ack = channel(game).post_wait(cmdchannel.recipe_for("CSetGameSpeedCommand", speed=9))
    assert ack.guard and not ack.posted and game.speed == 4


def test_481_negative_no_dll_or_an_unconfirmed_layout_refuses():
    game = FakeGame(matched=False)                                # the DLL was built for another exe
    stale = Clock(channel(game), clock.HARNESS)
    assert "not ready" in stale.why_not()
    with pytest.raises(ClockRefused):
        stale.pause()
    assert "not attached" in Clock(lambda: None, clock.HARNESS).why_not()
    layouts = json.loads(json.dumps(LAYOUTS))
    layouts["commands"]["CSetGameSpeedCommand"]["status"] = "static"
    game = FakeGame()
    unproven = Clock(channel(game), clock.HARNESS, layouts=layouts)
    assert "CSetGameSpeedCommand" in unproven.why_not()
    with pytest.raises(ClockRefused):
        unproven.pause()
    assert game.sent == []


def test_481_the_layouts_the_clock_uses_are_confirmed_in_the_rig():
    for name in ("CPauseGame", "CSetGameSpeedCommand", "CAutosave"):
        entry = LAYOUTS["commands"][name]
        assert entry["status"] == "confirmed" and "rig 2026-12-25" in entry["evidence"], name
    assert cmdchannel.recipe_for("CAutosave").flags & cmdchannel.FLAG_FACTORY


# --- the hold -------------------------------------------------------------------------------------

def test_481_the_game_does_not_advance_while_a_decision_is_made(tmp_path):
    game = FakeGame(speed=3)                                       # speed 4 on the person's scale
    marks = []
    h = hold(game, tmp_path, mark=lambda kind, **f: marks.append((kind, f["step"])))
    assert game.run(60) > 300                                      # before: a fortnight a minute
    assert h.begin("war declared") is True
    assert game.run(180) == 0.0                                    # the model thinks for 3 minutes
    h.applying()
    assert not game.paused and game.speed == 0                     # orders need the hourly tick
    assert game.run(10) == pytest.approx(5.0)
    h.end()
    assert not game.paused and game.speed == 3                     # as it was found
    assert marks == [("clock_hold", "begin"), ("clock_hold", "apply"), ("clock_hold", "end")]
    assert not list((tmp_path / "clock").glob("*.hold")) and not (tmp_path / "clock" / "state.json").exists()


def test_481_negative_without_the_hold_the_same_decision_costs_game_days(tmp_path):
    """The control for the test above, and the person's case: their clock is not held."""
    game = FakeGame(speed=3)
    h = hold(game, tmp_path, owner=clock.PLAYER)
    assert h.begin("war declared") is False
    assert game.run(180) > 24 * 30                                 # more than a month went by
    h.applying()
    h.end()
    assert game.sent == [] and not (tmp_path / "clock").exists()


def test_481_slow_mode_drops_to_the_slowest_speed_and_puts_it_back(tmp_path):
    game = FakeGame(speed=4)
    h = hold(game, tmp_path, mode=clock.SLOW)
    assert h.begin() and not game.paused and game.speed == 0
    assert game.run(180) == pytest.approx(90.0)                    # under four days, not 67
    h.applying()
    h.end()
    assert game.speed == 4 and not game.paused
    with pytest.raises(ValueError):
        hold(game, tmp_path, mode="stop")


def test_481_a_pause_the_harness_did_not_make_is_left_alone(tmp_path):
    game = FakeGame(paused=True)                                   # the game's own: a menu, the load
    h = hold(game, tmp_path)
    assert h.begin() is True
    h.applying()
    h.end()
    assert game.paused and game.posts() == []


def test_481_two_countries_the_game_runs_again_only_when_both_have_decided(tmp_path):
    game = FakeGame(speed=2)
    ger, sov = hold(game, tmp_path, "ger-plan"), hold(game, tmp_path, "sov-plan")
    assert ger.begin() and sov.begin() and game.paused
    ger.applying()
    assert game.paused                                             # SOV is still thinking
    ger.end()
    assert game.paused
    sov.applying()
    assert not game.paused and game.speed == 0
    sov.end()
    assert not game.paused and game.speed == 2
    # and the other order: one is delivering when the other starts to think
    assert ger.begin()
    ger.applying()
    assert not game.paused
    assert sov.begin() and game.paused
    ger.end()
    assert game.paused                                             # not resumed under SOV
    sov.end()
    assert not game.paused and game.speed == 2


def test_481_a_hold_whose_process_died_does_not_freeze_the_game(tmp_path):
    game = FakeGame(speed=3)
    alive = {4242: True}
    dead = hold(game, tmp_path, "sov-plan", alive=lambda pid: alive.get(pid, True))
    assert dead.begin() and game.paused
    row = json.loads((tmp_path / "clock" / "sov-plan.hold").read_text(encoding="utf-8"))
    (tmp_path / "clock" / "sov-plan.hold").write_text(json.dumps({**row, "pid": 4242}), encoding="utf-8")
    ger = hold(game, tmp_path, "ger-plan", alive=lambda pid: alive.get(pid, True))
    assert ger.sweep() is False and game.paused                    # its holder lives: not ours to lift
    alive[4242] = False
    assert ger.sweep() is True
    assert not game.paused and game.speed == 3
    # the same, found by the next decision instead of the sweep: its end resumes the game
    game.paused = True
    (tmp_path / "clock" / "state.json").write_text(json.dumps({"ours": True, "speed": 4, "mode": "pause"}),
                                                   encoding="utf-8")
    assert ger.begin() and game.paused
    ger.end()
    assert not game.paused


def test_481_negative_an_earlier_games_record_does_not_resume_the_next_games_load_pause(tmp_path):
    """Rig 2026-12-25: a game was killed while held; the next game's load pause was lifted (and
    its speed set) by the sweep, from the record the first one left."""
    pid = [100]
    game = FakeGame(speed=3)
    c = Clock(channel(game), clock.HARNESS, game=lambda: pid[0])
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer, alive=lambda p: False)
    h.begin()
    record = json.loads((tmp_path / "clock" / "state.json").read_text())
    assert record["ours"] and record["game"] == 100
    h.holding = False                                              # the holder died with the game
    pid[0], game.paused, game.speed = 200, True, 1                 # the next game, paused at load
    sent = len(game.posts())
    assert h.sweep() is False and game.paused and game.speed == 1
    assert h.begin() and game.paused                               # a hold on it: the game's own pause
    h.end()
    assert game.paused and game.speed == 1 and len(game.posts()) == sent
    # the control: the same record in the same game is acted on
    pid[0] = 100
    (tmp_path / "clock" / "state.json").write_text(json.dumps(record))
    assert h.sweep() is True and not game.paused


def test_481_a_hold_is_let_go_by_its_own_watchdog(tmp_path):
    Timer.made.clear()
    game = FakeGame()
    said = []
    h = hold(game, tmp_path, max_s=900, log=said.append)
    h.begin()
    assert Timer.made[-1].seconds == 900 and game.paused
    Timer.made[-1].fn()                                            # the model never came back
    assert not game.paused and not h.holding
    assert any("letting the clock go" in line for line in said)
    h.end()                                                        # the late end changes nothing
    assert not game.paused


def test_481_negative_a_hold_never_raises_into_the_decision(tmp_path):
    class Broken(FakeGame):
        def send(self, message):
            raise OSError("the pipe is gone")

    h = hold(Broken(), tmp_path)
    assert h.begin() is False
    h.applying()
    h.end()
    h.close()


class LaggyGame(FakeGame):
    """The session runs a command some frames after it takes it (rig: a pause shows 139 to 154 ms
    after the post): here, ``lag`` recipes later. The ack still says what the clock was."""

    def __init__(self, lag=3, **kw):
        super().__init__(**kw)
        self.lag, self.due = lag, []

    def send(self, message):
        self.due = [(n - 1, fn) for n, fn in self.due]
        for _n, fn in [d for d in self.due if d[0] <= 0]:
            fn()
        self.due = [d for d in self.due if d[0] > 0]
        was = (self.paused, self.speed)
        super().send(message)
        now = (self.paused, self.speed)
        if now != was:                                             # the effect comes later
            self.paused, self.speed = was
            self.due.append((self.lag, lambda: (setattr(self, "paused", now[0]),
                                                setattr(self, "speed", now[1]))))


def test_481_a_command_that_lands_late_is_waited_for(tmp_path):
    game = LaggyGame()
    c = Clock(channel(game), clock.HARNESS, sleep=lambda s: None)
    assert c.pause() is True and game.paused                       # back only once the game says so
    assert c.resume() is True and not game.paused
    # the three things the lag used to break: a hold that ends at once ...
    h = hold(game, tmp_path, "ger-desk")
    h.clock = c
    h.begin()
    h.end()
    assert not game.paused and not game.due
    # ... orders that are delivered in no time ...
    h.begin()
    h.applying()
    h.end()
    assert not game.paused and not game.due and game.speed == 3
    # ... and a second hold right behind the first one's release
    h.begin()
    h.end()
    other = hold(game, tmp_path, "sov-plan")
    other.clock = c
    assert other.begin() and game.paused
    other.end()
    assert not game.paused


def test_481_negative_a_game_that_never_pauses_is_not_reported_as_held(tmp_path):
    class Deaf(FakeGame):
        def send(self, message):
            was = self.paused
            super().send(message)
            self.paused = was                                      # takes the command, does nothing

    said = []
    h = ClockHold(Clock(channel(Deaf()), clock.HARNESS, settle_s=0.05), "ger-plan", tmp_path / "clock",
                  timer=Timer, log=said.append)
    assert h.begin() is False and "did not pause" in said[-1]


def test_481_a_command_whose_ack_is_lost_is_still_undone(tmp_path):
    class LostAck(FakeGame):
        lose = True

        def acks(self):
            out = super().acks()
            if self.lose and any("ctor=0xe57930|posted=1" in line for line in out):
                self.lose = False
                return [line for line in out if "posted=1" not in line]
            return out

    game = LostAck(speed=3)
    c = Clock(channel(game), clock.HARNESS, timeout=0.05)
    h = ClockHold(c, "ger-plan", tmp_path / "clock", timer=Timer)
    assert h.begin() is False and game.paused                      # the pause went out; its ack did not
    assert json.loads((tmp_path / "clock" / "state.json").read_text())["ours"] is True
    assert h.sweep() is True and not game.paused                   # the record was there to act on


def test_481_a_hold_that_ends_under_a_delivering_one_lets_the_game_run(tmp_path):
    game = FakeGame(speed=3)
    plan, desk = hold(game, tmp_path, "ger-plan"), hold(game, tmp_path, "ger-desk")
    plan.begin()
    plan.applying()
    assert not game.paused
    desk.begin()                                                   # a desk question meanwhile
    assert game.paused
    desk.end()                                                     # answered, nothing to deliver
    assert not game.paused and game.speed == 0                     # the plan's orders get their ticks
    plan.end()
    assert not game.paused and game.speed == 3


def test_481_negative_a_dll_from_before_the_clock_is_not_posted_through(tmp_path):
    class OldDll(FakeGame):
        """Knows no flags: a state read is a malformed recipe, and every pause command toggles."""

        def send(self, message):
            seq, ctor = struct.unpack_from("<II", message, 4)
            flags = struct.unpack_from("<I", message, 20)[0]
            if flags & cmdchannel.FLAG_STATE:
                self._acks.append(f"LLMB|v5|dll|refused|seq={seq}|malformed recipe")
                return
            self.sent.append(("pause", flags))
            self.paused = not self.paused
            self._acks.append(f"LLMB|v5|dll|ack|seq={seq}|ctor=0x{ctor:x}|posted=1|guard=0|us=5")

    game = OldDll()
    c = Clock(channel(game), clock.HARNESS)
    tool = ClockTool(c, "GER", tmp_path / "clock")
    for act in (c.pause, c.resume):
        with pytest.raises(ClockRefused):
            act()
    assert not tool.call({"action": "resume"})[0] and not tool.call({"action": "pause"})[0]
    assert hold(game, tmp_path).begin() is False
    assert game.sent == [] and not game.paused                     # the toggle was never sent
    with pytest.raises(cmdchannel.NotReady):                       # and connect() does not adopt it
        cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=game,
                           wait_s=0.0)


def test_481_the_watchdog_of_an_ended_hold_does_not_end_the_next_one(tmp_path):
    Timer.made.clear()
    game = FakeGame()
    h = hold(game, tmp_path)
    h.begin()
    old = Timer.made[-1]
    h.end()
    h.begin()
    old.fn()                                                       # fired late
    assert h.holding and game.paused
    h.end()


# --- the model's tool -----------------------------------------------------------------------------

def test_481_game_clock_is_offered_only_when_the_harness_owns_the_clock():
    names = lambda specs: {s.name for s in specs}                  # noqa: E731
    assert "game_clock" in names(tools.order_specs("GER", True, True))
    assert "game_clock" in names(tools.chat_specs("GER", True, True))
    assert "game_clock" not in names(tools.order_specs("GER", True))
    assert "game_clock" not in names(tools.chat_specs("GER", True))


def _host(clock_fn=None):
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True, "pp_cost": 0, "lines": []})
    host.clock_fn = clock_fn
    return host


def test_481_negative_the_tool_is_refused_where_it_is_not_offered():
    out = _host().call("game_clock", {"action": "pause"})
    assert out.is_error and "a person owns the game clock" in out.text
    # the server lists it by the same switch
    server = tools.ToolServer(_host())
    try:
        listed = server.answer({"token": "x", "list": True}).get("tools", [])
    finally:
        server.close()                  # its serving thread ends with the test (#604)
    assert "game_clock" not in {t["name"] for t in listed}
    # and a Clock that is the person's refuses even if a tool object were made for it
    game = FakeGame()
    tool = ClockTool(Clock(channel(game), clock.PLAYER), "GER", Path("unused"))
    for args in ({"action": "pause"}, {"action": "resume"}, {"action": "set_speed", "speed": 1},
                 {"action": "status"}):
        ok, text = tool.call(args)
        assert not ok and "a person owns the game clock" in text
    assert game.sent == []


def test_481_the_tool_sets_the_speed_pauses_and_resumes(tmp_path):
    Timer.made.clear()
    game = FakeGame(speed=2)
    tool = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock",
                     hold_cls=lambda *a, **kw: ClockHold(*a, timer=Timer, **kw))
    host = _host(tool.call)
    assert host.call("game_clock", {"action": "status"}).text == "The game is running, speed 3."
    assert not host.call("game_clock", {"action": "set_speed", "speed": 5}).is_error and game.speed == 4
    out = host.call("game_clock", {"action": "pause", "seconds": 90})
    assert not out.is_error and "runs again in 90 s" in out.text and game.paused
    assert Timer.made[-1].seconds == 90.0
    assert not host.call("game_clock", {"action": "resume"}).is_error and not game.paused
    # a pause nobody lifts ends by itself: with no one at the clock nothing else would
    host.call("game_clock", {"action": "pause"})
    assert game.paused and Timer.made[-1].seconds == float(clock.TOOL_PAUSE_S)
    Timer.made[-1].fn()
    assert not game.paused and game.speed == 4
    for bad in ({"action": "set_speed", "speed": 6}, {"action": "set_speed"}, {"action": "stop"},
                {"action": "pause", "seconds": 601}, {"action": "pause", "extra": 1}):
        assert host.call("game_clock", bad).is_error, bad


def test_481_the_tool_does_not_run_a_game_another_country_is_deciding_in(tmp_path):
    game = FakeGame(speed=3)
    sov = hold(game, tmp_path, "sov-plan")
    tool = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock",
                     hold_cls=lambda *a, **kw: ClockHold(*a, timer=Timer, **kw))
    sov.begin()
    ok, text = tool.call({"action": "resume"})
    assert not ok and "while a country decides" in text and game.paused
    ok, text = tool.call({"action": "pause", "seconds": 30})
    assert ok and "already paused" in text
    sov.applying()
    assert game.paused                                             # GER's pause still counts
    assert tool.call({"action": "resume"})[0] and not game.paused
    sov.end()
    assert not game.paused and game.speed == 3


def test_481_a_speed_set_while_orders_go_out_is_the_speed_the_hold_puts_back(tmp_path):
    game = FakeGame(speed=3)
    sov = hold(game, tmp_path, "sov-plan")
    tool = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock")
    sov.begin()
    sov.applying()
    assert not game.paused and game.speed == 0                     # slow while SOV's orders go out
    ok, text = tool.call({"action": "set_speed", "speed": 2})
    assert ok and "once the orders" in text and game.speed == 0    # not yet
    sov.end()
    assert game.speed == 1                                         # the model's speed, not the old one
    # the control: with no hold on, the speed changes at once
    assert tool.call({"action": "set_speed", "speed": 5})[0] and game.speed == 4


def test_481_cannot_do_names_the_tool_instead_of_denying_it():
    row = dict(tools.NOT_FAITHFUL)["Game speed"]
    assert "game_clock" in row and "person" in row


# --- the plan job and the decision desk ----------------------------------------------------------

class Recorder:
    """A ClockHold stand-in that writes down the order things happen in."""

    def __init__(self, into: list):
        self.into, self.mark_fn = into, None

    def begin(self, why=""):
        self.into.append("begin")
        return True

    def applying(self):
        self.into.append("applying")

    def end(self):
        self.into.append("end")

    def sweep(self):
        return False

    def close(self):
        self.into.append("close")


def test_481_a_plan_job_holds_the_clock_from_its_start_until_its_orders_are_applied(tmp_path, monkeypatch):
    from test_baked_chat import DIRECTIVE, AlwaysLive, World

    order: list[str] = []
    w = World(tmp_path, monkeypatch)

    def plan(text, session, **_):
        order.append("ask")
        session.host.call("add_rule", {"id": "guard_fin", "do": [DIRECTIVE]})
        return {"rules": [], "summary": "Guard Finland.", "messages": []}

    sov = w.responder("SOV", plan=plan, live=AlwaysLive(), clock_hold=Recorder(order))
    real_apply = sov.apply
    monkeypatch.setattr(sov, "apply", lambda *a, **kw: (order.append("apply"), real_apply(*a, **kw))[1])
    from hoi4_harness.responder import Job

    sov.plan_job(Job(reasons=["war declared"]))
    assert order == ["begin", "ask", "applying", "apply", "end"]
    assert sov.clock_hold.mark_fn == sov.mark                      # its steps land in timeline.jsonl
    sov.close()
    assert order[-1] == "close"

    # a turn that fails still lets the clock go
    order.clear()

    def boom(text, session, **_):
        raise RuntimeError("the model process died")

    bad = w.responder("SOV", plan=boom, live=AlwaysLive(), clock_hold=Recorder(order))
    with pytest.raises(RuntimeError):
        bad.plan_job(Job(reasons=["x"]))
    assert order == ["begin", "end"]


def test_481_negative_without_a_hold_a_plan_job_touches_no_clock(tmp_path, monkeypatch):
    from hoi4_harness.responder import Job
    from test_baked_chat import World

    w = World(tmp_path, monkeypatch)
    sov = w.responder("SOV")
    assert sov.clock_hold is None and sov.clock_tool is None
    assert sov.plan_host.clock_fn is None and sov.chat_host.clock_fn is None
    sov.plan_job(Job(reasons=["x"]))                               # runs as before


def test_481_the_decision_desk_holds_the_clock_around_each_question(tmp_path):
    from test_477_full_llm_decisions import line, make_desk

    order: list[str] = []
    desk, asked, delivered = make_desk(tmp_path, [{"focus": "c", "why": "x"}],
                                       settings="all=game_ai,focus=llm")
    ask, deliver = desk.ask_fn, desk.routes["focus"]
    desk.ask_fn = lambda prompt: (order.append("ask"), ask(prompt))[1]
    desk.routes["focus"] = lambda o: (order.append("deliver"), deliver(o))[1]
    desk.clock_hold = Recorder(order)
    desk.feed([line("1936-01-02", "focus|tag=GER|id=a")])
    assert desk.step() is True
    assert order == ["begin", "ask", "applying", "deliver", "end"]
    order.clear()
    assert desk.step() is False and order == []                    # no question: no hold
    desk.stop()
    assert order == ["close"]


# --- the wiring -----------------------------------------------------------------------------------

def test_481_play_ai_and_baked_take_the_clock_flags_and_the_session_passes_them_on():
    import inspect

    from hoi4_harness import cli, play_session

    parser = cli.build_parser()
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER"])
    assert (args.clock, args.clock_hold, args.command_dll) == (None, "urgent", None)   # #647 d
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--clock", "harness",
                              "--command-dll", "--clock-hold", "slow"])
    assert (args.clock, args.clock_hold, args.command_dll) == ("harness", "slow", "build")
    args = parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x", "--clock", "player",
                              "--command-dll", "C:/x/llmb_cmd.dll"])
    assert (args.clock, args.command_dll) == ("player", "C:/x/llmb_cmd.dll")
    with pytest.raises(SystemExit):
        parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--clock", "llm"])
    src = inspect.getsource(play_session.Session)
    assert '["--clock", self.clock_owner, "--clock-hold", self.clock_hold]' in src
    assert '["--command-dll", str(self.command_dll)] if self.command_dll else []' in src


def _baked_args(tmp_path, **kw):
    from types import SimpleNamespace

    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    return SimpleNamespace(command_dll=str(dll), clock=None, pid_files=[str(tmp_path / "pids.json")],
                           live_save=None, **kw)


def test_481_a_responder_gets_a_clock_only_with_a_dll_and_it_is_the_persons_when_one_plays(tmp_path):
    from hoi4_harness import cli

    said: list[str] = []
    args = _baked_args(tmp_path)
    game, folder, link = cli._clock_parts(args, "GER", None, tmp_path, tmp_path, said.append)
    assert game.owner == clock.HARNESS and folder == tmp_path / "clock" and link.dll.name == "llmb_cmd.dll"
    game, _folder, _link = cli._clock_parts(args, "GER", "HAI", tmp_path, tmp_path, said.append)
    assert game.owner == clock.PLAYER and game.why_not() == clock.NOT_OURS
    args.clock = "harness"                                         # a rehearsal with --me
    assert cli._clock_parts(args, "GER", "HAI", tmp_path, tmp_path, said.append)[0].owner == clock.HARNESS
    args.command_dll = None
    assert cli._clock_parts(args, "GER", None, tmp_path, tmp_path, said.append) is None
    args.command_dll = str(tmp_path / "missing.dll")
    assert cli._clock_parts(args, "GER", None, tmp_path, tmp_path, said.append) is None


def test_481_with_a_person_at_the_clock_a_responder_has_nothing_to_touch_it_with(tmp_path):
    from hoi4_harness import cli

    said: list[str] = []
    args = _baked_args(tmp_path, clock_hold="pause")
    theirs = cli._clock_setup(args, "GER", "HAI", tmp_path, tmp_path, said.append)
    assert (theirs.plan, theirs.tool, theirs.sweep, theirs.desk()) == (None, None, None, None)
    assert "a person owns it" in said[-1]
    # the control: the same session with nobody at the clock gets all four
    ours = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert isinstance(ours.plan, ClockHold) and isinstance(ours.tool, ClockTool)
    assert isinstance(ours.desk(), ClockHold) and ours.desk().name == "ger-desk" and ours.sweep
    assert ours.plan.name == "ger-plan" and ours.plan.folder == tmp_path / "clock"
    args.clock_hold = "off"                                        # no hold; the tool, and a sweep for it
    off = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert off.plan is None and off.desk() is None and off.tool is not None and off.sweep is not None
    args.command_dll = None
    none = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, said.append)
    assert (none.plan, none.tool, none.sweep) == (None, None, None) and "no command DLL" in said[-1]


def test_481_the_older_clock_switch_gives_the_clock_to_the_person():
    assert clock.owner_for(None, env={"HOI4_CLOCK_OWNER": "player"}) == clock.PLAYER
    assert clock.owner_for(None, env={"HOI4_CLOCK_OWNER": "harness"}) == clock.HARNESS
    assert clock.owner_for("HAI", env={"HOI4_CLOCK_OWNER": "harness"}) == clock.PLAYER   # never the other way
    assert clock.owner_for(None, "harness", env={"HOI4_CLOCK_OWNER": "player"}) == clock.HARNESS


def test_481_command_dll_is_a_built_file_or_built_under_the_runs_folder(tmp_path, monkeypatch):
    from hoi4_harness import cli

    said: list[str] = []
    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    assert cli._command_dll(None, tmp_path, tmp_path, said.append) is None and said == []
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    assert cli._command_dll(str(dll), tmp_path, tmp_path, said.append) == dll.resolve()
    assert cli._command_dll(str(tmp_path / "no.dll"), tmp_path, tmp_path, said.append) is None
    assert "is not a file" in said[-1]
    built = []
    monkeypatch.setattr(cmdchannel, "build_dll", lambda exe, root: built.append((exe, root)) or None)
    assert cli._command_dll("build", tmp_path / "game", tmp_path / "runs", said.append) is None
    assert built == [(tmp_path / "game" / "hoi4.exe", tmp_path / "runs")]     # never the install
    assert "could not be built" in said[-1]
    monkeypatch.setenv(cmdchannel.ENV, str(dll))
    assert cli._command_dll(None, tmp_path, tmp_path, said.append) == dll.resolve()


# --- the channel pieces under it -----------------------------------------------------------------

def test_481_an_ack_line_carries_the_clock_as_it_was():
    head = "LLMB|v5|dll|ack|"
    ack = cmdchannel.parse_ack(head + "seq=7|ctor=0xe57930|posted=1|guard=0|paused=1|speed=4")
    assert (ack.seq, ack.posted, ack.guard, ack.skip) == (7, True, False, False)
    assert (ack.paused, ack.speed) == (True, 4)
    skipped = cmdchannel.parse_ack(head + "seq=8|ctor=0xe57930|posted=0|guard=0|skip=1|paused=0|speed=2")
    assert skipped.skip and not skipped.posted and skipped.paused is False
    unknown = cmdchannel.parse_ack(head + "seq=9|ctor=0x0|posted=0|guard=0|state=1|paused=-1|speed=-1")
    assert unknown.paused is None and unknown.speed is None       # an older DLL, or no game on screen
    assert cmdchannel.parse_ack("LLMB|v5|dll|refused|seq=3|bad magic").refused == "bad magic"
    assert cmdchannel.parse_ack("llmb_cmd ready: signatures matched") is None
    old = cmdchannel.parse_ack("LLMB|v5|dll|ack|seq=1|ctor=0x1|posted=1")
    assert old.posted and old.paused is None


def test_481_negative_no_ack_means_the_clock_is_not_known(tmp_path):
    class Silent(FakeGame):
        def acks(self):
            return []                                              # a loading screen: no frame drawn

    c = Clock(channel(Silent()), clock.HARNESS, timeout=0.05)
    with pytest.raises(ClockRefused, match="did not"):
        c.state()
    with pytest.raises(ClockRefused, match="did not"):
        c.pause()


class View:
    """One process's end of a game: its own place in the DLL's log, as DllLog keeps it."""

    def __init__(self, game: FakeGame, log: list):
        self.game, self.log, self.pos = game, log, 0

    def inject(self, dll):
        self.game.inject(dll)

    def signatures_matched(self):
        return self.game.matched

    def send(self, message):
        self.game.send(message)
        self.log.extend(self.game.acks())

    def acks(self):
        out, self.pos = self.log[self.pos:], len(self.log)
        return out


def test_481_two_processes_do_not_read_each_others_acks():
    game, log = FakeGame(paused=True, speed=1), []
    one = CommandChannel(View(game, log), Path("llmb_cmd.dll"), _seq=0x100000)
    two = CommandChannel(View(game, log), Path("llmb_cmd.dll"), _seq=0x200000)
    one.open()
    two.open()
    seq = one.post(cmdchannel.STATE)                               # one asks while the game is paused
    game.paused = False
    mine = two.state(0.05)                                         # two reads the log: both lines
    assert mine.seq == 0x200001 and mine.paused is False           # ... and takes only its own
    one.deliver()
    assert one._seen[seq].paused is True                           # one's answer is still its own
    # the control: with the same base, two would have taken one's line for its answer
    clash = CommandChannel(View(game, log), Path("llmb_cmd.dll"), _seq=0x100000)
    clash.open()
    clash.transport.pos = 0
    clash._seq = seq - 1
    game.acks = lambda: []                                         # its own answer never comes
    assert clash.post_wait(cmdchannel.STATE, 0.05).paused is True  # the stale line, wrongly
    base = cmdchannel.seq_base()
    assert 0 < base < 2 ** 32 and base & 0xFFF == 1


def test_481_the_link_attaches_once_per_game_and_again_after_a_relaunch(tmp_path):
    pids, calls, now = [], [], [0.0]

    def connect(pid, **kw):
        calls.append(pid)
        if pid == 13:
            raise cmdchannel.NotReady("its signatures did not match this game")
        return channel(FakeGame())

    said: list[str] = []
    link = cmdchannel.Link([tmp_path / "pids.json"], lambda: None, tmp_path / "llmb_cmd.dll",
                           log=said.append, connect_fn=connect, pids_fn=lambda: pids,
                           clock=lambda: now[0])
    assert link.channel() is None and calls == []                  # no game yet
    pids.append(11)
    first = link.channel()
    assert first is not None and link.channel() is first and calls == [11]
    pids[:] = [12]                                                 # the game was started again
    assert link.channel() is not first and calls == [11, 12]
    pids[:] = [13]                                                 # a build the DLL refuses
    assert link.channel() is None and link.channel() is None and calls == [11, 12, 13]
    assert "not attached to PID 13" in said[-1]
    now[0] += 60
    assert link.channel() is None and calls == [11, 12, 13, 13]    # tried again, not every call
    assert not (tmp_path / "cmd-connect.lock").exists()


def test_481_connect_loads_the_dll_once_and_a_second_process_only_attaches():
    class Game(FakeGame):
        def __init__(self):
            super().__init__(matched=None)

        def inject(self, dll):
            super().inject(dll)
            self.matched = True

    game = Game()
    first = cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=game)
    assert first.ready() and game.injected == 1
    second = cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=game)
    assert second.ready() and game.injected == 1                   # found ready: not loaded again
    assert first._seq >= 1 << 12 and second._seq >= 1 << 12        # each counts from a base of its own

    class Hitch(Game):
        def acks(self):
            return []                                              # loaded, but no frame for 2 s

    slow = Hitch()
    slow.matched = True
    with pytest.raises(cmdchannel.NotReady, match="did not answer"):
        cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=slow,
                           sleep=lambda s: None, clock=iter(range(0, 1000)).__next__)
    assert slow.injected == 0                                      # never loaded a second time

    class Gone(Game):
        """The log's ready line is an earlier game's with the same PID: no pipe until it is loaded."""

        def send(self, message):
            if not self.injected:
                raise OSError("no such pipe")
            super().send(message)

    gone = Gone()
    gone.matched = True
    assert cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=gone).ready()
    assert gone.injected == 1

    stale = FakeGame(matched=False)
    with pytest.raises(cmdchannel.NotReady, match="did not match"):
        cmdchannel.connect(1, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=stale,
                           wait_s=0.0)


def test_481_file_lock_is_exclusive_and_a_dead_owners_is_taken_over(tmp_path):
    import os
    import time

    path = tmp_path / "lock"
    with cmdchannel.FileLock(path):
        with pytest.raises(TimeoutError):
            with cmdchannel.FileLock(path, wait_s=0.05):
                pass
    assert not path.exists()
    old = (time.time() - 120, time.time() - 120)
    path.write_text("4242 abc")
    os.utime(path, old)                                            # two minutes old, its owner alive
    with pytest.raises(TimeoutError):
        with cmdchannel.FileLock(path, stale_s=30, wait_s=0.05, alive=lambda pid: True):
            pass
    assert path.read_text() == "4242 abc"                          # an old lock is not a dead one
    with cmdchannel.FileLock(path, stale_s=30, wait_s=0.05, alive=lambda pid: pid != 4242):
        assert path.read_text().split()[0] == str(os.getpid())
        path.write_text("777 someone-else")                        # taken over meanwhile
    assert path.exists()                                           # only its own lock is removed
    path.write_text("")
    os.utime(path, old)                                            # made, never filled in
    with cmdchannel.FileLock(path, stale_s=30, wait_s=0.05):
        pass


# --- reading the clock out of the executable -----------------------------------------------------

def _clock_image(pause_only=True, store=True):
    from cmdmap_helpers import build

    slots: dict = {}

    def pause(b):
        slots["singleton"] = b.blob(struct.pack("<Q", 0))
        at = b.here()
        head = b"\x80\x79\x49\x00\x74\x00" if pause_only else b"\x90" * 6
        return b.func(head + b.mov_rcx_rip(at + 6, slots["singleton"]) + b"\x48\x8b\x01"
                      + b.call_rax_off(0x2F0) + b"\xc3")

    def speed(b):
        slots["game"] = b.blob(struct.pack("<Q", 0))
        slots["setter"] = b.func((b"\x89\x91\xbc\x04\x00\x00" if store else b"\x90" * 6) + b"\xc3")
        at = b.here()
        return b.func(b"\x8b\x51\x28" + b.mov_rcx_rip(at + 3, slots["game"])
                      + b"\xe9" + struct.pack("<i", slots["setter"] - (at + 15)))

    data = build({"CPauseGame": ("session",), "CSetGameSpeedCommand": ("session",),
                  "CQuit": ("session",)},
                 extra_slots={"CPauseGame": pause, "CSetGameSpeedCommand": speed})
    return data, slots


def test_481_the_clock_is_found_in_the_image_by_shape_not_by_address():
    data, slots = _clock_image()
    found = cmdmap.clock_recipe(data)
    assert found["pause"]["singleton_rva"] == slots["singleton"]
    assert found["pause"]["paused_vtable_offset"] == 0x2F0 and found["pause"]["pause_only_field"] == 0x49
    assert found["speed"]["setter_rva"] == slots["setter"] and found["speed"]["global_rva"] == slots["game"]
    assert found["speed"]["speed_offset"] == 0x4BC and found["speed"]["field"] == 0x28


def test_481_negative_another_shape_bakes_nothing():
    found = cmdmap.clock_recipe(_clock_image(pause_only=False)[0])
    assert found["pause"] is None and found["speed"] is not None
    found = cmdmap.clock_recipe(_clock_image(store=False)[0])
    assert found["speed"] is None and found["pause"] is not None
    from cmdmap_helpers import build

    bare = cmdmap.clock_recipe(build({"CQuit": ("session",)}))
    assert bare["pause"] is None and bare["speed"] is None


def test_481_the_in_game_idlers_vtable_is_found_by_its_rtti_name():
    """The DLL calls the sink and pause getters only on an object with this vtable: in the menus
    the same global holds another class (rig 2026-12-25: it answered "not paused" at the main menu)."""
    from cmdmap_helpers import build

    data = build({"CQuit": ("session",)})
    classes = cmdmap.command_map(data)["classes"]
    assert cmdmap.class_vtable(data, ".?AVCQuit@@") == classes["CQuit"]["vtable"]
    assert cmdmap.class_vtable(data, cmdmap.INGAME_IDLER) is None      # not in this image: nothing baked
    assert cmdmap.INGAME_IDLER == ".?AVCInGameIdler@@"


# --- the DLL is not loaded into a game that is still starting -------------------------------------
# Rig 2026-12-25, crash hoi4_20261225_093220: loaded three seconds into the process, the DLL's
# Present hook was hooked over by the Steam overlay when the game made its swapchain, and the two
# called each other until the stack overflowed.

# #535
def test_481_the_dll_is_not_loaded_while_the_game_is_starting():
    class Game(FakeGame):
        def __init__(self):
            super().__init__(matched=None)

        def inject(self, dll):
            super().inject(dll)
            self.matched = True

    game = Game()
    with pytest.raises(cmdchannel.NotReady, match="started 3 s ago"):
        cmdchannel.connect(7, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=game,
                           starting_fn=lambda pid: "the game started 3 s ago; the DLL is loaded after 60 s")
    assert game.injected == 0
    # the control: the same game once it has settled
    assert cmdchannel.connect(7, pid_files=[], save=None, dll=Path("llmb_cmd.dll"), transport=game,
                              starting_fn=lambda pid: None).ready()
    assert game.injected == 1


@pytest.mark.skipif(os.name != "nt", reason="reads a Windows process's start time and windows")
def test_481_a_process_just_started_counts_as_starting():
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        assert "s ago" in cmdchannel.starting(child.pid)
        assert cmdchannel.starting(child.pid, settle_s=0.0) == "the game has no window yet"
    finally:
        child.kill()
    assert cmdchannel.starting(os.getpid(), settle_s=10 ** 9).startswith("the game started")
