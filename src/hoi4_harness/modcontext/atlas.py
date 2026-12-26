"""The mod atlas: every minigame surface a playset defines, once each, as pages the LLM reads.

The surface catalog (``catalog.py``, #414) is built per country. A total-conversion mod has
hundreds of countries and dozens of custom windows, investigations and decision systems, and the
question "what can the LLM do in this mod" is about the playset as a whole. The atlas answers it:

* every scripted GUI (``common/scripted_guis``): its context, window, the countries that own it,
  its buttons (triggers, effect, cost) and the counters and variables the window draws;
* every decision category with its decisions and missions, and the numbers its text shows;
* focus-inlay windows, balance-of-power bars, continuous focuses and scripted diplomatic actions.

Each definition is built once, through the catalog's own item builders, for a country that owns
it: a tag test in its conditions that names the country, then an id prefixed with a tag, then
any country (``owners``). The verdicts are the catalog's and the probe's:

* **catalogued**: listed, with its guard, effect and cost;
* **readable**: the surface probe can log its state (shown / pressable / cost / running) or its
  value as the screen shows it (``surface_probe._plan_item``; a window whose own ``visible``
  reads FROM or PREV is not readable, and neither is anything in it);
* **pressable**: a direct press runs its guard and effect (fidelity ``yes``, or ``steered`` with
  a documented deviation such as a list row or a stripped ``is_ai = no``);
* **steered**: the game's AI does it, steered by the AI-steering patch (continuous focuses,
  scripted diplomatic actions);
* **refused**: with the catalog's reason.

``static_checks`` generates the press script of every pressable item (``surface_ops``) and
checks it: braces balanced, and ``scope_check`` with the playset's scripted triggers and effects
followed into their bodies, so a mod trigger called in a scope it cannot run in is caught before
the game loads it (a mod trigger wrong in every scope is the mod's own and counted apart).

Nothing here launches the game, sends input, or writes outside the paths the caller gives.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field

from . import script as S
from .catalog import TARGET, SurfaceItem

#: Atlas kinds, in page order. ``mission`` is a decision the game activates (a timer).
KINDS: tuple[str, ...] = ("gui_button", "window_var", "decision", "targeted_decision", "mission",
                          "inlay_button", "bop_range", "continuous_focus", "scripted_diplo")
#: The verdicts, in order.
VERDICTS: tuple[str, ...] = ("pressable", "steered", "read_only", "refused")
#: Kinds the game's AI does, steered by the patch: never a direct press.
AI_KINDS = frozenset({"continuous_focus", "scripted_diplo"})
#: Kinds nobody presses: numbers and bar ranges are read.
READ_KINDS = frozenset({"window_var", "bop_range"})
_TAG = re.compile(r"(?<![\w.])(?:original_)?tag\s*=\s*([A-Z][A-Z0-9]{2})(?![\w])")
#: Characters kept of an effect or a condition on a page.
WIDTH = 220


@dataclass
class Entry:
    """One atlas row: a catalog item and what the atlas worked out about it."""
    item: SurfaceItem
    kind: str
    owners: tuple[str, ...]
    any_country: bool
    readable: bool
    read_why: str
    verdict: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.item.id}"

    def to_dict(self) -> dict:
        it = self.item
        return {"kind": self.kind, "id": it.id, "group": it.group, "label": it.label,
                "source": it.source, "file": it.file, "owners": list(self.owners),
                "any_country": self.any_country, "built_for": it.tag,
                "readable": self.readable, "read_why": self.read_why, "verdict": self.verdict,
                "fidelity": it.fidelity, "reason": it.fidelity_reason, "cost": cost_text(it),
                "args": list(it.args)}


@dataclass
class Window:
    """A screen: a scripted GUI, a decision category, an inlay, a bar or a palette."""
    id: str
    kind: str                      # scripted_gui | decision_category | inlay | bop | palette | diplomacy
    label: str = ""
    description: str = ""
    source: str = ""
    context: str = ""
    owners: tuple[str, ...] = ()
    any_country: bool = False
    window: str | None = None
    category: str | None = None
    lists: dict = field(default_factory=dict)
    readable: bool = True
    read_why: str = ""
    entries: list[Entry] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label,
                "description": self.description, "source": self.source, "context": self.context,
                "owners": list(self.owners), "any_country": self.any_country,
                "window": self.window, "category": self.category,
                "lists": {k: v.get("array") for k, v in self.lists.items()},
                "readable": self.readable, "read_why": self.read_why,
                "entries": [e.to_dict() for e in self.entries]}


def cost_text(item: SurfaceItem) -> str:
    cost = item.cost
    parts = []
    if cost.political_power:
        parts.append(f"{cost.political_power:g} political power")
    if cost.command_power:
        parts.append(f"{cost.command_power:g} command power")
    if cost.daily_political_power:
        parts.append(f"{cost.daily_political_power:g} political power a day")
    if cost.raw:
        parts.append(f"cost {cost.raw} (a script value)")
    if cost.paid_by_effect:
        parts.append("its effect takes " + ", ".join(cost.paid_by_effect))
    return ", ".join(parts)


def _short(text: str, width: int = WIDTH) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[:width - 4].rsplit(" ", 1)[0] + " ..."


def readable_script(script: str, width: int = WIDTH) -> str:
    """A condition or an effect as a line a person reads (the catalog's ``readable``)."""
    if not script:
        return ""
    try:
        return _short(S.readable(S.parse(script), limit=8, width=width), width)
    except Exception:  # noqa: BLE001 - the script itself is the fallback
        return _short(script, width)


class Atlas:
    """Every minigame surface of a playset, from a ``SurfaceCatalog``.

    ``own_only``: list only what the mods define (``source != "vanilla"``) when the playset has
    mods; the vanilla windows a mod leaves in place are counted in ``vanilla_left``."""

    def __init__(self, catalog, *, own_only: bool = True, sources=None):
        self.cat = catalog
        #: When given, only what these mods (by name) define is listed (a submod on its parent).
        self.sources = set(sources) if sources else None
        self.ctx = catalog.ctx
        self.tags: list[str] = sorted(self.ctx.index.tags)
        self.own_only = own_only and bool(catalog.playset.mods)
        self._windows: list[Window] | None = None
        self.vanilla_left: Counter = Counter()
        self.errors: list[str] = []

    # --- owners ------------------------------------------------------------------------------

    def owners(self, blocks: list[list], ident: str = "") -> tuple[tuple[str, ...], bool]:
        """``(tags, any_country)``: the countries whose tag tests the blocks name and do not rule
        out, and whether a country they do not name can see it too. With no tag test, an id
        prefixed with a tag (``GER_...``) belongs to that tag; otherwise it is any country's."""
        named: list[str] = []
        for block in blocks:
            for tag in _TAG.findall(S.inline(block) if block else ""):
                if tag not in named and tag in self.ctx.index.tags:
                    named.append(tag)
        dlcs = self.ctx.dlcs

        def sees(tag: str) -> bool:
            return all(S.tag_truth(b, tag, dlcs) is not False for b in blocks if b)

        owners = [t for t in named if sees(t)]
        outsider = next((t for t in self.tags if t not in named), None)
        prefix = ident[:3] if ident[3:4] == "_" and ident[:3] in self.ctx.index.tags else None
        if not owners and prefix and sees(prefix):
            return (prefix,), False
        if prefix in owners:
            owners.remove(prefix)
            owners.insert(0, prefix)
        return tuple(owners), outsider is not None and sees(outsider)

    def _rep(self, owners: tuple[str, ...], anyone: bool) -> str | None:
        if owners:
            return owners[0]
        if anyone and self.tags:
            return self.tags[0]
        return None

    # --- building ----------------------------------------------------------------------------

    def _keep(self, source: str) -> bool:
        if self.sources is not None:
            return source in self.sources
        if self.own_only and source == "vanilla":
            return False
        return True

    def _prefetch(self) -> None:
        """Read every name, .gui container and raw localisation string the pages need in one pass
        each: the catalog reads them per window, and a big mod's localisation is hundreds of
        files (KaiserreduX took over 15 minutes window by window)."""
        from .catalog import _IDENT

        self.ctx.all_english()      # one pass; names and the raw strings read from it after
        guis = [g for g in self.ctx.guis().values() if self._keep(g.source)]
        inlays = [w for w in self.cat.inlays().values() if self._keep(w.source)]
        decisions = [d for d in self.ctx.decisions().values() if self._keep(d.source)]
        boxes: set[str] = set()
        for gui in guis:
            boxes |= {n for n in [gui.window, *self.cat._lists(gui.id)] if n}
        boxes |= {w.window for w in inlays if w.window}
        found = self.cat.containers(boxes)
        texts = {t for box in found.values() for _e, t in box.texts if _IDENT.match(t) and "[" not in t}
        cats = {d.category for d in decisions}
        self.cat._raw_loc(texts | cats | {f"{c}_desc" for c in cats})
        keys = set(texts) | cats | {f"{c}_desc" for c in cats}
        for gui in guis:
            keys |= {gui.id, f"{gui.id}_desc", gui.window or ""}
            for button in gui.buttons.values():
                keys |= {f"{gui.id}.{button.key}", f"{gui.id}.{button.key}_desc", button.element}
        for d in decisions:
            keys |= {d.id, f"{d.id}_desc", d.category}
        for w in inlays:
            keys |= {w.id, *(f"{w.id}.{b}" for b in w.buttons), *w.buttons}
        keys |= set(self.ctx.balances())
        self.ctx.names(keys - {""})

    def windows(self) -> list[Window]:
        if self._windows is None:
            try:
                self._prefetch()
            except Exception as exc:  # noqa: BLE001 - only speed is lost
                self.errors.append(f"prefetch: {type(exc).__name__}: {exc}")
            out: list[Window] = []
            for build in (self._gui_windows, self._category_windows, self._inlay_windows,
                          self._bop_windows, self._palettes, self._diplomacy):
                try:
                    out += build()
                except Exception as exc:  # noqa: BLE001 - one broken part must not hide the rest
                    self.errors.append(f"{build.__name__}: {type(exc).__name__}: {exc}")
            try:
                self._name_entries(out)
            except Exception as exc:  # noqa: BLE001 - the ids stand
                self.errors.append(f"names: {type(exc).__name__}: {exc}")
            self._windows = out
        return self._windows

    @staticmethod
    def _sorted(items: list[SurfaceItem]) -> list[SurfaceItem]:
        from .catalog import KINDS as CATALOG_KINDS

        order = {k: i for i, k in enumerate(CATALOG_KINDS)}
        return sorted(items, key=lambda it: (order.get(it.kind, 99), it.group, it.id))

    def _name_entries(self, out: list[Window]) -> None:
        """Names every entry in one pass over the localisation (``catalog.labelled`` per window
        reads every file again for each window's new keys)."""
        keys = {k for w in out for e in w.entries
                for k in (e.item.id, f"{e.item.id}_desc", e.item.group, e.item.element or "")}
        self.ctx.names(keys - {""})
        guis = self.ctx.guis()
        for w in out:
            if not w.entries:
                continue
            named = {(it.kind, it.id): it for it in self.cat.labelled([e.item for e in w.entries])}
            if w.kind == "scripted_gui" and w.id in guis:
                named = {(it.kind, it.id): it for it in self._button_labels(list(named.values()),
                                                                            guis[w.id], w)}
            for e in w.entries:
                e.item = named.get((e.item.kind, e.item.id), e.item)

    def _entry(self, item: SurfaceItem, owners, anyone, window: Window | None,
               kind: str | None = None) -> Entry:
        kind = kind or item.kind
        readable, why = self._readable(item, window)
        if kind in READ_KINDS:
            verdict = "read_only" if item.fidelity != "no" else "refused"
        elif item.fidelity == "no" or kind == "mission":
            verdict = "refused"
        elif kind in AI_KINDS:
            verdict = "steered"
        else:
            verdict = "pressable"
        return Entry(item, kind, tuple(owners), anyone, readable, why, verdict)

    def _readable(self, item: SurfaceItem, window: Window | None) -> tuple[bool, str]:
        from .. import surface_probe as P

        if window is not None and not window.readable:
            return False, window.read_why
        if item.kind == "window_var":
            return item.fidelity != "no", item.fidelity_reason
        if item.kind == "bop_range":
            return item.fidelity != "no", item.fidelity_reason
        plan, why = P._plan_item(item, set(), P.MAX_ANY_COUNTRY)
        if plan is None:
            return False, why
        flags = [f for f in plan.flags]
        return True, ("; ".join(flags) if flags else "")

    def _window_readable(self, group: str) -> tuple[bool, str]:
        from .. import surface_probe as P

        try:
            _clauses, why = P._definition_group_scripts(self.cat, group)
            why = why or P._elsewhere(self.cat, group)
        except Exception as exc:  # noqa: BLE001
            return False, f"its window could not be read ({type(exc).__name__})"
        return (why is None), (why or "")

    def _gui_windows(self) -> list[Window]:
        out = []
        categories = self.ctx.categories()
        for gui in sorted(self.ctx.guis().values(), key=lambda g: g.id):
            if not self._keep(gui.source):
                self.vanilla_left["scripted_gui"] += 1
                continue
            cat = categories.get(gui.category or "")
            blocks = [gui.visible, *([cat.allowed, cat.visible] if cat is not None else [])]
            owners, anyone = self.owners(blocks, gui.id)
            readable, why = self._window_readable(gui.id)
            win = Window(gui.id, "scripted_gui", source=gui.source, context=gui.context,
                         owners=owners, any_country=anyone, window=gui.window,
                         category=gui.category, lists=self.cat._lists(gui.id),
                         readable=readable, read_why=why)
            rep = self._rep(owners, anyone)
            if rep is None:
                win.read_why = win.read_why or "no country can see it (its tag tests rule out every one)"
                win.readable = False
                # still catalogue it, built for the first country, so its buttons are listed
                rep = self.tags[0] if self.tags else None
            if rep is None:
                out.append(win)
                continue
            try:
                items = self.cat._gui_buttons(rep, [gui])
                items += self.cat._window_vars(rep, [gui], [], categories=())
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"scripted_gui {gui.id}: {type(exc).__name__}: {exc}")
                items = []
            items = self._sorted(items)
            names = self.ctx.names({gui.id, gui.window or "", f"{gui.id}_desc"} - {""})
            win.label = names.get(gui.id) or names.get(gui.window or "", "")
            win.description = names.get(f"{gui.id}_desc", "")
            win.entries = [self._entry(it, owners, anyone, win) for it in items]
            out.append(win)
        return out

    def _button_labels(self, items: list[SurfaceItem], gui, win: Window) -> list[SurfaceItem]:
        """A button with no name of its own takes its ``.gui`` text (``buttonText``, ``text``)
        or tooltip, as the screen shows it."""
        from .catalog import _replace

        boxes = self.cat.containers({n for n in [gui.window, *win.lists] if n})
        texts: dict[str, str] = {}
        for box in boxes.values():
            for element, text in box.texts:
                texts.setdefault(element, text)
        want = {texts[it.element] for it in items
                if it.kind == "gui_button" and not it.label and it.element in texts}
        names = self.ctx.names(want) if want else {}
        out = []
        for it in items:
            if it.kind == "gui_button" and not it.label and it.element in texts:
                key = texts[it.element]
                label = names.get(key, "") or ("" if "[" in key or "_" in key else key)
                if label:
                    it = _replace(it, label=label)
            out.append(it)
        return out

    def _category_windows(self) -> list[Window]:
        categories = self.ctx.categories()
        by_cat: dict[str, list] = {}
        for d in self.ctx.decisions().values():
            by_cat.setdefault(d.category, []).append(d)
        out = []
        for cid in sorted(by_cat):
            decisions = by_cat[cid]
            cat = categories.get(cid)
            source = cat.source if cat is not None else decisions[0].source
            mine = [d for d in decisions if self._keep(d.source)]
            if not mine:
                self.vanilla_left["decision_category"] += 1
                continue
            cat_blocks = [cat.allowed, cat.visible] if cat is not None else []
            owners, anyone = self.owners(cat_blocks, cid)
            readable, why = self._window_readable(f"category:{cid}")
            names = self.ctx.names({cid, f"{cid}_desc"})
            win = Window(cid, "decision_category", label=names.get(cid, ""),
                         description=names.get(f"{cid}_desc", ""), source=source,
                         owners=owners, any_country=anyone,
                         window=self.cat._window_of(cat.scripted_gui if cat is not None else None),
                         readable=readable, read_why=why)
            # each decision for a country that owns it (its own tag tests and the category's)
            groups: dict[str, list] = {}
            d_owners: dict[str, tuple[tuple[str, ...], bool]] = {}
            for d in mine:
                own, anyone_d = self.owners([d.allowed, d.visible, *cat_blocks], d.id)
                rep = self._rep(own, anyone_d) or (self.tags[0] if self.tags else None)
                d_owners[d.id] = (own, anyone_d)
                if rep is not None:
                    groups.setdefault(rep, []).append(d)
            items: list[SurfaceItem] = []
            for rep, ds in groups.items():
                try:
                    items += self.cat._decisions(rep, only=ds)
                except Exception as exc:  # noqa: BLE001
                    self.errors.append(f"decision_category {cid}: {type(exc).__name__}: {exc}")
            try:
                rep = self._rep(owners, anyone) or (self.tags[0] if self.tags else None)
                if rep is not None:
                    items += self.cat._window_vars(rep, [], [], categories=[cid])
            except Exception as exc:  # noqa: BLE001
                self.errors.append(f"category numbers {cid}: {type(exc).__name__}: {exc}")
            kinds = {d.id: d.kind for d in mine}
            for it in self._sorted(items):
                own, anyone_d = d_owners.get(it.id, (owners, anyone))
                kind = "mission" if kinds.get(it.id) == "mission" else None
                win.entries.append(self._entry(it, own, anyone_d, win, kind))
            out.append(win)
        return out

    def _inlay_windows(self) -> list[Window]:
        trees = {t.id: t for t in self.ctx.index.trees}
        out = []
        for window in sorted(self.cat.inlays().values(), key=lambda w: w.id):
            if not self._keep(window.source):
                self.vanilla_left["inlay_window"] += 1
                continue
            owners = tuple(dict.fromkeys(t for tree in window.trees if tree in trees
                                         for t in trees[tree].tags))
            readable, why = self._window_readable(window.id)
            names = self.ctx.names({window.id})
            win = Window(window.id, "inlay", label=names.get(window.id, ""), source=window.source,
                         owners=owners, window=window.window, readable=readable, read_why=why)
            if owners:
                try:
                    items = self.cat._inlay_buttons(owners[0], [window]) + self.cat._window_vars(
                        owners[0], [], [window], categories=())
                except Exception as exc:  # noqa: BLE001
                    self.errors.append(f"inlay {window.id}: {type(exc).__name__}: {exc}")
                    items = []
                win.entries = [self._entry(it, owners, False, win) for it in self._sorted(items)]
            else:
                win.readable, win.read_why = False, "no focus tree of the playset shows it"
            out.append(win)
        return out

    def _bop_windows(self) -> list[Window]:
        out = []
        files: dict[str, str] = {}
        for path in self.ctx._files("common/bop"):
            for key, _op, body in self.ctx._read(path):
                if key and isinstance(body, list):
                    files[key] = self.cat._rel(path)
        for bar in sorted(self.ctx.balances().values(), key=lambda b: b.id):
            if not self._keep(bar.source):
                self.vanilla_left["bop"] += 1
                continue
            owner = bar.id[:3] if bar.id[3:4] == "_" and bar.id[:3] in self.ctx.index.tags else None
            stem = files.get(bar.id, "").rsplit("/", 1)[-1].removesuffix(".txt")
            if owner is None and stem in self.ctx.index.tags:
                owner = stem
            cat = self.ctx.categories().get(bar.decision_category or "")
            if owner is None and cat is not None:
                own, _any = self.owners([cat.allowed, cat.visible], cat.id)
                owner = own[0] if own else None
            names = self.ctx.names({bar.id})
            win = Window(bar.id, "bop", label=names.get(bar.id, ""), source=bar.source,
                         owners=(owner,) if owner else (), category=bar.decision_category)
            if owner:
                items = [it for it in self.cat._bop(owner) if it.group == bar.id]
                win.entries = [self._entry(it, (owner,), False, win) for it in self._sorted(items)]
            else:
                win.readable, win.read_why = False, ("no country owns the bar by its id, its "
                                                     "decision category or its file name")
            out.append(win)
        return out

    def _palettes(self) -> list[Window]:
        """Each continuous focus built for a country its ``available`` allows (``_continuous``
        drops the focuses a tag test rules out for the country it builds for)."""
        out: dict[str, Window] = {}
        by_rep: dict[str, list[str]] = {}
        own: dict[str, tuple[tuple[str, ...], bool]] = {}
        for ident, info in self.cat.continuous_focuses().items():
            if not self._keep(info["source"]):
                self.vanilla_left["continuous_focus"] += 1
                continue
            owners, anyone = self.owners([S.block(info["spec"], "available") or []], ident)
            rep = self._rep(owners, anyone)
            own[ident] = (owners, anyone)
            if rep is not None:
                by_rep.setdefault(rep, []).append(ident)
        for rep, idents in by_rep.items():
            for it in self.cat._continuous(rep):
                if it.id not in idents:
                    continue
                owners, anyone = own[it.id]
                win = out.setdefault(it.group, Window(it.group, "palette", label=it.group_label,
                                                      source=it.source, any_country=True))
                win.entries.append(self._entry(it, owners, anyone, win))
        return list(out.values())

    def _diplomacy(self) -> list[Window]:
        rep = self.tags[0] if self.tags else None
        if rep is None:
            return []
        items = [it for it in self.cat._diplo(rep) if self._keep(it.source)]
        if not items:
            return []
        win = Window("scripted_diplomatic_actions", "diplomacy", label="Diplomatic actions (scripted)",
                     source=items[0].source, any_country=True)
        win.entries = [self._entry(it, (), True, win) for it in self._sorted(items)]
        return [win]

    # --- coverage ----------------------------------------------------------------------------

    def entries(self) -> list[Entry]:
        return [e for w in self.windows() for e in w.entries]

    def coverage(self) -> dict:
        """``{"windows": {kind: {...}}, "items": {kind: {total, readable, pressable, steered,
        read_only, refused}}, "reasons": {kind: [(reason, n), ...]}, "definitions": ...}``."""
        items: dict[str, dict[str, int]] = {}
        reasons: dict[str, Counter] = {}
        for e in self.entries():
            row = items.setdefault(e.kind, {"total": 0, "readable": 0, **{v: 0 for v in VERDICTS}})
            row["total"] += 1
            row["readable"] += int(e.readable)
            row[e.verdict] += 1
            if e.verdict == "refused":
                reasons.setdefault(e.kind, Counter())[reason_class(e.item.fidelity_reason, e.kind)] += 1
            if not e.readable and e.read_why:
                reasons.setdefault(f"{e.kind} (unread)", Counter())[reason_class(e.read_why, "")] += 1
        windows: dict[str, dict[str, int]] = {}
        for w in self.windows():
            row = windows.setdefault(w.kind, {"total": 0, "readable": 0, "with_buttons": 0,
                                              "with_numbers": 0})
            row["total"] += 1
            row["readable"] += int(w.readable)
            row["with_buttons"] += int(any(e.kind == "gui_button" or e.kind == "inlay_button"
                                           for e in w.entries))
            row["with_numbers"] += int(any(e.kind == "window_var" for e in w.entries))
        return {"windows": windows, "items": {k: items[k] for k in KINDS if k in items},
                "reasons": {k: v.most_common() for k, v in reasons.items()},
                "definitions": self.cat.definitions(), "defined": self.defined(),
                "vanilla_left": dict(self.vanilla_left),
                "errors": list(self.errors)}

    def defined(self) -> dict[str, int]:
        """What the listed sources define, counted from the definitions (not from the atlas), so
        the coverage can be checked against it: every one should be catalogued once."""
        guis = [g for g in self.ctx.guis().values() if self._keep(g.source)]
        decisions = [d for d in self.ctx.decisions().values() if self._keep(d.source)]
        inlays = [w for w in self.cat.inlays().values() if self._keep(w.source)]
        return {"scripted_gui": len(guis), "gui_button": sum(len(g.buttons) for g in guis),
                "decision": sum(1 for d in decisions if d.kind == "decision"),
                "targeted_decision": sum(1 for d in decisions if d.kind == "targeted"),
                "mission": sum(1 for d in decisions if d.kind == "mission"),
                "decision_category": len({d.category for d in decisions}),
                "inlay_window": len(inlays), "inlay_button": sum(len(w.buttons) for w in inlays),
                "continuous_focus": sum(1 for f in self.cat.continuous_focuses().values()
                                        if self._keep(f["source"]))}

    # --- pages -------------------------------------------------------------------------------

    def window(self, ident: str) -> Window | None:
        for w in self.windows():
            if w.id == ident:
                return w
        return None

    def page(self, win: Window) -> str:
        """One screen as a page: what it shows, each button and decision with what it does, its
        cost, when it can be pressed and whether the harness can press it."""
        title = f"{win.label} (`{win.id}`)" if win.label and win.label != win.id else f"`{win.id}`"
        kind_text = {"scripted_gui": "custom window", "decision_category": "decision category",
                     "inlay": "focus-tree window", "bop": "balance of power",
                     "palette": "continuous focuses", "diplomacy": "scripted diplomacy"}[win.kind]
        lines = [f"## {title}", ""]
        who = ("any country" if win.any_country and not win.owners else
               ", ".join(win.owners) + (" (and any country its conditions allow)" if win.any_country else "")
               if win.owners else "no country (its tag tests rule out every one)")
        meta = [f"{kind_text}, from {win.source}", f"for {who}"]
        if win.context and win.context != "player_context":
            meta.append(f"context {win.context}")
        if win.category:
            meta.append(f"drawn in the decision category `{win.category}`")
        if win.window:
            meta.append(f".gui window `{win.window}`")
        lines.append("; ".join(meta) + ".")
        if win.description:
            lines += ["", _short(win.description, 600)]
        if not win.readable and win.read_why:
            lines += ["", f"Not readable: {win.read_why}."]
        if win.lists:
            lines += ["", "Lists: " + "; ".join(f"`{k}` rows from `{v.get('array')}`"
                                                for k, v in win.lists.items())]
        numbers = [e for e in win.entries if e.kind == "window_var"]
        ranges = [e for e in win.entries if e.kind == "bop_range"]
        if numbers:
            lines += ["", "What the screen shows:"]
            for e in numbers:
                ex = e.item.extra or {}
                where = e.item.element or ex.get("loc_key") or ""
                label = e.item.label if e.item.label and e.item.label != e.item.id else ""
                kind = "variable" if ex.get("binding_kind") == "var" else "getter"
                state = "read by the probe" if e.readable else f"not read ({e.read_why})"
                row = e.item.extra.get("row") if e.readable else None
                if row:
                    state += f", row by row from `{row['array']}`"
                lines.append(f"- `{ex.get('binding')}` ({kind}"
                             + (f", in `{where}`" if where else "") + ")"
                             + (f": {label}" if label else "") + f"; {state}")
        if ranges:
            lines += ["", "Ranges:"]
            for e in ranges:
                ex = e.item.extra or {}
                lines.append(f"- `{e.item.id}`: {ex.get('min')} to {ex.get('max')}"
                             + (f", side {ex.get('side')}" if ex.get("side") else "")
                             + (f", modifiers {', '.join(ex.get('modifiers') or {})}"
                                if ex.get("modifiers") else ""))
        actions = [e for e in win.entries if e.kind not in READ_KINDS]
        if actions:
            heading = {"scripted_gui": "Buttons", "inlay": "Buttons"}.get(win.kind, "Items")
            lines += ["", f"{heading}:"]
            for e in actions:
                lines.append(self._item_line(e))
        if not win.entries:
            lines += ["", "Nothing to read or press is defined in it."]
        return "\n".join(lines)

    def _item_line(self, e: Entry) -> str:
        it = e.item
        name = f"{it.label} (`{it.id}`)" if it.label and it.label != it.id else f"`{it.id}`"
        bits = [f"- **{name}**" + (f" [{e.kind}]" if e.kind not in ("gui_button", "decision") else "")]
        if it.description:
            bits.append(f"  - says: {_short(it.description, 300)}")
        does = readable_script(it.effect)
        if does:
            bits.append(f"  - does: {does}")
        cost = cost_text(it)
        if cost:
            bits.append(f"  - costs: {cost}")
        when = [f"{c.label}: {c.readable or readable_script(c.script)}" for c in it.guard
                if c.label not in ("cost", "not_active")]
        if when:
            bits.append("  - can be pressed when: " + _short("; ".join(when), 500))
        if it.args:
            need = []
            if "target" in it.args:
                need.append("a target" + (f" (one of {', '.join(it.targets)})" if it.targets else ""))
            if "row" in it.args:
                need.append(f"a list row (from `{it.row_array}`)")
            bits.append("  - needs: " + ", ".join(need))
        verdict = {"pressable": "the LLM can press it", "steered": "the game's AI does it, steered",
                   "refused": "the LLM cannot press it", "read_only": "read only"}[e.verdict]
        why = it.fidelity_reason
        bits.append(f"  - {verdict}" + (f": {_short(why, 300)}" if why else "")
                    + ("" if e.readable else f" (its state is not read: {_short(e.read_why, 200)})"))
        return "\n".join(bits)

    def render(self, title: str = "") -> str:
        """Every page, with the coverage table first."""
        cov = self.coverage()
        lines = [f"# {title or 'Mod atlas'}", "", render_coverage(cov), ""]
        for win in self.windows():
            lines += [self.page(win), ""]
        return "\n".join(lines).rstrip() + "\n"

    def to_json(self) -> dict:
        return {"playset": self.cat.playset.name, "playset_hash": self.cat.playset_hash,
                "coverage": self.coverage(), "windows": [w.to_dict() for w in self.windows()]}

    def dumps(self) -> str:
        return json.dumps(self.to_json(), indent=1, ensure_ascii=False)


