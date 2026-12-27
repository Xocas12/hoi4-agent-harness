"""Modifiers on states, as a player sees them by hovering a state (#824).

Where a 1.20 text save keeps them, inside each ``states={ <id>={ ... } }`` block:

- ``dynamic_modifier={ modifier={ modifier="X" tag="GER" value={ ... } enabled=yes days=43 } }``:
  ``add_dynamic_modifier`` in state scope. ``tag`` is the effect's ``scope``: the modifier applies
  only for that country (GER_blitzkrieg_modifier_lvl_3 on enemy states). ``days`` is there only
  when it is timed. ``value`` holds the current values of variable-driven lines, one per line of
  the definition (sabotaged_resources 7 of 7); a definition of constants has none, or one stray 0.
- ``modifier={ local_non_core_manpower=0.25 added_modifier={ data=0 ... } }``: what
  ``add_state_modifier`` adds. It has no name and no source.
- ``resistance={ resistance=.. compliance=.. resistance_modifiers={ "resistance_25" } }``: the
  resistance and compliance thresholds reached (common/resistance_compliance_modifiers, each with
  a ``state_modifier`` block), and the occupation numbers.
- ``active_targeted_modifier={ GER={ ... added_modifier={ name="...|1Intel Network" ... } } }``:
  intelligence-network modifiers, keyed by the country they apply to.

The save never says which focus, decision or event added a modifier.

The game files give each dynamic modifier's lines (``common/dynamic_modifiers``) and each
resistance/compliance modifier's ``state_modifier`` (``common/resistance_compliance_modifiers``).
This module reads the save's ``states`` block itself (the save reader is not changed) and keeps
the result per decoded text (savegame.text_memo).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .adapters import savegame as sg

#: State-level blocks that hold modifiers, and the scalar keys kept beside them.
BLOCKS = ("dynamic_modifier", "modifier", "resistance", "active_targeted_modifier")
SCALARS = ("owner", "controller")
#: The resistance block's numbers a player reads on the occupation panel.
OCCUPATION = ("resistance", "resistance_target", "resistance_speed", "compliance",
              "compliance_speed", "occupied_country_tag")
#: The notice every view carries: nothing in the save names a modifier's source.
SOURCE_NOTE = ("the save does not record which focus, decision or event added a modifier; "
               "'applies_to' is the one country a scoped modifier works for")

_TOKEN = re.compile(r'([A-Za-z0-9_^.\-]+)[ \t]*=[ \t]*(?:(\{)|("[^"\n]*"|[^\s{}"]+))'
                    r'|(\{)|(\})|"[^"\n]*"')


@dataclass
class OnState:
    """One modifier a state carries."""
    #: The game's id (``sabotaged_resources``, ``resistance_25``); "" for add_state_modifier.
    id: str
    #: dynamic | state_modifier | resistance | compliance | intel_network
    kind: str
    #: dynamic: the save's current values, in the definition's line order.
    values: list[float] = field(default_factory=list)
    #: The effects the save itself writes (add_state_modifier, intel networks).
    effects: dict[str, float] = field(default_factory=dict)
    days: int | None = None
    #: The country a scoped modifier applies to (the ``tag``/``scope``), or None for everyone.
    applies_to: str | None = None
    #: A name the save gives (intel networks).
    name: str = ""
    enabled: bool = True


@dataclass
class StateMods:
    state: int
    owner: str | None = None
    controller: str | None = None
    modifiers: list[OnState] = field(default_factory=list)
    occupation: dict = field(default_factory=dict)


def _num(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _list(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _effects(block: dict) -> dict[str, float]:
    return {k: v for k, raw in block.items() if not isinstance(raw, (dict, list))
            and k not in ("data", "name") and (v := _num(raw)) is not None}


def _save_name(raw) -> str:
    """``\x13operative_mission_icons_small|1\x13Enemy Intel Network`` -> ``Enemy Intel Network``
    (an icon reference between 0x13 bytes, then the text)."""
    text = str(raw or "")
    if "|" in text:
        text = text.split("|", 1)[1]
        text = re.sub(r"^\d+", "", text)
    return re.sub(r"[\x00-\x1f]", "", text).strip()


def _states_span(text: str, spans: dict | None) -> tuple[int, int] | None:
    """Where ``states={`` starts: from ``spans`` when the caller has them, else by the save's
    layout (column 0), and only then by indexing the whole text (seconds on a 1942 save)."""
    if spans is None:
        at = text.find("\nstates={")
        if at >= 0:
            return at + 1, len(text)        # scan() stops at the container's closing brace
        if text.startswith("states={"):
            return 0, len(text)
        spans = sg.top_level_spans(text)
    found = spans.get("states") or []
    return found[0] if found else None


_LAYOUT = re.compile(r'\n\t(\d+)=\{|\n\t\t(' + "|".join(BLOCKS) + r')=\{'
                     r'|\n\t\t(' + "|".join(SCALARS) + r')="?([A-Za-z0-9_]+)')


def _scan_layout(text: str, start: int) -> dict[int, dict] | None:
    """``scan`` by the layout a real save writes (a state at one tab, its keys at two), each
    block's end found by counting braces: a few dozen milliseconds where the token pass takes a
    third of a second on a 1942 save. None when the text is not laid out that way."""
    open_at = text.find("{", start)
    if open_at < 0:
        return None
    end = sg.matching_brace(text, open_at)
    out: dict[int, dict] = {}
    state: dict | None = None
    for m in _LAYOUT.finditer(text, open_at, end):
        sid, block, scalar, value = m.groups()
        if sid is not None:
            state = out.setdefault(int(sid), {})
        elif state is None:
            continue
        elif block is not None:
            brace = m.end() - 1
            if text.startswith("\n\t\t}", brace + 1):
                continue                    # an empty block (every state has resistance={ })
            state.setdefault(block, []).append((m.start() + 3, sg.matching_brace(text, brace)))
        else:
            state[scalar] = value
    return out or None


def scan(text: str, start: int = 0, end: int | None = None) -> dict[int, dict]:
    """``{state id: {key: value or (block start, block end)}}`` for the keys in BLOCKS and SCALARS
    of every state between ``start`` and ``end`` (the ``states={...}`` entry, or a bare text that
    is only that entry). One pass over the tokens; nothing outside those keys is parsed."""
    end = len(text) if end is None else end
    out: dict[int, dict] = {}
    depth = 0
    state: dict | None = None
    opened: tuple[str, int] | None = None   # a wanted block open at depth 2: (key, its start)
    base = None                             # the depth of the states container's inside
    for m in _TOKEN.finditer(text, start, end):
        key, brace, value, bare_open, close = m.groups()
        if brace or bare_open:
            depth += 1
            if key == "states" and base is None:
                base = depth
            elif base is not None and depth == base + 1 and key and key.isdigit():
                state = out.setdefault(int(key), {})
            elif (state is not None and base is not None and depth == base + 2 and key in BLOCKS
                  and opened is None):
                opened = (key, m.start())
            continue
        if close:
            if opened is not None and base is not None and depth == base + 2:
                state.setdefault(opened[0], []).append((opened[1], m.end()))
                opened = None
            depth -= 1
            if base is not None and depth < base:
                break
            if base is not None and depth == base:
                state = None
            continue
        if (key and value and state is not None and base is not None and depth == base + 1
                and key in SCALARS):
            state[key] = value.strip('"')
    return out


def _parse(text: str, spans: list[tuple[int, int]], key: str) -> list[dict]:
    got = []
    for a, b in spans:
        block = sg.parse_clausewitz(text[a:b]).get(key)
        got += [x for x in _list(block) if isinstance(x, dict)]
    return got


def _read(text: str, spans: dict | None) -> dict[int, StateMods]:
    span = _states_span(text, spans)
    if span is None:
        return {}
    out: dict[int, StateMods] = {}
    raw_states = _scan_layout(text, span[0]) if text.startswith("states={", span[0]) else None
    if raw_states is None:
        raw_states = scan(text, span[0], span[1])
    for sid, raw in raw_states.items():
        sm = StateMods(sid, raw.get("owner"), raw.get("controller"))
        for block in _parse(text, raw.get("dynamic_modifier", []), "dynamic_modifier"):
            for one in _list(block.get("modifier")):
                if not isinstance(one, dict) or not one.get("modifier"):
                    continue
                values = one.get("value") or {}
                items = values.get("_items", []) if isinstance(values, dict) else []
                days = _num(one.get("days"))
                sm.modifiers.append(OnState(
                    str(one["modifier"]), "dynamic",
                    values=[v for v in (_num(x) for x in items) if v is not None],
                    days=int(days) if days is not None else None,
                    applies_to=one.get("tag") or None,
                    enabled=one.get("enabled", "yes") != "no"))
        for block in _parse(text, raw.get("modifier", []), "modifier"):
            effects = _effects(block)
            if effects:
                sm.modifiers.append(OnState("", "state_modifier", effects=effects))
        for block in _parse(text, raw.get("resistance", []), "resistance"):
            sm.occupation = {k: block[k] for k in OCCUPATION if k in block}
            for kind in ("resistance", "compliance"):
                for ident in _list((block.get(f"{kind}_modifiers") or {}).get("_items")):
                    sm.modifiers.append(OnState(str(ident), kind))
        for block in _parse(text, raw.get("active_targeted_modifier", []),
                            "active_targeted_modifier"):
            for tag, per in block.items():
                if not isinstance(per, dict):
                    continue
                if not per.get("added_modifier") and _effects(per):
                    sm.modifiers.append(OnState("intel_network", "intel_network",
                                                effects=_effects(per), applies_to=tag))
                for added in _list(per.get("added_modifier")):
                    if isinstance(added, dict):
                        name = _save_name(added.get("name"))
                        sm.modifiers.append(OnState(name or "intel_network", "intel_network",
                                                    effects=_effects(added), applies_to=tag,
                                                    name=name))
        if sm.modifiers or sm.occupation:
            out[sid] = sm
    return out


def read(text: str, spans: dict | None = None) -> dict[int, StateMods]:
    """Every state that carries a modifier or an occupation reading, once per decoded text."""
    return sg.text_memo(text, "state_modifiers", lambda: _read(text, spans))


# ---- the game's definitions -------------------------------------------------------------------

@dataclass
class Definition:
    id: str
    #: dynamic | resistance | compliance (from ``type``)
    kind: str
    #: ``(key, value as written)`` in order; a value may name a script variable.
    lines: tuple[tuple[str, str], ...]


def _definitions(index) -> dict[str, Definition]:
    from .event_steer import _Doc
    from .spirits import NOT_MODIFIERS, _children, _top_lines

    out: dict[str, Definition] = {}
    layered = getattr(getattr(index, "playset", None), "layered", None)
    if layered is None:
        return out
    for path in layered("common/dynamic_modifiers"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for ident, a, b in _children(doc, -1, len(text)):
            lines = tuple((k, v) for k, v in _top_lines(text[a + 1:b]) if k not in NOT_MODIFIERS)
            out[ident] = Definition(ident, "dynamic", lines)
    for path in layered("common/resistance_compliance_modifiers"):
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            doc = _Doc(text, strict=False)
        except (OSError, ValueError):
            continue
        for ident, a, b in _children(doc, -1, len(text)):
            kind = "compliance" if "compliance" in (doc.value(a + 1, b, "type") or "") else "resistance"
            lines: tuple = ()
            for x, y in doc.blocks(a + 1, b, "state_modifier"):
                lines += tuple(_top_lines(text[x + 1:y]))
            out[ident] = Definition(ident, kind, lines)
    return out


_CATALOGUES: dict[int, tuple] = {}


def definitions(index) -> dict[str, Definition]:
    """The playset's state-relevant modifier definitions, read once per index."""
    held = _CATALOGUES.get(id(index))
    if held is None or held[0] is not index:
        held = (index, _definitions(index))
        _CATALOGUES[id(index)] = held
    return held[1]


def _names(index, ids: set[str]) -> dict[str, str]:
    """English names, one ``$ref$`` deep (GER_blitzkrieg_modifier_lvl_3 is
    ``"$GER_blitzkrieg_modifier$"``)."""
    if index is None or not ids or getattr(index, "playset", None) is None:
        return {}
    from .loctext import strip_codes
    from .pathchoice import _localisation

    try:
        found = _localisation(index, ids)
        refs = {r for v in found.values() for r in re.findall(r"\$([A-Za-z0-9_.]+)\$", v)}
        more = _localisation(index, refs) if refs else {}
    except Exception:  # noqa: BLE001 - a name is a help; the id stands in
        return {}
    out = {}
    for k, v in found.items():
        v = re.sub(r"\$([A-Za-z0-9_.]+)\$", lambda m: more.get(m.group(1), ""), v)
        v = " ".join(strip_codes(v).replace("\\n", " ").split())
        if v:
            out[k] = v
    return out


def _fmt(value: float) -> str:
    return f"{value:g}"


def effects_text(mod: OnState, defs: dict[str, Definition]) -> str:
    """What the modifier does, with the values it has now."""
    if mod.effects:
        return ", ".join(f"{k} = {_fmt(v)}" for k, v in mod.effects.items())
    found = defs.get(mod.id)
    if found is None:
        return "(no definition in the playset)"
    lines = list(found.lines)
    if not lines:
        return "(no effects of its own)"
    variable = any(_num(v) is None and v not in ("yes", "no") for _k, v in lines)
    if mod.values and variable and len(mod.values) == len(lines):
        now = [(k, v) for (k, _w), v in zip(lines, mod.values, strict=True) if v]
        return ("now: " + ", ".join(f"{k} = {_fmt(v)}" for k, v in now)) if now else \
            "now: every line at 0"
    return ", ".join(f"{k} = {w}" if _num(w) is not None or w in ("yes", "no")
                     else f"{k} = (script variable {w})" for k, w in lines)


def visible(sm: StateMods, me: str) -> list[OnState]:
    """What ``me`` sees hovering the state: every dynamic and scripted modifier on any state;
    resistance and compliance modifiers on states it owns or controls; intelligence-network
    modifiers that apply to it."""
    mine = me in (sm.owner, sm.controller)
    out = []
    for mod in sm.modifiers:
        if mod.kind in ("resistance", "compliance") and not mine:
            continue
        if mod.kind == "intel_network" and mod.applies_to != me:
            continue
        out.append(mod)
    return out


def describe(sm: StateMods | None, me: str, index=None) -> dict:
    """The state view's ``modifiers`` (and ``occupation`` on states ``me`` owns or controls)."""
    if sm is None:
        return {"modifiers": [], "modifiers_note": "no modifiers on this state in the last save"}
    defs = definitions(index) if index is not None else {}
    mods = visible(sm, me)
    names = _names(index, {m.id for m in mods if m.id and m.kind != "intel_network"})
    rows = []
    for mod in mods:
        if mod.kind == "state_modifier":
            name = "State modifier (added by a script, unnamed)"
        else:
            name = mod.name or names.get(mod.id) or mod.id
        row = {"name": name, "id": mod.id or None, "kind": mod.kind,
               "effects": effects_text(mod, defs)}
        if row["id"] is None or mod.kind == "intel_network":
            row.pop("id")
        if mod.days is not None:
            row["days_left"] = mod.days
        if mod.applies_to and mod.kind != "intel_network":
            row["applies_to"] = "you" if mod.applies_to == me else mod.applies_to
        if not mod.enabled:
            row["enabled"] = False
        rows.append(row)
    out: dict = {"modifiers": rows, "modifiers_note": SOURCE_NOTE}
    if sm.occupation and me in (sm.owner, sm.controller):
        out["occupation"] = dict(sm.occupation)
    return out


def state_view(pic, sid: int, index=None) -> dict:
    """``describe`` for state ``sid`` of the save ``pic`` was read from."""
    world = getattr(pic, "world", None)
    path = getattr(world, "path", None) if world is not None else None
    if path is None:
        return {}
    try:
        mods = read(sg.read_text(path))
    except (OSError, ValueError) as exc:
        return {"modifiers_error": f"{type(exc).__name__}: {exc}"}
    return describe(mods.get(sid), pic.me, index)


# ---- the brief's line -------------------------------------------------------------------------

def signature(mods: dict[int, StateMods], me: str, states) -> dict[int, dict[str, str]]:
    """``{state: {key: label}}`` of what ``me`` sees on each of ``states``; the key ignores the
    days left, so a timer counting down is not a change."""
    out: dict[int, dict[str, str]] = {}
    for sid in states:
        sm = mods.get(sid)
        seen: dict[str, str] = {}
        if sm is not None:
            for mod in visible(sm, me):
                key = f"{mod.kind}:{mod.id}:{mod.applies_to or ''}"
                if mod.kind == "state_modifier":
                    key += ":" + ",".join(sorted(mod.effects))
                seen[key] = mod.id or mod.kind
        out[sid] = seen
    return out


def changes(before: dict[int, dict[str, str]], now: dict[int, dict[str, str]]) -> list[tuple]:
    """``(state, "gained" | "lost", modifier id)`` for every state in both readings."""
    out = []
    for sid in sorted(set(before) & set(now)):
        for key in sorted(set(now[sid]) - set(before[sid])):
            out.append((sid, "gained", now[sid][key]))
        for key in sorted(set(before[sid]) - set(now[sid])):
            out.append((sid, "lost", before[sid][key]))
    return out


def brief_lines(found: list[tuple], state_name, index=None, limit: int = 8) -> list[str]:
    if not found:
        return []
    names = _names(index, {ident for _s, _w, ident in found})
    parts = [f"{state_name(sid)} ({sid}) {what} {names.get(ident) or ident}"
             + (f" ({ident})" if names.get(ident) else "")
             for sid, what, ident in found[:limit]]
    more = f"; and {len(found) - limit} more" if len(found) > limit else ""
    return ["  State modifiers since the previous save (your states and the states across your "
            "borders; view=state id=<n> for effects): " + "; ".join(parts) + more]
