"""The rules that keep LLM countries from looping or spamming the chat (docs/chat.md).

One rule set for every sender: the baked responders, the rival runs and the windows. Every count
is derived from the chat file itself (and the acts file beside it), so the policy survives a
restart of any process and two responders agree on it without talking.

* **The window.** Both counters below count the lines of a sliding window: a line still counts
  while it is under WINDOW_SECONDS of wall time old OR under WINDOW_DAYS game days old, so it drops
  out only when both have passed. A game day runs about 20 s of real time and one LLM reply takes
  100 s or more, so a window that reset on every new game day reset between every two replies and
  never stopped a loop (12-16 review). Dated and undated lines share the one window. The credits
  use a shorter wall-clock part, CREDIT_WINDOW_SECONDS: at speed 5 fifteen real minutes are months
  of game time, and two own lines kept a country silent through the war on the person's country
  and its capitulation (rehearsal 3, 12-18). The pair cap, which is what stops two LLMs looping,
  keeps the long one.
* **Pair cap.** At most PAIR_CAP LLM-to-LLM lines between two countries (either direction) in the
  window and since the last act either of them recorded (``record_act``: an order delivered, a
  plan revised). Two LLMs that only talk stop after three lines; time or a deed opens the floor.
* **Credits.** At most DAILY_CREDITS lines per country in the window (``reserved``: a speak
  turn on a key event about the person's country skips this check once). A reply to the person is
  exempt (a country always answers the human): a line to the person while the person has a line
  to that country it has not answered yet. An unprompted line to the person counts, and it does
  not answer for the reply (#363): a line the chat log marks ``own`` (a speak turn's, a plan
  job's) never clears what the country owes the person. On 12-18 a plan job's line went out
  right after the person's question, was taken for the answer, and the real answer was refused
  with the daily limit.
* **Repeats.** A line nearly identical (ratio above REPEAT_RATIO, normalised text) to the
  sender's previous line to the same recipient is refused.
* **Wakes.** Global lines wake nobody; direct and faction lines do, except an LLM's bare
  acknowledgement (under ACK_CHARS characters, "Agreed.", "Noted, thanks"). The person's lines
  always wake. One exception for global: the person's line to everyone is a line to each of the
  session's LLM countries (``llm_tags``; #627). It wakes them, and each one's answer, to the
  person or to everyone, is a reply like any other (exempt from credits), but only for lines
  written after the responder started: the chat file is reused across games of the same matchup.
  In the 12-18 rehearsal a person line to Everyone got no answer at all.
* Every refusal goes to ``<run_dir>/chat_refused.jsonl`` with its reason, so a quiet LLM can be
  told apart from a muted one.

The person is never limited: ``check`` is for LLM senders; a ``person`` sender is always allowed.
"""

from __future__ import annotations

import json
import re
import time
from difflib import SequenceMatcher
from pathlib import Path

from .chat import FACTION, ChatLog, FileLock, Message, _norm, is_tag

PAIR_CAP = 3
DAILY_CREDITS = 2
REPEAT_RATIO = 0.9
ACK_CHARS = 40
WINDOW_DAYS = 1
WINDOW_SECONDS = 900.0
#: The wall-clock part of the credits' window (the game-day part is WINDOW_DAYS).
CREDIT_WINDOW_SECONDS = 120.0
REFUSED_FILE = "chat_refused.jsonl"
ACTS_FILE = "chat_acts.jsonl"

_ACK = re.compile(
    r"^(?:(?:ok(?:ay)?|agreed|noted|understood|acknowledged|very well|fine|good|great|sure|yes|"
    r"indeed|of course|thanks|thank you|received|copy that|likewise|same here|we agree|"
    r"i agree|so be it|until then|we shall see|as you say|done|deal|confirmed)[\s,.!;:-]*)+"
    r"(?:\w+[\s,.!]*)?$", re.I)


def is_ack(text: str) -> bool:
    """A short line that only acknowledges: it should not wake the other side."""
    text = " ".join((text or "").split())
    return len(text) < ACK_CHARS and bool(_ACK.match(text))


def plays(tag: str, llm_tags) -> bool:
    """Whether ``tag`` is one of the session's LLM countries (``llm_tags``: every LLM country of
    the session, None when not known, which counts for none)."""
    return _norm(tag) in {_norm(t) for t in llm_tags or () if t}


def wakes(message: Message, tag: str, llm_tags=None) -> bool:
    """Whether ``message`` should wake country ``tag``. ``llm_tags``: the session's LLM
    countries; the person's global lines wake each of them."""
    tag = _norm(tag)
    if message.frm == tag:
        return False
    if message.to == "global":
        return message.frm == "person" and plays(tag, llm_tags)
    if message.to != tag and not (message.to.startswith(FACTION) and tag in message.members):
        return False
    if message.frm == "person":
        return True
    return not is_ack(message.text)


