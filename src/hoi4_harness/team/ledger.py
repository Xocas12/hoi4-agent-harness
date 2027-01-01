"""Every order of the team from accepted to seen in a save (docs/team-play.md, "An order's life").

``team_orders.jsonl`` is append-only: one line per change of an order, folded when read. An order
is noted ``posting`` before it is written to the game. What a crash leaves ``posting`` is ``unknown``
at the next start and is never sent again.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

FILE = "team_orders.jsonl"
ACCEPTED, QUEUED, POSTING, POSTED = "accepted", "queued", "posting", "posted"
SHOWN, NOT_SHOWN, FAILED, PLANNED = "shown", "not_shown", "failed", "planned"
REFUSED, CANCELLED, SUPERSEDED, UNKNOWN, VOID = "refused", "cancelled", "superseded", "unknown", "void"
#: On its way: the same order again would be sent twice.
OPEN = (ACCEPTED, QUEUED, POSTING)
#: Holds what it costs until the stock has been read again.
SPENDS = (ACCEPTED, QUEUED, POSTING, POSTED, UNKNOWN, SHOWN)
#: Orders kept in memory (the file keeps all).
KEPT = 3000


def canonical(order: dict) -> str:
    """The same order has the same text."""
    return json.dumps({"name": str(order.get("name")), "arguments": order.get("arguments") or {}},
                      sort_keys=True, ensure_ascii=False, default=str)


class LedgerError(RuntimeError):
    """The ledger could not be written: the order must not go out."""


class Ledger:
    def __init__(self, run_dir: Path, clock: Callable[[], float] = time.time):
        self.path = Path(run_dir) / FILE
        self.clock = clock
        self.lock = threading.RLock()
        self.orders: dict[str, dict] = {}
        self._last = 0
        self._load()

    def _load(self) -> None:
        try:
            raw = self.path.read_bytes()
        except OSError:
            return
        for line in raw.splitlines():
            try:
                row = json.loads(line.decode("utf-8"))
                ident = str(row["id"])
            except (ValueError, KeyError, TypeError):
                continue                        # the torn last line of a crash
            self._fold(ident, row)
            if ident[1:].isdigit():
                self._last = max(self._last, int(ident[1:]))
        if raw and not raw.endswith(b"\n"):
            try:
                with self.path.open("ab") as handle:
                    handle.write(b"\n")         # the next row starts on its own line
            except OSError:
                pass

    def _fold(self, ident: str, row: dict) -> dict:
        known = self.orders.get(ident)
        if known is None:
            known = self.orders[ident] = {"id": ident}
            while len(self.orders) > KEPT:
                self.orders.pop(next(iter(self.orders)))
        known.update({k: v for k, v in row.items() if k != "id"})
        return known

    def write(self, ident: str, **fields) -> dict:
        """One change, on disk before it counts."""
        row = {"id": ident, "ts": round(self.clock(), 3), **fields}
        with self.lock:
            try:
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as exc:
                raise LedgerError(f"the order ledger cannot be written: {exc}") from exc
            return self._fold(ident, row)

    def new(self, **fields) -> dict:
        with self.lock:
            row = self.write(f"o{self._last + 1}", **fields)
            self._last += 1
            return row

    def get(self, ident: str) -> dict | None:
        return self.orders.get(ident)

    def rows(self, *states: str, timeline: int | None = None) -> list[dict]:
        with self.lock:
            return [r for r in self.orders.values() if (not states or r.get("state") in states)
                    and (timeline is None or r.get("timeline") == timeline)]

    def by_item(self, item: str | None) -> dict | None:
        """The order behind a live queue item."""
        if not item:
            return None
        with self.lock:
            return next((r for r in reversed(self.orders.values()) if item in (r.get("items") or ())), None)

    def story(self, ident: str) -> list[dict]:
        """Every line about one order, as written."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("id") == ident:
                out.append(row)
        return out
