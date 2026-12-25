"""#324: one scan per game, shared by every responder (the 12-17 run scanned 8 GB per country,
three times each), and a scan that never blocks a poll or a post."""

from __future__ import annotations

import threading
import time

from hoi4_harness import memchannel
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.memchannel import NotReady
from memgame_helpers import session, session_ready


def test_324_two_channels_in_two_processes_make_exactly_one_locate(tmp_path):
    game = FakeGame(("GER", "SOV"), seed=3, rate=2.0, scan_s=21.0)
    game.advance(3)
    cache = tmp_path / "rig"
    ger = session(game, ("GER",), tmp_path / "ger", cache_dir=cache)    # responder GER
    sov = session(game, ("SOV",), tmp_path / "sov", cache_dir=cache)    # responder SOV
    session_ready(game, ger)
    took = session_ready(game, sov)
    assert ger.locator.locates == 1 and sov.locator.locates == 0
    assert sov.locator.cache_loads == 1 and sov.channels["SOV"].metrics["source"] == "cache"
    assert sov.channels["SOV"].cells == game.cells("SOV")
    assert took < 21.0                                      # the echo only, no scan
    assert list(cache.glob("memcells-4242-*.json"))


def test_324_a_restarted_harness_loads_the_cache_and_a_stale_cache_is_not_trusted(tmp_path):
    game = FakeGame(("SOV",), seed=5, rate=2.0, scan_s=21.0)
    game.advance(3)
    first = session(game, ("SOV",), tmp_path / "a", cache_dir=tmp_path)
    session_ready(game, first)
    restarted = session(game, ("SOV",), tmp_path / "b", cache_dir=tmp_path)
    started = game.t
    restarted.poll()
    assert restarted.channels["SOV"].state in ("echo", "ready")        # attached at the first poll
    assert game.t - started < 0.1 and restarted.locator.locates == 0
    session_ready(game, restarted)
    game.reload()                                            # the cache now names freed nodes
    third = session(game, ("SOV",), tmp_path / "c", cache_dir=tmp_path)
    session_ready(game, third)
    assert third.locator.locates == 1 and third.channels["SOV"].cells == game.cells("SOV")


class SlowMemory:
    """A FakeMemory whose big reads block until released: a scan that takes as long as needed."""

    def __init__(self, mem):
        self.mem, self.gate = mem, threading.Event()
        self.pid, self.image, self.create_time = mem.pid, mem.image, mem.create_time

    def regions(self):
        return self.mem.regions()

    def read(self, address, size):
        if size > 4096:
            self.gate.wait(10)
        return self.mem.read(address, size)

    def write(self, address, data):
        self.mem.write(address, data)


def test_324_poll_and_post_return_at_once_while_the_locate_runs_in_its_thread(tmp_path):
    game = FakeGame(("SOV",), seed=7)
    game.advance(3)
    game.mem.on_read = None
    slow = SlowMemory(game.mem)
    s = memchannel.Session(slow, ["SOV"], game.new_lines, None, tmp_path, threaded=True)
    started = time.monotonic()
    states = [s.poll()["SOV"] for _ in range(5)]
    got = s.channels["SOV"].post(1, [1])
    with s.lock:
        pass
    assert time.monotonic() - started < 1.0
    assert states[-1] == "locating" and isinstance(got, NotReady) and "locating" in got.reason
    assert s.locator.busy()
    slow.gate.set()
    deadline = time.monotonic() + 10
    while s.locator.busy() and time.monotonic() < deadline:
        time.sleep(0.01)
    s.poll()
    assert s.channels["SOV"].state in ("ending_disc", "echo")
    assert s.channels["SOV"].cells == game.cells("SOV")
