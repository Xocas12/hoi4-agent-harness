"""Front orders: the LLM picks a state and says what its front should do there (push, attack,
probe, hold), and the game's own armies carry it out.

Script cannot move a single division (there is no division scope), and the mouse would fight the
person for input. The game's AI layer is finer than the directives, though: ``front_control``
sets a front's execution (careful, balanced, rush), forces the attack on or off and allows probing
attacks; ``front_unit_request`` puts more divisions on it. Both take a ``state_trigger``, so fixed
blocks in the mod (``llm_bridge_front_orders.txt``) apply to whatever states carry an order flag,
and the inbox sets the flags:

    POL = { 123 = { clr_state_flag = ...  set_state_flag = llmb_front_push } }

A ``front_control`` applies to the front(s) the flagged state lies on, so an order on a state
steers that stretch of the line.

Two LLM countries on one front. The flags sit on the states, which both sides' AI reads, so each
order flag comes in two roles, chosen in script when the order is given (``effect``):

* ``llmb_front_<order>`` on a state the ordering country's side holds (its controller is not at
  war with the orderer);
* ``llmb_front_<order>_foe`` on a state its enemy holds.

Each ai_strategy block reads the own-role flag only where the state's controller is at war with
the front's enemy (FROM) and the foe-role flag only where FROM holds the state (``state_trigger``:
"Scope is state. FROM scope is enemy country", common/ai_strategy/_documentation.md:291). The
enemy evaluating the same states sees the roles the other way round and matches neither, so one
LLM's posture never steers the other's AI, and ``effect`` clears only its own role, so one side's
order no longer wipes the other's on a shared border state. A state that changes hands between
enemies swaps its roles (front_reflex.on_actions, ``role_swap``), so an order keeps meaning what
its giver meant. What is left: two LLM countries on the SAME side share their flags (both are at
war with the same FROM), which for allies is what a joint order should do anyway.
"""

from __future__ import annotations

import json
from pathlib import Path

