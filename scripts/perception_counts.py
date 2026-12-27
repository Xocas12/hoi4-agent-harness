"""Count the rows of docs/perception-coverage.md by section and status.

Usage: python scripts/perception_counts.py [path] [--write]

``--write`` rewrites the doc's Counts table and its "Sensed at all" line from the rows, which
tests/test_857_perception_coverage.py checks.
"""

from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "perception-coverage.md"
ROW = re.compile(r"^\| [A-G]\d+ \|")


def status(cell: str) -> str:
    for word in ("elsewhere", "covered", "gap", "not applicable"):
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


NAMES = {"A": "A Alert strip", "B": "B Notifications", "C": "C Top bar", "D": "D Map, own",
         "E": "E Foreign states", "F": "F Units, air, navy, logistics", "G": "G Screens"}


def table(total, by_section) -> list[str]:
    def row(name, c, bold=False):
        cells = [c["items"], c["covered"], c["partial"], c["gap"], c["elsewhere"], c["not applicable"]]
        if bold:
            return f"| **{name}** | " + " | ".join(f"**{v}**" for v in cells) + " |"
        return f"| {name} | " + " | ".join(str(v) for v in cells) + " |"

    out = ["| | Items | Covered | Partial | Gap | Elsewhere | Not applicable |",
           "|---|---|---|---|---|---|---|"]
    out += [row(NAMES[k], by_section[k]) for k in sorted(by_section)]
    out.append(row("All", total, bold=True))
    return out


def write(path: Path, text: str, total, by_section) -> None:
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("| | Items | Covered |"))
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    lines[start:end] = table(total, by_section)
    for i, line in enumerate(lines):
        if line.startswith("Sensed at all: "):
            lines[i] = (f"Sensed at all: {total['sensed']} of {total['items']}. Reaching the model at all: "
                        f"{total['reaches']}. Pushed or waking: {total['push_or_wake']}.")
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a != "--write"]
    path = Path(args[0]) if args else DOC
    text = path.read_text(encoding="utf-8")
    total, by_section = count(text)
    for key in sorted(by_section):
        print(key, dict(by_section[key]))
    print("all", dict(total))
    if "--write" in argv:
        write(path, text, total, by_section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
