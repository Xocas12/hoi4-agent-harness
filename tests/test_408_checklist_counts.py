"""#408 (parity audit wave 0d): docs/player-surface-checklist.md carries the 12-24 re-grade
(covered / partial / missing per section), consistent with its own checkbox lines."""

from __future__ import annotations

import re
from pathlib import Path

DOC = Path(__file__).resolve().parent.parent / "docs" / "player-surface-checklist.md"
ROW = re.compile(r"^\| (\d+) [^|]+" + r"\| \**(\d+)\** " * 5 + r"\|$", re.M)
TOTAL = re.compile(r"^\| \*\*Total\*\* " + r"\| \*\*(\d+)\*\* " * 5 + r"\|$", re.M)


def checkboxes(text: str) -> dict[int, list[int]]:
    counts: dict[int, list[int]] = {}
    section = None
    for line in text.split("\n"):
        head = re.match(r"^## (\d+)\. ", line)
        if head:
            section = int(head.group(1))
            continue
        if line.startswith("## "):
            section = None
        box = re.match(r"^- \[([x ])\]", line)
        if box and section is not None:
            counts.setdefault(section, [0, 0])[0 if box.group(1) == "x" else 1] += 1
    return counts


def test_408_the_counts_table_is_the_1224_regrade_and_adds_up():
    text = DOC.read_text(encoding="utf-8")
    rows = [tuple(map(int, r)) for r in ROW.findall(text)]
    assert [r[0] for r in rows] == list(range(1, 31))
    boxes = checkboxes(text)
    for n, covered, partial, missing, old_x, old_open in rows:
        assert [old_x, old_open] == boxes[n], n                    # last columns: the checkboxes
        assert covered + partial + missing == old_x + old_open, n  # same items, re-graded
    total = tuple(map(int, TOTAL.search(text).groups()))
    assert total == (154, 59, 61, 110, 164)
    assert total == tuple(sum(r[i] for r in rows) for i in range(1, 6))
    assert rows[24][1:] == (1, 2, 1, 0, 4)                         # section 25: 4 lines since #395
    assert "110 / 163 of 273" in text                              # the 12-16 table, as it was


def test_408_the_doc_names_partial_the_strict_count_and_drops_stale_claims():
    text = DOC.read_text(encoding="utf-8")
    assert "**Partial**:" in text and "Re-graded 2026-12-24" in text
    assert "covered is about 145" in " ".join(text.split())
    counts = text.split("\n## Counts\n", 1)[1].split("## Build list", 1)[0]
    for kind in ("take_decision", "set_focus_path", "hire_advisor", "set_occupation_law",
                 "design_division_template", "steer_air", "add_production_line"):
        assert f"`{kind}`" in counts, kind
    assert "so the plan is written without any save view at all" not in text
    assert "#406" in text and "`make_plan` uses `ask`, not `ask_looking`" not in text
    assert "`OwnView` passes `{}` as intel" not in text
