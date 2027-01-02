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

from . import chanturn, city_names, heavy

#: Most states and countries one turn looks at before it starts (one post of 8 states, then
#: one per country: about a quarter second each on the live channel).
MAX_STATES = 8
MAX_COUNTRIES = 3
#: The longest a turn waits for all its looks together (#614). Live looks take about a second;
#: what is not answered by then is reported as not looked at, and the turn goes on.
TURN_LOOKS_CAP_S = 10.0
#: A turn whose looks took this long says in the log where their seconds went (#1624).
SLOW_LOOKS_S = 2.0
#: The looks a drafted line needs after the model answered (``check``) wait at most this long in
#: all, per turn (#816): uncapped, one line's look could wait out a save read while the person
#: waited for a reply the model had already written.
CHECK_LOOKS_CAP_S = 4.0
#: A live answer is given again by a later look for this many wall seconds while game.log still
#: shows the game hour it was asked at (#816): the game has not moved since, so it is the game
#: now. A paused game is the common case: its live channel answers nothing.
MEMO_MAX_S = 300.0
#: A country the save's country screen does not know: at most this many of its public facts.
PUBLIC_FACTS, PUBLIC_CHARS = 10, 700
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
_GAME_HOUR = re.compile(r"(\d{3,4})\.(\d{1,2})\.(\d{1,2})(?:\.(\d{1,2}))?")


def game_hour(text) -> str | None:
    """A game hour as one form ("1940.06.28.12") from a log stamp or a live answer's as-of
    ("game hour 1940.6.28.12 (live: ...)"); None without one."""
    m = _GAME_HOUR.search(str(text or ""))
    if not m:
        return None
    y, mo, d, h = (int(x) if x else 0 for x in m.groups())
    return f"{y:04d}.{mo:02d}.{d:02d}.{h:02d}"


class LookMemo:
    """The live answers of earlier looks, kept for a later turn (#816). ``hour``: game.log's
    newest game hour now. A kept answer is given again only while ``hour()`` is still the hour it
    was asked at and it is under ``max_s`` wall seconds old: the game has not moved since. Shared
    by a responder's threads (the chat turn's looks, the model's own look tool)."""

    def __init__(self, hour, clock=time.monotonic, max_s: float = MEMO_MAX_S):
        self.hour, self.clock, self.max_s = hour, clock, max_s
        self._rows: dict[tuple, tuple[dict, str, float]] = {}
        self._lock = threading.Lock()
        self.hits = 0

    def put(self, key: tuple, row: dict, as_of) -> None:
        hour = game_hour(as_of)
        if hour is None or not isinstance(row, dict):
            return
        with self._lock:
            self._rows[key] = (dict(row), hour, self.clock())

    def take(self, out: dict) -> None:
        """Keep what a live look answered (``LiveSight.look``'s dict): its states and country."""
        if not isinstance(out, dict) or out.get("live") is False or "error" in out:
            return
        for row in out.get("states") or ():
            if isinstance(row, dict) and row.get("state") is not None and row.get("controller"):
                self.put(("state", int(row["state"])), row, out.get("as_of"))
        row = out.get("country")
        if isinstance(row, dict) and row.get("tag"):
            self.put(("country", str(row["tag"]).upper()), row, out.get("as_of"))

    def get(self, key: tuple) -> tuple[dict, str, float] | None:
        """``(row, hour, age_s)`` while the game still stands at the row's hour, else None."""
        with self._lock:
            kept = self._rows.get(key)
        if kept is None:
            return None
        row, hour, wall = kept
        age = self.clock() - wall
        if age > self.max_s:
            return None
        try:
            now = game_hour(self.hour())
        except Exception:  # noqa: BLE001 - no hour read: nothing is given again
            return None
        if now != hour:
            return None
        self.hits += 1
        return row, hour, age


def memo_as_of(hour: str, age: float) -> str:
    return (f"game hour {hour} (live: asked the game {age:.0f} s ago; game.log shows no later "
            "hour, so the game has not moved since)")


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
        enemy = d.get("enemy")
        # #1150: a count the player cannot see comes as words (presence, an intel range)
        enemy = f"enemy {enemy}" if not isinstance(enemy, str) else f"enemy: {enemy}"
        parts.append(f"divisions: yours {d.get('yours')}, allied {d.get('allied')}, {enemy}")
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


