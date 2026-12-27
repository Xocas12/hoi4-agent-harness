"""Admiral missing at a naval headquarters (A59): the alert strip's ``headquarter_admiral``.

A player gets the alert "An admiral can be assigned to the naval headquarters: <location>"
(``alert_headquarter_admiral_instant``, localisation/english/alerts_l_english.yml:241) while one
of their naval headquarters has no admiral. No trigger reads a naval headquarters, but the save
keeps each one (``countries.<TAG>.naval_headquarter_status.buildings``, naval_hq.py) and its
admiral in ``navy_leader_building_module.character``. :func:`detect` is a tree detector
(``alerts.run``): a headquarters without an admiral that the previous save did not have wakes the
model, named by province, state and region as view ``naval_headquarters`` names them. From the
save, so up to a month late where the strip is live.
"""

from __future__ import annotations

from . import savescan as S


def missing(scan: S.SaveScan, me: str, index=None) -> dict[int, str]:
    """Province -> where, for our headquarters without an admiral."""
    status = scan.country(me, "naval_headquarter_status")
    if not isinstance(status, dict):
        return {}
    out = {}
    for entry in S.items(status.get("buildings")):
        if not isinstance(entry, dict) or str(entry.get("building") or "") not in ("", "naval_headquarters"):
            continue
        module = entry.get("navy_leader_building_module")
        if isinstance(module, dict) and module.get("character") is not None:
            continue
        province = int(S.num(entry.get("province")))
        out[province] = _where(province, index)
    return out


def _where(province: int, index) -> str:
    state = None
    try:
        from .projects_raids import _province_states

        state = _province_states(index).get(str(province))
    except Exception:  # noqa: BLE001 - the province number alone
        state = None
    return f"province {province}" + (f" (state {state})" if state else "")


def _missing_of(ctx) -> tuple[dict[int, str], str] | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    from .adapters.savegame import save_date
    from .air_navy import save_date as raw_date
    from .armies_view import _scan_of_text

    try:
        got = missing(_scan_of_text(text), (ctx.tag or "").upper(), getattr(ctx, "index", None))
    except Exception:  # noqa: BLE001 - a save this reader cannot place says nothing
        return None
    return got, save_date(raw_date(text)) or ""


def detect(prev_ctx, ctx) -> list:
    """A59: a wake when a naval headquarters without an admiral appears in a newer save."""
    from . import alerts

    if prev_ctx is None or ctx is None:
        return []
    before, after = _missing_of(prev_ctx), _missing_of(ctx)
    if before is None or after is None:
        return []
    new = sorted(set(after[0]) - set(before[0]))
    if not new:
        return []
    me = (ctx.tag or "").upper()
    where = "; ".join(after[0][p] for p in new)
    return [alerts.Alert("headquarter_admiral", alerts.WAKE, me,
                         f"Alert strip: An admiral can be assigned to the naval headquarters: {where} "
                         "(no admiral assigned; look view=naval_headquarters)", after[1],
                         f"headquarter_admiral|{me}|" + "|".join(str(p) for p in new))]


def _register() -> None:
    from . import alerts

    alerts.register_detector(detect, "hq_admiral_alert.detect")


_register()
