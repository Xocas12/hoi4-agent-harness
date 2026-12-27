"""The surface probe (parity audit §4.3, wave 3c): what a country can see and press now, read from
the game the way its screens read it.

The surface catalog (``modcontext/catalog.py``, frozen) lists every decision, custom-window
button, focus-inlay button, scripted diplomatic action, continuous focus, balance-of-power range
and window-shown number a country has, each with its guard clauses verbatim. This module turns
that list into a mod script that evaluates the guards in the game and logs the answer compactly,
plus the parser that reads the answer back.

The script (one scripted effect per country, ``llmb_<TAG>_surface_probe``)
--------------------------------------------------------------------------

Run weekly (``on_weekly_<TAG>``), with a forced full log monthly (``on_monthly_<TAG>``) and on
demand (the live op ``surface_probe``, which sets a flag that ``on_daily_<TAG>`` picks up).

* Items are grouped as the game draws them (a decision category, a scripted GUI, an inlay, a bar,
  a palette) and packed in chunks of at most :data:`BITS` items of one group. Each chunk evaluates
  its group's own clauses once (the category's ``allowed``/``visible``, the window's ``visible``,
  the inlay's tree), then, inside that, four bits per item:

  - ``vis``: every visibility clause holds (``allowed``, ``visible``, the targeted decision's
    ``target_trigger`` for some target, the button's ``visible``, a bar's range ...);
  - ``av``: the conditions hold (``available``, ``click_enabled``, ``selectable`` ...);
  - ``co``: the cost can be paid (``cost``, ``custom_cost_trigger``);
  - ``na``: the decision is not already running.

  ``av``/``co``/``na`` are only evaluated when ``vis`` holds. Pressable now is all four.
* :data:`BITS` is 20, not 30 as the audit sketched: variables are fixed point with three decimals
  and top out at 2147483.647 (script_concept_documentation), so 2^20 - 1 = 1048575 is the most a
  mask can hold with room to spare (``mb_ops.MAX_VALUE`` keeps the same 2,000,000 limit).
* A chunk logs only when one of its five numbers changed since its last line (the previous values
  are kept in country variables ``llmb_sp<c>_*``), or when the run is forced:
  ``LLMB|v5|surf|tag=<TAG>|h=<playset hash>|c=<chunk>|g=<group shown>|vis=|av=|co=|na=``.
* Window numbers (``window_var`` items: the ``[?var]`` and ``[Root.GetX]`` bindings of a window's
  ``.gui`` text, its loc keys and properties; SOV paranoia, USA congress support, mod bars) are
  logged only while their window is shown, one line each with the value last (a getter's text may
  hold ``|``): ``LLMB|v5|surfw|tag=..|h=..|w=<n>|v=<value>``. A plain variable logs when it changed
  (kept in ``llmb_spw<n>``); a getter cannot be compared in script and logs on each run.
* A balance of power logs its value and weekly change when the country has exactly one bar:
  ``LLMB|v5|surfb|tag=..|h=..|v=..|wk=..`` (``power_balance_value``/``power_balance_weekly``,
  dynamic_variables_documentation.md:768-771; unverified live). The range bits are exact either way.
* Each run opens with ``surfbegin`` (the date, forced or not) and closes with ``surfend``.

Fidelity to the screen (the fake-human-player rule): the probe evaluates the game's own
visibility clauses, so the page never names a decision, button or number the person playing the
country could not see. A top-level ``is_ai`` test is read as the human sees it (``is_ai = no``
holds), because the country the harness drives is an AI country to the game. An item whose
visibility cannot be evaluated outside its screen (``FROM``, an unscoped ``PREV``, a list row) is
not probed and not named, only counted.

Targets: a targeted decision with a static target list is checked per listed target (the target's
tag written where ``FROM`` was, which is what the game substitutes), up to :data:`MAX_TARGETS`
targets. Without a list, the probe asks ``any_country`` when ``FROM`` appears only at the top level
of each clause (``PREV`` is then the target), up to :data:`MAX_ANY_COUNTRY` items a country; past
that, or when ``FROM`` is nested, the target clauses are not probed and the page says so. Scripted
diplomatic actions are checked the same way (``any_country``; their clauses run in the target).

Cost (per country, per run): :func:`probe_cost` counts the trigger blocks one full run evaluates
when everything is shown (an upper bound), the ``any_country`` loops and the script size; the
tests hold vanilla SOV, GER, JAP, USA and ROM under :data:`COST_BUDGET`.
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Iterable
from dataclasses import dataclass, field

from . import hooks
from .loctext import strip_codes
from .modcontext import script as S

#: Items per chunk (bits per mask). See the module docstring for why not 30.
BITS = 20
#: Static targets expanded per targeted decision.
MAX_TARGETS = 8
#: Items per country checked through an ``any_country`` loop.
MAX_ANY_COUNTRY = 64
#: Countries an ``any_country`` loop is costed at.
COUNTRIES = 200
#: The bounds a vanilla country's probe stays under (tests/test_surface_probe.py).
COST_BUDGET = {"blocks": 20000, "loops": MAX_ANY_COUNTRY, "bytes": 1_500_000, "lines": 400}
LAYOUT_VERSION = 1
PLUGIN = "surface_probe"

#: Guard clause labels (catalog ``Clause.label``) by the role they play on the screen.
GROUP_LABELS = frozenset({"category.allowed", "category.visible", "window.visible", "focus_tree",
                          "inlay.visible"})
VIS_LABELS = frozenset({"allowed", "visible", "element.visible", "target_root_trigger",
                        "target_trigger", "target_in_list", "target_exists", "range",
                        "target_in_array", "state_target"})
COST_LABELS = frozenset({"cost", "custom_cost_trigger"})
ACTIVE_LABELS = frozenset({"not_active"})
ROLES = ("vis", "av", "co", "na")

_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_SIMPLE_VAR = re.compile(r"^(global\.)?[A-Za-z_]\w*$")
_LOG_SAFE = re.compile(r'^[^"\n\r]*$')
_TARGET = "$TARGET$"


# --- the layout: which bit is which item --------------------------------------------------------


@dataclass
class Entry:
    """One probed item: its catalog key and what the probe could not check."""
    key: str
    row: int
    kind: str
    flags: tuple[str, ...] = ()
    #: The clauses' readable texts per role (for the why-not), from the catalog.
    why: dict = field(default_factory=dict)


@dataclass
class Chunk:
    c: int
    group: str
    entries: list[Entry]


@dataclass
class WinVar:
    w: int
    key: str
    row: int
    group: str
    binding: str
    kind: str
    change_only: bool
    #: For a number drawn in a list row: {array, change_scope, value, index}; the probe walks the
    #: array and logs one line per row (``r=``), up to ROW_CAP (#662).
    rows: dict | None = None


@dataclass
class Layout:
    """What one country's probe logs, in the catalog's stable row order (``row`` is the 1-based
    index in ``SurfaceCatalog.items(tag)``, the order 3b numbers its rows by)."""
    tag: str
    playset_hash: str
    chunks: list[Chunk] = field(default_factory=list)
    windows: list[WinVar] = field(default_factory=list)
    #: group -> {kind: screen kind, label, when_empty, shown_by: the decision group whose
    #: visibility it shares (``category:X`` window numbers), clauses: readable group clauses}
    groups: dict = field(default_factory=dict)
    #: key -> why the probe does not check it (not shown on the page, only counted).
    unprobed: dict = field(default_factory=dict)
    #: The bar whose value ``surfb`` logs (one bar only), or None.
    bar: str | None = None
    #: key -> how each item is evaluated (build_layout); rebuilt from the catalog for a layout read
    #: from JSON, never serialised.
    _plans: dict = field(default_factory=dict, repr=False, compare=False)

    def to_json(self) -> dict:
        return {"version": LAYOUT_VERSION, "tag": self.tag, "playset_hash": self.playset_hash,
                "bar": self.bar, "groups": self.groups, "unprobed": self.unprobed,
                "chunks": [{"c": ch.c, "group": ch.group,
                            "entries": [{"key": e.key, "row": e.row, "kind": e.kind,
                                         "flags": list(e.flags), "why": e.why}
                                        for e in ch.entries]} for ch in self.chunks],
                "windows": [{"w": w.w, "key": w.key, "row": w.row, "group": w.group,
                             "binding": w.binding, "kind": w.kind, "change_only": w.change_only,
                             **({"rows": w.rows} if w.rows else {})}
                            for w in self.windows]}

    @classmethod
    def from_json(cls, raw: dict | str) -> Layout:
        if isinstance(raw, str):
            raw = json.loads(raw)
        return cls(
            tag=raw["tag"], playset_hash=raw["playset_hash"], bar=raw.get("bar"),
            groups=raw.get("groups") or {}, unprobed=raw.get("unprobed") or {},
            chunks=[Chunk(ch["c"], ch["group"],
                          [Entry(e["key"], e["row"], e["kind"], tuple(e.get("flags") or ()),
                                 e.get("why") or {}) for e in ch["entries"]])
                    for ch in raw.get("chunks") or []],
            windows=[WinVar(**w) for w in raw.get("windows") or []])

    def entry(self, key: str) -> Entry | None:
        for ch in self.chunks:
            for e in ch.entries:
                if e.key == key:
                    return e
        return None


# --- clause handling ----------------------------------------------------------------------------


#: Blocks that test the same scope as their parent (an ``is_ai`` inside is still the country's).
_SAME_SCOPE_BLOCKS = frozenset({"AND", "OR", "NOT", "NOR", "NAND", "if", "else_if", "else", "limit",
                                "custom_trigger_tooltip", "hidden_trigger", "count_triggers"})


def _human_nodes(nodes) -> tuple[list, bool]:
    changed = False
    out = []
    for key, op, value in nodes:
        if key == "is_ai" and value in ("yes", "no"):
            out.append(("always", "=", "yes" if value == "no" else "no"))
            changed = True
        elif isinstance(value, list) and (key is None or key in _SAME_SCOPE_BLOCKS):
            inner, did = _human_nodes(value)
            out.append((key, op, inner))
            changed = changed or did
        else:
            out.append((key, op, value))
    return out, changed


def _human_view(script: str) -> str:
    """``script`` with the country's own ``is_ai`` read as a human player sees it (``is_ai = no``
    holds), through AND/OR/NOT/if blocks down to the first scope change. Tests inside another
    scope are about other countries and stay. Only for clauses in the country's own scope."""
    nodes, changed = _human_nodes(S.parse(script))
    return S.inline(nodes) if changed else script


