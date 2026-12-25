"""Another process's memory on Linux and macOS (#470): the ProcessMemory the live channel
(memchannel.py) reads and writes through. Windows keeps memchannel.WinProcess.

* :class:`LinuxProcess`: ``/proc/<pid>/maps`` for the regions, ``/proc/<pid>/mem`` for the
  bytes. The kernel allows it by the ptrace rules: same user, and under Yama's
  ``ptrace_scope = 1`` only for an ancestor of the game or a process the game named. play-ai's
  launch shim does that naming (plat/launch_shim.py); nothing here changes a system setting.
* :class:`MacProcess`: ``task_for_pid``, then ``mach_vm_region``, ``mach_vm_read_overwrite``
  and ``mach_vm_write``. macOS grants the task port to root, or to a debugger-entitled caller,
  and for a hardened-runtime target to nobody unless SIP is off or the target allows it. No
  route exists that the harness can take by itself for a person who is not root; a refusal is
  reported with what would be needed, and play-ai goes on with the plan path.

``regions`` is the private, writable memory the game's variable nodes can live in: anonymous
mappings only on Linux; on macOS every private read-write region (a library's data too, which
costs reading and nothing else). Both return short reads as short, and refuse to write
through a read-only handle.

A refused open raises ``memchannel.ChannelError`` whose text says which privilege is missing and
what the person can do (:func:`linux_refusal`, :func:`mac_refusal`). Nothing is retried with more
privilege, and nothing is asked of ``sudo``.

The node layout (varnodes.NodeLayout) each process names is chosen by :func:`layout_for`:
``HOI4_NODE_LAYOUT`` (a name, or a JSON file), else the one a probe saved, else the platform's
C++ library default. Only the Windows layout has been measured on a running game.
"""

from __future__ import annotations

import json
import os
import struct
from collections.abc import Callable, Mapping
from pathlib import Path

from .. import varnodes
from . import LINUX, MACOS, current

LAYOUT_ENV = "HOI4_NODE_LAYOUT"
SAVED_LAYOUT = "node-layout.json"
YAMA = Path("/proc/sys/kernel/yama/ptrace_scope")


def _channel_error(text: str):
    from ..memchannel import ChannelError

    return ChannelError(text)


# --- which layout --------------------------------------------------------------------------------


def macho_arch(executable: Path) -> str | None:
    """``x86_64`` or ``arm64`` for a thin Mach-O file, ``universal`` for a fat one, None when
    it cannot be read or is not Mach-O."""
    try:
        with open(executable, "rb") as handle:
            head = handle.read(8)
    except OSError:
        return None
    if len(head) < 8:
        return None
    magic = struct.unpack("<I", head[:4])[0]
    if magic == 0xFEEDFACF:
        cpu = struct.unpack("<I", head[4:8])[0]
        return {0x01000007: "x86_64", 0x0100000C: "arm64"}.get(cpu)
    if struct.unpack(">I", head[:4])[0] in (0xCAFEBABE, 0xCAFEBABF):
        return "universal"
    return None


def default_layout(osname: str | None = None, executable: Path | None = None,
                   machine: str | None = None) -> varnodes.NodeLayout:
    """The layout of the platform's C++ library: MSVC on Windows, libstdc++ on Linux, libc++ on
    macOS (its alternate form when the game runs as arm64: a thin arm64 binary, or a universal
    one on an arm64 Mac)."""
    osname = osname or current()
    if osname == LINUX:
        return varnodes.LIBSTDCXX
    if osname == MACOS:
        arch = macho_arch(executable) if executable else None
        if arch == "universal" or arch is None:
            arch = machine or os.uname().machine if hasattr(os, "uname") else machine
        return varnodes.LIBCXX_ALT if arch == "arm64" else varnodes.LIBCXX
    return varnodes.MSVC


def saved_layout_path(home: Path | None = None) -> Path:
    from ..home import home_dir

    return (Path(home) if home is not None else home_dir()) / SAVED_LAYOUT


def _layout_from(value) -> varnodes.NodeLayout | None:
    """A layout from a name or a JSON object (a custom layout: varnodes.NodeLayout.to_json)."""
    if isinstance(value, str) and value in varnodes.LAYOUTS:
        return varnodes.LAYOUTS[value]
    if isinstance(value, dict):
        try:
            return varnodes.NodeLayout.from_json(value)
        except (KeyError, TypeError, ValueError):
            return None
    return None


