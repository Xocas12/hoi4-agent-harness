"""Build the shipped event history seed (#915) from game.log files of earlier runs.

    python scripts/event_history_seed.py LOG [LOG ...] [--out PATH] [--exclude LOG ...]

Each ``LLMB|v5|event|id=<id>|opt=<n>|tag=<TAG>`` line is a firing the game's AI or the LLM
answered for a harness country. The seed counts, per country and event id, the logs it fired in
(not its firings: an event a run fired forty times is no likelier in the next run than one it
fired twice). Single-option events are kept: the desk leaves them out itself when it ranks.

The desk adds the seed to the machine's own ``event_history.json``, so a first run on a new
machine already asks first about the events earlier games saw.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "src" / "hoi4_harness" / "data" / "event_history_seed.json"
_TAKEN = re.compile(r"LLMB\|v\d+\|event\|id=(?P<id>[^|]+)\|opt=\d+\|tag=(?P<tag>[A-Z0-9]{3})")


def seed(logs) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for log in logs:
        seen: set[tuple[str, str]] = set()
        try:
            text = Path(log).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            print(f"skipped {log}: {exc}", file=sys.stderr)
            continue
        for m in _TAKEN.finditer(text):
            seen.add((m["tag"], m["id"]))
        for tag, ident in seen:
            out.setdefault(tag, {})
            out[tag][ident] = out[tag].get(ident, 0) + 1
    return {tag: dict(sorted(ids.items())) for tag, ids in sorted(out.items())}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("logs", nargs="+", type=Path)
    ap.add_argument("--exclude", nargs="*", type=Path, default=[],
                    help="logs to leave out (a held-out run to measure against)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args(argv)
    skip = {p.resolve() for p in args.exclude}
    logs = [p for p in args.logs if p.resolve() not in skip]
    got = seed(logs)
    args.out.write_text(json.dumps(got, indent=1) + "\n", encoding="utf-8")
    print(f"{args.out}: {len(logs)} logs, " + ", ".join(f"{t} {len(v)}" for t, v in got.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
