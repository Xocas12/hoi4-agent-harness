"""The country's own division templates and its three experience pools (#246 item 12).

The save's ``division_templates`` block holds every template with its ``regiments`` (battalions)
and ``support`` (companies); the country's ``experience_status`` holds army, navy and air
experience. A player sees all of this on its own screens, so it is shown in full; nothing here
is read for another country.

Combat width per sub-unit is the vanilla 1.20.1 ``combat_width`` of ``common/units`` (checked on
the install 11-29: anti-air and anti-tank 1, line and rocket artillery 3, every other battalion 2,
support companies 0).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .adapters import savegame as sg

WIDTH_1 = frozenset({"anti_air_brigade", "mot_anti_air_brigade", "anti_tank_brigade",
                     "mot_anti_tank_brigade"})
WIDTH_3 = frozenset({"artillery_brigade", "mot_artillery_brigade", "rocket_artillery_brigade",
                     "mot_rocket_artillery_brigade", "motorized_rocket_brigade"})
#: Army experience a player is likely sitting on for nothing: a template edit costs 5-10 a
#: battalion change, so 50 buys several (common/defines DIVISION_TEMPLATE_* costs, vanilla).
ARMY_XP_IDLE = 50.0


def sub_unit_width(kind: str) -> int:
    if kind in WIDTH_1:
        return 1
    if kind in WIDTH_3:
        return 3
    return 2


@dataclass
class Template:
    id: str
    name: str
    battalions: dict[str, int] = field(default_factory=dict)
    support: list[str] = field(default_factory=list)
    obsolete: bool = False
    locked: bool = False
    divisions: int = 0

    @property
    def width(self) -> int:
        return sum(sub_unit_width(k) * n for k, n in self.battalions.items())

    @property
    def size(self) -> int:
        return sum(self.battalions.values())

    def shape(self) -> str:
        parts = [f"{n} {k.replace('_brigade', '').replace('_', ' ')}"
                 for k, n in sorted(self.battalions.items(), key=lambda kv: -kv[1])]
        text = " + ".join(parts) or "no battalions"
        if self.support:
            text += "; support " + ", ".join(s.replace("_", " ") for s in self.support)
        return text


def _kinds(block) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(block, dict):
        return out
    for kind, value in block.items():
        if kind.startswith("_"):
            continue
        out[kind] = out.get(kind, 0) + len(sg._as_list(value))
    return out


def read_own(text: str, tag: str) -> list[Template]:
    """``tag``'s templates, in save order."""
    out = []
    templates = sg.top_block(text, "division_templates") or {}
    for t in sg._as_list(templates.get("division_template")):
        if not isinstance(t, dict) or t.get("country") != tag:
            continue
        out.append(Template(
            id=sg._ident(t.get("id")), name=str(t.get("name", "")),
            battalions=_kinds(t.get("regiments")), support=sorted(_kinds(t.get("support"))),
            obsolete=str(t.get("obsolete", "")).lower() == "yes",
            locked=str(t.get("is_locked", "")).lower() == "yes"))
    return out


def read_battalions(text: str) -> dict[tuple[str, str], dict[str, int]]:
    """``(country, template name) -> {battalion kind: count}`` for every country's templates: the
    size of a division (frontodds.py), which a player reads off the unit counter and the battle
    window. A name a country uses twice keeps its last template."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    templates = sg.top_block(text, "division_templates") or {}
    for t in sg._as_list(templates.get("division_template")):
        if isinstance(t, dict) and isinstance(t.get("country"), str):
            out[(t["country"], str(t.get("name", "")))] = _kinds(t.get("regiments"))
    return out


def count_divisions(templates: list[Template], divisions) -> list[Template]:
    """Fill ``divisions`` from the country's division list (world.Division.template names)."""
    by_name: dict[str, int] = {}
    for d in divisions:
        by_name[d.template] = by_name.get(d.template, 0) + 1
    for t in templates:
        t.divisions = by_name.get(t.name, 0)
    return templates


def read_xp(country_block) -> dict[str, float]:
    """``{"army": .., "navy": .., "air": ..}`` from ``experience_status``; {} when absent."""
    status = country_block.get("experience_status") if isinstance(country_block, dict) else None
    if not isinstance(status, dict):
        return {}
    out = {}
    for pool in ("army", "navy", "air"):
        value = sg._number(status.get(f"{pool}_experience"))
        if value is not None:
            out[pool] = round(float(value), 1)
    return out


def brief_lines(templates: list[Template], xp: dict[str, float], *, top: int = 4) -> list[str]:
    lines = []
    used = sorted((t for t in templates if t.divisions and not t.obsolete),
                  key=lambda t: -t.divisions)
    if used:
        bits = [f"\"{t.name}\" x{t.divisions}: width {t.width}, {t.shape()}" for t in used[:top]]
        more = len(used) - top
        lines.append("  Templates in use: " + "; ".join(bits)
                     + (f" (+{more} more: inspect_world view=templates)" if more > 0 else ""))
    if xp:
        text = "  Experience: " + ", ".join(f"{k} {v:.0f}" for k, v in xp.items())
        army = xp.get("army")
        if army is not None and army >= ARMY_XP_IDLE:
            text += (f" (army {army:.0f} is unspent: design_template edits a template, "
                     "steer_spending sets what the AI spends it on)")
        lines.append(text)
    return lines


def view(templates: list[Template], xp: dict[str, float], limit: int = 40) -> dict:
    rows = sorted(templates, key=lambda t: (t.obsolete, -t.divisions, t.name))
    return {"view": "templates", "experience": xp, "count": len(rows),
            "note": "your own templates from the save; width is the vanilla combat width "
                    "(battalions only, support companies are 0)",
            "templates": [{"name": t.name, "divisions": t.divisions, "width": t.width,
                           "battalions": t.battalions, "support": t.support,
                           **({"obsolete": True} if t.obsolete else {}),
                           **({"locked": True} if t.locked else {})} for t in rows[:limit]]}
