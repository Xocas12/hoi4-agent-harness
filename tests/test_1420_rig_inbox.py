"""#1420: play-ai --rig-inbox, rig only: one batch of effect lines written after modgen and
before the game starts, behind the --rig-debug-mode guards, put back empty and off at the end."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import cli, inbox, play_session

ENV = play_session.RIG_DEBUG_ENV
E1 = [
    "eval_effect USA = { complete_special_project = sp:sp_thermo_nuclear_bomb }",
    "eval_effect USA = { complete_special_project = sp:sp_rockets_medium_range_ballistic_missile "
    "complete_special_project = sp:sp_nuclear_warheads }",
    "eval_effect USA = { 358 = { add_building_construction = { type = rocket_site level = 1 "
    "instant_build = yes } } }",
    "eval_effect USA = { add_equipment_to_stockpile = { type = nuclear_missile_equipment_1 "
    "amount = 2 } }",
]


def _session(tmp_path, **kw):
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True, exist_ok=True)
    said: list[str] = []
    session = play_session.Session("HAI", ["USA"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append,
                                   running=lambda: False, **kw)
    return session, said


def test_1420_a_normal_launch_never_writes_the_rig_inbox(tmp_path):
    # without debug_mode the lines are dropped at construction and nothing is written
    for kw in ({}, {"hook_docs": True}, {"hook_docs": True, "debug_mode": False}):
        session, said = _session(tmp_path, rig_inbox=E1, **kw)
        assert session.rig_inbox == []
        session.write_rig_inbox()
        assert not (session.mod_dir / inbox.EVENTS_FILE).exists()
        assert not any("rig inbox" in s for s in said)


def test_1420_play_ai_refuses_rig_inbox_without_the_debug_guards(tmp_path, monkeypatch, capsys):
    lines = tmp_path / "e1.txt"
    lines.write_text("\n".join(E1), encoding="utf-8")
    user = tmp_path / "user"
    user.mkdir()
    monkeypatch.setenv(ENV, "1")
    # the variable alone, no --rig-debug-mode
    rc = cli.main(["play-ai", "--me", "HAI", "--ai", "USA", "--user-dir", str(user), "--hook-docs",
                   "--rig-inbox", str(lines), "--game-dir", str(tmp_path)])
    assert rc == 1 and "--rig-inbox needs --rig-debug-mode" in capsys.readouterr().err
    # the option without the variable
    monkeypatch.delenv(ENV)
    rc = cli.main(["play-ai", "--me", "HAI", "--ai", "USA", "--user-dir", str(user), "--hook-docs",
                   "--rig-debug-mode", "--rig-inbox", str(lines), "--game-dir", str(tmp_path)])
    assert rc == 1


def test_1420_with_the_guards_it_writes_one_batch_in_the_rig_folder_and_puts_it_back(tmp_path):
    session, said = _session(tmp_path, rig_inbox=E1, debug_mode=True, hook_docs=True)
    assert session.mod_dir.is_relative_to(tmp_path / "user")
    session.write_rig_inbox()
    events = (session.mod_dir / inbox.EVENTS_FILE).read_text(encoding="utf-8")
    batches = inbox.parse_batches(events)
    assert len(batches) == 1 and batches[0].tag == "USA"
    assert "358 = { add_building_construction" in events and "nuclear_missile_equipment_1" in events
    assert inbox.switch_on(session.mod_dir)
    assert any(f"id={batches[0].id}" in s and "rig inbox is ON" in s for s in said)
    session.clear_rig_inbox()
    assert inbox.parse_batches((session.mod_dir / inbox.EVENTS_FILE).read_text(encoding="utf-8")) == []
    assert not inbox.switch_on(session.mod_dir)
    assert any("put back empty and switched off" in s for s in said)


def test_1420_a_state_scoped_line_and_a_console_command_are_refused(tmp_path):
    bad = tmp_path / "bad.txt"
    bad.write_text("eval_effect 358 = { add_building_construction = { type = rocket_site "
                   "level = 1 instant_build = yes } }\n", encoding="utf-8")
    with pytest.raises(inbox.InboxError, match="eval_effect TAG = { 358"):
        play_session.read_rig_inbox(bad)
    bad.write_text("savegame\n", encoding="utf-8")
    with pytest.raises(inbox.InboxError):
        play_session.read_rig_inbox(bad)
    good = tmp_path / "e1.txt"
    good.write_text("# E1\n\n" + "\n".join(E1) + "\n", encoding="utf-8")
    assert play_session.read_rig_inbox(good) == E1


def test_1420_the_write_sits_after_modgen_and_before_the_launch():
    src = Path(play_session.__file__).read_text(encoding="utf-8")
    run = src[src.index("    def run(self) -> int:"):]
    assert run.index("self.prepare_playset()") < run.index("self.write_rig_inbox()") \
        < run.index("self.launch()")
    finish = src[src.index("    def finish(self) -> None:"):]
    assert "self.clear_rig_inbox()" in finish[:finish.index("\n    def ", 10)]


def test_1420_the_option_is_hidden(capsys):
    with pytest.raises(SystemExit):
        cli.main(["play-ai", "--help"])
    assert "rig-inbox" not in capsys.readouterr().out
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "rig-inbox" not in readme
