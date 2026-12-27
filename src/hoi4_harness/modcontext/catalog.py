"""The surface catalog: every decision, custom-window button, focus-inlay button, scripted
diplomatic action, continuous focus, balance-of-power range and window-shown number a country
has in the merged playset (vanilla + mods, mods win), with what guards it and whether the
harness can do it exactly as a human would.

This is the read side of the generic surface layer (parity audit §4.1). It evaluates nothing:
every guard clause is kept as the script the game would run, so a press (``surface_ops``, PR 3b)
and a probe (``surface_probe``, PR 3c) can hand it to the game unchanged.

The item record and the catalog API below are FROZEN (docs/surface-catalog.md). Add a field with
a default if you must; never rename, retype or remove one, because 3b and 3c read them.

Fidelity verdicts:

* ``yes``: the harness runs the item's own guard, verbatim, and its own effect in the country's
  scope; the outcome is what the human's click gives.
* ``steered``: possible, but not as an exact press. Either the game's AI does it and the harness
  steers it (variable-gated ``ai_will_do`` / ``ai_desire``; the AI picks the moment), or the guard
  runs with a documented deviation (a UI-only ``is_ai = no`` stripped, a list row's value set by
  the harness). ``fidelity_reason`` says which.
* ``no``: refused, with the reason. Refused items stay listed so the model knows the window exists
  and why it cannot press it.

For the read kinds (``bop_range``, ``window_var``) the verdict is about seeing: ``yes`` when the
value can be logged as the screen shows it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from . import script as S
from .diplo_actions import DiploAction, parse_actions
from .gui import PLAYER_CONTEXTS, SELECTED_CONTEXTS, GuiButton, reach, ui_only, unscoped_prev
from .inlay import InlayWindow, parse_inlays, tree_inlays

#: Bumped when the item record or the JSON shape changes (it is part of the playset hash).
CATALOG_VERSION = 1

KINDS: tuple[str, ...] = ("decision", "targeted_decision", "gui_button", "inlay_button",
                          "scripted_diplo", "continuous_focus", "bop_range", "window_var")
PRESSABLE_KINDS = frozenset(KINDS[:6])
FIDELITY: tuple[str, ...] = ("yes", "steered", "no")
REACH: tuple[str, ...] = ("own", "targets_other", "global")
#: Clause scopes: the acting country, the target of a targeted item, a dynamic list's row.
SCOPES: tuple[str, ...] = ("ROOT", "target", "row")
#: How many rows of a list the surface probe logs per number (#662).
ROW_CAP = 20
#: An array the probe can name in a loop (``global.rom_partners``, ``ROOT.arr``, ``arr``).
_ROW_ARRAY = re.compile(r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*$")
#: Placeholders in ``SurfaceItem.action`` that the press fills in.
TARGET = "$TARGET$"

#: The folders the catalog reads; the playset hash covers exactly these.
READ_FOLDERS: tuple[tuple[str, str], ...] = (
    ("common/decisions", "*.txt"), ("common/scripted_guis", "*.txt"),
    ("common/focus_inlay_windows", "*.txt"), ("common/scripted_diplomatic_actions", "*.txt"),
    ("common/continuous_focus", "*.txt"), ("common/bop", "*.txt"),
    ("common/scripted_effects", "*.txt"), ("common/national_focus", "*.txt"),
    ("interface", "*.gui"), ("localisation", "*.yml"),
)

#: Folders hashed by file size and time rather than content (they are large).
_STAT_FOLDERS = frozenset({"interface", "localisation", "common/national_focus"})
_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")
_VAR = re.compile(r"\[\?([^\]|]+)(?:\|[^\]]*)?\]")
_GETTER = re.compile(r"\[(?!\?)([A-Za-z_][\w.@:]*)\]")
#: Getters that only name or decorate (a flag, a name): not a number the window shows.
_NAMING = re.compile(r"(^|\.)(Get(Name|NameDef|NameDefCap|NameWithFlag|Adjective|AdjectiveCap|Flag|"
                     r"Leader|RulingParty|PartyName|Tag|Id))$", re.I)
_IDENT = re.compile(r"^[A-Za-z_][\w.@:^]*$")
#: ``@NAME = 25`` at the top of a decisions file.
_CONST = re.compile(r"(?m)^\s*@(\w+)\s*=\s*(-?\d+(?:\.\d+)?)\b")
#: A cost the game reads from a variable: ``SOV_cost``, ``var:x``, ``x?50``, ``ROOT.x``,
#: ``constant:x`` (dynamic_variables and script_concept documentation).
_VAR_COST = re.compile(r"^(?:var:)?(?P<ref>(?:constant:)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*"
                       r"(?:\?-?\d+(?:\.\d+)?)?)$")
#: An array (or continent) name the harness writes into a guard: ``controlled_states``,
#: ``ROOT.allies``, ``global.majors``, ``CHI.core_states``.
_ARRAY = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_]\w*)*$")
#: ``state_target`` values that narrow the states offered (decisions documentation), as a test
#: in the state's scope (ROOT stays the deciding country there).
_STATE_TARGET = {"any_owned_state": "is_owned_by = ROOT", "any_controlled_state": "is_controlled_by = ROOT"}
#: ``.gui`` keys are case-insensitive (vanilla writes both instantTextboxType and instantTextBoxType).
_GUI_TEXT_KEYS = frozenset({"text", "buttontext", "pdx_tooltip", "pdx_tooltip_delayed", "tooltip",
                            "tooltiptext"})
_ELEMENT_KEYS = frozenset({"containerwindowtype", "buttontype", "icontype", "instanttextboxtype",
                           "textboxtype", "gridboxtype", "listboxtype", "checkboxtype",
                           "editboxtype", "smoothlistboxtype", "extendedscrollbartype",
                           "overlappingelementsboxtype", "scrollbartype", "progressbartype"})


# --- the frozen records ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Clause:
    """One guard clause, verbatim. A press emits clauses in order and logs the first that fails."""

    #: Where it comes from: ``category.allowed``, ``allowed``, ``visible``, ``available``,
    #: ``custom_cost_trigger``, ``cost``, ``not_active``, ``target_trigger``, ``window.visible``,
    #: ``element.visible``, ``click_enabled``, ``focus_tree``, ``inlay.visible``, ``selectable``,
    #: ``can_be_sent``, ``range``.
    label: str
    #: The script, one line (``script.inline``): what goes inside ``limit = { ... }``.
    script: str
    #: A short readable rendering for people (``script.readable``).
    readable: str = ""
    #: The scope the clause runs in: one of ``SCOPES``.
    scope: str = "ROOT"

    def to_dict(self) -> dict:
        return {"label": self.label, "script": self.script, "readable": self.readable,
                "scope": self.scope}


@dataclass(frozen=True)
class Cost:
    political_power: float = 0.0
    command_power: float = 0.0
    #: A continuous focus's daily political power, charged by the game.
    daily_political_power: float = 0.0
    #: Resources the item's own effect takes (``add_political_power = -75`` in a click effect):
    #: charged by the effect, so the press must not charge them again.
    paid_by_effect: tuple[str, ...] = ()
    #: A cost written as a script value or variable: the harness cannot test it.
    raw: str | None = None
    #: The localisation key of a custom cost's text.
    text: str | None = None
    unchecked: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        out = {"political_power": self.political_power, "command_power": self.command_power,
               "daily_political_power": self.daily_political_power,
               "paid_by_effect": list(self.paid_by_effect), "raw": self.raw, "text": self.text,
               "unchecked": list(self.unchecked)}
        return {k: v for k, v in out.items() if v not in (0.0, None, [])}


@dataclass(frozen=True)
class SurfaceItem:
    kind: str
    #: The string the model uses: a decision id, ``<gui>.<button key>``, ``<inlay>.<button>``,
    #: a diplomatic action key, a continuous focus id, ``<bar>.<range>``, ``<window>.<binding>``.
    id: str
    tag: str
    #: The decision category, scripted GUI, inlay window, focus palette or bar it belongs to.
    group: str
    label: str = ""
    description: str = ""
    group_label: str = ""
    #: ``vanilla`` or the mod's name (the layer the definition came from).
    source: str = "vanilla"
    #: The definition's file, relative to its root (posix).
    file: str = ""
    guard: tuple[Clause, ...] = ()
    #: The script a press runs after its guard holds, cost charge excluded; ``$TARGET$`` stands
    #: for the target of a targeted item. Empty when nothing can run it (steered, no, read kinds).
    action: str = ""
    #: The item's own effect, verbatim (complete_effect, click effect, select_effect).
    effect: str = ""
    cost: Cost = Cost()
    #: ``own`` | ``targets_other`` | ``global`` (``REACH``), from the effect and the scripted
    #: effects it calls (``gui.reach``).
    reach: str = "own"
    reach_detail: tuple[str, ...] = ()
    fidelity: str = "yes"
    fidelity_reason: str = ""
    #: Refused only because it reaches beyond the country; ``allow_global`` would allow it.
    needs_allow_global: bool = False
    #: Guard clauses removed on purpose (only the UI-only ``is_ai = no``), as written.
    stripped: tuple[str, ...] = ()
    #: Arguments a press needs: ``target`` (a tag or state id), ``row`` (a dynamic list row).
    args: tuple[str, ...] = ()
    #: The static targets of a targeted item (tags or state ids), when the files list them.
    targets: tuple[str, ...] = ()
    #: The array a dynamic list iterates, for ``row`` items (``global.rom_diplomacy_partners``).
    row_array: str | None = None
    #: The game's own AI hook for it: ``ai_will_do``, ``ai_weights``, ``ai_desire`` or None.
    ai_hook: str | None = None
    #: The window says the game's AI never uses it (``ai_enabled = { always = no }``).
    ai_disabled: bool = False
    #: The ``.gui`` container (``window_name``) and element the item is drawn as.
    window: str | None = None
    element: str | None = None
    gui_file: str | None = None
    #: Kind-specific facts (bop: min, max, side, modifiers; window_var: binding, via, loc_key).
    extra: Mapping = field(default_factory=dict, compare=False, hash=False)

    @property
    def key(self) -> str:
        """Unique within a country's catalog."""
        return f"{self.kind}:{self.id}"

    @property
    def pressable(self) -> bool:
        return self.kind in PRESSABLE_KINDS and self.fidelity != "no"

    def to_dict(self) -> dict:
        out = {
            "kind": self.kind, "id": self.id, "key": self.key, "tag": self.tag, "group": self.group,
            "label": self.label, "description": self.description, "group_label": self.group_label,
            "source": self.source, "file": self.file,
            "guard": [c.to_dict() for c in self.guard], "action": self.action,
            "effect": self.effect, "cost": self.cost.to_dict(), "reach": self.reach,
            "reach_detail": list(self.reach_detail), "fidelity": self.fidelity,
            "fidelity_reason": self.fidelity_reason, "needs_allow_global": self.needs_allow_global,
            "stripped": list(self.stripped), "args": list(self.args), "targets": list(self.targets),
            "row_array": self.row_array, "ai_hook": self.ai_hook, "ai_disabled": self.ai_disabled,
            "window": self.window, "element": self.element, "gui_file": self.gui_file,
            "extra": dict(self.extra),
        }
        return out


