"""``you/surfaces.md`` and the ``surfaces`` view: what the country can see and press now (parity
audit §4.3, wave 3c).

Grouped as the game's screens are: decisions by category (with costs, and why a visible one
cannot be taken), custom windows (their numbers and buttons), focus-tree windows, balance of
power, continuous focuses and scripted diplomatic actions. The numbers come from the surface
probe's log lines (``surface_probe``); the names, costs and conditions from the surface catalog.

The fake-human-player rule: only what the person playing the country would see is named. An
item whose visibility clauses failed, or whose window or category is not drawn, is left out and
only counted; so is an item the probe cannot evaluate. Before the first probe line, the page says
so and names nothing.

Each item is one of:

* **press now**: every clause holds (cost included); the harness can do it as written
  (``press``, PR 3b), or the line says why it cannot (refused) or how it is done (steered);
* **blocked**: drawn but greyed out, with the clause that fails (the game's tooltip);
* **running**: a decision already active;
* **visible, not fully checked**: drawn, but a condition the probe cannot run outside its screen
  (a list row, a target computed by the game) decides at the press.

Alerts: the news hook reads the probe lines as they arrive and tells the chat when decisions or
buttons become pressable ("2 newly available: ...").
"""

from __future__ import annotations

import threading

from . import hooks
from . import surface_probe as P

#: Screens in the order the page lists them, with their headings.
SCREENS = (("decisions", "Decisions"), ("windows", "Custom windows"),
           ("inlays", "Focus-tree windows"), ("balance_of_power", "Balance of power"),
           ("continuous_focus", "Continuous focuses"),
           ("diplomacy", "Diplomatic actions (scripted)"))
#: Items listed per group before "+N more".
CAP = 40

_STATES: dict[str, P.SurfaceState] = {}
_LOCK = threading.RLock()

_FLAG_TEXT = {
    "targets_unchecked": "targets are checked at the press",
    "rows_unchecked": "per list row, checked at the press",
    "av_unchecked": "a condition is checked at the press",
    "co_unchecked": "the cost is checked at the press",
}


def state_for(tag: str) -> P.SurfaceState:
    """The probe state the news hook has gathered for ``tag`` in this process."""
    tag = tag.upper()
    with _LOCK:
        if tag not in _STATES:
            _STATES[tag] = P.SurfaceState(tag)
        return _STATES[tag]


def reset() -> None:
    with _LOCK:
        _STATES.clear()


def _cost_text(item) -> str:
    if item is None:
        return ""
    cost = item.cost
    parts = []
    if cost.political_power:
        parts.append(f"{cost.political_power:g} political power")
    if cost.command_power:
        parts.append(f"{cost.command_power:g} CP")
    if cost.daily_political_power:
        parts.append(f"{cost.daily_political_power:g} political power a day")
    if cost.raw:
        parts.append(f"cost {cost.raw}")
    if cost.paid_by_effect:
        parts.append("takes " + ", ".join(cost.paid_by_effect))
    return ", ".join(parts)


def _name(item, key: str) -> str:
    ident = key.split(":", 1)[1]
    if item is not None and item.label and item.label != ident:
        return f"{item.label} (`{ident}`)"
    return f"`{ident}`"


def _why(entry: P.Entry, st: P.ItemState, item) -> str:
    texts = []
    for role in ("av", "co"):
        if role in st.failed:
            got = entry.why.get(role) or []
            if role == "co" and not got and item is not None:
                got = [f"needs {_cost_text(item)}"]
            texts += got
    if not texts:
        return "a condition fails"
    text = "; ".join(dict.fromkeys(texts)).replace("$TARGET$", "the target ")
    return text if len(text) <= 300 else text[:297] + "..."


def _how(item) -> str:
    """How the harness does a pressable item (empty: an exact press)."""
    if item is None:
        return ""
    if item.fidelity == "no":
        return f"the harness cannot press it: {item.fidelity_reason}"
    if item.fidelity == "steered":
        reason = item.fidelity_reason
        return f"steered: {reason if len(reason) <= 160 else reason[:157] + '...'}"
    return ""