def layout_for(executable: Path | None = None, osname: str | None = None,
               environ: Mapping[str, str] | None = None, home: Path | None = None,
               default: varnodes.NodeLayout | None = None) -> varnodes.NodeLayout:
    """The node layout for a game whose executable is ``executable``:

    1. ``HOI4_NODE_LAYOUT``: a layout's name (msvc, libstdcxx, libcxx, libcxx-alt) or the path
       of a JSON file describing one;
    2. the layout ``hoi4-harness mem-probe --save`` found on this machine, when it was saved for
       an executable of the same size (a game update is probed again);
    3. ``default`` (what the process itself shows, LinuxProcess), else the platform default
       (:func:`default_layout`)."""
    env = os.environ if environ is None else environ
    named = (env.get(LAYOUT_ENV) or "").strip()
    if named:
        found = _layout_from(named)
        if found is None:
            try:
                found = _layout_from(json.loads(Path(named).read_text(encoding="utf-8")))
            except (OSError, ValueError):
                found = None
        if found is None:
            raise _channel_error(f"{LAYOUT_ENV}={named!r} is not a known layout "
                                 f"({', '.join(varnodes.LAYOUTS)}) or a JSON file describing one")
        return found
    try:
        saved = json.loads(saved_layout_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    if isinstance(saved, dict):
        size = None
        try:
            size = Path(executable).stat().st_size if executable else None
        except OSError:
            pass
        if saved.get("exe_size") == size and size is not None:
            found = _layout_from(saved.get("layout"))
            if found is not None:
                return found
    return default or default_layout(osname, executable)


def save_layout(layout: varnodes.NodeLayout, executable: Path, home: Path | None = None) -> Path:
    """Record the layout a probe found for ``executable`` (its size identifies the build)."""
    path = saved_layout_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"layout": layout.to_json(), "executable": str(executable),
           "exe_size": Path(executable).stat().st_size}
    path.write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
    return path


# --- Linux ---------------------------------------------------------------------------------------


def yama_scope(path: Path = YAMA) -> int | None:
    """``kernel.yama.ptrace_scope``, or None on a kernel without Yama (no restriction)."""
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def linux_refusal(pid: int, scope: int | None, error: OSError | None = None) -> str:
    """Why this process may not read ``pid``, and what the person can do. Changes nothing."""
    head = f"Linux refused access to the game's memory (PID {pid}"
    head += f", {error.strerror or error}" if error is not None else ""
    head += ")."
    if scope == 1:
        return (f"{head} kernel.yama.ptrace_scope is 1: a process may read another only as its "
                "ancestor, or when the target named it. play-ai's launch does that naming when "
                "it starts the game itself; a game started from Steam, or through a launch "
                "prefix that starts it as a child, has not. Quit the game and let play-ai start "
                "it. Nothing was changed on your system; the plan path is used meanwhile "
                "(docs/platforms.md, \"The launch shim\").")
    if scope in (2, 3):
        return (f"{head} kernel.yama.ptrace_scope is {scope}: only an administrator "
                f"{'(CAP_SYS_PTRACE) ' if scope == 2 else ''}may read another process"
                f"{', and nobody at all at 3' if scope == 3 else ''}. play-ai does not ask for "
                "that; the plan path is used (docs/platforms.md).")
    return (f"{head} The game must run as the same user as play-ai, and its executable must be "
            "readable and not setuid. A game inside a Flatpak or Snap sandbox, or in another "
            "pid namespace, cannot be read. The plan path is used (docs/platforms.md).")


def parse_maps(text: str) -> list[tuple[int, int]]:
    """(base, size) of the private, read-write, anonymous mappings of a ``/proc/<pid>/maps``:
    the heap (``[heap]`` and unnamed mappings). Files, the stacks and the kernel's pages are
    left out, as WinProcess leaves out images and mapped files."""
    out = []
    for line in text.splitlines():
        parts = line.split(None, 5)
        if len(parts) < 5:
            continue
        perms = parts[1]
        if not perms.startswith("rw") or len(perms) < 4 or perms[3] != "p":
            continue
        name = parts[5].strip() if len(parts) > 5 else ""
        if name and name != "[heap]" and not name.startswith("[anon"):
            continue
        try:
            lo, hi = (int(x, 16) for x in parts[0].split("-"))
        except ValueError:
            continue
        if hi > lo:
            out.append((lo, hi - lo))
    return out


