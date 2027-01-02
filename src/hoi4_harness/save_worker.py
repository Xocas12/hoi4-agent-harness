"""The save's two parses in a process of their own (#930).

A responder read every new save inside its own interpreter: the public world
(world_public.read) and the own country (world.read_world), five to six seconds of CPU on a
75 MB 1941 save and three times that beside a running game, once a game month. For that long
its chat thread, its looks and the live channel shared the interpreter lock with the parse.

``enable()`` (the long-running sight calls it) lets this process keep one child, started on the
first big save. The child reads the file and parses; the asking thread waits on a pipe, which
holds no interpreter lock, and gets back what the parse returns. With it come the save's bytes
and the index of its braces, so the readers that come after (the pages and views that read the
save's text) find in this process what a parse here would have left: the same bytes, no second
read of the file, no second pass for the index.

Whatever the child cannot do, the caller does itself, as before: ``public`` and ``own`` return
None and the caller reads in its own process. That covers a child that cannot be started, one
that died or did not answer in time, an answer that cannot be sent or read, and an error raised
by the parse itself, which the caller's own read then raises where it always did.

The child is ``python -m hoi4_harness.save_worker``: it answers on its standard output, reads
its questions from its standard input, and ends when that closes, which is when its parent
ends, however it ends. It opens no window.

The child runs at the responder's priority. On Windows ``HOI4_SAVE_WORKER_PRIORITY=below_normal``
starts it below normal instead (#1173): a parse is seconds of CPU that only the save watch
waits for. That is not the default. A PC with every core busy, which a full game beside four
responders is, gives a process below normal next to nothing, so the save is read late exactly
there; and in the one soak whose processes were looked at (V1-B) the children were not what
took the game's cores: none reached a tenth of a core. With it on, the responder itself keeps
its priority, and an answer that has not come after ``PATIENCE_S`` puts the child back to
normal until it has answered.
"""

from __future__ import annotations

import atexit
import io
import os
import pickle
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

#: ``0`` (or off, no, false) keeps every read in the asking process.
ENV = "HOI4_SAVE_WORKER"
#: Seconds one answer may take before the child is given up and the read is made here (a parse
#: takes three to five seconds alone and several times that beside a running game), and the
#: seconds its first word may take.
TIMEOUT_ENV = "HOI4_SAVE_WORKER_TIMEOUT"
TIMEOUT_S = 180.0
HELLO_S = 60.0
#: A save smaller than this is read where it is asked for: a test's save, a hand-made one.
MIN_BYTES = 4 << 20
#: How many children one process starts before it stops trying.
MAX_STARTS = 3
#: How many maps and name lists the child keeps (a responder has one of each).
CONTEXTS = 2
CREATE_NO_WINDOW = 0x08000000
#: ``below_normal`` starts the child below normal priority (Windows only: elsewhere a process
#: cannot take its priority back). ``normal``, any other word and nothing keep it at its
#: parent's.
PRIORITY_ENV = "HOI4_SAVE_WORKER_PRIORITY"
_BELOW = ("below_normal", "below-normal", "below normal", "belownormal")
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NORMAL_PRIORITY_CLASS = 0x00000020
#: Seconds one answer of a child below normal may take before the child is put back to normal
#: for the rest of it (at most half of what the answer may take at all). Short on purpose: on a
#: PC with every core busy a process below normal gets next to nothing, and a save's two parses
#: must not cost the responders' save turn (save_turn.WAIT_S) its minute.
PATIENCE_S = 10.0

_HEAD = struct.Struct("<Q")
_NAME = "hoi4_harness.save_worker"
_OFF = ("0", "off", "no", "false")


# --- one message: a small pickle, then its blobs as they are --------------------------------------


