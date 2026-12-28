"""The mod's playset-specific files, generated for the playset the launcher actually runs.

Three generated files depend on the playset, not on the harness: the focus/research/balance-of-power
probe (focus and tech ids), the reserve blocks (state ids) and the region blocks (strategic regions,
which sea regions exist). The repo ships them for vanilla. A mod that adds focuses, moves states or
redraws the sea regions needs them regenerated from its own files, or the orders point at the
wrong ids. ``live_setup prepare`` calls :func:`regenerate` for the mods ``dlc_load.json`` enables,
and leaves a stamp (``playset.json``) naming them, so ``native`` can tell when the launcher's mods
changed since.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

STAMP = "playset.json"
OWN = "llm_bridge"
#: The key every generated table carries: the playset hash it was built from (wave 3d, X4).
STAMP_KEY = "playset_stamp"
#: Files whose stamp the start check reads (``{tag}`` filled in): the live op tables and the
#: press rows; and steer_patch's row table (shared by every country, 2b). The probe layout carries
#: it too, but a plan install rewrites it per plan.
STAMPED = ("llmb_mb_tables_{tag}.json", "llmb_surface_{tag}.json", "llmb_steer_rows.json")


def playset_hash(game_dir: Path, mod_folders) -> str:
    """A short hash of the playset the game runs: the game's version and, for every mod in load
    order, each file's path inside the mod, size and modification time. Two installs of the same
    mods hash alike; a mod updated, added, removed or reordered changes it. The harness's own
    mod is never part of it (it is what the tables are written into). Read only. Remembered per
    process for the same folders (one session hashes the same playset several times; a big
    Workshop mod is tens of thousands of files)."""
    key = (str(Path(game_dir)), tuple(str(Path(f)) for f in mod_folders))
    with _HASH_LOCK:
        if key not in _HASHES:
            _HASHES[key] = _playset_hash(Path(game_dir), [Path(f) for f in mod_folders])
        return _HASHES[key]


_HASHES: dict[tuple, str] = {}
_HASH_LOCK = threading.Lock()


def remember_hash(game_dir: Path, mod_folders, value: str) -> None:
    """Keep ``value``, which the caller has just got from :func:`_playset_hash` for these
    folders, as their hash for the process, unless one is remembered already (#1093: the cache's
    own stamp walks a playset afresh for every index, and :func:`playset_hash` then walked the
    same tens of thousands of files once more). A remembered hash is never replaced."""
    key = (str(Path(game_dir)), tuple(str(Path(f)) for f in mod_folders))
    with _HASH_LOCK:
        _HASHES.setdefault(key, value)


def forget_hashes() -> None:
    """Drop the remembered hashes (a test that changes a mod's files in place)."""
    with _HASH_LOCK:
        _HASHES.clear()


def _files(folder: Path):
    """``(path inside folder, size, mtime_ns)`` of every file, by ``os.scandir`` (on Windows its
    entries carry size and time from the directory listing: no file is opened)."""
    stack = [(folder, "")]
    while stack:
        here, prefix = stack.pop()
        try:
            entries = list(os.scandir(here))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if not entry.name.startswith("."):
                        stack.append((Path(entry.path), f"{prefix}{entry.name}/"))
                elif entry.is_file():
                    st = entry.stat()
                    yield f"{prefix}{entry.name}", st.st_size, st.st_mtime_ns
            except OSError:
                continue


def _playset_hash(game: Path, mod_folders: list[Path]) -> str:
    digest = hashlib.sha1(b"playset v1")
    try:
        data = json.loads((game / "launcher-settings.json").read_text(encoding="utf-8-sig"))
        digest.update(str(data.get("rawVersion") or data.get("version") or "").encode())
    except (OSError, ValueError, AttributeError):
        pass
    try:
        from .plat import gamepaths

        exe = gamepaths.game_executable(game).stat()
        digest.update(f"exe:{exe.st_size}".encode())
    except OSError:
        pass
    i = 0
    for folder in mod_folders:
        if folder.name == OWN or not folder.is_dir():
            continue                    # the harness's own mod; a mod not on disk does not load
        i += 1
        digest.update(f"\x00mod{i}\x00".encode())
        for rel, size, mtime in sorted(_files(folder)):
            digest.update(f"{rel}|{size}|{mtime}\n".encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


def playset_stamp(playset) -> str:
    """:func:`playset_hash` of an ``identifiers.Playset`` (an index's ``.playset``)."""
    return playset_hash(playset.game_dir, [m.path for m in getattr(playset, "mods", ()) or ()])


def running_hash(user_dir: Path, game_dir: Path) -> str:
    """The hash of what the game will load: the install plus the mods ``dlc_load.json`` enables."""
    return playset_hash(game_dir, enabled_mod_dirs(user_dir)[1])


def stamp_json(path: Path, stamp: str) -> bool:
    """Write ``stamp`` into the JSON file at ``path`` (False when it is not there or not JSON)."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(raw, dict):
        return False
    raw[STAMP_KEY] = stamp
    Path(path).write_text(json.dumps(raw, indent=1, sort_keys=True), encoding="utf-8")
    return True


def check_installed(installed_mod: Path, tags, expected: str, *, live: bool = True) -> str | None:
    """Why the installed tables do not match the running playset (``expected``,
    :func:`running_hash`), or None when they do. ``playset.json`` always (when present); the live
    tables of ``tags`` when ``live``: a missing table is not checked (its install says so), a
    table without a stamp or with another one is a mismatch."""
    installed_mod = Path(installed_mod)
    bad = []
    stamp = installed_mod / STAMP
    if stamp.is_file():
        try:
            got = json.loads(stamp.read_text(encoding="utf-8")).get(STAMP_KEY)
        except (OSError, ValueError, AttributeError):
            got = None
        if got is not None and got != expected:     # no stamp: built before 3d, stale() judges it
            bad.append(f"{STAMP} ({got})")
    for tag in (tags if live else ()):
        for pattern in STAMPED:
            path = installed_mod / pattern.format(tag=str(tag).upper())
            if not path.is_file():
                continue
            try:
                got = json.loads(path.read_text(encoding="utf-8")).get(STAMP_KEY)
            except (OSError, ValueError, AttributeError):
                got = None
            if got != expected:
                bad.append(f"{path.name} ({got or 'no stamp'})")
    if not bad:
        return None
    return (f"the AI mod's tables were built for another playset than the one the game will load "
            f"(playset {expected}; {', '.join(bad)}): the mods in dlc_load.json changed or were "
            "updated since they were built. Close the game and start play-ai again, which rebuilds "
            "them; orders would otherwise name the wrong decisions, states and buttons")


def enabled_mod_dirs(user_dir: Path) -> tuple[list[str], list[Path]]:
    """The enabled mods' entries (without the harness's own) and the folders they load from."""
    from .baseai import enabled_mods

    entries = [e for e in (enabled_mods(user_dir) or []) if OWN not in e]
    return entries, mod_folders_of(user_dir, entries)


def mod_folders_of(user_dir: Path, entries) -> list[Path]:
    """The folders the ``.mod`` files ``entries`` (``mod/x.mod``, relative to ``user_dir``) load
    from, in order; an entry that cannot be read or names no path is skipped."""
    folders = []
    for entry in entries:
        try:
            text = (Path(user_dir) / entry).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found = re.search(r'^\s*path\s*=\s*"([^"]+)"', text, re.M)
        if not found:
            continue
        folder = Path(found.group(1))
        if not folder.is_absolute():
            folder = Path(user_dir) / folder
        folders.append(folder)
    return folders


def regenerate(installed_mod: Path, user_dir: Path, game_dir: Path) -> str:
    """Write the playset files into the installed mod for the launcher's playset; one line back."""
    from . import modgen
    from .identifiers import IdentifierIndex, Mod, Playset

    entries, folders = enabled_mod_dirs(user_dir)
    mods = [Mod.load(f) for f in folders if (f / "descriptor.mod").exists() or f.is_dir()]
    index = IdentifierIndex.build(Playset(Path(game_dir), mods))
    modgen.write_probe(Path(installed_mod), index)
    (Path(installed_mod) / STAMP).write_text(json.dumps(
        {"mods": entries, STAMP_KEY: playset_hash(game_dir, [m.path for m in mods])}, indent=1),
        encoding="utf-8")
    names = ", ".join(m.name for m in mods) or "none"
    return (f"playset files regenerated for vanilla + {len(mods)} mod(s) ({names}): focus/research "
            f"probe, reserves, regions, and the diplomacy, raid, politics, faction, navy/air and party files")


def stale(installed_mod: Path, user_dir: Path) -> str | None:
    """Why the installed playset files may not match the launcher's mods, or None."""
    entries, _ = enabled_mod_dirs(user_dir)
    stamp = Path(installed_mod) / STAMP
    try:
        built = json.loads(stamp.read_text(encoding="utf-8")).get("mods", [])
    except (OSError, ValueError):
        built = [] if not entries else None
    if built is None:
        return ("the installed mod's playset files were built for vanilla, and the launcher now "
                f"enables {len(entries)} mod(s): run `python scripts/live_setup.py prepare --apply` "
                "with the game closed, or front, reserve and region orders may point at wrong ids")
    if sorted(built) != sorted(entries):
        return ("the launcher's mods changed since the playset files were generated: run "
                "`python scripts/live_setup.py prepare --apply` with the game closed")
    return None