class LinuxProcess:
    """``/proc/<pid>/mem`` opened once; ``regions`` re-reads ``/proc/<pid>/maps`` each call."""

    def __init__(self, pid: int, fd: int, read_only: bool, proc: Path = Path("/proc"),
                 layout: varnodes.NodeLayout | None = None):
        self.pid, self._fd, self.read_only, self._proc = int(pid), fd, read_only, Path(proc)
        try:
            self.image = os.readlink(self._proc / str(pid) / "exe")
        except OSError:
            self.image = ""
        self.create_time = self._start_ticks() or 0
        self.layout = layout or layout_for(Path(self.image) if self.image else None, LINUX,
                                           default=self._library_layout())

    def _library_layout(self) -> varnodes.NodeLayout | None:
        """The C++ library the game has mapped says which string it uses: libc++ (clang) or
        libstdc++. None when neither shows (statically linked): the platform default stays."""
        try:
            text = (self._proc / str(self.pid) / "maps").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        if "/libc++.so" in text:
            return varnodes.LIBCXX
        return varnodes.LIBSTDCXX if "/libstdc++.so" in text else None

    @classmethod
    def open(cls, pid: int, read_only: bool = False, proc: Path = Path("/proc")) -> LinuxProcess:
        path = Path(proc) / str(int(pid)) / "mem"
        try:
            fd = os.open(path, os.O_RDONLY if read_only else os.O_RDWR)
        except FileNotFoundError as exc:
            raise _channel_error(f"PID {pid} is not running ({path} does not exist)") from exc
        except OSError as exc:
            raise _channel_error(linux_refusal(int(pid), yama_scope(), exc)) from exc
        try:
            return cls(int(pid), fd, read_only, Path(proc))
        except Exception:
            os.close(fd)
            raise

    def _start_ticks(self) -> int | None:
        """The process's start time in clock ticks since boot (field 22 of its stat line), or
        None once it has exited or become a zombie."""
        try:
            stat = (self._proc / str(self.pid) / "stat").read_text(encoding="utf-8", errors="replace")
            fields = stat[stat.rindex(")") + 2:].split()
            return None if fields[0] == "Z" else int(fields[19])
        except (OSError, ValueError, IndexError):
            return None

    def regions(self) -> list[tuple[int, int]]:
        try:
            text = (self._proc / str(self.pid) / "maps").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        return parse_maps(text)

    def read(self, address: int, size: int) -> bytes:
        """What could be read: a range that runs into an unmapped page comes back short."""
        if self._fd is None:
            return b""
        out = bytearray()
        while len(out) < size:
            try:
                got = os.pread(self._fd, size - len(out), address + len(out))
            except (OSError, OverflowError, ValueError):
                break
            if not got:
                break
            out += got
        return bytes(out)

    def write(self, address: int, data: bytes) -> None:
        if self.read_only:
            raise _channel_error("this process handle was opened read-only")
        try:
            put = os.pwrite(self._fd, data, address)
        except OSError as exc:
            raise _channel_error(f"write to /proc/{self.pid}/mem at {address:#x} failed: {exc}") from exc
        if put != len(data):
            raise _channel_error(f"write to /proc/{self.pid}/mem at {address:#x} was short ({put} bytes)")

    def alive(self) -> bool:
        """Still the process that was opened: running, and with the same start time (a pid
        the kernel has given to another process is not it)."""
        return self._fd is not None and self._start_ticks() == self.create_time

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


# --- macOS ---------------------------------------------------------------------------------------

KERN_SUCCESS = 0
VM_PROT_READ, VM_PROT_WRITE = 1, 2
VM_REGION_BASIC_INFO_64 = 9
VM_REGION_BASIC_INFO_COUNT_64 = 9            # the struct's size in 32-bit words
MAC_TOP = 0x7FFF_FFFF_F000


def mac_refusal(pid: int, code: int, root: bool, sip: str | None = None, hardened: bool | None = None) -> str:
    """Why task_for_pid said no, and what would be needed. Changes nothing."""
    head = f"macOS refused the game's task port (PID {pid}, task_for_pid returned {code})."
    if not root:
        return (f"{head} macOS gives another program's memory only to root, or to a program "
                "signed with the debugger entitlement. play-ai runs as you and asks for neither, "
                "so the live channel is off and the plan path is used: a revised plan applies "
                "from the next launch (docs/platforms.md, \"macOS memory access\").")
    return (f"{head} Even root was refused. The likely cause, not checked here, is that the game "
            "is signed with the hardened runtime while System Integrity Protection is on "
            "(`codesign -dv --entitlements - <the game's app>` and `csrutil status` show both). "
            "play-ai does not turn SIP off or re-sign the game. The plan path is used "
            "(docs/platforms.md, \"macOS memory access\").")


