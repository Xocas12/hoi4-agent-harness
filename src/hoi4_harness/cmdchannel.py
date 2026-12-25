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

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

#: struct recipe2_t in llmb_cmd.c: magic, seq, ctor_rva, size, argc, flags (uint32 each), kind[4]
#: (uint8), pad, arg[4] (uint64), blob[64]. 128 bytes, one pipe message per command.
_RECIPE = struct.Struct("<6I4B4x4Q64s")
RECIPE_BYTES = _RECIPE.size
RECIPE_MAGIC = 0x324D4C4C          # "LLM2"
BLOB_BYTES = 64
MAX_ARGS = 4
#: struct recipe3_t (#528): the same head, kind[12], pad, arg[12], blob[120]. 256 bytes. Only a
#: recipe that does not fit v2 is sent this way, so a DLL built before v3 keeps taking the rest.
_RECIPE3 = struct.Struct("<6I12B4x12Q120s")
RECIPE3_BYTES = _RECIPE3.size
RECIPE3_MAGIC = 0x334D4C4C         # "LLM3"
BLOB3_BYTES = 120
MAX_ARGS3 = 12
ARG_IMM, ARG_USER, ARG_BLOB = 0, 1, 2
FLAG_FORCED, FLAG_FACTORY = 1, 2
_FIELD = struct.Struct("<HBxI")             # factory mode: offset, op, pad, value
#: Factory ops past the plain widths 1/2/4 (v3 only): append one element to the game array at the
#: offset. An 8-byte element (a {type, id} handle) takes two entries, the second marked OP_HIGH.
OP_APPEND4, OP_APPEND8, OP_HIGH = 0x14, 0x18, 0xFF
#: The game's array header (data pointer, capacity, count, allocator): 24 bytes inside the object.
ARRAY_BYTES = 24


class _User:
    """The local user's name (an MSVC ``const std::string &``), which every command constructor takes
    as its sender. The DLL reads it the way the UI does; the caller never supplies it."""

    def __repr__(self) -> str:
        return "USER"


USER = _User()


@dataclass(frozen=True)
class Blob:
    """A pointer to ``offset`` inside the recipe's blob: a small struct the constructor reads by
    reference (a production line's id, an event id), laid out by the caller."""
    offset: int


