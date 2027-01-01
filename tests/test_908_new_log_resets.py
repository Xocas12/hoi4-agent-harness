"""#908: GER's first chat answer at 1939-08-15 named wars "since 1942-07-19". play-ai starts the
responders before the game, so game.log still held the previous game (a 1942 save played in the
same rig user folder)."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, old_log, paths
from hoi4_harness import perception as P
from hoi4_harness.agent.llm import claude_cli
from test_371_war_ledger import _tick
from test_baked_chat import FakeChannel, World

OLD_GAME = _tick("1942.07.19", {"SOV": 1, "FRA": 0, "ENG": 0, "POL": 1}) + [
    "[09:00:01][1942.07.19.24]: LLMB|v5|evt|tag=GER|other=SOV|kind=1|detail=x",
    "[09:00:01][1942.07.19.24]: LLMB|v5|diplo|k=war|tag=JAP|other=USA|on=1",
]
NEW_GAME_HEAD = ["[06:23:33][no_game_date]: 4497 defines loaded",
                 "[06:25:16][1939.08.15.01]: Launching SINGLEPLAYER-game"]


def _write(path, lines, mode="w"):
    with path.open(mode, encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _start(tmp_path, monkeypatch, *flags):
    """``baked`` from its command line up to the first reader of game.log; what that reader saw."""
    user, mod = tmp_path / "user", tmp_path / "mod"
    mod.mkdir(exist_ok=True)
    seen = {}

    class _Reached(BaseException):
        pass

    def build(cls, *a, **kw):
        seen["log"] = (user / "logs" / "game.log").read_text(encoding="utf-8")
        raise _Reached

    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: FakeChannel())
    monkeypatch.setattr(baked.GameSight, "build", classmethod(build))
    with pytest.raises(_Reached):
        cli.main(["baked", "--tag", "GER", "--no-person", "--llm-tags", "GER", "--game-dir",
                  str(tmp_path / "game"), "--mod-dir", str(mod), "--run-dir",
                  str(tmp_path / "run"), *flags])
    return user / "logs" / "game.log", seen["log"]


def _old_log(tmp_path):
    log = tmp_path / "user" / "logs" / "game.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    _write(log, OLD_GAME)
    then = time.time() - 3600
    os.utime(log, (then, then))
    return log


def test_908_the_first_prompt_of_a_new_game_has_nothing_of_the_old_games_log(tmp_path, monkeypatch):
    monkeypatch.setattr(old_log, "game_start_times", lambda: [], raising=False)
    _old_log(tmp_path)
    log, seen = _start(tmp_path, monkeypatch)
    assert "1942" not in seen
    assert "1942" in log.with_name("game.log.previous").read_text(encoding="utf-8")

    world = World(tmp_path, monkeypatch, llm=("GER",), person="ENG")
    perception = P.Perception(log, "GER")
    perception.backfill()
    first = world.responder("GER", perception=perception)._tree_text("chat")
    assert "1942" not in first and "SOV" not in first

    _write(log, NEW_GAME_HEAD + _tick("1939.09.01", {"POL": 1}))
    perception.poll()
    later = world.responder("GER", perception=perception)._tree_text("chat")
    assert "POL" in later and "1942" not in later and "SOV" not in later


@pytest.mark.parametrize("flags, started", [
    (("--restarted",), []),                            # the watchdog's restart, whatever runs
    ((), [time.time() - 7200]),                        # the log was written by the running game
    ((), None),                                        # the processes cannot be listed
])
def test_908_a_running_games_own_log_is_kept(tmp_path, monkeypatch, flags, started):
    monkeypatch.setattr(old_log, "game_start_times", lambda: started, raising=False)
    _old_log(tmp_path)
    log, seen = _start(tmp_path, monkeypatch, *flags)
    assert "1942.07.19" in seen and not log.with_name("game.log.previous").exists()


def test_908_a_log_older_than_the_running_game_is_set_aside(tmp_path, monkeypatch):
    monkeypatch.setattr(old_log, "game_start_times", lambda: [time.time() - 60], raising=False)
    _old_log(tmp_path)
    assert _start(tmp_path, monkeypatch)[1] == ""


def test_908_a_replaced_log_empties_the_ledger_of_a_running_responder(tmp_path):
    log = tmp_path / "game.log"
    _write(log, OLD_GAME)
    p = P.Perception(log, "GER")
    p.backfill()
    _write(log, NEW_GAME_HEAD)                         # the next game rewrites game.log
    p.poll()
    assert p.war_text() == "" and "1942" not in p.world_text()


def test_908_the_new_games_own_wars_are_kept(tmp_path):
    log = tmp_path / "game.log"
    _write(log, OLD_GAME)
    p = P.Perception(log, "GER")
    p.backfill()
    _write(log, NEW_GAME_HEAD + _tick("1939.09.01", {"POL": 1}))
    p.poll()
    text = p.war_text()
    assert "POL" in text and "SOV" not in text and "1942" not in text
