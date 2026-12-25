"""Calibrate live sight's memory route against a save (#574, docs/live-sight.md, rehearsal 10).

    python scripts/memcal.py --pid <game pid> --save <save written at this paused moment> --write

Read-only: the process is opened with PROCESS_VM_READ | PROCESS_QUERY_INFORMATION and nothing
else, the game gets no input and need not be in front. The game must be PAUSED and the save must
be of this same paused moment (written after the pause, before anything runs again).

What it does: finds the game's image, the game state root and the engine objects (one pass over
the game's memory: about 20 s idle, minutes on a loaded PC), pairs them with the save's records,
checks every field offset of ``src/hoi4_harness/data/mem_offsets.json`` against the save's value
on every object, searches for the ones not derived, and prints the outcome per field. With
``--write`` the table is updated (``--out`` writes a copy instead): only then does
``look view=now`` read those fields from memory. A second round at another paused moment (run it
again, same table) narrows what the first left as candidates.

    --census         only count the objects of each class (no save needed)
    --views GER      print what the look would read from memory for GER (confirmed fields only)
    --rebase         the game was updated: move the table to this executable first
    --units GER,SOV  also check division supply for these countries (their units blocks are large)
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import cmdmap, memcal, memsight  # noqa: E402
from hoi4_harness.memchannel import WinProcess  # noqa: E402


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--save", type=Path, default=None, help="a text save of this paused moment")
    p.add_argument("--exe", type=Path, default=None, help="default: the process's own image path")
    p.add_argument("--table", type=Path, default=None, help=f"default: {memsight.DATA}")
    p.add_argument("--out", type=Path, default=None, help="write the table here instead of --table")
    p.add_argument("--write", action="store_true", help="save the outcome (default: dry run)")
    p.add_argument("--units", default="", help="tags whose divisions are checked too")
    p.add_argument("--census", action="store_true")
    p.add_argument("--rebase", action="store_true")
    p.add_argument("--no-pause-check", action="store_true")
    p.add_argument("--report", type=Path, default=None, help="the outcome as JSON")
    p.add_argument("--views", default="", metavar="TAG",
                   help="print what look view=now would read from memory for TAG with the table as "
                        "it is (confirmed fields only), and stop")
    a = p.parse_args(argv)
    today = datetime.date.today().isoformat()
    table = memsight.Table.load(a.table)
    proc = WinProcess.open(a.pid, read_only=True)
    try:
        exe = (a.exe or Path(proc.image)).read_bytes()
        stamp = cmdmap.read_image(exe).timestamp
        if stamp != table.timestamp:
            if not a.rebase:
                print(f"the table is for PE timestamp {table.timestamp}; this hoi4.exe has {stamp}. "
                      "Run again with --rebase to move the table to this build.")
                return 2
            for note in memcal.rebase(table, exe, today):
                print("rebase:", note)
        for problem in memcal.check_vtables(table, exe):
            print("table:", problem)
        if a.views:
            sight = memsight.MemSight(proc, table, threaded=False,
                                      playset=memsight.playset_key((table.doc["image"].get("tag_order")
                                                                    or {}).get("tags")))
            for key in memsight.VIEWS:
                print(f"{key}: {json.dumps(sight.view(key, a.views.upper()), default=str)}")
            print(f"state: {sight.status()}")
            return 0
        if a.census:
            base = memsight.find_base(memsight.ReadOnly(proc), table.timestamp)
            if base is None:
                print("no loaded image has the table's PE timestamp")
                return 2
            reader = memsight.Reader(memsight.ReadOnly(proc), table, base, strict=False)
            started = time.time()
            found = memsight.scan_instances(reader.mem, memcal.scan_targets(reader))
            print(f"image at {base:#x}; scan took {time.time() - started:.1f} s")
            root = reader.root()
            print(f"game state root: {'not a game state object' if root is None else hex(root)}")
            for cls, addrs in sorted(found.items()):
                print(f"{cls:<16} {len(addrs)}")
            return 0
        if a.save is None:
            print("--save is needed (or --census)")
            return 2
        age = time.time() - a.save.stat().st_mtime
        print(f"save {a.save.name}: written {age:.0f} s ago" + (
            "  (WARNING: older than 10 minutes: is it of this paused moment?)" if age > 600 else ""))
        text = a.save.read_text(encoding="utf-8", errors="replace")
        if not text.startswith("HOI4txt"):
            print("the save is not a text save (binary or ironman): nothing to check against")
            return 2
        started = time.time()
        try:
            units = tuple(t.strip().upper() for t in a.units.split(",") if t.strip())
            report = memcal.run_round(
                proc, table, text, unit_tags=units, today=today, log=print,
                wait=None if a.no_pause_check else (lambda: time.sleep(1.5)))
        except memcal.CalibrationError as exc:
            print(f"not run: {exc}")
            return 2
        print(f"round took {time.time() - started:.1f} s")
        for line in report.lines():
            print(line)
        print(f"confirmed this round or before: {len(report.confirmed())} of {len(report.rows)} rows")
        if a.report:
            a.report.write_text(json.dumps({"date": today, "pid": a.pid, "save": str(a.save),
                                            "rows": [vars(r) for r in report.rows],
                                            "notes": report.notes}, indent=1) + "\n", encoding="utf-8")
        if a.write or a.out:
            print("table written:", table.save(a.out))
        else:
            print("dry run: nothing written (use --write)")
    finally:
        proc.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
