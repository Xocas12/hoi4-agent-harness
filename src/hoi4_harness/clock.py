"""The game clock through the command channel: pause, resume, speed, and a hold while the LLM decides (#481).

In rehearsal 8 a planning cycle, from its trigger to its orders being applied, took 30 to 247
game days: the model thought for 22 to 321 s per turn and the game ran the whole time, so every
plan was for a world one to three months gone. Here the harness holds the clock for that time.

The rule that comes first: **the clock is only touched when no person owns it.** A person who is
playing sets the speed and pauses; the harness then never does, and the model is not offered the
tool. ``owner_for`` is how play-ai decides: a session with a person is theirs unless it was
started with ``--clock harness`` (a rehearsal or an unattended run, said so by whoever started
it); a ``--no-person`` session is the harness's.

Three commands carry it, each the object the game's own UI posts, through llmb_cmd.dll
(``cmdchannel``; nothing is typed or clicked):

* ``CPauseGame(user, 0, 1)``: pause. Its third argument is the command's own "only pause" field:
  Execute does nothing when the game is already paused.
* ``CPauseGame(user, 0, 0)`` posted only-if-paused: resume. The command is a toggle, so the DLL
  checks the pause state on the render thread at the moment it posts.
* ``CSetGameSpeedCommand(speed)``, 0 (slowest) to 4; people count 1 to 5.

:class:`Clock` is those three plus ``state()``. :class:`ClockHold` is the hold: pause when a
decision starts, run at the slowest speed while its orders are applied (the mod route's orders are
read by the game on its hourly tick, so they need the game to run), and put the speed back when
it ends. Several LLM countries each run their own process, so the hold is counted across
processes in a small folder next to the session's pid file: the game resumes when the last
decision ends, and a game that was already paused when a hold began (the game's own pause, at
load or in a menu) is left paused.

Where the pause lands (rehearsal 9, 12-25). The game ran 12 to 22 game hours a second at speed 5
there, and a hold began with four round trips to the DLL (two state reads, the post, the read that
confirms it), each of which waits for a frame: from the trigger being seen to the game standing
took 714 ms at the median and 2.6 s at the 90th percentile, 10 and 40 game hours. So the pause is
now the first thing a hold does, one post whose ack carries the clock as it was
(``Clock.pause_now``), and it is posted from the trigger itself: ``begin(why, early=True)`` is
called by whatever first sees the reason for a decision (the fast path's wake, the desk's
question), and the decision's own ``begin`` then takes that hold over. A trigger seen while an
earlier decision's orders are still going out cannot stop the clock there, because those orders
need it; the hold is then carried: ``end`` pauses again instead of letting the game run at its
old speed until the queued decision starts.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import sys
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import cmdchannel, lockfile

HARNESS, PLAYER = "harness", "player"
OWNERS = (HARNESS, PLAYER)
#: People count speeds 1 to 5; the command takes 0 to 4.
SPEEDS = (1, 2, 3, 4, 5)
PAUSE, SLOW = "pause", "slow"
MODES = (PAUSE, SLOW)
#: A hold longer than this is let go by its own watchdog: a stuck call must not freeze the game.
MAX_HOLD_S = 900.0
#: An early hold (``begin(early=True)``) that no decision took over within this is let go.
EARLY_S = 60.0
#: How long a "the clock can be used" answer stands for the one post that follows it.
CHECK_GOOD_S = 0.1
#: How long a pause whose ack was late is waited for before the game is asked whether it ever
#: took it (``ClockHold._settled``).
PENDING_S = 10.0
#: The interpreter's thread switch interval in a responder's process (#481, #1522). A thread
#: that comes back from a file read waits for the interpreter behind every thread that computes,
#: and on Windows that wait is counted in whole milliseconds of the system timer:
#:   - at the default (5 ms) it ends on the timer's 15.6 ms tick: a 2 KB file read took 94 ms
#:     beside one computing thread and 260 ms beside three (#481 saw 140 to 250 ms);
#:   - under 1 ms it is a wait of 0, so every waiting thread spins through the kernel. At
#:     0.5 ms, the setting from #481 until #1522, three computing threads did a tenth of their
#:     work on three cores, and a responder burnt 3 to 4.5 cores in a live game;
#:   - at 1 ms, with the 1 ms timer asked for (``fine_timer``), that read takes 9 ms and 36 ms
#:     and nothing spins.
SWITCH_S = 0.001
#: The interval while a hold is being placed or lifted (``placing``): for those milliseconds
#: the spin is worth it. A hold's begin makes about fifteen file reads and writes before its
#: post; beside two computing threads it took 12 ms at this interval, 96 ms at SWITCH_S and
#: 879 ms at the default (measured offline, #1522).
PLACING_S = 0.0005
#: The longest one block keeps PLACING_S (#1522). Placing or lifting a hold takes milliseconds,
#: but the same call also waits for a late ack (PENDING_S) and tries a refused release again
#: (39 s in the war run's repeat): past this the block goes back to the interval from before,
#: so the spin is not back for those seconds, which come when the PC is overloaded.
PLACING_MAX_S = 0.5
#: A 1 ms wait that takes longer than this here is ending on the system's 15.6 ms tick: the
#: fine timer is not in force (``timed_wait_ms``).
FINE_MS = 5.0
PAUSE_COMMAND, SPEED_COMMAND, SAVE_COMMAND = "CPauseGame", "CSetGameSpeedCommand", "CAutosave"
NOT_OURS = "a person owns the game clock: the harness does not pause it or change its speed"


#: The older switch for "the clock is mine" (config.clock_owner): ``player`` here wins over the
#: session's default, never over an explicit ``--clock``.
OWNER_ENV = "HOI4_CLOCK_OWNER"


_timer_asked: bool | None = None


def fine_timer() -> bool:
    """Ask Windows for a 1 ms timer for this process, once (winmm ``timeBeginPeriod``; the
    request ends with the process). Without it a 1 ms wait ends on the 15.6 ms tick like any
    other. False where there is nothing to ask (not Windows) or the call failed. Whether the
    request is honoured is Windows' to say (it may ignore a process it throttles):
    ``timed_wait_ms`` reads it back."""
    global _timer_asked
    if _timer_asked is None:
        ok = False
        if sys.platform == "win32":
            try:
                import ctypes

                ok = ctypes.WinDLL("winmm").timeBeginPeriod(1) == 0
            except (OSError, AttributeError):
                ok = False
        _timer_asked = ok
    return _timer_asked


def timed_wait_ms(rounds: int = 5) -> float:
    """What a 1 ms timed wait of the interpreter's own kind takes here, in milliseconds (the
    median of ``rounds``): 1 to 2 with a fine timer in force, about 15 on Windows without."""
    lock = threading.Lock()
    lock.acquire()
    took = []
    for _ in range(max(1, rounds)):
        at = time.perf_counter()
        lock.acquire(timeout=0.001)
        took.append(time.perf_counter() - at)
    return sorted(took)[len(took) // 2] * 1000.0


def quick_threads() -> float:
    """The thread switch interval of a responder's process: SWITCH_S (never lengthened), with
    Windows' 1 ms timer asked for. Returns the interval in force."""
    if sys.getswitchinterval() > SWITCH_S:
        sys.setswitchinterval(SWITCH_S)
    fine_timer()
    return sys.getswitchinterval()


