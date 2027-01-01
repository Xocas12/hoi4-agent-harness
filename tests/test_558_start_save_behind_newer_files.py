"""#558 live 01-01: the start save (1936-01-01) was the 48th newest file of the rig's save folder,
and only the 6 newest were looked at, so the first world tree build came from a save of 01-19.
Several saves of that day were there, one of another campaign written after the start save."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, paths, play_session
from hoi4_harness import world as W
from hoi4_harness.agent.llm import claude_cli
from test_1218_stale_save_campaign import game, save_of, tree  # noqa: F401 - the fixture
from test_baked_chat import FakeChannel
from test_world_file import log_lines


def _write(path, day: str, hours_ago: float):
    path.write_text(f'HOI4txt\nplayer="HAI"\ndate="{day}.12"\n', encoding="utf-8")
    then = time.time() - hours_ago * 3600
    os.utime(path, (then, then))
    return path


@pytest.fixture
def folder(tmp_path):
    saves = tmp_path / "save games"
    saves.mkdir()
    log = tmp_path / "game.log"
    log.write_text("[10:00:00][1936.1.2.24]: LLMB|v5|state|tag=GER\n", encoding="utf-8")
    start = _write(saves / "VAN_1936_HAI.hoi4", "1936.1.1", 120)
    other = _write(saves / "KX_1936_HAI.hoi4", "1936.1.1", 100)
    for n in range(8):
        _write(saves / f"BENCH_{n}.hoi4", "1942.6.4", 50 - n)
    return {"saves": saves, "log": log, "start": start, "other": other}


def test_558_a_start_save_behind_six_newer_files_is_read(folder):
    folder["other"].unlink()
    W.begin_campaign(folder["log"], started=time.time() - 60)
    assert W.newest_save(folder["saves"], "1936-01-02") == folder["start"]


def test_558_the_save_play_ai_loads_comes_before_another_of_its_day(folder):
    W.begin_campaign(folder["log"], started=time.time() - 60, start_save="VAN_1936_HAI.hoi4")
    assert W.newest_save(folder["saves"], "1936-01-02") == folder["start"]
    files = [(folder["other"], 2.0), (folder["start"], 1.0)]
    assert W.start_first(files)[0][0] == folder["start"]             # the focus desk's order
    session = _write(folder["saves"] / "autosave.hoi4", "1936.2.1", 0)
    assert W.newest_save(folder["saves"], "1936-02-01") == session   # this session's save wins


def test_558_the_world_tree_is_built_from_a_start_save_behind_newer_files(game):  # noqa: F811
    W.begin_campaign(game["log"], started=time.time() - 60)
    game["stale"].write_text(save_of("1936.3.1.12"), encoding="utf-8")
    then = time.time() - 5 * 86400
    os.utime(game["stale"], (then, then))
    for n in range(8):
        _write(game["stale"].parent / f"BENCH_{n}.hoi4", "1942.6.4", 50 - n)
    game["log"].write_text(log_lines(day="1936.03.02"), encoding="utf-8")
    src = tree(game).read()
    assert src.save_date == "1936-03-01"


def test_558_play_ai_names_the_save_it_loads_to_its_responders(tmp_path, monkeypatch):
    (tmp_path / "save games").mkdir()
    _write(tmp_path / "save games" / "VAN_1936_HAI.hoi4", "1936.1.1", 1)
    spawned = []

    def spawn(argv, **kw):
        spawned.append((argv, kw.get("env") or {}))
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None)

    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=lambda line: None, spawn=spawn,
                                   running=lambda: False, launch_game=False,
                                   continue_save="VAN_1936_HAI")
    session.start_helpers()
    session.game_pids.stop()
    env = next(env for argv, env in spawned if "baked" in argv)
    assert env["HOI4_START_SAVE"] == "VAN_1936_HAI.hoi4"

    # and the responder's session keeps it (``baked`` from its command line up to the sight)
    class _Reached(BaseException):
        pass

    def build(cls, *a, **kw):
        raise _Reached

    (tmp_path / "mod").mkdir()
    monkeypatch.setenv("HOI4_START_SAVE", env["HOI4_START_SAVE"])
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: FakeChannel())
    monkeypatch.setattr(baked.GameSight, "build", classmethod(build))
    with pytest.raises(_Reached):
        cli.main(["baked", "--tag", "GER", "--no-person", "--llm-tags", "GER", "--game-dir",
                  str(tmp_path), "--mod-dir", str(tmp_path / "mod"), "--run-dir",
                  str(tmp_path / "run")])
    assert W.CAMPAIGN.start_save == "VAN_1936_HAI.hoi4"