class MachApi:  # pragma: no cover - needs macOS. Never executed on a Mac as of #470.
    """The few Mach calls, bound once with their argument types."""

    def __init__(self):
        import ctypes

        self.ct = ctypes
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        self.lib = lib
        self.self_task = ctypes.c_uint.in_dll(lib, "mach_task_self_").value
        u32, u64, ptr = ctypes.c_uint32, ctypes.c_uint64, ctypes.c_void_p
        lib.task_for_pid.argtypes = (u32, ctypes.c_int, ctypes.POINTER(u32))
        lib.task_for_pid.restype = ctypes.c_int
        lib.mach_vm_region.argtypes = (u32, ctypes.POINTER(u64), ctypes.POINTER(u64), ctypes.c_int, ptr,
                                       ctypes.POINTER(u32), ctypes.POINTER(u32))
        lib.mach_vm_region.restype = ctypes.c_int
        lib.mach_vm_read_overwrite.argtypes = (u32, u64, u64, ptr, ctypes.POINTER(u64))
        lib.mach_vm_read_overwrite.restype = ctypes.c_int
        lib.mach_vm_write.argtypes = (u32, u64, ptr, u32)
        lib.mach_vm_write.restype = ctypes.c_int
        lib.mach_port_deallocate.argtypes = (u32, u32)
        lib.mach_port_deallocate.restype = ctypes.c_int
        lib.proc_pidpath.argtypes = (ctypes.c_int, ptr, u32)
        lib.proc_pidpath.restype = ctypes.c_int

    def task_for_pid(self, pid: int) -> tuple[int, int]:
        task = self.ct.c_uint32(0)
        code = self.lib.task_for_pid(self.self_task, int(pid), self.ct.byref(task))
        return code, task.value

    def region(self, task: int, address: int) -> tuple[int, int, int, bool] | None:
        """The first region at or after ``address``: (base, size, protection, shared), or None
        past the last one."""
        ct = self.ct
        addr, size = ct.c_uint64(address), ct.c_uint64(0)
        info = (ct.c_uint32 * VM_REGION_BASIC_INFO_COUNT_64)()
        count, name = ct.c_uint32(VM_REGION_BASIC_INFO_COUNT_64), ct.c_uint32(0)
        code = self.lib.mach_vm_region(task, ct.byref(addr), ct.byref(size), VM_REGION_BASIC_INFO_64,
                                       info, ct.byref(count), ct.byref(name))
        if code != KERN_SUCCESS:
            return None
        if name.value:
            self.lib.mach_port_deallocate(self.self_task, name.value)
        # vm_region_basic_info_64: protection, max_protection, inheritance, shared, reserved, ...
        return addr.value, size.value, int(info[0]), bool(info[3])

    def read(self, task: int, address: int, size: int) -> bytes:
        ct = self.ct
        buf = ct.create_string_buffer(size)
        got = ct.c_uint64(0)
        code = self.lib.mach_vm_read_overwrite(task, address, size, buf, ct.byref(got))
        return buf.raw[:got.value] if code == KERN_SUCCESS else b""

    def write(self, task: int, address: int, data: bytes) -> int:
        buf = self.ct.create_string_buffer(data, len(data))
        return self.lib.mach_vm_write(task, address, buf, len(data))

    def release(self, task: int) -> None:
        self.lib.mach_port_deallocate(self.self_task, task)

    def path(self, pid: int) -> str:
        buf = self.ct.create_string_buffer(4096)
        n = self.lib.proc_pidpath(int(pid), buf, 4096)
        return buf.raw[:n].decode("utf-8", "replace") if n > 0 else ""


def _mac_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True                       # it exists; we may not signal it
    return True


