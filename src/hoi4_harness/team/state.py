"""The team's memory on disk (docs/team-play.md, "What is on disk").

One JSON file per country, written to a temporary file and renamed, with the last good copy kept
beside it. Everything carries the game hour it was made on, so loading an earlier save can take
back what had not happened yet (:meth:`TeamState.rewind`). A file of another country or another
game is set aside, never read.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .. import game_calendar
from .roster import HEAD, Roster

FILE = "team_state.json"
BACKUP = "team_state.last.json"
JOURNAL = "team.jsonl"
#: Names the process that runs the team; its time of change is the heartbeat (:meth:`TeamState.beat`).
PROCESS = "team_process.json"
VERSION = 1
#: Goals kept per member (the newest is in force; the others are for a rewind and the trace).
GOALS_KEPT = 12
#: Rows of shares and floors kept, and closed requests and reservations.
SETTINGS_KEPT = 48
CLOSED_KEPT = 80
#: A clock this many game hours before the last one seen is an earlier save.
REWIND_HOURS = 24
#: A heartbeat older than this is a process that died (its id may be in use again).
STALE_S = 120.0
BEAT_S = 20.0


def hours(date) -> int | None:
    """Game hours since year 1 of ``1939-08-16``, ``1939.8.16`` or ``1939.08.16.12``."""
    text = str(date or "").strip()
    parsed = game_calendar.parse(text)
    if parsed is None:
        return None
    parts = re.split(r"[.\- T:]", text)
    hour = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
    return game_calendar.ymd_number(*parsed) * 24 + min(hour, 23)


def date_text(hour: int | None) -> str:
    return game_calendar.from_number(hour // 24) if hour is not None else "an unknown date"


class StateError(RuntimeError):
    """The state could not be written (nothing that depends on it may go out), or another process
    runs this team."""


def _atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    for wait in (0.02, 0.05, 0.1, 0.2, None):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:             # Windows: a reader holds the file for a moment
            if wait is None:
                raise
            time.sleep(wait)


class TeamState:
    """The state, its lock, its file and its journal. Every change is made inside ``with
    state.change():``, which writes the file when the outermost one ends; a change that fails or
    cannot be written is undone."""

    def __init__(self, run_dir: Path, tag: str, roster: Roster, *, campaign: str = "",
                 clock: Callable[[], float] = time.time, pid: int | None = None,
                 alive: Callable[[int], bool] | None = None):
        self.run_dir, self.tag, self.roster = Path(run_dir), tag.upper(), roster
        self.campaign, self.clock = str(campaign or ""), clock
        self.pid = pid if pid is not None else os.getpid()
        self.lock = threading.RLock()
        #: What the start found, in plain words for the person ("" when there is nothing to say).
        self.start_note = ""
        #: A stored team of this game was read back.
        self.resumed = False
        self._depth = 0
        self._before = ""
        #: The file as this process wrote it last: the next copy to keep.
        self._written = ""
        self._beat_at = float("-inf")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._claim(alive or _process_alive)
        self.data = self._load()

    # --- one process per country -----------------------------------------------------------------

    def _claim(self, alive: Callable[[int], bool]) -> None:
        path = self.run_dir / PROCESS
        try:
            other = int(json.loads(path.read_text(encoding="utf-8"))["pid"])
            age = self.clock() - path.stat().st_mtime
        except (OSError, ValueError, KeyError, TypeError):
            other, age = self.pid, 0.0
        if other != self.pid and age < STALE_S and alive(other):
            raise StateError(f"another harness process ({other}) already runs {self.tag}'s team")
        self.beat(force=True)

    def beat(self, force: bool = False) -> None:
        """Called by the tick: this process still runs the team."""
        now = self.clock()
        if not force and now - self._beat_at < BEAT_S:
            return
        self._beat_at = now
        try:
            path = self.run_dir / PROCESS
            path.write_text(json.dumps({"pid": self.pid}), encoding="utf-8")
            os.utime(path, (now, now))
        except OSError:
            pass

    def close(self) -> None:
        try:
            path = self.run_dir / PROCESS
            if json.loads(path.read_text(encoding="utf-8")).get("pid") == self.pid:
                path.unlink()
        except (OSError, ValueError, AttributeError):
            pass

    # --- the file --------------------------------------------------------------------------------

    @property
    def path(self) -> Path:
        return self.run_dir / FILE

    def _fresh(self) -> dict:
        return {"v": VERSION, "tag": self.tag, "campaign": self.campaign, "seat": self.roster.seat,
                "roster": self.roster.text(), "timeline": 1, "hour": None, "seq": 0,
                "areas": {a: _area(o) for a, o in self.roster.owners().items()},
                "goals": {}, "shares": [], "floors": [], "reservations": [], "requests": [],
                "rules": {}, "held": {}, "members": {}, "stamps": {}, "reports": {}}

    def _read(self, path: Path) -> dict | None:
        try:
            text = path.read_text(encoding="utf-8")
            data = json.loads(text)
        except (OSError, ValueError):
            return None
        if not _shape_ok(data):
            return None
        self._written = text
        return data

    def _load(self) -> dict:
        exists = self.path.exists()
        data = self._read(self.path)
        if exists and data is None:
            self._aside("damaged")
            data = self._read(self.run_dir / BACKUP)
            self.start_note = ("The team's notes were damaged; the last good copy is used."
                               if data is not None else
                               "The team's notes were damaged and there was no good copy: the team "
                               "starts without goals.")
        if data is None:
            return self._fresh()
        if data["tag"] != self.tag or data["campaign"] != self.campaign or data["v"] != VERSION:
            self._aside("other-game")
            self.start_note = ""
            return self._fresh()
        self.resumed = True
        return self._adopt(data)

    def _adopt(self, data: dict) -> dict:
        """A stored state under today's roster: an area whose configured owner changed (the person
        started again without a delegate) moves, with its epoch. An area the person took back or
        gave while playing stays where they put it as long as the roster is the same."""
        want = self.roster.owners()
        same = data.get("roster") == self.roster.text() and data.get("seat") == self.roster.seat
        for area, owner in want.items():
            row = data["areas"].setdefault(area, _area(owner))
            if not same and row["owner"] != owner:
                row.update(owner=owner, acting=None, why=None, until=None, epoch=row["epoch"] + 1)
        data["areas"] = {a: r for a, r in data["areas"].items() if a in want}
        data["roster"], data["seat"] = self.roster.text(), self.roster.seat
        return data

    def _aside(self, why: str) -> None:
        try:
            os.replace(self.path, self.path.with_name(f"team_state.{why}.{int(self.clock())}.json"))
        except OSError:
            pass

    def save(self) -> None:
        with self.lock:
            text = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))
            try:
                if self._written:
                    _atomic(self.run_dir / BACKUP, self._written)
                _atomic(self.path, text)
                self._written = text
            except OSError as exc:
                raise StateError(f"the team's notes cannot be written: {exc}") from exc

    def change(self) -> _Change:
        return _Change(self)

    def journal(self, what: str, **fields) -> None:
        """One line of the trace. A trace that cannot be written stops nothing."""
        row = {"ts": round(self.clock(), 3), "date": date_text(self.hour) if self.hour is not None
               else None, "tag": self.tag, "timeline": self.timeline, "what": what, **fields}
        try:
            with self.lock, (self.run_dir / JOURNAL).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def number(self, prefix: str) -> str:
        """The next id. Call it inside ``change()``."""
        self.data["seq"] += 1
        return f"{prefix}{self.data['seq']}"

    # --- time ------------------------------------------------------------------------------------

    @property
    def hour(self) -> int | None:
        return self.data.get("hour")

    @property
    def timeline(self) -> int:
        return int(self.data["timeline"])

    def clock_at(self, hour: int | None) -> dict | None:
        """The game stands at ``hour`` now. Well before the last hour seen, an earlier save was
        loaded: the state is rewound and what that voided is returned."""
        if hour is None:
            return None
        with self.lock:
            last = self.hour
            if last is not None and hour < last - REWIND_HOURS:
                return self.rewind(hour)
            if last is None or hour > last:
                self.data["hour"] = hour         # on disk with the next change
        return None

    def rewind(self, hour: int) -> dict:
        """What was made after ``hour`` has not happened in the save that was loaded. Who owns
        what stays: a person decided it, not the game."""
        void: dict[str, int] = {}

        def before(rows: list) -> list:
            return [r for r in rows if r.get("hour") is None or r["hour"] <= hour]

        with self.change():
            d, was = self.data, self.hour
            d["timeline"] += 1
            d["hour"] = hour
            lost = 0
            for name, rows in d["goals"].items():
                kept = before(rows)
                lost += len(rows) - len(kept)
                d["goals"][name] = kept
            void["goals"] = lost
            for key in ("shares", "floors", "reservations", "requests"):
                kept = before(d[key])
                void[key] = len(d[key]) - len(kept)
                d[key] = kept
            for key in ("held", "reports"):
                d[key] = {k: v for k, v in d[key].items()
                          if v.get("hour") is None or v["hour"] <= hour}
            for row in d["areas"].values():      # taken for a time by the head, after that date
                if row.get("why") == "taken" and (row.get("since") or 0) > hour:
                    row.update(acting=None, why=None, until=None, epoch=row["epoch"] + 1)
        self.journal("rewind", back_from=date_text(was), to=date_text(hour), void=void)
        return {"to": hour, "void": void}

    # --- areas -----------------------------------------------------------------------------------

    def owner(self, area: str) -> str:
        """Who may order in the area now (the one standing in, when somebody does)."""
        row = self.data["areas"].get(area)
        return (row["acting"] or row["owner"]) if row else self.roster.rest

    def base_owner(self, area: str) -> str:
        row = self.data["areas"].get(area)
        return row["owner"] if row else self.roster.rest

    def epoch(self, area: str) -> int:
        row = self.data["areas"].get(area)
        return int(row["epoch"]) if row else 0

    def owners(self) -> dict[str, str]:
        with self.lock:
            return {a: self.owner(a) for a in self.data["areas"]}

    def areas_of(self, member: str) -> list[str]:
        return [a for a, who in self.owners().items() if who == member]

    def base_areas(self, member: str) -> list[str]:
        with self.lock:
            return [a for a in self.data["areas"] if self.base_owner(a) == member]

    def set_acting(self, area: str, member: str | None, why: str | None = None,
                   until: int | None = None) -> None:
        """Inside ``change()``: ``member`` runs the area in its owner's place (None: nobody)."""
        row = self.data["areas"][area]
        if row["acting"] != member:
            row["epoch"] += 1
        row.update(acting=member, why=why if member else None, until=until if member else None,
                   since=self.hour)

    def set_owner(self, area: str, member: str) -> None:
        row = self.data["areas"][area]
        row.update(owner=member, acting=None, why=None, until=None, since=self.hour,
                   epoch=row["epoch"] + 1)

    def stamp(self, member: str) -> int:
        """Goes up when the member's running turn loses its right to order."""
        return int(self.data["stamps"].get(member, 0))

    def bump(self, member: str) -> None:
        self.data["stamps"][member] = self.stamp(member) + 1

    # --- goals, shares, floors -------------------------------------------------------------------

    def goal(self, member: str) -> dict | None:
        rows = self.data["goals"].get(member) or []
        return rows[-1] if rows else None

    def set_goal(self, member: str, text: str, by: str | None = None, priority: str | None = None,
                 author: str = HEAD) -> dict:
        goal = {"id": self.number("g"), "text": text, "by": by, "priority": priority,
                "author": author, "hour": self.hour, "objected": False}
        rows = self.data["goals"].setdefault(member, [])
        rows.append(goal)
        del rows[:-GOALS_KEPT]
        return goal

    def setting(self, key: str) -> dict:
        """The ``shares`` or ``floors`` in force: ``{resource: value}``."""
        with self.lock:
            newest = {r["resource"]: r["value"] for r in self.data[key]}
        return {k: v for k, v in newest.items() if v is not None}

    def set_setting(self, key: str, resource: str, value) -> None:
        self.data[key].append({"resource": resource, "value": value, "hour": self.hour})
        del self.data[key][:-SETTINGS_KEPT]

    def _trim(self) -> None:
        for key in ("reservations", "requests"):
            closed = [r["id"] for r in self.data[key] if r["state"] != "open"]
            if len(closed) > CLOSED_KEPT:
                drop = set(closed[:-CLOSED_KEPT])
                self.data[key] = [r for r in self.data[key] if r["id"] not in drop]