#: Refusal reasons, folded into classes for the coverage table (first match wins).
_REASONS: tuple[tuple[str, str], ...] = (
    ("a cheat or debug tool", "a cheat or debug tool (refused by default)"),
    ("a mission", "mission (the game activates it)"),
    ("window's context is", "window context is not the player (a selected state, country or icon)"),
    ("changes more than this country", "changes other countries (needs allow_global)"),
    ("read FROM", "reads FROM or PREV outside its screen"),
    ("reads FROM", "reads FROM or PREV outside its screen"),
    ("PREV", "reads FROM or PREV outside its screen"),
    ("no effect block", "inert (no effect)"),
    ("always = no", "never takeable (available always = no)"),
    ("script value", "variable cost"),
    ("custom_cost_trigger", "effect takes a resource with no cost trigger"),
    ("target_array", "targets computed by the game"),
    ("state-targeted", "state-targeted with no static targets"),
    ("is_ai", "tests is_ai"),
    ("dynamic lists", "button not placed in its window or list"),
    ("no array", "list row with no array"),
    ("drawn in a list row", "number drawn in a list row"),
    ("id has characters", "id the harness will not write"),
    ("DLC", "needs a DLC that is off"),
    ("needs", "needs a DLC that is off"),
    ("visibility depends on a list row", "visibility depends on a list row"),
    ("which targets it is offered", "visibility depends on its targets"),
    ("negative cost", "negative cost"),
)


