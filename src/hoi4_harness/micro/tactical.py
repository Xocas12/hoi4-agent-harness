"""The tactical controller (#530, the first slice of #480): unit orders for a front intent.

The model states an operational intent (front_intent.py): move N divisions from one front to
another, pull back from a salient. This module turns one into unit orders and posts them as the
commands the game's AI and the UI post for the same thing (docs/unit-commands.md):
``CStrategicRedeploymentCommand`` for a move between states that do not touch (the rail move a
player gives), ``CMoveCommand`` for a move into a neighbouring state. When the game's own check
refuses a redeployment (a land battle in the destination province, #731; ``target_of`` aims
around the battles the save shows), the province is marked refused and the intent's later
redeployments go to another quiet province of the state (#810, ``aim``); after ``RETARGETS``
refused provinces they go as ``CMoveCommand`` marches (#660, ``as_march``).

Where the handles come from. A division is named by the ``{type, id}`` pair the save writes
(``division={ id={ id=256 type=51 } ...``, world.Division.key ``"<id>:<type>"``). Nothing is read
from the game's memory: the newest save says which divisions stand where, and a handle that no
longer exists is refused by the command's own validity check (the DLL's ``guard=1``).

Limits (docs/llm-control-design.md), held here and nowhere else:

* at most ``per_hour`` (10) unit orders per in-game hour for the country;
* at most one order per division per in-game hour;
* an intent orders only the divisions that stood at its source when it was given, each once,
  and gives one up after three refusals. If the game's AI sends it back, the controller does not
  fight for it: ``outcomes`` reports it, and the mod-route steering (front_orders ``withdraw``,
  ``thin``, ``reinforce``) is what makes the AI's allocator agree with the move;
* nothing here pauses the game or changes its speed: the only commands it can build are the two
  in ``COMMANDS``, and the route's ``save_now`` posts ``CAutosave`` (#639).

The caps are kept in ``<run_dir>/micro_budget.json``, so a restart inside an hour does not
start a second budget, and the hour only moves forward (``HourBudget``). An order over a limit
waits for a later hour. Every post, deferral, refusal and skipped tick is a
row in ``<run_dir>/micro_decisions.jsonl`` (``controller: "tactical"``), the file the other micro
controllers write.

Both commands are ``confirmed`` in data/cmd_layouts.json since the rig session of 2026-12-25
(docs/unit-commands.md): posted, taken, and read back from a save. The same session showed that a
division of a country the game's AI runs keeps such an order only until the allocator's next
pass, so the unit orders go beside the mod-route steering, not in its place. ``command_route``
still refuses a layout the rig has not confirmed unless told otherwise.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

PER_HOUR = 10
DECISIONS_FILE = "micro_decisions.jsonl"
NAME = "tactical"
REDEPLOY, MOVE = "redeploy", "move"
#: order kind -> the command class it is posted as. The controller builds nothing else.
COMMANDS = {REDEPLOY: "CStrategicRedeploymentCommand", MOVE: "CMoveCommand"}
#: The one other command the route posts: an autosave, so a fresh save names the divisions (#639).
SAVE_COMMAND = "CAutosave"
#: Intent actions that carry unit orders (the rest are postures the game's AI carries out).
UNIT_ACTIONS = ("move", "pull_back")
#: Seconds channel_post waits for the DLL's ack line.
ACK_S = 2.0


@dataclass(frozen=True)
class UnitOrder:
    division: str                  # world.Division.key, "<id>:<type>"
    province: int
    kind: str                      # REDEPLOY | MOVE
    intent: str = ""
    reason: str = ""

    @property
    def handle(self) -> tuple[int, int]:
        """``(type, id)``, the order the command's blob takes them in."""
        ident, _, kind = self.division.partition(":")
        return int(kind), int(ident)


@dataclass
class Posted:
    """How one post went. ``ok``: the session took the command. ``guard``: the command's own
    validity check refused it (the engine's refusal, not the harness's). ``unavailable``: the
    command route cannot carry it now (no DLL, an unconfirmed layout): not the division's fault,
    so the order is left for the mod route."""

    ok: bool
    guard: bool = False
    #: Sent, and no ack came back in time: the game may still have run it.
    pending: bool = False
    unavailable: bool = False
    text: str = ""


class HourBudget:
    """The two caps, counted per in-game hour and kept in ``<run_dir>/micro_budget.json``, so a
    restart inside an hour does not start a second budget.

    The hour only moves forward. A reading a little behind the current hour (a stale tail of
    game.log, a date without its hour) is the current hour still; only one more than
    ``RELOAD_HOURS`` behind is a reload, which starts a new hour."""

    FILE = "micro_budget.json"
    RELOAD_HOURS = 48

    def __init__(self, per_hour: int = PER_HOUR, run_dir: Path | None = None):
        self.per_hour = max(0, int(per_hour))
        self.path = Path(run_dir) / self.FILE if run_dir else None
        self.hour: int | None = None
        self.count = 0
        self.divisions: set[str] = set()
        if self.path is not None and self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self.hour, self.count = int(raw["hour"]), int(raw["count"])
                self.divisions = {str(k) for k in raw.get("divisions", ())}
            except (OSError, ValueError, TypeError, KeyError):
                self.hour, self.count, self.divisions = None, 0, set()

    def at(self, hour: int) -> int:
        """The hour the caps are counted in for a reading of ``hour``."""
        if self.hour is None or hour > self.hour or self.hour - hour > self.RELOAD_HOURS:
            self.hour, self.count, self.divisions = int(hour), 0, set()
            self._save()
        return self.hour

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"hour": self.hour, "count": self.count,
                                             "divisions": sorted(self.divisions)}), encoding="utf-8")
        except OSError:
            pass

    def refusal(self, hour: int, division: str) -> str | None:
        """Why this division cannot be ordered in ``hour``, None when it can."""
        self.at(hour)
        if division in self.divisions:
            return "this division already has an order this hour"
        if self.count >= self.per_hour:
            return f"{self.per_hour} unit orders already given this hour"
        return None

    def spend(self, hour: int, division: str) -> None:
        self.at(hour)
        self.count += 1
        self.divisions.add(division)
        self._save()

    def left(self, hour: int) -> int:
        self.at(hour)
        return max(0, self.per_hour - self.count)


