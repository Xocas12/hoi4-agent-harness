"""What a team would have cost in a game already played: the alerts of a finished session go through a
roster's routing and pacing again, and the turns they make are laid on the session's model slots. No model is
called and nothing but ``timeline.jsonl`` is read (docs/team-play.md, "What it costs").

    python scripts/team_replay.py SESSION_FOLDER [--until 1944] [--slots 4]

A member's turn is given the length of one of that country's own planning turns, drawn by chance, which is
too long rather than too short. Goals, requests and quiet looks are not in it: no alert shows them.
"""

from __future__ import annotations

import argparse
import heapq
import json
import random
import statistics
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness.team import lane, routing  # noqa: E402
from hoi4_harness.team.crew import TURNS_PER_MONTH  # noqa: E402
from hoi4_harness.team.roster import HEAD, parse  # noqa: E402
from hoi4_harness.team.state import hours  # noqa: E402

#: A turn shorter than this met no model (an outage, a session that could not start).
REAL_S = 3.0
#: At war from here at the latest: a member's ordinary turns may then come closer together.
WAR = "1939-09"


class Country:
    """One country's part of the session: its wakes, planning turns and how long those took."""

    def __init__(self, path: Path, until: str):
        self.rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("kind") in ("wake", "plan_start", "decided") and (row.get("date") or "") < until:
                self.rows.append(row)
        self.seconds = [r["seconds"] for r in self.rows if r["kind"] == "decided"
                        and r.get("lane") != "urgent" and (r.get("seconds") or 0) > REAL_S] or [30.0]
        self.war = min((r["date"] for r in self.rows for i in r.get("idents") or []
                        if i.startswith("evt|1|") and r.get("tag") in i.split("|")[2:]), default=WAR)
        self.war = min(self.war, WAR)            # a game begun later saw no declaration
        days = [hours(r["date"]) for r in self.rows if r.get("date")]
        self.months = max((max(days) - min(days)) / 24 / 30.4, 0.1) if days else 0.1

    def turns(self, spec: str | None, most: int = TURNS_PER_MONTH) -> list[tuple[float, str, bool]]:
        """``(when, who, asked for at once)`` under ``spec``; None: the one model, as it was."""
        starts = [r for r in self.rows if r["kind"] == "plan_start" and r.get("lane") != "urgent"]
        if spec is None:
            return [(r["ts"], HEAD, False) for r in starts]
        roster = parse(spec)
        owners, members = roster.owners(), roster.names()

        def split(idents, urgent=False):
            return routing.split([SimpleNamespace(ident=i, kind="", severity=3 if urgent else 2)
                                  for i in idents], owners)

        # the head still has every turn with news of its own, and those no alert asked for
        out = [(r["ts"], HEAD, False) for r in starts if not r.get("alerts") or HEAD in split(r["alerts"])]
        last, free, waits = {}, {}, set()
        month, used, length = "", 0, statistics.median(self.seconds)
        for r in self.rows:
            if r["kind"] != "wake":
                continue
            now, urgent = hours(r["date"]), bool(r.get("urgent"))
            if r["date"][:7] != month:
                month, used = r["date"][:7], 0
            gap = 24 * (lane.GAP_DAYS if r["date"] >= self.war else lane.GAP_DAYS_PEACE)
            news = split(r.get("idents") or [], urgent)
            waits |= news.keys() & set(members)
            for m in members:
                if m not in waits or r["ts"] < free.get(m, 0):
                    continue
                at_once = urgent and m in news
                if not at_once:
                    if used >= most or (m in last and now - last[m] < gap):
                        continue
                    used += 1
                out.append((r["ts"], m, at_once))
                last[m], free[m] = now, r["ts"] + length
                waits.discard(m)
        return sorted(out)


def on_slots(countries: dict[str, Country], plan: dict[str, str | None], slots: int, wall_s: float,
             most: int = TURNS_PER_MONTH) -> dict:
    """Every turn that takes a slot, first come first served. Turns asked for at once take none."""
    chance, jobs = random.Random(1), []
    for tag, spec in plan.items():
        jobs += [(ts, tag, who, chance.choice(countries[tag].seconds))
                 for ts, who, at_once in countries[tag].turns(spec, most) if not at_once]
    free, lanes, waited, busy = [0.0] * slots, {}, [], 0.0
    for ts, tag, who, seconds in sorted(jobs):
        ready = max(ts, lanes.get((tag, who), 0.0))
        start = max(ready, heapq.heappop(free))
        heapq.heappush(free, start + seconds)
        lanes[tag, who] = start + seconds
        waited.append(start - ready)
        busy += seconds
    waited.sort()
    return {"use": busy / (slots * wall_s), "waited": sum(w > 1 for w in waited) / max(len(waited), 1),
            "p90": waited[int(0.9 * len(waited))] if waited else 0.0}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("session", type=Path, help="a play-ai session folder (a folder per country)")
    p.add_argument("--until", default="9999", help="read only up to this game date")
    p.add_argument("--slots", type=int, default=4)
    p.add_argument("--team-turns", type=int, default=TURNS_PER_MONTH,
                   help="as play-ai --team-turns")
    a = p.parse_args(argv)
    countries = {f.parent.name.upper(): Country(f, a.until)
                 for f in sorted(a.session.glob("*/timeline.jsonl"))}
    countries = {tag: c for tag, c in countries.items() if c.rows}
    if not countries:
        print(f"no timeline.jsonl in {a.session}")
        return 1
    stamps = [r["ts"] for c in countries.values() for r in c.rows]
    wall_s = max(max(stamps) - min(stamps), 1.0)
    months = statistics.mean(c.months for c in countries.values())
    print(f"{wall_s / 3600:.1f} hours, {months:.0f} game months ({months / wall_s * 3600:.0f} a real hour)")
    for name, spec in (("one model", None), ("standard", "standard"), ("full", "full")):
        made = {tag: len(c.turns(spec, a.team_turns)) for tag, c in countries.items()}
        print(f"{name:10}" + "  ".join(f"{tag} {n / countries[tag].months:.1f} a month, "
                                       f"{n / wall_s * 3600:.0f} an hour" for tag, n in made.items()))
    tags = list(countries)
    for spec in ("standard", "full"):
        for n in range(len(tags) + 1) if spec == "standard" else (len(tags),):
            plan = {tag: spec if i < n else None for i, tag in enumerate(tags)}
            got = on_slots(countries, plan, a.slots, wall_s, a.team_turns)
            print(f"{n} {spec}, {len(tags) - n} on one model: {a.slots} slots {got['use']:.0%} used, "
                  f"{got['waited']:.0%} of turns waited, one in ten {got['p90']:.0f} s or more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