def _target_depths(nodes, depth: int = 0) -> list[int]:
    found = []
    for key, _op, value in nodes:
        if key == _TARGET:
            found.append(depth)
        if isinstance(value, str) and value == _TARGET:
            found.append(depth)
        if isinstance(value, list):
            found += _target_depths(value, depth + 1)
    return found


def _scoped_away(script: str) -> bool:
    """FROM anywhere, or PREV outside a scope change: values only the item's own screen sets."""
    from .modcontext.catalog import reads_from
    from .modcontext.gui import unscoped_prev

    nodes = S.parse(script)
    return reads_from(nodes) or unscoped_prev(nodes)


def _role(label: str) -> str:
    if label in VIS_LABELS or label in GROUP_LABELS:
        return "vis"
    if label in COST_LABELS:
        return "co"
    if label in ACTIVE_LABELS:
        return "na"
    return "av"


@dataclass
class _Plan:
    """How one item's bits are evaluated: script per role (None: no clause, the bit follows vis)."""
    vis: list[str] = field(default_factory=list)
    av: list[str] = field(default_factory=list)
    co: list[str] = field(default_factory=list)
    na: list[str] = field(default_factory=list)
    loops: int = 0
    flags: list[str] = field(default_factory=list)


def _wrap_target(clauses, target: str) -> str:
    parts = []
    for cl in clauses:
        if cl.label == "target_exists" and target.isdigit():
            continue        # exists is a country trigger; a state in a mixed target list has none
        script = cl.script.replace(_TARGET, target)
        parts.append(f"{target} = {{ {script} }}" if cl.scope == "target" else script)
    return " ".join(parts)


#: Targeted decisions whose targets the game computes or which target states: the probe cannot
#: stand in for the game's target list (catalog fidelity reasons).
_GAME_TARGETS = ("target_array", "targets_dynamic", "state-targeted", "a target in ",
                 "a country made from one", "any state the target_trigger")


