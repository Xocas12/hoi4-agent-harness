"""#1564: the responder keeps its live link when the session also has a command DLL.

In the war run U1459S (6205b98b) ``_baked_chat`` made its LiveLink, gave the delivery
``lambda: link.session``, and then bound ``link`` again to the command DLL's cmdchannel.Link for
the save guard (#1557). Every delivery then raised ``AttributeError: 'Link' object has no
attribute 'session'`` (1400 to 2500 times a seat), the watches stayed "not live", the exit's
``link.stop()`` failed, and the game's AI ran all four countries. These tests run the real
``_baked_chat`` wiring with a live channel and a command DLL both set; only the game, the model
backend and the heavy helpers are stand-ins."""

from __future__ import annotations

import contextlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, players, save_guard
from hoi4_harness import control_profile as CP
from hoi4_harness import responder as R


class FakeSession:
    """The memchannel session a LiveLink attaches: ready, and it takes every order."""

    def __init__(self):
        self.orders = []

    def ready(self, tag):
        return True

    def status(self, tag):
        return "ready"

    def deliver_order(self, tag, order, timeout_s=None):
        self.orders.append((tag, order))
        return SimpleNamespace(ok=1)


class FakeLiveLink:
    made: list = []

    def __init__(self, tag, **kw):
        self.tag, self.kw = tag, kw
        self.session = FakeSession()
        self.stopped = 0
        FakeLiveLink.made.append(self)

    def start(self):
        return self

    def stop(self):
        self.stopped += 1


class FakeResponder:
    """Keeps what _baked_chat gives it, and asks play-ai's way to stop after one tick."""

    made: list = []

    def __init__(self, tag, **kw):
        self.tag, self.kw = tag, kw
        self.delivery = kw["delivery"]
        import threading

        self.kick = threading.Event()
        self.closed = False
        self.run_dir = kw["run_dir"]
        FakeResponder.made.append(self)

    def start_leases(self):
        return self

    def tick(self):
        from hoi4_harness.responder_watch import QUIT_FILE

        (Path(self.run_dir) / QUIT_FILE).write_text("", encoding="utf-8")

    def close(self):
        self.closed = True
        if self.delivery.queue is not None:     # what the real close stops with the delivery
            self.delivery.queue.stop()

    def start_perception(self):
        pass

    def start_chat(self):
        pass

    def mark(self, *a, **kw):
        pass


@pytest.fixture
def wired(tmp_path, monkeypatch):
    FakeLiveLink.made.clear()
    FakeResponder.made.clear()
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    session = tmp_path / "session"
    session.mkdir()
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    # the command DLL's link, as cli._command_link gives it: no ``session``, no ``stop``
    cmd_link = SimpleNamespace(pid_files=[session / "pids.json"], gate=None, dll=dll,
                               channel=lambda: None)
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: cmd_link)
    monkeypatch.setattr(R, "LiveLink", FakeLiveLink)
    monkeypatch.setattr(R, "Responder", FakeResponder)
    monkeypatch.setattr(R, "default_session_factory", lambda *a, **kw: None)
    monkeypatch.setattr(baked, "install_live_for", lambda *a, **kw: [])
    monkeypatch.setattr(cli, "playset_refusal", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_live_reset", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_control_profile", lambda args, say=None: None)
    monkeypatch.setattr(CP, "save", lambda *a, **kw: None)
    monkeypatch.setattr(CP, "describe", lambda profile: [])
    monkeypatch.setattr(cli, "_ai_mods_report", lambda *a, **kw: ([], None))
    held = SimpleNamespace(plan=None, tool=None, peek=None, urgent=None, sweep=None,
                           desk=lambda mark: None)
    monkeypatch.setattr(cli, "_clock_setup", lambda *a, **kw: held)
    monkeypatch.setattr(cli, "_front_setup", lambda *a, **kw: (None, None, None))
    monkeypatch.setattr(cli, "_role_setup", lambda *a, **kw: (None, None, False))
    monkeypatch.setattr(cli, "_session_slots", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_fresh_save", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_start_decisions", lambda *a, **kw: None)
    monkeypatch.setattr(players, "RunMark", lambda *a, **kw: contextlib.nullcontext())
    said = []
    monkeypatch.setattr(cli, "say_line", said.append)
    monkeypatch.setattr(save_guard, "configure", lambda *a, **kw: None)
    game_log = tmp_path / "game.log"
    game_log.write_text("", encoding="utf-8")
    args = SimpleNamespace(live_channel=True, pid_files=[], live_save=None, game_dir=str(tmp_path),
                           chat_file=None, talk="normal", chat_model="m", plan_model="m",
                           send_map=False, restarted=False, command_dll=str(dll), plan_gather=None,
                           plan_gather_war=None, tag="GER", llm_tags="GER")
    code, error = None, None
    try:
        code = cli._baked_chat(args, "GER", None, "NONE", ["GER"], {"rules": []},
                               SimpleNamespace(index=None), tmp_path / "mod", run_dir, None,
                               game_log, user, None, tmp_path / "tree")
    except Exception as exc:  # noqa: BLE001 - 6205b98b: the exit's link.stop() raised
        error = exc
    yield SimpleNamespace(code=code, error=error, said=said)
    for made in FakeResponder.made:
        made.close()


