"""Start, stop and pace the battle plans a person drew (#1383): the army card's own buttons, by the
command DLL, for the model a person gave their armies to (docs/team-play.md, "Your country").

A person's plans are carried out by the engine, without the country AI, so this is where an army
model is worth most: the person draws, the model decides when and how hard to push. In a country
the game's AI runs, that AI draws and starts its own plans, and the order is not offered.

Read from the 1.20.2.1 executable and not posted yet:

* ``COrderExecuteCommand`` (constructor 0x18d0f40, check 0x18e72a0, execute 0x18de790). +0x28 is the
  ARMY's handle: the check casts it to ``COrdersGroup`` and wants an army with an order. The int at
  +0x30 is a plan's ``instance_id``, 0 for every plan of the army. +0x34 is the switch itself: 1
  starts and 0 stops; the execute writes it to the plan (+0x248), the field the save writes as
  ``can_execute=1`` (token 0x30b2, written only while it is set). +0x35 takes it to the armies of a
  field marshal's group too.
* ``CSetOrderGroupExecutionTypeCommand`` (0x18d4050): the army's handle and 0 careful, 1 balanced or
  2 rush, the save's ``execution_type``.

Both carry an army's handle, and a handle of the wrong class crashed the game once (#537), so the
handle comes from a save asked for now and nothing is posted unless the DLL checks through the
engine's class tests. The layouts are ``static``: nothing is posted unless the person opens the area
for a test (``unproven=fronts``) or a live check has confirmed them. An order is reported done only
when the save after it shows it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import cmdchannel, hooks
from . import industry_save as save
from .armies import EXECUTION, EXECUTION_CODE, GARRISON_TYPE
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _Route
from .ordergroup import OrderGroupError, country_theatres
from .prodcmd import NotNow

ORDER = "army_plan"
EXECUTE, PACE = "COrderExecuteCommand", "CSetOrderGroupExecutionTypeCommand"
SWITCH = ("start", "stop")
DO = (*SWITCH, *EXECUTION_CODE)
#: An army's handle type in the save (``orders_group id={ id type }``).
ARMY_TYPE = 53
#: tag -> its route, for the government lines
ROUTES: dict[str, PlanRoute] = {}


@dataclass(frozen=True)
class Plan:
    """One drawn order of an army, as the save has it."""

    id: int
    divisions: int
    on: bool


@dataclass(frozen=True)
class Army:
    id: int
    type: int
    name: str
    pace: int | None
    plans: tuple[Plan, ...]
    #: A field marshal's group: the ids of its armies.
    armies: tuple[int, ...] = ()
    group: bool = False

    @property
    def on(self) -> tuple[int, ...]:
        return tuple(p.id for p in self.plans if p.on)


def _int(value) -> int | None:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _plans(body) -> tuple[Plan, ...]:
    """The plans somebody drew: not the garrison orders, nor the children the game makes of them."""
    out = []
    for raw in save.every(body, "order_instance"):
        ident = _int(save.get(raw, "instance_id")) if isinstance(raw, list) else None
        if ident is None or _int(save.get(raw, "type")) == GARRISON_TYPE \
                or str(save.get(raw, "virtual_order", "")).lower() == "yes":
            continue
        out.append(Plan(ident, len(save.every(raw, "scheduled_member")),
                        str(save.get(raw, "can_execute", "0")) not in ("0", "no")))
    return tuple(out)


def armies(text: str, tag: str) -> list[Army]:
    """``tag``'s armies and field marshals' groups in a text save. OrderGroupError when the save has
    no such country."""
    out = []
    for theatre in country_theatres(text, tag):
        for key in ("orders_group", "field_marshal_group"):
            for body in save.every(theatre, key):
                if not isinstance(body, list):
                    continue
                ident = save.get(body, "id")
                number, kind = _int(save.get(ident, "id")), _int(save.get(ident, "type"))
                if number is None or kind is None:
                    continue
                group = key == "field_marshal_group"
                below = tuple(n for n in (_int(save.get(x, "id")) for x in
                                          save.every(body, "orders_group")) if n is not None)
                out.append(Army(number, kind, str(save.get(body, "name", "") or ""),
                                _int(save.get(body, "execution_type")), _plans(body),
                                below if group else (), group))
    return out


def find(have: list[Army], wanted) -> Army:
    """The army ``wanted`` names: its id, or its name when one army alone has it."""
    text = " ".join(str(wanted or "").split())
    found = [a for a in have if str(a.id) == text] or [a for a in have if a.name.lower() == text.lower()]
    if len(found) == 1:
        return found[0]
    listed = "; ".join(f"{a.id} {a.name}" for a in have[:30]) or "you have no army"
    raise Refused(f"{text!r}: " + ("several armies have that name, name one by id" if found
                                   else "there is no such army") + f" (armies: {listed})")


def _below(one: Army, have: list[Army]) -> list[Army]:
    return [a for a in have if a.id in one.armies and not a.group]


def _every(one: Army, have: list[Army]) -> list[Plan]:
    """The plans the switch reaches: the army's own and, for a group, those of its armies."""
    return [p for a in (one, *_below(one, have)) for p in a.plans]


