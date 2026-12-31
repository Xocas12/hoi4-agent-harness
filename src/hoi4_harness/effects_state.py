"""What the next save can show about an order that leaves state behind (#1283).

Production lines, the construction queue, air wing missions, and pacts and access rights,
read with the harness's own save readers. A save counts only if it falls soon enough after
the order, and before a later order replaced it.
"""

from __future__ import annotations

import re

from hoi4_harness import air_navy, diplomacy_claims, industry_save
from hoi4_harness.deskcmd import _country

#: How long after an order a save still says something about it, in game days.
WINDOW = {"production_target": 90, "construction_target": 180, "air_mission": 45, "diplomacy_act": 90}
_PACTS = ("non_aggression_pact", "guarantee")

#: Target families whose designs the save names by airframe or hull.
FAMILIES = {
    "fighter": ("small_plane_airframe",),
    "cv_fighter": ("cv_small_plane_airframe",),
    "cas": ("small_plane_cas_airframe", "medium_plane_cas_airframe"),
    "naval_bomber": ("small_plane_naval_bomber_airframe", "medium_plane_maritime_patrol"),
    "heavy_fighter": ("medium_plane_fighter_airframe",),
    "tactical_bomber": ("medium_plane_airframe",),
    "strategic_bomber": ("large_plane_airframe",),
    "screen_ship": ("ship_hull_light",),
    "capital_ship": ("ship_hull_heavy", "ship_hull_cruiser"),
    "submarine": ("ship_hull_submarine",),
    "carrier": ("ship_hull_carrier",),
}


def read(text: str, tags: list[str]) -> dict[str, dict]:
    """Per LLM country: factories per equipment type, buildings queued, missions flown, pacts."""
    _bases, out = None, {}
    air, _ = air_navy.read_air(text)
    diplomacy = diplomacy_claims.parse(text)
    for tag in tags:
        industry = industry_save.read(text, tag)
        lines: dict[str, int] = {}
        queue: set[str] = set()
        for kind, body in industry.production or []:
            if kind in ("military_lines", "naval_lines"):
                ident = industry_save.ref(industry_save.get(body, "equipment_variant_index"))
                what = industry.designs.get(ident, ("?",))[0]
                factories = int(industry_save.num(industry_save.get(body, "active_factories")))
                lines[what] = lines.get(what, 0) + factories
            elif kind == "general_lines":
                for name, item in body:
                    if name == "building":
                        what = industry_save.get(item, "building") or []
                        queue.add(str(industry_save.get(what, "template", "?")))
        pacts = {(a.kind, other) for a in diplomacy.access
                 for one, other in ((a.first, a.second), (a.second, a.first)) if one == tag}
        own = _country(text, tag)
        span = industry_save.find(text, "diplomacy", 2, *own) if own else None
        if span:
            node = industry_save.parse(text, span[0] + 1, span[1])
            for other, relation in industry_save.get(node, "active_relations") or []:
                if isinstance(relation, list):
                    pacts |= {(k, other) for k in _PACTS
                              if isinstance(industry_save.get(relation, k), list)}
        out[tag] = {
            "lines": lines,
            "queue": queue,
            "missions": {w["mission"] for w in air.get(tag, []) if w["active"]},
            "pacts": pacts,
            "designs": {kind for kind, _name, creator in industry.designs.values() if creator == tag},
        }
    return out


def _words(text: str) -> str:
    return str(text).lower().replace("_", " ").strip()


def design_owned(family: str, when: int, saves: list[dict], tag: str) -> str:
    """Whether ``tag`` had a design of its own for ``family`` on day ``when``: yes, no, or unknown
    (it got one between the saves round the order). Designs are only ever added."""
    family = re.sub(r"_\d+$", "", family)
    names = FAMILIES.get(family, (family,))

    def has(save: dict) -> bool:
        return any(kind.startswith(names) for kind in save["countries"][tag]["designs"])

    held = [s for s in saves if tag in s["countries"]]
    before = [s for s in held if s["date"] <= when]
    after = [s for s in held if s["date"] > when]
    if before and has(before[-1]):
        return "yes"
    if after and not has(after[0]):
        return "no"
    return "unknown"


def judge(name: str, args: dict, state: dict, days: int):
    """(True seen, False not seen, None unknown; reason) from one country's state ``days`` after."""
    if days > WINDOW[name]:
        return None, f"saves too far apart (the next is more than {WINDOW[name]} days later)"
    if name == "production_target":
        family, want = str(args.get("equipment", "")), int(args.get("factories") or 0)
        names = FAMILIES.get(family, (family,))
        have = sum(n for kind, n in state["lines"].items() if kind.startswith(names))
        if abs(have - want) <= max(2, want // 3):
            return True, ""
        if want and not have:
            if any(kind.startswith(names) for kind in state["lines"]):
                # V1-B: the order's line was there, asking, with every factory on lines above it
                return False, "the line gets no factory (lines above it take them all)"
            return False, "no line for this equipment"
        return None, "a line exists but not at the target (the AI moves factories gradually)"
    if name == "construction_target":
        building = str(args.get("building", ""))
        if args.get("clear"):
            return None, "a cleared target leaves nothing to see"
        if building in state["queue"]:
            return True, ""
        return None, "not in the queue (never queued, or already built)"
    if name == "air_mission":
        wanted = _words(args.get("mission"))
        wanted = {"cas": "close air support"}.get(wanted, wanted)
        if any(wanted in _words(m) for m in state["missions"]):
            return True, ""
        return None, "no active wing flies it (none free, or out of range)"
    action = str(args.get("action", ""))
    if (action, str(args.get("target", ""))) in state["pacts"]:
        return True, ""
    return None, "no such pact in the save (refused, or a kind a save read does not cover)"
