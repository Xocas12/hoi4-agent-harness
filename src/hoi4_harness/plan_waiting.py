"""Launch-plan orders that needed a save no launch has yet (#1223).

The plan is compiled before the game starts, so an order whose layout or parent comes from the
newest save (``edit_template``, ``design_equipment`` with a parent) cannot be compiled at a fresh
start. compile_plan names those apart from the refused ones (``Compiled.waiting``) and the launch
keeps them in ``<run>/plan_waiting.json``. Once a save of the country has been read, the responder's
:func:`settle` gives each to the running game: under its rule's own condition, by the order that does
the same thing live (:data:`LIVE_AS`). What nothing can carry leaves the plan, and the LLM is told.

A watchdog restart finds the file as it was; a new launch writes it afresh.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

FILE = "plan_waiting.json"
#: The id a rule's waiting orders go on under: the rule itself may be running in the mod.
LATE = "_late"


def _template(args: dict) -> dict:
    return {"action": "edit", **{k: args[k] for k in ("template", "add_battalions", "add_support")
                                 if args.get(k)}}


#: plan order -> (the live order that does the same, its arguments from the plan order's)
LIVE_AS: dict[str, tuple[str, Callable[[dict], dict]]] = {"edit_template": ("set_template", _template)}


def write(run_dir: Path, waiting: list[dict]) -> None:
    path = Path(run_dir) / FILE
    if not waiting:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps(waiting, indent=1), encoding="utf-8")
    os.replace(part, path)


def read(run_dir: Path | None) -> list[dict]:
    try:
        got = json.loads((Path(run_dir) / FILE).read_text(encoding="utf-8")) if run_dir else []
    except FileNotFoundError:
        return []
    return [w for w in got if isinstance(w, dict) and isinstance(w.get("order"), dict)]


def words(entry: dict) -> str:
    order = entry["order"]
    return f"rule {entry['rule']}: {order.get('name')} {json.dumps(order.get('arguments') or {})}"


def split(plan: dict, waiting: list[dict], *, live: bool) -> tuple[list[dict], list[dict], list[str]]:
    """``(the plan's rules without the waiting orders, the rules to give the game now, what is
    dropped, in words)``. An order the plan no longer holds (the rule was dropped or rewritten
    since the launch) is in none of them."""
    from . import live_routes

    rules, late, lost = [], [], []
    for rule in plan.get("rules") or []:
        mine = [w for w in waiting if isinstance(rule, dict) and str(rule.get("id")) == w["rule"]
                and w["order"] in (rule.get("do") or [])]
        if not mine:
            rules.append(rule)
            continue
        rest = [o for o in rule["do"] if not any(o == w["order"] for w in mine)]
        if rest:
            rules.append({**rule, "do": rest})
        orders = []
        for w in mine:
            name, args = w["order"].get("name"), w["order"].get("arguments") or {}
            if name in LIVE_AS:
                name, made = LIVE_AS[name]
                args = made(args)
            found = live_routes.route_order(str(name), args)
            if live and isinstance(found, live_routes.Live):
                orders.append({"name": name, "arguments": args})
            else:
                lost.append(f"{words(w)} was dropped: at launch no save had been read, which it needs, "
                            "and nothing carries it into the running game")
        if orders:
            keep = {k: v for k, v in rule.items() if k in ("when", "every_weeks", "why")}
            late.append({"id": f"{w['rule'][:40 - len(LATE)]}{LATE}", **keep, "do": orders})
    return rules, late, lost


def settle(responder) -> list[str]:
    """Give the waiting orders to the game, or drop them, once a save has been read. Returns what the
    LLM is to be told ([] while there is nothing to do)."""
    from .designs import own_save

    waiting = read(responder.run_dir)
    if not waiting or own_save(responder.tag) is None:
        return []
    with responder._plan_lock:                                                         # noqa: SLF001
        rules, late, lost = split(responder.plan, waiting, live=bool(responder.live))
        if late and not responder.delivery.live_ready():
            return []           # the channel is still looking for its place in the game
        # first: what is given below must not be given again by a restart in between
        write(responder.run_dir, [])
        plan = {**responder.plan, "rules": rules}
        if late:
            responder.plan = plan
        else:
            lost += [f"left out of the plan: {r}" for r in responder._commit_plan(plan)]    # noqa: SLF001
    said = lost
    if late:
        host = SimpleNamespace(refused=[], changes=lambda: {"rules": late, "drop": [], "say": []})
        said = [*lost, *responder.apply(host, "launch orders that waited for the first save")]
    return [f"The first save has been read. {line}" for line in said]
