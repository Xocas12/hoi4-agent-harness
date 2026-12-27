"""Divisions not in any army (A36): the alert strip's ``unassigned_divisions``.

A player gets "Unassigned divisions": "We have some divisions not assigned to any command group"
(``alert_unassigned_divisions_instant`` / ``_delayed``, localisation/english/alerts_l_english.yml:
119-120) while a division of theirs is in no army. The save keeps every division under
``countries.<TAG>.units.division`` (its id is the first ``id``) and each army's divisions as
``theatres.theatre.orders_group.member.unit``; a division that no army names is unassigned. On the
rig's 1944-12 autosave, USA had 19 of 227 and JAP 18 of 268, and ENG and SOV none.

:func:`detect` is a tree detector (``alerts.run``): divisions in no army that the previous save did
not have wake the model, with how many, where they stand and the save's date (the alert line).
From the save, so up to a game week late with fresh saves on (#1082), a month without.
"""

from __future__ import annotations

from . import savescan as S

#: The provinces named in the wake, at most.
MAX_PLACES = 6


def _ident(value) -> str | None:
    return S.ident(value[0] if isinstance(value, list) and value else value)


def unassigned(scan: S.SaveScan, me: str) -> dict[str, str]:
    """Division id -> the province it stands in, for our divisions no army names."""
    units = scan.country(me, "units")
    if not isinstance(units, dict):
        return {}
    divisions = {}
    for div in S.items(units.get("division")):
        if isinstance(div, dict) and (ident := _ident(div.get("id"))):
            divisions[ident] = str(div.get("location") or "?")
    if not divisions:
        return {}
    named = set()
    theatres = scan.country(me, "theatres")
    if isinstance(theatres, dict):
        for theatre in S.items(theatres.get("theatre")):
            if not isinstance(theatre, dict):
                continue
            for army in S.items(theatre.get("orders_group")):
                if not isinstance(army, dict):
                    continue
                for member in S.items(army.get("member")):
                    if isinstance(member, dict) and member.get("unit") is not None:
                        named.add(_ident(member.get("unit")))
    return {d: where for d, where in divisions.items() if d not in named}


def _of(ctx) -> tuple[dict[str, str], str] | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    from .adapters.savegame import save_date
    from .air_navy import save_date as raw_date
    from .armies_view import _scan_of_text

    try:
        got = unassigned(_scan_of_text(text), (ctx.tag or "").upper())
    except Exception:  # noqa: BLE001 - a save this reader cannot place says nothing
        return None
    return got, save_date(raw_date(text)) or ""


def detect(prev_ctx, ctx) -> list:
    """A36: a wake when divisions in no army appear that the previous save did not have."""
    from . import alerts

    if prev_ctx is None or ctx is None:
        return []
    before, after = _of(prev_ctx), _of(ctx)
    if before is None or after is None:
        return []
    new = sorted(set(after[0]) - set(before[0]), key=lambda d: int(d) if d.isdigit() else 0)
    if not new:
        return []
    me = (ctx.tag or "").upper()
    places = sorted({after[0][d] for d in new}, key=lambda p: int(p) if p.isdigit() else 0)
    where = ", ".join(f"province {p}" for p in places[:MAX_PLACES])
    if len(places) > MAX_PLACES:
        where += f" and {len(places) - MAX_PLACES} more"
    return [alerts.Alert("unassigned_divisions", alerts.WAKE, me,
                         "Alert strip: Unassigned divisions: We have some divisions not assigned to "
                         f"any command group: {len(after[0])} in no army ({len(new)} new, at "
                         f"{where}). look view=armies", after[1],
                         f"unassigned_divisions|{me}|" + "|".join(new))]


def _register() -> None:
    from . import alerts

    alerts.register_detector(detect, "unassigned_alert.detect")


_register()
