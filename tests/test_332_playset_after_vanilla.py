"""#332: play-ai --vanilla regenerates the playset files after it switches the playset to vanilla
(the default keeps the person's playset since #435)."""

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import play_session, playset_files


def test_332_playset_files_are_built_for_the_vanilla_playset(tmp_path, monkeypatch):
    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ugc_map.mod"]}))
    seen = []

    def prepare(user_dir, **k):          # what live_setup.prepare does to dlc_load.json
        (user_dir / "dlc_load.json").write_text(json.dumps(
            {"enabled_mods": ["mod/ugc_map.mod", "mod/llm_bridge.mod"]}))
        seen.append(("prepare", json.loads((user_dir / "dlc_load.json").read_text())["enabled_mods"]))

    def regenerate(user_dir, mod, game_dir):
        seen.append(("regenerate", json.loads((user_dir / "dlc_load.json").read_text())["enabled_mods"]))
        return ""

    def declare(user_dir):               # #1071: the bridge's dependencies, from the vanilla list
        seen.append(("declare", json.loads((user_dir / "dlc_load.json").read_text())["enabled_mods"]))
        return []

    live = SimpleNamespace(prepare=prepare, regenerate_playset=regenerate, declare_load_order=declare,
                           list_backups=lambda user_dir: [], list_processes=lambda: [])
    monkeypatch.setattr(play_session, "_live_setup", lambda: live)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda line: None, vanilla=True)
    session.prepare_playset()
    assert seen[-2:] == [("declare", ["mod/llm_bridge.mod"]), ("regenerate", ["mod/llm_bridge.mod"])]


def test_332_a_failed_rebuild_stops_the_start_and_puts_the_settings_back(tmp_path, monkeypatch):
    user = tmp_path / "user"
    (user / "mod" / "llm_bridge").mkdir(parents=True)
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ugc_map.mod"]}))
    # prepare built the playset files for the Workshop map mod
    (user / "mod" / "llm_bridge" / playset_files.STAMP).write_text(json.dumps({"mods": ["mod/ugc_map.mod"]}))
    restored, prepared = [], []

    class SetupError(Exception):
        pass

    live = SimpleNamespace(
        SetupError=SetupError, list_processes=lambda: [], declare_load_order=lambda user_dir: [],
        prepare=lambda user_dir, **k: prepared.append(1),
        regenerate_playset=lambda *a: "playset files: NOT regenerated (OSError: boom)",
        list_backups=lambda user_dir: [SimpleNamespace(name="b1")] if prepared else [],
        restore=lambda user_dir, **k: restored.append(k["backup_name"]))
    monkeypatch.setattr(play_session, "_live_setup", lambda: live)
    said = []
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append,
                                   running=lambda: False, vanilla=True)
    monkeypatch.setattr(session, "check", lambda: [])
    monkeypatch.setattr(session, "plans", lambda: pytest.fail("planned after a failed rebuild"))
    assert session.run() == 1
    assert any("not rebuilt for vanilla" in line and "OSError: boom" in line for line in said)
    assert restored == ["b1"]
