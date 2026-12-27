"""Division medals and field officers (F29): view ``division_honours``.

A player reads, on a division's panel and its commander window (``unitleaderwindow.gui
divisioncommanderwindow``, ``division_medal_entry``), the medals the division was granted and its
field officer's experience; the commander roster counts the divisions holding citations.

Where it comes from (checked on the rig's 1.20 autosave of 1944-12: 54 divisions hold a medal):

* ``countries.<TAG>.units.division``: ``army_history.unit_medals`` with ``amount`` (medals
  granted) and ``history.history_queue`` entries, each with ``unit_medals`` (the medal, a key of
  ``common/unit_medals``), ``date`` and ``army_names`` (the operation or army it was granted in);
* ``held_officer.experience``: the field officer's experience;
* the division's name: its template's ``division_names_group`` and ``division_name.name_order``
  (division_names.py), or the template name when the playset is not known.

Own divisions only: another country's are not on our screens. Not read: citations a division has
earned but not yet been granted (the save keeps no such count the reader could place). From the
save, so up to a month old.
"""

from __future__ import annotations

from . import hooks
from . import savescan as S

OTHER = "another country's divisions are not on your screens"
CAP = 60


def _medal_name(key: str, names: dict[str, str]) -> str:
    return names.get(key) or key.replace("_", " ").title()


def _medal_names(index) -> dict[str, str]:
    """Medal key -> the name the panel shows (localisation/english), when the playset is known."""
    playset = getattr(index, "playset", None)
    if playset is None:
        return {}
    import re

    out: dict[str, str] = {}
    pattern = re.compile(r'(?m)^\s*([a-z_]+):\d*\s*"([^"]*)"')
    for path in playset.layered("localisation/english", "*.yml"):
        if "medal" not in path.name:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        for key, value in pattern.findall(text):
            out.setdefault(key, re.sub(r"§.", "", value).strip())
    return out


def honours(scan: S.SaveScan, me: str, index=None) -> list[dict]:
    from .world import _division_name, _read_templates

    units = scan.country(me, "units")
    if not isinstance(units, dict):
        return []
    templates = _read_templates(scan.text).get(me, {})
    names = None
    if getattr(index, "playset", None) is not None:
        try:
            from .division_names import DivisionNames

            names = DivisionNames.from_playset(index.playset)
        except Exception:  # noqa: BLE001 - template names only
            names = None
    medal_names = _medal_names(index)
    out = []
    for d in S.items(units.get("division")):
        if not isinstance(d, dict):
            continue
        history = d.get("army_history") if isinstance(d.get("army_history"), dict) else {}
        medals = history.get("unit_medals") if isinstance(history.get("unit_medals"), dict) else {}
        granted = []
        hist = medals.get("history") if isinstance(medals.get("history"), dict) else {}
        for entry in S.items(hist.get("history_queue")):
            if isinstance(entry, dict) and isinstance(entry.get("unit_medals"), str):
                text = _medal_name(entry["unit_medals"], medal_names)
                if isinstance(entry.get("date"), str):
                    text += f" ({entry['date'].rsplit('.', 1)[0]}"
                    text += f", {entry['army_names']})" if entry.get("army_names") else ")"
                granted.append(text)
        officer = d.get("held_officer") if isinstance(d.get("held_officer"), dict) else {}
        if not granted and not officer.get("experience"):
            continue
        tname, group = templates.get(S.ident(d.get("division_template_id")), ("", ""))
        name = _division_name(d, group, names) or (f"{tname} (division {S.ident(d.get('id'))})"
                                                   if tname else f"division {S.ident(d.get('id'))}")
        row: dict = {"division": name}
        if granted:
            row["medals"] = granted
        if officer.get("experience") is not None:
            row["field_officer_experience"] = round(S.num(officer.get("experience")))
        out.append(row)
    out.sort(key=lambda r: (-len(r.get("medals", [])), -r.get("field_officer_experience", 0)))
    return out


@hooks.view("division_honours", "your divisions' medals (when and where granted) and their field "
                                "officers' experience, as the division panel and the commander "
                                "window show them (from the save)")
def division_honours(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": OTHER}
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    rows = honours(scan, me, ctx.index)
    with_medals = [r for r in rows if r.get("medals")]
    return {"view": "division_honours", "country": me,
            "divisions_with_medals": len(with_medals),
            "divisions": rows[:CAP] or "none",
            "note": "each medal granted raises the division's officer experience gain; citations "
                    "earned but not yet granted are not read"}
