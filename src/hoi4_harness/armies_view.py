"""The army screen (view ``armies``, parity 4c, W1): your army groups and armies, each with its
commander, divisions, army group and orders, and the railway guns assigned to it.

A player reads this in the army panel at the bottom of the map: the theatres, the army groups
with their field marshal, each army with its general and divisions, and on the map the plan each
army holds (a front line and against whom, an offensive arrow, a fallback line, a garrison
area) with how it is executed. Another country's armies are on none of their screens, so
``id=TAG`` is refused.

Where it comes from (``countries.<TAG>.theatres``, checked on a 1.20 save of 1942-09, 12-25; the
plan reading is armies.py's, #8):

* ``theatre`` blocks; in each, ``theater_group`` (the theatre names the panel shows) lists its
  armies and army groups as ``orders_group={ id }`` references;
* ``field_marshal_group``: an army group, ``name``, ``leader`` (a unit leader id, officer_view),
  its armies as ``orders_group={ id }`` references, ``execution_type``;
* ``orders_group``: an army, ``name``, ``leader``, ``member={ unit={...} }`` for each division and
  ``order_instance`` for each plan. ``type`` is the kind (5 garrison, 1 offensive arrow, 2 a line;
  ``fallback=yes`` a fallback line). A front order's ``root_front`` names a ``front`` of the
  theatre, whose ``enemies`` list whom the line faces. An offensive's target line is the
  ``type=2`` order its ``order_children`` names (one with ``virtual_creator``); an order may carry
  ``operation`` (o_fall_braun);
* ``units.railway_gun``: ``army`` is the army it is assigned to (world_full.read_railway_guns).
"""

from __future__ import annotations

import re

from . import armies as A
from . import hooks
from . import savescan as S

OTHER = "another country's armies are on none of your screens: only your own are shown"
_GUN = re.compile(r"\n\t\t\trailway_gun=\{")


def _railway_guns(scan: S.SaveScan, tag: str) -> list[dict]:
    """The country's railway guns, parsing only their blocks (the units block is the biggest
    in a country)."""
    try:
        from .world_full import read_railway_guns
    except ImportError:  # pragma: no cover - before parity 4e
        return []
    from .adapters import savegame as sg

    scan._index()                     # noqa: SLF001 - the country spans
    span = (scan._spans or {}).get(tag)  # noqa: SLF001
    if not span:
        return []
    guns = []
    for m in _GUN.finditer(scan.text, span[0], span[1]):
        brace = m.end() - 1
        end = sg.matching_brace(scan.text, brace)
        guns.append(sg.parse_clausewitz(scan.text[brace + 1:end - 1]))
    return read_railway_guns({"units": {"railway_gun": guns}})


def _kind(raw: dict) -> str:
    """The order's kind by its ``type`` (checked on 1.20 saves of 1942-09 and 1947-07, 12-25): 5 a
    garrison, 1 an offensive arrow, 2 a line (a front line when it has ``root_front``, a fallback
    line with ``fallback=yes``). ``postfix`` (``o_strat_offensive_*``) is the AI's plan name and sits
    on plain front lines too, so it says nothing about the kind."""
    kind = int(S.num(raw.get("type"), -1))
    if kind == A.GARRISON_TYPE or "area_defense_settings" in raw:
        return "garrison"
    if kind == 1:
        return "offensive"
    if raw.get("fallback") == "yes":
        return "fallback"
    return "line"


def _plan(raw: dict, fronts: dict[str, list[str]], children: dict[str, dict] | None = None) -> dict:
    plan = A.read_plan(raw)
    out: dict = {"order": _kind(raw), "divisions_assigned": plan.assigned}
    if out["order"] == "garrison":
        out["states"] = plan.states
    else:
        out["provinces"] = len(plan.path)
        if plan.path:
            out["from_to"] = [plan.path[0], plan.path[-1]]
    front = S.ident(raw.get("root_front"))
    if front and fronts.get(front):
        out["against"] = fronts[front]
        if out["order"] == "line":
            out["order"] = "front"
    target = (children or {}).get(S.ident(raw.get("order_children")))
    if out["order"] == "offensive" and target is not None:
        out["target_line"] = A.read_plan(target).path
    if isinstance(raw.get("operation"), str):
        out["operation"] = raw["operation"]
    return out


