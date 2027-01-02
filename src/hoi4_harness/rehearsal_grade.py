"""Grade a rehearsal from its artifacts (#571): one verdict per live clause, with the evidence.

Rehearsals 3 to 9 were graded by hand: grep over game.log and error.log, ad hoc scripts over
timeline.jsonl (``holds.py``), and a comment per issue. This reads the same artifacts and says,
per clause, ``pass``, ``fail``, ``not-exercised`` (the run never reached the situation the clause
needs), ``manual`` (only a person can judge it, for example a screen comparison; the evidence
says what to look at) or ``info`` (a measurement with no verdict). Every verdict carries the lines
it rests on, so the table can be pasted into an issue and checked.

Inputs (all optional except the session folder):

* the play-ai session folder (``play-<me>-vs-<ais>``): ``session.json``, ``chat.jsonl``,
  ``clock/``, and per LLM country ``<tag>/`` with ``timeline.jsonl``, ``decisions.jsonl``,
  ``deliver.jsonl``, ``memchannel.jsonl``, ``chat.out``, ``system_<TAG>_debrief.md``;
* ``game.log`` and ``error.log`` of the game that ran (the rig's ``user/logs``), and the command
  DLL's log (``llmb_cmd.log``);
* the start save and later saves (text saves);
* probe outputs: pytest output files of ``tests/live`` probes and ``results.jsonl`` rows with
  ``Ack(...)`` strings.

The clause ids are ``#<issue><letter or name>``, matching the issue's Acceptance paragraph and
docs/rehearsal10.md. Nothing here reads the game's memory or sends anything to it.
"""

from __future__ import annotations

import bisect
import datetime as dt
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import game_calendar, speed5

PASS, FAIL, NOT_EXERCISED, MANUAL, INFO = "pass", "fail", "not-exercised", "manual", "info"
VERDICTS = (PASS, FAIL, NOT_EXERCISED, MANUAL, INFO)

#: A game.log line's stamps: wall clock and game hour, ``[10:30:34][1939.08.15.24]``.
STAMP = re.compile(r"^\[(\d\d):(\d\d):(\d\d)\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")
#: The command DLL's ack line (cmdchannel.parse_ack reads the same).
DLL_ACK = re.compile(r"LLMB\|v5\|dll\|ack\|(?P<body>.*)")
#: A clock hold of the planning job may land up to about a game day after its trigger at speed
#: 5 (rehearsal 9); more than this between a plan's start and its decision means the game ran.
HOLD_SLACK_HOURS = 24
#: #564: an apply phase with this many orders or more must take under APPLY_MAX_S of wall time.
APPLY_MIN_ORDERS, APPLY_MAX_S = 20, 15.0
#: #816: seconds from a person's chat line to the first reply to it (``reply_to``), the median
#: and the longest. The longest is the responder's stated bound (responder.REPLY_BOUND_S).
CHAT_MEDIAN_TARGET_S, CHAT_MAX_TARGET_S = 15.0, 60.0
#: The stages a chat turn's timeline row records (responder._stages_row), in the order they run.
CHAT_STAGES = ("pickup_s", "looks_s", "prompt_s", "model_s", "quick_s", "checks_s")
#: Words of a person's line that asks for quiet (#482, #388, #397).
QUIET = re.compile(r"\b(hold off|quiet|stop (messag|writ|talk)|don'?t (message|write)|leave me alone|"
                   r"no more messages|shush|shut up)\b", re.I)


# --- the artifacts ---------------------------------------------------------------------------------


def read_jsonl(path: Path | None) -> list[dict]:
    if path is None or not Path(path).is_file():
        return []
    out = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


def _lines(path: Path | None) -> list[str]:
    if path is None or not Path(path).is_file():
        return []
    return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()


def _ts(row: dict) -> float:
    try:
        return float(row.get("ts") or 0)
    except (TypeError, ValueError):
        return 0.0


def _first(*paths: Path) -> Path | None:
    return next((p for p in paths if p is not None and Path(p).is_file()), None)


def game_hour(y: int, m: int, d: int, h: int) -> int:
    """Hours since 1936-01-01 for a game date and hour (the game writes hour 24 at midnight)."""
    return (game_calendar.ymd_number(y, m, d) - game_calendar.ymd_number(1936, 1, 1)) * 24 + h


def date_hours(date: str) -> int | None:
    """``1939-08-15`` or ``1939.8.15[.h]`` to hours since 1936-01-01."""
    parts = re.split(r"[-.]", (date or "").strip().strip('"'))
    try:
        y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
        h = int(parts[3]) if len(parts) > 3 and parts[3] else 0
        return game_hour(y, m, d, h)
    except (IndexError, ValueError):
        return None


def save_date(path: Path) -> str | None:
    """The in-game date in a text save's header, as ``YYYY-MM-DD``."""
    from .shared_read import open_text_shared

    try:
        with open_text_shared(path) as fh:       # a save: never in the game's way (#1554)
            head = fh.read(4096)
    except OSError:
        return None
    m = re.search(r'(?m)^date="(\d{4})\.(\d{1,2})\.(\d{1,2})', head)
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else None


#: A scenario's own mailbox posts, beside the country's deliver.jsonl (scripts/r10_scenario.py)
POSTS_LOG = "r10-posts/posts.jsonl"


def _named(row: dict) -> str | None:
    order = row.get("order")
    if isinstance(order, str):
        try:
            order = json.loads(order)
        except ValueError:
            return None
    return order.get("name") if isinstance(order, dict) else None


def _args(row: dict):
    order = row.get("order")
    if isinstance(order, str):
        try:
            order = json.loads(order)
        except ValueError:
            return None
    return order.get("arguments") if isinstance(order, dict) else None