def _plan_item(item, group_scripts: set[str], loops_left: int) -> tuple[_Plan | None, str]:
    """The probe plan for one item, or (None, why it is not probed). An item is not probed when
    a visibility clause cannot be evaluated outside its screen: naming it could show the model
    something the player does not see."""
    plan = _Plan()
    own = [c for c in item.guard if not (c.label in GROUP_LABELS and c.script in group_scripts)]
    rows = [c for c in own if c.scope == "row"]
    if any(_role(c.label) == "vis" for c in rows):
        return None, "its visibility depends on a list row, which exists only in the drawn list"
    if rows:
        plan.flags.append("rows_unchecked")
        own = [c for c in own if c.scope != "row"]
    targeted = [c for c in own if c.scope == "target" or _TARGET in c.script]
    plain = [c for c in own if c not in targeted]
    for cl in plain:
        role = _role(cl.label)
        if _scoped_away(cl.script):
            if role == "vis":
                return None, f"its {cl.label} clause reads FROM or PREV, which only its screen sets"
            plan.flags.append(f"{role}_unchecked")
            continue
        getattr(plan, role).append(_human_view(cl.script))
    if not targeted:
        return plan, ""
    if item.kind == "targeted_decision":
        targeted = [c for c in targeted if c.label != "target_in_list"]
    tvis = [c for c in targeted if _role(c.label) == "vis"]
    static = (item.targets and len(item.targets) <= MAX_TARGETS
              and all(_TAG.match(t) or t.isdigit() for t in item.targets))
    # The catalog's target_kind says what FROM is (a state, or a target the game computes); the
    # fidelity reason only names the first refusal, so a state-targeted decision refused for
    # another reason was looped over countries with its state triggers inside (#427).
    target_kind = (item.extra or {}).get("target_kind")
    game_targets = item.kind == "targeted_decision" and (
        target_kind in ("state", "game")
        or any(w in (item.fidelity_reason or "") for w in _GAME_TARGETS)
        or (item.targets and not static))
    needs = 2 if tvis else 1
    if any(_scoped_away(c.script) for c in targeted):
        pass
    elif static and target_kind != "game" and not any(
            w in (item.fidelity_reason or "") for w in _GAME_TARGETS[:2]):
        vis = [f"AND = {{ {_wrap_target(tvis, t)} }}" for t in item.targets] if tvis else []
        every = [f"AND = {{ {_wrap_target(targeted, t)} }}" for t in item.targets]
        if vis:
            plan.vis.append("OR = { " + " ".join(vis) + " }")
        plan.av.append("OR = { " + " ".join(every) + " }")
        return plan, ""
    elif not game_targets and loops_left >= needs and _loopable(targeted):
        def loop(clauses) -> str:
            # Target-scope clauses run in the target (no is_ai rewrite: it is about the target).
            inside = [c.script for c in clauses if c.scope == "target"]
            root = [c.script.replace(_TARGET, "PREV") for c in clauses if c.scope != "target"]
            body = " ".join(inside)
            if root:
                body += " ROOT = { " + " ".join(_human_view(s) for s in root) + " }"
            return f"any_country = {{ NOT = {{ tag = ROOT }} {body.strip()} }}"
        if tvis:
            plan.vis.append(loop(tvis))
        plan.av.append(loop(targeted))
        plan.loops += needs
        return plan, ""
    if tvis:
        return None, ("which targets it is offered for decides whether it is drawn, and the probe "
                      "cannot check its targets outside its screen")
    plan.flags.append("targets_unchecked")
    return plan, ""


def _loopable(clauses) -> bool:
    for cl in clauses:
        if cl.scope == "target":
            if _TARGET in cl.script:
                return False
            continue
        if any(d > 0 for d in _target_depths(S.parse(cl.script))):
            return False
    return True


def _readable(clauses) -> dict:
    out: dict[str, list[str]] = {}
    for cl in clauses:
        if cl.label in GROUP_LABELS:
            continue
        out.setdefault(_role(cl.label), []).append(cl.readable or cl.script)
    return out


# --- groups ----------------------------------------------------------------------------------


_SCREEN = {"decision": "decisions", "targeted_decision": "decisions", "gui_button": "windows",
           "inlay_button": "inlays", "scripted_diplo": "diplomacy",
           "continuous_focus": "continuous_focus", "bop_range": "balance_of_power"}


def _when_empty(catalog) -> set[str]:
    """Decision categories with ``visible_when_empty = yes``: drawn with no decision visible."""
    ctx = catalog.ctx
    found: set[str] = set()
    try:
        for path in ctx._files("common/decisions/categories"):
            for key, _op, body in ctx._read(path):
                if key and isinstance(body, list) and S.text(body, "visible_when_empty") == "yes":
                    found.add(key)
                elif key and isinstance(body, list):
                    found.discard(key)
    except Exception:  # noqa: BLE001 - a playset without categories has none
        return set()
    return found


def _clause_of(label: str, nodes) -> str | None:
    if not nodes:
        return None
    return _human_view(S.inline(nodes))


def _definition_group_scripts(catalog, group: str) -> tuple[list[tuple[str, str]], str | None]:
    """(label, script) group clauses for a group no pressable item carries them for, from the
    definitions: a scripted GUI's window (and its category), an inlay's tree, a category, or a
    bar's category. Returns (clauses, why not) where why is set when visibility cannot be read."""
    ctx = catalog.ctx
    out: list[tuple[str, str]] = []
    name = group.split(":", 1)[1] if group.startswith("category:") else group
    categories = ctx.categories()
    guis = ctx.guis()
    inlays = catalog.inlays()
    balances = ctx.balances()

    def category(cat_id) -> None:
        cat = categories.get(cat_id or "")
        if cat is None:
            return
        for label, nodes in (("category.allowed", cat.allowed), ("category.visible", cat.visible)):
            if (script := _clause_of(label, nodes)) is not None:
                out.append((label, script))

    if group.startswith("category:") or name in categories:
        category(name)
    elif name in guis:
        gui = guis[name]
        category(getattr(gui, "category", None))
        if (script := _clause_of("window.visible", gui.visible)) is not None:
            out.append(("window.visible", script))
    elif name in inlays:
        window = inlays[name]
        if window.trees:
            out.append(("focus_tree", "OR = { " + " ".join(f"has_focus_tree = {t}"
                                                         for t in window.trees) + " }"))
        if (script := _clause_of("inlay.visible", window.visible)) is not None:
            out.append(("inlay.visible", script))
    elif name in balances:
        category(balances[name].decision_category)
    for _label, script in out:
        if _scoped_away(script):
            return out, "its window's visible clause reads FROM or PREV"
    return out, None