def threads_line() -> str:
    """One line for the log: the interval in force and what a 1 ms wait really takes here."""
    took = timed_wait_ms()
    fine = took <= FINE_MS
    return (f"threads: switch interval {sys.getswitchinterval() * 1000:g} ms; a 1 ms wait takes "
            f"{took:.1f} ms here"
            + ("" if fine else " (the 1 ms timer is not in force: a thread that comes back from a "
                               "file read waits a tick of the system timer for the interpreter)"))


_PLACING_LOCK = threading.Lock()
_placing_inside = 0
_placing_before: float | None = None


class _Placing:
    """PLACING_S for the length of one block, and for PLACING_MAX_S at the most. Counted: two
    holds placed at the same time both get it, and the interval from before comes back when the
    last one is out, whatever ended the block, or has had its PLACING_MAX_S."""

    def __init__(self) -> None:
        self._counted = False
        self._timer: threading.Timer | None = None

    def __enter__(self) -> None:
        global _placing_inside, _placing_before
        with _PLACING_LOCK:
            if not _placing_inside:
                now = sys.getswitchinterval()
                _placing_before = now if now > PLACING_S else None
                if _placing_before is not None:
                    sys.setswitchinterval(PLACING_S)
            _placing_inside += 1
            self._counted = True
        # a block that is still waiting (a late ack, a refused release) is counted out here
        self._timer = threading.Timer(PLACING_MAX_S, self._leave)
        self._timer.daemon = True
        self._timer.name = "clock-placing"
        self._timer.start()

    def _leave(self) -> None:
        """Out of the count, once: at the block's end, or after PLACING_MAX_S inside it."""
        global _placing_inside, _placing_before
        with _PLACING_LOCK:
            if not self._counted:
                return
            self._counted = False
            _placing_inside -= 1
            if not _placing_inside and _placing_before is not None:
                sys.setswitchinterval(_placing_before)
                _placing_before = None

    def __exit__(self, *exc) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
        self._leave()


def placing() -> _Placing:
    """The block in which a hold is placed or lifted: ``with placing(): ...``."""
    return _Placing()


def _placed(method):
    """A hold's method that runs inside ``placing()``."""
    @functools.wraps(method)
    def inner(self, *args, **kwargs):
        with placing():
            return method(self, *args, **kwargs)
    return inner


def owner_for(person: str | None, asked: str | None = None, env=None) -> str:
    """Who owns the clock of a play-ai session. ``asked`` is ``--clock`` (None: not given)."""
    if asked is not None:
        if asked not in OWNERS:
            raise ValueError(f"the clock's owner is {' or '.join(OWNERS)}, not {asked!r}")
        return asked
    if str((os.environ if env is None else env).get(OWNER_ENV, "")).strip().lower() == PLAYER:
        return PLAYER
    return PLAYER if person else HARNESS


class ClockRefused(RuntimeError):
    """The clock was not touched: a person owns it, or the command channel is not there.

    ``seq``: set when a command did go out and its ack did not come in time, so whether the
    clock was touched is not known yet (``Clock.late(seq)`` knows once the ack is in)."""

    seq: int | None = None


@dataclass(frozen=True)
class ClockState:
    paused: bool
    speed: int | None          # 1 to 5, as people count; None when the DLL could not read it

    def text(self) -> str:
        speed = f"speed {self.speed}" if self.speed is not None else "speed unknown"
        return f"{'paused' if self.paused else 'running'}, {speed}"


