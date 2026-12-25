"""The leak scan: does any text the model reads carry a foreign number fog.show did not give?

Build the tree (or any view) inside ``fog.tagging()``: every number that came out of ``fog.show``
is then wrapped in sentinels. :func:`scan` strips those spans and looks, page by page, for the
true values the save holds about each other country (its division total, factories, template
counts, ships, wings and planes by type, stockpile, manpower, fuel, convoys, technology count),
and for focus ids its civilian intel should hide. Each one found is a hit: a number the model
was given that the game would not show. Values under ``MIN_VALUE`` are left out (a page is full of
small numbers that are not about armies), and so are dates.

On a page about country T (``countries/T.md`` and its parts) every one of T's values is looked
for; on any other page, a value only on a line that names T. ``table`` is the per-field list the
overnight run puts in its evidence: item, intel, what was shown, allowed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import fog

#: Smaller true values are not looked for (dates, small counts and percentages collide).
MIN_VALUE = 10
_DATE = re.compile(r"\d{4}[.-]\d{1,2}[.-]\d{1,2}(?:[.-]\d{1,2})?")
_INT = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?![\w.]*\d)")
_TAG = re.compile(r"\b([A-Z][A-Z0-9]{2})\b")


@dataclass(frozen=True)
class Hit:
    path: str
    tag: str
    item: str
    value: int
    line: str

    def text(self) -> str:
        return f"{self.path}: {self.tag} {self.item}={self.value}: {self.line[:160]}"


def secrets(world, tag: str) -> dict[str, set[int]]:
    """The true values the save has about ``tag`` that intel gates (item -> values)."""
    out: dict[str, set[int]] = {}

    def add(item: str, value) -> None:
        try:
            number = int(round(float(value)))
        except (TypeError, ValueError):
            return
        if number >= MIN_VALUE:
            out.setdefault(item, set()).add(number)

    country = (getattr(world, "countries", None) or {}).get(tag)
    if country is not None:
        divisions = list(getattr(country, "divisions", []) or [])
        add("divisions", len(divisions))
        counts: dict[str, int] = {}
        for d in divisions:
            counts[d.template] = counts.get(d.template, 0) + 1
        for n in counts.values():
            add("template_units", n)
    try:
        for value in world.factories(tag).values():
            add("factories", value)
    except Exception:  # noqa: BLE001 - a world without factories has none to leak
        pass
    full = getattr(world, "full", None)
    fc = (getattr(full, "countries", None) or {}).get(tag) if full is not None else None
    if fc is not None:
        ships: dict[str, int] = {}
        for fleet in fc.fleets or []:
            for name, n in (fleet.get("ships") or {}).items() if isinstance(fleet.get("ships"), dict) else ():
                ships[name] = ships.get(name, 0) + (n or 0)
        add("ships", sum(ships.values()))
        for n in ships.values():
            add("ship_types", n)
        add("task_forces", len(fc.fleets or []))
        add("air_wings", len(fc.air or []))
        planes: dict[str, int] = {}
        for wing in fc.air or []:
            planes[str(wing.get("type"))] = planes.get(str(wing.get("type")), 0) + (wing.get("planes") or 0)
        add("planes", sum(planes.values()))
        for n in planes.values():
            add("wing_types", n)
        for n in list((fc.stockpile or {}).values())[:40]:
            add("stockpile", n)
        econ = fc.economy or {}
        add("manpower", (econ.get("manpower") or {}).get("available"))
        add("fuel", (econ.get("fuel") or {}).get("stock"))
        add("convoys", econ.get("convoys"))
        add("tech_count", (fc.research or {}).get("researched"))
    return out


def focus_secrets(public, tag: str, intel) -> set[str]:
    """Focus ids of ``tag`` its reader's civilian intel hides (current under 70%, taken under 50%).
    An id that is also one of its national spirits is left out: ideas show at any intel, and a
    focus often grants a spirit of the same name (``militarism_focus``)."""
    country = (getattr(public, "countries", None) or {}).get(tag) if public is not None else None
    if country is None:
        return set()
    ideas = set(getattr(country, "ideas", []) or []) | set(getattr(country, "timed", {}) or {})
    out: set[str] = set()
    if country.focus and not fog.allowed("current_focus", intel):
        out.add(country.focus)
    if not fog.allowed("focus_tree", intel):
        out |= set(country.completed or [])
    return {f for f in out if f and len(f) > 6 and f not in ideas}


def _ints(line: str) -> list[int]:
    clean = _DATE.sub(" ", line)
    return [int(m.group(1).replace(",", "")) for m in _INT.finditer(clean)]


def scan(texts: dict[str, str], world, me: str, public=None, ledger: dict | None = None,
         skip_lines: tuple[str, ...] = ("your intel", "intel:")) -> list[Hit]:
    """Every foreign value found outside fog.show's sentinels, in every text."""
    me = me.upper()
    tags = set(getattr(world, "countries", None) or {}) | set(
        (getattr(public, "countries", None) or {}) if public is not None else ())
    tags.discard(me)
    found: dict[str, dict[str, set[int]]] = {t: secrets(world, t) for t in tags}
    found = {t: s for t, s in found.items() if s}
    focus = {t: focus_secrets(public, t, (ledger or {}).get(t)) for t in tags} if public is not None else {}
    hits: list[Hit] = []
    for path, raw in texts.items():
        text = fog.strip_tagged(raw)
        page = re.match(r"countries/([A-Z0-9]{3})(?:-\d+)?\.md$", path)
        page_tag = page.group(1) if page else None
        for line in text.splitlines():
            low = line.strip().lower()
            if not low or any(low.startswith(s) for s in skip_lines):
                continue
            about = set(_TAG.findall(line)) & tags
            if page_tag and page_tag != me:
                about.add(page_tag)
            for tag in about:
                for focus_id in focus.get(tag, ()):
                    if re.search(rf"(?<![\w]){re.escape(focus_id)}(?![\w])", line):
                        hits.append(Hit(path, tag, "focus", 0, line.strip()))
                values = found.get(tag)
                if not values:
                    continue
                numbers = _ints(line)
                for item, secret in values.items():
                    for number in numbers:
                        if number in secret:
                            hits.append(Hit(path, tag, item, number, line.strip()))
    return hits


