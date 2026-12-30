"""A disk cache for the generated mod files (#823): a responder's start recomposed every event
file, every op dispatch and every playset catalog, minutes of CPU per country, and three
countries restarting at once with the game running took many minutes before one answered.

Every entry is keyed by the harness's own source (:func:`code_version`), the playset it was
built from (:func:`playset_key`) and the function's other inputs, so a start with nothing changed
reads back what the last one computed, and a change to any input (a plan's answer, a mod
update, an edited harness file) computes afresh. Outputs are those of the uncached path, byte
for byte (tests/test_823_*).

Two shapes: :func:`memo`, one file per entry, for the few large outputs (a country's op
dispatch, the steer_patch files, a catalog); and :func:`of_file`, one bundle file per kind for
the thousand small per-file results (a game file's parse, an event file's copy), keyed by the
source file's path, size and time so a hit reads neither the source nor a file of its own.

Entries are shared by every process on the machine: one country's compose is the next one's
hit. A :func:`memo` compute is leased (an ``O_EXCL`` file): another process that wants the same entry waits
for it a bounded time, and computes it itself when the holder is gone or slow, so no lease can
hold anyone for good. Writes are atomic (temp file, ``os.replace``); a damaged entry is a miss.

``HOI4_GENCACHE=0`` turns it off; ``HOI4_GENCACHE_DIR`` moves it (default: the user's local
cache folder, ``hoi4-harness/gencache``)."""

from __future__ import annotations

import atexit
import builtins
import dis
import hashlib
import json
import os
import pickle
import sys
import threading
import time
import types
import weakref
from pathlib import Path

ENV_OFF = "HOI4_GENCACHE"
ENV_DIR = "HOI4_GENCACHE_DIR"
#: Entries kept at most (bytes); the oldest go first when a write passes it.
LIMIT_BYTES = 3 * 1024 ** 3
#: A lease older than this is a crashed or stuck holder's (seconds).
LEASE_STALE_S = 600.0
#: How long a process waits for another's compute of the same entry before doing it itself.
LEASE_WAIT_S = 240.0

_STATS = {"hits": 0, "misses": 0, "waited": 0, "errors": 0}
_STATS_LOCK = threading.Lock()
_CODE: dict[str, str] = {}
_WRITES = {"n": 0}


def enabled() -> bool:
    return os.environ.get(ENV_OFF, "").strip().lower() not in ("0", "off", "no", "false")


def cache_dir() -> Path:
    given = os.environ.get(ENV_DIR, "").strip()
    if given:
        return Path(given)
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hoi4-harness" / "gencache"
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "hoi4-harness" / "gencache"


def stats() -> dict:
    """Hits and misses of this process; ``missed``: the kinds that were computed, with counts."""
    with _STATS_LOCK:
        out: dict = dict(_STATS)
        if _MISSED:
            out["missed"] = dict(sorted(_MISSED.items()))
        return out


_MISSED: dict[str, int] = {}


def _missed(kind: str) -> None:
    with _STATS_LOCK:
        _MISSED[kind] = _MISSED.get(kind, 0) + 1


def _count(name: str) -> None:
    with _STATS_LOCK:
        _STATS[name] += 1


def code_version() -> str:
    """A hash of every file of the installed package (sources and data), by path, size and
    modification time (a content hash read 18 MB at every start): an edit to any of them is a
    new version, so an entry is never read back by code that would compute it otherwise."""
    if "v" not in _CODE:
        root = Path(__file__).resolve().parent
        h = hashlib.sha256()
        from .playset_files import _files

        for rel, size, mtime in sorted(_files(root)):
            if "__pycache__" in rel or rel.endswith((".pyc", ".pyo")):
                continue
            h.update(f"{rel}|{size}|{mtime}\n".encode("utf-8", "replace"))
        _CODE["v"] = h.hexdigest()[:20]
    return _CODE["v"]