def _provinces(layer, state: int) -> list[int]:
    found = getattr(layer, "states", {}).get(int(state)) if layer is not None else None
    return list(getattr(found, "provinces", None) or ())


def _is_land(layer, province: int) -> bool:
    prov = getattr(layer, "provinces", {}).get(province)
    return getattr(prov, "kind", "land") == "land"


def standing_at(divisions: Iterable, state: int, layer=None) -> list:
    """The own divisions on the front at ``state``: those standing in it; when none do (the model
    named the enemy state its line faces), those in the provinces next to it."""
    divs = list(divisions)
    inside = [d for d in divs if d.state == int(state)]
    if inside or layer is None:
        return inside
    near: set[int] = set()
    for p in _provinces(layer, state):
        near.update(layer.neighbours(p))
    return [d for d in divs if d.province in near]


def at_source(divisions: Iterable, state: int, layer=None, inside: bool | None = None) -> list:
    """The divisions at an intent's source in a later save, read the way the source was read
    when the intent was given (``Intent.source_inside``): True, those standing in the state;
    False (the model named the enemy state its line faces), those in the provinces next to it;
    None (not recorded), ``standing_at``. The mode is fixed so that a source a move has emptied
    reads empty, and the divisions that left it are not counted as back."""
    divs = list(divisions)
    if inside is None:
        return standing_at(divs, state, layer)
    if inside or layer is None:
        return [d for d in divs if d.state == int(state)]
    near: set[int] = set()
    for p in _provinces(layer, state):
        near.update(layer.neighbours(p))
    return [d for d in divs if d.province in near]


def touching(layer, a: int, b: int) -> bool:
    """Whether states ``a`` and ``b`` share a province border."""
    there = set(_provinces(layer, b))
    return any(n in there for p in _provinces(layer, a) for n in layer.neighbours(p))


#: The arrival radius (#923): a division within this many provinces of its destination state is
#: counted ``within_2`` by :func:`outcomes`, beside the old ``arrived`` (in the state). The rig
#: probes of #869 found the game's AI uses a division that arrives near its front locally: 7 of 10
#: marched divisions stood 1 to 3 provinces from the destination after 21 days, 1 of 10 in it.
NEAR_STEPS = 2
#: With concentration on (``conc=micro``, #923) the hold pass leaves a division alone while it
#: stands within this many provinces of the destination state: the goal is force in the sector,
#: fought by the AI, not a division on one province.
SECTOR_STEPS = 2


def near_state(layer, province: int | None, state: int, steps: int) -> bool:
    """Whether ``province`` is in ``state`` or at most ``steps`` province borders from it."""
    if layer is None or province is None:
        return False
    target = set(_provinces(layer, state))
    seen, edge = {province}, [province]
    for _ in range(steps + 1):
        if any(p in target for p in edge):
            return True
        nxt = []
        for p in edge:
            for n in layer.neighbours(p):
                if n not in seen:
                    seen.add(n)
                    nxt.append(n)
        edge = nxt
    return False


def destination(divisions: Iterable, state: int, layer, avoid: Iterable[int] = ()) -> int | None:
    """The province of ``state`` a moved division is sent to: where most own divisions already
    stand in it (so it is a province the country holds), else its lowest-numbered land province.
    Provinces in ``avoid`` are never picked (None when that leaves none)."""
    skip = set(avoid)
    counts: dict[int, int] = {}
    for d in divisions:
        if d.state == int(state) and d.province not in skip:
            counts[d.province] = counts.get(d.province, 0) + 1
    if counts:
        return min(counts, key=lambda p: (-counts[p], p))
    land = sorted(p for p in _provinces(layer, state) if _is_land(layer, p) and p not in skip)
    return land[0] if land else None


