"""#1125, partial rows batch 3 (#1051): where a building finished (B15), and the coverage doc's two
counts for the save-read rows (what --fresh-save buys, #1082)."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import construction_watch as C
from hoi4_harness import hooks, mod_docs
from hoi4_harness.responder import Responder

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "llm_bridge"


def _owner(tag="GER"):
    return SimpleNamespace(tag=tag, interest=lambda: {tag}, _date=lambda: "1937-05-02",
                           _push=lambda *a, **k: None, _log=lambda *a: None,
                           news=SimpleNamespace(date="1937-05-02"))


def test_1125_b15_the_construction_line_is_written_and_passes_the_static_check():
    hooks.load()
    assert "construction_watch" in hooks.PLUGINS
    (rel, text), = C.files(None, "GER", None, []).items()
    assert rel == "common/on_actions/llmb_GER_construction.txt"
    assert mod_docs.check(MOD, extra=[(rel, text)]).missing == []
    # only on a day the counters moved, and the kept levels are the country's own
    assert "limit = { NOT = { check_variable = { llmb_cb_GER_seen = llmb_cb_sum } } }" in text
    assert text.index("every_owned_state = {") > text.index("llmb_cb_GER_seen = llmb_cb_sum")
    for counter in C.COUNTERS:
        assert counter in text
    for label, (level, _word) in C.BUILDINGS.items():
        assert f"llmb_cb_now = {level}" in text
        kept = f"llmb_cb_GER_{label}"
        assert f"limit = {{ has_variable = {kept} check_variable = {{ llmb_cb_now > {kept} }} }}" in text
    assert "llmb_cb_ITA" not in text and "llmb_cb_ITA" in C.mod_text("ITA")
    assert C.files(None, "not a tag", None, []) == {}


def test_1125_b15_a_finished_building_is_a_note_naming_its_state():
    line = "[10:00:00][1937.5.2.12]: LLMB|v5|cb|tag=GER|name=Brandenburg|b=civ|lvl=5|was=4"
    (note,) = C.detect(_owner(), [line])
    assert note.severity == A.NOTE and note.kind == "construction_done"
    assert note.text == "Construction complete: civilian factory in Brandenburg (now 5)"
    two = line.replace("b=civ|lvl=5|was=4", "b=infra|lvl=6|was=4")
    assert C.detect(_owner(), [two])[0].text == ("Construction complete: 2 x infrastructure in "
                                                 "Brandenburg (now 6)")
    assert C.detect(_owner(), [line.replace("GER", "ITA")]) == []                     # fog
    assert C.detect(_owner(), [line.replace("lvl=5", "lvl=[?llmb_cb_now]")]) == []
    assert C.detect(_owner(), [line.replace("name=Brandenburg", "name=[THIS.GetName]")]) == []
    got = [a for a in Responder.line_alerts(_owner(), [line]) if a.kind == "construction_done"]
    assert [a.text for a in got] == [note.text]


def _counts():
    script = ROOT / "scripts" / "perception_counts.py"
    spec = importlib.util.spec_from_file_location("perception_counts", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_1125_the_doc_reports_covered_with_fresh_saves_on_and_at_the_defaults():
    pc = _counts()
    text = (ROOT / "docs" / "perception-coverage.md").read_text(encoding="utf-8")
    total, _ = pc.count(text)
    line = next(x for x in text.splitlines() if x.startswith("Covered with fresh saves on: "))
    assert line == pc.fresh_line(total)
    saved = sum(1 for x in text.splitlines() if re.match(r"^\| [A-G]\d+ \|.*\| partial: save age", x))
    m = re.match(r"Covered with fresh saves on: (\d+) of (\d+) \(depends on #1199, unproven live\)\. "
                 r"Covered at the defaults \(--fresh-save off\): (\d+)\. Rows held back only by the "
                 r"save's age: (\d+)\.", line)
    assert m and int(m[1]) == int(m[3]) + saved and int(m[4]) == saved and int(m[2]) == total["items"]


def test_1125_a_save_age_row_counts_only_with_fresh_saves_on():
    pc = _counts()
    rows = ("| X1 | a | live | push | w | covered |\n"
            "| X2 | b | save | pull | w | partial: save age (text tested) |\n"
            "| X3 | c | save | pull | w | partial: no text test |\n").replace("X", "A")
    total, _ = pc.count(rows)
    assert pc.fresh_line(total) == ("Covered with fresh saves on: 2 of 3 (depends on #1199, unproven "
                                    "live). Covered at the defaults (--fresh-save off): 1. Rows held "
                                    "back only by the save's age: 1.")
