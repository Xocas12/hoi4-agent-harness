"""Where the clock holds of a session landed, and what the looks made under them got (#481, #545).

    PYTHONPATH=src python scripts/clock_hold_check.py <run>/<tag>/timeline.jsonl <logs>/game.log

Reads one country's timeline.jsonl against game.log and prints, for the rehearsal checks:

* landing: game hours from a trigger to the hour the game stood at for the decision. The trigger
  hour is the game.log stamp of the line that woke the plan job where the wake names it (a state
  changing hands, ``ctl|FROM|TO|state``), else the log's newest stamp when the wake was seen,
  before the pause was posted (the ``hour`` of the wake row; the log trails the game by up to a
  tenth of a second, so this one can read an hour or two short at speed 5). The hold hour is
  the ``hour`` of plan_start (decided's where the
  rows carry none: a run from before the rows did, read off game.log by wall time);
* stamps: cycles whose plan_start and decided carry the same hour, or differ by no more than the
  game hours the live looks made under that hold let run (a peek: #545), one hour of slack a peek
  because the log trails the game;
* begin rows: ``pre_ms`` (begin to just before the pause is posted), ``post_ms`` (to the pause's
  ack) and ``held_ms`` (to the game saying it stands). For an early hold, begin is where the
  trigger was first seen;
* refused: holds that could not be taken (``step: refused``), with the reason; an early one
  counts in the timings with the time it took to fail;
* looks: every ``looks`` row, whether a hold was on, how many were live, and each peek's cost.

Exit code 1 when a limit is given (``--max-lag``, ``--max-post-ms``, ``--min-live``) and any
check fails."""

from __future__ import annotations

import argparse
import bisect
import datetime
import json
import re
import statistics
import sys
import time
from pathlib import Path

_STAMP = re.compile(r"\[(\d\d):(\d\d):(\d\d)\]\[(\d{4})\.(\d\d)\.(\d\d)\.(\d\d)\]: (.*)")
_CTL = re.compile(r"LLMB\|v5\|ctl\|state=(\d+)\|to=(\w+)\|from=(\w+)")


def hours(stamp: str | None) -> int | None:
    """A game stamp ("1939.09.09.19") as hours since 1936."""
    parts = re.findall(r"\d+", str(stamp or ""))
    if len(parts) < 4:
        return None
    y, m, d, h = (int(x) for x in parts[:4])
    try:
        return (datetime.date(y, m, d) - datetime.date(1936, 1, 1)).days * 24 + h
    except ValueError:
        return None


def read_log(path: Path):
    """``(walls, rows, ctl)``: wall seconds since the midnight before the first line and (hours,
    stamp) per stamped line, and the control changes by (from, to, state). The log's wall clock
    has no date: a line whose time of day is more than an hour before the line above it is
    taken as the next day."""
    walls, rows, ctl = [], [], {}
    days, last = 0, None
    for line in path.open(encoding="utf-8", errors="replace"):
        m = _STAMP.match(line)
        if not m:
            continue
        of_day = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
        if last is not None and of_day < last - 3600:
            days += 1
        last = of_day
        wall = days * 86400 + of_day
        stamp = f"{m[4]}.{m[5]}.{m[6]}.{m[7]}"
        walls.append(wall)
        rows.append((hours(stamp), stamp))
        c = _CTL.match(m[8])
        if c:
            ctl.setdefault((c[3], c[2], c[1]), []).append((wall, hours(stamp), stamp))
    return walls, rows, ctl


def midnight_before(ts: float) -> float:
    lt = time.localtime(ts)
    return ts - (lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec + ts % 1)


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def spread(values, unit=""):
    if not values:
        return "none"
    return (f"n={len(values)} median {statistics.median(values):g}{unit} p90 {quantile(values, .9):g}{unit} "
            f"max {max(values):g}{unit}")


