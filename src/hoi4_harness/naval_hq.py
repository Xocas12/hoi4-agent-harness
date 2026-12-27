"""Naval headquarters (F31, No Compromise, No Surrender): view ``naval_headquarters``.

A player reads the naval headquarters roster (``building_roster/building_roster.gui``,
``naval_headquarter_item``, ``naval_leader_module.gui``) and the map icon
(``mapicons.gui naval_headquarter_mapicon``): where each headquarters stands, the admiral in it,
which task forces it commands, and its reach.

Where it comes from (checked on the rig's 1.20 autosave of 1944-12, GER):

* ``countries.<TAG>.naval_headquarter_status.buildings``: one entry per headquarters, its ``id``,
  ``building=naval_headquarters``, ``province``, and ``navy_leader_building_module`` with the
  admiral's ``character`` and ``experience``;
* each task force's ``naval_headquarter`` names the headquarters' id (air_navy.read_fleets ``hq``;
  GER's task forces point at building 170168, its only headquarters, in province 241);
* the admiral's name: air_navy.read_admirals (``navy_leader`` blocks name their headquarters).

Its reach: the headquarters' strategic region and two steps of strategic regions around it
(``NAVAL_HEADQUARTER_ADJACENCY = 2``, common/defines/00_defines.lua:1560), its naval dominance
x0.5 in the first ring and x0.25 in the second (``NAVAL_HEADQUARTERS_FIRST_ADJACENT_FACTOR``,
``_SECOND_ADJACENT_FACTOR``, :2253-2254).

Own headquarters only: another country's roster is not on our screens. From the save, so up to a
month old where the roster is live.
"""

from __future__ import annotations

from . import air_navy as AN
from . import hooks
from . import savescan as S

OTHER = "another country's naval headquarters roster is not on your screens"
REACH = ("each headquarters covers its strategic region and two steps of strategic regions around it "
         "(naval dominance from it x0.5 in the first ring, x0.25 in the second); a task force it "
         "commands gains from its admiral")


def headquarters(scan: S.SaveScan, me: str, fleets: list[dict], admirals: dict[int, str],
                 index=None) -> list[dict]:
    """Our headquarters as the roster shows them."""
    status = scan.country(me, "naval_headquarter_status")
    if not isinstance(status, dict):
        return []
    provinces, names, _sea = AN.region_map(index)
    states_of = {}
    try:
        from .projects_raids import _province_states

        states_of = _province_states(index)
    except Exception:  # noqa: BLE001 - province numbers only
        pass
    out = []
    for entry in S.items(status.get("buildings")):
        if not isinstance(entry, dict):
            continue
        hq = AN._ref(entry.get("id"))
        province = int(S.num(entry.get("province")))
        module = entry.get("navy_leader_building_module")
        module = module if isinstance(module, dict) else {}
        admiral = admirals.get(hq) or ("assigned (name not read)" if module.get("character") else None)
        region = provinces.get(province)
        covered = [f"{tf['fleet']} / {tf['name']}" for tf in fleets if tf["tag"] == me and tf["hq"] == hq]
        row = {"province": province,
               "state": states_of.get(str(province)),
               "region": AN._region(region, names) if region else None,
               "admiral": admiral or "none assigned",
               "task_forces": covered or "none"}
        if module.get("character") is not None and module.get("experience") is not None:
            row["admiral_experience"] = round(S.num(module.get("experience")), 2)
        out.append({k: v for k, v in row.items() if v is not None})
    return out


@hooks.view("naval_headquarters", "your naval headquarters roster: where each stands, its admiral, "
                                  "the task forces it commands and its reach (No Compromise, No "
                                  "Surrender; from the save)")
def naval_headquarters(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": OTHER}
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    data = AN._read(ctx)
    rows = headquarters(scan, me, data["fleets"], data["admirals"], ctx.index)
    if not rows:
        return {"view": "naval_headquarters", "country": me, "headquarters": [],
                "note": "no naval headquarters in the last save (it needs a level 8 naval base and "
                        "No Compromise, No Surrender)"}
    return {"view": "naval_headquarters", "country": me, "as_of": data.get("date") or "",
            "headquarters": rows, "reach": REACH}


# --- the repair queue (F32) ----------------------------------------------------------------------

#: The dockyard repair priority of a naval base (NAVY_DOCKYARD_REPAIR_POLICY_0..3, core_l_english.yml
#: 1536-1539): bases with a higher priority take dockyards first.
PRIORITY = {0: "never repair", 1: "low", 2: "medium", 3: "high"}


def _ships_of(fleets: list[dict]) -> dict[int, dict]:
    """Ship id -> {class, strength, task force} for every ship in the country's fleets
    (``countries.<TAG>.units.fleet.task_force.ship``)."""
    out: dict[int, dict] = {}
    for fleet in fleets:
        if not isinstance(fleet, dict):
            continue
        for tf in S.items(fleet.get("task_force")):
            if not isinstance(tf, dict):
                continue
            for ship in S.items(tf.get("ship")):
                if isinstance(ship, dict):
                    out[AN._ref(ship.get("id"))] = {
                        "class": str(ship.get("definition") or "?").replace("_", " "),
                        "strength": round(S.num(ship.get("strength")), 1),
                        "task_force": str(tf.get("name") or "?")}
    return out


def repair_queue(scan: S.SaveScan, me: str, index=None) -> list[dict]:
    """Our naval bases as the repair queue lists them: priority and the ships repairing there.
    A base the save writes with no ``priority`` is on the game's default, which the save does not
    name."""
    navy = scan.country(me, "strategic_navy")
    if not isinstance(navy, dict):
        return []
    bases = navy.get("naval_base")
    if not isinstance(bases, dict):
        return []
    try:
        from .projects_raids import _province_states

        states_of = _province_states(index)
    except Exception:  # noqa: BLE001 - province numbers only
        states_of = {}
    units = scan.country(me, "units")
    ships = _ships_of(S.items(units.get("fleet")) if isinstance(units, dict) else [])
    out = []
    for key, base in bases.items():
        province = S.num(key, -1)
        if province < 0 or not isinstance(base, dict):
            continue
        refs = [AN._ref(r) for r in S.items(base.get("ships_in_repair"))]
        prio = base.get("priority")
        row: dict = {"province": int(province)}
        if states_of.get(str(int(province))):
            row["state"] = states_of[str(int(province))]
        row["priority"] = (PRIORITY.get(int(S.num(prio)), str(prio)) if prio is not None
                           else "default (the save does not write it)")
        if refs:
            row["ships_in_repair"] = [
                (f"{ships[r]['class']} of {ships[r]['task_force']}, strength {ships[r]['strength']:g}"
                 if r in ships else f"ship {r}") for r in refs]
        out.append(row)
    out.sort(key=lambda r: (-len(r.get("ships_in_repair", [])), r["province"]))
    return out


@hooks.view("ship_repairs", "the production screen's naval repair queue: each naval base's repair "
                            "priority and the ships repairing there (from the save)")
def ship_repairs(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": "another country's repair queue is not on your screens"}
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    rows = repair_queue(scan, me, ctx.index)
    repairing = [r for r in rows if r.get("ships_in_repair")]
    return {"view": "ship_repairs", "country": me,
            "ships_in_repair": sum(len(r["ships_in_repair"]) for r in repairing),
            "bases_repairing": repairing or "none",
            "other_bases": [f"province {r['province']}" + (f" ({r['state']})" if r.get("state") else "")
                            + f": {r['priority']}" for r in rows if not r.get("ships_in_repair")][:40],
            "note": "bases with a higher priority take dockyards first; never repair keeps the base's "
                    "dockyards out of repairs"}