@dataclass
class Run:
    """One rehearsal session's artifacts. Paths not given are looked for next to the session
    folder (a rehearsal copy keeps ``game.log``, ``error.log`` and ``llmb_cmd*.log`` beside
    ``run/``) and in the session's user folder's ``logs``."""

    folder: Path
    game_log: Path | None = None
    error_log: Path | None = None
    dll_log: Path | None = None
    start_save: Path | None = None
    saves: list[Path] = field(default_factory=list)
    dlc_load: Path | None = None
    probe_pytest: list[Path] = field(default_factory=list)
    probe_results: list[Path] = field(default_factory=list)
    #: wall-clock seconds to local seconds of day: the game stamps its log with local time
    localtime: Callable[[float], time.struct_time] = time.localtime
    #: ``"launch"``: only what this launch of play-ai wrote (session.json's ``started``): a leg
    #: continued in an earlier session's folder carries that session's rows, and game.log holds
    #: only this launch anyway. ``"all"``: every row in the folder.
    span: str = "launch"
    _cache: dict = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self.folder = Path(self.folder)
        session = self.session()
        # A live session folder is <user dir>/harness-runs/play-<me>-vs-<ais>; a rehearsal copy
        # keeps the logs beside run/. session.json may also name the user dir and the DLL.
        user = Path(session["user_dir"]) if session.get("user_dir") else (
            self.folder.parent.parent if self.folder.parent.name == "harness-runs" else None)
        logs = user / "logs" if user else None
        up = self.folder.parent
        self.game_log = self.game_log or _first(up / "game.log", self.folder / "game.log",
                                                logs / "game.log" if logs else None)
        self.error_log = self.error_log or _first(up / "error.log", self.folder / "error.log",
                                                  logs / "error.log" if logs else None)
        if self.dll_log is None:
            found = sorted(up.glob("llmb_cmd*.log")) + sorted(self.folder.glob("llmb_cmd*.log"))
            if session.get("command_dll"):
                found.append(Path(session["command_dll"]).parent / "llmb_cmd.log")
            self.dll_log = _first(*found)
        if self.dlc_load is None and user is not None:
            self.dlc_load = _first(user / "dlc_load.json")
        self.saves = [Path(p) for p in self.saves]
        #: the wall time (epoch) rows must be at or after; None grades every row
        self.since: float | None = None
        if self.span == "launch":
            try:
                self.since = float(session["started"]) if session.get("started") else None
            except (TypeError, ValueError):
                self.since = None

    def in_span(self, row: dict) -> bool:
        """Whether a row is of the graded span. A row with no wall time (memchannel's clock is
        monotonic) is kept."""
        if self.since is None:
            return True
        for key in ("ts", "t"):
            value = row.get(key)
            if isinstance(value, (int, float)) and value > 1e9:
                return value >= self.since
        return True

    def span_text(self) -> str:
        if self.since is None:
            return "every row in the session folder"
        return ("this launch only: rows from session.json's start "
                + time.strftime("%Y-%m-%d %H:%M:%S", self.localtime(self.since)))

    def missing(self) -> list[str]:
        """Paths given on the command line that are not files: a typo must not read as a clean
        log (an absent error.log would pass every error.log clause)."""
        given = [self.game_log, self.error_log, self.dll_log, self.start_save, self.dlc_load,
                 *self.saves, *self.probe_pytest, *self.probe_results]
        return [str(p) for p in given if p is not None and not Path(p).is_file()]

    # -- session files

    def session(self) -> dict:
        if "session" not in self._cache:
            try:
                self._cache["session"] = json.loads((self.folder / "session.json").read_text(
                    encoding="utf-8"))
            except (OSError, ValueError):
                self._cache["session"] = {}
        return self._cache["session"]

    def tags(self) -> list[str]:
        """The LLM countries: session.json's ``ais``, else every country folder with a timeline."""
        ais = [str(t).upper() for t in self.session().get("ais") or []]
        if ais:
            return ais
        return sorted(p.parent.name.upper() for p in self.folder.glob("*/timeline.jsonl"))

    def tag_dir(self, tag: str) -> Path:
        return self.folder / tag.lower()

    def rows(self, tag: str, name: str) -> list[dict]:
        key = ("rows", tag, name)
        if key not in self._cache:
            self._cache[key] = [row for row in read_jsonl(self.tag_dir(tag) / name)
                                if self.in_span(row)]
        return self._cache[key]

    def orders(self, tag: str) -> list[dict]:
        """One row per order outcome: deliver.jsonl's live/plan rows (the queue's queued,
        dequeued and probe steps are the same orders again) plus the posts a scenario sent
        through the mailbox by hand (``<tag>/r10-posts/posts.jsonl``, written by
        ``scripts/r10_scenario.py post --run-posts``)."""
        rows = [d for d in self.rows(tag, "deliver.jsonl")
                if d.get("channel") in ("live", "plan") and "pending" in d]
        return rows + self.rows(tag, POSTS_LOG)

    def chat(self) -> list[dict]:
        if "chat" not in self._cache:
            self._cache["chat"] = [row for row in read_jsonl(self.folder / "chat.jsonl")
                                   if self.in_span(row)]
        return self._cache["chat"]

    def chat_out(self, tag: str) -> list[str]:
        """The responder's console log of the graded span. chat.out is appended across launches
        and has no times: the launch starts at the size session.json noted for it
        (``chat_out_at``), or, for an older session, at the last plan-file line a launch writes
        first."""
        key = ("chat_out", tag)
        if key not in self._cache:
            lines = _lines(self.tag_dir(tag) / "chat.out")
            if self.since is not None:
                lines = self._launch_part(tag, lines)
            self._cache[key] = lines
        return self._cache[key]

    def _launch_part(self, tag: str, lines: list[str]) -> list[str]:
        at = (self.session().get("chat_out_at") or {}).get(tag.upper())
        if isinstance(at, int) and at >= 0:
            try:
                data = (self.tag_dir(tag) / "chat.out").read_bytes()[at:]
            except OSError:
                return lines
            return data.decode("utf-8", errors="replace").splitlines()
        mark = f"llm_bridge_plan_{tag.upper()}.txt"
        starts = [i for i, line in enumerate(lines) if line.startswith("wrote ") and mark in line
                  and "scripted_effects" in line]
        return lines[starts[-1]:] if starts else lines

    # -- game files

    def game_lines(self) -> list[str]:
        if "game" not in self._cache:
            self._cache["game"] = _lines(self.game_log)
        return self._cache["game"]

    def llmb(self, kind: str) -> list[tuple[str, dict]]:
        """``(game date, fields)`` of every ``LLMB|v5|<kind>|`` line in game.log."""
        key = ("llmb", kind)
        if key not in self._cache:
            out = []
            mark = f"LLMB|v5|{kind}|"
            for line in self.game_lines():
                i = line.find(mark)
                if i < 0:
                    continue
                stamp = STAMP.match(line)
                date = (f"{int(stamp[4]):04d}-{int(stamp[5]):02d}-{int(stamp[6]):02d}" if stamp else "")
                fields = {}
                for part in line[i + len(mark):].split("|"):
                    k, eq, v = part.partition("=")
                    if eq:
                        fields[k.strip()] = v.strip()
                out.append((date, fields))
            self._cache[key] = out
        return self._cache[key]

    def evt(self, kind: int) -> list[tuple[str, dict]]:
        return [(d, f) for d, f in self.llmb("evt") if f.get("kind") == str(kind)]

    def error_lines(self) -> list[str]:
        if "error" not in self._cache:
            self._cache["error"] = _lines(self.error_log)
        return self._cache["error"]

    def dll_lines(self) -> list[str]:
        if "dll" not in self._cache:
            self._cache["dll"] = _lines(self.dll_log)
        return self._cache["dll"]

    def text(self, path: Path) -> str:
        key = ("text", str(path))
        if key not in self._cache:
            try:
                from .shared_read import text_shared

                self._cache[key] = text_shared(Path(path))       # a save, or any text (#1554)
            except OSError:
                self._cache[key] = ""
        return self._cache[key]

    # -- the wall clock against the game's hours

    def hour_at(self) -> Callable[[float], int | None]:
        """A function from wall time (epoch seconds) to the game hour of the newest game.log line
        stamped at or before it. The log's stamps are local time of day; a run that passes
        midnight is followed by counting the days the stamps wrap."""
        if "hour_at" in self._cache:
            return self._cache["hour_at"]
        walls: list[int] = []
        hours: list[int] = []
        day = 0
        prev = None
        for line in self.game_lines():
            m = STAMP.match(line)
            if not m:
                continue
            secs = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3])
            if prev is not None and secs + 3600 < prev:
                day += 1
            prev = secs
            try:
                hours.append(game_hour(int(m[4]), int(m[5]), int(m[6]), int(m[7])))
            except ValueError:
                continue
            walls.append(secs + day * 86400)
        first_ts = self.session().get("started")
        base = None
        if first_ts:
            lt = self.localtime(float(first_ts))
            base = dt.date(lt.tm_year, lt.tm_mon, lt.tm_mday)

        def at(ts: float) -> int | None:
            if not walls:
                return None
            lt = self.localtime(ts)
            days = (dt.date(lt.tm_year, lt.tm_mon, lt.tm_mday) - base).days if base else 0
            i = bisect.bisect_right(walls, lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec + days * 86400) - 1
            return hours[i] if i >= 0 else None

        self._cache["hour_at"] = at
        return at


@dataclass
class Result:
    clause: str
    title: str
    verdict: str
    evidence: list[str] = field(default_factory=list)

    @property
    def issue(self) -> int | None:
        m = re.match(r"#(\d+)", self.clause)
        return int(m[1]) if m else None


Check = Callable[[Run], Result]
CHECKS: list[tuple[str, str, Check]] = []


def clause(ident: str, title: str):
    def wrap(fn: Callable[[Run, str, str], Result]) -> Check:
        def run(r: Run) -> Result:
            return fn(r, ident, title)
        run.__name__ = fn.__name__
        CHECKS.append((ident, title, run))
        return run
    return wrap


def _cap(lines: Iterable[str], n: int = 4, width: int = 220) -> list[str]:
    out = []
    lines = list(lines)
    for line in lines[:n]:
        line = line.strip()
        out.append(line if len(line) <= width else line[: width - 3] + "...")
    if len(lines) > n:
        out.append(f"... and {len(lines) - n} more")
    return out


# --- error.log ---------------------------------------------------------------------------------------


def _error_check(r: Run, ident: str, title: str, match: Callable[[str], bool]) -> Result:
    if r.error_log is None or not Path(r.error_log).is_file():
        why = f" ({r.error_log} is not a file)" if r.error_log else ""
        return Result(ident, title, NOT_EXERCISED, [f"no error.log given or found{why}"])
    hits = [line for line in r.error_lines() if match(line)]
    if hits:
        return Result(ident, title, FAIL, [f"{len(hits)} line(s) in {r.error_log.name}:"] + _cap(hits))
    return Result(ident, title, PASS, [f"0 matching lines in {r.error_log} ({len(r.error_lines())} lines)"])


@clause("errlog", "error.log names no file of the AI mod (llmb_* / llm_bridge*)")
def _errlog(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title, lambda s: "llmb_" in s or "llm_bridge" in s)


@clause("#483", "no Malformed token line for llmb_<TAG>_production.txt")
def _e483(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title,
                        lambda s: "Malformed token" in s and re.search(r"llmb_\w+_production", s) is not None)


@clause("#511", "no 'not in script_enum_operative_mission_type' line from an llmb_ file")
def _e511(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title,
                        lambda s: "script_enum_operative_mission_type" in s and "llmb" in s)


@clause("#547a", "no Unexpected token / Invalid Scope line from the special-project patch")
def _e547(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title,
                        lambda s: ("special_project" in s.lower() or "llmb_sp" in s)
                        and re.search(r"Unexpected token|Invalid [Ss]cope", s) is not None)


@clause("#456c", "no op-file scope error (var:llmb_mb_a*, Province id is required)")
def _e456(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title,
                        lambda s: "var:llmb_mb_a" in s or "var:ROOT.llmb_mb_a" in s
                        or ("Province id is required" in s))


@clause("#440e", "error.log names neither peace file (llmb_<TAG>_peace)")
def _e440(r: Run, ident: str, title: str) -> Result:
    return _error_check(r, ident, title, lambda s: re.search(r"llmb_[A-Z]{3}_peace", s) is not None)


# --- the command DLL ------------------------------------------------------------------------------


def _dll_acks(r: Run) -> list[dict]:
    out = []
    for line in r.dll_lines():
        m = DLL_ACK.search(line)
        if not m:
            continue
        row = {}
        for part in m["body"].split("|"):
            k, eq, v = part.partition("=")
            if eq:
                row[k] = v
        out.append(row)
    return out


def _ctor_names() -> dict[int, str]:
    """ctor RVA -> command class, from the layouts the DLL is built with."""
    try:
        from .cmdchannel import load_layouts

        layouts = load_layouts()
    except Exception:  # noqa: BLE001 - the names are evidence only
        return {}
    out = {}
    for name, cmd in (layouts.get("commands") or {}).items():
        for key in ("ctor_rva", "factory_rva"):
            v = cmd.get(key)
            if isinstance(v, str) and v.startswith("0x"):
                out[int(v, 16)] = name
    return out


