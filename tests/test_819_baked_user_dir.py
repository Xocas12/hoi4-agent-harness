"""#819: a responder started by hand without HOI4_USER_DIR installed into the rig's mod folder
while reading the playset from the default user folder (12-27 rig run)."""

import pytest

from hoi4_harness import cli, paths


def _rig(tmp_path):
    mod = tmp_path / "rig" / "user" / "mod" / "llm_bridge"
    mod.mkdir(parents=True)
    return mod


def _no_lookup(*_a, **_k):
    raise AssertionError("a user folder was looked up before the refusal")


def test_819_a_mod_dir_outside_the_user_folder_it_would_read_is_refused_first(tmp_path, monkeypatch, capsys):
    mod = _rig(tmp_path)
    monkeypatch.delenv(paths.USER_DIR_ENV, raising=False)
    monkeypatch.setattr(paths, "game_dirs", lambda: iter([tmp_path / "Documents" / "HOI4"]))
    monkeypatch.setattr(paths, "find_game_dir", _no_lookup)
    code = cli.main(["baked", "--tag", "GER", "--player", "HAI", "--game-dir", str(tmp_path),
                     "--mod-dir", str(mod)])
    assert code == 2
    assert "not in the default user folder" in capsys.readouterr().err


@pytest.mark.parametrize("given", [True, False])
def test_819_play_ais_children_start_as_before(tmp_path, monkeypatch, given):
    # play-ai sets HOI4_USER_DIR for every responder; a default-folder run with no variable whose
    # mod is in that folder starts too
    mod = _rig(tmp_path)
    if given:
        monkeypatch.setenv(paths.USER_DIR_ENV, str(mod.parent.parent))
    else:
        monkeypatch.delenv(paths.USER_DIR_ENV, raising=False)
        monkeypatch.setattr(paths, "game_dirs", lambda: iter([mod.parent.parent]))
    assert cli._mod_dir_outside_user(mod) is None