def selection_rows(items: dict) -> list[dict]:
    """Buttons on windows drawn for a selected state or country (#643): the probe cannot read
    them without a selection, so they are listed with how to name one; the press checks the
    window's and the button's own conditions in the target's scope."""
    from .modcontext.gui import SELECTED_CONTEXTS

    out = []
    for key, item in sorted(items.items()):
        extra = getattr(item, "extra", None) or {}
        if item.kind != "gui_button" or extra.get("context") not in SELECTED_CONTEXTS:
            continue
        if item.fidelity == "no":
            continue
        kind = SELECTED_CONTEXTS[extra["context"]]
        out.append({"id": item.id, "name": _name(item, key), "window": item.group,
                    "target": kind, "cost": _cost_text(item)})
    return out


def build(tag: str, layout: P.Layout | None, state: P.SurfaceState | None,
          items: dict | None = None) -> dict:
    """The view's data: per screen, the shown groups with their numbers and items."""
    tag = tag.upper()
    items = items or {}
    if layout is None:
        return {"tag": tag, "error": "no surface probe layout (the playset index is not loaded)"}
    if state is None or not (state.chunks or state.windows):
        return {"tag": tag, "probed": False, "playset_hash": layout.playset_hash,
                "note": "no probe line yet: the probe runs weekly in the game (on_weekly), monthly "
                        "in full, and on demand (live op surface_probe); nothing is named until "
                        "it has run, because only the game can say what the screens show"}
    stale = bool(state.playset_hash and state.playset_hash != layout.playset_hash)
    decoded, shown = P.decode(layout, state)
    entries = {e.key: e for ch in layout.chunks for e in ch.entries}
    # Each key's entries with their chunk's group, in the chunks' order: an item's group is that
    # of the first chunk that holds its entry. Asking every chunk's list for every item compared
    # each item with every other one (#928: half of what was left of a live tree pass).
    homes: dict[str, list] = {}
    for ch in layout.chunks:
        for e in ch.entries:
            homes.setdefault(e.key, []).append((ch.group, e))
    hidden = sum(1 for st in decoded.values() if st.state == P.HIDDEN)
    unknown = sum(1 for st in decoded.values() if st.state == P.UNKNOWN)
    groups: dict[str, dict] = {}

    def home(group: str) -> str:
        """Where the game draws a group: a category's GUI and its numbers sit in the category."""
        parent = layout.groups.get(group, {}).get("shown_by")
        return parent if parent in layout.groups else group

    for key, st in decoded.items():
        entry = entries[key]
        group = next(g for g, e in homes[key] if e is entry or e == entry)
        if st.state in (P.HIDDEN, P.UNKNOWN) or not shown.get(group):
            continue
        item = items.get(key)
        row = {"id": key.split(":", 1)[1], "kind": entry.kind, "name": _name(item, key),
               "state": st.state, "row": entry.row}
        if st.state == P.BLOCKED:
            row["why"] = _why(entry, st, item)
        if cost := _cost_text(item):
            row["cost"] = cost
        if st.state in (P.PRESS_NOW, P.UNCHECKED) and (how := _how(item)):
            row["how"] = how
        if item is not None and item.targets:
            row["targets"] = ", ".join(item.targets)
        flags = [_FLAG_TEXT[f] for f in st.flags if f in _FLAG_TEXT]
        if flags:
            row["note"] = "; ".join(flags)
        if item is not None and item.fidelity == "no":
            row["refused"] = True
        groups.setdefault(home(group), {"items": []})["items"].append(row)
    for w in layout.windows:
        if not shown.get(w.group):
            continue
        value = state.windows.get(w.w)
        if value is None:
            continue
        values = groups.setdefault(home(w.group), {"items": []}).setdefault("values", {})
        name = w.binding if w.binding not in values else f"{w.group}: {w.binding}"
        if "rows" in value:
            # One value per drawn row, in the list's order (#662).
            rows = value["rows"]
            values[name] = ", ".join(f"row {r + 1}: {rows[r]}" for r in sorted(rows)) or "no rows"
        else:
            values[name] = value["v"]
    if state.bar and layout.bar and shown.get(layout.bar):
        g = groups.setdefault(layout.bar, {"items": []})
        g.setdefault("values", {})["balance"] = state.bar.get("v", "")
        if state.bar.get("wk"):
            g["values"]["weekly change"] = state.bar["wk"]
    screens: dict[str, list] = {}
    for group, data in groups.items():
        info = layout.groups.get(group, {})
        label = info.get("label") or group.split(":", 1)[-1]
        data["items"].sort(key=lambda r: ({P.PRESS_NOW: 0, P.UNCHECKED: 1, P.BLOCKED: 2,
                                           P.RUNNING: 3, P.SHOWN: 4}.get(r["state"], 5), r["row"]))
        screens.setdefault(info.get("screen", "windows"), []).append(
            {"group": group, "label": label, **data})
    return {"tag": tag, "probed": True, "date": state.date, "playset_hash": layout.playset_hash,
            "rewound": state.rewound, "selection": selection_rows(items),
            "stale_playset": stale, "screens": screens, "hidden": hidden, "not_yet_probed": unknown,
            "unprobed": len(layout.unprobed)}


