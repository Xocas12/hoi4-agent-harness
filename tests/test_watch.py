"""campaign/watch.py: crash folders, the memory cap, and per-PID private bytes."""

import pytest

from hoi4_harness.adapters.base import GameLost
from hoi4_harness.campaign import watch
from hoi4_harness.campaign.watch import CrashWatch, Watchdog


def growing_log(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("a\n", encoding="utf-8")
    return log


def test_a_crash_folder_created_after_launch_is_detected(tmp_path):
    user = tmp_path / "hoi4user"
    (user / "crashes" / "hoi4_20261209_214958").mkdir(parents=True)     # an old crash: not ours
    crashes = CrashWatch(user)
    assert crashes.new() == []
    (user / "crashes" / "hoi4_20261217_031500").mkdir()
    assert [p.name for p in crashes.new()] == ["hoi4_20261217_031500"]


def test_the_watchdog_raises_on_a_new_crash_folder_and_reset_rebaselines(tmp_path):
    user = tmp_path / "hoi4user"
    (user / "crashes").mkdir(parents=True)
    clock = {"t": 0.0}
    dog = Watchdog(growing_log(tmp_path), silence_seconds=0, now=lambda: clock["t"], check_every=1,
                   crashes=CrashWatch(user))
    dog.check()
    (user / "crashes" / "hoi4_20261217_031500").mkdir()
    clock["t"] += 2
    with pytest.raises(GameLost, match="crash folder hoi4_20261217_031500"):
        dog.check()
    dog.reset()                         # a relaunch: the old crash is evidence now, not news
    clock["t"] += 2
    dog.check()


def test_no_crash_folder_at_all_is_not_a_crash(tmp_path):
    crashes = CrashWatch(tmp_path / "nothing")
    assert crashes.new() == []
    assert CrashWatch(None).new() == []


def test_the_memory_cap_raises_and_an_unknown_reading_does_not(tmp_path):
    used = {"gb": 12.0}
    clock = {"t": 0.0}
    dog = Watchdog(growing_log(tmp_path), silence_seconds=0, now=lambda: clock["t"], check_every=1,
                   private_gb=lambda: used["gb"], memory_cap_gb=20.0)
    dog.check()
    used["gb"] = None
    clock["t"] += 2
    dog.check()
    used["gb"] = 20.5
    clock["t"] += 2
    with pytest.raises(GameLost, match="20.5 GB"):
        dog.check()


def test_the_log_stall_check_still_fires(tmp_path):
    clock = {"t": 0.0}
    dog = Watchdog(growing_log(tmp_path), silence_seconds=600, now=lambda: clock["t"], check_every=1)
    dog.reset()
    clock["t"] = 601
    with pytest.raises(GameLost, match="has not grown"):
        dog.check()


def test_pid_private_bytes_asks_for_exactly_one_pid(monkeypatch):
    calls = []

    class Done:
        stdout = "123456789\n"

    def fake_run(cmd, **_):
        calls.append(cmd)
        return Done()

    monkeypatch.setattr(watch.sys, "platform", "win32")
    assert watch.pid_private_bytes(4242, run=fake_run) == 123456789
    assert "Get-Process -Id 4242" in calls[0][-1]
    monkeypatch.setattr(watch.sys, "platform", "linux")
    assert watch.pid_private_bytes(4242, run=fake_run) is None
