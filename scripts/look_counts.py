"""How a run's live looks went, per seat (#1624): the model's own looks and the looks made for a
turn before it starts.

    python scripts/look_counts.py <run folder | session folder | play-* folder> [--json]

Read from each seat's ``chat.out`` and ``timeline.jsonl``; nothing is written.

* model looks: the ``tool look: ok in <T> s`` lines (every view, the live one and the save's
  pages), how many took over 10 s and the worst; and the ``tool look: refused in <T> s`` lines,
  which are looks that were not answered (a page not ready within its bound, a wrong id).
* turns with looks: the timeline's ``looks`` rows (one per turn that looked before it started),
  how many told the model that something could not be looked at (``missed`` not empty), and how
  many were cut at the turn's cap (a reason that says so); the same by the turn's role (speak,
  chat) below the table.
* missed or cut lines: the log lines a run's grade counts,
  ``look.*(missed|unread|cap)|(missed|unread).*look``.

In the live run U1599A (four countries, 60 minutes) this was 637 model looks with 15 over 10 s
(worst 15.29 s) and 17 refused, 75 turns with looks of which 53 told of a miss and 47 were cut,
and 53 lines. By role: speak 25 turns, 21 told of a miss, 16 cut; chat 50, 32 and 31.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

OVER_S = 10.0
_TOOL = re.compile(r"tool look: (\w+) in (\d+(?:\.\d+)?) s")
_LINE = re.compile(r"look.*(missed|unread|cap)|(missed|unread).*look", re.I)
_CUT = "capped at"
_TURNS = ("turns_with_looks", "told_of_a_miss", "cut_at_the_cap")


def seats(folder: Path) -> list[Path]:
    """The seat folders under ``folder``: those with a ``chat.out`` or a ``timeline.jsonl``."""
    folder = Path(folder)
    for root in (folder, *sorted(folder.glob("play-*")), *sorted(folder.glob("session/play-*"))):
        if not root.is_dir():
            continue
        found = sorted(p for p in root.iterdir() if p.is_dir()
                       and ((p / "chat.out").exists() or (p / "timeline.jsonl").exists()))
        if found:
            return found
    return []


def _lines(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8", errors="replace") as handle:
        yield from handle


def count(seat: Path) -> dict:
    """One seat's counts."""
    out = {"seat": seat.name.upper(), "model_looks": 0, "over_10s": 0, "worst_s": 0.0, "refused": 0,
           "turns_with_looks": 0, "told_of_a_miss": 0, "cut_at_the_cap": 0, "lines": 0,
           "by_role": {}}
    for line in _lines(seat / "chat.out"):
        if _LINE.search(line):
            out["lines"] += 1
        took = _TOOL.search(line)
        if took and took.group(1) == "ok":
            seconds = float(took.group(2))
            out["model_looks"] += 1
            out["over_10s"] += seconds > OVER_S
            out["worst_s"] = max(out["worst_s"], seconds)
        elif took:
            out["refused"] += 1
    for line in _lines(seat / "timeline.jsonl"):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or row.get("kind") != "looks":
            continue
        missed = [str(m) for m in row.get("missed") or ()]
        role = out["by_role"].setdefault(str(row.get("role") or "?"), dict.fromkeys(_TURNS, 0))
        for counts in (out, role):
            counts["turns_with_looks"] += 1
            counts["told_of_a_miss"] += bool(missed)
            counts["cut_at_the_cap"] += any(_CUT in m for m in missed)
    return out


def total(rows: list[dict]) -> dict:
    out = {"seat": "all"}
    for key in ("model_looks", "over_10s", "refused", "turns_with_looks", "told_of_a_miss",
                "cut_at_the_cap", "lines"):
        out[key] = sum(row[key] for row in rows)
    out["worst_s"] = max((row["worst_s"] for row in rows), default=0.0)
    out["by_role"] = {}
    for row in rows:
        for name, counts in row["by_role"].items():
            role = out["by_role"].setdefault(name, dict.fromkeys(_TURNS, 0))
            for key in _TURNS:
                role[key] += counts[key]
    return out


def table(rows: list[dict]) -> str:
    head = ("seat", "model looks", "over 10 s", "worst s", "refused", "turns with looks",
            "told of a miss", "cut at the cap", "missed or cut lines")
    body = [(r["seat"], r["model_looks"], r["over_10s"], f"{r['worst_s']:.2f}", r["refused"],
             r["turns_with_looks"], r["told_of_a_miss"], r["cut_at_the_cap"], r["lines"]) for r in rows]
    widths = [max(len(str(x)) for x in col) for col in zip(head, *body, strict=True)]
    text = "\n".join("  ".join(str(x).ljust(w) for x, w in zip(row, widths, strict=True)).rstrip()
                     for row in (head, *body))
    for name, counts in sorted(rows[-1]["by_role"].items()):
        text += (f"\n{name} turns with looks: {counts['turns_with_looks']}, told of a miss "
                 f"{counts['told_of_a_miss']}, cut at the cap {counts['cut_at_the_cap']}")
    return text


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--json", action="store_true", help="the counts as JSON")
    args = parser.parse_args(argv)
    found = seats(args.folder)
    if not found:
        print(f"no seat folder (chat.out, timeline.jsonl) under {args.folder}", file=sys.stderr)
        return 2
    rows = [count(seat) for seat in found]
    rows.append(total(rows))
    print(json.dumps(rows, indent=1) if args.json else table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
