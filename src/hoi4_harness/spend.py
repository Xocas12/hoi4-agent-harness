"""The night's spend cap, shared by every model call of every harness process.

``HOI4_SPEND_CAP_USD`` (the overnight rig sets it for each responder, scripts/overnight.py) is a
cap on the total cost the CLI reports (``total_cost_usd``) across processes: each call's cost is
appended to ``<harness home>/spend.jsonl`` under the chat's file lock, and a call is refused once
the total reaches the cap. Without the variable nothing is capped and nothing is written.

``ClaudeCliClient`` passes the remaining budget as ``--max-budget-usd`` and records its cost;
the responders (responder.py) record each ``ClaudeSession`` reply's cost and stop asking when
the cap is reached (they send nothing rather than a half-made answer).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

SPEND_CAP_ENV = "HOI4_SPEND_CAP_USD"
LEDGER_FILE = "spend.jsonl"


class SpendCapReached(RuntimeError):
    """The cap is spent: no more model calls this run."""


class Ledger:
    """``cap`` in USD (None: from the environment; no variable: uncapped). A variable that is
    not a number (``$20``, ``20 usd``) is a ValueError naming it, never "no cap"."""

    def __init__(self, cap: float | None = None, path: Path | None = None, clock=time.time):
        if cap is None:
            raw = os.environ.get(SPEND_CAP_ENV, "").strip()
            try:
                cap = float(raw) if raw else None
            except ValueError:
                # A person who set a cap must not run uncapped because of a "$" (#710).
                raise ValueError(f"{SPEND_CAP_ENV}={raw!r} is not a number of US dollars: "
                                 f"write it like {SPEND_CAP_ENV}=20") from None
            if cap is not None and not (cap >= 0.0 and cap != float("inf")):
                raise ValueError(f"{SPEND_CAP_ENV}={raw!r}: the cap must be a finite amount "
                                 "of zero or more US dollars")
        self.cap = cap
        if path is None:
            from .home import home_dir

            path = home_dir() / LEDGER_FILE
        self.path = Path(path)
        self.clock = clock

    @property
    def capped(self) -> bool:
        return self.cap is not None

    def total(self) -> float:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return 0.0
        total = 0.0
        for line in lines:
            try:
                total += float(json.loads(line).get("usd") or 0.0)
            except (ValueError, AttributeError, TypeError):
                continue
        return total

    def remaining(self) -> float | None:
        return None if self.cap is None else max(0.0, self.cap - self.total())

    def check(self) -> None:
        """Raise SpendCapReached when the cap is spent."""
        left = self.remaining()
        if left is not None and left <= 0.0:
            raise SpendCapReached(f"the spend cap of ${self.cap:g} ({SPEND_CAP_ENV}) is spent")

    def add(self, usd: float, who: str = "") -> None:
        if self.cap is None or not usd:
            return
        from .chat import FileLock

        self.path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(self.path):
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"ts": self.clock(), "usd": float(usd), "who": who}) + "\n")
