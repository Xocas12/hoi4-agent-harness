"""#465: reference/cannot_do.md covers every row of docs/roadmap.md's "Not possible faithfully"
table, and lists none of the diplomacy steers that now have a route (#431)."""

import re
from pathlib import Path

from hoi4_harness import diplo_live, tools

ROADMAP = Path(__file__).resolve().parents[1] / "docs" / "roadmap.md"


def _roadmap_rows() -> list[str]:
    text = ROADMAP.read_text(encoding="utf-8")
    section = text.split("## Not possible faithfully", 1)[1].split("\n## ", 1)[0]
    rows = []
    for line in section.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or cells[0] in ("Action", "") or set(cells[0]) <= {"-"}:
            continue
        rows.append(cells[0])
    return rows


def test_465_every_roadmap_row_is_on_the_page_with_a_reason():
    rows = _roadmap_rows()
    assert len(rows) >= 13
    assert set(rows) == {action for action, _ in tools.NOT_FAITHFUL}
    text = tools.cannot_do_text()
    for action in rows:
        line = next((ln for ln in text.splitlines() if ln.startswith(f"- {action}: ")), None)
        assert line is not None, f"roadmap row missing from cannot_do.md: {action!r}"
        assert len(line) - len(f"- {action}: ") >= 15, f"no reason given for {action!r}"


#: The plain words of each STEER_ACTIONS kind, as the page would put them if it listed one.
_STEER_WORDS = ("attache", "attaché", "licence", "license request", "licensed production",
                "expeditionary", "non-aggression", "military access", "autonomy",
                "state control", "foreign manpower", "join faction", "invite them",
                "improve relation")


def test_465_no_steerable_kind_is_listed_as_impossible():
    text = tools.cannot_do_text().lower()
    for action in diplo_live.STEER_ACTIONS:
        assert action not in text, action
        assert action.replace("_", " ") not in text, action
    for word in _STEER_WORDS:
        assert not re.search(re.escape(word), text), word