def _send(stream, kind: str, meta: dict, blobs=()) -> None:
    head = pickle.dumps((kind, meta, [len(b) for b in blobs]), protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(_HEAD.pack(len(head)))
    stream.write(head)
    for blob in blobs:
        stream.write(blob)
    stream.flush()


def _exactly(stream, size: int):
    data = stream.read(size) if size else b""
    return data if data is not None and len(data) == size else None


def _recv(stream):
    """``(kind, meta, blobs)``, or None when the stream ended."""
    head = _exactly(stream, _HEAD.size)
    if head is None:
        return None
    body = _exactly(stream, _HEAD.unpack(head)[0])
    if body is None:
        return None
    kind, meta, sizes = pickle.loads(body)
    blobs = []
    for size in sizes:
        blob = _exactly(stream, size)
        if blob is None:
            return None
        blobs.append(blob)
    return kind, meta, blobs


class _Out(pickle.Pickler):
    """An answer with the save's text, the map and the name lists left out. Each is named, and
    the reader puts its own in: the same text, decoded there from the same bytes (the answer's
    offsets are offsets into it, and the index and the memos go by the text object), and the
    map and the names it sent."""

    def __init__(self, file, named: dict[int, str]):
        super().__init__(file, protocol=pickle.HIGHEST_PROTOCOL)
        self._named = named

    def persistent_id(self, obj):
        return self._named.get(id(obj))


class _In(pickle.Unpickler):
    def __init__(self, file, named: dict):
        super().__init__(file)
        self._named = named

    def persistent_load(self, pid):
        return self._named[pid]()


# --- the child --------------------------------------------------------------------------------------


def _with_bytes(meta: dict, blobs: list, data, have, index, alone: bool = False) -> None:
    """Put the bytes an answer was parsed from, and the index of their braces, behind it, unless
    the asker holds that version of the file already."""
    from .adapters import savegame as sg
    from .adapters import saveindex

    held = sg.held_bytes()
    key = held[0] if held is not None and held[1] is data else None
    meta["key"], meta["data"], meta["index"] = key, False, False
    if data is None or (key is not None and key == have):
        # #1591: the asker read the bytes itself to ask for both halves at once; the index is
        # still made here and sent alone
        if data is not None and alone and index is not None and (found := index()) is not None:
            meta["index"] = True
            blobs.append(pickle.dumps(saveindex.export(found), protocol=pickle.HIGHEST_PROTOCOL))
        return
    meta["data"] = True
    blobs.append(data)
    if key is None:
        return
    found = index() if index is not None else None
    if found is not None:
        meta["index"] = True
        blobs.append(pickle.dumps(saveindex.export(found), protocol=pickle.HIGHEST_PROTOCOL))


def _op_hello(state: dict, meta: dict, blobs: list):
    return {"package": str(Path(__file__).resolve().parent), "pid": os.getpid(),
            "python": tuple(sys.version_info[:3])}, []


def _op_context(state: dict, meta: dict, blobs: list):
    contexts = state["contexts"]
    contexts[meta["number"]] = pickle.loads(blobs[0])
    for number in sorted(contexts)[:-CONTEXTS]:
        del contexts[number]
    return {}, []


def _op_public(state: dict, meta: dict, blobs: list):
    from . import world_public as WP
    from .adapters import saveindex

    WP._KEEP_BYTES.on = True
    try:
        world = WP.read(Path(meta["path"]))
    finally:
        WP._KEEP_BYTES.on = False
    data = world.__dict__.pop("_bytes", None)
    out: dict = {}
    parts = [pickle.dumps(world, protocol=pickle.HIGHEST_PROTOCOL)]
    _with_bytes(out, parts, data, meta.get("have"), lambda: saveindex.of_bytes(data))
    return out, parts


def _op_own(state: dict, meta: dict, blobs: list):
    from . import world as W
    from .adapters import savegame as sg
    from .adapters import saveindex

    layer, names = state["contexts"][meta["context"]]
    world = W.read_world(Path(meta["path"]), meta["me"], layer=layer, also=tuple(meta["also"]),
                         division_names=names)
    text, held = sg.held_text(), sg.held_bytes()
    if text is None or held is None or held[0] != text[0]:
        raise LookupError("the file changed while it was read")
    named = {id(text[1]): "text"}
    for name, thing in (("layer", layer), ("names", names)):
        if thing is not None and thing is not False:
            named[id(thing)] = name
    body = io.BytesIO()
    _Out(body, named).dump(world)
    out: dict = {}
    parts = [body.getvalue()]
    # by the bytes: an index of the text shares its arrays with the index of its bytes
    _with_bytes(out, parts, held[1], meta.get("have"), lambda: saveindex.of(text[1]),
                alone=bool(meta.get("index")))
    return out, parts


def _op_readings(state: dict, meta: dict, blobs: list):
    """#1591: what the detectors read from a save's text and the country's tag alone
    (readings.of_text), of the save the last read left here. Nothing when that is another. The
    text is the one they read, with the game's line ends (savegame.as_written)."""
    from . import readings
    from .adapters import savegame as sg

    held = sg.held_bytes()
    if held is None or held[0] != meta["key"] or held[1][:2] == b"PK":
        return {"held": False}, []
    try:
        return {"held": True}, [pickle.dumps(readings.of_text(sg.as_written(held[1]), meta["me"]),
                                             protocol=pickle.HIGHEST_PROTOCOL)]
    finally:
        readings.let_go()


_OPS = {"hello": _op_hello, "context": _op_context, "public": _op_public, "own": _op_own,
        "readings": _op_readings}
_PAIR = {"public": "own", "own": "public"}


def _forget() -> None:
    """Let go of the save the child read: its bytes, its text, the index and the memos."""
    import gc

    from .adapters import savegame as sg
    from .adapters import saveindex

    sg.forget()
    saveindex.forget()
    gc.collect()


def _holds_another(path) -> bool:
    """Whether the child holds a save that is not the version of ``path`` on disk now (#1456).
    False when the file cannot be looked at: the read that follows says why."""
    from .adapters import savegame as sg

    held = sg.held_bytes() or sg.held_text()
    if held is None or path is None:
        return False
    try:
        return held[0] != sg._save_key(Path(path))
    except OSError:
        return False


def _serve(inp, out) -> None:
    """Answer the questions on ``inp`` until it ends. One thread, and it reads only while it
    has nothing else to do: on Windows a thread blocked reading the standard input stalls the
    load of a DLL that looks at the standard handles when it starts (numpy's did, and the first
    parse never began)."""
    state: dict = {"contexts": {}}
    answered: dict = {}                 # kind -> the file version last answered for
    while True:
        try:
            ask = _recv(inp)
        except Exception:  # noqa: BLE001 - a question that cannot be read ends the child
            return
        if ask is None:
            return                      # the parent closed the pipe, or is gone
        kind, meta, blobs = ask
        began, cpu = time.perf_counter(), time.process_time()
        if kind in _PAIR and _holds_another(meta.get("path")):
            # #1456: the file was rewritten since the read the child holds. With a save every few
            # seconds a save's two reads are seldom of one version, the rule below never fired,
            # and the child kept up to three saves (0.9 to 1.0 GB where one is 0.33). What it
            # holds is of no use to a read of another version, so it goes before that read.
            answered.clear()
            try:
                _forget()
            except Exception:  # noqa: BLE001
                pass
        try:
            reply, parts = _OPS[kind](state, meta, blobs)
            said = "ok"
        except Exception as exc:  # noqa: BLE001 - the asker reads the save itself and gets the error
            reply, parts, said = {"type": type(exc).__name__, "text": str(exc)[:2000]}, [], "error"
        # what the answer cost here, for the asker's books (stats)
        reply["took"] = round(time.perf_counter() - began, 3)
        reply["cpu"] = round(time.process_time() - cpu, 3)
        try:
            _send(out, said, reply, parts)
        except Exception:  # noqa: BLE001 - nobody is listening
            return
        key = reply.get("key") if said == "ok" else None
        del reply, parts, blobs
        if meta.get("last"):
            # #1591: nothing else of this save is asked for here
            answered.clear()
            try:
                _forget()
            except Exception:  # noqa: BLE001
                pass
            continue
        if kind in _PAIR and key is not None:
            # A save is read twice, the public world and the own country, in either order. The
            # second read takes the bytes the first one left, and after it what the child held
            # of the save goes (some 400 MB for a 75 MB save): the next save is another file.
            if answered.get(_PAIR[kind]) == key:
                answered.clear()
                try:
                    _forget()
                except Exception:  # noqa: BLE001
                    pass
            else:
                answered[kind] = key


def main() -> int:
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    sys.stdout = sys.stderr             # a stray print must not land among the answers
    os.environ[ENV] = "0"               # the child reads; it never starts a child
    _serve(inp, out)
    return 0


# --- the asking process ---------------------------------------------------------------------------


def _argv() -> list[str]:
    return [sys.executable, "-m", _NAME]


def _low_priority() -> bool:
    """Whether a child started now runs below normal priority (#1173): only when asked for."""
    return os.name == "nt" and (os.environ.get(PRIORITY_ENV) or "").strip().lower() in _BELOW


def _after(seconds: float, call) -> threading.Timer:
    """``call`` after ``seconds``, on a daemon timer already started. The one place where the
    waits of an exchange meet the clock: a test puts its own timer here and says when it fires."""
    timer = threading.Timer(seconds, call)
    timer.daemon = True
    timer.start()
    return timer


def _spawn(low: bool = False) -> subprocess.Popen:
    if not sys.executable:
        raise OSError("no interpreter to start it with")
    env = dict(os.environ)
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env[ENV] = "0"
    kwargs: dict = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                    "env": env}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW      # no window over the game
        if low:
            # #1173: the child alone. This process, which answers the chat, stays as it is.
            kwargs["creationflags"] |= BELOW_NORMAL_PRIORITY_CLASS
    return subprocess.Popen(_argv(), **kwargs)


