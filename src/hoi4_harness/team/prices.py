"""What an order takes from the shared stocks, read off its own compiled effect.

The effect an order runs charges the screen's price itself (``add_political_power = -150``), so its
text is the price list: there is no second table to keep right. An order with no such line has no
known price; the game's own check still decides (docs/team-play.md, "Shared resources").
"""

from __future__ import annotations

import re
from collections.abc import Callable

_CHARGE = re.compile(r"\b(add_political_power|add_command_power|army_experience|navy_experience|"
                     r"air_experience)\s*=\s*-(\d+(?:\.\d+)?)")
#: A hire's base price, which the slot's cost factor then changes (policy_effects.advisor_price).
_HIRE = re.compile(r"set_variable\s*=\s*\{\s*llmb_adv_c\s*=\s*(\d+(?:\.\d+)?)\s*\}")
_NAMES = {"add_political_power": "political_power", "add_command_power": "command_power"}


def of_result(result: dict | None) -> dict[str, float]:
    """The price in a compile result (``baked.compile_order``); {} when it names none."""
    if not isinstance(result, dict) or not result.get("accepted"):
        return {}
    text = "\n".join(str(line) for line in result.get("lines") or [])
    out: dict[str, float] = {}
    for name, amount in _CHARGE.findall(text):
        key = _NAMES.get(name, name)
        # the same charge on both branches of an if is paid once
        out[key] = max(out.get(key, 0.0), float(amount))
    if "political_power" not in out and (m := _HIRE.search(text)):
        out["political_power"] = float(m.group(1))
    if "political_power" not in out:
        try:
            pp = float(result.get("pp_cost") or 0)
        except (TypeError, ValueError):
            pp = 0.0
        if pp > 0:
            out["political_power"] = pp
    return {k: v for k, v in out.items() if v > 0}


def reader(tag: str, compile_fn: Callable[[str, dict], dict]) -> Callable[[dict], dict[str, float]]:
    """``price(order)`` for the gate."""
    return lambda order: of_result(compile_fn(tag, order))
