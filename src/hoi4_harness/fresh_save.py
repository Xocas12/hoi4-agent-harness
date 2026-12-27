"""A fresh save when the LLM is about to decide on an old one (#1082, part of #1051).

Most of what a human sees on a screen the harness reads from the newest save, which the game
writes once a game month at most (its shortest autosave interval). This asks the game for a
save (``CAutosave`` through the command DLL; no key, no menu) when a decision is due and the
newest save is older than a game week.

The limits (the coordinator's ruling, 2026-12-28):

* **Nobody playing** (every country is the game's AI or an LLM): asked on demand, at the start
  of a planning turn, when the newest save is more than ``WEEK_DAYS`` game days behind.
* **A person playing**: the setting ``fresh_save`` decides: ``off`` (the default: never),
  ``on_demand`` (as above) or ``weekly`` (also on a new game day once the save is a week old).
  ``CAutosave`` writes ``autosave.hoi4``, the person's own autosave: it is copied aside first and
  put back, byte for byte, once the harness has taken its copy (``KEEP_NAME``, one file, reused),
  unless the game wrote another autosave in between, which then stays.
* At most one save per ``WEEK_DAYS`` game days, and never while the last one is still being
  written or read (``reading()``).

A save freezes the game for a moment (rig measurement: scripts/measure_save_freeze.py).
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

MODES = ("off", "on_demand", "weekly")
WEEK_DAYS = 7
KEEP_NAME = "llmb_fresh.hoi4"
WAIT_S = 90.0


def _days(a: str, b: str) -> int | None:
    """b - a in game days, None when either is not a date (no leap years: the game's calendar)."""
    from .decisions import days_between

    try:
        for d in (a, b):
            [int(x) for x in d[:10].split("-")]
    except (ValueError, AttributeError):
        return None
    if not a or not b:
        return None
    return days_between(a[:10], b[:10])


def _stamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def file_date(path: Path | None) -> str:
    """The in-game date in a text save's header, ``YYYY-MM-DD``; "" when it has none."""
    import re

    if path is None:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except OSError:
        return ""
    m = re.search(r'(?m)^date="(\d{4})\.(\d{1,2})\.(\d{1,2})', head)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


class FreshSave:
    """One country's fresh-save asker. ``post()`` asks the game for an autosave (raises or
    returns False when it could not); ``reading()`` is True while a save is being read."""

    def __init__(self, autosave: Path, *, post: Callable[[], object], mode: str = "off",
                 person: bool = False, keep_dir: Path | None = None,
                 reading: Callable[[], bool] | None = None, log: Callable[[str], None] | None = None,
                 shared: Path | None = None,
                 wait_s: float = WAIT_S, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if mode not in MODES:
            raise ValueError(f"fresh_save is one of {', '.join(MODES)}, not {mode!r}")
        self.autosave = Path(autosave)
        self.post, self.mode, self.person = post, mode, bool(person)
        self.keep = Path(keep_dir or self.autosave.parent) / KEEP_NAME
        self.reading = reading or (lambda: False)
        self._log = log or (lambda text: None)
        self.wait_s, self._clock, self._sleep = wait_s, clock, sleep
        #: A file every responder of the game shares (next to its pid file): one save a week for
        #: the game, not one per LLM country.
        self.shared = Path(shared) if shared else None
        self.asked_on = ""            # the game date of the last save asked for
        self.busy = False
        self._lock = threading.Lock()

    # --- when ----------------------------------------------------------------------------------

    @property
    def effective(self) -> str:
        """``on_demand`` when nobody plays; the setting when a person does."""
        return self.mode if self.person else "on_demand"

    def due(self, save_date: str, game_date: str, *, demand: bool) -> str:
        """Why no save is asked for now, or "" when one is due."""
        mode = self.effective
        if mode == "off":
            return "the fresh_save setting is off while a person plays"
        if not demand and mode != "weekly":
            return "on demand only: no decision is due"
        if self.busy:
            return "the last save asked for is still being written"
        if self.reading():
            return "the last save is still being read"
        age = _days(save_date, game_date)
        if age is not None and age <= WEEK_DAYS:
            return f"the newest save is {age} game days old"
        since = _days(max(self.asked_on, self._shared_date()), game_date)
        if since is not None and since < WEEK_DAYS:
            return f"a save was asked for {since} game days ago"
        return ""

    def maybe(self, save_date: str, game_date: str, *, demand: bool, wait: bool = False) -> bool:
        """Ask for a save if one is due (on a thread unless ``wait``). True when one was started."""
        with self._lock:
            why = self.due(save_date, game_date, demand=demand)
            if why:
                return False
            self.busy, self.asked_on = True, game_date[:10]
            self._share(game_date[:10])
        if wait:
            self._run()
        else:
            threading.Thread(target=self._run, name="fresh-save", daemon=True).start()
        return True

    def _shared_date(self) -> str:
        if self.shared is None:
            return ""
        try:
            return self.shared.read_text(encoding="utf-8").strip()[:10]
        except OSError:
            return ""

    def _share(self, date: str) -> None:
        if self.shared is None:
            return
        try:
            tmp = self.shared.with_suffix(".tmp")
            tmp.write_text(date, encoding="utf-8")
            os.replace(tmp, self.shared)
        except OSError:
            pass

    # --- how -----------------------------------------------------------------------------------

    def _run(self) -> None:
        try:
            got = self.request()
            self._log(f"fresh save: {'written' if got else 'not written'}")
        except Exception as exc:  # noqa: BLE001 - a save that did not come leaves the old one
            self._log(f"fresh save: {type(exc).__name__}: {exc}")
        finally:
            self.busy = False

    def request(self) -> Path | None:
        """Ask for the save and wait until it is whole. With a person, the harness's copy is kept
        in ``keep`` and the person's autosave is put back. The path of the fresh save, or None."""
        held = None
        before = _stamp(self.autosave)
        if self.person and before is not None:
            held = self.keep.with_suffix(".held")
            shutil.copyfile(self.autosave, held)
        try:
            if self.post() is False:
                return None
            end, last = self._clock() + self.wait_s, None
            while self._clock() < end:
                self._sleep(0.5)
                now = _stamp(self.autosave)
                # written and no longer growing: the same stamp twice, half a second apart
                if now is not None and now != before and now == last:
                    break
                last = now
            else:
                return None
            if not self.person:
                return self.autosave
            ours = _stamp(self.autosave)
            tmp = self.keep.with_suffix(".tmp")
            shutil.copyfile(self.autosave, tmp)
            os.replace(tmp, self.keep)
            # Put the person's autosave back, unless the game wrote another meanwhile.
            if held is not None and _stamp(self.autosave) == ours:
                back = self.autosave.with_suffix(".llmb-back")
                shutil.copyfile(held, back)
                os.replace(back, self.autosave)
                # its own time back too: the harness's copy stays the newest save on disk, and the
                # load list shows the person's autosave as it was
                os.utime(self.autosave, ns=(before[0], before[0]))
            return self.keep
        finally:
            if held is not None:
                try:
                    held.unlink()
                except OSError:
                    pass