_STATE_WORDS = {P.PRESS_NOW: "press now", P.BLOCKED: "blocked", P.RUNNING: "running",
                P.SHOWN: "current", P.UNCHECKED: "visible, not fully checked"}


def render(data: dict) -> str:
    tag = data.get("tag", "")
    out = [f"# What {tag}'s screens show: decisions, custom windows, minigames", ""]
    if "error" in data:
        return "\n".join(out + [f"({data['error']})", ""])
    if not data.get("probed"):
        return "\n".join(out + [data.get("note", ""), ""])
    out.append(f"As of the probe of {data.get('date') or 'an unknown date'} (weekly, monthly in "
               "full). Press with `press` and the item's id; steered items are done by the game's "
               "AI at its own moment.")
    if data.get("rewound"):
        out.append("NOTE: an earlier save was loaded since the last full probe; what is listed is "
                   "from the probe lines logged after the load, the rest waits for the next full "
                   "run (monthly, or the surface_probe op).")
    if data.get("stale_playset"):
        out.append("WARNING: the probe ran on a different playset than the one loaded now; the "
                   "lines are ignored until the game logs a probe of this playset.")
    out.append("")
    for screen, heading in SCREENS:
        groups = data["screens"].get(screen)
        if not groups:
            continue
        out += [f"## {heading}", ""]
        for g in groups:
            title = g["label"] if g["label"] == g["group"] else f"{g['label']} (`{g['group']}`)"
            out.append(f"### {title}")
            for name, value in (g.get("values") or {}).items():
                out.append(f"- {name}: {value}")
            for row in g["items"][:CAP]:
                word = _STATE_WORDS.get(row["state"], row["state"])
                if row.get("refused") and row["state"] in (P.PRESS_NOW, P.UNCHECKED):
                    word = "available in the game, not pressable here"
                text = f"- {word}: {row['name']}"
                if row.get("cost"):
                    text += f" ({row['cost']})"
                if row.get("targets"):
                    text += f" (targets: {row['targets']})"
                if row.get("why"):
                    text += f": needs {row['why']}"
                if row.get("how"):
                    text += f" [{row['how']}]"
                if row.get("note"):
                    text += f" ({row['note']})"
                out.append(text)
            if len(g["items"]) > CAP:
                out.append(f"- +{len(g['items']) - CAP} more (view `surfaces id={g['group']}`)")
            out.append("")
    sel = data.get("selection") or []
    if sel:
        out += ["## Windows drawn for a selected state or country", "",
                "Open when you select a state (left click) or a country on the map. Press with "
                "`press`, the item's id and `target=` the state's id or name, or the country's "
                "tag; the window's and the button's own conditions are checked for that target at "
                "the press.", ""]
        for row in sel[:CAP]:
            text = f"- {row['name']} [target: a {row['target']}]"
            if row.get("cost"):
                text += f" ({row['cost']})"
            out.append(text)
        if len(sel) > CAP:
            out.append(f"- +{len(sel) - CAP} more")
        out.append("")
    counts = []
    if data.get("hidden"):
        counts.append(f"{data['hidden']} items are not shown on your screens now")
    if data.get("not_yet_probed"):
        counts.append(f"{data['not_yet_probed']} wait for the next probe")
    if data.get("unprobed"):
        counts.append(f"{data['unprobed']} cannot be checked outside their own screen")
    if counts:
        out += ["Not listed: " + "; ".join(counts) + ".", ""]
    return "\n".join(out)


