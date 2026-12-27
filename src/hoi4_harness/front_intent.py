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

Waiting (#639). A planning turn holds the clock, so the live channel answers "game paused" and the
steering is only queued; and the world tree's save is often weeks old. Neither sends the intent to
the mod route any more. A command-route intent waits (``Intent.waiting``) for its queued
``set_front_order`` posts to go live (the delivery's queue reports each item settled,
``FrontDesk.on_settled``) and for a save at most ``own_units.FRESH_HOURS`` (72) game hours old to
name its divisions (the command route's saves folder, read by micro/own_units.py, the game asked
for an autosave when none is fresh). It gives its unit orders on the first tick after both. It
goes to the mod route only when a steering post is refused, dropped from the queue or replaced,
when no division of the country stands at its source, or after ``WAIT_HOURS`` game hours or
``WAIT_S`` wall seconds of waiting, whichever comes first. Every change is an ``intent`` row in
``micro_decisions.jsonl`` (``change`` says which) and shows in the listing.
"""

from __future__ import annotations

import json
import threading
import time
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
#: How long an intent waits for its queued steering and a fresh save before it goes to the mod
#: route (#639), whichever bound comes first. 240 game hours is ten days: past it the source read
#: when the intent was given is as stale as an old save. 900 wall seconds covers
#: a planning turn's hold (responder.PLAN_DEADLINE_S, 600 s) with room for the queue to drain.
WAIT_HOURS = 240
WAIT_S = 900.0

#: The tool's last sentence when unit micro is the LLM's (micro=command, control_profile).
UNIT_ORDERS = ("Unit orders go out at most 10 per game hour, so a large move takes some hours; where "
               "the harness cannot order divisions directly the game's AI is steered instead and "
               "the count is approximate. The answer says which.")
#: ... and when the game's AI moves single divisions (micro=ai, the play-ai default).
AI_MOVES = ("No division is ordered one by one: the game's AI moves the divisions, steered by "
            "the intent, so a count is approximate.")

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
        "state and stays until you change it. " + UNIT_ORDERS),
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
    #: The divisions whose strategic redeployment the game's own check refused (#660). Once one
    #: is refused the intent's orders go as ``CMoveCommand`` to the same province: a march.
    march: list[str] = field(default_factory=list)
    #: The provinces the game refused a strategic redeployment of the intent into (#810): its
    #: later redeployments and hold re-orders go to another province of the state, and after
    #: tactical.RETARGETS of them as marches.
    refused_at: list[int] = field(default_factory=list)
    #: The set_front_order posts made for it: ``[{"state", "order", "channel", "text"}]``, and
    #: ``item``, the live queue's id, for a post that was queued.
    posts: list[dict] = field(default_factory=list)
    #: What a command-route intent waits for before its unit orders (#639): "steering" (posts
    #: only queued) and/or "save" (no save fresh enough to name its divisions). Empty: none.
    waiting: list[str] = field(default_factory=list)
    #: When the waiting began: wall seconds (time.time) and the game hour.
    wait_since: float | None = None
    wait_hour: int | None = None
    #: The hold (tactical.HOLD_HOURS): division key -> how often it was ordered back, and the
    #: game hour of the last look.
    held: dict[str, int] = field(default_factory=dict)
    checked_hour: int | None = None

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


def tool_for(micro_command: bool) -> dict:
    """TOOL as the LLM is offered it: with ``micro_command`` False (micro=ai) the description does
    not promise unit orders, as none are given."""
    if micro_command:
        return TOOL
    return {**TOOL, "description": TOOL["description"].replace(UNIT_ORDERS, AI_MOVES)}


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
                 no_route: str | None = None, clock: Callable[[], float] = time.time,
                 wait_hours: int = WAIT_HOURS, wait_s: float = WAIT_S):
        self.tag = tag.upper()
        self.clock = clock
        self.wait_hours, self.wait_s = wait_hours, wait_s
        #: The live queue's results for posts this desk queued, ``(item id, Delivered)``, put by
        #: the delivery's thread (``on_settled``) and read by the tick.
        self._inbox: list[tuple[str, object]] = []
        self._inbox_lock = threading.Lock()
        #: wall time of the last look in deliver.jsonl for answers the listener missed
        self._log_look: float | None = None
        #: item id -> the queue's answer, the newest KEEP_ANSWERS (#660)
        self._answers: dict[str, object] = {}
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
        #: The own divisions from a fresh save (#639): with a command route that knows the saves
        #: folder, micro/own_units.Source, which asks the game for an autosave when none is fresh;
        #: otherwise the ``divisions`` callable given (the world tree's picture).
        self.source = None
        saves = getattr(command, "saves", None) if command is not None else None
        if saves is not None:
            from .micro import own_units

            self.source = own_units.Source(
                saves, self.tag, now=lambda: self.now()[1], layer=lambda: self.controller.layer,
                ask=getattr(command, "save_now", None), log=self.log)
            divisions = self.source
        self.controller = tactical.Controller(
            self.tag, run_dir, post=tactical.post_via(command) if command is not None else None,
            divisions=divisions or (lambda: None), layer=layer, per_hour=per_hour, log=self.log,
            saved=lambda: self.book.save())
        # #833: on a rig run with HOI4_PROBE_805 set, a refused march keeps a same-hour save
        if saves is not None:
            from .micro import probe805

            self.controller.probe = probe805.Probe.from_env(saves, getattr(command, "save_now", None))
        # #798: a command route with ``hold = False`` (nohold=micro) has no hold pass
        if command is not None and getattr(command, "hold", True) is False:
            self.controller.hold_hours = 0
        # #923: conc=micro, the hold pass keeps force in the sector (within SECTOR_STEPS)
        if command is not None and getattr(command, "sector", False) is True:
            self.controller.sector_steps = tactical.SECTOR_STEPS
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
            # no save names its divisions yet: it waits for one (the source has asked the game)
            self._wait(intent, "save")
            return decisions.COMMAND_ROUTE, ""
        return self._take_source(intent, divisions)

    def _take_source(self, intent: Intent, divisions) -> tuple[str, str]:
        from . import decisions

        source = tactical.source_of(intent, divisions, self.controller.layer)
        if not source:
            date = self.source.date if self.source is not None else None
            when = f" (the save of {date})" if date else ""
            return decisions.MOD_ROUTE, (f"no division of yours stands at state {intent.state} "
                                         f"in the newest save{when}")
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
                # a save is read (and asked for) only when an intent has orders to report on
                if self.controller.available() and any(i.ordered for i in self.book.standing()):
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
            self._record(intent, change=("given; waits for " + " and ".join(intent.waiting)
                                         if intent.waiting else "given"))
            head = f"intent {intent.id}: {intent.words()}."
            if old is not None:
                head += f" It replaces {old.id} ({old.words()})."
            if intent.action in tactical.UNIT_ACTIONS:
                if intent.route == "command" and intent.waiting:
                    cap = self.controller.budget.per_hour
                    have = (f"{len(intent.source)} division(s) of yours stand there; "
                            if intent.source is not None else "")
                    head += (f" {have}Its unit orders wait for {self._waiting_words(intent)}, "
                             f"then go out directly, at most {cap} per game hour; if that takes "
                             f"over {self.wait_hours} game hours the game's AI is steered instead. "
                             "action=list shows where it stands.")
                elif intent.route == "command":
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
        post = {"state": args["state"], "order": args["order"], "channel": channel, "ok": ok,
                "text": text}
        item = getattr(got, "item", None) if channel == "queued" and ok else None
        if item:
            post["item"] = str(item)      # followed to the game by on_settled (#639)
        intent.posts.append(post)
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
        ``set_front_order`` posts are not in the game gives no unit orders: alone they are marched
        back within two weeks. A post only queued (a planning turn holds the clock, #639) makes it
        wait for that post to go live; one refused (the live channel sent it to the plan, the
        game's guard said no), dropped from the queue or replaced by a later order sends it to
        the mod route, with the reason. Not asked of the control arm."""
        if intent.route != "command" or not intent.paired:
            return
        best: dict[tuple, str] = {}
        rank = {"lost": 0, "queued": 1, "live": 2}
        for p in intent.posts:
            if p.get("order") == "clear":
                continue
            key = (p["state"], p["order"])
            state = ("live" if p.get("ok") and p.get("channel") == "live" else
                     "queued" if p.get("ok") and p.get("channel") == "queued" else "lost")
            if rank[state] > rank[best.get(key, "lost")] or key not in best:
                best[key] = state
        lost = [k for k, v in best.items() if v == "lost"]
        if lost:
            what = ", ".join(sorted(f"{o} at state {st}" for st, o in lost))
            causes = sorted({p.get("text", "") for p in intent.posts
                             if (p["state"], p["order"]) in lost and p.get("item")
                             and p.get("text")})
            why = (f"the steering was not taken ({what}), and unit orders without it are marched "
                   "back")
            if causes:
                why += "; " + "; ".join(causes)[:300]
            self._to_mod(intent, why)
            return
        queued = sorted(f"{o} at state {st}" for (st, o), v in best.items() if v == "queued")
        if queued:
            self._wait(intent, "steering")
        elif "steering" in intent.waiting:
            intent.waiting.remove("steering")

    def _to_mod(self, intent: Intent, why: str) -> None:
        intent.route, intent.route_why = "mod", why
        intent.source = None
        intent.waiting = []

    def _wait(self, intent: Intent, what: str) -> None:
        if what not in intent.waiting:
            intent.waiting.append(what)
        if intent.wait_since is None:
            intent.wait_since = self.clock()
            intent.wait_hour = self.now()[1]

    def _waiting_words(self, intent: Intent) -> str:
        parts = []
        if "steering" in intent.waiting:
            queued = sorted({f"{p['order']} at state {p['state']}" for p in intent.posts
                             if p.get("ok") and p.get("channel") == "queued"
                             and p.get("order") != "clear"})
            parts.append(f"its steering to go live ({', '.join(queued)} queued)")
        if "save" in intent.waiting:
            why = f": {self.source.why}" if self.source is not None else ""
            parts.append(f"a save at most {self.wait_hours} game hours old to name its "
                         f"divisions{why}")
        return " and ".join(parts) or "nothing"

    # --- the live queue's answers (#639) ---------------------------------------------------------

    def on_settled(self, item, out) -> None:
        """The delivery's listener (baked.Delivery.listeners): a queued order settled. Kept for
        the tick; called on the queue's thread, so it takes no lock the tick holds."""
        ident = getattr(item, "id", None)
        if ident is not None:
            with self._inbox_lock:
                self._inbox.append((str(ident), out))

    #: deliver.jsonl (baked.DELIVER_LOG) is looked in at most this often, and only its tail.
    LOG_LOOK_S, LOG_TAIL = 10.0, 512 * 1024

    def _from_log(self) -> None:
        """Answers the listener did not hear (the queue settled them before this process
        registered it, after a restart): the queue's ``dequeued`` and ``superseded`` rows in the
        tail of ``<run_dir>/deliver.jsonl`` for the items a waiting intent still has queued."""
        if self.run_dir is None:
            return
        wanted = {p["item"] for i in self.book.intents if "steering" in i.waiting
                  for p in i.posts if p.get("item") and p.get("channel") == "queued"}
        if not wanted:
            return
        now = self.clock()
        if self._log_look is not None and now - self._log_look < self.LOG_LOOK_S:
            return
        self._log_look = now
        try:
            with (self.run_dir / "deliver.jsonl").open("rb") as handle:
                handle.seek(0, 2)
                handle.seek(max(0, handle.tell() - self.LOG_TAIL))
                data = handle.read().decode("utf-8", "replace")
        except OSError:
            return
        from .baked import Delivered
        from .live_queue import same_as

        found = []
        for line in data.splitlines():
            if '"item"' not in line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("item") not in wanted or row.get("channel") not in ("dequeued", "superseded"):
                continue
            why = str(row.get("why") or "")
            if row["channel"] == "superseded":
                out = Delivered("superseded", True, text=why)
                # the same order queued again (#660): its item's answer is further down the log
                if same_as(why):
                    wanted.add(same_as(why))
            elif row.get("ok"):
                out = Delivered("live", True, text="went live (deliver.jsonl)")
            else:
                out = Delivered("plan", False, text=why or "not taken (deliver.jsonl)")
            found.append((str(row["item"]), out))
            wanted.discard(row["item"])
        if found:
            with self._inbox_lock:
                self._inbox.extend(found)

    #: Answers kept for items no post names yet (#660): the same order's item can settle before
    #: the drop that hands a post over to it is read. The newest this many are kept.
    KEEP_ANSWERS = 256

    def _settle(self) -> list[Intent]:
        """Apply the queue's answers to the posts they belong to; the intents touched. A post
        whose item was replaced by the very same order (another intent's identical post, #660)
        follows the item that carries it on, and takes that item's answer when it comes, or when
        it came already."""

        self._from_log()
        with self._inbox_lock:
            inbox, self._inbox = self._inbox, []
        touched: list[Intent] = []
        answers = self._answers
        for ident, out in inbox:
            answers[ident] = out
            while len(answers) > self.KEEP_ANSWERS:
                answers.pop(next(iter(answers)))
        for ident, out in inbox:
            for intent in self.book.intents:
                for p in intent.posts:
                    if p.get("item") != ident or p.get("channel") != "queued":
                        continue
                    self._apply(p, out)
                    seen: set[str] = {ident}
                    # handed over to the same order's item: take its answer if it is in already
                    while p.get("channel") == "queued" and p["item"] not in seen \
                            and p["item"] in answers:
                        seen.add(p["item"])
                        self._apply(p, answers[p["item"]])
                    if intent not in touched:
                        touched.append(intent)
        return touched

    @staticmethod
    def _apply(p: dict, out) -> None:
        """One queue answer on the post ``p`` it belongs to."""
        from .live_queue import same_as

        channel = getattr(out, "channel", None)
        ok, pending = bool(getattr(out, "ok", False)), bool(getattr(out, "pending", False))
        text = str(getattr(out, "text", "") or "")
        if channel == "live" and (ok or pending):
            # sent with no ack is kept as in the game (the delivery does the same)
            p.update(channel="live", ok=True, text=text)
        elif channel == "superseded" and same_as(text):
            # the very same order at the same state replaced it: it is still in the queue, so
            # the post waits for that item, and is not lost (#660)
            p.update(item=same_as(text), text=f"{p['order']} at state {p['state']} queued again "
                                              f"by the same order (item {same_as(text)})")
        elif channel == "superseded":
            p.update(channel="superseded", ok=False,
                     text=f"{p['order']} at state {p['state']} dropped from the live queue ({text})")
        else:
            p.update(channel=channel, ok=False,
                     text=f"{p['order']} at state {p['state']} refused ({text})")

    def _change(self, intent: Intent, before: tuple, hour: int | None) -> None:
        """One ``intent`` row when its route or what it waits for changed since ``before``."""
        now = (intent.route, tuple(intent.waiting))
        if now == before:
            return
        if intent.route != "command":
            change = "to the mod route"
        elif intent.waiting:
            change = "waits for " + " and ".join(intent.waiting)
        elif "steering" in before[1] and "save" in before[1]:
            change = "steering live and save read: unit orders go out"
        elif "steering" in before[1]:
            change = "steering live: unit orders go out"
        else:
            change = f"save read ({len(intent.source or ())} division(s) at the source): unit orders go out"
        if not intent.waiting:
            intent.wait_since = intent.wait_hour = None
        self._record(intent, change=change, hour=hour)

    def _wait_step(self, intent: Intent, hour: int | None) -> None:
        """A waiting intent's pass: read its source from a fresh save, and give up on waiting
        past the bound."""
        if intent.route != "command" or not intent.waiting:
            return
        if "save" in intent.waiting:
            divisions = self.controller.divisions()
            if divisions is not None:
                intent.waiting.remove("save")
                route, why = self._take_source(intent, divisions)
                if route != "command":
                    self._to_mod(intent, why)
                    return
        if not intent.waiting:
            return
        waited_s = self.clock() - intent.wait_since if intent.wait_since is not None else 0.0
        waited_h = (hour - intent.wait_hour if hour is not None and intent.wait_hour is not None
                    else 0)
        if waited_h > self.wait_hours or waited_s > self.wait_s:
            self._to_mod(intent, f"waited {waited_h} game hour(s) and {waited_s:.0f} s for "
                                 f"{self._waiting_words(intent)}")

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
        before = (len(intent.posts), intent.paired, intent.route, tuple(intent.waiting))
        self._post_mod(intent)
        intent.paired = True
        self._steered(intent)
        if (len(intent.posts), intent.paired, intent.route, tuple(intent.waiting)) != before:
            self._record(intent, change=("to the mod route" if intent.route != "command" else
                                         "steering posted" if len(intent.posts) != before[0] else
                                         "waits for " + " and ".join(intent.waiting)
                                         if intent.waiting else "steering live"))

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

    def _record(self, intent: Intent, change: str = "", hour: int | None = None) -> None:
        extra = {}
        if change:
            extra["change"] = change
        if intent.waiting:
            extra["waiting"] = list(intent.waiting)
            if "save" in intent.waiting and self.source is not None:
                extra["save"] = self.source.why
        if any(p.get("channel") not in ("live", None) for p in intent.posts):
            extra["channels"] = [p.get("channel") for p in intent.posts]
        self.controller._row(intent.hour if hour is None else hour, "intent", intent=intent.id,
                             words=intent.words(), route=intent.route,
                             route_why=intent.route_why, source=len(intent.source or ()),
                             paired=intent.paired,
                             steering=[[p["state"], p["order"], bool(p.get("ok"))]
                                       for p in intent.posts], **extra)

    # --- the controller's tick -------------------------------------------------------------------

    def owed(self) -> bool:
        """Whether any intent still has unit orders to give (so a tick is worth its clock read)."""
        with self._lock:
            return any(i.route == "command" and i.status == "standing" for i in self.book.intents)

    def holding(self, hour: int | None = None) -> list[Intent]:
        """The finished command-route moves and pull backs still inside their hold."""
        with self._lock:
            return [i for i in self.book.intents if i.route == "command" and i.status == "done"
                    and i.action in tactical.UNIT_ACTIONS and i.to_state is not None and i.ordered
                    and self.controller.hold_hours > 0
                    and (hour is None or i.hour is None
                         or hour - int(i.hour) <= self.controller.hold_hours)]

    def tick(self, hour: int | None = None) -> list[dict]:
        """Give the controller its pass for in-game ``hour`` (default: the clock's). An intent
        whose route turned out not to work (the DLL refused the layout) falls back to the mod
        route for what is left of it: the source of a move is thinned by flag, as it would have
        been."""
        with self._lock:
            touched = self._settle()
            if touched:
                if hour is None:
                    hour = self.now()[1]
                for intent in touched:
                    before = (intent.route, tuple(intent.waiting))
                    self._steered(intent)
                    self._change(intent, before, hour)
                self.book.save()
            if not self.owed():
                return self._hold(hour)
            if hour is None:
                hour = self.now()[1]
            for intent in [i for i in self.book.intents if i.route == "command"]:
                self._ensure(intent)
            for intent in [i for i in self.book.intents if i.route == "command" and i.waiting
                           and i.status == "standing"]:
                before = (intent.route, tuple(intent.waiting))
                self._wait_step(intent, hour)
                self._change(intent, before, hour)
            if any(i.waiting for i in self.book.intents):
                self.book.save()
            work = [i for i in self.book.intents if i.route == "command" and not i.waiting]
            if not any(i.status == "standing" for i in work):
                self.book.save()
                return []
            rows = self.controller.tick(hour, work)
            for row in rows:
                if row.get("what") == "skipped" and "cannot carry" in str(row.get("reason")):
                    for intent in work:
                        if intent.status != "standing":
                            continue
                        # the source stays: the listing counts what was ordered of it
                        intent.route, intent.route_why = "mod", str(row["reason"])
                        intent.waiting = []
                        # a control-arm intent whose orders went out alone stays marked unpaired
                        intent.paired = intent.paired or not intent.ordered
                        self._post_mod(intent)
                        self._record(intent)
            rows += self._hold(hour)
            if rows:
                self.book.save()
            return rows

    def _hold(self, hour: int | None) -> list[dict]:
        """The controller's hold pass over the finished intents (tactical.Controller.hold)."""
        if not self.holding():
            return []
        if hour is None:
            hour = self.now()[1]
        rows = self.controller.hold(hour, self.holding(hour))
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
                    if i.route == "command" and i.waiting:
                        line += f"; unit orders wait for {self._waiting_words(i)}"
                    elif i.route == "command" or i.ordered:
                        line += f"; {len(i.ordered)} of {tactical.wanted(i)} ordered"
                        refused = sum(i.tries.values())
                        if refused:
                            # #805: what a player sees as a move that will not take
                            line += f", {refused} order(s) refused by the game"
                        if i.status == "done":
                            line += ", no more to give"
                            if i.held:
                                line += (f"; {sum(i.held.values())} order(s) back to state "
                                         f"{i.to_state} for divisions that strayed")
                        if divisions is not None and i.ordered:
                            got = tactical.outcomes(i, divisions, layer)
                            line += (f" ({got['arrived']} arrived, {got['on_the_way']} on the way, "
                                     f"{got['sent_back']} back at the source)")
                    if i.route != "command":
                        line += f"; by steering the game's AI ({i.route_why})"
                lines.append(line)
            return "\n".join(lines)
