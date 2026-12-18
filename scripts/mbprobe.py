"""Read-only probe of the llm_bridge mailbox cells in a running hoi4.exe (#324).

Opens the process with PROCESS_VM_READ | PROCESS_QUERY_INFORMATION only: it cannot write, and
it sends the game nothing. Run it before trusting ``--live-channel`` on a game (docs/live-channel.md,
"Live validation"):

    python scripts/mbprobe.py --pid <game pid> --names [--tag GER] [--slot 1] [--log game.log]

``--names`` (the default): the channel's own locate (varnodes.locate_mailboxes) over the game's
private read-write memory, timed, then for each found country every cell's name, its offset
from the beacon, its value, the scale and the window that found it; then ``--watch`` seconds of
re-reading the beacon and h (and, with ``--log``, the newest logged ``b=``) to show they move
together. Prints one JSON report at the end (``--out`` writes it too). Exit 0 when every wanted
slot was found and passed the self-check, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import modgen, varnodes  # noqa: E402
from hoi4_harness.memchannel import WinProcess  # noqa: E402


def newest_b(log: Path | None, tag: str) -> int | None:
    if log is None:
        return None
    try:
        with open(log, "rb") as fh:
            fh.seek(0, 2)
            fh.seek(max(0, fh.tell() - (256 << 10)))
            text = fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    hits = re.findall(rf"LLMB\|v5\|mb\|(?:b|disc|run)\|tag={tag}\|.*?b=(\d+)", text)
    return int(hits[-1]) if hits else None


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--names", action="store_true", help="locate by variable-name nodes (the default)")
    p.add_argument("--tag", default="", help="only this country (its slot from modgen.MB_SLOT_TAGS)")
    p.add_argument("--slot", type=int, default=0, help="only this slot (overrides --tag's)")
    p.add_argument("--log", type=Path, default=None, help="game.log, to compare the beacon with b=")
    p.add_argument("--watch", type=float, default=6.0, help="seconds to re-read beacon and h")
    p.add_argument("--out", type=Path, default=None)
    a = p.parse_args(argv)
    slot = a.slot or (modgen.mb_slot(a.tag) if a.tag else 0)
    wanted = [slot] if slot else None
    proc = WinProcess.open(a.pid, read_only=True)
    print(f"opened {proc.image} pid {a.pid} read-only")
    regions = proc.regions()
    print(f"{len(regions)} private read-write regions, {sum(s for _, s in regions) / 1e9:.2f} GB")
    started = time.perf_counter()
    report = varnodes.locate_mailboxes(proc, wanted, regions=regions)
    seconds = time.perf_counter() - started
    out: dict = {"pid": a.pid, "locate_s": round(seconds, 2), **report.summary(), "countries": {}}
    print(f"locate: {seconds:.1f} s, {report.stats.bytes_read / 1e9:.2f} GB read "
          f"({report.stats.bytes_read / 1e9 / max(seconds, 1e-9):.2f} GB/s), lost "
          f"{report.stats.bytes_lost / 1e6:.2f} MB, beacon nodes in range {report.beacons}, "
          f"passes {report.passes}")
    tags = {modgen.mb_slot(t): t for t in modgen.MB_SLOT_TAGS}
    for s, why in sorted(report.rejected.items()):
        print(f"slot {s} ({tags.get(s, '?')}): REJECTED: {why}")
    for s, cells in sorted(report.cells.items()):
        tag = tags.get(s, "?")
        ok, why, raws = varnodes.check_cells(proc, cells)
        beacon = cells.addrs[varnodes.BEACON]
        print(f"slot {s} ({tag}): scale {cells.scale}, self-check {'ok' if ok else 'FAILED: ' + why}")
        rows = {}
        for name in varnodes.CELL_NAMES:
            addr = cells.addrs[name]
            value = raws.get(name, 0) / cells.scale
            rows[name] = {"addr": hex(addr), "offset": addr - beacon, "value": value,
                          "window": cells.windows.get(name)}
            print(f"   {name:16s} {addr:#x} {addr - beacon:+9d}  {value:>12g}  {cells.windows.get(name)}")
        track = []
        end = time.perf_counter() + a.watch
        while time.perf_counter() < end:
            b = varnodes.guard(proc, beacon, varnodes.BEACON)
            h = varnodes.guard(proc, cells.addrs[varnodes.H], varnodes.H)
            track.append({"t": round(time.perf_counter() - started, 2),
                          "beacon": None if b is None else b / cells.scale,
                          "h": None if h is None else h / cells.scale, "log_b": newest_b(a.log, tag)})
            time.sleep(0.5)
        moved = len({row["beacon"] for row in track}) > 1
        print(f"   beacon over {a.watch:g} s: {[row['beacon'] for row in track]} "
              f"(log b: {track[-1]['log_b'] if track else None}); moving: {moved}")
        out["countries"][tag] = {"slot": s, "scale": cells.scale, "self_check": ok, "why": why,
                                 "cells": rows, "track": track, "moving": moved}
    if a.out:
        a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "countries"}))
    proc.close()
    wanted_ok = all(s in report.cells for s in (wanted or report.cells)) and bool(report.cells)
    return 0 if wanted_ok and all(c["self_check"] for c in out["countries"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