def reason_class(reason: str, kind: str) -> str:
    text = reason or ""
    for needle, label in _REASONS:
        if needle in text:
            return label
    return _short(text, 80) or "(no reason given)"


def render_coverage(cov: dict) -> str:
    lines = ["| Kind | Catalogued | Readable | Pressable | Steered (AI) | Read only | Refused |",
             "|---|---|---|---|---|---|---|"]
    for kind, row in cov["items"].items():
        lines.append(f"| {kind} | {row['total']} | {row['readable']} | {row['pressable']} | "
                     f"{row['steered']} | {row['read_only']} | {row['refused']} |")
    wins = cov["windows"]
    if wins:
        lines += ["", "| Screens | Total | Readable | With buttons | With numbers |", "|---|---|---|---|---|"]
        for kind, row in wins.items():
            lines.append(f"| {kind} | {row['total']} | {row['readable']} | {row['with_buttons']} | "
                         f"{row['with_numbers']} |")
    if cov["reasons"]:
        lines += ["", "Why not:"]
        for kind, pairs in cov["reasons"].items():
            lines.append(f"- {kind}: " + "; ".join(f"{label} {n}" for label, n in pairs[:6]))
    if cov.get("errors"):
        lines += ["", "Errors while building: " + "; ".join(cov["errors"][:10])]
    return "\n".join(lines)


