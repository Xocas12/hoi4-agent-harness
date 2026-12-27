"""Division names as the game shows them ("7. Infanterie-Division"), for matching the harness's
division list against the army screen (#139).

The save does not write the name. A division has ``division_name={ type=0 name_order=7 }`` and its
template has ``division_names_group="GER_Inf_01"``; the group (``common/units/names_divisions``)
has an ``ordered`` list (number -> a pattern, ``%d`` the number, ``%s`` it in Roman numerals) and a
``fallback_name`` pattern for numbers the list does not have. A division with a name of its own
(``division_name={ name="Grossdeutschland" }``) keeps it.

Checked on 1.20 (GER 1940 save, 11-28): name_order 7 of GER_Inf_01 is "7. Infanterie-Division",
the name the army screen shows.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import gencache

_GROUP = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*\{", re.M)
_FALLBACK = re.compile(r'fallback_name\s*=\s*"([^"]*)"')
_ORDERED_ENTRY = re.compile(r'(\d+)\s*=\s*\{\s*"([^"]*)"')


def roman(n: int) -> str:
    out, values = "", ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
                       (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))
    for value, numeral in values:
        while n >= value:
            out, n = out + numeral, n - value
    return out


def _blocks(text: str) -> dict[str, str]:
    """Top-level ``NAME = { ... }`` blocks by name, with their bodies (brace-matched)."""
    text = re.sub(r"#[^\n]*", "", text)
    out: dict[str, str] = {}
    pos = 0
    while True:
        m = _GROUP.search(text, pos)
        if not m:
            return out
        depth, i = 1, m.end()
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        out[m.group(1)] = text[m.end():i - 1]
        pos = i


def _ordered(body: str) -> dict[int, str]:
    m = re.search(r"ordered\s*=\s*\{", body)
    if not m:
        return {}
    depth, i = 1, m.end()
    while i < len(body) and depth:
        depth += {"{": 1, "}": -1}.get(body[i], 0)
        i += 1
    return {int(n): pattern for n, pattern in _ORDERED_ENTRY.findall(body[m.end():i - 1])}


class DivisionNames:
    """Name patterns by group, from the playset's ``common/units/names_divisions/*.txt``."""

    def __init__(self, groups: dict[str, tuple[dict[int, str], str | None]] | None = None):
        self.groups = groups or {}

    @classmethod
    def from_texts(cls, texts) -> DivisionNames:
        groups: dict[str, tuple[dict[int, str], str | None]] = {}
        for text in texts:
            for name, body in _blocks(text).items():
                fallback = _FALLBACK.search(body)
                groups[name] = (_ordered(body), fallback.group(1) if fallback else None)
        return cls(groups)

    @classmethod
    def from_playset(cls, playset) -> DivisionNames:
        """The playset's groups; a later file of a name wins. Each file's groups are kept in
        the generated-files cache (#1005). A file that cannot be read is an error, as before."""
        files: list[Path] = playset.layered("common/units/names_divisions") if playset else []
        groups: dict[str, tuple[dict[int, str], str | None]] = {}
        for found in gencache.of_files("division_names", files, _file_groups):
            groups.update(found)
        return cls(groups)

    def name(self, group: str | None, order: int | None, own: str | None = None) -> str | None:
        """The name the game shows, or None when it cannot be told."""
        if own:
            return own
        if not group or order is None or group not in self.groups:
            return None
        ordered, fallback = self.groups[group]
        pattern = ordered.get(order) or fallback
        if not pattern:
            return None
        return pattern.replace("%d", str(order)).replace("%s", roman(order))


def _file_groups(path: Path) -> list[tuple[str, tuple[dict[int, str], str | None]]]:
    """One names file's groups, in the file's order."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return list(DivisionNames.from_texts([text]).groups.items())