#: Names a closed function may not use: each reaches code or data its own bytecode does not name.
_OPEN_GLOBALS = frozenset({"globals", "locals", "vars", "eval", "exec", "compile", "__import__",
                           "importlib", "breakpoint", "input"})
_OPEN_ATTRS = frozenset({"modules", "import_module", "__globals__", "__builtins__", "__dict__",
                         "__subclasses__", "__code__"})
_CLOSED: dict[tuple, str] = {}
_CLOSED_LOCK = threading.Lock()


def _stdlib(value) -> bool:
    """``value`` is a module of the standard library, or a class or function defined in one
    (never an instance: what an object holds is data, and data must be plain to be hashed)."""
    if isinstance(value, types.ModuleType):
        name = value.__name__
    elif isinstance(value, (type, types.FunctionType, types.BuiltinFunctionType)):
        name = getattr(value, "__module__", None)
    else:
        return False
    return isinstance(name, str) and name.partition(".")[0] in sys.stdlib_module_names


def _plain_text(value) -> str | None:
    """A deterministic text of a value that cannot change under the function (text, numbers,
    tuples and frozensets of them, a compiled pattern); None for anything else."""
    if value is None or value is Ellipsis or isinstance(value, (str, bytes, int, float, complex, bool)):
        return f"{type(value).__name__}:{value!r}"
    if isinstance(value, (tuple, frozenset)):
        parts = [_plain_text(item) for item in value]
        if any(part is None for part in parts):
            return None
        if isinstance(value, frozenset):
            parts.sort()  # type: ignore[type-var]
        return f"{type(value).__name__}({','.join(parts)})"  # type: ignore[arg-type]
    if type(value).__name__ == "Pattern" and type(value).__module__ == "re":
        return f"pattern:{value.pattern!r}:{value.flags}"
    return None


def _code_text(code, function, allowed: set, out: list) -> None:
    """The text of one code object and of those nested in it, into ``out``; ``ValueError`` for
    anything that reaches past the functions named, the builtins and the standard library."""
    name = f"{function.__module__}.{function.__qualname__}"
    consts = []
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            consts.append(f"code:{const.co_name}")
            _code_text(const, function, allowed, out)
            continue
        text = _plain_text(const)
        if text is None:
            raise ValueError(f"gencache.closed_key: {name} holds a constant that is not plain data")
        consts.append(text)
    out.append("|".join((
        "code", code.co_name, code.co_code.hex(), getattr(code, "co_exceptiontable", b"").hex(),
        ";".join(consts), ",".join(code.co_names), ",".join(code.co_varnames),
        ",".join(code.co_cellvars), ",".join(code.co_freevars), str(code.co_flags),
        f"{code.co_argcount}/{code.co_posonlyargcount}/{code.co_kwonlyargcount}")))
    steps = list(dis.get_instructions(code))
    for at, step in enumerate(steps):
        op, arg = step.opname, step.argval
        if op in ("STORE_GLOBAL", "DELETE_GLOBAL"):
            raise ValueError(f"gencache.closed_key: {name} writes the global {arg!r}")
        if op in ("LOAD_ATTR", "LOAD_METHOD") and arg in _OPEN_ATTRS:
            raise ValueError(f"gencache.closed_key: {name} reads .{arg}")
        if op == "IMPORT_NAME":
            level = steps[at - 2].argval if at >= 2 and steps[at - 2].opname == "LOAD_CONST" else None
            if level != 0 or str(arg).partition(".")[0] not in sys.stdlib_module_names:
                raise ValueError(f"gencache.closed_key: {name} imports {arg!r}, which is not the "
                                 "standard library")
        if op not in ("LOAD_GLOBAL", "LOAD_NAME", "LOAD_FROM_DICT_OR_GLOBALS"):
            continue
        if arg in _OPEN_GLOBALS:
            raise ValueError(f"gencache.closed_key: {name} uses {arg!r}")
        if arg not in function.__globals__:
            if not hasattr(builtins, str(arg)):
                raise ValueError(f"gencache.closed_key: {name} reads {arg!r}, which is not defined")
            continue
        value = function.__globals__[arg]
        if id(value) in allowed or _stdlib(value):
            out.append(f"global:{arg}")
            continue
        text = _plain_text(value)
        if text is None:
            raise ValueError(f"gencache.closed_key: {name} reads the global {arg!r}, which is "
                             "neither one of the functions named, the standard library nor plain data")
        out.append(f"global:{arg}={text}")