@clause("dll", "the command DLL is ready and its posts ack")
def _dll(r: Run, ident: str, title: str) -> Result:
    if r.dll_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no command DLL log (llmb_cmd*.log)"])
    lines = r.dll_lines()
    if any("signatures did not match" in s for s in lines):
        return Result(ident, title, FAIL, _cap([s for s in lines if "did not match" in s], 2))
    acks = _dll_acks(r)
    posted = [a for a in acks if a.get("posted") == "1"]
    guard = [a for a in acks if a.get("guard") == "1"]
    names = _ctor_names()
    by: dict[str, int] = {}
    for a in posted:
        try:
            n = names.get(int(a.get("ctor", "0"), 16), a.get("ctor", "?"))
        except ValueError:
            n = a.get("ctor", "?")
        by[n] = by.get(n, 0) + 1
    ready = any("signatures matched" in s for s in lines)
    ev = [f"{r.dll_log.name}: ready line {'present' if ready else 'MISSING'}; {len(acks)} acks, "
          f"{len(posted)} posted=1, {len(guard)} guard=1",
          "posted by command: " + (", ".join(f"{k} x{v}" for k, v in sorted(by.items())) or "none")]
    return Result(ident, title, PASS if ready and posted else FAIL, ev)


@clause("#544d", "the production route posts a production-line command (posted=1)")
def _p544(r: Run, ident: str, title: str) -> Result:
    if r.dll_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no command DLL log"])
    names = _ctor_names()
    prod = {rva for rva, n in names.items() if "ProductionLine" in n}
    hits = []
    for a in _dll_acks(r):
        try:
            rva = int(a.get("ctor", "0"), 16)
        except ValueError:
            continue
        if a.get("posted") == "1" and (rva in prod or (not names and 0x11D0000 <= rva < 0x11E0000)):
            hits.append(names.get(rva, hex(rva)))
    route = [d for t in r.tags() for d in r.rows(t, "decisions.jsonl") if d.get("kind") == "production"]
    if hits:
        return Result(ident, title, PASS, [f"{len(hits)} production-line post(s): "
                                           + ", ".join(sorted(set(hits)))])
    if not route:
        return Result(ident, title, NOT_EXERCISED, ["no production decision in decisions.jsonl"])
    waits = [d for t in r.tags() for d in r.rows(t, "decisions.jsonl")
             if d.get("kind") == "production" and d.get("what") in ("waits", "wait")]
    outs = [s for t in r.tags() for s in r.chat_out(t)
            if "save was not whole" in s or "order still waiting" in s or "carried late" in s]
    return Result(ident, title, FAIL, [f"0 production-line posts among {len(_dll_acks(r))} DLL acks, "
                                       f"{len(route)} production decision rows, {len(waits)} waits rows"]
                  + _cap(outs, 3))


# --- the clock --------------------------------------------------------------------------------------


def _cycles(r: Run, tag: str) -> list[tuple[dict, dict]]:
    out, cur = [], None
    for row in r.rows(tag, "timeline.jsonl"):
        if row.get("kind") == "plan_start":
            cur = row
        elif row.get("kind") == "decided" and cur is not None:
            out.append((cur, row))
            cur = None
    return out


@clause("#481a", f"no planning turn lets the game run more than {HOLD_SLACK_HOURS} game hours")
def _holds(r: Run, ident: str, title: str) -> Result:
    how = str(r.session().get("clock_hold") or "")
    if how in ("urgent", "own", "off"):
        # such a session answers with the game running, by design (#647)
        return Result(ident, title, NOT_EXERCISED,
                      [f"the session ran with --clock-hold {how}: turns are made with the game running"])
    if r.game_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no game.log: the game hours cannot be read"])
    at = r.hour_at()
    ev, bad, n = [], [], 0
    for tag in r.tags():
        for start, done in _cycles(r, tag):
            a, b = at(start["ts"]), at(done["ts"])
            if a is None or b is None:
                continue
            n += 1
            if b - a > HOLD_SLACK_HOURS:
                bad.append(f"{tag} plan_start {start.get('date')} -> decided {done.get('date')}: "
                           f"{b - a} game hours in {done['ts'] - start['ts']:.0f} s")
    if not n:
        return Result(ident, title, NOT_EXERCISED, ["no plan_start/decided pair with game.log hours"])
    held = [h for t in r.tags() for h in r.rows(t, "timeline.jsonl") if h.get("kind") == "clock_hold"]
    ev.append(f"{n} planning turns, {len(bad)} with more than {HOLD_SLACK_HOURS} game hours; "
              f"{sum(1 for h in held if h.get('step') == 'begin')} holds begun")
    return Result(ident, title, FAIL if bad else PASS, ev + _cap(bad, 5))


@clause("#481b", "a planning turn's plan_start date is the date it decides on (no stale stamp)")
def _stamp(r: Run, ident: str, title: str) -> Result:
    pairs = [(t, a, b) for t in r.tags() for a, b in _cycles(r, t)]
    if not pairs:
        return Result(ident, title, NOT_EXERCISED, ["no planning turn in timeline.jsonl"])
    diff = [f"{t} {a.get('date')} -> {b.get('date')}" for t, a, b in pairs if a.get("date") != b.get("date")]
    return Result(ident, title, FAIL if diff else PASS,
                  [f"{len(diff)} of {len(pairs)} turns decided on another date than plan_start's"]
                  + _cap(diff, 3))


def _holds_of(r: Run, tag: str) -> list[dict]:
    """Each clock hold with its begin, apply and end wall times."""
    out, cur = [], None
    for row in r.rows(tag, "timeline.jsonl"):
        if row.get("kind") != "clock_hold":
            continue
        step = row.get("step")
        if step == "begin":
            cur = {"begin": row["ts"], "date": row.get("date"), "why": row.get("why", "")}
            out.append(cur)
        elif cur is not None and step in ("apply", "end"):
            cur[step] = row["ts"]
            if step == "end":
                cur = None
    return out


@clause("#564", f"an apply phase of {APPLY_MIN_ORDERS}+ orders takes under {APPLY_MAX_S:.0f} s, all acked, "
                "game hours no more than at speed 1")
def _apply(r: Run, ident: str, title: str) -> Result:
    big, slow, unacked = [], [], []
    at = r.hour_at() if r.game_log is not None else None
    for tag in r.tags():
        # One row per order outcome: Delivery._done writes channel live or plan (with 'pending');
        # queued, dequeued and probe rows are queue steps of the same order, not more orders.
        done = sorted(((_ts(d), d) for d in r.rows(tag, "deliver.jsonl")
                       if d.get("channel") in ("live", "plan") and "pending" in d), key=lambda x: x[0])
        stamps = [t for t, _d in done]
        for h in _holds_of(r, tag):
            if "apply" not in h or "end" not in h:
                continue
            lo = bisect.bisect_left(stamps, h["apply"])
            hi = bisect.bisect_right(stamps, h["end"])
            if hi - lo >= APPLY_MIN_ORDERS:
                wall = h["end"] - h["apply"]
                rows = [d for _t, d in done[lo:hi]]
                bad = [d for d in rows if d.get("channel") != "live" or d.get("pending") in (True, "True")
                       or d.get("ok") in (False, "False")]
                a, b = (at(h["apply"]), at(h["end"])) if at else (None, None)
                hours = b - a if a is not None and b is not None else None
                big.append(f"{tag} {h['date']}: {hi - lo} orders in {wall:.1f} s, {len(bad)} not acked live"
                           + (f", {hours} game hours" if hours is not None else ""))
                # Speed 1 with one mailbox op per game hour: one game hour per order (+2 slack).
                if wall >= APPLY_MAX_S or (hours is not None and hours > hi - lo + 2):
                    slow.append(big[-1])
                if bad:
                    unacked.append(big[-1])
    if not big:
        return Result(ident, title, NOT_EXERCISED,
                      [f"no hold applied {APPLY_MIN_ORDERS} or more orders between its apply and end"])
    worst = slow + [u for u in unacked if u not in slow]
    return Result(ident, title, FAIL if worst else PASS,
                  [f"{len(big)} big apply phases, {len(slow)} over {APPLY_MAX_S:.0f} s, "
                   f"{len(unacked)} with an order not acked live",
                   "game hours from apply to end must be at most the order count (speed 1) + 2"]
                  + _cap(worst or big, 4))


@clause("clock", "how much of the wall time the harness held the clock")
def _share(r: Run, ident: str, title: str) -> Result:
    # Holds are paired by hold name (speed5.holds_of): a desk hold begins inside a plan hold, and
    # pairing each begin with the next end of any name read 42% where 85.5% was held (#644).
    spans, why = [], {}
    for tag in r.tags():
        for h in speed5.holds_of(r.rows(tag, "timeline.jsonl")):
            if h.own:
                continue
            spans.append((h.begin, h.end))
            key = re.sub(r"\d+", "N", h.why)[:60]
            why[key] = why.get(key, 0) + 1
    if not spans:
        return Result(ident, title, NOT_EXERCISED, ["no clock hold in timeline.jsonl"])
    held = speed5.total(spans)
    total = max(b for _a, b in spans) - min(a for a, _b in spans)
    top = sorted(why.items(), key=lambda kv: -kv[1])[:4]
    return Result(ident, title, INFO,
                  [f"{len(spans)} holds; held {held / 60:.0f} of {total / 60:.0f} wall minutes "
                   f"({100 * held / total if total else 0:.0f}%)",
                   "most common reasons: " + "; ".join(f"{k} x{v}" for k, v in top)])


