"""#1046: play-ai's defaults. With no control flag the profile is commander,micro=ai (the LLM keeps
every domain, the game's AI moves single divisions), and on Windows, when play-ai launches the
game, the command DLL is built (while the countries plan) and loaded; a missing compiler or a
failed build is one line, never a refusal."""

from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import bench_live, cli, cmdchannel, play_session, r10_scenarios, soak, tools
from hoi4_harness import control_profile as CP

BUILD_PY = Path(__file__).resolve().parents[1] / "mod" / "command_dll" / "build.py"


def _front_intent(profile):
    found = [s for s in tools.order_specs("GER", live=True, profile=profile) if s.name == "front_intent"]
    return found[0] if found else None


# --- 1. the control default ----------------------------------------------------------------------

def test_1046_the_default_is_commander_with_micro_left_to_the_ai():
    p = CP.resolve(environ={})
    assert p.preset == "commander" and p.level("micro") == "ai"
    for name, d in CP.DOMAINS.items():
        if name != "micro":
            assert p.level(name) == d.levels[-1], name
    assert CP.parse(None).levels == p.levels
    assert CP.resolve("commander", environ={}).level("micro") == "command"
    # $HOI4_CONTROL still replaces the default
    assert CP.resolve(environ={"HOI4_CONTROL": "commander"}).level("micro") == "command"


def test_1046_a_recorded_profile_keeps_its_own_micro_level():
    recorded = CP.resolve("commander", environ={}).text()       # what session.json holds
    assert "micro=command" in recorded
    assert CP.resolve(recorded, environ={}).level("micro") == "command"
    assert CP.parse(recorded).level("micro") == "command"


def test_1046_with_micro_at_ai_the_prompt_and_tools_offer_no_unit_orders():
    p = CP.resolve(environ={})
    prompt = p.prompt_text(dll=True)
    assert "alone runs: unit micro" in prompt
    assert "front_intent" in prompt                              # the fronts stay the LLM's
    tool = _front_intent(p)
    assert tool is not None
    assert "Unit orders go out" not in tool.description
    assert "No division is ordered one by one" in tool.description
    assert "fronts" not in p.route_words()
    full = CP.resolve("commander", environ={})
    assert "Unit orders go out" in _front_intent(full).description
    assert "fronts" in full.route_words()


def test_1046_the_default_turns_on_no_unproven_route():
    p = CP.resolve(environ={})
    assert not p.unproven
    assert not any(w.endswith("-unproven") for w in p.route_words())


# --- 2. the command DLL default ------------------------------------------------------------------

def _args(**kw):
    base = {"command_dll": None, "no_command_dll": False, "no_launch": False}
    base.update(kw)
    return SimpleNamespace(**base)


def test_1046_play_ai_asks_for_a_build_on_windows_when_it_launches_the_game():
    assert cli._dll_request(_args(), environ={}, windows=True) == ("build", True)
    assert cli._dll_request(_args(no_command_dll=True), environ={}, windows=True) == (None, False)
    for word in ("off", "OFF", "0", "none"):
        assert cli._dll_request(_args(), environ={cmdchannel.ENV: word}, windows=True) == (None, False)
    assert cli._dll_request(_args(no_launch=True), environ={}, windows=True) == (None, False)
    assert cli._dll_request(_args(), environ={}, windows=False) == (None, False)    # Linux, macOS
    assert cli._dll_request(_args(command_dll="C:/x/llmb_cmd.dll"), environ={}, windows=True) == (
        "C:/x/llmb_cmd.dll", False)
    assert cli._dll_request(_args(), environ={cmdchannel.ENV: "build"}, windows=False) == ("build", False)


def test_1046_the_off_switch_is_on_the_command_line():
    parser = cli.build_parser()
    assert parser.parse_args(["play-ai", "--no-command-dll"]).no_command_dll is True
    assert parser.parse_args(["play-ai"]).no_command_dll is False


def test_1046_the_build_runs_in_a_thread_and_is_done_once(tmp_path, monkeypatch):
    calls, gate = [], threading.Event()

    def build(exe, root):
        calls.append(exe)
        gate.wait(5)
        dll = Path(root) / "llmb_cmd.dll"
        dll.write_bytes(b"MZ")
        return dll

    monkeypatch.setattr(cmdchannel, "build_dll", build)
    said: list[str] = []
    pending = cli._DllBuild("build", tmp_path / "game", tmp_path, said.append, by_default=True)
    deadline = time.monotonic() + 5
    while not calls and time.monotonic() < deadline:
        time.sleep(0.01)
    assert calls and pending.expected            # started before anyone asked for the result
    gate.set()
    assert pending.result() == tmp_path / "llmb_cmd.dll"
    assert pending.result() == tmp_path / "llmb_cmd.dll"
    assert len(calls) == 1 and said == []


@pytest.mark.parametrize("cc", [None, "C:/llvm/bin/clang.exe"])
def test_1046_no_compiler_or_a_failed_build_is_one_line_and_never_a_refusal(tmp_path, monkeypatch, cc):
    monkeypatch.setattr(cmdchannel, "build_dll", lambda exe, root: None)
    monkeypatch.setattr(cmdchannel, "compiler", lambda environ=None: cc)
    said: list[str] = []
    pending = cli._DllBuild("build", tmp_path / "game", tmp_path, said.append, by_default=True)
    assert pending.result() is None
    assert len(said) == 1
    line = said[0]
    assert line.startswith("Command DLL: could not be built: ")
    assert cli.DLL_LOST in line and "--no-command-dll" in line
    assert ("LLMB_CC" in line) if cc is None else (f"the build with {cc} failed" in line)