def target_of(divisions: Iterable, state: int, layer, kind: str,
              battles: Iterable[int] = (), others: Iterable[int] = ()) -> tuple[int | None, str, str]:
    """``(province, kind, note)`` for a move into ``state``. The game refuses a strategic
    redeployment whose destination province has a land battle in it (#731: 0 of 5 such posts
    taken in the rig, 10 of 10 to provinces without one, front and enemy-owned ones included), and
    ``destination`` alone picks where most own divisions stand, which on a front is the province
    being fought over. So a redeployment goes to a province of the state with no battle in the
    save the divisions came from; when every province has one it goes as a ``CMoveCommand`` to the
    usual province. A march (``MOVE``) keeps the usual province: its check does not test battles.

    ``others``: provinces the save shows another country controlling (#805). Neither kind goes to
    one: a player cannot march a division into an enemy-held province beyond the line, and the
    rig's refused marches included marches into a state the enemy had taken since the order was
    planned. When every province of the state is held by another the province is None."""
    divs = list(divisions)
    lost = set(others)
    if kind != REDEPLOY:
        return destination(divs, state, layer, avoid=lost), kind, ""
    fought = set(battles) | lost
    quiet = destination(divs, state, layer, avoid=fought)
    if quiet is not None:
        usual = destination(divs, state, layer, avoid=lost)
        note = (f"; to province {quiet}, not {usual}: a battle is fought there and the game refuses "
                "a strategic redeployment into a battle" if usual != quiet and usual in fought else "")
        return quiet, REDEPLOY, note
    usual = destination(divs, state, layer, avoid=lost)
    if usual is None:
        return None, kind, ""
    return usual, MOVE, ("; as a march: every province of the state has a battle, and the game "
                         "refuses a strategic redeployment into one")


#: Times one division is asked for before the intent gives it up (the engine keeps refusing it).
MAX_TRIES = 3

#: Provinces of one intent's destination the game may refuse a redeployment into before the
#: intent's orders go as marches (#810). A refusal most likely means a battle started there after
#: the save the controller read (#731), so another quiet province of the state is tried first; a
#: second refusal suggests the cause is not the province, and the #660 march takes over.
RETARGETS = 2


def aim(divisions: Iterable, state: int, layer, kind: str, battles: Iterable[int] = (),
        refused: Iterable[int] = (), others: Iterable[int] = ()) -> tuple[int | None, str, str]:
    """``target_of`` for an intent whose redeployments the game has refused at ``refused``
    (``Intent.refused_at``, #810): those provinces are avoided like the battles of the save, and
    once ``RETARGETS`` of them have been refused a redeployment goes as a ``CMoveCommand`` to the
    usual province instead."""
    refused = list(dict.fromkeys(int(p) for p in refused))
    if kind == REDEPLOY and len(refused) >= RETARGETS:
        usual = destination(list(divisions), state, layer, avoid=others)
        if usual is None:
            return None, kind, ""
        return usual, MOVE, ("; as a march: the game refused strategic redeployments to provinces "
                             + ", ".join(str(p) for p in refused))
    target, kind, note = target_of(divisions, state, layer, kind, set(battles) | set(refused), others)
    if refused and kind == REDEPLOY:
        note += (f"; the game refused a strategic redeployment to province "
                 f"{', '.join(str(p) for p in refused)}")
    return target, kind, note


def source_of(intent, divisions: Iterable, layer) -> list[str]:
    """The keys of the divisions on the front at the intent's state, read once, when the intent
    is given: later saves show the front emptying, and the controller must not go on to take the
    neighbours' divisions instead."""
    return sorted(d.key for d in standing_at(divisions, intent.state, layer)
                  if d.key and ":" in d.key)


def wanted(intent) -> int:
    """How many divisions the intent moves: its count, or every division of its source."""
    have = len(intent.source or ())
    return min(int(intent.divisions), have) if intent.divisions is not None else have


def plan(intent, divisions: Iterable, layer, taken: Iterable[str] = (),
         battles: Iterable[int] = (), retreating: Iterable[str] = (),
         others: Iterable[int] = ()) -> tuple[list[UnitOrder], str | None]:
    """``(orders, why_not)``: the unit orders still owed for ``intent``, or the reason it has
    none. Only the divisions of ``intent.source`` (``source_of``) are candidates. A move takes
    the divisions with the most organisation (they are going to fight); a pull back takes the
    weakest first (they need the rest most); a division the game refused goes behind the ones not
    yet tried, and is given up after MAX_TRIES. Ties go by the handle, so the same save always
    gives the same orders. ``taken``: divisions another intent has ordered, which this one leaves
    alone (two intents never pull one division two ways). ``battles``: provinces with a land
    battle in the save (``target_of``, #731). ``retreating``: divisions the save shows retreating,
    which cannot be given orders until they stand: they are left out until a save shows them
    standing (#775; #805: two of the five refused marches whose same-hour save the rig kept were
    of retreating divisions). ``others``: provinces the save shows another country controlling,
    which no order goes to (``target_of``)."""
    if intent.action not in UNIT_ACTIONS:
        return [], f"{intent.action} is carried out by the game's AI under the front order"
    if intent.to_state is None:
        return [], "no destination state: the game's AI decides where they go"
    if intent.source is None:
        return [], "the divisions at the source were never read"
    divs = list(divisions)
    already = set(intent.ordered)
    owed = wanted(intent) - len(already)
    if owed <= 0:
        return [], DONE
    kind = MOVE if touching(layer, intent.state, intent.to_state) else REDEPLOY
    target, kind, note = aim(divs, intent.to_state, layer, kind, battles,
                             getattr(intent, "refused_at", None) or (), others)
    if target is None:
        if others and _provinces(layer, intent.to_state):
            return [], (f"every province of state {intent.to_state} is held by another country: "
                        "a division cannot march into it; an attack intent can take it back")
        return [], f"state {intent.to_state} has no province on this map"
    busy = set(taken) - already
    source = set(intent.source)
    tries = intent.tries
    falling_back = set(retreating)
    pool = [d for d in divs if d.key in source and d.key not in already and d.key not in busy
            and tries.get(d.key, 0) < MAX_TRIES]
    standing = [d for d in pool if d.key not in falling_back]
    if pool and not standing:
        return [], (f"the {len(pool)} division(s) left to order are retreating: a retreating "
                    "division cannot be given orders until it stands")
    pool = standing
    if not pool:
        return [], DONE

    def org(d) -> float:
        return float(d.organisation) if d.organisation is not None else 0.0

    def handle(d) -> tuple[int, int]:
        ident, _, kind = d.key.partition(":")
        return int(kind or 0), int(ident)

    strongest_first = intent.action == "move"
    pool.sort(key=lambda d: (tries.get(d.key, 0),
                             (-org(d) if strongest_first else org(d)), handle(d)))
    reason = (f"{intent.action} from state {intent.state} to state {intent.to_state} "
              f"(intent {intent.id}){note}")
    out = [UnitOrder(d.key, target, kind, intent.id, reason) for d in pool[:owed]]
    return [as_march(o, intent) for o in out], None