def analyse(timeline: Path, game_log: Path) -> dict:
    rows = [json.loads(line) for line in timeline.open(encoding="utf-8") if line.strip()]
    for row in rows:
        row["ts"] = float(row["ts"])
    walls, log_rows, ctl = read_log(game_log)
    # The timeline's seconds on the log's scale. The log begins before the timeline does: when
    # its first line is later in the day than the first row, it began the day before.
    zero = midnight_before(rows[0]["ts"]) if rows else 0.0
    if rows and walls and walls[0] > rows[0]["ts"] - zero + 3600:
        zero -= 86400

    def on_log(ts: float) -> float:
        return ts - zero

    def log_hour_at(ts: float) -> int | None:
        i = bisect.bisect_right(walls, int(on_log(ts))) - 1
        return log_rows[i][0] if i >= 0 else None

    cycles, begins, looks, peeks, refused = [], [], [], [], []
    wake = start = start_wake = None
    cycle_peeks: list[dict] = []
    held: list[tuple[float, float]] = []
    open_at: dict[str, float] = {}
    peek_at = None
    carried = False
    for k, row in enumerate(rows):
        kind, step = row["kind"], row.get("step")
        # Which hold a row is of: the plan job's and the decision desk's write to one timeline.
        # Rows from before they carried a name are all taken as one hold.
        name = str(row.get("hold") or "hold")
        if kind == "wake":
            wake = row
        elif kind == "clock_hold" and step == "begin":
            begins.append(row)
            open_at.setdefault(name, row["ts"])
        elif kind == "clock_hold" and step == "refused":
            refused.append(row)
        elif kind == "clock_hold" and step == "carry":
            if not name.endswith("-desk"):             # a plan cycle follows the plan job's hold
                carried = True
        elif kind == "clock_hold" and step == "end":
            if name in open_at:
                held.append((open_at.pop(name), row["ts"]))
        elif kind == "clock_hold" and step == "peek":
            peek_at = row
        elif kind == "clock_hold" and step == "peek_end" and peek_at is not None:
            a, b = hours(peek_at.get("hour")), hours(row.get("hour"))
            peeks.append({"seconds": row.get("seconds"), "game_hours": None if None in (a, b) else b - a})
            cycle_peeks.append(peeks[-1])
            peek_at = None
        elif kind == "plan_start":
            start, start_wake, wake = row, wake, None
            cycle_peeks = []
        elif kind == "decided" and start is not None:
            hold_hour = hours(start.get("hour"))
            decided_hour = hours(row.get("hour"))
            same = hold_hour is not None and hold_hour == decided_hour
            # what the looks of this cycle let the game run: theirs, not a late landing
            peek_hours = sum((p["game_hours"] or 0) + 1 for p in cycle_peeks)
            if hold_hour is not None and decided_hour is not None and not same:
                same = 0 < decided_hour - hold_hour <= peek_hours
            if decided_hour is None:                       # a run from before the rows had hours
                later = next((q["ts"] for q in rows[k:] if q["kind"] == "clock_hold"
                              and q.get("step") in ("apply", "end")), row["ts"])
                decided_hour = log_hour_at(later - 1.0)
                hold_hour = decided_hour if hold_hour is None else hold_hour
                same = start.get("date") == row.get("date")        # all such a run can compare
            woke = start_wake
            trigger, exact = (hours(woke.get("hour")) if woke else None), False
            lines = []
            for ident in (woke or {}).get("idents") or []:
                parts = str(ident).split("|")
                if parts[0] == "ctl" and tuple(parts[1:4]) in ctl:
                    seen = [c for c in ctl[tuple(parts[1:4])] if c[0] <= on_log(woke["ts"]) + 1]
                    if seen:
                        lines.append(seen[-1][1])
            if lines:
                trigger, exact = min(lines), True       # the first of the lines that woke it
            cycles.append({"start": start.get("hour") or start.get("date"), "decided": row.get("hour"),
                           "same": same, "peek_hours": peek_hours,
                           "lag": None if None in (trigger, hold_hour) else hold_hour - trigger,
                           "exact": exact, "carried": carried, "think_s": row.get("seconds")})
            start, start_wake, carried = None, None, False
        elif kind == "looks":
            on = any(a <= row["ts"] for a in open_at.values()) or any(a <= row["ts"] <= b for a, b in held)
            for look in row.get("looks") or []:
                looks.append({"role": row.get("role"), "held": on, "live": bool(look.get("live")),
                              "s": look.get("s"), "as_of": look.get("as_of"), "what": look.get("what")})
    span = (rows[-1]["ts"] - rows[0]["ts"]) if rows else 0.0
    return {"cycles": cycles, "begins": begins, "looks": looks, "peeks": peeks, "refused": refused,
            "held_share": round(sum(b - a for a, b in held) / span, 3) if span else None}


