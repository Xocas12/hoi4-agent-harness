"""#677: a failure or Ctrl+C midway through prepare rolls the person's user folder back from the
backup that prepare itself made, and says which; an error inside restore is reported as 'NOT put
back' with the backup's path. The real scripts/live_setup.py against a temp user folder."""

import json

import pytest

from hoi4_harness import play_session

DLC = json.dumps({"enabled_mods": ["mod/ugc_1.mod"], "disabled_dlcs": []})
SETTINGS = 'language="l_english"\nsave_as_binary=yes\n'


def _session(tmp_path, monkeypatch, fail_on="settings.txt", error=PermissionError):
    user = tmp_path / "user"
    user.mkdir()
    (user / "dlc_load.json").write_text(DLC, encoding="utf-8")
    (user / "settings.txt").write_text(SETTINGS, encoding="utf-8")
    live = play_session._live_setup()
    monkeypatch.setattr(live, "list_processes", lambda: [])
    real = live._write

    def write(path, text):
        if path.name == fail_on:
            raise error(f"locked: {path.name}")
        real(path, text)

    monkeypatch.setattr(live, "_write", write)
    said: list[str] = []
    session = play_session.Session("POL", ["GER"], game_dir=tmp_path / "game", user_dir=user,
                                   run_root=tmp_path / "runs", out=said.append, launch_game=False,
                                   running=lambda: False)
    monkeypatch.setattr(session, "check", lambda: [])
    return session, user, said, live, real


@pytest.mark.parametrize("error", [PermissionError, KeyboardInterrupt])
def test_677_a_write_failing_midway_leaves_dlc_load_and_settings_as_they_were(tmp_path, monkeypatch,
                                                                             error):
    session, user, said, live, real = _session(tmp_path, monkeypatch, error=error)
    assert session.run() == 1
    assert (user / "dlc_load.json").read_text(encoding="utf-8") == DLC
    assert (user / "settings.txt").read_text(encoding="utf-8") == SETTINGS
    text = "\n".join(said)
    assert session.backup and f"from the backup this start made ({session.backup})" in text
    assert "Your game settings and mods are back as they were." in text


def test_677_an_error_inside_restore_says_not_put_back_with_the_backup_path(tmp_path, monkeypatch):
    session, user, said, live, _ = _session(tmp_path, monkeypatch)

    def broken(*a, **k):
        raise ValueError("bad manifest")

    monkeypatch.setattr(live, "restore", broken)
    assert session.run() == 1
    text = "\n".join(said)
    assert "Your game settings were NOT put back (ValueError: bad manifest)" in text
    assert str(user / live.BACKUP_DIR / session.backup) in text