def table(ledger: dict, me: str, tags: list[str] | None = None) -> str:
    """The owner's item-by-item fog list: per country and item, the intel it uses, the game's
    thresholds, and whether it shows (exact / range / ???) at the ledger's level."""
    rules = fog.rules()
    lines = [f"# Fog table for {me} (00_defines.lua NIntel; fog.status: {fog.status() or 'ok'})", "",
             "country | item | intel kind | ledger % | min | exact from | shown | define (file:line)"]
    for tag in tags or sorted(ledger):
        got = ledger.get(tag)
        for item, rule in sorted(rules.items()):
            value = fog.level(got, rule.kind)
            shown = ("exact" if fog.exact(item, got) else "range" if fog.allowed(item, got)
                     and rule.high is not None else "shown" if fog.allowed(item, got) else "???")
            lines.append(f"{tag} | {item} | {rule.kind} | "
                         f"{'-' if value is None else round(value * 100, 1)} | {rule.low:g} | "
                         f"{'-' if rule.high is None else f'{rule.high:g}'} | {shown} | {rule.line}")
    for item in sorted(fog.NEVER):
        lines.append(f"* | {item} | - | - | - | - | ??? (never from intel) | fog.NEVER")
    return "\n".join(lines) + "\n"


# --- the differential scan: perturb the truth, render again, compare -------------------------------

#: What a render's own length changes, not the truth: sizes in tokens or characters, the size
#: column of the index's file table, "(continued in ...)" and part headers of a split page.
_SIZES = re.compile(r"~?[\d,]+ (?:tokens|characters)|\| ~?[\d,]+$|\(continued in [^)]*\)")


_PART = re.compile(r"^\S+-\d+\.md\*? \|")


def _plain(text: str) -> list[str]:
    lines = (_SIZES.sub("", line).rstrip() for line in fog.strip_tagged(text).splitlines())
    # A split page's later parts listed in the index exist or not by the page's length.
    return [line for line in lines if line and not _PART.match(line)]


def _joined(texts: dict[str, str]) -> dict[str, str]:
    """Split pages (``x.md``, ``x-2.md`` ...) joined back into one text, part headers dropped:
    where a long page splits depends on its length, which a wider range changes."""
    out: dict[str, str] = {}
    parts: dict[str, list[tuple[int, str]]] = {}
    for path, text in texts.items():
        m = re.fullmatch(r"(.+)-(\d+)\.md", path)
        base = f"{m.group(1)}.md" if m and f"{m.group(1)}.md" in texts else path
        number = int(m.group(2)) if m and base != path else 1
        body = text.splitlines()
        if number > 1:
            body = body[3:]
        parts.setdefault(base, []).append((number, "\n".join(body)))
    for base, items in parts.items():
        out[base] = "\n".join(t for _, t in sorted(items))
    return out


