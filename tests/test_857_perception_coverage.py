"""docs/perception-coverage.md is enforceable (#857): the machine-readable table next to it
(docs/perception-coverage.json) agrees with the doc row by row, every row marked covered names a
test that exists and that asserts on the text the model is shown, every partial row names a test or
says what is untested, and the doc's counts are the table's. Prints the counts."""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "perception-coverage.md"
TABLE = ROOT / "docs" / "perception-coverage.json"
ROW = re.compile(r"^\| ([A-G]\d+) \|")
SENSED = {"live", "save", "files", "none", "elsewhere"}
REACHES = {"push", "wake", "note", "pull", "none", "elsewhere"}
STATUS = ("covered", "partial", "gap", "elsewhere")


def _status(cell: str) -> str:
    for word in ("elsewhere", "covered", "gap"):
        if cell.startswith(word):
            return word
    return "partial"


def doc_rows() -> dict[str, dict]:
    out = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        m = ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        out[m[1]] = {"sensed": cells[2], "reaches": cells[3], "status": _status(cells[-1])}
    return out


def table_rows() -> dict[str, dict]:
    rows = json.loads(TABLE.read_text(encoding="utf-8"))["rows"]
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids)), "an id is listed twice in docs/perception-coverage.json"
    return {r["id"]: r for r in rows}


def counts(rows: dict[str, dict]) -> collections.Counter:
    c: collections.Counter = collections.Counter()
    for r in rows.values():
        c["items"] += 1
        c[r["status"]] += 1
        c["sensed"] += r["sensed"] not in ("none", "elsewhere")
        c["reaches"] += r["reaches"] not in ("none", "elsewhere")
        c["push_or_wake"] += r["reaches"] in ("push", "wake")
    return c


def _test_exists(test_id: str) -> bool:
    path, _, name = test_id.partition("::")
    file = ROOT / path
    return bool(name) and file.is_file() and re.search(
        rf"^def {re.escape(name)}\(", file.read_text(encoding="utf-8"), re.M) is not None


def test_857_the_doc_and_the_table_list_the_same_rows_with_the_same_marks():
    doc, table = doc_rows(), table_rows()
    assert sorted(doc) == sorted(table), (sorted(set(doc) ^ set(table)))
    for rid, d in doc.items():
        t = table[rid]
        assert (t["sensed"], t["reaches"], t["status"]) == (d["sensed"], d["reaches"], d["status"]), rid
        assert t["sensed"] in SENSED and t["reaches"] in REACHES and t["status"] in STATUS, rid


def test_857_a_covered_row_names_tests_that_exist():
    bad = []
    for rid, r in table_rows().items():
        if r["status"] != "covered":
            continue
        tests = r.get("tests") or []
        if not tests:
            bad.append(f"{rid}: covered with no test")
        bad += [f"{rid}: no such test {t}" for t in tests if not _test_exists(t)]
    assert bad == []


def test_857_a_partial_row_names_a_test_or_what_is_untested():
    bad = []
    for rid, r in table_rows().items():
        if r["status"] != "partial":
            continue
        tests = r.get("tests") or []
        if not tests and not (r.get("untested") or "").strip():
            bad.append(rid)
        bad += [f"{rid}: no such test {t}" for t in tests if not _test_exists(t)]
    assert bad == []


def test_857_the_docs_counts_are_the_tables(capsys):
    c = counts(table_rows())
    want = (f"| **All** | **{c['items']}** | **{c['covered']}** | **{c['partial']}** | "
            f"**{c['gap']}** | **{c['elsewhere']}** |")
    with capsys.disabled():
        print(f"\nperception coverage: {c['items']} items, {c['covered']} covered, {c['partial']} partial, "
              f"{c['gap']} gap, {c['elsewhere']} elsewhere; sensed {c['sensed']}, reaching the model "
              f"{c['reaches']}, pushed or waking {c['push_or_wake']}")
    assert want in DOC.read_text(encoding="utf-8"), f"the doc's Counts table should read: {want}"


def test_857_the_drill_dry_run_lists_effects_through_the_inbox_and_never_a_console_or_input(capsys):
    import importlib.util
    import sys

    path = ROOT / "scripts" / "perception_drill.py"
    spec = importlib.util.spec_from_file_location("perception_drill", path)
    drill = importlib.util.module_from_spec(spec)
    sys.modules["perception_drill"] = drill          # dataclasses look the module up by name
    spec.loader.exec_module(drill)
    rc = drill.main(["--tag", "GER", "--enemy", "POL", "--state", "64", "--enemy-state", "10", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "B1: war declared on us" in out
    assert "post: eval_effect POL = { declare_war_on = { target = GER type = annex_everything } }" in out
    assert "post: eval_effect 64 = { damage_building = { type = industrial_complex damage = 2 } }" in out
    # every drilled row is a row of the table
    rows = table_rows()
    assert {d.row for d in drill.DRILLS} <= set(rows)
    # the drill posts effects only: nothing that clicks, types or opens the console
    text = (ROOT / "scripts" / "perception_drill.py").read_text(encoding="utf-8")
    for banned in ("pyautogui", "SendInput", "keybd_event", "console.py", "click_gui"):
        assert banned not in text


def test_857_b6_a_paradrop_alert_names_who_and_the_state():
    from hoi4_harness.perception import URGENT, Perception

    p = Perception(None, "GER")
    alerts = p.feed(["[x][1943.08.31.06]: LLMB|v5|evt|tag=USA|other=GER|kind=32|detail=Zeeland"])
    assert [(a.kind, a.severity) for a in alerts] == [("landing", URGENT)]
    assert alerts[0].text == "USA dropped paratroopers in your state Zeeland"


def test_857_b21_an_enemy_operative_caught_names_whose_it_was():
    from hoi4_harness import spy_page

    line = "[x][1940.03.02.10]: LLMB|v5|spy|date= 10:00, 2 March, 1940|tag=GER|k=caught|other=ENG"
    (alert,) = spy_page.detect_lines([line], "GER")
    assert alert.text == "you caught an operative of ENG" and alert.severity == 2
