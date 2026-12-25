"""The command channel: post a game command into a running hoi4.exe through llmb_cmd.dll (#479).

This is the Python side of the command route (docs/llm-control-design.md). It injects the DLL into
a running game, hands it recipes over a named pipe, and reads the DLL's acks from its log. It is the
command-route counterpart of ``memchannel`` (the memory mailbox), and mirrors its shape so the
harness can treat them the same: ``ready()``, ``post(recipe)`` and ``deliver()``.

The injection and the pipe are Windows- and live-only; they go through a ``Transport`` so the
channel's logic is testable offline with a fake. The DLL refuses any image it was not built for and
does nothing until its signatures match, so a stale build is safe; the channel surfaces that as
``NotReady`` and posts nothing. Nothing here is written to the game install.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

#: struct recipe_t in llmb_cmd.c: uint32 ctor_rva, uint32 size, uint64 arg[4], uint32 argc, pad.
_RECIPE = struct.Struct("<II4QI4x")
RECIPE_BYTES = _RECIPE.size


@dataclass(frozen=True)
class Recipe:
    """A command to build and post: the constructor's RVA, the object's byte size, and up to four
    POD arguments (ids a player's screen shows, already resolved by the caller). ``size`` and the
    argument layout are per-command and confirmed in the rig; the channel only marshals them."""
    ctor_rva: int
    size: int
    args: tuple[int, ...] = ()

    def pack(self) -> bytes:
        if len(self.args) > 4:
            raise ValueError("a command recipe carries at most four arguments")
        padded = (self.args + (0, 0, 0, 0))[:4]
        return _RECIPE.pack(self.ctor_rva, self.size, *padded, len(self.args))


class Transport(Protocol):
    def inject(self, dll: Path) -> None: ...
    def signatures_matched(self) -> bool | None: ...   # None: not known yet (no log line)
    def send(self, message: bytes) -> None: ...
    def acks(self) -> list[str]: ...                    # new 'LLMB|v5|dll|ack|...' lines


class NotReady(RuntimeError):
    """The channel cannot post yet (not injected, signatures unmatched, or the DLL not ready)."""


@dataclass
class CommandChannel:
    transport: Transport
    dll: Path
    _injected: bool = False
    _acks: list[str] = field(default_factory=list)

    def open(self) -> None:
        self.transport.inject(self.dll)
        self._injected = True

    def ready(self) -> bool:
        """Injected and the DLL reported its signatures matched the running image."""
        return self._injected and self.transport.signatures_matched() is True

    def post(self, recipe: Recipe) -> str:
        """Send one command. ``'sent'`` when the DLL is ready; otherwise ``NotReady`` is raised and
        nothing is sent, so the caller can fall back to the mod/steer route."""
        if not self._injected:
            raise NotReady("not injected")
        matched = self.transport.signatures_matched()
        if matched is False:
            raise NotReady("the DLL's signatures did not match the running image (stale build)")
        if matched is None:
            raise NotReady("the DLL has not reported ready yet")
        self.transport.send(recipe.pack())
        return "sent"

    def deliver(self) -> list[str]:
        """New ack lines the DLL has logged since the last call."""
        fresh = self.transport.acks()
        self._acks.extend(fresh)
        return fresh


# --- the live Windows transport (CreateRemoteThread + named pipe + the DLL log) -------------------
#
# Exercised only in the rig (live probes P2/P3). It reuses memchannel's gate: a PID must be a live
# ``game`` row in a pids.json, and the save must be text and non-ironman, before anything is
# injected. The channel logic above is what the offline tests cover.

class WindowsTransport:
    """Injects llmb_cmd.dll into one game process and talks to it. Windows only."""

    def __init__(self, pid: int, *, pid_files, save, log_dir: Path):
        from . import memchannel

        memchannel.open_game(pid, pid_files=pid_files, save=save).close()  # gate; raises Refused
        self.pid = pid
        self.pipe_name = rf"\\.\pipe\llmb-cmd-{pid}"
        self.log = Path(log_dir) / "llmb_cmd.log"
        self._pipe = None
        self._pos = 0

    def inject(self, dll: Path) -> None:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        # restype must be a pointer type on 64-bit: the default (c_int) truncates handles/addresses.
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.GetModuleHandleW.restype = wintypes.HMODULE
        k.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
        k.GetProcAddress.restype = ctypes.c_void_p
        k.GetProcAddress.argtypes = (wintypes.HMODULE, ctypes.c_char_p)
        k.VirtualAllocEx.restype = ctypes.c_void_p
        k.VirtualAllocEx.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                     wintypes.DWORD, wintypes.DWORD)
        k.WriteProcessMemory.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_char_p,
                                         ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
        k.CreateRemoteThread.restype = wintypes.HANDLE
        k.CreateRemoteThread.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
                                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                                         ctypes.c_void_p)
        proc = k.OpenProcess(0x0002 | 0x0008 | 0x0010 | 0x0020 | 0x0400, False, self.pid)
        if not proc:
            raise NotReady(f"OpenProcess({self.pid}) failed: {ctypes.get_last_error()}")
        try:
            path = str(dll).encode("utf-16-le") + b"\0\0"
            remote = k.VirtualAllocEx(proc, None, len(path), 0x3000, 0x04)
            if not remote:
                raise NotReady(f"VirtualAllocEx failed: {ctypes.get_last_error()}")
            written = ctypes.c_size_t(0)
            k.WriteProcessMemory(proc, ctypes.c_void_p(remote), path, len(path),
                                 ctypes.byref(written))
            load = k.GetProcAddress(k.GetModuleHandleW("kernel32"), b"LoadLibraryW")
            thread = k.CreateRemoteThread(proc, None, 0, ctypes.c_void_p(load),
                                          ctypes.c_void_p(remote), 0, None)
            if not thread:
                raise NotReady(f"CreateRemoteThread failed: {ctypes.get_last_error()}")
            k.WaitForSingleObject(thread, 10000)
            k.CloseHandle(thread)
        finally:
            k.CloseHandle(proc)

    def signatures_matched(self) -> bool | None:
        if not self.log.exists():
            return None
        text = self.log.read_text(encoding="utf-8", errors="replace")
        if "signatures did not match" in text:
            return False
        return True if "ready: signatures matched" in text else None

    def send(self, message: bytes) -> None:
        if self._pipe is None:
            self._pipe = open(self.pipe_name, "wb", buffering=0)
        self._pipe.write(message)

    def acks(self) -> list[str]:
        if not self.log.exists():
            return []
        with open(self.log, encoding="utf-8", errors="replace") as fh:
            fh.seek(self._pos)
            lines = [ln.strip() for ln in fh if "|dll|ack|" in ln]
            self._pos = fh.tell()
        return lines