class MacProcess:
    """A task port for ``pid`` and the Mach VM calls on it. ``api`` is :class:`MachApi`, or a
    fake with the same methods."""

    PAGE = 4096

    def __init__(self, pid: int, task: int, api, read_only: bool,
                 layout: varnodes.NodeLayout | None = None,
                 created: Callable[[int], float | None] | None = None):
        self.pid, self._task, self._api, self.read_only = int(pid), task, api, read_only
        self.image = api.path(pid)
        self._created = created or _mac_created
        self.create_time = int(self._created(self.pid) or 0)
        self.layout = layout or layout_for(Path(self.image) if self.image else None, MACOS)

    @classmethod
    def open(cls, pid: int, read_only: bool = False, api=None, root: bool | None = None) -> MacProcess:
        api = api or MachApi()
        code, task = api.task_for_pid(int(pid))
        if code != KERN_SUCCESS or not task:
            if not _mac_alive(pid):
                raise _channel_error(f"PID {pid} is not running")
            is_root = (os.geteuid() == 0) if root is None and hasattr(os, "geteuid") else bool(root)
            raise _channel_error(mac_refusal(int(pid), code, is_root))
        try:
            return cls(int(pid), task, api, read_only)
        except Exception:
            api.release(task)
            raise

    def regions(self) -> list[tuple[int, int]]:
        out = []
        address = 0
        while address < MAC_TOP and self._task:
            found = self._api.region(self._task, address)
            if found is None:
                break
            base, size, protection, shared = found
            if size <= 0:
                break
            if protection & (VM_PROT_READ | VM_PROT_WRITE) == (VM_PROT_READ | VM_PROT_WRITE) and not shared:
                out.append((base, size))
            address = base + size
        return out

    def read(self, address: int, size: int) -> bytes:
        """mach_vm_read_overwrite reads all or nothing; a range it refuses is read again page
        by page up to the first page that cannot be read, so a short read comes back short."""
        if not self._task:
            return b""
        data = self._api.read(self._task, address, size)
        if len(data) == size:
            return data
        out = bytearray()
        while len(out) < size:
            step = min(self.PAGE - (address + len(out)) % self.PAGE, size - len(out))
            page = self._api.read(self._task, address + len(out), step)
            out += page
            if len(page) < step:
                break
        return bytes(out)

    def write(self, address: int, data: bytes) -> None:
        if self.read_only:
            raise _channel_error("this process handle was opened read-only")
        code = self._api.write(self._task, address, data)
        if code != KERN_SUCCESS:
            raise _channel_error(f"mach_vm_write at {address:#x} failed: kern_return {code}")

    def alive(self) -> bool:
        if not self._task or not _mac_alive(self.pid):
            return False
        now = self._created(self.pid)
        return now is not None and int(now) == self.create_time

    def close(self) -> None:
        if self._task:
            self._api.release(self._task)
            self._task = 0


def _mac_created(pid: int) -> float | None:
    """The process's creation time from ``ps``; None once it has exited."""
    import subprocess
    import time

    try:
        done = subprocess.run(["ps", "-p", str(int(pid)), "-o", "stat=,lstart="], capture_output=True,
                              text=True, timeout=20, env=dict(os.environ, LC_ALL="C", LANG="C"))
    except (OSError, subprocess.SubprocessError):
        return None
    parts = done.stdout.split()
    if len(parts) < 6 or parts[0].startswith("Z"):
        return None
    try:
        return time.mktime(time.strptime(" ".join(parts[1:6]), "%a %b %d %H:%M:%S %Y"))
    except ValueError:
        return None


# --- the dispatcher ------------------------------------------------------------------------------


def opener(osname: str | None = None) -> Callable[..., object]:
    """``open(pid, read_only=False)`` for this OS: WinProcess.open on Windows (the code it
    always ran), LinuxProcess.open, MacProcess.open."""
    osname = osname or current()
    if osname == LINUX:
        return LinuxProcess.open
    if osname == MACOS:
        return MacProcess.open
    from ..memchannel import WinProcess

    return WinProcess.open


def access_report(osname: str | None = None) -> list[str]:
    """What this machine's rules say about reading the game, for ``hoi4-harness platform``.
    Reads one kernel setting; changes nothing."""
    osname = osname or current()
    if osname == LINUX:
        scope = yama_scope()
        words = {None: "no Yama: a process may read another of the same user",
                 0: "0: a process may read another of the same user",
                 1: "1: only an ancestor, or a process the game named; play-ai's launch shim "
                    "names play-ai when play-ai starts the game",
                 2: "2: administrators only; the live channel cannot be used, the plan path is",
                 3: "3: nobody; the live channel cannot be used, the plan path is"}
        return [f"memory access    kernel.yama.ptrace_scope = {words.get(scope, scope)}"]
    if osname == MACOS:
        root = hasattr(os, "geteuid") and os.geteuid() == 0
        return ["memory access    macOS gives a program's memory to root or a debugger-entitled "
                "caller only" + ("; running as root" if root else "; not root: the live channel "
                                 "will be refused and the plan path used")]
    return ["memory access    same user, no administrator right (ReadProcessMemory)"]
