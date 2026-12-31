"""The orders a plan rule has put in force, kept on the rule and read back (#516).

An order that goes live leaves the rule's ``do`` list, so a relaunch does not run it a second
time (baked.deliver_rule, responder.apply_live_updates). Rehearsal 8 showed the cost: the stored
plan kept only the last order of each rule under a ``why`` that no longer matched it
(``production: why "Rifle stockpile empty..." -> convoy 5``), the model could not see which holds,
reserves and production targets it had set, and it re-sent one rule 8 times.

Each delivered order is now kept on its rule in ``done``: its name, arguments, the game date it
went live and the game's ack. compile_plan never reads ``done``, so nothing runs twice. A later
order of the same kind on the same target (the same name and arguments but for its level, count,
weight or posture) replaces the older entry: the game holds the latest one. When the model
replaces a rule (the same id), what the old version put in force is carried over
(:func:`carry_done`), since the game still holds it.

:func:`rule_lines` is the plan tool's view: one line per rule, then one line per order in force
and per order still waiting, with the order's key arguments, and a flag on an order aimed at a
state the country held and has since lost (``controls(state)`` is False at the time of the check).
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable

from .live_queue import supersede_key

#: Orders kept per rule (the newest).
DONE_KEPT = 12
#: Arguments that set how much, not what: two orders differing only here are the same order.
AMOUNT_KEYS = frozenset({"level", "factories", "weight", "count", "order", "posture", "on",
                         "activate", "priority", "value", "amount"})
#: Orders of which the country holds one at a time: a newer one replaces the older whatever its
#: arguments (a new set_focus_path clears the earlier path, #439 live; rehearsal 9 listed three
#: paths as in force, #516).
ONE_AT_A_TIME = frozenset({"set_focus_path"})
#: Arguments that name a state.
STATE_KEYS = ("state", "states")
#: Longest ack and why kept.
ACK_CHARS = 90
WHY_CHARS = 90


def _identity(order: dict) -> str:
    """What the order targets: the live queue's key where it has one (a state for a front order,
    the equipment family for a production target, ...), so the readback and the queue agree on
    "the same order"; else the name and every argument but the amounts."""
    if str(order.get("name")) in ONE_AT_A_TIME:
        return str(order.get("name"))
    key = supersede_key(order)
    if key == supersede_key(order):          # the queue's fallback key is unique per call
        return key
    args = order.get("arguments") or {}
    keep = {k: v for k, v in args.items() if k not in AMOUNT_KEYS} if isinstance(args, dict) else args
    return f"{order.get('name')}|{json.dumps(keep, sort_keys=True, default=str)}"


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def record(rule: dict, orders: Iterable[dict], results: Iterable[object], date: str | None) -> int:
    """Keep each order whose result went live (``channel`` live) in ``rule["done"]`` with ``date``
    and its ack. A ``superseded`` order was dropped from the live queue for a newer one of the same
    kind and never ran: not kept. Returns how many were kept."""
    done = [d for d in rule.get("done") or [] if isinstance(d, dict)]
    kept = 0
    for order, result in zip(orders, results, strict=False):
        channel = getattr(result, "channel", None)
        if not isinstance(order, dict) or channel != "live":
            continue
        entry = {"name": order.get("name"), "arguments": order.get("arguments") or {},
                 "at": date or "?", "ack": _short(getattr(result, "text", "") or channel, ACK_CHARS),
                 "ts": round(time.time(), 3)}
        ident = _identity(entry)
        done = [d for d in done if _identity(d) != ident] + [entry]
        kept += 1
    if kept:
        rule["done"] = done[-DONE_KEPT:]
    return kept


def carry_done(old: dict | None, new: dict) -> dict:
    """``new`` (a replacement of the rule ``old``) with what ``old`` put in force before what
    ``new`` did itself: the game still holds those orders, unless a newer one replaced it."""
    before = [d for d in (old or {}).get("done") or [] if isinstance(d, dict)] \
        if isinstance(old, dict) else []
    if not before:
        return new
    mine = [d for d in new.get("done") or [] if isinstance(d, dict)]
    taken = {_identity(d) for d in mine}
    return {**new, "done": ([d for d in before if _identity(d) not in taken] + mine)[-DONE_KEPT:]}


def dedupe(rules: list) -> list:
    """Across every rule: an order replaced in the game by a later one on the same target, from
    any rule, is no longer in force (rehearsal 8: five rules set production targets for the same
    equipment). Keeps the newest entry per target (``ts``); returns ``rules``, changed in place."""
    newest: dict[str, float] = {}
    for rule in rules:
        for d in (rule.get("done") or []) if isinstance(rule, dict) else []:
            if isinstance(d, dict):
                key = _identity(d)
                newest[key] = max(newest.get(key, -1.0), float(d.get("ts") or 0))
    for rule in rules:
        if isinstance(rule, dict) and rule.get("done"):
            kept, seen = [], set()
            for d in reversed(rule["done"]):
                key = _identity(d) if isinstance(d, dict) else None
                if key is None or key in seen or float(d.get("ts") or 0) < newest.get(key, 0):
                    continue
                seen.add(key)
                kept.append(d)
            rule["done"] = kept[::-1]
    return rules


def prompt_rules(rules: list) -> list:
    """The rules for a prompt's JSON: ``done`` as one short string per order, not the records."""
    out = []
    for rule in rules or []:
        if isinstance(rule, dict) and rule.get("done"):
            rule = {**rule, "done": [f"{order_text(d)} (delivered {d.get('at', '?')})"
                                     for d in rule["done"] if isinstance(d, dict)]}
        out.append(rule)
    return out


