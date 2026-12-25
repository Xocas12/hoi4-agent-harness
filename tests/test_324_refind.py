"""#324: when the channel is lost it finds itself again instead of disabling for good; a paused
game is not a lost channel; repeated failures back off and recover."""

from __future__ import annotations

from hoi4_harness import memchannel, modgen
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import Ack, NotReady
from memgame_helpers import channel, poll_until, ready


def _attached(seed: int, tmp_path, **kw):
    game = FakeGame(("SOV",), seed=seed, rate=kw.pop("rate", 2.0), **kw)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    ready(game, ch)
    assert isinstance(ch.post(1, [11]), Ack)
    return game, ch


def test_324_after_a_reload_the_guard_fails_and_the_cells_are_found_again(tmp_path):
    game, ch = _attached(5, tmp_path)
    old = dict(ch.cells)
    game.reload()                                      # every node freed, new ones elsewhere
    mark = len(game.mem.writes)
    took = ready(game, ch)
    assert ch.cells == game.cells("SOV") and not set(ch.cells.values()) & set(old.values())
    assert ch.metrics["refinds"] == 1 and "carries its name" in ch.metrics["last_failure"]
    assert not {a for a, _ in game.mem.writes[mark:]} & set(old.values())
    assert isinstance(ch.post(1, [12]), Ack)
    assert took < 10


def test_324_after_a_reload_that_leaves_the_old_nodes_intact_the_stale_cells_are_noticed(tmp_path):
    """The freed nodes still carry their names and hold their last values: the beacon stands
    still while game.log moves on, which starts the re-find; nothing is written to them."""
    game, ch = _attached(7, tmp_path, log_lag=(0.4, 4.0), bursts=True)
    old = dict(ch.cells)
    game.reload(keep_old=True)
    mark = len(game.mem.writes)
    took = poll_until(game, ch.poll, lambda: ch.metrics["refinds"] == 1 and ch.ready())
    assert ch.cells == game.cells("SOV") and ch.cells != old
    assert ch.metrics["refinds"] == 1 and "beacon" in ch.metrics["last_failure"]
    assert not {a for a, _ in game.mem.writes[mark:]} & set(old.values())
    assert took < 30


def test_324_the_refind_reads_the_old_beacons_memory_first(tmp_path):
    game, ch = _attached(9, tmp_path, scan_s=21.0)
    game.reload()
    ready(game, ch)
    report = ch.locator.reports[-1]
    assert report["passes"] == ["beacon:near"], report
    assert report["scan_s"] < 21.0


def test_324_a_paused_game_gives_not_ready_and_no_refind(tmp_path):
    game, ch = _attached(13, tmp_path, log_lag=(0.4, 4.0))
    locates = ch.locator.locates
    game.pause()
    poll_until(game, ch.poll, lambda: ch.state == "paused", limit_s=30)
    got = ch.post(1, [5])
    assert isinstance(got, NotReady) and got.reason == "game paused"
    sleep = game.sleeper()
    for _ in range(2000):                              # 100 s paused
        ch.poll()
        sleep(0.05)
    assert ch.state == "paused" and ch.locator.locates == locates and ch.metrics["refinds"] == 0
    assert ch.status() == "game paused"
    game.resume()
    poll_until(game, ch.poll, lambda: ch.state == "ready", limit_s=30)
    assert isinstance(ch.post(1, [6]), Ack)


def test_324_ending_discovery_and_the_echo_wait_for_an_unpause(tmp_path):
    game = FakeGame(("SOV",), seed=15, rate=1.0)
    game.advance(2)
    game.pause()
    ch = channel(game, run_dir=tmp_path)
    sleep = game.sleeper()
    for _ in range(1200):                              # 60 s paused: located, nothing more
        ch.poll()
        sleep(0.05)
    assert ch.state == "ending_disc" and ch.metrics["backoffs"] == 0
    game.resume()
    ready(game, ch, limit_s=30)


def test_324_failures_back_off_and_recover_and_never_disable(tmp_path):
    """The mailbox switch is off at first (no beacon anywhere): the channel backs off 10, 20,
    40, 80, 160, then 300 s; once the switch is on it attaches at the next try."""
    # chatter: the rest of the mod logs, as a real game does (#370: without any LLMB line the
    # channel waits and does not scan at all)
    game = FakeGame(("SOV",), seed=19, live=False, rate=2.0, chatter=True)
    game.advance(3)
    ch = channel(game, run_dir=tmp_path)
    delays = []
    sleep = game.sleeper()
    while len(delays) < 7:
        ch.poll()
        if ch.state == "backoff" and (not delays or delays[-1][0] != ch.retry_at):
            delays.append((ch.retry_at, round(ch.retry_at - game.t)))
        sleep(0.5)
    assert [d for _, d in delays] == [10, 20, 40, 80, 160, 300, 300]
    assert ch.state == "backoff" and "backing off" in ch.status() and game.mem.writes == []
    game.vm.load(modgen.mailbox_config(True))         # the switch comes on
    took = ready(game, ch, limit_s=400)
    assert took <= 300 + 10
    assert ch.metrics["attaches"] == 1 and ch._backoff_n == 0
    assert isinstance(ch.post(1, [3]), Ack)


def test_324_an_ack_timeout_by_game_hours_starts_a_refind(tmp_path):
    """No ack within 3 game hours while the game runs: the op is taken back and the cells are
    found again (here they were fine, so the same cells come back)."""
    game, ch = _attached(21, tmp_path)
    # the seq and ack cells the channel holds are copies the mod never reads (named nodes far
    # away): the beacon keeps moving, the ack never comes
    copies = {}
    for address in game.decoy_nodes:
        name = game.mem.peek(address - 32, 16).rstrip(b"\0").decode()
        if name in (memchannel.SEQ, memchannel.ACK):
            copies.setdefault(name, address)
    for address in copies.values():
        game.mem.poke(address, memchannel.encode(3, 100000))
    ch.cells.update(copies)
    got = ch.post(1, [77], timeout_s=60)
    assert isinstance(got, memchannel.Timeout) and got.retracted, got
    assert got.wall_s < 10                             # 3 game hours at 2 h/s, not the 60 s
    assert ch.metrics["refinds"] == 1 and "no ack" in ch.metrics["last_failure"]
    ready(game, ch)
    assert ch.cells == game.cells("SOV")
    assert not any("a0=77" in line for line in game.vm.log)
