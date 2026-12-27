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


# --- the alert strip (#832) ------------------------------------------------------------------------

#: The 1.20 defines (common/defines/00_defines.lua): army fuel penalties start under
#: FUEL_PENALTY_START_RATIO 0.25 and the out-of-fuel alert stays open until the ratio is back over
#: it plus FUEL_PENALTY_START_RATIO_BUFFER 0.1; the manpower alert shows under MIN_MANPOWER_RATIO
#: 0.15. Percent, as the state line's fuelr. The country's stock stands in for each army's.
LOW_FUEL_PCT, LOW_FUEL_CLEAR_PCT = 25.0, 35.0
#: Under a thousand fuel (the line's unit) is out.
OUT_OF_FUEL_K = 1.0
MIN_MANPOWER_RATIO = 0.15

#: Each alert: name -> (what the alert strip calls it, severity when it appears).
ALERTS = {
    "out_of_fuel": ("Out of fuel", 3),
    "low_fuel": ("Low fuel", 2),
    "idle_civ": ("Free civilian factories", 2),
    "idle_mil": ("Free military factories", 2),
    "idle_doc": ("Free dockyards", 2),
    "few_manpower": ("Low manpower", 2),
    **{f"short_{r}": (f"Insufficient resources: {r}", 2) for r in RESOURCES},
}


def _ratio(bar: TopBar) -> float | None:
    ratio = bar.get("fuelr")
    if ratio is None:
        fuel, cap = bar.get("fuel_k"), bar.get("max_fuel_k")
        if fuel is not None and cap:
            ratio = fuel / cap * 100
    return ratio


def _fuel_text(bar: TopBar) -> str:
    fuel, cap, ratio = bar.get("fuel_k"), bar.get("max_fuel_k"), _ratio(bar)
    out = f"fuel {_k(fuel)}" if fuel is not None else "fuel"
    if cap:
        out += f" of {_k(cap)}"
    if ratio is not None:
        out += f", {ratio:.0f}%"
    if bar.fuel_per_day_k is not None:
        out += f", {bar.fuel_per_day_k:+,.1f}k/day"
    return out


def conditions(bar: TopBar, was: dict[str, bool]) -> dict[str, tuple[bool, str]]:
    """Each alert the line can tell: name -> (on, the numbers behind it). An alert the line cannot
    tell (an older mod, an unexpanded token) is absent: neither on nor off."""
    out: dict[str, tuple[bool, str]] = {}
    fuel, ratio = bar.get("fuel_k"), _ratio(bar)
    if fuel is not None:
        out["out_of_fuel"] = (fuel < OUT_OF_FUEL_K or (ratio is not None and ratio < 1.0),
                              _fuel_text(bar))
    if ratio is not None:
        if ratio < LOW_FUEL_PCT:
            on = True
        elif ratio > LOW_FUEL_CLEAR_PCT:
            on = False
        else:
            on = was.get("low_fuel", False)             # inside the buffer: as it was
        out["low_fuel"] = (on, _fuel_text(bar) + f" (army penalties under {LOW_FUEL_PCT:.0f}%)")
    for name, key, label in (("idle_civ", "avail_civ", "civilian factories"),
                             ("idle_mil", "avail_mil", "military factories"),
                             ("idle_doc", "avail_doc", "dockyards")):
        if (n := bar.get(key)) is not None:
            out[name] = (n >= 1, f"{n:.0f} {label} idle")
    free, field_k = bar.get("mpf_k"), bar.get("dep_k")
    if free is not None and field_k and bar.get("mpf_over") != 1:
        out["few_manpower"] = (free < MIN_MANPOWER_RATIO * field_k,
                               f"free manpower {_k(free)} against {_k(field_k)} in the army "
                               f"(the alert shows under {MIN_MANPOWER_RATIO:.0%})")
    for r in RESOURCES:
        if (v := bar.get(f"rs_{r}")) is not None:
            out[f"short_{r}"] = (v < 0, f"{r} balance {v:+.0f} a day: equipment needing it is "
                                        "produced at reduced speed")
    return out


class Watch:
    """The alert strip of one country, from its state lines: an alert when an icon would appear
    and one when it clears, never one a line."""

    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.bar: TopBar | None = None
        self.active: dict[str, bool] = {}

    def feed(self, lines, date: str = "") -> list:
        from . import alerts as alerts_mod
        from .adapters.logtail import engine_date, parse_line

        out = []
        for line in lines:
            if "|state|" not in line:
                continue
            try:
                parsed = parse_line(line)
            except ValueError:
                continue                                  # another schema: the reader says so
            if parsed is None or parsed[0] != "state":
                continue
            kind, fields = parsed
            if fields.get("tag", "").strip().upper() != self.tag:
                continue                                  # another country's line (fog)
            day = engine_date(line) or date
            self.bar = update(self.bar, fields, day)
            for name, (on, numbers) in conditions(self.bar, self.active).items():
                was = self.active.get(name)
                self.active[name] = on
                if was is None and not on:
                    continue                              # first reading, no icon: nothing to say
                if was == on:
                    continue
                label, severity = ALERTS[name]
                if on:
                    text = f"Alert strip: {label} ({numbers})"
                else:
                    text, severity = f"Alert strip cleared: {label} ({numbers})", alerts_mod.WAKE
                out.append(alerts_mod.Alert("topbar", severity, self.tag, text, day or "",
                                            f"topbar|{name}|{'on' if on else 'off'}"))
        return out


def detect(owner, lines, date: str = "") -> list:
    """The responder's call (``responder.line_alerts``): the alert strip's changes in these lines.
    The watch lives on ``owner`` (the responder), one per country."""
    watch = owner.__dict__.get("_topbar_watch")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_topbar_watch"] = Watch(owner.tag)
    return watch.feed(lines, date)