def _states(order: dict) -> list[int]:
    args = order.get("arguments") or {}
    if not isinstance(args, dict):
        return []
    out = []
    for key in STATE_KEYS:
        value = args.get(key)
        for item in value if isinstance(value, list) else [value]:
            try:
                out.append(int(str(item).strip()))
            except (TypeError, ValueError):
                continue
    return out


def order_text(order: dict) -> str:
    """``production_target equipment=anti_tank_equipment factories=3``: the name and its scalar
    arguments."""
    args = order.get("arguments") or {}
    bits = [str(order.get("name"))]
    if isinstance(args, dict):
        for key, value in args.items():
            if isinstance(value, (str, int, float, bool)):
                bits.append(f"{key}={value}")
            elif isinstance(value, list) and all(isinstance(v, (str, int, float)) for v in value):
                bits.append(f"{key}={','.join(str(v) for v in value[:6])}"
                            + ("..." if len(value) > 6 else ""))
    return _short(" ".join(bits), 110)


def _lost(order: dict, controls: Callable[[int], bool | None] | None) -> list[int]:
    if controls is None:
        return []
    out = []
    for state in _states(order):
        try:
            if controls(state) is False:
                out.append(state)
        except Exception:  # noqa: BLE001 - a failed lookup flags nothing
            continue
    return out


def _flag(order: dict, controls) -> str:
    lost = _lost(order, controls)
    if not lost:
        return ""
    many = "s" if len(lost) > 1 else ""
    return f" !! state{many} {', '.join(map(str, lost))} no longer yours"


def rule_lines(rule: dict, controls: Callable[[int], bool | None] | None = None,
               mark: str = "") -> list[str]:
    """The plan tool's lines for one rule: its head, the orders in force, the orders waiting."""
    rid = str(rule.get("id"))
    every = f" every {rule['every_weeks']} weeks" if rule.get("every_weeks") else ""
    why = f" -- why: {_short(rule['why'], WHY_CHARS)}" if rule.get("why") else ""
    head = f"- {rid}{mark}: when {json.dumps(rule.get('when', {'always': True}))}{every}{why}"
    lines = [head]
    for entry in rule.get("done") or []:
        if isinstance(entry, dict):
            lines.append(f"    in force: {order_text(entry)} (delivered {entry.get('at', '?')}; "
                         f"{entry.get('ack', '')}){_flag(entry, controls)}")
    if rule.get("delivered") != "live":
        for order in rule.get("do") or []:
            if isinstance(order, dict):
                where = ("queued" if order.get("queued") else
                         "held live, fires when the condition holds" if rule.get("live") else
                         "in the plan")
                lines.append(f"    {where}: {order_text(order)}{_flag(order, controls)}")
    elif not rule.get("done"):
        orders = ", ".join(order_text(o) for o in rule.get("do") or [] if isinstance(o, dict))
        lines.append(_short(f"    delivered live before orders were recorded (may be incomplete): "
                            f"{orders}", 180))
    for entry in rule.get("refused") or []:
        if isinstance(entry, dict):
            state = ("HELD, not sent again" if entry.get("held") else entry["waits"]
                     if entry.get("waits") else "will be tried again")
            lines.append(f"    refused by the game {entry.get('times', 1)}x (last {entry.get('at', '?')}; "
                         f"{state}): {order_text(entry)} -- {entry.get('why', '')}")
    return lines