def build_layout(catalog, tag: str) -> Layout:
    """The probe layout for ``tag``: chunks per group in the catalog's row order."""
    tag = tag.upper()
    items = catalog.items(tag)
    layout = Layout(tag=tag, playset_hash=catalog.playset_hash)
    rows = {it.key: n for n, it in enumerate(items, 1)}
    when_empty = _when_empty(catalog)
    by_group: dict[str, list] = {}
    for it in items:
        by_group.setdefault(it.group, []).append(it)
    bars = sorted({it.group for it in items if it.kind == "bop_range"})
    layout.bar = bars[0] if len(bars) == 1 else None
    loops_left = MAX_ANY_COUNTRY
    c = 0
    for group, members in by_group.items():
        pressable = [it for it in members if it.kind != "window_var"]
        kinds = [it.kind for it in pressable]
        screen = _SCREEN.get(kinds[0], "windows") if kinds else (
            "decisions" if group.startswith("category:") else "windows")
        label = next((it.group_label for it in members if it.group_label), "")
        clauses = _group_clauses(catalog, group, pressable)
        layout.groups[group] = {
            "screen": screen, "label": label,
            "when_empty": (group.split(":", 1)[-1] in when_empty),
            "shown_by": _shown_by(catalog, group),
            "clauses": [s for _l, s in clauses[0]], "unchecked": clauses[1]}
        raw = {s for _l, s in _common_group_clauses(pressable)}
        entries: list[Entry] = []
        parent = layout.groups[group]["shown_by"]
        blind = (clauses[1] or (group.startswith("category:")
                                and (layout.groups.get(parent) or {}).get("unchecked"))
                 or _elsewhere(catalog, group))
        if blind:
            # The window's own visibility cannot be read outside its screen: nothing in it is
            # probed (a clause with FROM would run unset in on_weekly and could hold).
            for it in members:
                layout.unprobed[it.key] = f"{blind}: whether its window is drawn cannot be probed"
            continue
        for it in pressable:
            plan, why = _plan_item(it, raw, loops_left)
            if plan is None:
                layout.unprobed[it.key] = why
                continue
            loops_left -= plan.loops
            entries.append(Entry(it.key, rows[it.key], it.kind, tuple(plan.flags),
                                 _readable(it.guard)))
            layout._plans[it.key] = plan
        for start in range(0, len(entries), BITS):
            c += 1
            layout.chunks.append(Chunk(c, group, entries[start:start + BITS]))
        numbers = [it for it in members if it.kind == "window_var" and it.fidelity != "no"]
        parent_drawn = any(ch.group == parent for ch in layout.chunks)
        if numbers and not entries and not (group.startswith("category:") and parent_drawn):
            # A window with numbers and no button: an empty chunk logs whether it is drawn, so a
            # closed window's numbers are not shown from an old line.
            c += 1
            layout.chunks.append(Chunk(c, group, []))
        for it in members:
            if it.kind != "window_var" or it.fidelity == "no":
                continue
            binding = str(it.extra.get("binding") or "")
            kind = str(it.extra.get("binding_kind") or "var")
            if not binding or not _LOG_SAFE.match(binding):
                continue
            row = it.extra.get("row")
            layout.windows.append(WinVar(len(layout.windows) + 1, it.key, rows[it.key], group,
                                         binding, kind,
                                         not row and kind == "var" and bool(_SIMPLE_VAR.match(binding)),
                                         dict(row) if row else None))
    return layout


def _elsewhere(catalog, group: str) -> str | None:
    """Why a scripted GUI's conditions cannot be probed from the country: its window is drawn for
    a selected state or country or a map icon (``context_type``), so its ``visible`` and its
    buttons' triggers run in that scope. KaiserreduX's ``ganus_warlord_window``
    (selected_state_context) tests ``is_claimed_by`` and ``has_state_flag``, which the probe ran in
    the country's scope (the mod atlas's checks, #591)."""
    from .modcontext.gui import PLAYER_CONTEXTS

    try:
        gui = catalog.ctx.guis().get(group)
    except Exception:  # noqa: BLE001
        return None
    context = getattr(gui, "context", None)
    if gui is None or context in PLAYER_CONTEXTS or context is None:
        return None
    return (f"its window is drawn for a selected state or country or a map icon ({context}), "
            "so its conditions run in that scope")


def _shown_by(catalog, group: str) -> str | None:
    """The decision category whose drawing a group follows: ``category:X`` numbers, and a
    scripted GUI that draws a category (``decision_category`` context)."""
    if group.startswith("category:"):
        return group.split(":", 1)[1]
    try:
        gui = catalog.ctx.guis().get(group)
    except Exception:  # noqa: BLE001
        return None
    return getattr(gui, "category", None) or None


def _common_group_clauses(pressable) -> list[tuple[str, str]]:
    """The (label, script) group clauses every pressable item of a group carries, raw."""
    if not pressable:
        return []
    first = [(c.label, c.script) for c in pressable[0].guard if c.label in GROUP_LABELS]
    return [pair for pair in first
            if all(any((c.label, c.script) == pair for c in it.guard) for it in pressable[1:])]


def _group_clauses(catalog, group: str, pressable) -> tuple[list[tuple[str, str]], str | None]:
    """The group's own clauses (human view): those every pressable item of the group carries
    under a group label, else the definitions' (a window with numbers only, a bar's category)."""
    common = _common_group_clauses(pressable)
    if common:
        why = next((f"its {lab} clause reads FROM or PREV" for lab, s in common
                    if _scoped_away(s)), None)
        return [(lab, _human_view(s)) for lab, s in common], why
    return _definition_group_scripts(catalog, group)


# --- the script ----------------------------------------------------------------------------------


def effect_name(tag: str) -> str:
    return f"llmb_{tag.upper()}_surface_probe"


def _limit(scripts: list[str]) -> str:
    return " ".join(scripts)


