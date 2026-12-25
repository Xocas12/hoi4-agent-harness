"""``hoi4-harness platform``: what the platform layer finds on this machine (#468).

The first live probe of docs/platforms.md: on a machine with the game, every path it prints
must exist, and ``missing`` must be empty. It reads folders and two small JSON files; it starts
nothing and writes nothing. Later parts of the port add their own sections through
:data:`SECTIONS` (processes, memory access, the window system).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from pathlib import Path

from . import current, experimental, gamepaths

#: ``name -> fn(found) -> dict``: further sections of the report, added by the other modules of
#: the layer. Each gets the report so far and returns its own rows (``{"lines": [...],
#: "missing": [...]}`` plus whatever it wants in the JSON).
SECTIONS: dict[str, Callable[[dict], dict]] = {}


def _memory_section(found: dict) -> dict:
    from . import memory

    exe = (found.get("executable") or {}).get("path")
    layout = memory.default_layout(found["os"], Path(exe) if exe else None).name
    return {"lines": [*memory.access_report(found["os"]),
                      f"node layout      {layout}"
                      + ("" if found["os"] == "windows" else "  (assumed from the platform's C++ "
                         "library; hoi4-harness mem-probe checks it on a running game)")]}


SECTIONS["memory"] = _memory_section


def _chat_section(found: dict) -> dict:
    from . import windowing

    mode, why = windowing.overlay_plan(osname=found["os"])
    kind = windowing.session_kind(osname=found["os"])
    words = ("a panel on the game window" if mode == windowing.OVERLAY
             else "a separate chat window")
    return {"lines": [f"chat             {words} ({why}; session: {kind})"]}


SECTIONS["chat"] = _chat_section


def describe(game_dir: Path | None = None, user_dir: Path | None = None, osname: str | None = None,
             home: Path | None = None, environ: Mapping[str, str] | None = None) -> dict:
    osname = osname or current()
    roots = gamepaths.steam_roots(osname, home, environ)
    libraries, real = [], set()
    for root in roots:                       # ~/.steam/steam and ~/.steam/root are links to one folder
        for lib in gamepaths.steam_libraries(root) if root.is_dir() else []:
            if os.path.realpath(lib) not in real:
                real.add(os.path.realpath(lib))
                libraries.append(lib)
    candidates = list(gamepaths.install_candidates(osname, home, environ))
    if game_dir is None:
        game_dir = next((c for c in candidates if gamepaths.looks_like_install(c)), None)
    missing: list[str] = []
    notes: list[str] = []
    out: dict = {
        "os": osname, "experimental": experimental(osname),
        "steam_roots": [{"path": str(r), "exists": r.is_dir()} for r in roots],
        "steam_libraries": [str(lib) for lib in libraries],
        "game_dir": str(game_dir) if game_dir else None, "missing": missing, "notes": notes,
    }
    if game_dir is None or not gamepaths.looks_like_install(game_dir):
        missing.append("the game folder (the one with common/country_tags): pass --game-dir, or set "
                       "HOI4_GAME_DIR")
        out["executable"] = None
    else:
        exe = gamepaths.game_executable(game_dir, osname)
        out["executable"] = {"path": str(exe), "exists": exe.is_file()}
        if not exe.is_file():
            missing.append(f"the game's executable ({exe})")
        elif osname != "windows" and gamepaths.is_windows_build(exe):
            notes.append(f"{exe.name} is the Windows build (Proton or Wine): play-ai's {osname} code "
                         "serves the native build only. In Steam: Properties > Compatibility, "
                         "untick 'Force the use of a specific Steam Play compatibility tool'.")
        box = gamepaths.sandboxed_steam(game_dir)
        if box:
            notes.append(f"this Steam is the {box} package: the game runs in a sandbox. Whether the "
                         "live channel can read it and the overlay see its window is untested; "
                         "the plan path (--no-live-channel) and the chat window need only files.")
        settings = gamepaths.launcher_settings(game_dir)
        out["launcher_settings"] = {
            "path": str(Path(game_dir) / gamepaths.LAUNCHER_SETTINGS), "exists": bool(settings),
            "exePath": settings.get("exePath"), "gameDataPath": settings.get("gameDataPath"),
            "version": settings.get("rawVersion") or settings.get("version")}
        named = gamepaths.user_dir_from_launcher(game_dir, osname, home, environ)
        out["user_dir_named_by_launcher"] = str(named) if named else None
    if user_dir is None:
        from .. import paths

        if home is None and environ is None and osname == current():
            user_dir = paths.find_game_dir()
        else:
            user_dir = next((c for c in gamepaths.user_dir_candidates(osname, home, environ)
                             if c.is_dir()), None)
    out["user_dir_candidates"] = [str(c) for c in gamepaths.user_dir_candidates(osname, home, environ)]
    out["user_dir"] = str(user_dir) if user_dir else None
    if user_dir is None or not Path(user_dir).is_dir():
        missing.append("the game's user folder (saves, mods, logs): start the game once so it makes "
                       "it, or pass --user-dir")
    else:
        named = out.get("user_dir_named_by_launcher")
        # Windows: %USER_DOCUMENTS% is the shell's Documents folder, which OneDrive may have
        # moved; only the other platforms' tokens are plain paths worth comparing.
        if named and osname != "windows" and Path(named).resolve() != Path(user_dir).resolve():
            notes.append(f"launcher-settings.json names {named} as the user folder, not {user_dir}")
        files = {"dlc_load.json": Path(user_dir) / "dlc_load.json",
                 "settings.txt": Path(user_dir) / "settings.txt",
                 "playset database": gamepaths.playset_db(user_dir),
                 "game.log": gamepaths.game_log(user_dir),
                 "mod folder": Path(user_dir) / "mod"}
        out["user_files"] = {name: {"path": str(path), "exists": path.exists()}
                             for name, path in files.items()}
    out["launcher_data"] = [{"path": str(p), "exists": p.is_dir()}
                            for p in gamepaths.launcher_data_dirs(osname, home, environ)]
    out["sections"] = {}
    for name, section in SECTIONS.items():
        try:
            got = section(out)
        except Exception as exc:  # noqa: BLE001 - one probe that fails must not hide the others
            got = {"lines": [f"{name}: could not be checked ({type(exc).__name__}: {exc})"]}
        out["sections"][name] = got
        missing.extend(got.get("missing") or [])
    return out


def _mark(exists: bool) -> str:
    return "found  " if exists else "MISSING"


def render(found: dict) -> list[str]:
    """The report as lines for a person."""
    osname = found["os"]
    lines = [f"platform         {osname}" + ("  (EXPERIMENTAL: no running game has verified this "
                                             "OS; see docs/platforms.md)" if found["experimental"]
                                             else "")]
    for root in found["steam_roots"]:
        lines.append(f"steam root       {_mark(root['exists'])} {root['path']}")
    for library in found["steam_libraries"]:
        lines.append(f"steam library            {library}")
    lines.append(f"game folder      {_mark(bool(found['game_dir']))} {found['game_dir'] or ''}")
    exe = found.get("executable")
    if exe:
        lines.append(f"executable       {_mark(exe['exists'])} {exe['path']}")
    settings = found.get("launcher_settings")
    if settings:
        lines.append(f"launcher file    {_mark(settings['exists'])} {settings['path']}"
                     + (f"  (version {settings['version']}, exePath {settings['exePath']}, "
                        f"gameDataPath {settings['gameDataPath']})" if settings["exists"] else ""))
    lines.append(f"user folder      {_mark(bool(found['user_dir']))} {found['user_dir'] or ''}")
    if not found["user_dir"]:
        for candidate in found["user_dir_candidates"]:
            lines.append(f"  looked at              {candidate}")
    for name, row in (found.get("user_files") or {}).items():
        lines.append(f"  {name:<16} {'found  ' if row['exists'] else 'not yet'} {row['path']}")
    for row in found["launcher_data"]:
        lines.append(f"launcher data    {'found  ' if row['exists'] else 'not yet'} {row['path']}")
    for got in found["sections"].values():
        lines.extend(got.get("lines") or [])
    for note in found["notes"]:
        lines.append(f"note: {note}")
    lines.append("")
    if found["missing"]:
        lines.extend(f"missing: {item}" for item in found["missing"])
    else:
        lines.append("everything play-ai looks for on this OS was found.")
    return lines
