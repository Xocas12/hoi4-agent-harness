"""A person's request to an LLM's country, answered by the LLM (#1294).

The game's AI answers a request within a game hour. For a country an LLM plays, the command DLL
holds back that one answer, to the person's requests alone (the AI filter of #1275 with the
request's class and the person as the sender), and logs each request it held back. This route then
answers with the command the popup's own buttons post (``CIncomingDiplomaticActionActingCommand``:
accept or decline that request), so the person gets the game's ordinary answer and nothing else.

What becomes of a request:

* an answer given ahead for its kind is posted at once: a refusal stands, an acceptance is used
  once. A request with contents (:data:`person_requests.TERMS`) is never accepted unseen;
* any other wakes the LLM with who asks, what, the terms and how long it has;
* one the LLM leaves for :data:`ANSWER_DAYS` game days is let go, and the game's AI answers it. So
  is one whose answer could not be given. If the harness dies the DLL's lease ends within
  ``FILTER_LEASE_S`` seconds and the AI answers all of them, as it does without this.

While the hold is not on (no DLL, a DLL without it, a person not known), ``answer_request`` is
carried the older way: :class:`deskcmd.RequestRoute`, the matching proposal or the automatic
response."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import cmdchannel, game_calendar, person_requests
from .deskcmd import SAVE_WAIT_S, EventRoute, Refused, RequestRoute, _Filter
from .prodcmd import NotNow

ANSWER = "CIncomingDiplomaticActionActingCommand"
DECLINE, ACCEPT = 1, 2
#: The engine drops a request after 30 days; the game's AI gets the last of them.
ANSWER_DAYS = 25
#: The same in seconds, where the game's date is not known.
ANSWER_S = 300.0
#: A request still waiting this long after its answer was posted was not answered by it.
SETTLE_S = 10.0
#: How long a DLL that refused the hold is not asked again: it was busy, or it has no such hold.
BUSY_S, REFUSED_S = 60.0, 600.0


@dataclass
class Waiting:
    """A person's request the DLL reported, until the game says what became of it."""
    asked: cmdchannel.HeldRequest
    since: str
    at: float
    name: str = ""
    told: bool = False
    #: the answer posted, and when
    posted: str = ""
    posted_at: float = 0.0


@dataclass(frozen=True)
class News:
    """What :meth:`HeldRequestRoute.watch` has to say; ``wake`` when the LLM has to answer."""
    text: str
    wake: bool = False
    key: str = ""