def probe_script(catalog, tag: str, layout: Layout | None = None) -> str:
    """The scripted-effect file for ``tag`` (``common/scripted_effects/llmb_<TAG>_surface_probe.txt``).
    The caller sets the temp variable ``llmb_spf`` to 1 to force every line."""
    tag = tag.upper()
    layout = layout or build_layout(catalog, tag)
    plans = _plans_for(catalog, layout)
    h = layout.playset_hash
    head = f"LLMB|v5|surf|tag=[THIS.GetTag]|h={h}"
    lines = [
        f"# WRITTEN by hoi4-harness ({PLUGIN}) for {tag}: what the country's screens show, for",
        "# you/surfaces.md. Generated from the surface catalog; do not edit.",
        f"{effect_name(tag)} = {{",
        f'\tlog = "LLMB|v5|surfbegin|tag=[THIS.GetTag]|h={h}|date=[GetDateText]|full=[?llmb_spf]"',
    ]
    shown_cache: dict[str, list[str]] = {}
    for chunk in layout.chunks:
        group = layout.groups[chunk.group]
        gscripts = group["clauses"]
        shown_cache[chunk.group] = gscripts
        lines.append(f"\t# chunk {chunk.c}: {chunk.group}")
        lines.append("\tset_temp_variable = { llmb_sg = 0 } set_temp_variable = { llmb_sv = 0 } "
                     "set_temp_variable = { llmb_sa = 0 } set_temp_variable = { llmb_so = 0 } "
                     "set_temp_variable = { llmb_sn = 0 }")
        body: list[str] = ["set_temp_variable = { llmb_sg = 1 }"]
        for bit, entry in enumerate(chunk.entries):
            value = 2 ** bit
            plan = plans[entry.key]
            inner = [f"add_to_temp_variable = {{ llmb_sv = {value} }}"]
            for role, var in (("av", "llmb_sa"), ("co", "llmb_so"), ("na", "llmb_sn")):
                scripts = getattr(plan, role)
                add = f"add_to_temp_variable = {{ {var} = {value} }}"
                inner.append(f"if = {{ limit = {{ {_limit(scripts)} }} {add} }}" if scripts else add)
            if plan.vis:
                body.append(f"if = {{ limit = {{ {_limit(plan.vis)} }} {' '.join(inner)} }}")
            else:
                body.append(" ".join(inner))
        lines += _guarded(gscripts, body)
        changed = " ".join(
            f"NOT = {{ check_variable = {{ var = llmb_sp{chunk.c}_{s} value = llmb_s{s} "
            "compare = equals } }" for s in ("g", "v", "a", "o", "n"))
        lines.append(f"\tif = {{ limit = {{ OR = {{ check_variable = {{ llmb_spf > 0 }} {changed} }} }}")
        for s in ("g", "v", "a", "o", "n"):
            lines.append(f"\t\tset_variable = {{ llmb_sp{chunk.c}_{s} = llmb_s{s} }}")
        lines.append(f'\t\tlog = "{head}|c={chunk.c}|g=[?llmb_sg]|vis=[?llmb_sv]|av=[?llmb_sa]|'
                     'co=[?llmb_so]|na=[?llmb_sn]"')
        lines.append("\t}")
    by_group: dict[str, list[WinVar]] = {}
    for w in layout.windows:
        by_group.setdefault(w.group, []).append(w)
    for group, wins in by_group.items():
        info = layout.groups[group]
        gscripts = info["clauses"]
        if group.startswith("category:") and info.get("shown_by") in layout.groups:
            gscripts = layout.groups[info["shown_by"]]["clauses"] or gscripts
        body = []
        for w in wins:
            value = f"[?{w.binding}]" if w.kind == "var" else f"[{w.binding}]"
            if w.rows:
                body.append(_row_loop(w, layout.tag, h, value))
                continue
            log = f'log = "LLMB|v5|surfw|tag=[THIS.GetTag]|h={h}|w={w.w}|v={value}"'
            if w.change_only:
                body.append(
                    f"if = {{ limit = {{ OR = {{ check_variable = {{ llmb_spf > 0 }} NOT = {{ "
                    f"check_variable = {{ var = llmb_spw{w.w} value = {w.binding} "
                    "compare = equals } } } } "
                    f"set_variable = {{ llmb_spw{w.w} = {w.binding} }} {log} }}")
            else:
                body.append(log)
        lines.append(f"\t# window numbers: {group}")
        lines += _guarded(gscripts, body)
    if layout.bar:
        bar_scripts = layout.groups.get(layout.bar, {}).get("clauses") or []
        body = ["set_temp_variable = { llmb_spb = power_balance_value }",
                "set_temp_variable = { llmb_spk = power_balance_weekly }",
                "if = { limit = { OR = { check_variable = { llmb_spf > 0 } NOT = { check_variable = "
                "{ var = llmb_spbv value = llmb_spb compare = equals } } } } "
                "set_variable = { llmb_spbv = llmb_spb } "
                f'log = "LLMB|v5|surfb|tag=[THIS.GetTag]|h={h}|bar={layout.bar}|v=[?llmb_spb]|'
                'wk=[?llmb_spk]" }']
        lines.append(f"\t# balance of power: {layout.bar}")
        lines += _guarded(bar_scripts, body)
    lines.append(f'\tlog = "LLMB|v5|surfend|tag=[THIS.GetTag]|h={h}"')
    lines.append("}")
    return "\n".join(lines) + "\n"


def _row_loop(w: WinVar, tag: str, h: str, value: str) -> str:
    """The loop that logs a list row's number once per row, as the window draws it: in each row's
    scope (``change_scope``: for_each_scope_loop) or with the list's value and index names
    (for_each_loop). The tag is written literally: in a row's scope THIS is the row. Every run
    logs every row (no change-only), so the page can forget rows a newer run did not log."""
    from .modcontext.catalog import ROW_CAP

    spec = w.rows or {}
    log = (f'log = "LLMB|v5|surfw|tag={tag}|h={h}|w={w.w}|r=[?llmb_spr]|v={value}"')
    step = (f"if = {{ limit = {{ check_variable = {{ llmb_spr < {ROW_CAP} }} }} {log} }} "
            "add_to_temp_variable = { llmb_spr = 1 }")
    if spec.get("change_scope"):
        loop = f"for_each_scope_loop = {{ array = {spec['array']} {step} }}"
    else:
        loop = (f"for_each_loop = {{ array = {spec['array']} value = {spec.get('value') or 'v'} "
                f"index = {spec.get('index') or 'i'} {step} }}")
    return f"set_temp_variable = {{ llmb_spr = 0 }} {loop}"


def _guarded(scripts: list[str], body: list[str]) -> list[str]:
    if not scripts:
        return ["\t" + b for b in body]
    return [f"\tif = {{ limit = {{ {_limit(scripts)} }}"] + ["\t\t" + b for b in body] + ["\t}"]