def _count(note) -> int:
    """How many orders an ``orders_on_their_way`` note counts; 0 for none."""
    try:
        return int((note or {}).get("count") or 0)
    except (AttributeError, TypeError, ValueError):
        return 0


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
    #: LookMemo (#816): live answers of earlier looks, given again while the game stands still.
    memo: object = None
    #: Seconds ``check`` has spent looking this turn (CHECK_LOOKS_CAP_S in all, #816).
    check_spent: float = 0.0
    #: The orders given before these looks that the game had not run when they were answered
    #: (#1624, the ``orders_on_their_way`` of ``LiveSight.look``'s answer; the look that found
    #: the most): nothing the looks show is what those orders do.
    on_their_way: dict = field(default_factory=dict)
    #: Where the looks' seconds went (#1624, world_sight.spent_parts), for the log.
    where: dict = field(default_factory=dict)

    def _look(self, ident: str) -> dict:
        """One look, as a look somebody waits for (#1624): under the clock hold's peek when
        the sight has one (#545), and, like the model's own look (#1572), answered first:
        until it is, three seconds at the most, no heavy job of this process is given its
        turn and one that pauses stands still. The log's turns line counts how long the jobs
        stood still for these looks (#1630, heavy.stood_words)."""
        waited_for = (getattr(self.sight, "peek", None) is not None
                      or getattr(self.sight, "orders", None) is not None)
        with heavy.urgent(heavy.FOR_A_TURN):
            if waited_for:
                out = self.sight.look(ident, fallback=self.fallback, peek=True)
            else:
                out = self.sight.look(ident, fallback=self.fallback)
        note = out.get("orders_on_their_way") if isinstance(out, dict) else None
        if isinstance(note, dict) and _count(note) > _count(self.on_their_way):
            self.on_their_way = note
        return out

    @property
    def seconds(self) -> float:
        return round(sum(look.seconds for look in self.looks), 2)

    def look_states(self, ids) -> list[int]:
        ids = [i for i in ids if i not in self.states and i not in self.saved][:MAX_STATES]
        if not ids:
            return []
        kept = self._from_memo(ids)
        ids = [i for i in ids if i not in kept]
        if not ids or self.sight is None or self.given_up:
            return kept
        began = time.monotonic()
        out = self._look(", ".join(str(i) for i in ids))
        took = time.monotonic() - began
        if self.memo is not None:
            self.memo.take(out)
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
            # The screens are in the order of the states the live look still owed (the first
            # post that failed and every one after it), so a screen that is only an error (the
            # save not read in time) is still known to be that state's (#816: such a state was
            # said to have "nothing in the newest save" when the save had not been read yet).
            pending = [i for i in ids if i not in self.states]
            lines, late = [], set()
            for sid, screen in zip(pending, screens, strict=False):
                if isinstance(screen, dict) and screen.get("late"):
                    late.add(sid)
                line = saved_state_line(screen, self.me)
                if line and isinstance(screen, dict) and int(screen["state"]) not in self.states:
                    self.saved[int(screen["state"])] = line
                    lines.append(line)
            left = [i for i in ids if i not in self.states and i not in self.saved]
            if lines:
                self.looks.append(Look(what, lines, str(out.get("as_of") or "the newest save (not live)"),
                                       False, took, why))
            if not (lines or rows) and not left:
                left = list(ids)
            unread = [i for i in left if i in late or (out.get("save_late") and not screens)]
            empty = [i for i in left if i not in unread]
            spent = 0.0 if lines else took          # the look's time is counted once
            for group, as_of in ((unread, "nothing: no live answer, and the save was not read in time"),
                                 (empty, "nothing: no live answer and nothing in the newest save")):
                if group:
                    self.looks.append(Look(f"states {', '.join(str(i) for i in group)}", [], as_of,
                                           False, spent, why))
                    spent = 0.0
        return kept + [int(r["state"]) for r in rows if isinstance(r, dict) and r.get("state") is not None]

    def _from_memo(self, ids) -> list[int]:
        """The states of ``ids`` a live answer of an earlier look still holds for (#816), taken
        into this turn as live, with their age; none without a memo."""
        if self.memo is None:
            return []
        got = {}
        for sid in ids:
            hit = self.memo.get(("state", int(sid)))
            if hit is not None:
                got[int(sid)] = hit
        if not got:
            return []
        for sid, (row, _hour, _age) in got.items():
            self.states[sid] = row
        hour, age = min(((h, a) for _r, h, a in got.values()), key=lambda ha: -ha[1])
        self.looks.append(Look(f"states {', '.join(str(i) for i in got)}",
                               [state_line(row, self.me) for row, _h, _a in got.values()],
                               memo_as_of(hour, age), True, 0.0))
        return list(got)

    def look_country(self, tag: str) -> None:
        if tag in self.countries:
            return
        hit = self.memo.get(("country", str(tag).upper())) if self.memo is not None else None
        if hit is not None:
            row, hour, age = hit
            self.countries[tag] = row
            self.looks.append(Look(tag, [country_line(row)], memo_as_of(hour, age), True, 0.0))
            return
        if self.sight is None or self.given_up:
            return
        began = time.monotonic()
        out = self._look(tag)
        took = time.monotonic() - began
        if self.memo is not None:
            self.memo.take(out)
        row = out.get("country") if isinstance(out.get("country"), dict) else None
        live = row is not None
        self.countries[tag] = row or {}
        if live:
            self.looks.append(Look(tag, [country_line(row)], str(out.get("as_of") or "not live"), live, took))
            return
        if out.get("exists") is False and out.get("live", True) is not False and "error" not in out:
            # #1624: the game answered, and it has no such country now. That is what the game
            # shows, with the answer's own as-of, and not a look that failed: filed as one, the
            # turn was told it could not look, and what an older save said about the country
            # was shown under the live answer's as-of.
            line = f"{tag} does not exist in the game now"
            last = out.get("last_word")
            self.looks.append(Look(tag, [f"{line} ({last})" if last else line],
                                   str(out.get("as_of") or "live"), True, took))
            return
        why = str(out.get("why") or out.get("error") or out.get("note") or "no answer")
        self.misses.append(f"{tag}: {why}")
        line = saved_country_line(tag, out.get("screen"))
        if line is None and not out.get("save_late"):
            # The save's country screen knows only neighbours, enemies and the person's country
            # (world.py); what the save shows anyone about any country is its public facts
            # (#816: SOV's looks said "nothing in the newest save" all through the 12-27 run).
            line = self._public_line(tag)
        nothing = ("nothing: no live answer, and the save was not read in time" if out.get("save_late")
                   else "nothing: no live answer and nothing in the newest save")
        self.looks.append(Look(tag, [line] if line else [],
                               str(out.get("as_of") or "not live") if line else nothing,
                               False, took, why))

    def _public_line(self, tag: str) -> str | None:
        """What the newest save shows anyone about ``tag`` (the ``public`` screen's facts: wars,
        pacts, guarantees, faction, leader...), bounded like any save screen of a look."""
        if self.fallback is None:
            return None
        bounded = getattr(self.sight, "_bounded", None)
        screen = bounded(self.fallback) if callable(bounded) else self.fallback
        try:
            got = screen("public", str(tag))
        except Exception:  # noqa: BLE001 - the save is a help, never a crash
            return None
        facts = got.get("facts") if isinstance(got, dict) and "error" not in got else None
        if not facts:
            return None
        return (f"{tag}, as the newest save shows it to anyone: "
                + "; ".join(str(f) for f in facts[:PUBLIC_FACTS]))[:PUBLIC_CHARS]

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

    def _before_capped(self, states, tags, cap_s: float = TURN_LOOKS_CAP_S) -> None:
        """The looks in a thread of their own, waited for at most ``cap_s`` (#614). A look
        still out then finishes unread; what was answered is kept, the rest is said to be missed."""
        part = TurnLooks(self.sight, self.me, index=self.index, fallback=self.fallback,
                         states=dict(self.states), countries=dict(self.countries),
                         saved=dict(self.saved), memo=self.memo)
        done, failed, where = threading.Event(), [], {}

        def run() -> None:
            try:
                from . import world_sight

                world_sight.count_into(where)
                # #1624: on the channel these are one look somebody waits for, from here: they
                # go ahead of the background posts and of the orders that ask after this
                with chanturn.look():
                    part._peeked(states, tags)
            except Exception as exc:  # noqa: BLE001 - raised again in the turn's thread
                failed.append(exc)
            finally:
                done.set()

        began = time.monotonic()
        threading.Thread(target=run, name="turn-looks", daemon=True).start()
        answered = getattr(self.sight, "wait", threading.Event.wait)(done, cap_s)
        part.given_up = not answered
        self.states.update(part.states)
        self.countries.update(part.countries)
        self.saved.update(part.saved)
        self.looks += list(part.looks)
        self.misses += list(part.misses)
        if _count(part.on_their_way) > _count(self.on_their_way):
            self.on_their_way = part.on_their_way
        for key, seconds in dict(where).items():      # so far, for looks that were not back
            self.where[key] = self.where.get(key, 0.0) + seconds
        if failed:
            raise failed[0]
        if answered:
            return
        why = f"the turn's looks are capped at {cap_s:.0f} s and this one was not back"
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
        with peeking("a chat turn's looks") as opened:        # one peek for all of them (#545)
            if not opened:
                self._prefetch(states, tags)
            self._before(states, tags)

    def _prefetch(self, states, tags) -> int:
        """With the live channel not ready now (a paused game, a channel still locating) every
        look below falls back to the newest save, one after another, each waiting its own
        bound: start those screens together first (#816), so the looks wait about one bound in
        all. Nothing when the channel is ready, or for what the memo answers."""
        why_not = getattr(self.sight, "why_not", None)
        prefetch = getattr(self.sight, "prefetch", None)
        if self.fallback is None or prefetch is None or why_not is None:
            return 0
        try:
            if why_not() is None:
                return 0
        except Exception:  # noqa: BLE001 - a channel that cannot say is asked as before
            return 0
        memo = self.memo
        keys = [("state", str(s)) for s in states
                if s not in self.states and s not in self.saved
                and (memo is None or memo.get(("state", int(s))) is None)]
        keys += [("country", str(t)) for t in tags if t not in self.countries
                 and (memo is None or memo.get(("country", str(t).upper())) is None)]
        return prefetch(self.fallback, keys) if keys else 0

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
        if _count(self.on_their_way):
            # #1624: a look goes ahead of the orders that wait in the live queue, so what it
            # shows must not be read as what they did
            names = [str(name) for name in self.on_their_way.get("orders") or ()]
            more = _count(self.on_their_way) - len(names)
            listed = ", ".join(names) + (f" and {more} more" if more > 0 and names else "")
            out.append(f"- When this was looked at the game had not yet run {_count(self.on_their_way)} "
                       f"order(s) of yours given before it{f' ({listed})' if listed else ''}: they "
                       "wait for the live channel, and nothing above shows what they do.")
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
        line = f"looks ({self.seconds:.2f} s): " + "; ".join(rows) + \
            (f"; missed: {'; '.join(self.misses)}" if self.misses else "")
        if _count(self.on_their_way):
            line += f"; {_count(self.on_their_way)} earlier order(s) not yet run by the game"
        if self.where and self.seconds >= SLOW_LOOKS_S:
            from . import world_sight

            line += f"; where the seconds went: {world_sight.where_words(self.where)}"
        return line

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
            # The model has answered and the person waits: these looks share CHECK_LOOKS_CAP_S
            # per turn (#816); a state not looked at in time is checked against nothing new.
            left = CHECK_LOOKS_CAP_S - self.check_spent
            if left > 0.05:
                began = time.monotonic()
                self._before_capped(unseen, [], cap_s=left)
                self.check_spent += time.monotonic() - began
            else:
                self._from_memo(unseen)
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
