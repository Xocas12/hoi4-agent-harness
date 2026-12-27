"""A war goal of ours becomes available (A21): the alert strip's ``available_wargoal``, live.

A player gets "Available war goal" (``alert_available_wargoal_instant``, alerts_l_english.yml:55)
with "<target>: <war goal> (<description>)" and its expiry, while they hold a war goal they have not
used. The mod (``mod/llm_bridge/common/on_actions/llm_bridge_wargoal_ready_on_actions.txt``) keeps
the targets a harness country justifies against and logs a ``wgr`` line on the day it holds a war
goal against one it is not at war with; :func:`detect_lines` turns it into a wake
(``responder.line_alerts``).

Not read live: the war goal's type and expiry (no trigger gives them); view ``claims`` has them from
the save. A war goal granted by an event or a focus, without a justification, is not seen live.
"""

from __future__ import annotations


def parse(line: str):
    if "|wgr|" not in line:
        return None
    from .adapters.logtail import engine_date, parse_line

    try:
        parsed = parse_line(line)
    except ValueError:
        return None
    if parsed is None or parsed[0] != "wgr":
        return None
    return parsed[1], engine_date(line) or ""


def detect_lines(lines, me: str, date: str = "") -> list:
    from . import alerts as A

    me = (me or "").upper()
    out = []
    for line in lines:
        parsed = parse(line)
        if parsed is None:
            continue
        fields, day = parsed
        if (fields.get("tag") or "").strip().upper() != me:
            continue
        other = (fields.get("other") or "").strip().upper()
        if not other:
            continue
        name = (fields.get("name") or "").strip()
        who = f"{name} ({other})" if name and not name.startswith("[") else other
        out.append(A.Alert(
            "available_wargoal", A.WAKE, me,
            f"Alert strip: Available war goal: {who}. Our justification is complete and we hold a "
            "war goal we have not used; its type and expiry are on the strip's tooltip, and in "
            "view=claims from the next save.", day or date, f"available_wargoal|{me}|{other}|{day or date}"))
    return out
