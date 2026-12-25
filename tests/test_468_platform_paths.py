"""#468: the platform layer's paths, with the OS and the home folder faked.

Every test builds a fake home under tmp_path and names the OS, either through the functions'
arguments or by monkeypatching ``sys.platform`` (what ``plat.current`` reads). The Linux and
macOS cases read nothing outside it; the Windows cases also look at the fixed Program Files
folders, and assert nothing about what is in them. The wiring tests go through the entry points
play-ai uses (setup_model.find_install, playset_files, play_session.Session.check), so they fail
on a tree without the change.
"""

import json
import sys
from pathlib import Path

import pytest

from hoi4_harness import plat, playset_files, setup_model
from hoi4_harness.plat import gamepaths, report

GAME = Path("steamapps") / "common" / "Hearts of Iron IV"


def make_install(folder: Path, exe: str, settings: dict | None = None) -> Path:
    (folder / "common" / "country_tags").mkdir(parents=True)
    target = folder / exe
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"x" * 11)
    if settings is not None:
        (folder / "launcher-settings.json").write_text(json.dumps(settings), encoding="utf-8")
    return folder


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    for name in ("XDG_DATA_HOME", "HOI4_GAME_DIR", "HOI4_USER_DIR", "OneDrive", "USERPROFILE",
                 "ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.mark.parametrize("platform, expected", [("win32", "windows"), ("cygwin", "windows"),
                                                ("darwin", "macos"), ("linux", "linux"),
                                                ("freebsd14", "linux")])
def test_468_current_names_the_os_from_sys_platform(monkeypatch, platform, expected):
    monkeypatch.setattr(sys, "platform", platform)
    assert plat.current() == expected
    assert plat.experimental() is (expected != "windows")
    assert plat.game_image() == ("hoi4.exe" if expected == "windows" else "hoi4")


