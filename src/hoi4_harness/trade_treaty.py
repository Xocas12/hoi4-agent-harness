"""Automatic Importing (G54) and the naval treaty's members (G56), from the save.

* G54, view ``auto_importing``: the trade screen's Automatic Importing switch, its factory
  budget and "Prioritize oil when fuel is low" (``TRADE_AUTO_IMPORT``,
  ``TRADE_AUTO_IMPORT_PRIORITIZE_FUEL``), from ``countries.<TAG>.resources``
  (``auto_import_enabled``, ``max_factories_for_auto_import``, ``auto_import_prioritize_fuel``,
  ``auto_import_fuel_topping``). While it is on, trades cannot be set by hand
  (``TRADE_AUTO_IMPORT_BLOCKS_PROPOSE``). Own country only. Not read: the import priority order and
  the accepted shortages (no key for them in the 1944-12 rig save).
* G56, view ``naval_treaty``: the countries the naval treaty window lists. The window shows
  ``global.MTG_naval_treaty_members`` (common/scripted_guis/MTG_naval_treaty_scripted_gui.txt),
  which vanilla fills with every country that meets ``has_naval_treaty_trigger`` (one of the four
  ``MTG_naval_treaty_*`` ideas, common/scripted_triggers/00_scripted_triggers.txt:351;
  common/scripted_effects/00_scripted_effects.txt:690); the ideas are read from each country's
  ``politics``. The window is open to every country, so no fog applies. Also the signatories
  count (global flag ``MTG_naval_treaty_signatories``).

From the save, so up to a month old.
"""

from __future__ import annotations

import re

from . import hooks
from . import savescan as S

OTHER = "another country's trade screen is not yours"
TREATY_IDEAS = ("MTG_naval_treaty_adherent", "MTG_naval_treaty_cheating",
                "MTG_naval_treaty_adherent_reduced", "MTG_naval_treaty_cheating_reduced")
_IDEA = re.compile(r"\bMTG_naval_treaty_(?:adherent|cheating)(?:_reduced)?\b")
_SIGNED = re.compile(r"\n\tMTG_naval_treaty_signatories=\{\s*value=(\d+)")


def _yes(value) -> bool:
    return str(value).strip().lower() in ("yes", "1", "true")


def auto_import(scan: S.SaveScan, me: str) -> dict | None:
    res = scan.country(me, "resources")
    if not isinstance(res, dict) or "auto_import_enabled" not in res:
        return None
    on = _yes(res.get("auto_import_enabled"))
    out = {"automatic_importing": "on" if on else "off",
           "factory_budget": round(S.num(res.get("max_factories_for_auto_import"))),
           "prioritize_oil_when_fuel_is_low": _yes(res.get("auto_import_prioritize_fuel"))}
    if on:
        out["oil_first_now"] = _yes(res.get("auto_import_fuel_topping"))
        out["manual_trades"] = "blocked while Automatic Importing is on"
    return out


@hooks.view("auto_importing", "the trade screen's Automatic Importing: on or off, its factory "
                              "budget, oil first when fuel is low (from the save)")
def auto_importing(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": OTHER}
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    found = auto_import(scan, me)
    if found is None:
        return {"error": "this save has no Automatic Importing settings for your country"}
    return {"view": "auto_importing", "country": me, **found,
            "note": "these settings work only for a country a human plays (the game skips the run for "
                    "any other): buy what you lack yourself, view trade. The import priority order "
                    "and accepted shortages are not read"}


def treaty(scan: S.SaveScan) -> dict:
    scan._index()
    spans = sorted(((b, e, tag) for tag, (b, e) in (scan._spans or {}).items()))
    members: dict[str, str] = {}
    for m in _IDEA.finditer(scan.text):
        for begin, end, tag in spans:
            if begin <= m.start() < end:
                members.setdefault(tag, m.group(0))
                break
    signed = _SIGNED.search(scan.text)
    return {"members": sorted(members) or "none",
            "signatories_flag": int(signed.group(1)) if signed else None}


@hooks.view("naval_treaty", "the naval treaty window: the countries in it (from the save)")
def naval_treaty(ctx: hooks.ViewContext, ident: str | None) -> dict:
    scan = S.of(ctx)
    if not scan.text:
        return {"error": "no save has been read yet (the game autosaves monthly)"}
    return {"view": "naval_treaty", **treaty(scan)}