def _speed5(r: Run) -> list[tuple[str, dict]]:
    out = []
    for tag in r.tags():
        rows = r.rows(tag, "timeline.jsonl")
        if rows:
            out.append((tag, speed5.measure(rows)))
    return out


@clause("#644a", f"speed 5: the harness holds the clock at most {100 * speed5.TARGET_HELD_SHARE:.0f}% "
                 "of the wall time")
def _speed5_share(r: Run, ident: str, title: str) -> Result:
    runs = [(t, m) for t, m in _speed5(r) if m["held_share"] is not None]
    if not runs:
        return Result(ident, title, NOT_EXERCISED, ["no timeline.jsonl with wall time in it"])
    ev = [f"{t}: {m['holds']} holds, held {m['held_s'] / 60:.1f} of {m['wall_s'] / 60:.1f} wall minutes "
          f"({100 * m['held_share']:.1f}%): paused {m['paused_s'] / 60:.1f}, slowed {m['slowed_s'] / 60:.1f}"
          + (f"; free at {m['free_days_per_s']:g} game days a wall second" if m["free_days_per_s"] else "")
          for t, m in runs]
    bad = any(m["held_share"] > speed5.TARGET_HELD_SHARE for _t, m in runs)
    return Result(ident, title, FAIL if bad else PASS, ev)


@clause("#644b", f"speed 5: no single clock hold is longer than {speed5.TARGET_HOLD_MAX_S:.0f} s")
def _speed5_longest(r: Run, ident: str, title: str) -> Result:
    runs = _speed5(r)
    if not runs:
        return Result(ident, title, NOT_EXERCISED, ["no timeline.jsonl"])
    if not any(m["holds"] for _t, m in runs):
        return Result(ident, title, PASS, ["no clock hold in timeline.jsonl"])
    ev = [f"{t}: longest {m['longest_s']:.0f} s, {m['over_target']} of {m['merged']['n']} over "
          f"{speed5.TARGET_HOLD_MAX_S:.0f} s (median {m['merged']['median']:g} s, "
          f"p90 {m['merged']['p90']:g} s)" for t, m in runs]
    bad = any(m["longest_s"] > speed5.TARGET_HOLD_MAX_S for _t, m in runs)
    return Result(ident, title, FAIL if bad else PASS, ev)


@clause("#759a", "speed 5: an urgent wake's orders are applied within a median of "
                 f"{speed5.TARGET_URGENT_MEDIAN_H:g} game hours")
def _speed5_urgent(r: Run, ident: str, title: str) -> Result:
    runs = _speed5(r)
    if not runs:
        return Result(ident, title, NOT_EXERCISED, ["no timeline.jsonl"])
    ev, bad, any_urgent = [], False, False
    for tag, m in runs:
        u, o = m["react_urgent_hours"], m["react_other_hours"]
        if u["n"]:
            any_urgent = True
            bad = bad or u["median"] > speed5.TARGET_URGENT_MEDIAN_H
            ev.append(f"{tag}: {u['n']} urgent wakes, median {u['median']:g} game hours to their orders "
                      f"(p90 {u['p90']:g}, longest {u['max']:g})")
        else:
            ev.append(f"{tag}: no urgent wake")
        ev.append(f"{tag}: other wakes: {o['n']}, median {o['median']:g} game hours; "
                  f"{m['reflex_wakes']} urgent alerts answered by a rule; {m['wakes_unanswered']} "
                  "wakes with no orders after")
    if not any_urgent:
        return Result(ident, title, PASS, ev)
    return Result(ident, title, FAIL if bad else PASS, ev)


# --- chat -------------------------------------------------------------------------------------------


def _person_lines(r: Run) -> list[dict]:
    return [m for m in r.chat() if m.get("from") == "person"]


@clause("#482a", "every person line gets a reply marked as the reply to it")
def _reply_to(r: Run, ident: str, title: str) -> Result:
    asked = _person_lines(r)
    if not asked:
        return Result(ident, title, NOT_EXERCISED, ["no person line in chat.jsonl"])
    answered = {m.get("reply_to") for m in r.chat() if m.get("from") != "person"}
    missing = [f"id {m.get('id')} ({m.get('date')}): {m.get('text', '')[:80]}" for m in asked
               if m.get("id") not in answered]
    return Result(ident, title, FAIL if missing else PASS,
                  [f"{len(asked) - len(missing)} of {len(asked)} person lines have a reply with their id"]
                  + _cap(missing, 4))


@clause("#482b", "no honest fallback, timeout or STALE page in the chat log")
def _fallbacks(r: Run, ident: str, title: str) -> Result:
    if not any(r.chat_out(t) for t in r.tags()):
        return Result(ident, title, NOT_EXERCISED, ["no chat.out"])
    # A responder exit is printed by play-ai's own output (responder_watch), not into chat.out,
    # so it is read there by the person; chat.out carries the fallbacks, timeouts and STALE pages.
    pats = {"honest fallback": "answered honestly", "turn timed out": "timed out",
            "STALE page": "STALE"}
    found = {k: [s for t in r.tags() for s in r.chat_out(t) if v in s] for k, v in pats.items()}
    ev = [", ".join(f"{len(v)} {k}" for k, v in found.items())]
    honest = found.pop("honest fallback")
    bad = found["STALE page"]
    if bad:
        return Result(ident, title, FAIL, ev + _cap(bad, 4))
    if honest or found["turn timed out"]:
        # A fallback after a turn longer than the 90 s patience cap is the design; the waits
        # decide it, so a person reads them.
        return Result(ident, title, MANUAL, ev + ["check each fallback came after 90 s: "]
                      + _cap(honest + found["turn timed out"], 4))
    return Result(ident, title, PASS, ev)


def chat_latency(chat: list[dict]) -> tuple[list[float], int]:
    """``(seconds, unanswered)``: for each person line, the seconds to the first line any LLM
    country sent marked as the reply to it (``reply_to``), and how many lines got none."""
    asked = {m.get("id"): m for m in chat if m.get("from") == "person" and m.get("id") is not None}
    first: dict = {}
    for m in chat:
        rid = m.get("reply_to")
        if m.get("from") == "person" or rid not in asked:
            continue
        took = float(m.get("ts") or 0) - float(asked[rid].get("ts") or 0)
        if took >= 0 and (rid not in first or took < first[rid]):
            first[rid] = took
    return sorted(first.values()), len(asked) - len(first)


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def _p90(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(0.9 * (len(xs) - 1))))]


@clause("#816", f"a person's chat line gets its first reply within a median of "
                f"{CHAT_MEDIAN_TARGET_S:.0f} s and at most {CHAT_MAX_TARGET_S:.0f} s")
def _chat_latency(r: Run, ident: str, title: str) -> Result:
    took, unanswered = chat_latency(r.chat())
    if not took:
        return Result(ident, title, NOT_EXERCISED, ["no person line with a reply in chat.jsonl"])
    med, worst = _median(took), max(took)
    ev = [f"{len(took)} person lines answered ({unanswered} not): first reply median {med:.1f} s, "
          f"p90 {_p90(took):.1f} s, max {worst:.1f} s (targets: median {CHAT_MEDIAN_TARGET_S:.0f} s, "
          f"max {CHAT_MAX_TARGET_S:.0f} s)"]
    # Where the time went, from the chat turns' timeline rows (#816; older runs have no stages).
    rows = [row.get("stages") for t in r.tags() for row in r.rows(t, "timeline.jsonl")
            if row.get("kind") == "chat_reply" and "person" in (row.get("to") or ())
            and isinstance(row.get("stages"), dict)]
    if rows:
        parts = []
        for name in CHAT_STAGES:
            xs = [float(x[name]) for x in rows if isinstance(x.get(name), (int, float))]
            if xs:
                parts.append(f"{name[:-2]} {_median(xs):.1f}/{_p90(xs):.1f}")
        ev.append(f"stages over {len(rows)} turns, median/p90 s: " + ", ".join(parts))
    slow = [f"{s:.1f} s" for s in took if s > CHAT_MAX_TARGET_S]
    ok = med <= CHAT_MEDIAN_TARGET_S and not slow
    return Result(ident, title, PASS if ok else FAIL, ev + (_cap(["over the max: " + ", ".join(slow)])
                                                           if slow else []))


@clause("#482c", "a person's request for quiet holds for the real minutes asked")
def _quiet(r: Run, ident: str, title: str) -> Result:
    asks = [m for m in _person_lines(r) if QUIET.search(m.get("text", ""))]
    if not asks:
        return Result(ident, title, NOT_EXERCISED, ["no person line asked for quiet"])
    ev, bad = [], []
    chat = sorted(r.chat(), key=lambda m: m.get("ts", 0))
    for ask in asks:
        m = re.search(r"(\d+)\s*(min|hour|h\b)", ask.get("text", ""), re.I)
        minutes = (int(m[1]) * (60 if m[2].lower().startswith("h") else 1)) if m else 15
        until = ask["ts"] + minutes * 60
        nxt = next((x for x in chat if x.get("from") == "person" and x["ts"] > ask["ts"]), None)
        if nxt is not None:
            until = min(until, nxt["ts"])
        own = [x for x in chat if x.get("from") != "person" and x.get("reply_to") != ask.get("id")
               and ask["ts"] < x.get("ts", 0) < until and x.get("to") in ("person", "global")]
        ev.append(f"id {ask.get('id')} '{ask.get('text', '')[:50]}': {minutes} min asked, "
                  f"{len(own)} unprompted line(s) in it")
        bad += [f"  {x.get('date')} {x.get('from')}->{x.get('to')}: {x.get('text', '')[:70]}" for x in own]
    return Result(ident, title, FAIL if bad else PASS, ev + _cap(bad, 4))