def _set_priority(proc, priority: int) -> bool:
    """Give the child ``proc`` a priority class. False when it was not done (and off Windows,
    where it is never tried)."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k.SetPriorityClass.restype = wintypes.BOOL
        k.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = k.OpenProcess(0x0200, False, int(proc.pid))       # PROCESS_SET_INFORMATION
        if not handle:
            return False
        try:
            return bool(k.SetPriorityClass(handle, priority))
        finally:
            k.CloseHandle(handle)
    except Exception:  # noqa: BLE001 - the child keeps the priority it has
        return False


def _timeout() -> float:
    try:
        return float(os.environ.get(TIMEOUT_ENV) or TIMEOUT_S)
    except ValueError:
        return TIMEOUT_S


class _Child:
    """One child and the questions put to it, one at a time."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self.starts = 0
        #: Why the last question had no answer (the child's own error, or what ended it).
        self.error: str | None = None
        #: No more children in this process (MAX_STARTS failed).
        self.off = False
        #: (id(layer), id(names)) -> (number, layer, names): kept so the ids stay theirs.
        self.contexts: dict[tuple[int, int], tuple] = {}
        self.sent: set[int] = set()
        self.numbered = 0
        self.counts = {"public": 0, "own": 0, "fallback": 0}
        #: kind -> the last answer's seconds: ``wait`` (the asker, from question to answer),
        #: ``child`` and ``child_cpu`` (the child's own clock and CPU for it), ``take`` (the
        #: asker, to make the answer its own).
        self.last: dict[str, dict] = {}
        #: The child was started below normal priority, and how many answers it was put back
        #: to normal for because they had not come after PATIENCE_S (#1173).
        self.low = False
        self.hurried = 0
        self._tail = b""

    # -- the process ---------------------------------------------------------------------------

    def _alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _start(self) -> bool:
        if self.off or self.starts >= MAX_STARTS:
            self.off = True
            return False
        self.starts += 1
        self.sent = set()
        self._tail = b""
        try:
            self.low = _low_priority()
            self.proc = _spawn(self.low)
        except Exception as exc:  # noqa: BLE001 - no child: every read stays here
            self.proc = None
            self.error = f"not started: {type(exc).__name__}: {exc}"
            return False
        threading.Thread(target=self._drain, args=(self.proc,), name="save-worker-stderr",
                         daemon=True).start()
        hello = self._exchange("hello", {}, wait=min(HELLO_S, _timeout()))
        if hello is None:
            return False
        here = str(Path(__file__).resolve().parent)
        if os.path.normcase(str(hello[0].get("package"))) != os.path.normcase(here):
            self._drop(self.proc, f"another copy of the harness answered ({hello[0].get('package')})")
            return False
        return True

    def _drain(self, proc) -> None:
        try:
            for line in proc.stderr:
                self._tail = (self._tail + line)[-2000:]
        except Exception:  # noqa: BLE001 - the pipe closed
            pass

    def _drop(self, proc, why: str) -> None:
        said = self._tail.decode("utf-8", "replace").strip()
        self.error = why + (f" | {said[-600:]}" if said else "")
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.kill()
        except Exception:  # noqa: BLE001
            pass
        for stream in (proc.stdin, proc.stdout):
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        if self.proc is proc:
            self.proc = None

    def _exchange(self, kind: str, meta: dict, blobs=(), wait: float | None = None):
        proc = self.proc
        late = []
        wait = _timeout() if wait is None else wait

        def give_up() -> None:
            late.append(True)
            try:
                proc.kill()                 # the read below then ends
            except Exception:  # noqa: BLE001
                pass

        timer = _after(wait, give_up)
        lifted = []

        def lift() -> None:
            # #1173: starved below normal (every core busy): normal until this answer is here
            if _set_priority(proc, NORMAL_PRIORITY_CLASS):
                lifted.append(True)

        hurry = None
        if self.low:
            hurry = _after(min(PATIENCE_S, wait / 2), lift)
        why = "the worker ended"
        try:
            _send(proc.stdin, kind, meta, blobs)
            answer = _recv(proc.stdout)
        except Exception as exc:  # noqa: BLE001 - a broken pipe, an answer that cannot be read
            answer, why = None, f"{type(exc).__name__}: {exc}"
        finally:
            timer.cancel()
            if hurry is not None:
                hurry.cancel()
                hurry.join(5.0)             # a lift under way is over before it is undone
        if lifted:
            self.hurried += 1
            if proc.poll() is None:
                _set_priority(proc, BELOW_NORMAL_PRIORITY_CLASS)
        if answer is None:
            self._drop(proc, f"no answer in {wait:g} s" if late else why)
            return None
        got, reply, parts = answer
        if got != "ok":
            self.error = f"{reply.get('type')}: {reply.get('text')}"
            return None
        return reply, parts

    def ask(self, kind: str, meta: dict, blobs=()):
        """The answer ``(meta, blobs)``, or None when there is none (``error`` says why)."""
        with self.lock:
            if not self._alive() and not self._start():
                return None
            return self._exchange(kind, meta, blobs)

    def ask_own(self, layer, names, meta: dict):
        """``ask('own', ...)`` once the child has this map and these names."""
        with self.lock:
            if not self._alive() and not self._start():
                return None
            key = (id(layer), id(names))
            found = self.contexts.get(key)
            if found is None:
                self.numbered += 1
                found = self.contexts[key] = (self.numbered, layer, names)
                for old in list(self.contexts)[:-CONTEXTS]:
                    self.sent.discard(self.contexts.pop(old)[0])
            number = found[0]
            if number not in self.sent:
                try:
                    blob = pickle.dumps((layer, names), protocol=pickle.HIGHEST_PROTOCOL)
                except Exception as exc:  # noqa: BLE001 - a map that cannot be sent
                    self.error = f"the map or the names cannot be sent: {type(exc).__name__}: {exc}"
                    return None
                if self._exchange("context", {"number": number}, [blob]) is None:
                    return None
                self.sent.add(number)
            if not self._alive():
                return None
            return self._exchange("own", {**meta, "context": number})

    def close(self) -> None:
        with self.lock:
            proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()              # its read ends, and it with it
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass


class _Ahead:
    """The own half of a save, asked of the child while the public half is on its way (#1591).

    The answer is taken by the read that wants exactly this (``own``): the same version of the
    save, country, neighbours, map and names. Any other read asks for itself, as before."""

    def __init__(self, child: _Child, held: tuple, mark: tuple | None, wanted: tuple, path: str,
                 now: bool = False):
        self.child, self.held, self.mark, self.wanted = child, held, mark, wanted
        self.now = now          # ``wanted`` is of this pass's beginning, not of the save before
        self.began = time.perf_counter()
        self.answered = self.began
        self.answer = None
        self.taken = False
        me, layer, also, names = wanted

        def run() -> None:
            try:
                self.answer = child.ask_own(layer, names, {
                    "path": path, "me": me, "also": also, "have": held[0], "index": True})
            except Exception as exc:  # noqa: BLE001 - the read that comes for it asks itself
                child.error = f"{type(exc).__name__}: {exc}"
            self.answered = time.perf_counter()

        self.thread = threading.Thread(target=run, name="save-worker-own", daemon=True)
        self.thread.start()


#: #1591: the session's folder, where one public parse serves every responder (share); None
#: where each makes its own.
_SHARE: Path | None = None
_LOG = None
#: The child that parses the public half for the session, in the responder that does so.
_HELPER: _Child | None = None
_AHEAD: _Ahead | None = None
#: What the last ``own`` was asked for: (me, layer, also, names).
_WANTED: tuple | None = None
#: The own half read last or being read now, by any reader of the process, and not asked ahead:
#: (the save's key, me, layer, names). A pass on that save asks for no second one (#1591).
_OWN_OF: tuple | None = None
SHARED = {"made": 0, "taken": 0, "alone": 0, "ahead": 0, "readings": 0}