def closed_key(*functions) -> str:
    """A code version for a kind whose compute is closed (#1093): ``functions`` call nothing but
    each other, the builtins and the standard library, and are handed plain data (path strings,
    text, numbers). Their result then depends on those inputs and on their own code alone, so
    this hash of that code (bytecode, constants, names, the globals they read, the interpreter)
    can stand in a key where :func:`code_version` stands for every other kind: an edit to any
    other file of the package leaves the entry warm, an edit to one of them makes it cold.

    The closure is checked here, not trusted: a function with free variables, with a default
    that is not plain data, that writes a global, imports outside the standard library or reads
    a global that is none of the above raises ``ValueError``. What cannot be checked is what the
    caller passes in, which is why such a function takes plain data only."""
    with _CLOSED_LOCK:
        held = _CLOSED.get(functions)
    if held is not None:
        return held
    allowed = {id(function) for function in functions}
    out = [sys.version, sys.implementation.name]
    for function in functions:
        if not isinstance(function, types.FunctionType):
            raise ValueError(f"gencache.closed_key: {function!r} is not a plain function")
        name = f"{function.__module__}.{function.__qualname__}"
        if function.__closure__:
            raise ValueError(f"gencache.closed_key: {name} has free variables")
        defaults = _plain_text((function.__defaults__ or (),
                                tuple(sorted((function.__kwdefaults__ or {}).items()))))
        if defaults is None:
            raise ValueError(f"gencache.closed_key: {name} has a default that is not plain data")
        out.append(f"function:{function.__qualname__}:{defaults}")
        _code_text(function.__code__, function, allowed, out)
    key = hashlib.sha256("\n".join(out).encode("utf-8", "replace")).hexdigest()[:20]
    with _CLOSED_LOCK:
        _CLOSED[functions] = key
    return key


def closed_digest(functions, *parts) -> str:
    """:func:`digest` for a closed kind: the functions' own code (:func:`closed_key`) and the
    inputs, without the rest of the package."""
    text = json.dumps([closed_key(*functions), canon(list(parts))], sort_keys=True,
                      ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:40]


def playset_key(index) -> tuple | None:
    """What a playset-derived output depends on: the game folder and each mod folder (by path,
    in load order), their contents (the game's version, every mod file's size and time, and
    :func:`game_fingerprint` for the game's own script folders, walked once per playset object)
    and the DLCs on. None for an index with no playset (a test's fake): nothing about it is
    cached, nor about a playset with the bridge mod in it (its files are the outputs)."""
    playset = getattr(index, "playset", None)
    game_dir = getattr(playset, "game_dir", None)
    if playset is None or game_dir is None:
        return None
    try:
        from .identifiers import _is_bridge

        if any(_is_bridge(m) for m in getattr(playset, "mods", ()) or ()):
            return None      # the bridge's files change at every install and are not hashed
        stamp = _game_of(playset)
    except Exception:  # noqa: BLE001 - an unhashable playset is not cached
        return None
    dlc = getattr(getattr(playset, "dlc", None), "active", None)
    return (str(Path(game_dir).resolve()),
            tuple(str(Path(m.path).resolve()) for m in getattr(playset, "mods", ()) or ()),
            stamp, None if dlc is None else tuple(sorted(dlc)))


#: The game folders the harness reads script and text from: the playset hash knows the game
#: only by its version, so a game file edited in place (or a test's fake game) would not show.
GAME_FOLDERS = ("common", "events", "history", "localisation", "interface")
_GAME: dict[int, tuple] = {}
_GAME_LOCK = threading.Lock()


