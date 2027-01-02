"""How close a run is to a seamless game at speed 5, from its own logs (#644).

``hoi4-harness speed5 <run folder>`` (or ``python -m hoi4_harness.speed5 <run folder>``) reads,
per LLM country, ``timeline.jsonl``, ``usage.jsonl`` and ``decisions.jsonl`` and prints:

* the wall time, the game days, and the game days per wall second while the clock was free
  (overall and per half year: the game slows in the war years);
* the share of wall time the harness held the clock: paused (a decision being made) and slowed
  (its orders going out at the slowest speed), the longest hold, and the holds by reason;
* how long the game ran between a wake and its orders being applied (the price of not holding):
  per wake, to the orders of the first planning turn that started at or after it, for urgent
  wakes and for the rest apart (#759), and how many urgent wakes a rule of the plan answered
  with no turn (a reflex, #760);
* the model's seconds per role and model, and the tokens per wall hour and per game year;
* plan turns, holds and desk questions per game year.

The target a seamless game is graded against (docs/speed5.md): the harness holds the clock for at
most ``TARGET_HELD_SHARE`` of the wall time, and no single hold is longer than
``TARGET_HOLD_MAX_S``. The model's own pauses (its ``game_clock`` tool, hold name ``<tag>-tool``)
are its choice: they are listed, not counted against the harness.

Holds are paired by hold name. A desk hold begins inside a plan hold and the reverse, so pairing
each ``begin`` with the next ``end`` of any name drops one span and closes the other early: on
rehearsal 10 S1 that read 42% held where 85.5% was (#644). A timeline from before the rows
carried a name (rehearsal 9) is paired innermost first, which gives the same union.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar

#: The target of a seamless speed-5 game: the share of wall time the harness may hold the clock
#: (paused or slowed), and the longest single hold in seconds.
TARGET_HELD_SHARE = 0.05
TARGET_HOLD_MAX_S = 20.0
#: The target for the reaction to an urgent wake (#759): the median game hours from the wake to
#: the orders of the planning turn that answered it.
TARGET_URGENT_MEDIAN_H = 48.0
#: Two timeline rows further apart than this, outside a hold, are two sessions in one folder (the
#: game was not running in between): the gap is "down", not free running.
BREAK_S = 900.0
#: The model's own pause (clock.ClockTool) is a hold named ``<tag>-tool``.
TOOL_SUFFIX = "-tool"

_HOUR = re.compile(r"^(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})$")
_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})$")
_EPOCH = game_calendar.ymd_number(1936, 1, 1)


def game_hours(stamp) -> int | None:
    """Hours since 1936-01-01 of a log hour (``1939.08.15.02``) or an ISO date; None if neither."""
    m = _HOUR.match(str(stamp or "")) or _DATE.match(str(stamp or ""))
    if not m:
        return None
    try:
        day = game_calendar.ymd_number(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        return None
    return (day - _EPOCH) * 24 + (int(m[4]) if m.lastindex == 4 else 0)


def read_jsonl(path: Path) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        pass
    return out


@dataclass
class Hold:
    name: str
    why: str
    begin: float
    end: float | None = None
    #: ``(from, to)`` wall spans the game stood paused in, and the ones it ran slowed in.
    paused: list[tuple[float, float]] = field(default_factory=list)
    slowed: list[tuple[float, float]] = field(default_factory=list)
    _phase: str = "pause"
    _since: float = 0.0

    @property
    def seconds(self) -> float:
        return (self.end - self.begin) if self.end is not None else 0.0

    @property
    def own(self) -> bool:
        """The model's own pause, not the harness's."""
        return self.name.endswith(TOOL_SUFFIX)

    def _turn(self, phase: str | None, ts: float) -> None:
        (self.paused if self._phase == "pause" else self.slowed).append((self._since, ts))
        if phase is not None:
            self._phase, self._since = phase, ts


def holds_of(rows: list[dict]) -> list[Hold]:
    """Every finished clock hold of a timeline, paired by hold name (module docstring)."""
    out: list[Hold] = []
    open_: dict[str, Hold] = {}
    stack: list[Hold] = []                       # rows without a name: innermost first
    for row in rows:
        if row.get("kind") != "clock_hold":
            continue
        step, ts, name = row.get("step"), row.get("ts"), row.get("hold")
        if not isinstance(ts, (int, float)):
            continue
        if step == "begin":
            why = str(row.get("why") or "")
            hold = Hold(name or ("desk" if why.startswith("decision:") else "plan"), why, ts, _since=ts)
            if name:
                open_[name] = hold
            else:
                stack.append(hold)
            continue
        hold = open_.get(name) if name else (stack[-1] if stack else None)
        if hold is None:
            continue
        if step == "apply":
            hold._turn("slow", ts)
        elif step == "carry":
            hold._turn("pause", ts)              # kept for the next decision: the game stands again
        elif step == "end":
            hold._turn(None, ts)
            hold.end = ts
            out.append(hold)
            if name:
                open_.pop(name, None)
            else:
                stack.pop()
    out.sort(key=lambda h: h.begin)
    return out


def union(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def total(spans: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in union(spans))


def reason(hold: Hold) -> str:
    """A hold's reason, short enough to count by."""
    why = hold.why.lower()
    if hold.own:
        return "the model's own pause"
    if why.startswith("decision:"):
        return why.split(";")[0].strip()
    if "something happened in the game" in why:
        return "plan: something happened in the game"
    if "goal review" in why:
        return "plan: a goal review"
    if why.startswith("look"):
        return "look"
    return "plan: " + (re.sub(r"\d+", "N", why)[:40] or "other")