class Clock:
    """Pause, resume, speed and state, for a clock the harness owns.

    ``channel``: a ready cmdchannel.CommandChannel, or a callable returning one (None while the
    DLL is not attached). Every method raises ClockRefused instead of acting when ``owner`` is not
    the harness, when there is no channel, or when a command's layout was not confirmed in the
    rig. Nothing here waits longer than ``timeout`` seconds for an ack."""

    def __init__(self, channel, owner: str = PLAYER, *, layouts: dict | None = None,
                 timeout: float = 5.0, allow_static: bool = False, settle_s: float = 2.0,
                 sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic,
                 game: Callable[[], object] | None = None):
        #: ``game() -> id``: which game process the channel is in (the Link's PID). A hold's
        #: record is for one game: what an earlier game's holder left is not acted on in the next.
        self._game = game
        self.settle_s, self._sleep, self._clock = settle_s, sleep, clock
        self._channel = channel
        self.owner = owner
        self.layouts = layouts
        self.timeout = timeout
        self.allow_static = allow_static
        #: True once this game's DLL has said whether the game is paused. One built before #481
        #: cannot, and ignores the only-if flags too: nothing is posted through it unread.
        self.reports = False
        self._reports_game = None
        self._checked = None

    # --- whether ------------------------------------------------------------------------------

    def channel(self):
        return self._channel() if callable(self._channel) else self._channel

    def game_id(self):
        try:
            return self._game() if self._game is not None else None
        except Exception:  # noqa: BLE001
            return None

    def why_not(self) -> str | None:
        """Why the clock cannot be used now; None when it can."""
        self._checked = None
        if self.owner != HARNESS:
            return NOT_OURS
        channel = self.channel()
        if channel is None:
            return "the command DLL is not attached to the game"
        try:
            if not channel.ready():
                return "the command DLL is not ready in the game"
        except Exception as exc:  # noqa: BLE001
            return f"the command DLL is not ready ({type(exc).__name__}: {exc})"
        if self.layouts is None:
            self.layouts = cmdchannel.load_layouts()       # read once: a hold's first act is a post
        lay = self.layouts
        for name in (PAUSE_COMMAND, SPEED_COMMAND):
            if not self.allow_static and not cmdchannel.confirmed(name, layouts=lay):
                return f"{name}'s layout is not confirmed for this game build"
        self._checked = (channel, time.monotonic())
        return None

    def _ready(self):
        # A hold asks why_not() and then posts: the post takes that answer when it is not
        # CHECK_GOOD_S old, once, instead of reading the pid file and the DLL's log again
        # (each read is a wait for the interpreter while another thread computes: #481).
        checked, self._checked = self._checked, None
        if checked is not None and time.monotonic() - checked[1] <= CHECK_GOOD_S:
            return checked[0]
        why = self.why_not()
        self._checked = None
        if why:
            raise ClockRefused(why)
        return self.channel()

    def _post(self, name: str, flags: int = 0, **values) -> cmdchannel.Ack:
        channel = self._ready()
        recipe = cmdchannel.recipe_for(name, layouts=self.layouts, allow_static=self.allow_static,
                                       flags=flags, **values)
        lost: list[int] = []
        try:
            ack = channel.post_wait(recipe, self.timeout, lost=lost)
        except (cmdchannel.NotReady, OSError) as exc:
            raise ClockRefused(f"the command was not sent ({type(exc).__name__}: {exc})") from exc
        if not ack:                              # cmdchannel.Pending: sent, no ack yet (#681)
            refused = ClockRefused("the game did not acknowledge the command (no frame drawn?)")
            refused.seq = lost[0] if lost else getattr(ack, "seq", None)
            raise refused
        if ack.refused:
            raise ClockRefused(f"the DLL refused the command: {ack.refused}")
        return ack

    # --- what ---------------------------------------------------------------------------------

    def state(self) -> ClockState:
        channel = self._ready()
        try:
            ack = channel.state(self.timeout)
        except (cmdchannel.NotReady, OSError) as exc:
            raise ClockRefused(f"the clock was not read ({type(exc).__name__}: {exc})") from exc
        if ack is None or ack.paused is None:
            raise ClockRefused("the game did not say whether it is paused (no game on screen?)")
        self.reports, self._reports_game = True, self.game_id()
        return ClockState(ack.paused, None if ack.speed is None else ack.speed + 1)

    def knows(self) -> bool:
        """Whether this game's DLL has reported the clock: ``pause_now`` then needs no read."""
        return bool(self.reports and self._reports_game == self.game_id())

    def late(self, seq: int) -> tuple[ClockState, bool] | None:
        """What a pause whose ack was late did, once the ack is in: ``(the clock as it was,
        whether the post paused it)``. None while it is not."""
        channel = self.channel()
        ack = channel.late(seq) if channel is not None else None
        if ack is None or ack.paused is None:
            return None
        return ClockState(ack.paused, None if ack.speed is None else ack.speed + 1), bool(ack.posted)

    def forget(self, seq: int) -> None:
        channel = self.channel()
        if channel is not None:
            channel.forget(seq)

    def pause_now(self) -> tuple[ClockState, bool]:
        """Pause with one post and no read before it: ``(the clock as it was, whether this post
        paused it)``. The command is the game's "only pause" one, posted only-if-running, so on a
        paused game it does nothing; its ack says what the clock was. Returns as soon as the ack
        is in: ``settle`` waits for the game to say it stands.

        Only through a DLL that has reported the clock in this game (``reports``): the first
        pause of a game goes the long way, state first, as every pause did before."""
        if not self.knows():
            self.reports = False
            before = self.state()
            return before, self._switch(True, before)
        ack = self._post(PAUSE_COMMAND, pause_only=1, flags=cmdchannel.FLAG_IF_RUNNING)
        if ack.paused is None:
            self.reports = False
            raise ClockRefused("the game did not say whether it is paused (no game on screen?)")
        if not ack.posted and not ack.skip:
            raise ClockRefused("the game refused the pause command")
        return ClockState(ack.paused, None if ack.speed is None else ack.speed + 1), bool(ack.posted)

    def settle(self, paused: bool) -> None:
        """Wait until the game itself says it is paused (or runs): the session runs a command a
        few frames after it takes it."""
        deadline = self._clock() + self.settle_s
        while True:
            if self.state().paused == paused:
                return
            if self._clock() >= deadline:
                raise ClockRefused(f"the game did not {'pause' if paused else 'resume'} within "
                                   f"{self.settle_s:.1f} s of the command")
            self._sleep(0.02)

    def pause_from(self, before: ClockState) -> bool:
        """Pause a game just read as ``before``. True when this call paused it."""
        return self._switch(True, before)

    def pause(self) -> bool:
        """Pause the game. True when this call paused it, False when it was paused already.
        Returns once the game itself says it is paused."""
        return self._switch(True)

    def resume(self) -> bool:
        """Resume the game. True when this call resumed it, False when it was running already.
        Returns once the game itself says it runs."""
        return self._switch(False)

    def _switch(self, paused: bool, before: ClockState | None = None) -> bool:
        # The state is read first: a DLL that cannot report the clock (one built before #481)
        # also ignores the only-if flags, and the bare command is a toggle. state() raises then.
        if (before or self.state()).paused == paused:
            return False
        ack = self._post(PAUSE_COMMAND, pause_only=int(paused),
                         flags=cmdchannel.FLAG_IF_RUNNING if paused else cmdchannel.FLAG_IF_PAUSED)
        if not ack.posted:
            if ack.skip:
                return False                       # something else switched it in between
            raise ClockRefused("the game refused the pause command")
        # The session runs the command a few frames after it takes it (rig: a pause shows 139 to
        # 154 ms after the post, a resume 30 to 49 ms). Until the game says so, the next read
        # would see the old state and the next only-if post would be skipped.
        self.settle(paused)
        return True

    def save(self) -> None:
        """Ask the game for an autosave now (``CAutosave``; it writes ``autosave.hoi4`` within
        about 2 s, also while paused). The one way the harness saves: no key, no menu."""
        from . import save_guard

        # one path for every harness save: a person's own autosave is put back (#1090)
        ack = save_guard.guarded(lambda: self._post(SAVE_COMMAND, flag=1), wait=False,
                                 why="the clock's save").ack
        if ack is None or not ack.posted:
            raise ClockRefused("the game did not take the save request")

    def set_speed(self, speed: int) -> None:
        """Set the speed, 1 (slowest) to 5."""
        if not isinstance(speed, int) or isinstance(speed, bool) or speed not in SPEEDS:
            raise ClockRefused(f"speed is 1 to 5, not {speed!r}")
        ack = self._post(SPEED_COMMAND, speed=speed - 1)
        if ack.guard or not ack.posted:
            raise ClockRefused("the game refused the speed")


# --- the hold -----------------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    """Whether a process with this id runs. Unknown counts as alive: a hold is then waited for
    until it is overdue, never dropped early."""
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    handle = k.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5              # access denied: it exists
    try:
        code = wintypes.DWORD(0)
        k.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        return bool(k.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
    finally:
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        k.CloseHandle(handle)


class _DirLock(cmdchannel.FileLock):
    """The hold folder's lock; not having it is one more reason the clock is left alone."""

    def __enter__(self):
        try:
            return super().__enter__()
        except TimeoutError as exc:
            raise ClockRefused(f"the clock-hold lock: {exc}") from None


#: 10 ms apart: a reader has such a file open for well under that.
REPLACE_TRIES = 20


