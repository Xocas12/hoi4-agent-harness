"""Review findings on the live mailbox (memchannel.py): a timed-out post, one game hour ticking
inside a refine pass, a discovery scan slower than the mod's discovery window."""

from __future__ import annotations

from hoi4_harness import memchannel, modgen
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, MemChannel, Timeout


class Paused:
    """Wall time that moves with each sleep while the game stands still (the person paused)."""

    def __init__(self, game: FakeGame):
        self.game, self.t, self.running = game, 0.0, True

    def clock(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(seconds, 0.05)
        if self.running:
            self.game.advance(1)


def ready_channel(game: FakeGame, tmp_path, **kw) -> tuple[MemChannel, Paused]:
    wall = Paused(game)
    game.advance(2)
    ch = MemChannel(game.mem, "SOV", game.new_lines, tmp_path, clock=wall.clock, sleep=wall.sleep, **kw)
    assert ch.discover(timeout_s=500)
    return ch, wall


def acks(game: FakeGame) -> list[str]:
    return [line for line in game.vm.log if "|mb|ack|" in line]


def test_timeout_retracts_the_op_so_it_never_runs_late(tmp_path):
    """#F2: a Timeout means the order did not run and will not: the plan fallback is safe."""
    game = FakeGame(("SOV",), seed=61)
    ch, wall = ready_channel(game, tmp_path)
    wall.running = False                                   # the person paused the game
    got = ch.post(1, [4242], timeout_s=2.0)
    assert isinstance(got, Timeout) and got.retracted, got
    wall.running = True
    game.advance(3)
    assert not any("a0=4242" in line for line in acks(game)), acks(game)
    # and the channel still works afterwards
    ack = ch.post(1, [77], timeout_s=50)
    assert isinstance(ack, Ack) and ack.args[0] == 77 and ack.op == 1


def test_a_post_after_a_timeout_never_runs_the_old_op_with_new_arguments(tmp_path):
    """#F1: post(1,[111]) times out; post(2,[222]) with an hour ticking after its first write
    must not log op=1 with a0=222."""
    game = FakeGame(("SOV",), seed=67)
    ch, wall = ready_channel(game, tmp_path)
    wall.running = False
    assert isinstance(ch.post(1, [111], timeout_s=2.0), Timeout)
    writes = {"n": 0}
    real_write = game.mem.write

    def write(address, data):
        real_write(address, data)
        writes["n"] += 1
        if writes["n"] == 1:
            game.advance(1)                                 # an hour ticks mid-post
    game.mem.write = write
    wall.running = True
    got = ch.post(2, [222], timeout_s=50)
    game.mem.write = real_write
    game.advance(3)
    bad = [line for line in acks(game) if "|op=1|" in line and "a0=222" in line]
    assert bad == [], bad
    assert not any("a0=111" in line for line in acks(game))
    assert isinstance(got, Ack) and got.op == 2 and got.args[0] == 222, got


def test_a_late_ack_found_while_retracting_is_reported_as_an_ack(tmp_path):
    """The game ran the op just as the post gave up: the result says it ran (no fallback)."""
    game = FakeGame(("SOV",), seed=71)
    ch, wall = ready_channel(game, tmp_path)
    wall.running = False
    real_write = game.mem.write
    state = {"armed": False}

    def write(address, data):
        if state["armed"]:                                  # the hour ticks just before the retract
            state["armed"] = False
            game.advance(1)
        real_write(address, data)
    game.mem.write = write
    real_sleep = wall.sleep

    def sleep(seconds):
        real_sleep(seconds)
        if wall.t >= 2.0:
            state["armed"] = True
    ch.sleep = sleep
    got = ch.post(1, [5151], timeout_s=2.0)
    game.mem.write = real_write
    ran = [line for line in acks(game) if "a0=5151" in line]
    assert len(ran) == 1 and "|op=1|" in ran[0]
    assert isinstance(got, Ack) and got.op == 1 and got.args[0] == 5151, (got, ran)
    game.advance(3)
    assert len([line for line in acks(game) if "a0=5151" in line]) == 1   # never again
    ch.sleep, wall.running = real_sleep, True
    assert isinstance(ch.post(1, [6], timeout_s=50), Ack)


def test_a_dispatch_after_the_op_is_zeroed_runs_nothing_and_counts_as_retracted(tmp_path):
    """The hour ticks between zeroing the op and reading the ack cell: the game runs op 0."""
    game = FakeGame(("SOV",), seed=83)
    ch, wall = ready_channel(game, tmp_path)
    wall.running = False
    real_write = game.mem.write
    op_cell = ch.cells[memchannel.OP]

    def write(address, data):
        real_write(address, data)
        if address == op_cell and memchannel.decode(data, ch.encoding) == 0:
            def tick(_size):
                game.mem.on_read = None
                game.advance(1)
            game.mem.on_read = tick
    game.mem.write = write
    got = ch.post(1, [3131], timeout_s=2.0)
    game.mem.write = real_write
    assert isinstance(got, Timeout) and got.retracted, got
    lines = [line for line in acks(game) if f"seq={got.seq}|" in line]
    assert len(lines) == 1 and "|op=0|" in lines[0] and "ok=0" in lines[0]
    wall.running = True
    game.advance(3)
    assert not any("|op=1|" in x and "a0=3131" in x for x in acks(game))
    ack = ch.post(1, [9], timeout_s=50)
    assert isinstance(ack, Ack) and ack.seq == got.seq + 1 and ack.args[0] == 9


def test_a_post_while_an_op_is_pending_is_refused():
    """seq != ack in the helper's books (an unretracted timeout): no new op is written."""
    game = FakeGame(("SOV",), seed=89)
    game.advance(2)
    ch = MemChannel(game.mem, "SOV", game.new_lines, None, clock=game.clock(), sleep=game.sleeper(1))
    assert ch.discover(timeout_s=200)
    ch.expect[memchannel.SEQ] = 5                           # pending, as after an unknown outcome
    writes = len(game.mem.writes)
    got = ch.post(1, [1])
    assert isinstance(got, memchannel.NotReady) and "pending" in got.reason
    assert len(game.mem.writes) == writes


def test_one_hour_ticking_inside_a_refine_pass_does_not_fail_the_search(tmp_path):
    """#F3: the real game ticks while the helper reads candidates; the cells read after the
    tick are one step ahead of the log read before it, those before it equal the log."""
    game = FakeGame(("SOV",), seed=73)
    game.advance(2)
    ch = MemChannel(game.mem, "SOV", game.new_lines, tmp_path, clock=game.clock(),
                    sleep=game.sleeper(1))
    while ch.phase != "refine":
        ch.poll()
        game.advance(1)
    game.advance(1)                                         # the log moves: the next poll refines
    n = sum(len(c) for c in ch.cands.values())
    count = {"reads": 0}

    def on_read(_size):
        count["reads"] += 1
        if count["reads"] == n // 2:
            game.mem.on_read = None
            game.advance(1)
    game.mem.on_read = on_read
    ch.poll()
    game.mem.on_read = None
    assert count["reads"] >= n // 2
    assert ch.stats.failed_searches == 0, ch.reason
    assert ch.discover(timeout_s=200)
    assert ch.stats.failed_searches == 0


def test_a_scan_slower_than_the_discovery_window_still_finds_the_registers(tmp_path):
    """#F5: 800 game hours per full scan (more than MB_DISC_MAX_HOURS): the helper keeps the
    mod's discovery open and still converges."""
    game = FakeGame(("SOV",), seed=79, hours_per_mb=200.0)
    game.advance(2)
    ch = MemChannel(game.mem, "SOV", game.new_lines, tmp_path, clock=game.clock(),
                    sleep=game.sleeper(1))
    assert ch.discover(timeout_s=20000), ch.reason
    assert ch.stats.failed_searches == 0
    assert game.vm.hour > modgen.MB_DISC_MAX_HOURS
    assert ch.cells == {r: game.vm.countries["SOV"].vars[r] for r in memchannel.REGISTERS}