@dataclass(frozen=True)
class Recipe:
    """A command to build and post: the constructor's RVA, the object's byte size, up to four
    arguments (an int, ``USER`` or a ``Blob``; twelve as recipe v3, the fifth onward on the
    stack as the constructor expects them), the blob bytes, and ``flags`` (bit 0: post as the
    AI does, past the session's paused-game drop). The argument layout is per command and
    confirmed in the rig (``cmd_layouts.json``); the channel only marshals it."""
    ctor_rva: int
    size: int
    args: tuple = ()
    blob: bytes = b""
    flags: int = 0
    #: Factory mode with an array append: only the v3 DLL does those.
    appends: bool = False

    @classmethod
    def from_factory(cls, factory_rva: int, size: int, fields: dict[int, tuple[int, int]],
                     flags: int = 0, appends: tuple = ()) -> Recipe:
        """Factory mode: ``factory_rva`` is the command's zero-argument factory (the one the network
        layer makes an empty command with), and ``fields`` maps an offset in the object to
        ``(width, value)``, the fields a received command would carry. Offsets below 0x28 (the
        CCommand base the session fills) and past ``size`` are refused.

        ``appends`` (v3): ``(array offset, element width 4 or 8, value)`` each, one element added
        to the game array whose 24-byte header sits at that offset, in the order given: the
        divisions of an order (8-byte ``{type, id}`` handles, the type in the low half) or the
        provinces of a path (4 bytes). Eight entries without appends (v2), fifteen with (an 8-byte
        element takes two)."""
        blob = b""
        for off, (width, value) in sorted(fields.items()):
            if width not in (1, 2, 4) or off < 0x28 or off + width > size:
                raise ValueError(f"field at {off:#x} (width {width}) is outside the command's own fields")
            blob += _FIELD.pack(off, width, value & 0xFFFFFFFF)
        for off, width, value in appends:
            if width not in (4, 8) or off < 0x28 or off + ARRAY_BYTES > size:
                raise ValueError(f"array at {off:#x} (element width {width}) is outside the "
                                 "command's own fields")
            if width == 4:
                blob += _FIELD.pack(off, OP_APPEND4, value & 0xFFFFFFFF)
            else:
                blob += _FIELD.pack(off, OP_APPEND8, value & 0xFFFFFFFF)
                blob += _FIELD.pack(off, OP_HIGH, (value >> 32) & 0xFFFFFFFF)
        limit = BLOB3_BYTES if appends else BLOB_BYTES
        if len(blob) > limit:
            raise ValueError(f"a factory recipe {'with appends ' if appends else ''}holds at most "
                             f"{limit // _FIELD.size} entries")
        return cls(factory_rva, size, (), blob, flags | FLAG_FACTORY, bool(appends))

    @property
    def wire(self) -> int:
        """The recipe version this is sent as: 2 when it fits (four arguments, a 64-byte blob, no
        array append), else 3."""
        return 3 if (len(self.args) > MAX_ARGS or len(self.blob) > BLOB_BYTES or self.appends) else 2

    def pack(self, seq: int = 0) -> bytes:
        v3 = self.wire == 3
        max_args, blob_bytes = (MAX_ARGS3, BLOB3_BYTES) if v3 else (MAX_ARGS, BLOB_BYTES)
        if len(self.args) > max_args:
            raise ValueError(f"a command recipe carries at most {MAX_ARGS3} arguments")
        if len(self.blob) > blob_bytes:
            raise ValueError(f"a recipe blob is at most {BLOB3_BYTES} bytes")
        kinds, vals = [], []
        for a in self.args:
            if a is USER:
                kinds.append(ARG_USER)
                vals.append(0)
            elif isinstance(a, Blob):
                # the DLL refuses a later one: 16 bytes must fit in v2, a unit's 32 in v3
                if not 0 <= a.offset <= blob_bytes - (32 if v3 else 16):
                    raise ValueError(f"blob offset {a.offset} is outside the blob")
                kinds.append(ARG_BLOB)
                vals.append(a.offset)
            elif isinstance(a, int):
                kinds.append(ARG_IMM)
                vals.append(a & 0xFFFFFFFFFFFFFFFF)
            else:
                raise TypeError(f"a recipe argument is an int, USER or Blob, not {a!r}")
        kinds += [0] * (max_args - len(kinds))
        vals += [0] * (max_args - len(vals))
        if v3:
            return _RECIPE3.pack(RECIPE3_MAGIC, seq, self.ctor_rva, self.size, len(self.args),
                                 self.flags, *kinds, *vals, self.blob.ljust(BLOB3_BYTES, b"\0"))
        return _RECIPE.pack(RECIPE_MAGIC, seq, self.ctor_rva, self.size, len(self.args), self.flags,
                            *kinds, *vals, self.blob.ljust(BLOB_BYTES, b"\0"))


LAYOUTS = Path(__file__).resolve().parent / "data" / "cmd_layouts.json"


def load_layouts(path: Path = LAYOUTS) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def recipe_for(name: str, *, layouts: dict | None = None, pe_timestamp: int | None = None,
               allow_static: bool = False, **values) -> Recipe:
    """A Recipe for command ``name`` from ``cmd_layouts.json``. Arguments come from ``values`` by
    the layout's names (an ``imm`` may have a default; a ``blob`` takes its ``fields``; ``user`` is
    filled by the DLL). A layout with ``"mode": "factory"`` is built through the command's factory
    instead: its ``fields`` (offset, width, name or default) and ``appends`` (an array offset and
    the names of an element's values; a value may be a list, one element each). Refused
    (ValueError): a layout for another game build (``pe_timestamp``), one only read from the
    disassembly unless ``allow_static``, and kinds no recipe can carry (``ptr_int``,
    ``ptr_object``, ``owned_object``)."""
    lay = layouts if layouts is not None else load_layouts()
    want = lay["image"]["pe_timestamp"]
    if pe_timestamp is not None and pe_timestamp != want:
        raise ValueError(f"the layouts are for PE timestamp {want}, not {pe_timestamp}")
    cmd = lay["commands"].get(name)
    if cmd is None:
        raise ValueError(f"no layout for {name}")
    if cmd["status"] != "confirmed" and not allow_static:
        raise ValueError(f"{name}'s layout is {cmd['status']}, not confirmed in the rig")
    if cmd.get("mode") == "factory":
        return _factory_recipe(name, cmd, values)
    bad = [a["kind"] for a in cmd["args"] if a["kind"] not in ("user", "imm", "blob")]
    if bad:
        raise ValueError(f"{name}: argument kind {bad[0]!r} cannot be carried by a recipe")
    args: list = []
    blob = b""
    for a in cmd["args"]:
        kind = a["kind"]
        if kind == "user":
            args.append(USER)
        elif kind == "imm":
            if a["name"] not in values and "default" not in a:
                raise ValueError(f"{name} needs {a['name']}")
            args.append(int(values.get(a["name"], a.get("default", 0))))
        else:                                           # blob
            missing = [f for f in a["fields"] if f not in values]
            if missing:
                raise ValueError(f"{name} needs {', '.join(missing)}")
            fields = [int(values[f]) for f in a["fields"]]
            args.append(Blob(len(blob)))
            blob += struct.pack(a["struct"], *fields)
            blob += b"\0" * (-len(blob) % 8)            # each struct starts on an 8-byte boundary
    return Recipe(int(cmd["ctor_rva"], 16), int(cmd["size"]), tuple(args), blob)


