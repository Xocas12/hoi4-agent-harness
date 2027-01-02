"""One save pass at a time among a session's responders (#1173).

Every responder of a play-ai session reads each new save: two parses in its save worker, the
world tree's rebuild, the screens. The game writes one file, every responder's watch finds it
within the same poll, and all of them read it at once. In the V1-B soak (four countries) a save
pass took 47 to 78 s per responder, on every core the PC has, with the game beside them on one.

A turn is a lock on a file in the session's folder, taken through the operating system
(oslock.py: ``msvcrt.locking`` on Windows, ``fcntl.flock`` elsewhere). It is one process's at a
time whatever the others do, and it is free the moment its holder's process ends, however it
ends: there is no stale file to judge and nothing to clean up. The holder writes who it is and when
it took the turn at the head of the file, for the waiters' log lines. A responder that is
about to read a save takes the turn, reads, and gives it back. While it is another's it waits,
in its save watch's thread, where nothing else of the responder waits for it: the tick, the
chat and the looks go on with the picture held.

A holder that gives the turn back clears its line before it lets the lock go, and nothing else
clears it. So a line still there under a free lock is a turn that was never given back: its
process was killed, or ended some other way inside its pass. The take that finds one is a
takeover and says so (#1272). What the system answers when it is asked about that process only
picks the words: ``its process is gone`` when it says so, ``the turn was not given back`` when
the process's number still answers. It answers for a process that is dead and not collected
yet, and for a number that is another process's by now, so a take that took a yes for a
hand-over called a kill "after FRA". Nothing but those words depends on which it was: a
responder reads the save itself in either case, and takes nothing over from the one before.

The turn is a courtesy between processes that would all read anyway, so every wait ends:

* the holder's process is gone: the system has let its lock go, and a waiter has the turn at
  its next look (``POLL_S``), long before the bound;
* the waiter has waited ``WAIT_S`` (``HOI4_SAVE_TURN_WAIT`` seconds): it reads without the
  turn, beside the holder, and says so;
* the holder has had the turn for longer than ``HOLD_S``: it is stuck, or far too slow to wait
  for. Nobody waits for it from then on: every responder reads when it sees the save, as all
  of them did before there were turns, until the holder lets go.

``HOI4_SAVE_TURN_WAIT=0`` turns the turns off: every responder reads when it sees the save.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from .oslock import open_file as _open
from .oslock import try_lock as _lock
from .oslock import unlock as _unlock

#: The turn's file, in the session's folder (beside pids.json). It stays there: the lock on it
#: comes and goes, the file does not.
FILE = "save_turn.lock"
#: Seconds a responder waits for its turn before it reads anyway; 0 (or less) for no turns.
WAIT_ENV = "HOI4_SAVE_TURN_WAIT"
WAIT_S = 60.0
#: A holder that has had the turn this long is not waited for: no save pass is worth it.
HOLD_S = 120.0
#: How often a waiter looks again.
POLL_S = 0.25
#: The holder's line is this many bytes, written in place: ``<pid> <TAG> <when>``, padded.
LINE = 64
#: #1572: with nobody playing and this many logical processors, the responders take no turns
#: unless ``HOI4_SAVE_TURN_WAIT`` is set (cli._save_turn). One save for all of them every 41 s
#: leaves no room for a line: four passes one after the other are longer than that, so each
#: country built from one save in four and its sections were 17 game days behind. Measured on
#: 16 processors (8 cores, a 88 MB save of late 1943): four countries parsing at the same moment
#: are all done in 6.1 to 6.5 s, where the last of four in turn is done after 16.5 s; each
#: parse costs half as much CPU again (24 to 26 s in all against 16), and the four children
#: hold 2.4 GB together at their peak, a quarter of that each in turn. So it is done only where
#: ``AT_ONCE_FREE_MB`` of memory are free when the responder starts, the game already loaded;
#: where the system does not say how much is free, the turns stay.
AT_ONCE_CPUS = 16
AT_ONCE_FREE_MB = 8192


def at_once(cpus: int | None = None, free_mb: int | None = None) -> bool:
    """Whether this PC has the processors and the free memory for every responder to read a
    new save at once (``free_mb``: what is free now, start_warmup.free_mb when not given)."""
    if (cpus if cpus is not None else os.cpu_count() or 1) < AT_ONCE_CPUS:
        return False
    if free_mb is None:
        from .start_warmup import free_mb as free_now

        free_mb = free_now()
    return free_mb is not None and free_mb >= AT_ONCE_FREE_MB


def wait_s() -> float:
    """The longest wait for a turn, in seconds (``WAIT_ENV``, else ``WAIT_S``); 0 for no turns."""
    raw = (os.environ.get(WAIT_ENV) or "").strip()
    if not raw:
        return WAIT_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        return WAIT_S


class Holder(NamedTuple):
    """The line at the head of the turn's file: who has the turn, and since when."""
    pid: int
    tag: str
    since: float


