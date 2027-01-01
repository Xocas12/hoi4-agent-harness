"""#1402: -debug_mode for the edited-save checks, only on the rig: play-ai --rig-debug-mode with
HOI4_RIG_DEBUG_MODE=1, under --hook-docs, never in a soak."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import cli, play_session, raid_plan, soak

ENV = play_session.RIG_DEBUG_ENV


def _session(tmp_path, **kw):
    user = tmp_path / "user"
    (user / "save games").mkdir(parents=True)
    said: list[str] = []
    spawned: list[list[str]] = []

    class Game:
        pid = None

    def spawn(command, **_kw):
        spawned.append(list(command))
        return Game()

    session = play_session.Session("HAI", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append,
                                   running=lambda: False, spawn=spawn, **kw)
    session.game_pids = type("P", (), {"start": lambda self: None, "record": lambda self, p: None})()
    return session, said, spawned


def test_1402_a_default_start_has_no_debug_mode(tmp_path):
    session, said, spawned = _session(tmp_path)
    assert play_session.DEBUG_ARG not in session.game_args()
    session.launch()
    assert spawned and play_session.DEBUG_ARG not in spawned[0]
    assert not any("debug_mode is ON" in s for s in said)
    assert play_session.rig_debug_mode(False, hook_docs=True, no_launch=False, environ={}) \
        == (False, None, False)


def test_1402_one_switch_alone_is_refused_or_ignored_with_a_line():
    on, line, refuse = play_session.rig_debug_mode(True, hook_docs=True, no_launch=False, environ={})
    assert not on and refuse and ENV in line
    on, line, refuse = play_session.rig_debug_mode(False, hook_docs=True, no_launch=False,
                                                   environ={ENV: "1"})
    assert not on and not refuse and "without -debug_mode" in line
    on, _line, refuse = play_session.rig_debug_mode(True, hook_docs=True, no_launch=False,
                                                    environ={ENV: "yes"})
    assert not on and refuse


def test_1402_both_switches_start_the_game_with_debug_mode_and_say_so(tmp_path):
    on, line, refuse = play_session.rig_debug_mode(True, hook_docs=True, no_launch=False,
                                                   environ={ENV: "1"})
    assert on and not refuse and "debug_mode is ON" in line
    session, said, spawned = _session(tmp_path, debug_mode=True)
    assert play_session.DEBUG_ARG in session.game_args()
    session.launch()
    assert play_session.DEBUG_ARG in spawned[0]
    assert any("debug_mode is ON" in s for s in said)


def test_1402_the_real_documents_folder_and_a_soak_refuse_it():
    for hook, no_launch in ((False, False), (True, True)):
        on, line, refuse = play_session.rig_debug_mode(True, hook_docs=hook, no_launch=no_launch,
                                                       environ={ENV: "1"})
        assert not on and refuse and "--hook-docs" in line
    on, line, refuse = play_session.rig_debug_mode(True, hook_docs=True, no_launch=False,
                                                   environ={ENV: "1", play_session.SOAK_LEG_ENV: "1"})
    assert not on and refuse and "soak" in line


def test_1402_play_ai_refuses_the_option_without_the_rig_variable(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(ENV, raising=False)
    user = tmp_path / "user"
    user.mkdir()
    rc = cli.main(["play-ai", "--me", "HAI", "--ai", "GER", "--user-dir", str(user), "--hook-docs",
                   "--rig-debug-mode", "--game-dir", str(tmp_path)])
    assert rc == 1 and ENV in capsys.readouterr().err


def test_1402_the_option_is_hidden_from_play_ai_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["play-ai", "--help"])
    assert "rig-debug-mode" not in capsys.readouterr().out
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "rig-debug-mode" not in readme


def test_1402_a_soak_plan_with_the_option_is_refused(tmp_path):
    plan = type("Plan", (), {"seat": None, "ais": ["GER"], "clock_hold": "pause", "vanilla": True,
                             "strict": True, "plan_gather_s": 0, "extra": ["--rig-debug-mode"]})()
    rig = type("Rig", (), {"dll": tmp_path / "x.dll", "user_dir": tmp_path, "game_dir": None})()
    with pytest.raises(ValueError, match="soak"):
        soak.play_ai_argv(plan, "S", rig, tmp_path, first=True)
    src = Path(soak.__file__).read_text(encoding="utf-8")
    assert 'os.environ["HOI4_SOAK_LEG"] = "1"' in src


def test_1402_the_rig_missile_switch_lifts_only_the_rocket_site_refusal(monkeypatch):
    # E5 of the edited-save check needs nuclear_missile_strike; off unless HOI4_RIG_MISSILE_STRIKE=1,
    # and the submarine strike stays off either way
    w = raid_plan.World("USA", command_power=99.0, nukes={"nuclear_bomb": 3})
    types = {"nuclear_missile_strike": {"command_power": 5, "nukes": 1, "starts": ["rocket_site"]},
             "nuclear_missile_strike_submarine": {"nukes": 1, "starts": ["submarine"]}}
    seen = "has not been seen in a running game"
    monkeypatch.delenv(raid_plan.MISSILE_STRIKE_ENV, raising=False)
    for rtype in types:
        with pytest.raises(raid_plan.Refused, match=seen):
            raid_plan.plan({"type": rtype}, w, types, None, {}, lambda t: 1)
    monkeypatch.setenv(raid_plan.MISSILE_STRIKE_ENV, "1")
    with pytest.raises(raid_plan.Refused) as got:   # passes the gate, stops at the next check
        raid_plan.plan({"type": "nuclear_missile_strike"}, w, types, None, {}, lambda t: 1)
    assert seen not in str(got.value)
    with pytest.raises(raid_plan.Refused, match=seen):
        raid_plan.plan({"type": "nuclear_missile_strike_submarine"}, w, types, None, {}, lambda t: 1)
