"""#679: play-ai's finish() asks each responder to stop (its quit file) and waits before it
terminates one, and a responder so stopped runs close(), which releases a clock hold it has on
the game."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from hoi4_harness import cli, play_session
from hoi4_harness.responder_watch import QUIT_FILE, STOP_FILE


class Hold:
    """A clock hold this process put on the game (clock.ClockHold stands-in)."""

    def __init__(self):
        self.held = True

    def close(self):
        self.held = False


class FakeResponder:
    def __init__(self):
        self.kick = threading.Event()
        self.ticks = 0
        self.clock_hold = Hold()

    def tick(self):
        self.ticks += 1

    def start_leases(self):                 # #1458: the loop starts the leases' thread
        return self

    def close(self):                        # Responder.close: the clock parts are closed
        self.clock_hold.close()


def test_679_a_responder_asked_to_stop_releases_the_clock_hold(tmp_path):
    responder = FakeResponder()
    said: list[str] = []
    result: dict = {}
    loop = threading.Thread(target=lambda: result.update(code=cli._run_responder(
        responder, tmp_path, said.append, tick_s=60.0)), daemon=True)
    loop.start()
    time.sleep(0.3)
    assert responder.clock_hold.held and loop.is_alive()
    (tmp_path / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
    loop.join(5)
    assert not loop.is_alive() and result["code"] == 0
    assert not responder.clock_hold.held                       # close() ran: the hold is released
    assert any("asked this responder to stop" in line for line in said)
    assert not (tmp_path / QUIT_FILE).exists()


def test_679_finish_asks_first_and_waits_before_it_terminates(tmp_path):
    session = play_session.Session("POL", ["GER", "SOV"], game_dir=tmp_path, user_dir=tmp_path / "u",
                                   run_root=tmp_path / "runs", out=lambda line: None,
                                   running=lambda: False, launch_game=False)
    events: list[tuple[str, str, float]] = []

    def child(tag, obeys):
        quit_file = session.dir / tag.lower() / QUIT_FILE

        def poll():
            if quit_file.exists() and not any(e[:2] == ("asked", tag) for e in events):
                events.append(("asked", tag, time.monotonic()))
            return 0 if obeys and quit_file.exists() else None

        return SimpleNamespace(poll=poll, terminate=lambda: events.append(
            ("terminated", tag, time.monotonic())))

    ger, sov = child("GER", True), child("SOV", False)
    session.responders = {"GER": (ger, None, 0), "SOV": (sov, None, 0)}
    session.children = [ger, sov]
    session.finish()
    for tag in ("ger", "sov"):                       # asked, and not restarted by the watchdog
        assert (session.dir / tag / QUIT_FILE).exists() and (session.dir / tag / STOP_FILE).exists()
    asked = {tag: t for kind, tag, t in events if kind == "asked"}
    killed = {tag: t for kind, tag, t in events if kind == "terminated"}
    assert set(asked) == {"GER", "SOV"}
    # SOV did not stop by itself: terminated only after the wait (RESPONDER_STOP_S, 0.3 in tests)
    assert killed["SOV"] - asked["SOV"] >= 0.25
