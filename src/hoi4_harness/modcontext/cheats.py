"""Cheat and debug tools in a playset: found by one generic rule and refused by default (#650).

The LLM plays as a person would, at the same cost. A cheat menu is something a person could open,
but it is not playing the game, so the surface catalog refuses its items unless the run sets
``allow_cheats``. There is no per-mod list; an item is a cheat item when

* its mod is a cheat mod: the descriptor's ``tags`` include ``Cheats``, or its name says cheat,
  toolpack, easybuff, debug or god mode ("+++Easybuff - TNO", "tno cheat", "Toolpakt: Toolpack
  for TNO", "The Fire Rises - cheat decision");
* its id, its window or category, or its English name has the word debug as a word of its own,
  or cheat next to menu, tool, mode, panel or button (``esbuff_cheat_menu``, ``debug_spawn_click``;
  not ``debt``, ``debate`` or the base game's ``MTG_cheat_on_treaty``);
* its guard asks for ``is_debug = yes`` outside a ``NOT``, or a game rule whose name says cheat,
  debug or tool (Kaiserreich's state transfer tool is drawn under ``is_debug = yes`` or the
  ``state_transfer_tool_options`` rule).
"""

from __future__ import annotations

import re
from pathlib import Path

#: Words of a mod's name that make the whole mod a cheat or debug tool.
_MOD_NAME = re.compile(r"(?i)\b(cheats?|cheat\w*|toolpa(?:ck|kt)s?|easy\s*buff|debug|god\s*mode)\b")
#: Words of an id or a name that make one item a cheat item. "cheat" alone is not one: the
#: base game's naval treaty has MTG_cheat_on_treaty, a real choice; "cheat" counts next to menu,
#: tool, mode, panel or button (esbuff_cheat_menu).
_WORDS = frozenset({"debug", "godmode", "cheatmenu", "cheatmode", "cheats"})
_CHEAT_PAIRS = frozenset({"menu", "tool", "tools", "mode", "panel", "button", "buttons", "window",
                          "gui"})
_GAME_RULE_WORDS = frozenset({"cheat", "cheats", "debug", "tool", "tools"})
_SPLIT = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])")
_TAGS = re.compile(r"(?ms)^\s*tags\s*=\s*\{(.*?)\}")
_IS_DEBUG = re.compile(r"\bis_debug\s*=\s*yes\b")
_RULE = re.compile(r"has_game_rule\s*=\s*\{[^{}]*?\brule\s*=\s*([A-Za-z0-9_]+)")


def words(text: str) -> set[str]:
    return {w.lower() for w in _SPLIT.split(text or "") if w}


def _cheat_words(text: str) -> bool:
    found = words(text)
    return bool(found & _WORDS) or ("cheat" in found and bool(found & _CHEAT_PAIRS))


def descriptor_tags(mod_dir: Path) -> list[str]:
    try:
        text = (Path(mod_dir) / "descriptor.mod").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return []
    found = _TAGS.search(text)
    return re.findall(r'"([^"]+)"', found.group(1)) if found else []


def cheat_mod(name: str, tags=()) -> str:
    """Why a mod is a cheat or debug tool, or empty."""
    if any(str(t).strip().lower() in ("cheats", "cheat") for t in tags):
        return f"the mod '{name}' is tagged Cheats"
    found = _MOD_NAME.search(name or "")
    if found:
        return f"the mod '{name}' is a {found.group(1).lower()} tool"
    return ""


def cheat_mods(playset) -> dict[str, str]:
    """mod name -> why it is a cheat mod, for the playset's cheat mods."""
    out = {}
    for mod in getattr(playset, "mods", ()) or ():
        why = cheat_mod(mod.name, descriptor_tags(mod.path))
        if why:
            out[mod.name] = why
    return out


def _outside_not(script: str, pattern: re.Pattern) -> list[re.Match]:
    """Matches of ``pattern`` in ``script`` that are not inside a ``NOT = { ... }``."""
    out = []
    for found in pattern.finditer(script):
        depth_not = 0
        stack: list[bool] = []
        for m in re.finditer(r"(\bNOT\s*=\s*)?\{|\}", script[:found.start()]):
            if m.group(0) == "}":
                if stack:
                    stack.pop()
            else:
                stack.append(bool(m.group(1)))
        depth_not = sum(stack)
        if not depth_not:
            out.append(found)
    return out


def cheat_item(item, names: dict[str, str] | None = None, mods: dict[str, str] | None = None) -> str:
    """Why ``item`` (a catalog SurfaceItem) is a cheat or debug tool, or empty."""
    if mods and item.source in mods:
        return mods[item.source]
    names = names or {}
    for ident in (item.id, item.group, item.window or ""):
        if ident and _cheat_words(ident):
            return f"'{ident}' is named as a cheat or debug tool"
        text = names.get(ident, "")
        if text and _cheat_words(text):
            return f"its name '{text}' says cheat or debug"
    for clause in item.guard:
        if _outside_not(clause.script, _IS_DEBUG):
            return f"its {clause.label} asks for debug mode (is_debug = yes)"
        for found in _outside_not(clause.script, _RULE):
            if words(found.group(1)) & _GAME_RULE_WORDS:
                return f"its {clause.label} asks for the game rule {found.group(1)}"
    return ""


def refusal(why: str) -> str:
    return (f"a cheat or debug tool ({why}): a person playing the country would not use it, so "
            "it is refused unless the run sets allow_cheats")