# --- small helpers ------------------------------------------------------------------------------


def _clause(label: str, nodes: list, scope: str = "ROOT") -> Clause:
    return Clause(label, S.inline(nodes), S.readable(nodes), scope)


def _reach_class(nodes: list, scripted: dict[str, list], tags: set[str], own: str
                 ) -> tuple[str, tuple[str, ...], list[str]]:
    found = reach(nodes, scripted, tags, own)
    detail = tuple(sorted(set(found.global_)))
    if any(not d.endswith("'s scope") for d in detail):
        return "global", detail, found.opaque
    detail = tuple(sorted(set(detail) | set(_extra_reach(nodes, scripted, tags, own))))
    if detail:
        return "targets_other", detail, found.opaque
    return "own", detail, found.opaque


def _strip_is_ai(nodes: list) -> tuple[list, list[str]]:
    """``nodes`` without top-level ``is_ai = no`` (a UI-only test: the country the harness drives
    is an AI country to the game), and what was removed."""
    kept, gone = [], []
    for node in nodes:
        if node[0] == "is_ai" and node[2] == "no":
            gone.append("is_ai = no")
        else:
            kept.append(node)
    return kept, gone


def _mentions_is_ai(nodes) -> bool:
    return any(k == "is_ai" or (isinstance(v, list) and _mentions_is_ai(v)) for k, _o, v in nodes)


def _words(nodes) -> set[str]:
    from .gui import _words as words

    return words(nodes)


def _bindings(text: str) -> list[tuple[str, str]]:
    """(``var``|``getter``, name) for each binding in a localised or ``.gui`` string."""
    out = [("var", m.strip()) for m in _VAR.findall(text)]
    out += [("getter", m) for m in _GETTER.findall(text) if not _NAMING.search(m)]
    return out


def _paid(nodes: list) -> tuple[str, ...]:
    """What an effect takes from the country (negative political power included)."""
    from .surface import _paid_resources

    found = list(_paid_resources(nodes))

    def walk(items) -> None:
        for key, _op, value in items:
            if isinstance(value, list):
                walk(value)
            elif key == "add_political_power" and (S.number(value) or 0) < 0:
                if "political power" not in found:
                    found.insert(0, "political power")

    walk(nodes)
    return tuple(found)


_FROM_ANY = re.compile(r"(^|[.:@])FROM($|[.@])")
#: Country/state iterators that stay inside the country: everything else reaches others.
_OWN_ITERATORS = re.compile(r"^(every|random)_(owned_state|controlled_state|core_state|"
                            r"owned_controlled_state|army_leader|navy_leader|unit_leader|"
                            r"character|country_division|operative|scientist|subject_of_mine)$")
_ITERATOR = re.compile(r"^(every|random)_\w+$")


def reads_from(nodes) -> bool:
    """``FROM`` anywhere in keys or values: bare, ``FROM.owner``, ``var:FROM.x``, ``..._@FROM``."""
    for key, _op, value in nodes:
        if isinstance(key, str) and _FROM_ANY.search(key):
            return True
        if isinstance(value, str) and _FROM_ANY.search(value):
            return True
        if isinstance(value, list) and reads_from(value):
            return True
    return False


def _extra_reach(nodes, scripted: dict[str, list], tags: set[str], own: str,
                 depth: int = 0, seen: frozenset = frozenset()) -> list[str]:
    """What ``gui.reach`` does not flag: iterators over other countries or states, a ``target``
    argument naming another country, and dynamic scopes (``var:``, ``event_target:``, FROM,
    PREV, owner, controller, a state id)."""
    out: list[str] = []
    for key, _op, value in nodes:
        if key in (None, "limit"):
            continue
        if _ITERATOR.match(key) and not _OWN_ITERATORS.match(key) and key not in (
                "every_country", "random_country", "every_other_country", "random_other_country",
                "every_possible_country", "every_state", "random_state"):
            out.append(key)
        elif key == "target" and isinstance(value, str) and value not in (own, "ROOT", "THIS"):
            out.append(f"target = {value}")
        elif isinstance(value, list) and (key.startswith(("var:", "event_target:")) or key.isdigit()
                                          or key in ("FROM", "PREV", "owner", "controller")):
            out.append(f"{key} scope")
        if isinstance(value, list):
            out += _extra_reach(value, scripted, tags, own, depth, seen)
        if key in scripted and value == "yes" and key not in seen and depth < 8:
            out += _extra_reach(scripted[key], scripted, tags, own, depth + 1, seen | {key})
    return out


def _from_as_target(nodes: list) -> tuple[list, bool]:
    """``nodes`` with ``FROM`` (the target, in a targeted decision's triggers) written as
    ``$TARGET$``; False when ``FROM`` is used in a form that cannot be rewritten (``FROM.owner``,
    ``FROM.FROM``)."""
    ok = True

    def walk(items) -> list:
        nonlocal ok
        out = []
        for key, op, value in items:
            if isinstance(key, str) and key.startswith("FROM."):
                ok = False
            if isinstance(value, str) and value.startswith("FROM."):
                ok = False
            new_key = TARGET if key == "FROM" else key
            if isinstance(value, list):
                new_value = walk(value)
            else:
                new_value = TARGET if value == "FROM" else value
            out.append((new_key, op, new_value))
        return out

    rewritten = walk(nodes)
    return rewritten, ok and not reads_from(rewritten)


def playset_hash(playset, folders: Iterable[tuple[str, str]] = READ_FOLDERS) -> str:
    """A short hash of every file the catalog reads, by layer and content, plus the catalog
    version: two catalogs with the same hash read the same script."""
    digest = hashlib.sha1(f"surface-catalog v{CATALOG_VERSION}".encode())
    roots = [str(playset.game_dir)] + [str(m.path) for m in playset.mods]
    for folder, pattern in folders:
        bulky = folder in _STAT_FOLDERS
        for path in playset.layered(folder, pattern):
            text = str(path)
            if folder == "localisation" and "english" not in text.replace("\\", "/").lower():
                continue                     # only English is read
            rel = text
            for root in roots:
                if text.startswith(root):
                    rel = os.path.relpath(text, root).replace("\\", "/")
            digest.update(rel.encode("utf-8"))
            digest.update(b"\x00")
            if bulky:
                # Tens of MB of text: size and modification time stand for the content.
                stat = path.stat()
                digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode())
            else:
                digest.update(path.read_bytes())
            digest.update(b"\x01")
    return digest.hexdigest()[:16]


