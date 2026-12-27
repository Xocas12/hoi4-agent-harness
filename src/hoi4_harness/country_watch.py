"""The country watch (#935): alert-strip icons, map-mode readings and statistics a player of the
country sees that no other line carried.

The mod (``mod/llm_bridge/common/scripted_effects/llm_bridge_country_watch.txt``) logs, once a game
day for a harness country, a ``cw`` line (energy, coal, convoy and mine danger, divisions, ships,
trains, a coup staged against it), one ``cwinv`` line per enemy invasion landing on one of its
states, ``cwmine`` lines for the mines it laid on an enemy coast and the enemy laid on its own,
``cwexp`` lines for the expeditionary forces other countries have with it, and ``cwend``. Once a
week a ``cwstat`` line holds the equipment it has produced so far, by archetype.

What reaches the model:

* the alert strip as wakes (:class:`Watch`, from ``responder.line_alerts``): Insufficient Energy
  (``lack_of_power``), Dangerous Naval Invasion with the invader and the state, Losing Trains,
  External political influences (a coup staged against us), Expeditionary Forces called back; a
  division deployed or a ship launched as a note;
* the readings in every prompt (:func:`bits`, on the brief's Factories line, observation/render.py):
  energy and coal, convoy and mine danger, trains, mines laid both ways, expeditionaries with us,
  invasions landing;
* the statistics screen's production as view ``production_totals``.

Own country only: a line of another country is never read (fog). A field the game did not expand
(``[?llmb_x]``) is left out, never read as 0.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from . import hooks

KINDS = ("cw", "cwinv", "cwmine", "cwexp", "cwend", "cwstat")
#: The cw line's numbers.
NUMBERS = ("energy", "coal", "coalp", "cthr", "mthr", "ndiv", "nships", "trains", "coup", "trainsw")


def _num(raw: str | None) -> float | None:
    raw = (raw or "").strip()
    if not raw or raw.startswith("["):
        return None
    try:
        return float(raw)
    except ValueError:
        return None


@dataclass
class Reading:
    """One day's run of lines, from ``cw`` to ``cwend``."""

    date: str = ""
    values: dict[str, float] = field(default_factory=dict)
    #: (invader, state id) -> state name
    invasions: dict[tuple[str, int], str] = field(default_factory=dict)
    #: enemy -> at least this many of our mines on its coast
    mines_on: dict[str, int] = field(default_factory=dict)
    #: enemy -> at least this many of its mines on our coast
    mines_by: dict[str, int] = field(default_factory=dict)
    #: sender -> at least this many of its expeditionary forces with us
    expeditionaries: dict[str, int] = field(default_factory=dict)

    def get(self, key: str) -> float | None:
        return self.values.get(key)


@dataclass
class Runs:
    """Gathers one country's lines into whole readings; ``done`` is the newest complete one."""

    tag: str
    open: Reading | None = None
    done: Reading | None = None
    #: The newest weekly statistics line: archetype -> produced so far.
    stats: dict[str, float] = field(default_factory=dict)
    stats_date: str = ""

    def feed(self, kind: str, fields: dict[str, str], date: str = "") -> Reading | None:
        """One parsed line; the finished reading when this line closed one."""
        if (fields.get("tag") or "").strip().upper() != self.tag:
            return None
        if kind == "cw":
            self.open = Reading(date=date)
            for key in NUMBERS:
                if (v := _num(fields.get(key))) is not None:
                    self.open.values[key] = v
            return None
        if kind == "cwstat":
            self.stats = {k: v for k, raw in fields.items()
                          if k not in ("tag",) and not k.startswith("_") and (v := _num(raw)) is not None}
            self.stats_date = date
            return None
        run = self.open
        if run is None:
            return None
        if kind == "cwinv":
            by = (fields.get("by") or "").strip().upper()
            sid = _num(fields.get("state"))
            if by and sid is not None:
                run.invasions[(by, int(sid))] = (fields.get("name") or "").strip()
        elif kind == "cwmine":
            n = _num(fields.get("n"))
            if n is not None:
                if on := (fields.get("on") or "").strip().upper():
                    run.mines_on[on] = int(n)
                elif by := (fields.get("by") or "").strip().upper():
                    run.mines_by[by] = int(n)
        elif kind == "cwexp":
            sender, n = (fields.get("from") or "").strip().upper(), _num(fields.get("n"))
            if sender and n is not None:
                run.expeditionaries[sender] = int(n)
        elif kind == "cwend":
            self.done, self.open = run, None
            return run
        return None


