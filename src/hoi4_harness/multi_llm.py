"""Several LLM countries in one single-player game, with the person playing alongside (#576).

``play-ai --ai GER,SOV,ENG`` starts one responder process per LLM country, each with its own
plan, chat, goals, decision desk and channel ops, the way the game runs its own AI countries.
Single player only: no multiplayer, no online service. What those processes share is kept sound
here:

* **The countries** (:func:`check_countries`): no duplicate, the person's own country not among
  the LLM ones, a well-formed tag, at most ``MAX_LLM_COUNTRIES``.
* **The command DLL** (:class:`CommandGate`): one DLL and one pipe per game (cmdchannel.Link loads
  it once and every process attaches). Every post is tagged with its country in the session's
  ``cmd-posts.jsonl`` and passes a per-country and a session-wide rate limit counted across the
  processes in one ``cmd-rate-*.bin`` for each, with no lock between them. A post over the
  limit waits its turn, up to ``wait_s``; then it is held back (cmdchannel.NotReady) and the
  caller says so.
* **Model concurrency** (:class:`ModelSlots`): the background model turns of every LLM country
  (plan jobs, goal reviews, which ride on plan jobs, speak turns and the decision desk) take one
  of the session's slots, lock files in the session folder; play-ai's start-of-game planning
  runs at most that many plans at once. A chat reply to the person never waits for one
  (``GATED_ROLES``). A plan job takes its slot before it holds the game clock, so a queued
  country never pauses the game while it waits. With one LLM country there are no slots and no
  rate limit. ``HOI4_MODEL_SLOTS`` sets the number; the default grows with the countries and is
  capped by the CPU count.
* **The mod** (:func:`op_budget`): every country's op files sit in the one llm_bridge mod; each
  country's must stay within the 12 MB budget test_349 measures one country at a time.
* **The clock**: one owner for the session. play-ai gives every responder the same
  ``--clock`` (the person when seated; clock.owner_for), and ClockHold counts the holds of all
  the responders in one folder, so the game runs again only when the last decision ends.
* **Fog**: each responder is its own process with its own tag, so its world tree, its live looks
  (world_sight.LiveSight fogs every foreign country through intel, the other LLM countries
  included) and its chat (ChatChannel shows a country its own lines, those to it, to everyone and
  to its faction) are its country's alone.
"""

from __future__ import annotations

import contextlib
import difflib
import json
import mmap
import os
import re
import struct
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator, Sequence
from pathlib import Path

#: The most LLM countries one game takes: each is a responder process and up to six model
#: sessions (chat, plan, speak, quick, decide, and a goal review / fact guard of their own when
#: their role has a model of its own), and the background turns share ``ModelSlots``.
MAX_LLM_COUNTRIES = 6
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")

#: Session roles whose turns take a model slot. Not chat, quick or fact_guard: a reply to the
#: person (and its resend) never waits behind another country's planning.
GATED_ROLES = frozenset({"plan", "goal_review", "speak", "decide", "preanswer", "planner"})
SLOTS_ENV = "HOI4_MODEL_SLOTS"
SLOT_FOLDER = "model-slots"
#: A slot is held this long at most: a turn that never returned (a killed process) frees it.
SLOT_STALE_S = 1200.0
#: How long a turn waits for a slot before it runs anyway (and says so): a stuck slot must not
#: stop a country for good.
SLOT_WAIT_S = 600.0
#: a slot file younger than this is never taken over: its holder may be between open and write
SLOT_FRESH_S = 5.0

#: Command posts per second, per country and for the whole session (every country together).
PER_COUNTRY_PER_S = 4
SESSION_PER_S = 10
#: How long a post may wait for its turn: late, not lost. Past it the caller is told.
POST_WAIT_S = 60.0
#: After this long a country with no post in the window goes, whatever the others post.
FAIR_S = 2.0
#: Each process's own file is ``cmd-rate-<TAG>-<pid>-<id>.bin``: the times of its last posts.
RATE_STEM, STAMPS_KEPT = "cmd-rate-", 40
STAMPS = struct.Struct(f"<{STAMPS_KEPT}d")
#: How often the folder is looked through for a process that came since.
LOOK_S = 5.0
POSTS_FILE = "cmd-posts.jsonl"

