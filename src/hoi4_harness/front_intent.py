"""Front intent (#530): the model says what each front is for, a controller carries it out.

``set_front_order`` sets what one stretch does. Rehearsal 8 showed what that leaves out: 36 to 52
German divisions sat in the Kaluga salient for two years and the west had 1 to 4 when the Allies
landed, because nothing said how many divisions a front gets and nothing moved one. The
``front_intent`` tool states the operational intent:

    action      what it means                               mod route (set_front_order)
    hold        keep the line at ``state``, no attacks       hold
    attack      attack at ``state`` (``pace``: push,         the pace (default attack)
                exploit, attack, careful, probe)
    pull_back   take the divisions off ``state``, to         withdraw at ``state``
                ``to_state`` when given
    reserve     form a reserve in ``state``                  reserve
    move        ``divisions`` divisions from the front at    thin at ``state`` and reinforce at
                ``state`` to the one at ``to_state``         ``to_state`` (a posture standing there
                                                             is left alone: it asks for divisions
                                                             already)
    clear       drop the intent, the AI takes it back        clear

Two routes (decisions.routes_for, kind ``fronts``). The mod route is the table above: state
flags the mod's ai_strategy blocks read (front_orders.py), carried by the live channel or the
plan. It works everywhere and it cannot count: ``thin`` and ``reinforce`` shift the AI's
allocation, they do not move exactly N. The command route adds unit commands for ``move`` and
``pull_back`` (micro/tactical.py): the divisions are picked from the newest save and ordered
through the command DLL, inside the caps (10 unit orders per in-game hour, one per division per
hour, no pause). The mod-route orders are posted on both routes, and before the unit orders:
the country is run by the game's AI, and a division moved against the allocator's wishes is
marched back (the rig session of 2026-12-25: 1 of 15 was at the destination after 16 game days
with no steering beside the unit orders). So a "move N from A to B" is ``thin`` at A, ``reinforce``
at B and N unit orders, and when the steering is not taken no unit order goes out. The one way
to post unit orders alone is ``FrontDesk(pair=False)``, the control arm of the live comparison
(docs/front-intent.md, "The pairing check"); a session never runs that way by default.

One intent stands per state: a new one for the same ``state`` replaces the old (the flags the
old one left elsewhere are cleared), and the same one given again changes nothing. The book is
``<run_dir>/front_intents.json`` and survives a restart.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .micro import tactical

FILE = "front_intents.json"
KIND = "fronts"
ACTIONS = ("hold", "attack", "pull_back", "reserve", "move", "clear", "list")
PACES = ("push", "exploit", "attack", "careful", "probe")
#: The most intents kept standing; the oldest finished one goes first.
MAX_INTENTS = 40
MAX_DIVISIONS = 200

TOOL = {
    "name": "front_intent",
    "description": (
        "Say what a front is for, and the harness carries it out: action=hold state=<id> (keep "
        "the line, no attacks); action=attack state=<id> pace=push|exploit|attack|careful|probe; "
        "action=pull_back state=<id> [to_state=<id>] [divisions=<n>] (take divisions off that "
        "stretch: out of a salient, off a quiet border); action=reserve state=<id> (form a "
        "reserve there); action=move state=<from> to_state=<to> divisions=<n> (shift n divisions "
        "from one front to another); action=clear state=<id>; action=list. state is where your "
        "divisions stand now (a state you hold on that front), by id. One intent stands per "
        "state and stays until you change it. Unit orders go out at most 10 per game hour, so a "
        "large move takes some hours; where the harness cannot order divisions directly the "
        "game's AI is steered instead and the count is approximate. The answer says which."),
    "parameters": {
        "type": "object", "required": ["action"], "additionalProperties": False,
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "state": {"type": "integer", "minimum": 1},
            "to_state": {"type": "integer", "minimum": 1},
            "divisions": {"type": "integer", "minimum": 1, "maximum": MAX_DIVISIONS},
            "pace": {"type": "string", "enum": list(PACES)}}},
}


class IntentError(ValueError):
    pass


@dataclass
class Intent:
    id: str
    action: str
    state: int
    to_state: int | None = None
    divisions: int | None = None
    pace: str | None = None
    #: The game date and hour it was given at, when known.
    date: str | None = None
    hour: int | None = None
    #: standing | done (every unit order given) | cleared
    status: str = "standing"
    #: The route its unit orders go by: "command", or "mod" with ``route_why``.
    route: str = "mod"
    route_why: str = ""
    #: Whether the mod steering goes out beside its unit orders (False: the control arm only).
    paired: bool = True
    #: Division keys ("<id>:<type>") the controller has ordered for it.
    ordered: list[str] = field(default_factory=list)
    #: The divisions that stood at ``state`` when the intent was given (the command route): the
    #: only ones it may order. None on the mod route.
    source: list[str] | None = None
    #: How ``source`` was read: True, the divisions stood in ``state``; False, in the provinces
    #: next to it (the model named the enemy state its line faces). None: not recorded.
    source_inside: bool | None = None
    #: Division key -> how often the game refused its order (given up at tactical.MAX_TRIES).
    tries: dict[str, int] = field(default_factory=dict)
    #: The set_front_order posts made for it: ``[{"state", "order", "channel", "text"}]``.
    posts: list[dict] = field(default_factory=list)

    def words(self) -> str:
        if self.action == "attack":
            return f"attack at state {self.state} ({self.pace or 'attack'})"
        if self.action == "move":
            return f"move {self.divisions} division(s) from state {self.state} to state {self.to_state}"
        if self.action == "pull_back":
            count = f"{self.divisions} division(s)" if self.divisions else "the divisions"
            where = f" to state {self.to_state}" if self.to_state else ""
            return f"pull {count} back from state {self.state}{where}"
        if self.action == "reserve":
            return f"reserve at state {self.state}"
        return f"{self.action} at state {self.state}"


def parse(args: dict) -> dict:
    """The checked arguments of one call. IntentError says what is missing, in the tool's words."""
    action = args.get("action")
    if action not in ACTIONS:
        raise IntentError(f"action must be one of {', '.join(ACTIONS)}")
    if action == "list":
        return {"action": action}
    state = args.get("state")
    if not isinstance(state, int) or isinstance(state, bool) or state < 1:
        raise IntentError(f"{action} needs state=<id>, the state your divisions stand in")
    out = {"action": action, "state": state}
    to_state, count = args.get("to_state"), args.get("divisions")
    if action == "move":
        if not isinstance(to_state, int) or isinstance(to_state, bool):
            raise IntentError("move needs to_state=<id>, the state they go to")
        if not isinstance(count, int) or isinstance(count, bool):
            raise IntentError("move needs divisions=<n>, how many go")
    if action in ("move", "pull_back"):
        if to_state is not None:
            if to_state == state:
                raise IntentError("to_state is the state they already stand in")
            out["to_state"] = int(to_state)
        if count is not None:
            if not 1 <= int(count) <= MAX_DIVISIONS:
                raise IntentError(f"divisions must be 1 to {MAX_DIVISIONS}")
            out["divisions"] = int(count)
    elif to_state is not None or count is not None:
        raise IntentError(f"{action} takes state only (to_state and divisions are for move and "
                          "pull_back)")
    pace = args.get("pace")
    if pace is not None:
        if action != "attack":
            raise IntentError("pace is for action=attack")
        if pace not in PACES:
            raise IntentError(f"pace must be one of {', '.join(PACES)}")
        out["pace"] = pace
    return out


