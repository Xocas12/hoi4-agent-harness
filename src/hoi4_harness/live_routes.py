"""Which order kinds reach a running game through the live channel, and how (#349).

One table (:func:`routes`), read by the tool text (tools.py), the responder's replies and the
tests: every order kind the model can choose is either :class:`Live` (a mailbox op the mod runs
within a second or two, mb_ops) or :class:`Hidden` with the reason it cannot go live. While
``--live-channel`` is configured the hidden kinds are not offered to the model (tools.py), so an
order is never accepted on the promise of a relaunch that does not come in a person-vs-LLM game.

The Live entries are derived from the ops mb_ops installs (an op's ``order`` / ``routes``), so
an order kind is live exactly when an installed op carries it; :data:`HIDDEN` holds only the
reasons for the rest. A kind in neither is Hidden("no live route yet"): a new order kind starts
hidden until its op lands with a test.
"""

from __future__ import annotations

import re
import sys
import threading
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

#: The hand list: the kinds with no live op, and why. The Live routes are not listed here: they are
#: derived from the ops mb_ops installs (:func:`live_ops_routes`), so a new domain module that
#: defines ``LIVE_OPS`` with ``order=`` (or ``routes=``) makes its kinds live without editing this
#: file. A derived Live route wins over an entry here.
HIDDEN: dict[str, Hidden] = {
    # always hidden while live
    "design_equipment": Hidden(_LIST_ARGS),
    "edit_template": Hidden(_LIST_ARGS),
    "design_division_template": Hidden(_LIST_ARGS),
    "naval_blockade": Hidden("its blocks are written per plan (a country times a sea region), "
                             f"and {_AT_LAUNCH}"),
    "construction_level_target": Hidden("one target per building and place is too many "
                                        "combinations for a table the game loads at launch"),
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
    "kick_from_faction": Hidden(_PER_TAG),
    "dismantle_faction": Hidden(_PER_TAG),
    "grant_license": Hidden(_PER_TAG),
    "set_doctrine": Hidden(_PER_TAG),
    "add_faction_goal": Hidden(_PER_TAG),
    # #1020: carried only by the command DLL's project route (live_routes.carry_by_command)
    **{k: Hidden("it goes only through the projects screen's own command (the command DLL, "
                 "projects=command), and this game has no project route")
       for k in ("start_special_project", "assign_scientist", "remove_scientist",
                 "cancel_special_project", "recruit_scientist", "dismantle_facility",
                 "share_facility", "lend_scientist", "recall_scientist")},
    # #1023: no mailbox op can create a raid; the command DLL's raid route carries these
    "answer_request": Hidden("only the command DLL carries it (the diplomacy screen's own "
                             "commands: diplomacy=command with --command-dll)"),
    "send_request": Hidden("only the command DLL carries it (the diplomacy screen's own command: "
                           "diplomacy=command with --command-dll)"),
    **{k: Hidden("only the command DLL carries it (the production screen's own command: "
                 "production=command with --command-dll, and unproven=production until seen live)")
       for k in ("set_line_factories", "move_line", "close_line")},
    "set_research": Hidden("only the command DLL carries it (the research screen's own command: "
                           "research=command with --command-dll); steer_research asks the AI"),
    "set_template": Hidden("only the command DLL carries it (the division designer's own command: "
                           "templates=command with --command-dll)"),
    "trade_resource": Hidden("only the command DLL carries it (the trade screen's own command: "
                             "trade=command with --command-dll); the game's AI buys what the country "
                             "lacks"),
    **{k: Hidden("only the command DLL carries it (the raids screen's own command: raids=command "
                 "with --command-dll), and this game has no raid route")
       for k in ("plan_raid", "launch_raid", "cancel_raid", "set_raid_risk",
                 "set_raid_auto_launch")},
    # #1084: the air and navy screens' own commands; only the command DLL carries them
    **{k: Hidden("only the command DLL carries it (the air and navy screens' own commands: "
                 "air=command or navy=command with --command-dll), and this game has no air and "
                 "navy route")
       for k in ("wing_order", "fleet_order")},
    # #1075: no effect does it at a player's cost; the command DLL's intelligence route does
    **{k: Hidden("only the command DLL carries it (the intelligence screen's own command: "
                 "intelligence=command with --command-dll), and this game has no such route")
       for k in ("run_agency", "hire_operative", "dismiss_operative", "set_operative_mission",
                 "run_decryption", "prepare_operation", "crew_operation", "launch_operation",
                 "cancel_operation", "change_operation")},
}

#: The op name of a kind a command route carries in this process (:func:`carry_by_command`).
COMMAND_OP = "command_dll"
_COMMAND: set[str] = set()


