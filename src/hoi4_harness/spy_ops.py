"""The operations screen by command (#1076): what it lets a country prepare, crew, launch and
cancel, read from a text save and the game's files, with its checks.

The screen's own order of things, which these orders keep: *prepare* (``CCreateOperationCommand``)
starts collecting the operation's civilian factories and equipment; operatives can be assigned
only from then on (``CReserveOperativeForOperationCommand``, one slot at a time); *launch*
(``CLaunchOperationCommand``) when everything is there; an operation that has started cannot be
cancelled. Reserving says nothing when it fails, so the next save tells.

The engine's own checks (0xad39f0 before preparing, 0x1ac4be0 before launching) decide the
operation's script conditions. What is read here first, with the screen's words for it: the
operation is one the country may run and may aim at that country; the network's strength; enough
operatives; the tokens; the state to select. ``launch`` says what is still missing, since the
command only says no.

An operation is a handle ``{id, type}`` like an operative; only the country's own are looked up.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import espionage as E
from . import savescan as S
from . import spy_plan
from .raid_plan import _blocks
from .spy_plan import BUSY, Refused, World

_COMMENT = re.compile(r"#[^\n]*")


@dataclass(frozen=True)
class Shape:
    """What an operation's file asks of the picks: a target ``state`` or ``strategic_region`` to
    select (or neither), whether that state must have resistance, the tokens it needs, and its own
    chances: of an operative coming to harm (``risk_chance``) and of a bonus result."""
    select: str = ""
    resistance: bool = False
    tokens: tuple[str, ...] = ()
    #: tokens that hide it: what it would earn is held already (``visible``'s ``NOT``)
    unless: tuple[str, ...] = ()
    risk: float | None = None
    bonus: float | None = None


def _number(body: str, key: str) -> float | None:
    found = re.search(rf"\b{key}\s*=\s*([\d.]+)", body)
    return float(found.group(1)) if found else None


@dataclass(frozen=True)
class Op:
    """One operation of the country's, as the save shows it."""
    id: int
    type: int
    kind: str
    target: str
    started: bool = False
    #: each slot's operative id, None for an empty one
    slots: tuple[int | None, ...] = ()
    factories: tuple[float, float] = (0.0, 0.0)
    auto: bool = False
    repeat: bool = False
    provinces: tuple[int, ...] = ()

    @property
    def text(self) -> str:
        crew = sum(s is not None for s in self.slots)
        how = "started" if self.started else "in preparation" + (
            f", civilian factory work {self.factories[0]:g} of {self.factories[1]:g}"
            if self.factories[1] else "")
        return f"{self.kind} against {self.target} ({how}, {crew} of {len(self.slots)} operatives)"


@dataclass
class Board:
    """The operations of one country and the tokens it holds, from one save."""
    ops: dict[int, Op] = field(default_factory=dict)
    tokens: dict[str, frozenset[str]] = field(default_factory=dict)


def shapes(index) -> dict[str, Shape]:
    """Operation id -> :class:`Shape`, from ``common/operations`` (cached on the index)."""
    return S.cached(index, "operation_shapes", _shapes) if index is not None else {}


def _shapes(index) -> dict[str, Shape]:
    out = {}
    for path in S.files(index, "common/operations"):
        text = _COMMENT.sub("", S.read(path))
        for ident in E.catalog(index).operations:
            for body in _blocks(text, ident):
                states = _blocks(body, "selection_target_state")
                select = ""
                if _blocks(body, "selection_target") or states:
                    kind = re.search(r"\btarget_type\s*=\s*(\w+)", body)
                    select = "strategic_region" if kind and kind.group(1) == "strategic_region" \
                        else "state"
                tokens = " ".join(_blocks(body, "required_tokens")).split()
                unless = [t for v in _blocks(body, "visible") for n in _blocks(v, "NOT")
                          for t in re.findall(r"\btoken\s*=\s*(\w+)", n)]
                out[ident] = Shape(select, any(re.search(r"has_resistance\s*=\s*yes", s)
                                               for s in states), tuple(tokens), tuple(unless),
                                   _number(body, "risk_chance"), _number(body, "outcome_extra_chance"))
    return out


def board(text: str, me: str) -> Board:
    scan = S.SaveScan(text)
    out = Board()
    block = scan.country(me.upper(), "operations") or {}
    running = block.get("running")
    for kind, entries in running.items() if isinstance(running, dict) else ():
        for e in E._items(entries):
            handle = spy_plan._handle(e.get("id")) if isinstance(e, dict) else None
            if handle is None or e.get("completed") == "yes":
                continue
            crew = []
            for slot in E._items(e.get("operative_slots")):
                who = spy_plan._handle(slot.get("operative")) if isinstance(slot, dict) else None
                crew.append(who[1] if who and who[1] else None)
            out.ops[handle[1]] = Op(
                handle[1], handle[0], str(kind), str(e.get("target") or ""), bool(e.get("date")),
                tuple(crew), (round(E._f(e.get("civilian_factories")), 1), E._f(e.get("total"))),
                e.get("auto_commence") == "yes", e.get("repeat") == "yes",
                tuple(int(E._f(p)) for p in E._items(e.get("target_provinces"))))
    tokens = scan.country(me.upper(), "tokens") or {}
    held = tokens.get("operation_assets")
    for tag, names in held.items() if isinstance(held, dict) else ():
        out.tokens[str(tag)] = frozenset(str(n) for n in E._items(names))
    return out


