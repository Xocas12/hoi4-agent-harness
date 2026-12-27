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
* after a crash, or a watcher that gave up: the held copy and its record stay. The next guarded
  save, the session's end or the next start settles them: put back when the autosave on disk is
  provably ours (its stamp is the one recorded); still unwritten, kept until ``LATE_S`` has passed;
  changed by a write later than ``LATE_S`` after the post (or a record without the post's time),
  so not provably ours, the copy is kept as
  ``autosave_before_harness_<time>.hoi4`` (loadable, with the autosave's own time) and logged.
  A held copy of the person's autosave is never deleted while it might be the only one.

Nobody playing (``configure(..., person=False)``: a --no-person run): the post goes straight
through. A process that never configured the guard counts a person as playing (the safe side).

These routes do not share #1082's one-save-a-week limit: tactical micro and the command routes
need a save of now to give their orders, and each already spaces its own asks (micro at most one
per ``HOI4_MICRO_ASK_EVERY_S``, prodcmd its ``fresh_s``). The guard only makes them safe.
"""

from __future__ import annotations

import atexit
import json
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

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
_CONFIG: dict = {"autosave": None, "person": True}
_EXIT: list = []


@dataclass
class Saved:
    ack: object = None
    #: where the fresh save is to be read: the harness's copy with a person, else the autosave;
    #: None when no save was written (or ``wait=False``: it is still being written)
    path: Path | None = None
    why: str = ""


def configure(autosave: Path | None, *, person: bool) -> None:
    """Set at start by the session (cli, clock.for_session): where the autosave is and whether a
    person plays. Settles what an earlier run left held, and again at the session's end."""
    with _LOCK:
        _CONFIG["autosave"] = Path(autosave) if autosave else None
        _CONFIG["person"] = bool(person)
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
    """A file copied whole into place (a temporary file, then replaced)."""
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.copyfile(src, tmp)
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
    try:
        path.unlink()
    except OSError:
        pass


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
        LOG.warning("save guard: the held-copy record %s cannot be read; the copy is kept", record)
        if copy.exists():
            return _keep_aside(autosave, copy, record, None)
        return "left: an unreadable record and no copy"
    if info is None:
        if copy.exists():
            return _keep_aside(autosave, copy, record, None)
        return "nothing held"
    now = _stamp(autosave)
    ours = info.get("ours")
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
    return _keep_aside(autosave, copy, record, info.get("mtime_ns"))


def _keep_aside(autosave: Path, copy: Path, record: Path, mtime_ns) -> str:
    """Not provably ours: the person's copy is kept, loadable, under a clear name, and logged."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    aside = autosave.with_name(f"autosave_before_harness_{stamp}.hoi4")
    try:
        os.replace(copy, aside)
        if mtime_ns:
            os.utime(aside, ns=(mtime_ns, mtime_ns))     # never the newest save on disk
    except OSError as exc:
        LOG.warning("save guard: the person's autosave copy stays at %s (%s)", copy, exc)
        return f"kept at {copy}"
    _unlink(record)
    LOG.warning("save guard: the autosave changed while a harness save was outstanding and is not "
                "provably the harness's; the person's previous autosave is kept as %s", aside)
    return f"kept aside as {aside.name}"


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


# --- the one path -----------------------------------------------------------------------------------

def guarded(post: Callable[[], object], *, autosave: Path | None = None, person: bool | None = None,
            wait: bool = True, wait_s: float = WAIT_S, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep, keep: Path | None = None) -> Saved:
    """Post a save (``post()`` returns the ack) the safe way. ``wait``: until it is whole, and the
    path to read it from; else the rest runs on a thread and the path is None."""
    autosave = Path(autosave) if autosave else _CONFIG["autosave"]
    person = _CONFIG["person"] if person is None else bool(person)
    # no saves folder yet: no autosave of the person's to lose (and nowhere for the lock)
    if autosave is None or not person or not autosave.parent.is_dir():
        if not wait or autosave is None:
            return Saved(post(), None)
        before = _stamp(autosave)
        ack = post()
        if not _ok(ack):
            return Saved(ack, None, "the game did not take the save request")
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
            return None
        try:
            return take_ours()
        finally:
            _unlink(lock)

    if wait:
        return Saved(ack, finish())
    threading.Thread(target=finish, name="save-guard", daemon=True).start()
    return Saved(ack, None)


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
