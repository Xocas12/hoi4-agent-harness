"""The localisation and ``.gui`` readers as they were before #1093 (main 9c586d21), loop for loop.

tests/test_1093_*.py hold the shared table and the container index to these: the same files in
the same order, the same lines kept, with every file read again at every call. The helpers the
loops call (``_visit``, ``_walk_container``, ``_clean``) are the modules' own, which #1093 left
alone.
"""

from __future__ import annotations

import re

from hoi4_harness.modcontext import catalog as C
from hoi4_harness.modcontext import script as S
from hoi4_harness.modcontext.surface import _clean


def english(playset, wanted, clean=_clean) -> dict[str, str]:
    """surface.english"""
    names: dict[str, str] = {}
    if wanted is not None and not wanted:
        return names
    files = [p for p in playset.layered("localisation", "*.yml") if "english" in p.as_posix().lower()]
    files.sort(key=lambda path: "replace" in path.parent.parts)
    line_re = re.compile(r'^\s*([\w.\-]+):\d*\s*"(.*)"')
    for path in files:
        replacing = "replace" in path.parent.parts
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            colon = line.find(":")
            if colon < 0 or (wanted is not None and line[:colon].strip() not in wanted):
                continue
            match = line_re.match(line)
            if match and (replacing or match.group(1) not in names):
                names[match.group(1)] = clean(match.group(2))
    return names


def names(cache: dict, playset, keys: set) -> dict[str, str]:
    """ModContext.names, on a cache dict of the test's own (the branch without the atlas's
    whole table, which is the one a plan compile took)."""
    have: dict[str, str] = cache.setdefault("loc", {})
    missing = keys - have.keys() - cache.setdefault("loc_missed", set())
    if missing:
        found = english(playset, missing)
        have.update(found)
        cache["loc_missed"] |= missing - found.keys()
    return have


def raw_loc(cache: dict, playset, keys: set) -> dict[str, str]:
    """SurfaceCatalog._raw_loc, on a cache dict of the test's own."""
    have: dict[str, str] = cache.setdefault("catalog:raw_loc", {})
    missed: set = cache.setdefault("catalog:raw_loc_missed", set())
    missing = keys - have.keys() - missed
    if missing:
        found = english(playset, missing, clean=lambda v: v)
        have.update(found)
        missed |= missing - found.keys()
    return {k: have[k] for k in keys if k in have}


def gui_containers(playset, wanted: set) -> dict:
    """catalog.gui_containers"""
    found: dict = {}
    if not wanted:
        return found
    for path in playset.layered("interface", "*.gui"):
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        if not any(name in raw for name in wanted):
            continue
        C._visit(S.parse(raw), path.name, wanted, found)
    return found


def containers(cache: dict, playset, names: set) -> dict:
    """SurfaceCatalog.containers, on a cache dict of the test's own."""
    have: dict = cache.setdefault("catalog:containers", {})
    missed: set = cache.setdefault("catalog:containers_missed", set())
    missing = names - have.keys() - missed
    if missing:
        found = gui_containers(playset, missing)
        have.update(found)
        missed |= missing - found.keys()
    return {n: have[n] for n in names if n in have}