_ON = False
_CHILD: _Child | None = None
_GUARD = threading.Lock()


def enable(on: bool = True) -> None:
    """From here on this process may hand its saves to a child (the long-running sight; a
    one-off reader and the tests read where they are)."""
    global _ON
    _ON = bool(on)


def enabled() -> bool:
    return _ON and (os.environ.get(ENV) or "1").strip().lower() not in _OFF


def share(folder, log=None) -> None:
    """From here on the public half of a save is parsed once for the session whose folder this
    is, and the own half at the same time (#1591). For a game where nobody plays, on a PC where
    the responders read a save at once (cli._save_turn); None turns it off. ``log``: where a
    save that was replaced before the worker opened it is said (own)."""
    global _SHARE, _LOG
    _SHARE, _LOG = (Path(folder), log) if folder else (None, None)


def _child_for(path) -> _Child | None:
    global _CHILD
    if not enabled():
        return None
    try:
        if Path(path).stat().st_size < MIN_BYTES:
            return None
    except OSError:
        return None
    with _GUARD:
        if _CHILD is None:
            _CHILD = _Child()
            atexit.register(close)
        return None if _CHILD.off else _CHILD


def _adopt(meta: dict, blobs: list, asked=None):
    """The bytes an answer was parsed from, as this process holds them from here on (savegame's
    own read of that version of the file finds them, and their index).

    ``asked`` is what savegame held when the question was put, ``(key, bytes)``: the child sends
    no bytes this process said it has. #1591: while the child parses (ten seconds under load),
    another reader of the process often takes the next save, and savegame holds only the newest.
    The answer was then thrown away and the whole save parsed again in this process's
    interpreter, which every other thread waits for."""
    from .adapters import savegame as sg
    from .adapters import saveindex

    key = meta.get("key")
    if meta.get("data"):
        data = blobs[1]
        if key is not None:
            data = sg.adopt(key, data)
            if meta.get("index") and data is blobs[1]:
                saveindex.install(data, pickle.loads(blobs[2]))
        return data
    held = asked if asked is not None and asked[0] == key else sg.held_bytes()
    if key is None or held is None or held[0] != key:
        raise LookupError("the bytes this answer was read from are not held here any more")
    if meta.get("index"):
        saveindex.install(held[1], pickle.loads(blobs[1]))
    return held[1]


