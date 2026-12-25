r"""Finding the game's user directory.

Every Paradox title keeps saves, logs and mods under a per-user directory. On
Windows that is *supposed* to be ``Documents\Paradox Interactive\...`` -- but
Documents is very often redirected into OneDrive, and then it is not there at
all. Checked against a real install: the only copy on that machine lives under
``OneDrive\Documents``, and every default path the harness had would have missed
it. Native Linux builds use neither: they keep it under
``$XDG_DATA_HOME`` (``~/.local/share``).

Hence one place that knows where to look, rather than two lists that drift.

``HOI4_USER_DIR`` names the folder outright and switches discovery off: the overnight rig
starts the game with ``-userdir=<rig>/hoi4user`` so the person's own folder is never written,
and every harness process it starts must read that folder, not the real one. Like an
explicit path, a named folder that does not exist is a miss, never a fall-back to the
person's folder.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

GAME_DIR = Path("Paradox Interactive") / "Hearts of Iron IV"
USER_DIR_ENV = "HOI4_USER_DIR"


def user_dir_override() -> Path | None:
    """The folder ``HOI4_USER_DIR`` names, or None when it is unset or blank."""
    value = os.environ.get(USER_DIR_ENV, "").strip()
    return Path(value) if value else None


def documents_roots() -> Iterator[Path]:
    """Every plausible Documents folder, redirected or not.

    Order matters only for speed: the first hit wins, and a machine with both a
    redirected and a local Documents usually has the real install in the
    redirected one.
    """
    seen: set[Path] = set()
    home = Path.home()
    profile = Path(os.environ.get("USERPROFILE", "")) if os.environ.get("USERPROFILE") else None
    onedrive = Path(os.environ["OneDrive"]) if os.environ.get("OneDrive") else None

    for base in (onedrive, home, profile):
        if base is None:
            continue
        for candidate in (base / "Documents", base / "OneDrive" / "Documents", base):
            if candidate not in seen:
                seen.add(candidate)
                yield candidate
    # The native Linux build: ~/.local/share/Paradox Interactive/..., not Documents.
    xdg = Path(os.environ["XDG_DATA_HOME"]) if os.environ.get("XDG_DATA_HOME") else home / ".local" / "share"
    if xdg not in seen:
        seen.add(xdg)
        yield xdg
    # A Flatpak or Snap Steam keeps the game's data in a home of its own (plat.gamepaths, #468).
    # Last, and only folders that exist: a machine without such a package gets what it always got.
    from .plat import gamepaths

    for box in gamepaths.sandbox_data_homes(home):
        if box not in seen and box.is_dir():
            seen.add(box)
            yield box


def default_game_dirs() -> Iterator[Path]:
    """The person's own candidate folders, whatever ``HOI4_USER_DIR`` says. The rig uses this
    to refuse an isolated folder that is really one of them."""
    for root in documents_roots():
        yield root / GAME_DIR


def game_dirs() -> Iterator[Path]:
    """Candidate ``Hearts of Iron IV`` user directories, existing or not. With
    ``HOI4_USER_DIR`` set, only that one."""
    override = user_dir_override()
    if override is not None:
        yield override
        return
    yield from default_game_dirs()


def find_game_dir(explicit: Path | None = None) -> Path | None:
    """An explicit path is used or it fails; it never falls back to discovery.

    Silently searching elsewhere after the operator named a directory would mean
    reading a different campaign than the one they pointed at.
    """
    if explicit is not None:
        return explicit if explicit.is_dir() else None
    override = user_dir_override()
    if override is not None:
        return override if override.is_dir() else None
    for candidate in game_dirs():
        if candidate.is_dir():
            return candidate
    return None


def find_in_game_dir(*parts: str, explicit: Path | None = None) -> Path | None:
    """First existing ``<game dir>/<parts...>``, or None.

    ``explicit`` is taken as the final path itself, not as a game directory, so
    HOI4_LOG_PATH and HOI4_SAVE_DIR keep pointing straight at a file or folder.
    """
    if explicit is not None:
        # Same rule as find_game_dir: what was named, or nothing.
        return explicit if explicit.exists() else None
    for game_dir in game_dirs():
        candidate = game_dir.joinpath(*parts)
        if candidate.exists():
            return candidate
    return None