def as_march(order: UnitOrder, intent) -> UnitOrder:
    """``order`` as a ``CMoveCommand`` to the same province when the game's own check has refused
    a strategic redeployment of ``intent`` to that province (``intent.refused_at``, #810; the
    division in ``intent.march``, #660); otherwise ``order``. ``aim`` steers the intent's orders
    away from a refused province, so this only catches an order planned before the refusal.

    Why the whole intent and not only the refused division: the redeployment's check
    (``CUnitStrategicMoveAction``, vtable slot 10, 0x12ca140) tests the handle, that the province
    exists, then asks the strategic path search (0x12c8ec0 -> 0xe9e5e0) for a route from where
    the division stands to the province, and refuses a province with a land battle in it (#731,
    the rig probe). ``target_of`` already avoids the battles of the save; this catches one that
    started since. ``CMoveCommand``'s check asks only the unit's can-move test of the target. The
    refusal follows the destination, which the intent's divisions share (docs/unit-commands.md,
    "Why the redeployment was refused")."""
    if order.kind != REDEPLOY or not getattr(intent, "march", None) \
            or order.province not in (getattr(intent, "refused_at", None) or ()):
        return order
    first = intent.march[0]
    why = ("the game refused it" if order.division == first
           else f"the game refused the redeployment of {first}")
    return UnitOrder(order.division, order.province, MOVE, order.intent,
                     f"{order.reason}; as a march: {why} as a strategic redeployment")


#: plan's reason when nothing more can be ordered for an intent: it is finished.
DONE = "no division left to order"


def recipe(order: UnitOrder, *, allow_static: bool = False, layouts: dict | None = None):
    """The cmdchannel.Recipe for one unit order. ValueError when the layout may not be used."""
    from .. import cmdchannel

    if order.kind not in COMMANDS:
        raise ValueError(f"not a unit order: {order.kind!r}")
    unit_type, unit_id = order.handle
    return cmdchannel.recipe_for(COMMANDS[order.kind], layouts=layouts, allow_static=allow_static,
                                 unit_type=unit_type, unit_id=unit_id, province=int(order.province))


#: The order the command route of the ``fronts`` kind takes (decisions.routes_for):
#: ``{"name": "unit_order", "arguments": {"division": "<id>:<type>", "province": n, "kind":
#: "redeploy" | "move"}}``.
UNIT_ORDER = "unit_order"


def as_order(order: UnitOrder) -> dict:
    return {"name": UNIT_ORDER, "arguments": {"division": order.division,
                                              "province": int(order.province), "kind": order.kind}}


def from_order(order: dict) -> UnitOrder:
    args = (order or {}).get("arguments") or {}
    if (order or {}).get("name") != UNIT_ORDER:
        raise ValueError(f"not a unit order: {(order or {}).get('name')!r}")
    division, kind = str(args.get("division", "")), str(args.get("kind", ""))
    ident, sep, unit_type = division.partition(":")
    if not (sep and ident.isdigit() and unit_type.isdigit()):
        raise ValueError(f"division must be '<id>:<type>' from the save, not {division!r}")
    if kind not in COMMANDS:
        raise ValueError(f"kind must be one of {', '.join(COMMANDS)}")
    return UnitOrder(division, int(args["province"]), kind)


