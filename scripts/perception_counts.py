"""Count the rows of docs/perception-coverage.md by section and status.

Usage: python scripts/perception_counts.py [path]
"""

from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "perception-coverage.md"
ROW = re.compile(r"^\| [A-G]\d+ \|")


def status(cell: str) -> str:
    for word in ("elsewhere", "covered", "gap"):
        if cell.startswith(word):
            return word
    return "partial"


def count(text: str) -> tuple[collections.Counter, dict[str, collections.Counter]]:
    total: collections.Counter = collections.Counter()
    by_section: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    for line in text.splitlines():
        if not ROW.match(line):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        sensed, reaches, st = cells[2], cells[3], status(cells[-1])
        for c in (total, by_section[cells[0][0]]):
            c["items"] += 1
            c[st] += 1
            c["sensed"] += sensed not in ("none", "elsewhere")
            c["reaches"] += reaches not in ("none", "elsewhere")
            c["push_or_wake"] += reaches in ("push", "wake")
    return total, by_section


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else DOC
    total, by_section = count(path.read_text(encoding="utf-8"))
    for key in sorted(by_section):
        print(key, dict(by_section[key]))
    print("all", dict(total))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
