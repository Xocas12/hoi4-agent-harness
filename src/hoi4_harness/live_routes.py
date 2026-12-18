"""Which order kinds reach a running game through the live channel, and how (#349).

One table, read by the tool text (tools.py), the responder's replies and the tests: every order
kind the model can choose is either :class:`Live` (a mailbox op the mod runs within a second or
two, mb_ops) or :class:`Hidden` with the reason it cannot go live. While ``--live-channel`` is
configured the hidden kinds are not offered to the model (tools.py), so an order is never
accepted on the promise of a relaunch that does not come in a person-vs-LLM game.

A kind not listed is Hidden("no live route yet"): a new order kind starts hidden until its op
lands with a test.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Live:
    """The order goes live as mailbox op ``op`` (an mb_ops op name)."""
    op: str


@dataclass(frozen=True)
class Hidden:
    """The order cannot reach a running game; ``reason`` is what the model is told."""
    reason: str


_LIST_ARGS = "its arguments are lists, which do not fit the mailbox's 8 numbers"
_AT_LAUNCH = "the game reads its files only at launch"
_PER_TAG = "it needs a per-country table that is not built yet"

ROUTES: dict[str, Live | Hidden] = {
    # the v1 ops
    "steer_research": Live("research"),
    "change_law": Live("change_law"),
    "set_front_order": Live("front_order"),
    "queue_construction": Live("construction"),
    "diplomacy_act": Live("diplomacy"),
    # op 16: every steer area
    "steer_production": Live("steer"),
    "steer_army": Live("steer"),
    "steer_spending": Live("steer"),
    "steer_navy": Live("steer"),        # not kind=dominance: see route_order
    # its one kind (importance) is region-sourced, which op 16's table leaves out
    "steer_air": Hidden("a region steer has no live table; air_mission (or set_region_order "
                        "air_superiority) sets the same strategic_air_importance live"),
    "steer_intelligence": Live("steer"),
    "steer_market": Live("steer"),
    # ops 17-22, 24
    "set_ai_directive": Live("ai_directive"),
    "set_ai_posture": Live("ai_posture"),
    "clear_ai_directives": Live("clear_directives"),
    "set_region_order": Live("region_order"),
    "production_target": Live("prod_target"),
    "construction_target": Live("build_target"),
    "queue_province_building": Live("province_building"),
    # the domain ops (mb_ops.collect_domain_ops, 100 and up)
    "air_mission": Live("air_navy.an_air_mission"),
    "naval_invasion_priority": Live("air_navy.an_naval_invasion_priority"),
    "naval_mission_priority": Live("air_navy.an_naval_mission_priority"),
    "coast_defense": Live("air_navy.an_coast_defense"),
    "navy_reflex": Live("air_navy.an_navy_reflex"),
    "invasion_sea_control": Live("air_navy.an_invasion_sea_control"),
    "recruit_operative": Live("espionage.recruit_operative"),
    # always hidden while live
    "design_equipment": Hidden(_LIST_ARGS),
    "edit_template": Hidden(_LIST_ARGS),
    "design_division_template": Hidden(_LIST_ARGS),
    "peace_aims": Hidden(f"its per-plan files are read at launch ({_AT_LAUNCH})"),
    "answer_events": Hidden(f"its per-plan event files are read at launch ({_AT_LAUNCH})"),
    "naval_blockade": Hidden("its blocks are written per plan (a country times a sea region), "
                             f"and {_AT_LAUNCH}"),
    "construction_level_target": Hidden("one target per building and place is too many "
                                        "combinations for a table the game loads at launch"),
    "set_focus_path": Hidden("the national focus path is patched into the focus tree, which "
                             f"{_AT_LAUNCH.replace('its files', 'it')}"),
    # P2: each needs a per-tag table first
    "hire_advisor": Hidden(_PER_TAG),
    "fire_advisor": Hidden(_PER_TAG),
    "take_decision": Hidden(_PER_TAG),
    "set_occupation_law": Hidden(_PER_TAG),
    "add_production_line": Hidden(_PER_TAG),
    "prefer_mio_trait": Hidden(_PER_TAG),
    "unlock_mio_trait": Hidden(_PER_TAG),
    "attach_mio_policy": Hidden(_PER_TAG),
    "raid_priority": Hidden(_PER_TAG),
    "prefer_special_project": Hidden(_PER_TAG),
    "spy_mission": Hidden(_PER_TAG),
    "spy_operation": Hidden(_PER_TAG),
    "agency_upgrade": Hidden(_PER_TAG),
    "decrypt_cipher": Hidden(_PER_TAG),
    "faction_initiative_priority": Hidden(_PER_TAG),
    "trade_embargo": Hidden(_PER_TAG),
    "recall_volunteers": Hidden(_PER_TAG),
    "release_subject": Hidden(_PER_TAG),
    "kick_from_faction": Hidden(_PER_TAG),
    "dismantle_faction": Hidden(_PER_TAG),
    "grant_license": Hidden(_PER_TAG),
    "set_doctrine": Hidden(_PER_TAG),
    "add_faction_goal": Hidden(_PER_TAG),
}

DEFAULT = Hidden("no live route yet")


def route(kind: str) -> Live | Hidden:
    return ROUTES.get(str(kind), DEFAULT)


#: Steer kinds op 16 does not carry (their ids are regions: mb_ops.live_tables leaves them out of
#: steer.pairs), with the live order that sets the same strategy. steer_air has no other kind, so
#: it is Hidden as a whole (ROUTES).
REGION_STEERS = {
    ("steer_navy", "dominance"): "set_region_order (order dominate, a sea region)",
}


def route_order(kind: str, args: dict | None = None) -> Live | Hidden:
    """:func:`route` for one order: a region-sourced steer kind is Hidden even where its order
    kind is Live (#349 review: it was promised live and then fell back to the plan)."""
    found = route(kind)
    if isinstance(found, Live) and isinstance(args, dict):
        other = REGION_STEERS.get((str(kind), str(args.get("kind") or "")))
        if other:
            return Hidden(f"kind {args.get('kind')} names a region, which the live steer table "
                          f"does not hold; while the game runs use {other}")
    return found


def is_live(kind: str) -> bool:
    return isinstance(route(kind), Live)


def hidden(kinds) -> dict[str, str]:
    """``{kind: reason}`` of the kinds in ``kinds`` that cannot go live."""
    out = {}
    for kind in kinds:
        found = route(kind)
        if isinstance(found, Hidden):
            out[kind] = found.reason
    return out


#: Measured in rehearsals 1-3 (docs/live-channel.md, "Delivery latency"): post to ack took
#: 0.23-0.28 s median wall time (2.4 s at most), which at the speeds played is a median of 3.5-4
#: game hours and up to 34. "Within one game hour" was the design bound, not what happened.
LIVE_TEXT = "live: within a second or two (a few game hours at high speed)"
QUEUED_TEXT = "queued: live when the channel is ready"
CONDITIONAL_TEXT = ("conditional: judged live by the harness from the game's lines and in-game "
                    "checks; once the condition holds it goes out like a live order, within a "
                    "second or two (a few game hours at high speed; a check is asked at most "
                    "once per game hour per rule, daily at worst)")


def text(kind: str, conditional: bool = False, *, ready: bool = True) -> str:
    """When an order of ``kind`` takes effect in the running game, as the model is told."""
    found = route(kind)
    if isinstance(found, Hidden):
        return f"not available while the game runs: {found.reason}"
    if conditional:
        return CONDITIONAL_TEXT
    return LIVE_TEXT if ready else QUEUED_TEXT


# --- what the tree offers while the channel is on --------------------------------------------------
#
# Rehearsal 3: GER read "Levers: peace_aims" on dlc/peace.md and ordered peace_aims twice, and both
# were refused ("not available while the game runs"). The tool list already leaves the hidden kinds
# out (tools.order_specs); the tree's pages and reference files must not offer them either.

_CHANNEL = {"on": False}


def set_channel(on: bool) -> None:
    """``--live-channel`` is configured in this process (the responder sets it): the tree's pages
    offer only the kinds with a live route (:func:`filter_levers`)."""
    _CHANNEL["on"] = bool(on)


def channel_on() -> bool:
    return _CHANNEL["on"]


_LEVER_LINE = re.compile(r"^(\s*-?\s*Levers?: )(.*)$")


def _split_top(text: str) -> list[str]:
    """``text`` cut at the commas and semicolons outside parentheses."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif ch in ",;" and depth == 0:
            out.append(text[start:i])
            start = i + 1
    out.append(text[start:])
    return [p.strip() for p in out if p.strip()]


def filter_levers(text: str, kinds=None) -> str:
    """``text`` (a page) with the order kinds that have no live route taken out of its
    ``Levers:`` / ``Lever:`` lines, and the reason named, so a page never offers what the channel
    refuses. ``kinds``: the known order kinds (tools.kinds); a word that is not one stays."""
    if kinds is None:
        from .tools import kinds as all_kinds

        kinds = set(all_kinds(include_refused=True))
    kinds = set(kinds)
    out = []
    for line in text.split("\n"):
        m = _LEVER_LINE.match(line)
        if not m:
            out.append(line)
            continue
        head, body = m.group(1), m.group(2)
        tail = "." if body.rstrip().endswith(".") else ""
        kept, gone = [], []
        for item in _split_top(body.rstrip().rstrip(".")):
            word = item.split()[0].strip("`") if item.split() else ""
            if word in kinds and not is_live(word):
                gone.append(word)
            else:
                kept.append(item)
        if not gone:
            out.append(line)
            continue
        names = ", ".join(dict.fromkeys(gone))
        note = f"not while the game runs: {names} (no live route)"
        out.append(f"{head}{', '.join(kept)}{tail} ({note})" if kept else
                   f"{head}none while the game runs ({names}: no live route)")
    return "\n".join(out)
