"""A daily ring buffer of who controls each province, for the momentum map (Track 6).

Autosaves arrive monthly; momentum over "the last week" needs finer steps. The harness
already sees the map change between saves (the save, then ``ctl`` / ``pc`` log lines laid
over it), so each game day it can keep one snapshot of the province -> controller array.

Storage: one file, ``<run_dir>/map_ring.z`` (zlib over JSON), replaced atomically on every
add. The first kept day is a full array; every later day is a diff against the day before
(only the provinces that changed), so a quiet day costs a few bytes and a day of a big
offensive about 1 KB. State owners are kept the same way: the "different game" refusal
compares them.

Dates are HOI4 dates (``1937.12.4`` or ``1937.12.4.15``); the game has no leap years.

Pure Python on purpose: no numpy, so the ring runs (and is tested) on the core install.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

RING_VERSION = 1
RING_FILE = "map_ring.z"
#: Days kept. A year of diffs is a few hundred KB.
KEEP_DAYS = 400
#: More than this share of states with a different owner means the two snapshots are not
#: the same playthrough (research: GER 1940.5.7 vs 5.20 had 146 owner changes).
DIFFERENT_GAME_SHARE = 0.05

_MONTH_START = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
_DATE = re.compile(r"^\s*(\d{1,5})\.(\d{1,2})\.(\d{1,2})(?:\.(\d{1,2}))?\s*$")


class DifferentGame(ValueError):
    """The two snapshots disagree on too many state owners to be one playthrough."""


class NoMomentum(ValueError):
    """Fewer than two days kept: nothing to compare."""


def day_number(date: str) -> int:
    """Days since 0.1.1 for a HOI4 date (365-day years, as the game counts)."""
    m = _DATE.match(str(date))
    if not m:
        raise ValueError(f"not a HOI4 date: {date!r}")
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ValueError(f"not a HOI4 date: {date!r}")
    return year * 365 + _MONTH_START[month - 1] + day - 1


def day_key(date: str) -> str:
    """``1937.12.4.15`` -> ``1937.12.4`` (the ring keeps one snapshot per game day)."""
    m = _DATE.match(str(date))
    if not m:
        raise ValueError(f"not a HOI4 date: {date!r}")
    return f"{int(m.group(1))}.{int(m.group(2))}.{int(m.group(3))}"


def owner_change_share(old: Mapping[int, str], new: Mapping[int, str]) -> float:
    """Share of states (known to either side) whose owner differs."""
    keys = set(old) | set(new)
    if not keys:
        return 0.0
    return sum(1 for k in keys if old.get(k) != new.get(k)) / len(keys)


@dataclass
class Window:
    """Two snapshots ``days`` apart (or as close to that as the ring holds)."""

    old_date: str
    new_date: str
    days: int
    old_ctl: dict[int, str]
    new_ctl: dict[int, str]
    old_owners: dict[int, str]
    new_owners: dict[int, str]

    def changed(self) -> dict[int, tuple[str | None, str | None]]:
        """Province -> (old controller, new controller) for each province that changed."""
        keys = set(self.old_ctl) | set(self.new_ctl)
        return {p: (self.old_ctl.get(p), self.new_ctl.get(p)) for p in sorted(keys)
                if self.old_ctl.get(p) != self.new_ctl.get(p)}


def _diff(old: Mapping[int, str], new: Mapping[int, str]) -> list[list]:
    """[[id, tag-or-null], ...] turning ``old`` into ``new``."""
    out: list[list] = []
    for k in sorted(set(old) | set(new)):
        if old.get(k) != new.get(k):
            out.append([k, new.get(k)])
    return out


def _apply(base: dict[int, str], diff: list[list]) -> dict[int, str]:
    out = dict(base)
    for k, v in diff:
        if v is None:
            out.pop(int(k), None)
        else:
            out[int(k)] = v
    return out


class Ring:
    """``Ring(run_dir).add(date, ctl)`` once per game day; ``.window(days)`` for momentum."""

    def __init__(self, run_dir: str | os.PathLike, keep_days: int = KEEP_DAYS):
        self.path = Path(run_dir) / RING_FILE
        self.keep_days = keep_days
        # (date key, ctl, owners), oldest first, reconstructed in memory
        self._days: list[tuple[str, dict[int, str], dict[int, str]]] = []
        self._load()

    # --- persistence ------------------------------------------------------------

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(zlib.decompress(self.path.read_bytes()).decode("utf-8"))
        except (OSError, ValueError, zlib.error):
            # a torn or foreign file: start over rather than refuse to run
            self._days = []
            return
        if data.get("version") != RING_VERSION:
            return
        ctl: dict[int, str] = {}
        owners: dict[int, str] = {}
        for entry in data.get("days", []):
            if "full" in entry:
                ctl = {int(k): v for k, v in entry["full"]}
                owners = {int(k): v for k, v in entry.get("owners_full", [])}
            else:
                ctl = _apply(ctl, entry.get("diff", []))
                owners = _apply(owners, entry.get("owners_diff", []))
            self._days.append((entry["date"], ctl, owners))

    def _save(self) -> None:
        days = []
        prev_ctl: dict[int, str] | None = None
        prev_own: dict[int, str] = {}
        for date, ctl, owners in self._days:
            if prev_ctl is None:
                days.append({"date": date, "full": sorted([k, v] for k, v in ctl.items()),
                             "owners_full": sorted([k, v] for k, v in owners.items())})
            else:
                days.append({"date": date, "diff": _diff(prev_ctl, ctl),
                             "owners_diff": _diff(prev_own, owners)})
            prev_ctl, prev_own = ctl, owners
        blob = zlib.compress(json.dumps({"version": RING_VERSION, "days": days},
                                        separators=(",", ":")).encode("utf-8"), 9)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".map_ring.", dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(blob)
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # --- API ------------------------------------------------------------------------

    def add(self, date: str, ctl_array: Mapping[int, str], owners: Mapping[int, str] | None = None) -> bool:
        """Keep ``ctl_array`` (province id -> controller tag) as the snapshot for ``date``'s day.

        A second add on the same day replaces that day. An add dated before the newest kept
        day means the game was reloaded to an earlier point: the later days are dropped.
        ``owners`` (state id -> owner tag) feeds the different-game refusal; when omitted the
        previous day's owners carry over. Returns True when the file changed."""
        key = day_key(date)
        n = day_number(key)
        ctl = {int(k): str(v) for k, v in ctl_array.items() if v}
        own = ({int(k): str(v) for k, v in owners.items() if v} if owners is not None
               else (dict(self._days[-1][2]) if self._days else {}))
        # a reload to an earlier date rewinds the timeline
        while self._days and day_number(self._days[-1][0]) > n:
            self._days.pop()
        if self._days and self._days[-1][0] == key:
            if self._days[-1][1] == ctl and self._days[-1][2] == own:
                return False
            self._days[-1] = (key, ctl, own)
        else:
            self._days.append((key, ctl, own))
        newest = day_number(self._days[-1][0])
        self._days = [d for d in self._days if newest - day_number(d[0]) <= self.keep_days]
        self._save()
        return True

    def dates(self) -> list[str]:
        return [d[0] for d in self._days]

    def latest(self) -> tuple[str, dict[int, str], dict[int, str]] | None:
        return self._days[-1] if self._days else None

    def window(self, days: int) -> Window:
        """The newest snapshot against the one ``days`` before it: the newest kept day at or
        before that, else the oldest kept day (so a young ring still answers, with the real
        span in ``Window.days``). Raises :class:`NoMomentum` with fewer than two days and
        :class:`DifferentGame` when more than 5% of states changed owner."""
        if len(self._days) < 2:
            raise NoMomentum("need two game days of snapshots, have "
                             f"{len(self._days)}: no momentum yet")
        new_date, new_ctl, new_own = self._days[-1]
        target = day_number(new_date) - max(1, int(days))
        older = [d for d in self._days[:-1] if day_number(d[0]) <= target]
        old_date, old_ctl, old_own = older[-1] if older else self._days[0]
        share = owner_change_share(old_own, new_own)
        if share > DIFFERENT_GAME_SHARE:
            raise DifferentGame(f"different game, no momentum: {share:.0%} of states changed owner "
                                f"between {old_date} and {new_date}")
        return Window(old_date, new_date, day_number(new_date) - day_number(old_date),
                      dict(old_ctl), dict(new_ctl), dict(old_own), dict(new_own))

    def size_bytes(self) -> int:
        return self.path.stat().st_size if self.path.is_file() else 0
