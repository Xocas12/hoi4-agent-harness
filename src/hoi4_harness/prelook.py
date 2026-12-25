"""Look before answering (#496): every chat, quick and speak turn sees the game as it is now for
everything the conversation names, and a drafted line about a place is checked against the game
before it goes out.

Live 12-25 GER said "hessen's gone" while it held Hessen, and "i'll check the map" without ever
looking. Asking in the prompt was not enough, so the harness does it:

1. Before the turn, :func:`subjects` finds the states (by name, ``state <id>``, ``p<province>``) and
   countries the person's lines and the recent thread name, and :class:`TurnLooks` asks the live
   query (world_sight) about them: one post for up to 8 states, one per country. The answers go
   into the turn's prompt with their as-of, and into the facts the line checks read.
2. Before each line is sent (responder._send_own), :meth:`TurnLooks.check` looks up any state or
   country the line names that was not looked at this turn, and compares what the line says
   about a state's control ("lost", "gone", "fell"; "we hold", "still ours") with the game. A line
   that named something unlooked, or that the game contradicts, goes back to the model once with
   the look (the send-back round chat_facts' guard already uses); on the final pass a
   contradicted sentence is dropped.

The truth builder's fact guard (chat_facts) stays the backstop; this is the first line.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

#: Most states and countries one turn looks at before it starts (one post of 8 states, then
#: one per country: about a quarter second each on the live channel).
MAX_STATES = 8
MAX_COUNTRIES = 3
#: Lines of the visible chat read for subjects besides the waking ones.
THREAD_LINES = 6
#: State names shorter than this are not matched in free text (too many false hits).
MIN_NAME = 4

_LOSS = re.compile(r"\b(?:lost|lose|losing|gone|fell|fallen|falls|taken|overrun|captured|occupied|"
                   r"under (?:their|enemy) control|in (?:their|enemy|soviet|german|allied) hands)\b", re.I)
_HOLD = re.compile(r"\b(?:we hold|we still hold|still hold|holding|still ours|is ours|we have|we've got|"
                   r"we took|we captured|we control|under our control|in our hands)\b", re.I)
_NEG = re.compile(r"\b(?:not|n't|never|no longer|isn't|hasn't|haven't|wasn't)\b", re.I)
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]*")
_STATE_ID = re.compile(r"\bstate\s+(\d{1,4})\b", re.I)
_PROVINCE = re.compile(r"\bp(?:rovince)?\s?(\d{1,5})\b", re.I)


def _names(index) -> list[tuple[re.Pattern, int, str]]:
    cache = getattr(index, "_prelook_names", None)
    if cache is not None:
        return cache
    out = []
    for sid, info in (getattr(index, "states", None) or {}).items():
        name = str(getattr(info, "name", "") or "")
        if len(name) >= MIN_NAME and str(sid).isdigit():
            out.append((re.compile(r"\b" + re.escape(name) + r"\b", re.I), int(sid), name))
    out.sort(key=lambda row: -len(row[2]))          # "East Prussia" before "Prussia"
    try:
        index._prelook_names = out
    except AttributeError:
        pass
    return out


def states_in(text: str, index) -> list[int]:
    """The states ``text`` names: by name, ``state <id>`` or ``p<province>``, in order, once each."""
    found: list[tuple[int, int]] = []
    taken: list[tuple[int, int]] = []
    for pattern, sid, _name in _names(index):
        for m in pattern.finditer(text or ""):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), sid))
    states = getattr(index, "states", None) or {}
    for m in _STATE_ID.finditer(text or ""):
        if not states or m.group(1) in states:
            found.append((m.start(), int(m.group(1))))
    for m in _PROVINCE.finditer(text or ""):
        for sid, info in states.items():
            if m.group(1) in getattr(info, "provinces", ()):
                found.append((m.start(), int(sid)))
                break
    out: list[int] = []
    for _pos, sid in sorted(found):
        if sid not in out:
            out.append(sid)
    return out


def countries_in(text: str, me: str) -> list[str]:
    from . import chat_facts

    return chat_facts.named_tags(text or "", me)


def subjects(texts, index, me: str) -> tuple[list[int], list[str]]:
    """(states, countries) the texts name, newest text first, capped per turn."""
    states: list[int] = []
    tags: list[str] = []
    for text in reversed(list(texts)):
        for sid in states_in(text, index):
            if sid not in states:
                states.append(sid)
        for tag in countries_in(text, me):
            if tag not in tags:
                tags.append(tag)
    return states[:MAX_STATES], tags[:MAX_COUNTRIES]


def state_line(row: dict, me: str) -> str:
    """One state of a live answer, as the prompt and the send-back note show it."""
    name = row.get("name") or f"state {row.get('state')}"
    ctl, owner = row.get("controller"), row.get("owner")
    who = "you" if ctl == me else ctl
    parts = [f"{name} (state {row.get('state')}): controlled by {who}"
             + (f", owned by {owner}" if owner and owner != ctl else "")]
    if row.get("contested"):
        parts.append("the line runs through it")
    d = row.get("divisions") or {}
    if d:
        parts.append(f"divisions: yours {d.get('yours')}, allied {d.get('allied')}, enemy {d.get('enemy')}")
    return "; ".join(str(p) for p in parts)


def country_line(row: dict) -> str:
    bits = [f"{row.get('tag')}: stability {row.get('stability_pct')}%, war support "
            f"{row.get('war_support_pct')}%, divisions {row.get('divisions')}"]
    if row.get("at_war_with_you"):
        bits.append("at war with you")
    if row.get("in_your_faction"):
        bits.append("in your faction")
    if row.get("capitulated"):
        bits.append("capitulated")
    if row.get("enemies"):
        bits.append("at war with " + ", ".join(row["enemies"]))
    return "; ".join(bits)


@dataclass
class Look:
    """One look of this turn: what it was, the answer's lines, and how long it took."""
    what: str
    lines: list[str]
    as_of: str
    live: bool
    seconds: float