def command_route(channel, *, allow_static: bool = False, wait_s: float = ACK_S,
                  layouts: dict | None = None,
                  sleep: Callable[[float], None] = time.sleep,
                  clock: Callable[[], float] = time.monotonic,
                  why: Callable[[], str | None] | None = None,
                  saves: Path | None = None) -> Callable[[dict], object]:
    """The command route of the ``fronts`` kind: ``route(order) -> baked.Delivered`` over a
    cmdchannel.CommandChannel. ``live`` and ok: the session took the command; ``guard``: the
    command's own validity check refused it; ``plan``: the route cannot carry it (not ready, a
    layout the rig has not confirmed), nothing was sent. A move the injected DLL cannot carry
    (CMoveCommand needs recipe v3) is sent as a strategic redeployment, which fits v2.

    ``channel`` is a CommandChannel, or a callable returning one or None (cmdchannel.Link.channel,
    what a play-ai session has: the DLL is attached when the game has settled, and again after a
    relaunch). ``why()`` says why that callable gave None. ``route.why_not()`` is the reason no
    unit order can go out now (None when one can), asked by the front desk before it promises
    the model direct orders.

    ``route.saves`` is the folder the game writes its saves to (None: not known), and
    ``route.save_now()`` asks the game for an autosave over the same channel (``CAutosave``,
    confirmed in the rig: ``autosave.hoi4`` within about 2 s, also while paused). The front desk
    reads the own divisions from such a save when no fresh one is on disk (#639, own_units.py).
    It is not a unit order and does not count against the caps; it never pauses the game."""
    from .. import cmdchannel
    from ..baked import Delivered

    def resolve():
        found = channel() if callable(channel) else channel
        if found is None:
            reason = (why() if why is not None else None) or "no game to attach to yet"
            raise cmdchannel.NotReady(f"the command DLL is not in the game ({reason})")
        return found

    def ack(live, seq: int) -> str | None:
        # The session's channel is shared with the clock and the production route, on other
        # threads: whoever calls deliver() first takes the new lines. So the ack is looked for in
        # what the channel keeps (``_acks``, every line it has read), not only in this call's.
        end = clock() + wait_s
        mark = f"|seq={seq}|"
        while True:
            fresh = live.deliver()
            for line in (*fresh, *reversed(list(getattr(live, "_acks", ())))):
                if mark in line:
                    return line
            if clock() >= end:
                return None
            sleep(0.05)

    def route(order: dict):
        note = ""
        try:
            unit = from_order(order)
            live = resolve()
            built = recipe(unit, allow_static=allow_static, layouts=layouts)
            if built.wire > cmdchannel.recipe_version(live.transport) and unit.kind == MOVE:
                built = recipe(UnitOrder(unit.division, unit.province, REDEPLOY),
                               allow_static=allow_static, layouts=layouts)
                note = " (as a strategic redeployment: the injected DLL takes recipe v2)"
            seq = live.post(built)
        except (ValueError, cmdchannel.NotReady) as exc:
            return Delivered("plan", False, text=str(exc))
        line = ack(live, seq)
        if line is None:
            return Delivered("live", False, pending=True,
                             text=f"no ack for seq {seq} within {wait_s:g}s{note}")
        if "|guard=1" in line:
            return Delivered("live", False, guard=True,
                             text=f"the game's own check refused it{note}")
        return Delivered("live", "|posted=1" in line, text=line.rsplit("LLMB|", 1)[-1] + note)

    def why_not() -> str | None:
        try:
            live = resolve()
            # the redeployment is the command every DLL build carries: its layout decides
            recipe(UnitOrder("0:0", 0, REDEPLOY), allow_static=allow_static, layouts=layouts)
        except (ValueError, cmdchannel.NotReady) as exc:
            return str(exc)
        ready = getattr(live, "ready", None)
        if callable(ready) and not ready():
            return "the command DLL in the game is not ready (signatures unmatched or no ready line)"
        return None

    def save_now() -> int:
        """Post ``CAutosave`` (flag 1) and return its sequence number; NotReady or ValueError
        when it cannot be sent. The ack is not waited for: the save on disk is the answer. With
        nobody playing, a save another request asked for may be on its way: nothing is posted
        then, and the number is 0 (#1455)."""
        from .. import save_guard

        # one path for every harness save: a person's own autosave is put back (#1090)
        saved = save_guard.guarded(
            lambda: resolve().post(cmdchannel.recipe_for(SAVE_COMMAND, layouts=layouts,
                                                         allow_static=allow_static, flag=1)),
            autosave=(Path(saves) / "autosave.hoi4") if saves is not None else None, wait=False,
            why="the front micro's read of its units")
        if saved.ack is None:
            raise ValueError(saved.why or "the save request was not posted")
        return 0 if isinstance(saved.ack, save_guard.Shared) else saved.ack

    route.why_not = why_not
    route.save_now = save_now
    route.saves = Path(saves) if saves is not None else None
    return route


def post_via(route: Callable[[dict], object]) -> Callable[[UnitOrder], Posted]:
    """The controller's ``post`` over a ``fronts`` command route."""

    def post(order: UnitOrder) -> Posted:
        try:
            got = route(as_order(order))
        except Exception as exc:  # noqa: BLE001 - a route that raised did not deliver
            return Posted(False, unavailable=True, text=f"{type(exc).__name__}: {exc}")
        text = getattr(got, "text", "") or ""
        if getattr(got, "channel", None) != "live":
            return Posted(False, unavailable=True, text=text)
        return Posted(bool(getattr(got, "ok", False)), guard=bool(getattr(got, "guard", False)),
                      pending=bool(getattr(got, "pending", False)), text=text)

    return post


