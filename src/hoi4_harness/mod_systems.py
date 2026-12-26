"""``you/systems.md``: what this playset adds for the country, in the mod's own words (#655).

A total conversion or an overhaul brings systems the base game does not have: an economy window,
an election, an investigation, a balance of power, a council. The surface catalog lists what can be
pressed and read; this page says what each system is, from what the mod itself writes:

* the mod's own descriptor (name, tags) and, for a total conversion, that base-game knowledge
  does not apply;
* each system the country can see (a custom window, a decision category, a balance of power, a
  focus-tree window, a continuous focus palette, a scripted diplomatic action), with its English
  name and the description the mod wrote for it (``<id>_desc`` and the decision category's
  ``_desc``): mechanics a mod explains only in its localisation;
* what the screen shows (its numbers) and what the LLM can press there, with how many cannot be
  pressed and the most common reason;
* the playset's own ideologies, with their English names and descriptions;
* notes from a per-mod adapter (``modcontext/adapters``), where one exists.

Only what the mods define is listed (the base game's windows are known to the model). The page is
built from files, so it is the same each time it is read; the live state is on you/surfaces.md.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from . import hooks

#: Systems listed before "+N more".
CAP = 30
DESC_CHARS = 400

_FAMILY = {"decision": "decisions", "targeted_decision": "decisions", "gui_button": "window",
           "window_var": "window", "inlay_button": "focus-tree window", "bop_range": "balance of power",
           "continuous_focus": "continuous focuses", "scripted_diplo": "diplomatic action"}
_KIND_WORD = {"decisions": "Decision category", "window": "Custom window",
              "focus-tree window": "Focus-tree window", "balance of power": "Balance of power",
              "continuous focuses": "Continuous focus palette",
              "diplomatic action": "Scripted diplomatic action"}
_SPACE = re.compile(r"\s+")


def _short(text: str, n: int = DESC_CHARS) -> str:
    text = _SPACE.sub(" ", (text or "").replace("\\n", " ")).strip()
    return text if len(text) <= n else text[: n - 3].rstrip() + "..."


def _group_key(item) -> str:
    group = item.group or ""
    return group.split(":", 1)[1] if group.startswith("category:") else group


def systems(cat, tag: str) -> dict:
    """The page's data for ``tag``: ``mods``, ``systems`` (one per group), ``ideologies``."""
    from .modcontext.atlas import reason_class

    tag = tag.upper()
    ctx = cat.ctx
    playset = cat.playset
    mods = [m for m in playset.mods if m.name.strip().lower() not in {"llm bridge", "llm_bridge"}]
    groups: dict[str, list] = defaultdict(list)
    for it in cat.items(tag):
        if it.source == "vanilla" or it.kind not in _FAMILY:
            continue
        groups[_group_key(it)].append(it)
    keys = set(groups) | {f"{g}_desc" for g in groups}
    windows = {it.window for its in groups.values() for it in its if it.window}
    keys |= windows | {f"{w}_desc" for w in windows}
    names = ctx.names(keys)
    out = []
    for group, its in groups.items():
        family = Counter(_FAMILY[it.kind] for it in its).most_common(1)[0][0]
        if any(it.kind in ("decision", "targeted_decision") for it in its) and family == "window":
            family = "decisions"
        window = next((it.window for it in its if it.window), None)
        label = names.get(group) or (names.get(window) if window else "") or ""
        desc = names.get(f"{group}_desc") or (names.get(f"{window}_desc") if window else "") or ""
        acts = [it for it in its if it.kind not in ("window_var", "bop_range")]
        press = [it for it in acts if it.fidelity != "no"]
        refused = Counter(reason_class(it.fidelity_reason, it.kind) for it in acts if it.fidelity == "no")
        numbers = [it for it in its if it.kind == "window_var"]
        ranges = [it for it in its if it.kind == "bop_range"]
        out.append({
            "id": group, "kind": family, "label": label, "description": _short(desc),
            "source": its[0].source, "press": len(press), "refused": sum(refused.values()),
            "refused_most": refused.most_common(1)[0][0] if refused else "",
            "press_sample": [it.label or it.id for it in press[:5]],
            "numbers": len(numbers),
            "numbers_read": sum(1 for it in numbers if it.fidelity != "no"),
            "ranges": [it.id.split(".", 1)[-1] for it in ranges][:6],
            "targeted": sum(1 for it in press if "target" in it.args),
        })
    # the systems written for this country first, then the biggest
    out.sort(key=lambda s: (not s["id"].upper().startswith(tag + "_"), -(s["press"] + s["numbers"]),
                            s["id"]))
    mech = ctx.mechanics()
    new_ideologies = list(mech["ideologies"]["new"])
    loc = ctx.names(set(new_ideologies) | {f"{i}_desc" for i in new_ideologies})
    ideologies = [{"id": i, "label": loc.get(i, ""), "description": _short(loc.get(f"{i}_desc", ""), 240)}
                  for i in new_ideologies]
    total_conversion = len(mech.get("replaced_folders") or ()) > 20
    from .modcontext import adapters

    notes = adapters.notes_for(playset, tag)
    return {"tag": tag, "mods": [m.name for m in mods], "total_conversion": total_conversion,
            "systems": out, "ideologies": ideologies, "adapter_notes": notes}