def _game_of(playset) -> str:
    """:func:`game_fingerprint` once per playset object: a responder builds one index; a test
    that edits its fake game builds a new one, which is walked again."""
    with _GAME_LOCK:
        held = _GAME.get(id(playset))
        if held is not None and held[0]() is playset:
            return held[1]
    from . import playset_files

    # the playset hash walked afresh (playset_files remembers its hashes per process by folder)
    game, mods = Path(playset.game_dir), [Path(m.path) for m in playset.mods]
    walked = playset_files._playset_hash(game, mods)
    # #1093: and kept as these folders' hash when none is remembered yet, so the stamp the
    # tables carry (playset_files.playset_stamp) is not a second walk of the same folders
    playset_files.remember_hash(game, mods, walked)
    found = walked + "-" + game_fingerprint(game)
    try:
        ref = weakref.ref(playset)
    except TypeError:
        return found
    with _GAME_LOCK:
        _GAME[id(playset)] = (ref, found)
    return found


def game_fingerprint(game_dir: Path) -> str:
    """Every file's path, size and time under :data:`GAME_FOLDERS` and the top of ``map``
    (directory listings only, under a second for the real game)."""
    from .playset_files import _files

    h = hashlib.sha256()
    for folder in GAME_FOLDERS:
        for rel, size, mtime in sorted(_files(Path(game_dir) / folder)):
            h.update(f"{folder}/{rel}|{size}|{mtime}\n".encode("utf-8", "replace"))
    try:
        for entry in sorted(os.scandir(Path(game_dir) / "map"), key=lambda e: e.name):
            if entry.is_file():
                st = entry.stat()
                h.update(f"map/{entry.name}|{st.st_size}|{st.st_mtime_ns}\n".encode("utf-8", "replace"))
    except OSError:
        pass
    return h.hexdigest()[:20]


def forget() -> None:
    """Drop what this process remembered about the playsets and the code."""
    with _GAME_LOCK:
        _GAME.clear()
    _CODE.clear()


def canon(obj):
    """A deterministic, hashable-by-text form of ``obj`` (dicts and sets sorted)."""
    if isinstance(obj, dict):
        return {"__d": sorted(([canon(k), canon(v)] for k, v in obj.items()), key=repr)}
    if isinstance(obj, (set, frozenset)):
        return {"__s": sorted((canon(v) for v in obj), key=repr)}
    if isinstance(obj, (list, tuple)):
        return [canon(v) for v in obj]
    if isinstance(obj, Path):
        return {"__p": str(obj)}
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    raise TypeError(f"gencache: {type(obj).__name__} is not a key part")


def digest(*parts) -> str:
    text = json.dumps([code_version(), canon(list(parts))], sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:40]



_MISS = object()


def _path(kind: str, key: str) -> Path:
    return cache_dir() / kind / key[:2] / f"{key}.pkl"


#: Windows refuses to open or replace a file while another process has it open in the middle
#: of the same thing, which is momentary: the read or the write is tried again for this long
#: (#1093: with a process per country, several read and rewrite one bundle in the same second).
BUSY_WAIT_S = 5.0
#: Where "another process holds it" is a moment's state and worth the wait: Windows only. A
#: refused open elsewhere is a file this user may not read, which no wait changes.
_BUSY_PASSES = os.name == "nt"
#: How many waits may run out before this process stops waiting (a folder it may not use).
_BUSY_LEFT = {"n": 3}
#: A temporary file older than this was left by a process that died while writing.
TMP_STALE_S = 600.0


def _busy_until() -> float | None:
    """When a wait for a held file ends, or None where no wait is worth it."""
    if not _BUSY_PASSES or _BUSY_LEFT["n"] <= 0:
        return None
    return time.monotonic() + BUSY_WAIT_S