def test_1564_a_delivery_gets_to_the_live_links_session(wired):
    live = FakeLiveLink.made[0]
    delivery = FakeResponder.made[0].delivery
    assert delivery.session is live.session                  # 6205b98b: AttributeError
    assert delivery.why_not_live() is None                   # what the watches and probes ask
    assert delivery.live_ready()
    assert delivery.harness_bug is None


def test_1564_exit_stops_the_live_link(wired):
    assert wired.error is None, wired.error                  # 6205b98b: 'Link' has no stop
    assert wired.code == 0
    assert FakeResponder.made[0].closed
    assert FakeLiveLink.made[0].stopped == 1


def test_1564_a_getter_that_raises_a_programming_error_is_said_once_as_a_harness_bug():
    said = []
    gone = SimpleNamespace()                                  # has no ``session``
    delivery = baked.Delivery("GER", lambda: gone.session, enabled=True, log=said.append)
    for _ in range(3):
        assert delivery.why_not_live().startswith("HARNESS BUG (not the game)")
        with pytest.raises(AttributeError):
            _ = delivery.session
    bugs = [x for x in said if "HARNESS BUG" in x]
    assert len(bugs) == 1 and "AttributeError" in bugs[0] and "GER" in bugs[0]


def test_1564_a_game_that_is_not_ready_is_not_called_a_harness_bug():
    said = []
    delivery = baked.Delivery("GER", lambda: None, enabled=True, log=said.append)
    assert delivery.why_not_live() == "the live channel is not attached to the game yet"
    assert not said and delivery.harness_bug is None


def _seat(session: Path, tag: str, *, start: float, acked_at: float | None, bug: bool) -> None:
    import json

    seat = session / tag.lower()
    seat.mkdir(parents=True)
    (seat / "timeline.jsonl").write_text(json.dumps({"ts": start, "tag": tag}) + "\n",
                                         encoding="utf-8")
    rows = [] if acked_at is None else [{"ts": acked_at, "tag": tag, "channel": "live", "ok": True}]
    (seat / "deliver.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                        encoding="utf-8")
    line = (f"responder {tag}: launch plan requests: AttributeError: 'Link' object has no "
            "attribute 'session'\n") if bug else f"live channel {tag}: ready\n"
    (seat / "chat.out").write_text(line, encoding="utf-8")


def test_1564_the_seat_check_fails_a_seat_with_harness_exceptions_or_no_acked_order(tmp_path):
    from hoi4_harness import seat_check

    good = tmp_path / "good"
    _seat(good, "GER", start=1000.0, acked_at=1130.0, bug=False)
    assert seat_check.main([str(good), "--minutes", "10"]) == 0
    bad = tmp_path / "bad"
    _seat(bad, "GER", start=1000.0, acked_at=1130.0, bug=True)      # U1459S's shape
    _seat(bad, "SOV", start=1000.0, acked_at=None, bug=False)
    rows = {r["seat"]: r for r in seat_check.check(bad, 10, now=1000.0 + 700)}
    assert rows["GER"]["harness_exceptions"] == 1 and rows["GER"]["problems"]
    assert "no acked order within 10 minutes" in rows["SOV"]["problems"][0]
    early = {r["seat"]: r for r in seat_check.check(bad, 10, now=1000.0 + 120)}
    assert not early["SOV"]["problems"]                             # too early to say
    assert seat_check.main([str(bad), "--minutes", "10"]) == 1
