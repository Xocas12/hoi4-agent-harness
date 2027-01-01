"""The one check every order passes before it leaves the harness (docs/team-play.md, "The gate").

:meth:`Gate.send` wraps the sending: it checks the order, notes it in the ledger, lets it go, and
notes what became of it. The live queue asks again (:meth:`Gate.may_post`) right before it writes
to the game. Who orders comes from the turn in force on this thread (:meth:`Gate.acting`); an order
with no turn behind it (a standing rule, the decision desk, a re-post) belongs to its rule's author
or to the owner of its area.
"""

from __future__ import annotations

import contextlib
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from . import ledger as L
from .budget import Budget
from .roster import HARNESS, HEAD, PERSON
from .state import StateError, TeamState, date_text

#: How old a turn's picture may be, in game days, by area (units and wings first).
STALE_DAYS = {"fronts": 30, "micro": 30, "air": 30, "navy": 30, "raids": 60, "intelligence": 60,
              "diplomacy": 60}
STALE_DAYS_ELSE = 90
#: Orders that add something each time they run: the same one again within this many game days is a
#: repeat, unless its arguments differ.
ADDS = frozenset({"queue_construction", "queue_province_building", "add_production_line",
                  "recruit_operative", "hire_operative", "recruit_scientist", "plan_raid",
                  "prepare_operation", "design_division_template", "design_equipment",
                  "trade_resource"})
ADDS_DAYS = 7
#: An order that may or may not have reached the game blocks its repeat this many game days: by then
#: a save has shown it or not.
UNKNOWN_DAYS = 30
#: How long an object the person changed by hand is theirs.
HAND_DAYS = 60


@dataclass
class Turn:
    """One turn's right to order: what was true when its picture was made."""

    member: str
    id: str
    timeline: int
    hour: int | None
    epochs: dict[str, int]
    stamp: int
    change: int
    job: str = ""
    #: An urgent turn stands in for every owner of its alerts.
    also: tuple[str, ...] = ()
    #: The goal in force when it began.
    goal: str | None = None
    ended: bool = False
    #: What the gate said to this turn, for its report.
    refused: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Verdict:
    ok: bool
    why: str = ""
    code: str = ""
    member: str = ""
    areas: tuple[str, ...] = ()
    cost: dict = field(default_factory=dict)
    objects: tuple[str, ...] = ()


def objects_of(order: dict) -> tuple[str, ...]:
    """What the order changes, as ids shared with ``hands`` (the person's own changes). An order
    whose object cannot be named is only compared as a whole."""
    name = str(order.get("name") or "")
    args = order.get("arguments") or {}

    def ids(*keys: str) -> list[str]:
        out: list[str] = []
        for key in keys:
            value = args.get(key)
            for v in value if isinstance(value, (list, tuple)) else [value]:
                if v is not None and str(v).strip():
                    out.append(str(v).strip().lower())
        return out

    if name == "wing_order":
        return tuple(f"wing:{i}" for i in ids("wing", "wings"))
    if name == "fleet_order":
        return tuple(f"fleet:{i}" for i in ids("task_force", "task_forces", "fleet"))
    if name in ("set_line_factories", "move_line", "close_line"):
        return tuple(f"line:{i}" for i in ids("equipment", "line"))
    if name == "set_research":
        return tuple(f"tech:{i}" for i in ids("technology", "tech"))
    if name in ("set_template", "edit_template", "design_division_template"):
        return tuple(f"template:{i}" for i in ids("template", "name"))
    if name == "change_law":
        return tuple(f"law:{i}" for i in ids("law_type", "law"))
    if name in ("hire_advisor", "fire_advisor"):
        return tuple(f"advisor:{i}" for i in ids("advisor", "advisor_id", "character"))
    if name in ("take_decision", "press"):
        return tuple(f"decision:{i}" for i in ids("decision_id", "decision", "item"))
    if name in ("set_front_order", "front_intent"):
        return tuple(f"state:{i}" for i in ids("state"))
    if name == "unit_order":
        return tuple(f"division:{i}" for i in ids("division"))
    if name in ("set_army_plan", "army_order"):
        return tuple(f"army:{i}" for i in ids("army"))
    return ()