# --- the .gui files -----------------------------------------------------------------------------


@dataclass
class GuiContainer:
    name: str
    file: str
    #: Every element (any depth) by name -> its type.
    elements: dict[str, str] = field(default_factory=dict)
    #: (element, text) for every text-bearing field at any depth.
    texts: list[tuple[str, str]] = field(default_factory=list)


def _walk_container(body: list, out: GuiContainer, owner: str) -> None:
    for key, _op, value in body:
        low = (key or "").lower()
        if low in _ELEMENT_KEYS and isinstance(value, list):
            name = S.text(value, "name") or ""
            if name:
                out.elements.setdefault(name, key)
            _walk_container(value, out, name or owner)
        elif low in _GUI_TEXT_KEYS and isinstance(value, str):
            out.texts.append((owner, value))


def _file_boxes(path) -> tuple:
    """Every named ``containerWindowType`` block of one ``.gui`` file, at any depth, in the
    file's order, as ``(name, elements, texts)`` rows; and whether every name stands in the
    file's text as written (the reader below skipped a file in which no wanted name stood)."""
    raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    rows: list = []

    def visit(nodes) -> None:
        for key, _op, value in nodes:
            if not isinstance(value, list):
                continue
            if (key or "").lower() == "containerwindowtype":
                name = S.text(value, "name")
                if name is not None:
                    box = GuiContainer(name, "")
                    _walk_container(value, box, name)
                    rows.append((name, box.elements, box.texts))
            visit(value)

    visit(S.parse(raw))
    return all(name in raw for name, _elements, _texts in rows), rows


def gui_index(playset) -> dict[str, tuple] | None:
    """Every ``containerWindowType`` block of the merged ``interface`` files by name, as
    ``(file, elements, texts)``: the last block of a name wins, and the names stand in the
    order they were first met, which is what reading the files for those names gives (#1093:
    the catalog asked window by window, and each question read all 502 files of KaiserreduX).
    Each file's blocks come from the cache while the file is unchanged. None when a file names
    a block in a way its text does not show: then the files are read as before."""
    from .. import gencache

    index: dict[str, tuple] = {}
    for path in playset.layered("interface", "*.gui"):
        plain, rows = gencache.of_file("gui_boxes", path, lambda path=path: _file_boxes(path))
        if not plain:
            return None
        for name, elements, texts in rows:
            index[name] = (path.name, elements, texts)
    gencache.flush()
    return index


_UNREAD = object()


def gui_containers(playset, wanted: set[str], index=_UNREAD) -> dict[str, GuiContainer]:
    """The ``containerWindowType`` blocks named in ``wanted``, from the merged ``interface``
    files (a container nested inside another is found too). ``index``: :func:`gui_index` when
    the caller keeps one; without one it is read from the cache, or with the cache off the
    files are read for these names alone, as they always were."""
    from .. import gencache

    found: dict[str, GuiContainer] = {}
    if not wanted:
        return found
    if index is _UNREAD:
        index = gui_index(playset) if gencache.enabled() else None
    if index is not None:
        for name, (file, elements, texts) in index.items():
            if name in wanted:
                found[name] = GuiContainer(name, file, dict(elements), list(texts))
        return found
    for path in playset.layered("interface", "*.gui"):
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
        if not any(name in raw for name in wanted):
            continue
        _visit(S.parse(raw), path.name, wanted, found)
    return found


def _visit(nodes, file: str, wanted: set[str], found: dict[str, GuiContainer]) -> None:
    for key, _op, value in nodes:
        if not isinstance(value, list):
            continue
        if (key or "").lower() == "containerwindowtype":
            name = S.text(value, "name")
            if name in wanted:
                box = GuiContainer(name, file)
                _walk_container(value, box, name)
                found[name] = box
        _visit(value, file, wanted, found)


# --- the catalog --------------------------------------------------------------------------------


