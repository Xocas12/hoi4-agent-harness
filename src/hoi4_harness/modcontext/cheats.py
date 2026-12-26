"""Cheat and debug tools in a playset: found by one generic rule and refused by default (#650).

The LLM plays as a person would, at the same cost. A cheat menu is something a person could open,
but it is not playing the game, so the surface catalog refuses its items unless the run sets
``allow_cheats``. There is no per-mod list; an item is a cheat item when

* its mod is a cheat mod: the descriptor's ``tags`` include ``Cheats``, or its name says cheat,
  toolpack, easybuff, debug, god mode or state transfer ("+++Easybuff - TNO", "tno cheat",
  "Toolpakt: Toolpack for TNO", "The Fire Rises - cheat decision", "State Transfer Tool": a tool
  that hands any state to any country is the same thing under a name with no cheat word, #790);
* its id, its window or category, or its English name has the word debug as a word of its own,
  or cheat next to menu, tool, mode, panel or button (``esbuff_cheat_menu``, ``debug_spawn_click``;
  not ``debt``, ``debate`` or the base game's ``MTG_cheat_on_treaty``);
* its guard cannot be true without ``is_debug = yes`` or a game rule whose name says cheat, debug
  or tool: required, or every branch of an ``OR`` (debug mode as one way in among others is not
  a cheat, #726) (Kaiserreich's state transfer tool is drawn under ``is_debug = yes`` or the
  ``state_transfer_tool_options`` rule).
"""

from __future__ import annotations

import re
from pathlib import Path

#: Words of a mod's name that make the whole mod a cheat or debug tool.
_MOD_NAME = re.compile(r"(?i)\b(cheats?|cheat\w*|toolpa(?:ck|kt)s?|easy\s*buff|debug|god\s*mode|"
                       r"state\s*transfer)\b")
#: Words of an id or a name that make one item a cheat item. "cheat" alone is not one: the
#: base game's naval treaty has MTG_cheat_on_treaty, a real choice; "cheat" counts next to menu,
#: tool, mode, panel or button (esbuff_cheat_menu).
_WORDS = frozenset({"debug", "godmode", "cheatmenu", "cheatmode", "cheats"})
_CHEAT_PAIRS = frozenset({"menu", "tool", "tools", "mode", "panel", "button", "buttons", "window",
                          "gui"})
_GAME_RULE_WORDS = frozenset({"cheat", "cheats", "debug", "tool", "tools"})
_SPLIT = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z])(?=[A-Z])")
_TAGS = re.compile(r"(?ms)^\s*tags\s*=\s*\{(.*?)\}")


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


#: Blocks inside which no trigger is required: negated, counted, or a trigger ``if`` (true when its
#: limit is false).
_NEVER_REQUIRED = frozenset({"not", "nor", "nand", "count_triggers", "calc_true_if", "if",
                             "else_if", "else"})


def _debug_leaf(key: str, value) -> str:
    """Why one trigger is debug mode or a cheat game rule, or empty."""
    if key.lower() == "is_debug" and value == "yes":
        return "asks for debug mode (is_debug = yes)"
    if key.lower() == "has_game_rule" and isinstance(value, list):
        for k, _o, v in value:
            if k == "rule" and isinstance(v, str) and words(v) & _GAME_RULE_WORDS:
                return f"asks for the game rule {v}"
    return ""


def _requires_debug(nodes, any_of: bool = False) -> str:
    """Why the trigger block ``nodes`` cannot be true outside debug mode or a cheat game rule, or
    empty. A block's triggers are all required (AND); an ``OR``'s only when every branch is debug
    mode: ``OR = { has_completed_focus = X is_debug = yes }`` is reachable in a normal game
    (#726); ``NOT``, ``NOR``, ``NAND``, counted blocks and a trigger ``if`` never require it."""
    whys = []
    for key, _op, value in nodes or []:
        if not isinstance(key, str):
            continue
        why = _debug_leaf(key, value)
        low = key.lower()
        if not why and isinstance(value, list) and low not in _NEVER_REQUIRED \
                and low != "has_game_rule":
            why = _requires_debug(value, any_of=low == "or")
        if any_of:
            if not why:
                return ""
            whys.append(why)
        elif why:
            return why
    return whys[0] if any_of and whys else ""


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
    from . import script as S

    for clause in item.guard:
        if "is_debug" not in clause.script and "has_game_rule" not in clause.script:
            continue
        try:
            nodes = S.parse(clause.script)
        except Exception:  # noqa: BLE001 - an unparsable guard is not evidence of a cheat
            continue
        why = _requires_debug(nodes)
        if why:
            return f"its {clause.label} {why}"
    return ""


def refusal(why: str) -> str:
    return (f"a cheat or debug tool ({why}): a person playing the country would not use it, so "
            "it is refused unless the run sets allow_cheats")
