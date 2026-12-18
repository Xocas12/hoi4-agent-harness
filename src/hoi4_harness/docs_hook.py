"""``--isolation hook``: HOI4 started under Frida, its Documents folder answered by the rig.

HOI4 1.20.2.1 ignores ``-userdir``, ``userdir.txt`` and the launcher's ``gameDataPath`` (measured
12-17). It finds its user folder by calling shell32's ``SHGetFolderPathW(CSIDL_PERSONAL)`` and
appending ``Paradox Interactive/Hearts of Iron IV``. So the rig answers that one call itself:

* a helper process (``python -m hoi4_harness.docs_hook run``, started detached by the rig and
  booked in ``pids.json`` with role ``hook``) spawns ``hoi4.exe`` suspended through Frida,
  attaches an interceptor to ``SHGetFolderPathW`` that rewrites the out buffer to
  ``<rig>/docs`` when ``csidl & 0xff == 5`` and the call succeeded, and only then resumes it;
* ``<rig>/docs/Paradox Interactive/Hearts of Iron IV`` is a junction to ``<rig>/hoi4user``, so
  the game's whole user folder is the rig's;
* every call of the hooked functions is logged to a status file (JSON lines), the rewrites
  included; ``SHGetFolderPathA`` and ``SHGetKnownFolderPath`` are logged but never rewritten,
  so a call the hook does not cover shows up in the record instead of passing silently;
* the helper stays attached for the game's whole life: detaching unloads the interceptor, and a
  later call would get the person's real Documents. It exits when the game does. The teardown
  kills the game first and the helper after it;
* no rewrite within ``rewrite_timeout_s`` (30 s) and the helper kills the game it spawned; the rig
  checks the same and refuses the launch.

Nothing is written to the game install or to the person's folder, and nothing is sent to the
game window. ``frida`` is imported only inside the helper (tests pass a fake module).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

CSIDL_PERSONAL = 5
#: The game appends this to the Documents folder it is given.
GAME_SUBDIR = Path("Paradox Interactive") / "Hearts of Iron IV"
#: The out buffer of SHGetFolderPathW is MAX_PATH wide characters; stay well inside it.
MAX_DOCS_CHARS = 200
REWRITE_TIMEOUT_S = 30.0
#: Calls logged in full; after this many only the count grows (a game in a loop must not fill
#: the disk with its status file).
LOGGED_CALLS = 200
HELPER_IMAGE = "pythonw.exe"


class HookError(RuntimeError):
    """The hook cannot be set up safely; nothing was started."""


# --- the injected script ---------------------------------------------------------------------------


def hook_js(docs: str) -> str:
    """The Frida script: rewrite ``SHGetFolderPathW(CSIDL_PERSONAL)`` to ``docs``, log every call."""
    return """
'use strict';
const docs = __DOCS__;
const CSIDL_PERSONAL = __CSIDL__;
let shell32 = null;
try { shell32 = Process.getModuleByName('shell32.dll'); }
catch (e) { send({ev: 'error', error: 'shell32.dll not loaded at spawn: ' + e}); }
if (shell32 !== null) {
  const w = shell32.getExportByName('SHGetFolderPathW');
  Interceptor.attach(w, {
    onEnter(args) { this.csidl = args[1].toInt32(); this.out = args[4]; },
    onLeave(ret) {
      const hr = ret.toInt32();
      let before = null;
      try { before = this.out.readUtf16String(); } catch (e) { before = null; }
      let rewrote = false;
      if ((this.csidl & 0xff) === CSIDL_PERSONAL && hr === 0) {
        this.out.writeUtf16String(docs);
        rewrote = true;
      }
      send({ev: 'call', fn: 'SHGetFolderPathW', csidl: this.csidl, hr: hr, before: before,
            rewrote: rewrote});
    }
  });
  for (const name of ['SHGetFolderPathA', 'SHGetKnownFolderPath']) {
    let p = null;
    try { p = shell32.getExportByName(name); } catch (e) { p = null; }
    if (p === null) continue;
    Interceptor.attach(p, {
      onEnter(args) {
        let what = null;
        try {
          what = name === 'SHGetKnownFolderPath'
            ? Array.from(new Uint8Array(args[0].readByteArray(16)))
                .map(b => ('0' + b.toString(16)).slice(-2)).join('')
            : args[1].toInt32();
        } catch (e) { what = null; }
        send({ev: 'call', fn: name, what: what, rewrote: false});
      }
    });
  }
  send({ev: 'installed'});
}
""".replace("__DOCS__", json.dumps(docs)).replace("__CSIDL__", str(CSIDL_PERSONAL))


# --- the rig's Documents folder --------------------------------------------------------------------


def _norm(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")


def real_documents_roots() -> list[Path]:
    """The person's Documents folders, as the harness finds them (redirected or not). Only the
    folders named Documents: paths.documents_roots also offers the bare home folder as a
    candidate, and a rig under the profile (a temp folder) is not the person's Documents."""
    from . import paths

    return [root for root in paths.documents_roots() if root.name.lower() == "documents"]