class HeldRequestRoute(_Filter, RequestRoute):
    def __init__(self, tag: str, channel: Callable, indexes: Callable[[], dict[str, int]],
                 run_dir: Path, *, person: str, autosave: Path, save_wait_s: float = SAVE_WAIT_S, **kw):
        #: request kind -> {"answer", "months"}: answers given before the request came
        self.intents: dict[str, dict] = {}
        self.person = person.upper()
        self.autosave, self.save_wait_s = Path(autosave), save_wait_s
        self.waiting: dict[int, Waiting] = {}           # by the request's id
        self.let_go: list[int] = []                     # handles the game's AI may answer
        self._held_until = self._hold_after = float("-inf")
        super().__init__(tag, channel, indexes, run_dir, **kw)

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    # --- the hold (deskcmd._Filter sends it) ----------------------------------------------------

    def usable_hold(self) -> bool:
        lay = self.layouts if self.layouts is not None else cmdchannel.load_layouts()
        status = ((lay.get("ai_filter") or {}).get("requests") or {}).get("status")
        return self._usable(ANSWER) and (status == "confirmed" or (self.unproven and status == "static"))

    @property
    def exact(self) -> bool:
        """Whether the DLL holds the person's requests for the LLM now."""
        return self._clock() < self._held_until

    def request_handles(self) -> list[int]:
        """What the country's filter list carries for this: the person as a sender, and each
        request let go."""
        person = self.indexes().get(self.person)
        if not person or self._clock() < self._hold_after or not self.usable_hold():
            return []
        return [cmdchannel.af_sender(person), *self.let_go]

    def held(self, until: float) -> None:
        self._held_until = until

    def unheld(self, busy: bool) -> None:
        self._held_until = float("-inf")
        self._hold_after = self._clock() + (BUSY_S if busy else REFUSED_S)

    # --- what is kept (beside the automatic responses) ------------------------------------------

    def _state(self) -> dict:
        return {**super()._state(), "intents": self.intents}

    def _take_state(self, raw: dict) -> None:
        super()._take_state(raw)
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
            self.intents, self.waiting, self.let_go = {}, {}, []
            super().reset()

    # --- the order --------------------------------------------------------------------------------

    def _answer_order(self, channel, args: dict, country: str, them: int) -> str:
        answer, kind = args["answer"], args.get("request")
        if not self.exact or country != self.person:
            if args.get("id") is not None:
                raise Refused("requests are not held for you now: the game's AI answers this one")
            return super()._answer_order(channel, args, country, them)
        self._hand_over(channel)
        if args.get("id") is not None:
            one = self.waiting.get(int(args["id"]))
            if one is None or one.posted:
                raise Refused(f"no request {args['id']} of {country} waits for your answer (answered, "
                              "withdrawn, or let go to the game's AI)")
            if kind and one.name and kind != one.name:
                raise Refused(f"request {args['id']} is {one.name}, not {kind}")
            if answer == "stop":
                self._let_go(one)
                return "the game's AI answers that request"
            self._post_answer(channel, one, answer)
            if self.intents.get(one.name, {}).get("answer") == "accept":        # the promise is kept
                del self.intents[one.name]
                self._write()
            return f"{self._name(one)} (request {one.asked.id}) {_DONE[answer]}, as the popup's button does"
        if answer == "stop":
            self.intents.pop(kind, None)
            self._write()
            return "nothing is answered ahead any more: you are asked when they send it"
        now = [w for w in self.waiting.values() if w.name == kind and not w.posted]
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

    # --- the watch (the responder's tick) ---------------------------------------------------------

    def watch(self, today: str = "") -> list[News]:
        """Take in what the DLL reported, answer what was answered ahead, and say what the LLM has
        to answer. A request with contents asks the game for one save, because the DLL's report
        has the kind, the sender and the id but not the contents; others ask for none."""
        channel = self.channel()
        if channel is None or not (self.exact or self.waiting):
            return []
        with self._lock:
            news, ask = self._collect(channel, today)
        for one in ask:
            terms = self._terms(channel, one)
            with self._lock:
                if self.waiting.get(one.asked.id) is not one or one.posted:
                    continue                                    # answered while the save was read
                promised = self.intents.get(one.name, {}).get("answer") == "accept"
                news.append(News(person_requests.asked_text(
                    self.person, one.asked.id, one.name, terms, _until(one.since), promised),
                    wake=True, key=f"person_request|{one.asked.id}"))
        return news

    def _collect(self, channel, today: str) -> tuple[list[News], list[Waiting]]:
        news: list[News] = []
        person = self._index(self.person)
        if self.exact and self.standing:
            self._try(news, "the automatic responses", lambda: self._hand_over(channel))
        for asked in channel.requests(self._index(self.tag)):
            if asked.sender != person:
                continue
            handle = asked.type | asked.id << 32
            one = self.waiting.get(asked.id)
            if asked.answer == 0:
                if one is None and handle not in self.let_go:
                    self.waiting[asked.id] = Waiting(asked, today, self._clock(),
                                                     person_requests.KINDS.get(asked.kind, ""))
                continue
            self.let_go = [h for h in self.let_go if h != handle]
            if one is not None:
                del self.waiting[asked.id]
                news.append(News(_settled(self._name(one), asked, one.posted)))
        ask = []
        for one in list(self.waiting.values()):
            if one.posted:
                # the DLL says at once when a request it watches is answered or gone
                if self._clock() - one.posted_at > SETTLE_S:
                    self._let_go(one)
                    news.append(News(f"{self.person}'s {self._name(one)} still waits after your answer: "
                                     "the game's AI answers it", wake=True,
                                     key=f"person_request|{one.asked.id}|left"))
                continue
            intent = self.intents.get(one.name, {}).get("answer")
            if intent == "refuse" or (intent == "accept" and one.name not in person_requests.TERMS):
                if self._try(news, f"the answer to {self._name(one)}",
                             lambda one=one, intent=intent: self._post_answer(channel, one, intent)):
                    if intent == "accept":
                        del self.intents[one.name]
                        self._write()
                    news.append(News(f"{self.person}'s {self._name(one)} was {_DONE[intent]}, as you "
                                     "said ahead"))
                    continue
            if self._over(one, today):
                self._let_go(one)
                news.append(News(f"{self.person}'s {self._name(one)} waited {ANSWER_DAYS} days for you: "
                                 "the game's AI answers it now"))
            elif not one.told:
                one.told = True
                ask.append(one)
        return news, ask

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

    def _over(self, one: Waiting, today: str) -> bool:
        if game_calendar.parse(one.since) and game_calendar.parse(today):
            return game_calendar.days_between(one.since, today) >= ANSWER_DAYS
        return self._clock() - one.at >= ANSWER_S

    def _terms(self, channel, one: Waiting) -> str:
        """What the request holds, from a save asked for now; '' where its kind says it all."""
        if one.name and one.name not in person_requests.TERMS:
            return ""
        try:
            name, terms = person_requests.terms(self._save(channel), self.tag, one.asked.id)
        except Exception as exc:  # noqa: BLE001 - asked without them, and said
            self._log(f"requests {self.tag}: the terms of request {one.asked.id} were not read: {exc}")
            return "the terms could not be read"
        one.name = one.name or name
        return terms or "the save shows no terms"


_DONE = {"accept": "accepted", "refuse": "refused"}


def _until(since: str) -> str:
    return game_calendar.add_days(since, ANSWER_DAYS) if game_calendar.parse(since) else ""


def _settled(name: str, asked, posted: str) -> str:
    if asked.answer == -1:
        return f"{name} (request {asked.id}) is gone" + (f" after you {_DONE[posted]} it" if posted
                                                         else ": withdrawn or lapsed")
    said = "refused" if asked.answer == DECLINE else "accepted"
    return f"{name} (request {asked.id}) was {said}" + (" by your answer" if posted else " by the game")