class Gate:
    def __init__(self, state: TeamState, ledger: L.Ledger, budget: Budget, *,
                 areas_of: Callable[[str, dict | None], tuple[str, ...]] | None = None,
                 price: Callable[[dict], dict | None] | None = None,
                 seat_refusal: Callable[[str, dict | None], str | None] | None = None,
                 log: Callable[[str], None] | None = None, hand_days: int = HAND_DAYS,
                 clock: Callable[[], float] = time.time):
        self.state, self.ledger, self.budget = state, ledger, budget
        self._areas_of = areas_of or kind_areas
        self._price = price or (lambda order: {})
        self._seat_refusal = seat_refusal
        self.hand_days = hand_days
        self.clock = clock
        self._log = log or (lambda text: None)
        self._here = threading.local()
        self._turns = 0
        #: (order row, words) told when an order's state changes: the crew tells its member.
        self.listeners: list[Callable[[dict, str], None]] = []
        self._changes = 0
        #: object -> (change number, member) of the last admitted order on it.
        self._touched: dict[str, tuple[int, str]] = {}
        #: Orders whose sending has not returned yet, and per order what its queue items came to:
        #: one order can be several posts (an event answer's), and is settled when all are.
        self._sending: set[str] = set()
        self._outs: dict[str, dict[str, object]] = {}
        self._books = threading.RLock()
        self._recover()

    # --- after a restart -------------------------------------------------------------------------

    def _recover(self) -> None:
        """What a dead process left. An order being written then may or may not have arrived: it
        is not sent again. One accepted and never queued did not go out."""
        self.recovered: list[dict] = []
        self._stale_items: set[str] = set()
        for row in self.ledger.rows(L.POSTING):
            self._stale_items.update(row.get("items") or [])
            self.recovered.append(self.ledger.write(
                row["id"], state=L.UNKNOWN, why="the harness stopped while this was being sent"))
        for row in self.ledger.rows(L.ACCEPTED):
            self.ledger.write(row["id"], state=L.CANCELLED,
                              why="the harness stopped before this was sent")
        last = max((r.get("posted_hour") or r.get("hour") or 0
                    for r in self.ledger.rows(timeline=self.state.timeline)), default=0)
        if last and (self.state.hour is None or last > self.state.hour):
            self.state.data["hour"] = last       # so an earlier save loaded meanwhile is noticed

    # --- turns -----------------------------------------------------------------------------------

    def begin(self, member: str, *, also: Iterable[str] = (), job: str = "") -> Turn:
        """A turn starts: its picture of the game is made after this."""
        s = self.state
        with s.lock:
            self._turns += 1
            goal = s.goal(member)
            return Turn(member, f"t{int(self.clock())}-{self._turns}", s.timeline, s.hour,
                        {a: s.epoch(a) for a in s.data["areas"]}, s.stamp(member), self._changes,
                        job=job or f"j{self._turns}", also=tuple(also),
                        goal=goal["id"] if goal else None)

    @contextlib.contextmanager
    def acting(self, turn: Turn | None):
        """Orders sent on this thread meanwhile are ``turn``'s."""
        before = getattr(self._here, "turn", None)
        self._here.turn = turn
        try:
            yield turn
        finally:
            self._here.turn = before

    @property
    def turn(self) -> Turn | None:
        return getattr(self._here, "turn", None)

    # --- the check -------------------------------------------------------------------------------

    def author(self, order: dict, rule: str | None, turn: Turn | None) -> str:
        if turn is not None:
            return turn.member
        known = self.state.data["rules"].get(str(rule)) if rule is not None else None
        if known:
            return known["member"]
        areas = self._areas_of(str(order.get("name")), order.get("arguments"))
        return self.state.owner(areas[0]) if areas else self.state.owner("strategy")

    def check(self, order: dict, rule: str | None = None, turn: Turn | None = None,
              *, dry: bool = False, priced: bool = True, direct: bool = False) -> Verdict:
        """Whether ``order`` may go out now. ``dry``: asked while a turn drafts (the ledger's
        repeat check is left out: nothing was sent). ``priced`` False: the money is not looked at.
        ``direct``: the route does the thing itself whatever the order's kind."""
        s = self.state
        name = str(order.get("name") or "")
        args = order.get("arguments") if isinstance(order.get("arguments"), dict) else None
        cost = self._cost(order) if priced else {}      # compiles the order: not under the lock
        with s.lock:
            member = self.author(order, rule, turn)
            areas = tuple(self._areas_of(name, args)) or ("strategy",)
            objects = objects_of(order)

            def no(code: str, why: str, cost: dict | None = None) -> Verdict:
                return Verdict(False, why, code, member, areas, cost or {}, objects)

            if self._seat_refusal is not None and not direct:
                why = self._seat_refusal(name, args)
                if why:
                    return no("seat", why)
            who = {member, *(turn.also if turn is not None else ())}
            area = next((a for a in areas if s.owner(a) in who), None)
            known = s.data["rules"].get(str(rule)) if rule is not None and turn is None else None
            if area is None and known is not None:
                # a standing rule runs on while somebody stands in for its author
                area = next((a for a in areas if s.base_owner(a) == member
                             and s.owner(a) != PERSON), None)
            if area is None or s.owner(area) == PERSON:     # an order with no author is the area's
                owner = s.owner(area or areas[0])
                if owner == PERSON:
                    return no("owner", f"{areas[0]} is the person's own: they run it themselves")
                return no("owner", f"{areas[0]} is run by {owner}, not by {member}; ask them "
                                   f"(team do=ask to={owner})")
            if turn is not None:
                if turn.ended:
                    return no("ended", "this turn was given up and another took its place")
                if turn.timeline != s.timeline:
                    return no("timeline", "an earlier save was loaded since this turn began")
                if turn.epochs.get(area) != s.epoch(area):
                    return no("moved", f"{area} changed hands since this turn began")
                if turn.stamp != s.stamp(turn.member):
                    return no("overruled", "the head overruled this turn")
                limit = STALE_DAYS.get(area, STALE_DAYS_ELSE)
                if turn.hour is not None and s.hour is not None \
                        and s.hour - turn.hour > limit * 24:
                    return no("stale", f"the picture this turn worked from is {(s.hour - turn.hour) // 24} "
                                       f"game days old (at most {limit} for {area}); look again")
                for thing in objects:
                    seen = self._touched.get(thing)
                    if seen is not None and seen[0] > turn.change and not (
                            seen[1] == turn.id):
                        return no("changed", f"{thing.replace(':', ' ')} was ordered by another turn "
                                             "since this one began; look again")
            for thing in objects:
                row = s.data["held"].get(thing)
                if row and (row["until"] is None or s.hour is None or row["until"] > s.hour):
                    return no("hand", f"{thing.replace(':', ' ')} was changed, not by you, on "
                                      f"{date_text(row['hour'])}; it stays as it is until "
                                      f"{date_text(row['until'])} or until the person releases it")
            if not dry:
                again = self._repeat(order, member, turn)
                if again:
                    return no("repeat", again)
            why = self.budget.refusal(member, name, cost)
            if why:
                return no("budget", why, cost)
            return Verdict(True, "", "", member, areas, cost, objects)

    def _cost(self, order: dict) -> dict:
        try:
            return {k: float(v) for k, v in (self._price(order) or {}).items() if float(v) > 0}
        except Exception as exc:  # noqa: BLE001 - an unknown price is the game's to refuse
            self._log(f"team: price of {order.get('name')}: {type(exc).__name__}: {exc}")
            return {}

    def _repeat(self, order: dict, member: str, turn: Turn | None) -> str | None:
        same, now = L.canonical(order), self.state.hour
        for row in reversed(self.ledger.rows(timeline=self.state.timeline)):
            if row.get("text") != same or row.get("member") != member:
                continue
            what = f"the same order ({row['id']}) "
            if row["state"] in L.OPEN:
                return what + "is already on its way"
            at = row.get("posted_hour") if row.get("posted_hour") is not None else row.get("hour")
            days = (now - at) / 24 if now is not None and at is not None else 0
            if row["state"] == L.UNKNOWN and days < UNKNOWN_DAYS:
                return (what + f"of {date_text(at)} may or may not have reached the game; "
                               "wait for a save that shows it")
            if turn is None:
                continue
            if row["state"] in (L.POSTED, L.SHOWN):
                if row.get("job") == turn.job and row.get("turn") != turn.id:
                    return what + "went out in the first try of this turn"
                if str(order.get("name")) in ADDS and days < ADDS_DAYS and row.get("turn") != turn.id:
                    return (what + f"went out on {date_text(at)} and would be done twice; to have "
                                   "it twice, change the amount")
        return None

    # --- sending ---------------------------------------------------------------------------------

    def send(self, order: dict, rule: str | None, go: Callable[[], object], refused: Callable,
             direct: bool = False):
        """Check, note, ``go()``, note the result. ``refused(text, again)`` makes the answer of an order
        that does not go out. An order sent from inside another (a route's fallback to the mod, an
        event answer's posts) is part of it."""
        if getattr(self._here, "inside", False):
            return go()
        turn = self.turn
        s = self.state
        try:
            with s.lock:
                verdict = self.check(order, rule, turn, direct=direct)
                row = None
                if verdict.ok:
                    if verdict.cost:
                        with s.change():
                            self.budget.use(verdict.member, verdict.cost)
                    self._changes += 1
                    for thing in verdict.objects:
                        self._touched[thing] = (self._changes, turn.id if turn else "")
                    row = self.ledger.new(
                        state=L.POSTING, member=verdict.member, order=order,
                        text=L.canonical(order), rule=rule, turn=turn.id if turn else None,
                        job=turn.job if turn else None, goal=turn.goal if turn else
                        (s.goal(verdict.member) or {}).get("id"), cost=verdict.cost,
                        areas=list(verdict.areas), objects=list(verdict.objects), hour=s.hour,
                        timeline=s.timeline)
        except (StateError, L.LedgerError) as exc:
            # an order that cannot be noted could be sent twice
            self._log(f"team {s.tag}: {exc}; {order.get('name')} was not sent")
            return refused(f"{order.get('name')} was not sent: {exc}", True)
        if row is None:
            self.note_refused(order, rule, turn, verdict)
            # money that is short now may be there later: a rule tries again then
            return refused(f"{order.get('name')} refused: {verdict.why}", verdict.code == "budget")
        s.journal("order", id=row["id"], member=verdict.member, order=order, rule=rule,
                  goal=row.get("goal"), cost=verdict.cost)
        self._here.inside, self._here.row = True, row["id"]
        self._sending.add(row["id"])
        try:
            out = go()
        except BaseException as exc:
            self._sending.discard(row["id"])
            self._mark(row["id"], L.UNKNOWN, why=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            self._here.inside, self._here.row = False, None
        self.note_result(row["id"], out)
        return out

    def note_refused(self, order: dict, rule: str | None, turn: Turn | None, verdict: Verdict) -> None:
        if turn is not None:
            turn.refused.append(f"{order.get('name')}: {verdict.why}")
        self.state.journal("refused", member=verdict.member, order=order, rule=rule,
                           turn=turn.id if turn else None, code=verdict.code, why=verdict.why)

    def note_result(self, ident: str, out) -> None:
        """What the sending returned (a ``baked.Delivered``)."""
        with self._books:
            self._sending.discard(ident)
            row = self.ledger.get(ident) or {}
            if getattr(out, "channel", "") == "queued":
                item = getattr(out, "item", None)
                if row.get("state") in (L.ACCEPTED, L.POSTING) and not row.get("items"):
                    self._mark(ident, L.QUEUED, item=item, items=[item])
                self._finish(ident)
                return
            self._outs.pop(ident, None)
            self._close(ident, out)

    def _finish(self, ident: str) -> None:
        """Close the order once every post of it is settled."""
        row, outs = self.ledger.get(ident) or {}, self._outs.get(ident) or {}
        items = row.get("items") or []
        if ident in self._sending or not items or any(i not in outs for i in items):
            if outs and row.get("state") == L.POSTING and ident not in self._sending:
                self._mark(ident, L.QUEUED)
            return
        self._outs.pop(ident, None)
        ends = [outs[i] for i in items]
        # one that failed or may have failed speaks for the order
        self._close(ident, next((o for o in ends if getattr(o, "pending", False)
                                 or not getattr(o, "ok", False)), ends[-1]))

    def _close(self, ident: str, out) -> None:
        channel = getattr(out, "channel", "")
        text = str(getattr(out, "text", ""))[:400]
        if (self.ledger.get(ident) or {}).get("state") not in L.OPEN:
            return
        if channel == "superseded":
            self._mark(ident, L.SUPERSEDED, why=text)
        elif getattr(out, "pending", False):
            self._mark(ident, L.UNKNOWN, why=text)
        elif channel == "live" and getattr(out, "ok", False):
            self._mark(ident, L.POSTED, posted_hour=self.state.hour, said=text)
        elif channel == "plan" and getattr(out, "ok", False) and not getattr(out, "guard", False):
            self._mark(ident, L.PLANNED, why=text)
        else:
            self._mark(ident, L.FAILED, why=text)

    def _mark(self, ident: str, state: str, **fields) -> None:
        try:
            row = self.ledger.write(ident, state=state, **fields)
        except L.LedgerError as exc:
            # it stays "posting" on disk, which a restart reads as unknown: never sent twice
            self._log(f"team {self.state.tag}: {exc}")
            row = self.ledger.orders.setdefault(ident, {"id": ident})
            row.update(state=state, **fields)
        self.state.journal("order_state", id=ident, member=row.get("member"), state=state,
                           why=fields.get("why"))
        words = f"{(row.get('order') or {}).get('name')} ({ident}): {STATE_WORDS.get(state, state)}"
        if fields.get("why"):
            words += f": {fields['why']}"
        for fn in list(self.listeners):
            try:
                fn(row, words)
            except Exception as exc:  # noqa: BLE001 - a listener never stops the queue
                self._log(f"team {self.state.tag}: order listener: {type(exc).__name__}: {exc}")

    # --- the live queue's half -------------------------------------------------------------------

    def queued(self, item_id: str) -> None:
        """The order being sent on this thread goes into the live queue as ``item_id``; told
        before the queue's own thread can take it."""
        ident = getattr(self._here, "row", None)
        row = self.ledger.get(ident) if ident else None
        if row is not None and row["state"] in L.OPEN:
            self._mark(ident, L.QUEUED, item=item_id, items=[*(row.get("items") or []), item_id])

    def may_post(self, item) -> str | None:
        """Asked by the queue right before the write: None, or why this order must not go out
        any more. A yes is on disk as ``posting`` first."""
        if getattr(item, "kind", "order") != "order":
            return None
        row = self.ledger.by_item(item.id)
        if row is None:
            return None                      # queued before there was a team, or a part of one
        why = self._may_post(row, item)
        if why is not None and row["state"] in L.OPEN:
            self._mark(row["id"], L.CANCELLED, why=why)
        return why

    def _may_post(self, row: dict, item) -> str | None:
        s = self.state
        with s.lock:
            if row["state"] == L.UNKNOWN or item.id in self._stale_items:
                return "it may already have reached the game before the restart"
            if row["state"] not in L.OPEN:
                return f"it was {row['state']}"
            if row.get("timeline") != s.timeline:
                return "an earlier save was loaded since"
            owner = [s.owner(a) for a in row.get("areas") or []]
            base = [s.base_owner(a) for a in row.get("areas") or []]
            if row["member"] not in owner + base or owner[:1] == [PERSON]:
                return f"{(row.get('areas') or ['the area'])[0]} is run by {(owner or ['?'])[0]} now"
            for thing in row.get("objects") or []:
                hand = s.data["held"].get(thing)
                if hand and (hand["until"] is None or s.hour is None or hand["until"] > s.hour):
                    return f"{thing.replace(':', ' ')} was changed, not by you, meanwhile"
            try:
                self.ledger.write(row["id"], state=L.POSTING, posted_hour=s.hour)
            except L.LedgerError as exc:
                return str(exc)
        return None

    def requeued(self, item) -> None:
        """The queue took a post back and will try again: it did not reach the game."""
        row = self.ledger.by_item(getattr(item, "id", None))
        if row is not None and row["state"] == L.POSTING:
            self._mark(row["id"], L.QUEUED)

    def settled(self, item, out) -> None:
        """A queued order's end (baked.Delivery.listeners)."""
        row = self.ledger.by_item(getattr(item, "id", None))
        if row is None or row["state"] not in L.OPEN:
            return
        with self._books:
            self._outs.setdefault(row["id"], {})[item.id] = out
            self._finish(row["id"])

    # --- taking back -----------------------------------------------------------------------------

    def withdraw(self, pick: Callable[[dict], bool], why: str, cancel: Callable | None = None) -> dict:
        """Take back every order ``pick`` chooses that has not reached the game. ``cancel(ids,
        why)`` takes items out of the live queue and returns those it got. ``{"cancelled": [...],
        "gone": [...]}``: gone are the ones that already went or are going now."""
        now = self.state.hour
        rows = [r for r in self.ledger.rows(*L.OPEN, L.UNKNOWN) if pick(r) and (
            r["state"] != L.UNKNOWN or now is None or now - (r.get("hour") or now) < UNKNOWN_DAYS * 24)]
        items = {i for r in rows if r["state"] == L.QUEUED for i in r.get("items") or []}
        got = set(cancel(items, why)) if cancel is not None and items else set()
        out: dict[str, list] = {"cancelled": [], "gone": []}
        for row in rows:
            mine = set(row.get("items") or [])
            if row["state"] == L.ACCEPTED or (mine and mine <= got):
                if row["state"] in L.OPEN:
                    self._mark(row["id"], L.CANCELLED, why=why)
                out["cancelled"].append(row)
            else:
                out["gone"].append(row)
        return out

    def void_after(self, hour: int) -> int:
        """An earlier save was loaded: what was ordered in the timeline left behind is over."""
        n = 0
        for row in self.ledger.rows(L.ACCEPTED, L.QUEUED, L.POSTING, L.UNKNOWN, L.POSTED):
            if row.get("timeline") != self.state.timeline:
                was_before = (row.get("posted_hour") or row.get("hour") or 0) <= hour
                if row["state"] == L.POSTED and was_before:
                    continue                   # it is in the loaded save
                self._mark(row["id"], L.VOID, why="an earlier save was loaded")
                n += 1
        self._touched.clear()
        return n


STATE_WORDS = {
    L.ACCEPTED: "accepted", L.QUEUED: "waiting for the game", L.POSTING: "being sent",
    L.POSTED: "the game took it; not seen in a save yet", L.SHOWN: "done, a save shows it",
    L.NOT_SHOWN: "the game took it but the save does not show it", L.FAILED: "not done",
    L.CANCELLED: "taken back before it went out", L.SUPERSEDED: "replaced by a later order",
    L.UNKNOWN: "may or may not have reached the game", L.VOID: "void", L.PLANNED:
    "waits for the next launch", L.REFUSED: "refused",
}


#: Orders that are no kind of tools.py: the decision desk's focus pick, the front desk's units.
ELSE_AREAS = {"pick_focus": ("focus",), "unit_order": ("fronts",)}


def kind_areas(kind: str, args: dict | None) -> tuple[str, ...]:
    """The control-profile domains of an order."""
    from ..control_profile import Profile

    return tuple(Profile.kind_domains(kind, args)) or ELSE_AREAS.get(kind, ())


class Through:
    """A route that posts by itself (the decision desk's, the front desk's), with the gate before
    it. Everything else about it is the route's own. ``direct``: what it posts is the screen's own
    command, so it also works in a country the game's AI does not run."""

    def __init__(self, gate: Gate, route: Callable, direct: bool = False):
        self._gate, self._route, self._direct = gate, route, direct

    def __getattr__(self, name: str):
        return getattr(self._route, name)

    def __call__(self, order: dict, *args, **kw):
        from ..baked import Delivered

        return self._gate.send(
            order, args[0] if args else kw.get("rule"), lambda: self._route(order, *args, **kw),
            lambda text, again: Delivered("refused", False, guard=again, text=text), self._direct)


__all__ = ["ELSE_AREAS", "Gate", "HARNESS", "HEAD", "Through", "Turn", "Verdict", "kind_areas", "objects_of"]