def _factory_recipe(name: str, cmd: dict, values: dict) -> Recipe:
    fields: dict[int, tuple[int, int]] = {}
    for f in cmd.get("fields", ()):
        if f.get("name") not in values and "default" not in f:
            raise ValueError(f"{name} needs {f['name']}")
        fields[int(f["offset"], 16)] = (int(f["width"]), int(values.get(f.get("name"), f.get("default", 0))))
    appends: list[tuple[int, int, int]] = []
    for a in cmd.get("appends", ()):
        names = a["fields"]
        missing = [n for n in names if n not in values]
        if missing:
            raise ValueError(f"{name} needs {', '.join(missing)}")
        columns = [v if isinstance(v, (list, tuple)) else [v] for v in (values[n] for n in names)]
        if len({len(c) for c in columns}) != 1:
            raise ValueError(f"{name}: {', '.join(names)} must list the same number of elements")
        for row in zip(*columns, strict=True):
            if len(names) == 1:
                appends.append((int(a["offset"], 16), 4, int(row[0])))
            else:                                       # a handle: {type, id}, the type in the low half
                appends.append((int(a["offset"], 16), 8,
                                (int(row[0]) & 0xFFFFFFFF) | (int(row[1]) & 0xFFFFFFFF) << 32))
    return Recipe.from_factory(int(cmd["factory_rva"], 16), int(cmd["size"]), fields,
                               appends=tuple(appends))


def recipe_version(transport) -> int:
    """The newest recipe version the DLL behind ``transport`` takes: what it logged (the v3 DLL
    writes ``llmb_cmd recipe v3``), 2 for a DLL or transport that says nothing."""
    ask = getattr(transport, "recipe_version", None)
    return int(ask()) if callable(ask) else 2


class Transport(Protocol):
    def inject(self, dll: Path) -> None: ...
    def signatures_matched(self) -> bool | None: ...   # None: not known yet (no log line)
    # optional: recipe_version() -> int, the newest recipe the injected DLL takes (2 when absent)
    def send(self, message: bytes) -> None: ...
    def acks(self) -> list[str]: ...                    # new 'LLMB|v5|dll|ack|' / '|refused|' lines


class NotReady(RuntimeError):
    """The channel cannot post yet (not injected, signatures unmatched, or the DLL not ready)."""


@dataclass
class CommandChannel:
    transport: Transport
    dll: Path
    _injected: bool = False
    _acks: list[str] = field(default_factory=list)
    _seq: int = 0

    def open(self) -> None:
        self.transport.inject(self.dll)
        self._injected = True

    def ready(self) -> bool:
        """Injected and the DLL reported its signatures matched the running image."""
        return self._injected and self.transport.signatures_matched() is True

    def post(self, recipe: Recipe) -> int:
        """Send one command and return its sequence number (the ``seq=`` of its ack line) when the
        DLL is ready; otherwise ``NotReady`` is raised and nothing is sent, so the caller can fall
        back to the mod/steer route."""
        if not self._injected:
            raise NotReady("not injected")
        matched = self.transport.signatures_matched()
        if matched is False:
            raise NotReady("the DLL's signatures did not match the running image (stale build)")
        if matched is None:
            raise NotReady("the DLL has not reported ready yet")
        if recipe.wire > recipe_version(self.transport):
            # a DLL built before v3 reads 128 bytes: a longer message ends its pipe session
            raise NotReady(f"the injected DLL takes recipe v{recipe_version(self.transport)}, "
                           f"this command needs v{recipe.wire} (rebuild and relaunch)")
        self._seq += 1
        self.transport.send(recipe.pack(self._seq))
        return self._seq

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

