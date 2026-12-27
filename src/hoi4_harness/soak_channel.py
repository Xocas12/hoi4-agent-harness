"""Each LLM country's live channel over a whole soak run (#654, v1's "LLM online").

Read from ``<session>/<tag>/memchannel.jsonl`` as it grows, and ``live_queue.jsonl``. A country is
offline while its channel's last state is not ``ready``, or while orders wait and none is
acknowledged. Only time with the game's clock running counts: the game date moved, and between two
moves at most ``cap_s`` is credited (a pause, a load or the gap between legs adds that much at
most). Every drop after the first attach is listed; one of ``limit_s`` or more of running clock
loses the criterion. Before a leg's first attach the bound is ``first_s``.

The rows' ``t`` is ``time.monotonic``, which every process on the PC shares, so the times given
here are comparable with it.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

LIMIT_S = 120.0         # running seconds offline; a re-find that recovers has taken up to 43 s
FIRST_S = 360.0         # the same, before a leg's first attach (a normal one: about 80 s)
CAP_S = 65.0            # a day at speed 1 on a loaded PC takes about 60 s


class Country:
    def __init__(self, tag: str, folder: Path, pos: int):
        self.tag, self.folder, self.pos = tag, folder, pos
        self.state: str | None = None
        self.ready_seen = False
        self.open: dict | None = None           # the running offline stretch
        self.since = 0.0                        # its start, monotonic
        self.listed = False
        self.quiet = 0.0                        # running seconds with orders waiting and no ack
        self.last_ack: float | None = None
        self.queued = 0

    def new_rows(self) -> list[dict]:
        try:
            with open(self.folder / "memchannel.jsonl", "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
        except OSError:
            return []
        end = chunk.rfind(b"\n") + 1            # half a line: next time
        self.pos += end
        out = []
        for line in chunk[:end].splitlines():
            # writes and posts are most of the file and say nothing here
            if b'"state"' in line or b'"ack"' in line or b'"ready"' in line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
        return out


class ChannelHealth:
    """``records`` (kept in soak.json) gets one dict per offline stretch: tag, leg, date, since,
    wall_s, run_s, why, failed."""

    def __init__(self, session: Path, tags: list[str], records: list[dict], *,
                 limit_s: float = LIMIT_S, first_s: float = FIRST_S, cap_s: float = CAP_S):
        self.session, self.tags, self.records = Path(session), tags, records
        self.limit_s, self.first_s, self.cap_s = limit_s, first_s, cap_s
        self.countries: dict[str, Country] = {}
        self.leg, self.date, self.moved_at, self.now = 0, None, 0.0, 0.0

    def start_leg(self, leg: int, now: float) -> None:
        """Before play-ai starts: what the last game's channel wrote is not this one's."""
        self.leg, self.date, self.moved_at, self.now = leg, None, now, now
        self.countries = {}
        for tag in self.tags:
            folder = self.session / tag.lower()
            path = folder / "memchannel.jsonl"
            self.countries[tag] = Country(tag, folder, path.stat().st_size if path.exists() else 0)

    def _open(self, c: Country, at: float, why: str) -> None:
        c.since, c.listed = at, False
        c.open = {"tag": c.tag, "leg": self.leg, "date": self.date, "why": why, "run_s": 0.0,
                  "wall_s": 0.0, "failed": False,
                  "since": time.strftime("%H:%M:%S", time.localtime(time.time() - (time.monotonic() - at)))}
        if c.ready_seen:
            self._list(c)

    def _list(self, c: Country) -> None:
        if not c.listed:
            self.records.append(c.open)
            c.listed = True

    def sample(self, now: float, date: str | None) -> list[dict]:
        """One look at every country; the stretches that have just lost the criterion."""
        self.now = now
        # a run whose countries write no memchannel.jsonl at all has no live channel to judge
        if not any((c.folder / "memchannel.jsonl").exists() for c in self.countries.values()):
            return []
        credit = 0.0
        if date and date != self.date:
            if self.date is not None:
                credit = min(now - self.moved_at, self.cap_s)
            self.date, self.moved_at = date, now
        lost = []
        for c in self.countries.values():
            for row in c.new_rows():
                kind, at = row.get("kind"), row.get("t", now)
                if kind == "state":
                    c.state = row.get("state")
                    if c.state == "ready":
                        if c.open is not None:
                            c.open["wall_s"] = round(at - c.since, 1)
                            c.open = None
                        c.ready_seen, c.quiet = True, 0.0
                    elif c.open is None:
                        self._open(c, at, str(row.get("reason") or c.state))
                elif kind == "ready":
                    c.ready_seen = True
                elif kind == "ack" and not row.get("echo"):
                    c.last_ack, c.quiet = at, 0.0
            if c.state is None and c.open is None:
                self._open(c, now, "no state of the channel recorded")
            try:
                queue = (c.folder / "live_queue.jsonl").read_bytes()
                c.queued = sum(1 for line in queue.splitlines() if line.strip())
            except OSError:
                c.queued = 0
            if c.open is not None:
                c.open["wall_s"] = round(now - c.since, 1)
                c.open["run_s"] = round(c.open["run_s"] + max(0.0, min(credit, now - c.since)), 1)
                bound = self.limit_s if c.ready_seen else self.first_s
                if not c.open["failed"] and c.open["run_s"] >= bound:
                    c.open["failed"] = True
                    self._list(c)
                    lost.append(c.open)
                continue
            c.quiet = c.quiet + credit if c.queued else 0.0
            if c.quiet >= self.limit_s:
                row = {"tag": c.tag, "leg": self.leg, "date": date, "failed": True,
                       "run_s": round(c.quiet, 1), "wall_s": round(c.quiet, 1),
                       "since": time.strftime("%H:%M:%S"),
                       "why": f"ready, but no order acknowledged with {c.queued} queued"}
                self.records.append(row)
                lost.append(row)
                c.quiet = 0.0
        return lost

    def table(self) -> list[str]:
        """The countries now, as the report's lines."""
        if not any(c.state for c in self.countries.values()):
            return []
        out = ["| country | channel now | last ack | orders queued | offline, clock running |",
               "|---|---|---|---|---|"]
        for c in self.countries.values():
            total = sum(r["run_s"] for r in self.records if r["tag"] == c.tag)
            ack = "none this leg" if c.last_ack is None else f"{max(0.0, self.now - c.last_ack):.0f} s ago"
            state = c.state or "not attached"
            if c.open is not None:
                state = f"**{state.upper()}** for {c.open['wall_s']:.0f} s"
            out.append(f"| {c.tag} | {state} | {ack} | {c.queued} | {total:.0f} s |")
        return out


def describe(r: dict) -> str:
    return (f"{r['tag']} offline from {r['since']} (game {r.get('date') or 'not started'}, leg {r['leg']}), "
            f"{r['run_s']:.0f} s with the clock running, {r['wall_s']:.0f} s in all: {r['why']}")


def stretch_lines(records: list[dict]) -> list[str]:
    """Every listed stretch, the failing ones first."""
    if not records:
        return []
    order = sorted(records, key=lambda r: not r["failed"])
    out = ["Channel drops (" + str(len(records)) + "):"]
    out += [f"- {'FAIL ' if r['failed'] else ''}{describe(r)[:300]}" for r in order[:40]]
    if len(order) > 40:
        out.append(f"- and {len(order) - 40} more in soak.json")
    return out