def test_468_linux_install_in_the_default_steam_root(fake_home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    game = make_install(fake_home / ".local" / "share" / "Steam" / GAME, "hoi4")
    assert setup_model.find_install(environ={}) == game
    assert gamepaths.game_executable(game) == game / "hoi4"


def test_468_linux_install_in_a_second_library_named_by_libraryfolders(fake_home, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    root = fake_home / ".steam" / "steam"
    (root / "steamapps").mkdir(parents=True)
    second = tmp_path / "mnt" / "games" / "SteamLibrary"
    vdf = ('"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"ROOT"\n\t\t"apps"\n\t\t{\n'
           '\t\t\t"394360"\t\t"123"\n\t\t}\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"SECOND"\n\t}\n}\n')
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        vdf.replace("ROOT", root.as_posix()).replace("SECOND", second.as_posix()), encoding="utf-8")
    game = make_install(second / GAME, "hoi4")
    assert setup_model.find_install(environ={}) == game


def test_468_macos_install_and_the_executable_inside_the_app_bundle(fake_home, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    game = make_install(fake_home / "Library" / "Application Support" / "Steam" / GAME,
                        "hoi4.app/Contents/MacOS/hoi4")
    assert setup_model.find_install(environ={}) == game
    assert gamepaths.game_executable(game) == game / "hoi4.app" / "Contents" / "MacOS" / "hoi4"


def test_468_the_launcher_file_names_the_executable_off_windows(tmp_path):
    game = make_install(tmp_path / "g", "bin/hoi4_real", {"exePath": "./bin/hoi4_real"})
    (game / "hoi4").write_bytes(b"old")
    assert gamepaths.game_executable(game, "linux") == game / "bin" / "hoi4_real"
    # Windows keeps hoi4.exe whatever the file says: its behaviour does not change.
    assert gamepaths.game_executable(game, "windows") == game / "hoi4.exe"
    # A named file that is not there falls back to what exists.
    (game / "launcher-settings.json").write_text(json.dumps({"exePath": "gone"}), encoding="utf-8")
    assert gamepaths.game_executable(game, "linux") == game / "hoi4"


def test_468_old_format_library_file_and_escaped_windows_paths():
    text = '"LibraryFolders"\n{\n\t"TimeNextStatsReport"\t"1"\n\t"1"\t\t"D:\\\\SteamLibrary"\n}\n'
    assert gamepaths.parse_library_folders(text) == [Path("D:\\SteamLibrary")]


def test_468_user_folder_per_platform(fake_home, monkeypatch):
    linux = gamepaths.user_dir_candidates("linux", fake_home, {})
    assert linux[0] == fake_home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV"
    flatpak = fake_home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share"
    assert flatpak / "Paradox Interactive" / "Hearts of Iron IV" in linux
    moved = gamepaths.user_dir_candidates("linux", fake_home, {"XDG_DATA_HOME": str(fake_home / "xdg")})
    assert moved[0] == fake_home / "xdg" / "Paradox Interactive" / "Hearts of Iron IV"
    mac = gamepaths.user_dir_candidates("macos", fake_home, {})
    assert mac == [fake_home / "Documents" / "Paradox Interactive" / "Hearts of Iron IV"]
    # paths.py, which play-ai asks, finds the same folders (it never asked which OS it is on),
    # and a Flatpak Steam's folder when that is the only one.
    from hoi4_harness import paths

    for folder in (linux[0], mac[0], flatpak / "Paradox Interactive" / "Hearts of Iron IV"):
        folder.mkdir(parents=True)
        assert paths.find_game_dir() == folder
        folder.rmdir()


def test_468_user_folder_named_by_the_launcher_file(fake_home, tmp_path):
    game = make_install(tmp_path / "g", "hoi4",
                        {"gameDataPath": "$LINUX_DATA_HOME/Paradox Interactive/Hearts of Iron IV"})
    assert gamepaths.user_dir_from_launcher(game, "linux", fake_home, {}) == (
        fake_home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV")
    (game / "launcher-settings.json").write_text(
        json.dumps({"gameDataPath": "%USER_DOCUMENTS%/Paradox Interactive/Hearts of Iron IV"}),
        encoding="utf-8")
    assert gamepaths.user_dir_from_launcher(game, "macos", fake_home, {}) == (
        fake_home / "Documents" / "Paradox Interactive" / "Hearts of Iron IV")
    (game / "launcher-settings.json").write_text(json.dumps({"gameDataPath": "~/Documents/P"}),
                                                 encoding="utf-8")
    assert gamepaths.user_dir_from_launcher(game, "macos", fake_home, {}) == fake_home / "Documents" / "P"
    (game / "launcher-settings.json").write_text(json.dumps({"gameDataPath": "relative/x"}),
                                                 encoding="utf-8")
    assert gamepaths.user_dir_from_launcher(game, "macos", fake_home, {}) is None
    # A token this does not know is not guessed at.
    (game / "launcher-settings.json").write_text(json.dumps({"gameDataPath": "%NEW_TOKEN%/x"}),
                                                 encoding="utf-8")
    assert gamepaths.user_dir_from_launcher(game, "linux", fake_home, {}) is None


def test_468_launcher_database_and_logs(fake_home):
    user = fake_home / "user"
    assert gamepaths.playset_db(user) == user / "launcher-v2.sqlite"
    assert gamepaths.game_log(user) == user / "logs" / "game.log"
    assert gamepaths.launcher_data_dirs("linux", fake_home, {}) == [
        fake_home / ".local" / "share" / "Paradox Interactive" / "launcher-v2"]
    assert gamepaths.launcher_data_dirs("macos", fake_home, {}) == [
        fake_home / "Library" / "Application Support" / "Paradox Interactive" / "launcher-v2"]
    assert gamepaths.launcher_data_dirs("windows", fake_home, {"LOCALAPPDATA": str(fake_home / "L")}) == [
        fake_home / "AppData" / "Roaming" / "Paradox Interactive" / "launcher-v2",
        fake_home / "L" / "Paradox Interactive" / "launcher-v2"]


def test_468_windows_candidates_start_with_the_folder_always_tried(fake_home):
    candidates = list(gamepaths.install_candidates("windows", fake_home, {}))
    assert candidates[0] == gamepaths.WINDOWS_DEFAULT == setup_model.DEFAULT_STEAM_DIR
    assert len(candidates) == len(set(candidates))
    assert gamepaths.game_executable(Path("X:/game"), "windows") == Path("X:/game/hoi4.exe")


def test_468_explicit_and_env_folders_still_win(fake_home, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    make_install(fake_home / ".local" / "share" / "Steam" / GAME, "hoi4")
    named = make_install(tmp_path / "named", "hoi4")
    env = make_install(tmp_path / "env", "hoi4")
    assert setup_model.find_install(named, environ={"HOI4_GAME_DIR": str(env)}) == named
    assert setup_model.find_install(environ={"HOI4_GAME_DIR": str(env)}) == env


def test_468_playset_hash_reads_the_platform_executable(fake_home, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    game = make_install(tmp_path / "g", "hoi4")
    before = playset_files._playset_hash(game, [])
    (game / "hoi4").write_bytes(b"x" * 99)                # a patch changes the executable
    assert playset_files._playset_hash(game, []) != before


def test_468_windows_playset_hash_is_the_one_it_always_was(fake_home, monkeypatch, tmp_path):
    """The hash is stamped into the installed tables: a changed value on Windows would refuse
    every start. Windows reads hoi4.exe whatever launcher-settings.json names."""
    import hashlib

    monkeypatch.setattr(sys, "platform", "win32")
    game = make_install(tmp_path / "g", "hoi4.exe", {"exePath": "other", "rawVersion": "1.20.2.1"})
    (game / "other").write_bytes(b"y" * 500)
    legacy = hashlib.sha1(b"playset v1")
    legacy.update(b"1.20.2.1")
    legacy.update(b"exe:11")
    assert playset_files._playset_hash(game, []) == legacy.hexdigest()[:16]


def test_468_windows_second_library(fake_home, monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    root = tmp_path / "pf" / "Steam"
    (root / "steamapps").mkdir(parents=True)
    second = tmp_path / "lib2"
    escaped = str(second).replace("\\", "\\\\")
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"1"\n\t{\n\t\t"path"\t\t"' + escaped + '"\n\t}\n}\n', encoding="utf-8")
    game = make_install(second / GAME, "hoi4.exe")
    env = {"ProgramFiles(x86)": str(root.parent)}
    found = [c for c in gamepaths.install_candidates("windows", fake_home, env)
             if gamepaths.looks_like_install(c) and c != gamepaths.WINDOWS_DEFAULT
             and "Program Files" not in str(c)]
    assert found == [game]


def test_468_session_check_finds_the_platform_executable(fake_home, monkeypatch, tmp_path):
    from hoi4_harness import play_session

    monkeypatch.setattr("hoi4_harness.agent.llm.claude_cli.find_cli", lambda _path: "claude")
    user = tmp_path / "user"
    user.mkdir()

    def problems(game: Path) -> list[str]:
        session = play_session.Session("GER", ["SOV"], game_dir=game, user_dir=user,
                                       run_root=tmp_path / "runs", running=lambda: False,
                                       free_bytes=lambda path: 100 << 30, out=lambda line: None)
        return session.check()

    monkeypatch.setattr(sys, "platform", "darwin")
    mac = make_install(tmp_path / "mac", "hoi4.app/Contents/MacOS/hoi4")
    assert problems(mac) == []
    monkeypatch.setattr(sys, "platform", "linux")
    linux = make_install(tmp_path / "linux", "hoi4")
    assert problems(linux) == []
    empty = tmp_path / "empty"
    (empty / "common" / "country_tags").mkdir(parents=True)
    assert any("was not found" in p for p in problems(empty))


def test_468_report_lists_what_was_found_and_what_is_missing(fake_home):
    found = report.describe(osname="linux", home=fake_home, environ={})
    assert found["experimental"] and found["game_dir"] is None and found["user_dir"] is None
    assert len(found["missing"]) == 2
    assert any(line.startswith("missing:") for line in report.render(found))

    game = make_install(fake_home / ".steam" / "steam" / GAME, "hoi4",
                        {"exePath": "hoi4", "rawVersion": "1.20.2.1",
                         "gameDataPath": "$LINUX_DATA_HOME/Paradox Interactive/Hearts of Iron IV"})
    user = fake_home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV"
    user.mkdir(parents=True)
    found = report.describe(osname="linux", home=fake_home, environ={})
    assert found["missing"] == [] and found["game_dir"] == str(game)
    assert found["executable"] == {"path": str(game / "hoi4"), "exists": True}
    assert found["user_dir"] == str(user) == found["user_dir_named_by_launcher"]
    text = "\n".join(report.render(found))
    assert "EXPERIMENTAL" in text and "everything play-ai looks for" in text


def test_468_report_names_proton_and_sandboxed_steam(fake_home):
    flat = fake_home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam"
    make_install(flat / GAME, "hoi4.exe")
    (fake_home / ".local" / "share" / "Paradox Interactive" / "Hearts of Iron IV").mkdir(parents=True)
    notes = " ".join(report.describe(osname="linux", home=fake_home, environ={})["notes"])
    assert "Windows build" in notes and "flatpak" in notes


def test_468_platform_command_exit_code(fake_home, monkeypatch, capsys):
    from hoi4_harness import cli

    monkeypatch.setattr(sys, "platform", "linux")
    assert cli.main(["platform"]) == 1
    assert "missing:" in capsys.readouterr().out
    assert cli.main(["platform", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["os"] == "linux"


def test_468_docs_mark_both_platforms_experimental():
    text = (Path(__file__).resolve().parents[1] / "docs" / "platforms.md").read_text(encoding="utf-8")
    assert "**Both are experimental.**" in text
    assert "| measured | written, unverified | written, unverified | #468 |" in text
    assert "hoi4-harness platform" in text
