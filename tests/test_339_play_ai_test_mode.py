"""#339: play-ai's test mode. ``--user-dir`` is the folder for everything, ``--hook-docs`` launches
the game under the Documents hook, ``--no-launch`` is a dry run; without them nothing changes."""

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, docs_hook, paths, play_session

REPO = Path(__file__).resolve().parents[1]
FOLDER_ENV = ("HOI4_SAVE_DIR", "HOI4_LOG_PATH", "HOI4_CONSOLE_DIR")
TEST_ENV = ("HOI4_USER_DIR", "HOI4_HARNESS_HOME", "HOI4_TREE_ROOT", "HOI4_RUN_DIR", *FOLDER_ENV)


@pytest.fixture
def cli_run(tmp_path, monkeypatch):
    """cmd_play_ai with the session replaced: what it was given, and the environment it ran in."""
    for name in TEST_ENV:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"                      # the default session root is under home
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.chdir(tmp_path)
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    real = tmp_path / "real-user"
    real.mkdir()
    monkeypatch.setattr(paths, "find_game_dir", lambda explicit=None: real)
    seen = {}

    class FakeSession:
        def __init__(self, me, ais, **kw):
            seen.update(kw, me=me, ais=ais, env=dict(os.environ))

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)

    def run(*argv):
        seen.clear()
        code = cli.main(["play-ai", "--me", "POL", "--ai", "GER", *argv])
        return code, seen

    # cmd_play_ai sets the test mode's variables in os.environ itself: put it back for later tests.
    saved = dict(os.environ)
    yield SimpleNamespace(run=run, real=real, game=game, home=home)
    os.environ.clear()
    os.environ.update(saved)


def test_339_without_options_play_ai_is_unchanged(cli_run, monkeypatch):
    monkeypatch.setenv("HOI4_LOG_PATH", "x.log")
    code, seen = cli_run.run()
    assert code == 0
    assert seen["user_dir"] == cli_run.real                    # found as before
    # The one change since: sessions are kept under the home folder, not the working folder.
    assert seen["run_root"] == cli_run.home / ".hoi4-harness" / "play" / "runs"
    assert seen["hook_docs"] is False and seen["launch_game"] is True
    assert "HOI4_USER_DIR" not in seen["env"] and "HOI4_HARNESS_HOME" not in seen["env"]
    assert seen["env"]["HOI4_LOG_PATH"] == "x.log"


def test_339_user_dir_is_used_for_everything(cli_run, tmp_path, monkeypatch):
    user = tmp_path / "fake" / "Paradox Interactive" / "Hearts of Iron IV"
    user.mkdir(parents=True)
    for name in FOLDER_ENV:                       # folders of their own: dropped
        monkeypatch.setenv(name, str(tmp_path / "elsewhere"))
    code, seen = cli_run.run("--user-dir", str(user), "--no-launch")
    assert code == 0
    assert seen["user_dir"] == user.resolve()
    runs = user.resolve() / "harness-runs"
    assert seen["run_root"] == runs                            # the session folder, the chat in it
    env = seen["env"]
    assert env["HOI4_USER_DIR"] == str(user.resolve())         # responders, overlay, in-process lookups
    assert env["HOI4_HARNESS_HOME"] == str(user.resolve() / "harness-home")
    assert env["HOI4_TREE_ROOT"] == str(runs / "world")
    assert env["HOI4_RUN_DIR"] == str(runs)
    assert not any(name in env for name in FOLDER_ENV)
    assert paths.user_dir_override() == user.resolve()


def test_339_user_dir_keeps_an_explicit_runs_folder(cli_run, tmp_path):
    user = tmp_path / "u"
    user.mkdir()
    code, seen = cli_run.run("--user-dir", str(user), "--runs", str(tmp_path / "r"), "--no-launch")
    assert code == 0 and seen["run_root"] == tmp_path / "r"


def test_339_hook_docs_needs_user_dir_and_no_launch_is_passed(cli_run, tmp_path):
    code, seen = cli_run.run("--hook-docs")
    assert code == 1 and not seen                              # refused before any session
    user = tmp_path / "u"
    user.mkdir()
    code, seen = cli_run.run("--user-dir", str(user), "--hook-docs", "--no-launch")
    assert code == 0 and seen["hook_docs"] is True and seen["launch_game"] is False


def test_339_restore_command_names_the_sessions_user_folder(tmp_path, monkeypatch):
    user = tmp_path / "fake user"
    text = play_session.restore_command("b1", user)
    assert f'restore --apply --backup b1 --user-dir "{user}"' in text

    class SetupError(Exception):
        pass

    def restore(*a, **k):
        raise SetupError("HOI4 is running")

    monkeypatch.setattr(play_session, "_live_setup", lambda: SimpleNamespace(
        SetupError=SetupError, restore=restore, list_processes=lambda: []))
    said = []
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append, running=lambda: False)
    session.backup = "b2"
    session.finish()
    assert f'--backup b2 --user-dir "{user}"' in "\n".join(said)