def carry_by_command(kinds) -> None:
    """These kinds go through a command route of this process (#1023: cli._command_routes, once
    deskcmd.RaidRoute is built), not a mailbox op: they are live while the game runs, and
    baked.Delivery.deliver hands them to the route."""
    with _LOCK:
        _COMMAND.update(kinds)


#: Kinds a command route has made pointless while it works, with the reason (#1075: the steers of
#: an AI module that is held).
_REPLACED: dict[str, Hidden] = {}


def replace_by_command(kinds, reason: str | None) -> None:
    """``kinds`` are not offered while a command route does their work, for ``reason``; None
    brings them back."""
    with _LOCK:
        for kind in kinds:
            if reason is None:
                _REPLACED.pop(kind, None)
            else:
                _REPLACED[kind] = Hidden(reason)


#: Values of an order's argument that only a command route can carry, and only once the layout
#: behind each may be posted: not offered, and refused with the reason, until the route opens them.
_CLOSED: dict[str, dict[str, dict[str, str]]] = {
    "run_agency": {"action": {
        "become_spy_master": "its command is not confirmed for this game build",
        "ask_for_spy_master": "this request is not confirmed for this game build",
        "take_faction_post": "its command is not confirmed for this game build",
        "ask_for_faction_post": "these requests are not confirmed for this game build",
        "operations_priority": "its command is not confirmed for this game build",
        "appoint_post_advisor": "its command is not confirmed for this game build",
        "leave_faction_post": "its command is not confirmed for this game build"}},
    "change_operation": {"change": {
        change: "its command is not confirmed for this game build"
        for change in ("move", "auto_launch", "repeat")}}}
_OPENED: set[tuple[str, str, str]] = set()


def open_values(kind: str, arg: str, values) -> None:
    """The route wired in this process may post these values of ``kind``'s ``arg`` (#1246)."""
    with _LOCK:
        _OPENED.update((kind, arg, str(v)) for v in values)


def closed_values(kind: str) -> dict[str, dict[str, str]]:
    """``{argument: {value: why}}`` of what this process does not offer of ``kind``."""
    with _LOCK:
        return {arg: {v: why for v, why in values.items() if (kind, arg, v) not in _OPENED}
                for arg, values in _CLOSED.get(kind, {}).items()}


#: Argument values a command route cannot post in this game, with the reason (#1248: a
#: fleet_order action whose layout is not confirmed). tools takes them out of the kind's schema.
_VALUES: dict[str, dict[str, dict[str, str]]] = {}


def offer_only_postable(command_routes: dict) -> list[str]:
    """Each kind a command route carries is offered only when that route can post it
    (``route.offers(kind)``, from the layouts' status and unproven=); otherwise it is listed as
    not available with the reason, and the values it cannot post are withheld. The kinds taken
    out, in order (#1248)."""
    out: list[str] = []
    with _LOCK:
        for kind, route in command_routes.items():
            if kind not in _COMMAND:
                continue
            offers = getattr(route, "offers", None)
            if offers is None:
                continue
            if not offers(kind):
                _COMMAND.discard(kind)
                _REPLACED[kind] = Hidden("its command layout is not confirmed for this game build "
                                         "yet, so the command route cannot post it")
                _VALUES.pop(kind, None)
                out.append(kind)
                continue
            values = getattr(route, "withheld", lambda k: {})(kind)
            if values:
                _VALUES[kind] = values
            else:
                _VALUES.pop(kind, None)
    return out


def withheld_values(kind: str) -> dict[str, dict[str, str]]:
    """``{arg: {value: reason}}`` that the kind's command route cannot post in this game."""
    return _VALUES.get(str(kind), {})


class RouteConflict(ValueError):
    """Two installed ops claim to be the live route of the same order kind."""


def live_ops_routes(ops) -> dict[str, Live]:
    """``{kind: Live(op name)}`` for every order kind an op in ``ops`` carries
    (``mb_ops.route_kinds``). Two ops claiming one kind is an error, not a silent pick."""
    from .mb_ops import route_kinds

    out: dict[str, Live] = {}
    for op in ops:
        for kind in route_kinds(op):
            if kind in out and out[kind].op != op.name:
                raise RouteConflict(f"order kind {kind!r} is carried by both {out[kind].op} "
                                    f"and {op.name}")
            out[kind] = Live(op.name)
    return out


_CACHE: dict[str, dict] = {}
_LOCK = threading.RLock()


#: The modules whose LIVE_OPS read the bound playset (a lazy enum, or no op at all without one),
#: and the cell each keeps its index in. They all fall back to air_navy's, which mb_ops.install_live
#: and the responder's sight (baked.GameSight.build) bind.
_BOUND_CELLS = (("air_navy", "_LIVE_INDEX"), ("politics_live", "_BOUND"), ("mio", "_LIVE_INDEX"),
                ("projects_raids", "_LIVE_INDEX"), ("faction_detail", "_LIVE_INDEX"))