class DllLog:
    """The DLL's log, read from where it ended when this object was made: the DLL appends, so a
    'ready' line from an earlier game can never make this one look ready. With ``pid``, only the
    verdict lines for that game count (the ready line names its pipe ``llmb-cmd-<pid>``, a refusal
    ends ``(pid <pid>)``), and the newest one wins."""

    def __init__(self, path: Path, pid: int | None = None):
        self.path = Path(path)
        self.pid = pid
        self.start = self.path.stat().st_size if self.path.exists() else 0
        self.pos = self.start

    def _verdict(self, line: str) -> bool | None:
        if self.pid is not None and not (line.endswith(f"llmb-cmd-{self.pid}")
                                         or line.endswith(f"(pid {self.pid})")):
            return None
        if "signatures did not match" in line or "doing nothing" in line:
            return False
        if "ready: signatures matched" in line:
            return True
        return None

    def signatures_matched(self) -> bool | None:
        """True once the DLL wrote its ready line, False if it refused (another image, or another copy
        already loaded in this game), None before it said anything."""
        if not self.path.exists():
            return None
        with open(self.path, "rb") as fh:
            fh.seek(self.start)
            text = fh.read().decode("utf-8", errors="replace")
        verdict = None
        for line in text.splitlines():
            v = self._verdict(line.strip())
            if v is not None:
                verdict = v
        return verdict

    def recipe_version(self) -> int:
        """3 when this game's DLL logged ``llmb_cmd recipe v3 (pid N)``, else 2."""
        if not self.path.exists():
            return 2
        with open(self.path, "rb") as fh:
            fh.seek(self.start)
            text = fh.read().decode("utf-8", errors="replace")
        want = "llmb_cmd recipe v3" + (f" (pid {self.pid})" if self.pid is not None else "")
        return 3 if any(want in line for line in text.splitlines()) else 2

    def acks(self) -> list[str]:
        """New complete ``|dll|ack|`` and ``|dll|refused|`` lines since the last call."""
        if not self.path.exists():
            return []
        with open(self.path, "rb") as fh:
            fh.seek(self.pos)
            chunk = fh.read()
        end = chunk.rfind(b"\n") + 1                     # a half-written last line waits
        self.pos += end
        text = chunk[:end].decode("utf-8", errors="replace")
        return [ln.strip() for ln in text.splitlines() if "|dll|ack|" in ln or "|dll|refused|" in ln]


class WindowsTransport:
    """Injects llmb_cmd.dll into one game process and talks to it. Windows only."""

    def __init__(self, pid: int, *, pid_files, save, log_dir: Path):
        from . import memchannel

        memchannel.open_game(pid, pid_files=pid_files, save=save).close()  # gate; raises Refused
        self.pid = pid
        self.pipe_name = rf"\\.\pipe\llmb-cmd-{pid}"
        self.log = Path(log_dir) / "llmb_cmd.log"   # the DLL writes it beside itself
        self._pipe = None
        self._log = DllLog(self.log, pid)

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

    def attach(self) -> None:
        """The DLL was injected earlier in this game: judge readiness from its whole log and read
        acks from now on."""
        self._log.start = 0
        self._log.pos = self.log.stat().st_size if self.log.exists() else 0

    def signatures_matched(self) -> bool | None:
        return self._log.signatures_matched()

    def recipe_version(self) -> int:
        return self._log.recipe_version()

    def send(self, message: bytes) -> None:
        if self._pipe is None:
            self._pipe = open(self.pipe_name, "wb", buffering=0)
        self._pipe.write(message)

    def acks(self) -> list[str]:
        return self._log.acks()