#: The per-country op-file budget of the live channel (test_349, docs/live-channel.md).
OP_FILE_BUDGET = 12_000_000


# --- the countries ---------------------------------------------------------------------------------

def check_countries(me: str | None, ais: Sequence[str]) -> list[str]:
    """Why this list of LLM countries cannot start a game ([] when it can)."""
    problems = []
    tags = [str(t).strip().upper() for t in ais]
    if not tags:
        problems.append("no LLM country given (--ai TAG[,TAG...])")
    bad = [t for t in tags if not _TAG.match(t)]
    if bad:
        problems.append(f"not a country tag: {', '.join(bad)} (three letters or digits, e.g. GER)")
    seen, dupes = set(), []
    for t in tags:
        if t in seen and t not in dupes:
            dupes.append(t)
        seen.add(t)
    if dupes:
        problems.append(f"named twice: {', '.join(dupes)}")
    if me and me.upper() in seen:
        problems.append(f"{me.upper()} is your country: it cannot also be an LLM country")
    if len(seen) > MAX_LLM_COUNTRIES:
        problems.append(f"{len(seen)} LLM countries: at most {MAX_LLM_COUNTRIES} play in one game")
    return problems


def unknown_countries(me: str | None, ais: Sequence[str], known) -> list[str]:
    """#887: the tags the playset does not define, as problems ([] when ``known`` is None: the
    playset could not be read, so nothing is refused on a guess)."""
    if not known:
        return []
    known = {str(t).upper() for t in known}
    tags = ([me.upper()] if me else []) + [str(t).strip().upper() for t in ais]
    out = []
    for tag in dict.fromkeys(t for t in tags if _TAG.match(t)):
        if tag in known:
            continue
        near = difflib.get_close_matches(tag, sorted(known), n=3, cutoff=0.6)
        hint = f" (did you mean {', '.join(near)}?)" if near else ""
        out.append(f"{tag} is not a country of the playset this game loads "
                   f"({len(known)} countries, e.g. GER, ENG, SOV){hint}")
    return out


