"""Where things are, per OS (#468): Steam and its libraries, the game folder and its executable,
the user folder, the launcher's files, the logs.

Nothing here writes. Every function takes the OS name, the home folder and the environment as
arguments (defaults: the running machine's), so a test names a fake home and an OS and no real
folder is read.

What is measured and what is not: the Windows paths are the ones the harness has always used.
The Linux and macOS paths are the ones Steam and the Paradox launcher document; no install on
either was looked at (docs/platforms.md, "Live probes"). Where the game's own files can say it,
they are asked: ``launcher-settings.json`` in the game folder names the executable (``exePath``),
and off Windows that wins over the built-in guesses. It also names the user folder
(``gameDataPath``): that is reported and compared by ``hoi4-harness platform``, not used
(paths.py finds the user folder, as it always has).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path

from . import LINUX, MACOS, WINDOWS, current

GAME_FOLDER = "Hearts of Iron IV"
USER_SUBDIR = Path("Paradox Interactive") / GAME_FOLDER
#: The folder find_install has always tried on Windows, kept first there.
WINDOWS_DEFAULT = Path("C:/Program Files (x86)/Steam/steamapps/common") / GAME_FOLDER
LAUNCHER_SETTINGS = "launcher-settings.json"
PLAYSET_DB = "launcher-v2.sqlite"
#: The executable inside the game folder, most likely first. ``hoi4.exe`` is last everywhere:
#: a Windows build run through Proton has it (found, and reported as unsupported), and so do
#: the fake installs of the tests.
EXECUTABLES = {
    WINDOWS: ("hoi4.exe",),
    LINUX: ("hoi4", "hoi4.exe"),
    MACOS: ("hoi4.app/Contents/MacOS/hoi4", "hoi4", "hoi4.exe"),
}


def _env(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _home(home: Path | None) -> Path:
    return Path.home() if home is None else Path(home)


def xdg_data_home(home: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    value = _env(environ).get("XDG_DATA_HOME", "").strip()
    return Path(value) if value else _home(home) / ".local" / "share"


def steam_roots(osname: str | None = None, home: Path | None = None,
                environ: Mapping[str, str] | None = None) -> list[Path]:
    """The folders a Steam client may be installed in, most usual first; existing or not."""
    osname, home, env = osname or current(), _home(home), _env(environ)
    if osname == WINDOWS:
        roots = [Path("C:/Program Files (x86)/Steam"), Path("C:/Program Files/Steam")]
        for name in ("ProgramFiles(x86)", "ProgramFiles"):
            if env.get(name):
                roots.append(Path(env[name]) / "Steam")
    elif osname == MACOS:
        roots = [home / "Library" / "Application Support" / "Steam"]
    else:
        roots = [home / ".steam" / "steam", home / ".steam" / "root",
                 xdg_data_home(home, env) / "Steam", home / ".local" / "share" / "Steam",
                 # Flatpak and Snap keep a whole home of their own. A game found there runs in
                 # a sandbox the harness cannot read into (docs/platforms.md).
                 home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
                 home / ".var" / "app" / "com.valvesoftware.Steam" / "data" / "Steam",
                 home / "snap" / "steam" / "common" / ".local" / "share" / "Steam"]
    return _unique(roots)


def _unique(paths) -> list[Path]:
    seen: set[str] = set()
    out = []
    for path in paths:
        key = os.path.normcase(str(path))
        if key not in seen:
            seen.add(key)
            out.append(Path(path))
    return out


_VDF_PATH = re.compile(r'^\s*"(?:path|\d+)"\s+"((?:[^"\\]|\\.)*)"\s*$', re.M)


def parse_library_folders(text: str) -> list[Path]:
    """The library folders of a ``libraryfolders.vdf``: the new format's ``"path" "..."`` rows
    and the old format's ``"1" "..."`` rows."""
    found = []
    for raw in _VDF_PATH.findall(text):
        value = raw.replace("\\\\", "\\").replace('\\"', '"')
        if value and (os.sep in value or "/" in value or "\\" in value):
            found.append(Path(value))
    return found


