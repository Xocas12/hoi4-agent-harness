"""The same-hour save probe for refused marches (#833, for #805).

The game's own check refuses about a third of the controller's ``CMoveCommand`` marches live. The
refusal follows the division and persists, yet the same marches are taken from the save the run
started on, so what refuses them is state that changes during play. The saves the controller
reads are hours to days older than a refusal, so they cannot say what it was.

When ``HOI4_PROBE_805`` names a folder (a rig run), a refused march asks the game for an autosave
over the command channel (``CAutosave``: about 2 s in the rig, the game is not paused) and keeps a
copy beside a JSON sidecar naming the refused division and the divisions whose orders the game
took in the same pass. :func:`compare` reads a copy afterwards: for refused and taken divisions,
every field of the division block, the army and plan types it is scheduled in, and whether it is
a side of a land battle. Nothing of the save's header is read or printed.

Off by default. At most ``PROBE_MAX`` copies a run, ``PROBE_GAP_HOURS`` game hours apart.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

ENV = "HOI4_PROBE_805"
#: Copies a run, and game hours between two.
PROBE_MAX = 4
PROBE_GAP_HOURS = 24
#: How long to wait for the asked save to land on disk.
PROBE_WAIT_S = 10.0


def _newest(saves: Path) -> tuple[Path | None, float]:
    best, when = None, 0.0
    for path in saves.glob("*.hoi4"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime > when:
            best, when = path, mtime
    return best, when


class Probe:
    """``refused(hour, division, province, taken)`` after a refused march: asks for a save, copies
    it into ``out``, returns a row for the decision log (None when nothing was asked)."""

    def __init__(self, saves: Path, out: Path, ask: Callable[[], object], *,
                 max_copies: int = PROBE_MAX, gap_hours: int = PROBE_GAP_HOURS,
                 wait_s: float = PROBE_WAIT_S, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        self.saves, self.out, self.ask = Path(saves), Path(out), ask
        self.max_copies, self.gap_hours, self.wait_s = max_copies, gap_hours, wait_s
        self.sleep, self.clock = sleep, clock
        self.copies = 0
        self.last_hour: int | None = None

    @classmethod
    def from_env(cls, saves, ask, environ=None) -> Probe | None:
        folder = (environ if environ is not None else os.environ).get(ENV, "").strip()
        if not folder or saves is None or ask is None:
            return None
        return cls(Path(saves), Path(folder), ask)

    def due(self, hour: int) -> bool:
        if self.copies >= self.max_copies:
            return False
        return self.last_hour is None or hour - self.last_hour >= self.gap_hours

    def refused(self, hour: int, division: str, province: int, taken: list[dict]) -> dict | None:
        if not self.due(hour):
            return None
        self.last_hour = hour
        _, before = _newest(self.saves)
        try:
            self.ask()
        except Exception as exc:  # noqa: BLE001 - the probe never stops the controller
            return {"probe": "not asked", "why": f"{type(exc).__name__}: {exc}"}
        end = self.clock() + self.wait_s
        while True:
            path, when = _newest(self.saves)
            if path is not None and when > before:
                break
            if self.clock() >= end:
                return {"probe": "no save", "why": f"no newer save within {self.wait_s:g}s"}
            self.sleep(0.25)
        self.sleep(1.0)                          # let the writer finish the file
        self.out.mkdir(parents=True, exist_ok=True)
        stem = f"refusal-{hour}-{division.replace(':', '_')}"
        from ..shared_read import copy_shared

        copy_shared(path, self.out / f"{stem}.hoi4")     # the game may write its next one now (#1554)
        side = {"hour": hour, "division": division, "province": province, "taken": taken,
                "save": path.name}
        (self.out / f"{stem}.json").write_text(json.dumps(side, indent=1), encoding="utf-8")
        self.copies += 1
        return {"probe": "copied", "file": f"{stem}.hoi4", "copies": self.copies}


# --- reading a copy -------------------------------------------------------------------------------

_DIV = re.compile(rb"\n(\t+)division=\{\r?\n")
_ID = re.compile(rb"\bid=\{\s*id=(\d+)\s+type=(\d+)\s*\}")
_FIELD = re.compile(rb"^\t*([a-z_]+)=", re.M)


def _block(data: bytes, start: int, depth: int) -> bytes:
    end = re.compile(rb"\n" + b"\t" * depth + rb"\}(?:\r?\n|$)").search(data, start)
    return data[start:end.start() if end else len(data)]


def division_blocks(data: bytes, tag: str) -> dict[str, bytes]:
    """``"<id>:<type>" -> block`` of ``tag``'s divisions (the country's ``units`` block)."""
    countries = data.find(b"\ncountries={")
    me = data.find(b"\n\t" + tag.upper().encode("ascii") + b"={", countries)
    if countries < 0 or me < 0:
        return {}
    units = data.find(b"\n\t\tunits={", me)
    if units < 0:
        return {}
    body = _block(data, units + 1, 2)
    out = {}
    for m in _DIV.finditer(body):
        block = _block(body, m.end(), len(m.group(1)))
        ident = _ID.search(block)
        if ident:
            out[f"{int(ident.group(1))}:{int(ident.group(2))}"] = block
    return out


def fields_of(block: bytes) -> set[str]:
    """The top-level field names of a division block (one tab deeper than ``division=``)."""
    lines = block.split(b"\n")
    # the first line is a field of the block (``id=``); a wrapped list of numbers starts at column 0
    first = next((ln for ln in lines if ln.strip()), b"")
    depth = len(first) - len(first.lstrip(b"\t"))
    return {m.group(1).decode() for ln in lines
            if len(ln) - len(ln.lstrip(b"\t")) == depth and (m := _FIELD.match(ln))}


def scalars_of(block: bytes) -> dict[str, str]:
    """The top-level ``name=value`` fields of a division block whose value is one short token
    (``move_priority=front_order``, ``out_of_supply_days=3``); blocks and long values are left out."""
    lines = block.split(b"\n")
    first = next((ln for ln in lines if ln.strip()), b"")
    depth = len(first) - len(first.lstrip(b"\t"))
    out = {}
    for ln in lines:
        if len(ln) - len(ln.lstrip(b"\t")) != depth:
            continue
        m = re.match(rb"^\t*([a-z_]+)=([^{\s][^\r\n]{0,39})\r?$", ln)
        if m and m.group(1).decode() not in out:
            out[m.group(1).decode()] = m.group(2).decode("utf-8", "replace").strip('"')
    return out


def armies(data: bytes, tag: str) -> dict[str, tuple[str, list[int]]]:
    """``division -> (army name, plan types it is scheduled in)`` from ``tag``'s theatres."""
    countries = data.find(b"\ncountries={")
    me = data.find(b"\n\t" + tag.upper().encode("ascii") + b"={", countries)
    th = data.find(b"\n\t\ttheatres={", me) if me >= 0 else -1
    if th < 0:
        return {}
    body = _block(data, th + 1, 2)
    out: dict[str, tuple[str, list[int]]] = {}
    for group in re.split(rb"\n\t+orders_group=\{\r?\n", body)[1:]:
        name = re.search(rb'name="([^"]*)"', group)
        army = name.group(1).decode("utf-8", "replace") if name else "?"
        for m in re.finditer(rb"member=\{\s*unit=\{\s*id=(\d+)\s+type=(\d+)", group):
            out.setdefault(f"{int(m.group(1))}:{int(m.group(2))}", (army, []))
        for plan in re.split(rb"order_instance=\{", group)[1:]:
            kind = re.search(rb"\btype=(\d+)", plan)
            for m in re.finditer(rb"scheduled_member=\{\s*id=(\d+)\s+type=(\d+)", plan):
                key = f"{int(m.group(1))}:{int(m.group(2))}"
                out.setdefault(key, (army, []))[1].append(int(kind.group(1)) if kind else -1)
    return out


