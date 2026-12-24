"""#334: play-ai's prepare step runs the real live_setup.prepare against a temp user folder."""

import json

from hoi4_harness import play_session


def test_334_prepare_playset_installs_the_mod_backs_up_and_goes_vanilla(tmp_path, monkeypatch):
    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(json.dumps({"enabled_mods": ["mod/ugc_1.mod"],
                                                    "disabled_dlcs": []}), encoding="utf-8")
    (user / "settings.txt").write_text('language="l_english"\nsave_as_binary=yes\n', encoding="utf-8")
    live = play_session._live_setup()                         # the real scripts/live_setup.py
    monkeypatch.setattr(live, "list_processes", lambda: [])   # this test's folder is not the game's
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=lambda line: None, vanilla=True)
    session.prepare_playset()
    assert (user / "mod" / "llm_bridge" / "descriptor.mod").is_file()
    assert (user / "mod" / "llm_bridge.mod").is_file()
    assert session.backup and (user / "live_setup_backups" / session.backup / "dlc_load.json").is_file()
    assert json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))["enabled_mods"] == \
        ["mod/llm_bridge.mod"]
    assert "save_as_binary=no" in (user / "settings.txt").read_text(encoding="utf-8")