def _plans(block: dict, fronts: dict[str, list[str]]) -> list[dict]:
    """A group's plans as the map draws them: an offensive's target line (the ``type=2`` order
    its ``order_children`` names, which has a ``virtual_creator``) is part of its arrow, not a
    plan of its own (GER 1942-09, Army 7: offensive 3868 -> child 3867, virtual_creator=3866)."""
    orders = [o for o in S.items(block.get("order_instance"))
              if isinstance(o, dict) and o.get("virtual_order") != "yes"]
    children = {S.ident(o.get("instance_id")): o for o in orders if o.get("virtual_creator")}
    return [_plan(o, fronts, children) for o in orders if not o.get("virtual_creator")]


def armies(scan: S.SaveScan, index, tag: str) -> dict:
    from .officer_view import RANK_NAMES, _name, leader_index

    theatres = scan.country(tag, "theatres")
    if theatres is None:
        return {"army_groups": [], "armies": [], "note": "the save has no theatres block for you"}
    leaders = leader_index(scan)
    chars = scan.characters()

    def commander(ref) -> dict | None:
        found = leaders.get(S.ident(ref)) if ref else None
        if not found:
            return None
        char = chars.get(found[0])
        block = char.get(found[1]) if char else None
        if not isinstance(block, dict):
            return None
        return {"name": _name(index, char, block), "rank": RANK_NAMES.get(found[1], found[1]),
                "skill": int(S.num(block.get("skill")))}

    guns_by_army: dict[str, list[str]] = {}
    for gun in _railway_guns(scan, tag):
        guns_by_army.setdefault(str(gun.get("army_id") or gun.get("army") or ""), []).append(
            str(gun.get("name") or "?"))
    groups_out, armies_out, theaters_out = [], [], []
    for theatre in S.items(theatres.get("theatre")):
        if not isinstance(theatre, dict):
            continue
        fronts = {S.ident(f.get("id")): [str(e) for e in S.items(f.get("enemies")) if isinstance(e, str)]
                  for f in S.items(theatre.get("front")) if isinstance(f, dict)}
        names: dict[str, str] = {}
        member_of: dict[str, str] = {}
        for group in S.items(theatre.get("field_marshal_group")):
            if not isinstance(group, dict) or not isinstance(group.get("name"), str):
                continue
            names[S.ident(group.get("id"))] = group["name"]
            for ref in S.items(group.get("orders_group")):
                member_of[S.ident(ref)] = group["name"]
            groups_out.append({"name": group["name"], "commander": commander(group.get("leader")),
                               "armies": [], "executes": A.EXECUTION.get(
                                   int(S.num(group.get("execution_type"), -1)), None),
                               "plans": _plans(group, fronts)})
        for raw in S.items(theatre.get("orders_group")):
            if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
                continue
            ident = S.ident(raw.get("id"))
            names[ident] = raw["name"]
            divisions = sum(1 for m in S.items(raw.get("member")) if isinstance(m, dict) and "unit" in m)
            plans = _plans(raw, fronts)
            if raw.get("fallback") and isinstance(raw.get("fallback"), dict):
                plans.append({**_plan(raw["fallback"], fronts), "order": "fallback"})
            army = {"name": raw["name"], "commander": commander(raw.get("leader")),
                    "divisions": divisions, "army_group": member_of.get(ident),
                    "executes": A.EXECUTION.get(int(S.num(raw.get("execution_type"), -1)), None),
                    "orders": plans or "no plan: the divisions stand where they are"}
            if guns_by_army.get(ident):
                army["railway_guns"] = guns_by_army[ident]
            armies_out.append(army)
        for group in groups_out:
            if not group["armies"]:
                group["armies"] = [a["name"] for a in armies_out if a["army_group"] == group["name"]]
            for army in armies_out:
                if army["army_group"] == group["name"] and group["plans"] and isinstance(army["orders"], str):
                    army["orders"] = "no plan of its own: it carries out its army group's plans"
        for tg in S.items(theatre.get("theater_group")):
            if isinstance(tg, dict) and isinstance(tg.get("name"), str):
                theaters_out.append({"theater": tg["name"], "holds": [
                    names.get(S.ident(r), S.ident(r)) for r in S.items(tg.get("orders_group"))]})
    out = {"theaters": theaters_out, "army_groups": groups_out, "armies": armies_out}
    loose = guns_by_army.get("", [])
    if loose:
        out["railway_guns_unassigned"] = loose
    return out


# --- battle plans without divisions (A68) and the allies' plans (D24) --------------------------

