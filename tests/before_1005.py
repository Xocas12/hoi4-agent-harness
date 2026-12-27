"""The readers of the game's own files as they were before #1005 (main 76644129), loop for loop.

tests/test_1005_*.py hold the cached readers to these: the same files in the same order, the
same text cut the same way, with nothing kept from one call to the next. The helpers each loop
calls (``_Doc``, ``_children``, ``_blocks`` ...) are the modules' own, which #1005 left alone.
"""

from __future__ import annotations

import re

from hoi4_harness import focus_info, pathchoice, spirits
from hoi4_harness.adapters.savegame import parse_clausewitz
from hoi4_harness.division_names import DivisionNames
from hoi4_harness.event_steer import _Doc, _flat
from hoi4_harness.identifiers import _as_list, _uncommented
from hoi4_harness.regions import _ID, _NAME, _PROVINCES, Region


def raw(index) -> dict:
    """focus_info.raw"""
    out = {}
    for path in index.playset.layered("common/national_focus"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            consts = {name: float(v) for name, v in focus_info._CONST.findall(text)}
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        blocks = []
        for a, b in doc.blocks(0, len(text), "focus_tree"):
            blocks += doc.blocks(a + 1, b, "focus")
        blocks += doc.blocks(0, len(text), "shared_focus")
        for a, b in blocks:
            ident = doc.value(a + 1, b, "id")
            if ident:
                out[ident] = focus_info.Raw(focus_info._cost_days(doc.value(a + 1, b, "cost"), consts),
                                            focus_info._inner(doc, a + 1, b, "completion_reward"),
                                            focus_info._inner(doc, a + 1, b, "available"),
                                            focus_info._inner(doc, a + 1, b, "bypass"))
    return out


def focus_blocks(index, tree_ids: set[str]) -> list[dict]:
    """pathchoice._focus_blocks"""
    blocks: list[dict] = []
    shared: dict[str, dict] = {}
    wanted_shared: list[str] = []
    for path in index.playset.layered("common/national_focus"):
        try:
            parsed = parse_clausewitz(_uncommented(path))
        except Exception:  # noqa: BLE001
            continue
        for block in _as_list(parsed.get("shared_focus")):
            if isinstance(block, dict) and "id" in block:
                shared[str(block["id"])] = block
        for tree in _as_list(parsed.get("focus_tree")):
            if isinstance(tree, dict) and str(tree.get("id", "")) in tree_ids:
                blocks = [b for b in blocks if not (b.get("_tree") == tree.get("id"))]
                for entry in _as_list(tree.get("focus")):
                    if isinstance(entry, dict) and "id" in entry:
                        blocks.append({**entry, "_tree": str(tree.get("id"))})
                wanted_shared += [str(s) for s in _as_list(tree.get("shared_focus"))
                                  if isinstance(s, str)]
    blocks += [{**shared[s], "_tree": "shared"} for s in wanted_shared if s in shared]
    return blocks


def all_localisation(index) -> dict[str, str]:
    """pathchoice._all_localisation, without the process's own keeping of the answer"""
    found: dict[str, str] = {}
    files = [p for p in index.playset.layered("localisation", "*.yml")
             if "english" in p.as_posix().lower()]
    files.sort(key=lambda p: "replace" in p.parent.parts)
    for path in files:
        replacing = "replace" in path.parent.parts
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for k, value in re.findall(r'^\s*([\w.]+):\d*\s*"(.*)"', text, flags=re.M):
            if replacing or k not in found:
                found[k] = value
    return found


def tree(index, tag: str):
    """pathchoice._tree over the two readers above"""
    held = pathchoice._focus_blocks, pathchoice._all_localisation
    pathchoice._focus_blocks, pathchoice._all_localisation = focus_blocks, all_localisation
    try:
        pathchoice._TREES.pop((id(index), tag), None)
        return pathchoice._tree(index, tag)
    finally:
        pathchoice._focus_blocks, pathchoice._all_localisation = held
        pathchoice._TREES.pop((id(index), tag), None)


def all_loc(index) -> dict[str, str]:
    """savescan._all_loc"""
    line = re.compile(r'^\s*([\w.]+):\d*\s*"(.*)"', re.M)

    def read(path) -> str:
        try:
            return path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return ""

    found: dict[str, str] = {}
    try:
        paths = [p for p in index.playset.layered("localisation", "*.yml")
                 if "english" in p.as_posix().lower()]
    except (AttributeError, OSError):
        return found
    paths.sort(key=lambda p: "replace" in p.parent.parts)
    for path in paths:
        replacing = "replace" in path.parent.parts
        for key, value in line.findall(read(path)):
            if replacing or key not in found:
                found[key] = value
    return found


def ideas(index) -> dict:
    """spirits._read_ideas over the playset's files"""
    out: dict = {}
    for path in index.playset.layered("common/ideas"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for a, b in doc.blocks(0, len(text), "ideas"):
            for category, ca, cb in spirits._children(doc, a, b):
                law = doc.value(ca + 1, cb, "law") == "yes"
                for ident, ia, ib in spirits._children(doc, ca, cb):
                    parts = []
                    for key in spirits.EFFECT_BLOCKS:
                        for x, y in doc.blocks(ia + 1, ib, key):
                            body = _flat(text[x + 1:y], 900)
                            if body:
                                parts.append(f"{key}: {body}")
                    out[ident] = spirits.Idea(ident, category, law, " | ".join(parts))
    for path in index.playset.layered("common/dynamic_modifiers"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for ident, a, b in spirits._children(doc, -1, len(text)):
            lines = spirits._top_lines(text[a + 1:b])
            lines = [(k, v) for k, v in lines if k not in spirits.NOT_MODIFIERS]
            keys = tuple(k for k, _v in lines)
            shown = " ".join(f"{k} = {v}" for k, v in lines)
            out[ident] = spirits.Idea(ident, "dynamic", False, "modifier: " + shown, keys)
    return out


def mission_ids(index) -> set[str]:
    """dlc_page.mission_ids"""
    from hoi4_harness import industry_files as files

    out: set[str] = set()
    for path in files.source_files(index, "common/decisions").values():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        name = None
        for line in text.splitlines():
            m = re.match(r"^\t([A-Za-z0-9_]+)\s*=\s*\{", line)
            if m:
                name = m.group(1)
            elif name and re.match(r"^\s*days_mission_timeout\s*=", line):
                out.add(name)
    return out


def division_groups(index) -> dict:
    """DivisionNames.from_playset(...).groups"""
    playset = index.playset
    files = playset.layered("common/units/names_divisions") if playset else []
    return DivisionNames.from_texts(
        p.read_text(encoding="utf-8-sig", errors="replace") for p in files).groups


def read_regions(index) -> dict:
    """regions.read_regions"""
    from hoi4_harness.mapdata import read_definitions, resolve_file

    playset = index.playset
    kinds: dict[int, str] = {}
    definitions = resolve_file(playset, "map/definition.csv")
    if definitions is not None:
        kinds = {p.id: p.kind for p in read_definitions(
            definitions.read_text(encoding="utf-8-sig", errors="replace")).values()}
    out: dict = {}
    for path in playset.layered("map/strategicregions", "*.txt"):
        text = re.sub(r"#[^\n]*", "", path.read_text(encoding="utf-8-sig", errors="replace"))
        ident, name, provs = _ID.search(text), _NAME.search(text), _PROVINCES.search(text)
        if not ident:
            continue
        provinces = [int(p) for p in provs.group(1).split()] if provs else []
        wet = sum(1 for p in provinces if kinds.get(p) == "sea")
        sea = bool(provinces) and wet * 2 > len(provinces)
        out[int(ident.group(1))] = Region(int(ident.group(1)), name.group(1) if name else "",
                                          provinces, sea)
    return out