# --- the checks -------------------------------------------------------------------------------


def _crew(ids, w: World, b: Board, room: int, but: int | None = None) -> list[spy_plan.Operative]:
    out = []
    for ident in dict.fromkeys(int(E._f(i)) for i in (ids if isinstance(ids, list) else [])):
        one = w.operatives.get(ident)
        if one is None:
            raise Refused(f"{ident} is not an operative of yours (yours: {spy_plan._roster(w)})")
        if one.status in BUSY:
            raise Refused(f"{one.name} {BUSY[one.status]}")
        other = next((o for o in b.ops.values() if ident in o.slots and o.id != but), None)
        if other is not None:
            raise Refused(f"{one.name} is assigned to operation {other.id} already ({other.kind})")
        out.append(one)
    if len(out) > room:
        raise Refused(f"{len(out)} operatives for {room} slot(s)")
    return out


def _province(state: int, target: str, shape: Shape, w: World, index) -> int:
    holder = w.controllers.get(state, "")
    if not holder:
        raise Refused("you need to select a target state for this operation (state)" if not state
                      else f"there is no state {state}")
    if holder != target:
        raise Refused(f"state {state} is controlled by {holder}, not {target}")
    if shape.resistance and state not in w.resisting:
        raise Refused(f"state {state} has no resistance, which this operation needs")
    info = (getattr(index, "states", None) or {}).get(str(state))
    provinces = sorted(int(p) for p in getattr(info, "provinces", ()) if str(p).isdigit())
    if not provinces:
        raise Refused(f"the map does not say which provinces state {state} has")
    # #1326: the operation keeps the province and reads nothing from it but its state (0x14a5aa0,
    # 0x14a87f0), so any of them aims it. This is the one the game's AI names: 19 of its 22 in our
    # saves are their state's most valuable.
    theirs = [p for p in provinces if w.held_provinces.get(p, w.owners.get(state, holder))
              == target] or provinces
    return max(theirs, key=lambda p: (w.points.get(p, 0.0), -p))


def _unmanned(w: World, target: str) -> str:
    """Why a network that stands counts for nothing: the game takes the strongest part an operative
    of ours is in (0x1268c40), and its screen says there is none on it (0xad31e8)."""
    states = w.networks.get(target)
    if not states or w.strength.get(target):
        return ""
    return (f": no operative is on your network there, which stands at {max(states.values()):g} and "
            "falls; send one with build_intel_network")


def prepare(args: dict, w: World, b: Board, index, number) -> tuple[dict, list]:
    """``prepare_operation``: ``(the create command's values, the operatives to assign)``."""
    spy_plan._agency_needed(w)
    kind, target = str(args.get("operation") or ""), spy_plan._country(args, w)
    known = E.catalog(index).operations if index is not None else {}
    op = known.get(kind)
    if op is None:
        raise Refused(f"there is no operation {kind!r} (intelligence_agency view, id=operations)")
    if not E.operation_allowed(op, w.tag):
        raise Refused(f"{kind} is not an operation {w.tag} can run")
    if target == w.tag or not E.operation_targets(op, [target]):
        raise Refused(f"{kind} cannot target {target}")
    twin = next((o for o in b.ops.values() if (o.kind, o.target) == (kind, target)), None)
    if twin is not None:
        raise Refused(f"you have it already: operation {twin.id}, {twin.text}")
    need, have = op.network_strength or 0, w.strength.get(target, 0.0)
    if have < need:
        raise Refused(f"you do not have the required network strength of {need} in {target} "
                      f"(you have {have:g}{_unmanned(w, target)})")
    crew = op.operatives or 0
    if len(w.operatives) + 1 < crew:                    # 0xad3a88: the roster plus one
        raise Refused(f"it takes {crew} operatives and you have {len(w.operatives)}")
    shape = shapes(index).get(kind, Shape())
    missing = [t for t in shape.tokens if t not in b.tokens.get(target, ())]
    if missing:
        raise Refused(f"it needs {', '.join(missing)} in {target}, which an earlier operation "
                      "there gives")
    had = [t for t in shape.unless if t in b.tokens.get(target, ())]
    if had:
        raise Refused(f"you have {', '.join(had)} in {target} already, which is what it gives")
    values = {"target": number(target), "operation": kind,
              "auto_commence": int(bool(args.get("auto_launch"))),
              "repeat": int(bool(args.get("repeat")))}
    if shape.select:
        values["province"] = _province(int(E._f(args.get("state"))), target, shape, w, index)
    return values, _crew(args.get("operatives"), w, b, crew)


