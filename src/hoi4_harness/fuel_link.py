"""Fuel as the top bar's fuel tooltip shows it: the stock, the change a day, and the fuel the oil
left after use gives (#1317).

The game turns oil into fuel every hour: ``BASE_FUEL_GAIN`` (independent of oil) plus
``BASE_FUEL_GAIN_PER_OIL`` for each unit of oil left after use, both in
``common/defines/00_defines.lua`` (1.20: 2 and 2, "base amount of fuel gained hourly per excess
oil"). The tooltip then applies the country's ``fuel_gain_factor`` and adds the refineries
(``fuel_gain_from_states``). The look gives the part the defines settle, before modifiers and
without refineries, and says so; the live stock and its change a day come from the state line
(``fuel_k``, ``max_fuel_k``: topbar_alerts).
"""

from __future__ import annotations

import re

from . import savescan as S

#: 1.20's values, used when the playset's defines cannot be read.
DEFAULTS = {"BASE_FUEL_GAIN": 2.0, "BASE_FUEL_GAIN_PER_OIL": 2.0}
_DEFINE = re.compile(r"^\s*(?:[A-Za-z]+\.)*(BASE_FUEL_GAIN(?:_PER_OIL)?)\s*=\s*(-?[0-9.]+)", re.M)


def defines(index) -> dict[str, float]:
    """The two fuel defines, a later file (a mod) winning; 1.20's where none is found."""
    def build(index) -> dict[str, float]:
        found = dict(DEFAULTS)
        try:
            paths = list(index.playset.layered("common/defines", "*.lua"))
        except (AttributeError, OSError):
            return found
        for path in paths:
            for name, value in _DEFINE.findall(S.read(path)):
                found[name] = float(value)
        return found
    return S.cached(index, "fuel_defines", build) if index is not None else dict(DEFAULTS)


def from_oil(index, spare_oil: float | None) -> str | None:
    """The fuel a day the spare oil gives before modifiers and refineries, as one line."""
    if spare_oil is None:
        return None
    d = defines(index)
    excess = max(spare_oil, 0.0)
    per_hour = d["BASE_FUEL_GAIN"] + d["BASE_FUEL_GAIN_PER_OIL"] * excess
    return (f"{excess:g} oil left after use -> {per_hour * 24:,.0f} fuel a day before modifiers "
            f"and refineries ({d['BASE_FUEL_GAIN']:g} an hour plus "
            f"{d['BASE_FUEL_GAIN_PER_OIL']:g} an hour per spare oil, the game's defines; your "
            "fuel gain factor and refineries change it)")


def live(bar) -> dict:
    """The stock, the capacity and the change a day from the newest state line."""
    if bar is None:
        return {}
    out = {}
    fuel, cap = bar.get("fuel_k"), bar.get("max_fuel_k")
    if fuel is not None:
        out["stock"] = f"{fuel:,.0f}k" + (f" of {cap:,.0f}k" if cap else "") + \
            (f" ({bar.date}, live)" if bar.date else " (live)")
    if getattr(bar, "fuel_per_day_k", None) is not None:
        out["per_day"] = f"{bar.fuel_per_day_k:+,.1f}k a day (live, from one day to the next)"
    return out
