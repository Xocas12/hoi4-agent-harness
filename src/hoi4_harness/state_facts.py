"""What hovering any state shows about its land, own or foreign (#939): the state category, its
building slots and how many are used, and whether it is a demilitarised zone.

A player hovers any state on the map and reads its category (Rural, City, Megalopolis...) with the
shared building slots, and sees a demilitarised zone striped on the map. The save keeps, in each
``states={ <id>={ ... } }`` block (checked on a 1942 rig save, 12-27):

- ``state_category=megalopolis`` and ``extra_shared_slots=2`` (slots added by script);
- ``demilitarized=no``;
- ``buildings={ arms_factory={ level=15 ... } ... }``.

The game files give each category's ``local_building_slots`` (``common/state_category``) and the
buildings that take a shared slot (``shares_slots = yes`` in ``common/buildings``). The slots a
tooltip shows also move with modifiers (technology, laws); those are not in the state block, so
the view gives the category's slots plus the extra ones as "base" and says so.

Read from the newest save (up to a month old on the rig). The save reader is not changed: this
module finds the ``states`` entry and reads the few keys itself, once per decoded text.
"""

from __future__ import annotations

import re

from .adapters import savegame as sg

_STATE = re.compile(r"\n\t(\d+)=\{")
_TOP = re.compile(r"\n[a-z_]+=")
_SCALAR = re.compile(r"\n\t\t(demilitarized|state_category|extra_shared_slots)=\"?([A-Za-z0-9_.]+)")
_BUILDINGS = re.compile(r"\n\t\tbuildings=\{")
_LEVEL = re.compile(r"\n\t\t\t([A-Za-z0-9_]+)=\{\s*level=(\d+)")


def _read(text: str) -> dict[int, dict]:
    at = text.find("\nstates={")
    if at < 0:
        return {}
    # The next top-level key (lower case at column 0) ends the entry: counting the braces of the
    # whole entry takes 1.5 s on a 1942 save, and some blocks inside it open at column 0 with an
    # upper-case tag (``GER={`` in active_targeted_modifier), never a lower-case key.
    nxt = _TOP.search(text, at + 1)
    end = nxt.start() if nxt is not None else len(text)
    out: dict[int, dict] = {}
    starts = list(_STATE.finditer(text, at, end))
    for n, m in enumerate(starts):
        # A state runs to the next state's line (one tab, a number): no brace counting, which
        # costs seconds over a whole save.
        body = text[m.end():starts[n + 1].start() if n + 1 < len(starts) else end]
        fact: dict = {}
        for k, v in _SCALAR.findall(body):
            fact[k] = v
        b = _BUILDINGS.search(body)
        if b is not None:
            close = body.find("\n\t\t}", b.end())
            fact["buildings"] = {k: int(v) for k, v in
                                 _LEVEL.findall(body[b.start():close if close >= 0 else len(body)])}
        out[int(m.group(1))] = fact
    return out


def read(text: str) -> dict[int, dict]:
    """``{state: {"state_category", "extra_shared_slots", "demilitarized", "buildings"}}``."""
    return sg.text_memo(text, "state_facts", lambda: _read(text))


# --- the game files ---------------------------------------------------------------------------------

_CATEGORY = re.compile(r"(?m)^\s*([A-Za-z0-9_]+)\s*=\s*\{[^{}]*?local_building_slots\s*=\s*(\d+)")
_BUILDING_HEAD = re.compile(r"(?m)^\t([A-Za-z0-9_]+)\s*=\s*\{")
_HELD: dict[int, tuple] = {}


def catalogue(index) -> tuple[dict[str, int], set[str]]:
    """(category -> local_building_slots, the buildings that take a shared slot), once per index."""
    held = _HELD.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    slots: dict[str, int] = {}
    shared: set[str] = set()
    layered = getattr(getattr(index, "playset", None), "layered", None)
    if layered is not None:
        for path in layered("common/state_category"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for name, n in _CATEGORY.findall(text):
                slots[name] = int(n)
        for path in layered("common/buildings"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            heads = list(_BUILDING_HEAD.finditer(text))
            for i, h in enumerate(heads):
                chunk = text[h.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
                if re.search(r"\bshares_slots\s*=\s*yes", chunk):
                    shared.add(h.group(1))
    _HELD[id(index)] = (index, (slots, shared))
    return slots, shared


def describe(fact: dict | None, index=None) -> dict:
    """The state view's ``land`` block."""
    if not fact:
        return {}
    out: dict = {}
    category = fact.get("state_category")
    slots, shared = catalogue(index) if index is not None else ({}, set())
    if category:
        out["category"] = category
        base = slots.get(category)
        extra = int(fact.get("extra_shared_slots") or 0)
        if base is not None:
            used = sum(n for b, n in (fact.get("buildings") or {}).items() if b in shared)
            from .industry_files import max_shared_slots

            cap = max_shared_slots(index)         # #1438: the game's MAX_SHARED_SLOTS
            total = min(base + extra, cap)
            out["building_slots"] = {
                "base": total, "used": used, "free_at_base": max(total - used, 0),
                "note": (f"{base} from the category" + (f" + {extra} added by script" if extra else "")
                         + "; technology and laws can add more, which the save does not keep per state"
                         + f"; never more than {cap} (MAX_SHARED_SLOTS)")}
    if "demilitarized" in fact:
        out["demilitarized_zone"] = fact["demilitarized"] == "yes"
    return {"land": out} if out else {}


def state_view(pic, sid: int, index=None) -> dict:
    """``describe`` for state ``sid`` of the save ``pic`` was read from."""
    world = getattr(pic, "world", None)
    path = getattr(world, "path", None) if world is not None else None
    if path is None:
        return {}
    try:
        facts = read(sg.read_text(path))
    except (OSError, ValueError) as exc:
        return {"land_error": f"{type(exc).__name__}: {exc}"}
    return describe(facts.get(sid), index)


def _name(index, sid: int) -> str:
    from . import world as W

    try:
        return W._state_name(index, sid)
    except Exception:  # noqa: BLE001 - a name is a help
        return f"state {sid}"


def _government(ctx) -> list[str]:
    """The demilitarised zones on the map, for the header the model reads first (D7)."""
    text = ctx.text()
    if not text:
        return []
    zones = sorted(s for s, f in read(text).items() if f.get("demilitarized") == "yes")
    if not zones:
        return []
    names = [f"{_name(ctx.index, s)} ({s})" for s in zones[:12]]
    more = f" and {len(zones) - 12} more" if len(zones) > 12 else ""
    return ["- demilitarised zones on the map (no troops or forts may stand there): "
            + ", ".join(names) + more]


def _register() -> None:
    from . import hooks

    hooks.government(_government)


_register()