#: order -> (front_control fields, extra divisions requested). ``hold`` turns the attack off.
#: The execution types are the four front_control takes (common/ai_strategy/_documentation.md:296
#: "One of {careful, balanced, rush, rush_weak}"): ``exploit`` is rush_weak, the AI's push at the
#: weak points of the line, for a breakthrough or an encirclement; ``careful`` keeps the offensive
#: on at careful pace with no manual pokes (manual_attack, l.298), the posture of a line being
#: worn down rather than probed.
ORDERS: dict[str, tuple[str, int]] = {
    "push": ("execution_type = rush execute_order = yes manual_attack = yes", 150),
    "exploit": ("execution_type = rush_weak execute_order = yes manual_attack = yes", 120),
    "attack": ("execution_type = balanced execute_order = yes manual_attack = yes", 80),
    "careful": ("execution_type = careful execute_order = yes manual_attack = no", 50),
    "probe": ("execution_type = careful execute_order = yes manual_attack = yes", 30),
    "hold": ("execution_type = careful execute_order = no manual_attack = no", 60),
}
#: order -> (force_concentration_target_weight, force_concentration_front_factor): where the AI's
#: concentrated offensives aim (ai_strategy/_documentation.md l.233-274; both take state_trigger).
#: A push makes the flagged state the place the AI's armour and reserves strike; hold steers them away.
CONCENTRATION: dict[str, tuple[int, int]] = {
    "push": (300, 150), "exploit": (400, 200), "attack": (120, 60), "careful": (60, 20),
    "probe": (40, 0), "hold": (-80, -60),
}
#: Reserve: a share of the army buffered in the flagged state (put_unit_buffers takes explicit
#: states, not a trigger, so one block per state is generated from the playset).
RESERVE_RATIO = 0.1
#: Invade: the AI's naval invasion planner aims at the flagged (coastal, enemy) state.
INVADE = ("ordertype = invasion execution_type = rush execute_order = yes", 200)
#: Allocation orders (#530): they change how many divisions the AI keeps on a stretch, where the
#: orders above change what the stretch does. order -> (front_control fields or None, the
#: front_unit_request value, concentration target weight, concentration front factor).
#: ``withdraw`` asks for fewer divisions (a negative request: ai_strategy/_documentation.md:318
#: "increasing/decreasing unit requests"; vanilla ENG.txt and CHI.txt use -40 to -100) and turns
#: the attack off, so the AI's allocator takes divisions off the stretch; ``reinforce`` asks for
#: more and ``thin`` for somewhat fewer; neither sets a front_control, so the AI's own plan
#: decides what the stretch does. A state carries one order: a posture already standing there
#: asks for divisions itself, so front_intent leaves it in place rather than replace it with
#: ``reinforce``.
ALLOCATION: dict[str, tuple[str | None, int, int, int]] = {
    "withdraw": ("execution_type = careful execute_order = no manual_attack = no", -100, -150, -100),
    "thin": (None, -50, 0, 0),
    "reinforce": (None, 150, 0, 0),
}
ALL_ORDERS = (*ORDERS, "reserve", "invade", *ALLOCATION)
FLAG = "llmb_front_{order}"
#: The same order set on a state the orderer's enemy holds (see the module docstring).
FOE_FLAG = "llmb_front_{order}_foe"
#: A temporary marker while ``role_swap`` turns one order's role round (cleared in the same effect).
SWAP_MARK = "llmb_front_swapping"
PRIORITY = 300
#: The hourly reflex (front_reflex.py) marks the own states next to a state just lost with this
#: timed flag; its block sits below the model's orders (priority REFLEX_PRIORITY < PRIORITY), so
#: an order the model gives on the same stretch wins, and the flag lapses by itself.
REFLEX_FLAG = "llmb_front_reflex"
RETAKE_FLAG = "llmb_front_retake"
REFLEX_PRIORITY = 250
REFLEX_REQUEST = 120
FILE = "common/ai_strategy/llm_bridge_front_orders.txt"
RESERVES_FILE = "common/ai_strategy/llm_bridge_reserves.txt"
#: The theatre demand blocks (#825): one per state, generated like the reserves.
DEMAND_FILE = "common/ai_strategy/llm_bridge_demand.txt"
#: Divisions of extra demand the AI theatre holding a ``reinforce`` state asks for (#825). Vanilla
#: uses 2 to 15 (common/ai_strategy/ENG.txt); a move intent moves up to about ten.
DEMAND_VALUE = 10
STANDING = "front_orders.json"
#: When each standing order was first seen in a brief (state -> [order, date]): live 12-15 the
#: model set Sevilla to push, hold, push, hold, push two weeks apart, each undoing the last before
#: it could land. The brief says how long each order has stood.
SINCE = "front_orders_since.json"