def _failed(child: _Child, why: str | None = None) -> None:
    child.counts["fallback"] += 1
    if why:
        child.error = why


def _replaced(seconds: float) -> None:
    """One line for the log: the worker opened the file after the game had written over it."""
    if _LOG is None:
        return
    try:
        _LOG("save worker: the game had written the next save over the file when the worker "
             f"opened it (answered {seconds:.1f} s after it was asked): that answer is not used")
    except Exception:  # noqa: BLE001 - a line for the log; the read goes on
        pass


def _note(child: _Child, kind: str, began: float, answered: float, meta: dict) -> None:
    child.counts[kind] += 1
    child.last[kind] = {"wait": round(answered - began, 3), "child": meta.get("took"),
                        "child_cpu": meta.get("cpu"), "take": round(time.perf_counter() - answered, 3)}


def public(path, wants=None):
    """``world_public.read(path)`` done by the child, with the save's bytes riding along as
    ``_bytes`` (as under world_public._KEEP_BYTES); None when the caller is to read itself."""
    child = _child_for(path)
    if child is None:
        return None
    world = _public_shared(child, path, wants)
    if world is not None:
        return world
    from . import heavy
    from .adapters import savegame as sg

    held = sg.held_bytes()
    began = time.perf_counter()
    # #1553: the child computes, this process waits: a heavy turn held here goes to another job
    # for as long. Around the whole ask, the child's lock included: a job that holds the turn
    # never waits for that lock with it.
    with heavy.away():
        answer = child.ask("public", {"path": str(path), "have": held[0] if held else None})
    answered = time.perf_counter()
    if answer is None:
        _failed(child)
        return None
    try:
        meta, blobs = answer
        world = pickle.loads(blobs[0])
        world.__dict__["_bytes"] = _adopt(meta, blobs, held)
    except Exception as exc:  # noqa: BLE001 - an answer that cannot be taken: read here
        _failed(child, f"{type(exc).__name__}: {exc}")
        return None
    _note(child, "public", began, answered, meta)
    return world


