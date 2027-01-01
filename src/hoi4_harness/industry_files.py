"""What the industry screens take from the game's files: buildings, state categories, building-slot
modifiers, names. Shared by production.py and mio.py; each is read once per playset index.

* ``common/buildings``: each building's ``level_cap`` (``state_max``, ``province_max`` which makes
  it a province building, ``shares_slots``) and ``base_cost``;
* ``common/state_category``: ``local_building_slots`` of each category;
* ``common/technologies`` and ``common/ideas``: ``global_building_slots_factor`` (the industry
  technologies give +20% each in 1.20);
* ``localisation/english``: names, with one level of ``$key$`` references resolved
  (``SOV_morozov_design_bureau_organization: "$morozov_design_bureau$"``).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path

from .event_steer import _Doc
from .loctext import strip_codes
from .spirits import _children

_SLOT_FACTOR = re.compile(r"\bglobal_building_slots_factor\s*=\s*(-?[\d.]+)")
_REF = re.compile(r"\$([A-Za-z0-9_.]+)\$")


@dataclass(frozen=True)
class Building:
    id: str
    provincial: bool
    shares_slots: bool
    state_max: int | None
    province_max: int | None
    base_cost: float


def _cached(index, name: str, build):
    hit = getattr(index, name, None)
    if hit is not None:
        return hit
    value = build()
    try:
        setattr(index, name, value)
    except AttributeError:
        pass
    return value


def _texts(index, folder: str) -> list[tuple[Path, str]]:
    playset = getattr(index, "playset", None)
    if playset is None:
        return []
    out = []
    for path in playset.layered(folder):
        try:
            out.append((path, path.read_text(encoding="utf-8-sig", errors="replace")))
        except OSError:
            continue
    return out


def buildings(index) -> dict[str, Building]:
    def build() -> dict[str, Building]:
        found: dict[str, Building] = {}
        for _path, text in _texts(index, "common/buildings"):
            doc = _Doc(text, strict=False)
            for a, b in doc.blocks(0, len(text), "buildings"):
                for ident, x, y in _children(doc, a, b):
                    caps = doc.blocks(x + 1, y, "level_cap")
                    cap = caps[0] if caps else (x, x)
                    state_max = doc.value(cap[0] + 1, cap[1], "state_max") if caps else None
                    prov_max = doc.value(cap[0] + 1, cap[1], "province_max") if caps else None
                    shares = (doc.value(cap[0] + 1, cap[1], "shares_slots") == "yes") if caps else False
                    cost = doc.value(x + 1, y, "base_cost")
                    found[ident] = Building(
                        ident, prov_max is not None, shares,
                        int(float(state_max)) if state_max else None,
                        int(float(prov_max)) if prov_max else None,
                        float(cost) if cost and cost.replace(".", "", 1).isdigit() else 0.0)
        return found
    return _cached(index, "_llmb_buildings", build)


#: A building's lines that only place, draw or classify it (no tooltip number).
_BUILDING_META = frozenset({
    "icon_frame", "level_cap", "value", "show_on_map", "infrastructure_construction_effect",
    "damage_factor", "tags", "disabled_in_dmz", "spawn_point", "show_modifier",
    "only_display_if_exists", "special_icon", "need_detection", "detecting_intel_type",
    "allied_build", "hide_if_missing_tech", "always_shown", "dlc_allowed", "has_destroyed_mesh",
    "missing_tech_loc", "centered", "show_on_map_meshes", "province_damage_modifiers",
    "state_damage_modifier", "specialization", "modules", "building_prerequisite",
})


def building_effects(index) -> dict[str, dict]:
    """building -> what one level gives and what it costs, as its tooltip on the construction
    screen says (#1316): ``state`` / ``country`` modifier lines, ``resources`` it extracts,
    ``costs`` (base_cost, per_level_extra_cost, per_controlled_building_extra_cost) and the
    yes/no lines that make it a kind of building (``refinery``, ``air_base``...)."""
    from .modcontext import script as P

    def build() -> dict[str, dict]:
        found: dict[str, dict] = {}
        for _path, text in _texts(index, "common/buildings"):
            try:
                nodes = P.parse(text)
            except Exception:  # noqa: BLE001 - an unreadable file adds nothing
                continue
            for key, _op, body in nodes:
                if key != "buildings" or not isinstance(body, list):
                    continue
                for ident, _o, spec in body:
                    if not ident or not isinstance(spec, list):
                        continue
                    one: dict = {"state": [], "country": [], "resources": {}, "costs": {},
                                 "kind": []}
                    for k, _o2, v in spec:
                        if k is None or k in _BUILDING_META:
                            continue
                        if k in ("state_modifiers", "country_modifiers") and isinstance(v, list):
                            inner = P.block(v, "modifiers")
                            lines = inner if inner is not None else v
                            one["state" if k == "state_modifiers" else "country"] += [
                                (a, b) for a, _o3, b in lines if a and isinstance(b, str)]
                        elif k.startswith("local_resources_") and isinstance(v, str):
                            one["resources"][k[len("local_resources_"):]] = v
                        elif k in ("base_cost", "per_level_extra_cost",
                                   "per_controlled_building_extra_cost", "base_cost_conversion"):
                            one["costs"][k] = v
                        elif v == "yes":
                            one["kind"].append(k)
                    found[ident] = one
        return found
    return _cached(index, "_llmb_building_effects", build)


def categories(index) -> dict[str, int]:
    def build() -> dict[str, int]:
        found: dict[str, int] = {}
        for _path, text in _texts(index, "common/state_category"):
            doc = _Doc(text, strict=False)
            for a, b in doc.blocks(0, len(text), "state_categories"):
                for ident, x, y in _children(doc, a, b):
                    slots = doc.value(x + 1, y, "local_building_slots")
                    if slots is not None:
                        found[ident] = int(float(slots))
        return found
    return _cached(index, "_llmb_state_categories", build)


def tech_slot_factors(index) -> dict[str, float]:
    def build() -> dict[str, float]:
        found: dict[str, float] = {}
        for _path, text in _texts(index, "common/technologies"):
            if "global_building_slots_factor" not in text:
                continue
            doc = _Doc(text, strict=False)
            for a, b in doc.blocks(0, len(text), "technologies"):
                for ident, x, y in _children(doc, a, b):
                    value = doc.value(x + 1, y, "global_building_slots_factor")
                    if value is not None:
                        found[ident] = float(value)
        return found
    return _cached(index, "_llmb_tech_slot_factors", build)


def slot_factor(index, technologies, idea_effects: dict[str, str] | None = None) -> float:
    """``global_building_slots_factor`` from the researched technologies and the held ideas
    (``idea id -> effects text``, as spirits.Spirits gives them)."""
    techs = tech_slot_factors(index)
    total = sum(techs.get(t, 0.0) for t in technologies)
    for effects in (idea_effects or {}).values():
        total += sum(float(v) for v in _SLOT_FACTOR.findall(effects or ""))
    return total


#: NDefines.NBuildings.MAX_SHARED_SLOTS in 1.20 (00_defines.lua: "Max slots shared by factories").
MAX_SHARED_SLOTS = 25
_MAX_SHARED = re.compile(r"^\s*(?:[A-Za-z]+\.)*MAX_SHARED_SLOTS\s*=\s*(\d+)", re.M)


def max_shared_slots(index) -> int:
    """#1438: the game's cap on a state's shared slots, a later defines file (a mod) winning."""
    def build() -> int:
        found = MAX_SHARED_SLOTS
        try:
            paths = list(index.playset.layered("common/defines", "*.lua"))
        except (AttributeError, OSError, TypeError):
            return found
        for path in paths:
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            for value in _MAX_SHARED.findall(text):
                found = int(value)
        return found
    return _cached(index, "_llmb_max_shared", build) if index is not None else MAX_SHARED_SLOTS


def shared_slots(category_slots: int, factor: float, extra: int, cap: int | None = None) -> int:
    """A state's shared building slots: the category's, times the slot factor, plus the state's
    extra ones, at most ``cap`` (#1438: MAX_SHARED_SLOTS; EDIT-B1's 378 California read 10 x2 +
    11 = 31 while the game held it full at 25). The game's rounding is not documented; this
    rounds down."""
    total = int(math.floor(category_slots * (1.0 + factor) + 1e-9)) + extra
    return min(total, cap) if cap is not None else total


def names(index, keys) -> dict[str, str]:
    """English names for ``keys`` (a key without one is left out)."""
    cache: dict[str, str] = _cached(index, "_llmb_loc", dict)
    wanted = {k for k in keys if k and k not in cache}
    if wanted and getattr(index, "playset", None) is not None:
        from .pathchoice import _localisation

        found = _localisation(index, wanted)
        refs = {m for v in found.values() for m in _REF.findall(v)} - set(cache) - set(found)
        if refs:
            found.update(_localisation(index, refs))
        for key in wanted:
            value = found.get(key, "")
            value = _REF.sub(lambda m: found.get(m.group(1), cache.get(m.group(1), m.group(1))), value)
            cache[key] = _clean(value)
    return {k: cache[k] for k in keys if cache.get(k)}


def _clean(text: str) -> str:
    text = strip_codes(text)
    return " ".join(text.replace("\\n", " ").split())


def source_files(index, folder: str) -> dict[str, Path]:
    """``relative path -> file`` the game loads under ``folder``, walked WITHOUT the bridge mod:
    the bridge holds our own patched copies, and reading those as the originals would patch a
    patch (event_steer.files has the same rule)."""
    playset = index.playset
    if hasattr(playset, "game_dir") and hasattr(playset, "mods"):
        from .identifiers import _is_bridge, _walk

        found: dict[str, Path] = {}
        layers = [(playset.game_dir, [])] + [(m.path, m.replace_paths) for m in playset.mods
                                             if not _is_bridge(m)]
        for root, replace in layers:
            if any(folder == r or folder.startswith(r + "/") for r in replace):
                found.clear()
            for key, path in _walk(root, folder, "*.txt"):
                found[key] = path
        return {k: found[k] for k in sorted(found)}
    out = {}
    for path in playset.layered(folder):
        out[f"{folder}/{path.name}"] = path
    return out