def _load(path: Path):
    deadline = None
    while True:
        try:
            with path.open("rb") as handle:
                return pickle.load(handle)
        except FileNotFoundError:
            return _MISS
        except PermissionError:
            # held by another process (it is being written into place): the file is sound, so
            # it stays, and it is read again in a moment
            if deadline is None:
                deadline = _busy_until()
            if deadline is None or time.monotonic() >= deadline:
                if deadline is not None:
                    _BUSY_LEFT["n"] -= 1
                _count("errors")
                return _MISS
            time.sleep(0.02)
        except Exception:  # noqa: BLE001 - a damaged entry is a miss, and goes
            _count("errors")
            try:
                path.unlink()
            except OSError:
                pass
            return _MISS


def _replace(tmp: Path, path: Path) -> None:
    """``os.replace``, tried again while another process holds ``path`` open."""
    deadline = None
    while True:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if deadline is None:
                deadline = _busy_until()
            if deadline is None or time.monotonic() >= deadline:
                if deadline is not None:
                    _BUSY_LEFT["n"] -= 1
                raise
            time.sleep(0.02)


def _store(path: Path, value) -> bool:
    """Write ``value`` to ``path`` (a temporary file moved into place). True when it is there;
    False leaves nothing behind."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        with tmp.open("wb") as handle:
            pickle.dump(value, handle, protocol=pickle.HIGHEST_PROTOCOL)
        _replace(tmp, path)
    except Exception:  # noqa: BLE001 - a cache that cannot write is only slower
        _count("errors")
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass
        return False
    _WRITES["n"] += 1
    if _WRITES["n"] % 50 == 1:
        prune()
    return True


def _turn(mark: Path, wait: float) -> Path | None:
    """This process's turn at what ``mark`` names (rewriting a bundle): the lease on it
    (:func:`_lease`), waited for up to ``wait`` seconds. None when another process still has
    it."""
    deadline = time.monotonic() + max(0.0, wait)
    while True:
        lease = _lease(mark)
        if lease is not None:
            return lease
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.02)


def _lease(path: Path) -> Path | None:
    """The lease file when this process took it, None when another holds a live one."""
    lease = path.with_name(path.name + ".lease")
    try:
        lease.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(lease, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        return lease
    except FileExistsError:
        if _lease_dead(lease):
            try:
                lease.unlink()
            except OSError:
                return None
            return _lease(path)
        return None
    except OSError:
        return path          # cannot lease (read-only folder): compute without one


def _release(lease: Path) -> None:
    """Give a lease back. On Windows the file cannot be removed in the instant a waiting
    process reads it (:func:`_lease_dead`), and a lease left behind with a live holder's number
    in it stops every other process until that holder exits: tried again until it is gone
    (#1093, where three writers of one bundle stopped for good at the first flush)."""
    deadline = time.monotonic() + BUSY_WAIT_S
    while True:
        try:
            lease.unlink()
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() >= deadline:
                _count("errors")
                return
            time.sleep(0.002)


def _lease_dead(lease: Path) -> bool:
    """The lease's holder has exited, or it is older than :data:`LEASE_STALE_S`."""
    try:
        if time.time() - lease.stat().st_mtime > LEASE_STALE_S:
            return True
        pid = int(lease.read_text(encoding="ascii").split()[0])
    except (OSError, ValueError, IndexError):
        return False          # just created and not written yet, or gone: not dead
    if pid == os.getpid():
        return False          # another thread of this process
    from .clock import _pid_alive

    return not _pid_alive(pid)


def held(kind: str, key: str | None) -> bool:
    """An entry of ``kind`` is stored under ``key`` (nothing is read or computed)."""
    return key is not None and enabled() and _path(kind, key).is_file()


def memo(kind: str, key: str | None, compute):
    """``compute()``, or what an earlier call with the same ``key`` returned. ``key`` None (an
    input that cannot be keyed) or the cache off: computed, not stored."""
    if key is None or not enabled():
        return compute()
    path = _path(kind, key)
    got = _load(path)
    if got is not _MISS:
        _count("hits")
        return got
    lease = _lease(path)
    if lease is None:
        # another process is computing this entry: wait for it, but never for good
        deadline = time.monotonic() + LEASE_WAIT_S
        holder = path.with_name(path.name + ".lease")
        while time.monotonic() < deadline and holder.exists() and not _lease_dead(holder):
            time.sleep(0.1)
            got = _load(path)
            if got is not _MISS:
                _count("waited")
                return got
        got = _load(path)
        if got is not _MISS:
            _count("waited")
            return got
    _count("misses")
    _missed(kind)
    try:
        value = compute()
        _store(path, value)
        return value
    finally:
        if lease is not None and lease != path:
            _release(lease)


def prune(limit: int = LIMIT_BYTES) -> int:
    """Remove the oldest entries until the cache is under ``limit`` bytes. Returns how many."""
    root = cache_dir()
    if not root.exists():
        return 0
    entries = []
    total = 0
    now = time.time()
    for path in root.rglob("*"):
        suffix = path.suffix
        if suffix not in (".pkl", ".sqlite", ".tmp"):   # .sqlite: the English table (surface.py)
            continue
        try:
            st = path.stat()
        except OSError:
            continue
        if suffix == ".tmp":
            # what a process that died while writing left (#1093); a live writer's is seconds old
            if now - st.st_mtime > TMP_STALE_S:
                try:
                    path.unlink()
                except OSError:
                    pass
            continue
        entries.append((st.st_mtime, st.st_size, path))
        total += st.st_size
    gone = 0
    for _mtime, size, path in sorted(entries):
        if total <= limit:
            break
        try:
            path.unlink()
            total -= size
            gone += 1
        except OSError:
            continue
    return gone


class _Bundle:
    """Many small entries of one kind in one file (#823): a responder start reads a thousand
    game files' parses, and a thousand cache files cost more to open than to parse on a
    Windows machine the game keeps busy. Keyed by each source file's path, size and time, so a
    hit reads neither the source nor its own file. Loaded once per process, and read again on
    a miss when another process has written it since (#1093: a country's warm-up process reads
    the game files while play-ai waits for the model, and play-ai then finds them here); new
    entries are written by :func:`flush` (merged with what other processes wrote meanwhile)."""

    #: A bundle past this many bytes keeps only the entries this process used.
    LIMIT = 400 * 1024 ** 2

    def __init__(self, kind: str):
        self.kind = kind
        self.lock = threading.RLock()
        self.data: dict | None = None
        self.new: dict = {}
        self.used: set = set()
        #: The bundle file's size and time when this process last read or wrote it.
        self.seen: tuple | None = None
        #: After a flush that could not write: no flush from :meth:`get` before this time.
        self.later = 0.0

    def path(self) -> Path:
        return cache_dir() / "bundles" / f"{self.kind}-{code_version()}.pkl"

    def _stamp(self) -> tuple | None:
        try:
            st = os.stat(self.path())
        except OSError:
            return None
        return (st.st_size, st.st_mtime_ns)

    def _ensure(self) -> dict:
        if self.data is None:
            self.seen = self._stamp()
            got = _load(self.path())
            self.data = got if isinstance(got, dict) else {}
        return self.data

    def _newer(self) -> bool:
        """Take in what another process wrote to the bundle since this one last read it. True
        when the file had changed. One ``stat`` when it had not."""
        stamp = self._stamp()
        if stamp is None or stamp == self.seen:
            return False
        got = _load(self.path())
        if not isinstance(got, dict):
            return False                    # not readable now: looked at again at the next miss
        self.seen = stamp
        data = self._ensure()
        for key, raw in got.items():
            data.setdefault(key, raw)
        return True

    def get(self, key, compute):
        with self.lock:
            data = self._ensure()
            held = data.get(key)
            if held is None and self._newer():
                held = data.get(key)
            if held is not None:
                self.used.add(key)
        if held is not None:
            _count("hits")
            # each caller gets its own copy: a parse a caller edits must not edit the next one's
            return pickle.loads(held)
        _count("misses")
        _missed(self.kind)
        value = compute()
        raw = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
        with self.lock:
            data = self._ensure()
            data[key] = self.new[key] = raw
            self.used.add(key)
            due = len(self.new) >= 400 and time.monotonic() >= self.later
        if due:
            self.flush()
        return value

    def flush(self, wait: float | None = None) -> bool:
        """Write the new entries into the bundle file, with what other processes wrote. The
        read, the merge and the write are one process's at a time (a lease on the file, waited
        for up to ``wait`` seconds): two processes that flushed in the same moment each wrote
        the file without the other's entries. False when the entries could not be written now
        (the turn did not come, or the file is held): they stay new, and a later flush writes
        them."""
        with self.lock:
            if not self.new:
                return True
            path = self.path()
            mark = path.with_name(path.name + ".write")
            turn = _turn(mark, BUSY_WAIT_S if wait is None else wait)
            if turn is None:
                self.later = time.monotonic() + 2.0
                return False
            try:
                on_disk = _load(path)
                if not isinstance(on_disk, dict) and self._stamp() is not None:
                    # there, and not readable now: never written over
                    self.later = time.monotonic() + 2.0
                    return False
                merged = dict(on_disk) if isinstance(on_disk, dict) else {}
                merged.update(self.new)
                if not _store(path, merged):
                    self.later = time.monotonic() + 2.0
                    return False
                try:
                    if path.stat().st_size > self.LIMIT:
                        merged = {k: v for k, v in merged.items() if k in self.used}
                        _store(path, merged)
                except OSError:
                    pass
                self.data = merged
                self.new = {}
                self.seen = self._stamp()
                return True
            finally:
                if turn != mark:            # mark itself: a folder that takes no lease
                    _release(turn)


_BUNDLES: dict[tuple[str, str], _Bundle] = {}
_BUNDLES_LOCK = threading.Lock()


def _bundle(kind: str) -> _Bundle:
    with _BUNDLES_LOCK:
        key = (kind, str(cache_dir()))
        if key not in _BUNDLES:
            _BUNDLES[key] = _Bundle(kind)
        return _BUNDLES[key]


def of_file(kind: str, path: Path, compute, *parts):
    """``compute()`` for a pure function of the file at ``path`` (and ``parts``), from the
    kind's bundle when the file's size and time are those of an earlier call. A file that
    cannot be stat'ed is computed, not stored."""
    if not enabled():
        return compute()
    try:
        st = os.stat(path)
    except OSError:
        return compute()
    key = (str(path), st.st_size, st.st_mtime_ns, digest(*parts) if parts else "")
    return _bundle(kind).get(key, compute)


class Skip(Exception):
    """A per-file read raises this for a file it cannot use: :func:`of_files` leaves the file
    out, and nothing about it is kept, so the next call tries the file again."""


def of_files(kind: str, paths, read) -> list:
    """``read(path)`` of each file in order: from the kind's bundle where the file is as an
    earlier call found it (:func:`of_file`), computed otherwise, and the new ones written at
    the end. For the readers that loop over a folder of the game's files (#1005). A file whose
    read raises :class:`Skip` is left out of the answer and not kept; any other error is the
    caller's, as it is without the cache."""
    out = []
    for path in paths:
        try:
            out.append(of_file(kind, path, lambda path=path: read(path)))
        except Skip:
            continue
    flush()
    return out


def flush(tries: int = 1) -> bool:
    """Write every bundle's new entries (the end of a loop over the playset's files). True
    when every bundle is written; a bundle another process held is tried again up to ``tries``
    times in all (a warm-up process, whose only product is what it writes here)."""
    with _BUNDLES_LOCK:
        bundles = list(_BUNDLES.values())
    for _ in range(max(1, tries)):
        left = []
        for bundle in bundles:
            try:
                if not bundle.flush():
                    left.append(bundle)
            except Exception:  # noqa: BLE001 - a cache that cannot write is only slower
                _count("errors")
        bundles = left
        if not bundles:
            return True
    return False


atexit.register(flush)