@dataclass
class TurnLooks:
    """The looks of one turn. ``sight``: world_sight.LiveSight (None: no live channel; the turn
    then looks at nothing and says so in the log). ``fallback``: the save screens' lookup."""
    sight: object | None
    me: str
    index: object = None
    fallback: object = None
    states: dict[int, dict] = field(default_factory=dict)
    countries: dict[str, dict] = field(default_factory=dict)
    looks: list[Look] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return round(sum(look.seconds for look in self.looks), 2)

    def look_states(self, ids) -> list[int]:
        ids = [i for i in ids if i not in self.states][:MAX_STATES]
        if not ids or self.sight is None:
            return []
        began = time.monotonic()
        out = self.sight.look(", ".join(str(i) for i in ids), fallback=self.fallback)
        took = time.monotonic() - began
        rows = out.get("states") or out.get("states_live") or []
        for row in rows:
            if isinstance(row, dict) and row.get("state") is not None:
                self.states[int(row["state"])] = row
        live = out.get("live", True) is not False and "error" not in out
        if not live:
            self.misses.append(f"states {ids}: {out.get('why') or out.get('error')}")
        self.looks.append(Look(f"states {', '.join(str(i) for i in ids)}",
                               [state_line(r, self.me) for r in rows if isinstance(r, dict)],
                               str(out.get("as_of") or out.get("states_live_as_of") or "not live"),
                               live, took))
        return [int(r["state"]) for r in rows if isinstance(r, dict) and r.get("state") is not None]

    def look_country(self, tag: str) -> None:
        if tag in self.countries or self.sight is None:
            return
        began = time.monotonic()
        out = self.sight.look(tag, fallback=self.fallback)
        took = time.monotonic() - began
        row = out.get("country") if isinstance(out.get("country"), dict) else None
        live = row is not None
        self.countries[tag] = row or {}
        if not live:
            self.misses.append(f"{tag}: {out.get('why') or out.get('error') or out.get('note')}")
        self.looks.append(Look(tag, [country_line(row)] if row else [], str(out.get("as_of") or "not live"),
                               live, took))

    def before(self, texts) -> None:
        states, tags = subjects(texts, self.index, self.me)
        self.look_states(states)
        for tag in tags:
            self.look_country(tag)

    def prompt(self) -> str:
        """The block a turn's prompt carries: every look, with its as-of."""
        if not self.looks:
            return ""
        out = ["What the game shows now for what the conversation names (looked up for this turn):"]
        for look in self.looks:
            if look.lines:
                out += [f"- {line} [{look.as_of}]" for line in look.lines]
            else:
                out.append(f"- {look.what}: no live answer ({look.as_of})")
        return "\n".join(out)

    def facts(self) -> str:
        return "\n".join(line for look in self.looks for line in look.lines)

    def log_line(self) -> str:
        if not self.looks and not self.misses:
            return "looks: none (nothing named)"
        rows = [f"{look.what} ({'live' if look.live else 'not live'}, {look.seconds:.2f} s)"
                for look in self.looks]
        return f"looks ({self.seconds:.2f} s): " + "; ".join(rows) + \
            (f"; missed: {'; '.join(self.misses)}" if self.misses else "")

    # -- a drafted line ---------------------------------------------------------------------------

    def check(self, text: str) -> tuple[list[str], list[str]]:
        """``(new, wrong)`` for one drafted line: the looks run now for what it names that this turn
        had not looked at, and the sentences whose claim about a state's control the game
        contradicts (each with the fact)."""
        new: list[str] = []
        named = states_in(text, self.index)
        unseen = [s for s in named if s not in self.states]
        if unseen and self.sight is not None:
            got = self.look_states(unseen)
            new += [state_line(self.states[s], self.me) for s in got if s in self.states]
        # A country named as the holder of a state this turn looked at is grounded by that look.
        holders = {str(r.get(k)) for r in self.states.values() for k in ("controller", "owner")}
        for tag in countries_in(text, self.me):
            if tag in holders and not set(states_in(text, self.index)) - set(self.states):
                continue
            if tag not in self.countries and len(self.countries) < MAX_COUNTRIES + 2:
                self.look_country(tag)
                if self.countries.get(tag):
                    new.append(country_line(self.countries[tag]))
        wrong: list[str] = []
        for sentence in _SENTENCE.findall(text or ""):
            if _NEG.search(sentence):
                continue
            loss, hold = bool(_LOSS.search(sentence)), bool(_HOLD.search(sentence))
            if loss == hold:
                continue
            for sid in states_in(sentence, self.index):
                row = self.states.get(sid)
                if not row or not row.get("controller"):
                    continue
                ours = row["controller"] == self.me
                if loss and ours:
                    wrong.append(f"\"{sentence.strip()}\": the game shows you control "
                                 f"{row.get('name') or sid} now")
                elif hold and not ours:
                    wrong.append(f"\"{sentence.strip()}\": the game shows {row['controller']} controls "
                                 f"{row.get('name') or sid} now")
        return new, wrong


def note(new: list[str], wrong: list[str]) -> str:
    """The send-back reason for a line: the looks it needed, and what the game contradicts."""
    parts = []
    if wrong:
        parts.append("the game contradicts this line: " + "; ".join(wrong)
                     + ". Fix it to match the game")
    if new:
        parts.append("checked against the game now before sending: " + "; ".join(new)
                     + ". Send it again if it holds, or fix it")
    return ". ".join(parts)


def drop_wrong(text: str, wrong: list[str]) -> str:
    """``text`` without the sentences ``wrong`` quotes ('' when nothing is left)."""
    bad = {w.split('": ', 1)[0].lstrip('"') for w in wrong}
    return " ".join(s.strip() for s in _SENTENCE.findall(text or "") if s.strip() not in bad).strip()