def mod_orders(intent: Intent, standing: dict[str, str] | None = None,
               unit_orders: bool = False, pair: bool = True) -> list[dict]:
    """The ``set_front_order`` orders that carry ``intent`` (the table in the module docstring),
    the same on both routes: unit commands move the divisions, these make the game's allocator
    want them where they went. ``standing``: the front orders in force (state -> order), so a
    posture at a move's destination is left alone. ``unit_orders`` with ``pair=False``: the
    control arm of the live comparison, unit commands and no steering at all."""
    standing = standing or {}
    if unit_orders and not pair and intent.action in tactical.UNIT_ACTIONS:
        return []

    def order(state: int, what: str) -> dict:
        return {"name": "set_front_order", "arguments": {"state": int(state), "order": what}}

    if intent.action == "hold":
        return [order(intent.state, "hold")]
    if intent.action == "attack":
        return [order(intent.state, intent.pace or "attack")]
    if intent.action == "pull_back":
        return [order(intent.state, "withdraw")]
    if intent.action == "reserve":
        return [order(intent.state, "reserve")]
    if intent.action == "clear":
        return [order(intent.state, "clear")]
    if intent.action == "move":
        out = [order(intent.state, "thin")]
        there = standing.get(str(intent.to_state))
        if there in (None, "thin", "withdraw", "reinforce", "clear"):
            out.append(order(intent.to_state, "reinforce"))
        return out
    raise IntentError(f"not an intent: {intent.action!r}")


