"""Requests to an LLM's country, answered by the LLM: a person's (#1294), and those of other
countries that no order answers (#1329).

The game's AI answers a request within a game hour. For a country an LLM plays, the command DLL
holds back that one answer, to the person's requests alone (the AI filter of #1275 with the
request's class and the person as the sender), and logs each request it held back. This route then
answers with the command the popup's own buttons post (``CIncomingDiplomaticActionActingCommand``:
accept or decline that request), so the person gets the game's ordinary answer and nothing else.

Other countries' requests are held by kind (:data:`person_requests.HELD_KINDS`), whoever sends them:
the kinds ``diplomacy_steer`` has no word for, and those that decide about factions, wars, pacts and
access (#1477), where the LLM's standing answer is given at once and the LLM is asked when it gave
none. The rest stay with the game's AI. One list and one answer cover a person's request of a held kind.

What becomes of a request:

* an answer given ahead for its kind is posted at once: a refusal stands, an acceptance is used
  once. A request with contents (:data:`person_requests.TERMS`) is never accepted unseen;
* any other wakes the LLM with who asks, what, the terms and how long it has;
* one still waiting after :data:`LAST_CALL_DAYS` is said once more as urgent, which holds the
  clock for the answer where ``pause=auto`` allows it (no person in the game);
* one the LLM leaves for :data:`ANSWER_DAYS` game days is let go, and the game's AI answers it. So
  is one whose answer could not be given. If the harness dies the DLL's lease ends within
  ``FILTER_LEASE_S`` seconds and the AI answers all of them, as it does without this.

The hold also ends by itself while the harness runs, because a request held back and never told is
worse than one the AI answers (#1395). It is kept only while the watch comes round
(:data:`WATCH_S`), and while a save says that nothing was missed: every :data:`COMPARE_DAYS` the
newest save's own list of waiting requests is compared with what the DLL's lines said, a request no
line told of is told from the save, and with no save to compare for :data:`UNCHECKED_DAYS` the
game's AI answers again until there is one.

While the hold is not on (no DLL, a DLL without it, a person not known), ``answer_request`` is
carried the older way: :class:`deskcmd.RequestRoute`, the matching proposal or the automatic
response."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import cmdchannel, game_calendar, person_requests, save_guard, unasked
from .deskcmd import SAVE_WAIT_S, EventRoute, Refused, RequestRoute, _Filter, save_for
from .prodcmd import NotNow

ANSWER = "CIncomingDiplomaticActionActingCommand"
DECLINE, ACCEPT = 1, 2
#: The engine drops a request after 30 days; the game's AI gets the last of them.
ANSWER_DAYS = 25
#: The last call, and how long it leaves the LLM; a request is never kept past LATEST_DAYS.
LAST_CALL_DAYS, GRACE_DAYS, LATEST_DAYS = 18, 3, 28
#: A game day in seconds, where the game's date is not known.
DAY_S = 12.0
#: A request still waiting this long after its answer was posted was not answered by it.
SETTLE_S = 10.0
#: How long a DLL that refused the hold is not asked again: it was busy (a save still loads), or it
#: has no such hold. The game's AI answers a request within a game hour, and in the game of
#: 2027-01-01 one sent 30 s before the next try was lost to it (#1477).
BUSY_S, REFUSED_S = 5.0, 600.0
#: The hold is given up when the watch has not come round for this long (its thread died or hangs).
WATCH_S = 180.0
#: Game days between two comparisons with a save, after which one is asked for where none was
#: written, and after which the hold is given up without one. The engine's 30 days leave the
#: game's AI a week.
COMPARE_DAYS, ASK_SAVE_DAYS, UNCHECKED_DAYS = 5, 18, 23
#: A request this old in a save, which no line told of, is one the hold keeps from the AI: the AI
#: answers within an hour.
MISSED_DAYS = 2
#: A request first heard of this soon after the watch began, or after the date jumped this far (a save
#: was loaded), may be days old, and the line does not say: a save does (#1413).
FRESH_DAYS, JUMP_DAYS = 2, 10
#: Days between the first day seen and the next that mean a save was loaded, not that the game ran on:
#: looks up to 17 game days apart were seen in a fast game, and a request lives for 30.
LOAD_JUMP_DAYS = 30
#: How long after a save that could not be had another is asked for.
SAVE_RETRY_S = 60.0
#: The save's names that differ from the harness's.
SAVE_NAMES = {"transfert_spymaster": "transfer_spy_master"}


@dataclass
class Waiting:
    """A request the DLL reported, until the game says what became of it."""
    asked: cmdchannel.HeldRequest
    since: str
    at: float
    name: str = ""
    #: who sent it
    country: str = ""
    told: bool = False
    #: days after which it is let go; the last call sets it
    until: int = ANSWER_DAYS
    last_call: bool = False
    #: the answer posted, and when
    posted: str = ""
    posted_at: float = 0.0
    #: told from a save, not by the DLL's line (#1395)
    from_save: bool = False
    #: ``since`` is the day it was heard of, and it may be older (#1413)
    undated: bool = False
    #: the LLM was told that the day is being checked, and hears it when it is known
    checking: bool = False
    #: its terms are still to be read (#1421); then what the save said of them, until it is told
    reading: bool = False
    terms: str | None = None
    #: the last call said that they could not be read: it may be accepted without them
    blind: bool = False

    @property
    def unseen(self) -> bool:
        """Whether the LLM has still to see the terms: a person sees them before the accept button."""
        unasked = not self.told and (not self.name or self.name in person_requests.TERMS)
        return (self.reading or self.terms is not None or unasked) and not self.blind


@dataclass(frozen=True)
class News:
    """What :meth:`HeldRequestRoute.watch` has to say; ``wake`` when the LLM has to answer."""
    text: str
    wake: bool = False
    key: str = ""
    urgent: bool = True


class HeldRequestRoute(_Filter, RequestRoute):
    def __init__(self, tag: str, channel: Callable, indexes: Callable[[], dict[str, int]],
                 run_dir: Path, *, autosave: Path, person: str | None = None,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        #: request kind -> {"answer", "months"}: answers given before the request came
        self.intents: dict[str, dict] = {}
        self.person = (person or "").upper()          # '': nobody known plays
        self.autosave, self.save_wait_s = Path(autosave), save_wait_s
        self.waiting: dict[int, Waiting] = {}           # by the request's id
        self.let_go: list[int] = []                     # handles the game's AI may answer
        self._held_until = self._hold_after = float("-inf")
        self.heard: list[int] = []                      # ids the DLL's lines or a save told of
        #: ``(country, diplomacy_steer's word) -> "accept" | "refuse" | other``: the standing answers
        #: (deskcmd.DiplomacyRoute.answer_to)
        self.ahead: Callable[[str, str], str | None] = lambda country, action: None
        self._reading: threading.Thread | None = None
        self._forget_checks()
        #: what the game's AI answered without the LLM being asked (#1495), and the day of the last look
        self.unasked, self._looked = unasked.Unasked(tag.upper()), ""
        super().__init__(tag, channel, indexes, run_dir, **kw)

    def _forget_checks(self) -> None:
        #: when the watch last came round, and when a save last said that nothing was missed
        self._watched: float | None = None
        self._checked: tuple[str, float] | None = None
        self._save_after = self._read_after = float("-inf")
        #: the game day the watch began, or last saw the date jump; and the day it last saw
        self._steady = self._last_day = self._first_day = ""
        self._born = time.time()                        # an older save may be another game's
        #: why the hold is given up ('' while it is not)
        self.unsure = ""

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    # --- the hold (deskcmd._Filter sends it) ----------------------------------------------------

    def usable_hold(self) -> bool:
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        status = ((lay.get("ai_filter") or {}).get("requests") or {}).get("status")
        return self._usable(ANSWER) and (status == "confirmed" or (self.unproven and status == "static"))

    @property
    def exact(self) -> bool:
        """Whether the DLL holds requests for the LLM now."""
        return self._clock() < self._held_until

    def request_handles(self) -> list[int]:
        """What the country's filter list carries for this: the person as a sender, the kinds no
        order answers, and each request let go."""
        if self._clock() < self._hold_after or not self.usable_hold():
            return []
        silent = self._watched is not None and self._clock() - self._watched > WATCH_S
        if silent or self.unsure:       # nobody reads what is held: the AI answers (#1395)
            self._held_until = float("-inf")
            return []
        person = self.indexes().get(self.person)
        return [*([cmdchannel.af_sender(person)] if person else []),
                *(cmdchannel.af_kind(i) for i in person_requests.HELD_KINDS), *self.let_go]

    def holds_text(self) -> str:
        """Whose requests are held, as the log says it."""
        kinds = ", ".join(person_requests.KINDS[i] for i in person_requests.HELD_KINDS)
        return (f"{self.person}'s requests, nor " if self.person else "") + f"anybody's {kinds}"

    def held(self, until: float) -> None:
        self._held_until = until
        if self._watched is None:
            self._watched = self._clock()

    def unheld(self, busy: bool) -> None:
        self._held_until = float("-inf")
        self._hold_after = self._clock() + (BUSY_S if busy else REFUSED_S)

    # --- what is kept (beside the automatic responses) ------------------------------------------

    def _state(self) -> dict:
        return {**super()._state(), "intents": self.intents, "unasked": self.unasked.state()}

    def _take_state(self, raw: dict) -> None:
        super()._take_state(raw)
        self.unasked.take(raw.get("unasked") or {})
        self.intents = {k: dict(v) for k, v in (raw.get("intents") or {}).items()
                        if k in person_requests.RESPONSES}

    def _tick(self) -> list[str]:
        done = []
        for kind, intent in list(self.intents.items()):
            if "months" in intent:
                intent["months"] -= 1
                if intent["months"] <= 0:
                    del self.intents[kind]
                    done.append(f"the yes to {kind} given ahead (for {self.person}) has ended")
        if self.intents or done:
            self._write()
        return done + super()._tick()

    def reset(self) -> None:
        with self._lock:
            self.intents, self.waiting, self.let_go, self.heard = {}, {}, [], []
            self.unasked.reset()
            self._looked = ""
            self._forget_checks()
            super().reset()

    # --- the order --------------------------------------------------------------------------------

    def _answer_order(self, channel, args: dict, country: str, them: int) -> str:
        answer, kind = args["answer"], args.get("request")
        if not self.exact or (args.get("id") is None and country != self.person):
            if args.get("id") is not None:
                raise Refused("requests are not held for you now: the game's AI answers this one")
            return super()._answer_order(channel, args, country, them)
        self._hand_over(channel)
        if args.get("id") is not None:
            one = self.waiting.get(int(args["id"]))
            if one is None or one.posted or one.asked.sender != them:
                raise Refused(f"no request {args['id']} of {country} waits for your answer (answered, "
                              "withdrawn, or let go to the game's AI)")
            if kind and one.name and kind != one.name:
                raise Refused(f"request {args['id']} is {one.name}, not {kind}")
            if answer == "stop":
                self._let_go(one)
                return "the game's AI answers that request"
            if answer == "accept" and one.unseen:
                raise Refused(_UNSEEN.format(one.asked.id))
            self._post_answer(channel, one, answer)
            if country == self.person and self.intents.get(one.name, {}).get("answer") == "accept":
                # the promise is kept
                del self.intents[one.name]
                self._write()
            return f"{self._name(one)} (request {one.asked.id}) {_DONE[answer]}, as the popup's button does"
        if answer == "stop":
            self.intents.pop(kind, None)
            self._write()
            return "nothing is answered ahead any more: you are asked when they send it"
        now = [w for w in self.waiting.values()
               if w.name == kind and w.country == country and not w.posted]
        if answer == "accept" and (unseen := next((w for w in now if w.unseen), None)) is not None:
            raise Refused(_UNSEEN.format(unseen.asked.id))
        for one in now:
            self._post_answer(channel, one, answer)
        if now and answer == "accept":
            self.intents.pop(kind, None)
            self._write()
            return f"the request that waited is {_DONE[answer]}, as the popup's button does"
        self.intents[kind] = {"answer": answer, **({"months": person_requests.ACCEPT_MONTHS}
                                                   if answer == "accept" else {})}
        self._write()
        if answer == "refuse":
            return (("the request that waited is refused; " if now else "")
                    + f"your country says no to {country} each time they send it, and to nobody else")
        if kind in person_requests.TERMS:
            return (f"noted. {country} has to send it, and you are shown the terms before anything is "
                    "accepted")
        return (f"your country says yes the moment {country} sends it, once, and to nobody else; "
                f"{country} has to send the request")

    def _hand_over(self, channel) -> None:
        """Automatic responses set before the hold was on become answers given ahead: the engine
        would give them before the AI looks, and to every sender."""
        self._fresh(channel)
        for kind, was in list(self.standing.items()):
            self._clear(channel, kind)
            if not self.person:
                continue
            self.intents.setdefault(kind, {k: was[k] for k in ("answer", "months") if k in was})
            self._write()

    def _post_answer(self, channel, one: Waiting, answer: str) -> None:
        if not channel.class_tests_on():
            raise NotNow("the command DLL's check is not the engine's own on this thread (#542)", later=True)
        self._carry(channel, ANSWER, class_tests=True, recipient=self._index(self.tag),
                    request_type=one.asked.type, request_id=one.asked.id,
                    answer=ACCEPT if answer == "accept" else DECLINE)
        one.posted, one.posted_at = answer, self._clock()

    def _let_go(self, one: Waiting) -> None:
        self.waiting.pop(one.asked.id, None)
        self.let_go = [*self.let_go[-49:], one.asked.type | one.asked.id << 32]

    @staticmethod
    def _name(one: Waiting) -> str:
        return one.name or f"a request of kind {one.asked.kind:#x}"

    def unanswered(self) -> str:
        """The requests the LLM was told of and has not answered, in a few words each. Read without
        the lock: the watch has it while it posts an answer, which may wait its turn (#1521)."""
        return "; ".join(f"{w.country}'s {self._name(w)}, id {w.asked.id}"
                         for w in list(self.waiting.values()) if w.told and not w.posted)

    # --- the watch (the responder's tick) ---------------------------------------------------------

    def watch(self, today: str = "") -> list[News]:
        """Take in what the DLL reported, answer what was answered ahead, and say what the LLM has
        to answer. A request with contents asks the game for one save, because the DLL's report
        has the kind, the sender and the id but not the contents; others ask for none. The save may
        take a minute and a half, so nothing waits for it: the contents are said when they are
        read (#1421). What other countries ask is said together."""
        before = str(self.unasked.state())
        news = self._watch(today)
        if str(self.unasked.state()) != before:
            with self._lock:
                self._write()
        self._watched = self._clock()               # only a watch that came to its end counts
        return news

    def _watch(self, today: str) -> list[News]:
        channel = self.channel()
        with self._lock:
            self._see_day(today)
        if channel is None or not (self.exact or self.waiting or self.unsure):
            return self._look_unheld(today)
        with self._lock:
            news, ask = self._collect(channel, today)
        news += self._compare(channel, today)
        others: list[tuple[int, str]] = []
        for one in ask:
            with self._lock:
                if self.waiting.get(one.asked.id) is not one or one.posted:
                    continue
                days = self._days(one, today)
                if days >= LATEST_DAYS:
                    continue                                    # too late to ask: let go next time
                one.checking = one.undated
                one.reading = not one.name or one.name in person_requests.TERMS
                until = "" if one.undated else _until(one.since, days)
                mine = one.country == self.person
                promised = mine and self.intents.get(one.name, {}).get("answer") == "accept"
                said = person_requests.asked_text(one.country, one.asked.id, one.name, "",
                                                  until, promised, person=mine,
                                                  checking=one.undated, reading=one.reading)
                if mine:
                    news.append(News(said, wake=True, key=f"person_request|{one.asked.id}"))
                else:
                    others.append((one.asked.id, said))
        if others:
            news.append(News(" ".join(said for _i, said in others), wake=True, urgent=False,
                             key="request|" + ",".join(str(i) for i, _said in others)))
        self._read_waiting(channel)
        return news

    def _see_day(self, today: str) -> None:
        if not game_calendar.parse(today):
            return
        if not self._last_day or today < self._last_day:
            self.unasked.begin(today, earlier=bool(self._last_day))
            self._first_day = today
        elif self._first_day and today != self._first_day:
            # A loading game writes 1936.1.1, then the save's own day: what the save tells of the
            # time before it was loaded is no news, and no day went by without a check (#1495).
            if game_calendar.days_between(self._first_day, today) > LOAD_JUMP_DAYS:
                self.unasked.loaded(today)
                self._checked, self._looked = None, ""
            self.unasked.settle()
            self._first_day = ""
        if not self._last_day or not 0 <= game_calendar.days_between(self._last_day, today) <= JUMP_DAYS:
            self._steady = today
        self._last_day = today

    def _read_waiting(self, channel) -> None:
        """Read from a save asked for now what the DLL's lines do not say: the day a request was
        sent, where it may be older than the day it was heard of (#1413: after a load the game's 30
        days go on, and so must the LLM's), and the terms (#1421). On a thread of its own, as a save
        may take a minute and a half and the LLM was told of the request already."""
        if self._clock() < self._read_after or (self._reading is not None and self._reading.is_alive()):
            return
        ids = [w.asked.id for w in self.waiting.values() if (w.undated or w.reading) and not w.posted]
        if not ids:
            return
        born = self._born

        def run() -> None:
            try:
                # #1572: a save asked for after the newest of these requests was heard of
                text = save_for(self, channel, after=getattr(self, "_heard", None))
            except Exception as exc:  # noqa: BLE001 - asked again; the last call says what is missing
                self._read_after = self._clock() + SAVE_RETRY_S
                self._log(f"requests {self.tag}: no save to read the waiting requests in: {exc}")
                text = ""
            if self._born != born:                          # another save was loaded meanwhile
                return
            if text:
                self._redate(text, ids)
                self._read_terms(text, ids)

        self._reading = threading.Thread(target=run, daemon=True, name=f"request-reads-{self.tag}")
        self._reading.start()

    def _read_terms(self, text: str, ids: list[int]) -> None:
        """Keep the terms of ``ids`` from a save's text for the next look. One the save does not
        show, or whose terms cannot be read, is looked for in another save."""
        for one in [w for i in ids if (w := self.waiting.get(i)) is not None and w.reading]:
            try:
                name, terms = person_requests.terms(text, self.tag, one.asked.id)
            except Exception as exc:  # noqa: BLE001 - asked again; the last call says it
                self._log(f"requests {self.tag}: the terms of request {one.asked.id} were not read: {exc}")
                name = ""
            if not name:
                self._read_after = self._clock() + SAVE_RETRY_S
                continue
            with self._lock:
                one.name, one.reading = one.name or name, False
                one.terms = terms or "the save shows no terms"

    def _redate(self, text: str, ids: list[int] | None = None) -> None:
        """Take the day each waiting request (of ``ids``, when given) was sent from a save's text."""
        sent = {row.id: row.date for row in person_requests.incoming(text, self.tag) if row.date}
        with self._lock:
            for one in [w for w in self.waiting.values() if ids is None or w.asked.id in ids]:
                one.since, one.undated = sent.get(one.asked.id, one.since), False

    def _collect(self, channel, today: str) -> tuple[list[News], list[Waiting]]:
        news: list[News] = []
        indexes = self.indexes()
        person = indexes.get(self.person)
        tags = {i: t for t, i in indexes.items()}
        if self.exact and self.standing:
            self._try(news, "the automatic responses", lambda: self._hand_over(channel))
        for asked in channel.requests(self._index(self.tag)):
            if asked.answer == 0 and asked.sender != person \
                    and asked.kind not in person_requests.HELD_KINDS:
                continue
            handle = asked.type | asked.id << 32
            self._hear(asked.id)
            one = self.waiting.get(asked.id)
            if asked.answer == 0:
                if one is None and handle not in self.let_go:
                    self._heard = save_guard.now()      # #1572: no older save shows this one
                    self.waiting[asked.id] = Waiting(asked, today, self._clock(),
                                                     person_requests.KINDS.get(asked.kind, ""),
                                                     tags.get(asked.sender, ""),
                                                     undated=self._may_be_old(today))
                continue
            self.let_go = [h for h in self.let_go if h != handle]
            if one is not None:
                del self.waiting[asked.id]
                what = f"{one.country}'s {self._name(one)}"
                self.unasked.heard(one.country, one.since)
                news.append(News(_settled(what, asked, one.posted) if one.told or one.posted else
                                 f"{what} (request {asked.id}) is over before you could be asked: your "
                                 "country's AI answered it, or they withdrew it"))
        ask = []
        for one in list(self.waiting.values()):
            if one.posted:
                # the DLL says at once when a request it watches is answered or gone
                if self._clock() - one.posted_at > SETTLE_S:
                    self._let_go(one)
                    if one.from_save:       # no line told of the request, so none tells of its end
                        continue
                    news.append(News(f"{one.country}'s {self._name(one)} still waits after your answer: "
                                     "the game's AI answers it", wake=True,
                                     key=f"person_request|{one.asked.id}|left"))
                continue
            mine = one.country == self.person
            intent = (self.intents.get(one.name, {}).get("answer") if mine else
                      self.ahead(one.country, person_requests.STEER_NAMES.get(one.name, one.name)))
            # a standing answer is for the kind, contents or not, as the game's AI would give it
            unseen = mine and one.name in person_requests.TERMS
            if intent == "refuse" or (intent == "accept" and not unseen):
                if self._try(news, f"the answer to {self._name(one)}",
                             lambda one=one, intent=intent: self._post_answer(channel, one, intent)):
                    if intent == "accept" and mine:
                        del self.intents[one.name]
                        self._write()
                    news.append(News(f"{one.country}'s {self._name(one)} was {_DONE[intent]}, as you "
                                     "said ahead"))
                    self.unasked.heard(one.country, one.since)
                    continue
            days = self._days(one, today)
            if one.checking and not one.undated:
                one.checking = False
                if days < LAST_CALL_DAYS and game_calendar.parse(one.since):    # else the lines below say it
                    news.append(News(f"{one.country}'s {self._name(one)} (request {one.asked.id}) was sent "
                                     f"on {one.since}: it waits for you until {_until(one.since, days)}"))
            if one.terms is not None:
                mine, terms, one.terms = one.country == self.person, one.terms, None
                who, ident = one.country, one.asked.id
                news.append(News(f"{who}'s {self._name(one)} (request {ident}): terms: {terms}. Answer it if "
                                 f"you have not: answer_request country {who} id {ident}, accept or refuse",
                                 wake=True, urgent=mine, key=f"person_request|{ident}|terms"))
            if not one.told:
                one.told = True
                self.unasked.heard(one.country, one.since)
                ask.append(one)
            elif days >= LAST_CALL_DAYS and not one.last_call and days < LATEST_DAYS:
                one.last_call = True
                one.until = _ends_after(days)
                one.blind = one.reading
                blind = ("Its terms could not be read, so you would accept without having seen them. "
                         if one.blind else "")
                news.append(News(
                    f"{one.country}'s {self._name(one)} (request {one.asked.id}) still waits for your "
                    f"answer after {days} days. {blind}Last call: answer_request country {one.country} id "
                    f"{one.asked.id}, accept or refuse, within {one.until - days} days, or the game's "
                    "AI answers it", wake=True, key=f"person_request|{one.asked.id}|last"))
            elif days >= one.until:
                self._let_go(one)
                news.append(News(f"{one.country}'s {self._name(one)} waited {days} days for you: "
                                 "the game's AI answers it now"))
        return news, ask

    def _may_be_old(self, today: str) -> bool:
        return bool(game_calendar.parse(today)) and (
            game_calendar.days_between(self._steady, today) < FRESH_DAYS)

    def _hear(self, ident: int) -> None:
        if ident not in self.heard:
            self.heard = [*self.heard[-199:], ident]

    def _compare(self, channel, today: str) -> list[News]:
        """Hold what the lines said against a save's own list (#1395): a request no line told of
        waits for the LLM from now on, and the hold is given up while there is no save to say."""
        now, dated = self._clock(), bool(game_calendar.parse(today))
        since = self._checked
        if since is None or (dated and game_calendar.parse(since[0]) and since[0][:10] > today[:10]):
            self._checked = (today, now)            # the hold's first day, or an earlier save loaded
            return []
        days = (game_calendar.days_between(since[0], today) if dated and game_calendar.parse(since[0])
                else int((now - since[1]) / DAY_S))
        if days < COMPARE_DAYS:
            return []
        news: list[News] = []
        text = self._newer_save(since[0], today)
        if not text and days >= ASK_SAVE_DAYS and now >= self._save_after:
            self._save_after = now + SAVE_RETRY_S
            try:
                text = self._save(channel)
            except Exception as exc:  # noqa: BLE001 - without a save the hold ends below
                self._log(f"requests {self.tag}: no save to compare the held requests with: {exc}")
        if text:
            self._checked = (person_requests.save_date(text) or today, now)
            self._redate(text)
            missed = self._missed(text)
            if self.unsure:
                self.unsure = ""
                news.append(News("requests are held for you again"))
            news += self._unasked_news(text)
            self._looked = today
            if missed:
                self._log(f"requests {self.tag}: the command DLL's lines did not tell of request(s) "
                          f"{', '.join(map(str, missed))}: read from a save")
        elif days >= UNCHECKED_DAYS and not self.unsure:
            self.unsure = f"no save has shown for {days} days that no request was missed"
            news.append(News(f"the game's AI answers requests again: {self.unsure}"))
        return news

    def _newer_save(self, since: str, today: str) -> str:
        """The text of this game's newest save, when it is later than ``since``; else ''."""
        from . import fresh_save

        return fresh_save.read_newer(self.autosave.parent, since, today, self._born)

    def _missed(self, text: str) -> list[int]:
        """Put the requests in ``text`` that wait unheard among those the LLM is told of."""
        out, indexes, date = [], self.indexes(), person_requests.save_date(text)
        with self._lock:
            for row in person_requests.incoming(text, self.tag):
                handle = row.type | row.id << 32
                if row.id in self.heard or handle in self.let_go or row.sender not in indexes:
                    continue
                if not (date and row.date) or game_calendar.days_between(row.date, date) < MISSED_DAYS:
                    continue
                name = SAVE_NAMES.get(row.kind, row.kind)
                self._hear(row.id)
                self.waiting[row.id] = Waiting(
                    cmdchannel.HeldRequest(self._index(self.tag), indexes[row.sender],
                                           person_requests.RESPONSES.get(name, 0), row.type, row.id, 0),
                    row.date, self._clock(), name, row.sender, from_save=True)
                out.append(row.id)
        return out

    def _look_unheld(self, today: str) -> list[News]:
        """While nothing is held: look every COMPARE_DAYS, in a save that is there, at what the game's
        AI answered meanwhile. No save is asked for."""
        if not game_calendar.parse(today):
            return []
        if not self._looked or self._looked > today:
            self._looked = today
        if game_calendar.days_between(self._looked, today) < COMPARE_DAYS:
            return []
        text = self._newer_save(self._looked, today)
        if not text:
            return []
        self._looked = today
        return self._unasked_news(text)

    def _unasked_news(self, text: str) -> list[News]:
        with self._lock:
            said = self.unasked.check(text, {w.country for w in self.waiting.values()})
        return [News(said)] if said else []

    def _try(self, news: list[News], what: str, do: Callable[[], None]) -> bool:
        try:
            do()
            return True
        except (Refused, NotNow) as exc:
            said = f"{what}: {exc}"
            if said not in self._said:
                self._said.add(said)
                news.append(News(said))
            return False

    def _days(self, one: Waiting, today: str) -> int:
        """How many game days ``one`` has waited."""
        if game_calendar.parse(one.since) and game_calendar.parse(today):
            return game_calendar.days_between(one.since, today)
        return int((self._clock() - one.at) / DAY_S)


_UNSEEN = ("the terms of request {} are still being read. You are told them as soon as they are in: decide "
           "then. A refusal goes through at once")
_DONE = {"accept": "accepted", "refuse": "refused"}


def _ends_after(days: int) -> int:
    """The day a request that has waited ``days`` goes to the game's AI when it is told of now."""
    return min(LATEST_DAYS, max(ANSWER_DAYS, days + GRACE_DAYS))


def _until(since: str, days: int) -> str:
    return game_calendar.add_days(since, _ends_after(days)) if game_calendar.parse(since) else ""


def _settled(name: str, asked, posted: str) -> str:
    if asked.answer == -1:
        return f"{name} (request {asked.id}) is gone" + (f" after you {_DONE[posted]} it" if posted
                                                         else ": withdrawn or lapsed")
    said = "refused" if asked.answer == DECLINE else "accepted"
    return f"{name} (request {asked.id}) was {said}" + (" by your answer" if posted else " by the game")
