"""Recruit and deploy (view ``training``, parity 4c, E3): the divisions in training, each line's
progress, manpower and equipment, and the manpower in training and available.

A player reads this on the recruit and deploy screen: one row per queued template with its
location, priority and role, and per division in it the training bar, the manpower it has against
what it needs, and its equipment. The top bar gives the manpower available. Another country's
training queue is on none of their screens, so ``id=TAG`` is refused.

Where it comes from (``countries.<TAG>.deployment``, checked on a 1.20 save of 1942-09, 12-25):

* ``military_deployment_conveyor``: one queued template (``name``, ``division_template_id``,
  ``amount``, ``location`` (a province), ``priority``, ``role``, ``closed``);
* each ``military_deployment_line`` in it: one division being raised (``amount``) with
  ``military_deployment={ training army_manpower_value army_manpower_need max_manpower
  equipment={ equipment={ id amount } } }``. ``training`` is the bar, 0..1;
* manpower available: each owned state's ``manpower_pool.available``, summed as the top bar does
  (world_full.read_economy).
"""

from __future__ import annotations

import re

from . import hooks
from . import savescan as S
from .adapters import savegame as sg

OTHER = "another country's recruit and deploy screen is not one of yours: only your own is shown"
_STATE = re.compile(r"\n\t(\d+)=\{")
_OWNER = re.compile(r'\n\t\towner="?([A-Z0-9]{3})"?')
_AVAILABLE = re.compile(r"\n\t\tmanpower_pool=\{\s*\n\t\t\tavailable=(-?[\d.]+)")


def manpower_available(scan: S.SaveScan, tag: str) -> int | None:
    """Manpower available: every state ``tag`` owns, its pool's ``available``."""
    text = scan.text
    start = text.find("\nstates={")
    if start < 0:
        return None
    end = sg.matching_brace(text, start + len("\nstates="))
    heads = list(_STATE.finditer(text, start, end))
    total, found = 0.0, False
    for i, m in enumerate(heads):
        stop = heads[i + 1].start() if i + 1 < len(heads) else end
        owner = _OWNER.search(text, m.end(), stop)
        if owner and owner.group(1) == tag:
            found = True
            pool = _AVAILABLE.search(text, m.end(), stop)
            total += float(pool.group(1)) if pool else 0.0
    return round(total) if found else None


def _manpower(value) -> int:
    """``army_manpower_value={ value={ tag="GER" value=13020 } }`` -> 13020."""
    total = 0.0
    for entry in S.items((value or {}).get("value") if isinstance(value, dict) else None):
        if isinstance(entry, dict):
            total += S.num(entry.get("value"))
    return round(total)


def _equipment_names(scan: S.SaveScan) -> dict:
    """The save's equipment names by id, read once per scan: the list is 72,000 lines of the
    save, and the world tree's you/training.md asked for it on every log pass (#928: a third
    of what the pages of a pass cost)."""
    cache = ("equipment names",)
    if cache not in scan._parsed:        # noqa: SLF001 - the scan's own per-save cache
        scan._parsed[cache] = sg._equipment_names_fast(scan.text) or {}      # noqa: SLF001
    return scan._parsed[cache]           # noqa: SLF001


def queue(scan: S.SaveScan, tag: str) -> list[dict]:
    block = scan.country(tag, "deployment") or {}
    names = _equipment_names(scan)
    out = []
    for conveyor in S.items(block.get("military_deployment_conveyor")):
        if not isinstance(conveyor, dict):
            continue
        lines = []
        for line in S.items(conveyor.get("military_deployment_line")):
            if not isinstance(line, dict):
                continue
            body = line.get("military_deployment")
            body = body if isinstance(body, dict) else {}
            equipment: dict[str, int] = {}
            for e in S.items((body.get("equipment") or {}).get("equipment")
                             if isinstance(body.get("equipment"), dict) else None):
                if isinstance(e, dict):
                    name = names.get(S.ident(e.get("id")), f"equipment {S.ident(e.get('id'))}")
                    equipment[name] = equipment.get(name, 0) + round(S.num(e.get("amount")))
            lines.append({"divisions": int(S.num(line.get("amount"), 1)),
                          "training_percent": round(100 * S.num(body.get("training"))),
                          "manpower": _manpower(body.get("army_manpower_value")),
                          "manpower_needed": _manpower(body.get("army_manpower_need"))
                          or round(S.num(body.get("max_manpower"))),
                          "equipment": equipment})
        out.append({"template": conveyor.get("name"), "role": conveyor.get("role"),
                    "priority": int(S.num(conveyor.get("priority"))),
                    "location_province": int(S.num(conveyor.get("location"))) or None,
                    "queued": int(S.num(conveyor.get("amount"))),
                    "closed": conveyor.get("closed") == "yes", "in_training": lines})
    return out


def alert_strip(rows: list[dict]) -> list[str]:
    """The recruit and deploy icons of the alert strip, in the game's words (#1139; rows A10, A45;
    localisation alert_deployment_ready_* and alert_not_training_divisions_*). Ready: a division
    whose training bar is full and is still in the queue (it waits to be deployed, short of
    equipment or manpower). VERIFY IN A LIVE GAME: whether the icon also lights for a division
    past NMilitary.MIN_DIVISION_DEPLOYMENT_TRAINING (0.2) but short of a full bar."""
    out = []
    ready: dict[str, int] = {}
    for row in rows:
        for line in row["in_training"]:
            if line["training_percent"] >= 100:
                name = str(row.get("template") or "a template")
                ready[name] = ready.get(name, 0) + line["divisions"]
    if ready:
        out.append("Deploy Units: you have units ready for deployment: " + ", ".join(
            f"{n} x {name}" for name, n in ready.items()) + " (training done, waiting in the queue)")
    if not any(line["divisions"] for row in rows for line in row["in_training"]):
        out.append("No Divisions in basic training: you are currently not training any new "
                   "divisions")
    return out


def view(scan: S.SaveScan, me: str, ident: str | None) -> dict:
    me = me.upper()
    if ident and ident.upper() != me:
        if not scan.has_country(ident.upper()):
            return {"error": f"{ident!r} is not a country: this view takes no id (or your own tag)"}
        return {"error": OTHER}
    rows = queue(scan, me)
    lines = [line for row in rows for line in row["in_training"]]
    strip = alert_strip(rows)
    return {"view": "training", "country": me, "queue": rows,
            **({"alert_strip": strip} if strip else {}),
            "divisions_in_training": sum(line["divisions"] for line in lines),
            "manpower_in_training": sum(line["manpower"] for line in lines),
            "manpower_needed_in_training": sum(line["manpower_needed"] for line in lines),
            "manpower_available": manpower_available(scan, me),
            "note": "training_percent is each division's training bar; manpower is what it has "
                    "against what it needs; equipment is what it holds so far."}


@hooks.view("training", "your recruit and deploy screen: each queued template with location, "
                        "priority and role, each division's training, manpower and equipment, the "
                        "manpower in training and available")
def training_view(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return view(scan, ctx.tag, ident)


def _register() -> None:
    try:
        from . import world_file
    except ImportError:  # pragma: no cover
        return
    from .armies_view import own_page

    world_file.register_page("you/training.md", own_page(
        "Recruit and deploy", "training", "Divisions in training (look view=training)."))


_register()
