"""Issue #157: the memory guard, and the process helpers it once restarted the game with.

The automatic restart itself (``GameRestarter``: relaunch, then the load walk by click) was
deleted in #586 (an agent does not click, #568). What stays: the guard's resumable stop, the
``restart`` setting failing the campaign check, and ``campaign/launch.py``'s WMI launch and
single-pid kill, which play-ai's isolated launch and the overnight rig still use. Nothing real
is launched or killed: the OS call is injected."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from hoi4_harness.campaign import launch as R
from hoi4_harness.campaign.progress import ProgressTracker
from hoi4_harness.campaign.runner import CampaignLog, CampaignSupervisor
from hoi4_harness.config import HarnessConfig
from hoi4_harness.types import GameState


def _sup(tmp_path, **cfg):
    config = HarnessConfig(country="GER", dry_run=False, campaign_on_memory="restart", **cfg)
    sup = CampaignSupervisor(config, env=None, tracker=ProgressTracker(), log=CampaignLog(None),
                             run_dir=tmp_path, watchdog=None)
    sup.saves = None
    sup.calls = []

    def recovery(state):
        sup.calls.append("save")
        sup.saves_taken += 1
    sup._recovery_save = recovery
    return sup



STATE = GameState(country="GER", date="1942-06-27")


def test_157_no_live_game_falls_back_to_the_resumable_stop(tmp_path):
    sup = _sup(tmp_path)
    stop = sup._memory_check(STATE, read=lambda _n: 50.0)
    assert "--resume" in stop and sup.calls == ["save"]
    assert not hasattr(sup, "restarter")                      # #586: nothing to restart with


def test_157_the_default_is_still_stop(tmp_path):
    assert HarnessConfig().campaign_on_memory == "stop"


# --- the real-machine helpers, with the OS call injected ---------------------------------------


def test_157_wmi_launch_goes_through_win32_process_create(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen = {}

    def run(cmd, **_kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout="5150\n", stderr="")

    pid = R.wmi_launch(Path("C:/Games/it's HOI4"), ["-gdpr-compliant", "-debug_mode"], run=run)
    script = seen["cmd"][-1]
    assert pid == 5150
    assert "Win32_Process" in script and "-debug_mode" in script and "Create" in script
    assert "it''s HOI4" in script                      # quoted for PowerShell


def test_157_wmi_launch_failure_is_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    run = lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")  # noqa: E731
    assert R.wmi_launch(Path("C:/x"), [], run=run) is None


def test_157_kill_is_one_pid_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen = []
    run = lambda cmd, **_k: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0)  # noqa: E731
    assert R.kill_pid(4242, run=run) is True
    assert seen == [["taskkill", "/PID", "4242", "/F"]]


def test_157_process_pids_parse(monkeypatch):
    from hoi4_harness.campaign import watch

    monkeypatch.setattr(sys, "platform", "win32")
    out = '"hoi4.exe","4242","Console","1","60,000 K"\n"hoi4.exe","99","Console","1","1 K"\n'
    monkeypatch.setattr(watch.subprocess, "run",
                        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, stdout=out, stderr=""))
    assert watch.process_pids("hoi4.exe") == [4242, 99]


def test_157_restart_is_a_choice_and_preflight_checks_game_dir(tmp_path):
    from hoi4_harness.campaign.preflight import FAIL, check_focus_policy
    from hoi4_harness.settings_model import _CHOICE_TABLE

    assert "restart" in _CHOICE_TABLE["campaign_on_memory"]
    config = HarnessConfig(campaign_on_memory="restart", game_dir=tmp_path)
    assert any(c.status == FAIL and c.name == "restart" for c in check_focus_policy(config))
    (tmp_path / "hoi4.exe").write_bytes(b"")
    # #568: the restart clicked through the menus; it fails the check wherever the game is
    assert any(c.status == FAIL and c.name == "restart" and "does not click" in c.detail
               for c in check_focus_policy(config))


def test_157_preflight_fails_on_the_opengl_renderer(tmp_path):
    # OpenGL leaked 20-32 GB/hour; DirectX 11 on the same save did not (2026-11-27).
    from hoi4_harness.campaign.preflight import renderer_check

    (tmp_path / "pdx_settings.txt").write_text('"Graphics"={\n\t"renderer"={\n\t\tvalue="opengl"\n'
                                               '\t\tversion=0\n\t}\n}\n', encoding="utf-8")
    assert renderer_check(tmp_path).status == "FAIL"
    (tmp_path / "pdx_settings.txt").write_text('"Graphics"={\n\t"renderer"={\n\t\tvalue="dx11"\n'
                                               '\t}\n}\n', encoding="utf-8")
    assert renderer_check(tmp_path).status == "PASS"
