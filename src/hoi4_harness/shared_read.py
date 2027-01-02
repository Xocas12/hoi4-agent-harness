"""Reading a file the game may delete or rename at any moment (#1467).

The game writes a save to ``<name>_temp.hoi4``, then removes ``<name>.hoi4`` and renames the
temporary file over it. On Windows a file opened with Python's own ``open()`` is opened without
FILE_SHARE_DELETE, and while such a handle is held neither the removal nor the rename can be
made: the game logs ``Failed to rename ... (errno 13)`` and the save is not where it belongs
(live in EDIT-B3, GRANT and B4, where a request watcher read the half-written temporary file
whole). Every harness read of a file in the saves folder goes through :func:`open_shared`:
read, write and delete shared, so a handle of ours is never in the game's way. A file removed
while we hold it stays readable through our handle until we close it.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

CHUNK = 1 << 20


def open_shared(path: Path):
    """``path`` opened for reading in binary, unbuffered, never in the writer's way: on Windows
    with FILE_SHARE_READ | WRITE | DELETE. Elsewhere a plain open (no mandatory locks there)."""
    if sys.platform != "win32":
        return open(path, "rb", buffering=0)  # noqa: SIM115 - the caller closes it
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                       wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    generic_read, share_all, open_existing, normal = 0x80000000, 0x7, 3, 0x80
    handle = create(str(path), generic_read, share_all, None, open_existing, normal, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        err = ctypes.get_last_error()
        if err in (2, 3):                                # not found, path not found
            raise FileNotFoundError(2, "No such file or directory", str(path))
        if err in (5, 32):                               # access denied, sharing violation
            raise PermissionError(13, "Permission denied", str(path))
        raise OSError(err, "CreateFileW failed", str(path))
    fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    return os.fdopen(fd, "rb", buffering=0)


def read_shared(path: Path, limit: int | None = None) -> bytes:
    """The bytes of ``path`` (the first ``limit`` of them when given), read through a shared
    handle."""
    with open_shared(path) as fh:
        if limit is not None:
            return fh.read(limit)
        parts = []
        while True:
            part = fh.read(CHUNK)
            if not part:
                return b"".join(parts)
            parts.append(part)


def open_text_shared(path: Path, encoding: str = "utf-8", errors: str = "replace"):
    """Python's ``open(path, encoding=..., errors=...)`` for reading, line ends made ``\\n`` as
    it makes them, through a shared handle (#1554)."""
    import io

    return io.TextIOWrapper(io.BufferedReader(open_shared(path)), encoding=encoding, errors=errors)


def text_shared(path: Path, encoding: str = "utf-8", errors: str = "replace") -> str:
    """``Path(path).read_text(encoding=..., errors=...)`` through a shared handle (#1554): for a
    tool that reads a save for itself. A responder's readers take the text the process shares
    (adapters.savegame.opened_text)."""
    with open_text_shared(path, encoding, errors) as handle:
        return handle.read()


def copy_shared(src: Path, dst: Path) -> None:
    """``src`` copied to ``dst`` (created or truncated), the source read through a shared handle.
    Refused, as shutil.copyfile refuses it, when the two are one file."""
    try:
        same = os.path.samefile(src, dst)
    except OSError:
        same = False
    if same:
        raise shutil.SameFileError(f"{str(src)!r} and {str(dst)!r} are the same file")
    with open_shared(src) as fin, open(dst, "wb") as fout:
        shutil.copyfileobj(fin, fout, CHUNK)
