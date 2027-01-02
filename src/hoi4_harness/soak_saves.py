"""Snapshots of a soak's autosave, kept gzipped with the run for ``soak grade`` (#1283).

The game writes ``autosave.hoi4`` monthly by itself, so nothing is asked of it. A copy is taken
only once the file's size and time have stood still for one poll, and counts only if the copy
reads to its end. A failed copy is tried again and counted, never skipped in silence.
"""

from __future__ import annotations

import gzip
import os
import re
import shutil
from pathlib import Path

from hoi4_harness.game_calendar import day_number, days_between, iso
from hoi4_harness.shared_read import read_shared

FOLDER = "saves"
EVERY_DAYS = 30
#: About what one gzipped vanilla save takes (11 MB of 91 MB, V1-B).
SAVE_GB = 0.012
_DATE = re.compile(rb'(?m)^date="?(\d+)\.(\d+)\.(\d+)')


def whole(data: bytes) -> bool:
    """A text save that reads to its end: its blocks all close."""
    return data.startswith(b"HOI4txt") and data.count(b"{") == data.count(b"}")


def room(folder: Path, start: str, end: str, every_days: int, floor_gb: float,
         free: int | None = None) -> str | None:
    """Why the disk cannot hold the run's snapshots, or None."""
    if not every_days:
        return None
    try:
        days = days_between(start, end)
    except ValueError:
        return None
    need = max(days, 0) / every_days * SAVE_GB + floor_gb
    if free is None:
        free = shutil.disk_usage(folder).free
    if free / 2**30 >= need or free / 2**30 < floor_gb:
        return None  # under the floor already: the run's own floor check ends it, saved
    return f"{free / 2**30:.1f} GB free; the run's save snapshots need {need:.1f} GB with the floor"


class Snapshots:
    def __init__(self, autosave: Path, run_dir: Path, every_days: int = EVERY_DAYS):
        self.autosave, self.folder, self.every = Path(autosave), Path(run_dir) / FOLDER, every_days
        self.kept = self.failed = 0
        self.error = ""
        self._seen: tuple | None = None
        self._done: tuple | None = None
        self._last: int | None = None
        for path in sorted(self.folder.glob("*.hoi4.gz")):
            self._last = day_number(path.name.split(".")[0])
            self.kept += 1
        self._done = self._stamp()  # the file standing there before the run is not this run's

    def _stamp(self) -> tuple | None:
        try:
            st = self.autosave.stat()
        except OSError:
            return None
        return st.st_size, st.st_mtime_ns

    def tick(self) -> None:
        """One poll. Never raises."""
        if not self.every:
            return
        stamp = self._stamp()
        still, self._seen = stamp == self._seen, stamp
        if stamp is None or not still or stamp == self._done:
            return
        try:
            data = read_shared(self.autosave)    # never in the game's way (#1554)
            if self._stamp() != stamp or len(data) != stamp[0] or not whole(data):
                raise ValueError("the copy does not read to its end")
            found = _DATE.search(data[:4000])
            if not found:
                raise ValueError("no date in the save's header")
            name = iso(*(int(x) for x in found.groups()))
            when = day_number(name)
            if self._last is None or when < self._last or when - self._last >= self.every:
                self.folder.mkdir(parents=True, exist_ok=True)
                target = self.folder / f"{name}.hoi4.gz"
                part = target.with_suffix(".part")
                part.write_bytes(gzip.compress(data, 1))
                if gzip.decompress(part.read_bytes()) != data:
                    raise ValueError("the written snapshot reads back differently")
                os.replace(part, target)
                self._last = when
                self.kept += 1
            self._done = stamp
        except (OSError, ValueError, EOFError) as exc:
            self.failed += 1
            self.error = f"{type(exc).__name__}: {exc}"

    def state(self) -> dict:
        return {"kept": self.kept, "failed_copies": self.failed, "last_error": self.error}