# --- static checks --------------------------------------------------------------------------------


#: Guard clauses the catalog writes itself (not the mod's): never "copied from the mod".
HARNESS_CLAUSES = frozenset({"cost", "not_active", "target_in_list", "target_exists",
                             "target_in_array", "state_target"})


@dataclass
class CheckResult:
    pressed: int = 0
    unbalanced: list[str] = field(default_factory=list)
    harness: list[tuple[str, str]] = field(default_factory=list)      # (item key, finding)
    mod_own: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)       # (item key, error)
    probes: dict[str, dict] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"pressed": self.pressed, "unbalanced": self.unbalanced,
                "harness": self.harness, "mod_own": self.mod_own, "failed": self.failed,
                "probes": self.probes}

    @property
    def clean(self) -> bool:
        return not (self.unbalanced or self.harness or self.failed or any(
            p.get("unbalanced") or p.get("harness") or p.get("error") for p in self.probes.values()))


def balanced(text: str) -> bool:
    depth = 0
    for token in re.findall(r'"[^"\n]*"|#[^\n]*|[{}]', text):
        if token == "{":
            depth += 1
        elif token == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _press_args(item: SurfaceItem, tags: list[str]) -> tuple[str | None, int | None]:
    target = None
    if "target" in item.args:
        if item.targets:
            target = item.targets[0]
        elif (item.extra or {}).get("target_kind") == "state":
            target = "1"
        else:
            target = next((t for t in tags if t != item.tag), item.tag)
    row = 1 if "row" in item.args else None
    return target, row