class Book:
    """The standing intents, one per state, in ``<run_dir>/front_intents.json``."""

    def __init__(self, run_dir: Path | None):
        self.path = Path(run_dir) / FILE if run_dir else None
        self.intents: list[Intent] = []
        self.serial = 0
        if self.path is not None and self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.serial = int(raw.get("serial", 0))
                names = set(Intent.__dataclass_fields__)
                self.intents = [Intent(**{k: v for k, v in row.items() if k in names})
                                for row in raw.get("intents", ())]
            except (OSError, ValueError, TypeError):
                self.intents, self.serial = [], 0

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            body = {"serial": self.serial, "intents": [asdict(i) for i in self.intents]}
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(body, indent=1, sort_keys=True), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def standing(self) -> list[Intent]:
        return [i for i in self.intents if i.status != "cleared"]

    def at(self, state: int) -> Intent | None:
        return next((i for i in self.standing() if i.state == int(state)), None)

    def put(self, checked: dict, date: str | None = None, hour: int | None = None) -> Intent:
        """Record the intent, replacing the one standing on the same state."""
        self.serial += 1
        intent = Intent(f"i{self.serial}", checked["action"], checked["state"],
                        checked.get("to_state"), checked.get("divisions"), checked.get("pace"),
                        date, hour)
        self.intents = [i for i in self.intents if i.state != intent.state]
        self.intents.append(intent)
        while len(self.intents) > MAX_INTENTS:
            done = next((i for i in self.intents if i.status != "standing"), self.intents[0])
            self.intents.remove(done)
        return intent

    def drop(self, state: int) -> Intent | None:
        found = self.at(state)
        if found is not None:
            self.intents.remove(found)
        return found


#: Why an intent has no direct unit orders when the session has no command DLL in the game.
NO_DLL = "the command DLL is not attached"


