"""How far a playset is from the vanilla game, for the text the model is given (#1032).

The play guide's numbers, players' opinions and country openings are vanilla 1.20.2.1's. How much of
them still holds is read from what the playset's mods override, never from a list of mod names:

* ``vanilla``: no mod but the bridge.
* ``conversion``: the mods replace the world. At least two of the folders that say which countries
  exist and what they can do (``WORLD``) are dropped by ``replace_path`` or have half of the game's
  own files overridden. Nothing of vanilla's is loaded.
* ``modded``: anything else. The guide is loaded with a note of what the mods change.

Measured on 100 Workshop mods on 2026-12-27: the total conversions replace all of ``WORLD`` and the
closest small mod overrides a quarter of one folder of it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

WORLD = ("history/states", "history/countries", "common/national_focus", "common/ideas")
SHARE = 0.5
#: Folders that change what the game looks and sounds like, not how it plays.
COSMETIC = frozenset({"gfx", "music", "sound", "portraits", "localisation", "interface", "assets",
                      "previewer_assets", "thumbnail", "tools", "documentation"})


@dataclass(frozen=True)
class Scope:
    kind: str = "vanilla"
    mods: tuple[str, ...] = ()
    #: Folders with a file of a mod in them, and those ``replace_path`` drops.
    folders: frozenset[str] = frozenset()
    replaced: frozenset[str] = frozenset()
    paths: tuple[Path, ...] = ()

    def touches(self, folder: str) -> bool:
        """Whether a mod has files in ``folder``, below it, or replaces a folder above it."""
        return (any(f == folder or f.startswith(folder + "/") for f in self.folders)
                or any(folder.startswith(f + "/") for f in self.replaced))

    @property
    def areas(self) -> list[str]:
        """The folders that change play, two levels deep (``common/ideas``), for a line of text."""
        return sorted({"/".join(f.split("/")[:2]) for f in self.folders
                       if f.split("/")[0] not in COSMETIC})

    def changes_country(self, tag: str) -> bool:
        """Whether a mod has its own start or focus tree for ``tag``."""
        tag = tag.upper()
        tree = re.compile(rf"\b(?:original_)?tag\s*=\s*{re.escape(tag)}\b")
        for root in self.paths:
            if any(p.name.upper().startswith(tag) for p in (root / "history/countries").glob("*.txt")):
                return True
            if any(tree.search(p.read_text(encoding="utf-8-sig", errors="replace"))
                   for p in (root / "common/national_focus").rglob("*.txt")):
                return True
        return False


VANILLA = Scope()


def of(playset) -> Scope:
    """The scope of a ``Playset``; vanilla for None, because nothing says there is a mod."""
    if playset is None or playset.is_vanilla:
        return VANILLA
    from ..identifiers import _is_bridge

    mods = [m for m in playset.mods if not _is_bridge(m)]
    return _scope(Path(playset.game_dir),
                  tuple((m.name, Path(m.path), tuple(m.replace_paths)) for m in mods))


@lru_cache(maxsize=8)
def _scope(game_dir: Path, mods: tuple) -> Scope:
    dropped = frozenset(r.lower() for _name, _root, replaced in mods for r in replaced)
    folders: set[str] = set(dropped)
    for _name, root, _replaced_paths in mods:
        for top in (p for p in root.iterdir() if p.is_dir() and p.name.lower() not in COSMETIC):
            folders.update(f.rsplit("/", 1)[0] for f in _files(root, top.name))
    changed = sum(_replaced(game_dir, folder, mods) >= SHARE for folder in WORLD)
    return Scope("conversion" if changed >= 2 else "modded", tuple(name for name, _r, _p in mods),
                 frozenset(folders), dropped, tuple(root for _n, root, _p in mods))


def _replaced(game_dir: Path, folder: str, mods: tuple) -> float:
    """The share of the game's own files in ``folder`` that the mods drop or override."""
    base = _files(game_dir, folder)
    over: set[str] = set()
    for _name, root, replaced in mods:
        if any(folder == r.lower() or folder.startswith(r.lower() + "/") for r in replaced):
            return 1.0
        over |= base & _files(root, folder)
    return len(over) / len(base) if base else 0.0


def _files(root: Path, folder: str) -> set[str]:
    top = root / folder
    return ({p.relative_to(root).as_posix().lower() for p in top.rglob("*") if p.is_file()}
            if top.is_dir() else set())
