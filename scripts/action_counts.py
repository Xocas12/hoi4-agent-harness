"""Count the rows of docs/action-coverage.md by area and grade.

Usage: python scripts/action_counts.py [path] [--write]

``--write`` rewrites the doc's Counts table and the "Of the exact rows" line from the rows, which
tests/test_1027_action_coverage.py checks.
"""

from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "action-coverage.md"
ROW = re.compile(r"^\| ((?:PR|AR|RD|[A-Z])\d+) \|")
HEADER = "| Area | Rows | Exact | Costlier | Steer | None | Excluded |"
GRADES = ("exact", "costlier", "steer", "none", "excluded")
EXACT_LINE = "Of the exact rows, "


def rows(text: str) -> list[tuple[str, str, list[str]]]:
    """(area, row id, cells) for every action row, in doc order."""
    out, area = [], ""
    for line in text.splitlines():
        if line.startswith("## "):
            area = line[3:].strip()
        m = ROW.match(line)
        if m:
            out.append((area, m.group(1), [c.strip() for c in line.strip().strip("|").split("|")]))
    return out


def count(text: str) -> tuple[collections.Counter, dict[str, collections.Counter]]:
    total: collections.Counter = collections.Counter()
    by_area: dict[str, collections.Counter] = {}
    for area, _rid, cells in rows(text):
        grade, proof = cells[3], cells[4]
        for c in (total, by_area.setdefault(area, collections.Counter())):
            c["rows"] += 1
            c[grade] += 1
            if grade == "exact":
                c["exact_" + proof] += 1
    return total, by_area


def table(total, by_area) -> list[str]:
    def row(name, c, bold=False):
        cells = [c["rows"]] + [c[g] for g in GRADES]
        if bold:
            return f"| **{name}** | " + " | ".join(f"**{v}**" for v in cells) + " |"
        return f"| {name} | " + " | ".join(str(v) for v in cells) + " |"

    out = [HEADER, "|---|---|---|---|---|---|---|"]
    out += [row(name, c) for name, c in by_area.items()]
    out.append(row("All", total, bold=True))
    return out


def exact_line(total, classes: str) -> str:
    return (f"{EXACT_LINE}{total['exact_live']} are proven live, {total['exact_static']} are static "
            f"(posted only as unproven) and {total['exact_offline']} are tested offline only. {classes}")


def write(path: Path, text: str, total, by_area) -> None:
    lines = text.split("\n")
    start = lines.index(HEADER)
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    lines[start:end] = table(total, by_area)
    for i, line in enumerate(lines):
        if line.startswith(EXACT_LINE):
            tail = line[line.index("Command classes:"):] if "Command classes:" in line else ""
            lines[i] = exact_line(total, tail).rstrip()
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if a != "--write"]
    path = Path(args[0]) if args else DOC
    text = path.read_text(encoding="utf-8")
    total, by_area = count(text)
    for line in table(total, by_area):
        print(line)
    print(exact_line(total, ""))
    if "--write" in argv:
        write(path, text, total, by_area)
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