def strategies() -> str:
    out = [
        "# GENERATED by src/hoi4_harness/front_orders.py (via modgen). Do not edit by hand.",
        "#",
        "# Front orders (set_front_order): a state flag per order, set by the harness through the",
        "# inbox; each block steers the front(s) a flagged state lies on. ai_strategy/_documentation.md",
        "# (1.20): front_control and front_unit_request take state_trigger. ratio = 0: any share of",
        "# the front being flagged is enough. Priority 300 sits above the game's own front plans.",
        "#",
        "# Each order has two flags (src/hoi4_harness/front_orders.py docstring): <flag> on a state",
        "# the orderer's side holds, <flag>_foe on a state its enemy holds. state_trigger: scope state,",
        "# FROM the enemy country (common/ai_strategy/_documentation.md:291), so",
        "#   own role: CONTROLLER = { has_war_with = FROM } (triggers_documentation.md:5100)",
        "#   foe role: is_controlled_by = FROM (triggers_documentation.md:5430)",
        "# and an enemy LLM country reading the same states matches neither. OR / AND / NOT:",
        "# triggers_documentation.md:7043 / 1227 / 6648.",
        "",
    ]
    for order, (control, request) in ORDERS.items():
        trig = state_trigger(order)
        out += [
            f"llmb_front_{order} = {{",
            f"\tenable = {{ llm_bridge_is_harness = yes {_any_flagged(order)} }}",
            f"\tabort = {{ OR = {{ llm_bridge_is_harness = no NOT = {{ {_any_flagged(order)} }} }} }}",
            f"\tai_strategy = {{ type = front_control state_trigger = {{ {trig} }} "
            f"ratio = 0 priority = {PRIORITY} ordertype = front {control} }}",
            f"\tai_strategy = {{ type = front_unit_request state_trigger = {{ {trig} }} "
            f"value = {request} }}",
            *_concentration(trig, *CONCENTRATION[order]),
            "}",
            "",
        ]
    trig = state_trigger("invade")
    out += [
        "llmb_front_invade = {",
        f"\tenable = {{ llm_bridge_is_harness = yes {_any_flagged('invade')} }}",
        f"\tabort = {{ OR = {{ llm_bridge_is_harness = no NOT = {{ {_any_flagged('invade')} }} }} }}",
        f"\tai_strategy = {{ type = front_control state_trigger = {{ {trig} }} "
        f"ratio = 0 priority = {PRIORITY} {INVADE[0]} }}",
        f"\tai_strategy = {{ type = invasion_unit_request state_trigger = {{ {trig} }} "
        f"value = {INVADE[1]} }}",
        "}",
        "",
    ]
    for order, (control, request, target, front) in ALLOCATION.items():
        trig = state_trigger(order)
        out += [
            f"llmb_front_{order} = {{",
            f"\tenable = {{ llm_bridge_is_harness = yes {_any_flagged(order)} }}",
            f"\tabort = {{ OR = {{ llm_bridge_is_harness = no NOT = {{ {_any_flagged(order)} }} }} }}",
        ]
        if control:
            out.append(f"\tai_strategy = {{ type = front_control state_trigger = {{ {trig} }} "
                       f"ratio = 0 priority = {PRIORITY} ordertype = front {control} }}")
        out += [
            f"\tai_strategy = {{ type = front_unit_request state_trigger = {{ {trig} }} "
            f"value = {request} }}",
            *_concentration(trig, target, front),
            "}",
            "",
        ]
    out += _reflex_block()
    return "\n".join(out)


def _reflex_block() -> list[str]:
    """The reflex's stand: hold the line next to a lost state and send it divisions.

    The state trigger asks that the flagged state's controller is at war with the front's enemy
    (state_trigger: "Scope is state. FROM scope is enemy country", common/ai_strategy/
    _documentation.md:291; CONTROLLER scope, has_war_with = FROM, triggers_documentation.md:5100):
    true for the country whose line it is, false for an enemy reading the same state flag, so two
    LLM countries on one front do not both obey the other's reflex."""
    flag = REFLEX_FLAG
    trig = f"has_state_flag = {flag} CONTROLLER = {{ has_war_with = FROM }}"
    retake = f"has_state_flag = {RETAKE_FLAG} is_controlled_by = FROM"
    return [
        "# Reflex (front_reflex.py, llm_bridge_front_hourly): the own states next to a state just",
        "# lost carry a timed flag; the AI holds there and sends divisions, below the model's",
        f"# orders (priority {REFLEX_PRIORITY} < {PRIORITY}), until the flag lapses.",
        f"{flag} = {{",
        f"\tenable = {{ llm_bridge_is_harness = yes any_state = {{ has_state_flag = {flag} }} }}",
        f"\tabort = {{ OR = {{ llm_bridge_is_harness = no "
        f"NOT = {{ any_state = {{ has_state_flag = {flag} }} }} }} }}",
        f"\tai_strategy = {{ type = front_control state_trigger = {{ {trig} }} ratio = 0 "
        f"priority = {REFLEX_PRIORITY} ordertype = front execution_type = careful "
        "execute_order = no manual_attack = no }",
        f"\tai_strategy = {{ type = front_unit_request state_trigger = {{ {trig} }} "
        f"value = {REFLEX_REQUEST} }}",
        "}",
        "",
        "# Reflex retake: a lost state no enemy division has entered yet. Attack back into it at",
        "# rush, aimed at it (force_concentration_target_weight, _documentation.md:261). The flagged",
        "# state is the enemy's (is_controlled_by = FROM: triggers_documentation.md:5430), so an",
        "# enemy LLM country reading the same flag does not attack its own state.",
        f"{RETAKE_FLAG} = {{",
        f"\tenable = {{ llm_bridge_is_harness = yes any_state = {{ has_state_flag = {RETAKE_FLAG} }} }}",
        f"\tabort = {{ OR = {{ llm_bridge_is_harness = no "
        f"NOT = {{ any_state = {{ has_state_flag = {RETAKE_FLAG} }} }} }} }}",
        f"\tai_strategy = {{ type = front_control state_trigger = {{ {retake} }} ratio = 0 "
        f"priority = {REFLEX_PRIORITY} ordertype = front execution_type = rush "
        "execute_order = yes manual_attack = yes }",
        f"\tai_strategy = {{ type = force_concentration_target_weight state_trigger = {{ {retake} }} "
        "value = 200 }",
        "}",
        "",
    ]