class Controller:
    """Posts the unit orders of the standing intents, inside the caps.

    ``post(UnitOrder) -> Posted`` is the command route (``post_via``), or None when there is
    none: then ``tick`` does nothing and says why once. ``divisions() -> list[world.Division] |
    None`` is the newest save's own divisions (None: no save, or one too old to act on),
    ``layer`` the map (or a callable returning it). ``saved()`` is called after every post, so
    a crash mid-pass does not forget which divisions already have their order."""

    def __init__(self, tag: str, run_dir: Path | None, *, post: Callable[[UnitOrder], Posted] | None,
                 divisions: Callable[[], list | None], layer=None, per_hour: int = PER_HOUR,
                 log: Callable[[str], None] | None = None,
                 saved: Callable[[], None] | None = None):
        self.tag = tag.upper()
        self.run_dir = Path(run_dir) if run_dir else None
        self.post, self.divisions, self._layer = post, divisions, layer
        self.budget = HourBudget(per_hour, run_dir)
        #: how long after an intent the hold pass looks at its divisions; 0: no hold (#798)
        self.hold_hours = HOLD_HOURS
        #: 0: a division is held only in its destination state; SECTOR_STEPS with conc=micro (#923)
        self.sector_steps = 0
        self.log = log or (lambda text: None)
        self.saved = saved or (lambda: None)
        #: (intent id, hour) pairs whose deferral is already logged: one row an hour, not one a tick.
        self._deferred: set[tuple[str, int]] = set()
        self._idle: str | None = None
        #: The #833 probe (micro/probe805.Probe), set on a rig run: told of every refused march.
        self.probe = None

    @property
    def layer(self):
        return self._layer() if callable(self._layer) else self._layer

    def available(self) -> bool:
        return self.post is not None

    def _row(self, hour: int | None, what: str, **fields) -> dict:
        row = {"controller": NAME, "tag": self.tag, "hour": hour, "what": what, **fields}
        if "division" in fields and hour is not None:
            # #734: how old the save this order was decided on is, in game hours
            date = getattr(self.divisions, "date", None)
            if date:
                from ..watch import game_hour

                saved = game_hour(date)
                if saved is not None:
                    row["save_age_h"] = int(hour) - saved
        if self.run_dir is not None:
            try:
                self.run_dir.mkdir(parents=True, exist_ok=True)
                with (self.run_dir / DECISIONS_FILE).open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, sort_keys=True) + "\n")
            except OSError:
                pass
        return row

    def _skip(self, hour: int | None, why: str) -> list[dict]:
        """A pass that could not run: logged once per reason, not once per tick."""
        if why == self._idle:
            return []
        self._idle = why
        self.log(f"micro {self.tag}: no unit orders: {why}")
        return [self._row(hour, "skipped", reason=why)]

    def _finish(self, hour: int, intent) -> dict:
        intent.status = "done"
        short = wanted(intent) - len(intent.ordered)
        fields = {"intent": intent.id, "divisions": list(intent.ordered)}
        if short > 0:
            fields["short"] = short
            fields["reason"] = (f"{short} could not be ordered (the game refused them, another "
                                "intent has them, or they are gone)")
        return self._row(hour, "done", **fields)

    def tick(self, hour: int | None, intents: Iterable) -> list[dict]:
        """One pass at in-game ``hour``: post what the caps allow. Returns the rows it logged.
        ``intents`` are front_intent.Intent; their ``ordered`` and ``tries`` are updated in
        place."""
        everyone = list(intents)
        work = [i for i in everyone if i.action in UNIT_ACTIONS and i.status == "standing"
                and i.to_state is not None]
        if not work:
            return []
        if hour is None:
            return self._skip(None, "the game hour is not known (no stamped line in game.log)")
        if self.post is None:
            return self._skip(hour, "no command route (the command DLL is not attached)")
        divisions = self.divisions()
        if divisions is None:
            return self._skip(hour, "no fresh save: where the divisions stand is not known")
        layer = self.layer
        if layer is None:
            return self._skip(hour, "the map is not loaded: no province to send a division to")
        hour = self.budget.at(hour)
        self._deferred = {key for key in self._deferred if key[1] == hour}
        # the provinces with a land battle, from the same save as the divisions (#731)
        battles = frozenset(getattr(self.divisions, "battles", None) or ())
        retreating = frozenset(getattr(self.divisions, "retreating", None) or ())
        rails = frozenset(getattr(self.divisions, "redeploying", None) or ())
        # the provinces another country controls, from the same save (#805)
        others = frozenset(getattr(self.divisions, "others", None) or ())
        rows: list[dict] = []
        for intent in work:
            # a finished intent's divisions too: the save may still show them at the source
            taken = {key for other in everyone if other is not intent for key in other.ordered}
            orders, why = plan(intent, divisions, layer, taken, battles, retreating, others)
            if not orders:
                if why == DONE:
                    rows.append(self._finish(hour, intent))
                    self.saved()
                elif why:
                    rows += self._skip(hour, f"intent {intent.id}: {why}")
                continue
            waiting = 0
            aimed_away = 0
            for order in orders:
                if order.kind == REDEPLOY and order.province in (getattr(intent, "refused_at", None) or ()):
                    # the game refused a redeployment there earlier in this pass: the next hour
                    # aims the rest at another province of the state (#810)
                    aimed_away += 1
                    continue
                if self.budget.refusal(hour, order.division) is not None:
                    waiting += 1
                    continue
                posted = self.post(order)
                if posted.unavailable:
                    # the route, not the division: nothing was sent, nothing counts against the cap
                    rows += self._skip(hour, f"the command route cannot carry it: {posted.text}")
                    return rows
                self._idle = None
                self.budget.spend(hour, order.division)
                base = {"intent": intent.id, "division": order.division, "province": order.province,
                        "command": COMMANDS[order.kind], "reason": order.reason, "text": posted.text}
                if order.division in retreating:
                    base["retreating"] = True     # the save shows it falling back (#775)
                if order.division in rails:
                    base["redeploying"] = True    # on the rails in the save (#775)
                if order.kind == MOVE and getattr(intent, "march", None):
                    base["instead_of"] = COMMANDS[REDEPLOY]
                    if order.division in intent.march:
                        base["retry"] = True
                if posted.ok or posted.pending:
                    # no ack is not a refusal: the game may have run it, so it is not sent twice
                    intent.ordered.append(order.division)
                    rows.append(self._row(hour, "posted" if posted.ok else "posted, no ack", **base))
                else:
                    # spent above: the one-per-division cap keeps it from being asked again this hour
                    intent.tries[order.division] = intent.tries.get(order.division, 0) + 1
                    extra = {}
                    march = getattr(intent, "march", None)
                    if posted.guard and order.kind == REDEPLOY and march is not None:
                        # #731: most likely a battle started in the province after the save.
                        # The province is marked, and the intent's later orders go to another
                        # quiet province of the state (#810), or after RETARGETS refused
                        # provinces as CMoveCommand marches (#660). The refusal counts as a try,
                        # so MAX_TRIES still bounds every division.
                        if order.division not in march:
                            march.append(order.division)
                        refused_at = getattr(intent, "refused_at", None)
                        if refused_at is not None and order.province not in refused_at:
                            refused_at.append(order.province)
                        if refused_at is not None and len(refused_at) < RETARGETS:
                            extra["then"] = (f"{COMMANDS[REDEPLOY]} to another province of state "
                                             f"{intent.to_state} in a later hour, for this "
                                             "division and the intent's other orders")
                        else:
                            extra["then"] = (f"{COMMANDS[MOVE]} in a later hour, and the intent's "
                                             "other orders as marches")
                    rows.append(self._row(hour, "refused by the game" if posted.guard
                                          else "not posted", tries=intent.tries[order.division],
                                          **base, **extra))
                    if posted.guard and order.kind == MOVE and self.probe is not None:
                        took = [{"division": r["division"], "province": r.get("province"),
                                  "command": r.get("command")} for r in rows
                                 if r.get("what") in ("posted", "posted, no ack")]
                        got = self.probe.refused(hour, order.division, order.province, took)
                        if got is not None:
                            rows.append(self._row(hour, "probe", intent=intent.id,
                                                  division=order.division, **got))
                self.saved()
            if aimed_away:
                rows.append(self._row(hour, "aimed away", intent=intent.id, waiting=aimed_away,
                                      province=intent.refused_at[-1],
                                      reason=f"the game refused a strategic redeployment to "
                                             f"province {intent.refused_at[-1]}: {aimed_away} "
                                             "orders go to another province in a later hour"))
            if waiting and (intent.id, hour) not in self._deferred:
                self._deferred.add((intent.id, hour))
                rows.append(self._row(hour, "deferred", intent=intent.id, waiting=waiting,
                                      reason=f"{self.budget.per_hour} unit orders an hour, one per "
                                             f"division: {waiting} wait for a later hour"))
            if not waiting and plan(intent, divisions, layer, taken, battles, retreating,
                                    others)[1] == DONE:
                rows.append(self._finish(hour, intent))
                self.saved()
        return rows

    def hold(self, hour: int | None, intents: Iterable) -> list[dict]:
        """The hold pass (``HOLD_HOURS``): for each finished command-route move or pull back still
        inside its hold, at most every ``HOLD_EVERY_HOURS``, the divisions it ordered that a save
        newer than the last look shows astray (``strays``) are ordered to the destination again,
        inside the same caps. A save older than the last look is not read for it: the
        divisions would look as they did then."""
        if hour is None or self.post is None or self.hold_hours <= 0:
            return []
        due = []
        for i in intents:
            if i.action not in UNIT_ACTIONS or i.to_state is None or i.status != "done" \
                    or not i.ordered or i.hour is None:
                continue
            if hour - int(i.hour) > self.hold_hours:
                continue
            last = getattr(i, "checked_hour", None)
            # the first look comes HOLD_EVERY_HOURS after the intent: the march takes days
            if hour - int(last if last is not None else i.hour) < HOLD_EVERY_HOURS:
                continue
            due.append(i)
        if not due:
            return []
        divisions = self.divisions()
        if divisions is None:
            return []
        saved_at = None
        date = getattr(self.divisions, "date", None)
        if date:
            from ..watch import game_hour

            saved_at = game_hour(date)
        layer = self.layer
        if layer is None:
            return []
        hour = self.budget.at(hour)
        battles = frozenset(getattr(self.divisions, "battles", None) or ())
        headings = getattr(self.divisions, "headings", None) or {}
        retreating = frozenset(getattr(self.divisions, "retreating", None) or ())
        rails = frozenset(getattr(self.divisions, "redeploying", None) or ())
        others = frozenset(getattr(self.divisions, "others", None) or ())
        rows: list[dict] = []
        for intent in due:
            since = getattr(intent, "checked_hour", None)
            floor = since if since is not None else int(intent.hour)
            if saved_at is not None and saved_at <= floor:
                continue                     # the save is older than the last look: wait for one
            intent.checked_hour = hour
            astray = strays(intent, divisions, layer, headings, sector_steps=self.sector_steps)
            arrived = sum(1 for d in divisions if d.key in set(intent.ordered)
                          and d.state == int(intent.to_state))
            # a retreating division cannot be ordered: it is looked at again next time (#775)
            falling = [d for d in astray if d.key in retreating]
            astray = [d for d in astray if d.key not in retreating]
            if not astray:
                extra = {"retreating": len(falling)} if falling else {}
                rows.append(self._row(hour, "held", intent=intent.id, arrived=arrived,
                                      ordered=len(intent.ordered), **extra))
                self.saved()
                continue
            for d in astray:
                if self.budget.refusal(hour, d.key) is not None:
                    break
                kind = MOVE if d.state is not None and touching(layer, d.state, intent.to_state) \
                    else REDEPLOY
                target, kind, note = aim(divisions, intent.to_state, layer, kind, battles,
                                         getattr(intent, "refused_at", None) or (), others)
                if target is None:
                    break
                order = UnitOrder(d.key, target, kind, intent.id,
                                  f"hold {intent.id}: back to state {intent.to_state} from state "
                                  f"{d.state}{note}")
                posted = self.post(order)
                if posted.unavailable:
                    rows += self._skip(hour, f"the command route cannot carry it: {posted.text}")
                    return rows
                self.budget.spend(hour, d.key)
                held = getattr(intent, "held", None)
                if held is not None:
                    held[d.key] = held.get(d.key, 0) + 1
                refused_at = getattr(intent, "refused_at", None)
                if posted.guard and kind == REDEPLOY and refused_at is not None \
                        and target not in refused_at:
                    refused_at.append(target)     # the next re-order aims elsewhere (#810)
                flags = {"redeploying": True} if d.key in rails else {}
                rows.append(self._row(hour, "re-ordered" if posted.ok or posted.pending
                                      else "re-order refused", **flags, intent=intent.id, division=d.key,
                                      province=target, command=COMMANDS[kind], was_state=d.state,
                                      arrived=arrived, reason=order.reason, text=posted.text))
                self.saved()
        return rows