def report(out: dict) -> dict:
    cycles, begins, looks, peeks = out["cycles"], out["begins"], out["looks"], out["peeks"]
    refused = out.get("refused") or []
    fresh = [c["lag"] for c in cycles if c["lag"] is not None and not c["carried"]]
    exact = [c["lag"] for c in cycles if c["lag"] is not None and c["exact"] and not c["carried"]]
    kept = [c["lag"] for c in cycles if c["lag"] is not None and c["carried"]]
    early = [b["held_ms"] for b in begins if b.get("early") and b.get("held_ms") is not None]
    posted = [b["post_ms"] for b in begins if b.get("early") and b.get("post_ms") is not None]
    # a hold that was refused never got its pause acknowledged: the time it took to fail counts
    # only where it is the longest (a refusal within milliseconds must not pull the figures down)
    slow = [r["ms"] for r in refused if r.get("early") and r.get("ms") is not None]
    posted += [ms for ms in slow if ms > max(posted, default=0)]
    summary = {
        "refused": len(refused),
        "post_ms_p90": quantile(posted, .9), "post_ms_median": statistics.median(posted) if posted else None,
        "held_ms_p90": quantile(early, .9), "held_ms_median": statistics.median(early) if early else None,
        "cycles": len(cycles), "same_hour": sum(1 for c in cycles if c["same"]),
        "lag_max": max(fresh) if fresh else None,
        "lag_within_1h": sum(1 for lag in fresh if lag <= 1), "lag_n": len(fresh),
        "looks_held": sum(1 for x in looks if x["held"]),
        "looks_held_live": sum(1 for x in looks if x["held"] and x["live"]),
        "looks_held_no_as_of": sum(1 for x in looks if x["held"] and not x["live"]
                                   and str(x["as_of"] or "") in ("", "not live")),
        "held_share": out["held_share"]}
    print(f"clock held {out['held_share']} of the wall time; {len(cycles)} plan cycles")
    print(f"plan_start hour == decided hour (or apart by its own looks' hours): "
          f"{summary['same_hour']} of {len(cycles)}")
    print(f"landing, game hours trigger -> hold (fresh holds): {spread(fresh, ' h')}; "
          f"within 1 h: {summary['lag_within_1h']} of {len(fresh)}")
    print(f"  of those, trigger line's own hour known (a state changing hands): {spread(exact, ' h')}")
    print(f"  holds kept from the decision before (trigger seen while orders went out): {spread(kept, ' h')}")
    print(f"begin rows: {len(begins)}; early {sum(1 for b in begins if b.get('early'))}; "
          f"holds that were refused: {len(refused)}")
    for row in refused:
        print(f"  refused after {row.get('ms')} ms: {row.get('why')}")
    for key in ("pre_ms", "post_ms", "held_ms"):
        print(f"  {key} {spread([b[key] for b in begins if b.get(key) is not None], ' ms')}")
    print(f"  trigger seen -> pause acknowledged (post_ms of the early holds): {spread(posted, ' ms')}")
    print(f"  trigger seen -> game says it stands (held_ms of the early holds): {spread(early, ' ms')}")
    print(f"looks under a hold: {summary['looks_held']}, live {summary['looks_held_live']}, "
          f"not live without an as-of {summary['looks_held_no_as_of']}")
    for look in looks:
        if look["held"]:
            print(f"  {look['role']}: {look['what']}: {'live' if look['live'] else 'NOT LIVE'} "
                  f"{look['s']} s [{look['as_of']}]")
    print(f"peeks: {len(peeks)}; "
          f"seconds {spread([p['seconds'] for p in peeks if p['seconds'] is not None], ' s')}; "
          f"game hours {spread([p['game_hours'] for p in peeks if p['game_hours'] is not None], ' h')}")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("timeline", type=Path)
    ap.add_argument("game_log", type=Path)
    ap.add_argument("--max-lag", type=int, help="fail when a fresh hold landed more game hours late")
    ap.add_argument("--max-post-ms", type=int,
                    help="fail when the 90th percentile of trigger seen -> pause acknowledged is over this")
    ap.add_argument("--min-live", type=float,
                    help="fail when fewer of the looks under a hold were live (0..1)")
    ap.add_argument("--json", type=Path, help="write the rows here")
    args = ap.parse_args(argv)
    out = analyse(args.timeline, args.game_log)
    summary = report(out)
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, **out}, default=str, indent=1), encoding="utf-8")
    bad = []
    # a limit with nothing to hold against it is not met: the session did not show what it asks
    if args.max_lag is not None and summary["lag_max"] is None:
        bad.append("--max-lag: no fresh hold with a known trigger hour in this session")
    if args.max_post_ms is not None and summary["post_ms_p90"] is None:
        bad.append("--max-post-ms: no early hold with its timings in this session")
    if args.min_live is not None and not summary["looks_held"]:
        bad.append("--min-live: no look was made under a hold in this session")
    if args.max_lag is not None and summary["lag_max"] is not None and summary["lag_max"] > args.max_lag:
        bad.append(f"a hold landed {summary['lag_max']} game hours after its trigger (limit {args.max_lag})")
    if args.max_post_ms is not None and (summary["post_ms_p90"] or 0) > args.max_post_ms:
        bad.append(f"the pause was acknowledged {summary['post_ms_p90']} ms after the trigger was seen at "
                   f"the 90th percentile (limit {args.max_post_ms})")
    if summary["same_hour"] != summary["cycles"]:
        bad.append(f"{summary['cycles'] - summary['same_hour']} cycles moved between plan_start and decided")
    if summary["looks_held_no_as_of"]:
        bad.append(f"{summary['looks_held_no_as_of']} looks under a hold failed without an as-of")
    if args.min_live is not None and summary["looks_held"] and \
            summary["looks_held_live"] / summary["looks_held"] < args.min_live:
        bad.append(f"only {summary['looks_held_live']} of {summary['looks_held']} looks under a hold "
                   f"were live")
    for line in bad:
        print("FAIL:", line)
    limits = (args.max_lag, args.max_post_ms, args.min_live)
    return 1 if bad and any(x is not None for x in limits) else 0


if __name__ == "__main__":
    sys.exit(main())
