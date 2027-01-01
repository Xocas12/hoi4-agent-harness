"""What a player sees on the intelligence screens when choosing, for a country that runs its agency by
command (#1077): added to the ``intelligence_agency`` view (espionage.py) for the tags in
``espionage.ROUTED``.

The base view already gives the operatives (id, skill, traits, state, mission and place), the slots,
the recruits on offer, the networks, the ciphers and the intel. Here is what the orders need on top,
judged by the very checks the orders make (spy_plan, spy_ops), so the view never offers what an order
would refuse: the operations in hand with their crew and what they still lack, each operation
against one country with why it cannot be prepared yet, the states fit for a first network, and the
upgrades that can still be queued.

The chances are the ones written in the operation's file. The screen shows them changed by the
operatives' traits and the agency's upgrades, which the save does not write.
"""

from __future__ import annotations

from . import espionage as E
from . import hooks, spy_ops, spy_plan
from .spy_plan import Refused

#: How many states and operations one answer lists.
STATES, REFUSED = 12, 24

_CACHE: dict = hooks.per_save({})


def read(ctx) -> tuple[spy_plan.World, spy_ops.Board] | None:
    """The country's side of the screens from the view's save, cached per save."""
    text = ctx.text()
    if not text:
        return None
    key = hooks.save_stamp(ctx) or (str(ctx.save_path),)
    held = _CACHE.get(key, {}).get(ctx.tag)
    if held is None:
        held = spy_plan.world(text, ctx.tag), spy_ops.board(text, ctx.tag)
        if key not in _CACHE:
            hooks.make_room(_CACHE, key)
        _CACHE.setdefault(key, {})[ctx.tag] = held
    return held


def _place(index, state: int) -> str:
    info = (getattr(index, "states", None) or {}).get(str(state))
    name = str(getattr(info, "name", "") or "")
    return f"{state} {name}".strip()


def chances(shape: spy_ops.Shape) -> str:
    """The operation file's own numbers, named as such (#1077): the screen shows them after
    traits, upgrades and advisors, the save does not write the result and how the game combines
    them is not documented, so no other figure is made up here."""
    out = [f"base risk {shape.risk * 100:g}%"] if shape.risk is not None else []
    if shape.bonus is not None:
        out.append(f"base chance of a bonus result {shape.bonus * 100:g}%")
    if out:
        out.append("before traits, upgrades and advisors")
    return ", ".join(out)


def cost(op: E.Operation, shape: spy_ops.Shape) -> str:
    """One operation on one line: what it asks and what may come of it."""
    out = [f"{op.operatives or 0} operative(s)", f"network {op.network_strength or 0}",
           f"{op.days or 0} days"]
    if op.equipment:
        out.append(f"equipment {' '.join(op.equipment.split())}")
    if shape.tokens:
        out.append(f"needs {', '.join(shape.tokens)}")
    if shape.select:
        out.append("aims at a state" + (" with active resistance" if shape.resistance else ""))
    return ", ".join([*out, *filter(None, [chances(shape)])])


def in_hand(ctx, world: spy_plan.World, board: spy_ops.Board) -> list[dict]:
    """The operations being prepared or run, by the id the orders take."""
    out = []
    for op in board.ops.values():
        one = {"id": op.id, "operation": op.kind, "target": op.target,
               "crew": [{"id": i, "name": world.operatives[i].name if i in world.operatives else "?"}
                        if i else "empty slot" for i in op.slots]}
        if op.started:
            one["status"] = "started: it cannot be cancelled"
        else:
            lacks = spy_ops.lacks(op, world, ctx.index)
            one["status"] = f"in preparation, still lacks: {lacks}" if lacks else (
                "ready as far as the save shows (its equipment is checked at launch)")
            one["launches_by_itself"] = op.auto
        one["repeats"] = op.repeat
        if op.provinces:
            one["aims_at"] = [_place(ctx.index, s) for s in spy_ops.states_of(op, ctx.index)] or (
                f"province {op.provinces[0]}")
        out.append(one)
    return out