#: How many refusals in a row, for the same reason, hold an order of a rule (#1172): it leaves
#: the rule's orders and is no longer posted. V1-B: ENG's weekly law rules were refused by the
#: game's guard 17 times, and the planning turn never heard of it.
REFUSALS_HELD = 2
REFUSED_KEPT = 12
REFUSED_WHY_CHARS = 240


def _order_key(order: dict) -> str:
    return json.dumps({"name": order.get("name"), "arguments": order.get("arguments") or {}},
                      sort_keys=True, default=str)


def note_refused(rule: dict, order: dict, why: str, date: str | None, *, waits: str = "") -> bool:
    """Record in ``rule["refused"]`` that the game's guard refused ``order`` (the planning turn
    reads the rule). True when that makes REFUSALS_HELD in a row for the same reason: the order
    is then held, taken out of ``rule["do"]``, and the entry says so and how to try again.
    ``waits``: what the order waits for instead (#1261: a seat in a full slot); it stays in the
    rule, is never held, and the entry says what it waits for."""
    key = _order_key(order)
    refused = [d for d in rule.get("refused") or [] if isinstance(d, dict)]
    entry = next((d for d in refused if _order_key(d) == key), None)
    why = _short(str(why or ""), REFUSED_WHY_CHARS)
    if entry is None or entry.get("why") != why:
        refused = [d for d in refused if _order_key(d) != key]
        entry = {"name": order.get("name"), "arguments": order.get("arguments") or {},
                 "why": why, "times": 0}
        refused.append(entry)
    entry["times"] = int(entry.get("times") or 0) + 1
    entry["at"] = date or "?"
    if waits:
        entry["waits"] = waits
        rule["refused"] = refused[-REFUSED_KEPT:]
        return False
    held = entry["times"] >= REFUSALS_HELD
    if held:
        entry["held"] = ("not posted again; to try it again, give the order again in this or "
                         "another rule once its reason no longer holds")
        rule["do"] = [o for o in rule.get("do") or []
                      if not (isinstance(o, dict) and _order_key(o) == key)]
    rule["refused"] = refused[-REFUSED_KEPT:]
    return held


def clear_refused(rule: dict, order: dict) -> None:
    """The game accepted ``order``: its refusals no longer count (#1172)."""
    key = _order_key(order)
    refused = [d for d in rule.get("refused") or [] if isinstance(d, dict) and _order_key(d) != key]
    if refused:
        rule["refused"] = refused
    else:
        rule.pop("refused", None)


def held_text(rules: list) -> str:
    """The planning prompt's line for the orders held after the game refused them (#1172): an
    all-LLM game has no chat turn, so the planner must hear it itself. '' for none."""
    held, waiting = [], []
    for rule in rules or []:
        if not isinstance(rule, dict):
            continue
        for entry in rule.get("refused") or []:
            if isinstance(entry, dict) and entry.get("held"):
                held.append(f"rule {rule.get('id')}: {order_text(entry)} (refused "
                            f"{entry.get('times', REFUSALS_HELD)}x, last {entry.get('at', '?')}: "
                            f"{entry.get('why', '')})")
            elif isinstance(entry, dict) and entry.get("waits"):
                waiting.append(f"rule {rule.get('id')}: {order_text(entry)} (refused, last "
                               f"{entry.get('at', '?')}: {entry.get('why', '')})")
    text = ""
    if held:
        text += ("\nHeld, not sent again, because the game refused them twice in a row for the "
                 "same reason (give the order again in a rule to try it once the reason no longer "
                 "holds): " + "; ".join(held[:REFUSED_KEPT]))
    if waiting:
        # #1261: a hire into a full slot waits for a seat; changing the rule sends it again now
        text += ("\nWaiting for a free seat, not sent again until one frees up or you change "
                 "the rule: " + "; ".join(waiting[:REFUSED_KEPT]))
    return text