def check_docs_path(docs: Path, real_roots: Iterable[Path] | None = None) -> str:
    """``docs`` as the hook writes it (Windows separators), or HookError: it must be absolute,
    short enough for the game's MAX_PATH buffer, and not overlap the person's Documents."""
    docs = Path(docs)
    if not docs.is_absolute():
        raise HookError(f"the hook's Documents folder must be absolute, not {docs}")
    text = str(docs).replace("/", "\\")
    if len(text) + len(str(GAME_SUBDIR)) + 2 > MAX_DOCS_CHARS:
        raise HookError(f"{text} is too long for the game's path buffer")
    real = overlapping(docs, real_documents_roots() if real_roots is None else real_roots)
    if real is not None:
        raise HookError(f"{text} overlaps the person's Documents folder {real}")
    return text


def overlapping(path: Path, roots: Iterable[Path]) -> Path | None:
    """The first of ``roots`` that ``path`` is, is inside, or contains; None when none is."""
    mine = _norm(Path(path))
    for real in roots:
        theirs = _norm(Path(real))
        if mine == theirs or mine.startswith(theirs + os.sep) or theirs.startswith(mine + os.sep):
            return Path(real)
    return None


def _junction_target(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except (OSError, ValueError):
        return None


def _make_junction(link: Path, target: Path) -> None:
    """A directory junction on Windows (no admin right needed); a symlink elsewhere (tests)."""
    if sys.platform == "win32":  # pragma: no cover - Windows only
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def ensure_docs(docs: Path, user: Path, *, make_junction: Callable[[Path, Path], None] | None = None) -> Path:
    """``docs/Paradox Interactive/Hearts of Iron IV`` as a junction to ``user`` (the rig's user
    folder). Idempotent; refuses a real folder or a junction elsewhere at that place (never
    deletes anything)."""
    docs, user = Path(docs), Path(user)
    if not user.is_dir():
        raise HookError(f"{user} does not exist: build the rig first")
    link = docs / GAME_SUBDIR
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(link):
        target = _junction_target(link)
        if target is None:
            raise HookError(f"{link} exists and is not a junction: refusing to touch it")
        if _norm(Path(target.removeprefix("\\\\?\\"))) != _norm(user):
            raise HookError(f"{link} points at {target}, not {user}")
        return link
    (make_junction or _make_junction)(link, user)
    return link


# --- the status file -------------------------------------------------------------------------------


def write_event(path: Path, event: dict) -> None:
    row = {"ts": round(time.time(), 3), **event}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


def read_events(path: Path) -> list[dict]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


@dataclass
class Status:
    """What the helper has reported so far."""

    game_pid: int | None = None
    hook_pid: int | None = None
    installed: bool = False
    rewrites: int = 0
    calls: int = 0
    unhandled: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    killed_no_rewrite: bool = False
    exited: bool = False

    def to_json(self) -> dict:
        return dict(vars(self))


def summarize(events: Sequence[dict]) -> Status:
    out = Status()
    for row in events:
        ev = row.get("ev")
        if ev == "spawned":
            out.game_pid = row.get("game_pid")
            out.hook_pid = row.get("hook_pid")
        elif ev == "installed":
            out.installed = True
        elif ev == "call":
            out.calls += 1
            if row.get("rewrote"):
                out.rewrites += 1
            elif row.get("fn") != "SHGetFolderPathW" and row.get("fn") not in out.unhandled:
                out.unhandled.append(str(row.get("fn")))
        elif ev == "calls":
            out.calls = max(out.calls, int(row.get("total") or 0))
            out.rewrites = max(out.rewrites, int(row.get("rewrites") or 0))
        elif ev == "error":
            out.errors.append(str(row.get("error")))
        elif ev == "no_rewrite_killed":
            out.killed_no_rewrite = True
        elif ev == "exit":
            out.exited = True
    return out


def wait_for_rewrite(path: Path, *, clock: Callable[[], float], sleep: Callable[[float], None],
                     timeout_s: float = REWRITE_TIMEOUT_S, poll_s: float = 0.5) -> Status:
    """Poll the status file until the helper reports a rewrite, an error or its exit, or until
    ``timeout_s``. The caller refuses the launch unless ``.rewrites`` is non-zero."""
    start = clock()
    while True:
        status = summarize(read_events(path))
        if status.rewrites or status.errors or status.exited or status.killed_no_rewrite:
            return status
        if clock() - start >= timeout_s:
            return status
        sleep(poll_s)


# --- the helper ------------------------------------------------------------------------------------


#: ``python -c`` program that puts ``argv[1]`` first on ``sys.path`` and runs this module from
#: there: the helper imports the checkout that launched it, whatever its working directory,
#: PYTHONPATH or installed copy (an editable install of an older checkout, 12-17).
HELPER_BOOT = ("import runpy,sys;sys.path.insert(0,sys.argv.pop(1));"
               "runpy.run_module('hoi4_harness.docs_hook',run_name='__main__',alter_sys=True)")


def helper_argv(python: str | Path, *, docs: Path, status: Path, game_dir: Path, args: Sequence[str],
                rewrite_timeout_s: float = REWRITE_TIMEOUT_S, src: Path | None = None) -> list[str]:
    """The helper's command line (the rig starts it detached, with no console). With ``src`` (a
    checkout's ``src`` folder) the helper runs that checkout's copy of this module."""
    head = ([str(python), "-c", HELPER_BOOT, str(src)] if src is not None
            else [str(python), "-m", "hoi4_harness.docs_hook"])
    return [*head, "run", "--docs", str(docs), "--status", str(status), "--game-dir", str(game_dir),
            "--rewrite-timeout", f"{rewrite_timeout_s:g}", "--", *args]


def helper_python(python: str | Path = sys.executable) -> Path:
    """``pythonw.exe`` beside ``python``: a console process started by WMI would open a window."""
    python = Path(python)
    quiet = python.with_name(HELPER_IMAGE)
    return quiet if quiet.is_file() else python


def run_helper(*, docs: Path, status: Path, game_dir: Path, args: Sequence[str],
               rewrite_timeout_s: float = REWRITE_TIMEOUT_S, frida_mod=None,
               clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
               real_roots: Iterable[Path] | None = None) -> int:
    """Spawn the game suspended, hook, resume, and stay attached until it exits. Exit codes:
    0 the game ran and exited; 2 refused before spawning; 3 no rewrite in time (game killed);
    4 the hook failed after the spawn (game killed)."""
    try:
        docs_text = check_docs_path(Path(docs), real_roots)
    except HookError as exc:
        write_event(status, {"ev": "error", "error": str(exc)})
        return 2
    if frida_mod is None:
        import frida as frida_mod  # noqa: PLC0415 - only the helper needs it
    exe = Path(game_dir) / "hoi4.exe"
    device = frida_mod.get_local_device()
    pid = device.spawn([str(exe), *args], cwd=str(game_dir))
    write_event(status, {"ev": "spawned", "game_pid": pid, "hook_pid": os.getpid(), "docs": docs_text,
                         "args": list(args)})
    gone = threading.Event()
    counts = {"total": 0, "rewrites": 0}
    lock = threading.Lock()

    def on_message(message, _data) -> None:
        payload = message.get("payload") if message.get("type") == "send" else None
        if payload is None:
            write_event(status, {"ev": "error", "error": str(message.get("description") or message)[:500]})
            return
        with lock:
            if payload.get("ev") == "call":
                counts["total"] += 1
                counts["rewrites"] += 1 if payload.get("rewrote") else 0
                if counts["total"] > LOGGED_CALLS:
                    return
            write_event(status, payload)

    def on_detached(reason, *_rest) -> None:
        write_event(status, {"ev": "detached", "reason": str(reason)})
        gone.set()

    try:
        session = device.attach(pid)
        session.on("detached", on_detached)
        script = session.create_script(hook_js(docs_text))
        script.on("message", on_message)
        script.load()
    except Exception as exc:  # noqa: BLE001 - the spawned game must not run unhooked
        write_event(status, {"ev": "error", "error": f"{type(exc).__name__}: {exc}"})
        _kill(device, pid)
        write_event(status, {"ev": "exit", "code": 4})
        return 4
    device.resume(pid)
    write_event(status, {"ev": "resumed"})
    start = clock()
    while not gone.is_set():
        with lock:
            rewrites = counts["rewrites"]
        if not rewrites and clock() - start >= rewrite_timeout_s:
            _kill(device, pid)
            write_event(status, {"ev": "no_rewrite_killed", "seconds": rewrite_timeout_s})
            write_event(status, {"ev": "exit", "code": 3})
            return 3
        sleep(1.0)
    with lock:
        write_event(status, {"ev": "calls", **counts})
    write_event(status, {"ev": "exit", "code": 0})
    return 0


def _kill(device, pid: int) -> None:
    try:
        device.kill(pid)
    except Exception:  # noqa: BLE001 - the rig kills it by PID too
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docs_hook", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="spawn hoi4.exe under the hook and stay attached")
    run.add_argument("--docs", type=Path, required=True)
    run.add_argument("--status", type=Path, required=True)
    run.add_argument("--game-dir", type=Path, required=True)
    run.add_argument("--rewrite-timeout", type=float, default=REWRITE_TIMEOUT_S)
    run.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    game_args = list(args.args[1:] if args.args[:1] == ["--"] else args.args)
    try:
        return run_helper(docs=args.docs, status=args.status, game_dir=args.game_dir, args=game_args,
                          rewrite_timeout_s=args.rewrite_timeout)
    except Exception as exc:  # noqa: BLE001 - the status file is the helper's only voice
        write_event(args.status, {"ev": "error", "error": f"{type(exc).__name__}: {exc}"})
        write_event(args.status, {"ev": "exit", "code": 1})
        return 1


if __name__ == "__main__":
    sys.exit(main())