@dataclass
class Taken:
    """How one ask for the turn ended."""

    #: The turn is this process's until ``Turn.give``.
    held: bool = False
    #: Seconds from the ask to its answer.
    waited: float = 0.0
    #: In a few words, for the log: ``free``; ``after FRA`` (FRA gave the turn back); ``took
    #: over from FRA (its process is gone)`` and ``took over from FRA (the turn was not given
    #: back)`` (FRA's line was still on the turn); ``went ahead: FRA still held the turn after
    #: 60 s``; ``off``.
    how: str = "free"
    #: A word of this take's own: ``give`` lets go only of the take it is given.
    mine: str = ""


# -- the holder's line (the lock itself is oslock's) ----------------------------------------------
#
# The line is at the file's head and the locked byte is ``oslock.LOCK_AT``, far past it: on
# Windows nobody else can read a locked byte, and the line is read while the turn is held.


def _write(fd: int, text: str) -> None:
    """The holder's line, in place ('' clears it)."""
    raw = text.encode("ascii", "replace")[:LINE - 1]
    os.lseek(fd, 0, os.SEEK_SET)
    os.write(fd, raw.ljust(LINE - 1) + b"\n")


def _read(fd: int) -> Holder | None:
    """The holder's line as it is now; None when it is blank or cannot be read."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        words = os.read(fd, LINE).decode("ascii", "replace").split()
        return Holder(int(words[0]), words[1], float(words[2]))
    except (OSError, ValueError, IndexError):
        return None


def holder(path: Path) -> Holder | None:
    """Who the file at ``path`` names as the turn's holder now; None for nobody, or no file."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    try:
        return _read(fd)
    finally:
        os.close(fd)


def whose(path: Path, *, alive: Callable[[int], bool] | None = None) -> str:
    """Whose turn the file at ``path`` says it is now, in a word or two for a line of the log:
    ``nobody's``, ``its own`` (this process's), ``FRA's``. It is read without the lock, so it
    is what the line says and no more. But a line whose process is gone is nobody's turn (it
    was never given back, and the next take says so), and this says whose line that is rather
    than call the turn that country's (#1272)."""
    now = holder(path)
    if now is None:
        return "nobody's"
    if now.pid == os.getpid():
        return "its own"
    if alive is None:
        from .clock import _pid_alive

        alive = _pid_alive
    try:
        runs = bool(alive(now.pid))
    except Exception:  # noqa: BLE001 - not known: the line stands
        runs = True
    if not runs:
        return f"nobody's ({now.tag}'s process is gone and its line is still there)"
    return f"{now.tag}'s"