def battle_sides(data: bytes) -> dict[str, str]:
    """``division -> "attacker" | "defender"`` for every land battle in the save's ``combat``."""
    start = data.find(b"\ncombat={")
    if start < 0:
        return {}
    body = _block(data, start + 1, 0)
    out = {}
    for battle in re.split(rb"\n\tland_combat=\{", body)[1:]:
        for side in ("attacker", "defender"):
            at = battle.find(side.encode() + b"={")
            if at < 0:
                continue
            part = _block(battle, at, 2)
            for m in re.finditer(rb"unit=\{\s*id=(\d+)\s+type=(\d+)", part):
                out[f"{int(m.group(1))}:{int(m.group(2))}"] = side
    return out


#: The scalar fields whose values the comparison reports (an order's source, supply, motion).
VALUES = ("move_priority", "out_of_supply_days", "movement_progress", "location", "previous",
          "retreat", "strategic_redeployment", "organisation", "strength", "army_current_supply_ratio",
          "last_combat_date")


def compare(save: Path, tag: str, refused: list[str], taken: list[str]) -> dict:
    """For a probe copy: per division its fields, army, plan types and battle side, and the
    field names that only refused (or only taken) divisions carry."""
    from ..shared_read import read_shared

    data = read_shared(Path(save))               # a save: never in the game's way (#1554)
    blocks, army, sides = division_blocks(data, tag), armies(data, tag), battle_sides(data)

    def one(key: str) -> dict:
        block = blocks.get(key)
        name, plans = army.get(key, (None, []))
        return {"division": key, "found": block is not None,
                "fields": sorted(fields_of(block)) if block else [],
                "values": {k: v for k, v in (scalars_of(block) if block else {}).items()
                           if k in VALUES},
                "army": name, "plans": sorted(plans), "battle": sides.get(key)}

    rows = {"refused": [one(k) for k in refused], "taken": [one(k) for k in taken]}
    count = {side: Counter(f for r in rows[side] for f in r["fields"]) for side in rows}
    n = {side: max(1, len(rows[side])) for side in rows}
    rows["fields_only_refused"] = sorted(f for f in count["refused"] if f not in count["taken"])
    rows["fields_only_taken"] = sorted(f for f in count["taken"] if f not in count["refused"])
    rows["move_priority"] = {side: dict(Counter(r["values"].get("move_priority") for r in rows[side]))
                             for side in ("refused", "taken")}
    rows["share"] = {f: (round(count["refused"][f] / n["refused"], 2),
                         round(count["taken"][f] / n["taken"], 2))
                     for f in sorted(set(count["refused"]) | set(count["taken"]))}
    return rows


def main(argv: list[str] | None = None) -> int:
    """``python -m hoi4_harness.micro.probe805 <folder> [TAG]``: the comparison of every copy in
    the folder, one JSON object a copy, from its sidecar's refused and taken divisions."""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: python -m hoi4_harness.micro.probe805 <folder> [TAG]")
        return 2
    folder, tag = Path(args[0]), (args[1] if len(args) > 1 else "GER")
    for side in sorted(folder.glob("refusal-*.json")):
        meta = json.loads(side.read_text(encoding="utf-8"))
        got = compare(side.with_suffix(".hoi4"), tag, [meta["division"]],
                      [t["division"] for t in meta.get("taken", [])])
        print(json.dumps({"copy": side.stem, "hour": meta.get("hour"), **got}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