def parse(line: str):
    """(kind, fields, date) of a country-watch line, or None."""
    if "|cw" not in line:
        return None
    from .adapters.logtail import engine_date, parse_line

    try:
        parsed = parse_line(line)
    except ValueError:
        return None
    if parsed is None or parsed[0] not in KINDS:
        return None
    return parsed[0], parsed[1], engine_date(line) or ""


def _state_text(sid: int, name: str) -> str:
    return f"{name} (state {sid})" if name else f"state {sid}"


def _at_least(n: int) -> str:
    return f"{n:,}+" if n > 1 else "some"


def bits(reading: Reading | None) -> list[str]:
    """The readings for the brief's Factories line, each only when read."""
    if reading is None:
        return []
    out: list[str] = []
    energy = reading.get("energy")
    if energy is not None:
        coal, made = reading.get("coal"), reading.get("coalp")
        extra = ", ".join(x for x in (
            f"coal balance {coal:+.0f}" if coal is not None else "",
            f"{made:.0f} produced" if made is not None else "") if x)
        out.append(f"energy {energy:.0f}% of demand" + (f" ({extra})" if extra else ""))
    danger = [f"{label} {v:.0f}%" for key, label in (("cthr", "convoy danger"), ("mthr", "mine danger"))
              if (v := reading.get(key)) is not None]
    if danger:
        out.append(", ".join(danger))
    if (trains := reading.get("trains")) is not None:
        wanted = reading.get("trainsw")
        # trainsw: the logistics screen's trains needed (#1143); -1 when the game did not set it
        out.append(f"trains {trains:,.0f}" + (f" of {wanted:,.0f} needed"
                                               if wanted is not None and wanted >= 0 else ""))
    if reading.mines_on:
        out.append("our mines on " + ", ".join(
            f"{t} {_at_least(n)}" for t, n in sorted(reading.mines_on.items())))
    if reading.mines_by:
        out.append("enemy mines on our coast: " + ", ".join(
            f"{t} {_at_least(n)}" for t, n in sorted(reading.mines_by.items())))
    if reading.expeditionaries:
        out.append("expeditionary forces with us: " + ", ".join(
            f"{t} {_at_least(n)}" for t, n in sorted(reading.expeditionaries.items())))
    if reading.invasions:
        out.append("INVASION LANDING: " + "; ".join(
            f"{by} at {_state_text(sid, name)}" for (by, sid), name in sorted(reading.invasions.items())))
    return out


# --- the alert strip -------------------------------------------------------------------------------