#: The hold: for this many game hours after a move or pull back is given, the divisions it ordered
#: are looked at again every HOLD_EVERY_HOURS, and one that a fresh save shows away from the
#: destination and not marching to it is ordered there again, at most MAX_REORDERS times. A
#: division of a country the game's AI runs keeps a player order only until the army pass takes it
#: back (3.5 game days in the 2026-12-26 rig probe; a new army made with COrderGroupCommand was
#: regrouped as fast, see docs/front-intent.md "Holding").
HOLD_HOURS = 30 * 24
HOLD_EVERY_HOURS = 48
MAX_REORDERS = 4


def strays(intent, divisions: Iterable, layer, headings: dict | None = None, *,
           sector_steps: int = 0) -> list:
    """The divisions ``intent`` ordered that a later save shows neither in its destination state
    nor marching to it (the last province of their path is not in it), and that may still be
    ordered again. Gone divisions are not strays. With ``sector_steps`` (concentration, #923) a
    division standing, or marching to a province, within that many provinces of the destination
    state is not a stray either: the AI fights it there."""
    if intent.to_state is None:
        return []
    heads = headings or {}
    held = getattr(intent, "held", None) or {}
    out = []
    by_key = {d.key: d for d in divisions}
    for key in intent.ordered:
        d = by_key.get(key)
        if d is None or d.state == int(intent.to_state):
            continue
        head = heads.get(key)
        going = layer.state_of(head) if head is not None and layer is not None else None
        if going == int(intent.to_state):
            continue
        if sector_steps > 0 and (near_state(layer, d.province, int(intent.to_state), sector_steps)
                                 or near_state(layer, head, int(intent.to_state), sector_steps)):
            continue
        if held.get(key, 0) >= MAX_REORDERS:
            continue
        out.append(d)
    return out