def state_trigger(order: str) -> str:
    """The state_trigger body that reads ``order``'s flags for the country whose order they are:
    the own-role flag where the state's controller fights the front's enemy, the foe-role flag
    where the front's enemy holds the state (see the module docstring)."""
    own, foe = FLAG.format(order=order), FOE_FLAG.format(order=order)
    return (f"OR = {{ AND = {{ has_state_flag = {own} CONTROLLER = {{ has_war_with = FROM }} }} "
            f"AND = {{ has_state_flag = {foe} is_controlled_by = FROM }} }}")


def _any_flagged(order: str) -> str:
    own, foe = FLAG.format(order=order), FOE_FLAG.format(order=order)
    return f"any_state = {{ OR = {{ has_state_flag = {own} has_state_flag = {foe} }} }}"


def _concentration(trig: str, target: int, front: int) -> list[str]:
    out = []
    if target:
        out.append(f"\tai_strategy = {{ type = force_concentration_target_weight "
                   f"state_trigger = {{ {trig} }} value = {target} }}")
    if front:
        out.append(f"\tai_strategy = {{ type = force_concentration_front_factor "
                   f"state_trigger = {{ {trig} }} ratio = 0 value = {front} }}")
    return out


def reserves(state_ids) -> str:
    """One put_unit_buffers block per state, on while the state carries the reserve flag."""
    flag = FLAG.format(order="reserve")
    out = [
        "# GENERATED by src/hoi4_harness/front_orders.py from the playset's states (hoi4-harness",
        "# mod-probe). Do not edit by hand. set_front_order order=reserve: the AI keeps a share of",
        f"# the army ({RESERVE_RATIO:g}) buffered in the flagged state, for the orders around it.",
        "# Only the own-role flag on a state the country itself holds (is_controlled_by = ROOT,",
        "# triggers_documentation.md:5430; ROOT is the country in an enable block as in vanilla",
        "# common/ai_strategy/CHI.txt:772), so an enemy LLM country never buffers there.",
        "",
    ]
    for sid in sorted({int(s) for s in state_ids}):
        out += [
            f"llmb_reserve_{sid} = {{",
            f"\tenable = {{ llm_bridge_is_harness = yes {sid} = {{ has_state_flag = {flag} "
            "is_controlled_by = ROOT } }",
            f"\tabort = {{ OR = {{ llm_bridge_is_harness = no "
            f"NOT = {{ {sid} = {{ has_state_flag = {flag} is_controlled_by = ROOT }} }} }} }}",
            f"\tai_strategy = {{ type = put_unit_buffers ratio = {RESERVE_RATIO:g} order_id = {sid} "
            f"states = {{ {sid} }} subtract_fronts_from_need = no }}",
            "}",
            "",
        ]
    return "\n".join(out)


