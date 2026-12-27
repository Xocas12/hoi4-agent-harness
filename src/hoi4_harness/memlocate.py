"""The mailbox locate in a process of its own (#423): ``python -m hoi4_harness.memlocate --pid N
--cache-dir DIR ...``, started by memchannel.Locator when it is ``isolated``.

The scan is about 24 s of Python CPU over 8 GB of the game's memory. Run in a thread of the
responder it shared the GIL with the save reader, the world tree and the fast path: rehearsal
8's two locates took 105 s and 436 s, and the first missed GER's beacon, while the standalone
CLI found both in 27 s. Here it has a GIL of its own. It opens the game read only, runs the
same :class:`memchannel.Locator` synchronously (normal priority: it is its own process), writes
what it found to the shared CellCache, and prints one JSON line for the parent:
``{"opened", "ran", "found", "cells", "rejected", "error", "reports", "notes"}``.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path


def _ints(text: str | None) -> list[int] | None:
    if not text:
        return None
    return [int(t) for t in text.split(",") if t.strip()]


def main(argv: Sequence[str] | None = None, opener=None) -> int:
    from .memchannel import Locator, WinProcess

    p = argparse.ArgumentParser(prog="python -m hoi4_harness.memlocate")
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--cache-dir", type=Path, required=True)
    p.add_argument("--floor", type=float, default=-1e300)
    p.add_argument("--slots", default="")
    p.add_argument("--near", type=int, default=None)
    p.add_argument("--asking", type=int, default=None)
    p.add_argument("--stop-for", default="")
    p.add_argument("--move-wait", type=float, default=6.0)
    p.add_argument("--lock-wait", type=float, default=900.0)   # memchannel.LOCK_WAIT_S
    p.add_argument("--slot-tags", default="",
                   help="the parent's mailbox slot table, comma separated (#1096)")
    args = p.parse_args(argv)
    if args.slot_tags:
        from . import modgen

        modgen.use_slot_tags([t for t in args.slot_tags.split(",") if t.strip()])
    out: dict = {"opened": False, "ran": False, "found": [], "rejected": {}, "error": None,
                 "reports": []}
    try:
        mem = (opener or (lambda pid: WinProcess.open(pid, read_only=True)))(args.pid)
    except Exception as exc:  # noqa: BLE001 - the parent falls back to its own thread
        out["error"] = f"could not open the game: {type(exc).__name__}: {exc}"
        print(json.dumps(out))
        return 2
    out["opened"] = True
    notes: list[dict] = []
    loc = Locator(mem, cache_dir=args.cache_dir, threaded=False, isolated=False,
                  lock_wait_s=args.lock_wait, move_wait_s=args.move_wait,
                  note=lambda kind, **fields: notes.append({"kind": kind, **fields}))
    loc._run_here(_ints(args.slots), args.near, args.floor, args.asking, _ints(args.stop_for))
    out["ran"] = bool(loc.locates)
    out["found"] = sorted(loc.found)
    # The cells themselves, not only the slots: the cache may not have been written (another
    # process held its lock past lock_wait_s, or had the file open), PR #483 review.
    out["cells"] = {str(s): c.to_json() for s, c in sorted(loc.found.items())}
    out["notes"] = [n for n in notes if n.get("kind") != "locate"]
    out["rejected"] = {str(s): why for s, (_t, why) in loc.rejected.items()}
    out["rejected_at"] = {str(s): a for s, a in loc.rejected_at.items()}
    out["error"] = loc.error
    out["reports"] = loc.reports
    print(json.dumps(out, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
