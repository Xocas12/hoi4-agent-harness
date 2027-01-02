"""#1585 (U1573B): a responder that is asked to stop gives its fleets and wings back to the game's
AI first, before any part of its closing that can wait on heavy work.

ENG's stop in U1573B handed back 35 s after play-ai's ask (3 s in U1459T): the release came
after the clock parts, the pacer, the perception's stop and the plan files, each of which can
wait for a save pass, a tree build or the channel. The game's AI had no orders for ENG's units
all that while."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from hoi4_harness import responder
from test_1458_lease_thread import Keepers


def test_1585_the_release_comes_before_the_slow_parts_of_closing(tmp_path, monkeypatch):
    from test_baked_chat import World

    keepers = Keepers(monkeypatch, "SOV")
    r = World(tmp_path, monkeypatch).responder("SOV")
    r.start_leases()
    seen: list[tuple[str, bool]] = []

    def slow(name):
        def stop():
            seen.append((name, "filter release" in keepers.calls))
            time.sleep(1.0)                     # a save pass or a tree build in the way
        return stop

    r.perception = SimpleNamespace(stop=slow("perception"))
    r.pacer = SimpleNamespace(close=slow("pacer"))
    began = time.monotonic()
    released: list[float] = []
    real = r._release_ai_filter

    def timed():
        real()
        released.append(time.monotonic() - began)

    monkeypatch.setattr(r, "_release_ai_filter", timed)
    r.close()
    assert "filter release" in keepers.calls
    assert released and released[0] < 0.9, released          # not after the slow parts
    assert seen and all(done for _name, done in seen), seen  # each slow part found it done
    assert keepers.calls.count("filter release") == 1


def test_1585_the_tick_loop_hands_back_as_soon_as_the_quit_file_is_seen(tmp_path, monkeypatch):
    """The stop may come while a turn holds the tick: the hand-back does not wait for the tick
    to end, it is made by the loop's own watch of the quit file."""
    from hoi4_harness import cli
    from hoi4_harness.responder_watch import QUIT_FILE

    handed = threading.Event()
    done = threading.Event()

    class Busy:
        kick = threading.Event()
        steady_save = None

        def start_leases(self):
            return self

        def tick(self):
            done.wait(5.0)                      # a 66 s decide turn, in short

        def hand_back(self):
            handed.set()

        def close(self):
            pass

    t = threading.Thread(target=cli._run_responder, args=(Busy(), tmp_path, lambda line: None),
                         kwargs={"tick_s": 0.1}, daemon=True)
    t.start()
    time.sleep(0.3)
    (tmp_path / QUIT_FILE).write_text("", encoding="utf-8")
    assert handed.wait(2.0), "the hand-back waited for the tick"
    done.set()
    t.join(5.0)
    assert not t.is_alive()


assert responder.RELEASE_WAIT_S <= 2.0
