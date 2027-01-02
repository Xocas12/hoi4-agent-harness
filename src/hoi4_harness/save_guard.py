"""The one path every harness save goes through (#1090).

The harness asks the game for a save through the command DLL (``CAutosave``: no key, no menu):
micro tactical (as often as once a minute), prodcmd, deskcmd, the clock's ``save``, the fresh
save of #1082. The game writes it as ``save games/autosave.hoi4``. When a person plays, that file
is their own autosave. Every post of ``CAutosave`` goes through :func:`guarded`
(tests/test_1090_save_guard.py fails on one that does not), which with a person playing:

* serialises the saves of every harness process of the game (a lock file in the saves folder,
  never seen without its owner's pid: #1158; one left by a dead process, or older than
  ``STALE_S``, is taken over, and only that one);
* before the post, writes down the person's autosave (a copy, ``autosave.hoi4.llmb-held``, and a
  record, ``autosave.hoi4.llmb-held.json``, with its time and, once written, the stamp of ours);
  neither name ends in ``.hoi4``, so neither shows in the game's load list;
* waits until the harness's save is whole, copies it to ``llmb_fresh.hoi4`` (one file, reused,
  the newest save on disk, so the readers take it), and puts the person's autosave back byte for
  byte with its own time; with no autosave before, ours is removed;
* never puts the older copy over a save that is not ours: when the game wrote its own autosave
  meanwhile, the stamp differs and the game's stays;
* a save slower than the wait: the caller hears "not written", the lock is let go, and the held
  copy and its record stay. The next guarded save, the session's end or the next start settles
  them: a write that landed within ``LATE_S`` of the post is the first after it, ours by the same
  rule as one in time, so it is copied to ``llmb_fresh.hoi4`` and the person's autosave is put
  back;
* a save slower than the wait is also watched on a thread of its own (``watch_late``), which
  settles it as soon as the autosave changes, or once ``LATE_S`` has passed (#1467);
* after a crash, or a watcher that gave up: the held copy and its record stay. The next guarded
  save, the session's end or the next start settles them: put back when the autosave on disk is
  provably ours (its stamp is the one recorded); still unwritten, kept until ``LATE_S`` has passed;
  gone (the game removed it to rename its new save over it and the rename failed, errno 13,
  #1467), put back; changed by a write later than ``LATE_S`` after the post (or a record without
  the post's time), so not provably ours, that autosave is moved to
  ``autosave_after_harness_<time>.hoi4`` (loadable, with its own time) and the person's is put
  back, and logged. The person's autosave is never lost nor left aside (#1467), and a held copy
  of it is never deleted while it might be the only one.

Nobody playing (``configure(..., person=False)``: a --no-person run): there is no autosave of a
person's to keep, and the save is read where the game writes it. The harness's own requests are
then all the saves the game writes, and every one stops the game for as long as it takes to
write (#1455: four countries' wing and fleet reads took three quarters of the wall time). So
they share (``_unattended``): one save at a time, each written down with the moment just before
its post, and a request takes the newest one when that moment is after the moment the request
needs (:class:`Need`), instead of asking for another. A request that can wait (``spaced``:
the read-back of an order, the standing orders' check) asks for one no sooner than
``HOI4_SAVE_EVERY_S`` seconds after the last save was written, whoever asked for it and also
when the game wrote it by itself, and never while a hold has the game paused for a decision
(#1557). It waits without a lock, and gives up with a reason when its own wait is over first:
it never asks early. A request that cannot wait (the read before an order) is never held back.
``HOI4_SAVE_EVERY_S=0``: every request posts its own save straight through, as before. A
process that never configured the guard counts a person as playing (the safe side), and with a
person nothing is shared or spaced.

Since #1572 (nobody playing only) the sections of every responder's world tree are fed by one
steady save: :func:`steady` asks for a save that can wait, again and again, so one is written
``HOI4_SAVE_EVERY_S`` seconds after the last, asked for by whichever responder finds it due
first; any save asked for meanwhile, for an order, starts that gap again. Every responder runs
it, so one that stops is not missed. The saves the orders ask for cannot wait, so the ones that
can keep to what is left of the budget (``WINDOWS``): while 7 were asked for in the last five
minutes or 42 in the last thirty, a save that can wait is asked for ``SLOW_S`` seconds after
the last one and no sooner (90 s since #1588), and the steady save says in the log when that
holds it back. And a read of production, requests, intelligence or diplomacy
(:func:`recent`) takes the newest save when it was asked for after this process's last post
that could change what the read shows and is no more than ``HOI4_SAVE_RECENT_DAYS`` game days
old: the age is counted in the game's own time, which is what makes a picture old, and the game
can run fast or stand still. An order through the mod counts for the reads its delivery can
change and for no other (``APART``, #1588). Since #1582 the save a wing or fleet order is
placed by is held to such a limit as well (:func:`after`): ``HOI4_SAVE_ORDER_DAYS`` for an
order that names a fleet read from the save, ``HOI4_SAVE_PLAIN_DAYS`` for every other (#1588),
beside its limit in seconds.

Every save asked for, and every request served by a save another one asked for, is said to the
session's log with its purpose (``why``, which names the country), so a run's saves can be
counted by what they were for.

These routes do not share #1082's one-save-a-week limit: tactical micro and the command routes
need a save of now to give their orders, and each already spaces its own asks (micro at most one
per ``HOI4_MICRO_ASK_EVERY_S``, prodcmd its ``fresh_s``). The guard makes them safe.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .shared_read import copy_shared, open_shared

LOG = logging.getLogger(__name__)

KEEP_NAME = "llmb_fresh.hoi4"
HELD_SUFFIX = ".llmb-held"
LOCK_NAME = ".llmb_save.lock"
WAIT_S = 90.0
STALE_S = 180.0
#: How long a watcher waits for a save slower than the caller (wall seconds).
LATE_S = 900.0
#: How long a caller that does not wait waits for another harness save's lock.
NO_WAIT_LOCK_S = 2.0
REPLACE_TRIES = 40           # a reader holding the file open on Windows: retried, 0.25 s apart

_LOCK = threading.RLock()
_CONFIG: dict = {"autosave": None, "person": True, "hour": None}
_EXIT: list = []


@dataclass
class Saved:
    ack: object = None
    #: where the fresh save is to be read: the harness's copy with a person, else the autosave;
    #: None when no save was written (or ``wait=False``: it is still being written)
    path: Path | None = None
    why: str = ""
    #: nobody playing: who asked for the save this request was given, and when (:func:`serves`)
    mark: tuple | None = None
    #: no save was asked for because this request can wait and its own wait ended first
    #: (``why`` says for what): not a failure, the next try may be served
    waiting: bool = False
    #: #1588, with ``waiting``: the budget alone held the request back (the gap since the last
    #: save was over): which of ``WINDOWS`` is full, and the wall time the gap ended
    full: str = ""
    due: float = 0.0


def configure(autosave: Path | None, *, person: bool, log: Callable[[str], None] | None = None,
              holds: Path | None = None, hour: Callable[[], float | None] | None = None) -> None:
    """Set at start by the session (cli, clock.for_session): where the autosave is and whether a
    person plays. Settles what an earlier run left held, and again at the session's end.
    ``log``: where the saves asked for and shared are said (#1557). ``holds``: the session's
    folder of clock holds; a request that can wait asks for no save while one of them has the
    game paused for a decision. ``hour``: the game's hour now (watch.log_hour of game.log), by
    which a save's age is counted in game days (#1572). Each is kept when a later call gives
    none."""
    with _LOCK:
        _CONFIG["autosave"] = Path(autosave) if autosave else None
        _CONFIG["person"] = bool(person)
        if log is not None:
            _CONFIG["log"] = log
        if holds is not None:
            _CONFIG["holds"] = Path(holds)
        if hour is not None:
            _CONFIG["hour"] = hour
        if not _EXIT:
            _EXIT.append(atexit.register(_at_exit))
    if autosave:
        recover(Path(autosave))


def _at_exit() -> None:
    auto = _CONFIG["autosave"]
    if auto is not None:
        try:
            recover(auto, wait_s=1.0)
        except Exception:  # noqa: BLE001 - leaving: the next start settles it
            pass


def _stamp(path: Path):
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _held(autosave: Path) -> tuple[Path, Path]:
    copy = autosave.with_name(autosave.name + HELD_SUFFIX)
    return copy, copy.with_name(copy.name + ".json")


def _ok(ack) -> bool:
    if ack is None or ack is False:
        return False
    return bool(getattr(ack, "posted", True)) and not getattr(ack, "refused", None)


def _replace(src: Path, dst: Path, sleep: Callable[[float], None]) -> None:
    for i in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == REPLACE_TRIES - 1:
                raise
            sleep(0.25)


def _write_json(path: Path, info: dict, sleep: Callable[[float], None]) -> None:
    """A record written whole or not at all: a temporary file, then replaced into place, so no
    reader ever sees it half-written (#1158)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(info), encoding="utf-8")
    _replace(tmp, path, sleep)


def _copy(src: Path, dst: Path, sleep: Callable[[float], None]) -> None:
    """A file copied whole into place (a temporary file, then replaced). The source is read
    through a shared handle, so the game can remove or rename over it meanwhile (#1467)."""
    tmp = dst.with_name(dst.name + ".tmp")
    copy_shared(src, tmp)
    _replace(tmp, dst, sleep)


#: A record that is there but cannot be read: held, by whom and since when unknown.
UNREADABLE = object()


def _read_record(record: Path, sleep: Callable[[float], None]):
    """The record as a dict, None when there is none, UNREADABLE when it is there but cannot be
    read after a few tries (never taken to mean nothing is held)."""
    for i in range(3):
        try:
            info = json.loads(record.read_text(encoding="utf-8"))
            if isinstance(info, dict):
                return info
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            pass
        if i < 2:
            sleep(0.1)
    return UNREADABLE


def _unlink(path: Path) -> None:
    """Remove ``path`` if it can be. The lock is tried again for up to a second: on Windows it
    cannot be removed while another saver reads whose it is (``_judge``), and a lock left behind
    with a live pid keeps every save out for STALE_S (#1463; with nobody playing, four processes
    take this lock every few seconds, #1455)."""
    for left in range(50 if path.name == LOCK_NAME else 1, 0, -1):
        try:
            path.unlink()
            return
        except FileNotFoundError:
            return
        except OSError:
            if left > 1:
                time.sleep(0.02)


# --- the lock between processes -------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    from .clock import _pid_alive as alive

    return alive(pid)


def _create(lock: Path) -> bool:
    """Make the lock with our pid already in it: written to a file of our own, then linked into
    place, so no other saver can ever read it empty (#1158). False when a lock is there. Where
    links are not supported, O_EXCL and a write; a reader then waits out an empty lock."""
    mine = lock.with_name(f"{lock.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        mine.write_text(str(os.getpid()), encoding="utf-8")
        try:
            os.link(mine, lock)
            return True
        except FileExistsError:
            return False
        except OSError:
            pass                                    # no hard links here (FAT, some shares)
    finally:
        _unlink(mine)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    try:
        os.write(fd, str(os.getpid()).encode())
    finally:
        os.close(fd)
    return True


def _judge(lock: Path) -> tuple[int, int] | None:
    """(pid, mtime_ns) of a lock left by a dead process or older than STALE_S; None for a lock to
    wait for: a live owner, one being written (empty), or one that is gone (try again)."""
    try:
        st = lock.stat()
        text = lock.read_text(encoding="utf-8").strip()
    except OSError:
        return None                                 # gone meanwhile: the next try creates it
    old = time.time() - st.st_mtime > STALE_S
    try:
        pid = int(text)
    except ValueError:
        pid = 0
    if old or (pid > 0 and not _pid_alive(pid)):
        return pid, st.st_mtime_ns
    return None                                     # alive, or empty and young: being written


def _take_over(lock: Path, judged: tuple[int, int]) -> None:
    """Remove the stale lock that was judged, and only that one: moved aside under a name of our
    own, then checked; a lock made meanwhile by a live saver is put back where it was."""
    aside = lock.with_name(f"{lock.name}.{os.getpid()}.{threading.get_ident()}.stale")
    try:
        os.rename(lock, aside)
    except OSError:
        return                                      # gone or taken: the next try sees
    try:
        st = aside.stat()
        text = aside.read_text(encoding="utf-8").strip()
    except OSError:
        return
    try:
        pid = int(text)
    except ValueError:
        pid = 0
    if (pid, st.st_mtime_ns) != judged:
        try:
            os.link(aside, lock)                    # a live saver's lock: back where it was
        except OSError:
            # a third saver made a lock meanwhile; the one moved aside belongs to a live saver
            # that will release by name: leave its file aside rather than delete a live lock
            LOG.warning("save guard: a live lock was moved aside during a stale-lock takeover "
                        "and another was made meanwhile (%s)", aside)
            return
    _unlink(aside)


def _take(folder: Path, wait_s: float, clock, sleep) -> Path | None:
    lock = folder / LOCK_NAME
    end = clock() + wait_s
    while True:
        if _create(lock):
            return lock
        judged = _judge(lock)
        if judged is not None:
            _take_over(lock, judged)                # left by a dead process, or overdue
            if _create(lock):
                return lock
        if clock() >= end:
            return None
        sleep(0.25)


# --- the put-back ---------------------------------------------------------------------------------

def _settle(autosave: Path, sleep, *, redo: bool = False) -> str:
    """What a held copy and its record come to. ``redo``: a new guarded save follows at once (it
    copies the autosave again), so an autosave nothing has written yet needs no copy kept."""
    copy, record = _held(autosave)
    info = _read_record(record, sleep)
    if info is UNREADABLE:
        # held, by an unknown save: the person's copy is never put back blind nor dropped
        LOG.warning("save guard: the held-copy record %s cannot be read; the copy goes back", record)
        if copy.exists():
            return _put_back(autosave, copy, record, None, sleep)
        return "left: an unreadable record and no copy"
    if info is None:
        if copy.exists():
            return _put_back(autosave, copy, record, None, sleep)
        return "nothing held"
    now = _stamp(autosave)
    ours = info.get("ours")
    if ours is not None and now is None and info.get("had") and copy.exists():
        return _put_back(autosave, copy, record, info.get("mtime_ns"), sleep)   # gone: #1467
    if ours is not None:
        try:
            if list(now or ()) != list(ours):
                return "left: the autosave on disk is the game's own, newer one"
            if not info.get("had"):
                _unlink(autosave)
                return "removed: there was no autosave before"
            _copy(copy, autosave, sleep)
            os.utime(autosave, ns=(info["mtime_ns"], info["mtime_ns"]))
            return "put back"
        finally:
            _unlink(copy)
            _unlink(record)
    before = info.get("before")
    if now is None and before is not None and info.get("had"):
        # the game removed the autosave to rename its new save over it, and the rename failed
        # (errno 13, #1467), or the file was removed otherwise: nothing is there to keep, so the
        # person's own goes back. Looked at twice, a second apart: never between the game's
        # removal and its rename, which a put-back would make fail.
        sleep(1.0)
        if _stamp(autosave) is None:
            return _put_back(autosave, copy, record, info.get("mtime_ns"), sleep)
        return _settle(autosave, sleep, redo=redo)
    if (now is None and before is None) or (now is not None and before is not None
                                            and list(now) == list(before)):
        # nothing written since the post: the autosave on disk is still the person's own
        if redo or time.time() - float(info.get("posted", 0)) > LATE_S:
            _unlink(copy)
            _unlink(record)
            return "dropped: the autosave was never written over"
        return "pending: the save asked for has not been written yet"
    posted = float(info.get("posted", 0) or 0)
    if now is not None and posted and posted <= now[0] / 1e9 <= posted + LATE_S:
        # the first write after our post, within the time a save can take: ours, as in time
        _copy(autosave, autosave.parent / KEEP_NAME, sleep)
        info["ours"] = list(now)
        _write_json(record, info, sleep)
        return _settle(autosave, sleep)
    if not info.get("had"):
        _unlink(record)
        return "left: an autosave was written that is not provably ours (there was none before)"
    return _put_back(autosave, copy, record, info.get("mtime_ns"), sleep)


def _put_back(autosave: Path, copy: Path, record: Path, mtime_ns, sleep) -> str:
    """The person's copy goes back to ``autosave.hoi4`` (#1467: it is never left aside). An
    autosave on disk that is not provably ours is not written over either: it is moved first to
    ``autosave_after_harness_<time>.hoi4``, with its own time, so both stay loadable."""
    moved = None
    if autosave.exists() and _same(autosave, copy):
        _unlink(copy)                                    # the one on disk is the person's own
        _unlink(record)
        return "left: the autosave on disk is the person's own"
    if autosave.exists():
        moved = autosave.with_name(f"autosave_after_harness_{time.strftime('%Y%m%d-%H%M%S')}.hoi4")
        try:
            _replace(autosave, moved, sleep)
        except OSError as exc:
            LOG.warning("save guard: the person's autosave copy stays at %s: the autosave on disk "
                        "could not be moved aside (%s)", copy, exc)
            return f"kept at {copy}"
    try:
        _replace(copy, autosave, sleep)
        if mtime_ns:
            os.utime(autosave, ns=(mtime_ns, mtime_ns))  # its own time, as before
    except OSError as exc:
        LOG.warning("save guard: the person's autosave copy stays at %s (%s)", copy, exc)
        return f"kept at {copy}"
    _unlink(record)
    if moved is not None:
        LOG.warning("save guard: the autosave changed while a harness save was outstanding and is "
                    "not provably the harness's; it is kept as %s and the person's autosave is "
                    "back in place", moved.name)
        return f"put back; the autosave found is kept as {moved.name}"
    LOG.warning("save guard: the autosave was gone after a harness save (the game's rename of its "
                "save failed, #1467); the person's autosave is back in place")
    return "put back: the autosave was gone"


#: Stops the late-save watchers (:func:`stop_late`); set, they end at once.
_LATE_STOP = threading.Event()
_LATE_THREADS: list[threading.Thread] = []


def _same(a: Path, b: Path) -> bool:
    """Whether two files hold the same bytes (read shared, a megabyte at a time)."""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open_shared(a) as fa, open_shared(b) as fb:
            while True:
                x, y = fa.read(1 << 20), fb.read(1 << 20)
                if x != y:
                    return False
                if not x:
                    return True
    except OSError:
        return False


def watch_late(autosave: Path, before, posted: float, *, stop: threading.Event | None = None,
               wall: Callable[[], float] = time.time, every_s: float = 0.5) -> str:
    """After a save slower than the wait (#1467): settle the held copy as soon as the autosave
    changes, or once ``LATE_S`` has passed, instead of leaving it to the next save or start."""
    stop = stop if stop is not None else _LATE_STOP
    record = _held(autosave)[1]
    while record.exists() and not stop.is_set():
        if _stamp(autosave) != before or wall() - posted > LATE_S:
            said = recover(autosave, wait_s=30.0)
            if not said.startswith(("pending", "left: another")) or wall() - posted > LATE_S + 60:
                return said
        stop.wait(every_s)
    return "stopped" if stop.is_set() else "settled elsewhere"


def stop_late(timeout_s: float = 5.0) -> None:
    """End every late-save watcher of this process (what is held is settled at exit or start)."""
    _LATE_STOP.set()
    try:
        for thread in list(_LATE_THREADS):
            thread.join(timeout_s)
    finally:
        _LATE_THREADS.clear()
        _LATE_STOP.clear()


def recover(autosave: Path, sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic, wait_s: float = 5.0) -> str:
    """Settle a held copy left by a crash or a watcher that gave up. Under the lock, so a save
    another process (or a watcher) is making now is never taken for leftovers."""
    copy, record = _held(autosave)
    if not record.exists() and not copy.exists():
        return "nothing held"
    lock = _take(autosave.parent, wait_s, clock, sleep)
    if lock is None:
        return "left: another harness save is being made"
    try:
        return _settle(autosave, sleep)
    finally:
        _unlink(lock)


# --- nobody playing: one save for every request it can serve (#1455) -------------------------------

#: Seconds from the last save's writing to the next save a request that can wait asks the game
#: for (#1557); every harness save counts, and the game's own. 0: each request posts its own
#: save, exactly as before #1455. (20 s, three in a row first, until #1557: a four-country run
#: asked for 68 saves in 30 minutes, each of them a stop of about 8 s. 60 s until #1572, which
#: keeps one save coming at this distance for every responder's sections. The gap is counted
#: from the last save's writing, about 3 s after it was asked for in the war run of 01-02, so
#: the steady save alone is one every 45 s: 40 in 30 minutes, under that run's limit of 45.)
EVERY_ENV, EVERY_S = "HOI4_SAVE_EVERY_S", 41.0
#: #1572, the budget of the saves that can wait: ``(seconds, saves)``. While that many harness
#: saves were asked for in the last so many seconds (42 in 30 minutes, at two distances), a
#: save that can wait is asked for ``SLOW_S`` after the last one, not the gap: the saves the
#: orders ask for at once are not held, so the steady one gives way to them, and it still
#: comes often enough that no country's sections are left without a save for minutes.
#: (``SLOW_S`` was 120 s until #1588: the longest stretch without a save in the replay of the
#: war run U1573A, 6.6 game days. 90 s costs no save in the replay of either war run.)
WINDOWS = ((300.0, 7), (1800.0, 42))
SLOW_S = 90.0
#: #1572: a read of production, requests, intelligence or diplomacy takes a save asked for at
#: most this many game days ago, and at most ``RECENT_S`` seconds ago whatever the game's speed
#: (a hold can stop the game for longer). At the pace control's 200 game days an hour 2.5 days
#: are 45 s; at the war run's 636 they are 14 s. With no game hour to go by: ``RECENT_BLIND_S``.
RECENT_DAYS_ENV, RECENT_DAYS = "HOI4_SAVE_RECENT_DAYS", 2.5
RECENT_ENV, RECENT_S = "HOI4_SAVE_RECENT_S", 45.0
RECENT_BLIND_S = 15.0
#: #1582: a wing or fleet order is placed by a save asked for at most this many game days ago
#: by the game's own hour, beside the seconds it was always held to (:func:`after`). The steady
#: save comes every 45 s or so, which is 2.5 game days at the pace control's 200 an hour; at the
#: war run's 636 the seconds alone let a save of 12 game days place an order.
#: #1588: this limit is for the orders whose command names a fleet read from the save (an area,
#: a home base). Every other order posts the ids and the values the LLM gave and nothing of the
#: save, which only says whether its units are there: ``PLAIN_DAYS``. At the 273 game days an
#: hour of the war run U1573B 2.5 days are 33 s, less than the gap between two steady saves, so
#: there a steady save alone placed no order at all.
ORDER_DAYS_ENV, ORDER_DAYS = "HOI4_SAVE_ORDER_DAYS", 2.5
PLAIN_DAYS_ENV, PLAIN_DAYS = "HOI4_SAVE_PLAIN_DAYS", 5.0
#: ``0`` (off, no, false) here and no steady save is asked for (:func:`steady`).
BEAT_ENV = "HOI4_SAVE_BEAT"
#: Which posts can change what a read shows (#1572), by the kind of the route that posts. A post
#: made inside ``posting(kind)`` counts for the reads of its own group alone: a wing's mission
#: changes nothing a read of the production lines shows. Every other post counts for every read.
GROUPS = {"airnavy": "air", "production": "production", "requests": "diplomacy",
          "diplomacy": "diplomacy", "intelligence": "intelligence"}
#: #1588: the orders through the mod (baked.deliver_mod) whose delivery cannot change what
#: some reads show, by the order's name: the groups of ``GROUPS`` whose reads go on taking the
#: save they would have taken. An order to units that are there (what a front does, an air
#: mission, a naval priority, a posture) tells the game's AI where they fight: nothing a read
#: of the production lines, of diplomacy, of a request or of the agency shows. ``steer_army``
#: says which divisions the AI builds and what supply it wants, and its production follows
#: that, so a read of the lines still counts it. An answer to events sets the weights of an
#: event's options, which the game takes when the event fires. What the option then gives can
#: be factories, equipment, resources or a spirit that changes output, as it can be a war or a
#: treaty: a read of the lines counts the answer like a read of diplomacy or of a request, and
#: only the agency's read goes on with the save in hand. (The war run U1573B delivered 801
#: answers to events and 337 orders to units in 30 minutes, and each made the next read of the
#: lines or of the agency ask for a save of its own.) A name that is not here counts for every
#: read, as every order through the mod did before.
_TO_UNITS = ("set_front_order", "set_region_order", "air_mission", "naval_mission_priority",
             "naval_invasion_priority", "invasion_sea_control", "navy_reflex", "steer_navy",
             "set_ai_posture")
APART: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(_TO_UNITS, ("production", "diplomacy", "intelligence")),
    "steer_army": ("diplomacy", "intelligence"),
    "answer_events": ("intelligence",),
}
#: The kinds of route whose reads take a save that is a few game days old (:func:`recent`).
SHARING = ("production", "requests", "diplomacy", "intelligence")
#: The read before an order takes a save asked for at most this long ago (:func:`since_post`).
FRESH_S = 30.0
#: A save whose writing has not begun this long after it was asked for is given up by the requests
#: waiting for it: the next one asks again.
FLIGHT_S = 30.0
ASKED_NAME = ".llmb_save.asked.json"


@dataclass(frozen=True)
class Need:
    """A moment: a save serves a request when it was asked for after it. ``tick`` is the process's
    own count of its posts and asks, exact for a save it asked for itself. A save another process
    asked for is told by the clocks, the wall clock and the monotonic one, and both must say
    "after": a wall clock set back between the two moments never makes an older save look newer.
    ``fresh``: the wall time before which a save is too old for the request whatever else holds.
    ``hour``: the game hour before which it is too old (#1572); a save whose game hour was not
    written down is then too old before the wall time ``blind``."""
    tick: int
    wall: float
    mono: float
    fresh: float = float("-inf")
    hour: float = float("-inf")
    blind: float = float("-inf")


@dataclass(frozen=True)
class Shared:
    """The ack of a request served by a save another request asked for: nothing was posted for
    it. ``asked``: the wall time that save was asked for."""
    asked: float = 0.0
    posted: bool = True
    refused: str | None = None
    seq: int = 0
    line: str = ""


class _Process:
    """What one process knows of itself: its count of posts and asks, its last post, and the
    autosave's stamp when it last saw it written and still."""

    def __init__(self):
        self.who = f"{os.getpid()}.{time.time_ns()}.{id(self)}"
        self.lock = threading.Lock()
        self.ticks = 0
        self.posted: Need | None = None
        #: the last post of each group of GROUPS ('' for a post of no group), #1572
        self.by: dict[str, Need] = {}
        #: #1588: the last order through the mod that leaves these groups' reads as they are
        #: (a value of ``APART``)
        self.apart: dict[tuple[str, ...], Need] = {}
        self.still = None


_ME = _Process()
#: The group of the route that posts in this thread now (``posting``).
_KIND = threading.local()
#: The clocks a moment is read from.
_WALL: Callable[[], float] = time.time
_MONO: Callable[[], float] = time.monotonic


def every() -> float:
    """The spacing in force, in seconds (``HOI4_SAVE_EVERY_S``); 0: nothing is shared or spaced."""
    raw = os.environ.get(EVERY_ENV, "").strip()
    try:
        return max(0.0, float(raw)) if raw else EVERY_S
    except ValueError:
        return EVERY_S


def _tick() -> Need:
    me = _ME
    with me.lock:
        me.ticks += 1
        return Need(me.ticks, _WALL(), _MONO())


def now() -> Need:
    """From now on: what the read after an order passes, once the order is acknowledged."""
    return _tick()


def posted(name: str | None = None) -> None:
    """This process has just posted something that can change the game (a command through the
    DLL, an order through the mod): :func:`since_post` takes no save asked for before it, and
    :func:`recent` none when the post is of the read's own group or of no group. ``name``
    (#1588): the order that went through the mod; one of ``APART`` counts for no read of the
    groups it leaves as they are. A post inside :func:`posting` is its route's, whatever the
    name."""
    me = _ME
    group = getattr(_KIND, "group", "")
    left = APART.get(str(name or ""), ()) if not group else ()
    with me.lock:
        me.ticks += 1
        me.posted = Need(me.ticks, _WALL(), _MONO())
        if left:
            me.apart[left] = me.posted
        else:
            me.by[group] = me.posted


@contextlib.contextmanager
def posting(kind: str):
    """Around a route's post (#1572): what is posted inside counts for the reads of the
    route's own group only (``GROUPS``); a kind that is in no group changes nothing."""
    before, _KIND.group = getattr(_KIND, "group", ""), GROUPS.get(kind, "")
    try:
        yield
    finally:
        _KIND.group = before


def _number(env: str, default: float) -> float:
    raw = os.environ.get(env, "").strip()
    try:
        return max(0.0, float(raw)) if raw else default
    except ValueError:
        return default


def game_hour() -> float | None:
    """The game's hour now, from the session's source (``configure(hour=...)``); None without
    one, and when it cannot say."""
    source = _CONFIG.get("hour")
    if source is None:
        return None
    try:
        hour = source()
    except Exception:  # noqa: BLE001 - no hour: the age is counted in seconds alone
        return None
    return float(hour) if hour is not None else None


def recent(kind: str, after: Need | None = None) -> Need:
    """What a read of production, requests, intelligence or diplomacy passes (#1572): after
    this process's last post that could change what a read of ``kind`` shows (one of its own
    group, or of no group, but for an order through the mod that leaves this group's reads as
    they are, ``APART``; every post, for a kind that is in no group), asked for at most
    ``HOI4_SAVE_RECENT_DAYS`` game days and ``HOI4_SAVE_RECENT_S`` seconds ago. The game's
    hour not known: at most ``RECENT_BLIND_S`` seconds ago. ``after``: a moment of this
    process the save must also have been asked for after (a request heard of since)."""
    me, group = _ME, GROUPS.get(kind, "")
    with me.lock:
        lasts = [need for of, need in me.by.items() if of in ("", group)] if group else (
            [me.posted] if me.posted is not None else [])
        if group:
            lasts += [need for left, need in me.apart.items() if group not in left]
    if after is not None:
        lasts.append(after)
    last = max(lasts, key=lambda need: need.tick, default=None)
    wall, hour = _WALL(), game_hour()
    blind = wall - RECENT_BLIND_S
    if hour is None:
        fresh, since = blind, float("-inf")
    else:
        fresh = wall - _number(RECENT_ENV, RECENT_S)
        since = hour - 24.0 * _number(RECENT_DAYS_ENV, RECENT_DAYS)
    if last is None:
        return Need(0, float("-inf"), float("-inf"), fresh, since, blind)
    return Need(last.tick, last.wall, last.mono, fresh, since, blind)


def since_post(fresh_s: float = FRESH_S) -> Need:
    """After this process's last post, and asked for at most ``fresh_s`` seconds ago: what the
    read before an order passes. One process posts for a country (its responder), so a save
    asked for after that is newer than every post that could have changed the country's units."""
    me = _ME
    with me.lock:
        last = me.posted
    fresh = _WALL() - fresh_s
    if last is None:
        return Need(0, float("-inf"), float("-inf"), fresh)
    return Need(last.tick, last.wall, last.mono, fresh)


def order_days() -> float:
    """The age in game days up to which a save places a wing or fleet order that names a
    fleet read from it (``HOI4_SAVE_ORDER_DAYS``, #1582)."""
    return _number(ORDER_DAYS_ENV, ORDER_DAYS)


def plain_days() -> float:
    """The age in game days up to which a save places a wing or fleet order that posts
    nothing read from it (``HOI4_SAVE_PLAIN_DAYS``, #1588)."""
    return _number(PLAIN_DAYS_ENV, PLAIN_DAYS)


def after(moment: Need | None, fresh_s: float, days: float | None = None) -> Need:
    """After ``moment`` (any time, when None) and asked for at most ``fresh_s`` seconds ago:
    what a read passes that may be placed by the newest save when that one is new enough
    (#1557: the read before a wing or fleet order). ``days`` (#1582): and at most that many
    game days ago, while the game's hour is known (``configure(hour=...)``); a save whose own
    game hour nobody wrote down is then new enough for ``RECENT_BLIND_S`` seconds only.
    Without the game's hour the seconds decide alone, as before."""
    wall = _WALL()
    hour = game_hour() if days is not None else None
    since, blind = float("-inf"), float("-inf")
    if hour is not None:
        since, blind = hour - 24.0 * days, wall - RECENT_BLIND_S
    if moment is None:
        return Need(0, float("-inf"), float("-inf"), wall - fresh_s, since, blind)
    return Need(moment.tick, moment.wall, moment.mono, wall - fresh_s, since, blind)


def shared_age(saved: Saved) -> float | None:
    """Seconds since the save ``saved`` was read from was asked for, when another request asked
    for it; None when it is this request's own."""
    if not isinstance(saved.ack, Shared):
        return None
    return max(0.0, _WALL() - saved.ack.asked)


def _asked(record: Path, sleep) -> dict | None:
    """The last save asked for, as it was written down; None when there is nothing to go by."""
    info = _read_record(record, sleep)
    if not isinstance(info, dict):
        return None
    try:
        before, hour = info.get("before"), info.get("hour")
        return {"who": str(info["who"]), "tick": int(info["tick"]), "wall": float(info["wall"]),
                "mono": float(info["mono"]), "why": str(info.get("why") or ""),
                "before": (int(before[0]), int(before[1])) if before else None,
                "hour": float(hour) if hour is not None else None,
                "lately": [float(at) for at in info.get("lately") or ()]}
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def _serves(info: dict, need: Need) -> bool:
    """Whether the save written down as ``info`` was asked for after ``need``."""
    if info["wall"] < need.fresh:
        return False
    if need.hour > float("-inf"):
        # #1572: the age in game days; a save whose game hour nobody wrote down by the clock
        hour = info.get("hour")
        if hour is not None and hour < need.hour or hour is None and info["wall"] < need.blind:
            return False
    if info["who"] == _ME.who:
        return info["tick"] > need.tick
    return info["wall"] > need.wall and info["mono"] > need.mono


def serves(saved: Saved, need: Need) -> bool:
    """Whether the save ``saved`` was read from was asked for after ``need``. False when it is
    not known who asked for it (a person's game, a save nobody waited for)."""
    m = saved.mark
    return m is not None and _serves({"who": m[0], "tick": m[1], "wall": m[2], "mono": m[3]}, need)


def _say(line: str) -> None:
    log = _CONFIG.get("log")
    if log is None:
        return
    try:
        log(line)
    except Exception:  # noqa: BLE001 - a line for the log is never a reason to lose a save
        pass


def _paused() -> bool:
    """Whether a hold has the game stopped or slowed for a decision now: one of this process
    (from its begin to its end, its orders going out included), or one of another country's
    responder that is deciding (the session's folder of holds, ``configure(holds=...)``)."""
    try:
        from .clock import holding_here, thinking

        if holding_here():
            return True
        folder = _CONFIG.get("holds")
        return folder is not None and thinking(folder)
    except Exception:  # noqa: BLE001 - a guess at worst: the request waits for the gap alone
        return False


def _room(info: dict | None) -> tuple[float, str]:
    """``(when, why)``: the wall time from which one more save that can wait keeps the
    harness's saves inside every one of ``WINDOWS`` (#1572), and which of them is full until
    then; ``(-inf, '')`` while none is. A time from the future says nothing, as in :func:`_due`."""
    wall = _WALL()
    lately = sorted(at for at in (info or {}).get("lately") or () if at <= wall + 5.0)
    when, why = float("-inf"), ""
    for seconds, most in WINDOWS:
        if len(lately) >= most and lately[-most] + seconds > when:
            when, why = lately[-most] + seconds, f"{most} were asked for in the last {seconds:.0f} s"
    return when, why


def _due(info: dict | None, autosave: Path, gap: float) -> float:
    """The wall time from which a request that can wait may ask for a save: ``gap`` after the
    last one was asked for by any harness process and after the autosave was last written,
    whoever wrote it (the game's own autosave counts). A time from the future says nothing (a
    wall clock set back never holds a save off for longer than the gap)."""
    last = info["wall"] if info is not None and info["wall"] <= _WALL() + 5.0 else float("-inf")
    stamp = _stamp(autosave)
    if stamp is not None and stamp[0] / 1e9 <= _WALL() + 5.0:
        last = max(last, stamp[0] / 1e9)
    return last + gap


def _given_up(asked: float) -> bool:
    return not -5.0 <= _WALL() - asked < FLIGHT_S


def _still(autosave: Path, sleep) -> tuple[bool, object]:
    """``(True, stamp)`` when nothing is writing the autosave: the stamp this process last saw
    written and still, or one read twice half a second apart; ``(False, None)`` while it
    changes."""
    first = _stamp(autosave)
    if first is None or first == _ME.still:
        return True, first
    sleep(0.5)
    if _stamp(autosave) != first:
        return False, None
    _ME.still = first
    return True, first


def _lands(autosave: Path, before, asked: float, left: float, clock, sleep, *, mine: bool) -> bool:
    """Wait until the autosave is written after ``before`` and no longer growing: the same new
    stamp twice, half a second apart, or the one this process last saw still. False when that
    takes more than ``left`` seconds; for a save another request asked for (``mine`` False),
    also when its writing has not begun FLIGHT_S after it was asked for."""
    end, last = clock() + left, None
    while True:
        at = _stamp(autosave)
        if at is not None and at != before:
            if at == last or at == _ME.still:
                _ME.still = at
                return True
        elif not mine and _given_up(asked):
            return False
        if clock() >= end:
            return False
        last = at
        sleep(0.5)


def _unsent(exc: BaseException | None) -> bool:
    """Whether a post that raised sent nothing to the game: the channel was not ready, or the
    pipe could not be written. Anything else may have been sent (an ack that came late)."""
    from .cmdchannel import NotReady

    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, (NotReady, OSError)):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def _note(record: Path, mark: Need, before, why: str, sleep, last: dict | None = None) -> None:
    """Write down the save just asked for: by whom, when, what for, the autosave's stamp
    before it, the game's hour, and when the saves before it were asked for (``last``: the
    record it replaces), as many as ``_room`` counts."""
    keep = max(most for _seconds, most in WINDOWS) - 1
    lately = [at for at in (last or {}).get("lately") or () if at <= mark.wall][-keep:]
    info = {"who": _ME.who, "tick": mark.tick, "wall": mark.wall, "mono": mark.mono,
            "before": list(before) if before is not None else None, "why": why,
            "hour": game_hour(), "lately": lately + [mark.wall]}
    tmp = record.with_name(f"{record.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(info), encoding="utf-8")
        _replace(tmp, record, sleep)
    except OSError as exc:
        _unlink(tmp)
        LOG.warning("save guard: the save asked for could not be written down (%s)", exc)


def _unattended(post: Callable[[], object], autosave: Path, *, wait: bool, wait_s: float, clock,
                sleep, need: Need | None, spaced: bool, why: str = "", quiet: bool = False) -> Saved:
    """Nobody plays (#1455). One save at a time: the next is asked for only once the one before
    it is written, so the write a request waits for is the one it asked for, never an earlier
    one. Each is written down (``ASKED_NAME``, in the saves folder) with the moment just before
    its post, and a request takes the newest one when that moment is after ``need`` (now, when
    none is given). A ``spaced`` request can wait (#1557): it asks no sooner than the gap after
    the last save's writing and not while a hold has the game paused, holds no lock while it
    waits, and comes back with nothing and the reason when ``wait_s`` is over first. A request
    that does not wait takes the save that is on its way. Never longer than ``wait_s`` in all."""
    need = need if need is not None else now()
    gap, record = every(), autosave.parent / ASKED_NAME
    end, began = clock() + wait_s, _MONO()
    what = why or "a request that gave no purpose"
    lost = None                                  # the save this request gave up waiting for
    while True:
        info = _asked(record, sleep)
        begun = info is not None and _stamp(autosave) != info["before"]
        coming = info is not None and not begun and not _given_up(info["wall"])
        if info is not None and (begun or coming) and _serves(info, need) \
                and (info["who"], info["tick"]) != lost:
            ack = Shared(info["wall"])           # asked for after the moment needed: this one's too
            mark = (info["who"], info["tick"], info["wall"], info["mono"])
            theirs = info["why"] or "a request that gave no purpose"
            if not wait:
                if not quiet:
                    _say(f"save shared: {what} takes the one on its way, asked for {theirs}")
                return Saved(ack, None, mark=mark)
            if _lands(autosave, info["before"], info["wall"], end - clock(), clock, sleep, mine=False):
                if not quiet:
                    _say(f"save shared: {what} takes the one asked for "
                         f"{max(0.0, _WALL() - info['wall']):.0f} s ago for {theirs}")
                return Saved(ack, autosave, mark=mark)
            if clock() >= end:
                return Saved(ack, None, mark=mark)
            lost = info["who"], info["tick"]     # never written: asked for again below
            continue
        if coming:
            if not wait:
                return Saved(Shared(info["wall"]), None)
            if clock() >= end:
                return Saved(None, None, "another harness save is still being written")
            sleep(0.5)                           # asked for before the moment needed: after it
            continue
        if spaced and gap > 0:
            due, (room, full) = _due(info, autosave, gap), _room(info)
            # the budget is used up: the slow pace, until a place in it is free again
            slow = min(room, due - gap + max(gap, SLOW_S))
            left = max(due, slow) - _WALL()
            held = "a hold has the game paused for a decision" if _paused() else ""
            if held or left > 0:
                if not wait or clock() >= end:
                    # #1588: the gap is over and the budget alone holds it (the steady save
                    # says so in the log)
                    by_budget = not held and due < slow and _WALL() >= due
                    return Saved(None, None, "no save was asked for yet: " + (
                        held or (f"the last one was written less than {gap:.0f} s ago" if due >= slow
                                 else f"{full}, so one that can wait comes {max(gap, SLOW_S):.0f} s "
                                      "after the last")),
                        waiting=True, full=full if by_budget else "", due=due if by_budget else 0.0)
                sleep(min(0.5, max(0.05, left)) if not held else 0.5)
                continue
        lock = _take(autosave.parent, min(1.0, max(0.0, end - clock())) if wait else NO_WAIT_LOCK_S,
                     clock, sleep)
        if lock is None:
            if not wait or clock() >= end:
                return Saved(None, None, "another harness save is being asked for")
            continue
        try:
            again = _asked(record, sleep)
            if (again and (again["who"], again["tick"])) != (info and (info["who"], info["tick"])):
                continue                         # one was asked for meanwhile: it may serve
            still, before = _still(autosave, sleep)
            if not still:
                if not wait:
                    return Saved(Shared(), None)  # one is being written now
                if clock() >= end:
                    return Saved(None, None, "another harness save is still being written")
                continue
            last = _due(info, autosave, 0.0)
            mark = _tick()
            try:
                ack = post()
            except BaseException as exc:
                if not _unsent(exc):
                    _note(record, mark, before, why, sleep, again)
                raise
            if not _ok(ack):
                return Saved(ack, None, "the game did not take the save request")
            _note(record, mark, before, why, sleep, again)
        finally:
            _unlink(lock)
        _say(f"save asked for: {what} (" + (
            f"it could wait, and did for {_MONO() - began:.0f} s" if spaced and gap > 0 else "at once") + (
            f"; the last one was written {max(0.0, mark.wall - last):.0f} s ago)" if last > float("-inf")
            else "; the first in this folder)"))
        mine = (_ME.who, mark.tick, mark.wall, mark.mono)
        if not wait:
            return Saved(ack, None, mark=mine)
        written = _lands(autosave, before, mark.wall, end - clock(), clock, sleep, mine=True)
        return Saved(ack, autosave if written else None, mark=mine)


# --- the steady save (#1572) ------------------------------------------------------------------------

#: Seconds between two looks of the steady save at whether one is due, and the pause after a
#: post the game did not take (a menu, a loading screen) or could not be sent.
STEADY_LOOK_S, STEADY_BACK_OFF_S = 1.0, 10.0
#: #1588: while its budget holds the steady save back, how often the log says how many times
#: it did (seconds).
STEADY_SAY_S = 300.0


def steady_on() -> bool:
    """Whether the steady save is asked for at all: nobody plays (with a person at a country
    no save is ever asked for that an order or a read did not need), the saves are shared and
    spaced (``HOI4_SAVE_EVERY_S`` is not 0), and ``HOI4_SAVE_BEAT`` does not say off."""
    return (not _CONFIG["person"] and _CONFIG["autosave"] is not None and every() > 0
            and (os.environ.get(BEAT_ENV) or "").strip().lower() not in ("0", "off", "no", "false"))


def _off_why() -> str:
    """Why no steady save is asked for while :func:`steady_on` says it is off."""
    if _CONFIG["person"]:
        return "a person plays a country"
    if _CONFIG["autosave"] is None:
        return "the session has no saves folder"
    if every() <= 0:
        return f"{EVERY_ENV} is 0"
    return f"{BEAT_ENV} says off"


def not_steady(why: str = "") -> None:
    """#1588: say in the log, once, that this responder asks for no steady save, and why
    (``why`` when the caller knows: a session with no command DLL to ask through)."""
    _say(f"steady save: not asked for by this responder: {why or _off_why()}")


class Held:
    """#1588: what the steady save says of its budget, for one responder's looks. The war run
    U1573B's budget was full from start to end: the steady save came twice in 30 minutes, and
    the log had no line to say why. Said once when the budget first holds a save back that
    the gap had made due; then every ``STEADY_SAY_S`` seconds how many times it did since;
    and once more when such a stretch has passed without any."""

    def __init__(self, say: Callable[[str], None] | None = None,
                 clock: Callable[[], float] | None = None):
        self.say, self.clock = say or _say, clock or (lambda: _MONO())
        self.held = False                       # the log was told that the budget holds it back
        self.since = self.clock()               # the stretch being counted began
        self.times = 0                          # saves the gap made due and the budget held, in it
        self.due = None                         # the last such save's due time: each counts once

    def look(self, saved: Saved | None) -> None:
        now = self.clock()
        if saved is not None and saved.waiting and saved.full and saved.due != self.due:
            self.due = saved.due
            self.times += 1
            if not self.held:
                self.held, self.since, self.times = True, now, 1
                self.say(f"steady save: held back by its budget: {saved.full}, so it comes when "
                         f"a place is free again, {max(every(), SLOW_S):.0f} s after the last "
                         f"save at the latest, and not {every():.0f} s after it")
                return
        if self.held and now - self.since >= STEADY_SAY_S:
            if self.times:
                self.say(f"steady save: held back by its budget {self.times} time(s) in the last "
                         f"{now - self.since:.0f} s")
            else:
                self.held = False
                self.say(f"steady save: no longer held back by its budget (not once in the last "
                         f"{now - self.since:.0f} s)")
            self.since, self.times = now, 0


def steady_once(post: Callable[[], object], why: str, **kw) -> Saved | None:
    """One look of the steady save: a save that can wait, asked for now when one is due (the
    gap after the last save, whoever asked for that one, no hold pausing the game, room in the
    budget of ``WINDOWS`` or ``SLOW_S`` since the last save) and not waited for. None while it
    is off."""
    if not steady_on():
        return None
    return guarded(post, wait=False, need=now(), spaced=True, why=why, quiet=True, **kw)


def steady(post: Callable[[], object], stop: threading.Event, why: str) -> None:
    """Keep the session's steady save going until ``stop`` (#1572): every responder's world
    tree builds its sections from the newest save, and the game writes one file for all of
    them, so one save every ``HOI4_SAVE_EVERY_S`` seconds keeps every country's sections that
    young. Every responder runs this. Whichever finds a save due first asks for it, under the
    saves' lock, and the others see it in the record and ask for none, so when the one that
    asked last has stopped, another asks at its next look, within a second of the gap's end.
    A save asked for by anything else (an order's read) starts the gap again."""
    said, on = Held(), steady_on()
    if on:
        _say(f"steady save: on for this responder ({why}): {every():.0f} s after the last "
             f"save, whoever asked for that one, and {max(every(), SLOW_S):.0f} s after it at "
             "the latest while " + " or ".join(
                 f"{most} were asked for in the last {seconds:.0f} s" for seconds, most in WINDOWS))
    else:
        not_steady()
    while not stop.is_set():
        pause = STEADY_LOOK_S
        try:
            saved = steady_once(post, why)
            if saved is not None and saved.ack is not None and not _ok(saved.ack):
                pause = STEADY_BACK_OFF_S
            said.look(saved)
        except Exception as exc:  # noqa: BLE001 - not sent, or the record could not be read: later
            LOG.debug("save guard: the steady save was not asked for (%s)", exc)
            pause = STEADY_BACK_OFF_S
        stop.wait(pause)
    if on:
        _say("steady save: off for this responder, which is closing (the other responders' go on)")


def start_steady(post: Callable[[], object], why: str) -> threading.Event | None:
    """Run :func:`steady` on a thread of its own and give back the event that stops it. None,
    and no thread, when a person plays."""
    if _CONFIG["person"]:
        not_steady()
        return None
    stop = threading.Event()
    threading.Thread(target=steady, args=(post, stop, why), name="save-steady", daemon=True).start()
    return stop


# --- the one path -----------------------------------------------------------------------------------

def guarded(post: Callable[[], object], *, autosave: Path | None = None, person: bool | None = None,
            wait: bool = True, wait_s: float = WAIT_S, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep, keep: Path | None = None,
            need: Need | None = None, spaced: bool = False, why: str = "",
            quiet: bool = False) -> Saved:
    """Post a save (``post()`` returns the ack) the safe way. ``wait``: until it is whole, and the
    path to read it from; else the rest runs on a thread and the path is None. With nobody
    playing (#1455): ``need`` is the moment the save must have been asked for after (now, when
    none is given), a save another request asked for since then serves (its ack is a
    :class:`Shared`), and a ``spaced`` request is one that can wait for the gap (#1557: it
    never asks early, and says why when it comes back with nothing). ``why``: what the save is
    for, with the country ("GER's read before a wing order"), for the log. ``quiet``: a request
    served by another's save is not said (the steady save's, once a second)."""
    autosave = Path(autosave) if autosave else _CONFIG["autosave"]
    person = _CONFIG["person"] if person is None else bool(person)
    # no saves folder yet: no autosave of the person's to lose (and nowhere for the lock)
    if autosave is None or not person or not autosave.parent.is_dir():
        if autosave is not None and not person and autosave.parent.is_dir() and every() > 0:
            return _unattended(post, autosave, wait=wait, wait_s=wait_s, clock=clock, sleep=sleep,
                               need=need, spaced=spaced, why=why, quiet=quiet)
        if not wait or autosave is None:
            ack = post()
            if _ok(ack):
                _say(f"save asked for: {why or 'a request that gave no purpose'} (at once, not waited for)")
            return Saved(ack, None)
        before = _stamp(autosave)
        ack = post()
        if not _ok(ack):
            return Saved(ack, None, "the game did not take the save request")
        _say(f"save asked for: {why or 'a request that gave no purpose'} (at once)")
        return Saved(ack, autosave if _written(autosave, before, wait_s, clock, sleep) else None)

    keep = Path(keep) if keep else autosave.parent / KEEP_NAME
    # a caller that does not wait (micro, the clock) is not held up behind another save either
    lock = _take(autosave.parent, wait_s if wait else min(wait_s, NO_WAIT_LOCK_S), clock, sleep)
    if lock is None:
        return Saved(None, None, "another harness save is still being written")
    copy, record = _held(autosave)
    try:
        if record.exists() or copy.exists():
            _settle(autosave, sleep, redo=True)           # what an earlier save left first
        if copy.exists() or record.exists():
            # a copy that could not be settled is never written over by the next one
            _unlink(lock)
            return Saved(None, None, f"a held copy of the person's autosave could not be settled "
                                     f"({copy}); no save was made")
        before = _stamp(autosave)
        if before is not None:
            _copy(autosave, copy, sleep)
        info = {"had": before is not None, "mtime_ns": before[0] if before else None,
                "before": list(before) if before else None, "posted": time.time(), "ours": None}
        _write_json(record, info, sleep)
        ack = post()
    except BaseException:
        _unlink(copy)
        _unlink(record)
        _unlink(lock)
        raise
    if not _ok(ack):
        _unlink(copy)
        _unlink(record)
        _unlink(lock)
        return Saved(ack, None, "the game did not take the save request")
    _say(f"save asked for: {why or 'a request that gave no purpose'} (a person plays: a save of its own, "
         "and their autosave is put back)")

    def take_ours() -> Path:
        ours = _stamp(autosave)
        info["ours"] = list(ours) if ours else None      # our own, never read back (#1158)
        _write_json(record, info, sleep)
        _copy(autosave, keep, sleep)
        _settle(autosave, sleep)
        return keep

    def finish() -> Path | None:
        try:
            written = _written(autosave, before, wait_s, clock, sleep)
        except BaseException:
            _unlink(lock)
            raise
        if not written:
            # slower than the wait: the lock is let go, the held copy and its record stay for the
            # next guarded save, the session's end or the next start to settle
            _unlink(lock)
            LOG.warning("save guard: the save asked for was not written in %.0f s; the person's "
                        "autosave copy is held at %s until it is settled", wait_s, copy)
            late = threading.Thread(target=_late, args=(autosave, before, info["posted"]),
                                    name="save-guard-late", daemon=True)
            _LATE_THREADS[:] = [t for t in _LATE_THREADS if t.is_alive()] + [late]
            late.start()
            return None
        try:
            return take_ours()
        finally:
            _unlink(lock)

    if wait:
        return Saved(ack, finish())
    threading.Thread(target=finish, name="save-guard", daemon=True).start()
    return Saved(ack, None)


def _late(autosave: Path, before, posted: float) -> None:
    try:
        watch_late(autosave, before, posted)
    except Exception as exc:  # noqa: BLE001 - the next save, the session's end or start settles it
        LOG.warning("save guard: a late save could not be settled now (%s)", exc)


def _written(autosave: Path, before, wait_s: float, clock, sleep) -> bool:
    """Written and no longer growing: the same new stamp twice, half a second apart."""
    end, last = clock() + wait_s, None
    while clock() < end:
        sleep(0.5)
        now = _stamp(autosave)
        if now is not None and now != before and now == last:
            return True
        last = now
    return False