def _plans_for(catalog, layout: Layout) -> dict[str, _Plan]:
    """The layout's plans; a layout read back from JSON gets them by rebuilding it from the same
    playset (a different playset, or a rebuild that does not match, is an error: the bits would
    mean other items)."""
    keys = [e.key for ch in layout.chunks for e in ch.entries]
    if all(k in layout._plans for k in keys):
        return layout._plans
    if catalog.playset_hash != layout.playset_hash:
        raise ValueError(f"the layout is for playset {layout.playset_hash}, the catalog is "
                         f"{catalog.playset_hash}")
    fresh = build_layout(catalog, layout.tag)
    if fresh.to_json() != layout.to_json():
        raise ValueError("the layout does not match the catalog it is compiled from")
    layout._plans = fresh._plans
    return layout._plans


def first_flag(playset_hash: str = "") -> str:
    """The flag a country carries once it had a full first run of this playset's probe: a new
    playset (other chunk numbers) starts with a full run again."""
    return f"{FIRST_FLAG}_{playset_hash}" if playset_hash else FIRST_FLAG


def on_actions(tag: str, playset_hash: str = "") -> str:
    """``common/on_actions/llmb_<TAG>_surface_on_actions.txt``: weekly (the first run of a playset
    full), monthly forced, and the on-demand flag the ``surface_probe`` live op sets (picked up
    the next day)."""
    tag = tag.upper()
    name = effect_name(tag)
    first = first_flag(playset_hash)
    return (
        f"# hoi4-harness ({PLUGIN}): the surface probe for {tag} (you/surfaces.md).\n"
        "on_actions = {\n"
        "\t# The first run is full (a chunk whose numbers equal the unset copies would not log).\n"
        f"\ton_weekly_{tag} = {{ effect = {{ set_temp_variable = {{ llmb_spf = 0 }} if = {{ limit = {{ "
        f"NOT = {{ has_country_flag = {first} }} }} set_country_flag = {first} "
        f"set_temp_variable = {{ llmb_spf = 1 }} }} {name} = yes }} }}\n"
        "\t# A full log once a month, so a page rebuilt from recent lines has every chunk.\n"
        f"\ton_monthly_{tag} = {{ effect = {{ set_temp_variable = {{ llmb_spf = 1 }} {name} = yes }} }}\n"
        f"\ton_daily_{tag} = {{ effect = {{ if = {{ limit = {{ has_country_flag = {FORCE_FLAG} }} "
        f"clr_country_flag = {FORCE_FLAG} set_temp_variable = {{ llmb_spf = 1 }} {name} = yes }} }} }}\n"
        "}\n")


FORCE_FLAG = "llmb_surface_probe_now"
FIRST_FLAG = "llmb_surface_probed"


def mod_files_for(catalog, tag: str) -> dict[str, str]:
    """The probe's files for ``tag``: the scripted effect, its on_actions and the layout (JSON in a
    ``.txt`` at the mod root, outside every folder the game reads)."""
    tag = tag.upper()
    layout = build_layout(catalog, tag)
    raw = layout.to_json()
    try:
        from .playset_files import STAMP_KEY, playset_stamp

        raw[STAMP_KEY] = playset_stamp(catalog.playset)    # wave 3d: the playset it was built from
    except Exception:  # noqa: BLE001 - a catalog without a playset (tests) is not stamped
        pass
    return {
        f"common/scripted_effects/{effect_name(tag)}.txt": probe_script(catalog, tag, layout),
        f"common/on_actions/llmb_{tag}_surface_on_actions.txt": on_actions(tag, layout.playset_hash),
        f"llmb_{tag}_surface_layout.txt": json.dumps(raw, indent=1),
    }


_CATALOGS: dict[int, object] = {}
_LAYOUTS: dict[tuple[str, str], Layout] = {}
#: Planning reads saves in parallel threads: one build per index and layout, never a half dict.
_CACHE_LOCK = threading.RLock()


def catalog_for(index):
    """One SurfaceCatalog per playset index (built lazily, cached for the process)."""
    key = id(index)
    with _CACHE_LOCK:
        if key not in _CATALOGS:
            from .modcontext.catalog import SurfaceCatalog

            _CATALOGS[key] = SurfaceCatalog(index.mod_context())
        return _CATALOGS[key]


def layout_for(index, tag: str) -> Layout | None:
    """The layout for ``tag`` on ``index`` (cached), or None without an index."""
    if index is None:
        return None
    try:
        catalog = catalog_for(index)
        key = (catalog.playset_hash, tag.upper())
        with _CACHE_LOCK:
            if key not in _LAYOUTS:
                _LAYOUTS[key] = build_layout(catalog, tag)
            return _LAYOUTS[key]
    except Exception:  # noqa: BLE001 - a playset the catalog cannot read has no probe
        return None


def remember_layout(layout: Layout) -> None:
    with _CACHE_LOCK:
        _LAYOUTS[(layout.playset_hash, layout.tag)] = layout


def known_layout(tag: str, playset_hash: str | None = None) -> Layout | None:
    with _CACHE_LOCK:
        known = list(_LAYOUTS.items())
    for (h, t), layout in known:
        if t == tag.upper() and (playset_hash is None or h == playset_hash):
            return layout
    return None


@hooks.mod_files
def files(index, tag: str, plan, refused) -> dict[str, str]:
    """Written with the plan at install (hooks.MOD_FILES)."""
    tag = str(tag).upper()
    if not _TAG.match(tag) or index is None:
        return {}
    try:
        catalog = catalog_for(index)
        out = mod_files_for(catalog, tag)
    except Exception:  # noqa: BLE001 - a probe that cannot be built must not stop the install
        return {}
    remember_layout(Layout.from_json(out[f"llmb_{tag}_surface_layout.txt"]))
    return out


# --- the cost bound ------------------------------------------------------------------------------


def probe_cost(catalog, tag: str, layout: Layout | None = None) -> dict[str, int]:
    """An upper bound on one full run for ``tag``, with every group and item shown: trigger
    blocks evaluated (a static target expansion counts each target, an ``any_country`` loop
    counts :data:`COUNTRIES`), loops, log lines and script bytes."""
    layout = layout or build_layout(catalog, tag)
    plans = _plans_for(catalog, layout)
    blocks = loops = 0
    for ch in layout.chunks:
        blocks += 1 + 5          # the group test and the change test
        for e in ch.entries:
            plan = plans[e.key]
            for role in ROLES:
                for script in getattr(plan, role):
                    if script.startswith("any_country"):
                        blocks += COUNTRIES
                    elif script.startswith("OR = { AND"):
                        blocks += script.count("AND = {")
                    else:
                        blocks += 1
            loops += plan.loops
    from .modcontext.catalog import ROW_CAP

    per_row = sum(1 for w in layout.windows if w.rows)
    blocks += 2 * len(layout.windows) + 2 * ROW_CAP * per_row
    lines = (2 + len(layout.chunks) + len(layout.windows) - per_row + ROW_CAP * per_row
             + (1 if layout.bar else 0))
    return {"blocks": blocks, "loops": loops, "lines": lines,
            "bytes": len(probe_script(catalog, tag, layout).encode("utf-8"))}