def _write_whole(path: Path, row: dict) -> None:
    """Write a small JSON file so that a reader never sees half of it. On Windows the move is
    refused while another process reads the file (#1567, U1573A): tried again for a moment."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(row), encoding="utf-8")
    for tries_left in range(REPLACE_TRIES - 1, -1, -1):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if not tries_left:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.01)


def _remove(path: Path) -> None:
    """Delete a hold's file or the shared record. One a reader keeps open past the wait is emptied
    instead, which counts as no hold and no record: a hold that ended never stands on (#1575)."""
    if not lockfile.remove(path, 0.5):
        path.write_text("{}", encoding="utf-8")


def live_holds(folder: Path, *, skip: Path | None = None, now: Callable[[], float] = time.time,
               alive: Callable[[int], bool] = _pid_alive) -> list[dict]:
    """The holds in ``folder`` that still count. One whose process died, or that is past its own
    ``max_s``, is removed: nobody waits for it."""
    out = []
    for path in Path(folder).glob("*.hold"):
        if skip is not None and path == skip:
            continue
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            overdue = now() - float(row.get("t", 0)) > float(row.get("max_s", MAX_HOLD_S)) + 5.0
            dead = not alive(int(row.get("pid", 0)))
        except (OSError, ValueError, TypeError):
            continue
        if overdue or dead:
            lockfile.remove(path, 0.0)
            continue
        out.append(row)
    return out


def thinking(folder: Path, **kw) -> bool:
    """Whether some country of the session is deciding right now (a hold in its ``think`` phase)."""
    return any(row.get("phase") == "think" for row in live_holds(folder, **kw))


#: Every hold this process has made, for :func:`holding_here` (weak: a hold let go of is gone).
_HOLDS: weakref.WeakSet = weakref.WeakSet()
_HOLDS_LOCK = threading.Lock()


def holding_here() -> bool:
    """Whether a hold of this process holds the game clock now: from its ``begin`` to its ``end``,
    its orders going out included. A save that can wait is not asked for meanwhile (save_guard,
    #1557): the game is stopped for the decision, and a save would stop it for longer."""
    with _HOLDS_LOCK:
        holds = list(_HOLDS)
    return any(hold.holding for hold in holds)


class ClockHold:
    """Hold the clock while one decision is made.

    ``begin(why)`` pauses the game (``mode="pause"``) or drops it to the slowest speed
    (``mode="slow"``); ``applying()`` lets it run at the slowest speed while the orders are
    delivered; ``end()`` puts the speed back and resumes. ``held(why)`` is the three as a context
    manager. Nothing is done, and False returned, when the clock is not the harness's or the DLL
    is not attached: a hold never raises into the decision it wraps.

    ``folder`` is shared by every process of the session (the pid file's folder): each hold is a
    file there, so a game paused for two countries resumes when the second one ends, and a hold
    whose process died is not waited for. A game that was already paused when the first hold
    began (the game's own pause) is left paused at the end."""

    def __init__(self, clock: Clock, name: str, folder: Path, *, mode: str = PAUSE,
                 max_s: float = MAX_HOLD_S, log: Callable[[str], None] | None = None,
                 mark: Callable[..., None] | None = None, now: Callable[[], float] = time.time,
                 alive: Callable[[int], bool] = _pid_alive, timer=threading.Timer,
                 mono: Callable[[], float] = time.monotonic):
        if mode not in MODES:
            raise ValueError(f"a clock hold's mode is {' or '.join(MODES)}, not {mode!r}")
        self.clock, self.name, self.folder, self.mode = clock, name, Path(folder), mode
        self.max_s = max_s
        self._log = log or (lambda message: None)
        #: ``mark_fn(kind, **fields)``: the session's timeline (Responder.mark); None: no marks.
        self.mark_fn = mark
        self._now, self._alive, self._timer_cls, self._mono = now, alive, timer, mono
        #: An early hold that no decision has taken over yet; and why another decision is queued
        #: behind the one that holds now ("" when none is).
        self._early, self._carry = False, ""
        self._lock = threading.RLock()
        self._depth = 0
        self._generation = 0
        self._began = 0.0
        self._timer = None
        #: Whether the last begin() found the game running (False: it was paused already).
        self.stopped = False
        self.holding = False
        with _HOLDS_LOCK:
            _HOLDS.add(self)

    # --- the shared folder --------------------------------------------------------------------

    def _mark(self, kind: str, **fields) -> None:
        if self.mark_fn is not None:
            try:
                self.mark_fn(kind, hold=self.name, **fields)
            except Exception:  # noqa: BLE001 - a mark is a note, never a reason to keep the clock
                pass

    def _file(self) -> Path:
        return self.folder / f"{self.name}.hold"

    def _shared(self) -> dict:
        """The record of what to put back, if it is this game's. One written in an earlier game
        process (a game killed while it was held) says nothing about this one: its load pause
        is the game's own."""
        try:
            shared = json.loads((self.folder / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(shared, dict) or shared.get("game") != self.clock.game_id():
            return {}
        return self._settled(shared) if "pending" in shared else shared

    def _mine(self, shared: dict) -> bool:
        return shared.get("pid") == os.getpid() and shared.get("chan") == id(self.clock.channel())

    def _settled(self, shared: dict) -> dict:
        """A record of a pause whose ack was late (``pending``: its sequence number, or None
        while the post is under way): nobody knows yet whether that post stopped a running game
        or found one paused by itself or by a person. Only the process that posted can tell,
        from the ack once it is in: it then makes the record a plain one (the post paused the
        game: ours, with the speed it had) or removes it (it did not). Until then the record
        carries no ``ours``: nobody resumes on it, and no new hold begins over it. A record
        whose poster died is taken as a pause of ours, so that the game is not left standing."""
        plain = {"ours": True, "speed": None, "mode": shared.get("mode", self.mode),
                 "game": shared.get("game")}
        if not self._mine(shared):
            pid = shared.get("pid")
            if isinstance(pid, int) and pid != os.getpid() and not self._alive(pid):
                self._save_shared(plain)
                return plain
            if pid == os.getpid():
                # This process posted it through a channel object it no longer has (the link
                # made a new one for the same game: a pid file unreadable for a moment). The
                # ack is not coming to this channel, so after PENDING_S the game is asked: a
                # game that stands is taken as paused by that post, so that it is not left
                # standing; one that runs was not paused by it.
                if self._now() - float(shared.get("t") or 0.0) < PENDING_S:
                    return shared
                try:
                    state = self.clock.state()
                except ClockRefused:
                    return shared
                if state.paused:
                    plain["speed"] = state.speed
                    self._save_shared(plain)
                    return plain
                self._save_shared({})
                return {}
            return shared
        seq = shared.get("pending")                    # None: the post is (or was) under way
        did = self.clock.late(seq) if seq is not None else None
        if did is None:
            if self._now() - float(shared.get("t") or 0.0) < PENDING_S:
                return shared
            try:
                self.clock.state()                     # a later command is acknowledged ...
            except ClockRefused:
                return shared
            did = self.clock.late(seq) if seq is not None else None
            if did is None:                            # ... and this one is not: never taken
                if seq is not None:
                    self.clock.forget(seq)
                self._save_shared({})
                return {}
        before, paused_it = did
        if not paused_it:
            self._save_shared({})
            return {}
        plain["speed"] = before.speed
        self._save_shared(plain)
        return plain

    def _save_shared(self, shared: dict) -> None:
        path = self.folder / "state.json"
        if shared:
            _write_whole(path, shared)
        else:
            _remove(path)

    def _pending(self, seq: int | None) -> dict:
        return {"pending": seq, "pid": os.getpid(), "chan": id(self.clock.channel()),
                "t": self._now(), "mode": self.mode, "game": self.clock.game_id()}

    def _others(self) -> list[dict]:
        """The live holds of other names."""
        return live_holds(self.folder, skip=self._file(), now=self._now, alive=self._alive)

    def _write(self, phase: str) -> None:
        _write_whole(self._file(), {"pid": os.getpid(), "t": self._began, "phase": phase,
                                    "name": self.name, "max_s": self.max_s})

    def _locked(self, wait_s: float | None = None):
        """The folder's lock; ``wait_s``: how long to wait for it (the lock's own 10 s when
        not given)."""
        self.folder.mkdir(parents=True, exist_ok=True)
        if wait_s is None:
            return _DirLock(self.folder / "lock")
        return _DirLock(self.folder / "lock", wait_s=wait_s)

    # --- the three steps ----------------------------------------------------------------------

    @_placed
    def begin(self, why: str = "", *, early: bool = False) -> bool:
        """Hold the clock. False (and nothing done) when it cannot be held.

        ``early``: called by whatever first saw the reason for a decision, before the decision
        itself starts (its own ``begin`` then takes this hold over, and its ``end`` ends it). One
        that no decision takes over within EARLY_S is let go. While a decision of this hold is
        already running, an early call only notes that another is queued: ``end`` then keeps
        the clock for it."""
        entered = self._mono()
        with self._lock:
            if self.holding:
                if early:
                    if not self._early:
                        self._carry = why or "another decision is queued"
                    return True
                if self._early:
                    self._early = False                # the decision the early hold was for
                    self._start_timer(self.max_s)
                    self._mark("clock_hold", step="adopt", why=why[:160])
                    return True
                self._depth += 1
                return True
            if self.clock.why_not():
                return False
            pre_ms = post_ms = None
            provisional, prior = False, {}
            try:
                with self._locked():
                    others = self._others()
                    shared = self._shared()
                    prior = dict(shared)
                    self._began = self._now()
                    self._write("think")
                    if "pending" in shared:
                        raise ClockRefused("an earlier pause has not been acknowledged yet")
                    if self.mode == PAUSE and self.clock.knows():
                        # The pause before anything else that takes a frame (rehearsal 9: the
                        # reads before it cost 10 game hours at the median). Whether it stops a
                        # running game is known only from its ack, so the record written before
                        # it says just that a post is under way (``_settled``).
                        provisional = not shared.get("ours")
                        if provisional:
                            self._save_shared(self._pending(None))
                        pre_ms = round((self._mono() - entered) * 1000)
                        state, _ = self.clock.pause_now()
                        post_ms = round((self._mono() - entered) * 1000)
                        provisional = False
                    elif self.mode == PAUSE:
                        # The first pause of a game: the clock is read first (a DLL that cannot
                        # report it also ignores the only-if flag). The record first, the
                        # command second: one that went out without its ack coming back is then
                        # still undone, by this hold's end or by the sweep.
                        state = self.clock.state()
                        if not state.paused:
                            if not shared.get("ours"):
                                shared = {"ours": True, "speed": state.speed, "mode": self.mode,
                                          "game": self.clock.game_id()}
                                self._save_shared(shared)
                            pre_ms = round((self._mono() - entered) * 1000)
                            self.clock.pause_from(state)
                            post_ms = round((self._mono() - entered) * 1000)
                            state = ClockState(False, state.speed)
                    else:
                        state = self.clock.state()
                    if not others and not (shared.get("ours") and state.paused):
                        # Nobody holds. What is left in the folder is a finished session's, except
                        # a pause whose holder died before it could resume: that one is inherited,
                        # so this hold's end resumes the game (nobody else would).
                        shared = {}
                    if not state.paused and not shared.get("ours"):
                        # the first hold on a running game: remember the speed to put back
                        shared = {"ours": True, "speed": state.speed, "mode": self.mode,
                                  "game": self.clock.game_id()}
                    elif shared.get("ours") and shared.get("speed") is None \
                            and not shared.get("slowed") and state.speed is not None:
                        shared["speed"] = state.speed  # a pause inherited from a poster that died
                    self._save_shared(shared)
                    if shared.get("ours"):
                        if self.mode == PAUSE:
                            if not state.paused:
                                self.clock.settle(True)    # back only once the game says it stands
                        elif not state.paused and state.speed != 1:
                            self.clock.set_speed(1)
            except ClockRefused as exc:
                _remove(self._file())
                if provisional:
                    # The post under way: with its ack late, the record waits for it; a post
                    # that never went out leaves what was there before.
                    try:
                        with self._locked():
                            self._save_shared(self._pending(exc.seq) if exc.seq is not None else prior)
                    except ClockRefused:
                        pass
                self._log(f"clock hold {self.name}: not held ({exc})")
                self._mark("clock_hold", step="refused", why=str(exc)[:160], early=bool(early),
                           ms=round((self._mono() - entered) * 1000))
                return False
            self.holding, self._depth = True, 1
            self._early, self._carry = bool(early), ""
            self._start_timer(min(self.max_s, EARLY_S) if early else self.max_s)
            ours, self.stopped = bool(shared.get("ours")), not state.paused
            self._log(f"clock hold {self.name}: "
                      + (f"{'paused' if self.mode == PAUSE else 'slowed'} the game" if ours else
                         "the game was already paused; left as it is")
                      + (f" ({why})" if why else ""))
            timing = {} if post_ms is None else {
                "pre_ms": pre_ms, "post_ms": post_ms, "held_ms": round((self._mono() - entered) * 1000)}
            self._mark("clock_hold", step="begin", ours=ours, mode=self.mode, was=state.text(),
                       why=why[:160], early=bool(early), **timing)
            return True

    def _start_timer(self, seconds: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._generation += 1
        self._timer = self._timer_cls(seconds, functools.partial(self._overdue, self._generation))
        self._timer.daemon = True
        self._timer.start()

    def applying(self) -> None:
        """The decision is made and its orders go out: the game runs at the slowest speed unless
        another country is still deciding."""
        with self._lock:
            if not self.holding or self.mode != PAUSE:
                return
            try:
                with self._locked():
                    self._write("apply")
                    shared = self._shared()
                    if shared.get("ours") and not any(o.get("phase") == "think" for o in self._others()):
                        if shared.get("speed") not in (None, 1) and not shared.get("slowed"):
                            shared["slowed"] = True
                            self._save_shared(shared)          # before the command, as in begin
                            self.clock.set_speed(1)
                        self.clock.resume()
            except ClockRefused as exc:
                self._log(f"clock hold {self.name}: could not run the game for the orders ({exc})")
                return
            self._mark("clock_hold", step="apply")

    @_placed
    def end(self) -> None:
        with self._lock:
            if not self.holding:
                return
            self._depth -= 1
            if self._depth > 0:
                return
            if self._carry and self._carry_over():
                return
            self.holding = False
            self._early, self._carry = False, ""
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            try:
                with self._locked():
                    _remove(self._file())
                    self._release()
            except ClockRefused as exc:
                _remove(self._file())
                self._log(f"clock hold {self.name}: could not release the clock ({exc})")
                return
            self._mark("clock_hold", step="end")

    def abandon(self, *, clear: bool = True) -> None:
        """Let this hold go without a command to the game: a person runs the clock now (#1271).
        Its file goes, and with ``clear`` the record of a pause that was ours too, so no later
        end resumes a game the person paused, nor puts a speed back."""
        with self._lock:
            self.holding, self._depth = False, 0
            self._early, self._carry = False, ""
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            try:
                with self._locked():
                    _remove(self._file())
                    if clear and "pending" not in self._shared():
                        self._save_shared({})
            except ClockRefused as exc:
                _remove(self._file())
                self._log(f"clock hold {self.name}: let go, its record left ({exc})")
            self._mark("clock_hold", step="abandon")

    def drop_early(self) -> None:
        """Let an early hold go that no decision will take over (its question was dropped)."""
        with self._lock:
            if self.holding and self._early:
                self._depth, self._carry = 1, ""
                self.end()

    def _carry_over(self) -> bool:
        """A decision ended with another one queued behind it (``begin(early=True)`` while it
        ran): the clock is not let go in between. In rehearsal 9 the game ran at its old speed
        from one decision's end to the next one's begin, 413 ms at the median. The game stands
        again here (it ran for the orders), and the queued decision's ``begin`` takes the hold
        over. False when the clock could not be kept: the hold then ends as any other."""
        why, self._carry = self._carry, ""
        try:
            with self._locked():
                self._began = self._now()
                self._write("think")
                if self._shared().get("ours") and self.mode == PAUSE:
                    state, _ = self.clock.pause_now()
                    if not state.paused:
                        self.clock.settle(True)
        except ClockRefused as exc:
            self._log(f"clock hold {self.name}: not kept for the queued decision ({exc})")
            return False
        self._depth, self._early = 1, True
        self._start_timer(min(self.max_s, EARLY_S))
        self._log(f"clock hold {self.name}: kept for the next decision ({why})")
        self._mark("clock_hold", step="carry", why=str(why)[:160])
        return True

    def _release(self) -> None:
        """With the folder's lock held: if no hold is left, put the clock back as it was found."""
        others = self._others()
        shared = self._shared()
        if not shared.get("ours"):
            if not others and "pending" not in shared:
                self._save_shared({})
            return
        if others:
            # Others still think (the game stays paused) or are delivering. A delivering one needs
            # the clock: if this hold paused the game under it (it began after the other started
            # to deliver, and ends first), the game runs again here. The last one puts the speed back.
            if shared.get("mode") == PAUSE and not any(o.get("phase") == "think" for o in others):
                self.clock.resume()
            return
        speed = shared.get("speed")
        if speed is not None and (shared.get("slowed") or shared.get("mode") == SLOW):
            self.clock.set_speed(int(speed))
        if shared.get("mode") == PAUSE:
            self.clock.resume()
        self._save_shared({})
        self._log(f"clock hold {self.name}: the game runs again"
                  + (f" at speed {speed}" if speed is not None else ""))

    def _overdue(self, generation: int | None = None) -> None:
        with self._lock:
            if not self.holding or (generation is not None and generation != self._generation):
                return                     # that hold ended; this timer is not the new one's
            self._log(f"clock hold {self.name}: "
                      + ("no decision took it over" if self._early else f"held for {self.max_s:.0f} s")
                      + "; letting the clock go")
            self._depth, self._carry = 1, ""
            self.end()

    def close(self) -> None:
        """Let go now, whatever the depth (the process is ending)."""
        with self._lock:
            if self.holding:
                self._depth, self._carry = 1, ""
        self.end()

    def sweep(self) -> bool:
        """At start: a pause left by a process that died while holding is undone. True if it was."""
        if self.holding or self.clock.why_not():
            return False
        try:
            with self._locked():
                if self._others() or not self._shared().get("ours"):
                    return False
                self._release()
        except ClockRefused:
            return False
        return True

    def held(self, why: str = ""):
        return _Held(self, why)


class _Held:
    def __init__(self, hold: ClockHold, why: str):
        self.hold, self.why = hold, why

    def __enter__(self) -> ClockHold:
        self.hold.begin(self.why)
        return self.hold

    def __exit__(self, *exc) -> None:
        self.hold.end()


# --- a look while the clock is held ----------------------------------------------------------------

#: The longest one peek keeps the game running, and what all peeks of one country's responder
#: may spend in any PEEK_WINDOW_S (a peek's watchdog is set to what is left of it). A held
#: decision is made for the hour the game stood at, and every game hour a look costs moves the
#: world on under it. Rig, 25 December: a chat turn's looks took 0.72 s and 3 game hours at the
#: median; 8 s at speed 3 is 26 game hours.
PEEK_MAX_S, PEEK_BUDGET_S, PEEK_WINDOW_S = 3.0, 8.0, 300.0
#: What all peeks under one deciding hold may spend, however long the hold: a planning turn that
#: outlasts PEEK_WINDOW_S got a second window's budget, and in rehearsal 10 S5 one GER turn of
#: 408 s ran 27 game hours through five peeks (#481a: at most 24). 6 s at speed 3 is about
#: 19 game hours, leaving the hours the pause itself takes to land.
PEEK_TURN_S = 6.0
#: The speed a peek runs the game at (1 to 5). The mod takes one mailbox op a game hour: at speed
#: 1 (half a game hour a second) a turn's three looks took 29 s in the rig, at speed 3 (3.24) 0.95 s,
#: for the same game hours.
PEEK_SPEED = 3
#: A hand-back whose command was not acknowledged is tried again this often, this far apart.
PEEK_RETRIES, PEEK_RETRY_S = 5, 2.0
#: How long a look waits to open its peek, for the hold folder's lock and for another look of
#: its own country that is at the clock, before it goes on without one (#1624). The lock's own
#: wait is 10 s, which is all the time a turn's looks have: in the live run U1599A a look
#: waited those 10 s and was then answered in 1.1 s without the peek. A hold that begins keeps
#: the lock for 0.9 to 1.9 s at the median and 3.5 to 4.1 s at the third quartile (the two runs
#: before it and that one).
PEEK_LOCK_WAIT_S = 3.0
#: The same for ``keep``, which a look calls every tenth of a second while it waits.
KEEP_LOCK_WAIT_S = 0.5


@contextlib.contextmanager
def _within(lock, seconds: float):
    """``with _within(lock, s) as mine:`` holds ``lock`` when it can be had within ``s``
    seconds (``mine`` is True), and nothing when it cannot (False)."""
    mine = lock.acquire(timeout=max(0.001, seconds))
    try:
        yield mine
    finally:
        if mine:
            lock.release()


class ClockPeek(ClockHold):
    """Let a game this session holds paused run just long enough to answer one live look (#545).

    The mod's mailbox runs on the game's hourly pulse, so on a paused game a live look is never
    answered; in rehearsal 9 the clock was held 86% of the time and nearly every question a
    person asked found it so. ``open()`` runs the game at ``speed``, ``shut()`` pauses
    it again; between the two a look gets the hours it needs (one for the channel to see the
    clock move, one for the mod to run it). ``open()`` is False, and nothing is touched, when
    the game is not paused by a hold of this session (a person's clock, the game's own pause, a
    game that runs), or when the peeks of the last PEEK_WINDOW_S have used PEEK_BUDGET_S.

    It is a file in the hold folder like any hold (phase ``peek``), so a hold that ends
    meanwhile leaves the clock to it, and one whose process died is not waited for."""

    def __init__(self, clock: Clock, name: str, folder: Path, *, speed: int = PEEK_SPEED,
                 max_s: float = PEEK_MAX_S, budget_s: float = PEEK_BUDGET_S,
                 window_s: float = PEEK_WINDOW_S, turn_s: float = PEEK_TURN_S, **kw):
        super().__init__(clock, name, folder, mode=PAUSE, max_s=max_s, **kw)
        if speed not in SPEEDS:
            raise ValueError(f"a peek's speed is 1 to 5, not {speed!r}")
        self.speed, self.budget_s, self.window_s, self.turn_s = speed, budget_s, window_s, turn_s
        #: The deciding hold the game stands under, and what peeks spent under it (#481a).
        self._turn: tuple | None = None
        self._turn_spent = 0.0
        self._open = 0
        self._opened_at = 0.0
        #: Counts the peeks opened: what ``shut(session)`` is checked against.
        self.session = 0
        self._kept: set = set()
        self._owed, self._tries = False, 0             # a hand-back that has not succeeded yet
        self._spent: list[tuple[float, float]] = []
        #: Why the last ``open()`` was False ("" when it was not a refusal: nothing to peek under).
        self.refused = ""

    def left_s(self) -> float:
        now = self._mono()
        self._spent = [(t, s) for t, s in self._spent if now - t < self.window_s]
        return self.budget_s - sum(s for _t, s in self._spent)

    def _deciding(self) -> tuple | None:
        """The deciding hold the game stands under: the oldest of the think-phase holds."""
        thinking = sorted((float(o.get("t") or 0.0), str(o.get("name") or ""))
                          for o in self._others() if o.get("phase") == "think")
        return thinking[0] if thinking else None

    def _held_by_us(self) -> bool:
        """With the folder's lock: is the game paused by a deciding hold of this session?"""
        shared = self._shared()
        return bool(shared.get("ours") and shared.get("mode") == PAUSE
                    and any(o.get("phase") == "think" for o in self._others()))

    def open(self, why: str = "") -> bool:
        until = self._mono() + PEEK_LOCK_WAIT_S
        with _within(self._lock, PEEK_LOCK_WAIT_S) as mine:
            if not mine:
                # another thread of this process is at the clock: a look that waits for the
                # folder's lock, or a peek that is being handed back
                self.refused = ("the clock was busy with another look of this country for "
                                f"{PEEK_LOCK_WAIT_S:.0f} s")
                return False
            self.refused = ""
            if self._open:
                self._open += 1
                return True
            if self._owed and not self._hand_back():
                self.refused = "the clock an earlier look ran has not been handed back yet"
                return False
            # #1624: a peek is for a game that stands under a deciding hold. Whether a country
            # is deciding is read from the hold files without the folder's lock, and with
            # none deciding the look does not wait for that lock to learn that there is
            # nothing to run (a hold that begins keeps it for seconds, a pacer for its read of
            # the clock). A hold that begins in this moment pauses the game under the look
            # as it would have an instant later.
            if not any(o.get("phase") == "think" for o in self._others()):
                return False
            if self.clock.why_not():
                return False
            touched = False
            try:
                with self._locked(max(0.1, until - self._mono())):
                    if not self._held_by_us():
                        return False
                    left = self.left_s()
                    if left <= 0:
                        self.refused = (f"the clock is held while a decision is made, and the live looks "
                                        f"of the last {self.window_s / 60:.0f} minutes have used the "
                                        f"{self.budget_s:.0f} s of game time they may")
                        return False
                    turn = self._deciding()
                    if turn != self._turn:
                        self._turn, self._turn_spent = turn, 0.0
                    if self.turn_s - self._turn_spent <= 0:
                        self.refused = (f"the clock is held while a decision is made, and the live looks "
                                        f"under this decision have used the {self.turn_s:.0f} s of game "
                                        f"time they may")
                        return False
                    left = min(left, self.turn_s - self._turn_spent)
                    self._began = self._now()
                    self._write("peek")
                    shared = self._shared()
                    # the speed the game is at: 1 once a hold slowed it, else the one recorded.
                    # A record without a speed has none to put back: the game runs as it is.
                    at = 1 if shared.get("slowed") else shared.get("speed")
                    if at is not None and at != self.speed:
                        if not shared.get("slowed"):
                            shared["slowed"] = True
                            self._save_shared(shared)      # before the command, as in begin
                        touched = True
                        self.clock.set_speed(self.speed)
                    touched = True
                    self.clock.resume()
            except ClockRefused as exc:
                self.refused = f"the clock could not be run for the look ({exc})"
                self._log(f"clock peek {self.name}: {self.refused}")
                if touched:
                    # A command went out and may have landed (its ack late): the game may run,
                    # or stand at the peek's speed. Hand it back as a peek that ends does.
                    self._owed, self._tries = True, 0
                    self._hand_back()
                else:
                    _remove(self._file())
                return False
            self._open, self._opened_at = 1, self._mono()
            self.session += 1
            self._kept = set()
            self._start_timer(max(0.05, min(self.max_s, left)))
            self._mark("clock_hold", step="peek", why=why[:160])
            return True

    def is_open(self) -> bool:
        return self._open > 0

    def keep(self) -> None:
        """Another decision began under the peek and paused the game again: run it on. Only for
        a hold that began after the peek opened, and once for each: a pause that is not such a
        hold's (a person's, the game's own menu) is left alone."""
        with _within(self._lock, KEEP_LOCK_WAIT_S) as mine:
            if not mine or not self._open:
                return
            try:
                with self._locked(KEEP_LOCK_WAIT_S):        # a look waits on this (#1624)
                    shared = self._shared()
                    if not (shared.get("ours") and shared.get("mode") == PAUSE):
                        return
                    new = {(o.get("name"), o.get("t")) for o in self._others()
                           if o.get("phase") == "think" and float(o.get("t") or 0.0) >= self._began}
                    if new - self._kept:
                        self._kept |= new
                        self.clock.resume()
            except ClockRefused:
                pass

    def shut(self, session: int | None = None) -> None:
        """End one ``open()``. ``session``: the peek's ``session`` as it was after that open; a
        shut that comes after the watchdog closed that peek must not end a later one."""
        with self._lock:
            if not self._open or (session is not None and session != self.session):
                return
            self._open -= 1
            if self._open > 0:
                return
            self._close()

    def _close(self, last: bool = False) -> None:
        took = self._mono() - self._opened_at
        self._spent.append((self._mono(), took))
        self._turn_spent += took
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        # ``last``: the process is ending, so no timer would live to try again
        self._owed, self._tries = True, (PEEK_RETRIES if last else 0)
        back = self._hand_back()
        self._mark("clock_hold", step="peek_end", seconds=round(took, 2), **({} if back else {"back": False}))

    def _hand_back(self) -> bool:
        """Pause the game again (or, when the last deciding hold ended under the peek, leave it
        as that hold would have). False when a command was not acknowledged: tried again every
        PEEK_RETRY_S, PEEK_RETRIES times, and the peek's file stays until then."""
        try:
            with self._locked():
                if self._held_by_us():
                    state, _ = self.clock.pause_now()
                    if not state.paused:
                        self.clock.settle(True)
                    if self.speed != 1 and self._shared().get("slowed"):
                        self.clock.set_speed(1)        # what the record's ``slowed`` means
                else:
                    shared = self._shared()
                    applying = any(o.get("phase") == "apply" for o in self._others())
                    if applying and shared.get("ours") and shared.get("slowed") and self.speed != 1:
                        self.clock.set_speed(1)        # a hold is delivering its orders: its speed
                    self._release()                    # nobody left: the game as it was found
                _remove(self._file())
        except ClockRefused as exc:
            self._tries += 1
            if self._tries < PEEK_RETRIES:
                self._log(f"clock peek {self.name}: could not hand the clock back ({exc}); trying again")
                self._start_timer(PEEK_RETRY_S)
            else:
                self._log(f"clock peek {self.name}: could not hand the clock back ({exc}); given up, "
                          "the holds and the sweep have it from here")
                self._owed = False
                _remove(self._file())
            return False
        self._owed = False
        return True

    def _overdue(self, generation: int | None = None) -> None:
        with self._lock:
            if generation is not None and generation != self._generation:
                return
            if self._open:
                self._log(f"clock peek {self.name}: open for its {self.max_s:.0f} s; pausing again")
                self._open = 0
                self._close()
            elif self._owed:
                self._hand_back()

    def close(self) -> None:
        with self._lock:
            if self._open:
                self._open = 0
                self._close(last=True)
            elif self._owed:
                self._tries = PEEK_RETRIES             # the process is ending: one last try
                self._hand_back()

    def __enter__(self) -> bool:
        return self.open()

    def __exit__(self, *exc) -> None:
        self.shut()


# --- the model's tool ---------------------------------------------------------------------------

#: A pause the model asks for ends by itself: with nobody at the clock, a game left paused never
#: wakes the model again (its wakes come from the running game).
TOOL_PAUSE_S, TOOL_PAUSE_MAX_S = 120, 600


class ClockTool:
    """The ``game_clock`` tool of one country: status, pause, resume, set_speed.

    ``call(args) -> (ok, text)``. Refused, with the reason, when a person owns the clock or the
    command DLL is not attached (Clock's own rule; the tool is also not offered then). A pause is
    a hold like the harness's own (a file in ``folder``), so it ends after ``seconds``, is lifted
    if this process dies, and never resumes a game that another country is still deciding in."""

    def __init__(self, clock: Clock, tag: str, folder: Path, *, log: Callable[[str], None] | None = None,
                 mark: Callable[..., None] | None = None, hold_cls=None, allow: str = "full",
                 why_not_pause: str = ""):
        self.clock, self.tag, self.folder = clock, tag.upper(), Path(folder)
        #: what the pause setting lets the model do (pausing.tool, #854): "full" pauses and
        #: resumes, "speed" only reads the clock and sets the speed
        self.allow = allow
        self.why_not_pause = why_not_pause
        self._log, self._mark = log, mark
        self._hold_cls = hold_cls or ClockHold
        self._hold: ClockHold | None = None
        self._lock = threading.Lock()

    def call(self, args: dict) -> tuple[bool, str]:
        action = str((args or {}).get("action") or "")
        why = self.clock.why_not()
        if why:
            return False, why
        if action in ("pause", "resume") and self.allow != "full":
            return False, (self.why_not_pause or "pausing the game is not yours in this game's "
                           "pause setting") + "; status and set_speed still work"
        with self._lock:
            try:
                if action == "status":
                    return True, f"The game is {self.clock.state().text()}."
                if action == "pause":
                    return self._pause(args.get("seconds", TOOL_PAUSE_S))
                if action == "resume":
                    return self._resume()
                if action == "set_speed":
                    return self._speed(args.get("speed"))
            except ClockRefused as exc:
                return False, str(exc)
        return False, "action is status, pause, resume or set_speed"

    def _pause(self, seconds) -> tuple[bool, str]:
        if (not isinstance(seconds, int) or isinstance(seconds, bool)
                or not 1 <= seconds <= TOOL_PAUSE_MAX_S):
            return False, f"pause takes seconds: 1 to {TOOL_PAUSE_MAX_S}"
        if self._hold is not None and self._hold.holding:
            self._hold.end()
        hold = self._hold_cls(self.clock, f"{self.tag.lower()}-tool", self.folder, mode=PAUSE,
                              max_s=float(seconds), log=self._log, mark=self._mark)
        if not hold.begin("asked for by the model"):
            return False, "the game could not be paused now"
        self._hold = hold
        if hold.stopped:
            return True, (f"The game is paused. It runs again in {seconds} s, or when you resume it; "
                          "while another country decides it stays paused.")
        return True, ("The game was already paused (it is held while a country decides, or it is the "
                      f"game's own pause). Your pause is counted for {seconds} s too.")

    def _resume(self) -> tuple[bool, str]:
        if self._hold is not None and self._hold.holding:
            self._hold.end()
        self._hold = None
        self.folder.mkdir(parents=True, exist_ok=True)
        with _DirLock(self.folder / "lock"):
            held = thinking(self.folder)
        if held:
            return False, ("the game is held paused while a country decides; it runs again when "
                           "its orders are in")
        self.clock.resume()
        state = self.clock.state()
        return True, f"The game is {state.text()}."

    def _speed(self, speed) -> tuple[bool, str]:
        if not isinstance(speed, int) or isinstance(speed, bool) or speed not in SPEEDS:
            return False, "set_speed takes speed: 1 (slowest) to 5"
        from .pacer import asked

        self.folder.mkdir(parents=True, exist_ok=True)
        with _DirLock(self.folder / "lock"):
            path = self.folder / "state.json"
            try:
                shared = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                shared = {}
            if shared.get("game") != self.clock.game_id():
                shared = {}
            if shared.get("ours") and live_holds(self.folder):
                # a hold is on: this is the speed it puts back when it ends
                shared["speed"] = speed
                _write_whole(path, shared)
                if shared.get("slowed") or shared.get("mode") == SLOW:
                    asked(self.folder, speed)
                    return True, (f"The game speed will be {speed} once the orders being delivered "
                                  "are in (it runs at the slowest speed until then).")
            self.clock.set_speed(speed)
            asked(self.folder, speed)           # the pacer's top speed from here (#1567)
        return True, f"The game speed is {speed}."

    def close(self) -> None:
        with self._lock:
            if self._hold is not None and self._hold.holding:
                self._hold.end()
            self._hold = None


# --- from a terminal: the clock of a play-ai session, with no key and no click --------------------


def for_session(run: Path, *, dll: Path | None = None, user_dir: Path | None = None,
                log: Callable[[str], None] | None = None, link_fn=None) -> Clock:
    """The clock of the play-ai session in folder ``run`` (``hoi4-harness clock``): the session's
    own ``session.json`` says whose clock it is, which command DLL it uses and where its saves
    are; ``dll`` and ``user_dir`` override the last two. ClockRefused when the folder is not a
    session, when it has no command DLL, or (through every method) when a person owns the clock.

    This is how a rehearsal pauses, resumes, sets the speed and saves: a key sent to the game's
    window is not (no_input.py)."""
    run = Path(run)
    try:
        session = json.loads((run / "session.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ClockRefused(f"{run} is not a play-ai session folder (session.json: "
                           f"{type(exc).__name__})") from exc
    dll = Path(dll) if dll else (Path(session["command_dll"]) if session.get("command_dll") else None)
    if dll is None or not dll.is_file():
        raise ClockRefused("this session has no command DLL (play-ai --command-dll): the clock "
                           "is the person's to set, in the game")
    user = Path(user_dir) if user_dir else (Path(session["user_dir"]) if session.get("user_dir")
                                             else None)

    def save() -> Path | None:
        if user is None:
            return None
        from .fresh_save import newest_save

        return newest_save(user / "save games")          # never the file being written (#1467)

    if user is not None:      # its save puts a person's own autosave back (#1090)
        from . import save_guard

        save_guard.configure(user / "save games" / "autosave.hoi4",
                             person=bool(session.get("me")))
    link = (link_fn or cmdchannel.Link)([run / "pids.json"], save, dll, log=log)
    owner = session.get("clock_owner") or owner_for(session.get("me"))
    return Clock(link.channel, owner, game=lambda: link.pid)