class Turn:
    """The save turn of one responder: ``take()`` before a save pass, ``give()`` after it.
    One thread uses it (the save watch's). Neither call raises."""

    def __init__(self, path: Path, tag: str, *, wait_s: float | None = None, hold_s: float = HOLD_S,
                 poll_s: float = POLL_S, log: Callable[[str], None] | None = None,
                 alive: Callable[[int], bool] | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 pid: int | None = None):
        self.path = Path(path)
        self.tag = "".join(ch for ch in (tag or "").upper() if ch.isalnum() or ch == "_")[:12] or "?"
        self.wait_s, self.hold_s, self.poll_s = wait_s, hold_s, poll_s
        self._log, self._alive, self._clock, self._sleep = log, alive, clock, sleep
        self.pid = os.getpid() if pid is None else int(pid)
        #: The last answer ``take`` gave.
        self.last: Taken | None = None
        #: Whether ``take`` is waiting behind another holder right now: it has looked, the turn
        #: was not free, and it has read whose line was on it. (It was set before that read
        #: once. A holder that gave the turn back in between was "another country" to the
        #: waiter, which a test that had waited for this flag did not expect: #1268.)
        self.waiting = False
        self._fd: int | None = None             # the handle the lock is on, while the turn is held
        self._mine = ""

    def _say(self, text: str) -> None:
        if self._log is None:
            return
        try:
            self._log(f"save turn {self.tag}: {text}")
        except Exception:  # noqa: BLE001 - a line that cannot be written costs nothing else
            pass

    def _runs(self, pid: int) -> bool:
        if self._alive is not None:
            return bool(self._alive(pid))
        from .clock import _pid_alive

        return _pid_alive(pid)

    def _gone(self, left: Holder) -> bool:
        """Whether the system says the process of a line left on the turn is gone. Its own
        number is not asked about, and a question that breaks is not a yes."""
        if left.pid == self.pid:
            return False
        try:
            return not self._runs(left.pid)
        except Exception:  # noqa: BLE001 - the turn is held by now: the words are all this picks
            return False

    # -- taking and giving -----------------------------------------------------------------------

    def take(self, stop=None) -> Taken:
        """Wait for the turn and take it. ``held`` is False when the save is to be read without
        it: the turns are off, the wait reached its bound, the holder has had the turn for too
        long to be waited for, ``stop`` (a threading.Event) was set, or the file cannot be
        opened or locked at all."""
        began = self._clock()
        try:
            out = self._take(stop, began)
        except Exception as exc:  # noqa: BLE001 - without a turn the save is read as it always was
            out = Taken(False, self._clock() - began, f"no turn ({type(exc).__name__}: {exc})"[:200])
            self._say(out.how)
        finally:
            self.waiting = False
        self.last = out
        return out

    def _take(self, stop, began: float) -> Taken:
        bound = self.wait_s if self.wait_s is not None else wait_s()
        if bound <= 0:
            return Taken(False, 0.0, "off")
        self._release()                         # a turn this object never gave back goes first
        fd = _open(self.path)
        try:
            behind, seen, looks = "", None, 0
            while True:
                if _lock(fd):
                    left = _read(fd)            # a line still there: its writer never gave the turn back
                    waited = self._clock() - began
                    self._mine = os.urandom(8).hex()
                    try:
                        _write(fd, f"{self.pid} {self.tag} {time.time():.3f}")
                    except OSError:
                        pass                    # held all the same; the waiters' lines name nobody
                    self._fd, fd = fd, None
                    if left is not None:
                        # A give clears the line before it unlocks and a killed process cannot,
                        # so the line itself says the turn was never given back. Whether its
                        # process still runs only picks the words: the system says yes for one
                        # that is dead and not collected yet, and for a number that is another
                        # process's by now, and neither of those handed the turn over.
                        how = (f"took over from {left.tag} "
                               + ("(its process is gone)" if self._gone(left)
                                  else "(the turn was not given back)"))
                        self._say(f"{how}; waited {waited:.1f} s")
                    else:
                        how = (f"after {behind}" if behind else "free" if not looks
                               else "after another country")
                    return Taken(True, waited, how, self._mine)
                looks += 1
                now = _read(fd)
                if now is not None:
                    behind = now.tag
                self.waiting = True             # it has looked, and read whose line is on the turn
                waited = self._clock() - began
                if now is not None and now == seen and time.time() - now.since > self.hold_s:
                    # the same holder at two looks, and for too long: nobody waits for it
                    how = (f"went ahead: {now.tag} has had the turn for "
                           f"{time.time() - now.since:.0f} s")
                    self._say(how + "; this save is read beside it")
                    return Taken(False, waited, how)
                seen = now
                if waited >= bound:
                    how = (f"went ahead: {behind or 'another country'} still held the turn "
                           f"after {waited:.0f} s")
                    self._say(how + "; this save is read beside it")
                    return Taken(False, waited, how)
                if stop is not None:
                    if stop.wait(self.poll_s):
                        return Taken(False, self._clock() - began, "stopped")
                else:
                    self._sleep(self.poll_s)
        finally:
            if fd is not None:
                os.close(fd)

    def give(self, taken: Taken | None = None) -> bool:
        """Let the turn go when ``taken`` (default: the last take) still holds it. True when
        this object holds no turn after the call."""
        taken = taken if taken is not None else self.last
        if taken is None or not taken.held:
            return True
        taken.held = False
        if taken.mine != self._mine:
            return True                         # an earlier take's: it went when the next one began
        return self._release()

    def _release(self) -> bool:
        fd, self._fd, self._mine = self._fd, None, ""
        if fd is None:
            return True
        try:
            _write(fd, "")                      # nobody's now: the mark of a turn that was given back
        except OSError as exc:
            # the next holder finds the line and calls its take a takeover: this log says why
            self._say(f"its line could not be cleared as it gave the turn back ({type(exc).__name__})")
        try:
            _unlock(fd)
        except OSError:
            pass                                # closing the handle lets the lock go as well
        try:
            os.close(fd)
        except OSError:
            self._say("the handle of its turn could not be closed")
            return False
        return True
