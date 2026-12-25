"""The launch shim for the native Linux and macOS game: a few lines that run in the process that
becomes the game, then replace themselves with it (#469).

    python launch_shim.py <tracer pid | any> <executable> [arguments...]

1. **Linux only: ``prctl(PR_SET_PTRACER, <tracer pid>)``.** Most distributions run the Yama
   security module with ``kernel.yama.ptrace_scope = 1``: a process may read another's memory
   only when it is its ancestor, or when the target has named it. This call is that naming: the
   process that will be the game says "play-ai, and every process play-ai starts, may attach
   to me". Attaching is the whole of ptrace: reading and writing the game's memory. "Every
   process play-ai starts" includes the AI responders and whatever tools they run. It is the
   mechanism Yama provides for this (crash reporters use it), it covers this one game process
   and that one tree, it ends when either exits, and it changes no system setting.
   Without it the live channel's responders, which are siblings of the game and not its parents,
   are refused, and the alternatives are system-wide (``sysctl kernel.yama.ptrace_scope=0``) or
   grant a capability to a whole interpreter (``setcap cap_sys_ptrace``). The harness does
   neither; docs/platforms.md describes them for the person who wants them.
   The setting belongs to the process, not to its program, so it is still there after ``exec``.
   A ``0`` tracer pid skips the call (``--no-live-channel``). ``any`` names every process of
   the same user (``PR_SET_PTRACER_ANY``): for this one game process, what ``ptrace_scope = 0``
   is for all. Only the person asks for it (``HOI4_PTRACE_ANY=1``), for the read-only probe
   run from another terminal (docs/platforms.md, probe 3); play-ai says so when it is on.
2. **A session of its own** (``setsid``): the game does not end when the terminal play-ai was
   started in closes, as on Windows.
3. ``exec`` the game: the pid play-ai got from starting this shim is the game's pid.

This file is run by path, not as a module, and imports nothing from the harness: it must work
whatever ``PYTHONPATH`` the game's environment has.
"""

from __future__ import annotations

import os
import sys

PR_SET_PTRACER = 0x59616D61          # "Yama"
ANY = "any"


def allow_tracer(pid: int | str, libc=None) -> str | None:
    """Name ``pid`` as allowed to read this process (Linux, Yama). None when it took, else why
    not: a kernel without Yama answers EINVAL, which means no such restriction exists either."""
    try:
        import ctypes

        if libc is None:
            libc = ctypes.CDLL(None, use_errno=True)
        who = ctypes.c_ulong(-1) if pid == ANY else int(pid)       # PR_SET_PTRACER_ANY is -1
        if libc.prctl(PR_SET_PTRACER, who, 0, 0, 0) != 0:

            return f"prctl(PR_SET_PTRACER) failed: errno {ctypes.get_errno()}"
    except (OSError, AttributeError) as exc:
        return f"prctl(PR_SET_PTRACER) is not available: {exc}"
    return None


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: launch_shim.py <tracer pid | any> <executable> [arguments...]", file=sys.stderr)
        return 2
    tracer, command = (ANY if argv[0] == ANY else int(argv[0])), argv[1:]
    if tracer and sys.platform.startswith("linux"):
        why = allow_tracer(tracer)
        if why:
            # Said, not fatal: the game still starts, and the live channel reports the refusal.
            print(f"launch shim: {why}", file=sys.stderr)
    try:
        os.setsid()
    except OSError:
        pass                              # already a session leader
    try:
        os.execvp(command[0], command)    # a prefix such as gamemoderun is found on PATH
    except OSError as exc:
        print(f"launch shim: could not start {command[0]}: {exc}", file=sys.stderr)
    return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
