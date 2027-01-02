"""A fresh save when the LLM is about to decide on an old one (#1082, part of #1051).

Most of what a human sees on a screen the harness reads from the newest save, which the game
writes once a game month at most (its shortest autosave interval). This asks the game for a
save (``CAutosave`` through the command DLL; no key, no menu) when a decision is due and the
newest save is older than a game week.

The limits:

* **Off by default, in every game** (#1199): the setting ``fresh_save`` decides, with a person
  playing or not: ``off`` (never), ``on_demand`` (at the start of a planning turn, when the
  newest save is more than ``WEEK_DAYS`` game days behind) or ``weekly`` (also on a new game day
  once the save is a week old). Until #1199 nobody-playing games were ``on_demand`` whatever the
  setting said, but no save was ever asked for (the responder's call failed every time). The
  default stays off until the rig has measured what a save costs (P6): every save the game
  writes is read by every responder, the largest slowdown of the V1-B game.
* **One save per session per ``WEEK_DAYS`` game days**, whoever asks: the responders of a game
  share one file next to its pid file (``shared``) and decide under one lock, so two LLM
  countries never both ask in the same week. None is asked for while the newest save in the
  folder, whatever wrote it (the game's own autosave, another harness save), is a week old or
  less, nor while the last one is still being written or read (``reading()``).
* ``CAutosave`` writes ``autosave.hoi4``, a person's own autosave: through ``save_guard`` it is
  copied aside first and put back, byte for byte, once the harness has taken its copy
  (``KEEP_NAME``, one file, reused), unless the game wrote another autosave in between.
* **One more, whatever the setting** (``first``, #1206): the country numbers of a mod with its own
  country tags come from a save this game process wrote (country_index.py). When there is none,
  one is asked for per game process, by whichever responder gets there first.
* Every save asked for is logged with the country and the game date (``fresh save: GER asked
  ...``), so a soak shows how many it adds.

A save freezes the game for a moment (rig measurement: scripts/measure_save_freeze.py).
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import lockfile
from .save_guard import KEEP_NAME

MODES = ("off", "on_demand", "weekly")
WEEK_DAYS = 7
WAIT_S = 90.0
#: Seconds a responder waits for the session's decision lock before it lets this turn go by.
DECIDE_WAIT_S = 2.0
#: Next to the pid file: the start time of the game process whose first save was asked for (#1206).
FIRST_NAME = "first_save.started"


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


def is_temp(path: Path) -> bool:
    """A save the game is still writing (``<name>_temp.hoi4``, renamed when it is done)."""
    return Path(path).stem.lower().endswith("_temp")


def newest_save(folder: Path) -> Path | None:
    """The newest finished ``.hoi4`` in ``folder`` by the time it was written, or None. Never
    ``<name>_temp.hoi4``, the save the game is writing now: a reader holding it when the game
    renames it made the rename fail (errno 13, #1467)."""
    found = []
    try:
        for path in Path(folder).glob("*.hoi4"):
            if is_temp(path):
                continue
            try:
                found.append((path.stat().st_mtime_ns, path))
            except OSError:
                continue                  # replaced this instant
    except OSError:
        return None
    return max(found)[1] if found else None


def file_date(path: Path | None) -> str:
    """The in-game date in a text save's header, ``YYYY-MM-DD``; "" when it has none."""
    import re

    if path is None:
        return ""
    from .shared_read import read_shared

    try:
        head = read_shared(Path(path), 4096).decode("utf-8", errors="replace")   # #1467
    except OSError:
        return ""
    m = re.search(r'(?m)^date="(\d{4})\.(\d{1,2})\.(\d{1,2})', head)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else ""


def read_newer(folder: Path, since: str, today: str, born: float) -> str:
    """The text of the newest save in ``folder`` when it is later than the day ``since``, not later
    than ``today`` and written after ``born`` (epoch seconds); else ''."""
    from . import game_calendar
    from .adapters.savegame import loose_text
    from .prodcmd import whole

    path = newest_save(folder)
    try:
        if path is None or path.stat().st_mtime < born:
            return ""
        date = file_date(path)
        if not date or date <= since[:10] or (game_calendar.parse(today) and date > today[:10]):
            return ""
        # shared: never in the way of the game removing or renaming it (#1467); and the text
        # every reader of this save in the process shares (#1553)
        text = loose_text(path)
    except OSError:
        return ""
    return text if text.startswith("HOI4txt") and whole(text) else ""


class FreshSave:
    """One country's fresh-save asker. ``post()`` asks the game for an autosave (raises or
    returns False when it could not); ``reading()`` is True while a save is being read."""

    def __init__(self, autosave: Path, *, post: Callable[[], object], mode: str = "off",
                 person: bool = False, keep_dir: Path | None = None, tag: str = "",
                 reading: Callable[[], bool] | None = None, log: Callable[[str], None] | None = None,
                 shared: Path | None = None,
                 wait_s: float = WAIT_S, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if mode not in MODES:
            raise ValueError(f"fresh_save is one of {', '.join(MODES)}, not {mode!r}")
        self.autosave = Path(autosave)
        self.post, self.mode, self.person = post, mode, bool(person)
        self.tag = tag.upper()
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
        """The setting, with a person playing or not (#1199: off by default in every game)."""
        return self.mode

    def newest_date(self) -> str:
        """The game date of the newest save in the autosave's folder ("" when none can be read)."""
        return file_date(newest_save(self.autosave.parent))

    def due(self, save_date: str, game_date: str, *, demand: bool) -> str:
        """Why no save is asked for now, or "" when one is due."""
        mode = self.effective
        if mode == "off":
            return "the fresh_save setting is off"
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
            if self.due(save_date, game_date, demand=demand):
                return False                      # the cheap answer, before the session's lock
            held = (lockfile.acquire(Path(str(self.shared) + ".lock"), DECIDE_WAIT_S)
                    if self.shared is not None else None)
            if self.shared is not None and held is None:
                return False                      # another responder is deciding: it may ask
            try:
                # again under the session's lock: another country may have asked meanwhile
                why = self.due(save_date, game_date, demand=demand)
                if why:
                    return False
                self.busy, self.asked_on = True, game_date[:10]
                self._share(game_date[:10])
            finally:
                if held is not None:
                    held.release()
        age = _days(save_date, game_date)
        self._log(f"fresh save: {self.tag or 'a responder'} asked for a save on {game_date[:10]} "
                  f"({'on demand' if demand else 'weekly'}; the newest save is "
                  + (f"{age} game days old)" if age is not None else "of no readable date)"))
        if wait:
            self._run()
        else:
            threading.Thread(target=self._run, name="fresh-save", daemon=True).start()
        return True

    def first(self, started: float, date: str = "") -> bool:
        """Ask for the one save of the game process that began at ``started``, whatever the setting
        says, and wait until it is written. True when this call asked and the game took it. False:
        another responder of the session has asked (its save is on the way), or the game took none
        (a menu, a loading screen): that ask does not count, and the caller may try again."""
        if self.shared is None:
            return False
        claim, mine = self.shared.with_name(FIRST_NAME), f"{started:.3f}"
        with self._lock:
            held = lockfile.acquire(Path(str(self.shared) + ".lock"), DECIDE_WAIT_S)
            if held is None:
                return False
            try:
                if self.busy or self.first_asked(started):
                    return False
                claim.write_text(mine, encoding="utf-8")
                self.busy = True
                if date:                          # it is this week's save as well
                    self.asked_on = date[:10]
                    self._share(date[:10])
            except OSError:
                return False
            finally:
                held.release()
        who, took = self.tag or "a responder", False
        self._log(f"fresh save: {who} asked for this game's first save (the country numbers of a "
                  "mod with its own country tags are read from it)")
        try:
            saved = self._guarded()
            took = bool(saved.ack)
            self._log(f"fresh save: {who}'s first save " + (f"written ({saved.path.name})" if saved.path
                                                            else f"not written ({saved.why or 'late'})"))
        except Exception as exc:  # noqa: BLE001 - tried again by the caller
            self._log(f"fresh save: {who}'s first save: {type(exc).__name__}: {exc}")
        finally:
            if not took:
                claim.unlink(missing_ok=True)
            self.busy = False
        return took

    def first_asked(self, started: float) -> bool:
        """Whether a responder of the session has asked for that process's first save."""
        try:
            return (self.shared.with_name(FIRST_NAME).read_text(encoding="utf-8")
                    == f"{started:.3f}") if self.shared else False
        except OSError:
            return False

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
            self._log(f"fresh save: {self.tag or 'a responder'}'s save "
                      + (f"written ({got.name})" if got else "not written"))
        except Exception as exc:  # noqa: BLE001 - a save that did not come leaves the old one
            self._log(f"fresh save: {self.tag or 'a responder'}'s save: {type(exc).__name__}: {exc}")
        finally:
            self.busy = False

    def request(self) -> Path | None:
        """Ask for the save and wait until it is whole, through the one path of every harness save
        (save_guard, #1090): with a person, the harness's copy is kept in ``keep`` and the person's
        autosave is put back. The path of the fresh save, or None."""
        return self._guarded().path

    def _guarded(self):
        from . import save_guard

        return save_guard.guarded(lambda: self.post(), autosave=self.autosave, person=self.person,
                                  keep=self.keep, wait_s=self.wait_s, clock=self._clock,
                                  sleep=self._sleep,
                                  why=f"{self.tag or 'a responder'}'s fresh save before a decision")