def _pct(values: list[float], p: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, int(p * len(values)))] if values else 0.0


def _stats(values: list[float]) -> dict:
    values = [float(v) for v in values]
    if not values:
        return {"n": 0, "sum": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    return {"n": len(values), "sum": round(sum(values), 1), "median": round(statistics.median(values), 1),
            "p90": round(_pct(values, 0.9), 1), "max": round(max(values), 1)}


def _half(hours: int) -> str:
    year, month, _day = (int(x) for x in game_calendar.from_number(_EPOCH + hours // 24).split("-"))
    return f"{year} H{1 if month <= 6 else 2}"


def urgent_wake(row: dict) -> bool:
    """Is a ``wake`` row an urgent one: what the row says (``urgent``, #759), else read from its
    idents (a timeline from before the rows said): a war declared on or by the country, its own
    capitulation, a landing or a drop, a lost core state, enemy contact in an empty sector."""
    if isinstance(row.get("urgent"), bool):
        return row["urgent"]
    tag = str(row.get("tag") or "").upper()
    for ident in row.get("idents") or []:
        part = str(ident).split("|")
        if part[0] in ("contact", "core", "merged"):
            return True
        if part[0] == "evt" and len(part) >= 3:
            if part[1] in ("30", "32"):
                return True
            if part[1] == "1" and tag and tag in part[2:4]:
                return True
            if part[1] == "2" and tag and part[2] == tag:
                return True
    return False


def reactions(rows: list[dict], key: str = "hour") -> dict:
    """Per wake, the game hours until the orders of the planning turn that answered it were
    applied (#759). A wake is answered by the first turn whose ``plan_start`` comes at or after
    it and that reached ``applied``: a wake that comes while a turn is being made waits for the
    next one, and is counted from its own hour, not from that turn's start. Urgent wakes and the
    rest are listed apart; ``reflex`` counts the urgent wakes a rule of the plan answered
    (``reflex`` rows, #760), which are among the rest; ``unanswered`` the wakes no turn applied
    orders after."""
    # a planning turn and an urgent turn (``lane``, #761) run side by side: paired per lane
    turns, started = [], {}
    for r in rows:
        lane = str(r.get("lane") or "plan")
        if r.get("kind") == "plan_start":
            started[lane] = r["ts"]
        elif r.get("kind") == "applied" and lane in started:
            turns.append((started.pop(lane), game_hours(r.get(key)), lane))
    turns.sort(key=lambda t: t[0])
    out = {"urgent": [], "other": [], "unanswered": 0,
           "reflex": sum(1 for r in rows if r.get("kind") == "reflex")}
    for r in rows:
        if r.get("kind") != "wake":
            continue
        at = game_hours(r.get(key))
        if at is None:
            continue
        urgent = urgent_wake(r)
        # an urgent turn answers urgent wakes only; the rest wait for the planner's
        done = next((hours for start, hours, lane in turns
                     if start >= r["ts"] and hours is not None and (urgent or lane == "plan")), None)
        if done is None:
            out["unanswered"] += 1
            continue
        out["urgent" if urgent else "other"].append(float(max(0, done - at)))
    return out


def measure(rows: list[dict], usage: list[dict] | None = None, decisions: list[dict] | None = None) -> dict:
    """The figures of one country's run. ``rows``: timeline.jsonl; ``usage``: usage.jsonl;
    ``decisions``: decisions.jsonl."""
    rows = [r for r in rows if isinstance(r.get("ts"), (int, float))]
    rows.sort(key=lambda r: r["ts"])
    holds = holds_of(rows)
    ours = [h for h in holds if not h.own]
    held_spans = union([(h.begin, h.end) for h in ours])
    paused = total([s for h in ours for s in h.paused])
    held = sum(b - a for a, b in held_spans)

    # the game's hours against the wall: rows that carry the log's hour, else the rows' dates
    key = "hour" if any(game_hours(r.get("hour")) is not None for r in rows) else "date"
    stamped = [(r["ts"], game_hours(r.get(key))) for r in rows]
    stamped = [(ts, h) for ts, h in stamped if h is not None]
    wall = down = free_s = 0.0
    free_h = 0
    halves: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    if rows:
        wall = rows[-1]["ts"] - rows[0]["ts"]

    def in_hold(a: float, b: float) -> bool:
        return any(a < e and b > s for s, e in held_spans)

    for a, b in zip(rows, rows[1:], strict=False):
        if b["ts"] - a["ts"] > BREAK_S and not in_hold(a["ts"], b["ts"]):
            down += b["ts"] - a["ts"]
    for (ta, ha), (tb, hb) in zip(stamped, stamped[1:], strict=False):
        if tb - ta > BREAK_S or hb < ha or in_hold(ta, tb):
            continue
        free_s += tb - ta
        free_h += hb - ha
        cell = halves[_half(hb)]
        cell[0] += tb - ta
        cell[1] += hb - ha
    span_h = (stamped[-1][1] - stamped[0][1]) if stamped else 0
    years = span_h / 24 / 365.25 if span_h else 0.0
    counted = max(0.0, wall - down)

    # from a wake to its orders: the game hours that passed (what a turn costs when not held)
    react, wake = [], None
    for r in rows:
        if r.get("lane"):
            continue                             # an urgent turn's rows: counted per wake below
        if r.get("kind") in ("wake", "plan_start") and wake is None:
            wake = game_hours(r.get(key))
        elif r.get("kind") == "applied":
            now = game_hours(r.get(key))
            if wake is not None and now is not None and now >= wake:
                react.append(float(now - wake))
            wake = None

    per_wake = reactions(rows, key)

    by_reason: dict[str, list[float]] = defaultdict(list)
    for h in holds:
        by_reason[reason(h)].append(h.seconds)
    roles: dict[tuple[str, str], list[float]] = defaultdict(list)
    tokens = out_tokens = errors = 0
    for u in usage or []:
        if isinstance(u.get("elapsed_s"), (int, float)):
            roles[(str(u.get("role")), str(u.get("model_id") or u.get("model")))].append(u["elapsed_s"])
        tokens += sum(int(u.get(k) or 0) for k in ("input", "cache_read", "cache_write", "output"))
        out_tokens += int(u.get("output") or 0)
        errors += 1 if (u.get("error") or u.get("timed_out")) else 0
    urgent_turns = [r for r in rows if r.get("kind") == "decided" and r.get("lane")]
    decided = [r for r in rows if r.get("kind") == "decided" and not r.get("lane")]
    # a paced hold (pace.PacedHold, #647) writes a skip row for a decision it did not hold for;
    # the early call and the turn's own are two rows for one decision, so the turn's is counted
    skipped: dict[str, int] = defaultdict(int)
    for r in rows:
        if r.get("kind") == "clock_hold" and r.get("step") == "skip" and not r.get("early"):
            skipped[str(r.get("reason") or "other")] += 1
    desk = defaultdict(int)
    for d in decisions or []:
        if d.get("what") == "answered":
            desk[str(d.get("kind"))] += 1
    hours_wall = counted / 3600 if counted else 0.0
    return {
        "events": event_counts(decisions or []),
        "wall_s": round(counted, 1), "down_s": round(down, 1),
        "game_days": round(span_h / 24, 1), "game_years": round(years, 3),
        "free_s": round(free_s, 1), "free_days_per_s": round(free_h / 24 / free_s, 3) if free_s else None,
        "halves": {k: {"wall_s": round(v[0], 1), "days": round(v[1] / 24, 1),
                       "days_per_s": round(v[1] / 24 / v[0], 3) if v[0] else None}
                   for k, v in sorted(halves.items())},
        "holds": len(ours), "held_s": round(held, 1), "paused_s": round(paused, 1),
        "slowed_s": round(max(0.0, held - paused), 1),
        "held_share": round(held / counted, 4) if counted else None,
        "longest_s": round(max((b - a for a, b in held_spans), default=0.0), 1),
        "merged": _stats([b - a for a, b in held_spans]),
        "over_target": sum(1 for a, b in held_spans if b - a > TARGET_HOLD_MAX_S),
        "own_pauses": _stats([h.seconds for h in holds if h.own]),
        "by_reason": {k: _stats(v) for k, v in sorted(by_reason.items(), key=lambda kv: -sum(kv[1]))},
        "react_game_hours": _stats(react), "unheld": dict(skipped),
        "react_urgent_hours": _stats(per_wake["urgent"]), "react_other_hours": _stats(per_wake["other"]),
        "wakes_unanswered": per_wake["unanswered"], "reflex_wakes": per_wake["reflex"],
        "plan_wait_s": _stats([r["wait_s"] for r in decided if isinstance(r.get("wait_s"), (int, float))]),
        "pace": _pace_lines(rows), "slots": _slot_waits(rows),
        "plan_stalls": sum(1 for r in rows if r.get("kind") == "plan_stall"),
        "urgent_turns": {"seconds": _stats([r.get("seconds") or 0.0 for r in urgent_turns]),
                         "timed_out": sum(1 for r in urgent_turns if r.get("timed_out"))},
        "model_s": {f"{role} ({model})": _stats(v) for (role, model), v in sorted(roles.items())},
        "planner": {"turns": len(decided), "seconds": _stats([r.get("seconds") or 0.0 for r in decided]),
                    "timed_out": sum(1 for r in decided if r.get("timed_out")),
                    "context_tokens_max": max((int(r.get("context_tokens") or 0) for r in decided),
                                              default=0)},
        "tokens": tokens, "output_tokens": out_tokens, "turn_errors": errors,
        "tokens_per_wall_hour": round(tokens / hours_wall) if hours_wall else None,
        "tokens_per_game_year": round(tokens / years) if years else None,
        "per_game_year": ({"plan_turns": round(len(decided) / years, 1), "holds": round(len(ours) / years, 1),
                           "desk_answers": round(sum(desk.values()) / years, 1)} if years else {}),
        "desk_answers": dict(desk),
        "target": {"held_share": TARGET_HELD_SHARE, "hold_max_s": TARGET_HOLD_MAX_S,
                   "urgent_median_h": TARGET_URGENT_MEDIAN_H},
    }


def _slot_waits(rows: list[dict]) -> dict:
    """What this country's background turns waited for a model slot (#1575), by role: turns,
    seconds in all, the longest, and the turns that gave up and ran without one."""
    out: dict[str, dict] = {}
    for r in rows:
        if r.get("kind") == "slot_wait" and isinstance(r.get("seconds"), (int, float)):
            row = out.setdefault(str(r.get("role")), {"n": 0, "s": 0.0, "max": 0.0, "without": 0})
            row["n"] += 1
            row["s"] = round(row["s"] + r["seconds"], 1)
            row["max"] = max(row["max"], r["seconds"])
            row["without"] += not r.get("got")
    return out


def _pace_lines(rows: list[dict]) -> list[str]:
    """What the pace control did (#1567): its last totals in this country's timeline. Only the
    responder that kept the speed has them."""
    from . import pacer

    last = next((r["total"] for r in reversed(rows)
                 if r.get("kind") == "pace" and isinstance(r.get("total"), dict)), None)
    return pacer.totals(last) if last else []


def event_counts(decisions: list[dict]) -> dict:
    """The country's events that fired, from decisions.jsonl (#667): ``llm`` fired with the LLM's
    answer standing, ``ai`` taken by the game's AI with none; ``repeat_llm`` / ``repeat_ai`` the
    same for firings of an id that had fired before (the after-the-fact answer covers those).
    An event with one option (``choice`` false) has nothing to answer and is left out, and the
    several option lines one firing can log count once (#827)."""
    seen: set[str] = set()
    firings: set[tuple[str, str]] = set()
    out = {"fired": 0, "llm": 0, "ai": 0, "repeat": 0, "repeat_llm": 0, "repeat_ai": 0}
    for d in decisions:
        if d.get("kind") != "events" or not d.get("event") or "taken" not in str(d.get("what", "")):
            continue
        if d.get("choice") is False:
            continue
        ident, mine = str(d["event"]), d.get("llm") is not None
        firing = (ident, str(d.get("date") or ""))
        if firing[1] and firing in firings:
            continue
        firings.add(firing)
        out["fired"] += 1
        out["llm" if mine else "ai"] += 1
        if ident in seen:
            out["repeat"] += 1
            out["repeat_llm" if mine else "repeat_ai"] += 1
        seen.add(ident)
    return out


def country_dirs(run: Path) -> list[Path]:
    """The country folders of a run folder (or the folder itself when it is one country's)."""
    run = Path(run)
    if (run / "timeline.jsonl").is_file():
        return [run]
    return sorted(p.parent for p in run.glob("*/timeline.jsonl"))


def report(run: Path) -> dict[str, dict]:
    out = {}
    for folder in country_dirs(run):
        out[folder.name.upper()] = measure(read_jsonl(folder / "timeline.jsonl"),
                                           read_jsonl(folder / "usage.jsonl"),
                                           read_jsonl(folder / "decisions.jsonl"))
    return out


def _line(name: str, s: dict, unit: str = "s") -> str:
    return (f"  {name}: n={s['n']} total={s['sum'] / 60:.1f} min median={s['median']:g} {unit} "
            f"p90={s['p90']:g} max={s['max']:g}" if unit == "s" else
            f"  {name}: n={s['n']} median={s['median']:g} {unit} p90={s['p90']:g} max={s['max']:g}")


def verdict(m: dict) -> list[str]:
    """What misses the target ([] when the run meets it, or held nothing)."""
    out = []
    if m["held_share"] is not None and m["held_share"] > TARGET_HELD_SHARE:
        out.append(f"held {100 * m['held_share']:.1f}% of the wall time, target at most "
                   f"{100 * TARGET_HELD_SHARE:.0f}%")
    if m["longest_s"] > TARGET_HOLD_MAX_S:
        out.append(f"longest hold {m['longest_s']:.0f} s ({m['over_target']} over the target), target "
                   f"at most {TARGET_HOLD_MAX_S:.0f} s")
    urgent = m.get("react_urgent_hours") or {}
    if urgent.get("n") and urgent["median"] > TARGET_URGENT_MEDIAN_H:
        out.append(f"urgent wakes answered after a median of {urgent['median']:g} game hours, target "
                   f"at most {TARGET_URGENT_MEDIAN_H:g}")
    return out


def text(rep: dict[str, dict]) -> str:
    lines = []
    for tag, m in rep.items():
        rate = m["free_days_per_s"]
        lines.append(f"{tag}: {m['wall_s'] / 60:.1f} wall minutes, {m['game_days']:g} game days"
                     + (f" ({m['down_s'] / 60:.0f} minutes between sessions not counted)"
                        if m["down_s"] else ""))
        lines.append(f"  clock free: {m['free_s'] / 60:.1f} min, "
                     + (f"{rate:g} game days a wall second ({rate * 24:.1f} game hours)" if rate else
                        "no game time read"))
        for half, cell in m["halves"].items():
            if cell["days_per_s"] is not None and cell["days"] >= 30:
                lines.append(f"    {half}: {cell['days_per_s']:g} days/s over {cell['days']:g} days")
        share = m["held_share"]
        lines.append(f"  held by the harness: {m['holds']} holds, {m['held_s'] / 60:.1f} min"
                     + (f" = {100 * share:.1f}% of the wall time" if share is not None else "")
                     + f" (paused {m['paused_s'] / 60:.1f} min, slowed {m['slowed_s'] / 60:.1f} min); "
                     f"longest {m['longest_s']:g} s, {m['over_target']} over {TARGET_HOLD_MAX_S:g} s")
        if m.get("slots"):
            lines.append(f"  waits for a model slot: {sum(x['s'] for x in m['slots'].values()) / 60:.1f}"
                         " min in all; " + "; ".join(
                             f"{role} {x['s'] / 60:.1f} min over {x['n']} turns, longest {x['max']:g} s"
                             + (f", {x['without']} ran without one" if x["without"] else "")
                             for role, x in sorted(m["slots"].items())))
        if m.get("pace"):
            lines.append("  pace control:")
            lines += [f"    {line}" for line in m["pace"]]
        if m["own_pauses"]["n"]:
            lines.append(_line("the model's own pauses (not counted)", m["own_pauses"]))
        if m["by_reason"]:
            lines.append("  holds by reason:")
            lines += ["  " + _line(k, v) for k, v in m["by_reason"].items()]
        if m["unheld"]:
            lines.append(f"  planning turns made with the game running: {sum(m['unheld'].values())} ("
                         + ", ".join(f"{k} {v}" for k, v in sorted(m["unheld"].items())) + ")")
        if m["react_game_hours"]["n"]:
            lines.append(_line("game hours from a wake to its orders applied", m["react_game_hours"], "h"))
        if m["react_urgent_hours"]["n"] or m["react_other_hours"]["n"] or m["reflex_wakes"]:
            lines.append("  the same per wake, to the orders of the turn that answered it:")
            if m["react_urgent_hours"]["n"]:
                lines.append("  " + _line("urgent wakes", m["react_urgent_hours"], "h")
                             + f" (target: median at most {TARGET_URGENT_MEDIAN_H:g} h)")
            else:
                lines.append("    urgent wakes: none")
            if m["react_other_hours"]["n"]:
                lines.append("  " + _line("other wakes", m["react_other_hours"], "h"))
            if m["reflex_wakes"]:
                lines.append("    urgent alerts a rule of the plan answered with no hold: "
                             f"{m['reflex_wakes']}")
            if m["wakes_unanswered"]:
                lines.append(f"    wakes no turn applied orders after: {m['wakes_unanswered']}")
        if m["plan_wait_s"]["n"] and (m["plan_wait_s"]["max"] >= 5 or m["plan_stalls"]):
            lines.append(_line("planning turns, seconds between the start and the model call",
                               m["plan_wait_s"])
                         + f"; {m['plan_stalls']} over 20 s")
        p = m["planner"]
        if p["turns"]:
            lines.append(_line("planning turns, model seconds", p["seconds"])
                         + f"; {p['timed_out']} timed out; largest context {p['context_tokens_max']} tokens")
        if m["urgent_turns"]["seconds"]["n"]:
            lines.append(_line("urgent turns, model seconds", m["urgent_turns"]["seconds"])
                         + f"; {m['urgent_turns']['timed_out']} cut at the deadline")
        if m["model_s"]:
            lines.append("  model seconds per turn, by role (model):")
            lines += ["  " + _line(k, v) for k, v in m["model_s"].items()]
        if m["tokens"]:
            lines.append(f"  tokens: {m['tokens'] / 1e6:.1f} M ({m['output_tokens'] / 1e3:.0f} k output), "
                         f"{(m['tokens_per_wall_hour'] or 0) / 1e6:.1f} M a wall hour, "
                         f"{(m['tokens_per_game_year'] or 0) / 1e6:.1f} M a game year; "
                         f"{m['turn_errors']} turns failed or timed out")
        if m["per_game_year"]:
            y = m["per_game_year"]
            lines.append(f"  per game year: {y['plan_turns']:g} planning turns, {y['holds']:g} holds, "
                         f"{y['desk_answers']:g} desk answers")
        ev = m.get("events") or {}
        if ev.get("fired"):
            lines.append(f"  events fired: {ev['fired']}, the LLM's answer {ev['llm']}, the game's AI "
                         f"{ev['ai']} ({100 * ev['llm'] / ev['fired']:.0f}% the LLM's); ids firing "
                         f"again: {ev['repeat']}, of those the LLM's {ev['repeat_llm']}")
        missed = verdict(m)
        lines.append("  target: " + ("met" if not missed else "missed: " + "; ".join(missed)))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n" if lines else "no timeline.jsonl in that folder\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run", type=Path, help="a play-ai session folder, or one country's folder")
    ap.add_argument("--json", action="store_true", help="the figures as JSON")
    args = ap.parse_args(argv)
    rep = report(args.run)
    if not rep:
        print(f"speed5: no timeline.jsonl in {args.run}", file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2) if args.json else text(rep), end="" if not args.json else "\n")
    return 1 if any(verdict(m) for m in rep.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