def _bound() -> tuple:
    """The playset indexes bound now, one per cell (None where a module is not imported or has
    none). Read without importing anything."""
    out = []
    for module, cell in _BOUND_CELLS:
        held = getattr(sys.modules.get(f"{__package__}.{module}"), cell, None)
        out.append(held[0] if held else None)
    return tuple(out)


def _same(a: tuple, b: tuple) -> bool:
    return len(a) == len(b) and all(x is y for x, y in zip(a, b, strict=True))


def routes() -> dict[str, Live | Hidden]:
    """The full route table: :data:`HIDDEN`, with every kind an installed op carries made Live.
    Built from ``mb_ops.all_ops()`` and rebuilt whenever the bound playset changes (#1180): an op
    whose table is the playset's (a mod's offices, faction goals) exists only once one is bound,
    and a table built before that would have kept its kinds "no live route yet" for the whole
    game. :func:`refresh` rebuilds it too."""
    table = _CACHE.get("routes")
    if table is not None and _same(_CACHE.get("bound", ()), _bound()):
        return table
    # Other threads (live queue, tool server) wait for the build rather than see a half table;
    # the lock is re-entrant, so only the building thread itself can reach the fallback.
    with _LOCK:
        bound = _bound()
        table = _CACHE.get("routes")
        if table is not None and _same(_CACHE.get("bound", ()), bound):
            return table
        if _CACHE.get("building"):
            # route() asked while a domain module is being imported for the table, in the same
            # thread: the hand list, not cached
            return dict(HIDDEN)
        _CACHE["building"] = True
        try:
            from . import mb_ops

            table = {**HIDDEN, **live_ops_routes(mb_ops.all_ops())}
        finally:
            _CACHE.pop("building", None)
        _CACHE["routes"], _CACHE["bound"] = table, bound
        return table


def refresh() -> None:
    """Forget the derived table (a test that changes the registered ops)."""
    with _LOCK:
        _CACHE.pop("routes", None)


def __getattr__(name: str):
    if name == "ROUTES":
        return routes()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


DEFAULT = Hidden("no live route yet")


def route(kind: str) -> Live | Hidden:
    if str(kind) in _COMMAND:
        return Live(COMMAND_OP)
    if str(kind) in _REPLACED:
        return _REPLACED[str(kind)]
    return routes().get(str(kind), DEFAULT)


#: Steer kinds op 16 does not carry (their ids are regions: mb_ops.live_tables leaves them out of
#: steer.pairs), with the live order that sets the same strategy. (The air region weight has no
#: steer kind: air_mission is its order, #412.)
REGION_STEERS = {
    ("steer_navy", "dominance"): "set_region_order (order dominate, a sea region)",
}


