"""Whether a focus's ``bypass`` holds, or its ``available`` fails, on the newest save, as far as the
harness can judge it (#615).

A focus whose bypass holds is not started by a pick: live, GER_around_maginot was picked 23 times
after Germany was at war with the Benelux countries, and the slot stayed empty. Only what a save
says plainly is judged (does a country exist, is it at war with us, is it in a faction with us,
its cosmetic tag, its country flags, government, completed focuses and spirits, whether the game's
AI runs it, the scripted triggers that expand to these, and AND/OR/NOT/if of these); every other
trigger is unknown, and an unknown bypass or condition leaves the focus as it is.

``available`` is judged the same way (#615, rehearsal 10): GER_ascension_of_speer was picked and
not started again and again because its condition holds an ``if = { limit = { is_ai = yes } ... }``
on a flag the 1939 start sets, and the harness's countries are run by the game's AI.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from . import focus_info

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}]|[<>=]|[^\s{}<>="]+')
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
    #: the save's date ("1940.6.1.12"): a timed flag's age is counted from it
    date: str | None = None
    #: tag -> {flag: (value, date set)}; a tag missing from a read is a country with no flags
    flags: dict[str, dict[str, tuple[int, str]]] | None = None
    #: tag -> ruling ideology (``has_government``)
    government: dict[str, str] | None = None
    #: tag -> completed focuses (``has_completed_focus``)
    completed: dict[str, set[str]] | None = None
    #: tag -> spirits and laws (``has_idea``)
    ideas: dict[str, set[str]] | None = None
    #: tags known to be run by the game's AI (``is_ai``); other tags are not known
    ai: set[str] | None = None
    #: name -> parsed body of the playset's scripted triggers
    scripted: dict[str, list] | None = None


def from_public(world, me: str, *, ai: bool = False, index=None) -> Facts | None:
    """The facts of a world_public.PublicWorld (the watch's newest save); None without one.
    ``ai``: ``me`` is run by the game's AI (a harness country: the person's seat is elsewhere).
    ``index``: the playset, for its scripted triggers."""
    if world is None:
        return None
    countries = world.countries
    me = me.upper()
    return Facts(me, set(world.owners.values()) or None, world.at_war,
                 [set(members) for _name, _ideology, members in world.factions],
                 {tag: c.cosmetic_tag for tag, c in countries.items()},
                 date=world.date or None,
                 flags={tag: dict(getattr(c, "flags", {}) or {}) for tag, c in countries.items()}
                 if countries else None,
                 government={tag: c.ruling_party for tag, c in countries.items() if c.ruling_party}
                 if countries else None,
                 completed={tag: set(c.completed) for tag, c in countries.items()}
                 if countries else None,
                 ideas={tag: set(c.ideas) for tag, c in countries.items()} if countries else None,
                 ai={me} if ai else None,
                 scripted=scripted_triggers(index) if index is not None else None)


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


def _block(items, scope: str, facts: Facts, depth: int = 0) -> bool | None:
    """All of ``items`` in order, with ``if``/``else_if``/``else`` chains read as the game does."""
    out: list[bool | None] = []
    at = 0
    while at < len(items):
        key, op, value = items[at]
        if key == "if" and op == "=" and isinstance(value, list):
            chain = [items[at]]
            at += 1
            while at < len(items) and items[at][0] in ("else_if", "else") and items[at][1] == "=" \
                    and isinstance(items[at][2], list):
                chain.append(items[at])
                at += 1
                if chain[-1][0] == "else":
                    break
            out.append(_chain(chain, scope, facts, depth))
            continue
        if key in ("else_if", "else"):
            out.append(None)                # a branch without its if: not judged
        else:
            out.append(_trigger(key, op, value, scope, facts, depth))
        at += 1
    return _all(out)


def _chain(chain, scope: str, facts: Facts, depth: int) -> bool | None:
    """An ``if``/``else_if``/``else`` chain: the first branch whose ``limit`` holds is judged;
    none holding is true. A limit not known is judged both ways, and only agreement counts."""
    if not chain:
        return True
    key, _op, value = chain[0]
    limit = [v for k, _o, v in value if k == "limit"]
    body = [item for item in value if item[0] != "limit"]
    if key == "else":
        met: bool | None = True
    else:
        met = _all(_block(v, scope, facts, depth) if isinstance(v, list) else None
                   for v in limit) if limit else True
    if met is True:
        return _block(body, scope, facts, depth)
    rest = _chain(chain[1:], scope, facts, depth)
    if met is False:
        return rest
    taken = _block(body, scope, facts, depth)
    return taken if taken == rest else None


def _days(since: str, now: str | None) -> int | None:
    """Game days from ``since`` to ``now`` ("1939.8.14.12"); the game's calendar has no leap day."""
    from .world_public import _date_key

    def count(text: str | None) -> int | None:
        got = _date_key(text or "")
        if len(got) < 3:
            return None
        y, m, d = got[:3]
        return y * 365 + sum((31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[:m - 1]) + d

    a, b = count(since), count(now)
    return None if a is None or b is None else b - a


def _compare(have: float, op: str, want: str) -> bool | None:
    try:
        number = float(want)
    except ValueError:
        return None
    return {"<": have < number, ">": have > number, "=": have == number}.get(op)


def _flag(scope: str, value, facts: Facts) -> bool | None:
    if facts.flags is None:
        return None
    mine = facts.flags.get(scope, {})
    if isinstance(value, str):
        return value in mine
    named = [v for k, o, v in value if k == "flag" and o == "=" and isinstance(v, str)]
    if len(named) != 1:
        return None
    if named[0] not in mine:
        return False
    flag_value, set_on = mine[named[0]]
    out: list[bool | None] = []
    for key, op, want in value:
        if key == "days":
            age = _days(set_on, facts.date)
            out.append(None if age is None or isinstance(want, list) else _compare(age, op, want))
        elif key == "value":
            out.append(None if isinstance(want, list) else _compare(flag_value, op, want))
        elif key != "flag":
            out.append(None)
    return _all(out)


def _has(table: dict[str, set[str]] | None, scope: str, value) -> bool | None:
    if table is None or not isinstance(value, str):
        return None
    return value in table.get(scope, set())


def _trigger(key: str, op: str, value, scope: str, facts: Facts, depth: int = 0) -> bool | None:
    if key == "has_country_flag" and op == "=":
        return _flag(scope, value, facts)
    if op != "=":
        return None
    if isinstance(value, list):
        if key in ("AND", "hidden_trigger"):
            return _block(value, scope, facts, depth)
        if key == "custom_trigger_tooltip":
            return _block([item for item in value if item[0] != "tooltip"], scope, facts, depth)
        if key == "OR":
            return _any(_trigger(*item, scope, facts, depth) for item in value)
        if key == "NOT":
            # one child is plain negation; of several, only what NOR and NAND agree on is sure
            inner = [_trigger(*item, scope, facts, depth) for item in value]
            nor, nand = _not(_any(inner)), _not(_all(inner))
            return nor if nor == nand else None
        if key == "ROOT":
            return _block(value, facts.me, facts, depth)
        if _TAG.match(key) and key not in _WORDS:
            return _block(value, key, facts, depth)
        return None
    if facts.scripted and key in facts.scripted and value in ("yes", "no"):
        if depth >= 8:
            return None                 # a trigger that calls itself: not judged
        got = _block(facts.scripted[key], scope, facts, depth + 1)
        return got if value == "yes" else _not(got)
    if key == "exists" and value in ("yes", "no"):
        if facts.owners is None:
            return None
        return (scope in facts.owners) == (value == "yes")
    if key == "has_cosmetic_tag":
        return None if facts.cosmetic is None else facts.cosmetic.get(scope, "") == value
    if key == "is_ai" and value in ("yes", "no"):
        if facts.ai is None or scope not in facts.ai:
            return None
        return value == "yes"
    if key == "has_government":
        if facts.government is None or scope not in facts.government:
            return None
        return facts.government[scope] == value
    if key == "has_completed_focus":
        return _has(facts.completed, scope, value)
    if key == "has_idea":
        return _has(facts.ideas, scope, value)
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
    return bool(items) and _block(items, facts.me, facts) is True


def fails(available: str, facts: Facts | None) -> bool:
    """Whether the body of an ``available`` block surely fails: a focus the game will not start
    now. An empty block, one cut short and one with an unjudged part that decides it do not."""
    if facts is None or not available.strip() or available.endswith(" ..."):
        return False
    items, _end = _parse(_TOKEN.findall(available), 0)
    return bool(items) and _block(items, facts.me, facts) is False


def scripted_triggers(index) -> dict[str, list]:
    """``{name: parsed body}`` of the playset's ``common/scripted_triggers`` (a later file wins)."""
    if index is None or not hasattr(index, "playset"):
        return {}
    cached = getattr(index, "_scripted_triggers", None)
    if cached is not None:
        return cached
    from .event_steer import _COMMENT

    out: dict[str, list] = {}
    try:
        paths = list(index.playset.layered("common/scripted_triggers"))
    except Exception:  # noqa: BLE001 - no folder: no scripted trigger is judged
        paths = []
    for path in paths:
        try:
            text = _COMMENT.sub("", path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
        items, _end = _parse(_TOKEN.findall(text), 0)
        for key, op, value in items:
            if op == "=" and isinstance(value, list):
                out[key] = value
    try:
        index._scripted_triggers = out
    except AttributeError:
        pass
    return out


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


def unavailable(index, tag: str, facts: Facts | None) -> set[str]:
    """The focuses of ``tag``'s tree whose ``available`` surely fails on the save (#615)."""
    if facts is None or index is None or not hasattr(index, "focuses_for"):
        return set()
    try:
        texts = focus_info.raw(index)
        return {fid for fid in index.focuses_for(tag.upper()) or {}
                if fid in texts and fails(texts[fid].available, facts)}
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
