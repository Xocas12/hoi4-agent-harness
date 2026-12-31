"""The tank, ship and plane designers as a player sees them, and designing in the baked plan.

A player opens the designer and sees their own designs (modules, upgrades, the stats the screen
adds up), the chassis and modules their research has unlocked, and the experience they have to
spend. The ``designs`` view gives the same from the newest save and the playset's files:

* the save's ``equipments`` block: every design ``creator="<TAG>"`` made, modular (``modules = {}``:
  No Step Back / Man the Guns / By Blood Alone) or older-style (an equipment type with upgrade
  levels and a name, the designers before those DLCs);
* the country's ``technology.technologies`` (researched) against ``enable_equipments`` /
  ``enable_equipment_modules`` of ``common/technologies`` (designers.DesignerData) for what is
  unlocked;
* ``experience_status`` for army / navy / air experience.

Stats are the designer's sum done by hand: the chassis' own stats, plus every module's
``add_stats`` and the upgrades' ``add_stats`` per level, times one plus every module's
``multiply_stats`` and the upgrades' per-level percentages. Country modifiers (research bonuses,
doctrines, ideas, the design company) and the modules' ``add_average_stats`` are not in it: the
screen is the authority and the view says so.

The ``design_equipment`` plan order is the console channel's (designers.plan_design, which has the
checks and the experience price), baked: one ``create_equipment_variant`` with the experience
taken in the same effect, behind the game's own test (the DLC, the technologies, enough
experience). The parent design and the default designs come from the newest save the plan was
written against; without a save only a design from the chassis' default is possible.

The newest save is the one the world watch read last (``remember``, from this module's
``@government`` hook): orders get no save of their own.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from . import designers as D
from . import dlc as dlc_mod
from .hooks import NeedsSave, OrderError, government, make_room, order, per_save, save_stamp, save_text, view

#: The newest save the world watch read, by country tag (``remember``).
_SAVES: dict[str, Path] = {}
#: ``(path, mtime, size, tag)`` -> the country's designs in that save, for hooks.SAVES_KEPT saves.
_CACHE: dict[tuple, OwnSave] = per_save({}, lambda key: key[:3])
#: The save text the cache was read from, ``(path, mtime, size)`` -> text: one save at a time.
_TEXT: dict[tuple, str] = per_save({})
#: The plan is compiled for several countries in parallel threads (play_session), and the chat
#: opens views in another: one reader at a time, so one country's read does not drop another's.
_LOCK = threading.Lock()
#: Rows of current designs the overview lists per designer, newest first (a view goes into a prompt).
MAX_ROWS = 30
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _\-]{0,39}$")
_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")
#: Numbers in an upgrade's body that are not stats.
_NOT_STATS = {"max_level", "priority", "visual_level", "year"}
#: Stats shown in a design's one-line summary, by designer.
SUMMARY = {
    "tank": ("soft_attack", "hard_attack", "breakthrough", "defense", "armor_value", "ap_attack",
             "maximum_speed", "reliability", "build_cost_ic"),
    "ship": ("lg_attack", "hg_attack", "torpedo_attack", "sub_attack", "anti_air_attack",
             "naval_speed", "armor_value", "max_strength", "surface_visibility", "build_cost_ic"),
    "plane": ("air_attack", "air_defence", "air_agility", "air_ground_attack", "air_bombing",
              "naval_strike_attack", "thrust", "weight", "air_range", "build_cost_ic"),
}
#: Chassis keys that are bookkeeping, not stats.
_NOISE = {"lend_lease_cost", "is_convertable", "manpower", "sprite", "can_license", "is_buildable",
          "active", "fuel_consumption_factor"}


@dataclass
class OldVariant:
    """An older-style design: an equipment type with upgrade levels and a name, no modules."""

    type: str
    name: str | None
    version: int
    obsolete: bool
    upgrades: dict[str, int] = field(default_factory=dict)


@dataclass
class OwnSave:
    """What a player of ``tag`` reads off the designers and the top bar, from one save."""

    tag: str
    variants: list[D.Variant]
    old: list[OldVariant]
    #: Every equipment type the country has an entry for (a design, a default design or the
    #: researched type itself): what it can field.
    types: set[str]
    techs: set[str] | None
    xp: dict[str, float]
    text: str = field(default="", repr=False)


# --- the save -------------------------------------------------------------------------------------


def remember(ctx) -> None:
    """Note the save a view or the header was built from, for the orders (they get none)."""
    if getattr(ctx, "tag", None) and getattr(ctx, "save_path", None):
        _SAVES[ctx.tag.upper()] = Path(ctx.save_path)


def _entries(text: str):
    start = D._TOP.search(text)
    if start is None:
        return []
    end = re.compile(r"^\}", re.M).search(text, start.end())
    chunk = text[start.end(): end.start() if end else len(text)]
    return D._ENTRY.finditer(chunk)


def _old_variants(text: str, tag: str) -> tuple[list[OldVariant], set[str]]:
    mark = f'creator="{tag}"'
    out, types = [], set()
    for match in _entries(text):
        body = match.group(2)
        if mark not in body:
            continue
        types.add(match.group(1))
        if "modules=" in body:
            continue
        name = re.search(r'^\t\tname="([^"]*)"', body, re.M)
        version = re.search(r"^\t\tversion=(\d+)", body, re.M)
        if name is None:
            continue        # the researched type itself, not a design
        ups = {u: int(n) for u, n in re.findall(r"\{\s*([A-Za-z0-9_]+)\s+(\d+)\s*\}", body)}
        out.append(OldVariant(match.group(1), name.group(1), int(version.group(1)) if version else 0,
                              bool(re.search(r"^\t\tobsolete=yes", body, re.M)), ups))
    return out, types


def read_own(text: str, tag: str) -> OwnSave:
    from .adapters import savegame as sg
    from .templates import read_xp

    tag = tag.upper()
    old, types = _old_variants(text, tag)
    techs: set[str] | None = None
    xp: dict[str, float] = {}
    try:
        country = sg.country_block(text, tag)
    except Exception:  # noqa: BLE001 - a save the reader cannot split leaves research unknown
        country = None
    if isinstance(country, dict):
        tech = country.get("technology")
        known = tech.get("technologies") if isinstance(tech, dict) else None
        if isinstance(known, dict):
            techs = {k for k in known if not k.startswith("_")}
        xp = read_xp(country)
    return OwnSave(tag, D.read_variants(text, tag), old, types, techs, xp, text)


def own_save(tag: str, ctx=None) -> OwnSave | None:
    """The country's designs from the newest save (``ctx``'s, else the one last remembered)."""
    tag = tag.upper()
    if ctx is not None:
        remember(ctx)
    path = (Path(ctx.save_path) if ctx is not None and ctx.save_path else None) or _SAVES.get(tag)
    if path is None:
        return None
    if ctx is not None and ctx.save_path:
        mark = save_stamp(ctx)      # the save the context's text is, not the file's stat (#905)
        if mark is None:
            return None
    else:
        try:
            stat = path.stat()
        except OSError:
            return None
        mark = (str(path), stat.st_mtime, stat.st_size)
    key = (*mark, tag)
    with _LOCK:
        got = _CACHE.get(key)
        if got is not None:
            return got
        text = _TEXT.get(mark)
        if text is None:
            text = ctx.text() if ctx is not None and ctx.save_path else save_text(path)
            _TEXT.clear()       # one save at a time: a real one is tens of megabytes
            _TEXT[mark] = text
        make_room(_CACHE, mark, lambda k: k[:3])     # two saves' designs; one save's text
        got = _CACHE[key] = read_own(text, tag)
        return got


# --- stats ----------------------------------------------------------------------------------------


def upgrade_effects(index) -> dict[str, tuple[dict[str, float], dict[str, float]]]:
    """``upgrade -> (add per level, multiply per level)`` from ``common/units/equipment/upgrades``:
    ``add_stats`` adds, ``multiply_stats`` and a bare ``stat = x`` (the older upgrades' "+x per
    level") multiply."""
    cached = getattr(index, "_llmb_upgrade_effects", None)
    if cached is not None:
        return cached
    out: dict[str, tuple[dict[str, float], dict[str, float]]] = {}
    for path in index.playset.layered("common/units/equipment/upgrades"):
        for top in D.parse_script(D._read(path)):
            if top.key != "upgrades" or not isinstance(top.val, list):
                continue
            for node in top.val:
                if not (node.key and isinstance(node.val, list)):
                    continue
                add = D._stats(D._get(node.val, "add_stats"))
                mult = {k: v for k, v in D._stats(node.val).items() if k not in _NOT_STATS}
                for k, v in D._stats(D._get(node.val, "multiply_stats")).items():
                    mult[k] = mult.get(k, 0.0) + v
                out[node.key] = (add, mult)
    try:
        index._llmb_upgrade_effects = out
    except AttributeError:
        pass
    return out


def design_stats(data: D.DesignerData, chassis: D.Chassis, modules: dict[str, str],
                 upgrades: dict[str, int], effects: dict) -> dict[str, float]:
    """The designer's sum: (chassis + module adds + upgrade adds) x (1 + module and upgrade
    multipliers). Country modifiers and averaged module stats are not in it."""
    add = {k: v for k, v in chassis.stats.items() if k not in _NOISE}
    mult: dict[str, float] = {}
    for module_id in modules.values():
        module = data.modules.get(module_id)
        if module is None:
            continue
        for k, v in module.add_stats.items():
            add[k] = add.get(k, 0.0) + v
        for k, v in module.multiply_stats.items():
            mult[k] = mult.get(k, 0.0) + v
    for name, level in upgrades.items():
        up_add, up_mult = effects.get(name, ({}, {}))
        for k, v in up_add.items():
            add[k] = add.get(k, 0.0) + v * level
        for k, v in up_mult.items():
            mult[k] = mult.get(k, 0.0) + v * level
    return {k: round(v * (1 + mult.get(k, 0.0)), 3) for k, v in add.items() if v}


def _short(stats: dict[str, float], kind: str) -> str:
    return " ".join(f"{k}={D.fmt(round(stats[k], 2))}" for k in SUMMARY[kind] if stats.get(k))


def variant_stats(index, variant: D.Variant) -> dict[str, float] | None:
    data = index.designers()
    chassis = data.chassis.get(variant.type)
    if chassis is None:
        return None
    return design_stats(data, chassis, variant.modules, variant.upgrades, upgrade_effects(index))


# --- the view -------------------------------------------------------------------------------------


def _label(v: D.Variant) -> str:
    return v.name or f"{v.type} v{v.version} (default design)"


def _unlocked(data: D.DesignerData, techs: set[str] | None, kind: str) -> dict:
    if techs is None:
        return {"note": "the save's research could not be read"}
    chassis = [c.id for c in data.types(kind) if set(c.unlock_techs) & techs]
    cats: dict[str, list[str]] = {}
    for m in sorted(data.modules.values(), key=lambda m: m.id):
        if m.kind == kind and set(m.unlock_techs) & techs:
            cats.setdefault(m.category, []).append(m.id)
    return {"chassis": chassis, "modules": cats}


def overview(index, own: OwnSave) -> dict:
    data = index.designers()
    active = index.playset.dlcs
    by_kind: dict[str, dict] = {}
    for kind in D.KINDS:
        gap = dlc_mod.feature_refusal(D.KIND_FEATURE[kind], active)
        rows, obsolete, frames = [], 0, []
        for v in own.variants:
            chassis = data.chassis.get(v.type)
            if chassis is None or chassis.kind != kind:
                continue
            if v.obsolete:
                obsolete += 1
                continue
            if v.is_frame and not v.name:
                frames.append(f"{v.type} v{v.version}")
                continue
            stats = variant_stats(index, v) or {}
            rows.append(f"{_label(v)} [{v.type} v{v.version}]: {_short(stats, kind)}")
        hidden = max(0, len(rows) - MAX_ROWS)
        rows = rows[::-1][:MAX_ROWS]        # the save lists designs oldest first
        by_kind[kind] = {
            "designer": gap or "on",
            "experience": f"{D.KIND_XP[kind][0]} {own.xp.get(D.KIND_XP[kind][0], '?')}",
            "current": rows, "default_designs": frames, "obsolete_hidden": obsolete,
            **({"older_current_not_listed": hidden} if hidden else {}),
            "unlocked": _unlocked(data, own.techs, kind) if not gap else None}
    old = [f"{o.name} [{o.type} v{o.version}]"
           + (" " + ",".join(f"{u}={n}" for u, n in o.upgrades.items() if n) if any(o.upgrades.values())
              else "")
           for o in own.old if not o.obsolete]
    return {
        "view": "designs", "experience": own.xp, "by_designer": by_kind,
        "older_style": old,
        "note": "id=<design name> (or 'type vN') for its modules, upgrades and stats; id=<chassis, "
                "module, module category or upgrade> for what the files say of it. Stats are the "
                "designer's sum of the chassis, modules and upgrades before country modifiers "
                "(research, doctrines, ideas, design company), so the screen can differ. "
                "design_equipment makes a new design."}


def _find(own: OwnSave, ident: str):
    text = ident.strip().lower()
    hits = [v for v in own.variants if (v.name or "").lower() == text
            or f"{v.type} v{v.version}".lower() == text]
    if hits:
        return hits[-1]
    olds = [o for o in own.old if (o.name or "").lower() == text or f"{o.type} v{o.version}".lower() == text]
    return olds[-1] if olds else None


def detail(index, own: OwnSave, ident: str) -> dict:
    data = index.designers()
    found = _find(own, ident)
    if isinstance(found, OldVariant):
        return {"view": "designs", "id": ident, "older_style": True, "type": found.type,
                "name": found.name, "version": found.version, "obsolete": found.obsolete,
                "upgrades": found.upgrades,
                "note": "an older-style design (upgrade levels on the equipment type, no modules); "
                        "design_equipment makes modular designs only"}
    if isinstance(found, D.Variant):
        chassis = data.chassis.get(found.type)
        stats = variant_stats(index, found) or {}
        parent = next((p for p in own.variants if p.id is not None and p.id == found.parent_id), None)
        slots = []
        for slot, module_id in found.modules.items():
            m = data.modules.get(module_id)
            row = {"slot": slot, "module": module_id}
            if m is not None:
                row.update(category=m.category, add=m.add_stats or None, multiply=m.multiply_stats or None)
                if own.techs is not None and chassis is not None and slot in chassis.slots:
                    alts = [x.id for x in data.modules.values()
                            if x.kind == m.kind and x.category in chassis.slots[slot].categories
                            and x.id != module_id and set(x.unlock_techs) & own.techs]
                    row["unlocked_alternatives"] = sorted(alts)[:12]
            slots.append(row)
        empty = [s for s in (chassis.slots if chassis else {}) if s not in found.modules]
        return {"view": "designs", "id": ident, "name": found.name, "type": found.type,
                "kind": chassis.kind if chassis else None, "version": found.version,
                "parent": _label(parent) if parent else None, "obsolete": found.obsolete,
                "default_design": found.is_frame, "modules": slots, "empty_slots": empty,
                "upgrades": found.upgrades, "stats": stats,
                "note": "stats: the designer's sum before country modifiers; version is what "
                        "design_equipment takes as parent (or the name)"}
    for kind in D.KINDS:
        if ident in data.chassis or ident in data.modules or ident in data.category_kind \
                or ident in data.upgrades:
            got = D.describe_option(data, kind, ident, index.playset.dlcs)
            if "error" in got:
                continue
            if own.techs is not None:
                techs = (data.chassis.get(ident) or data.modules.get(ident))
                if techs is not None:
                    got["unlocked"] = bool(set(techs.unlock_techs) & own.techs)
            return got
    pool = [v.name for v in own.variants if v.name] + [o.name for o in own.old if o.name] \
        + list(data.chassis) + list(data.modules)
    return {"error": f"no design, chassis, module or upgrade {ident!r}",
            "nearest": difflib.get_close_matches(ident, pool, n=6)}


@view("designs", "your tank/ship/plane designs with modules and stats, the older-style variants, and "
                 "the chassis and modules your research unlocked; id=design name for its detail, "
                 "id=chassis/module id for what it is")
def designs_view(ctx, ident):
    if ctx.index is None:
        return {"error": "the playset's files are not loaded"}
    own = own_save(ctx.tag, ctx)
    if own is None:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return detail(ctx.index, own, ident) if ident else overview(ctx.index, own)


@government
def _note_save(ctx) -> list[str]:
    remember(ctx)
    return []


# --- the order ------------------------------------------------------------------------------------


def truthy(value) -> bool:
    """A yes/no argument: the model may send true, "true", "yes" or "false" (bool("false") is True)."""
    if isinstance(value, str):
        word = value.strip().lower()
        if word in ("", "false", "no", "0", "off", "none", "null"):
            return False
        if word in ("true", "yes", "1", "on"):
            return True
        raise OrderError(f"{value!r} is not true or false")
    return bool(value)


def marker(name: str, args: dict) -> str:
    """The baked plan's ``done`` marker: inside the guard, so a week the guard fails the rule tries
    again (baked._done_flag)."""
    text = json.dumps([name, args], sort_keys=True, separators=(",", ":"), default=str)
    return f'log = "LLMB|v5|click|d{hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]}"'


@order("design_equipment",
       "Design a tank, ship or plane in the designer (No Step Back / Man the Guns / By Blood Alone), "
       "paying the experience the designer asks (army for tanks, navy for ships, air for planes; "
       "charged as an upper bound). kind, base = chassis type (a type, not an archetype; see the "
       "designs view), name, modules {slot: module id or \"empty\"} changed from the parent, "
       "upgrades {upgrade: level} (only up), parent = a design of the same chassis by version or "
       "name (no parent: the chassis' default design), obsolete_older. The game makes it only once "
       "the chassis and modules are researched and the experience is there; until then the rule "
       "waits. Put it in a rule that runs once, not a repeating one.",
       {"kind": "tank|ship|plane", "base": "chassis type id", "name": "design name",
        "modules": {"slot": "module id"}, "upgrades": {"upgrade": "level"},
        "parent": "version or name", "obsolete_older": "true/false"})
def design_equipment(args: dict, tag: str, index) -> list[str]:
    if index is None or not hasattr(index, "designers"):
        raise OrderError("the playset's designer files are not loaded")
    name = str(args.get("name") or "")
    if not _NAME.match(name):
        raise OrderError("name is 1 to 40 letters, digits, spaces, underscores or hyphens")
    kind, base = str(args.get("kind") or ""), str(args.get("base") or "")
    modules = args.get("modules") or {}
    upgrades = args.get("upgrades") or {}
    if not isinstance(modules, dict) or not isinstance(upgrades, dict):
        raise OrderError("modules and upgrades are objects: {slot: module}, {upgrade: level}")
    for text in [base, *map(str, modules), *map(str, modules.values()), *map(str, upgrades)]:
        if not _SAFE.match(text):
            raise OrderError(f"{text!r} is not an id")
    try:
        upgrades = {str(k): int(v) for k, v in upgrades.items()}
    except (TypeError, ValueError):
        raise OrderError("an upgrade level is a whole number") from None
    data = index.designers()
    own = own_save(tag)
    variants = own.variants if own is not None else []
    parent = default = None
    try:
        if args.get("parent") not in (None, ""):
            if own is None:
                raise NeedsSave("a parent design is read from the newest save, and none has been "
                                 "read yet: leave parent out to start from the chassis' default design")
            parent = D.find_parent(variants, base, args["parent"])
        else:
            frame = D.default_design(variants, base)
            default = dict(frame.modules) if frame is not None else None
        plan = D.plan_design(data, kind, base, {str(k): str(v) for k, v in modules.items()}, upgrades,
                             parent=parent, default_modules=default, active=index.playset.dlcs)
    except D.DesignRefused as exc:
        raise OrderError(str(exc)) from None
    for tech in (t for group in plan.tech_groups for t in group):
        if not _SAFE.match(tech):
            raise OrderError(f"a technology that unlocks part of this design ({tech!r}) is not an id")
    body = plan.body(name, truthy(args.get("obsolete_older")))
    return [f"if = {{ limit = {{ {plan.guard(dlc_test=True)} }} {body} {marker('design_equipment', args)} }}"]