def outcomes(intent, divisions: Iterable, layer=None, *, by_state: bool | None = None) -> dict:
    """What became of the divisions ``intent`` ordered, from a later save: ``arrived`` (standing
    in the destination state), ``sent_back`` (standing at the source again: the game's AI took
    them back, or they never left), ``on_the_way`` (anywhere else) and ``gone`` (no longer in the
    save). The measure #304 asks for before the controller is trusted: a move the AI undoes shows
    here, not in the ack.

    The source is read as it was when the intent was given (``at_source``; ``by_state``
    overrides the intent's own ``source_inside``). ``standing_at`` alone falls back to the
    provinces next to a state nobody stands in, which is right for naming a front and wrong once
    a move has emptied the source: the divisions that left would count as back."""
    by_key = {d.key: d for d in divisions}
    inside = by_state if by_state is not None else getattr(intent, "source_inside", None)
    back = {d.key for d in at_source(by_key.values(), intent.state, layer, inside)}
    out = {"ordered": len(intent.ordered), "arrived": 0, "sent_back": 0, "on_the_way": 0, "gone": 0,
           "within_2": 0}
    for key in intent.ordered:
        d = by_key.get(key)
        if d is not None and intent.to_state is not None and (
                d.state == int(intent.to_state)
                or near_state(layer, d.province, int(intent.to_state), NEAR_STEPS)):
            out["within_2"] += 1           # beside the old categories, not instead of them (#923)
        if d is None:
            out["gone"] += 1
        elif intent.to_state is not None and d.state == int(intent.to_state):
            out["arrived"] += 1
        elif key in back:
            out["sent_back"] += 1
        else:
            out["on_the_way"] += 1
    return out