# --- the live op (on demand) ---------------------------------------------------------------------


#: The installed op's name: mb_ops names a domain op ``<module>.<name>`` (#1176: the responder
#: posted the bare "surface_probe", which no install has, so the probe never reached the game).
OP = "surface_probe.surface_probe"


class _ProbeOp:
    """A LiveOp-shaped op with no arguments: it sets the flag ``on_daily_<TAG>`` reads, so the next
    day's tick runs a forced probe. No order kind carries it (the harness posts it)."""
    name = "surface_probe"
    args_schema: tuple = ()
    repeat = None
    order = ""
    cost = None
    tables: tuple = ()
    routes = ()

    @staticmethod
    def effect_body(tag: str, args: dict) -> str:
        return f"set_country_flag = {FORCE_FLAG}"


LIVE_OPS = [_ProbeOp()]


# --- the parser ----------------------------------------------------------------------------------


_LINE = re.compile(r"LLMB\|v5\|(surfbegin|surfend|surfw|surfb|surf)\|(.*)$")


def parse_line(line: str) -> dict | None:
    """One probe line as a dict with ``kind`` (``surf``, ``surfw``, ``surfb``, ``surfbegin``,
    ``surfend``), or None. A window value keeps everything after ``v=``, pipes included."""
    m = _LINE.search(line.rstrip("\r\n"))
    if not m:
        return None
    kind, rest = m.group(1), m.group(2)
    out: dict = {"kind": kind}
    if kind == "surfw":
        head, sep, value = rest.partition("|v=")
        if not sep:
            return None
        # a getter's text keeps the game's colour codes, written to the log as control bytes
        out["v"] = strip_codes(value).strip()
        rest = head
    for part in rest.split("|"):
        key, sep, value = part.partition("=")
        if sep:
            out[key] = value
    return out


def _int(raw) -> int | None:
    try:
        return int(round(float(str(raw).strip())))
    except (TypeError, ValueError):
        return None


@dataclass
class SurfaceState:
    """What the probe lines said so far for one country: per chunk the five numbers, per window
    number its text, the bar value, and the date of the run each came from."""
    tag: str
    playset_hash: str = ""
    date: str = ""
    chunks: dict = field(default_factory=dict)       # c -> {g, vis, av, co, na, date}
    windows: dict = field(default_factory=dict)      # w -> {v, date}
    bar: dict = field(default_factory=dict)          # {bar, v, wk, date}
    runs: int = 0
    full: bool = False
    #: The game went back in time (a save was loaded) since the last full run.
    rewound: bool = False
    #: How many times it went back (a second reload before the full run counts again).
    rewinds: int = 0

    def feed(self, lines: Iterable[str]) -> int:
        """Read probe lines for this country; returns how many were taken."""
        taken = 0
        for line in lines:
            row = parse_line(line)
            if row is None or row.get("tag", "").upper() != self.tag:
                continue
            taken += 1
            kind = row["kind"]
            h = row.get("h", "")
            if h and h != self.playset_hash:
                if self.playset_hash:
                    # A new playset: numbers from the old one mean other items.
                    self.chunks.clear()
                    self.windows.clear()
                    self.bar.clear()
                self.playset_hash = h
            if kind == "surfbegin":
                from .world_news import iso_day

                day = iso_day(row.get("date", ""))
                if day and self.date and day < self.date:
                    # An earlier save was loaded: the numbers came from a timeline that is gone,
                    # and the save's stored copies may hold back unchanged chunks. Start over (the
                    # harness posts surface_probe for a full run: needs_full_run).
                    self.chunks.clear()
                    self.windows.clear()
                    self.bar.clear()
                    self.rewound = True
                    self.rewinds += 1
                self.date = day or self.date
                self.full = _int(row.get("full")) == 1
                if self.full:
                    self.rewound = False
            elif kind == "surfend":
                self.runs += 1
            elif kind == "surf":
                c = _int(row.get("c"))
                values = {k: _int(row.get(k)) for k in ("g", "vis", "av", "co", "na")}
                if c is None or any(v is None for v in values.values()):
                    continue        # an unexpanded token: unread, never 0
                self.chunks[c] = {**values, "date": self.date}
            elif kind == "surfw":
                w = _int(row.get("w"))
                value = row.get("v", "")
                if w is None or value.startswith("[") and value.endswith("]"):
                    continue
                if "r" in row:
                    r = _int(row.get("r"))
                    if r is None:
                        continue
                    old = self.windows.get(w) or {}
                    # A row from another run starts the list over: rows the newer run did not
                    # log are gone from the window (#662).
                    same = old.get("date") == self.date and old.get("run") == self.runs
                    kept = dict(old.get("rows") or {}) if same else {}
                    kept[r] = value
                    self.windows[w] = {"rows": kept, "date": self.date, "run": self.runs}
                    continue
                self.windows[w] = {"v": value, "date": self.date}
            elif kind == "surfb":
                v, wk = row.get("v", ""), row.get("wk", "")
                if v.startswith("["):
                    continue
                self.bar = {"bar": row.get("bar", ""), "v": v, "wk": wk, "date": self.date}
        return taken

    def merge(self, other: SurfaceState) -> SurfaceState:
        """A copy holding, per chunk and window, the newer of the two (by run date)."""
        out = SurfaceState(self.tag, self.playset_hash or other.playset_hash,
                           max(self.date, other.date), runs=max(self.runs, other.runs),
                           rewound=self.rewound or other.rewound)
        if other.playset_hash and self.playset_hash and other.playset_hash != self.playset_hash:
            newer = other if other.date >= self.date else self
            out.playset_hash = newer.playset_hash
            out.chunks, out.windows, out.bar = dict(newer.chunks), dict(newer.windows), dict(newer.bar)
            return out
        for name in ("chunks", "windows"):
            mine, theirs = getattr(self, name), getattr(other, name)
            merged = dict(mine)
            for k, v in theirs.items():
                if k not in merged or v.get("date", "") >= merged[k].get("date", ""):
                    merged[k] = v
            setattr(out, name, merged)
        out.bar = other.bar if other.bar.get("date", "") >= self.bar.get("date", "") else self.bar
        return out


