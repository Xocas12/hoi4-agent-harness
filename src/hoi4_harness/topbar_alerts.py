"""The top bar and its alert strip, live from the mod's daily state line (perception package P1).

A human player reads the top bar at every glance: fuel and its capacity, command power and its
daily gain, convoys, casualties, civilian factory use, experience, world tension, the resource
shortfall icon. The mod logs each on the ``state`` line (llm_bridge_telemetry.txt); this module
keeps them (:func:`update`, called by the log reader, adapters/logtail.py) and writes the brief's
part of them (:func:`bits`, on the Factories line of observation/render.py, which the INDEX Now
block pushes in every prompt). Own numbers only: nothing of another country (fog).

A field the mod did not log (an older mod) or did not expand (``[?llmb_x]``) is left out, never
read as 0.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import game_calendar

#: The resources of the state line's ``rs_<r>`` balances, in the resource bar's order.
RESOURCES = ("oil", "aluminium", "rubber", "tungsten", "steel", "chromium")

#: State line field -> what it is. Every one a number; which are read is what the line carried.
NUMBERS = (
    "fuel_k", "max_fuel_k", "fuelr", "convoys", "cp", "cpg", "cas_k", "avail_civ", "civp",
    "avail_mil", "avail_doc", "tension", "gneed_k", "xpa", "xpn", "xpr", "mpf_k", "mpf_over", "dep_k",
) + tuple(f"rs_{r}" for r in RESOURCES)


def number(fields: dict[str, str], key: str) -> float | None:
    """A state line field as a number; None when absent or unexpanded (``[?llmb_x]``)."""
    raw = (fields.get(key) or "").strip()
    if not raw or raw.startswith("["):
        return None
    try:
        return float(raw)
    except ValueError:
        return None


@dataclass
class TopBar:
    """The top bar as the newest state line read it."""

    date: str = ""
    values: dict[str, float] = field(default_factory=dict)
    #: Fuel change a day (thousands) between the last reading of an earlier day and now.
    fuel_per_day_k: float | None = None
    #: (date, fuel_k) of the newest reading of the day before the current one, and of today.
    fuel_before: tuple[str, float] | None = None
    fuel_today: tuple[str, float] | None = None

    def get(self, key: str) -> float | None:
        return self.values.get(key)


def _days(a: str, b: str) -> int | None:
    """Game days from ``a`` to ``b`` (the game's calendar: no leap days); None when either is not a
    date."""
    try:
        return game_calendar.days_between(a[:10], b[:10])
    except ValueError:
        return None


def update(prev: TopBar | None, fields: dict[str, str], day: str) -> TopBar:
    """The top bar after one state line of the own country. ``prev`` (the last one) carries the
    fuel history the daily change is taken from; a reload to an earlier day forgets it."""
    bar = TopBar(date=day or "")
    for key in NUMBERS:
        value = number(fields, key)
        if value is not None:
            bar.values[key] = value
    fuel = bar.get("fuel_k")
    before = prev.fuel_before if prev is not None else None
    today = prev.fuel_today if prev is not None else None
    if today is not None and day and (_days(today[0], day) or 0) < 0:
        before = today = None                  # an earlier day: a save was loaded
    if fuel is not None and day:
        if today is not None and today[0] != day:
            before = today
        today = (day, fuel)
    bar.fuel_before, bar.fuel_today = before, today
    if before is not None and today is not None:
        span = _days(before[0], today[0])
        if span and span > 0:
            bar.fuel_per_day_k = (today[1] - before[1]) / span
    return bar


def _k(value: float) -> str:
    return f"{value:,.0f}k"


def bits(bar: TopBar | None) -> list[str]:
    """The top bar's numbers for the brief's Factories line, each only when read."""
    if bar is None:
        return []
    out: list[str] = []
    fuel, cap, ratio = bar.get("fuel_k"), bar.get("max_fuel_k"), bar.get("fuelr")
    if fuel is not None:
        text = f"fuel {_k(fuel)}" + (f" of {_k(cap)}" if cap else "")
        extra = []
        if ratio is not None:
            extra.append(f"{ratio:.0f}%")
        elif cap:
            extra.append(f"{fuel / cap * 100:.0f}%")
        if bar.fuel_per_day_k is not None:
            extra.append(f"{bar.fuel_per_day_k:+,.1f}k/day")
        out.append(text + (f" ({', '.join(extra)})" if extra else ""))
    if (convoys := bar.get("convoys")) is not None:
        out.append(f"convoys {convoys:,.0f}")
    if (cp := bar.get("cp")) is not None:
        gain = bar.get("cpg")
        out.append(f"command power {cp:.0f}" + (f" ({gain:+.2f}/day)" if gain is not None else ""))
    if (cas := bar.get("cas_k")) is not None:
        out.append(f"casualties {_k(cas)}")
    free, projects = bar.get("avail_civ"), bar.get("civp")
    if free is not None:
        out.append(f"civilian factories free {free:.0f}"
                   + (f" ({projects:.0f} for a new construction)" if projects is not None else ""))
    idle = [f"{n:.0f} {one if round(n) == 1 else many}"
            for key, one, many in (("avail_mil", "military factory", "military factories"),
                                   ("avail_doc", "dockyard", "dockyards"))
            if (n := bar.get(key)) is not None and n >= 1]
    if idle:
        out.append("IDLE " + ", ".join(idle))
    short = [f"{r} {v:+.0f}" for r in RESOURCES if (v := bar.get(f"rs_{r}")) is not None and v < 0]
    if short:
        out.append("SHORT OF " + ", ".join(short))
    if (need := bar.get("gneed_k")) is not None and need > 0:
        out.append(f"garrison manpower need {need:,.1f}k")
    xp = [f"{label} {v:.0f}" for key, label in (("xpa", "army"), ("xpn", "navy"), ("xpr", "air"))
          if (v := bar.get(key)) is not None]
    if xp:
        out.append("experience " + ", ".join(xp))
    if (tension := bar.get("tension")) is not None:
        out.append(f"world tension {tension:.0f}%")
    return out