class _Change:
    def __init__(self, state: TeamState):
        self.state = state

    def __enter__(self) -> TeamState:
        s = self.state
        s.lock.acquire()
        if s._depth == 0:
            s._before = json.dumps(s.data)
        s._depth += 1
        return s

    def __exit__(self, kind, exc, tb) -> None:
        s = self.state
        s._depth -= 1
        try:
            if kind is not None:
                if s._depth == 0:
                    s.data = json.loads(s._before)
                return
            if s._depth == 0:
                s._trim()
                try:
                    s.save()
                except StateError:
                    s.data = json.loads(s._before)
                    raise
        finally:
            s.lock.release()


def _area(owner: str) -> dict:
    return {"owner": owner, "epoch": 1, "acting": None, "why": None, "until": None, "since": None}


def _shape_ok(data) -> bool:
    if not isinstance(data, dict):
        return False
    want = {"v": int, "tag": str, "campaign": str, "timeline": int, "seq": int, "areas": dict,
            "goals": dict, "shares": list, "floors": list, "reservations": list, "requests": list,
            "rules": dict, "held": dict, "members": dict, "stamps": dict, "reports": dict}
    if any(not isinstance(data.get(k), t) for k, t in want.items()):
        return False
    if not (data.get("hour") is None or isinstance(data["hour"], int)):
        return False
    return all(isinstance(r, dict) and isinstance(r.get("owner"), str)
               and isinstance(r.get("epoch"), int) and "acting" in r for r in data["areas"].values())


def _process_alive(pid: int) -> bool:
    from ..multi_llm import _pid_alive

    return _pid_alive(pid)