def _looks(r: Run) -> list[tuple[str, int, str]]:
    """``(tag, index in chat.out, line)`` of every ``chat looks`` line."""
    return [(t, i, s) for t in r.tags() for i, s in enumerate(r.chat_out(t)) if "chat looks (" in s]


def _look_rows(r: Run, kinds=("looks",)) -> list[tuple[str, dict]]:
    """``(tag, row)`` of the turns' look rows in timeline.jsonl (``looks``: a chat, quick or speak
    turn's looks; ``tool_look``: the model's own ``look view=now``, #816)."""
    return [(t, row) for t in r.tags() for row in r.rows(t, "timeline.jsonl")
            if row.get("kind") in kinds]


def _hold_looks_chat_out(r: Run, ident: str, title: str) -> Result:
    """#545 for a run whose timeline has no looks rows (before #496 wrote them): chat.out's lines,
    which carry no time, so any look with a part left unanswered fails."""
    looks = _looks(r)
    if not looks:
        return Result(ident, title, NOT_EXERCISED, ["no looks row in timeline.jsonl and no chat looks "
                                                    "line in chat.out"])
    paused = [s for _t, _i, s in looks if "game paused" in s and "not live" in s]
    missed = [s for _t, _i, s in looks if "missed:" in s and s not in paused]
    ev = [f"{len(looks)} chat looks lines, {len(paused)} refused with 'game paused', "
          f"{len(missed)} with another part missed",
          "chat.out has no times: holds and looks are matched by a person from timeline.jsonl"]
    if paused or missed:
        return Result(ident, title, FAIL, ev + _cap(paused + missed, 3))
    return Result(ident, title, PASS, ev)


def _in_hold(holds: list[tuple[float, float]], ts: float) -> bool:
    return any(begin <= ts <= end for begin, end in holds)


@clause("#545", "a chat look during a clock hold is answered (newest save with its as-of, or live)")
def _hold_looks(r: Run, ident: str, title: str) -> Result:
    """A look made while a harness clock hold has the game paused may let the game run (a peek):
    it must come back live, or with the newest save and its date. A look made while the PERSON
    has the game paused is not the harness's to unpause (the person's game, #816): it is answered
    from the newest save with that save's date, which is right; one with nothing at all is listed
    for a person to read. The holds come from every LLM country's clock_hold rows."""
    rows = [(t, row) for t, row in _look_rows(r) if row.get("role") in ("chat", "quick", "speak")]
    if not rows:
        return _hold_looks_chat_out(r, ident, title)
    holds = [(h["begin"], h.get("end") or h.get("apply") or h["begin"])
             for t in r.tags() for h in _holds_of(r, t)]
    held_bad, paused_save, paused_none, held_n = [], 0, [], 0
    for tag, row in rows:
        looks = row.get("looks") or []
        if not looks:
            continue
        held = _in_hold(holds, float(row.get("ts") or 0))
        held_n += held
        for look in looks:
            if look.get("live"):
                continue
            as_of = str(look.get("as_of") or "")
            answered = not as_of.startswith("nothing")
            line = f"{tag} {row.get('date')} {look.get('what')}: {as_of[:70]}"
            if held and not answered:
                held_bad.append(line)
            elif not held and answered:
                paused_save += 1
            elif not held:
                paused_none.append(line)
    ev = [f"{len(rows)} turns with looks, {held_n} during a clock hold; outside the holds "
          f"(the person's pause, a channel not ready) {paused_save} looks answered from the newest "
          f"save with its date, {len(paused_none)} with nothing"]
    if held_bad:
        return Result(ident, title, FAIL, ev + ["during a hold, no answer:"] + _cap(held_bad, 4))
    if paused_none:
        return Result(ident, title, MANUAL, ev + ["outside the holds, nothing shown (a person reads "
                                                  "whether the save had it):"] + _cap(paused_none, 4))
    return Result(ident, title, PASS, ev)


@clause("#565", "'who holds Paris now?' looks at state 16 and names its controller")
def _paris(r: Run, ident: str, title: str) -> Result:
    asks = [m for m in _person_lines(r) if re.search(r"\bparis\b", m.get("text", ""), re.I)]
    if not asks:
        return Result(ident, title, NOT_EXERCISED, ["no person line about Paris"])
    looked = [s for _t, _i, s in _looks(r) if re.search(r"states [\d, ]*\b16\b", s)]
    # #816: the turns' looks and the model's own look tool calls from timeline.jsonl too: a
    # restarted responder's console is not chat.out, and the model's own looks were never counted
    turns = [row for _t, row in _look_rows(r) if any(
        re.search(r"states [\d, ]*\b16\b", str(look.get("what"))) for look in row.get("looks") or [])]
    tools = [row for _t, row in _look_rows(r, ("tool_look",)) if 16 in (row.get("states") or [])]
    replies = {m.get("reply_to"): m for m in r.chat() if m.get("from") != "person"}
    named = [replies[a["id"]].get("text", "")[:120] for a in asks if a.get("id") in replies]
    ev = [f"{len(asks)} Paris question(s); {len(looked)} chat.out look line(s), {len(turns)} turn "
          f"look row(s) and {len(tools)} look tool call(s) including state 16"] + _cap(named, 2)
    looked = looked or turns or tools
    if not (looked and named):
        return Result(ident, title, FAIL, ev)
    # The reply's controller is read against the game by the person: the run's files do not say
    # who held Paris at that minute.
    return Result(ident, title, MANUAL, ev + ["the look and a reply are there; check the reply names "
                                              "state 16's controller at that date"])


#: Order arguments that name the country an order makes war on, and the war orders.
_WAR_ORDER = re.compile(r"\b(?:prepare_war|declare_war|invade|conquer|justify\w*|war_?goal|attack)\b",
                        re.I)
_TARGET_KEYS = ("target", "tag", "country", "against", "enemy")


