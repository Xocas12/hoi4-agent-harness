"""The requests in a launch plan's rules, sent when the rule fires (#1474).

A rule the game read at launch runs inside the mod. The mod cannot press the diplomacy screen's
button: a ``diplomacy_steer answer=send`` there leans the country's own AI, and a ``send_request``
only writes its line. Each such rule says in game.log that it fired; its requests are then sent
from here through the same routes a rule of the running game uses (baked.Delivery). One that
cannot go yet (the command DLL is still loading in the launch's first hours) is tried again.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterable

from . import baked, deskcmd, send_request

#: How often one is tried while it cannot go yet, and how long after the last try.
TRIES, RETRY_S = 10, 30.0


def is_request(order) -> bool:
    if not isinstance(order, dict):
        return False
    args = order.get("arguments")
    return order.get("name") == send_request.ORDER or (
        order.get("name") == deskcmd.STEER_ORDER and isinstance(args, dict)
        and args.get("answer") == "send")


class LaunchSends:
    """``deliver(order, rule id) -> Delivered``; ``rules() -> the plan's rules``."""

    def __init__(self, tag: str, deliver: Callable, rules: Callable[[], Iterable], *,
                 clock=time.monotonic):
        self.tag, self.deliver, self.rules, self._clock = tag.upper(), deliver, rules, clock
        #: [rule id, order, tries left, not before]
        self.waiting: list[list] = []

    def see(self, lines: Iterable[str]) -> None:
        """Take the requests of each rule the mod says it has started."""
        for line in lines:
            m = baked._RULE.search(line.rstrip())
            if m is None or m["tag"] != self.tag:
                continue
            for rule in self.rules():
                if isinstance(rule, dict) and str(rule.get("id")) == m["rule"]:
                    self.waiting += [[m["rule"], {k: v for k, v in order.items() if k != "queued"},
                                      TRIES, float("-inf")]
                                     for order in rule.get("do") or [] if is_request(order)]

    def due(self) -> bool:
        return any(self._clock() >= row[3] for row in self.waiting)

    def tick(self) -> list[str]:
        """Send what is due; what to tell the LLM of each one settled."""
        said = []
        for row in list(self.waiting):
            rid, order, tries, after = row
            if self._clock() < after:
                continue
            got = self.deliver(order, rid)
            if got.ok or got.guard or tries <= 1:
                self.waiting.remove(row)
                said.append(f"rule {rid}: {got.text}")
            else:
                row[2], row[3] = tries - 1, self._clock() + RETRY_S
        return said