def mine(args: dict, b: Board) -> Op:
    ident = int(E._f(args.get("operation")))
    op = b.ops.get(ident)
    if op is None:
        yours = "; ".join(f"{o.id}: {o.text}" for o in b.ops.values()) or "none"
        raise Refused(f"{ident} is not an operation of yours (yours: {yours})")
    return op


def crew(args: dict, w: World, b: Board) -> tuple[Op, list[tuple[int, spy_plan.Operative]]]:
    """``crew_operation``: the operation and ``(slot, operative)`` for each that is not in it yet;
    the empty slots first, then the slots of those not named."""
    op = mine(args, b)
    if op.started:
        raise Refused(f"operation {op.id} has started: its operatives are away")
    who = _crew(args.get("operatives"), w, b, len(op.slots), but=op.id)
    if not who:
        raise Refused("operatives is a list of operative ids")
    named = {o.id for o in who}
    slots = [i for i, s in enumerate(op.slots) if s is None]
    slots += [i for i, s in enumerate(op.slots) if s is not None and s not in named]
    fresh = [o for o in who if o.id not in op.slots]
    if not fresh:
        raise Refused(f"they are all on operation {op.id} already")
    return op, list(zip(slots, fresh, strict=False))


def lacks(op: Op, w: World, index) -> str:
    """What the screen would still show missing before a launch, as far as the save tells."""
    out = []
    if op.factories[0] < op.factories[1]:
        out.append(f"civilian factory work {op.factories[0]:g} of {op.factories[1]:g}")
    if None in op.slots:
        out.append(f"{op.slots.count(None)} operative(s) not assigned")
    away = [w.operatives[i].name for i in op.slots
            if i in w.operatives and w.operatives[i].status in BUSY]
    if away:
        out.append(f"not available: {', '.join(away)}")
    known = E.catalog(index).operations.get(op.kind) if index is not None else None
    need, have = (known.network_strength or 0) if known else 0, w.strength.get(op.target, 0.0)
    if have < need:
        out.append(f"network strength {have:g} of {need}{_unmanned(w, op.target)}")
    return "; ".join(out)


def launch(args: dict, w: World, b: Board, index) -> Op:
    op = mine(args, b)
    if op.started:
        raise Refused(f"operation {op.id} is in progress already")
    missing = lacks(op, w, index)
    if missing:
        raise Refused(f"operation {op.id} is not ready yet to be launched: {missing}")
    return op


CHANGES = ("move", "auto_launch", "repeat")


def change(args: dict, w: World, b: Board, index) -> tuple[Op, str, dict]:
    """``change_operation`` (#1288): ``(the operation, command, values)``. The command that moves
    one does not look at the province, so the state is checked here as for a new operation."""
    what = str(args.get("change") or "")
    if what not in CHANGES:
        raise Refused(f"change is one of {', '.join(CHANGES)}, not {what!r}")
    op = mine(args, b)
    if op.started and what != "repeat":
        raise Refused(f"operation {op.id} has started already: "
                      + ("its target stands" if what == "move" else "there is nothing to launch"))
    if what == "move":
        shape = shapes(index).get(op.kind, Shape())
        if not shape.select:
            raise Refused(f"{op.kind} aims at the whole country: it has no target state to change")
        state = int(E._f(args.get("state")))
        province = _province(state, op.target, shape, w, index)
        if state in states_of(op, index):
            raise Refused(f"operation {op.id} aims at state {state} already")
        return op, "CSetOperationTargetCommand", {"province": province}
    if not isinstance(args.get("on"), bool):
        raise Refused(f"{what} needs on: true or false")
    on = args["on"]
    if on == (op.auto if what == "auto_launch" else op.repeat):
        raise Refused(f"operation {op.id} has {what} {'on' if on else 'off'} already")
    return op, ("CSetOperationAutoCommenceCommand" if what == "auto_launch"
                else "CSetOperationAutoRepeatCommand"), {"on": int(on)}


def states_of(op: Op, index) -> list[int]:
    """The state or states an operation's target province is in."""
    mine_ = {str(p) for p in op.provinces}
    return [int(s) for s, info in (getattr(index, "states", None) or {}).items()
            if mine_ and str(s).isdigit() and mine_ & {str(p) for p in getattr(info, "provinces", ())}]


def changed(args: dict, op: Op, now: Op | None, index) -> tuple[bool, str]:
    """Whether the save after a change shows it, and what it shows."""
    if now is None:
        return False, f"{op.id} is no longer among your operations"
    what = str(args.get("change"))
    if what == "move":
        at = states_of(now, index)
        return int(E._f(args.get("state"))) in at, (
            f"{now.id} {now.text}, aimed at state {', '.join(map(str, at)) or 'unknown'}")
    on = now.auto if what == "auto_launch" else now.repeat
    return on == args.get("on"), f"{now.id} {now.text}, {what} {'on' if on else 'off'}"


def cancel(args: dict, b: Board) -> Op:
    op = mine(args, b)
    if op.started:
        raise Refused(f"you cannot cancel an operation that has already started ({op.id})")
    return op
