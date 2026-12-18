"""#324: what the responder says while the channel is not ready (it said "still finding its cells"
for three hours on 12-17, whatever was happening), and where the responders share the cells."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import baked, modgen
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.responder import LiveLink
from memgame_helpers import session


def _delivery(s):
    return baked.Delivery("SOV", s, enabled=True)


def test_324_the_fallback_reason_names_the_channels_real_state(tmp_path):
    game = FakeGame(("SOV",), seed=3, live=False, rate=2.0, chatter=True)
    game.advance(3)
    s = session(game, ("SOV",), tmp_path)
    assert "locating (0 s)" in _delivery(s).why_not_live()
    s.poll()                                                 # no SOV mailbox line yet (#370)
    assert "waiting for SOV's mailbox lines in game.log" in _delivery(s).why_not_live()
    sleep = game.sleeper()
    while s.channels["SOV"].state != "backoff":              # the rest of the mod logs: a scan
        s.poll()
        sleep(0.05)
    why = _delivery(s).why_not_live()                        # no beacon anywhere: backoff
    assert "backing off: no live beacon node for slot" in why and "retry in 10 s" in why
    game.vm.load(modgen.mailbox_config(True))
    seen = set()
    for _ in range(1200):                                    # the switch comes on within a game day
        s.poll()
        seen.add(_delivery(s).why_not_live())
        sleep(0.05)
    assert any(w and "ending discovery" in w for w in seen)
    assert _delivery(s).why_not_live() is None
    game.pause()
    for _ in range(200):
        s.poll()
        sleep(0.05)
    assert _delivery(s).why_not_live() == "the live channel is not ready: game paused"
    s.channels["SOV"]._trip("test")
    assert "write breaker until" in _delivery(s).why_not_live()
    assert "still finding its cells" not in str(seen)


def test_324_live_links_share_one_cache_next_to_the_pid_file(tmp_path):
    pids = tmp_path / "rig" / "pids.json"
    link = LiveLink("GER", pid_files=[pids], save_dir=tmp_path, game_log=tmp_path / "game.log",
                    mod_dir=tmp_path, run_dir=tmp_path / "rig" / "runs" / "ger")
    other = LiveLink("POL", pid_files=[pids], save_dir=tmp_path, game_log=tmp_path / "game.log",
                     mod_dir=tmp_path, run_dir=tmp_path / "rig" / "runs" / "pol")
    assert link.cache_dir() == other.cache_dir() == Path(pids).parent
    assert link.status().startswith("not attached")


def test_324_a_live_link_logs_each_state_change(tmp_path):
    game = FakeGame(("SOV",), seed=5, rate=2.0)
    game.advance(3)
    s = session(game, ("SOV",), tmp_path)
    said: list[str] = []
    link = LiveLink("SOV", pid_files=[tmp_path / "pids.json"], save_dir=tmp_path,
                    game_log=tmp_path / "game.log", mod_dir=tmp_path, run_dir=tmp_path, log=said.append)
    link.session = s
    sleep = game.sleeper()
    for _ in range(200):
        s.poll()
        link._say_status()
        sleep(0.05)
    assert said[-1] == "live channel SOV: ready"
    assert any("ending discovery" in line for line in said) and len(said) <= 5