def plan(args: dict, have: list[Army]) -> tuple[str, dict, Army, str]:
    """``(command, its arguments, the army, what it does in words)``; :class:`Refused`, with the
    reason, when the army card would not do it or it is so already."""
    one, do = find(have, args.get("army")), str(args.get("do") or "").lower()
    who = f"{one.name or 'army'} ({one.id})"
    if do not in DO:
        raise Refused(f"do is one of {', '.join(DO)}, not {do!r}")
    if one.type != ARMY_TYPE:
        raise Refused(f"{who} has type {one.type} in the save, not an army's ({ARMY_TYPE})")
    if do in SWITCH:
        drawn = _every(one, have)
        if not drawn:
            above = next((g for g in have if g.group and one.id in g.armies and g.plans), None)
            raise Refused(f"{who} has no battle plan drawn" + (
                f" of its own; the plan is its field marshal's, {above.name} ({above.id})" if above else
                ": the person draws the lines, you decide when they start"))
        want = do == "start"
        if want and not any(p.divisions for p in drawn):
            raise Refused(f"{who} has a plan with no division assigned to it")
        if all(p.on is want for p in drawn):
            raise Refused(f"{who} is carrying out its plan already" if want
                          else f"{who} is not carrying out a plan")
        values = {"order_type": one.type, "order_id": one.id, "value": 0, "flag_34": int(want),
                  "flag_35": int(one.group)}
        n = len(drawn)
        return EXECUTE, values, one, (f"{who} {'starts' if want else 'stops'} its plan{'s' * (n > 1)}"
                                      + (f", with its {len(_below(one, have))} armies" if one.group else ""))
    if one.group:
        raise Refused(f"{who} is a field marshal's group: set the pace of its armies one by one "
                      f"({', '.join(str(a.id) for a in _below(one, have))})")
    if one.pace == EXECUTION_CODE[do]:
        raise Refused(f"{who} is {do} already")
    return PACE, {"group_type": one.type, "group_id": one.id, "execution": EXECUTION_CODE[do]}, one, (
        f"{who} carries out its plans {do}" + (f" instead of {EXECUTION[one.pace]}"
                                               if one.pace in EXECUTION else ""))


def shown(args: dict, have: list[Army], *, now: bool = False) -> bool | None:
    """Whether a save's armies have what the order asked for; None: they cannot say. ``now``: the save
    right after the post, where every plan with divisions must be on (the command sets them all);
    later ones may hold plans drawn since."""
    try:
        one = find(have, args.get("army"))
    except Refused:
        return None
    do = str(args.get("do") or "").lower()
    if do in EXECUTION_CODE:
        return one.pace == EXECUTION_CODE[do]
    drawn = _every(one, have)
    if do == "start":
        live = [p.on for p in drawn if p.divisions]
        return bool(live) and (all(live) if now and not one.group else any(live))
    return not any(p.on for p in drawn) if do == "stop" else None


class PlanRoute(_Route):
    """``route(order, rule) -> Delivered`` for :data:`ORDER` (Delivery.command_routes). No mod route
    stands behind it: what cannot be posted is refused with the reason."""

    kind = "plans"
    needed = (EXECUTE, PACE, SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], *, save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.save_wait_s = Path(autosave), save_wait_s

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def _armies(self, channel) -> list[Army]:
        try:
            return armies(self._save(channel), self.tag)
        except OrderGroupError as exc:
            raise NotNow(str(exc)) from exc

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        args = dict((order or {}).get("arguments") or {})

        def no(text: str, **kw):
            self._log(f"plans {self.tag}: {text}")
            return Delivered("live", False, text=f"{ORDER} {text}", **kw)

        try:
            channel = self._ready()
            if not channel.class_tests_on():
                raise NotNow("the command DLL cannot check the army it names on this thread (#542)",
                             later=True)
            command, values, one, words = plan(args, self._armies(channel))
            ack = self._post(channel, command, class_tests=True, **values)
        except Refused as exc:
            return no(f"refused: {exc}", guard=True)
        except NotNow as exc:
            return no(f"not posted: {exc}", guard=exc.later)
        except Exception as exc:  # noqa: BLE001 - nothing was sent
            return no(f"not posted: {type(exc).__name__}: {exc}")
        if ack.refused or not ack.posted:
            return no(f"not posted: {ack.refused}" if ack.refused else
                      f"refused by the game's own check{cmdchannel.said(ack)}", guard=not ack.refused)
        try:
            stands = shown({**args, "army": one.id}, self._armies(channel), now=True)
            why = "the save after it does not show it"
        except Exception as exc:  # noqa: BLE001 - posted all the same
            stands, why = None, f"the save after it could not be read ({exc})"
        if not stands:
            return no(f"{words}: the game took the command, but {why}. Look at the armies before you "
                      "send it again", pending=True)
        self._log(f"plans {self.tag}: {words}")
        return Delivered("live", True, text=f"{ORDER}: {words}; the next save shows it")


def describe(one: Army) -> str:
    pace = EXECUTION.get(one.pace, "")
    state = ("no plan drawn" if not one.plans else "carrying out its plan" if one.on
             else "plan drawn, not started")
    return f"{one.id} {one.name}: {state}" + (f", {pace}" if pace and not one.group else "")


@hooks.government
def army_plans(ctx):
    """The armies and where their plans stand, for a country with the route only."""
    if ctx.tag.upper() not in ROUTES:
        return []
    try:
        have = armies(ctx.text(), ctx.tag)
    except (OrderGroupError, OSError, ValueError):
        return []
    return ["- your armies (army_plan orders them): " + "; ".join(describe(a) for a in have[:24])] \
        if have else []


@hooks.order(
    ORDER,
    "Start or stop an army's drawn battle plan, or set how it carries it out (careful, balanced, rush), "
    "as the buttons on the army card do (DLL). army: its id or its name; a field marshal's group starts "
    "and stops its armies with it. An army with no plan drawn is refused.",
    {"type": "object", "properties": {
        "army": {"type": "string", "description": "The army's id, or its name."},
        "do": {"type": "string", "enum": list(DO)}}, "required": ["army", "do"]})
def army_plan(args: dict, tag: str, index) -> list[str]:
    raise hooks.OrderError(f"{ORDER} goes only through the army card's own commands (the command DLL), for "
                           "the armies of a person who gave them to a model")
