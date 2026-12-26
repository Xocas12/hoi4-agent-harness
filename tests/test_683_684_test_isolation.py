"""#683, #684: tests never read the person's real HOI4 user folder or fill the real map cache.

On a PC with the game, 32 tests in 11 files read the real Documents/Paradox folder (game.log,
dlc_load.json, system.log, the playset), and every map-building test wrote into
%LOCALAPPDATA%/hoi4-harness/map (11,500 files, 51 MB).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hoi4_harness import mapdata, paths


def test_683_the_user_folder_lookup_finds_nothing_of_this_machine(isolation):
    named = Path(os.environ["HOI4_USER_DIR"])
    assert named == Path(isolation.NO_USER_FOLDER) and not named.exists()
    assert not isolation.under_real_user_folder(named)
    assert list(paths.game_dirs()) == [named]
    assert paths.find_game_dir() is None


def test_683_opening_or_listing_the_real_user_folder_fails_the_test(isolation):
    real = Path(isolation.REAL_USER_FOLDERS[0])
    assert real == Path(os.path.normcase(os.path.abspath(str(next(iter(paths.default_game_dirs()))))))
    with pytest.raises(isolation.RealUserFolderInTest, match="real HOI4 user folder"):
        open(real / "logs" / "game.log", encoding="utf-8")
    with pytest.raises(isolation.RealUserFolderInTest):
        (real / "dlc_load.json").read_text(encoding="utf-8")
    with pytest.raises(isolation.RealUserFolderInTest):
        os.listdir(real)
    with pytest.raises(isolation.RealUserFolderInTest):
        list(os.scandir(real))
    if os.path.normcase("A") == "a":                   # whatever the case, where the OS folds it
        with pytest.raises(isolation.RealUserFolderInTest):
            list(os.scandir(str(real).upper()))


def test_683_other_folders_are_not_refused(tmp_path, isolation):
    (tmp_path / "game.log").write_text("x", encoding="utf-8")
    assert (tmp_path / "game.log").read_text(encoding="utf-8") == "x"
    assert os.listdir(tmp_path) == ["game.log"]
    sibling = Path(isolation.REAL_USER_FOLDERS[0] + " (copy)") / "game.log"
    with pytest.raises(FileNotFoundError):             # not ours to refuse: only its name starts alike
        sibling.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def _seen_by_a_module_fixture():
    return os.environ.get("HOI4_USER_DIR"), os.environ.get("HOI4_MAP_CACHE")


def test_683_module_scoped_fixtures_see_the_same_folders(_seen_by_a_module_fixture, isolation):
    # they run before any function-scoped fixture: the folders are in the environment from import
    assert _seen_by_a_module_fixture == (isolation.NO_USER_FOLDER, isolation.MAP_CACHE)


def test_684_the_map_cache_is_the_test_runs_own(isolation):
    cache = mapdata.default_cache_dir()
    assert cache == Path(isolation.MAP_CACHE)
    assert cache.parts[-2:] != ("hoi4-harness", "map")          # not the cache live play uses


def test_683_the_opt_in_live_tests_are_left_to_read_a_real_game(isolation):
    here = Path(__file__).resolve().parent
    assert isolation.is_live_test(here / "live" / "test_front_real.py")
    assert not isolation.is_live_test(here / "test_paths.py")
    assert isolation.live_test == {"on": False}                      # and this one is not one of them


def test_683_the_switch_for_live_tests_can_be_flipped_and_comes_back(isolation, monkeypatch):
    # what the autouse fixture does for a test under tests/live: the guard then lets the read by
    # (the hook is called here, not the file system: this test does not touch the real folder)
    real = str(Path(isolation.REAL_USER_FOLDERS[0]) / "logs" / "game.log")
    with monkeypatch.context() as patch:
        patch.setitem(isolation.live_test, "on", True)
        assert isolation.refuse("open", (real, "r", 0)) is None
    with pytest.raises(isolation.RealUserFolderInTest):
        isolation.refuse("open", (real, "r", 0))


def test_684_the_map_cache_keeps_the_newest_layers_and_drops_old_ones(tmp_path):
    import os

    from hoi4_harness import mapdata

    now = 1_000_000_000.0
    for n in range(30):
        path = tmp_path / f"map-{n:04d}.json"
        path.write_text("{}", encoding="utf-8")
        os.utime(path, (now - n * 60, now - n * 60))            # map-0000 is the newest
    old = tmp_path / "map-old.json"
    old.write_text("{}", encoding="utf-8")
    os.utime(old, (now - 400 * 86400, now - 400 * 86400))
    other = tmp_path / "notes.txt"
    other.write_text("x", encoding="utf-8")
    keep = tmp_path / "map-0029.json"                            # the one just written stays
    gone = mapdata.prune_cache(tmp_path, keep=keep, keep_n=5, now=now)
    left = sorted(p.name for p in tmp_path.glob("map-*.json"))
    assert left == ["map-0000.json", "map-0001.json", "map-0002.json", "map-0003.json",
                    "map-0004.json", "map-0029.json"]
    assert gone == 25 and other.exists()