def demand(state_ids) -> str:
    """One theatre_distribution_demand_increase block per state, on while the state carries the
    own-role ``reinforce`` flag (#825). ``front_unit_request`` attaches to the front a state lies
    on, so on one long front a move's ``thin`` and ``reinforce`` cancel; the AI distributes its
    divisions per AI theatre (at most 25 states, ``NAITheatre`` in the defines), and this asks
    the destination's theatre itself for the divisions."""
    flag = FLAG.format(order="reinforce")
    out = [
        "# GENERATED by src/hoi4_harness/front_orders.py from the playset's states (hoi4-harness",
        "# mod-probe). Do not edit by hand. set_front_order order=reinforce (a move intent's",
        f"# destination): the AI theatre holding the flagged state wants {DEMAND_VALUE} more divisions",
        "# (theatre_distribution_demand_increase, common/ai_strategy/_documentation.md:383). The",
        "# strategy takes a state id, not a trigger, hence one block per state. Only the own-role",
        "# flag on a state the country itself holds (is_controlled_by = ROOT), as for the reserves.",
        "",
    ]
    for sid in sorted({int(s) for s in state_ids}):
        out += [
            f"llmb_demand_{sid} = {{",
            f"\tenable = {{ llm_bridge_is_harness = yes {sid} = {{ has_state_flag = {flag} "
            "is_controlled_by = ROOT } }",
            f"\tabort = {{ OR = {{ llm_bridge_is_harness = no "
            f"NOT = {{ {sid} = {{ has_state_flag = {flag} is_controlled_by = ROOT }} }} }} }}",
            f"\tai_strategy = {{ type = theatre_distribution_demand_increase id = {sid} "
            f"value = {DEMAND_VALUE} }}",
            "}",
            "",
        ]
    return "\n".join(out)


def effect(state: int, order: str, tag: str | None = None, orderer: str | None = None) -> str:
    """The script, in the ordering country's scope, that leaves ``state`` with ``order`` only,
    among the ordering country's own flags: the role (own or foe, module docstring) is chosen in
    script from who holds the state when the order lands, and only that role's flags are cleared,
    so an enemy LLM country's order on the same state stands.

    ``orderer`` (default ``tag``, else ROOT) names the ordering country in the role test
    (CONTROLLER = { has_war_with = <orderer> }: triggers_documentation.md:5100; if:
    effects_documentation.md:4678; NOT: triggers_documentation.md:6648).

    With ``tag``, a ``forder`` line is logged as well (log: documentation/effects_documentation.md
    :4803, scope any), with the tag written literally so no token has to expand: the S11 reaction
    time and the overnight checks read when each order landed from it."""
    who = orderer or tag or "ROOT"
    held = f"CONTROLLER = {{ has_war_with = {who} }}"
    parts = []
    for limit, pattern in ((held, FOE_FLAG), (f"NOT = {{ {held} }}", FLAG)):
        body = " ".join(f"clr_state_flag = {pattern.format(order=o)}" for o in ALL_ORDERS)
        if order != "clear":
            body += f" set_state_flag = {pattern.format(order=order)}"
        parts.append(f"if = {{ limit = {{ {limit} }} {body} }}")
    out = f"{state} = {{ {' '.join(parts)} }}"
    if tag:
        out += f' log = "LLMB|v5|forder|tag={tag}|state={int(state)}|order={order}"'
    return out


def role_swap() -> list[str]:
    """Effect lines, in the scope of a state that has just passed between enemies, that turn each
    order's flag round: own role becomes foe role and back, so the order still means what its
    giver meant (a hold on a state just lost is now a hold facing it). A state with both roles of
    one order (both sides gave it) keeps both. SWAP_MARK stops the second ``if`` undoing the
    first. has_state_flag: triggers_documentation.md:4863; set/clr_state_flag:
    effects_documentation.md:7718 / 2833."""
    out = []
    for o in ALL_ORDERS:
        own, foe = FLAG.format(order=o), FOE_FLAG.format(order=o)
        out += [
            f"if = {{ limit = {{ has_state_flag = {own} NOT = {{ has_state_flag = {foe} }} }} "
            f"clr_state_flag = {own} set_state_flag = {foe} set_state_flag = {SWAP_MARK} }}",
            f"if = {{ limit = {{ has_state_flag = {foe} NOT = {{ has_state_flag = {own} }} "
            f"NOT = {{ has_state_flag = {SWAP_MARK} }} }} clr_state_flag = {foe} set_state_flag = {own} }}",
            f"clr_state_flag = {SWAP_MARK}",
        ]
    return out


