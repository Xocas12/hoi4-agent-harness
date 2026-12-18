"""#332: play-ai regenerates the playset files after it switches the playset to vanilla."""

import json
from types import SimpleNamespace

from hoi4_harness import play_session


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

    live = SimpleNamespace(prepare=prepare, regenerate_playset=regenerate,
                           list_backups=lambda user_dir: [], list_processes=lambda: [])
    monkeypatch.setattr(play_session, "_live_setup", lambda: live)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda line: None)
    session.prepare_playset()
    assert seen[-1] == ("regenerate", ["mod/llm_bridge.mod"])