def asked_by_person(message: Message, sender: str, llm_tags=None) -> bool:
    """Whether ``message`` is the person asking ``sender`` something: a direct line, a faction
    line ``sender`` is in, or (``sender`` one of the session's LLM countries) a line to
    everyone."""
    return message.frm == "person" and (
        message.to == sender or (message.to.startswith(FACTION) and sender in message.members)
        or (message.to == "global" and plays(sender, llm_tags)))


def _normal(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", " ".join((text or "").lower().split()))


_MONTH_START = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)    # HOI4 has no leap years


def _game_day(date) -> int | None:
    """A game date ("1941.06.01", "1941.6.1.12", "1941-06-01") as a day number, or None."""
    parts = re.findall(r"\d+", str(date or ""))
    if len(parts) < 3:
        return None
    year, month, day = (int(x) for x in parts[:3])
    if not 1 <= month <= 12:
        return None
    return year * 365 + _MONTH_START[month - 1] + day


class Policy:
    """``Policy(run_dir).check(sender, to, text, game_date) -> (ok, reason)``.

    ``log``: the chat (default the shared one); ``run_dir``: where refusals are logged (None: not
    logged). Acts go to ``chat_acts.jsonl`` beside the chat file, shared by every responder."""

    def __init__(self, run_dir: Path | str | None, log: ChatLog | None = None, clock=time.time,
                 pair_cap: int = PAIR_CAP, daily_credits: int = DAILY_CREDITS,
                 window_days: int = WINDOW_DAYS, window_seconds: float = WINDOW_SECONDS,
                 llm_tags=None, credit_window_seconds: float = CREDIT_WINDOW_SECONDS):
        self.run_dir = Path(run_dir) if run_dir else None
        self.log = log or ChatLog()
        self.clock = clock
        self.pair_cap = pair_cap
        self.daily_credits = daily_credits
        self.window_days = window_days
        self.window_seconds = window_seconds
        self.credit_window_seconds = credit_window_seconds
        #: Every LLM country of the session (None: not known). The person's lines to everyone
        #: are addressed to each of them (``wakes``, ``replies_to_person``).
        self.llm_tags = [_norm(t) for t in llm_tags if t] if llm_tags is not None else None
        #: When this policy (this responder) started. A person line to everyone wakes only if it
        #: was written after: the chat file and the seen mark are reused across games of the
        #: same matchup, and an unanswered "shut up" from a rehearsal must not be answered at
        #: the start of tonight's game.
        self.started = clock()
        #: Ids of lines the harness sent for its own country that spend no credit: a plan job's
        #: follow-up to whoever asked (the facts of what happened, not the model's chatter).
        self.exempt: set[int] = set()

    @property
    def acts_path(self) -> Path:
        return self.log.path.with_name(ACTS_FILE)

    # --- acts ----------------------------------------------------------------------------

    def record_act(self, tag: str, what: str = "", game_date: str | None = None) -> None:
        """A country acted (an order delivered, a plan revised): its pair counters reset."""
        row = {"ts": self.clock(), "tag": _norm(tag), "what": what[:200], "date": game_date}
        with FileLock(self.acts_path):
            with self.acts_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")

    def _last_act(self, tags) -> float:
        try:
            raw = self.acts_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0.0
        last = 0.0
        for line in raw:
            try:
                row = json.loads(line)
                if row.get("tag") in tags:
                    last = max(last, float(row["ts"]))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        return last

    # --- the rules ---------------------------------------------------------------------------

    def in_window(self, message: Message, game_date: str | None, now: float | None = None,
                  seconds: float | None = None) -> bool:
        """Whether ``message`` still counts: under ``seconds`` (default ``window_seconds``) of
        wall time old, or under ``window_days`` game days old (a line dated after ``game_date``,
        from a game since reloaded to an earlier date, counts by wall time only)."""
        now = self.clock() if now is None else now
        if now - message.ts < (self.window_seconds if seconds is None else seconds):
            return True
        today, day = _game_day(game_date), _game_day(message.date)
        return today is not None and day is not None and 0 <= today - day < self.window_days

    def _asked_by_person(self, message: Message, sender: str) -> bool:
        return asked_by_person(message, sender, self.llm_tags)

    def replies_to_person(self, sender: str, history) -> tuple[set[int], bool]:
        """``(ids, owes)``: the ids of ``sender``'s lines to the person that answered a line of the
        person's, and whether the person has a line to ``sender`` still unanswered. A line marked
        ``own`` (the sender started it) is never a reply (#363); an unmarked line (an older chat
        file, a sender that does not mark) is read as before. A line to everyone is a reply only
        when its ``reply_to`` is a line the person said to everyone (#627)."""
        replies, owes, _public = self._owed(sender, history)
        return replies, owes

    def _owed(self, sender: str, history) -> tuple[set[int], bool, set[int]]:
        """``replies_to_person``, and the ids of the person's unanswered lines to everyone."""
        sender, replies, owes, public = _norm(sender), set(), False, set()
        for m in history:
            if self._asked_by_person(m, sender):
                owes = True
                if m.to == "global":
                    public.add(m.id)
            elif m.frm == sender and owes and not getattr(m, "own", False) and (
                    m.to == "person" or (m.to == "global" and m.reply_to in public)):
                replies.add(m.id)
                owes, public = False, set()
        return replies, owes, public

    def pair_count(self, a: str, b: str, game_date: str | None, history=None) -> int:
        """LLM-to-LLM lines between ``a`` and ``b`` in the window and since either last acted."""
        a, b = _norm(a), _norm(b)
        since, now = self._last_act({a, b}), self.clock()
        msgs = self.log.messages() if history is None else history
        return sum(1 for m in msgs
                   if {m.frm, m.to} == {a, b} and m.ts > since and m.id not in self.exempt
                   and self.in_window(m, game_date, now))

    def day_count(self, sender: str, game_date: str | None, history=None) -> int:
        """``sender``'s lines in the window that spend credits (every line but replies to the
        person)."""
        sender, now = _norm(sender), self.clock()
        msgs = self.log.messages() if history is None else history
        replies, _ = self.replies_to_person(sender, msgs)
        return sum(1 for m in msgs if m.frm == sender and m.id not in replies
                   and m.id not in self.exempt
                   and self.in_window(m, game_date, now, self.credit_window_seconds))

    def check(self, sender: str, to: str, text: str, game_date: str | None = None,
              history=None, own: bool = False, reserved: bool = False) -> tuple[bool, str]:
        """``history``: the chat as read under the chat lock (``ChatLog.post``'s ``check``);
        None reads it now. ``own``: the line is one the sender started, not a reply, so it gets
        no reply exemption even while the person is owed one (#363). ``reserved``: the line
        spends a reserved credit (a key event about the person's country): the credit check is
        skipped, the repeat and pair checks are not."""
        sender, to = _norm(sender), _norm(to)
        if sender == "person":
            return True, ""
        history = self.log.messages() if history is None else list(history)
        reason = ""
        previous = [m for m in history if m.frm == sender and m.to == to]
        if previous and SequenceMatcher(None, _normal(previous[-1].text), _normal(text)).ratio() \
                > REPEAT_RATIO:
            reason = (f"repeat: nearly the same as your last line to {to} (#{previous[-1].id}); "
                      "say something new or nothing")
        elif not reserved and \
                not (to == "person" and not own and self.replies_to_person(sender, history)[1]) and \
                not (to == "global" and not own and self._owed(sender, history)[2]) and \
                self.day_count(sender, game_date, history) >= self.daily_credits:
            reason = (f"daily limit: {self.daily_credits} lines per {self._window_text(True)} "
                      "(replies to the person do not count); wait")
        elif is_tag(to) and to != sender and \
                self.pair_count(sender, to, game_date, history) >= self.pair_cap:
            reason = (f"pair limit: {self.pair_cap} lines between {sender} and {to} per "
                      f"{self._window_text()} or since either of you last acted; act, or wait")
        if reason:
            self.log_refusal(sender, to, text, game_date, reason)
            return False, reason
        return True, ""

    def _window_text(self, credits: bool = False) -> str:
        days = f"{self.window_days} game day" + ("s" if self.window_days != 1 else "")
        seconds = self.credit_window_seconds if credits else self.window_seconds
        return f"{days} and {seconds / 60:g} minutes, whichever is longer"

    def wakes(self, message: Message, tag: str) -> bool:
        if message.to == "global" and message.ts < self.started:
            return False
        return wakes(message, tag, self.llm_tags)

    def log_refusal(self, sender: str, to: str, text: str, game_date: str | None, reason: str) -> None:
        if self.run_dir is None:
            return
        self.run_dir.mkdir(parents=True, exist_ok=True)
        row = {"ts": self.clock(), "date": game_date, "from": sender, "to": to,
               "text": (text or "")[:200], "reason": reason}
        with (self.run_dir / REFUSED_FILE).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def refusals(self) -> list[dict]:
        if self.run_dir is None:
            return []
        try:
            raw = (self.run_dir / REFUSED_FILE).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in raw:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out