def render(data: dict) -> str:
    tag = data.get("tag", "")
    out = [f"# What this playset adds for {tag}", ""]
    if data.get("error"):
        return "\n".join(out + [f"({data['error']})", ""])
    if not data.get("mods"):
        return "\n".join(out + ["No mods are loaded: the base game's systems only.", ""])
    out.append("Mods, in load order: " + ", ".join(data["mods"]) + ".")
    if data.get("total_conversion"):
        out.append("This is a total conversion: most base-game content is replaced, so the base "
                   "game's countries, focus trees, events and mechanics do not carry over.")
    out.append("Each system below is in the mod's own words. Its live numbers and what can be "
               "pressed right now are on you/surfaces.md; press with `press` and the item's id.")
    out.append("")
    systems_ = data.get("systems") or []
    if systems_:
        out += [f"## Systems ({len(systems_)})", ""]
    for s in systems_[:CAP]:
        title = s["label"] or s["id"]
        title = title if title == s["id"] else f"{title} (`{s['id']}`)"
        out.append(f"### {_KIND_WORD.get(s['kind'], s['kind'])}: {title}")
        if s["description"]:
            out.append(s["description"])
        bits = []
        if s["numbers"]:
            bits.append(f"shows {s['numbers']} numbers ({s['numbers_read']} read by the probe)")
        if s["ranges"]:
            bits.append("ranges: " + ", ".join(s["ranges"]))
        if s["press"]:
            sample = ", ".join(s["press_sample"])
            bits.append(f"{s['press']} you can press" + (f" (e.g. {sample})" if sample else "")
                        + (f", {s['targeted']} of them for a target you name" if s["targeted"] else ""))
        if s["refused"]:
            bits.append(f"{s['refused']} the harness cannot press (mostly: {s['refused_most']})")
        if bits:
            out.append("- " + "; ".join(bits) + ".")
        out.append("")
    if len(systems_) > CAP:
        out += [f"+{len(systems_) - CAP} more systems (view `systems`).", ""]
    if data.get("ideologies"):
        out += ["## Ideologies this playset adds", ""]
        for i in data["ideologies"][:20]:
            line = f"- {i['label'] or i['id']}" + (f" (`{i['id']}`)" if i["label"] else "")
            if i["description"]:
                line += f": {i['description']}"
            out.append(line)
        out.append("")
    if data.get("adapter_notes"):
        out += ["## Notes on these mods", ""]
        out += [f"- {n}" for n in data["adapter_notes"]]
        out.append("")
    return "\n".join(out)


def page_data(tag: str, index=None) -> dict:
    from . import surface_probe as P

    tag = tag.upper()
    if index is None or not hasattr(index, "mod_context"):
        return {"tag": tag, "error": "no playset index is loaded"}
    try:
        cat = P.catalog_for(index)
        return systems(cat, tag)
    except Exception as exc:  # noqa: BLE001 - a page that cannot be built says so
        return {"tag": tag, "error": f"the systems could not be read ({type(exc).__name__}: {exc})"}


def systems_page(ctx) -> str:
    tag = str(getattr(ctx, "tag", "") or "").upper()
    index = getattr(getattr(ctx, "src", None), "index", None)
    return render(page_data(tag, index))


@hooks.view("systems", "what the loaded mods add for you: each custom window, decision category, "
                       "balance of power and ideology, in the mod's own words")
def systems_view(ctx, ident: str | None) -> dict:
    data = page_data(str(ctx.tag), ctx.index)
    if ident and "systems" in data:
        data = {**data, "systems": [s for s in data["systems"] if ident in (s["id"], s["label"])]}
    return data


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    world_file.register_page("you/systems.md", systems_page)


_register()
