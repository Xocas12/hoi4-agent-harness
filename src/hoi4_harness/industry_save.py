"""The industry screens' facts for one country, read from a text save.

What a player of the country sees on its construction, production, trade and MIO screens is in
the save in a handful of places (checked against a 1.20 autosave of 1939, 12-16):

* ``countries/<TAG>/production``: ``military_lines`` and ``naval_lines`` (``equipment_variant_index``
  names the design, ``active_factories``, ``factory_efficiencies`` one number per factory,
  ``speed`` the line's IC a day, ``cost`` one unit's IC, ``resources`` with ``need`` the shortfall,
  ``industrial_manufacturer`` the MIO), ``general_lines/building`` the construction queue
  (``building/template``, ``building/location``: a state id, or a province id for a province
  building; ``produced`` of ``cost``, ``active_factories``, ``amount`` levels), ``equipments`` the
  stockpile by design, ``production_licenses`` (``owned_license``: ``giver``, ``equipment``),
  ``industrial_organisations`` the MIOs (``funds``, ``size``, ``points``, ``unlocked/trait``,
  ``allowed_policies``) and ``policies`` (each policy's political-power ``cost`` and ``cooldown``);
* ``countries/<TAG>/resources``: ``produced``, ``imported``, ``exported``, and one ``origin`` per
  producing state (its ``resources`` after modifiers);
* ``countries/<TAG>/technology/technologies``: what is researched;
* top-level ``equipments``: every design by id (its equipment type and ``name``);
* top-level ``states``: ``owner``, ``controller`` (only when it differs), ``state_category``,
  ``extra_shared_slots``, ``buildings/<type>/level``; top-level ``provinces``: province buildings.

Only the blocks named here are parsed (a 70 MB save is located by a few regex searches, then
small parts are read), and the result is cached by the save's path, size and time.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import hooks

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[{}]|[<>]=?|=|[^\s{}="<>]+')
_BRACE = re.compile(r'"(?:[^"\\]|\\.)*"|[{}]')
#: The first line of an entry of a container at the save's root: one tab, its key, its ``{``.
_ENTRY = re.compile(r'\t([^\s{}="<>]+)=\{')
_BLANK = re.compile(r"\s*")

#: A parsed block: ``(key, value)`` pairs in file order (a bare value has key None), so repeated
#: keys (``military_lines``) are all kept.
Node = list


def parse(text: str, start: int = 0, end: int | None = None) -> Node:
    """The block body ``text[start:end]`` as a Node."""
    end = len(text) if end is None else end
    stack: list[Node] = [[]]
    pending: str | None = None
    tokens = _TOKEN.findall(text, start, end)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if tok == "{":
            child: Node = []
            stack[-1].append((pending, child))
            stack.append(child)
            pending = None
        elif tok == "}":
            if len(stack) > 1:
                stack.pop()
            pending = None
        elif tok in ("=", "<", ">", "<=", ">="):
            continue
        elif i < len(tokens) and tokens[i] == "=" and pending is None:
            pending = tok.strip('"')
        else:
            if pending is None:
                stack[-1].append((None, tok.strip('"')))
            else:
                stack[-1].append((pending, tok.strip('"')))
            pending = None
    return stack[0]


def get(node, key: str, default=None):
    if not isinstance(node, list):
        return default
    for k, v in node:
        if k == key:
            return v
    return default


def every(node, key: str) -> list:
    return [v for k, v in node if k == key] if isinstance(node, list) else []


def num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ref(value) -> str | None:
    """``{ id=5468 type=70 }`` -> ``"5468"``."""
    got = get(value, "id")
    return str(got) if got is not None and not isinstance(got, list) else None


def bare(node) -> list[str]:
    return [v for k, v in node if k is None and isinstance(v, str)] if isinstance(node, list) else []


def numbers(node) -> dict[str, float]:
    """``{ steel=8 oil=4 }`` -> ``{"steel": 8.0, "oil": 4.0}``."""
    return {k: num(v) for k, v in node if k and isinstance(v, str)} if isinstance(node, list) else {}


def close(text: str, open_at: int) -> int:
    """The index of the brace closing the one at ``open_at`` (the end of the text if none)."""
    from .adapters import savegame as sg

    known = sg.brace_close(text, open_at)        # #637: the save's brace index, when it has one
    if known is not None:
        return known
    depth = 0
    for m in _BRACE.finditer(text, open_at):
        tok = m.group()
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth -= 1
            if depth == 0:
                return m.start()
    return len(text)


def entries(text: str, block: tuple[int, int]) -> list[tuple[str, int, int]] | None:
    """The entries of a container at the save's root (``block``: where its two braces are), in
    file order: ``(key, where its { is, where its } is)``. ``parse`` of the block is these and
    nothing else, each as ``(key, parse of its body)``, so a reader that wants a few of them, or
    that has read an entry with this very text before, need not parse the rest: ``equipments``,
    ``states`` and ``provinces`` are 15 MB of a 1941 save, and parsing the three whole was a
    second of every save's read.

    None when that cannot be said for certain: the text has no index of its braces
    (adapters.saveindex), or the block holds anything besides such entries and the white space
    between them (a bare value, ``key=value``, a key in quotes, an entry that does not start its
    line). The caller then parses the block whole, as before."""
    from .adapters import savegame as sg

    open_at, close_at = block
    found = sg.line_matches(text, _ENTRY, "\t", open_at + 1, close_at)
    if found is None:
        return None
    ends = sg.brace_closes(text, [m.end() - 1 for m in found])
    if ends is None:
        return None
    out: list[tuple[str, int, int]] = []
    at = open_at + 1
    for m, end in zip(found, ends, strict=True):
        if m.start() < at:
            continue                         # a line one tab in, inside the entry before it
        if end >= close_at or _BLANK.fullmatch(text, at, m.start()) is None:
            return None
        out.append((m.group(1), m.end() - 1, end))
        at = end + 1
    return out if _BLANK.fullmatch(text, at, close_at) is not None else None


def find(text: str, key: str, indent: int, start: int = 0, end: int | None = None) -> tuple[int, int] | None:
    """``key={`` at the start of a line with ``indent`` tabs, in ``[start, end)``: (open, close)."""
    from .adapters import savegame as sg

    opener = rf"\t{{{indent}}}{re.escape(key)}=\{{"
    pattern = re.compile("(?m)^" + opener)
    if key and key[0] not in " \t":
        # #637: only the lines with this indentation are tried, when the save has a line index
        m = sg.line_search(text, re.compile(opener), pattern, start, end, indent="\t" * indent)
    else:
        m = pattern.search(text, start, len(text) if end is None else end)
    if m is None:
        return None
    brace = m.end() - 1
    return brace, close(text, brace)


@dataclass
class Industry:
    tag: str
    date: str = ""
    #: countries/<TAG>/production, parsed (None when the country is not in the save).
    production: Node | None = None
    #: countries/<TAG>/resources: produced/imported/exported totals, and by state.
    produced: dict[str, float] = field(default_factory=dict)
    imported: dict[str, float] = field(default_factory=dict)
    exported: dict[str, float] = field(default_factory=dict)
    state_resources: dict[str, dict[str, float]] = field(default_factory=dict)
    technologies: set[str] = field(default_factory=set)
    #: design id -> (equipment type, design name or "", creator tag).
    designs: dict[str, tuple[str, str, str]] = field(default_factory=dict)
    #: state id -> parsed state, for the states the country owns or controls.
    states: dict[str, Node] = field(default_factory=dict)
    #: province id -> {building: level}, for every province with a building.
    province_buildings: dict[str, dict[str, int]] = field(default_factory=dict)
    #: licences other countries hold from this one: (holder, design ids).
    licences_given: list[tuple[str, list[str]]] = field(default_factory=list)
    #: licences of ours another country holds without lending the civilian factories they need:
    #: (holder, lent, needed), the alert strip's Not Paid Licenses (#1143, row A12).
    licences_unpaid: list[tuple[str, float, float]] = field(default_factory=list)

    def design(self, ident: str | None) -> str:
        if not ident or ident not in self.designs:
            return f"design #{ident}" if ident else "?"
        kind, name, creator = self.designs[ident]
        name = f"{kind} '{name}'" if name else kind
        return name if creator in ("", self.tag) else f"{name} by {creator}"


#: (save (hooks.save_stamp), tag) -> the country's industry in it, for hooks.SAVES_KEPT saves.
_CACHE: dict[tuple, Industry] = hooks.per_save({}, lambda key: key[0])
_DATE = re.compile(r'(?m)^date="?([0-9.]+)')
_COUNTRIES_LINE = re.compile(r"(?m)^countries=\{")
_COUNTRIES_BODY = re.compile(r"countries=\{")
#: What an entry of ``equipments`` and of ``provinces`` read as, by the entry's own text: those
#: of the save read last. A design does not change once it is made and a province's buildings
#: seldom do, so the next save's read parses the entries that are new. Each read puts in a
#: dict of its own; none is changed once it is here.
_SEEN: dict[str, dict] = {"designs": {}, "buildings": {}}
_UNSEEN = object()


def _design(body) -> tuple[str, str, str] | None:
    ident = ref(get(body, "id"))
    if not ident:
        return None
    return ident, str(get(body, "name", "") or ""), str(get(body, "creator", "") or "")


def _designs(text: str, block: tuple[int, int], out: Industry) -> None:
    spans = entries(text, block)
    if spans is None:
        for kind, body in parse(text, block[0] + 1, block[1]):
            if isinstance(body, list) and (found := _design(body)):
                out.designs[found[0]] = (kind or "", found[1], found[2])
        return
    seen, now = _SEEN["designs"], {}
    for kind, brace, end in spans:
        body = text[brace:end + 1]
        found = seen.get(body, _UNSEEN)
        if found is _UNSEEN:
            found = _design(parse(text, brace + 1, end))
        now[body] = found
        if found:
            out.designs[found[0]] = (kind, found[1], found[2])
    _SEEN["designs"] = now


def _states(text: str, block: tuple[int, int], tag: str, out: Industry) -> None:
    # A value that is a block reads as a list and is compared as its text, "[...]": a tag
    # with a bracket in it could be one, so only a tag without is looked for in the text.
    spans = entries(text, block) if "[" not in tag else None
    if spans is None:
        states = parse(text, block[0] + 1, block[1])
    else:
        # the state of an owner or a controller names it: the others are not parsed
        states = [(ident, parse(text, brace + 1, end)) for ident, brace, end in spans
                  if text.find(tag, brace, end) >= 0]
    for ident, body in states:
        if not isinstance(body, list):
            continue
        owner = str(get(body, "owner", ""))
        controller = str(get(body, "controller", "") or owner)
        if tag in (owner, controller):
            out.states[str(ident)] = body


def _levels(body) -> dict:
    buildings = get(body, "buildings")
    if not isinstance(buildings, list):
        return {}
    return {k: int(num(get(v, "level"))) for k, v in buildings if isinstance(v, list)}


def _buildings(text: str, block: tuple[int, int], out: Industry) -> None:
    spans = entries(text, block)
    if spans is None:
        for ident, body in parse(text, block[0] + 1, block[1]):
            if levels := _levels(body):
                out.province_buildings[str(ident)] = levels
        return
    seen, now = _SEEN["buildings"], {}
    for ident, brace, end in spans:
        if text.find("buildings", brace, end) < 0:
            continue                         # no key of that name: nothing to read
        body = text[brace:end + 1]
        levels = seen.get(body)
        if levels is None:
            levels = _levels(parse(text, brace + 1, end))
        now[body] = levels
        if levels:
            out.province_buildings[ident] = dict(levels)
    _SEEN["buildings"] = now


def read(text: str, tag: str, key: tuple | None = None) -> Industry:
    """The industry facts of ``tag`` in a save's text; ``key`` caches them (path, size, mtime)."""
    tag = tag.upper()
    held = _CACHE.get((key, tag)) if key is not None else None
    if held is not None:
        return held
    out = Industry(tag)
    if m := _DATE.search(text, 0, 4000):
        out.date = m.group(1)
    # The countries block is most of the save: its end is never looked for (7 s to match its
    # braces), only the country's own block after its start.
    from .adapters import savegame as sg

    countries = sg.line_search(text, _COUNTRIES_BODY, _COUNTRIES_LINE)
    if countries is not None:
        own = find(text, tag, 1, countries.end())
        if own is not None:
            _country(text, own, out)
    equipments = find(text, "equipments", 0)
    if equipments is not None:
        _designs(text, equipments, out)
    states = find(text, "states", 0)
    if states is not None:
        _states(text, states, tag, out)
    provinces = find(text, "provinces", 0)
    if provinces is not None:
        _buildings(text, provinces, out)
    pos = text.find("owned_license={")
    while pos >= 0:
        end = close(text, pos + len("owned_license="))
        body = parse(text, pos + len("owned_license={"), end)
        if str(get(body, "giver", "")) == tag:
            out.licences_given.append((str(get(body, "owner", "?")),
                                       [r for r in (ref(v) for v in every(body, "equipment")) if r]))
            lent, needed = num(get(body, "lended_cic", 0)), num(get(body, "required_cic", 0))
            if lent < needed:
                out.licences_unpaid.append((str(get(body, "owner", "?")), lent, needed))
        pos = text.find("owned_license={", end)
    if key is not None:
        # the save the watch holds and the one written after it, not one save at a time (#905)
        hooks.make_room(_CACHE, key, lambda k: k[0])
        _CACHE[(key, tag)] = out
    return out


def _country(text: str, span: tuple[int, int], out: Industry) -> None:
    production = find(text, "production", 2, span[0], span[1])
    if production is not None:
        out.production = parse(text, production[0] + 1, production[1])
    resources = find(text, "resources", 2, span[0], span[1])
    if resources is not None:
        node = parse(text, resources[0] + 1, resources[1])
        out.produced = numbers(get(node, "produced"))
        out.imported = numbers(get(node, "imported"))
        out.exported = numbers(get(node, "exported"))
        for origin in every(node, "origin"):
            state = str(get(origin, "state", ""))
            if state and str(get(origin, "country", out.tag)) == out.tag:
                have = out.state_resources.setdefault(state, {})
                for res, amount in numbers(get(origin, "resources")).items():
                    have[res] = have.get(res, 0.0) + amount
    technology = find(text, "technology", 2, span[0], span[1])
    if technology is not None:
        techs = get(parse(text, technology[0] + 1, technology[1]), "technologies")
        out.technologies = {k for k, v in techs or [] if k and isinstance(v, list)}


def from_context(ctx) -> Industry | None:
    """The industry of the view context's country, or None without a save."""
    path = getattr(ctx, "save_path", None)
    if not path:
        return None
    key = hooks.save_stamp(ctx)     # the save the context's text is, not the file's stat (#905)
    held = _CACHE.get((key, ctx.tag.upper())) if key is not None else None
    if held is not None:
        return held
    text = ctx.text()
    if not text.startswith("HOI4txt"):
        return None
    return read(text, ctx.tag, key)