# --- decoding ------------------------------------------------------------------------------------

#: Item states the page shows.
PRESS_NOW, BLOCKED, RUNNING, HIDDEN, SHOWN, UNKNOWN, UNCHECKED = (
    "pressable", "blocked", "running", "hidden", "shown", "unknown", "unchecked")
#: Flags that mean a passing bit was not fully checked (a clause the probe could not run).
_PARTIAL = frozenset({"av_unchecked", "co_unchecked", "targets_unchecked", "rows_unchecked"})


@dataclass
class ItemState:
    key: str
    state: str
    #: The roles that failed (``av``, ``co``, ``na``) when blocked.
    failed: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    date: str = ""


def decode(layout: Layout, state: SurfaceState) -> tuple[dict[str, ItemState], dict[str, bool]]:
    """(item key -> ItemState, group -> shown) for every probed item; a chunk with no line yet is
    ``unknown``. A probe from another playset decodes to nothing."""
    out: dict[str, ItemState] = {}
    shown: dict[str, bool] = {}
    same = not state.playset_hash or state.playset_hash == layout.playset_hash
    any_visible: dict[str, bool] = {}
    for ch in layout.chunks:
        row = state.chunks.get(ch.c) if same else None
        if row is None:
            for e in ch.entries:
                out[e.key] = ItemState(e.key, UNKNOWN, flags=e.flags)
            continue
        g = bool(row["g"])
        shown[ch.group] = shown.get(ch.group, False) or g
        for bit, e in enumerate(ch.entries):
            mask = 1 << bit
            if not g or not row["vis"] & mask:
                out[e.key] = ItemState(e.key, HIDDEN, flags=e.flags, date=row["date"])
                continue
            any_visible[ch.group] = True
            if e.kind == "bop_range":
                out[e.key] = ItemState(e.key, SHOWN, flags=e.flags, date=row["date"])
                continue
            failed = tuple(r for r, k in (("na", "na"), ("av", "av"), ("co", "co"))
                           if not row[k] & mask)
            if "na" in failed:
                st = RUNNING
            elif not failed:
                st = UNCHECKED if _PARTIAL & set(e.flags) else PRESS_NOW
            else:
                st = BLOCKED
            out[e.key] = ItemState(e.key, st, failed, e.flags, row["date"])
    # A decision category is drawn when its own clauses hold and it has a visible decision, or
    # it says visible_when_empty.
    for group, info in layout.groups.items():
        if info.get("screen") == "decisions" and group in shown:
            # A category's numbers probed on their own (no decision of it is probed): drawn only
            # when the category is drawn empty.
            shown[group] = shown[group] and (any_visible.get(group, False)
                                             or bool(info.get("when_empty")))
    for group, info in layout.groups.items():
        parent = info.get("shown_by")
        if parent and parent in layout.groups and parent != group:
            # Follows the category it is drawn in; a category not probed yet is not drawn.
            shown[group] = shown.get(group, True) and shown.get(parent, False)
    return out, shown


def newly_pressable(layout: Layout, before: SurfaceState, after: SurfaceState) -> list[str]:
    """Keys pressable in ``after`` that were not in ``before`` (both decoded on ``layout``)."""
    old, _ = decode(layout, before)
    new, shown = decode(layout, after)
    group = {e.key: ch.group for ch in layout.chunks for e in ch.entries}
    return [k for k, st in new.items() if st.state == PRESS_NOW and shown.get(group[k])
            and old.get(k, ItemState(k, UNKNOWN)).state not in (PRESS_NOW, UNKNOWN)]


# --- a fake game: what the script computes, for tests and the fake game ------------------------


def simulate(layout: Layout, truth: dict[str, dict], *, groups: dict[str, bool] | None = None,
             windows: dict[int, str | list[str]] | None = None, date: str = "1936.1.1", full: bool = True,
             previous: dict | None = None) -> tuple[list[str], dict]:
    """The lines the probe script would log for ``truth`` (key -> {vis, av, co, na} booleans; a
    missing item or ``vis`` is hidden, a missing av/co/na holds), with ``groups`` shown (default
    all), window values and the previous stored numbers (change-only). Returns (lines, the new
    stored numbers). A list row's number takes a list of row values. Mirrors probe_script (no
    ``surfb`` line)."""
    groups = groups or {}
    windows = windows or {}
    stored = dict(previous or {})
    tag, h = layout.tag, layout.playset_hash
    lines = [f"LLMB|v5|surfbegin|tag={tag}|h={h}|date={date}|full={1 if full else 0}"]
    for ch in layout.chunks:
        g = groups.get(ch.group, True)
        nums = {"g": 1 if g else 0, "v": 0, "a": 0, "o": 0, "n": 0}
        if g:
            for bit, e in enumerate(ch.entries):
                t = truth.get(e.key, {})
                if not t.get("vis", False):
                    continue
                nums["v"] += 1 << bit
                for role, s in (("av", "a"), ("co", "o"), ("na", "n")):
                    if t.get(role, True):
                        nums[s] += 1 << bit
        key = ("c", ch.c)
        if full or stored.get(key) != nums:
            stored[key] = nums
            lines.append(f"LLMB|v5|surf|tag={tag}|h={h}|c={ch.c}|g={nums['g']}.000|vis={nums['v']}.000|"
                         f"av={nums['a']}.000|co={nums['o']}.000|na={nums['n']}.000")
    for w in layout.windows:
        parent = layout.groups.get(w.group, {}).get("shown_by") or w.group
        if not (groups.get(w.group, True) and groups.get(parent, True)) or w.w not in windows:
            continue
        value = windows[w.w]
        if w.rows:
            from .modcontext.catalog import ROW_CAP

            for r, v in enumerate(list(value)[:ROW_CAP]):
                lines.append(f"LLMB|v5|surfw|tag={tag}|h={h}|w={w.w}|r={r}|v={v}")
            continue
        key = ("w", w.w)
        if not w.change_only or full or stored.get(key) != value:
            stored[key] = value
            lines.append(f"LLMB|v5|surfw|tag={tag}|h={h}|w={w.w}|v={value}")
    lines.append(f"LLMB|v5|surfend|tag={tag}|h={h}")
    return lines, stored
