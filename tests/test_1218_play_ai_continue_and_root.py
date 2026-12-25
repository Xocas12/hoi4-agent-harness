"""play-ai before the POL vs GER campaign (audit 12-18, pol-path gaps 2, 3, 4 and 6).

2. A Continue without --start kept the 1936 default: the 1939 plan was thrown away and a 1936
   opening plan written into a game already in September 1939 (#327).
3. The sessions, the chat and the LLM's world tree were under the working folder, so a Continue
   from another folder (or the desktop shortcut, which ran in the OneDrive checkout) started over.
4. No free-space check, with 6.5 GB free on C:.
6. A playset left with the AI mod and no session here that recorded a backup: no restore command.

Every folder here is a temporary one: HOME and the harness home point into tmp_path.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cli, paths, play_session

CHANNEL = SimpleNamespace(config=SimpleNamespace(effect_command="eval_effect"),
                          index=SimpleNamespace(tags={"GER", "POL"}))
TEST_ENV = ("HOI4_USER_DIR", "HOI4_HARNESS_HOME", "HOI4_TREE_ROOT", "HOI4_RUN_DIR",
            "HOI4_SAVE_DIR", "HOI4_LOG_PATH", "HOI4_CONSOLE_DIR")


def _session(tmp_path, said, start=None, new=False, **kw):
    return play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                run_root=tmp_path / "runs", out=said.append,
                                spawn=lambda argv, **k: SimpleNamespace(poll=lambda: None,
                                                                        terminate=lambda: None),
                                running=lambda: False, launch_game=False, start=start, new=new,
                                **kw)


@pytest.fixture
def planner(tmp_path, monkeypatch):
    """baked with no model and no mod: the bookmarks the session asked plans for."""
    asked = []
    monkeypatch.setattr(baked, "offline_channel", lambda game_dir, tag: CHANNEL)
    monkeypatch.setattr(baked, "install", lambda *a, **k: [])
    compiled = baked.compile_plan({"rules": []}, "GER", CHANNEL)

    def make_plan(*a, **k):
        asked.append(k["start"])
        return {"rules": [], "summary": f"the {k['start']} plan"}, compiled

    monkeypatch.setattr(baked, "make_plan", make_plan)
    run_dir = tmp_path / "runs" / "play-pol-vs-ger" / "ger"
    baked.save(run_dir, {"rules": [], "summary": "the 1939 plan"}, compiled, "1939")
    return SimpleNamespace(asked=asked, run_dir=run_dir, compiled=compiled)


# --- gap 2: Continue keeps the saved plan's bookmark ---------------------------------------------

def test_gap2_continue_without_start_keeps_the_saved_1939_plan(tmp_path, planner):
    said = []
    session = _session(tmp_path, said)                       # play-ai with no --start
    assert session.start == "1939"
    session.plans()
    assert planner.asked == []                               # no new plan
    assert baked.load(planner.run_dir)["summary"] == "the 1939 plan"
    assert baked.saved_start(planner.run_dir) == "1939"
    assert any("Continuing the plans written for the 1939 start" in line for line in said)
    assert any("kept its plan from last time" in line for line in said)


def test_gap2_play_ai_start_defaults_to_none_so_the_session_decides():
    parser = cli.build_parser()
    assert parser.parse_args(["play-ai"]).start is None
    assert parser.parse_args(["play-ai", "--start", "1939"]).start == "1939"


def test_gap2_no_saved_plan_still_plans_for_1936(tmp_path):
    assert _session(tmp_path, []).start == "1936"


def test_gap2_explicit_start_replans_and_keeps_a_bak(tmp_path, planner):
    said = []
    _session(tmp_path, said, start="1936").plans()
    assert planner.asked == ["1936"]
    bak = planner.run_dir / (baked.PLAN_FILE + ".bak")
    assert json.loads(bak.read_text(encoding="utf-8"))["plan"]["summary"] == "the 1939 plan"
    assert json.loads(bak.read_text(encoding="utf-8"))["start"] == "1939"
    assert baked.saved_start(planner.run_dir) == "1936"
    assert any(str(bak) in line for line in said)


def test_gap2_new_replans_for_1936_and_keeps_a_bak(tmp_path, planner, monkeypatch):
    monkeypatch.setenv("HOI4_TREE_ROOT", str(tmp_path / "world"))
    session = _session(tmp_path, [], new=True)
    assert session.start == "1936"
    session.plans()
    assert planner.asked == ["1936"]
    assert (planner.run_dir / (baked.PLAN_FILE + ".bak")).is_file()


# --- gap 3: a fixed session root ------------------------------------------------------------------

@pytest.fixture
def cli_run(tmp_path, monkeypatch, capsys):
    for name in TEST_ENV:
        monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    cwd = tmp_path / "onedrive-checkout"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    game = tmp_path / "game"
    game.mkdir()
    monkeypatch.setattr("hoi4_harness.setup_model.find_install", lambda: game)
    real = tmp_path / "real-user"
    real.mkdir()
    monkeypatch.setattr(paths, "find_game_dir", lambda explicit=None: real)
    checkout = tmp_path / "checkout"                 # the old shortcut's folder, never the real one
    checkout.mkdir()
    monkeypatch.setattr(play_session, "REPO", checkout)
    seen = {}

    class FakeSession:
        def __init__(self, me, ais, **kw):
            seen.update(kw, me=me, ais=ais, env=dict(os.environ))

        def run(self):
            return 0

    monkeypatch.setattr(play_session, "Session", FakeSession)
    saved = dict(os.environ)

    def run(*argv, env=None):
        seen.clear()
        os.environ.clear()
        os.environ.update(saved)
        os.environ.update(env or {})                   # left in the shell by another rig
        code = cli.main(["play-ai", "--me", "POL", "--ai", "GER", *argv])
        return code, seen, capsys.readouterr().out

    yield SimpleNamespace(run=run, home=home, cwd=cwd, checkout=checkout)
    os.environ.clear()
    os.environ.update(saved)


def test_gap3_default_root_is_under_home_not_the_working_folder(cli_run):
    code, seen, out = cli_run.run()
    assert code == 0
    root = cli_run.home / ".hoi4-harness" / "play" / "runs"
    assert seen["run_root"] == root
    assert seen["env"]["HOI4_TREE_ROOT"] == str(root / "world")
    assert seen["env"]["HOI4_RUN_DIR"] == str(root)
    assert f"Sessions are kept in {root}" in out
    assert not (cli_run.cwd / "runs").exists()
    assert not root.exists()                       # cmd_play_ai itself creates nothing


def test_gap3_explicit_runs_still_works_and_sets_the_tree_from_it(cli_run, tmp_path):
    code, seen, _ = cli_run.run("--runs", str(tmp_path / "mine"))
    assert code == 0 and seen["run_root"] == (tmp_path / "mine").resolve()
    assert seen["env"]["HOI4_TREE_ROOT"] == str((tmp_path / "mine").resolve() / "world")


def test_gap3_continues_a_session_left_in_the_old_cwd_runs_folder(cli_run):
    old = cli_run.cwd / "runs" / "play-pol-vs-ger"
    old.mkdir(parents=True)
    code, seen, out = cli_run.run()
    assert code == 0
    assert seen["run_root"] == (cli_run.cwd / "runs").resolve()             # used where it is
    assert seen["env"]["HOI4_TREE_ROOT"] == str((cli_run.cwd / "runs").resolve() / "world")
    assert f"Continuing the session in {old}" in out
    assert old.is_dir()                                                       # not moved


def test_review_379_continues_the_old_shortcuts_session_in_the_checkout(cli_run, tmp_path, planner,
                                                                         monkeypatch):
    """The old shortcut ran in the checkout: its POL vs GER 1939 session is in <REPO>/runs. A
    Continue from the new shortcut (working folder: the sessions' folder) keeps that session, so
    the session plans for 1939, not 1936."""
    old_root = cli_run.checkout / "runs"
    (tmp_path / "runs").rename(old_root)               # the planner's saved 1939 plan
    work = cli_run.home / ".hoi4-harness" / "play"
    work.mkdir(parents=True)
    monkeypatch.chdir(work)                            # where the new shortcut starts
    code, seen, out = cli_run.run()
    assert code == 0
    assert seen["run_root"] == old_root.resolve()
    assert f"Continuing the session in {old_root / 'play-pol-vs-ger'}" in out
    assert baked.saved_start(seen["run_root"] / "play-pol-vs-ger" / "ger") == "1939"


def test_review_379_new_starts_in_the_fixed_folder_and_names_the_old_one(cli_run):
    old = cli_run.checkout / "runs" / "play-pol-vs-ger"
    old.mkdir(parents=True)
    code, seen, out = cli_run.run("--new")
    root = cli_run.home / ".hoi4-harness" / "play" / "runs"
    assert code == 0 and seen["run_root"] == root
    assert f"A session for this matchup is also in {old}" in out
    assert f'--runs "{cli_run.checkout / "runs"}"' in out


def test_review_379_the_fixed_folders_session_wins_and_others_are_named(cli_run):
    root = cli_run.home / ".hoi4-harness" / "play" / "runs"
    (root / "play-pol-vs-ger").mkdir(parents=True)
    old = cli_run.cwd / "runs" / "play-pol-vs-ger"
    old.mkdir(parents=True)
    code, seen, out = cli_run.run()
    assert code == 0 and seen["run_root"] == root
    assert f"A session for this matchup is also in {old}" in out
    _, _, out = cli_run.run("--runs", str(cli_run.cwd / "runs"))       # the way back to it
    assert "is also in" not in out and "Continuing" not in out


def test_review_379_runs_wins_over_a_tree_root_left_in_the_shell(cli_run, tmp_path):
    left = {"HOI4_TREE_ROOT": str(tmp_path / "other-campaign" / "world"),
            "HOI4_RUN_DIR": str(tmp_path / "other-campaign")}
    mine = (tmp_path / "mine").resolve()
    code, seen, _ = cli_run.run("--runs", str(mine), env=left)
    assert code == 0 and seen["run_root"] == mine
    assert seen["env"]["HOI4_TREE_ROOT"] == str(mine / "world")
    assert seen["env"]["HOI4_RUN_DIR"] == str(mine)


def test_review_379_default_root_wins_over_a_tree_root_left_in_the_shell(cli_run, tmp_path):
    code, seen, _ = cli_run.run(env={"HOI4_TREE_ROOT": str(tmp_path / "other-campaign" / "world")})
    root = cli_run.home / ".hoi4-harness" / "play" / "runs"
    assert code == 0 and seen["env"]["HOI4_TREE_ROOT"] == str(root / "world")


def test_gap3_shortcut_runs_in_the_sessions_folder_not_the_checkout(tmp_path):
    work = tmp_path / "home" / ".hoi4-harness" / "play"
    script = play_session.shortcut_script(tmp_path / "x.lnk", work, python="py.exe")
    assert f"$s.WorkingDirectory='{work}'" in script
    assert str(play_session.REPO) not in script


def test_gap3_default_runs_root_follows_the_harness_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_HARNESS_HOME", str(tmp_path / "hh"))
    assert play_session.default_runs_root() == tmp_path / "hh" / "play" / "runs"


# --- gap 4: free space ----------------------------------------------------------------------------

GB = 1024 ** 3


def _checked(tmp_path, free_gb):
    said = []
    session = _session(tmp_path, said, free_bytes=lambda path: int(free_gb * GB))
    return session.check_disk(), said


def test_gap4_refuses_below_3_gb_and_says_what_to_clear(tmp_path):
    problems, _ = _checked(tmp_path, 2.5)
    assert len(problems) == 1
    assert "only 2.5 GB free" in problems[0]
    assert ("Recycle Bin" if sys.platform == "win32" else "the Trash") in problems[0]
    assert "save games" in problems[0]


def test_gap4_warns_below_10_gb_but_starts(tmp_path):
    problems, said = _checked(tmp_path, 6.4)
    assert problems == []
    assert any(line.startswith("Warning: only 6.4 GB free") for line in said)


def test_gap4_says_nothing_with_room(tmp_path):
    problems, said = _checked(tmp_path, 50)
    assert problems == [] and said == []


def test_gap4_check_includes_the_disk_problem(tmp_path):
    session = _session(tmp_path, [], free_bytes=lambda path: 1 * GB)
    assert any("GB free" in p for p in session.check())


# --- gap 6: a clean backup when no session recorded one ------------------------------------------

def _backup(user: Path, name: str, mods: list[str], kind: str = "prepare") -> None:
    live = play_session._live_setup()
    folder = user / live.BACKUP_DIR / name
    folder.mkdir(parents=True)
    (folder / live.MANIFEST).write_text(json.dumps({"kind": kind}), encoding="utf-8")
    (folder / "dlc_load.json").write_text(json.dumps({"enabled_mods": mods}), encoding="utf-8")


def _refused(tmp_path, monkeypatch, said):
    live = play_session._live_setup()

    def prepare(*a, **k):
        raise live.SetupError("dlc_load.json already enables llm_bridge")

    monkeypatch.setattr(live, "prepare", prepare)
    session = _session(tmp_path, said)
    monkeypatch.setattr(session, "check", lambda: [])
    return session


def test_gap6_prints_the_newest_clean_backup_when_the_playset_has_the_mod(tmp_path, monkeypatch):
    user = tmp_path
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/llm_bridge.mod"]}),
                                        encoding="utf-8")
    _backup(user, "20261215-100000", ["mod/ugc_1.mod"])
    _backup(user, "20261216-100000", ["mod/ugc_2.mod"])
    _backup(user, "20261216-200000", ["mod/llm_bridge.mod"], kind="pre-restore")
    said = []
    assert _refused(tmp_path, monkeypatch, said).run() == 1
    text = "\n".join(said)
    assert "Cannot start: dlc_load.json already enables llm_bridge" in text
    assert "restore --apply --backup 20261216-100000" in text
    assert "20261216-200000" not in text


def test_gap6_says_nothing_more_when_the_playset_is_clean(tmp_path, monkeypatch):
    (tmp_path / "dlc_load.json").write_text(json.dumps({"enabled_mods": []}), encoding="utf-8")
    _backup(tmp_path, "20261216-100000", [])
    said = []
    assert _refused(tmp_path, monkeypatch, said).run() == 1
    assert "restore --apply" not in "\n".join(said)