class Standing:
    """The orders this run has given and the game confirmed, kept in the run folder."""

    def __init__(self, run_dir: Path | None):
        self.path = Path(run_dir) / STANDING if run_dir else None
        self.orders: dict[str, str] = {}
        if self.path and self.path.exists():
            try:
                self.orders = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.orders = {}

    def record(self, state, order: str) -> None:
        """``state`` is a state id, or ``region:<id>`` for a region order."""
        if order == "clear":
            self.orders.pop(str(state), None)
        else:
            self.orders[str(state)] = order
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.orders, sort_keys=True), encoding="utf-8")

    def stamp(self, today: str | None) -> dict[str, list]:
        """The date each standing order was first seen, updated for ``today``: a new or changed
        order is stamped today, a dropped one forgotten."""
        path = self.path.with_name(SINCE) if self.path else None
        since: dict[str, list] = {}
        if path is not None and path.exists():
            try:
                since = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                since = {}
        out = {k: v for k, v in since.items() if k in self.orders and v and v[0] == self.orders[k]}
        for key, order in self.orders.items():
            if key not in out and today:
                out[key] = [order, today]
        if path is not None and out != since:
            try:
                path.write_text(json.dumps(out, sort_keys=True), encoding="utf-8")
            except OSError:
                pass
        return out

    def line(self, names=None, since: dict | None = None, today: str | None = None) -> str | None:
        if not self.orders:
            return None
        from .adapters.clock import days_between

        parts = []
        for key, order in sorted(self.orders.items(), key=lambda kv: (kv[1], kv[0])):
            age = ""
            got = (since or {}).get(key)
            if got and today:
                age = f" ({days_between(got[1], today)} days)"
            if key.startswith("region:"):
                parts.append(f"{order} in region {key.split(':', 1)[1]}{age}")
                continue
            name = names(int(key)) if names else f"state {key}"
            parts.append(f"{order} {name}{age}")
        head = "  Front and region orders standing"
        if since and today:
            head += " (days each has stood; an order takes weeks to show, so let it)"
        return head + ": " + "; ".join(parts)


# --- per-sector postures (one call decides the whole front) ---------------------------------------

#: Postures the model gives per sector (front_page.POSTURES). Offensive postures flag the enemy
#: states across the sector (an order on an enemy state facing the line works best, and the
#: concentration weight aims there); hold and careful flag both sides; reserve flags the own
#: state behind the sector (front_model.Sector.reserve_state: next to the line, no enemy next to
#: it; failing that the line state with the fewest enemies next to it); clear drops every flag in
#: it.
OFFENSIVE = ("push", "exploit", "attack", "probe")
SECTOR_POSTURES = (*OFFENSIVE, "careful", "hold", "reserve", "clear")
#: A sector order flags at most this many states (the AI front is drawn by the game; a few
#: anchors steer the stretch, and the inbox stays small).
SECTOR_STATES = 6