def test_1046_the_session_resolves_the_build_after_the_plans(tmp_path):
    order: list[str] = []

    class Build:
        def result(self):
            order.append("dll")
            return tmp_path / "llmb_cmd.dll"

    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=lambda *a: None,
                                   spawn=lambda argv, **k: None, running=lambda: False,
                                   launch_game=False, command_dll=Build())
    session.dir.mkdir(parents=True, exist_ok=True)
    (session.dir / "session.json").write_text(json.dumps({"command_dll": None}), encoding="utf-8")
    assert session._dll_known() is None                         # session.json's first write waits on nothing
    session.check = lambda: []
    session.prepare_playset = lambda: order.append("prepare")
    session.plans = lambda: order.append("plans")
    session.start_helpers = lambda: order.append("helpers")
    session.wait_ready = lambda: None
    session.check_tables = lambda late: None
    session.launch = lambda: order.append("launch")
    session.finish = lambda: None
    assert session.run() == 0
    assert order == ["prepare", "plans", "dll", "helpers", "launch"]
    assert session.command_dll == tmp_path / "llmb_cmd.dll" and order.count("dll") == 1
    record = json.loads((session.dir / "session.json").read_text(encoding="utf-8"))
    assert record["command_dll"] == str(tmp_path / "llmb_cmd.dll")


def test_1046_a_path_is_still_taken_as_given(tmp_path):
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    pending = cli._DllBuild(str(dll), tmp_path, tmp_path, print)
    assert pending.expected and pending.result() == dll.resolve()
    assert not cli._DllBuild(None, tmp_path, tmp_path, print).expected


# --- 3. the compiler lookup ----------------------------------------------------------------------

def _build_module():
    spec = importlib.util.spec_from_file_location("llmb_dll_build_test", BUILD_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(os.name != "nt", reason="the common installs are Windows folders")
def test_1046_the_compiler_lookup_finds_a_common_install_off_path(tmp_path, monkeypatch):
    build = _build_module()
    old = tmp_path / "dev" / "tools" / "llvm-mingw-20250101-ucrt-x86_64" / "bin"
    new = tmp_path / "dev" / "tools" / "llvm-mingw-20261215-ucrt-x86_64" / "bin"
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / "clang.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))          # clang is not on PATH
    environ = {"SystemDrive": str(tmp_path), "USERPROFILE": str(tmp_path / "home")}
    assert build.locate_cc(None, environ) == str(new / "clang.exe")       # the newest release
    named = tmp_path / "named" / "clang.exe"
    named.parent.mkdir()
    named.write_bytes(b"MZ")
    assert Path(build.locate_cc(None, {**environ, "LLMB_CC": str(named)})) == named   # LLMB_CC first
    assert build.locate_cc(None, {"SystemDrive": str(tmp_path / "none"),
                                  "USERPROFILE": str(tmp_path / "none")}) is None


def test_1046_off_windows_no_common_install_is_searched(monkeypatch):
    build = _build_module()
    monkeypatch.setattr(build.os, "name", "posix")
    assert build.common_installs({"SystemDrive": "C:"}) == []


# --- 4. the rig launchers name their control -----------------------------------------------------

def test_1046_bench_soak_and_rehearsal_launchers_name_their_control(tmp_path):
    rig = bench_live.RigPaths(dll=str(tmp_path / "llmb_cmd.dll"), user_dir=str(tmp_path / "user"),
                              game_dir=None)
    scn = SimpleNamespace(llm="GER", start="1939", tell="")
    for arm in ("plain", "llm", "reflex", "micro"):
        argv = bench_live.play_ai_argv(scn, arm, seat="POL", save_name="x.hoi4", rig=rig, runs=tmp_path)
        control = argv[argv.index("--control") + 1]
        assert control == bench_live.ARM_CONTROL.get(arm, (arm, "commander"))[1]
    plan = SimpleNamespace(seat="POL", ais=["GER"], clock_hold="pause", plan_gather_s=0, extra=())
    argv = soak.play_ai_argv(plan, "x.hoi4", rig, tmp_path, first=True)
    assert argv[argv.index("--control") + 1] == "commander"
    sc = next(iter(r10_scenarios.SCENARIOS.values()))
    argv = r10_scenarios.launch_args(sc, me="HAI", save_name="x.hoi4", rig=tmp_path, dll="x.dll")
    assert argv[argv.index("--control") + 1] == "commander"


# --- 5. one place for the defaults ---------------------------------------------------------------

def test_1046_the_defaults_live_in_one_module_a_setup_window_can_import():
    from hoi4_harness import play_defaults as D

    assert D.CONTROL == CP.DEFAULT_SPEC == "commander,micro=ai"
    assert CP.parse(D.CONTROL).levels == CP.resolve(environ={}).levels
    assert D.DLL_ENV == cmdchannel.ENV and cli.DLL_LOST is D.DLL_LOST and cli.DLL_OFF is D.DLL_OFF
    assert D.dll_request(environ={}, windows=True) == ("build", True)
    assert D.dll_request(environ={}, windows=True, no_launch=True) == (None, False)
    assert D.dll_request(no_command_dll=True, environ={}, windows=True) == (None, False)
