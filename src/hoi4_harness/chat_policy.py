"""The rules that keep LLM countries from looping or spamming the chat (docs/chat.md).

One rule set for every sender: the baked responders, the rival runs and the windows. Every count
is derived from the chat file itself (and the acts file beside it), so the policy survives a
restart of any process and two responders agree on it without talking.

* **Pair cap.** At most PAIR_CAP LLM-to-LLM lines between two countries (either direction) since
  the later of: the start of the current game day, and the last act either of them recorded
  (``record_act``: an order delivered, a plan revised). Two LLMs that only talk stop after three
  lines; a new day or a deed opens the floor again.
* **Daily credits.** At most DAILY_CREDITS lines per country per game day. Lines to the person
  are exempt: a country always answers the human.
* **Repeats.** A line nearly identical (ratio above REPEAT_RATIO, normalised text) to the
  sender's previous line to the same recipient is refused.
* **Wakes.** Global lines wake nobody; direct and faction lines do, except an LLM's bare
  acknowledgement (under ACK_CHARS characters, "Agreed.", "Noted, thanks"). The person's lines
  always wake.
* Every refusal goes to ``<run_dir>/chat_refused.jsonl`` with its reason, so a quiet LLM can be
  told apart from a muted one.

The person is never limited: ``check`` is for LLM senders; a ``person`` sender is always allowed.
"""

from __future__ import annotations

import datetime as _dt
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


def wakes(message: Message, tag: str) -> bool:
    """Whether ``message`` should wake country ``tag``."""
    tag = _norm(tag)
    if message.frm == tag or message.to == "global":
        return False
    if message.to != tag and not (message.to.startswith(FACTION) and tag in message.members):
        return False
    if message.frm == "person":
        return True
    return not is_ack(message.text)


def _normal(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", " ".join((text or "").lower().split()))


def _day(message: Message) -> str:
    """A message's game day, or its wall-clock UTC day when it was sent without a date."""
    if message.date:
        return str(message.date)[:10].replace(".", "-")
    return "wall:" + _dt.datetime.fromtimestamp(message.ts, _dt.timezone.utc).strftime("%Y-%m-%d")


def _today(game_date: str | None, clock) -> str:
    if game_date:
        return str(game_date)[:10].replace(".", "-")
    return "wall:" + _dt.datetime.fromtimestamp(clock(), _dt.timezone.utc).strftime("%Y-%m-%d")


class Policy:
    """``Policy(run_dir).check(sender, to, text, game_date) -> (ok, reason)``.

    ``log``: the chat (default the shared one); ``run_dir``: where refusals are logged (None: not
    logged). Acts go to ``chat_acts.jsonl`` beside the chat file, shared by every responder."""

    def __init__(self, run_dir: Path | str | None, log: ChatLog | None = None, clock=time.time,
                 pair_cap: int = PAIR_CAP, daily_credits: int = DAILY_CREDITS):
        self.run_dir = Path(run_dir) if run_dir else None
        self.log = log or ChatLog()
        self.clock = clock
        self.pair_cap = pair_cap
        self.daily_credits = daily_credits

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

    def pair_count(self, a: str, b: str, game_date: str | None, history=None) -> int:
        """LLM-to-LLM lines between ``a`` and ``b`` since the day began or either last acted."""
        a, b = _norm(a), _norm(b)
        today = _today(game_date, self.clock)
        since = self._last_act({a, b})
        msgs = self.log.messages() if history is None else history
        return sum(1 for m in msgs
                   if {m.frm, m.to} == {a, b} and _day(m) == today and m.ts > since)

    def day_count(self, sender: str, game_date: str | None, history=None) -> int:
        sender, today = _norm(sender), _today(game_date, self.clock)
        msgs = self.log.messages() if history is None else history
        return sum(1 for m in msgs if m.frm == sender and m.to != "person" and _day(m) == today)

    def check(self, sender: str, to: str, text: str, game_date: str | None = None
              ) -> tuple[bool, str]:
        sender, to = _norm(sender), _norm(to)
        if sender == "person":
            return True, ""
        history = self.log.messages()
        reason = ""
        previous = [m for m in history if m.frm == sender and m.to == to]
        if previous and SequenceMatcher(None, _normal(previous[-1].text), _normal(text)).ratio() \
                > REPEAT_RATIO:
            reason = (f"repeat: nearly the same as your last line to {to} (#{previous[-1].id}); "
                      "say something new or nothing")
        elif to != "person" and self.day_count(sender, game_date, history) >= self.daily_credits:
            reason = (f"daily limit: {self.daily_credits} lines a game day to anyone but the "
                      "person; wait for the next day")
        elif is_tag(to) and to != sender and \
                self.pair_count(sender, to, game_date, history) >= self.pair_cap:
            reason = (f"pair limit: {self.pair_cap} lines between {sender} and {to} since the day "
                      "began or either of you last acted; act, or wait for the next day")
        if reason:
            self.log_refusal(sender, to, text, game_date, reason)
            return False, reason
        return True, ""

    def wakes(self, message: Message, tag: str) -> bool:
        return wakes(message, tag)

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
