"""Readers for the log lines Track 5's mod side adds: ``intelb`` (intel bands) and ``mb``
(the live mailbox). The ``pc`` line is read by mapmodes.parse_pc_lines.

``LLMB|v5|intelb|tag=GER|of=SOV|civ=3|army=2|navy=1|air=0``: what GER's intelligence knows of
SOV, as a band per kind. Band b is how many of ``INTELB_THRESHOLDS`` the level is above
(llm_bridge_telemetry.txt, ``intel_level_over``), so the level lies in
``(INTELB_THRESHOLDS[b-1], INTELB_THRESHOLDS[b]]``. Fog code must treat a band by its LOWER end
(:func:`floor`): showing more than the game would is the leak to avoid; the save's own ledger
(fog.ledger) is exact and wins whenever it is newer.

``LLMB|v5|mb|<kind>|tag=..|...`` with kind ``disc``, ``run``, ``b``, ``ack``, ``redisc``,
``timeout``: see modgen ``_mailbox`` and memchannel.py.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

#: The NIntel levels the bands split at (00_defines.lua NIntel: 0.05 is the lowest MIN, 0.1, 0.3,
#: 0.5, 0.7 and 0.8 the common MIN/MAX values, 0.9 the fake-division cut-off).
INTELB_THRESHOLDS = (0.05, 0.1, 0.3, 0.5, 0.7, 0.8, 0.9)
INTEL_KINDS = ("civ", "army", "navy", "air")
#: The save ledger's names for the same kinds (countries/<me>/intel/intel).
LEDGER_NAMES = {"civ": "civilian_intel", "army": "army_intel", "navy": "navy_intel",
                "air": "airforce_intel"}

_PREFIX = re.compile(r"^\[[^\]]*\]\[(?P<date>\d+\.\d+\.\d+)(?:\.(?P<hour>\d+))?\]")
_LINE = re.compile(r"LLMB\|v(?P<v>\d+)\|(?P<kind>[a-z_]+)\|(?P<rest>[^\r\n\"]*)")


def band_bounds(band: int) -> tuple[float, float]:
    """The intel level a band stands for: (exclusive low, inclusive high), 0..1."""
    if not 0 <= band <= len(INTELB_THRESHOLDS):
        raise ValueError(f"intel band {band} is outside 0..{len(INTELB_THRESHOLDS)}")
    low = 0.0 if band == 0 else INTELB_THRESHOLDS[band - 1]
    high = 1.0 if band == len(INTELB_THRESHOLDS) else INTELB_THRESHOLDS[band]
    return low, high


def band_of(level: float) -> int:
    """The band the mod logs for an intel level (0-1): how many thresholds it is above."""
    return sum(1 for t in INTELB_THRESHOLDS if level > t)


def floor(band: int) -> float:
    """The level a fog gate may assume for a band: its lower end (never more than the game)."""
    return band_bounds(band)[0]


@dataclass(frozen=True)
class IntelBand:
    tag: str
    of: str
    bands: dict[str, int]
    date: str | None = None

    def floors(self) -> dict[str, float]:
        """kind -> the level to gate by (the band's lower end), in the save ledger's names."""
        return {LEDGER_NAMES[k]: floor(b) for k, b in self.bands.items()}


def _date(line: str) -> tuple[str | None, int | None]:
    m = _PREFIX.match(line)
    if not m:
        return None, None
    return m.group("date"), int(m.group("hour")) if m.group("hour") else None


def _fields(rest: str) -> dict[str, str]:
    out = {}
    for part in rest.split("|"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def parse_intelb(line: str) -> IntelBand | None:
    m = _LINE.search(line)
    if not m or m.group("kind") != "intelb":
        return None
    fields = _fields(m.group("rest"))
    tag, of = fields.get("tag", "").upper(), fields.get("of", "").upper()
    if not (re.fullmatch(r"[A-Z0-9]{3}", tag) and re.fullmatch(r"[A-Z0-9]{3}", of)):
        return None
    bands = {}
    for kind in INTEL_KINDS:
        try:
            value = float(fields.get(kind, ""))
        except ValueError:
            return None          # an unexpanded token: the line says nothing
        if value != int(value) or not 0 <= value <= len(INTELB_THRESHOLDS):
            return None
        bands[kind] = int(value)
    return IntelBand(tag, of, bands, _date(line)[0])


def intelb_ledger(lines: Iterable[str], tag: str | None = None) -> dict[str, IntelBand]:
    """The newest band per target country (of ``tag``'s intelligence, when given)."""
    out: dict[str, IntelBand] = {}
    for line in lines:
        got = parse_intelb(line)
        if got is None or (tag and got.tag != tag.upper()):
            continue
        out[got.of] = got
    return out


# --- the mailbox lines --------------------------------------------------------------------------


@dataclass(frozen=True)
class MbLine:
    kind: str                    # disc, run, b, ack, redisc, timeout
    tag: str
    fields: dict[str, float] = field(default_factory=dict)
    date: str | None = None
    hour: int | None = None

    def get(self, key: str, default: float | None = None) -> float | None:
        return self.fields.get(key, default)

    def int(self, key: str, default: int = 0) -> int:
        value = self.fields.get(key)
        return default if value is None else int(round(value))


def parse_mb(line: str) -> MbLine | None:
    """``LLMB|v5|mb|<kind>|tag=..|k=..`` -> MbLine, numbers as floats; None for anything else."""
    m = _LINE.search(line)
    if not m or m.group("kind") != "mb":
        return None
    rest = m.group("rest")
    kind, _, tail = rest.partition("|")
    fields = _fields(tail)
    tag = fields.pop("tag", "").upper()
    if not kind or not re.fullmatch(r"[A-Z0-9]{3}", tag):
        return None
    numbers = {}
    for k, v in fields.items():
        try:
            numbers[k] = float(v)
        except ValueError:
            continue
    date, hour = _date(line)
    return MbLine(kind, tag, numbers, date, hour)
