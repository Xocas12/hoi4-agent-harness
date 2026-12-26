"""#711: functions nothing called are gone, and the reload probe no longer offers a --shots path
that imported a module (hoi4_harness.capture) the package never had."""

from __future__ import annotations

import importlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

GONE = {
    "hoi4_harness.responder:Responder": ["_person_reads", "_person_ally", "_own_recent", "wait_jobs"],
    "hoi4_harness.memchannel": ["_get_thread_priority", "_percentile"],
    "hoi4_harness.steer_patch": ["pick_args"],
    "hoi4_harness.modgen": ["write_stubs"],
    "hoi4_harness.mb_ops": ["uninstall_live"],
    "hoi4_harness.inbox:Inbox": ["oldest_pending_age"],
    "hoi4_harness.agent.llm.claude_session:ClaudeSession": ["mcp_status"],
    "hoi4_harness.world": ["end_campaign", "read_controllers"],
    "hoi4_harness.settings_model:SettingsModel": ["add_row", "update_row"],
    "hoi4_harness.settings_model": ["default_model_for"],
    "hoi4_harness.adapters.ui_scripts": ["computed_targets"],
    "hoi4_harness.world_full": ["_round5"],
    # test-only: no product caller
    "hoi4_harness.front_reflex": ["reflex_lines"],
    "hoi4_harness.front_orders": ["compile_sector_postures"],
    "hoi4_harness.fog": ["map_vision"],
    "hoi4_harness.setup_model:Setup": ["native_args"],
}


def _owner(spec: str):
    module, _, attr = spec.partition(":")
    owner = importlib.import_module(module)
    return getattr(owner, attr) if attr else owner


@pytest.mark.parametrize("spec", sorted(GONE))
def test_711_each_dead_function_is_deleted(spec):
    owner = _owner(spec)
    assert [name for name in GONE[spec] if hasattr(owner, name)] == []


def _probe():
    path = ROOT / "scripts" / "probe_gui_reload.py"
    spec = importlib.util.spec_from_file_location("probe_gui_reload_711", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return path, module


def test_711_the_reload_probe_has_no_shots_path(tmp_path, monkeypatch, capsys):
    path, probe = _probe()
    assert "hoi4_harness import capture" not in path.read_text(encoding="utf-8")
    assert importlib.util.find_spec("hoi4_harness.capture") is None
    assert not hasattr(probe, "_capture")
    monkeypatch.setattr(probe, "poke", lambda *a, **k: pytest.fail("--shots was accepted"))
    with pytest.raises(SystemExit):
        probe.main(["poke", "--mod-dir", str(tmp_path / "mod"), "--log-dir", str(tmp_path),
                    "--shots", str(tmp_path / "shots")])
    assert "unrecognized arguments: --shots" in capsys.readouterr().err
