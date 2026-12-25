"""Processes per OS (#469): the running game, starting it, the helpers, the desktop shortcut, and
the test mode's user-folder check.

Windows keeps its own code (session_pids' Toolhelp32 list, play_session's tasklist and job
object); the functions here are what Linux and macOS use instead, and each takes its probes
(the /proc folder, the ``ps`` runner) as arguments so the tests fake them.

* Linux reads ``/proc``: a process is the game when its executable, its first argument or its
  name is ``hoi4``; its creation time is field 22 of ``/proc/<pid>/stat`` (clock ticks since
  boot) plus the boot time of ``/proc/stat``.
* macOS asks ``ps -axo pid=,stat=,lstart=,comm=`` (no private API, no extra package).

A process list that cannot be read raises :class:`ProcessListError`: the caller decides (the
"is the game running" check treats it as running, so nothing is changed under a game).
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path

from . import LINUX, MACOS, WINDOWS, current, game_image, gamepaths

SHIM = Path(__file__).with_name("launch_shim.py")
PTRACE_ANY_ENV = "HOI4_PTRACE_ANY"
#: Extra words put before the game's command line off Windows, e.g. the Steam runtime's
#: ``run.sh``. Unset by default: the game is started directly.
LAUNCH_PREFIX_ENV = "HOI4_LAUNCH_PREFIX"
PR_SET_PDEATHSIG = 1
SIGTERM = 15


class ProcessListError(RuntimeError):
    """The process list could not be read."""


# --- the running game ----------------------------------------------------------------------------


def _linux_boot_time(proc: Path) -> float:
    for line in _read(proc / "stat").splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    raise ProcessListError(f"{proc / 'stat'} has no btime line")


def _linux_names(folder: Path) -> set[str]:
    """Every name ``folder`` (a /proc/<pid>) gives its process: the executable's file name, the
    first argument's, and the kernel's short name."""
    names = set()
    try:
        names.add(os.path.basename(os.readlink(folder / "exe")))
    except OSError:
        pass
    try:
        first = (folder / "cmdline").read_bytes().split(b"\0", 1)[0].decode("utf-8", "replace")
        if first:
            names.add(os.path.basename(first))
    except OSError:
        pass
    try:
        names.add(_read(folder / "comm").strip())
    except OSError:
        pass
    return names


def linux_games(image: str = "hoi4", proc: Path = Path("/proc"),
                ticks: float | None = None) -> list[tuple[int, float]]:
    """(pid, creation time in epoch seconds) of every process named ``image`` under ``proc``."""
    try:
        entries = [e for e in os.listdir(proc) if e.isdigit()]
        boot = _linux_boot_time(Path(proc))
    except OSError as exc:
        raise ProcessListError(f"cannot read {proc}: {exc}") from exc
    if ticks is None:
        ticks = float(os.sysconf("SC_CLK_TCK")) if hasattr(os, "sysconf") else 100.0
    wanted = {image, image.lower()}
    out = []
    for entry in entries:
        folder = Path(proc) / entry
        if not (_linux_names(folder) & wanted):
            continue
        try:
            stat = _read(folder / "stat")
            # The name (field 2) is in brackets and may hold spaces: count from the last ")".
            fields = stat[stat.rindex(")") + 2:].split()
            if fields[0] == "Z":
                continue                             # a zombie: exited, not yet reaped
            started = float(fields[19])              # field 22 of the whole line
        except (OSError, ValueError, IndexError):
            continue                                 # it exited while we looked
        out.append((int(entry), boot + started / ticks))
    return out


def _c_locale_env() -> dict[str, str]:
    return dict(os.environ, LC_ALL="C", LANG="C")


def macos_games(image: str = "hoi4", run: Callable[..., subprocess.CompletedProcess] | None = None
                ) -> list[tuple[int, float]]:
    """(pid, creation time) of every process whose executable's file name is ``image``, from
    ``ps -axo pid=,stat=,lstart=,comm=`` (a line: ``  812 S    Thu Dec 25 10:11:12 2026
    /path/to/hoi4``). A zombie (state Z: exited, not yet reaped by play-ai) is not running."""
    run = run or subprocess.run
    try:
        done = run(["ps", "-axo", "pid=,stat=,lstart=,comm="], capture_output=True, text=True, timeout=30,
                   check=True, env=_c_locale_env())
    except (OSError, subprocess.SubprocessError) as exc:
        raise ProcessListError(f"cannot run ps: {type(exc).__name__}: {exc}") from exc
    out = []
    for line in done.stdout.splitlines():
        parts = line.split(None, 7)
        if len(parts) < 8 or not parts[0].isdigit() or parts[1].startswith("Z"):
            continue
        if os.path.basename(parts[7].strip()).lower() != image.lower():
            continue
        try:
            created = time.mktime(time.strptime(" ".join(parts[2:7]), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            continue
        out.append((int(parts[0]), created))
    return out


def list_games(image: str | None = None) -> list[tuple[int, float]]:
    """The running games on Linux or macOS as (pid, creation time). ProcessListError when the
    list cannot be read. Windows: session_pids.list_processes has its own code."""
    osname = current()
    image = image or game_image(osname)
    if osname == LINUX:
        return linux_games(image)
    if osname == MACOS:
        return macos_games(image)
    raise ProcessListError("plat.process.list_games is for Linux and macOS")


def game_running() -> bool:
    """Whether a game runs (Linux, macOS): the native ``hoi4``, or the Windows build under
    Proton (``hoi4.exe``). A list that cannot be read counts as running."""
    from . import game_images

    try:
        return any(list_games(image) for image in sorted(game_images()))
    except ProcessListError:
        return True


def kill_game(pid: int) -> None:
    """End ``pid`` off Windows. The launch shim made the game the leader of a session of its
    own, so its whole group goes (a launch prefix's children with it); a pid that leads no
    group is ended alone."""
    import signal

    pid = int(pid)
    try:
        if os.getpgid(pid) == pid and pid != os.getpgid(0):
            os.killpg(pid, signal.SIGKILL)
            return
    except (OSError, AttributeError):
        pass
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _read(path: Path) -> str:
    """A /proc file's text. Through ``open``, not ``Path.read_text``: the process list is also
    polled from a background thread (session_pids), and a test that counts ``Path.read_text``
    calls must not see /proc reads among them (#512)."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        return handle.read()


# --- starting the game ---------------------------------------------------------------------------


def launch_command(game_dir: Path, args: Sequence[str], *, tracer_pid: int | None = None,
                   osname: str | None = None, environ: Mapping[str, str] | None = None,
                   python: str | None = None) -> list[str]:
    """The command that starts the game. Windows: ``hoi4.exe`` and its arguments, as always.
    The native Linux and macOS build: through the launch shim (launch_shim.py), which on Linux
    lets ``tracer_pid`` and the processes it starts read the game, then becomes the game, so
    the pid of the started process is the game's. A ``.exe`` off Windows (the Windows build
    under Proton, and the fake installs of the tests) is started directly: the shim would not
    help it. ``HOI4_LAUNCH_PREFIX`` puts words before the executable (a Steam runtime's
    ``run.sh``); a prefix that starts the game as a child instead of becoming it loses the
    shim's permission, and the game's pid is then found from the process list."""
    osname = osname or current()
    exe = gamepaths.native_executable(game_dir, osname)
    if exe is None:
        return [str(Path(game_dir) / gamepaths.EXECUTABLES[WINDOWS][0]), *args]
    command = [str(exe), *args]
    env = os.environ if environ is None else environ
    prefix = shlex.split(env.get(LAUNCH_PREFIX_ENV, "") or "")
    tracer: int | str = os.getpid() if tracer_pid is None else int(tracer_pid)
    if osname == LINUX and (env.get(PTRACE_ANY_ENV) or "").strip() == "1":
        tracer = "any"                    # the person asked: the probe from another terminal
    return [python or sys.executable, str(SHIM), str(tracer), *prefix, *command]


# --- the helpers ---------------------------------------------------------------------------------


def _die_with_parent():
    """The function a helper runs between fork and exec: SIGTERM when the thread that started
    it ends (Linux). libc is bound here, in the parent: the child only makes the one call, and
    a failure there must not stop the helper from starting. None where there is no prctl."""
    try:
        import ctypes

        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):
        return None

    def in_child() -> None:  # pragma: no cover - runs in the forked child
        try:
            prctl(PR_SET_PDEATHSIG, SIGTERM, 0, 0, 0)
        except Exception:  # noqa: BLE001
            pass

    return in_child


def helper_popen_kwargs(osname: str | None = None) -> dict:
    """Extra ``Popen`` arguments for play-ai's helpers (the responders, the overlay), so they end
    when play-ai does, however it ends. Windows: none (its job object does that, play_session.
    HelperJob). Linux: the kernel's parent-death signal, which reaches the helper itself, not
    the processes the helper started (the job object kills those too). macOS has no such call:
    none, and the helpers are ended by ``Session.finish`` only (a play-ai killed outright leaves
    them running; the overlay still exits by its ``--parent-pid``)."""
    if (osname or current()) == LINUX and sys.platform.startswith("linux"):
        hook = _die_with_parent()
        if hook is not None:
            return {"preexec_fn": hook}
    return {}


def quiet_python(python: str | Path | None = None, osname: str | None = None) -> Path:
    """The interpreter for a helper with no console: ``pythonw.exe`` beside ``python`` on
    Windows when it is there; elsewhere ``python`` itself (no console is opened anyway)."""
    python = Path(python or sys.executable)
    if (osname or current()) != WINDOWS:
        return python
    quiet = python.with_name("pythonw.exe")
    return quiet if quiet.exists() else python


# --- the desktop shortcut ------------------------------------------------------------------------

SHORTCUT_NAME = "Play HOI4 vs AI"


def desktop_dir(home: Path | None = None, environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    home = Path.home() if home is None else Path(home)
    return Path(env["XDG_DESKTOP_DIR"]) if env.get("XDG_DESKTOP_DIR") else home / "Desktop"


def desktop_entry(workdir: Path, python: str | None = None) -> str:
    """The Linux ``.desktop`` file: play-ai in a terminal, in ``workdir``."""
    command = f'"{python or sys.executable}" -m hoi4_harness.cli play-ai --pause-at-end'
    return ("[Desktop Entry]\nType=Application\nVersion=1.0\n"
            f"Name={SHORTCUT_NAME}\nComment=Play Hearts of Iron IV against an AI player\n"
            f"Exec={command}\nPath={workdir}\nTerminal=true\nCategories=Game;\n")


def command_script(workdir: Path, python: str | None = None) -> str:
    """The macOS ``.command`` file: Finder opens it in Terminal."""
    return ("#!/bin/sh\n"
            f"cd {shlex.quote(str(workdir))} || exit 1\n"
            f"exec {shlex.quote(str(python or sys.executable))} -m hoi4_harness.cli play-ai --pause-at-end\n")


def make_shortcut(workdir: Path, target_dir: Path | None = None, osname: str | None = None,
                  python: str | None = None) -> Path:
    """Write the desktop shortcut for Linux (a ``.desktop`` file) or macOS (a ``.command``
    file) and mark it executable. Returns the file."""
    osname = osname or current()
    desktop = Path(target_dir) if target_dir is not None else desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    if osname == MACOS:
        link = desktop / f"{SHORTCUT_NAME}.command"
        link.write_text(command_script(workdir, python), encoding="utf-8")
    elif osname == LINUX:
        link = desktop / "play-hoi4-vs-ai.desktop"
        link.write_text(desktop_entry(workdir, python), encoding="utf-8")
    else:
        raise ValueError("the Windows shortcut is play_session.make_shortcut's")
    link.chmod(0o755)
    return link


# --- the test mode: is the game using the test folder? (Linux) -----------------------------------


def open_files(pid: int, proc: Path = Path("/proc")) -> list[str]:
    """The paths of the files process ``pid`` has open (Linux, /proc/<pid>/fd), without its
    standard input, output and error: those are play-ai's, inherited, and say nothing about
    where the game keeps its files."""
    folder = Path(proc) / str(int(pid)) / "fd"
    out = []
    try:
        names = os.listdir(folder)
    except OSError:
        return out
    for name in names:
        if name in ("0", "1", "2"):
            continue
        try:
            out.append(os.readlink(folder / name))
        except OSError:
            continue
    return out


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def isolation_verdict(files: Iterable[str], test_dir: Path, real_roots: Iterable[Path]) -> str:
    """What the game's open files say about its user folder: ``real`` when one is under a
    folder of the person's own (it ignored the test folder: stop it), ``test`` when one is
    under ``test_dir`` and none under a real folder, ``unknown`` when neither shows yet."""
    test = os.path.realpath(test_dir)
    real = [os.path.realpath(root) for root in real_roots]
    seen_test = False
    for path in files:
        if not path.startswith("/"):
            continue                                  # a socket, a pipe
        resolved = os.path.realpath(path)
        if _inside(resolved, test):
            seen_test = True
        elif any(_inside(resolved, root) for root in real):
            return "real"
    return "test" if seen_test else "unknown"


def wait_isolated(pid: int, test_dir: Path, real_roots: Iterable[Path], *, clock: Callable[[], float],
                  sleep: Callable[[float], None], timeout_s: float = 30.0, poll_s: float = 0.5,
                  files: Callable[[int], list[str]] = open_files, settle_s: float = 5.0) -> str:
    """Poll the game's open files until they show a real folder (``real``), or the test folder
    and then ``settle_s`` more without a real one (``test``), or ``timeout_s`` passes
    (``unknown``). The caller stops the game unless the answer is ``test``.

    What this can and cannot see: only files open at the moment of a look. A game that opened,
    wrote and closed a file in a real folder between two looks is not seen."""
    real_roots = list(real_roots)
    start = clock()
    seen_test_at = None
    while True:
        verdict = isolation_verdict(files(pid), test_dir, real_roots)
        if verdict == "real":
            return verdict
        if verdict == "test" and seen_test_at is None:
            seen_test_at = clock()
        if seen_test_at is not None and clock() - seen_test_at >= settle_s:
            return "test"
        if seen_test_at is None and clock() - start >= timeout_s:
            return "unknown"
        sleep(poll_s)