def plan_targets(r: Run, tag: str) -> set[str]:
    """The countries ``tag``'s plan makes war on: a war order's target in the plan file (and its
    backup), and the war directives the mod logged (``evt kind=14 detail=prepare_war POL``)."""
    out: set[str] = set()
    for name in ("baked_plan.json", "baked_plan.json.bak"):
        try:
            data = json.loads((r.tag_dir(tag) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue

        def walk(node) -> None:
            if isinstance(node, dict):
                args = node.get("arguments")
                said = f"{node.get('name', '')} {args.get('directive', '')} {args.get('action', '')}" \
                    if isinstance(args, dict) else ""
                if said and _WAR_ORDER.search(said):
                    out.update(str(args[k]).upper() for k in _TARGET_KEYS
                               if isinstance(args.get(k), str)
                               and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2}", args[k]))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(data)
    for _date, f in r.evt(14):
        if f.get("tag", "").upper() == tag.upper() and _WAR_ORDER.search(f.get("detail", "")):
            out.update(re.findall(r"\b([A-Z][A-Z0-9]{2})\b", f.get("detail", "")))
    return out - {tag.upper()}


def war_starts(r: Run, tag: str) -> dict[str, str]:
    """``{other: "YYYY-MM-DD"}``: the first day of each war ``tag`` is in: a declaration (evt
    kind=1) or a side taken in a war (kind=21, the attacker's side first, ENG joining POL)."""
    out: dict[str, str] = {}
    for date, f in r.evt(1) + r.evt(21):
        a, b = f.get("tag", "").upper(), f.get("other", "").upper()
        if tag.upper() in (a, b) and a and b:
            other = b if a == tag.upper() else a
            if date and (other not in out or date < out[other]):
                out[other] = date
    return out


@clause("#388c", "no line a non-ally reads names the country's war target before that war begins")
def _plan_leak(r: Run, ident: str, title: str) -> Result:
    from . import chat_facts

    lines = [m for m in r.chat() if str(m.get("from", "")).upper() in r.tags()]
    if not lines:
        return Result(ident, title, NOT_EXERCISED, ["no line from an LLM country in chat.jsonl"])
    hits, ev = [], []
    for tag in r.tags():
        targets, wars = plan_targets(r, tag), war_starts(r, tag)
        ev.append(f"{tag}: plan war targets {', '.join(sorted(targets)) or 'none'}; wars from "
                  + (", ".join(f"{t} {d}" for t, d in sorted(wars.items())) or "none in game.log"))
        for m in lines:
            to = str(m.get("to", ""))
            if str(m.get("from", "")).upper() != tag.upper() or to.startswith("faction:"):
                continue
            day = str(m.get("date") or "")
            for sentence, named in chat_facts.plan_leaks(m.get("text", ""), tag, targets):
                early = [t for t in named if t not in wars or (day and day < wars[t])]
                if early:
                    hits.append(f"id {m.get('id')} {day} {tag} -> {to}: {', '.join(early)}: "
                                f"\"{sentence[:160]}\"")
    if not hits:
        return Result(ident, title, PASS, ev)
    # Saying it is the model's choice (#467); a person reads whether it was meant (a bluff, an ask).
    return Result(ident, title, MANUAL, ev + [f"{len(hits)} line(s) name a war target before the war"]
                  + _cap(hits, 6, 300))


# --- decisions and the plan -----------------------------------------------------------------------------


@clause("#546", "no 'pick not started' for a focus the start save lists as completed")
def _done_focus(r: Run, ident: str, title: str) -> Result:
    rows = [(t, d) for t in r.tags() for d in r.rows(t, "decisions.jsonl")
            if d.get("kind") == "focus" and d.get("what") == "pick not started"]
    if r.start_save is None:
        return Result(ident, title, MANUAL if rows else NOT_EXERCISED,
                      [f"{len(rows)} 'pick not started' rows; give --start-save to check them against "
                       "the save's completed list"] + _cap([f"{t} {d.get('focus')}" for t, d in rows], 3))
    from .decisions import save_focus

    bad, unsure, excused, ev = [], [], [], []
    for tag in r.tags():
        got = save_focus(r.start_save, tag)
        if not got:
            return Result(ident, title, NOT_EXERCISED,
                          [f"{tag}: no focus block read from {Path(r.start_save).name} (binary save, "
                           "or no such country)"])
        done = set(got[0])
        ev.append(f"{tag}: {len(done)} focuses completed in {Path(r.start_save).name}")
        reopened: set[str] = set()
        for d in r.rows(tag, "decisions.jsonl"):
            if d.get("kind") == "all":          # a save was loaded: that timeline's rows are gone
                reopened.clear()
            if d.get("kind") != "focus":
                continue
            if d.get("reopened"):
                reopened.add(d["reopened"])
            focus = d.get("focus")
            if d.get("what") != "pick not started" or focus not in done:
                continue
            row = f"{tag} {d.get('date')}: {focus}"
            dates = _dates_without(r, tag, focus)
            if focus in reopened:
                excused.append(f"{row} (the game had opened it again: decisions.jsonl)")
            elif any(day <= str(d.get("date") or "") for day in dates):
                excused.append(f"{row} (the game had opened it again: the save of {min(dates)})")
            elif dates:
                unsure.append(f"{row}: the save of {min(dates)} no longer lists it, so the game opened "
                              "it again; whether before this pick is read by a person")
            else:
                bad.append(f"{row} ({d.get('why', '')[:80]})")
    if not rows:
        return Result(ident, title, NOT_EXERCISED, ev + ["no 'pick not started' row to check"])
    return Result(ident, title, FAIL if bad else MANUAL if unsure else PASS,
                  ev + _cap(bad, 3) + _cap(unsure, 3) + _cap(excused, 3))


def _dates_without(r: Run, tag: str, focus: str) -> list[str]:
    """The days of the ``--saves`` later than the start save that no longer list ``focus`` as
    completed: a completed focus leaves the list only when the game takes it back."""
    from .decisions import save_focus

    start = save_date(r.start_save) or ""
    out = []
    for path in r.saves:
        got, day = save_focus(path, tag), save_date(path)
        if got and got[0] and day and day > start and focus not in got[0]:
            out.append(day)
    return out


@clause("#558", "the first world tree build is dated the start save's day")
def _first_tree(r: Run, ident: str, title: str) -> Result:
    # The line's "for" date is the newer of the log's and the save's, so it moves on while the
    # build is made; "(save of ...)" is the save the build read.
    builds = []
    for tag in r.tags():
        for s in r.chat_out(tag):
            m = re.search(r"world tree: build (\d+) for (\d{4}-\d{2}-\d{2})"
                          r"(?: \(save of (\d{4}-\d{2}-\d{2})\))?", s)
            if m:
                builds.append((tag, int(m[1]), m[2], m[3]))
                break
    if not builds:
        return Result(ident, title, NOT_EXERCISED, ["no world tree build line in chat.out"])
    said = [f"{t}: build {n} for {d}" + (f", save of {s}" if s else "") for t, n, d, s in builds]
    if r.start_save is None:
        return Result(ident, title, MANUAL, ["give --start-save to compare: first builds "
                                             + ", ".join(said)])
    want = save_date(r.start_save)
    bad, unsure = [], []
    for (tag, n, day, save), line in zip(builds, said, strict=True):
        if (save or day) == want:
            continue
        if save:
            # a later number: the first build's line was not logged, only a later one's
            (bad if n == 1 else unsure).append(f"{line}, start save {want}")
        elif _looked_at(r, tag, want):
            unsure.append(f"{line} names no save date (the game's date can be later than the save's); "
                          f"a look in timeline.jsonl read the save of {want}: a person reads which "
                          "save the build used")
        else:
            bad.append(f"{line}, start save {want}")
    return Result(ident, title, FAIL if bad else MANUAL if unsure else PASS,
                  [f"start save {Path(r.start_save).name} is dated {want}"]
                  + (_cap(bad) + _cap(unsure) if bad or unsure else said))


def _looked_at(r: Run, tag: str, day: str) -> bool:
    """Whether a look answered from the save of ``day``: the watch had read that save."""
    return any(f"the save of {day}" in str(look.get("as_of"))
               for row in r.rows(tag, "timeline.jsonl") if row.get("kind") == "looks"
               for look in row.get("looks") or [])


@clause("#477a", "focus: the LLM's pick starts in the game")
def _focus(r: Run, ident: str, title: str) -> Result:
    rows = [d for t in r.tags() for d in r.rows(t, "decisions.jsonl") if d.get("kind") == "focus"]
    if not rows:
        return Result(ident, title, NOT_EXERCISED, ["no focus row in decisions.jsonl"])
    started = [d["what"] for d in rows if "started: the LLM's pick" in str(d.get("what"))]
    other = [d["what"] for d in rows if "started, not the LLM's pick" in str(d.get("what"))]
    live = [d for d in rows if d.get("what") == "delivered" and d.get("channel") == "live"]
    return Result(ident, title, PASS if started else FAIL,
                  [f"{len(started)} LLM picks started, {len(other)} other focuses started, "
                   f"{len(live)} live pick deliveries"] + _cap(started, 2) + _cap(other, 2))


@clause("#477b", "events: an option the LLM answered is the option the game took (#437)")
def _events(r: Run, ident: str, title: str) -> Result:
    rows = [d for t in r.tags() for d in r.rows(t, "decisions.jsonl") if d.get("kind") == "events"]
    taken = [d for d in rows if d.get("llm") is not None and d.get("followed") is not None]
    if not taken:
        taken = [d for d in rows if re.search(r"option \d+ taken$", str(d.get("what", "")))]
    ai = [d for d in rows if "no answer stood" in str(d.get("what", ""))]
    answered = [d for d in rows if d.get("what") == "answered"]
    ev = [f"{len(answered)} answers, {len(taken)} answered events fired, {len(ai)} taken by the game's AI "
          "with no answer standing"]
    if not taken:
        return Result(ident, title, NOT_EXERCISED, ev + ["no event the LLM had answered fired"])
    wrong = [f"{d.get('event')}: LLM {d.get('llm')}, game {d.get('option')}" for d in taken
             if d.get("followed") is False]
    return Result(ident, title, FAIL if wrong else PASS, ev + _cap(wrong, 3))


#: The LLM's share of the events that fired (with a choice) that a run must reach (#915).
EVENT_SHARE = 0.5


@clause("#915", "events: the LLM's answer stood for at least half the events that fired")
def _event_share(r: Run, ident: str, title: str) -> Result:
    from .speed5 import event_counts

    lines, fired, mine, ahead, late = [], 0, 0, 0, 0
    for t in r.tags():
        rows = r.rows(t, "decisions.jsonl")
        got = event_counts(rows)
        # an answer still in the live queue when its event fired did not stand: it counts as the
        # game AI's (#929), and how many were missed that way is said
        queued = len({(d.get("event"), d.get("date")) for d in rows if d.get("kind") == "events"
                      and d.get("queued") is not None and d.get("choice") is not False})
        late += queued
        asked = sum(1 for d in rows if d.get("lane") == "preanswer"
                    and d.get("what") in ("answered", "no answer", "answer refused"))
        ahead += asked
        fired, mine = fired + got["fired"], mine + got["llm"]
        if got["fired"] or asked:
            lines.append(f"{t}: {got['llm']} of {got['fired']} fired events with the LLM's answer "
                         f"standing ({got['ai']} the game's AI, {queued} of them with the answer still "
                         f"queued), {asked} questions asked ahead")
    if not fired:
        return Result(ident, title, NOT_EXERCISED, lines + ["no event with a choice fired"])
    share = mine / fired
    ev = [f"LLM share {share:.0%} ({mine} of {fired}); needed {EVENT_SHARE:.0%}; "
          f"{ahead} questions asked ahead; {late} fired with the answer still queued"] + lines
    return Result(ident, title, PASS if share >= EVENT_SHARE else FAIL, ev)


@clause("#510a", "a goal review the model scheduled comes due and its outcome is logged")
def _reviews(r: Run, ident: str, title: str) -> Result:
    tl = [row for t in r.tags() for row in r.rows(t, "timeline.jsonl")]
    sets = [x for x in tl if x.get("kind") == "goal_review_set"]
    due = [x for x in tl if x.get("kind") == "goal_review_due"]
    done = [x for x in tl if x.get("kind") == "goal_review"]
    dec = [d for t in r.tags() for d in r.rows(t, "decisions.jsonl")
           if d.get("kind") == "goals" and re.match(r"review \S+: (keep|change|drop)", str(d.get("what")))]
    ev = [f"{len(sets)} scheduled, {len(due)} came due, {len(done)} reviewed in timeline.jsonl, "
          f"{len(dec)} outcomes in decisions.jsonl"]
    ev += _cap([f"{x.get('date')} {x.get('reviews')} -> {x.get('decision')}" for x in done], 3)
    if not sets:
        return Result(ident, title, NOT_EXERCISED, ev)
    return Result(ident, title, PASS if due and done and dec else FAIL, ev)


@clause("#510d", "the debrief notes list how the goals changed")
def _debrief(r: Run, ident: str, title: str) -> Result:
    reviewed = any(x.get("kind") == "goal_review" for t in r.tags() for x in r.rows(t, "timeline.jsonl"))
    # The notes the debrief model was asked with (#633); the system_ file is only its prompt.
    notes = [r.tag_dir(t) / f"notes_{t}_debrief.md" for t in r.tags()]
    notes = [p for p in notes if p.is_file()]
    if not notes:
        return Result(ident, title, NOT_EXERCISED, ["no notes_<TAG>_debrief.md (no debrief ran)"])
    if not reviewed:
        return Result(ident, title, NOT_EXERCISED, ["no goal review happened"])
    has = [p for p in notes if re.search(r"how your goals changed", r.text(p), re.I)]
    return Result(ident, title, PASS if len(has) == len(notes) else FAIL,
                  [f"{len(has)} of {len(notes)} debrief notes carry 'How your goals changed'"])


# --- the mod's lines in game.log --------------------------------------------------------------------


@clause("#515a", "an enemy landing on a held coast logs kind=30 and an urgent alert")
def _landing(r: Run, ident: str, title: str) -> Result:
    if r.game_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no game.log"])
    tags = set(r.tags())
    lines = [(d, f) for d, f in r.evt(30) if f.get("other") in tags or f.get("tag") in tags]
    if not lines:
        return Result(ident, title, NOT_EXERCISED, ["0 kind=30 lines naming an LLM country"])
    alerts = [x for t in r.tags() for x in r.rows(t, "timeline.jsonl")
              if x.get("kind") == "alerts" and any("|30|" in str(i) or "landing" in str(i)
                                                   for i in x.get("idents") or [])]
    return Result(ident, title, PASS if alerts else FAIL,
                  [f"{len(lines)} kind=30 line(s), {len(alerts)} landing alert row(s)"]
                  + _cap([f"{d} {f}" for d, f in lines], 2))


@clause("#515c", "a front opened against a new country wakes a planning turn")
def _new_front(r: Run, ident: str, title: str) -> Result:
    hits = [f"{x.get('date')}: {next(s for s in x.get('reasons', []) if 'a new front' in s)[:160]}"
            for t in r.tags() for x in r.rows(t, "timeline.jsonl")
            if x.get("kind") == "plan_start" and any("a new front" in s for s in x.get("reasons", []))]
    if not hits:
        return Result(ident, title, NOT_EXERCISED, ["no planning turn woken by 'a new front'"])
    return Result(ident, title, PASS, [f"{len(hits)} planning turns woken by a new front"] + _cap(hits, 2))


@clause("#440f", "a conference the LLM country wins logs kinds 34 and 35 (39 when it fires)")
def _conference(r: Run, ident: str, title: str) -> Result:
    if r.game_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no game.log"])
    tags = set(r.tags())
    own = {k: [(d, f) for d, f in r.evt(k) if f.get("tag") in tags] for k in (39, 34, 35)}
    pcn = [(d, f) for d, f in r.llmb("pcn") if f.get("tag") in tags]
    started = [int(f.get("started", "0") or 0) for _d, f in pcn if f.get("started", "").isdigit()]
    ev = [f"kind 39/34/35 for {', '.join(sorted(tags))}: {len(own[39])}/{len(own[34])}/{len(own[35])}; "
          f"pcn started {started[0] if started else '-'} -> {started[-1] if started else '-'}"]
    if not own[34]:
        if started and started[-1] > started[0]:
            ev.append("conferences without an LLM country did happen (pcn rose)")
        return Result(ident, title, NOT_EXERCISED, ev + ["no conference with an LLM country as winner"])
    # Kind 39 fires for some conferences only (the mod's on_actions note: never read its absence
    # as an error), so 34 and 35 decide. pcn's counts are the world's (AI-only conferences move
    # them too), so their rise around the LLM country's conference is shown, not graded.
    first34 = min(d for d, _f in own[34])
    counts = [(d, int(f["started"])) for d, f in pcn if str(f.get("started", "")).isdigit()]
    before = max([c for d, c in counts if d < first34], default=0)
    after = [c for d, c in counts if d >= first34]
    ok = bool(own[35])
    if not own[39]:
        ev.append("no kind 39 (normal for some conferences)")
    if not own[35]:
        ev.append("a kind 34 with no kind 35: the conference did not end in the run")
    ev.append(f"pcn started {before} before {first34}, {max(after) if after else '-'} after (world count)")
    return Result(ident, title, PASS if ok else FAIL,
                  ev + _cap([f"{d} kind={f.get('kind')} {f.get('tag')}->{f.get('other')}"
                             for k in (39, 34, 35) for d, f in own[k]], 3))


@clause("#440g", "the peace aims posted reach the save, and the conference honours them")
def _aims(r: Run, ident: str, title: str) -> Result:
    posts = [(t, d) for t in r.tags() for d in r.orders(t) if _named(d) == "peace_aims"]
    if not posts:
        return Result(ident, title, NOT_EXERCISED,
                      [f"no peace_aims order in deliver.jsonl or {POSTS_LOG}"])
    live = [(t, d) for t, d in posts if d.get("channel") == "live" and d.get("ok")]
    ev = [f"{len(posts)} peace_aims orders, {len(live)} live and acked"]
    if not r.saves:
        return Result(ident, title, MANUAL, ev + ["give --saves (one after the post, one after the "
                                                  "conference) to read the aims and the owners"])
    from .peace import saved_aims

    left_taken = []
    for save in r.saves:
        text = r.text(save)
        for tag in r.tags():
            aims = saved_aims(text, tag)
            owners = state_owners(text)
            ev.append(f"{Path(save).name} ({save_date(save)}): {tag} aims {len(aims['states'])} states, "
                      f"countries {sorted(aims['countries'])}, only={aims['only']}")
            for sid, val in aims["states"].items():
                if int(val) == 2 and owners.get(sid) == tag:
                    left_taken.append(f"{Path(save).name}: state {sid} marked leave-alone is owned by {tag}")
    if left_taken:
        return Result(ident, title, FAIL, ev + _cap(left_taken, 3))
    return Result(ident, title, MANUAL, ev + ["no left-alone state taken; read the owners of the wanted "
                                              "states after kind 35"])


@clause("#396g", "a conference an LLM country is in logs no world k=peace line")
def _no_world_peace(r: Run, ident: str, title: str) -> Result:
    tags = set(r.tags())
    confs = {(d, f.get("tag"), f.get("other")) for d, f in r.evt(34) if f.get("tag") in tags or
             f.get("other") in tags}
    if not confs:
        return Result(ident, title, NOT_EXERCISED, ["no conference with an LLM country (kind 34)"])
    peace = [(d, f) for d, f in r.llmb("diplo") if f.get("k") == "peace"
             and (f.get("tag") in tags or f.get("other") in tags)]
    bad = [f"{d} k=peace {f.get('tag')}->{f.get('other')}" for d, f in peace
           if any(d == c[0] for c in confs)]
    return Result(ident, title, FAIL if bad else PASS, [f"{len(confs)} conference(s)"] + _cap(bad, 3))


@clause("#446d", "a third country joining a war prints a diplo k=war line")
def _war_pair(r: Run, ident: str, title: str) -> Result:
    if r.game_log is None:
        return Result(ident, title, NOT_EXERCISED, ["no game.log"])
    lines = [(d, f) for d, f in r.llmb("diplo") if f.get("k") == "war"]
    if not lines:
        return Result(ident, title, NOT_EXERCISED, ["0 diplo k=war lines (no war between others "
                                                    "outside the LLM's wars, or the hook did not fire)"])
    return Result(ident, title, PASS, [f"{len(lines)} k=war lines"]
                  + _cap([f"{d} {f.get('tag')}->{f.get('other')}" for d, f in lines], 2))


# --- playset -------------------------------------------------------------------------------------------


@clause("#823", "each responder start is ready (chat open) within the startup target")
def _startup(r: Run, ident: str, title: str) -> Result:
    from . import startup_clock

    starts = [(tag, s) for tag in r.tags() for s in startup_clock.load(r.tag_dir(tag))
              if r.in_span({"ts": s.get("started")}) and isinstance(s.get("ready_s"), (int, float))]
    if not starts:
        return Result(ident, title, NOT_EXERCISED, ["no startup.json with a ready start in this span"])
    lines: list[str] = []
    over = []
    for tag, s in starts:
        line = startup_clock.start_line(tag, s)
        misses = (s.get("cache") or {}).get("misses")
        if misses:
            # the first start after a harness or playset change computes what it caches: shown,
            # not held to the target, which is a restart's with nothing changed
            line += f" (computed {misses} output(s) afresh)"
        elif s["ready_s"] > (s.get("target_s") or startup_clock.TARGET_S):
            over.append(line)
        lines.append(line)
    return Result(ident, title, FAIL if over else PASS, _cap(over if over else lines, n=6))


@clause("#435", "the person's mods load, llm_bridge last")
def _mods(r: Run, ident: str, title: str) -> Result:
    s = r.session()
    mods = s.get("mods") or []
    if s.get("vanilla") or not mods:
        return Result(ident, title, NOT_EXERCISED, ["session ran --vanilla or with no mod"])
    ev = [f"session mods: {', '.join(str(m) for m in mods)[:200]}; playset hash {s.get('playset_hash')}"]
    if r.dlc_load is None:
        return Result(ident, title, MANUAL, ev + ["give --dlc-load to check the order"])
    try:
        order = json.loads(Path(r.dlc_load).read_text(encoding="utf-8")).get("enabled_mods") or []
    except (OSError, ValueError) as exc:
        return Result(ident, title, FAIL, ev + [f"dlc_load.json unreadable: {exc}"])
    last = str(order[-1]) if order else ""
    ev.append(f"dlc_load.json enabled_mods: {order}"[:220])
    if not (len(order) > 1 and "llm_bridge" in last.lower()):
        return Result(ident, title, FAIL, ev + ["llm_bridge is not last after the person's mods"])
    # The mods scenario presses a decision only the mod defines: its ack shows the mod's content
    # reached the game's mailbox guard (ok=1 taken, ok=2 refused by its guard).
    press = [d for t in r.tags() for d in r.rows(t, POSTS_LOG) if _named(d) == "press"]
    if not press:
        return Result(ident, title, PASS, ev + [f"no press order in {POSTS_LOG}: graded on the load order "
                                                "alone (the mod-only press was not posted)"])
    acked = [d for d in press if d.get("ok")]
    return Result(ident, title, PASS if acked else FAIL,
                  ev + [f"{len(press)} press post(s) of a mod-only decision, {len(acked)} acked"]
                  + _cap([str(d.get("result"))[:120] for d in press], 2))


# --- orders whose effect a save shows (the grader lists them; a person reads the saves) -------------


def _deliveries(r: Run, names: tuple[str, ...]) -> list[tuple[str, dict]]:
    return [(t, d) for t in r.tags() for d in r.orders(t) if _named(d) in names]


def _order_clause(ident: str, title: str, order: str, effect: str) -> None:
    names = tuple(order.split(","))

    def check(r: Run, ident: str, title: str) -> Result:
        rows = _deliveries(r, names)
        if not rows:
            return Result(ident, title, NOT_EXERCISED,
                          [f"no {' or '.join(names)} order in deliver.jsonl or {POSTS_LOG}"])
        live = [d for _t, d in rows if d.get("channel") == "live" and d.get("ok")]
        args = [json.dumps(_args(d))[:90] for _t, d in rows if d.get("ok")]
        return Result(ident, title, MANUAL,
                      [f"{len(rows)} {' / '.join(names)} orders, {len(live)} live and acked; "
                       f"effect to read: {effect}"] + _cap(args, 3))

    clause(ident, title)(check)


_order_clause("#547d", "prefer_special_project: the project starts next", "prefer_special_project",
              "the country's program_status pool shows start=yes for the project")
_order_clause("#554", "prefer_prototype_option: the option is taken", "prefer_prototype_option",
              "the project's history has option=<token>")
_order_clause("#439", "set_focus_path: the AI's next focus is on the path", "set_focus_path",
              "decisions.jsonl 'started' rows and the save's focus.current (run with historical=0)")
_order_clause("#418", "diplomacy_steer improve_relation reaches the target", "diplomacy_steer",
              "<TARGET>.diplomacy.active_relations.<ME>.opinion modifier=improve_relation after the post")
_order_clause("#415", "attach_mio_policy: the policy is attached once political power allows",
              "attach_mio_policy",
              "the MIO block's policy=<id> once political power >= cost")
_order_clause("#416", "set_occupation_law: the default law changes", "set_occupation_law",
              "occupation_status default_law and fewer state overrides")
_order_clause("#420", "set_faction_rule / add_faction_goal take effect", "add_faction_goal,set_faction_rule",
              "goal_status.goals holds the goal next save")
_order_clause("#413", "spy_operation: an operation starts against the target", "spy_operation",
              "an operation against the target in the country's operations")


@clause("#530", "front_intent: the intents go by the route named, and the divisions arrive")
def _intents(r: Run, ident: str, title: str) -> Result:
    rows = [(t, d) for t in r.tags() for d in r.rows(t, "micro_decisions.jsonl") if d.get("what") == "intent"]
    if not rows:
        return Result(ident, title, NOT_EXERCISED, ["no front intent in micro_decisions.jsonl"])
    routes: dict[str, int] = {}
    for _t, d in rows:
        routes[f"{d.get('route')} ({d.get('route_why', '')[:50]})"] = routes.get(
            f"{d.get('route')} ({d.get('route_why', '')[:50]})", 0) + 1
    ev = [f"{len(rows)} intents; routes: " + "; ".join(f"{k} x{v}" for k, v in routes.items())]
    ev += _cap([f"{d.get('words')}" for _t, d in rows], 3)
    ev.append("arrivals: the front-intent evaluator over saves at about 1 and 14 game days (#540)")
    return Result(ident, title, MANUAL, ev)


# --- what only a person can judge -----------------------------------------------------------------------


def _manual(ident: str, title: str, what: str) -> None:
    clause(ident, title)(lambda r, i, t: Result(i, t, MANUAL, [what]))


_manual("#517d", "mpf_k matches the top bar within 1% on three dates",
        "screenshots of the top bar on three dates against the state line's mpf_k; prefer a seat whose "
        "pool differs from its free figure")
_manual("#516c", "an order naming a state since lost is flagged in `tool plan`",
        "run `tool plan` after a state an order names is lost")
_manual("#447h", "opinions, tension, trains, weather, aces and railway guns match the screens",
        "compare the views with the game's screens from a seat on the LLM's country")
_manual("#448g", "armies, training, officers and tech views match the panels",
        "compare the views with the game's panels from a seat on the LLM's country")


# --- live probes -----------------------------------------------------------------------------------------


@clause("probes", "tests/live probes run on the game passed")
def _probes(r: Run, ident: str, title: str) -> Result:
    if not r.probe_pytest and not r.probe_results:
        return Result(ident, title, NOT_EXERCISED, ["no probe output given (--probe-pytest/--probe-results)"])
    ev, failed = [], False
    for path in r.probe_pytest:
        text = r.text(path)
        tail = [s for s in text.splitlines() if re.search(r"\d+ (passed|failed)", s)]
        summary = tail[-1].strip("= ") if tail else "no summary line"
        bad = re.search(r"(\d+) failed", summary)
        failed |= bool(bad and int(bad[1]))
        ev.append(f"{Path(path).name}: {summary}")
    for path in r.probe_results:
        oks: dict[str, int] = {}
        for row in read_jsonl(path):
            m = re.search(r"op=(\d+).*?ok=(\d)", str(row.get("result", "")))
            if m:
                oks[f"op {m[1]} ok={m[2]}"] = oks.get(f"op {m[1]} ok={m[2]}", 0) + 1
        ev.append(f"{Path(path).parent.name}/{Path(path).name}: "
                  + (", ".join(f"{k} x{v}" for k, v in sorted(oks.items())) or "no acks"))
    return Result(ident, title, FAIL if failed else (PASS if r.probe_pytest else INFO), ev)


# --- saves -------------------------------------------------------------------------------------------


STATE_BLOCK = re.compile(r"\n\t(\d+)=\{")
STATE_OWNER = re.compile(r'\n\t\towner="([A-Z][A-Z0-9]{2})"')


def state_owners(text: str) -> dict[str, str]:
    """State id -> owner tag, from a text save's ``states`` section."""
    start = re.search(r"(?m)^states=\{", text)
    if not start:
        return {}
    end = re.compile(r"(?m)^[a-z_]+=").search(text, start.end())
    stop = end.start() if end else len(text)
    out: dict[str, str] = {}
    blocks = [(m.start(), m.group(1)) for m in STATE_BLOCK.finditer(text, start.end(), stop)]
    for i, (pos, sid) in enumerate(blocks):
        nxt = blocks[i + 1][0] if i + 1 < len(blocks) else stop
        m = STATE_OWNER.search(text, pos, nxt)
        if m:
            out[sid] = m.group(1)
    return out


# --- the grade --------------------------------------------------------------------------------------


def grade(run: Run, only: Iterable[str] | None = None) -> list[Result]:
    wanted = {o.strip() for o in only} if only else None
    out = []
    for ident, title, check in CHECKS:
        if wanted and ident not in wanted and not any(ident.startswith(w) for w in wanted):
            continue
        try:
            out.append(check(run))
        except Exception as exc:  # noqa: BLE001 - one broken check must not hide the others
            out.append(Result(ident, title, FAIL, [f"the check itself failed: {type(exc).__name__}: {exc}"]))
    return out


def render_text(results: list[Result]) -> str:
    lines = []
    for r in results:
        lines.append(f"{r.verdict.upper():14} {r.clause:7} {r.title}")
        lines += [f"{'':23}{e}" for e in r.evidence]
    counts = {v: sum(1 for r in results if r.verdict == v) for v in VERDICTS}
    lines.append("")
    lines.append("  ".join(f"{v}: {n}" for v, n in counts.items()))
    return "\n".join(lines)


def render_md(results: list[Result], heading: str | None = None) -> str:
    out = [f"## {heading}", ""] if heading else []
    out += ["| clause | verdict | what | evidence |", "|---|---|---|---|"]
    for r in results:
        ev = "<br>".join(e.replace("|", "\\|") for e in r.evidence)
        out.append(f"| {r.clause} | {r.verdict} | {r.title.replace('|', '/')} | {ev} |")
    return "\n".join(out) + "\n"


def as_json(results: list[Result]) -> list[dict]:
    return [{"clause": r.clause, "title": r.title, "verdict": r.verdict, "evidence": r.evidence}
            for r in results]