def test_339_hook_docs_folder(tmp_path):
    # A user folder already shaped like Documents/Paradox Interactive/Hearts of Iron IV: its grandparent.
    shaped = tmp_path / "docs" / "Paradox Interactive" / "Hearts of Iron IV"
    shaped.mkdir(parents=True)
    assert play_session.hook_docs_folder(shaped, real_roots=[]) == (tmp_path / "docs").resolve()
    # Any other: <name>-docs beside it, with a junction to it.
    made = []
    user = tmp_path / "user"
    user.mkdir()
    docs = play_session.hook_docs_folder(user, real_roots=[],
                                         make_junction=lambda link, target: made.append((link, target)))
    assert docs == (tmp_path / "user-docs").resolve()
    assert made == [(docs / docs_hook.GAME_SUBDIR, user.resolve())]
    # The person's Documents is refused.
    with pytest.raises(docs_hook.HookError):
        play_session.hook_docs_folder(shaped, real_roots=[tmp_path / "docs"])


class _Child:
    def __init__(self, log, argv):
        self.argv, self.log = argv, log

    def poll(self):
        return None

    def terminate(self):
        self.log.append(("terminate", self.argv[0]))


def _hooked_session(tmp_path, *, events, running=lambda: True):
    user = tmp_path / "fake" / "Paradox Interactive" / "Hearts of Iron IV"
    user.mkdir(parents=True, exist_ok=True)
    log, said = [], []
    now = [0.0]

    def spawn(argv, **kw):
        log.append(("spawn", list(map(str, argv))))
        if "docs_hook" in " ".join(map(str, argv)):
            status = Path(argv[argv.index("--status") + 1])
            for row in events:
                docs_hook.write_event(status, row)
        return _Child(log, argv)

    def sleep(seconds):
        now[0] += seconds

    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append, running=running,
                                   spawn=spawn, hook_docs=True, clock=lambda: now[0], sleep=sleep,
                                   kill=lambda pid: log.append(("kill", pid)))
    return session, log, said, user


def test_339_hook_docs_launches_through_the_helper(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [])
    session, log, said, user = _hooked_session(tmp_path, events=[
        {"ev": "spawned", "game_pid": 4242, "hook_pid": 1},
        {"ev": "call", "fn": "SHGetFolderPathW", "csidl": 5, "rewrote": True}])
    session.launch()
    spawned = [argv for kind, argv in log if kind == "spawn"]
    assert len(spawned) == 1                                   # no direct hoi4.exe
    argv = spawned[0]
    assert "hoi4_harness.docs_hook" in " ".join(argv) and "run" in argv
    assert argv[argv.index("--docs") + 1] == str(user.parents[1])
    assert argv[argv.index("--game-dir") + 1] == str(tmp_path / "game")
    assert argv[-1] == "-gdpr-compliant"
    assert session.hook_game_pid == 4242 and session.hook["rewrites"] == 1
    # The end of the session: the game first, the helper after it.
    session.finish()
    order = [entry for entry in log if entry[0] in ("kill", "terminate")]
    assert order[0] == ("kill", 4242) and order[1][0] == "terminate"


def test_339_hook_docs_refuses_a_game_the_hook_did_not_rewrite(tmp_path, monkeypatch):
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [])
    session, log, said, user = _hooked_session(tmp_path, events=[
        {"ev": "spawned", "game_pid": 77, "hook_pid": 1}])     # never a rewrite
    monkeypatch.setattr(session, "check", lambda: [])
    monkeypatch.setattr(session, "prepare_playset", lambda: None)
    monkeypatch.setattr(session, "plans", lambda: None)
    monkeypatch.setattr(session, "start_helpers", lambda: None)
    monkeypatch.setattr(session, "wait_ready", lambda: [])
    monkeypatch.setattr(session, "wait", lambda: pytest.fail("a refused launch is not waited on"))
    assert session.run() == 1
    assert ("kill", 77) in log
    assert any("Cannot start the game: the Documents hook did not report a rewrite" in s for s in said)


def test_339_no_launch_starts_no_game_and_does_not_wait(tmp_path, monkeypatch):
    spawned, said = [], []
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append, running=lambda: False,
                                   spawn=lambda argv, **kw: spawned.append(argv), launch_game=False)
    for step in ("check", "plans", "start_helpers"):
        monkeypatch.setattr(session, step, (lambda: []) if step == "check" else (lambda: None))
    monkeypatch.setattr(session, "prepare_playset", lambda: None)
    monkeypatch.setattr(session, "wait_ready", lambda: [])
    monkeypatch.setattr(session, "wait", lambda: pytest.fail("--no-launch does not wait for a game"))
    assert session.run() == 0
    assert spawned == []
    assert any("--no-launch: the game was not started" in s for s in said)


def test_339_check_names_a_hook_folder_overlapping_documents(tmp_path, monkeypatch):
    user = tmp_path / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
    user.mkdir(parents=True)
    monkeypatch.setattr(docs_hook, "real_documents_roots", lambda: [tmp_path / "Documents"])
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", running=lambda: False, hook_docs=True)
    assert any("--hook-docs" in p and "overlaps" in p for p in session.check())


def test_339_runbook_describes_the_test_mode():
    text = (REPO / "docs" / "play-vs-llm.md").read_text(encoding="utf-8")
    assert "## Test mode" in text
    for option in ("--user-dir", "--hook-docs", "--no-launch"):
        assert option in text