def overview(ctx) -> dict:
    held = read(ctx)
    if held is None:
        return {}
    world, board = held
    seat = {}
    if world.faction:
        seat["faction_spy_master"] = (world.spy_master + (f" since {world.seat_since}"
                                                          if world.seat_since else "")
                                      if world.spy_master else "nobody: the seat is empty")
        if world.posts and world.posts[0].advisor:
            seat["faction_spy_master"] += f" with {world.posts[0].advisor}"
        posts = {name: (p.owner + (f" with {p.advisor}" if p.advisor else "")
                        + (f" since {p.since}" if p.since else "")) if p.owner else "nobody"
                 for name, at in spy_plan.POSTS.items() if at < len(world.posts)
                 for p in (world.posts[at],)}
        if posts:
            seat["faction_intelligence_posts"] = posts
            seat["your_faction_initiative"] = world.initiative
        if any(p.owner == world.tag for p in world.posts):
            seat["advisors_you_may_put_in_your_posts"] = [
                f"{a.id} ({', '.join(a.traits)})"
                for a in spy_plan.post_advisors(world, ctx.index).values()] or "none"
    named = {v: k for k, v in spy_plan.PRIORITIES.items()}
    if world.priority in named:
        seat["operations_equipment_priority"] = named[world.priority]
    return {**seat, "your_operations": in_hand(ctx, world, board),
            "upgrade_queue": list(world.queue),
            "network_strength_for_operations": world.strength,
            "tokens": {t: sorted(names) for t, names in board.tokens.items()}}


def _open_states(world: spy_plan.World, target: str, index) -> list[str]:
    """The target's states where a first operative can start a network, the largest city first."""
    fit = []
    for state, holder in world.controllers.items():
        if holder != target:
            continue
        try:
            spy_plan._open_state(world, state, spy_plan.MIN_VP, index)      # noqa: SLF001
        except Refused:
            continue
        info = (getattr(index, "states", None) or {}).get(str(state))
        points = max((world.points.get(int(p), 0.0) for p in getattr(info, "provinces", ())
                      if str(p).isdigit()), default=0.0)
        fit.append((-points, state))
    return [_place(index, s) + (f" (city worth {-p:g})" if p else "") for p, s in sorted(fit)[:STATES]]


def country(ctx, target: str) -> dict:
    """What can be done against one country now."""
    held = read(ctx)
    if held is None or target == ctx.tag:
        return {}
    world, board = held
    reached = world.networks.get(target, {})
    out: dict = {
        "network_by_state": [f"{_place(ctx.index, s)}: {v:g}" for s, v in
                             sorted(reached.items(), key=lambda sv: (-sv[1], sv[0]))[:STATES]],
        "network_strength_for_operations": world.strength.get(target, 0.0)}
    if world.ally(target):
        out["network_can_start_in"] = "nowhere: it is an ally"
    else:
        out["network_can_start_in"] = _open_states(world, target, ctx.index)
    resisting = sorted(s for s in world.resisting if world.controllers.get(s) == target)
    if resisting:
        out["states_with_active_resistance"] = [_place(ctx.index, s) for s in resisting[:STATES]]
    can, cannot = [], []
    known = E.catalog(ctx.index).operations if ctx.index is not None else {}
    shapes = spy_ops.shapes(ctx.index)
    for ident, op in sorted(known.items()):
        if not E.operation_allowed(op, ctx.tag) or not E.operation_targets(op, [target]):
            continue
        shape = shapes.get(ident, spy_ops.Shape())
        states = [0] if not shape.select else (
            resisting if shape.resistance else
            [s for s, holder in world.controllers.items() if holder == target])
        try:
            if not states:
                raise Refused("no state of theirs has the active resistance it needs"
                              if shape.resistance else f"{target} controls no state")
            spy_ops.prepare({"operation": ident, "target": target, "state": states[0]}, world,
                            board, ctx.index, lambda tag: 1)
        except Refused as exc:
            cannot.append(f"{ident}: {exc}")
            continue
        can.append(f"{ident}: {cost(op, shape)}")
    out["operations_you_can_prepare"] = can or "none now"
    out["operations_not_yet"] = cannot[:REFUSED]
    out["operations_note"] = ("read from the save; an operation's own script conditions are checked "
                              "by the game when you order it. The chances are the operation's own: "
                              "traits and agency upgrades change them")
    return {k: v for k, v in out.items() if v not in (None, [], {})}


def upgrades(ctx) -> list[str] | None:
    """The upgrades ``run_agency`` can queue now (None when the save says nothing)."""
    held = read(ctx)
    if held is None or not held[0].founded:
        return None
    out = []
    for ident in sorted(E.catalog(ctx.index).upgrades):
        try:
            spy_plan.agency({"action": "queue_upgrade", "upgrade": ident}, held[0], ctx.index)
        except Refused:
            continue
        out.append(ident)
    return out
