"""#339, after review: the test mode cannot reach the real Documents folder by an option left out
or a folder inside it, a Ctrl+C during the hook's wait still stops the game, the pre-flight check
makes nothing, and the runbook's copy block is commands only."""

import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, docs_hook, paths, play_session

REPO = Path(__file__).resolve().parents[1]
TEST_ENV = ("HOI4_USER_DIR", "HOI4_HARNESS_HOME", "HOI4_TREE_ROOT", "HOI4_RUN_DIR",
            "HOI4_SAVE_DIR", "HOI4_LOG_PATH", "HOI4_CONSOLE_DIR")


@pytest.fixture
def cli_run(tmp_path, monkeypatch):
    for name in TEST_ENV:
        monkeypatch.delenv(name, raising=False)
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    monkeypatch.setattr(paths, "find_game_dir", lambda explicit=None: tmp_path / "real-user")
    seen = {}

    class FakeSession:
        def __init__(self, me, ais, **kw):
            seen.update(kw)

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)

    def run(*argv):
        seen.clear()
        return cli.main(["play-ai", "--me", "POL", "--ai", "GER", *argv]), seen

    saved = dict(os.environ)
    yield SimpleNamespace(run=run)
    os.environ.clear()
    os.environ.update(saved)


def test_339_user_dir_without_hook_or_no_launch_is_refused(cli_run, tmp_path, capsys):
    user = tmp_path / "u"
    user.mkdir()
    code, seen = cli_run.run("--user-dir", str(user))
    assert code == 1 and not seen                       # no session: no unhooked game
    assert "--hook-docs" in capsys.readouterr().err
    assert "HOI4_USER_DIR" not in os.environ
    for extra in ("--hook-docs", "--no-launch"):
        code, seen = cli_run.run("--user-dir", str(user), extra)
        assert code == 0 and seen


def test_339_user_dir_overlapping_the_real_folders_is_refused(cli_run, tmp_path, monkeypatch, capsys):
    documents = tmp_path / "Documents"
    real_user = documents / "Paradox Interactive" / "Hearts of Iron IV"
    (real_user / "sub").mkdir(parents=True)
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [documents])
    for bad in (real_user, real_user / "sub", documents, tmp_path):
        code, seen = cli_run.run("--user-dir", str(bad), "--no-launch")
        assert code == 1 and not seen, bad
        assert "overlaps" in capsys.readouterr().err
    assert not (real_user / "harness-runs").exists() and not (real_user / "harness-home").exists()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    code, seen = cli_run.run("--user-dir", str(elsewhere), "--no-launch")
    assert code == 0 and seen


def test_339_user_dir_inside_a_real_game_folder_outside_documents_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [])
    real_user = tmp_path / "share" / "Paradox Interactive" / "Hearts of Iron IV"
    monkeypatch.setattr(paths, "default_game_dirs", lambda: iter([real_user]))
    with pytest.raises(docs_hook.HookError):
        play_session.check_user_dir(real_user / "x")
    play_session.check_user_dir(tmp_path / "other")


class _Child:
    def __init__(self, log):
        self.log = log

    def terminate(self):
        self.log.append(("terminate",))


def test_339_ctrl_c_during_the_hook_wait_still_stops_the_game_first(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [])
    user = tmp_path / "fake" / "Paradox Interactive" / "Hearts of Iron IV"
    user.mkdir(parents=True)
    log = []

    def spawn(argv, **kw):
        status = Path(argv[argv.index("--status") + 1])
        docs_hook.write_event(status, {"ev": "spawned", "game_pid": 555, "hook_pid": 1})
        return _Child(log)

    def sleep(seconds):
        raise KeyboardInterrupt                         # Ctrl+C while waiting for a rewrite

    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda s: None,
                                   running=lambda: True, spawn=spawn, hook_docs=True,
                                   clock=lambda: 0.0, sleep=sleep,
                                   kill=lambda pid: log.append(("kill", pid)))
    with pytest.raises(KeyboardInterrupt):
        session.launch()
    session.finish()
    assert log[:2] == [("kill", 555), ("terminate",)]
    session.finish()                                    # a second finish kills nothing more
    assert log.count(("kill", 555)) == 1


def test_339_check_makes_no_folder_and_reports_a_junction_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [])
    user = tmp_path / "t"
    user.mkdir()
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", running=lambda: False, hook_docs=True)
    session.check()
    assert not (tmp_path / "t-docs").exists()          # the pre-flight check makes nothing

    def no_junction(link, target):
        raise OSError("junctions are not supported here")

    with pytest.raises(docs_hook.HookError, match="could not make"):
        play_session.hook_docs_folder(user, real_roots=[], make_junction=no_junction)


def test_339_runbook_copy_block_is_commands_only():
    text = (REPO / "docs" / "play-vs-llm.md").read_text(encoding="utf-8")
    section = text.split("## Test mode", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```\n(.*?)```", section, re.S)
    assert blocks
    verbs = ("set ", "mkdir ", "copy ", "hoi4-harness ")
    for block in blocks:
        for line in block.splitlines():
            if line.strip():
                assert line.startswith(verbs), line
                assert "..." not in line and " the same way" not in line, line
    for name in ("dlc_load.json", "settings.txt", "pdx_settings.txt"):
        assert re.search(rf'^copy "%REAL%\\{re.escape(name)}"', blocks[0], re.M), name