def steam_libraries(root: Path) -> list[Path]:
    """``root`` and every other library its ``libraryfolders.vdf`` names."""
    libraries = [Path(root)]
    for folder in ("steamapps", "config"):
        vdf = Path(root) / folder / "libraryfolders.vdf"
        try:
            libraries += parse_library_folders(vdf.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return _unique(libraries)


def install_candidates(osname: str | None = None, home: Path | None = None,
                       environ: Mapping[str, str] | None = None) -> Iterator[Path]:
    """Every folder the game may be installed in: ``<library>/steamapps/common/Hearts of Iron
    IV`` of every library of every Steam root. On Windows the folder the harness has always
    tried comes first."""
    osname = osname or current()
    seen: set[str] = set()

    def fresh(path: Path) -> bool:
        key = os.path.normcase(str(path))
        if key in seen:
            return False
        seen.add(key)
        return True

    if osname == WINDOWS and fresh(WINDOWS_DEFAULT):
        yield WINDOWS_DEFAULT
    for root in steam_roots(osname, home, environ):
        for library in steam_libraries(root):
            candidate = library / "steamapps" / "common" / GAME_FOLDER
            if fresh(candidate):
                yield candidate


def looks_like_install(path: Path) -> bool:
    """The game folder is the one with ``common/country_tags`` (what find_install checks)."""
    return (Path(path) / "common" / "country_tags").is_dir()


def find_install(osname: str | None = None, home: Path | None = None,
                 environ: Mapping[str, str] | None = None) -> Path | None:
    for candidate in install_candidates(osname, home, environ):
        if looks_like_install(candidate):
            return candidate
    return None


def launcher_settings(game_dir: Path) -> dict:
    """The game folder's ``launcher-settings.json`` (read only), {} when it cannot be read."""
    try:
        data = json.loads((Path(game_dir) / LAUNCHER_SETTINGS).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def game_executable(game_dir: Path, osname: str | None = None) -> Path:
    """The game's executable in ``game_dir``. Windows: ``hoi4.exe``, as always. Elsewhere: what
    ``launcher-settings.json`` names (``exePath``) when that file is there, else the first of
    :data:`EXECUTABLES` that exists; when none does, the OS's usual one (for the message that
    says it is missing)."""
    osname, game_dir = osname or current(), Path(game_dir)
    names = EXECUTABLES[osname]
    if osname == WINDOWS:
        return game_dir / names[0]
    named = launcher_settings(game_dir).get("exePath")
    if isinstance(named, str) and named.strip():
        candidate = game_dir / named.strip().replace("\\", "/")
        if candidate.is_file():
            return candidate
    for name in names:
        if (game_dir / name).is_file():
            return game_dir / name
    return game_dir / names[0]


def native_executable(game_dir: Path, osname: str | None = None) -> Path | None:
    """The native Linux or macOS executable in ``game_dir`` when one is there; None on Windows,
    for the Windows build (Proton), and for a folder with no executable (the tests' fakes). The
    Linux and macOS launch paths are taken only when this names a file."""
    osname = osname or current()
    if osname == WINDOWS:
        return None
    exe = game_executable(game_dir, osname)
    return exe if exe.is_file() and not is_windows_build(exe) else None


def is_windows_build(executable: Path) -> bool:
    """A ``.exe`` off Windows: the Windows build under Proton or Wine, which the Linux and
    macOS code of this package does not serve."""
    return Path(executable).suffix.lower() == ".exe"


def user_dir_from_launcher(game_dir: Path, osname: str | None = None, home: Path | None = None,
                           environ: Mapping[str, str] | None = None) -> Path | None:
    """The user folder ``launcher-settings.json`` names (``gameDataPath``), its launcher tokens
    filled in: ``%USER_DOCUMENTS%`` and ``$LINUX_DATA_HOME``. None when the file has none, or
    names a token this does not know (a guess would point at the wrong folder)."""
    osname, home, env = osname or current(), _home(home), _env(environ)
    raw = launcher_settings(game_dir).get("gameDataPath")
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip().replace("\\", "/")
    tokens = {"%USER_DOCUMENTS%": str(home / "Documents"),
              "$LINUX_DATA_HOME": str(xdg_data_home(home, env))}
    for token, value in tokens.items():
        text = text.replace(token, value)
    if text == "~" or text.startswith("~/"):
        text = str(home) + text[1:]
    text = text.replace("\\", "/")
    if "%" in text or "$" in text or not (text.startswith("/") or re.match(r"^[A-Za-z]:/", text)):
        return None
    return Path(text)


def user_dir_candidates(osname: str | None = None, home: Path | None = None,
                        environ: Mapping[str, str] | None = None) -> list[Path]:
    """Where the game's user folder (saves, mods, logs, dlc_load.json) may be, most usual first.
    paths.py searches the same places on the running machine; this is the list per OS, for the
    ``platform`` report and the tests."""
    osname, home, env = osname or current(), _home(home), _env(environ)
    if osname == LINUX:
        roots = [xdg_data_home(home, env), home / ".local" / "share", *sandbox_data_homes(home)]
    elif osname == MACOS:
        roots = [home / "Documents"]
    else:
        roots = []
        for base in (env.get("OneDrive"), str(home), env.get("USERPROFILE")):
            if base:
                roots += [Path(base) / "Documents", Path(base) / "OneDrive" / "Documents"]
    return _unique(root / USER_SUBDIR for root in roots)


def sandbox_data_homes(home: Path | None = None) -> list[Path]:
    """The data homes of the Flatpak and Snap Steam packages: a game they run keeps its user
    folder there, not in the person's own ``~/.local/share`` (not looked at on a real machine)."""
    home = _home(home)
    return [home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share",
            home / ".var" / "app" / "com.valvesoftware.Steam" / "data",
            home / "snap" / "steam" / "common" / ".local" / "share"]


def launcher_data_dirs(osname: str | None = None, home: Path | None = None,
                       environ: Mapping[str, str] | None = None) -> list[Path]:
    """The Paradox launcher's own folders (not the game's). On Windows its settings
    (``userSettings.json``) are under Roaming and its browser data and logs under Local (looked
    at on one PC); the Linux and macOS folders are the documented ones, not looked at."""
    osname, home, env = osname or current(), _home(home), _env(environ)
    if osname == LINUX:
        return [xdg_data_home(home, env) / "Paradox Interactive" / "launcher-v2"]
    if osname == MACOS:
        return [home / "Library" / "Application Support" / "Paradox Interactive" / "launcher-v2"]
    roaming, local = env.get("APPDATA"), env.get("LOCALAPPDATA")
    bases = [Path(roaming) if roaming else home / "AppData" / "Roaming",
             Path(local) if local else home / "AppData" / "Local"]
    return [base / "Paradox Interactive" / "launcher-v2" for base in bases]


def playset_db(user_dir: Path) -> Path:
    """The launcher's playset database: ``launcher-v2.sqlite`` in the game's user folder."""
    return Path(user_dir) / PLAYSET_DB


def logs_dir(user_dir: Path) -> Path:
    return Path(user_dir) / "logs"


def game_log(user_dir: Path) -> Path:
    return logs_dir(user_dir) / "game.log"


def sandboxed_steam(path: Path) -> str | None:
    """``flatpak`` or ``snap`` when ``path`` is inside that Steam package's home, else None."""
    text = str(path).replace("\\", "/")
    if "/.var/app/com.valvesoftware.Steam/" in text:
        return "flatpak"
    if "/snap/steam/" in text:
        return "snap"
    return None