def perturb(world, me: str, public=None):
    """Change every other country's true values in place (one more division off the map, +3
    factories of each kind, +11 on each stockpile line, one more task force and air wing,
    +12,345 manpower, +321 fuel, +7 convoys, +3 technologies; +1 division in the public world)
    and return a function that puts them back. A page rendered before and after must read the
    same outside fog.show's sentinels: anything that moved was derived from the truth."""
    from dataclasses import replace

    me = me.upper()
    undo: list = []
    for tag, country in (getattr(world, "countries", None) or {}).items():
        if tag == me:
            continue
        divisions = getattr(country, "divisions", None)
        if divisions:
            extra = replace(divisions[0], id=f"{divisions[0].id}-fog-probe", province=-1)
            divisions.append(extra)
            undo.append(lambda d=divisions, e=extra: d.remove(e))
    original = world.factories

    def factories(tag, _orig=original):
        got = _orig(tag)
        return got if tag == me else {k: v + 3 for k, v in got.items()}

    world.factories = factories
    undo.append(lambda: world.__dict__.pop("factories", None))
    full = getattr(world, "full", None)
    for tag, fc in ((getattr(full, "countries", None) or {}).items() if full is not None else ()):
        if tag == me:
            continue
        before = (dict(fc.stockpile), list(fc.fleets), list(fc.air), dict(fc.economy),
                  dict(fc.research))
        fc.stockpile = {k: v + 11 for k, v in fc.stockpile.items()}
        if fc.fleets:
            fc.fleets = fc.fleets + [dict(fc.fleets[0])]
        if fc.air:
            fc.air = fc.air + [dict(fc.air[0])]
        econ = dict(fc.economy)
        if isinstance(econ.get("manpower"), dict):
            pool = econ["manpower"]
            econ["manpower"] = {**pool, "available": (pool.get("available") or 0) + 12345}
        if isinstance(econ.get("fuel"), dict):
            econ["fuel"] = {**econ["fuel"], "stock": (econ["fuel"].get("stock") or 0) + 321}
        econ["convoys"] = (econ.get("convoys") or 0) + 7
        fc.economy = econ
        if fc.research:
            fc.research = {**fc.research, "researched": (fc.research.get("researched") or 0) + 3}

        def back(fc=fc, before=before):
            fc.stockpile, fc.fleets, fc.air, fc.economy, fc.research = before

        undo.append(back)
    for tag, country in ((getattr(public, "countries", None) or {}).items() if public is not None else ()):
        if tag == me:
            continue
        country.divisions = (country.divisions or 0) + 1
        undo.append(lambda c=country: setattr(c, "divisions", c.divisions - 1))

    def restore() -> None:
        for step in reversed(undo):
            step()

    return restore


def diff(before: dict[str, str], after: dict[str, str]) -> list[Hit]:
    """Lines that differ between two renders once fog.show's spans are removed: each is a
    number (or a word) that followed the truth without passing through fog.show."""
    import difflib

    hits: list[Hit] = []
    before, after = _joined(before), _joined(after)
    for path in sorted(set(before) | set(after)):
        a = _plain(before.get(path, ""))
        b = _plain(after.get(path, ""))
        if a and b and (a[-1].startswith("(index cut") or b[-1].startswith("(index cut")):
            # The index is cut at a character budget; a range one digit wider moves the cut.
            keep = min(len(a), len(b)) - 2
            a, b = a[:keep], b[:keep]
        if a == b:
            continue
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
            if tag == "equal":
                continue
            old = " / ".join(a[i1:i2])[:200]
            new = " / ".join(b[j1:j2])[:200]
            hits.append(Hit(path, "", "moved", 0, f"{old}  ->  {new}"))
    return hits


def reset(observer) -> None:
    """Drop the observer's per-save memos (picture, pockets) so a render after ``perturb`` reads
    the changed world rather than the picture made before it."""
    for name in ("_pic_memo", "_enc_key", "_events_key"):
        if hasattr(observer, name):
            setattr(observer, name, None)