def static_checks(atlas: Atlas, probe_tags=(), *, scripted=None, table=None) -> CheckResult:
    """Generate and check the press script of every pressable entry, and the surface probe of
    each of ``probe_tags``. ``scripted``: ``scope_check.playset_scripted(playset)`` (read here
    when None)."""
    from .. import scope_check as C
    from .. import surface_ops
    from .. import surface_probe as P

    scripted = scripted if scripted is not None else C.playset_scripted(atlas.cat.playset)
    table = table if table is not None else C.load_snapshot()      # once, not per check
    out = CheckResult()
    seen: set[str] = set()

    def own_words(it: SurfaceItem) -> set[tuple[str, str, str]]:
        """(name, via, scope) of the findings the item's own clauses and effect give on their own,
        in the scope the mod wrote them for (a targeted decision's with FROM as the target the
        press names): those the press copied verbatim."""
        words: set[tuple[str, str, str]] = set()
        from .gui import PLAYER_CONTEXTS, SELECTED_CONTEXTS

        context = (it.extra or {}).get("context", "player_context")
        if context not in PLAYER_CONTEXTS and context not in SELECTED_CONTEXTS:
            return words    # the mod runs these in a view the harness does not give
        target = _press_args(it, atlas.tags)[0]
        parts = []
        for c in it.guard:
            if c.label in HARNESS_CLAUSES or c.scope == "row" or (TARGET in c.script and not target):
                continue
            script = c.script.replace(TARGET, target or "")
            parts.append((f"{target} = {{ {script} }}" if c.scope == "target" else script, "trigger"))
        if it.action and (TARGET not in it.action or (target and it.kind == "gui_button")) \
                and "row" not in it.args:
            parts.append((it.action.replace(TARGET, target or ""), "effect"))
        for script, ctx in parts:
            for f in C.check(f"llmb_atlas_own = {{\n{script}\n}}", "COUNTRY", ctx, table,
                             definitions=True, scripted=scripted):
                words.add((f.name, f.via, f.scope))
        return words

    def judge(key: str, text: str, sink_h, sink_m, item: SurfaceItem | None = None) -> None:
        found = C.check(f"llmb_atlas_check = {{\n{text}\n}}", "COUNTRY", "effect", table,
                        definitions=True, scripted=scripted)
        copied = own_words(item) if item is not None and found else set()
        for f in found:
            if f.mod_own:
                sink_m.append((key, str(f)))
            elif (f.name, f.via, f.scope) in copied:
                sink_m.append((key, f"{f} [copied from the mod's own clause or effect]"))
            else:
                sink_h.append((key, str(f)))

    for e in atlas.entries():
        if e.verdict != "pressable" or e.kind in READ_KINDS:
            continue
        it = e.item
        key = f"{it.tag}:{e.key}"
        if key in seen:
            continue
        seen.add(key)
        target, row = _press_args(it, atlas.tags)
        try:
            text = surface_ops.press_script(atlas.cat, it, it.tag, target=target, row=row)
        except Exception as exc:  # noqa: BLE001 - a press the route refuses is a finding too
            out.failed.append((key, f"{type(exc).__name__}: {exc}"))
            continue
        out.pressed += 1
        if TARGET in text or not balanced(text):
            out.unbalanced.append(key)
            continue
        judge(key, text, out.harness, out.mod_own, it)
    for tag in probe_tags:
        info: dict = {"harness": [], "mod_own": [], "unbalanced": False}
        try:
            text = P.probe_script(atlas.cat, tag)
            info["bytes"] = len(text.encode("utf-8"))
            info["unbalanced"] = not balanced(text)
            h: list = []
            m: list = []
            found = C.check(text, "COUNTRY", "effect", table, definitions=True, scripted=scripted)
            copied: set[tuple[str, str, str]] = set()
            if any(not f.mod_own for f in found):
                for it in atlas.cat.items(tag):
                    copied |= own_words(it)
            for f in found:
                if f.mod_own:
                    m.append(str(f))
                elif (f.name, f.via, f.scope) in copied:
                    m.append(f"{f} [copied from the mod's own clause or effect]")
                else:
                    h.append(str(f))
            info["harness"], info["mod_own"] = h, m
        except Exception as exc:  # noqa: BLE001
            info["error"] = f"{type(exc).__name__}: {exc}"
        out.probes[tag] = info
    return out


def render_checks(res: CheckResult) -> str:
    lines = [f"Press scripts generated: {res.pressed}; unbalanced braces: {len(res.unbalanced)}; "
             f"refused by the route: {len(res.failed)}; scope findings, harness: {len(res.harness)}, "
             f"the mod's own: {len(res.mod_own)}."]
    for key, text in res.harness[:12]:
        lines.append(f"- harness: {key}: {text}")
    for key, text in res.failed[:8]:
        lines.append(f"- refused: {key}: {_short(text, 200)}")
    for key, text in res.mod_own[:6]:
        lines.append(f"- mod's own: {key}: {text}")
    for tag, info in res.probes.items():
        if info.get("error"):
            lines.append(f"- probe {tag}: error {info['error']}")
        else:
            lines.append(f"- probe {tag}: {info.get('bytes', 0)} bytes, braces "
                         f"{'unbalanced' if info.get('unbalanced') else 'balanced'}, scope findings "
                         f"harness {len(info.get('harness', []))}, mod's own {len(info.get('mod_own', []))}")
            for text in info.get("harness", [])[:5]:
                lines.append(f"  - {text}")
    return "\n".join(lines)
