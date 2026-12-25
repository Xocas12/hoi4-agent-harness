"""#586: the menu walks #569 left running only against the fake game are deleted, with the
settings and flags that started them (an agent does not click, #568; docs/no-input.md).

A removed flag or profile key is refused with a sentence that names its replacement
(``play-ai --continue-save``, docs/no-input.md), not with argparse's "unrecognized arguments"
or a bare "unknown key".
"""

from __future__ import annotations

import importlib
import json
from dataclasses import fields
from pathlib import Path

import pytest

from hoi4_harness import config as C
from hoi4_harness.cli import build_parser, main
from hoi4_harness.config import HarnessConfig

REPO = Path(__file__).resolve().parents[1]

GONE_MODULES = ("lobby", "lobby_scan", "new_game", "load_walk", "restart")
GONE_FLAGS = ("--lobby-rule", "--lobby-scan", "--lobby-calibrate", "--new-game")
GONE_KEYS = (
    "campaign_take_focus", "campaign_take_focus_idle_seconds",
    "campaign_lobby_rule", "campaign_lobby_points", "campaign_lobby_scan",
    "campaign_lobby_calibrate", "campaign_lobby_dump",
    "campaign_new_game", "campaign_new_game_label",
    "campaign_restart_max", "campaign_restart_save_wait_seconds",
    "campaign_restart_window_wait_seconds", "campaign_restart_menu_settle_seconds",
    "campaign_restart_load_wait_seconds", "campaign_restart_focus_wait_seconds",
)


@pytest.mark.parametrize("module", GONE_MODULES)
def test_586_the_walk_modules_are_deleted(module):
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module(f"hoi4_harness.campaign.{module}")


def test_586_no_restarter_idle_gate_or_focus_take_is_left():
    from hoi4_harness.adapters import headless, input_guard
    from hoi4_harness.campaign import launch, watch

    assert not hasattr(launch, "GameRestarter") and not hasattr(launch, "build_for_run")
    assert not hasattr(headless, "idle_gated")
    assert not hasattr(input_guard.InputGuard, "gate_take")
    patient = watch.PatientFocus(lambda title: None)
    assert not hasattr(patient, "take")
    # what play-ai's launch and the overnight rig still need stays
    assert callable(launch.wmi_launch) and callable(launch.kill_pid)


def test_586_the_config_has_none_of_the_removed_fields():
    names = {f.name for f in fields(HarnessConfig)}
    assert not names & set(GONE_KEYS)
    assert set(GONE_KEYS) <= set(getattr(C, "RETIRED_KEYS", {}))


@pytest.mark.parametrize("flag", GONE_FLAGS)
def test_586_a_removed_flag_says_what_replaced_it(flag, capsys):
    with pytest.raises(SystemExit) as stop:
        build_parser().parse_args(["play", flag])
    assert stop.value.code == 2                      # a usage error, as argparse's own are
    err = capsys.readouterr().err
    assert "--continue-save" in err and "docs/no-input.md" in err and flag in err
    assert "unrecognized arguments" not in err


@pytest.mark.parametrize("flag", GONE_FLAGS)
def test_586_a_removed_flag_is_not_in_the_help(flag):
    assert flag not in build_parser()._subparsers._group_actions[0].choices["play"].format_help()


@pytest.mark.parametrize("key", GONE_KEYS)
def test_586_a_profile_naming_a_removed_key_says_what_replaced_it(key, tmp_path):
    profile = tmp_path / "p.json"
    profile.write_text(json.dumps({key: True}), encoding="utf-8")
    with pytest.raises(KeyError) as caught:
        HarnessConfig.from_file(profile)
    assert type(caught.value).__name__ == "RetiredConfigKey"
    text = str(caught.value)
    assert key in text and "--continue-save" in text and "docs/no-input.md" in text
    assert isinstance(caught.value, KeyError)        # still caught where an unknown key is


def test_586_the_cli_prints_the_sentence_for_a_profile_with_a_removed_key(tmp_path, capsys):
    profile = tmp_path / "p.json"
    profile.write_text(json.dumps({"campaign_lobby_rule": True}), encoding="utf-8")
    assert main(["campaign-check", "--profile", str(profile)]) == 2
    err = capsys.readouterr().err
    assert "campaign_lobby_rule" in err and "--continue-save" in err and "Traceback" not in err


def test_586_an_unknown_key_is_still_an_unknown_key():
    with pytest.raises(KeyError, match="Unknown configuration key") as caught:
        HarnessConfig().merge({"campaign_lobby_rulez": True})
    assert type(caught.value) is KeyError


def test_586_every_shipped_profile_still_loads():
    paths = sorted(list((REPO / "profiles").glob("*.json")) + [REPO / "bench" / "profile.json"])
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            continue
        assert not set(data) & set(GONE_KEYS), path.name


def test_586_the_settings_window_shows_the_sentence_for_a_removed_key(tmp_path):
    from hoi4_harness.settings_model import SettingsModel

    profile = tmp_path / "p.json"
    profile.write_text(json.dumps({"campaign_take_focus": True}), encoding="utf-8")
    with pytest.raises(KeyError, match="continue-save"):
        SettingsModel().load(profile)


def test_586_bench_and_night_say_the_load_walk_is_gone(tmp_path, capsys, monkeypatch):
    assert main(["bench", "--runs", str(tmp_path / "runs")]) == 2
    out = capsys.readouterr().out
    assert "no longer relaunched and loaded by click" in out and "--continue-save" in out


def test_586_a_kept_path_choice_on_a_fresh_start_says_which_rule_to_set(tmp_path):
    from hoi4_harness.campaign.runner import CampaignLog, _choose_path, save_state

    run_dir = tmp_path / "run"
    run_dir.mkdir()
    save_state(run_dir, path_choice={"country": "SWE", "rule": "SWE_ai_behavior",
                                     "option": "FASCIST", "reason": "r", "source": "model"})
    config = HarnessConfig(country="SWE", campaign_choose_path=True)
    lines: list[str] = []
    log = CampaignLog(None, lines.append)
    _choose_path(config, None, None, run_dir, log)
    assert any("set SWE_ai_behavior=FASCIST" in line for line in lines)
    lines.clear()
    _choose_path(config, None, None, run_dir, log, resume=True)
    assert not any("the rule is not set for you" in line for line in lines)
