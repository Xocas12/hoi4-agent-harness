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
STATUS = ("covered", "partial", "gap", "elsewhere", "not applicable")


def _status(cell: str) -> str:
    for word in ("elsewhere", "covered", "gap", "not applicable"):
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
            f"**{c['gap']}** | **{c['elsewhere']}** | **{c['not applicable']}** |")
    with capsys.disabled():
        print(f"\nperception coverage: {c['items']} items, {c['covered']} covered, {c['partial']} partial, "
              f"{c['gap']} gap, {c['elsewhere']} elsewhere, {c['not applicable']} not applicable; "
              f"sensed {c['sensed']}, reaching the model "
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


def test_857_the_top_bar_alerts_name_the_numbers_a_human_reads_on_the_icon():
    """A17-A19, A25, A41, A58 (#848): the wake text carries the counts the tooltip shows, not only
    the alert's name."""
    from types import SimpleNamespace

    from hoi4_harness import topbar_alerts
    from hoi4_harness.responder import Responder

    head = "[12:00:00][1940.6.{d}.12]: LLMB|v5|state|date=x|tag=GER|pp=120|stab=72|ws=64|civ=40|mil=60|doc=10"
    calm = {"fuel_k": "400", "max_fuel_k": "800", "fuelr": "50", "avail_civ": "0", "avail_mil": "0",
            "avail_doc": "0", "mpf_k": "500", "dep_k": "1000", "mpf_over": "0",
            **{f"rs_{r}": "5" for r in topbar_alerts.RESOURCES}}

    def line(day, **change):
        fields = {**calm, **{k: str(v) for k, v in change.items()}}
        return head.format(d=day) + "".join(f"|{k}={v}" for k, v in fields.items())

    me = SimpleNamespace(tag="GER", _date=lambda: "1940-06-01", interest=lambda: {"GER"},
                         _push=lambda *a, **k: None, _log=lambda *a: None)
    Responder.line_alerts(me, [line(1)])
    bad = line(2, avail_civ=3, avail_mil=2, avail_doc=1, mpf_k=100, rs_oil=-12, fuel_k=0, fuelr=0)
    said = {a.ident: a.text for a in Responder.line_alerts(me, [bad]) if a.kind == "topbar"}
    assert "3 civilian factories idle" in said["topbar|idle_civ|on"]
    assert "2 military factories idle" in said["topbar|idle_mil|on"]
    assert "1 dockyards idle" in said["topbar|idle_doc|on"]
    assert "free manpower 100k against 1,000k" in said["topbar|few_manpower|on"]
    assert "oil balance -12 a day" in said["topbar|short_oil|on"]
    assert "fuel 0k of 800k" in said["topbar|out_of_fuel|on"]
