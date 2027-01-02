"""One public parse of a save for all of a session's responders (#1591).

The public half of a save (``world_public.PublicWorld``) is the same for every country: its
parse takes no country and no fog. In a game where nobody plays, four responders each made it of
the same file at the same moment, and each read its own country only after that. Here the first
responder that has the session's lock has it made and leaves it in the session's folder,
under a name that says which version of the file it is of; the others take it from there.
It is under 1 MB and read in a few hundredths of a second.

Every wait ends. A responder that dies lets go of the lock with its process (oslock.py) and the
next one makes the parse; one that hangs is waited for ``WAIT_S`` and no longer, and the asker
then reads the save as it did before there was anything to share. What is found is used only when
it names this very version of the save and this very code, and was written whole.
"""

from __future__ import annotations

import hashlib
import os
import pickle
import sys
import time
from pathlib import Path

from . import oslock
from .shared_read import read_shared

LOCK = "public_parse.lock"
PREFIX = "public_parse_"
#: Seconds a responder waits for another's parse before it makes its own.
WAIT_S = 20.0
POLL_S = 0.05
#: A responder that has no parser of its own yet leaves the lock to one that has for this long,
#: so that one responder of the session goes on parsing for the others, not each in turn.
HEAD_START_S = 0.5
#: How many saves' parses stay in the folder.
KEPT = 2
_MARK = b"HOI4PUB1"


def name_of(key: tuple) -> str:
    """The file's name for the save version ``key`` (savegame._save_key) read by this code."""
    here = str(Path(__file__).resolve().parent)
    said = repr((key, os.path.normcase(here), tuple(sys.version_info[:3])))
    return PREFIX + hashlib.sha256(said.encode("utf-8", "replace")).hexdigest()[:32] + ".bin"


def _read(path: Path) -> bytes | None:
    try:
        raw = read_shared(path)
    except OSError:
        return None
    body = raw[len(_MARK) + 32:]
    if not raw.startswith(_MARK) or hashlib.sha256(body).digest() != raw[len(_MARK):len(_MARK) + 32]:
        return None
    return body


def _write(folder: Path, name: str, body: bytes) -> None:
    """Whole or not at all; a folder that cannot be written costs the others their share only."""
    aside = folder / f"{name}.{os.getpid()}.tmp"
    try:
        aside.write_bytes(_MARK + hashlib.sha256(body).digest() + body)
        os.replace(aside, folder / name)
    except OSError:
        try:
            aside.unlink(missing_ok=True)
        except OSError:
            pass
        return
    rows = []
    for old in folder.glob(PREFIX + "*.bin"):
        try:
            rows.append((old.stat().st_mtime_ns, old))
        except OSError:
            continue
    for _when, old in sorted(rows, reverse=True)[KEPT:]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass                        # open in another responder: the next parse clears it


def take(folder: Path, key: tuple, make, *, ready: bool, wait_s: float = WAIT_S,
         clock=time.monotonic, sleep=time.sleep) -> tuple[bytes, str] | None:
    """``(pickled world, "taken" | "made")`` of the save version ``key``: another responder's when
    there is one, else ``make()``'s, which is left for the others. None when neither came
    (``make`` gave None, or another responder has had the lock for ``wait_s``). ``ready``: this
    responder has a parser running already."""
    folder = Path(folder)
    path = folder / name_of(key)
    began = clock()
    fd = None
    try:
        while True:
            body = _read(path)
            if body is not None:
                return body, "taken"
            waited = clock() - began
            if ready or waited >= HEAD_START_S:
                if fd is None:
                    fd = oslock.open_file(folder / LOCK)
                if oslock.try_lock(fd):
                    try:
                        body = _read(path)      # made between the look and the lock
                        if body is not None:
                            return body, "taken"
                        body = make()
                        if body is None:
                            return None
                        _write(folder, path.name, body)
                        return body, "made"
                    finally:
                        oslock.unlock(fd)
            if waited >= wait_s:
                return None
            sleep(POLL_S)
    except OSError:
        return None                     # a folder that keeps no locks: nothing is shared there
    finally:
        if fd is not None:
            os.close(fd)


def world_of(body: bytes):
    return pickle.loads(body)
