"""The real live_front.LiveFrontReader, fed through a game.log the test writes in the mod's own
line format, for the tier and cache tests. Replaces the stand-in the tier builder used before
live_front.py landed: what these tests see now goes through the real parser."""

from __future__ import annotations

import threading
from pathlib import Path

from hoi4_harness.live_front import (  # noqa: F401 - re-exported for the tests
    EnemyLine,
    FrontState,
    KeyNumbers,
    LiveFront,
    LiveFrontReader,
)

#: KeyNumbers field -> the state line's field name (llm_bridge_telemetry.txt).
STATE_FIELDS = {
    "pp": "pp", "stab": "stab", "ws": "ws", "civ": "civ", "mil": "mil", "avail_civ": "avail_civ",
    "manpower_k": "mp_k", "fuel_k": "fuel_k", "max_fuel_k": "max_fuel_k", "convoys": "convoys",
    "convoy_threat": "cthreat", "casualties_k": "cas_k", "command_power": "cp",
    "controlled_states": "cstates", "occupied_states": "ostates",
}


def _prefix(date: str) -> str:
    year, month, day = (int(part) for part in date.split("-"))
    return f"[12:00:00][{year}.{month}.{day}.12]: "


def _num(value) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


class FedReader(LiveFrontReader):
    """LiveFrontReader plus ``add`` / ``tick``, which append real-format lines to its log, a
    record of the seeds it was given, and an optional ``delay`` before each poll, which
    ``release`` cuts short (a test ends its poll thread with it, #604)."""

    def __init__(self, log_path: Path, tag: str) -> None:
        super().__init__(log_path, tag)
        self.seeds: list[tuple] = []
        self.delay = 0.0
        self._released = threading.Event()

    def seed(self, controllers, owners, date) -> None:
        self.seeds.append((dict(controllers), dict(owners), date))
        super().seed(controllers, owners, date)

    def poll(self) -> LiveFront:
        if self.delay:
            self._released.wait(self.delay)
        return super().poll()

    def release(self) -> None:
        """End a delayed poll now, and every one after it."""
        self._released.set()

    def write(self, date: str, *bodies: str) -> None:
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            for body in bodies:
                handle.write(_prefix(date) + "LLMB|v5|" + body + "\n")

    def add(self, date: str, state: int, to: str, frm: str, owner: str | None = None) -> None:
        """One control flip, as on_state_control_changed logs it."""
        self.write(date, f"ctl|state={state}|to={to}|from={frm}|owner={owner or frm}")

    def tick(self, date: str, numbers: KeyNumbers | None = None, enemies=(), front=()) -> None:
        """One telemetry tick of this reader's country: state (or a bare army line), wars, front."""
        tag = self.tag
        lines = []
        if numbers is not None:
            fields = "".join(f"|{name}={_num(getattr(numbers, key))}"
                             for key, name in STATE_FIELDS.items() if getattr(numbers, key) is not None)
            lines.append(f"state|tag={tag}{fields}")
            if numbers.divisions is not None:
                lines.append(f"army|tag={tag}|divisions={numbers.divisions}")
        else:
            lines.append(f"army|tag={tag}")
        for enemy in enemies:
            parts = [f"war|tag={tag}|enemy={enemy.tag}", f"border={1 if enemy.border else 0}"]
            if enemy.divs is not None:
                parts.append(f"divs={enemy.divs}")
            if enemy.surr is not None:
                parts.append(f"surr={_num(enemy.surr)}")
            lines.append("|".join(parts))
        for f in front:
            parts = [f"div|tag={tag}|state={f.state}|ctl={f.controller}"]
            if f.owner:
                parts.append(f"owner={f.owner}")
            if f.core is not None:
                parts.append(f"core={int(f.core)}")
            if f.contested is not None:
                parts.append(f"cont={int(f.contested)}")
            parts.append(f"own={f.own}|own_weak={f.own_weak}|foe={f.foe}|foe_weak={f.foe_weak}")
            lines.append("|".join(parts))
        if front:
            lines.append(f"divend|tag={tag}|n={len(front)}")
        self.write(date, *lines)
