"""Look before answering (#496): every chat, quick and speak turn sees the game as it is now for
everything the conversation names, and a drafted line about a place is checked against the game
before it goes out.

Live 12-25 GER said "hessen's gone" while it held Hessen, and "i'll check the map" without ever
looking. Asking in the prompt was not enough, so the harness does it:

1. Before the turn, :func:`subjects` finds the states (by name, ``state <id>``, ``p<province>``, or a
   city in it, city_names.py) and countries the person's lines and the recent thread name, and
   :class:`TurnLooks` asks the live query (world_sight) about them: one post for up to 8 states,
   one per country. The answers go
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
import threading
import time
from dataclasses import dataclass, field

from . import city_names

#: Most states and countries one turn looks at before it starts (one post of 8 states, then
#: one per country: about a quarter second each on the live channel).
MAX_STATES = 8
MAX_COUNTRIES = 3
#: The longest a turn waits for all its looks together (#614). Live looks take about a second;
#: what is not answered by then is reported as not looked at, and the turn goes on.
TURN_LOOKS_CAP_S = 10.0
#: Lines of the visible chat read for subjects besides the waking ones.
THREAD_LINES = 6
#: State names shorter than this are not matched in free text (too many false hits).
MIN_NAME = 4

#: A sentence that is not a claim about now: a condition, a plan or a guess ("if we lose X").
_NOT_NOW = re.compile(r"\b(?:if|unless|when|whether|might|could|would|will|gonna|going to|may|"
                      r"next|soon|plan|planning|want|hope|try|trying)\b|\?", re.I)
_NEG = re.compile(r"\b(?:not|n't|never|no longer|isn't|hasn't|haven't|wasn't|nobody|no one)\b", re.I)
#: Claims about OUR control of a named state, built around the name (``{n}``). Only first-person
#: or plain "<state> is gone" forms: "the soviets lost vitebsk to us" or "the soviets are holding
#: minsk" claim nothing about us (PR #496 review).
_LOSS_FORMS = (r"\b(?:we|i)(?:'ve| have| just)? lost (?:\w+ ){{0,2}}{n}\b",
               r"\blost (?:\w+ ){{0,1}}{n}\b(?! to us)",
               r"\b{n}(?:'s| is| has| has been| got)? (?:gone|lost|fallen)\b",
               r"\b{n} (?:fell|has fallen|is falling)\b(?! to us)")
_HOLD_FORMS = (r"\b(?:we|i)(?: still)? (?:hold|control|own|have|took|captured|retook) (?:\w+ ){{0,2}}{n}\b",
               r"\b{n}(?:'s| is)(?: still)? (?:ours|mine|in our hands|under our control)\b")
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
    """The states ``text`` names: by name, ``state <id>``, ``p<province>`` or a city in them,
    in order, once each."""
    found: list[tuple[int, int]] = []
    taken: list[tuple[int, int]] = []
    for pattern, sid, _name in _names(index):
        for m in pattern.finditer(text or ""):
            if any(a < m.end() and m.start() < b for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            found.append((m.start(), sid))
    for start, end, _city, sids in city_names.find(text or "", index):
        if not any(a < end and start < b for a, b in taken):    # a state name wins (#565)
            found += [(start, sid) for sid in sids]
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


def saved_state_line(screen: dict, me: str) -> str | None:
    """One state as the newest save has it (the ``state`` screen), for a look that could not be
    answered live (#545). None when the screen says nothing about who holds it."""
    if not isinstance(screen, dict) or "error" in screen or screen.get("state") is None:
        return None
    holder = screen.get("held_by")
    if not holder or holder == "?":
        return None
    name = screen.get("name") or f"state {screen.get('state')}"
    owner = screen.get("owner")
    parts = [f"{name} (state {screen.get('state')}): controlled by {holder}"
             + (f", owned by {owner}" if owner and owner not in (holder, "?") else "")]
    split = screen.get("controlled_by")
    if isinstance(split, dict) and len(split) > 1:
        parts.append("provinces held: " + ", ".join(f"{who} {n}" for who, n in split.items()))
    own, foe = screen.get("own"), screen.get("enemy_seen")
    if isinstance(own, list) and isinstance(foe, list):
        parts.append(f"divisions: yours {len(own)}, enemy seen {len(foe)}")
    return "; ".join(parts)


def saved_country_line(tag: str, screen: dict) -> str | None:
    """A country as the newest save has it (the ``country`` screen): its plain fields."""
    if not isinstance(screen, dict) or "error" in screen or screen.get("known") is False:
        return None
    bits = [f"{key} {value}" for key, value in screen.items()
            if key not in ("view", "tag", "save_date", "save_note", "since_your_last_look", "note")
            and isinstance(value, (str, int, float, bool)) and value not in ("", None)]
    return f"{tag}: " + "; ".join(bits)[:400] if bits else None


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
    #: Why it is not live, in the channel's words ("" when it is).
    why: str = ""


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
    #: States answered from the newest save because the live look failed (#545): shown with
    #: their as-of, never used to contradict a drafted line, and not asked for again this turn.
    saved: dict[int, str] = field(default_factory=dict)
    #: City names the conversation used, as written, and their states (#565).
    cities: dict[str, tuple[int, ...]] = field(default_factory=dict)
    #: Set once the turn stopped waiting: no further look is started (#614).
    given_up: bool = False

    def _look(self, ident: str) -> dict:
        """One look; under the clock hold's peek when the sight has one (#545)."""
        if getattr(self.sight, "peek", None) is not None:
            return self.sight.look(ident, fallback=self.fallback, peek=True)
        return self.sight.look(ident, fallback=self.fallback)

    @property
    def seconds(self) -> float:
        return round(sum(look.seconds for look in self.looks), 2)

    def look_states(self, ids) -> list[int]:
        ids = [i for i in ids if i not in self.states and i not in self.saved][:MAX_STATES]
        if not ids or self.sight is None or self.given_up:
            return []
        began = time.monotonic()
        out = self._look(", ".join(str(i) for i in ids))
        took = time.monotonic() - began
        rows = out.get("states") or out.get("states_live") or []
        for row in rows:
            if isinstance(row, dict) and row.get("state") is not None:
                self.states[int(row["state"])] = row
        live = out.get("live", True) is not False and "error" not in out
        what = f"states {', '.join(str(i) for i in ids)}"
        if live:
            self.looks.append(Look(what, [state_line(r, self.me) for r in rows if isinstance(r, dict)],
                                   str(out.get("as_of") or "not live"), True, took))
        elif rows:                          # the posts that were answered before one was not
            self.looks.append(Look(what, [state_line(r, self.me) for r in rows if isinstance(r, dict)],
                                   str(out.get("states_live_as_of") or "live"), True, 0.0))
        if not live:
            why = str(out.get("why") or out.get("error") or "no answer")
            self.misses.append(f"states {ids}: {why}")
            # What the newest save has for the states the game did not answer for (#545).
            screens = out.get("screens") or ([out["screen"]] if "screen" in out else [])
            lines = []
            for screen in screens:
                line = saved_state_line(screen, self.me)
                if line and isinstance(screen, dict) and int(screen["state"]) not in self.states:
                    self.saved[int(screen["state"])] = line
                    lines.append(line)
            left = [i for i in ids if i not in self.states and i not in self.saved]
            if lines:
                self.looks.append(Look(what, lines, str(out.get("as_of") or "the newest save (not live)"),
                                       False, took, why))
            if left or not (lines or rows):
                self.looks.append(Look(f"states {', '.join(str(i) for i in left or ids)}", [],
                                       "nothing: no live answer, and the save was not read in time"
                                       if out.get("save_late") else
                                       "nothing: no live answer and nothing in the newest save",
                                       False, 0.0 if lines else took, why))
        return [int(r["state"]) for r in rows if isinstance(r, dict) and r.get("state") is not None]

    def look_country(self, tag: str) -> None:
        if tag in self.countries or self.sight is None or self.given_up:
            return
        began = time.monotonic()
        out = self._look(tag)
        took = time.monotonic() - began
        row = out.get("country") if isinstance(out.get("country"), dict) else None
        live = row is not None
        self.countries[tag] = row or {}
        if live:
            self.looks.append(Look(tag, [country_line(row)], str(out.get("as_of") or "not live"), live, took))
            return
        why = str(out.get("why") or out.get("error") or out.get("note") or "no answer")
        self.misses.append(f"{tag}: {why}")
        line = saved_country_line(tag, out.get("screen"))
        nothing = ("nothing: no live answer, and the save was not read in time" if out.get("save_late")
                   else "nothing: no live answer and nothing in the newest save")
        self.looks.append(Look(tag, [line] if line else [],
                               str(out.get("as_of") or "not live") if line else nothing,
                               False, took, why))

    def before(self, texts) -> None:
        texts = list(texts)
        states, tags = subjects(texts, self.index, self.me)
        for text in texts:
            for _start, _end, city, sids in city_names.find(text, self.index):
                self.cities[city] = sids
        if not states and not tags:
            return
        if self.sight is None:
            return
        self._before_capped(states, tags)

    def _before_capped(self, states, tags) -> None:
        """The looks in a thread of their own, waited for at most TURN_LOOKS_CAP_S (#614). A look
        still out then finishes unread; what was answered is kept, the rest is said to be missed."""
        part = TurnLooks(self.sight, self.me, index=self.index, fallback=self.fallback,
                         states=dict(self.states), countries=dict(self.countries),
                         saved=dict(self.saved))
        done, failed = threading.Event(), []

        def run() -> None:
            try:
                part._peeked(states, tags)
            except Exception as exc:  # noqa: BLE001 - raised again in the turn's thread
                failed.append(exc)
            finally:
                done.set()

        began = time.monotonic()
        threading.Thread(target=run, name="turn-looks", daemon=True).start()
        answered = getattr(self.sight, "wait", threading.Event.wait)(done, TURN_LOOKS_CAP_S)
        part.given_up = not answered
        self.states.update(part.states)
        self.countries.update(part.countries)
        self.saved.update(part.saved)
        self.looks += list(part.looks)
        self.misses += list(part.misses)
        if failed:
            raise failed[0]
        if answered:
            return
        why = f"the turn's looks are capped at {TURN_LOOKS_CAP_S:.0f} s and this one was not back"
        left = [i for i in states if i not in self.states and i not in self.saved]
        missed = [f"states {', '.join(str(i) for i in left)}"] if left else []
        missed += [tag for tag in tags if tag not in self.countries]
        # The look that was cut gets what the answered ones left of the batch's time, so the
        # turn's total is the time it waited, not the answered looks counted twice.
        cut = max(0.0, time.monotonic() - began - sum(look.seconds for look in part.looks))
        for n, what in enumerate(missed):
            self.misses.append(f"{what}: {why}")
            self.looks.append(Look(what, [], "nothing: not looked at in time", False,
                                   cut if n == 0 else 0.0, why))

    def _peeked(self, states, tags) -> None:
        peeking = getattr(self.sight, "peeking", None)
        if peeking is None:
            self._before(states, tags)
            return
        with peeking("a chat turn's looks"):        # one peek for all of them (#545)
            self._before(states, tags)

    def _before(self, states, tags) -> None:
        self.look_states(states)
        for tag in tags:
            self.look_country(tag)

    def prompt(self) -> str:
        """The block a turn's prompt carries: every look, with its as-of."""
        if not self.looks:
            return ""
        out = ["What the game shows now for what the conversation names (looked up for this turn):"]
        stale = False
        for look in self.looks:
            if look.lines and look.live:
                out += [f"- {line} [{look.as_of}]" for line in look.lines]
            elif look.lines:
                stale = True
                out += [f"- NOT LIVE, from {look.as_of}: {line}" for line in look.lines]
            elif look.live:
                out.append(f"- {look.what}: the game answered with nothing to show [{look.as_of}]")
            else:
                stale = True
                out.append(f"- {look.what}: could not be looked at ({look.why or look.as_of}); "
                           f"you have {look.as_of}")
        # Without this the model has a state's line and a question about a city (#565).
        for city, sids in self.cities.items():
            out += [f"- {city} is in state {sid}." for sid in sids
                    if sid in self.states or sid in self.saved]
        if stale:
            # Rehearsal 9 (#545): a look that failed left only "no live answer", and the reply
            # was "I don't know" about a state the save of that month answered for.
            out.append("Where a line above is not live, answer from it and say what it is as of "
                       "(the save's date), and that you could not look just now. Where nothing "
                       "could be looked at, say that you cannot see it at this moment and why; "
                       "do not guess, and do not answer as if you had looked.")
        return "\n".join(out)

    def facts(self) -> str:
        return "\n".join(line for look in self.looks for line in look.lines)

    def log_line(self) -> str:
        if not self.looks and not self.misses:
            return "looks: none (nothing named)"
        rows = [f"{look.what} ({'live' if look.live else 'not live: ' + look.as_of}, {look.seconds:.2f} s)"
                for look in self.looks]
        return f"looks ({self.seconds:.2f} s): " + "; ".join(rows) + \
            (f"; missed: {'; '.join(self.misses)}" if self.misses else "")

    # -- a drafted line ---------------------------------------------------------------------------

    def check(self, text: str) -> tuple[list[str], list[tuple[str, str]]]:
        """``(new, wrong)`` for one drafted line.

        ``new``: what the line says about a state's control for a state this turn had not looked at,
        looked at now (a mere mention is looked at too, for the contradiction check, but is not
        sent back). ``wrong``: ``(sentence, fact)`` for each sentence whose first-person claim about
        a state's control the game contradicts."""
        new: list[str] = []
        claims = list(self._claims(text))
        unseen = [sid for sid in states_in(text, self.index)
                  if sid not in self.states and sid not in self.saved]
        if unseen and self.sight is not None:
            self.look_states(unseen)
            claimed = {sid for _s, sid, _k in claims}
            new += [state_line(self.states[s], self.me) for s in unseen
                    if s in self.states and s in claimed]
        wrong: list[tuple[str, str]] = []
        for sentence, sid, kind in claims:
            row = self.states.get(sid)
            if not row or not row.get("controller"):
                continue
            ours = row["controller"] == self.me
            name = row.get("name") or f"state {sid}"
            if kind == "loss" and ours:
                wrong.append((sentence, f"the game shows you control {name} now"))
            elif kind == "hold" and not ours:
                wrong.append((sentence, f"the game shows {row['controller']} controls {name} now"))
        return new, wrong

    def _claims(self, text: str):
        """``(sentence, state, "loss" | "hold")`` for each first-person claim about now."""
        for raw in _SENTENCE.findall(text or ""):
            sentence = raw.strip()
            if not sentence or _NEG.search(sentence) or _NOT_NOW.search(sentence):
                continue
            for sid in states_in(sentence, self.index):
                info = (getattr(self.index, "states", None) or {}).get(str(sid))
                name = re.escape(str(getattr(info, "name", "") or f"state {sid}"))
                low = sentence
                loss = any(re.search(f.format(n=name), low, re.I) for f in _LOSS_FORMS)
                hold = any(re.search(f.format(n=name), low, re.I) for f in _HOLD_FORMS)
                if loss != hold:
                    yield sentence, sid, "loss" if loss else "hold"


def note(new: list[str], wrong: list[tuple[str, str]]) -> str:
    """The send-back reason for a line: what the game contradicts, and the looks its claims needed."""
    parts = []
    if wrong:
        parts.append("the game contradicts this line: "
                     + "; ".join(f'"{sentence}": {fact}' for sentence, fact in wrong)
                     + ". Fix it to match the game")
    if new:
        parts.append("checked against the game now before sending: " + "; ".join(new)
                     + ". Send it again if it holds, or fix it")
    return ". ".join(parts)


def drop_wrong(text: str, wrong: list[tuple[str, str]]) -> str:
    """``text`` without the sentences ``wrong`` names ('' when nothing is left)."""
    bad = {sentence.strip() for sentence, _fact in wrong}
    return " ".join(s.strip() for s in _SENTENCE.findall(text or "") if s.strip() not in bad).strip()
