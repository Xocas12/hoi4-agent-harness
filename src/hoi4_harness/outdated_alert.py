"""Outdated equipment in production (A44): the alert strip's ``outdated_equipment``.

A player gets "Outdated equipment in production" with "We are producing the following outdated
equipment: <list>" (``alert_outdated_equipment_instant`` / ``_delayed``,
localisation/english/alerts_l_english.yml:153-154) while a production line builds a design the
game counts as outdated. The production screen marks those lines "(outdated)"
(``PRODUCTION_ENTRY_OUTDATED``, production_l_english.yml:207). "Decommission" marks a design
outdated (``PRODUCTION_VARIANT_OBSOLETE_NO_DESC``, :86), and the save keeps that mark as
``obsolete=yes`` on the design's entry in the top-level ``equipments`` block. The game sets the
mark by itself as well: on the rig's 1944-12 autosave, every country's ``infantry_equipment_0``
has it although no one decommissioned it.

Here the game's own mark is read; the rule is not recomputed. A line is outdated when the design
its ``equipment_variant_index`` names has ``obsolete=yes``. One thing is not known: whether the
strip also lists a line that has no factories on it. The text says that such a line is included.

:func:`detect` is a tree detector (``alerts.run``). A line on an outdated design that the previous
save did not have wakes the model. The read comes from the save, so it can be up to a month late,
where the strip is live.
"""

from __future__ import annotations

import re

from . import industry_save as save

#: An entry of the top-level ``equipments`` block, as the 1.20 save writes it.
_ENTRY = re.compile(r"^\t([A-Za-z0-9_]+)=\{\r?\n\t\tid=\{ id=(\d+) type=70 \}\r?\n(.*?)^\t\}", re.M | re.S)
_CACHE: dict[tuple, frozenset] = {}


def _mark(text: str) -> tuple:
    return (len(text), hash(text[:4096]), hash(text[-4096:]))


def obsolete_designs(text: str) -> frozenset:
    """The design ids the save marks ``obsolete=yes``."""
    key = _mark(text)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit
    block = save.find(text, "equipments", 0)
    out = frozenset() if block is None else frozenset(
        m.group(2) for m in _ENTRY.finditer(text, block[0], block[1] + 1)
        if re.search(r"^\t\tobsolete=yes\r?$", m.group(3), re.M))
    _CACHE.clear()
    _CACHE[key] = out
    return out


def outdated_lines(text: str, tag: str) -> dict[str, tuple[str, str]]:
    """Line id -> (design id, how the strip names it), for our lines on an outdated design."""
    industry = save.read(text, tag.upper())
    if industry.production is None:
        return {}
    old = obsolete_designs(text)
    out = {}
    for kind, body in industry.production:
        if kind not in ("military_lines", "naval_lines"):
            continue
        design = save.ref(save.get(body, "equipment_variant_index"))
        if design in old:
            factories = int(save.num(save.get(body, "active_factories")))
            line = save.ref(save.get(body, "id")) or design
            out[line] = (design, f"{industry.design(design)} (line {line}, {factories} "
                                 f"{_noun(kind, factories)})")
    return out


def _noun(kind: str, n: int) -> str:
    if kind == "naval_lines":
        return "dockyard" if n == 1 else "dockyards"
    return "factory" if n == 1 else "factories"


def _lines_of(ctx) -> tuple[dict[str, tuple[str, str]], str] | None:
    text = getattr(ctx, "save_text", "") if ctx is not None else ""
    if not text:
        return None
    from . import readings
    from .adapters.savegame import save_date
    from .air_navy import save_date as raw_date

    tag = (ctx.tag or "").upper()
    try:
        # a save's reading is kept until the save after it has been compared (readings.kept)
        got = readings.kept(text, "outdated_alert.outdated_lines", lambda: outdated_lines(text, tag), tag)
    except Exception:  # noqa: BLE001 - a save this reader cannot place says nothing
        return None
    return got, save_date(raw_date(text)) or ""


def detect(prev_ctx, ctx) -> list:
    """A44: a wake when one of our lines builds an outdated design it did not in the last save."""
    from . import alerts

    if prev_ctx is None or ctx is None:
        return []
    before, after = _lines_of(prev_ctx), _lines_of(ctx)
    if before is None or after is None:
        return []
    new = sorted(k for k, (design, _) in after[0].items()
                 if (before[0].get(k) or ("",))[0] != design)
    if not new:
        return []
    me = (ctx.tag or "").upper()
    listed = "; ".join(after[0][k][1] for k in sorted(after[0]))
    key = f"outdated_equipment|{me}|" + "|".join(f"{k}:{after[0][k][0]}" for k in new)
    return [alerts.Alert("outdated_equipment", alerts.WAKE, me,
                         "Alert strip: Outdated equipment in production: We are producing the "
                         f"following outdated equipment: {listed}. Outdated is the game's own mark "
                         "on the design (Decommission sets it, and the game sets it on older "
                         "models); a line with no factories is listed too. Look view=production.",
                         after[1], key)]


def _register() -> None:
    from . import alerts

    alerts.register_detector(detect, "outdated_alert.detect")


_register()
