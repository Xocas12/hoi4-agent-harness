"""paths.py: HOI4_USER_DIR names the user folder outright (the overnight rig's -userdir)."""

from pathlib import Path

from hoi4_harness import paths


def test_hoi4_user_dir_overrides_discovery(tmp_path, monkeypatch):
    rig_user = tmp_path / "rig" / "hoi4user"
    (rig_user / "logs").mkdir(parents=True)
    (rig_user / "logs" / "game.log").write_text("x", encoding="utf-8")
    monkeypatch.setenv("HOI4_USER_DIR", str(rig_user))
    assert paths.find_game_dir() == rig_user
    assert paths.find_in_game_dir("logs", "game.log") == rig_user / "logs" / "game.log"
    assert list(paths.game_dirs()) == [rig_user]


def test_a_named_folder_that_does_not_exist_is_a_miss_not_the_persons_folder(tmp_path, monkeypatch):
    real = tmp_path / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"
    real.mkdir(parents=True)
    monkeypatch.setattr(paths, "documents_roots", lambda: iter([tmp_path / "Documents"]))
    monkeypatch.delenv("HOI4_USER_DIR")                       # every test starts with one (#683)
    assert paths.find_game_dir() == real                      # discovery without the variable
    monkeypatch.setenv("HOI4_USER_DIR", str(tmp_path / "missing"))
    assert paths.find_game_dir() is None                      # never a fall-back to the real one
    assert paths.find_in_game_dir("dlc_load.json") is None


def test_default_game_dirs_ignore_the_override(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "documents_roots", lambda: iter([tmp_path / "Documents"]))
    monkeypatch.setenv("HOI4_USER_DIR", str(tmp_path / "rig"))
    assert list(paths.default_game_dirs()) == [tmp_path / "Documents" / paths.GAME_DIR]


def test_an_explicit_path_still_wins_and_a_blank_variable_is_unset(tmp_path, monkeypatch):
    named = tmp_path / "named"
    named.mkdir()
    monkeypatch.setenv("HOI4_USER_DIR", str(tmp_path / "rig"))
    assert paths.find_game_dir(named) == named
    monkeypatch.setenv("HOI4_USER_DIR", "   ")
    assert paths.user_dir_override() is None
    monkeypatch.delenv("HOI4_USER_DIR")
    assert paths.user_dir_override() is None
    assert isinstance(paths.GAME_DIR, Path)
