"""Chat between the person and the LLM countries, and between LLM countries, in single player (#133).

The game has no text input a script can read, so the chat lives beside it: one append-only JSON
lines file every party reads and writes, ``~/.hoi4-harness/chat.jsonl`` unless ``HOI4_CHAT`` or
``--chat`` says otherwise. A record is ``{"id", "ts", "date", "from", "to", "text"}``, plus
``"members"`` on a faction line and ``"cut": true`` on a message that was cut to MAX_CHARS:

* ``from``: ``person`` or a country tag;
* ``to``: ``global`` (everyone reads it), ``person``, a country tag (a private direct line), or
  ``faction:<id>`` (the members of that faction when it was sent).

Who reads what follows multiplayer fog (docs/chat.md): a country reads global lines, its own
direct lines and its factions' lines; the person reads global, what is addressed to the person,
and the faction lines of a faction the person's country is in. Two countries' private lines are
hidden from the person unless ``spectate`` is on (a debug view, the overlay's "Overheard").

The person writes with ``hoi4-harness chat``, the chat window or the overlay. Each LLM country gets
the lines it can see in its brief, is woken by a direct or faction line (``wakes``, chat_policy.py),
and answers through ``ChatChannel.send_many``. Talk is not an action: what a country says binds
nothing, and the game's state is still what counts.

Besides the chat this module keeps three small shared files in the harness home: ``typing.json``
(``Typing``: who is drafting a reply right now), ``factions.json`` (``Factions``: membership from
the latest world picture, for the faction channel) and ``alerts.jsonl`` (``AlertFeed``: the
notification feed the overlay shows). Every write is atomic or under the chat's lock file, so
several responder processes and the overlay can share them.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import lockfile
from .home import home_dir

log = logging.getLogger(__name__)

#: A message longer than this is cut, marked with an ellipsis and logged. Live 12-16 47 of 80
#: LLM messages were exactly 800 characters, cut mid-word with no mark.
MAX_CHARS = 2000
ELLIPSIS = "…"
#: Lines of context the brief shows besides the new ones.
CONTEXT = 2
#: Older messages are cut to this many characters: live 11-29 six messages from 1937 filled
#: 1,800 characters of a 1940 brief.
CONTEXT_CHARS = 200
#: The prefix of a faction channel: ``faction:<id>``.
FACTION = "faction:"
#: A lock older than this is a crashed writer's, and is broken.
LOCK_STALE_SECONDS = 10.0
#: ``game_date.json`` beside the chat file: the game date the responders last read from the log.
#: A line posted with no date (the person's, from the chat command, window or overlay) is stamped
#: with it, so every line carries the game date at sending (#338: the person's lines had none).
GAME_DATE_FILE = "game_date.json"


#: A game.log line's stamp: ``[time][1939.08.16.12]...`` (the game date at the line).
_LOG_STAMP = re.compile(rb"(?m)^\[[^\]\n]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")
#: How much of game.log's end log_date reads: the game writes several lines every in-game day.
LOG_TAIL_BYTES = 256 * 1024


def log_date(path) -> str | None:
    """The game date of the newest stamped line in game.log ``path`` ("1939-08-16"), read from
    the file's end at this moment; None without a file or a stamped line (#350).

    The responder's own date moves on only between its turns, and a chat turn takes 30 to 60
    seconds: on 12-18 a reply was stamped two or more game days before the date at sending."""
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - LOG_TAIL_BYTES))
            data = handle.read()
    except (OSError, TypeError, ValueError):
        return None
    stamps = _LOG_STAMP.findall(data)
    if not stamps:
        return None
    y, m, d = (int(x) for x in stamps[-1])
    return f"{y:04d}-{m:02d}-{d:02d}"


_LOG_HOUR = re.compile(rb"(?m)^\[[^\]\n]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")


def log_hour(path, tail_bytes: int = 16 * 1024) -> str | None:
    """The game hour of the newest stamped line in game.log ``path`` ("1939.09.09.19", the
    game's own stamp), read from the file's end at this moment; None without one (#481: what a
    clock hold's timeline rows are stamped with, since the tick's date is days behind at speed 5)."""
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - tail_bytes))
            data = handle.read()
    except (OSError, TypeError, ValueError):
        return None
    stamps = _LOG_HOUR.findall(data)
    if not stamps:
        return None
    y, m, d, h = (int(x) for x in stamps[-1])
    return f"{y:04d}.{m:02d}.{d:02d}.{h:02d}"


def _day(date) -> int | None:
    """A game date ("1939-08-16", "1939.8.16.12") as a comparable day number, or None."""
    parts = re.findall(r"\d+", str(date or ""))
    if len(parts) < 3:
        return None
    year, month, day = (int(x) for x in parts[:3])
    return year * 400 + month * 32 + day if 1 <= month <= 12 else None


def cut_text(text: str, limit: int = MAX_CHARS) -> str:
    """``text`` cut to at most ``limit`` characters at a boundary a reader expects: the last whole
    sentence when one ends in the last half, else the last whole word plus an ellipsis. Never in
    the middle of a word (12-18: a 2,000-character line ended "...g"). Short text is unchanged."""
    text = text.strip()
    if len(text) <= limit:
        return text
    ends = [m.end() for m in re.finditer(r"[.!?…](?:[\"')\]]*)(?=\s)", text[:limit + 1])]
    if ends and ends[-1] >= limit // 2:
        return text[:ends[-1]].rstrip()
    room = text[:limit - len(ELLIPSIS)]
    space = room.rfind(" ")
    if space >= limit // 2:
        room = room[:space]
    return room.rstrip(" ,;:-–—") + ELLIPSIS


def default_path() -> Path:
    env = os.environ.get("HOI4_CHAT")
    return Path(env) if env else home_dir() / "chat.jsonl"


@dataclass(frozen=True)
class Message:
    id: int
    ts: float
    date: str | None
    frm: str
    to: str
    text: str
    members: tuple[str, ...] = ()
    cut: bool = False
    #: The id of the person's line this one answers (#363): only such a line clears what the
    #: sender owes the person (chat_policy.replies_to_person). None for every other line.
    reply_to: int | None = None
    #: A line the sender started on its own (a speak turn's, a plan job's): never a reply, even
    #: when it goes to the person right after a line of theirs (#363).
    own: bool = False

    def line(self) -> str:
        if self.to == "global":
            where = "to everyone"
        elif self.to.startswith(FACTION):
            where = f"to faction {self.to[len(FACTION):]}"
        else:
            where = f"to {self.to}"
        when = f"{self.date} " if self.date else ""
        return f"[{when}{self.frm} {where}] {self.text}"

    @property
    def is_direct(self) -> bool:
        """A private line between two countries (neither end is the person)."""
        return is_tag(self.to) and self.frm != "person"

    @property
    def is_faction(self) -> bool:
        return self.to.startswith(FACTION)


def is_tag(party: str) -> bool:
    return len(party) == 3 and party.isalnum() and party.upper() == party


def _norm(party: str) -> str:
    party = (party or "").strip()
    low = party.lower()
    if low in ("global", "all", "everyone"):
        return "global"
    if low in ("person", "player", "me", "human"):
        return "person"
    if low.startswith(FACTION):
        ident = party[len(FACTION):].strip()
        return FACTION + ident.lower() if ident else ""
    return party.upper()


def _record(r: dict) -> Message:
    return Message(int(r["id"]), float(r.get("ts", 0)), r.get("date"), str(r["from"]), str(r["to"]),
                   str(r["text"]), tuple(str(t).upper() for t in r.get("members") or ()),
                   bool(r.get("cut")),
                   int(r["reply_to"]) if isinstance(r.get("reply_to"), int) else None,
                   bool(r.get("own")))


class FileLock:
    """A cross-process lock: ``os.open(O_CREAT | O_EXCL)`` on ``<path>.lock``. Works the same on
    Windows and Linux, with no extra package; a lock left by a crashed writer is broken after
    LOCK_STALE_SECONDS."""

    def __init__(self, path: Path, timeout: float = 15.0, clock=time.monotonic):
        self.path = Path(str(path) + ".lock")
        self.timeout = timeout
        self.clock = clock
        self._fd: int | None = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        start = self.clock()
        delay = 0.001
        while True:
            try:
                self._fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                # pid and a nonce: a takeover tells this lock from the stale one it judged (#708)
                os.write(self._fd, f"{os.getpid()} {os.urandom(8).hex()}".encode())
                return self
            except FileExistsError:
                now = time.time()
                judged = lockfile.judge(self.path, LOCK_STALE_SECONDS, now)
                if judged is not None:
                    age = now - judged.mtime_ns / 1e9
                    # Only the file judged stale is removed, in one step: a waiter that judged
                    # the same file a moment later finds it gone, not the next holder's (#708).
                    if lockfile.take_over(self.path, judged):
                        log.warning("chat: broke a stale lock %s (%.0f s old)", self.path, age)
                    else:
                        time.sleep(delay)
                    continue
                if self.clock() - start > self.timeout:
                    raise TimeoutError(f"chat: {self.path} stayed locked for {self.timeout:.0f} s") from None
                time.sleep(delay)
                delay = min(delay * 2, 0.05)
            except PermissionError:
                # Windows: the file is being deleted by the holder right now.
                if self.clock() - start > self.timeout:
                    raise
                time.sleep(delay)

    def __exit__(self, *exc):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        try:
            self.path.unlink()
        except OSError:
            pass
        return False


def _last_id(path: Path) -> int:
    """The id of the file's last whole record, read from its tail (a long chat stays cheap)."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            back = min(size, 65536)
            while True:
                handle.seek(size - back)
                lines = handle.read(back).splitlines()
                for raw in reversed(lines):
                    try:
                        return int(json.loads(raw.decode("utf-8"))["id"])
                    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
                        continue
                if back >= size:
                    return 0
                back = min(size, back * 4)
    except OSError:
        return 0


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Per thread too: the perception thread and a responder thread may write the same file (#368).
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:               # Windows: a reader has it open this instant
            time.sleep(0.01 * (attempt + 1))
    os.replace(tmp, path)


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class PolicyRefusal(ValueError):
    """``ChatLog.post``'s ``check`` refused the line (the reason is the message)."""


class ChatLog:
    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else default_path()
        self.clock = clock
        self._cache = None
        self._date_written: tuple | None = None

    def messages(self) -> list[Message]:
        """Every whole record, oldest first. The parse is cached by the file's size and time, and
        a grown file is read from where the last read stopped: the overlay re-reads every second,
        and a 5,000-line chat took 0.7 s a refresh when parsed whole each time."""
        try:
            st = self.path.stat()
        except OSError:
            self._cache = None
            return []
        cache = self._cache
        if cache and cache[0] == st.st_size and cache[1] == st.st_mtime_ns:
            return list(cache[3]) + list(cache[4])
        start, out = (cache[2], list(cache[3])) if cache and st.st_size >= cache[2] else (0, [])
        try:
            with self.path.open("rb") as handle:
                handle.seek(start)
                data = handle.read()
        except OSError:
            return []
        end = data.rfind(b"\n") + 1
        for raw in data[:end].splitlines():
            message = self._parse(raw)
            if message is not None:
                out.append(message)
        # A last line with no newline yet is shown if whole, and read again next time.
        tail = [m for m in [self._parse(data[end:])] if m is not None] if data[end:].strip() else []
        self._cache = (st.st_size, st.st_mtime_ns, start + end, out, tail)
        return list(out) + tail

    @staticmethod
    def _parse(raw: bytes) -> Message | None:
        try:
            return _record(json.loads(raw.decode("utf-8")))
        except (ValueError, KeyError, TypeError, AttributeError, UnicodeDecodeError):
            return None           # a half-written line: the next read has it whole

    def post(self, frm: str, to: str, text: str, date: str | None = None,
             members=None, check=None, reply_to: int | None = None, own: bool = False) -> Message:
        """Append one message. ``members``: for a ``faction:<id>`` line, the faction's members now
        (from the world picture, or ``Factions``); the sender must be one of them, and only they
        will ever read it (a country that leaves does not read later lines).

        ``check``: ``check(history) -> reason or ""``, run under the chat lock on the history as
        it is at that moment, right before the append; a reason raises ``PolicyRefusal`` and
        nothing is written. Two responders answering each other at the same instant used to both
        pass a check made outside the lock and both post, one line past the pair cap.

        ``reply_to``: the id of the person's line this one answers; ``own``: a line the sender
        started (#363). Both are kept in the record for chat_policy."""
        text = " ".join((text or "").split())
        if not text:
            raise ValueError("an empty message")
        frm, to = _norm(frm), _norm(to)
        cut = False
        if len(text) > MAX_CHARS:
            log.warning("chat: a message from %s to %s was cut from %d characters",
                        frm, to, len(text))
            text, cut = cut_text(text, MAX_CHARS), True
        record_members: tuple[str, ...] = ()
        if to.startswith(FACTION):
            if members is None:
                members = Factions(self.path.parent / "factions.json").members(to)
            record_members = tuple(sorted({str(t).strip().upper() for t in members or () if t}))
            if not record_members:
                raise ValueError(f"{to}: no faction by that id in the latest world picture")
            if frm != "person" and frm not in record_members:
                raise ValueError(f"{frm} is not a member of {to}")
        elif to not in ("global", "person") and not (len(to) == 3 and to.isalnum()):
            raise ValueError(f"{to!r} is not global, person, faction:<id> or a country tag")
        record = {"id": 0, "ts": 0.0, "date": date, "from": frm, "to": to, "text": text}
        if record_members:
            record["members"] = list(record_members)
        if cut:
            record["cut"] = True
        if reply_to is not None:
            record["reply_to"] = int(reply_to)
        elif own:
            record["own"] = True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Read-then-append under one lock: two responders posting at the same moment used to
        # get the same id, and the read markers and the overlay hid one of the two (12-16).
        with FileLock(self.path):
            if check is not None:
                reason = check(self.messages())
                if reason:
                    raise PolicyRefusal(reason)
            record["date"] = self._stamp(frm, date)
            record["id"] = _last_id(self.path) + 1
            record["ts"] = self.clock()
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return _record(record)

    @property
    def game_date_path(self) -> Path:
        return self.path.parent / GAME_DATE_FILE

    def set_game_date(self, date: str | None, game_log=None) -> bool:
        """The game date the responders read from the log now (written when it changes).
        ``game_log``: the game.log it came from; a line posted later is stamped with that log's
        date at the moment of posting (#350), not with the date the responder last wrote here,
        which stands still while a chat turn runs. False when the write failed (a reader held
        the file through every retry), so a caller that writes only on a change can try again."""
        if not date:
            return False
        key = (date, str(game_log) if game_log else None)
        if key == self._date_written:
            return True
        row = {"date": date, "ts": self.clock()}
        if game_log:
            row["log"] = str(game_log)
        try:
            _atomic_write(self.game_date_path, json.dumps(row))
            self._date_written = key
        except OSError:
            return False
        return True

    def game_date(self) -> str | None:
        """The game date now: game.log's newest stamp when the responders named their log, or
        the date they last wrote."""
        row = _read_json(self.game_date_path, {})
        if not isinstance(row, dict):
            return None
        date = row.get("date")
        fresh = log_date(row["log"]) if row.get("log") else None
        return fresh or (str(date) if date else None)

    def _stamp(self, frm: str, date: str | None) -> str | None:
        """The date a line is stamped with (under the chat lock): the sender's game date, or the
        harness's for a line that came with none, and never earlier than the sender's last line.
        On 12-18 a reply was stamped 08-16 after a line sent on 08-22.

        The floor only counts a line dated on or before the harness's game date now: chat.jsonl
        outlives a game (a matchup keeps its file, #329), so a new game, or an earlier save
        reloaded, would otherwise carry the old game's later date onto every line. With no
        harness date known (a session that has not read the log yet) nothing is clamped."""
        now = self.game_date()
        date = date or now
        if _day(now) is None:
            return date
        last = None
        for m in reversed(self.messages()):
            if m.frm == frm and _day(m.date) is not None and _day(m.date) <= _day(now):
                last = m.date
                break
        if last is not None and (_day(date) is None or _day(date) < _day(last)):
            return last
        return date

    def visible_to(self, party: str, spectate: bool = False, person_tags=()) -> list[Message]:
        """What ``party`` reads, under multiplayer fog.

        A country: global lines, its direct lines, the lines of factions it was a member of when
        they were sent, and what it sent itself. The person: global, lines to the person, what
        the person sent, and faction lines of a faction one of ``person_tags`` is in. With
        ``spectate`` (the person only) every line is readable: the debug "Overheard" view."""
        party = _norm(party)
        return [m for m in self.messages() if can_read(m, party, spectate, person_tags)]


def can_read(m: Message, party: str, spectate: bool = False, person_tags=()) -> bool:
    party = _norm(party)
    if m.frm == party or m.to in ("global", party):
        return True
    if party == "person":
        if spectate:
            return True
        if m.is_faction:
            return any(t.upper() in m.members for t in person_tags)
        return False
    return m.is_faction and party in m.members


# --- the results of send_many ----------------------------------------------------------------


@dataclass(frozen=True)
class Sent:
    message: Message

    ok = True


@dataclass(frozen=True)
class Refused:
    to: str
    text: str
    reason: str

    ok = False


class ChatChannel:
    """One LLM country's end of the chat: the brief section, the wake, and sending."""

    def __init__(self, log: ChatLog, tag: str, seen_path: Path | None = None):
        self.log = log
        self.tag = _norm(tag)
        self.seen_path = Path(seen_path) if seen_path else None
        self.seen = self._load_seen()
        #: The newest message the last brief showed: what a woken turn has really seen.
        self.shown: int | None = None
        self._announced: set[int] = set()

    def _load_seen(self) -> int:
        known = self.log.messages()
        last = known[-1].id if known else 0
        if self.seen_path and self.seen_path.exists():
            try:
                seen = int(json.loads(self.seen_path.read_text(encoding="utf-8")).get(self.tag, 0))
            except (OSError, ValueError, AttributeError):
                return 0
            # A mark past the log's last message was counted against another chat file (the
            # shared one before #329): kept, it would skip that many of this file's messages.
            return min(seen, last)
        # A new run starts after what is already there: old talk is context, not news.
        return last

    def _save_seen(self) -> None:
        if self.seen_path:
            _atomic_write(self.seen_path, json.dumps({self.tag: self.seen}))

    def new(self) -> list[Message]:
        return [m for m in self.log.visible_to(self.tag) if m.id > self.seen and m.frm != self.tag]

    def wakes(self, tag: str | None = None, policy=None) -> list[Message]:
        """The new lines that should wake ``tag`` (this channel's country by default): direct and
        faction lines, not global ones (but the person's, when ``policy`` knows ``tag`` is one
        of the session's LLM countries), and not an LLM's bare acknowledgement (chat_policy). The
        person's direct lines always wake."""
        from . import chat_policy

        tag = _norm(tag) if tag else self.tag
        check = policy.wakes if policy is not None else chat_policy.wakes
        return [m for m in self.new() if check(m, tag)]

    def wake_reason(self) -> str | None:
        """A new line addressed to this country (direct) wakes it; global talk waits for a turn."""
        direct = [m for m in self.new() if m.to == self.tag]
        if not direct:
            return None
        who = ", ".join(sorted({m.frm for m in direct}))
        return f"a message from {who}"

    def waiting(self) -> bool:
        """For the clock wait: True once for each direct message that arrived while the game
        ran, so the wait ends and the next turn wakes the model for it."""
        fresh = {m.id for m in self.new() if m.to == self.tag} - self._announced
        if not fresh:
            return False
        self._announced |= fresh
        return True

    def mark_seen(self) -> None:
        """After a woken turn: what its brief showed is seen. A message that arrived while the
        model was thinking was not in that brief and stays new (it wakes the next turn)."""
        if self.shown is not None:
            upto = self.shown
        else:
            known = self.log.visible_to(self.tag)
            upto = known[-1].id if known else None
        if upto is not None and upto > self.seen:
            self.seen = upto
            self._save_seen()

    def brief_lines(self, state=None) -> list[str]:
        visible = self.log.visible_to(self.tag)
        if not visible:
            self.shown = self.seen
            return []
        self.shown = visible[-1].id
        fresh = [m for m in visible if m.id > self.seen and m.frm != self.tag]
        older = [m for m in visible if m not in fresh][-CONTEXT:]
        lines = ["Messages (reply with send_message to=person|global|<TAG>|faction:<id>; at most "
                 f"{MAX_CHARS} characters; talk binds nothing, acts do):"]
        lines += ["  " + (m.line() if len(m.line()) <= CONTEXT_CHARS
                          else m.line()[:CONTEXT_CHARS - 3] + "...") for m in older]
        lines += ["  NEW " + m.line() for m in fresh]
        return lines

    def send(self, to: str, text: str, date: str | None = None, members=None, check=None,
             reply_to: int | None = None, own: bool = False) -> Message:
        # Sending reads nothing: ``seen`` stays where it was. Moving it to the new line's id
        # marked a line another country posted a moment before as read, unanswered; with two
        # LLM countries speaking first that is the common case, not a race (#323). The
        # country's own lines never wake it anyway (``new`` leaves them out).
        return self.log.post(self.tag, to, text, date, members, check=check, reply_to=reply_to,
                             own=own)

    def send_many(self, sender: str | None, messages, policy=None, date: str | None = None,
                  factions: dict[str, list[str]] | None = None,
                  replies: dict[str, int | None] | None = None) -> list[Sent | Refused]:
        """Send a model's ``messages`` (``[{"to", "text"}]``) one by one, each checked by
        ``policy`` (chat_policy.Policy) first. A refusal is returned in place of the message,
        not raised, so the caller can tell the model in the same loop. ``factions`` maps a
        ``faction:<id>`` to its members now; without it ``factions.json`` is read.

        ``replies`` (#363): the parties this turn answers, each with the id of their line it
        answers (None: not known). A line to one of them is recorded as a reply; with
        ``replies`` given, a line to anyone else is recorded as the sender's own. None (the
        default): neither is recorded, as before."""
        sender = _norm(sender) if sender else self.tag
        if sender != self.tag:
            raise ValueError(f"this channel is {self.tag}'s, not {sender}'s")
        out: list[Sent | Refused] = []
        for item in messages or []:
            if not isinstance(item, dict):
                out.append(Refused("", str(item), "not a {to, text} object"))
                continue
            to, text = _norm(str(item.get("to") or "")), " ".join(str(item.get("text") or "").split())
            if not to or not text:
                out.append(Refused(to, text, "a message needs both to and text"))
                continue
            if to == self.tag:
                out.append(Refused(to, text, "a country cannot write to itself"))
                continue
            reply_to, own = None, False
            if replies is not None:
                answered = {_norm(str(p)): i for p, i in replies.items()}
                if to in answered:
                    reply_to = answered[to]
                    if reply_to is None:
                        # a reply to a party whose line has no known id: still not "own"
                        reply_to = 0
                else:
                    own = True
            check = None
            if policy is not None:
                # Checked under the chat lock, on the history at the moment of the append.
                def check(history, to=to, text=text, own=own):
                    return policy.check(sender, to, text, date, history=history, own=own)[1]
            members = (factions or {}).get(to) if to.startswith(FACTION) else None
            try:
                out.append(Sent(self.send(to, text, date, members, check=check, reply_to=reply_to,
                                          own=own)))
            except PolicyRefusal as exc:          # the policy logged it already
                out.append(Refused(to, text, str(exc)))
            except ValueError as exc:
                out.append(Refused(to, text, str(exc)))
                if policy is not None and hasattr(policy, "log_refusal"):
                    policy.log_refusal(sender, to, text, date, str(exc))
        return out


# --- typing -------------------------------------------------------------------------------------


class Typing:
    """``~/.hoi4-harness/typing.json``: ``{TAG: {"tag", "to", "since"}}`` while a responder's call
    runs. The overlay reads it for "SOV is typing..."; the gap between ``since`` and the reply's
    ``ts`` is the reply latency the person feels. A row older than STALE_SECONDS is a crashed
    responder's and is ignored."""

    STALE_SECONDS = 600.0

    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else home_dir() / "typing.json"
        self.clock = clock

    def _rows(self) -> dict[str, dict]:
        data = _read_json(self.path, {})
        return data if isinstance(data, dict) else {}

    def set(self, tag: str, to: str) -> None:
        tag = _norm(tag)
        with FileLock(self.path):
            rows = self._rows()
            rows[tag] = {"tag": tag, "to": _norm(to), "since": self.clock()}
            _atomic_write(self.path, json.dumps(rows))

    def clear(self, tag: str | None = None) -> None:
        """Clear one country's row, or every row (teardown)."""
        with FileLock(self.path):
            rows = {} if tag is None else {k: v for k, v in self._rows().items() if k != _norm(tag)}
            _atomic_write(self.path, json.dumps(rows))

    def now(self) -> list[dict]:
        cutoff = self.clock() - self.STALE_SECONDS
        return [r for r in self._rows().values()
                if isinstance(r, dict) and float(r.get("since", 0)) >= cutoff]

    def typing(self, to: str | None = None) -> list[dict]:
        """Who is typing (to ``to``, when given)."""
        rows = self.now()
        return rows if to is None else [r for r in rows if r.get("to") == _norm(to)]


# --- factions -----------------------------------------------------------------------------------


_FACTION_BLOCK = re.compile(rb"^faction=\{\r?\n(.*?)^\}", re.M | re.S)
_FACTION_FIELD = re.compile(rb'^\t(name|template|ideology)="?([^"\r\n]*)"?\r?$', re.M)
_FACTION_MEMBERS = re.compile(rb"^\tmembers=\{([^}]*)\}", re.M)


def save_factions(data: bytes) -> dict[str, dict]:
    """The factions of a text save, as :meth:`Factions.write` takes them (``{id: {"name",
    "members"}}``, the ids baked.GameSight writes): a scan of the save's top-level ``faction``
    blocks, seconds faster than a full read. A block's name is its ``name``, else its
    ``template`` without ``faction_template_`` (as world_public names it)."""
    out: dict[str, dict] = {}
    for block in _FACTION_BLOCK.finditer(data or b""):
        body = block.group(1)
        fields = {m.group(1).decode(): m.group(2).decode("utf-8", "replace")
                  for m in _FACTION_FIELD.finditer(body)}
        members = _FACTION_MEMBERS.search(body)
        tags = re.findall(r'"?([A-Z][A-Z0-9]{2})"?', members.group(1).decode("latin-1")) \
            if members else []
        if not tags:
            continue
        name = (fields.get("name") or fields.get("template") or "faction")
        name = name.replace("faction_template_", "").replace("_", " ")
        ident = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "faction"
        out[ident] = {"name": name, "members": tags}
    return out


class Factions:
    """``~/.hoi4-harness/factions.json``: ``{"faction:<id>": {"name", "members": [TAG...]}}``
    from the latest world picture. The responder writes it on each new save (Track 3); the chat
    reads it to stamp a faction line with its members, and the overlay to show a "Faction"
    channel when the person's country is in one."""

    def __init__(self, path: Path | None = None, since: float | None = None):
        self.path = Path(path) if path else home_dir() / "factions.json"
        #: A file last written before this (epoch seconds) is another game's and is not read
        #: (#376: rehearsal 2's 1940 Axis was GER's faction in a 1939 game). None: the running
        #: campaign's start (world.CAMPAIGN) when this process has one, else no check.
        self.since = since

    def _since(self) -> float | None:
        if self.since is not None:
            return self.since
        import sys

        world = sys.modules.get(__package__ + ".world")
        campaign = getattr(world, "CAMPAIGN", None)
        return getattr(campaign, "started", None)

    def write(self, factions: dict) -> None:
        """``factions``: ``{id_or_channel: {"name": str, "members": [tags]}}`` or
        ``{id: [tags]}``; ids are normalised to ``faction:<id>``."""
        out = {}
        for key, value in (factions or {}).items():
            channel = _norm(key if str(key).lower().startswith(FACTION) else FACTION + str(key))
            if isinstance(value, dict):
                name, members = str(value.get("name") or key), value.get("members") or []
            else:
                name, members = str(key), value or []
            out[channel] = {"name": name, "members": sorted({str(t).upper() for t in members})}
        _atomic_write(self.path, json.dumps(out, indent=1))

    def all(self) -> dict[str, dict]:
        since = self._since()
        if since is not None:
            try:
                if self.path.stat().st_mtime < since:
                    return {}
            except OSError:
                return {}
        data = _read_json(self.path, {})
        return data if isinstance(data, dict) else {}

    def members(self, channel: str) -> list[str]:
        row = self.all().get(_norm(channel)) or {}
        return list(row.get("members") or []) if isinstance(row, dict) else []

    def of(self, tag: str) -> list[str]:
        """The faction channels ``tag`` is in."""
        tag = tag.upper()
        return sorted(c for c, row in self.all().items()
                      if isinstance(row, dict) and tag in (row.get("members") or []))

    def name(self, channel: str) -> str:
        row = self.all().get(_norm(channel)) or {}
        return str(row.get("name") or channel[len(FACTION):]) if isinstance(row, dict) else channel


# --- the alerts feed ----------------------------------------------------------------------------

#: Kinds of alert and what they are about. Free text is allowed; these get an icon.
ALERT_KINDS = {
    "war": "war declared or ended",
    "front": "a state lost or gained, a front moving",
    "order": "an order accepted, acknowledged or refused",
    "plan": "a plan revised (spectate)",
    "say": "a say rule fired in the game",
    "stale": "a data source is stale (the tree, the log)",
    "channel": "the live channel's state (spectate)",
    "info": "anything else",
}
SEVERITIES = ("info", "warn", "urgent")


@dataclass(frozen=True)
class Alert:
    id: int
    ts: float
    date: str | None
    tag: str
    kind: str
    severity: str
    text: str
    audience: str = "person"        # "person": the person may see it; "spectate": debug only
    key: str = ""
    extra: dict = field(default_factory=dict, compare=False)


class AlertFeed:
    """``~/.hoi4-harness/alerts.jsonl``: the notification feed the overlay shows above the chat.

    Track 3 (the responders) feeds it: ``AlertFeed().push(tag, kind, text, ...)`` on a war line, a
    state changing hands, an order's ack or refusal, a stale tree. Each alert has an ``audience``:
    ``person`` for what the person's own game would show them anyway (a war on them, their state
    lost), ``spectate`` for what only a debugging spectator may see (another country's plan,
    orders and refusals); the overlay drops ``spectate`` alerts unless spectating, so the feed
    never breaks the fog. ``key`` deduplicates: an alert with the key of one pushed in the last
    DEDUP_SECONDS is not written again."""

    DEDUP_SECONDS = 600.0
    MAX_TEXT = 300

    def __init__(self, path: Path | None = None, clock=time.time):
        self.path = Path(path) if path else home_dir() / "alerts.jsonl"
        self.clock = clock

    def alerts(self) -> list[Alert]:
        try:
            raw = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in raw:
            try:
                r = json.loads(line)
                out.append(Alert(int(r["id"]), float(r["ts"]), r.get("date"), str(r["tag"]),
                                 str(r["kind"]), str(r["severity"]), str(r["text"]),
                                 str(r.get("audience") or "person"), str(r.get("key") or ""),
                                 dict(r.get("extra") or {})))
            except (ValueError, KeyError, TypeError):
                continue
        return out

    def push(self, tag: str, kind: str, text: str, severity: str = "info", date: str | None = None,
             audience: str = "person", key: str = "", extra: dict | None = None) -> Alert | None:
        """Add one alert. Returns it, or None when ``key`` was pushed within DEDUP_SECONDS."""
        if severity not in SEVERITIES:
            raise ValueError(f"severity {severity!r} is not one of {SEVERITIES}")
        if audience not in ("person", "spectate"):
            raise ValueError(f"audience {audience!r} is not person or spectate")
        text = " ".join((text or "").split())[:self.MAX_TEXT]
        if not text:
            raise ValueError("an empty alert")
        with FileLock(self.path):
            now = self.clock()
            if key and any(a.key == key and now - a.ts < self.DEDUP_SECONDS for a in self.alerts()):
                return None
            record = {"id": _last_id(self.path) + 1, "ts": now, "date": date,
                      "tag": _norm(tag) if tag else "", "kind": kind, "severity": severity,
                      "text": text, "audience": audience, "key": key, "extra": extra or {}}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return Alert(record["id"], now, date, record["tag"], kind, severity, text, audience, key,
                     record["extra"])

    def visible(self, spectate: bool = False) -> list[Alert]:
        return [a for a in self.alerts() if a.audience == "person" or spectate]