def sector_states(sector, posture: str) -> list[int]:
    """The states a sector posture flags (see SECTOR_POSTURES)."""
    if posture in OFFENSIVE:
        states = list(sector.foe_states)
        if getattr(sector, "odds_state", None) in states:      # the best approach first
            states.remove(sector.odds_state)
            states.insert(0, sector.odds_state)
        return states[:SECTOR_STATES]
    if posture in ("hold", "careful"):
        return [*sector.own_states[:SECTOR_STATES // 2], *sector.foe_states[:SECTOR_STATES // 2]]
    if posture == "reserve":
        rear = getattr(sector, "reserve_state", None)
        return [rear] if rear is not None else list(sector.own_states[:1])
    if posture == "clear":
        return sector.all_states()
    raise ValueError(f"not a sector posture: {posture!r} (one of {', '.join(SECTOR_POSTURES)})")


def sector_orders(model, decisions: dict[str, str]) -> list[tuple[int, str]]:
    """``{sector key: posture}`` -> the (state, order) pairs to send, in one batch. A posture
    the model left out keeps whatever stands. Unknown keys and postures raise ValueError naming
    the valid ones, so a tool can return the message as-is."""
    known = {s.key: s for s in model.sectors()}
    out: list[tuple[int, str]] = []
    for key, posture in decisions.items():
        sec = known.get(key)
        if sec is None:
            raise ValueError(f"no sector {key!r}; sectors: {', '.join(sorted(known)) or 'none'}")
        order = "clear" if posture == "clear" else posture
        for st in sector_states(sec, posture):
            out.append((int(st), order))
    # one order per state, the last decision winning
    return list({st: (st, order) for st, order in out}.values())


def sector_effects(model, decisions: dict[str, str], tag: str | None = None) -> str:
    """The inbox (or live channel) script for a batch of sector postures."""
    return " ".join(effect(st, order, tag) for st, order in sector_orders(model, decisions))


# --- live channel ops (Track 5 collects LIVE_OPS by import) ---------------------------------------


def _front_body(tag: str, args: dict) -> str:
    order = args["order"]
    if order not in (*ALL_ORDERS, "clear"):
        raise ValueError(f"not a front order: {order!r}")
    return effect(int(args["state"]), order, tag)


def _sector_body(tag: str, args: dict) -> str:
    # args: {"states": [ids], "order": order}; the harness resolves the sector to states first
    # (sector_states), so the op carries only integers, as the mailbox registers need.
    order = args["order"]
    if order not in (*ALL_ORDERS, "clear"):
        raise ValueError(f"not a front order: {order!r}")
    return " ".join(effect(int(s), order, tag) for s in args["states"][:SECTOR_STATES])


def _live_ops() -> list:
    from .front_compat import live_op

    return [
        live_op("front_order",
                {"type": "object", "required": ["state", "order"],
                 "properties": {"state": {"type": "integer"},
                                "order": {"type": "string", "enum": [*ALL_ORDERS, "clear"]}}},
                _front_body,
                doc="set_front_order through the live channel: the flag lands within the hour"),
        live_op("sector_order",
                {"type": "object", "required": ["states", "order"],
                 "properties": {"states": {"type": "array", "items": {"type": "integer"},
                                           "maxItems": SECTOR_STATES},
                                "order": {"type": "string", "enum": [*ALL_ORDERS, "clear"]}}},
                _sector_body,
                doc="one sector posture: up to six states flagged in one op"),
    ]


LIVE_OPS = _live_ops()


# --- the lever audit ------------------------------------------------------------------------------

#: Every front lever a human has, how the harness reaches it, and what is known of whether the
#: game's AI acts on it. ``reach``: "script" (inbox or live op sets flags; ai_strategy blocks in
#: the mod steer the AI), "click" (sovereign mode only, the mouse), "none" (not reachable without
#: a DLL; refused with ``why``). ``evidence``: what has been shown, and where.
LEVERS: list[dict] = [
    {"lever": "offensive pace per stretch (careful/balanced/rush/rush_weak)", "reach": "script",
     "how": "set_front_order push/exploit/attack/careful/probe -> front_control execution_type",
     "doc": "common/ai_strategy/_documentation.md:296",
     "evidence": "flags confirmed live 12-15 (docs/results/overnight-2026-12-15.md); the AI's "
                 "response is unmeasured: overnight S11 measures it"},
    {"lever": "stop attacking / hold the line", "reach": "script",
     "how": "set_front_order hold -> front_control execute_order = no, manual_attack = no",
     "doc": "common/ai_strategy/_documentation.md:297-298",
     "evidence": "flags confirmed live; #304: holding everything the model did not order made the "
                 "AI worse, so the reflex holds only next to a lost state and lapses"},
    {"lever": "send more divisions to a stretch", "reach": "script",
     "how": "front_unit_request (every posture; reflex +120)",
     "doc": "common/ai_strategy/_documentation.md:317-334", "evidence": "unmeasured live"},
    {"lever": "aim the armour and the main effort (concentration)", "reach": "script",
     "how": "force_concentration_target_weight / front_factor per posture",
     "doc": "common/ai_strategy/_documentation.md:234-276", "evidence": "unmeasured live"},
    {"lever": "reserves behind the line", "reach": "script",
     "how": "set_front_order reserve -> put_unit_buffers, one generated block per state",
     "doc": "common/ai_strategy/_documentation.md:348-381",
     "evidence": "#304 suspects reserve orders pulled divisions off the line: use sparingly"},
    {"lever": "naval invasion target", "reach": "script",
     "how": "set_front_order invade -> front_control ordertype = invasion + invasion_unit_request",
     "doc": "common/ai_strategy/_documentation.md:295,317", "evidence": "unmeasured live"},
    {"lever": "exploit a breakthrough / close an encirclement", "reach": "script",
     "how": "set_front_order exploit (rush_weak, concentration 400) on the states the sector's "
            "suggestion names on the front page; the reflex retakes an empty lost state by itself",
     "doc": "common/ai_strategy/_documentation.md:296,261", "evidence": "unmeasured live"},
    {"lever": "react within the hour to a lost state", "reach": "script",
     "how": "front_reflex: on_state_control_changed + llm_bridge_front_hourly",
     "doc": "common/on_actions/_documentation.md:69", "evidence": "overnight S7/S11 measure it"},
    {"lever": "take divisions off a stretch, or shift them between fronts", "reach": "script",
     "how": "set_front_order withdraw / thin / reinforce -> front_unit_request -100 / -50 / +150 "
            "(front_intent pull_back and move, #530); with the command DLL the divisions are "
            "ordered directly as well (micro/tactical.py), at most 10 an in-game hour",
     "doc": "common/ai_strategy/_documentation.md:317-334", "evidence": "unmeasured live"},
    {"lever": "draw a front line for an army (assign_army_front)", "reach": "click",
     "how": "sovereign mode only (auto_fronts.py, adapters/armies.py): the mouse, visible input",
     "doc": "no script effect", "evidence": "click path built; not run live in a person's game"},
    {"lever": "per-army battle plan, retreat, shorten the line", "reach": "none",
     "why": "no effect moves or orders an army or division (docs/unit-orders.md section 2: only "
            "cheats like teleport_armies); the AI draws its own fronts. The live memory channel "
            "carries script only (mb_ops), so it delivers the flags above faster but cannot reach "
            "a per-army order; that needs a DLL hook into the order code (Track 5's approach c, "
            "out of scope tonight)"},
    {"lever": "paradrop target", "reach": "none",
     "why": "no ai_strategy token aims paradrops (common/ai_strategy/_documentation.md lists none); "
            "the AI drops where it plans to"},
    {"lever": "front line allocation between theatres", "reach": "script",
     "how": "front_unit_request per stretch, and theatre_distribution_demand_increase at a "
            "reinforce state (one generated block per state, llm_bridge_demand.txt, #825)",
     "doc": "common/ai_strategy/_documentation.md:383-391", "evidence": "unmeasured live"},
]


def cannot_do_text() -> str:
    """The levers no tool reaches, for reference/cannot_do.md (Track 2's file collects these)."""
    lines = ["## Fronts", ""]
    for lever in LEVERS:
        if lever["reach"] == "none":
            lines.append(f"- {lever['lever']}: {lever['why']}.")
    # #690: no click route exists since #568, so the model is not offered one here.
    lines.append("- assign_army_front (drawing an army's front line): no route reaches it; the "
                 "game's AI draws the fronts and the postures steer it.")
    return "\n".join(lines) + "\n"


# --- the one-call tool (Track 2 renders it; Track 3 injects the model) ----------------------------
#
# NOT a registered order kind (tools.kinds): no compile path resolves a sector key to states at
# order time, and the live channel carries one state per post. The pages therefore offer
# set_front_order on the states each sector row names (front_page.HOW, #403); this shape stays for
# a later order kind that expands a sector into front_order posts.

ORDER_ENUM = [*ALL_ORDERS, "clear"]

SECTOR_TOOL = {
    "name": "set_sector_posture",
    "description": (
        "Set what each sector of your fronts does, all in one call: postures maps a sector key "
        "from fronts/lines.md (e.g. 'GER:R138') to push (rush the stretch), exploit (rush at the "
        "weak points: a breakthrough or an encirclement), attack (balanced), careful (keep "
        "attacking, no pokes), probe (careful with pokes), hold (stop attacking, more divisions), "
        "reserve (keep a tenth of the army behind it) or clear (the game's AI takes it back). "
        "Leave out a sector to keep what stands. The game's AI moves the divisions; a posture "
        "takes days to show, so do not flip it every look."),
    "parameters": {
        "type": "object", "required": ["postures"],
        "properties": {"postures": {
            "type": "object", "minProperties": 1,
            "additionalProperties": {"type": "string", "enum": list(SECTOR_POSTURES)}}}},
}
