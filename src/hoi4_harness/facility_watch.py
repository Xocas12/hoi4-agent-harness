"""A special project facility changes hands (B34).

A player gets a popup (``popupwindow.gui facility_captured_popup_window``): "Facility Captured in
<state>" when our facility falls, with the prototype progress lost; "Captured <facility> in <state>"
when we take one. The mod (``mod/llm_bridge/common/on_actions/llm_bridge_facility_on_actions.txt``)
logs a ``fac`` line when a state holding a facility building changes controller and a harness country
is the old or the new controller; :func:`detect` turns it into a wake (``responder.line_alerts``).

Not read: the progress a project lost (the popup's ``$LOST_PROGRESS$``; no script variable gives it).
Lines between two other countries say nothing (fog: no popup for them).
"""

from __future__ import annotations

KINDS = ("naval", "air", "land", "nuclear")
LABEL = {"naval": "naval facility", "air": "air facility", "land": "land facility",
         "nuclear": "nuclear facility"}


def parse(line: str):
    if "|fac|" not in line:
        return None
    from .adapters.logtail import engine_date, parse_line

    try:
        parsed = parse_line(line)
    except ValueError:
        return None
    if parsed is None or parsed[0] != "fac":
        return None
    return parsed[1], engine_date(line) or ""


def _state(fields: dict[str, str]) -> str:
    sid, name = (fields.get("state") or "").strip(), (fields.get("name") or "").strip()
    if name.startswith("["):
        name = ""
    return f"{name} (state {sid})" if name else f"state {sid}"


def detect_lines(lines, me: str, date: str = "") -> list:
    from . import alerts as A

    me = (me or "").upper()
    out = []
    for line in lines:
        parsed = parse(line)
        if parsed is None:
            continue
        fields, day = parsed
        to, frm = (fields.get("to") or "").upper(), (fields.get("from") or "").upper()
        if me not in (to, frm) or to == frm:
            continue
        kinds = [LABEL[k] for k in KINDS if (fields.get(k) or "").strip() == "1"]
        if not kinds:
            continue
        what, where = " and ".join(kinds), _state(fields)
        if frm == me:
            text = (f"Popup: Facility Captured in {where}: {to} took our {what}; the prototypes we "
                    "could not move lose progress (the popup gives the amount, the mod cannot read it)")
        else:
            text = f"Popup: Captured {what} in {where} from {frm}"
        out.append(A.Alert("facility_captured", A.WAKE, me, text, day or date,
                           f"fac|{fields.get('state')}|{frm}|{to}"))
    return out
