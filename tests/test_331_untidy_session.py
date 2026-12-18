"""#331: a refused prepare or restore is told in words with the command that fixes it."""

import json
from types import SimpleNamespace

from hoi4_harness import play_session


class SetupError(Exception):
    pass


def _session(tmp_path, said, monkeypatch, *, prepare_fails=False, restore_fails=False):
    def prepare(*a, **k):
        if prepare_fails:
            raise SetupError("dlc_load.json already enables llm_bridge: the last session's playset "
                             "was not restored")

    def restore(*a, **k):
        if restore_fails:
            raise SetupError("HOI4 is running (hoi4.exe)")

    live = SimpleNamespace(SetupError=SetupError, prepare=prepare, restore=restore,
                           list_backups=lambda user: [], list_processes=lambda: [],
                           regenerate_playset=lambda *a: "")
    monkeypatch.setattr(play_session, "_live_setup", lambda: live)
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path,
                                   run_root=tmp_path / "runs", out=said.append,
                                   running=lambda: False, launch_game=False)
    monkeypatch.setattr(session, "check", lambda: [])
    return session


def test_331_prepare_refused_names_the_last_backup_and_the_command(tmp_path, monkeypatch):
    old = tmp_path / "runs" / "play-ger-vs-sov"
    old.mkdir(parents=True)
    (old / "session.json").write_text(json.dumps({"backup": "20261217-160000", "started": 5}))
    said = []
    session = _session(tmp_path, said, monkeypatch, prepare_fails=True)
    assert session.run() == 1                      # no traceback: the error is caught
    text = "\n".join(said)
    assert "Cannot start: dlc_load.json already enables llm_bridge" in text
    assert "live_setup.py\" restore --apply --backup 20261217-160000" in text


def test_331_restore_refused_says_settings_were_not_put_back(tmp_path, monkeypatch):
    said = []
    session = _session(tmp_path, said, monkeypatch, restore_fails=True)
    monkeypatch.setattr(session, "plans", lambda: None)
    monkeypatch.setattr(session, "start_helpers", lambda: None)
    monkeypatch.setattr(session, "wait_ready", lambda: [])
    monkeypatch.setattr(session, "wait", lambda: None)
    session.backup = None
    monkeypatch.setattr(session, "prepare_playset", lambda: setattr(session, "backup", "b7"))
    assert session.run() == 0
    text = "\n".join(said)
    assert "Your game settings were NOT put back: HOI4 is running" in text
    assert "restore --apply --backup b7" in text
