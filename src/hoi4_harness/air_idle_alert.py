"""Planes in reserve and wings with nothing to do (A34, A35): two alert strip entries.

The game's texts (localisation/english/alerts_l_english.yml:115-118):

* A34 ``alert_air_reserve_unused``: "Available planes in reserves", "We have unused planes in our
  air reserves." Planes in the stockpile that no wing holds: the stockpile is
  ``countries.<TAG>.production.equipments.equipment`` (id, amount; world_full.read_equipment), the
  names from the top-level ``equipments`` block; a plane is an equipment whose name has
  ``plane`` or ``airframe`` in it (1.20's ``small_plane_airframe`` and kin,
  common/units/equipment/plane_airframes.txt; the older ``fighter_equipment`` style names are
  matched by ``fighter`` and ``bomber``). A mod with other plane names is not matched.
* A35 ``alert_air_wings_unassigned``: "Air wings with no mission or region assigned", "We have
  unused air wings in our airbases." A wing whose mission is idle or names no strategic region,
  as the air page counts it (air_page.render: ``mission == "idle" or not region``).

Both are tree detectors (``alerts.run``): a wake when the thing appears that the previous save
did not have (planes in reserve where there were none; a wing idle that was not). The read is
from the save, so it can be up to a month late where the strip is live; the save's date is on
the line. Not checked: whether the game counts planes in reserve below some amount, or a wing
that is only resting at a base with a region set but no mission.
"""

from __future__ import annotations

import re

from . import industry_save as save

PLANE = re.compile(r"plane|airframe|fighter|bomber", re.I)
_ENTRY = re.compile(r"^\t([A-Za-z0-9_]+)=\{\r?\n\t\tid=\{ id=(\d+) type=(\d+) \}", re.M)
_STOCK = re.compile(r"equipment=\{\s*id=\{\s*id=(\d+)\s+type=(\d+)\s*\}\s*amount=(-?[\d.]+)", re.S)


def equipment_names(text: str) -> dict[tuple[str, str], str]:
    """(id, type) -> name, from the top-level ``equipments`` block."""
    block = save.find(text, "equipments", 0)
    if block is None:
        return {}
    return {(m.group(2), m.group(3)): m.group(1) for m in _ENTRY.finditer(text, block[0], block[1] + 1)}


def reserve_planes(text: str, tag: str) -> dict[str, int]:
    """Plane name -> amount in ``tag``'s stockpile (above zero only)."""
    countries = save.find(text, "countries", 0)
    if countries is None:
        return {}
    me = save.find(text, tag.upper(), 1, countries[0], countries[1])
    if me is None:
        return {}
    prod = save.find(text, "production", 2, me[0], me[1])
    if prod is None:
        return {}
    eqs = save.find(text, "equipments", 3, prod[0], prod[1])
    if eqs is None:
        return {}
    names = equipment_names(text)
    out: dict[str, int] = {}
    for m in _STOCK.finditer(text, eqs[0], eqs[1] + 1):
        name = names.get((m.group(1), m.group(2)))
        amount = int(float(m.group(3)))
        if name and amount > 0 and PLANE.search(name):
            out[name] = out.get(name, 0) + amount
    return out


def idle_wings(text: str, tag: str) -> dict[tuple[str, int | None], dict]:
    """(wing name, base) -> wing, for our wings with no mission or no region."""
    from . import air_navy as AN

    rows = AN.picture(text)["air"].get(tag.upper(), [])
    return {(w["wing"], w.get("base")): w for w in rows
            if w["mission"] == "idle" or not w["region"]}


def _date(text: str) -> str:
    from .adapters.savegame import save_date
    from .air_navy import save_date as raw_date

    return save_date(raw_date(text)) or ""


def _text(ctx) -> str:
    return (getattr(ctx, "save_text", "") or "") if ctx is not None else ""


def detect(prev_ctx, ctx) -> list:
    """A34 and A35: a wake for planes newly in reserve and wings newly idle."""
    from . import alerts

    before, now = _text(prev_ctx), _text(ctx)
    if not before or not now:
        return []
    me = (getattr(ctx, "tag", "") or "").upper()
    out = []
    from . import readings

    def reserve(text: str) -> dict[str, int]:
        # a save's reading is kept until the save after it has been compared (readings.kept)
        return readings.kept(text, "air_idle_alert.reserve_planes", lambda: reserve_planes(text, me), me)

    def idle_in(text: str) -> dict:
        return readings.kept(text, "air_idle_alert.idle_wings", lambda: idle_wings(text, me), me)

    try:
        had, has = reserve(before), reserve(now)
    except Exception:  # noqa: BLE001 - a save this reader cannot place says nothing
        had, has = {}, {}
    if has and not had:
        listed = ", ".join(f"{n} {k}" for k, n in sorted(has.items(), key=lambda kv: -kv[1])[:6])
        out.append(alerts.Alert(
            "air_reserve_unused", alerts.WAKE, me,
            "Alert strip: Available planes in reserves: We have unused planes in our air reserves "
            f"({listed} in the stockpile, in no wing). Look view=air.", _date(now),
            f"air_reserve_unused|{me}|{_date(now)}"))
    try:
        was, idle = idle_in(before), idle_in(now)
    except Exception:  # noqa: BLE001
        was, idle = {}, {}
    new = sorted(k for k in idle if k not in was)
    if new:
        planes = sum(int(idle[k].get("planes") or 0) for k in idle)
        names = ", ".join(f"{idle[k]['wing']} ({idle[k]['type']}, {idle[k]['planes']} planes)"
                          for k in new[:6])
        out.append(alerts.Alert(
            "air_wings_unassigned", alerts.WAKE, me,
            "Alert strip: Air wings with no mission or region assigned: We have unused air wings "
            f"in our airbases: {len(idle)} wing(s), {planes} planes; new since the last save: "
            f"{names}. Look view=air.", _date(now),
            "air_wings_unassigned|" + me + "|" + "|".join(f"{a}@{b}" for a, b in new)))
    return out


def _register() -> None:
    from . import alerts

    alerts.register_detector(detect, "air_idle_alert.detect")


_register()
