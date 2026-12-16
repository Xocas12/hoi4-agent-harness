"""The national focus path, chosen by the model and taken by the game's AI (docs/baked-plan.md).

No effect starts a focus, and the console's route for it is a click. The game's AI picks each
next focus by the ``ai_will_do`` weight of the ones it can take, so the mod overrides the
country's focus tree file with a copy where every focus's weight answers to a flag:

* a focus on the model's path, flag ``llmb_focus_<id>`` set: weight plus ``1000 + rank``, so it
  wins over anything else available, earlier focuses of the path first;
* any other focus while a path is set (``llmb_focus_plan``): weight times 0.05, so the AI only
  falls back to it when nothing on the path can be taken.

Without the flags the copy weighs exactly as the original, so the patch changes nothing until
a plan sets them. The copy is the playset's own file, so a mod's tree is kept as that mod has it.
"""

from __future__ import annotations

import re
from pathlib import Path

FLAG_PLAN = "llmb_focus_plan"
FLAG_PREFIX = "llmb_focus_"
WIN = 1000
FALLBACK_FACTOR = 0.05

_WORD = re.compile(r"[A-Za-z0-9_.\-:@]+")


def _skip(text: str, i: int) -> int:
    """Index past a comment or a quoted string at ``i`` (else ``i``)."""
    if text[i] == "#":
        end = text.find("\n", i)
        return len(text) if end == -1 else end
    if text[i] == '"':
        end = text.find('"', i + 1)
        return len(text) if end == -1 else end + 1
    return i


def _close(text: str, open_at: int) -> int:
    """The index of the brace that closes the one at ``open_at``."""
    depth, i = 0, open_at
    while i < len(text):
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise ValueError("unbalanced braces")


def _blocks(text: str, start: int, end: int, key: str) -> list[tuple[int, int]]:
    """``key = { ... }`` blocks directly inside ``text[start:end]``: (open brace, close brace)."""
    out, i, depth = [], start, 0
    while i < end:
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif depth == 0 and text.startswith(key, i) and (i == 0 or not _WORD.match(text[i - 1])):
            k = i + len(key)
            if k < end and _WORD.match(text[k]):
                i = k
                continue
            while k < end and text[k] in " \t\r\n":
                k += 1
            if k < end and text[k] == "=":
                k += 1
                while k < end and text[k] in " \t\r\n":
                    k += 1
                if k < end and text[k] == "{":
                    close = _close(text, k)
                    out.append((k, close))
                    i = close + 1
                    continue
        i += 1
    return out


def _value(text: str, start: int, end: int, key: str) -> str | None:
    match = re.compile(rf"(?<![A-Za-z0-9_]){key}\s*=\s*([A-Za-z0-9_.\-]+)")
    depth, i = 0, start
    while i < end:
        j = _skip(text, i)
        if j != i:
            i = j
            continue
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
        elif depth == 0:
            m = match.match(text, i)
            if m:
                return m.group(1)
        i += 1
    return None


def tree_ids(text: str) -> list[str]:
    return [v for a, b in _blocks(text, 0, len(text), "focus_tree")
            if (v := _value(text, a + 1, b, "id"))]


def patch(text: str, ranks: dict[str, int]) -> tuple[str, int]:
    """``text`` with every focus's ``ai_will_do`` answering to the plan's flags.

    ``ranks``: focus id -> its place in the model's path (0 first). Returns the patched text and
    the number of focuses patched."""
    inserts: list[tuple[int, str]] = []
    count = 0
    for tree_open, tree_close in _blocks(text, 0, len(text), "focus_tree"):
        for f_open, f_close in _blocks(text, tree_open + 1, tree_close, "focus"):
            focus = _value(text, f_open + 1, f_close, "id")
            if not focus:
                continue
            extra = (f" modifier = {{ factor = {FALLBACK_FACTOR} has_country_flag = {FLAG_PLAN} "
                     f"NOT = {{ has_country_flag = {FLAG_PREFIX}{focus} }} }}")
            if focus in ranks:
                extra += (f" modifier = {{ add = {WIN + 10 * (len(ranks) - ranks[focus])} "
                          f"has_country_flag = {FLAG_PREFIX}{focus} }}")
            will = _blocks(text, f_open + 1, f_close, "ai_will_do")
            if will:
                inserts.append((will[0][1], extra + " "))
            else:
                inserts.append((f_close, f"\tai_will_do = {{ base = 1{extra} }}\n\t"))
            count += 1
    out = text
    for at, piece in sorted(inserts, reverse=True):
        out = out[:at] + piece + out[at:]
    return out, count


def tree_files(index, tag: str) -> list[Path]:
    """The playset's focus files that hold ``tag``'s trees (last loaded wins, as in the game)."""
    wanted = {tree.id for tree in index.trees_for(tag)}
    by_name: dict[str, Path] = {}
    for path in index.playset.layered("common/national_focus"):
        by_name[path.name] = path
    out = []
    for path in by_name.values():
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        if wanted & set(tree_ids(text)):
            out.append(path)
    return out
