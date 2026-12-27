"""The one path every harness save goes through (#1090).

The harness asks the game for a save through the command DLL (``CAutosave``: no key, no menu):
micro tactical (as often as once a minute), prodcmd, deskcmd, the clock's ``save``, the fresh
save of #1082. The game writes it as ``save games/autosave.hoi4``. When a person plays, that file
is their own autosave. Every post of ``CAutosave`` goes through :func:`guarded`
(tests/test_1090_save_guard.py fails on one that does not), which with a person playing:

* serialises the saves of every harness process of the game (a lock file in the saves folder;
  one left by a dead process, or older than ``STALE_S``, is taken over);
* before the post, writes down the person's autosave (a copy, ``autosave.hoi4.llmb-held``, and a
  record, ``autosave.hoi4.llmb-held.json``, with its time and, once written, the stamp of ours);
  neither name ends in ``.hoi4``, so neither shows in the game's load list;
* waits until the harness's save is whole, copies it to ``llmb_fresh.hoi4`` (one file, reused,
  the newest save on disk, so the readers take it), and puts the person's autosave back byte for
  byte with its own time; with no autosave before, ours is removed;
* never puts the older copy over a save that is not ours: when the game wrote its own autosave
  meanwhile, the stamp differs and the game's stays;
* after a crash between the post and the put-back, :func:`configure` (each start) finishes the
  put-back when the autosave on disk is provably ours (its stamp is the one recorded), and
  otherwise leaves the autosave alone (it may be the game's own, newer one).

Nobody playing: the post goes straight through (the autosave is the harness's to use).

These routes do not share #1082's one-save-a-week limit: tactical micro and the command routes
need a save of now to give their orders, and each already spaces its own asks (micro at most one
per ``HOI4_MICRO_ASK_EVERY_S``, prodcmd its ``fresh_s``). The guard only makes them safe.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

KEEP_NAME = "llmb_fresh.hoi4"
HELD_SUFFIX = ".llmb-held"
LOCK_NAME = ".llmb_save.lock"
WAIT_S = 90.0
STALE_S = 180.0
REPLACE_TRIES = 40           # a reader holding the file open on Windows: retried, 0.25 s apart

_LOCK = threading.RLock()
_CONFIG: dict = {"autosave": None, "person": False}


@dataclass
class Saved:
    ack: object = None
    #: where the fresh save is to be read: the harness's copy with a person, else the autosave;
    #: None when no save was written (or ``wait=False``: it is still being written)
    path: Path | None = None
    why: str = ""


def configure(autosave: Path | None, *, person: bool) -> None:
    """Set at start by the session (cli): where the autosave is and whether a person plays.
    Finishes a put-back a crash left undone."""
    with _LOCK:
        _CONFIG["autosave"] = Path(autosave) if autosave else None
        _CONFIG["person"] = bool(person)
    if autosave:
        recover(Path(autosave))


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


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


# --- the lock between processes -------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    from .clock import _pid_alive as alive

    return alive(pid)


def _take(folder: Path, wait_s: float, clock, sleep) -> Path | None:
    lock = folder / LOCK_NAME
    end = clock() + wait_s
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return lock
        except FileExistsError:
            try:
                pid = int(lock.read_text(encoding="utf-8").strip() or 0)
                age = time.time() - lock.stat().st_mtime
            except (OSError, ValueError):
                pid, age = 0, STALE_S + 1
            if age > STALE_S or not _pid_alive(pid):
                _unlink(lock)                     # left by a dead process: taken over
                continue
        if clock() >= end:
            return None
        sleep(0.25)


# --- the put-back ---------------------------------------------------------------------------------

def _put_back(autosave: Path, sleep) -> str:
    """Put the person's autosave back if the file on disk is the harness's save. What was done."""
    copy, record = _held(autosave)
    try:
        info = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = None
    try:
        if info is None:
            return "nothing held"
        ours = info.get("ours")
        if ours is None or list(_stamp(autosave) or ()) != list(ours):
            return "left: the autosave on disk is not the harness's save"
        if not info.get("had"):
            _unlink(autosave)
            return "removed: there was no autosave before"
        back = autosave.with_name(autosave.name + ".llmb-back")
        shutil.copyfile(copy, back)
        _replace(back, autosave, sleep)
        os.utime(autosave, ns=(info["mtime_ns"], info["mtime_ns"]))
        return "put back"
    finally:
        _unlink(copy)
        _unlink(record)


def recover(autosave: Path, sleep: Callable[[float], None] = time.sleep,
            clock: Callable[[], float] = time.monotonic, wait_s: float = 5.0) -> str:
    """After a crash: the put-back a run left undone, only when provably ours. Under the lock, so
    a save another process is making now is never taken for a crash's leftovers."""
    _copy, record = _held(autosave)
    if not record.exists():
        return "nothing held"
    lock = _take(autosave.parent, wait_s, clock, sleep)
    if lock is None:
        return "left: another harness save is being made"
    try:
        return _put_back(autosave, sleep)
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
    if autosave is None or not person:
        if not wait or autosave is None:
            return Saved(post(), None)
        before = _stamp(autosave)
        ack = post()
        if not _ok(ack):
            return Saved(ack, None, "the game did not take the save request")
        return Saved(ack, autosave if _written(autosave, before, wait_s, clock, sleep) else None)

    keep = Path(keep) if keep else autosave.parent / KEEP_NAME
    lock = _take(autosave.parent, wait_s, clock, sleep)
    if lock is None:
        return Saved(None, None, "another harness save is still being written")
    copy, record = _held(autosave)
    try:
        if record.exists():
            _put_back(autosave, sleep)                     # a crash's leftovers first
        before = _stamp(autosave)
        if before is not None:
            shutil.copyfile(autosave, copy)
        record.write_text(json.dumps({"had": before is not None,
                                      "mtime_ns": before[0] if before else None, "ours": None}),
                          encoding="utf-8")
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

    def finish() -> Path | None:
        try:
            if not _written(autosave, before, wait_s, clock, sleep):
                _unlink(copy)
                _unlink(record)
                return None
            ours = _stamp(autosave)
            info = json.loads(record.read_text(encoding="utf-8"))
            info["ours"] = list(ours) if ours else None
            record.write_text(json.dumps(info), encoding="utf-8")
            tmp = keep.with_name(keep.name + ".tmp")
            shutil.copyfile(autosave, tmp)
            _replace(tmp, keep, sleep)
            _put_back(autosave, sleep)
            return keep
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