class FrontDesk:
    """The front intents of one country: the tool's handler, the routes, and the controller's
    tick.

    ``deliver(order) -> Delivered`` is the mod route (baked.Delivery.deliver, for the
    ``set_front_order`` posts). ``command`` is the command route of the ``fronts`` kind
    (tactical.command_route; ``from_routes`` reads it out of decisions.routes_for), or None:
    then every intent goes by the mod route. ``divisions() -> list[world.Division] | None`` is
    the newest save's own divisions, ``layer`` the map (or a callable returning it),
    ``standing() -> {state: order}`` the plan's front orders, ``now() -> (date, hour)`` the
    game clock."""

    def __init__(self, tag: str, run_dir: Path | None, *, deliver: Callable[[dict], object],
                 command: Callable[[dict], object] | None = None,
                 divisions: Callable[[], list | None] | None = None, layer=None,
                 per_hour: int = tactical.PER_HOUR,
                 standing: Callable[[], dict] | None = None,
                 now: Callable[[], tuple[str | None, int | None]] | None = None,
                 log: Callable[[str], None] | None = None, pair: bool = True,
                 no_route: str | None = None):
        self.tag = tag.upper()
        #: Why there is no command route when the DLL is not the reason (#549): the session has
        #: the DLL but no unit route was asked for. None: the DLL is missing (NO_DLL is said).
        self.no_route = no_route
        self.run_dir = Path(run_dir) if run_dir else None
        self.deliver = deliver
        #: The mod steering goes out beside the unit orders. False is the control arm of the
        #: live comparison only: unit orders alone, which the game's AI undoes.
        self.pair = bool(pair)
        #: ``why_not()`` of the command route (tactical.command_route): why no unit order can go
        #: out now, asked when an intent is given.
        self._why_not = getattr(command, "why_not", None)
        self.standing = standing or (lambda: {})
        self.now = now or (lambda: (None, None))
        self.log = log or (lambda text: None)
        self.controller = tactical.Controller(
            self.tag, run_dir, post=tactical.post_via(command) if command is not None else None,
            divisions=divisions or (lambda: None), layer=layer, per_hour=per_hour, log=self.log,
            saved=lambda: self.book.save())
        self.book = Book(run_dir)
        self._lock = threading.RLock()

    @classmethod
    def from_routes(cls, tag: str, run_dir: Path | None, routes: dict, deliver, **kwargs) -> FrontDesk:
        """With ``routes = decisions.routes_for(deliver, command, use_command)``: the command
        route is used when ``fronts`` was named in ``use_command``."""
        found = routes.get(KIND)
        return cls(tag, run_dir, deliver=deliver,
                   command=found if found is not None and found is not deliver else None, **kwargs)

    # --- routes -----------------------------------------------------------------------------------

    def route(self, intent: Intent) -> tuple[str, str]:
        """``(route, why)`` for the unit orders of ``intent``: the command route when it has
        any and the controller can post; otherwise the mod route, with the reason. On the
        command route the divisions at the source are read here, once (``intent.source``)."""
        from . import decisions

        if intent.action not in tactical.UNIT_ACTIONS:
            return decisions.MOD_ROUTE, "a posture: the game's AI carries it out under the front order"
        if intent.to_state is None:
            return decisions.MOD_ROUTE, "no to_state: the game's AI decides where they go"
        if not self.controller.available():
            return decisions.MOD_ROUTE, self.no_route or NO_DLL
        if self._why_not is not None:
            try:
                why = self._why_not()
            except Exception as exc:  # noqa: BLE001 - a route that cannot say is not ready
                why = f"{type(exc).__name__}: {exc}"
            if why:
                return decisions.MOD_ROUTE, why
        divisions = self.controller.divisions()
        if divisions is None:
            return decisions.MOD_ROUTE, "no fresh save, so no division can be named"
        source = tactical.source_of(intent, divisions, self.controller.layer)
        if not source:
            return decisions.MOD_ROUTE, (f"no division of yours stands at state {intent.state} "
                                         "in the newest save")
        intent.source = source
        intent.source_inside = any(d.state == intent.state for d in divisions)
        return decisions.COMMAND_ROUTE, ""

    # --- the tool ---------------------------------------------------------------------------------

    def call(self, args: dict) -> tuple[bool, str]:
        """``(ok, text)`` for one ``front_intent`` call."""
        try:
            checked = parse(args)
        except IntentError as exc:
            return False, f"{exc}. Nothing changed.\n{self.listing()}"
        with self._lock:
            if checked["action"] == "list":
                if self.controller.available():
                    return True, self.listing(self.controller.divisions(), self.controller.layer)
                return True, self.listing()
            date, hour = self.now()
            old = self.book.at(checked["state"])
            if checked["action"] == "clear":
                self.book.drop(checked["state"])
                intent = Intent("clear", "clear", checked["state"], date=date, hour=hour)
                lines = self._post_mod(intent) + self._tidy(old, intent) + self._overridden(intent)
                self.book.save()
                head = (f"cleared: {old.words()}." if old is not None
                        else f"no intent stood at state {checked['state']}; the front order there "
                             "is cleared.")
                return True, "\n".join([head, *lines, self.listing()])
            if old is not None and all(getattr(old, k) == checked.get(k) for k in
                                       ("action", "to_state", "divisions", "pace")):
                # the same intent again: it stands, and its divisions keep the orders they have
                return True, f"that intent already stands ({old.id}); nothing changed.\n{self.listing()}"
            intent = self.book.put(checked, date, hour)
            intent.route, intent.route_why = self.route(intent)
            intent.paired = self.pair or intent.route != "command"
            lines = self._post_mod(intent)
            self._steered(intent)
            lines += self._tidy(old, intent) + self._overridden(intent)
            self.book.save()
            self._record(intent)
            head = f"intent {intent.id}: {intent.words()}."
            if old is not None:
                head += f" It replaces {old.id} ({old.words()})."
            if intent.action in tactical.UNIT_ACTIONS:
                if intent.route == "command":
                    cap = self.controller.budget.per_hour
                    have, want = len(intent.source or ()), tactical.wanted(intent)
                    head += (f" {have} division(s) of yours stand there; {want} are ordered "
                             f"directly, at most {cap} per game hour; action=list shows how many "
                             "have their order.")
                else:
                    head += (f" No direct unit orders ({intent.route_why}): the game's AI is "
                             "steered to shift divisions, so the count is approximate and it "
                             "takes days.")
            return True, "\n".join([head, *lines])

    def _postures(self, but: Intent | None = None) -> dict[str, str]:
        """The postures in force, state -> order: the plan's (``standing``) and the other
        intents' own (hold, attack, reserve)."""
        out = {str(k): v for k, v in (self.standing() or {}).items()}
        for other in self.book.standing():
            if other is not but and other.action in ("hold", "attack", "reserve"):
                out[str(other.state)] = other.pace or other.action
        return out

    def _post(self, intent: Intent, order: dict) -> str:
        args = order["arguments"]
        try:
            got = self.deliver(order)
            channel, ok = getattr(got, "channel", None), bool(getattr(got, "ok", False))
            text = getattr(got, "text", "") or ""
        except Exception as exc:  # noqa: BLE001 - a failed post is reported, never raised
            channel, ok, text = None, False, f"{type(exc).__name__}: {exc}"
        # "plan" is the delivery saying it did not go live and belongs in a plan rule. The desk
        # keeps no plan, so that order is not in force, and the model is told so.
        ok = ok and channel in ("live", "queued")
        intent.posts.append({"state": args["state"], "order": args["order"],
                             "channel": channel, "ok": ok, "text": text})
        if channel == "live" and ok:
            how = "in the game now"
        elif channel == "queued" and ok:
            how = f"queued for the live channel ({text})" if text else "queued for the live channel"
        else:
            how = ("NOT in force" + (f" ({text})" if text else "") + ": give it as set_front_order "
                   "in a rule to have the plan carry it")
        return f"  set_front_order state {args['state']} {args['order']}: {how}"

    def _post_mod(self, intent: Intent) -> list[str]:
        orders = mod_orders(intent, self._postures(intent), unit_orders=intent.route == "command",
                            pair=self.pair)
        # on a fallback the intent has posted some already (the destination's reinforce)
        have = {(p["state"], p["order"]) for p in intent.posts if p.get("ok")}
        return [self._post(intent, order) for order in orders
                if (order["arguments"]["state"], order["arguments"]["order"]) not in have]

    def _steered(self, intent: Intent) -> None:
        """Unit orders go out only beside their steering. An intent on the command route whose
        ``set_front_order`` posts are not all in the game (the live channel sent one to the plan,
        the game's guard refused it, it is only queued, a later order replaced it) gives no unit
        orders: alone they are marched back within two weeks. It stays on the mod route, with
        the reason. Not asked of the control arm."""
        if intent.route != "command" or not intent.paired:
            return
        taken = {(p["state"], p["order"]) for p in intent.posts
                 if p.get("ok") and p.get("channel") == "live"}
        lost = [p for p in intent.posts if p.get("order") != "clear"
                and (p["state"], p["order"]) not in taken]
        if not lost:
            return
        what = ", ".join(sorted({f"{p['order']} at state {p['state']}"
                                 + (" only queued" if p.get("ok") else "") for p in lost}))
        intent.route = "mod"
        intent.route_why = (f"the steering was not taken ({what}), and unit orders without it "
                            "are marched back")
        intent.source = None

    def _overridden(self, new: Intent) -> list[str]:
        """The other standing intents whose steering ``new`` has just replaced (a state carries
        one order: a clear at a move's destination, a second move out of it). The newer order
        is the model's and stands; the older intent stops giving unit orders, since they would
        go out without their steering. One line each, for the model."""
        mine = {p["state"]: p["order"] for p in new.posts if p.get("ok")}
        lines = []
        for other in self.book.standing():
            if other is new or other.action not in tactical.UNIT_ACTIONS:
                continue
            # a posture put at a move's destination asks for divisions itself: it takes the
            # reinforce's place and counts as the steering there, as it does in mod_orders
            hit = [p for p in other.posts if p.get("ok") and p.get("order") != "clear"
                   and mine.get(p["state"], p["order"]) != p["order"]
                   and not (p["order"] == "reinforce"
                            and mine[p["state"]] not in ("clear", "thin", "withdraw"))]
            if not hit:
                continue
            for p in hit:
                p["ok"] = False
                p["text"] = f"replaced by {mine[p['state']]} ({new.id})"
            if other.route == "command" and other.status == "standing" and other.paired:
                self._steered(other)
                self._record(other)
                lines.append(f"  {other.id} ({other.words()}) gives no more unit orders: its "
                             f"steering at state {hit[0]['state']} was replaced.")
        return lines

    def _ensure(self, intent: Intent) -> None:
        """Before the controller's pass: a standing command-route intent on a paired desk has
        its steering in the game, or it gives no unit orders. Covers a book written before the
        steering was posted beside the orders (#540), and one left by the control arm."""
        if not self.pair or intent.status != "standing":
            return
        before = (len(intent.posts), intent.paired)
        self._post_mod(intent)
        intent.paired = True
        self._steered(intent)
        if (len(intent.posts), intent.paired) != before or intent.route != "command":
            self._record(intent)

    def _tidy(self, old: Intent | None, new: Intent) -> list[str]:
        """Clear the flags ``old`` left on states ``new`` did not post to (a move's ``reinforce``
        at its destination, a ``withdraw`` at a source the new intent no longer flags), unless
        the plan or another intent has since put a posture there."""
        if old is None:
            return []
        fresh = {p["state"] for p in new.posts}
        postures = self._postures(new)
        # the steering another standing move or pull back relies on is not this one's to clear
        relied = {p["state"] for other in self.book.standing()
                  if other is not new and other is not old and other.action in tactical.UNIT_ACTIONS
                  for p in other.posts if p.get("ok") and p.get("order") != "clear"}
        lines = []
        for state in sorted({p["state"] for p in old.posts if p.get("ok")} - fresh):
            if str(state) in postures or state in relied:
                continue
            order = {"name": "set_front_order", "arguments": {"state": int(state), "order": "clear"}}
            lines.append(self._post(new, order))
        return lines

    def _record(self, intent: Intent) -> None:
        self.controller._row(intent.hour, "intent", intent=intent.id, words=intent.words(),
                             route=intent.route, route_why=intent.route_why,
                             source=len(intent.source or ()), paired=intent.paired,
                             steering=[[p["state"], p["order"], bool(p.get("ok"))]
                                       for p in intent.posts])

    # --- the controller's tick -------------------------------------------------------------------

    def owed(self) -> bool:
        """Whether any intent still has unit orders to give (so a tick is worth its clock read)."""
        with self._lock:
            return any(i.route == "command" and i.status == "standing" for i in self.book.intents)

    def tick(self, hour: int | None = None) -> list[dict]:
        """Give the controller its pass for in-game ``hour`` (default: the clock's). An intent
        whose route turned out not to work (the DLL refused the layout) falls back to the mod
        route for what is left of it: the source of a move is thinned by flag, as it would have
        been."""
        with self._lock:
            if not self.owed():
                return []
            if hour is None:
                hour = self.now()[1]
            for intent in [i for i in self.book.intents if i.route == "command"]:
                self._ensure(intent)
            work = [i for i in self.book.intents if i.route == "command"]
            if not any(i.status == "standing" for i in work):
                self.book.save()
                return []
            rows = self.controller.tick(hour, work)
            for row in rows:
                if row.get("what") == "skipped" and "cannot carry" in str(row.get("reason")):
                    for intent in work:
                        if intent.status != "standing":
                            continue
                        intent.route, intent.route_why = "mod", str(row["reason"])
                        # a control-arm intent whose orders went out alone stays marked unpaired
                        intent.paired = intent.paired or not intent.ordered
                        self._post_mod(intent)
                        self._record(intent)
            if rows:
                self.book.save()
            return rows

    # --- what the model reads ---------------------------------------------------------------------

    def listing(self, divisions=None, layer=None) -> str:
        """The standing intents, one a line; with a save's divisions, what became of each move."""
        with self._lock:
            intents = self.book.standing()
            if not intents:
                return "No front intent stands: the game's AI runs every front."
            lines = ["Front intents standing:"]
            for i in intents:
                line = f"  {i.id} ({i.date or 'date unknown'}): {i.words()}"
                if i.action in tactical.UNIT_ACTIONS:
                    if i.route == "command" or i.ordered:
                        line += f"; {len(i.ordered)} of {tactical.wanted(i)} ordered"
                        if i.status == "done":
                            line += ", no more to give"
                        if divisions is not None and i.ordered:
                            got = tactical.outcomes(i, divisions, layer)
                            line += (f" ({got['arrived']} arrived, {got['on_the_way']} on the way, "
                                     f"{got['sent_back']} back at the source)")
                    if i.route != "command":
                        line += f"; by steering the game's AI ({i.route_why})"
                lines.append(line)
            return "\n".join(lines)
