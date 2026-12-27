"""Production lines no division template uses: the alert strip's "No Template" (A11).

A human sees ``production_no_template`` ("You are producing Equipment that you have no Division
Template for") whenever a military line makes land equipment that none of their division
templates needs. The harness reads the same from the save: the country's ``military_lines``
(their ``equipment_variant_index`` resolved to the equipment type in ``equipments``), its division
templates' battalions and companies, and the game files: each land sub-unit's ``need``
(``common/units``) and each equipment type's ``archetype`` (``common/units/equipment``).

Only land equipment counts: an archetype that some land sub-unit (one with a ``combat_width``)
needs. Ships, planes, convoys and trains are never in a template and never raise the alert. A
design (a tank or a ship variant) counts under its chassis' archetype, so a tank destroyer made
on a chassis a tank template also uses is not flagged: the reading may miss, it does not cry
wolf.

Delivered as a header line (hooks.government) in every prompt, from the newest save: up to a
month old on the rig's monthly autosave, so the row stays partial.
"""

from __future__ import annotations

import re

from .adapters import savegame as sg

# --- the game files ---------------------------------------------------------------------------

_COMMENT = re.compile(r"#[^\n]*")
_NEED = re.compile(r"\bneed\s*=\s*\{([^{}]*)\}")
_KEY = re.compile(r"([A-Za-z0-9_]+)\s*=")
_ARCHETYPE = re.compile(r"\barchetype\s*=\s*([A-Za-z0-9_]+)")
_IS_ARCHETYPE = re.compile(r"\bis_archetype\s*=\s*yes")
_HELD: dict[int, tuple] = {}


def children(text: str, outer: str) -> list[tuple[str, str]]:
    """``(name, body)`` of each ``name = { ... }`` directly inside every ``outer = { ... }`` of a
    game file, comments removed."""
    text = _COMMENT.sub("", text)
    out: list[tuple[str, str]] = []
    for head in re.finditer(r"\b" + re.escape(outer) + r"\s*=\s*\{", text):
        i, depth, name_start = head.end(), 1, None
        while i < len(text) and depth > 0:
            c = text[i]
            if c == "{":
                if depth == 1:
                    m = re.search(r"([A-Za-z0-9_]+)\s*=\s*$", text[max(0, i - 200):i])
                    name_start = (m.group(1) if m else None, i + 1)
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 1 and name_start is not None:
                    if name_start[0]:
                        out.append((name_start[0], text[name_start[1]:i]))
                    name_start = None
            i += 1
    return out


def catalogue(index) -> tuple[dict[str, set[str]], dict[str, str], set[str]]:
    """(land sub-unit -> archetypes it needs, equipment type -> archetype, the archetypes any land
    sub-unit needs), once per index."""
    held = _HELD.get(id(index))
    if held is not None and held[0] is index:
        return held[1]
    needs: dict[str, set[str]] = {}
    archetype: dict[str, str] = {}
    layered = getattr(getattr(index, "playset", None), "layered", None)
    if layered is not None:
        for path in layered("common/units"):
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            if "/equipment" in path.as_posix().rsplit("/common/units", 1)[-1]:
                for name, body in children(text, "equipments"):
                    if _IS_ARCHETYPE.search(body):
                        archetype[name] = name
                    else:
                        m = _ARCHETYPE.search(body)
                        if m:
                            archetype[name] = m.group(1)
                continue
            for name, body in children(text, "sub_units"):
                if "combat_width" not in body:
                    continue                       # planes and ships: never in a division
                want: set[str] = set()
                for block in _NEED.findall(body):
                    want.update(_KEY.findall(block))
                needs[name] = want
    land = set().union(*needs.values()) if needs else set()
    _HELD[id(index)] = (index, (needs, archetype, land))
    return needs, archetype, land


# --- the save ---------------------------------------------------------------------------------

_TEMPLATE_UNIT = re.compile(r"(?m)^\t\t\t([a-z_0-9]+)=\{ x=")