#: Plan kinds the alert counts: a fallback line has no divisions until the army falls back to it
#: (18 of 18 fallback lines on the 1944-12 rig save had none), a garrison is not a battle plan.
_ALERT_KINDS = ("front", "offensive", "line")


def empty_plans(got: dict) -> list[str]:
    """The alert strip's "Battle plans without divisions" (``alert_battleplans_with_no_divs``,
    common/alerts.txt:101): each army's front or offensive with no division scheduled on it."""
    out = []
    for army in got.get("armies", []):
        for plan in army["orders"] if isinstance(army.get("orders"), list) else []:
            if plan.get("order") in _ALERT_KINDS and not plan.get("divisions_assigned"):
                where = (f" (provinces {plan['from_to'][0]} -> {plan['from_to'][1]})"
                         if plan.get("from_to") else "")
                against = f" against {', '.join(plan['against'])}" if plan.get("against") else ""
                out.append(f"{army['name']}: {plan['order']}{against}{where}")
    return out


_SCAN_CACHE: dict[int, tuple[str, S.SaveScan]] = {}


def _scan_of_text(text: str) -> S.SaveScan:
    """One scan per save text the detector sees (it compares the previous build with this one)."""
    got = _SCAN_CACHE.get(id(text))
    if got is not None and got[0] is text:
        return got[1]
    scan = S.SaveScan(text)
    if len(_SCAN_CACHE) >= 2:
        hooks.drop_oldest(_SCAN_CACHE)
    _SCAN_CACHE[id(text)] = (text, scan)
    return scan


@hooks.by_text
def _keep_scans(texts) -> None:
    """The scans of any text but ``texts`` go, with the text (hooks.settle_texts, #1418). The
    detectors need the scan of the save before only in the first build from a new save; it
    stayed, with that save's two texts, until the save after took its place."""
    for key, (text, _scan) in list(_SCAN_CACHE.items()):
        if not any(text is kept for kept in texts):
            _SCAN_CACHE.pop(key, None)


def empty_plans_of(text: str, me: str) -> set[str]:
    """``empty_plans`` of the country in a save's text. No part of it is a name from the game's
    files (the index only names the commanders), so the save worker can read it too (#1591)."""
    return set(empty_plans(armies(_scan_of_text(text), None, me)))


def _empty_of(ctx) -> tuple[set[str], str] | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    from . import readings
    from .adapters.savegame import save_date
    from .air_navy import save_date as raw_date

    me, unplaced = (ctx.tag or "").upper(), []

    def read() -> set[str]:
        try:
            got = armies(_scan_of_text(text), None, me)
        except Exception:  # noqa: BLE001 - a save this reader cannot place says nothing
            unplaced.append(True)
            raise
        return set(empty_plans(got))

    try:
        # a save's reading is kept until the save after it has been compared (readings.kept)
        empty = readings.kept(text, "armies_view.empty_plans", read, me)
    except Exception:
        if unplaced:
            return None
        raise
    return empty, save_date(raw_date(text)) or ""


def detect_empty_plans(prev_ctx, ctx) -> list:
    """A68: a wake when a battle plan without divisions appears in a newer save (the alert icon a
    player sees on the strip; from the save, so up to a month late)."""
    from . import alerts

    if prev_ctx is None or ctx is None:
        return []
    before, after = _empty_of(prev_ctx), _empty_of(ctx)
    if before is None or after is None:
        return []
    new = sorted(after[0] - before[0])
    if not new:
        return []
    me, date = (ctx.tag or "").upper(), after[1]
    return [alerts.Alert("battleplans_with_no_divs", alerts.WAKE, me,
                         "Alert strip: Battle plans without divisions: " + "; ".join(new)
                         + " (no division is assigned to the plan; look view=armies)", date,
                         f"battleplans_with_no_divs|{me}|" + "|".join(new))]


def _register_detector() -> None:
    from . import alerts

    alerts.register_detector(detect_empty_plans, "armies_view.detect_empty_plans")


_register_detector()


#: Plan kinds the allied plans toggle draws: lines and arrows (a garrison is an area order).
_ALLIED_KINDS = ("front", "offensive", "fallback", "line")
ALLIED_CAP = 40


def _line_states(path: list[int], states_of: dict[str, str]) -> list[str]:
    out: list[str] = []
    for province in path:
        name = states_of.get(str(province))
        if name and name not in out:
            out.append(name)
    return out


