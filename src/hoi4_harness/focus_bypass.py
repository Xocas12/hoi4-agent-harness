"""Whether a focus's ``bypass`` holds on the newest save, as far as the harness can judge it (#615).

A focus whose bypass holds is not started by a pick: live, GER_around_maginot was picked 23 times
after Germany was at war with the Benelux countries, and the slot stayed empty. Only what a save
says plainly is judged (does a country exist, is it at war with us, is it in a faction with us,
its cosmetic tag, and AND/OR/NOT of these); every other trigger is unknown, and an unknown bypass
leaves the focus as it is.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from . import focus_info

_TOKEN = re.compile(r'"[^"]*"|[{}]|[<>=]|[^\s{}<>="]+')
_TAG = re.compile(r"[A-Z][A-Z0-9]{2}\Z")
_WORDS = ("AND", "NOT")  # three capitals that are not a country


@dataclass
class Facts:
    """What the bypass triggers read; None for a part that was not read."""
    me: str
    #: countries that own land
    owners: set[str] | None
    #: ``(a, b) -> at war``, or None when the save does not say for this pair
    at_war: Callable[[str, str], bool | None]
    #: each faction's members
    factions: list[set[str]] | None
    #: tag -> cosmetic tag
    cosmetic: dict[str, str] | None


def from_public(world, me: str) -> Facts | None:
    """The facts of a world_public.PublicWorld (the watch's newest save); None without one."""
    if world is None:
        return None
    return Facts(me.upper(), set(world.owners.values()) or None, world.at_war,
                 [set(members) for _name, _ideology, members in world.factions],
                 {tag: c.cosmetic_tag for tag, c in world.countries.items()})


def from_world(world, me: str) -> Facts | None:
    """The facts of a world.World read for ``me`` (the brief's picture): it knows our own wars."""
    if world is None:
        return None
    me = me.upper()
    enemies = getattr(world, "enemies", None)

    def at_war(a: str, b: str) -> bool | None:
        if enemies is None or me not in (a, b):
            return None
        return (b if a == me else a) in enemies

    full = getattr(world, "full", None)
    factions = getattr(full, "factions", None)
    if factions is not None:
        factions = [set(f.get("members") or ()) for f in factions]
    states = getattr(world, "states", None) or {}
    owners = {s.owner for s in states.values() if s.owner} or None
    return Facts(me, owners, at_war, factions, getattr(world, "cosmetic", None))


def _parse(tokens: list[str], at: int) -> tuple[list, int]:
    """``[(key, operator, value)]`` from ``at`` to the closing brace; a value is a word or a list."""
    out: list = []
    while at < len(tokens) and tokens[at] != "}":
        key = tokens[at]
        if at + 2 < len(tokens) and tokens[at + 1] in "<>=":
            op, value, at = tokens[at + 1], tokens[at + 2], at + 3
            if value == "{":
                value, at = _parse(tokens, at)
                at += 1
            out.append((key, op, value))
        else:
            out.append((key, "", ""))
            at += 1
    return out, at


def _all(values) -> bool | None:
    values = list(values)
    if False in values:
        return False
    return None if None in values else True


def _any(values) -> bool | None:
    values = list(values)
    if True in values:
        return True
    return None if None in values else False


def _not(value: bool | None) -> bool | None:
    return None if value is None else not value


def _trigger(key: str, op: str, value, scope: str, facts: Facts) -> bool | None:
    if op != "=":
        return None
    if isinstance(value, list):
        inner = [_trigger(*item, scope, facts) for item in value]
        if key == "AND":
            return _all(inner)
        if key == "OR":
            return _any(inner)
        if key == "NOT":
            # one child is plain negation; of several, only what NOR and NAND agree on is sure
            nor, nand = _not(_any(inner)), _not(_all(inner))
            return nor if nor == nand else None
        if key == "ROOT":
            return _all(_trigger(*item, facts.me, facts) for item in value)
        if _TAG.match(key) and key not in _WORDS:
            return _all(_trigger(*item, key, facts) for item in value)
        return None
    if key == "exists" and value in ("yes", "no"):
        if facts.owners is None:
            return None
        return (scope in facts.owners) == (value == "yes")
    if key == "has_cosmetic_tag":
        return None if facts.cosmetic is None else facts.cosmetic.get(scope, "") == value
    other = facts.me if value == "ROOT" else value
    if not _TAG.match(other):
        return None
    if key == "has_war_with":
        return facts.at_war(scope, other)
    if key == "is_in_faction_with":
        if facts.factions is None:
            return None
        return any(scope in members and other in members for members in facts.factions)
    return None


def holds(bypass: str, facts: Facts | None) -> bool:
    """Whether the body of a ``bypass`` block surely holds. An empty block, one cut short
    (focus_info's `` ...``) and one with an unjudged part that decides it do not."""
    if facts is None or not bypass.strip() or bypass.endswith(" ..."):
        return False
    items, _end = _parse(_TOKEN.findall(bypass), 0)
    return bool(items) and _all(_trigger(*item, facts.me, facts) for item in items) is True


def bypassed(index, tag: str, facts: Facts | None) -> set[str]:
    """The focuses of ``tag``'s tree whose bypass holds."""
    if facts is None or index is None or not hasattr(index, "focuses_for"):
        return set()
    try:
        texts = focus_info.raw(index)
        return {fid for fid in index.focuses_for(tag.upper()) or {}
                if fid in texts and holds(texts[fid].bypass, facts)}
    except Exception:  # noqa: BLE001 - files that cannot be read mark nothing
        return set()


NOTE = "bypassed now: its bypass condition holds, so the game will not start it"


def mark_view(view: dict, gone: set[str]) -> dict:
    """The ``focus`` screen (focus_info.view) with the focuses of ``gone`` marked."""
    if not gone or "error" in view:
        return view
    if view.get("id") in gone and "status" not in view:
        view["status"] = NOTE
    for row in view.get("prerequisites_met") or []:
        if row.get("id") in gone:
            row["status"] = NOTE
    if "can_start" in view:
        view["can_start"] = [f"{line} [{NOTE}]" if line.split(" ", 1)[0].rstrip(":") in gone
                             else line for line in view["can_start"]]
    return view
