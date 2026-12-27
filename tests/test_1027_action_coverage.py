"""docs/action-coverage.md is enforceable (#1027): the machine-readable table next to it
(docs/action-coverage.json) agrees with the doc row by row, every one of hoi4.exe's command classes
is assigned exactly once, every row with a route names a test that exists and mentions the row's key,
every row with no route says why, and the doc's counts are the rows'. Prints the counts."""

from __future__ import annotations

import collections
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "action-coverage.md"
TABLE = ROOT / "docs" / "action-coverage.json"
ROW = re.compile(r"^\| ((?:PR|AR|RD|[A-Z])\d+) \|")
GRADES = {"exact", "costlier", "steer", "none", "excluded"}
PROOFS = {"live", "static", "offline", "none"}
KINDS = {"network", "lobby and session", "chat", "names and looks", "screen state, no game effect",
         "the game's AI's own bookkeeping"}


def _counts_script():
    spec = importlib.util.spec_from_file_location("action_counts", ROOT / "scripts" / "action_counts.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def doc_rows() -> dict[str, dict]:
    out = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert m[1] not in out, f"{m[1]} is listed twice in the doc"
        out[m[1]] = {"grade": cells[3], "proof": cells[4]}
    return out


def table() -> dict:
    return json.loads(TABLE.read_text(encoding="utf-8"))


def table_rows() -> dict[str, dict]:
    rows = table()["rows"]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "an id is listed twice in docs/action-coverage.json"
    return {r["id"]: r for r in rows}


def test_doc_and_table_agree_row_by_row():
    doc, tab = doc_rows(), table_rows()
    assert set(doc) == set(tab)
    for rid, r in tab.items():
        assert r["grade"] in GRADES, rid
        assert r["proof"] in PROOFS, rid
        assert doc[rid] == {"grade": r["grade"], "proof": r["proof"]}, rid


def test_every_command_class_is_assigned_exactly_once():
    t = table()
    classes, rows = t["classes"], table_rows()
    assert len(classes) == t["image"]["command_classes"] == 462
    listed = collections.Counter(c for r in rows.values() for c in r.get("classes", []))
    twice = [c for c, n in listed.items() if n > 1]
    assert not twice, f"classes in two rows: {twice}"
    for name, entry in classes.items():
        where = entry["row_or_kind"]
        if where in rows:
            assert name in rows[where].get("classes", []), (name, where)
        else:
            assert where in KINDS, (name, where)
    assert set(listed) == {c for c, e in classes.items() if e["row_or_kind"] in rows}


def test_rows_with_a_route_name_a_test_that_mentions_the_key():
    for rid, r in table_rows().items():
        if r["grade"] not in ("exact", "costlier", "steer"):
            continue
        assert r.get("tests"), f"{rid} is {r['grade']} but names no test"
        assert r.get("key"), f"{rid} has no key"
        for t in r["tests"]:
            path = ROOT / t
            assert path.is_file(), f"{rid}: {t} does not exist"
            assert r["key"] in path.read_text(encoding="utf-8"), f"{rid}: {t} never mentions {r['key']}"


def test_rows_with_no_route_say_why():
    for rid, r in table_rows().items():
        if r["grade"] in ("none", "excluded"):
            assert (r.get("note") or r.get("reason") or "").strip(), f"{rid} is {r['grade']} with no reason"


def test_static_rows_are_never_called_live():
    for rid, r in table_rows().items():
        if r["proof"] == "live":
            assert r["grade"] in ("exact", "costlier", "steer"), rid


def test_counts_table_is_the_rows_counts():
    mod = _counts_script()
    text = DOC.read_text(encoding="utf-8")
    total, by_area = mod.count(text)
    lines = text.splitlines()
    start = lines.index(mod.HEADER)
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    assert lines[start:end] == mod.table(total, by_area), "run python scripts/action_counts.py --write"
    exact = next(line for line in lines if line.startswith(mod.EXACT_LINE))
    assert exact.startswith(mod.exact_line(total, "").rstrip())
    grades = collections.Counter(r["grade"] for r in table_rows().values())
    assert all(total[g] == grades[g] for g in GRADES)
    print(dict(grades), "rows", total["rows"])