def allied_plans(scan: S.SaveScan, index, allies: list[str]) -> dict:
    """D24: what the map shows with the allied plans toggle on: each faction partner's front
    lines, offensive arrows and fallback lines, where they run and whom they face. Not their armies'
    names, commanders or division counts: the toggle draws the lines, nothing else."""
    from .projects_raids import _province_states

    states_of = _province_states(index)
    out: dict[str, list[str]] = {}
    for tag in allies:
        rows = []
        got = armies(scan, index, tag)
        plans = [p for g in got.get("army_groups", []) for p in g.get("plans", [])]
        plans += [p for a in got.get("armies", []) if isinstance(a.get("orders"), list) for p in a["orders"]]
        for plan in plans:
            if plan.get("order") not in _ALLIED_KINDS:
                continue
            text = plan["order"]
            if plan.get("against"):
                text += " against " + ", ".join(plan["against"])
            path_states = _line_states([*(plan.get("from_to") or [])], states_of)
            if plan.get("target_line"):
                target = _line_states(plan["target_line"], states_of)
                text += f" towards {', '.join(target)}" if target else (
                    f" towards provinces {plan['target_line'][0]} -> {plan['target_line'][-1]}")
            if path_states:
                text += f"; runs {' -> '.join(path_states)}"
            elif plan.get("from_to"):
                text += f"; provinces {plan['from_to'][0]} -> {plan['from_to'][1]}"
            if plan.get("provinces"):
                text += f" ({plan['provinces']} provinces)"
            if text not in rows:
                rows.append(text)
        if rows:
            out[tag] = rows[:ALLIED_CAP]
    return out


@hooks.view("allied_plans", "the map's allied battle plans toggle: your faction partners' front lines, "
                            "offensive arrows and fallback lines, whom they face and where they run "
                            "(from the save)")
def allied_plans_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    from .air_navy import sides

    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    me = str(ctx.tag).upper()
    friends, _foes = sides(ctx.world, me)
    allies = sorted(friends)
    if ident:
        want = ident.strip().upper()
        if want not in friends:
            return {"error": f"{want} is not in your faction: the allied plans toggle shows only your "
                             "faction partners' plans"}
        allies = [want]
    if not allies:
        return {"view": "allied_plans", "country": me, "plans": {},
                "note": "you have no faction partners: the toggle shows nothing"}
    return {"view": "allied_plans", "country": me, "plans": allied_plans(scan, ctx.index, allies),
            "note": "the lines your faction partners' battle plans draw on the map, as of the last save; "
                    "their armies and divisions are not on this toggle (the map shows their units "
                    "where you can see them)"}


def view(scan: S.SaveScan, index, me: str, ident: str | None) -> dict:
    me = me.upper()
    if ident and ident.upper() != me:
        found = next((a for a in armies(scan, index, me)["armies"]
                      if a["name"].lower() == ident.lower()), None)
        if found is not None:
            return {"view": "armies", "country": me, "army": found}
        return {"error": OTHER if scan.has_country(ident.upper()) else f"no army named {ident!r}"}
    got = armies(scan, index, me)
    note = got.pop("note", None)
    empty = empty_plans(got)
    if empty:
        got["plans_without_divisions"] = empty
    return {"view": "armies", "country": me, **got,
            "divisions_in_armies": sum(a["divisions"] for a in got["armies"]),
            "note": note or "orders: front (a line facing the countries in 'against'), offensive, fallback, "
                    "garrison (states) or line; executes: careful, balanced or rush. id=<army name> "
                    "shows one army."}


@hooks.view("armies", "your army screen: army groups and armies with their commanders, divisions, "
                      "orders (front against whom, offensive, fallback, garrison) and railway guns; "
                      "id=army name: one army")
def armies_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.index, ctx.tag, ident)


def own_page(title: str, view_name: str, intro: str):
    """A world-tree page that is one of the country's own screens (one plugin view)."""
    def render(ctx) -> str:
        from .domain_glue import md, open_view

        out = open_view(ctx, view_name)
        lines = [f"# {title}: {str(ctx.tag).upper()}", "", intro, ""]
        lines += [md(out, cap=60) if "error" not in out else f"({out['error']})", ""]
        return "\n".join(lines)
    return render


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    world_file.register_page("you/armies.md", own_page(
        "Armies", "armies", "Your army groups and armies, their commanders and orders (look view=armies)."))


_register()
