"""#756: the wiki cross-check table is well formed: every claim row has a known verdict, the
repo lines are pinned to a SHA, and the wiki pages read are listed."""

from __future__ import annotations

import re
from pathlib import Path

DOC = Path(__file__).resolve().parents[1] / "docs" / "mechanics-sources.md"
VERDICTS = ("ok", "wrong", "outdated", "unverifiable")


def _claim_rows() -> list[list[str]]:
    text = DOC.read_text(encoding="utf-8")
    claims = text.split("## Claims", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in claims.splitlines():
        if line.startswith("| ") and not line.startswith("| Claim"):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
    return rows


def test_756_every_claim_row_has_five_cells_and_a_known_verdict():
    rows = _claim_rows()
    assert len(rows) > 50
    for row in rows:
        assert len(row) == 5, row
        assert row[4].startswith(VERDICTS), row


def test_756_repo_lines_are_pinned_and_the_pages_are_listed():
    text = DOC.read_text(encoding="utf-8")
    assert re.search(r"Repo lines are at `[0-9a-f]{7,}`", text)
    for heading in ("## Wiki against the 1.20 files", "## What could not be verified", "## Wiki pages read"):
        assert heading in text, heading


def test_756_every_wrong_claim_names_the_issue_that_fixed_it():
    for row in _claim_rows():
        if row[4].startswith("wrong"):
            assert re.search(r"fixed #\d+", row[4]), row