def default_slots(countries: int, cpus: int | None = None) -> int:
    """Model slots for ``countries`` LLM countries: one per country, at least two, at most a
    quarter of the CPUs (each turn is a ``claude`` process and an MCP helper)."""
    cpus = cpus if cpus is not None else (os.cpu_count() or 4)
    return max(2, min(max(1, countries), max(2, cpus // 4)))


def slots_from_env(countries: int, environ=None) -> int:
    raw = (environ if environ is not None else os.environ).get(SLOTS_ENV, "").strip()
    try:
        value = int(raw)
    except ValueError:
        value = 0
    return value if value > 0 else default_slots(countries)


# --- model slots -----------------------------------------------------------------------------------

def _pid_alive(pid: int) -> bool:
    from .clock import _pid_alive as alive

    return alive(pid)


class ModelSlots:
    """A session-wide count of background model turns, shared by the responder processes.

    ``folder``: the session's ``model-slots`` folder; ``slots``: how many turns may run at once.
    ``hold(role)`` is a context manager: a gated role takes a free slot (``slot-<i>.lock``, made
    with O_EXCL and naming its pid), waiting up to ``wait_s``; any other role runs at once. A slot
    whose process is gone, or older than ``stale_s``, is taken over."""

    def __init__(self, folder: Path, slots: int, *, wait_s: float = SLOT_WAIT_S,
                 stale_s: float = SLOT_STALE_S, log=None, alive=_pid_alive,
                 clock=time.time, sleep=time.sleep):
        self.folder = Path(folder)
        self.slots = max(1, int(slots))
        self.wait_s, self.stale_s = wait_s, stale_s
        self._log = log or (lambda message: None)
        self._alive, self._clock, self._sleep = alive, clock, sleep
        self._mine = threading.local()
        #: (role, seconds waited) of every gated turn: the overhead measure reads it.
        self.waits: list[tuple[str, float]] = []

    def _stale(self, path: Path) -> str | None:
        """The stamp of a slot that may be taken over, else None. A file younger than
        ``SLOT_FRESH_S`` is never stale: its holder may not have written its stamp yet."""
        try:
            age = self._clock() - path.stat().st_mtime
            text = path.read_text(encoding="utf-8")
        except OSError:
            return None
        if age < SLOT_FRESH_S:
            return None
        try:
            pid = int(text.split()[0])
        except (ValueError, IndexError):
            return text  # empty or garbled, and not new: its writer died between open and write
        return text if age > self.stale_s or not self._alive(pid) else None

    def _take_over(self, path: Path, stamp: str) -> None:
        """Remove a stale slot, only if it still carries the stamp judged stale."""
        try:
            if path.read_text(encoding="utf-8") == stamp:
                path.unlink()
        except OSError:
            pass

    def _try(self) -> Path | None:
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = f"{os.getpid()} {os.urandom(6).hex()}"
        for i in range(self.slots):
            path = self.folder / f"slot-{i}.lock"
            for _ in range(2):
                try:
                    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                except (FileExistsError, PermissionError):
                    old = self._stale(path)
                    if old is not None:
                        self._take_over(path, old)
                        continue
                    break
                try:
                    os.write(fd, stamp.encode())
                finally:
                    os.close(fd)
                self._mine.stamp = stamp
                return path
        return None

    def busy(self) -> int:
        """Slots held now (by any process)."""
        return sum(1 for i in range(self.slots) if (self.folder / f"slot-{i}.lock").exists())

    @contextlib.contextmanager
    def hold(self, role: str) -> Iterator[Path | None]:
        if role not in GATED_ROLES:
            yield None
            return
        start = self._clock()
        path = self._try()
        while path is None and self._clock() - start < self.wait_s:
            self._sleep(0.25)
            path = self._try()
        waited = self._clock() - start
        self.waits.append((role, waited))
        if path is None:
            self._log(f"model slots: all {self.slots} busy for {waited:.0f} s; the {role} turn runs anyway")
        elif waited >= 1.0:
            self._log(f"model slots: the {role} turn waited {waited:.0f} s for a slot")
        stamp = getattr(self._mine, "stamp", None)
        try:
            yield path
        finally:
            if path is not None and stamp is not None:
                # only our own slot: one taken over after SLOT_STALE_S is another turn's now
                self._take_over(path, stamp)


def session_slots(run_dir: Path, countries: int, log=None, environ=None) -> ModelSlots:
    """The slots of the session ``run_dir`` belongs to: a play-ai session folder (it holds
    session.json and the country folders) shares one; a hand-started responder's folder is its
    own session."""
    run_dir = Path(run_dir).resolve()
    session = run_dir.parent if (run_dir.parent / "session.json").exists() else run_dir
    folder = session / SLOT_FOLDER
    return ModelSlots(folder, slots_from_env(countries, environ), log=log)


# --- the command DLL: per-country tagging and rate limits ------------------------------------------

class RateLimited(RuntimeError):
    """A post over the per-country or the session-wide rate limit."""


def _mapped(path: Path) -> mmap.mmap:
    with path.open("r+b") as handle:
        return mmap.mmap(handle.fileno(), STAMPS.size)


def _gone(name: str) -> bool:
    """Whether the process that wrote the rate file ``name`` has ended."""
    from .clock import _pid_alive

    try:
        return not _pid_alive(int(name.split("-")[3]))
    except (IndexError, ValueError):
        return False


class CommandGate:
    """``take(name)`` before a post, ``record(seq, name)`` after it: the session's rate limit and
    journal for command posts, across every responder process, in ``folder`` (the folder of the
    session's pid file, where cmdchannel keeps cmd-connect.lock).

    No lock is shared between the processes. Each keeps the times of its own posts in a small
    file of its own that all of them map into memory, so counting a post reads and writes memory
    and no file. They used to take turns on one file. A holder whose own threads kept the
    interpreter busy waited for it after every step on that file and held the lock for seconds;
    the others gave up and their orders were lost (#1521). The price is that countries that look
    in the same instant may both post, so the session's limit can be passed by one post for each
    other country.

    A post over the limit waits its turn, up to ``wait_s``. Within the process the posts go in the
    order they came; orders and ``upkeep`` (filter renewals, holds) take turns, so a burst of one
    does not keep the other out."""

    def __init__(self, folder: Path, tag: str, *, per_country: int = PER_COUNTRY_PER_S,
                 per_session: int = SESSION_PER_S, wait_s: float = POST_WAIT_S, window_s: float = 1.0,
                 clock=time.time, sleep=time.sleep):
        self.folder, self.tag = Path(folder), tag.upper()
        self.per_country, self.per_session = per_country, per_session
        self.wait_s, self.window_s = wait_s, window_s
        self._clock, self._sleep = clock, sleep
        #: this process's own file: nobody else writes it
        self.path = self.folder / f"{RATE_STEM}{self.tag}-{os.getpid()}-{uuid.uuid4().hex[:6]}.bin"
        self._maps: dict[str, mmap.mmap] = {}           # the other processes' files
        self._looked = float("-inf")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.path.write_bytes(bytes(STAMPS.size))
            self._own: mmap.mmap | bytearray = _mapped(self.path)
        except (OSError, ValueError):
            self._own = bytearray(STAMPS.size)          # the others miss its posts; none waits
        self._turn = threading.Lock()                   # this process's threads only
        self._lanes: tuple[deque, deque] = (deque(), deque())       # orders, upkeep
        self._last = 1                                  # the lane served last: an order goes first
        self._stamps: list[float] = []
        self._stopped = False

    def stop(self) -> None:
        """The responder is closing: every post that waits is refused now, and so is any later one.
        What gives the game back does not come here (cmdchannel.unqueued)."""
        self._stopped = True

    def close(self) -> None:
        """Stop, let go of the mapped files and delete this process's own."""
        self.stop()
        with self._turn:
            for m in (self._own, *self._maps.values()):
                if isinstance(m, mmap.mmap):
                    m.close()
            self._own, self._maps = bytearray(STAMPS.size), {}
        with contextlib.suppress(OSError):
            self.path.unlink(missing_ok=True)

    def _recent(self, stamps, now: float) -> list[float]:
        return [s for s in stamps if abs(now - s) < self.window_s]

    def _others(self, now: float) -> tuple[int, int]:
        """The posts of the window in the other processes' files: this country's, and all. The
        folder is looked through every LOOK_S: new files are mapped, and the file of a process that
        is gone is let go and deleted, so restarts leave nothing behind. A file that cannot be
        mapped counts nothing: a limit on the pace holds no order back for it."""
        if not 0 <= now - self._looked < LOOK_S:
            self._looked = now
            paths = {p.name: p for p in self.folder.glob(f"{RATE_STEM}*.bin") if p != self.path}
            for name in {*paths, *self._maps}:
                if name not in paths or _gone(name):
                    if name in self._maps:
                        self._maps.pop(name).close()
                    with contextlib.suppress(OSError):      # still mapped elsewhere: the last one does it
                        (self.folder / name).unlink(missing_ok=True)
                elif name not in self._maps:
                    with contextlib.suppress(OSError, ValueError):
                        self._maps[name] = _mapped(paths[name])
        mine = total = 0
        for name, m in self._maps.items():
            n = len(self._recent(STAMPS.unpack_from(m), now))
            total += n
            if name.startswith(f"{RATE_STEM}{self.tag}-"):
                mine += n
        return mine, total

    def _write(self) -> None:
        kept = self._stamps[-STAMPS_KEPT:]
        STAMPS.pack_into(self._own, 0, *kept, *[0.0] * (STAMPS_KEPT - len(kept)))

    def _admit(self, waited: float = 0.0) -> str | None:
        """Count this post in when both limits allow it; else why not."""
        now = self._clock()
        self._stamps = self._recent(self._stamps, now)
        here = len(self._stamps)
        if here >= self.per_country:
            return f"{self.tag} posted {here} commands in the last {self.window_s:g} s"
        mine, total = self._others(now)
        if here + mine >= self.per_country:
            return f"{self.tag} posted {here + mine} commands in the last {self.window_s:g} s"
        # a country that posted nothing for a while is not kept out by the others' posts
        owed = waited >= FAIR_S and not here + mine
        if here + total >= self.per_session and not owed:
            return f"the session posted {here + total} commands in the last {self.window_s:g} s"
        self._stamps.append(now)
        self._write()
        return None

    def _next(self) -> object | None:
        """Whose turn it is: the first of the lane that was not served last, or of the other."""
        lane = self._lanes[1 - self._last] or self._lanes[self._last]
        return lane[0] if lane else None

    def take(self, name: str = "", *, upkeep: bool = False) -> float:
        """Wait for this post's turn and for room under both limits; the seconds waited.
        ``RateLimited`` past ``wait_s``."""
        start, ticket, lane = self._clock(), object(), int(upkeep)
        with self._turn:
            self._lanes[lane].append(ticket)
        try:
            while True:
                if self._stopped:
                    raise RateLimited(f"{self.tag}'s responder is closing; {name or 'the command'} "
                                      "was not sent")
                waited = self._clock() - start
                with self._turn:
                    if self._next() is ticket:
                        why = self._admit(waited)
                        if why is None:
                            self._last = lane
                            return self._clock() - start
                    else:
                        why = f"other posts of {self.tag} are before it"
                if waited >= self.wait_s:
                    raise RateLimited(f"rate limit: {why}; {name or 'the command'} is held back")
                self._sleep(0.05)
        finally:
            with self._turn:
                self._lanes[lane].remove(ticket)

    def record(self, seq: int, name: str = "", detail: dict | None = None) -> None:
        """The post's journal line: which country sent which command with which sequence, and
        (#1568) what it carried (cmdchannel.journal_detail)."""
        row = {"ts": round(self._clock(), 3), "tag": self.tag, "seq": seq, "cmd": name}
        if detail:
            row["detail"] = detail
        line = json.dumps(row)
        self.folder.mkdir(parents=True, exist_ok=True)
        with (self.folder / POSTS_FILE).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def journal(folder: Path) -> list[dict]:
    """The session's command journal (``cmd-posts.jsonl``)."""
    try:
        lines = (Path(folder) / POSTS_FILE).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for raw in lines:
        try:
            out.append(json.loads(raw))
        except ValueError:
            continue
    return out


# --- the mod: the op-file budget per country --------------------------------------------------------

def op_sizes(mod_dir: Path) -> dict[str, int]:
    """``{tag: bytes}`` of every country's live op files in the mod (mb_ops.SIZES_FILE)."""
    from .mb_ops import SIZES_FILE

    try:
        data = json.loads((Path(mod_dir) / SIZES_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): int(v) for k, v in data.items() if isinstance(v, (int, float))}


def op_budget(mod_dir: Path, budget: int = OP_FILE_BUDGET) -> list[str]:
    """One line per country whose op files are over ``budget`` ([] when every one is within)."""
    return [f"{tag}'s live op files are {size / 1e6:.1f} MB, over the {budget / 1e6:.0f} MB budget"
            for tag, size in sorted(op_sizes(mod_dir).items()) if size > budget]