class SurfaceCatalog:
    """What each country can press, read and see in custom windows, from a ``ModContext``.

    Items are built per country on first use and kept. Row order within ``items(tag)`` is
    stable for a given playset hash (kind order, then group, then id): 3b numbers rows from it.
    """

    def __init__(self, ctx, *, allow_global: bool = False, allow_cheats: bool | None = None):
        self.ctx = ctx
        self.playset = ctx.playset
        self.allow_global = allow_global
        #: Cheat and debug tools (cheats.py, #650) are refused unless this is set.
        #: None: the environment decides (``HOI4_ALLOW_CHEATS=1``), so every catalog the
        #: harness builds follows one switch.
        self.allow_cheats = (os.environ.get("HOI4_ALLOW_CHEATS", "") in ("1", "yes", "true")
                             if allow_cheats is None else allow_cheats)
        self._per_tag: dict[str, list[SurfaceItem]] = {}
        self._hash: str | None = None
        self._roots = [(str(self.playset.game_dir), "vanilla")] + [
            (str(m.path), m.name) for m in self.playset.mods]

    @classmethod
    def from_paths(cls, game_dir, mod_dirs: Iterable = (), dlc=None, **kw) -> SurfaceCatalog:
        """A catalog for the install at ``game_dir`` plus mod folders (or ``.mod`` descriptors)
        given by path, in load order (later wins). The install is only read."""
        from ..identifiers import IdentifierIndex, Playset

        playset = Playset.from_paths(Path(game_dir), [Path(m) for m in mod_dirs], dlc=dlc)
        return cls(IdentifierIndex.build(playset).mod_context(), **kw)

    # --- public API (frozen) ---------------------------------------------------------------

    @property
    def playset_hash(self) -> str:
        if self._hash is None:
            self._hash = playset_hash(self.playset)
        return self._hash

    def items(self, tag: str) -> list[SurfaceItem]:
        tag = tag.upper()
        if tag not in self._per_tag:
            from .. import gencache

            # #823: one country's items are the playset's alone (12 s and more at a start)
            ps = gencache.playset_key(self.ctx) if type(self) is SurfaceCatalog else None
            key = ps and gencache.digest(ps, tag, self.allow_global, self.allow_cheats)
            self._per_tag[tag] = gencache.memo("surface_items", key, lambda: self._build(tag))
        return self._per_tag[tag]

    def item(self, tag: str, ident: str) -> SurfaceItem | None:
        """By ``id`` or ``key``; an id shared by two kinds returns the first in row order."""
        for it in self.items(tag):
            if ident in (it.key, it.id):
                return it
        return None

    def pressable(self, tag: str) -> list[SurfaceItem]:
        return [it for it in self.items(tag) if it.pressable]

    def groups(self, tag: str) -> dict[str, list[SurfaceItem]]:
        out: dict[str, list[SurfaceItem]] = {}
        for it in self.items(tag):
            out.setdefault(it.group, []).append(it)
        return out

    def counts(self, tag: str) -> dict[str, dict[str, int]]:
        """kind -> {total, yes, steered, no} for one country."""
        out = {k: {"total": 0, "yes": 0, "steered": 0, "no": 0} for k in KINDS}
        for it in self.items(tag):
            out[it.kind]["total"] += 1
            out[it.kind][it.fidelity] += 1
        return out

    def definitions(self) -> dict[str, int]:
        """How many of each kind the playset defines, for all countries together (a GUI button
        is counted once per window, not per country)."""
        decisions = self.ctx.decisions().values()
        return {
            "decision": sum(1 for d in decisions if d.kind == "decision"),
            "targeted_decision": sum(1 for d in decisions if d.kind == "targeted"),
            "mission": sum(1 for d in decisions if d.kind == "mission"),
            "gui_button": sum(len(g.buttons) for g in self.ctx.guis().values()),
            "scripted_gui": len(self.ctx.guis()),
            "inlay_window": len(self.inlays()),
            "inlay_button": sum(len(w.buttons) for w in self.inlays().values()),
            "scripted_diplo": len(self.diplo_actions()),
            "continuous_focus": len(self.continuous_focuses()),
            "bop_bar": len(self.ctx.balances()),
            "bop_range": sum(len(b.ranges) for b in self.ctx.balances().values()),
        }

    def to_json(self, tag: str) -> dict:
        return {"version": CATALOG_VERSION, "playset": self.playset.name,
                "playset_hash": self.playset_hash, "tag": tag.upper(),
                "items": [it.to_dict() for it in self.items(tag)]}

    def dumps(self, tag: str) -> str:
        return json.dumps(self.to_json(tag), indent=1, sort_keys=False)

    # --- sources ---------------------------------------------------------------------------

    def _rel(self, path: Path) -> str:
        text = str(path)
        best = text
        for root, _name in self._roots:
            if text.startswith(root):
                best = os.path.relpath(text, root)
        return best.replace("\\", "/")

    def _memo(self, key: str, build):
        return self.ctx._memo("catalog:" + key, build)

    def inlays(self) -> dict[str, InlayWindow]:
        def build() -> dict:
            found: dict[str, InlayWindow] = {}
            for path in self.ctx._files("common/focus_inlay_windows"):
                found.update(parse_inlays(self.ctx._read(path), self.ctx._source(path), self._rel(path)))
            for path in self.ctx._files("common/national_focus"):
                raw = path.read_text(encoding="utf-8-sig", errors="replace")
                if "inlay_window" not in raw:
                    continue
                for tree, ids in tree_inlays(S.parse(raw)).items():
                    for ident in ids:
                        if ident in found and tree not in found[ident].trees:
                            found[ident].trees.append(tree)
            return found

        return self._memo("inlays", build)

    def diplo_actions(self) -> dict[str, DiploAction]:
        def build() -> dict:
            found: dict[str, DiploAction] = {}
            for path in self.ctx._files("common/scripted_diplomatic_actions"):
                found.update(parse_actions(self.ctx._read(path), self.ctx._source(path), self._rel(path)))
            return found

        return self._memo("diplo", build)

    def continuous_focuses(self) -> dict[str, dict]:
        """focus id -> {palette, palette_default, spec, source, file}."""
        def build() -> dict:
            found: dict[str, dict] = {}
            for path in self.ctx._files("common/continuous_focus"):
                source, rel = self.ctx._source(path), self._rel(path)
                for key, _op, body in self.ctx._read(path):
                    if key != "continuous_focus_palette" or not isinstance(body, list):
                        continue
                    palette = S.text(body, "id") or ""
                    for spec in S.blocks(body, "focus"):
                        ident = S.text(spec, "id")
                        if ident:
                            found[ident] = {"palette": palette, "spec": spec, "source": source,
                                            "file": rel,
                                            "palette_default": S.text(body, "default") == "yes"}
            return found

        return self._memo("continuous", build)

    def decision_specs(self) -> dict[str, tuple[list, str]]:
        """decision id -> (its block, its file): the effects ``Decision`` does not keep."""
        def build() -> dict:
            found: dict[str, tuple[list, str]] = {}
            for path in self.ctx._files("common/decisions"):
                if "/categories/" in path.as_posix():
                    continue
                rel = self._rel(path)
                for _cat, _op, body in self.ctx._read(path):
                    if isinstance(body, list):
                        for key, _o, spec in body:
                            if key and isinstance(spec, list):
                                found[key] = (spec, rel)
            return found

        return self._memo("decision_specs", build)

    def file_constants(self) -> dict[str, dict[str, float]]:
        """decision file -> its ``@NAME = number`` constants (file-local, the script macro the
        decisions documentation allows in ``cost``; #649)."""
        def build() -> dict:
            found: dict[str, dict[str, float]] = {}
            for path in self.ctx._files("common/decisions"):
                raw = path.read_text(encoding="utf-8-sig", errors="replace")
                if "@" not in raw:
                    continue
                consts = {m.group(1): float(m.group(2)) for m in _CONST.finditer(raw)}
                if consts:
                    found[self._rel(path)] = consts
            return found

        return self._memo("file_constants", build)

    def cheat_mods(self) -> dict[str, str]:
        """mod name -> why the mod is a cheat or debug tool (#650)."""
        from . import cheats

        return self._memo("cheat_mods", lambda: cheats.cheat_mods(self.playset))

    def _no_cheats(self, items: list[SurfaceItem]) -> list[SurfaceItem]:
        """``items`` with each cheat or debug tool refused, unless ``allow_cheats`` (#650)."""
        from . import cheats

        if self.allow_cheats:
            return items
        live = [it for it in items if it.fidelity != "no"]
        if not live:
            return items
        mods = self.cheat_mods()
        names = self.ctx.names({k for it in live for k in (it.id, it.group, it.window) if k})
        out = []
        for it in items:
            why = cheats.cheat_item(it, names, mods) if it.fidelity != "no" else ""
            if why:
                it = _replace(it, fidelity="no", fidelity_reason=cheats.refusal(why), action="",
                              extra={**(it.extra or {}), "cheat": why})
            out.append(it)
        return out

    def _gui_files(self) -> dict[str, str]:
        def build() -> dict:
            out: dict[str, str] = {}
            for path in self.ctx._files("common/scripted_guis"):
                for key, _op, body in self.ctx._read(path):
                    if key == "scripted_gui" and isinstance(body, list):
                        for name, _o, spec in body:
                            if name and isinstance(spec, list):
                                out[name] = self._rel(path)
            return out

        return self._memo("gui_files", build)

    def _gui_specs(self) -> dict[str, list]:
        """gui id -> its block: the ``dynamic_lists`` and ``properties`` ``Gui`` does not keep."""
        def build() -> dict:
            out: dict[str, list] = {}
            for path in self.ctx._files("common/scripted_guis"):
                for key, _op, body in self.ctx._read(path):
                    if key == "scripted_gui" and isinstance(body, list):
                        for name, _o, spec in body:
                            if name and isinstance(spec, list):
                                out[name] = spec
            return out

        return self._memo("gui_specs", build)

    def containers(self, names: set[str]) -> dict[str, GuiContainer]:
        have: dict[str, GuiContainer] = self.ctx._cache.setdefault("catalog:containers", {})
        missed: set[str] = self.ctx._cache.setdefault("catalog:containers_missed", set())
        missing = names - have.keys() - missed
        if missing:
            if "catalog:gui_index" not in self.ctx._cache:
                self.ctx._cache["catalog:gui_index"] = gui_index(self.playset)
            found = gui_containers(self.playset, missing, self.ctx._cache["catalog:gui_index"])
            have.update(found)
            missed |= missing - found.keys()
        return {n: have[n] for n in names if n in have}

    def _raw_loc(self, keys: set[str]) -> dict[str, str]:
        have: dict[str, str] = self.ctx._cache.setdefault("catalog:raw_loc", {})
        missed: set[str] = self.ctx._cache.setdefault("catalog:raw_loc_missed", set())
        missing = keys - have.keys() - missed
        if missing:
            found = self.ctx.raw_english(missing)      # the process's one table (#1093)
            for k in sorted(found):
                have[k] = found[k]
            missed |= missing - found.keys()
        return {k: have[k] for k in keys if k in have}

    # --- building one country --------------------------------------------------------------

    def _build(self, tag: str) -> list[SurfaceItem]:
        items: list[SurfaceItem] = []
        items += self._decisions(tag)
        guis = self._guis_for(tag)
        items += self._gui_buttons(tag, guis)
        inlays = self._inlays_for(tag)
        items += self._inlay_buttons(tag, inlays)
        items += self._diplo(tag)
        items += self._continuous(tag)
        items += self._bop(tag)
        items += self._window_vars(tag, guis, inlays)
        return self.labelled(items)

    def labelled(self, items: list[SurfaceItem]) -> list[SurfaceItem]:
        """``items`` with their English names filled in, in the stable row order (kind, group,
        id). ``_build`` and the atlas (``atlas.py``) both name items this way."""
        names = self.ctx.names({k for it in items for k in (it.id, f"{it.id}_desc", it.group,
                                                             it.element or "")} - {""})
        out = []
        for it in items:
            label = it.label or names.get(it.id, "") or names.get(it.element or "", "")
            desc = it.description or names.get(f"{it.id}_desc", "")
            group_label = it.group_label or names.get(it.group, "")
            out.append(_replace(it, label=label, description=desc, group_label=group_label))
        order = {k: i for i, k in enumerate(KINDS)}
        out.sort(key=lambda it: (order[it.kind], it.group, it.id))
        return out

    def _verdict_from_reach(self, reach_class: str, detail) -> tuple[str, str, bool]:
        if reach_class != "own" and not self.allow_global:
            return ("no", "it changes more than this country (" + ", ".join(list(detail)[:4])
                    + "): pressing it would change other players' game. Allowed only with "
                    "allow_global", True)
        return "yes", "", False

    # decisions

    def _decisions(self, tag: str, only=None) -> list[SurfaceItem]:
        """The decision items of ``tag``; ``only``: these decisions (the atlas builds each
        definition once, for a country that owns it) instead of ``decision_for(tag)``."""
        from ..dlc import needs_message

        categories = self.ctx.categories()
        specs = self.decision_specs()
        scripted = self.ctx.scripted_effects()
        tags = set(self.ctx.index.tags)
        out = []
        for d in (self.ctx.decision_for(tag) if only is None else only):
            spec, rel = specs.get(d.id, ([], ""))
            category = categories.get(d.category)
            guard: list[Clause] = []
            if category is not None:
                if category.allowed:
                    guard.append(_clause("category.allowed", category.allowed))
                if category.visible:
                    guard.append(_clause("category.visible", category.visible))
            targeted = d.kind == "targeted"
            rewritable = True
            root_trigger = S.block(spec, "target_root_trigger") or []
            for label, nodes in (("target_root_trigger", root_trigger), ("allowed", d.allowed),
                                 ("visible", d.visible), ("available", d.available),
                                 ("custom_cost_trigger", d.custom_cost_trigger),
                                 ("target_trigger", d.target_trigger if targeted else [])):
                if not nodes:
                    continue
                if targeted:
                    # Targeted triggers run in the country's scope with FROM = the target (the
                    # decisions documentation): the press names the target in FROM's place.
                    nodes, ok = _from_as_target(nodes)
                    rewritable = rewritable and ok
                guard.append(_clause(label, nodes))
            cost_pp = d.cost or 0.0
            cost_raw, cost_var = d.cost_raw, None
            if cost_raw is not None and cost_raw.startswith("@"):
                # a file constant: the number it stands for (#649)
                value = self.file_constants().get(rel, {}).get(cost_raw[1:])
                if value is not None:
                    cost_pp, cost_raw = value, None
            if cost_raw is not None and (held := _VAR_COST.match(cost_raw)):
                # a variable cost: the screen greys the decision out below what the variable holds;
                # political_power is a country dynamic variable, so the same test runs live (#649)
                cost_var = held.group("ref")
                guard.append(Clause("cost", "check_variable = { var = political_power value = "
                                    f"{cost_var} compare = greater_than_or_equals }}",
                                    f"political power at least the value of {cost_var}"))
            if cost_pp > 0:
                guard.append(Clause("cost", f"has_political_power > {cost_pp - 0.01:g}",
                                    f"political power at least {cost_pp:g}"))
            if not targeted:
                guard.append(Clause("not_active", f"NOT = {{ has_decision = {d.id} }}",
                                    "not already running"))
            # common/decisions/_documentation.md names the key state_trigger, but every vanilla
            # file writes state_target; reading only the documented name
            # took state-targeted decisions for country-targeted ones, and the probe looped them
            # over countries with state triggers inside (is_capital in a country scope, #427).
            state_trigger = S.text(spec, "state_target") or S.text(spec, "state_trigger")
            if targeted and d.targets and all(t.isdigit() for t in d.targets):
                state_trigger = state_trigger or "yes"
            target_array = S.text(spec, "target_array") if targeted else None
            dynamic_list = targeted and S.text(spec, "targets_dynamic") == "yes" and bool(d.targets)
            if targeted:
                if d.targets:
                    # targets_dynamic: the listed tags and the dynamic countries made from them
                    # (civil-war copies), so the test is original_tag (#648)
                    word = "original_tag" if dynamic_list else "tag"
                    test = " ".join(f"state = {t}" if t.isdigit() else f"{word} = {t}" for t in d.targets)
                    guard.append(Clause("target_in_list", f"OR = {{ {test} }}",
                                        "the target is one of " + ", ".join(d.targets)
                                        + (" or a country made from one" if dynamic_list else ""),
                                        "target"))
                if target_array and _ARRAY.match(target_array):
                    # the game offers the array's members, read in the deciding country's scope;
                    # the press writes state = N for a state target (surface_ops.guarded)
                    guard.append(Clause("target_in_array",
                                        f"any_of_scopes = {{ array = {target_array} tag = {TARGET} }}",
                                        f"the target is in {target_array}"))
                state_test = _STATE_TARGET.get(state_trigger or "")
                if state_test is None and state_trigger and state_trigger not in ("yes", "any", "no") \
                        and _ARRAY.match(state_trigger):
                    state_test = f"is_on_continent = {state_trigger}"
                if state_test:
                    guard.append(Clause("state_target", state_test,
                                        f"state_target = {state_trigger}", "target"))
                # exists is a country trigger: a state target has no such test (195 = { exists =
                # yes } is "Invalid scope type for trigger exists" at load, #427)
                if S.text(spec, "target_non_existing") != "yes" and state_trigger in (None, "no"):
                    guard.append(Clause("target_exists", "exists = yes", "the target exists", "target"))
            effect_nodes = [n for k in ("complete_effect", "remove_effect") for n in (S.block(spec, k) or [])]
            reach_class, detail, _opaque = _reach_class(effect_nodes, scripted, tags, tag)
            if targeted and reach_class == "own":
                reach_class = "targets_other"
            unchecked = [S.COST_MODIFIER_NOTE.format(
                names="political_power_cost, decision cost factors a focus or idea adds")]
            if d.fire_only_once:
                unchecked.append("fire_only_once: no trigger says it was taken before")
            if d.days_re_enable:
                unchecked.append(f"the {d.days_re_enable}-day cooldown after a take")
            cost = Cost(political_power=max(cost_pp, 0.0), paid_by_effect=d.pays, raw=cost_raw,
                        text=d.custom_cost_text, unchecked=tuple(unchecked))
            fidelity, why = "yes", ""
            every = [n for c in (d.allowed, d.visible, d.available, d.custom_cost_trigger) for n in c]
            gone = self.ctx.decision_needs(d)
            if not _SAFE.match(d.id):
                fidelity, why = "no", "its id has characters the harness will not write into script"
            elif d.kind == "mission":
                fidelity, why = "no", "a mission: the game activates it, a player cannot take it"
            elif gone:
                fidelity, why = "no", needs_message(f"Decision '{d.id}'", gone)
            elif d.inert:
                fidelity, why = "no", ("it has no effect block of its own (an information line or a "
                                       "spacer in a custom window): taking it changes nothing")
            elif d.blocked:
                fidelity, why = "no", ("its available block is `always = no`: drawn, never takeable")
            elif cost_raw is not None and cost_var is None:
                fidelity, why = "no", (f"its cost is the script value '{cost_raw}', which the "
                                       "harness cannot evaluate, so it cannot be charged")
            elif cost_pp < 0:
                fidelity, why = "no", "a negative cost"
            elif d.pays and not d.custom_cost_trigger:
                fidelity, why = "no", ("its own effect takes " + ", ".join(d.pays) + " but it names no "
                                       "custom_cost_trigger, so nothing tests the country can pay")
            elif not targeted and reads_from(every):
                fidelity, why = "no", ("its conditions read FROM, which has no value outside the "
                                       "decisions screen")
            elif unscoped_prev(every + list(d.target_trigger) + root_trigger):
                fidelity, why = "no", ("its conditions read PREV outside a scope change, which has no "
                                       "value outside the decisions screen")
            elif targeted and not rewritable:
                fidelity, why = "no", ("its conditions read FROM.<something> (FROM is the target): "
                                       "the harness only writes a plain FROM as the target")
            elif targeted and S.get(spec, "target_array") is not None and not (
                    target_array and _ARRAY.match(target_array)):
                fidelity, why = "no", ("its targets are computed by the game (target_array is not "
                                       "a plain array name), so the harness cannot check them")
            elif targeted and S.text(spec, "targets_dynamic") == "yes" and not d.targets \
                    and not target_array:
                fidelity, why = "no", ("its targets are computed by the game (targets_dynamic with "
                                       "no list), so the harness cannot list or check them")
            elif _mentions_is_ai(every):
                fidelity, why = "no", ("its conditions test is_ai, and the country the harness drives "
                                       "is an AI country to the game")
            if targeted and fidelity == "yes":
                offer = ("; a target in " + target_array if target_array else
                         "; a listed target or a country made from one" if dynamic_list else
                         "" if d.targets else
                         "; any state the target_trigger accepts" if state_trigger not in (None, "no") else
                         "; any target the target_trigger accepts")
                why = (f"the target is supplied as {TARGET}: FROM in the conditions is written as the "
                       "target" + offer)
            if fidelity == "yes" and (d.fire_only_once or d.days_re_enable):
                # activate_(targeted_)decision ignores fire_only_once and the cooldown (effects
                # documentation), and no trigger can stand in for either.
                fidelity = "steered"
                rule = " and ".join(x for x in (
                    "fire_only_once" if d.fire_only_once else "",
                    f"its {d.days_re_enable}-day cooldown" if d.days_re_enable else "") if x)
                why = ((why + "; ") if why else "") + (
                    f"{rule}: the activate effect ignores it and no trigger tests it, so the harness "
                    "must track its own takes")
            # what FROM is, whatever the fidelity verdict says first: the probe must never loop a
            # state target (or one the game computes) over countries (#427)
            target_kind = ("state" if state_trigger not in (None, "no")
                           or (target_array and "state" in target_array.lower())
                           else "game" if S.text(spec, "targets_dynamic") == "yes" and not d.targets
                           and not target_array else "country")
            if targeted:
                action = f"activate_targeted_decision = {{ target = {TARGET} decision = {d.id} }}"
            else:
                action = f"activate_decision = {d.id}"
            out.append(SurfaceItem(
                kind="targeted_decision" if targeted else "decision", id=d.id, tag=tag,
                group=d.category, source=d.source, file=rel, guard=tuple(guard),
                action=action if fidelity != "no" else "", effect=S.inline(effect_nodes),
                cost=cost, reach=reach_class, reach_detail=detail, fidelity=fidelity,
                fidelity_reason=why, args=("target",) if targeted else (),
                targets=tuple(d.targets), ai_hook="ai_will_do",
                window=self._window_of(category.scripted_gui if category is not None else None),
                extra={"fire_only_once": d.fire_only_once, "days_remove": d.days_remove,
                       "days_re_enable": d.days_re_enable, "priority": d.priority,
                       **({"target_kind": target_kind} if targeted else {})}))
        return self._no_cheats(out)

    def _window_of(self, gui_id: str | None) -> str | None:
        gui = self.ctx.guis().get(gui_id or "")
        return gui.window if gui is not None else None

    # scripted GUIs

    def _guis_for(self, tag: str) -> list:
        """Every scripted GUI ``tag`` can see, buttons or not (``ModContext.guis_for`` keeps only
        windows with buttons)."""
        tags = self.ctx.index.tags
        out = []
        for gui in self.ctx.guis().values():
            if gui.context == "decision_category" and not gui.category:
                continue                   # no category names it: the game never draws it
            # ``ai_enabled`` is not a tag test: ``always = no`` there means the AI never presses it.
            blocks = [gui.visible, self.ctx._gui_guard(gui)]
            verdicts = [S.tag_truth(b, tag, self.ctx.dlcs) for b in blocks]
            if False in verdicts:
                continue
            if not any(v is True for v in verdicts):
                owner = gui.id[:3]
                if gui.id[3:4] == "_" and owner != tag and owner in tags:
                    continue
                if gui.category:
                    # A window on a decision category belongs to whoever has the category.
                    cat = self.ctx.categories().get(gui.category)
                    if cat is not None and any(
                            S.tag_truth(b, tag, self.ctx.dlcs) is False for b in (cat.allowed, cat.visible)):
                        continue
            out.append(gui)
        out.sort(key=lambda g: g.id)
        return out

    def _lists(self, gui_id: str) -> dict[str, dict]:
        """entry container -> {array, change_scope, value, index} for a window's dynamic lists."""
        out = {}
        for _name, _op, spec in S.block(self._gui_specs().get(gui_id, []), "dynamic_lists") or []:
            if isinstance(spec, list):
                entry = S.text(spec, "entry_container")
                if entry:
                    out[entry] = {"array": S.text(spec, "array"),
                                  "change_scope": S.text(spec, "change_scope") == "yes",
                                  "value": S.text(spec, "value") or "v",
                                  "index": S.text(spec, "index") or "i"}
        return out

    def _gui_buttons(self, tag: str, guis: list) -> list[SurfaceItem]:
        from ..dlc import needs_message

        scripted = self.ctx.scripted_effects()
        tags = set(self.ctx.index.tags)
        files = self._gui_files()
        out = []
        for gui in guis:
            if not gui.buttons:
                continue
            lists = self._lists(gui.id)
            boxes = self.containers({n for n in [gui.window, *lists] if n})
            category = self.ctx.categories().get(gui.category or "")
            ai_disabled = bool(gui.ai_enabled) and any(
                k == "always" and v == "no" for k, _o, v in gui.ai_enabled)
            window_visible, gone_win = _strip_is_ai(gui.visible)
            for button in gui.buttons.values():
                out.append(self._gui_button(tag, gui, button, category, window_visible, gone_win,
                                            lists, boxes, ai_disabled, scripted, tags,
                                            files.get(gui.id, ""), needs_message))
        return self._no_cheats(out)

    def _gui_button(self, tag, gui, button: GuiButton, category, window_visible, gone_win, lists,
                    boxes, ai_disabled, scripted, tags, rel, needs_message) -> SurfaceItem:
        element_visible, gone_el = _strip_is_ai(button.visible)
        stripped = tuple(gone_win + gone_el)
        guard: list[Clause] = []
        if category is not None:
            if category.allowed:
                guard.append(_clause("category.allowed", category.allowed))
            if category.visible:
                guard.append(_clause("category.visible", category.visible))
        # Which list row (if any) draws the element.
        row = None
        for entry, spec in lists.items():
            if entry in boxes and button.element in boxes[entry].elements:
                row = spec
        list_names = gui.list_names
        words = _words([*button.visible, *button.enabled]) | reach(button.effect, scripted, tags, tag).reads
        main = boxes.get(gui.window or "")
        unplaced = bool(lists) and row is None and not (main and button.element in main.elements)
        if row is None and list_names and words & list_names:
            row = next(iter(lists.values()), {"array": None, "change_scope": False})
        row_scope = "row" if row is not None and row.get("change_scope") else "ROOT"
        # A window drawn for a selected state or country: THIS is the selection and ROOT stays
        # the player, which is what opening the target's scope from the player's gives (#643).
        selected = SELECTED_CONTEXTS.get(gui.context)
        sel_scope = "target" if selected else "ROOT"
        if selected and row_scope == "ROOT":
            row_scope = "target"
        if window_visible:
            guard.append(_clause("window.visible", window_visible, sel_scope))
        if element_visible:
            guard.append(_clause("element.visible", element_visible, row_scope))
        if button.enabled:
            guard.append(_clause("click_enabled", button.enabled, row_scope))
        reach_class, detail, opaque = _reach_class(button.effect, scripted, tags, tag)
        row_reach = None
        if selected and row is None and reach_class == "own":
            # The click runs in the selected state's or country's scope: that is what the
            # window is for, as with a targeted decision, so it is reported, not refused.
            reach_class, row_reach = "targets_other", f"runs in the selected {selected}'s scope"
        if row is not None and row.get("change_scope") and reach_class == "own":
            # The effect runs in the row's scope (another country): that is what the window is
            # for, so it is reported, not refused.
            reach_class, row_reach = "targets_other", "runs in the list row's scope"
        fidelity, why, needs_global = "yes", "", False
        gone = self.ctx.needs(gui.visible, button.visible, button.enabled)
        if gui.context not in PLAYER_CONTEXTS and selected is None:
            fidelity, why = "no", (f"the window's context is {gui.context}: its scope is not the "
                                   "player, and the harness has no such view to give it")
        elif selected and S.get(self._gui_specs().get(gui.id, []), "mapicon_targets") is not None:
            fidelity, why = "no", (f"the window's context is {gui.context}: its icons are drawn for "
                                   "the targets mapicon_targets computes, which the harness cannot "
                                   "list or check")
        elif selected and row is not None:
            fidelity, why = "no", (f"the window's context is {gui.context} and the button is in a "
                                   "list row: the harness gives the selection or the row, not both")
        elif not (_SAFE.match(gui.id) and _SAFE.match(button.key)):
            fidelity, why = "no", "its id has characters the harness will not write into script"
        elif gone:
            fidelity, why = "no", needs_message(f"Button '{button.key}'", gone)
        elif "FROM" in words or unscoped_prev([*gui.visible, *button.visible, *button.enabled,
                                               *button.effect]):
            fidelity, why = "no", ("its script or conditions read FROM (or PREV outside a scope "
                                   "change), which have no value outside the window")
        elif unplaced:
            fidelity, why = "no", ("the window has dynamic lists and the button was not found in its "
                                   ".gui window or a list entry, so the scope it runs in is unknown")
        elif _mentions_is_ai([*window_visible, *element_visible, *button.enabled]):
            fidelity, why = "no", ("its conditions test is_ai inside a block, and the country the "
                                   "harness drives is an AI country to the game")
        elif row is not None and not row.get("array"):
            fidelity, why = "no", ("a button in a list row whose list has no array the harness can "
                                   "read the rows from")
        elif row_reach is None:
            fidelity, why, needs_global = self._verdict_from_reach(reach_class, detail)
        if row_reach:
            detail = (*detail, row_reach)
        notes = []
        if fidelity == "yes" and row is not None:
            if row.get("change_scope"):
                notes.append(f"a list row: the press runs in the row's scope, read from {row['array']}")
            else:
                fidelity = "steered"
                notes.append(f"a list row: the harness sets {row.get('value', 'v')}/"
                             f"{row.get('index', 'i')} from {row['array']} before the guard runs")
        if fidelity == "yes" and stripped:
            fidelity = "steered"
        if stripped and fidelity != "no":
            notes.append("the UI-only `is_ai = no` is stripped from its visible trigger (the "
                         "country the harness drives is an AI country to the game)")
        if ai_disabled:
            notes.append("ai_enabled = no: the game's AI never presses it, so only a direct press can")
        if fidelity != "no" and notes:
            why = "; ".join(notes)
        elif notes and ai_disabled:
            why = f"{why}; ai_enabled = no"
        extra = {"combo": button.combo, "ui_only": ui_only(button.effect, scripted),
                 "context": gui.context}
        if selected:
            extra["target_kind"] = selected
            if fidelity != "no":
                why = ((why + "; ") if why else "") + (
                    f"drawn for a selected {selected}: the press names it as the target "
                    f"({'a state id' if selected == 'state' else 'a country tag'}), and the window's "
                    "and the button's own triggers run in its scope")
        action = S.inline(button.effect)
        if selected:
            action = f"{TARGET} = {{ {action} }}"
        if opaque:
            extra["opaque"] = sorted(set(opaque))
        box = boxes.get(gui.window or "")
        gui_file = box.file if box else None
        for entry in lists:
            if entry in boxes and button.element in boxes[entry].elements:
                gui_file = boxes[entry].file
        return SurfaceItem(
            kind="gui_button", id=f"{gui.id}.{button.key}", tag=tag, group=gui.id,
            group_label="", source=gui.source, file=rel, guard=tuple(guard),
            action=action if fidelity != "no" else "",
            effect=S.inline(button.effect), reach=reach_class, reach_detail=detail,
            cost=Cost(paid_by_effect=_paid(button.effect),
                      unchecked=("charged by the click effect itself",) if _paid(button.effect) else ()),
            fidelity=fidelity, fidelity_reason=why, needs_allow_global=needs_global,
            stripped=stripped,
            args=("row",) if row is not None else ("target",) if selected else (),
            row_array=(row or {}).get("array"),
            ai_hook="ai_weights" if button.ai_will_do is not None else None,
            ai_disabled=ai_disabled, window=gui.window, element=button.element,
            gui_file=gui_file, extra=extra)

    # focus inlays

    def _inlays_for(self, tag: str) -> list[InlayWindow]:
        trees = {t.id: t for t in self.ctx.index.trees}
        out = []
        for window in self.inlays().values():
            owners = [trees[t] for t in window.trees if t in trees]
            if not owners:
                continue
            if not any(tag in t.tags for t in owners):
                continue
            if S.tag_truth(window.visible, tag, self.ctx.dlcs) is False:
                continue
            out.append(window)
        out.sort(key=lambda w: w.id)
        return out

    def _inlay_buttons(self, tag: str, inlays: list[InlayWindow]) -> list[SurfaceItem]:
        from ..dlc import needs_message

        scripted = self.ctx.scripted_effects()
        tags = set(self.ctx.index.tags)
        trees = {t.id: t for t in self.ctx.index.trees}
        out = []
        for window in inlays:
            mine = [t for t in window.trees if t in trees and tag in trees[t].tags]
            tree_script = (f"has_focus_tree = {mine[0]}" if len(mine) == 1 else
                           "OR = { " + " ".join(f"has_focus_tree = {t}" for t in mine) + " }")
            box = self.containers({window.window} if window.window else set()).get(window.window or "")
            for button in window.buttons.values():
                guard = [Clause("focus_tree", tree_script, "the inlay's focus tree is the country's")]
                if window.visible:
                    guard.append(_clause("inlay.visible", window.visible))
                if button.available:
                    guard.append(_clause("available", button.available))
                reach_class, detail, opaque = _reach_class(button.click_effect, scripted, tags, tag)
                gone = self.ctx.needs(window.visible, button.available)
                fidelity, why, needs_global = "yes", "", False
                if not (_SAFE.match(window.id) and _SAFE.match(button.name)):
                    fidelity, why = "no", "its id has characters the harness will not write into script"
                elif gone:
                    fidelity, why = "no", needs_message(f"Button '{button.name}'", gone)
                elif reads_from([*window.visible, *button.available, *button.click_effect]) or unscoped_prev(
                        [*window.visible, *button.available, *button.click_effect]):
                    fidelity, why = "no", ("its script reads FROM (or PREV outside a scope change), "
                                           "which have no value outside the focus tree")
                else:
                    fidelity, why, needs_global = self._verdict_from_reach(reach_class, detail)
                if fidelity == "yes":
                    why = ("no AI hook exists for inlay buttons: the game's AI never presses them, "
                           "so only a direct press can")
                paid = _paid(button.click_effect)
                extra = {"internal": window.internal, "trees": list(window.trees)}
                if opaque:
                    extra["opaque"] = sorted(set(opaque))
                out.append(SurfaceItem(
                    kind="inlay_button", id=f"{window.id}.{button.name}", tag=tag, group=window.id,
                    source=window.source, file=window.file, guard=tuple(guard),
                    action=S.inline(button.click_effect) if fidelity != "no" else "",
                    effect=S.inline(button.click_effect),
                    cost=Cost(paid_by_effect=paid,
                              unchecked=("charged by the click effect itself",) if paid else ()),
                    reach=reach_class, reach_detail=detail, fidelity=fidelity, fidelity_reason=why,
                    needs_allow_global=needs_global, window=window.window, element=button.name,
                    gui_file=box.file if box else None, extra=extra))
        return self._no_cheats(out)

    # scripted diplomatic actions

    def _diplo(self, tag: str) -> list[SurfaceItem]:
        scripted = self.ctx.scripted_effects()
        tags = set(self.ctx.index.tags)
        out = []
        for action in self.diplo_actions().values():
            guard = [_clause(k, getattr(action, k), "target") for k in
                     ("allowed", "visible", "selectable", "can_be_sent") if getattr(action, k)]
            effect = [*action.on_sent_effect, *action.complete_effect]
            reach_class, detail, _opaque = _reach_class(effect, scripted, tags, tag)
            reach_class = "global" if reach_class == "global" else "targets_other"
            if action.cost_raw is not None:
                fidelity, why = "no", (f"its cost is the script value '{action.cost_raw}', which the "
                                       "harness cannot evaluate")
            else:
                fidelity = "steered"
                why = ("no effect sends a diplomatic request, so the game's AI sends it through "
                       + ("its ai_desire" if action.ai_desire is not None else "an ai_desire the patch adds")
                       + ", steered by a variable-gated patch: the AI chooses the moment")
                if action.requires_acceptance:
                    why += "; the target answers (ai_acceptance for an AI target)"
            out.append(SurfaceItem(
                kind="scripted_diplo", id=action.id, tag=tag, group="scripted_diplomatic_actions",
                source=action.source, file=action.file, guard=tuple(guard),
                effect=S.inline(effect),
                cost=Cost(political_power=action.cost or 0.0, command_power=action.command_power or 0.0,
                          raw=action.cost_raw, text=action.cost_string),
                reach=reach_class, reach_detail=detail, fidelity=fidelity, fidelity_reason=why,
                args=("target",), ai_hook="ai_desire",
                extra={"requires_acceptance": action.requires_acceptance,
                       "ai_acceptance": action.ai_acceptance is not None,
                       "send_scripted_gui": action.send_scripted_gui,
                       "receive_scripted_gui": action.receive_scripted_gui}))
        return self._no_cheats(out)

    # continuous focuses

    def _continuous(self, tag: str) -> list[SurfaceItem]:
        from ..dlc import needs_message

        scripted = self.ctx.scripted_effects()
        tags = set(self.ctx.index.tags)
        out = []
        for ident, info in self.continuous_focuses().items():
            spec = info["spec"]
            available = S.block(spec, "available") or []
            if S.tag_truth(available, tag, self.ctx.dlcs) is False:
                continue
            guard = [_clause("available", available)] if available else []
            select = S.block(spec, "select_effect") or []
            reach_class, detail, _opaque = _reach_class(select, scripted, tags, tag)
            gone = self.ctx.needs(available)
            if gone:
                fidelity, why = "no", needs_message(f"Continuous focus '{ident}'", gone)
            else:
                fidelity, why = "steered", (
                    "no effect selects a continuous focus: the game's AI picks it through its "
                    "ai_will_do, steered by a variable-gated patch (the AI chooses the moment)")
            daily = S.number(S.text(spec, "daily_cost")) or 0.0
            enable = S.block(spec, "enable") or []
            modifier = {k: str(v) for k, _o, v in (S.block(spec, "modifier") or [])
                        if k and isinstance(v, str)}
            out.append(SurfaceItem(
                kind="continuous_focus", id=ident, tag=tag, group=info["palette"],
                source=info["source"], file=info["file"], guard=tuple(guard),
                effect=S.inline(select), cost=Cost(daily_political_power=daily),
                reach=reach_class, reach_detail=detail, fidelity=fidelity, fidelity_reason=why,
                ai_hook="ai_will_do",
                extra={"enable": S.inline(enable), "modifier": modifier,
                       "palette_default": info["palette_default"]}))
        return self._no_cheats(out)

    # balance of power

    def _bop(self, tag: str) -> list[SurfaceItem]:
        categories = self.ctx.categories()
        files = {}
        for path in self.ctx._files("common/bop"):
            for key, _op, body in self.ctx._read(path):
                if key and isinstance(body, list):
                    files[key] = self._rel(path)
        out = []
        for bar in self.ctx.balances().values():
            cat = categories.get(bar.decision_category or "")
            verdicts = ([S.tag_truth(b, tag, self.ctx.dlcs) for b in (cat.allowed, cat.visible)]
                        if cat is not None else [])
            if False in verdicts:
                continue
            mine = True in verdicts or bar.id.startswith(tag + "_") or (
                bar.decision_category or "").startswith(tag + "_") or files.get(bar.id, "").endswith(
                f"/{tag}.txt")
            if not mine:
                continue
            gone = self.ctx.balance_needs(bar.id)
            for rng in bar.ranges:
                fidelity, why = "yes", ("read through power_balance_value; moved by the category's "
                                        "decisions, focuses and events, not by a button")
                if gone:
                    fidelity, why = "no", f"the bar belongs to {gone}, which is off"
                out.append(SurfaceItem(
                    kind="bop_range", id=f"{bar.id}.{rng.id}", tag=tag, group=bar.id,
                    source=bar.source, file=files.get(bar.id, ""),
                    guard=(Clause("range", f"power_balance_value = {{ id = {bar.id} value > "
                                           f"{rng.min - 0.0001:g} }} power_balance_value = {{ id = "
                                           f"{bar.id} value < {rng.max + 0.0001:g} }}",
                                  f"the bar between {rng.min:g} and {rng.max:g}"),),
                    fidelity=fidelity, fidelity_reason=why, label="",
                    extra={"min": rng.min, "max": rng.max, "side": rng.side,
                           "modifiers": dict(rng.modifiers), "has_effects": rng.has_effects,
                           "initial": bar.initial, "decision_category": bar.decision_category,
                           "left_side": bar.left_side, "right_side": bar.right_side}))
        return out

    # window-shown numbers

    def _window_vars(self, tag: str, guis: list, inlays: list[InlayWindow],
                     categories=None) -> list[SurfaceItem]:
        """Numbers the windows show. ``categories``: the decision categories whose name and
        description are read (default: every category of ``decision_for(tag)``)."""
        found: dict[str, SurfaceItem] = {}
        specs = self._gui_specs()
        files = self._gui_files()

        def add(window_id: str, window: str | None, binding: str, kind: str, via: str,
                element: str | None, loc_key: str | None, row, source: str, file: str,
                gui_file: str | None) -> None:
            ident = f"{window_id}.{binding}"
            if ident in found:
                return
            extra = {"binding": binding, "binding_kind": kind, "via": via, "loc_key": loc_key}
            if row and isinstance(row, dict) and row.get("array") and _ROW_ARRAY.match(row["array"]):
                # A list row's number: the probe walks the list's array as the window does (#662).
                fidelity = "steered"
                how = ("for_each_scope_loop, in each row's scope" if row.get("change_scope") else
                       f"for_each_loop with {row.get('value', 'v')}/{row.get('index', 'i')}")
                why = (f"drawn in a list row: the probe walks {row['array']} ({how}) and logs "
                       f"each row up to {ROW_CAP} (unverified live)")
                extra["row"] = {"array": row["array"], "change_scope": bool(row.get("change_scope")),
                                "value": row.get("value") or "v", "index": row.get("index") or "i"}
            elif row and isinstance(row, dict):
                fidelity, why = "no", ("drawn in a list row; the list has no walkable array, so its "
                                       "scope exists only in the drawn row")
            elif row:
                fidelity, why = "no", ("drawn in a list row: its scope exists only in the drawn row")
            elif kind == "var":
                fidelity, why = "yes", "a variable: the probe logs it with [?var]"
            else:
                fidelity, why = "steered", ("a getter or scripted localisation: the probe logs it as "
                                            "the game expands it in a log line (unverified live)")
            found[ident] = SurfaceItem(
                kind="window_var", id=ident, tag=tag, group=window_id, source=source, file=file,
                fidelity=fidelity, fidelity_reason=why, window=window, element=element,
                gui_file=gui_file, extra=extra)

        def harvest(window_id, containers: dict, source, file, extra_texts=()) -> None:
            """``containers``: name -> False for the window, or the list spec for a list's entry
            container (its rows)."""
            boxes = self.containers(set(containers))
            pairs: list[tuple[str | None, str, bool, str | None]] = []
            for name, is_row in containers.items():
                box = boxes.get(name)
                if box is None:
                    continue
                for element, text in box.texts:
                    pairs.append((element, text, is_row, box.file))
            pairs += [(el, text, False, None) for el, text in extra_texts]
            keys = {t for _e, t, _r, _f in pairs if _IDENT.match(t) and "[" not in t}
            loc = self._raw_loc(keys) if keys else {}
            main = next(iter(containers), None)
            for element, text, is_row, gui_file in pairs:
                if "[" in text:
                    via, loc_key, value = "gui_text", None, text
                elif text in loc:
                    via, loc_key, value = "loc", text, loc[text]
                else:
                    continue
                for kind, name in _bindings(value):
                    row = is_row or name.split(".")[0] in ("THIS", "This", "this", "v", "i")
                    add(window_id, main, name, kind, via, element, loc_key, row, source, file, gui_file)

        for gui in guis:
            spec = specs.get(gui.id, [])
            lists = self._lists(gui.id)
            containers = {n: False for n in [gui.window] if n}
            containers.update({n: spec for n, spec in lists.items()})
            harvest(gui.id, containers, gui.source, files.get(gui.id, ""))
            for element, _op, prop in S.block(spec, "properties") or []:
                if not (element and isinstance(prop, list)):
                    continue
                for key, _o, value in prop:
                    if not isinstance(value, str):
                        continue
                    if "[" in value:
                        for kind, name in _bindings(value):
                            add(gui.id, gui.window, name, kind, f"property.{key}", element, None,
                                False, gui.source, files.get(gui.id, ""), None)
                    elif key in ("frame", "x", "y") and S.number(value) is None and _IDENT.match(value):
                        add(gui.id, gui.window, value, "var", f"property.{key}", element, None,
                            False, gui.source, files.get(gui.id, ""), None)
        for window in inlays:
            harvest(window.id, {window.window: False} if window.window else {}, window.source, window.file)
            for element, var in window.progressbars.items():
                add(window.id, window.window, var, "var", "progressbar", element, None, False,
                    window.source, window.file, None)
        # A decision category's own description can show numbers too (G2).
        cats = (set(categories) if categories is not None
                else {d.category for d in self.ctx.decision_for(tag)})
        categories = self.ctx.categories()
        loc = self._raw_loc({f"{c}_desc" for c in cats} | cats)
        for cat in sorted(cats):
            for key in (cat, f"{cat}_desc"):
                if key in loc:
                    for kind, name in _bindings(loc[key]):
                        c = categories.get(cat)
                        add(f"category:{cat}", None, name, kind, "category_loc", None, key, False,
                            c.source if c else "vanilla", "", None)
        return list(found.values())


def _replace(item: SurfaceItem, **changes) -> SurfaceItem:
    from dataclasses import replace

    return replace(item, **changes)


def build_catalog(game_dir, mod_dirs: Iterable = (), dlc=None, **kw) -> SurfaceCatalog:
    """``SurfaceCatalog.from_paths``: the install plus mod folders given by path."""
    return SurfaceCatalog.from_paths(game_dir, mod_dirs, dlc=dlc, **kw)
