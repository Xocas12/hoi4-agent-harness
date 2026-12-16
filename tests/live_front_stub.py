"""A stand-in for builder 1's live_front module, with the interface's names and signatures, for
the tier and cache tests until the real module lands (the integrator swaps the import)."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

SCHEMA = 5


@dataclass(frozen=True)
class KeyNumbers:
    date: str
    tag: str
    pp: float | None = None
    stab: float | None = None
    ws: float | None = None
    civ: float | None = None
    mil: float | None = None
    avail_civ: float | None = None
    manpower_k: float | None = None
    fuel_k: float | None = None
    max_fuel_k: float | None = None
    convoys: float | None = None
    convoy_threat: float | None = None
    casualties_k: float | None = None
    command_power: float | None = None
    divisions: int | None = None
    controlled_states: int | None = None
    occupied_states: int | None = None


@dataclass(frozen=True)
class EnemyLine:
    tag: str
    divs: int | None
    border: bool
    surr: float | None


@dataclass(frozen=True)
class FrontState:
    state: int
    controller: str
    owner: str | None
    core: bool | None
    contested: bool | None
    own: int
    own_weak: int
    foe: int
    foe_weak: int


@dataclass(frozen=True)
class ControlChange:
    seq: int
    date: str
    state: int
    to: str
    frm: str
    owner: str | None


@dataclass(frozen=True)
class StateControl:
    state: int
    controller: str
    owner: str | None
    source: str
    since: str | None


@dataclass(frozen=True)
class LiveFront:
    tag: str
    date: str | None
    numbers: KeyNumbers | None
    enemies: tuple[EnemyLine, ...]
    front: tuple[FrontState, ...]
    control: Mapping[int, StateControl]
    seed_date: str | None
    sweep_date: str | None
    seq: int
    history: tuple[ControlChange, ...] = field(default=(), repr=False)

    def changes_since(self, seq: int) -> list[ControlChange]:
        return [c for c in self.history if c.seq > seq][-5000:]


class LiveFrontReader:
    """Fed by the test (``add``), not by a log: the same surface as the real reader."""

    def __init__(self, log_path: Path, tag: str) -> None:
        self.path, self.tag = Path(log_path), tag.upper()
        self.lock = threading.Lock()
        self.control: dict[int, StateControl] = {}
        self.history: list[ControlChange] = []
        self.seed_date: str | None = None
        self.date: str | None = None
        self.numbers: KeyNumbers | None = None
        self.enemies: tuple[EnemyLine, ...] = ()
        self.front: tuple[FrontState, ...] = ()
        self.seeds: list[tuple] = []
        self.polls = 0
        self.delay = 0.0
        self._last: LiveFront | None = None

    def seed(self, controllers, owners, date) -> None:
        with self.lock:
            self.seeds.append((dict(controllers), dict(owners), date))
            self.seed_date = date
            self.control = {s: StateControl(s, c, owners.get(s), "save", None)
                            for s, c in controllers.items()}
            for c in self.history:
                if date is None or c.date > date:
                    self.control[c.state] = StateControl(c.state, c.to, c.owner, "live", c.date)

    def add(self, date: str, state: int, to: str, frm: str, owner: str | None = None) -> None:
        with self.lock:
            seq = (self.history[-1].seq if self.history else 0) + 1
            self.history.append(ControlChange(seq, date, state, to, frm, owner))
            self.control[state] = StateControl(state, to, owner, "live", date)
            self.date = max(self.date or date, date)

    def poll(self) -> LiveFront:
        import time

        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            self.polls += 1
            self._last = LiveFront(
                self.tag, self.date, self.numbers, self.enemies, self.front,
                MappingProxyType(dict(self.control)), self.seed_date, None,
                self.history[-1].seq if self.history else 0, tuple(self.history))
            return self._last

    def snapshot(self) -> LiveFront:
        if self._last is None:
            return LiveFront(self.tag, None, None, (), (), MappingProxyType({}), None, None, 0)
        return self._last