def _templates(text: str, tag: str) -> set[str]:
    """The sub-unit types in ``tag``'s division templates (battalions and support companies)."""
    start = re.search(r"(?m)^division_templates=\{", text)
    if not start:
        return set()
    end = re.search(r"(?m)^[a-z_]+=", text[start.end():])
    block = text[start.end():start.end() + end.start()] if end else text[start.end():]
    units: set[str] = set()
    for chunk in block.split("\n\tdivision_template={")[1:]:
        if f'\n\t\tcountry="{tag}"' in chunk:
            units.update(_TEMPLATE_UNIT.findall(chunk))
    return units


_VARIANT = re.compile(r"(?m)^\t\t\t\tequipment_variant_index=\{ id=(\d+) type=(\d+) \}")
_FACTORIES = [(k, re.compile(rf"(?m)^\t\t\t\t{k}=(\d+)\s*$"))
              for k in ("requested_factories", "active_factories", "queued_factories")]


def _span(text: str, head: str, start: int, end: int, close: str) -> tuple[int, int] | None:
    m = re.compile(head, re.M).search(text, start, end)
    if not m:
        return None
    c = re.compile(close, re.M).search(text, m.end(), end)
    return m.end(), (c.start() if c else end)


def _lines(text: str, tag: str) -> list[tuple[str, int]]:
    """``(equipment type, factories)`` of ``tag``'s military lines, by a line scan of the
    country's ``production`` block (a parse of the whole country block takes seconds)."""
    start = re.search(r"(?m)^countries=\{", text)
    # the countries block has column-0 braces inside it, so its end is not looked for: the
    # country is the first one-tab ``TAG={`` after its start
    country = start and _span(text, rf"^\t{re.escape(tag)}=\{{", start.end(), len(text), r"^\t\}")
    production = country and _span(text, r"^\t\tproduction=\{", *country, r"^\t\t\}")
    if not production:
        return []
    block = text[production[0]:production[1]]
    names = sg._equipment_names_fast(text, typed=True) or {}
    out: list[tuple[str, int]] = []
    for chunk in re.split(r"(?m)^\t\t\tmilitary_lines=\{", block)[1:]:
        chunk = re.split(r"(?m)^\t\t\t\}", chunk, maxsplit=1)[0]
        v = _VARIANT.search(chunk)
        kind = sg._resolve(names, {"id": v.group(1), "type": v.group(2)}) if v else None
        if not kind:
            continue
        factories = 0
        for _k, rx in _FACTORIES:
            f = rx.search(chunk)
            if f:
                factories = int(f.group(1))
                break
        out.append((kind, factories))
    return out


def read(text: str, tag: str) -> tuple[list[tuple[str, int]], set[str]]:
    return sg.text_memo(text, ("production_templates", tag),
                        lambda: (_lines(text, tag), _templates(text, tag)))


def orphans(text: str, tag: str, index) -> list[tuple[str, str, int]]:
    """``(equipment type, archetype, factories)`` of each line no template of ``tag`` uses."""
    needs, archetype, land = catalogue(index)
    if not needs or not archetype:
        return []
    lines, units = read(text, tag)
    used = set().union(*(needs.get(u, set()) for u in units)) if units else set()
    out = []
    for kind, factories in lines:
        arch = archetype.get(kind)
        if arch is None or arch not in land or arch in used:
            continue
        out.append((kind, arch, factories))
    return out


def _government(ctx) -> list[str]:
    """The header line: what a human reads on the alert strip's "No Template"."""
    text = ctx.text()
    tag = (getattr(ctx, "tag", "") or "").upper()
    if not text or not tag or ctx.index is None:
        return []
    found = orphans(text, tag, ctx.index)
    if not found:
        return []
    parts = [f"{kind} ({arch}, {n} factories)" for kind, arch, n in found]
    return ["- alert strip, No Template: you are producing equipment that none of your division "
            "templates uses: " + ", ".join(parts)
            + " (design a template that uses it, or move the factories)"]


def _register() -> None:
    from . import hooks

    hooks.government(_government)


_register()
