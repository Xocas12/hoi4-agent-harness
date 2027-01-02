"""#1567: the pace control. With nobody playing, the game slows while an LLM country is behind and
runs fast while all keep up: by the speed command alone, never under 130 game days an hour, never
with a person in the game, never fighting a clock hold, and never waiting for a stuck seat."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, cli, clock, pacer, play_model, play_session, soak, speed5
from hoi4_harness import control_profile as CP
from hoi4_harness.clock import Clock, ClockHold, ClockTool
from hoi4_harness.game_calendar import day_number
from hoi4_harness.game_calendar import parse as parse_date
from hoi4_harness.pacer import Controller, Pacer, Seat, predicted
from test_481_clock_hold import FakeGame, Timer, _baked_args, channel

ROOT = Path(__file__).resolve().parents[1]

DAY0 = day_number("1942-01-01")


class Game(FakeGame):
    """A game on a PC that needs ``own_s`` seconds for a game hour, whatever the speed."""

    def __init__(self, own_s=0.24, speed=5):
        super().__init__(speed=speed - 1)
        self.own_s = own_s

    def run(self, seconds):
        gone = 0.0 if self.paused else seconds / (pacer.SPEED_SECONDS[self.speed] + self.own_s)
        self.hours += gone
        return gone


class Country:
    """A seat whose picture of the world is always ``lag`` wall seconds old."""

    def __init__(self, world, tag, lag, busy=True):
        self.world, self.tag, self.lag, self.busy = world, tag, lag, busy
        self.stuck = self.skip = self.every = None
        world.countries.append(self)

    def read(self, now):
        seen = now - self.lag
        if self.every:                                      # a save each ``every`` seconds
            seen = seen // self.every * self.every
        past = [h for t, h in self.world.history if t <= seen] or [self.world.history[0][1]]
        mark = past[-1]
        if self.stuck is not None:
            mark = self.stuck
        age = int((self.world.game.hours - mark) / 24)
        return {"tag": self.tag, "pid": 1, "t": now, "busy": self.busy, "skip": self.skip or "",
                "ages": {"sections": age, "pages": age}, "marks": {"sections": mark, "pages": mark}}


class World:
    def __init__(self, tmp_path, own_s=0.24, speed=5, start=True, crawls=False):
        self.crawls = crawls                                # the exception to 130 (test_1618)
        self.start = start                                  # False: the game's start is over (#1614)
        self.t, self.game = 1000.0, Game(own_s, speed)
        self.history, self.countries, self.pacers = [(0.0, 0.0)], [], []
        self.folder, self.log, self.rows, self.dead = tmp_path / "clock", [], [], set()
        self.speeds: list[int] = []
        self.gid = 7

    def seat(self, tag, lag, busy=True):
        c = Country(self, tag, lag, busy)
        mine = Clock(channel(self.game), clock.HARNESS, sleep=lambda s: None, game=lambda: self.gid)
        p = Pacer(mine, self.folder, tag, c, lambda: int(self.game.hours), log=self.log.append,
                  mark=lambda kind, **f: self.rows.append({"ts": self.t, "tag": tag, "kind": kind, **f}),
                  now=lambda: self.t, alive=lambda pid: True)
        p.controller.crawls = self.crawls
        if not self.start:
            p.controller.open = lambda: None
        self.pacers.append(p)
        return c, p

    def run(self, seconds):
        for _ in range(int(seconds / pacer.TICK_S)):
            self.t += pacer.TICK_S
            self.game.run(pacer.TICK_S)
            self.history.append((self.t, self.game.hours))
            for p in self.pacers:
                if p not in self.dead:
                    p.tick()
            self.speeds.append(self.game.speed + 1)
        return self.game.speed + 1

    def changes(self):
        return sum(a != b for a, b in zip([5, *self.speeds], self.speeds, strict=False))

    def said(self, text):
        return [line for line in self.log if text in line]


# --- slower while behind, faster while all keep up -------------------------------------------------

def test_1567_a_war_the_llms_cannot_follow_is_slowed_to_speed_2_and_not_under_130(tmp_path):
    w = World(tmp_path, start=False)                        # U1459T: 625 days an hour, 17 days old
    w.seat("GER", 96)
    w.seat("ENG", 30)
    assert w.run(1200) == 2
    assert min(w.speeds) == 2 and w.changes() <= 2          # two commands at most, then it stays
    assert {p[0] for p in w.game.posts()} == {"speed"}      # no pause, nothing else
    said = w.said(" to 2 (about ")
    assert said and "GER's sections are from a save" in said[0] and "203" in said[0]
    assert predicted(1, 0.24) < pacer.FLOOR < predicted(2, 0.24)


def test_1567_however_far_behind_it_never_goes_to_a_speed_under_130(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 400)                                      # 22 days old even at speed 2
    w.run(500)
    assert min(w.speeds) == 2 and w.changes() == 1


def test_1567_with_the_measured_save_rhythm_a_war_stays_at_speed_2(tmp_path):
    w = World(tmp_path)                                     # U1459T: a save read every 80 s, 40 s old
    ger, _ = w.seat("GER", 40)
    ger.every = 80
    w.run(1800)
    assert w.speeds[60:] == [2] * len(w.speeds[60:]) and w.changes() <= 3


def test_1567_a_little_behind_is_slowed_a_little(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 25)                                       # 4 days at speed 5, 3 at speed 4
    w.run(200)
    assert w.game.speed + 1 in (3, 4)


def test_1567_peace_and_a_quiet_front_run_at_full_speed(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 96, busy=False)
    assert w.run(600) == 5 and not w.game.posts()


def test_1567_it_speeds_up_step_by_step_once_all_keep_up(tmp_path):
    w = World(tmp_path)
    ger, _ = w.seat("GER", 96)
    w.run(300)
    assert w.game.speed + 1 == 2
    ger.busy = False                                        # the front goes quiet
    assert w.run(600) == 5
    steps = [s for i, s in enumerate(w.speeds) if i and s != w.speeds[i - 1]]
    assert steps == [2, 3, 4, 5] or steps == [3, 4, 5] or steps[-3:] == [3, 4, 5]
    assert w.said("every LLM country keeps up")


def test_1567_it_does_not_flap(tmp_path):
    w = World(tmp_path)                                     # 3 or 4 days old at speed 2
    w.seat("GER", 69)
    w.run(1500)
    assert w.changes() == 1 and w.game.speed + 1 == 2       # 6 or 7 at speed 3: it stays


def test_1567_the_wait_before_a_step_up_doubles_when_the_last_one_was_taken_back():
    c, now, speed, steps = Controller(), 0.0, 2, []
    while now < 7200:                                       # fine at speed 2, behind at any other
        now += 5
        c.ran(5, 5 / (pacer.SPEED_SECONDS[speed - 1] + 0.24))
        seat = {"tag": "GER", "busy": True, "ages": {"sections": 1 if speed == 2 else 8},
                "marks": {"sections": now}}
        new, _why = c.decide(now, speed, 5, [seat])
        if new != speed:
            c.speed_set(now, up=new > speed)
            steps.append((now, new))
            speed = new
    waits = [b[0] - a[0] for a, b in zip(steps, steps[1:], strict=False) if a[1] == 2]
    assert waits[:4] == [pytest.approx(x, abs=10) for x in (120, 240, 480, 600)]
    assert {s for _, s in steps} == {2, 3} and len(steps) <= 26


def test_1567_a_slow_pc_is_not_slowed_further(tmp_path):
    w = World(tmp_path, start=False, own_s=1.79)                         # U1459R: 84 days an hour at speed 5
    w.seat("GER", 600)
    assert w.run(1200) == 5 and not w.game.posts()


def test_1567_the_floor_is_worked_out_from_this_game_not_from_constants(tmp_path):
    w = World(tmp_path, start=False, own_s=0.8)                          # speed 2 would run at 115 here
    w.seat("GER", 400)
    w.run(600)
    assert w.game.speed + 1 == min(w.speeds) == 3 and predicted(2, 0.8) < pacer.FLOOR <= predicted(3, 0.8)


def test_1567_a_speed_that_turns_out_too_slow_is_left(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 150)
    w.run(300)
    assert w.game.speed + 1 == 2
    w.game.own_s = 0.9                                      # the late game: 107 days an hour here
    w.run(120)
    assert w.game.speed + 1 == 3 and w.said("under 130")
    w.run(600)
    assert w.game.speed + 1 == 3


def test_1567_a_waiting_planning_turn_slows_it_too():
    c = Controller()
    seats = [{"tag": "ENG", "busy": True, "ages": {"sections": 2, "turn": 20}, "marks": {"turn": "x"}}]
    for _ in range(6):
        c.ran(5, 5 / 0.24)
    speed, why = c.decide(100.0, 5, 5, seats)
    assert speed == 4 and "ENG's planning turn has been waiting for 20" in why
    assert c.slow_for == "ENG planning turns"


# --- who is not waited for -------------------------------------------------------------------------

def test_1567_a_stuck_seat_does_not_hold_the_game(tmp_path):
    w = World(tmp_path)
    w.seat("ENG", 10)
    ger, _ = w.seat("GER", 10)
    w.run(300)
    ger.stuck = w.game.hours                                # its save never moves again
    w.run(200)
    assert w.game.speed + 1 < 5
    assert w.run(1200) == 5
    assert len(w.said("GER's sections left out, so the game does not wait: not moved on")) == 1
    ger.stuck = None
    w.run(20)
    assert w.said("GER's sections count again")


def test_1567_a_seat_that_stops_is_left_out_and_its_part_taken_over(tmp_path):
    w = World(tmp_path)
    _, first = w.seat("GER", 96)                            # the slow one, and the owner
    w.seat("ENG", 10)
    w.run(300)
    assert w.game.speed + 1 == 2
    w.dead.add(first)                                       # its responder died: no more ticks
    assert w.run(900) == 5
    assert w.said("ENG's responder keeps the game's speed from here")
    assert len(w.said("GER left out, so the game does not wait: its responder is gone")) == 1


def test_1567_a_seat_closed_in_order_hands_over_at_once_and_the_last_one_restores(tmp_path):
    w = World(tmp_path)
    _, a = w.seat("GER", 96)
    _, b = w.seat("ENG", 96)
    w.run(300)
    assert w.game.speed + 1 == 2
    a.close()
    assert w.game.speed + 1 == 2                            # ENG still decides
    w.run(30)
    b.close()
    assert w.game.speed + 1 == 5 and w.said("no LLM country is left: back to game speed 5")
    posts = len(w.game.posts())
    w.run(60)                                               # closed: nothing more is sent
    assert len(w.game.posts()) == posts


@pytest.mark.parametrize("why", ["its LLM is offline", "it has no country of its own (it capitulated)"])
def test_1567_an_offline_seat_or_one_without_a_country_is_left_out(tmp_path, why):
    w = World(tmp_path)
    ger, _ = w.seat("GER", 200)
    ger.skip = why
    assert w.run(600) == 5 and not w.game.posts()
    assert len(w.said(f"GER left out, so the game does not wait: {why}")) == 1


# --- holds, and who else sets the speed ------------------------------------------------------------

def _hold(w, mode=clock.PAUSE, name="ger-plan"):
    return ClockHold(Clock(channel(w.game), clock.HARNESS, sleep=lambda s: None, game=lambda: w.gid),
                     name, w.folder, mode=mode, timer=Timer, now=lambda: w.t, alive=lambda pid: True)


@pytest.mark.parametrize("mode", [clock.PAUSE, clock.SLOW])
def test_1567_nothing_is_sent_during_a_hold_and_the_hold_restores_the_paced_speed(tmp_path, mode):
    w = World(tmp_path)
    ger, _ = w.seat("GER", 96)
    w.run(300)
    assert w.game.speed + 1 == 2
    hold = _hold(w, mode)
    assert hold.begin("a wake")
    sent, ger.busy = len(w.game.sent), False                # all would be well: a step up is due
    at = w.run(15)
    assert len(w.game.sent) == sent                         # not even a look at the clock
    assert at == (2 if mode == clock.PAUSE else 1)
    hold.end()
    assert w.game.speed + 1 == 2 and not w.game.paused
    w.run(5)
    assert not w.said("by hand")                            # a hold's own speed is nobody's hand
    assert w.run(600) == 5


def test_1567_a_paused_game_is_not_touched_or_counted(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 96)
    w.game.paused = True
    w.run(600)
    assert not w.game.posts()
    assert not json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8")).get("speeds")


def test_1567_a_speed_changed_by_hand_is_left_alone_until_the_clock_command(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 96)
    w.run(300)
    assert w.game.speed + 1 == 2
    w.game.speed = 3                                        # somebody watching presses +
    w.run(900)
    assert w.game.speed + 1 == 4 and len(w.said("by hand")) == 1
    w.game.speed = 4
    w.run(300)
    assert w.game.speed + 1 == 5 and len(w.said("by hand")) == 1
    pacer.asked(w.folder, 5, command=True)                  # hoi4-harness clock speed 5
    w.run(300)
    assert w.game.speed + 1 == 2


def test_1567_a_change_by_hand_before_any_of_ours_is_the_new_top_speed(tmp_path):
    w = World(tmp_path, start=False)
    w.seat("GER", 5)
    w.run(60)
    w.game.speed = 2
    w.run(600)
    assert w.game.speed + 1 == 3 and not w.game.posts()


def test_1567_the_llms_clock_tool_sets_the_top_speed(tmp_path):
    w = World(tmp_path)
    ger, _ = w.seat("GER", 96)
    w.run(300)
    assert w.game.speed + 1 == 2
    ger.lag = 5
    tool = ClockTool(Clock(channel(w.game), clock.HARNESS, sleep=lambda s: None, game=lambda: w.gid),
                     "GER", w.folder)
    assert tool.call({"action": "set_speed", "speed": 3})[0]
    w.run(600)
    assert w.game.speed + 1 == 3 and not w.said("by hand")
    assert json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8"))["top"] == 3


def test_1567_the_clock_command_sets_the_top_speed(tmp_path, monkeypatch, capsys):
    w = World(tmp_path)
    w.seat("GER", 96)
    w.run(300)
    w.game.speed = 3
    w.run(10)
    assert w.said("by hand")
    monkeypatch.setattr(clock, "for_session",
                        lambda *a, **k: Clock(channel(w.game), clock.HARNESS, sleep=lambda s: None))
    args = cli.build_parser().parse_args(["clock", "speed", "4", "--run", str(tmp_path)])
    assert cli.cmd_clock(args) == 0 and "speed 4" in capsys.readouterr().out
    rec = json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8"))
    assert rec["top"] == 4 and rec["hand"] is False


def test_1567_without_the_dll_it_says_so_once_and_goes_on_when_it_is_back(tmp_path):
    w = World(tmp_path)
    _, p = w.seat("GER", 96)
    live, p.clock._channel = p.clock._channel, lambda: None
    w.run(600)
    assert not w.game.posts() and len(w.said("the speed is left alone")) == 1
    p.clock._channel = live
    w.run(300)
    assert w.game.speed + 1 == 2


def test_1567_an_answer_that_comes_late_now_and_then_is_not_said(tmp_path):
    w = World(tmp_path)                                     # U1573A: 22 such lines in 24 minutes
    _, p = w.seat("GER", 96)
    w.run(300)
    live = p.clock._channel
    for _ in range(6):
        p.clock._channel = lambda: None
        w.run(10)
        p.clock._channel = live
        w.run(20)
    assert not w.said("the speed is left alone") and w.game.speed + 1 == 2


def test_1567_the_slowed_time_names_who_is_behind_now_not_who_was_first(tmp_path):
    w = World(tmp_path)
    sov, _ = w.seat("SOV", 96)
    eng, _ = w.seat("ENG", 20)
    w.run(300)
    sov.lag, eng.lag = 20, 96
    w.run(600)
    slowed = json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8"))["slowed"]
    assert slowed["ENG sections"] > slowed["SOV sections"] > 0


def test_1567_a_file_another_process_reads_is_written_a_moment_later(tmp_path, monkeypatch):
    path, real, refused = tmp_path / "ger.seat", clock.os.replace, []

    def replace(a, b):
        if len(refused) < 3:
            refused.append(1)
            raise PermissionError(5, "Access is denied")
        real(a, b)

    monkeypatch.setattr(clock.os, "replace", replace)
    clock._write_whole(path, {"a": 1})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}
    refused.clear()
    monkeypatch.setattr(clock, "REPLACE_TRIES", 2)
    with pytest.raises(PermissionError):
        clock._write_whole(path, {"a": 2})
    assert [p.name for p in tmp_path.iterdir()] == ["ger.seat"]      # nothing left behind


def test_1579_a_median_over_its_limit_slows_a_war_nobody_is_far_behind_in(tmp_path):
    w = World(tmp_path, start=False, own_s=0.24, speed=3)                # 341 days an hour, 5 days old
    for tag in ("GER", "SOV", "FRA"):
        w.seat(tag, 55)
    w.run(300)
    assert w.game.speed + 1 == 2 and w.said("game days old at the median (limit 3)")
    assert w.run(900) == 2                                  # 3 at speed 2, so 5 at speed 3: no step


def test_1579_one_old_seat_of_four_does_not_move_the_median(tmp_path):
    w = World(tmp_path, start=False, speed=3)
    for tag, lag in (("GER", 30), ("SOV", 30), ("FRA", 30), ("ENG", 60)):
        w.seat(tag, lag)                                    # 2 and 5 days: 3 and 7 at speed 4
    assert w.run(600) == 3 and not w.game.posts()


def test_1579_it_steps_up_in_war_when_the_ages_would_stay_within_the_limits():
    def after(ages, speed=2, seconds=200):
        c = Controller()
        for i in range(seconds // 5):
            c.ran(5, 5 / (pacer.SPEED_SECONDS[speed - 1] + 0.24))
            seats = [{"tag": f"T{n}", "busy": True, "marks": {m: i for m in row}, "ages": dict(row)}
                     for n, row in enumerate(ages(i))]
            new, _why = c.decide(1000.0 + 5 * i, speed, 5, seats)
            if new != speed:
                return new
        return speed

    # a sawtooth of saves: one seat or another is always at 3 or near it, never all young at once
    saw = lambda i: [{"sections": (i + n) % 4, "pages": 4} for n in range(4)]     # noqa: E731
    assert after(saw) == 3
    assert after(saw, seconds=100) == 2                          # not before the window is full
    assert after(lambda i: [{"sections": 2}] * 4) == 2           # 3.4 at speed 3: over 3
    # whole days: a median of "2" with two of five at 1 is 1.7, and 2.8 at speed 3
    assert after(lambda i: [{"sections": 1}] * 2 + [{"sections": 2}] * 3) == 3
    assert after(lambda i: [{"sections": 1}] * 3 + [{"sections": 5}]) == 2     # 8.4: over 7
    assert after(lambda i: [{"sections": 1, "pages": 7}] * 4) == 2             # 11.8: over 10
    assert after(lambda i: [{"sections": 1, "turn": 10}] * 4) == 2             # 16.8: over 15
    assert after(lambda i: [{"sections": 1, "pages": 5, "turn": 8}] * 4) == 3


def test_1579_a_seat_file_that_cannot_be_written_is_counted_and_the_tick_goes_on(tmp_path, monkeypatch):
    w = World(tmp_path)
    _, ger = w.seat("GER", 96)
    w.seat("ENG", 10)
    w.run(60)
    real = pacer.game_clock._write_whole

    def write(path, row):
        if path.name == "ger.seat":
            raise PermissionError(5, "Access is denied")
        real(path, row)

    monkeypatch.setattr(pacer.game_clock, "_write_whole", write)
    w.run(10)
    monkeypatch.undo()
    w.run(300)
    assert w.game.speed + 1 == 2 and not w.said("PermissionError") and ger._failed == 2
    rec = json.loads((w.folder / pacer.RECORD).read_text(encoding="utf-8"))
    assert pacer.totals(rec)[-1] == "seat file writes that failed after every retry: 2 (GER 2)"


def test_1583_speed_1_is_never_chosen_whatever_was_seen_there():
    """U1573B: "game speed 3 to 1 (about 223 game days an hour)": speed 1 cannot run over 75."""
    c, seat = Controller(), {"tag": "FRA", "busy": True, "ages": {"sections": 20}, "marks": {}}
    for now in range(0, 30, 5):
        c.ran(5, 7)                                         # 210 days an hour, put down to speed 1
        c.decide(now, 1, 5, [{**seat, "ages": {}}])
    assert c.expected(1, 30) <= 75
    c.speed_set(30)
    for now in range(30, 200, 5):
        c.ran(5, 11)                                        # 330 at speed 3
        speed, why = c.decide(now, 3, 5, [seat])
        if speed != 3:
            break
    assert speed == 2 and "FRA's sections" in why


def test_1583_a_speed_set_by_command_starts_the_figures_anew(tmp_path):
    w = World(tmp_path, own_s=0.24, speed=1)
    _, ger = w.seat("GER", 10)
    w.run(40)
    w.game.speed = 4                                        # as `hoi4-harness clock speed 5` does:
    pacer.asked(w.folder, 5, command=True)                  # the command, then the record
    w.run(25)
    assert ger.controller.pace() == pytest.approx(625, rel=0.1)


def test_1567_a_command_that_did_not_take_is_sent_again_and_is_nobodys_hand(tmp_path):
    w = World(tmp_path)
    _, p = w.seat("GER", 96)
    real, lost = p.clock.set_speed, []

    def once(speed):
        if lost:
            return real(speed)
        lost.append(speed)
        return None                                         # acknowledged, and nothing changed

    p.clock.set_speed = once
    w.run(600)
    assert lost == [2] and w.game.speed + 1 == 2 and not w.said("by hand")


def test_1567_another_game_starts_from_its_own_speed(tmp_path):
    w = World(tmp_path)
    w.seat("GER", 5)
    w.run(100)
    w.gid, w.game.speed = 8, 3
    w.run(300)
    assert w.game.speed + 1 == 4 and not w.said("by hand")


# --- what a seat reads from its responder ----------------------------------------------------------

def _responder(**kw):
    r = SimpleNamespace(tag="GER", _job=None, _job_thread=None, _plan_ended=1.0, war=True,
                        date="1942-03-01", sight=SimpleNamespace(tree=SimpleNamespace(
                            last=SimpleNamespace(save_date="1942-02-20"),
                            last_pages=("1942-02-09", "x"))),
                        llm_health=SimpleNamespace(state="online"),
                        perception=SimpleNamespace(ledger=SimpleNamespace(capitulated={})))
    r.__dict__.update(kw)
    r._now_date, r.at_war = (lambda: r.date), (lambda: r.war)
    return r


def test_1567_a_seats_ages_come_from_its_saves_pages_and_planning_turns():
    r = _responder(_job=object())
    seat = Seat(r)
    row = seat.read(1.0)
    assert row["ages"] == {"sections": 9, "pages": 20, "turn": 0} and row["busy"]
    r.date = "1942-03-11"
    assert seat.read(2.0)["ages"]["turn"] == 10
    r._plan_ended, r._job = 2.0, None                       # the turn finished
    row = seat.read(3.0)
    assert "turn" not in row["ages"] and row["busy"]
    r.date = "1942-03-22"                                   # nothing to plan for 11 days: quiet
    assert not seat.read(4.0)["busy"]
    r._job = object()
    assert seat.read(5.0)["ages"]["turn"] == 0
    r.war = False
    assert not seat.read(6.0)["busy"]


def test_1567_a_seat_offline_or_capitulated_says_so():
    assert not Seat(_responder()).read(1.0)["skip"]
    assert "offline" in Seat(_responder(llm_health=SimpleNamespace(state="offline"))).read(1.0)["skip"]
    gone = SimpleNamespace(ledger=SimpleNamespace(capitulated={"GER": "1942-02-01"}))
    assert "capitulated" in Seat(_responder(perception=gone)).read(1.0)["skip"]
    bare = Seat(_responder(sight=None, llm_health=None, perception=None)).read(1.0)
    assert bare["ages"] == {} and bare["skip"] == ""


def test_1567_the_real_responder_has_what_a_seat_reads(tmp_path):
    """The names Seat reads, on the real classes: a rename would leave every age out in silence."""
    import inspect

    from hoi4_harness import perception, responder, world_file

    src = inspect.getsource(responder.Responder)
    for name in ("self._plan_ended =", "self._job =", "self._job_thread =", "self.llm_health =",
                 "def at_war(", "def _now_date("):
        assert name in src, name
    tree = inspect.getsource(world_file)
    assert "self.last_pages" in tree and "save_date" in tree
    assert isinstance(perception.Perception(None, "GER").ledger.capitulated, dict)
    assert alerts.URGENT


def test_1567_the_hour_comes_from_the_games_log(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("[10:00:00][1942.01.01.05][a.cpp:1]: x\n[10:00:01][1942.01.02.13][a.cpp:1]: y\n",
                   encoding="utf-8")
    assert pacer.log_hour(log) == (DAY0 + 1) * 24 + 13
    assert pacer.log_hour(tmp_path / "none") is None and pacer.log_hour(None) is None
    assert parse_date("1942.01.02.13") == (1942, 1, 2)


# --- the report ------------------------------------------------------------------------------------

def test_1567_the_totals_give_the_pace_the_reasons_and_the_ages_at_each_speed(tmp_path):
    w = World(tmp_path, start=False)
    w.seat("GER", 96)
    w.run(1500)
    w.pacers[0].close()
    total = [r for r in w.rows if r.get("step") == "total"][-1]["total"]
    text = "\n".join(pacer.totals(total))
    assert "under 130 game days an hour" in text and "below the top speed for" in text
    assert "GER sections" in text
    assert "speed 2:" in text and "at 203 game days an hour" in text and "speed 5:" in text
    assert "sections median 5" in text.split("speed 2:")[1]
    assert w.said("speed 2:")
    rows = [{"ts": 1.0, "kind": "tick", "tag": "GER", "hour": "1942.01.01.01"}, *w.rows]
    rep = {"GER": speed5.measure(rows)}
    assert "pace control:" in speed5.text(rep) and "speed 2:" in speed5.text(rep)
    assert speed5.measure(rows[:1])["pace"] == []


# --- the setting -----------------------------------------------------------------------------------

def test_1567_the_setting_in_control_env_file_and_flag(tmp_path):
    assert CP.parse("commander").pace == "auto" and "pace=" not in CP.parse("commander").text()
    p = CP.parse("commander,pace=off")
    assert p.pace == "off" and CP.parse(p.text()) == p
    assert CP.resolve(environ={CP.ENV: "pace=off"}).pace == "off"
    path = tmp_path / "control.json"
    path.write_text(json.dumps({"preset": "general", "pace": "off"}), encoding="utf-8")
    assert CP.load_file(path).pace == "off"
    assert CP.resolve("micro=ai", path, environ={}).pace == "off"
    assert CP.resolve("micro=ai,pace=auto", path, environ={}).pace == "auto"
    CP.save(tmp_path / "run", p)
    assert CP.load_file(tmp_path / "run" / CP.FILE_NAME).pace == "off"
    with pytest.raises(CP.ControlError, match="pace"):
        CP.parse("commander,pace=fast")
    parser = cli.build_parser()
    for sub in (["play-ai", "--me", "HAI", "--ai", "GER"], ["baked", "--tag", "GER", "--game-dir", "x"]):
        assert pacer.setting(parser.parse_args(sub)) == "auto"
        assert pacer.setting(parser.parse_args(sub), p) == "off"
        assert pacer.setting(parser.parse_args([*sub, "--pace", "auto"]), p) == "auto"
        with pytest.raises(SystemExit):
            parser.parse_args([*sub, "--pace", "fast"])
    assert any(line.strip().startswith("pace=off") for line in CP.describe(p))


def test_1567_control_prints_the_setting(capsys, monkeypatch):
    monkeypatch.delenv(CP.ENV, raising=False)
    parser = cli.build_parser()
    args = parser.parse_args(["control", "--control", "commander", "--user-dir", ".", "--pace", "off",
                              "--json"])
    assert cli.cmd_control(args) == 0 and json.loads(capsys.readouterr().out)["pace"] == "off"


def test_1567_play_ai_and_the_window_hand_the_setting_on(tmp_path):
    from test_688_flag_handoff import _responder_argvs, _value

    for argv in _responder_argvs(tmp_path, clock_owner="harness", pace="off").values():
        assert _value(argv, "--pace") == "off"
    base = play_model.defaults()
    c = play_model.Choices(me="HAI", ais=["GER"])
    assert base["pace"] == "auto" and "--pace" not in play_model.argv(c, base)
    c.pace = "off"
    line = play_model.argv(c, base)
    assert line[line.index("--pace") + 1] == "off"
    import inspect

    assert '"pace": self.pace' in inspect.getsource(play_session.Session)


def test_1567_the_setup_window_has_no_pace_field():
    """A game started from the setup window always has a player, so the setting would do nothing
    there: no field, and a pace already saved in the choices is kept as it is."""
    import inspect

    from hoi4_harness import setup_gui

    text = inspect.getsource(setup_gui)
    assert "Speed when nobody plays" not in text and "v_pace" not in text
    assert not hasattr(play_model, "PACE")
    assert "setup window" not in (ROOT / "docs" / "control-levels.md").read_text(
        encoding="utf-8").split("## Pace")[1].split("##")[0].replace("The setup window has no field", "")


def test_1567_a_soak_keeps_its_speed_and_the_strict_one_runs_the_defaults(tmp_path):
    rig = soak.BL.RigPaths(user_dir=tmp_path, dll=tmp_path / "x.dll", game_dir=None)
    plan = soak.Plan(save="a.hoi4", ais=["GER"], seat=None, end_date="1942-01-01",
                     extra=["--pace", "auto"])
    argv = soak.play_ai_argv(plan, "a.hoi4", rig, tmp_path, first=True)
    assert argv[argv.index("--pace") + 1] == "off"
    assert cli.build_parser().parse_args(argv[3:]).pace == "auto"       # the operator's own, last
    plan.strict, plan.extra = True, []
    assert "--pace" not in soak.play_ai_argv(plan, "a.hoi4", rig, tmp_path, first=True)


# --- only a game nobody plays ----------------------------------------------------------------------

def _setup(tmp_path, person, owner=None, pace=None, dll=True):
    args = _baked_args(tmp_path, pace=pace)
    args.clock = owner
    if not dll:
        args.command_dll = None
    said: list[str] = []
    held = cli._clock_setup(args, "GER", person, tmp_path, tmp_path, lambda s: None)
    made = cli._pacer_setup(args, "GER", person, _responder(mark=lambda *a, **k: None), held.game,
                            tmp_path, tmp_path, None, said.append)
    if made is not None:
        made._stop.set()
    return made, " ".join(said)


def test_1567_a_person_in_the_game_means_no_pacer_at_all(tmp_path):
    made, said = _setup(tmp_path, None)
    assert isinstance(made, Pacer) and "pace=auto" in said
    assert made.clock.timeout < 5 and made.folder == tmp_path / "clock"
    assert _setup(tmp_path, "HAI")[0] is None                       # the person's clock
    made, said = _setup(tmp_path, "HAI", owner="harness")           # a rehearsal with a person in it
    assert made is None and "a person is in the game" in said
    assert _setup(tmp_path, None, owner="player")[0] is None
    made, said = _setup(tmp_path, None, pace="off")
    assert made is None and "pace=off" in said
    assert _setup(tmp_path, None, dll=False)[0] is None


def test_1567_the_responder_closes_its_pacer_after_its_holds():
    import inspect

    from hoi4_harness.responder import Responder

    src = inspect.getsource(Responder.close)
    assert src.index("self.clock_tool") < src.index("self.pacer") and Responder.pacer is None


def test_1567_the_thread_survives_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(pacer, "TICK_S", 0.01)
    w = World(tmp_path)
    _, p = w.seat("GER", 5)
    p.seat = SimpleNamespace(read=lambda now: 1 / 0)
    p.start()
    import time

    end = time.monotonic() + 5
    while not w.said("ZeroDivisionError") and time.monotonic() < end:
        time.sleep(0.01)
    p.close()
    assert len(w.said("ZeroDivisionError")) == 1