#: Arguments of a live kind that only the launch plan carries, with the reason (#1308): not offered
#: while the game runs, and an order naming one is refused with it.
PLAN_ONLY_ARGS: dict[str, dict[str, str]] = {
    "set_occupation_law": dict.fromkeys(
        ("occupied", "state"),
        "an override for one occupied country or one state cannot reach a running game (it needs "
        "one script entry per law and country or state, too many for the game to load); set the "
        "default law without it, which also replaces every override"),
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
        for arg, why in PLAN_ONLY_ARGS.get(str(kind), {}).items():
            if args.get(arg) not in (None, ""):
                return Hidden(f"{arg} {args[arg]}: {why}")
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


#: A ``Levers:`` / ``Lever:`` list: at the start of a line or after text (dlc/decisions_missions.md:
#: "Decisions taken so far: 3. Lever: take_decision ...").
_LEVER_LINE = re.compile(r"^(\s*-?\s*|.*?[.;:]\s+)(Levers?: )(.*)$")
#: A ``## Levers`` heading: its ``- `` bullets are levers too (spy, air and navy pages).
_LEVER_HEADING = re.compile(r"^\s*#+\s*Levers?\b")
_HEADING = re.compile(r"^\s*#")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


def _split_top(text: str, seps: str = ",;") -> list[str]:
    """``text`` cut at ``seps`` outside parentheses and braces."""
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(depth - 1, 0)
        elif ch in seps and depth == 0:
            out.append(text[start:i])
            start = i + 1
    out.append(text[start:])
    return [p.strip() for p in out if p.strip()]


def _head_kinds(item: str, kinds: set[str]) -> list[str]:
    """The order kinds an item offers: its first word when that is a kind, and the kinds named
    with it before the item's arguments or text (``set_region_order / steer_navy: ...``)."""
    head = re.split(r"[:{(]", item, maxsplit=1)[0]
    words = _WORD.findall(head.replace("`", ""))
    if not words or words[0] not in kinds:
        return []
    return [w for w in words if w in kinds]


#: A call-shaped lever: a snake_case name (at least one ``_``) followed by ``(`` (#403).
_CALL = re.compile(r"^`?([a-z][a-z0-9]*(?:_[a-z0-9]+)+)`?\s*\(")


def _unknown_call(item: str, kinds: set[str]) -> str | None:
    """The name of a call-shaped lever that is no registered order kind, else None."""
    m = _CALL.match(item.strip())
    return m.group(1) if m and m.group(1) not in kinds else None


def _filter_items(items: list[str], kinds: set[str], live: bool = True,
                  ) -> tuple[list[str], list[str], list[str]]:
    """``(kept, gone, unknown)``: an item whose kinds are all hidden goes (``live``: only while the
    channel is on); one that mixes live and hidden kinds stays and its hidden kinds are named as
    gone too. A call-shaped item that names no order kind goes as ``unknown``."""
    kept, gone, unknown = [], [], []
    for item in items:
        bad = _unknown_call(item, kinds)
        if bad:
            unknown.append(bad)
            continue
        offered = _head_kinds(item, kinds)
        hidden_ = [k for k in offered if not is_live(k)] if live else []
        if hidden_ and len(hidden_) == len(offered):
            gone += hidden_
            continue
        gone += hidden_
        kept.append(item)
    return kept, gone, unknown


def _merge_prose(parts: list[str], kinds: set[str]) -> list[str]:
    """Parts of a bullet cut at ``;``: one that does not start with an order kind is the
    previous one's text, not an item of its own."""
    out: list[str] = []
    for part in parts:
        first = _WORD.match(part.replace("`", ""))
        if out and not (first and first.group(0) in kinds):
            out[-1] = f"{out[-1]}; {part}"
        else:
            out.append(part)
    return out


def filter_levers(text: str, kinds=None, *, live: bool = True) -> str:
    """``text`` (a page) with the order kinds that have no live route taken out of what it offers,
    and the reason named, so a page never offers what the channel refuses. Two shapes are levers:
    a ``Levers:`` / ``Lever:`` list (at the start of a line or after a sentence), and the ``- ``
    bullets under a ``## Levers`` heading (#349 review: spy, air and navy pages). ``kinds``: the
    known order kinds (tools.kinds); a word that is not one stays, except a call-shaped
    ``name(...)`` that is no order kind, which is taken out and named (#403: the model must not
    call a tool that does not exist). ``live=False`` (the channel is off): only that last check,
    the hidden kinds stay offered."""
    if kinds is None:
        from .tools import kinds as all_kinds

        kinds = set(all_kinds(include_refused=True))
    kinds = set(kinds)
    out = []
    in_section = False
    for line in text.split("\n"):
        if _HEADING.match(line):
            in_section = bool(_LEVER_HEADING.match(line))
            out.append(line)
            continue
        bullet = re.match(r"^(\s*-\s+)(.*)$", line) if in_section else None
        m = None if bullet else _LEVER_LINE.match(line)
        if bullet:
            lead, body = bullet.group(1), bullet.group(2)
            tail = "." if body.rstrip().endswith(".") else ""
            kept, gone, unknown = _filter_items(
                _merge_prose(_split_top(body.rstrip().rstrip("."), ";"), kinds), kinds, live)
            sep = "; "
        elif m:
            lead, body = m.group(1) + m.group(2), m.group(3)
            tail = "." if body.rstrip().endswith(".") else ""
            kept, gone, unknown = _filter_items(_split_top(body.rstrip().rstrip(".")), kinds, live)
            sep = ", "
        else:
            out.append(line)
            continue
        if not gone and not unknown:
            out.append(line)
            continue
        names = ", ".join(dict.fromkeys(gone))
        bad = f"not an order: {', '.join(dict.fromkeys(unknown))}" if unknown else ""
        if kept:
            notes = [f"not while the game runs: {names}; no live route"] if gone else []
            notes += [bad] if bad else []
            out.append(f"{lead}{sep.join(kept)}{tail} ({'; '.join(notes)})")
        elif bullet:
            text = f"not while the game runs: {names} (no live route)" if gone else ""
            out.append(f"{lead}{'; '.join(t for t in (text, bad) if t)}")
        elif not unknown:
            out.append(f"{lead}none while the game runs ({names}: no live route)")
        else:
            gone_text = f"{names}: no live route; " if gone else ""
            out.append(f"{lead}none ({gone_text}{bad})")
    return "\n".join(out)
