"""#572: play-ai --arm plain and reflex ask no model and start no responder; llm is unchanged."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import baked, play_session


def _session(tmp_path, arm, spawned):
    def spawn(argv, **kw):
        spawned.append(argv)
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, pid=1)

    s = play_session.Session("HAI", ["GER"], game_dir=tmp_path, user_dir=tmp_path, run_root=tmp_path / "runs",
                             out=lambda line: None, spawn=spawn, running=lambda: False, launch_game=False,
                             arm=arm)
    s.mod_dir = tmp_path / "mod" / "llm_bridge"
    return s


def _no_model(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a model was asked")

    monkeypatch.setattr(baked, "make_plan", boom)
    from hoi4_harness.agent.llm import claude_cli

    monkeypatch.setattr(claude_cli, "ClaudeCliClient", boom)


def test_572_plain_removes_the_plan_and_starts_no_responder(tmp_path, monkeypatch):
    _no_model(monkeypatch)
    calls = []
    monkeypatch.setattr(baked, "uninstall", lambda mod_dir, tag=None: calls.append(tag) or [])
    monkeypatch.setattr(baked, "install", lambda *a, **k: pytest.fail("plain installs no plan"))
    spawned = []
    s = _session(tmp_path, "plain", spawned)
    s.plans()
    s.start_helpers()
    assert calls == ["GER"] and spawned == [] and s.responders == {}


def test_572_reflex_installs_an_empty_plan_and_starts_no_responder(tmp_path, monkeypatch):
    _no_model(monkeypatch)
    got = {}
    monkeypatch.setattr(baked, "offline_channel", lambda *a, **k: "channel")
    monkeypatch.setattr(baked, "compile_plan",
                        lambda plan, tag, channel, watch: got.update(plan=plan, tag=tag) or "compiled")
    monkeypatch.setattr(baked, "install", lambda compiled, mod_dir, tag=None: got.update(installed=tag) or [])
    spawned = []
    s = _session(tmp_path, "reflex", spawned)
    s.plans()
    s.start_helpers()
    assert got["plan"]["rules"] == [] and got["installed"] == "GER" and spawned == []


def test_572_llm_arm_still_starts_a_responder(tmp_path):
    spawned = []
    s = _session(tmp_path, "llm", spawned)
    s.start_helpers()
    assert any("baked" in argv for argv in spawned)


def test_572_an_unknown_arm_is_refused(tmp_path):
    with pytest.raises(ValueError, match="human"):
        _session(tmp_path, "human", [])


def test_572_play_ai_has_the_arm_flag():
    from hoi4_harness import cli

    args = cli.build_parser().parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--arm", "plain"])
    assert args.arm == "plain"
