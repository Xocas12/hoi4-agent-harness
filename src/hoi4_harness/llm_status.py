"""Is the LLM behind a country online (#1271)?

V1-B (12-28): the account hit its weekly limit at 04:35. Every plan, chat and speak turn of the
four LLM countries failed from then on with "You've hit your weekly limit · resets 12am
(Europe/Paris) · out of usage credits", the game ran on at speed 5 for a game year and a half with
nobody deciding, nobody was told, and the soak report said "LLM online: yes".

:func:`classify` reads a failed reply's error: a usage limit and a failed login are the LLM
offline at once; any other error only after OUTAGE_FAILS failed turns in a row over OUTAGE_S (one
failed turn is a failed turn). :func:`reset_at` reads when a limit says it resets.

:class:`Health` is one country's state. ``gate()`` comes before every model call: while offline it
refuses the call, except a probe every PROBE_S (or at the reset time, or at once when another
country of the session is back), so an outage is not a loop of failing calls. ``result(reply)``
comes after it. Every country of a session shares :data:`STATUS_FILE` in the session folder: the
person is told once, in the chat box's alert strip, which countries are offline, why and when
they should be back, and once again when they are; the soak runner reads it too (soak.py)."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

LIMIT, LOGIN, OUTAGE = "limit", "login", "outage"
KINDS = (LIMIT, LOGIN, OUTAGE)
#: The file every country of a session writes its state to (the matchup folder).
STATUS_FILE = "llm_status.json"
#: Failed turns in a row, over at least OUTAGE_S, that make another error the LLM offline.
OUTAGE_FAILS = 3
OUTAGE_S = 600.0
#: Seconds between probes while offline, in turn; the last one repeats.
PROBE_S = (300.0, 600.0, 1200.0, 1800.0, 3600.0)
#: A probe this long after a known reset time (the limit's clock and ours differ a little).
AFTER_RESET_S = 120.0
#: A hold of the game while offline lasts until the reset plus RESET_MARGIN_S, at most
#: HOLD_MAX_S; HOLD_S when no reset time is known. Its own watchdog then lets the game go.
RESET_MARGIN_S = 1800.0
HOLD_S = 86400.0
HOLD_MAX_S = 8 * 86400.0
#: The words a person reads, per kind.
WHY = {LIMIT: "the Claude account hit its usage limit",
       LOGIN: "the Claude login failed (sign in again with `claude` in a terminal)",
       OUTAGE: "the model has not answered for several turns in a row"}

_LIMIT = re.compile(r"hit your (?:[\w-]+ )?limit|usage limit|out of (?:usage )?credits|"
                    r"credit balance is too low|rate_limit_error|limit reached", re.I)
_LOGIN = re.compile(r"not logged in|run /login|invalid api key|authentication_error|"
                    r"oauth token (?:has )?expired|invalid bearer token|401 unauthori[sz]ed",
                    re.I)
_RESET = re.compile(r"resets?\s+(?:at\s+)?(?:(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2}),?\s+"
                    r"(?:at\s+)?)?(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>am|pm)\b"
                    r"(?:\s*\((?P<tz>[^)]+)\))?", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def classify(text) -> str | None:
    """LIMIT or LOGIN for an error that is the LLM offline at once; None for any other."""
    text = str(text or "")
    if _LIMIT.search(text):
        return LIMIT
    if _LOGIN.search(text):
        return LOGIN
    return None


def _zone(name: str | None):
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name.strip())
    except Exception:  # noqa: BLE001 - no tz database (a Windows install without tzdata)
        return None


def reset_at(text, now: float | None = None) -> tuple[float | None, str]:
    """When a limit's message says it resets: (epoch seconds or None, its words, e.g.
    ``12am (Europe/Paris)``; "" when it gives none). A time without a date is the next one."""
    m = _RESET.search(str(text or ""))
    if not m:
        return None, ""
    words = m.group(0).split(None, 1)[1].strip() if " " in m.group(0) else ""
    now = time.time() if now is None else now
    zone = _zone(m.group("tz"))
    base = datetime.fromtimestamp(now, zone) if zone is not None else datetime.fromtimestamp(now)
    hour = int(m.group("h")) % 12 + (12 if m.group("ap").lower() == "pm" else 0)
    minute = int(m.group("m") or 0)
    try:
        if m.group("mon"):
            month = _MONTHS.index(m.group("mon").lower()) + 1
            at = base.replace(month=month, day=int(m.group("day")), hour=hour, minute=minute,
                              second=0, microsecond=0)
            if at.timestamp() < now - 86400:
                at = at.replace(year=at.year + 1)
        else:
            at = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if at.timestamp() <= now:
                at += timedelta(days=1)
    except ValueError:
        return None, words
    return at.timestamp(), words


def _failed(reply) -> bool:
    """A turn the model did not answer: an error, or a timeout with no event at all."""
    if getattr(reply, "is_error", False):
        return True
    return bool(getattr(reply, "timed_out", False)) and getattr(reply, "first_event_s", 0) is None


def read(folder: Path) -> dict:
    """The session's status file: ``{"countries": {TAG: {...}}, "announced": {...}, "back": ts}``."""
    try:
        data = json.loads((Path(folder) / STATUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def offline(folder: Path) -> dict[str, dict]:
    """The countries of the session whose LLM is offline now."""
    return {t: c for t, c in (read(folder).get("countries") or {}).items()
            if isinstance(c, dict) and c.get("state") == "offline"}


def mark_unpaused(folder: Path, now: float | None = None) -> None:
    """A person ran the game during this outage: no country holds it again until the outage
    is over (#1271)."""
    from .chat import FileLock

    try:
        with FileLock(Path(folder) / STATUS_FILE):
            data = read(folder)
            data["unpaused"] = round(time.time() if now is None else now, 1)
            tmp = Path(folder) / (STATUS_FILE + ".tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(Path(folder) / STATUS_FILE)
    except (OSError, TimeoutError):
        pass


def unpaused(folder: Path) -> bool:
    """A person has run the game during the outage now going on."""
    return bool(read(folder).get("unpaused"))


def when_back(rows: dict[str, dict]) -> str:
    """When the offline countries should be back, in words."""
    resets = sorted({str(c.get("reset_words") or "") for c in rows.values()} - {""})
    if resets:
        return "the limit resets " + " / ".join(resets)
    return "unknown: it is tried again every few minutes"


class Health:
    """One country's LLM state (see the module). ``pausing``: the game is held while offline
    (said in the notice); ``on_change(state, row)`` is called on each change, outside the lock."""

    def __init__(self, tag: str, folder: Path, *, tags=(), push: Callable[..., object] | None = None,
                 mark: Callable[..., None] | None = None, log: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.time, pausing: bool = False,
                 on_change: Callable[[str, dict], None] | None = None):
        self.tag = tag.upper()
        self.folder = Path(folder)
        self.tags = [t.upper() for t in tags if t] or [self.tag]
        if self.tag not in self.tags:
            self.tags.insert(0, self.tag)
        self._push, self._mark, self._log = push, mark, log or (lambda m: None)
        self.clock, self.pausing, self.on_change = clock, pausing, on_change
        self._lock = threading.Lock()
        self.state = "online"
        self.kind = ""
        self.why = ""
        self.since = 0.0
        self.reset: float | None = None
        self.reset_words = ""
        self.fails: list[float] = []
        self.probes = 0
        self.next_probe = 0.0
        self.denied = 0
        #: The last probe's time: a "back" from another country older than this is used up.
        self._probed = 0.0

    @property
    def is_offline(self) -> bool:
        return self.state == "offline"

    # --- before and after a model call ---------------------------------------------------------

    def gate(self) -> str | None:
        """None: make the call. A string: do not; it says why (the LLM is offline and no probe is
        due). A due probe is let through and the next one is scheduled at once, so two turns at
        the same moment make one call."""
        with self._lock:
            if self.state != "offline":
                return None
            now = self.clock()
            if self._due(now):
                self.probes += 1
                self._probed = now                      # one probe for one "back"
                self.next_probe = now + PROBE_S[min(self.probes, len(PROBE_S)) - 1]
                return None
            self.denied += 1
            return (f"LLM offline ({WHY.get(self.kind, self.kind)}); next try in "
                    f"{max(0.0, self.next_probe - now) / 60:.0f} min")

    def _due(self, now: float) -> bool:
        if now >= self.next_probe:
            return True
        # another country of the account answered again: try now, not at the next probe
        back = read(self.folder).get("back")
        return (self.kind in (LIMIT, LOGIN) and isinstance(back, (int, float))
                and back > max(self.since, self._probed))

    def probe_due(self) -> bool:
        """Offline, and a probe may go out now (the tick sends one when no turn does)."""
        with self._lock:
            return self.state == "offline" and self._due(self.clock())

    def hold_s(self) -> float:
        """How long a hold of the game for this outage may last: past the reset, else HOLD_S."""
        if self.reset is not None:
            return min(HOLD_MAX_S, max(PROBE_S[0], self.reset - self.clock()) + RESET_MARGIN_S)
        return HOLD_S

    def result(self, reply) -> None:
        """Record what a call came back with."""
        change = None
        with self._lock:
            now = self.clock()
            if not _failed(reply):
                self.fails = []
                if self.state == "offline":
                    change = self._back(now)
            else:
                text = getattr(reply, "error", "") or getattr(reply, "text", "")
                kind = classify(text)
                if kind is None:
                    self.fails.append(now)
                    if (self.state != "offline" and len(self.fails) >= OUTAGE_FAILS
                            and now - self.fails[0] >= OUTAGE_S):
                        kind = OUTAGE
                if kind is not None and self.state != "offline":
                    change = self._down(now, kind, str(text))
                elif kind is not None:
                    # a probe that failed again: a limit may name a later reset now
                    self.kind = kind
                    if kind == LIMIT:
                        at, words = reset_at(text, now)
                        if at is not None and at > now:
                            self.reset, self.reset_words = at, words
                            self.next_probe = max(self.next_probe, at + AFTER_RESET_S)
        if change is not None:
            self._announce(*change)

    # --- changes -------------------------------------------------------------------------------

    def _down(self, now: float, kind: str, text: str) -> tuple[str, dict]:
        self.state, self.kind, self.since = "offline", kind, now
        self.why = " ".join(text.split())[:240]
        self.reset, self.reset_words = reset_at(text, now) if kind == LIMIT else (None, "")
        self.probes, self._probed = 0, 0.0
        first = PROBE_S[0]
        if self.reset is not None:
            first = max(first, self.reset + AFTER_RESET_S - now)
        self.next_probe = now + first
        row = {"state": "offline", "kind": kind, "why": self.why, "since": round(now, 1),
               "reset": None if self.reset is None else round(self.reset, 1),
               "reset_words": self.reset_words}
        return "offline", row

    def _back(self, now: float) -> tuple[str, dict]:
        row = {"state": "online", "kind": self.kind, "since": round(self.since, 1),
               "back": round(now, 1), "after_s": round(now - self.since, 1)}
        self.state, self.kind, self.why = "online", "", ""
        self.reset, self.reset_words, self.probes, self.denied = None, "", 0, 0
        return "online", row

    def _announce(self, state: str, row: dict) -> None:
        """Write the shared file, tell the person when the set of offline countries starts or
        ends (once each), mark the timeline, then ``on_change``."""
        notice = None
        try:
            from .chat import FileLock

            with FileLock(self.folder / STATUS_FILE):
                data = read(self.folder)
                countries = data.setdefault("countries", {})
                countries[self.tag] = row
                down = {t: c for t, c in countries.items()
                        if isinstance(c, dict) and c.get("state") == "offline"}
                announced = data.get("announced")
                if state == "offline" and not announced:
                    notice = self._down_text(down, row)
                    data["announced"] = {"at": row["since"], "kind": row["kind"]}
                elif state == "online":
                    data["back"] = row["back"]
                    if not down:
                        data["unpaused"] = None             # the next outage may hold again
                    if announced and not down:
                        notice = self._back_text(row)
                        data["announced"] = None
                self.folder.mkdir(parents=True, exist_ok=True)
                tmp = self.folder / (STATUS_FILE + ".tmp")
                tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
                tmp.replace(self.folder / STATUS_FILE)
        except (OSError, TimeoutError) as exc:
            self._log(f"llm status {self.tag}: {type(exc).__name__}: {exc}")
        self._log(f"llm status {self.tag}: {state}: {row.get('kind')} "
                  f"{row.get('why') or ''}".rstrip())
        if self._mark is not None:
            try:
                self._mark("llm_" + state, **{("outage" if k == "kind" else k): v
                                              for k, v in row.items() if k != "state"})
            except Exception:  # noqa: BLE001 - a mark is a note
                pass
        if notice and self._push is not None:
            try:
                self._push(notice, state)
            except Exception as exc:  # noqa: BLE001 - the notice is a help, never a blocker
                self._log(f"llm status {self.tag}: notice not shown: {exc}")
        if self.on_change is not None:
            self.on_change(state, row)

    def _down_text(self, down: dict[str, dict], row: dict) -> str:
        kind = row["kind"]
        # a limit and a login are the account's: every LLM country of the session is hit
        who = self.tags if kind in (LIMIT, LOGIN) else sorted(down)
        names = ", ".join(who)
        back = when_back({self.tag: row})
        then = ("The game is paused until they answer again, and resumes by itself; you can "
                "unpause it at any time." if self.pausing else
                "The game goes on: these countries follow their last plan and the game's own AI "
                "until the LLM is back.")
        return f"LLM offline for {names}: {WHY.get(kind, kind)}. Expected back: {back}. {then}"

    def _back_text(self, row: dict) -> str:
        minutes = row["after_s"] / 60
        return (f"LLM back online for {', '.join(self.tags)} after {minutes:.0f} min"
                + ("; the game resumes." if self.pausing else "."))