def _items_for(index, tag: str) -> dict:
    if index is None:
        return {}
    try:
        return {it.key: it for it in P.catalog_for(index).items(tag)}
    except Exception:  # noqa: BLE001
        return {}


def _layout(index, tag: str) -> P.Layout | None:
    return P.layout_for(index, tag) or P.known_layout(tag)


def page_data(tag: str, index=None, log_lines=None) -> dict:
    tag = tag.upper()
    layout = _layout(index, tag)
    state = P.SurfaceState(tag)
    state.feed(log_lines or [])
    with _LOCK:
        live = state_for(tag)
        snapshot = P.SurfaceState(tag, live.playset_hash, live.date, dict(live.chunks),
                                  dict(live.windows), dict(live.bar), live.runs, live.full,
                                  live.rewound)
    rewound = state.rewound or snapshot.rewound
    state = state.merge(snapshot)
    state.rewound = rewound
    return build(tag, layout, state, _items_for(index, tag))


def on_screen(tag: str, index=None) -> dict[str, str]:
    """``{item id: state}`` of what the country's screen shows now; empty before the probe ran."""
    data = page_data(tag, index)
    return {row["id"]: row["state"]
            for groups in (data.get("screens") or {}).values()
            for group in groups for row in group.get("items", ())}


def surfaces_page(ctx) -> str:
    """``you/surfaces.md`` (world tree)."""
    tag = str(getattr(ctx, "tag", "") or "").upper()
    index = getattr(getattr(ctx, "src", None), "index", None)
    return render(page_data(tag, index, getattr(ctx, "log_lines", None)))


def _filter(data: dict, ident: str | None) -> dict:
    if not ident or "screens" not in data:
        return data
    want = ident.strip()
    if want in data["screens"]:
        return {**data, "screens": {want: data["screens"][want]}}
    out = {}
    for screen, groups in data["screens"].items():
        kept = [g for g in groups if want in (g["group"], g["label"])]
        if kept:
            out[screen] = kept
    if not out:
        return {**data, "screens": {}, "error": f"no shown screen or window named {want!r}"}
    return {**data, "screens": out}


@hooks.view("surfaces", "decisions, custom windows, minigame numbers and buttons you can see and "
                        "press now; id=<screen|category|window>")
def surfaces_view(ctx, ident: str | None) -> dict:
    tag = str(ctx.tag).upper()
    return _filter(page_data(tag, ctx.index), ident)


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Gather the probe lines; at the end of a run, name what became pressable."""
    if "LLMB|v5|surf" not in line:
        return None
    tag = str(tag).upper()
    row = P.parse_line(line)
    if row is None or row.get("tag", "").upper() != tag:
        return None
    with _LOCK:
        state = state_for(tag)
        if row["kind"] == "surfbegin":
            _BEFORE[tag] = P.SurfaceState(tag, state.playset_hash, state.date,
                                          dict(state.chunks), dict(state.windows), dict(state.bar))
        state.feed([line])
        if row["kind"] != "surfend":
            return None
        before = _BEFORE.pop(tag, None)
    layout = P.known_layout(tag, state.playset_hash)
    if layout is None or before is None or not before.chunks:
        return None
    new = P.newly_pressable(layout, before, state)
    if not new:
        return None
    names = ", ".join(k.split(":", 1)[1] for k in new[:6])
    more = f" (+{len(new) - 6} more)" if len(new) > 6 else ""
    return f"{len(new)} newly available to press: {names}{more} (you/surfaces.md)"


_BEFORE: dict[str, P.SurfaceState] = {}


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    world_file.register_page("you/surfaces.md", surfaces_page)


_register()