def _public_shared(child: _Child, path, wants=None):
    """``public`` with the session's one parse (#1591), the own half asked of the child at the
    same time. ``wants`` says what that read will ask for, as of now (WorldObserver.wanted_now);
    without it, what the last one asked for. The world has ``_shared`` set: its own half is of
    this version of the save whatever the file holds by then. None when nothing is
    shared, and for a save this cannot be done for; the caller then goes the way it always did."""
    global _HELPER, _AHEAD
    if _SHARE is None:
        return None
    wanted, now = None, False
    if wants is not None:
        try:
            wanted = wants()
            now = wanted is not None
        except Exception:  # noqa: BLE001 - then what the last read asked for
            wanted = None
    wanted = wanted or _WANTED
    if wanted is None:
        return None
    from . import heavy, shared_parse
    from .adapters import savegame as sg

    try:
        stat = Path(path).stat()
        with heavy.away():
            held = sg._file_bytes(Path(path))
        key, data = held
        if (len(data) != key[2] or key[1] != stat.st_mtime_ns or not data.startswith(b"HOI4txt")
                or sg.cut_short(data) is not None):
            return None                 # refused, or still written: the usual read says which
    except OSError:
        return None
    mark = (str(path), stat.st_mtime, stat.st_size)
    began = time.perf_counter()
    with _GUARD:
        late = _AHEAD
        if late is not None and late.thread.is_alive():
            return None                 # the child is at another save still
        # The catch-up read (GameSight._catch_up) is often first at a save: its answer is the
        # observer's when this pass comes to its own half, and a second parse served nobody.
        of = _OWN_OF
        if not (of is not None and of[0] == key and of[1] == wanted[0] and of[2] is wanted[1]
                and of[3] is wanted[3]):
            _AHEAD = _Ahead(child, held, mark, wanted, str(path), now)
        if _HELPER is None:
            _HELPER = _Child()
            atexit.register(close)
        helper = _HELPER
    spent: dict = {}

    def make():
        got = helper.ask("public", {"path": str(path), "have": key, "last": True})
        if got is None or got[0].get("key") != key:
            return None                 # no answer, or the file is another save by now
        spent.update(got[0])
        return got[1][0]

    try:
        with heavy.away():
            found = shared_parse.take(_SHARE, key, make, ready=helper._alive())
        world = shared_parse.world_of(found[0]) if found is not None else None
    except Exception as exc:  # noqa: BLE001 - what cannot be shared is read as before
        child.error, world = f"shared parse: {type(exc).__name__}: {exc}", None
    if world is None:
        SHARED["alone"] += 1
        return None
    SHARED[found[1]] += 1
    world.__dict__["_bytes"], world.__dict__["_shared"] = data, mark
    _note(child, "public", began, time.perf_counter(),
          {"took": spent.get("took", 0.0), "cpu": spent.get("cpu", 0.0)})
    return world


def _version(path) -> tuple | None:
    """``(key, mark)`` of the save on disk now: savegame's name for it and the watch's."""
    from .adapters import savegame as sg

    try:
        stat = Path(path).stat()
        key = sg._save_key(Path(path))
    except OSError:
        return None
    if (key[1], key[2]) != (stat.st_mtime_ns, stat.st_size):
        return None                     # written between the two looks
    return key, (str(path), stat.st_mtime, stat.st_size)


def _from_ahead(path, wanted: tuple, mark: tuple | None) -> _Ahead | None:
    """The answer asked for ahead (_Ahead) when it is what this read wants: the save of the
    pass under way (``mark``), or else the version that is on disk now.

    The countries at war were those of the pass's beginning when it was asked (``now``): a war
    that began or ended since is the next save's, as it is for a read under way. Asked with the
    save before's, they must still be the same: in a world war they changed from save to save,
    and each time the own half was parsed a second time."""
    from .adapters import savegame as sg

    with _GUARD:
        ahead = _AHEAD
        if ahead is None or ahead.taken:
            return None
        me, layer, also, names = ahead.wanted
        if not (me == wanted[0] and layer is wanted[1] and names is wanted[3]
                and (also == wanted[2] or ahead.now)):
            return None
        if mark is not None:
            if ahead.mark != mark:
                return None
        else:
            try:
                if sg._save_key(Path(path)) != ahead.held[0]:
                    return None
            except OSError:
                return None
        ahead.taken = True
    return ahead