class Watch:
    """The country's alerts from its watch lines: one when an icon would appear or a thing
    changes, never one a line."""

    def __init__(self, tag: str):
        self.tag = (tag or "").upper()
        self.runs = Runs(self.tag)
        self.last: Reading | None = None
        self.power_low: bool | None = None

    def feed(self, lines, date: str = "") -> list:
        from . import alerts as A

        out = []
        for line in lines:
            parsed = parse(line)
            if parsed is None:
                continue
            kind, fields, day = parsed
            reading = self.runs.feed(kind, fields, day or date)
            if reading is not None:
                out += self._compare(self.last, reading, A)
                self.last = reading
        return out

    def _alert(self, A, severity: int, name: str, text: str, day: str):
        return A.Alert("country_watch", severity, self.tag, text, day, f"cw|{name}")

    def _compare(self, was: Reading | None, now: Reading, A) -> list:
        out, day = [], now.date
        energy = now.get("energy")
        if energy is not None:
            low = energy < 99.5
            if low != self.power_low and (self.power_low is not None or low):
                coal = now.get("coal")
                numbers = f"energy {energy:.0f}% of demand" + (
                    f", coal balance {coal:+.0f}" if coal is not None else "")
                if low:
                    out.append(self._alert(A, A.WAKE, "power|on", "Alert strip: Insufficient Energy ("
                                           + numbers + "): every factory gives less, construction speed "
                                           "and factory and dockyard output are reduced", day))
                else:
                    out.append(self._alert(A, A.WAKE, "power|off",
                                           f"Alert strip cleared: Insufficient Energy ({numbers})", day))
            self.power_low = low
        before = was.invasions if was is not None else {}
        for (by, sid), name in sorted(now.invasions.items()):
            if (by, sid) not in before:
                out.append(self._alert(A, A.URGENT, f"inv|{by}|{sid}",
                                       f"Alert strip: Dangerous Naval Invasion: {by} is landing at "
                                       f"{_state_text(sid, name)}", day))
        if was is None:
            return out
        for (by, sid), name in sorted(before.items()):
            if (by, sid) not in now.invasions:
                out.append(self._alert(A, A.NOTE, f"inv-end|{by}|{sid}",
                                       f"The naval invasion by {by} at {_state_text(sid, name)} is no "
                                       "longer under way", day))
        t0, t1 = was.get("trains"), now.get("trains")
        if t0 is not None and t1 is not None and t1 < t0 - 0.5:
            out.append(self._alert(A, A.WAKE, "trains", f"Alert strip: Losing Trains: {t0:,.0f} -> "
                                   f"{t1:,.0f} ({t1 - t0:+,.0f} since the day before)", day))
        if now.get("coup") == 1 and was.get("coup") != 1:
            out.append(self._alert(A, A.WAKE, "coup", "Alert strip: External political influences: "
                                   "a coup is being staged against us (the game names the country on "
                                   "the alert; the mod can tell only that there is one)", day))
        for sender, n in sorted(was.expeditionaries.items()):
            if sender not in now.expeditionaries:
                out.append(self._alert(A, A.WAKE, f"exp|{sender}",
                                       f"Alert strip: Expeditionary Forces are called back: {sender}'s "
                                       f"forces with us (were {_at_least(n)}) are gone", day))
        for key, one, many in (("ndiv", "division deployed", "divisions deployed"),
                               ("nships", "ship launched", "ships launched")):
            a, b = was.get(key), now.get(key)
            if a is not None and b is not None and b > a + 0.5:
                n = round(b - a)
                out.append(self._alert(A, A.NOTE, key, f"{n} {one if n == 1 else many} (now {b:,.0f})",
                                       day))
        return out


def detect(owner, lines, date: str = "") -> list:
    """The responder's call (``responder.line_alerts``); the watch lives on ``owner``."""
    watch = owner.__dict__.get("_country_watch")
    if watch is None or watch.tag != (owner.tag or "").upper():
        watch = owner.__dict__["_country_watch"] = Watch(owner.tag)
    return watch.feed(lines, date)


def feed_state(raw: dict, kind: str, fields: dict[str, str], tag: str, date: str = "") -> None:
    """The log reader's call (adapters/logtail.py): keep the newest complete reading in
    ``raw["country_watch"]`` for the brief."""
    runs = raw.get("_cw_runs")
    if not isinstance(runs, Runs) or runs.tag != (tag or "").upper():
        runs = raw["_cw_runs"] = Runs((tag or "").upper())
    if runs.feed(kind, fields, date) is not None:
        raw["country_watch"] = runs.done


# --- the statistics view ---------------------------------------------------------------------------

_LOCK = threading.Lock()
_STORE: dict[str, Runs] = {}


@hooks.news
def news(line: str, tag: str) -> str | None:
    """Keep the weekly statistics line for the view; says nothing."""
    if "|cwstat|" not in line:
        return None
    parsed = parse(line)
    if parsed is None:
        return None
    me = str(tag).upper()
    with _LOCK:
        _STORE.setdefault(me, Runs(me)).feed(*parsed)
    return None


@hooks.view("production_totals", "the statistics screen's production: equipment of each kind your "
                                 "country has produced so far, live (weekly)")
def production_totals(ctx: hooks.ViewContext, ident: str | None) -> dict:
    me = str(ctx.tag).upper()
    if ident and len(ident.strip()) == 3 and ident.strip().upper() != me:
        return {"error": "another country's production totals are not on your statistics screen"}
    with _LOCK:
        runs = _STORE.get(me)
        stats, date = (dict(runs.stats), runs.stats_date) if runs else ({}, "")
    if not stats:
        return {"view": "production_totals", "country": me,
                "note": "no statistics line has arrived yet (one comes each game week while the game "
                        "runs with the harness mod)"}
    produced = {k: int(v) for k, v in sorted(stats.items(), key=lambda kv: -kv[1]) if v > 0}
    return {"view": "production_totals", "country": me, "as_of": date, "produced": produced,
            "note": "equipment produced since the game began, by kind, as the statistics screen counts it"}