def _send_for_readings(child: _Child, key: tuple, mark: tuple, me: str) -> None:
    """Have the child read for the detectors what it can (_op_readings), while the pass goes on
    with the header here. A detector that comes before the answer reads for itself."""
    def run() -> None:
        from . import readings

        try:
            got = child.ask("readings", {"key": key, "me": me, "last": True})
            if got is not None and got[0].get("held"):
                readings.take(mark, pickle.loads(got[1][0]))
                SHARED["readings"] += 1
        except Exception as exc:  # noqa: BLE001 - the detectors read for themselves
            child.error = f"readings: {type(exc).__name__}: {exc}"

    threading.Thread(target=run, name="save-worker-readings", daemon=True).start()


def own(path, me: str, *, layer=None, also=(), division_names=None, mark=None):
    """``world.read_world(path, me, layer=..., also=..., division_names=...)`` done by the
    child; None when the caller is to read itself. ``mark``: the version of the file the pass
    under way is of (``(path, mtime, size)``, #1591); the answer is that one or None."""
    global _WANTED, _OWN_OF
    child = _child_for(path)
    if child is None:
        return None
    from . import heavy
    from .adapters import savegame as sg

    wanted = (me, layer, tuple(also), division_names)
    _WANTED = wanted
    ahead = _from_ahead(path, wanted, mark)
    if ahead is not None:
        with heavy.away():
            ahead.thread.join()
        answer, held, began, answered = ahead.answer, ahead.held, ahead.began, ahead.answered
        if answer is not None and answer[0].get("key") != held[0]:
            answer = None               # the file was another save when the child opened it
            _replaced(answered - began)
        ahead.answer = None
    if ahead is None or (answer is None and mark is None):
        if mark is not None:
            return None
        ahead = None
        held = sg.held_bytes()
        began = time.perf_counter()
        at = _version(path)
        if at is not None:
            _OWN_OF = (at[0], me, layer, division_names)
        with heavy.away():                  # as in public (#1553)
            answer = child.ask_own(layer, division_names,
                                   {"path": str(path), "me": me, "also": tuple(also),
                                    "have": held[0] if held else None})
        answered = time.perf_counter()
    if answer is None:
        _OWN_OF = None
        _failed(child)
        return None
    try:
        meta, blobs = answer
        data = _adopt(meta, blobs, held)
        key = meta["key"]
        named = {"text": lambda: sg.text_of(key, data), "layer": lambda: layer,
                 "names": lambda: division_names}
        world = _In(io.BytesIO(blobs[0]), named).load()
    except Exception as exc:  # noqa: BLE001
        _OWN_OF = None
        _failed(child, f"{type(exc).__name__}: {exc}")
        return None
    if ahead is not None:
        SHARED["ahead"] += 1
        mark = ahead.mark
    elif at is not None and at[0] == key:
        mark = at[1]
    if _SHARE is not None and mark is not None:
        _send_for_readings(child, key, mark, me)
    # #1648: until the world tree has its text. ``data`` is what the child parsed: _adopt gives
    # the bytes of the version the answer names, or raises.
    world.__dict__["_save_bytes"] = (key, data)
    _note(child, "own", began, answered, meta)
    return world


def stats() -> dict:
    """What the child has done for this process: answers by kind, reads that fell back to this
    process, children started, the last reason for no answer, the seconds of the last
    answer of each kind (``_Child.last``), and its priority (``low``, ``hurried``)."""
    child = _CHILD
    out = {"on": enabled(), "starts": 0, "public": 0, "own": 0, "fallback": 0, "error": None,
           "pid": None, "last": {}, "low": False, "hurried": 0, "shared": dict(SHARED)}
    if child is not None:
        out.update(child.counts)
        out["last"] = {kind: dict(row) for kind, row in child.last.items()}
        out["starts"], out["error"] = child.starts, child.error
        out["pid"] = child.proc.pid if child._alive() else None
        # #1173: whether the child runs below normal priority, and the answers it was put
        # back to normal for
        out["low"], out["hurried"] = child.low, child.hurried
    return out


def close() -> None:
    """End the child (its parent's exit does the same: its pipe closes), and the one that
    parses for the session."""
    global _CHILD, _HELPER, _AHEAD, _WANTED, _OWN_OF
    with _GUARD:
        children = (_CHILD, _HELPER)
        _CHILD = _HELPER = _AHEAD = _WANTED = _OWN_OF = None
    for child in children:
        if child is not None:
            child.close()


if __name__ == "__main__":
    from hoi4_harness.save_worker import main as _main

    raise SystemExit(_main())
