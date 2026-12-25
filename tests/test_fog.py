"""fog.py: the game's intel table, the ledger, the bucket line, and alerts.py.

Most tests run on a synthetic NIntel block (every row the module knows, at made-up values), so
they need no game install; ``test_the_installed_defines`` reads the real 1.20 file when present.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import alerts as A
from hoi4_harness import fog
from hoi4_harness.world import Intel

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
LOW, HIGH, WIDEST, GATE = 0.2, 0.6, 0.5, 0.4


def synthetic() -> str:
    """Every row fog.py reads, at LOW/HIGH/WIDEST (ranges) and GATE (thresholds)."""
    lines = ["NSomething = {", "\tX = 1,", "}", "NIntel = {"]
    for stem, _kind in fog.RANGES.values():
        lines += [f"\t{stem}_INTEL_MIN = {LOW}, -- comment", f"\t{stem}_INTEL_MAX = {HIGH},",
                  f"\t{stem}_INTEL_RANGE_AT_LOWEST_INTEL = {WIDEST},"]
    for name, _kind, index in dict.fromkeys(fog.GATES.values()):
        if index is None:
            lines.append(f"\t{name} = {GATE},")
    for name in {n for n, _k, i in fog.GATES.values() if i is not None}:
        lines.append(f"\t{name} = {{ {GATE}, {GATE}, {GATE}, {GATE} }},")
    lines += ["\tMAP_INTEL_VISIBILITY_CUTOFFS = {", "\t\t0.1, -50,", "\t\t0.6, 50,", "\t},", "}",
              "NCharacter = {", "}"]
    return "\n".join(lines) + "\n"


@pytest.fixture(autouse=True)
def table():
    fog.use(fog.parse_defines(synthetic()))
    yield
    fog.use(None)


@pytest.mark.parametrize("item", sorted(fog.RANGES))
def test_every_range_row_hides_ranges_and_shows(item):
    kind = fog.RANGES[item][1]
    true = 140
    assert fog.show(item, true, "GER", {kind: LOW - 0.01}, "1941.5.1") == "???"
    shown = fog.show(item, true, "GER", {kind: (LOW + HIGH) / 2}, "1941.5.1")
    low, high = (int(x) for x in re.fullmatch(r"(\d+)-(\d+)", shown).groups())
    assert low <= true <= high and high > low
    assert fog.show(item, true, "GER", {kind: HIGH}, "1941.5.1") == "140"
    assert fog.show(item, true, "GER", {kind: 1.0}, "1941.5.1") == "140"
    assert fog.show(item, true, "GER", None, "1941.5.1") == "???"


@pytest.mark.parametrize("item", sorted(fog.GATES))
def test_every_threshold_row(item):
    kind = fog.GATES[item][1]
    assert not fog.allowed(item, {kind: GATE - 0.01})
    assert fog.allowed(item, {kind: GATE})
    assert fog.show(item, 7, "GER", {kind: GATE}, "x") == "7"
    assert fog.show(item, 7, "GER", {kind: GATE - 0.01}, "x") == "???"


def test_the_range_narrows_with_intel_and_is_not_centred():
    widths = []
    for level in (0.21, 0.3, 0.45, 0.59):
        low, high = (int(x) for x in fog.show("divisions", 1000, "GER", {"army": level}, "d").split("-"))
        widths.append(high - low)
        assert low <= 1000 <= high
    assert widths == sorted(widths, reverse=True)
    # where the truth sits is a hash of (tag, item, day), not the middle
    spots = {fog.show("divisions", 1000, tag, {"army": 0.3}, "1941-05-01")
             for tag in ("GER", "ITA", "ENG", "USA")}
    assert len(spots) > 1


def test_one_seed_per_country_item_and_day_whatever_the_date_format():
    a = fog.show("divisions", 300, "GER", {"army": 0.3}, "1941.5.1.12")
    assert a == fog.show("divisions", 300, "GER", Intel(army=0.3), "1941-05-01")


def _invert(shown: str, level: float) -> tuple[int, int, float]:
    low, high = (int(x) for x in shown.split("-"))
    half = WIDEST * (HIGH - level) / (HIGH - LOW)
    return low, high, (high - low) / (2 * half)


def test_the_true_value_cannot_be_read_back_from_the_width():
    # review of prog/t1-fog-tree: width = 2 * half * true and the tree prints the intel level,
    # so (high - low) / (2 * half) gave the truth back to 0.3%.
    errors = []
    for true in range(20, 400, 7):
        for level in (0.25, 0.3, 0.4, 0.5):
            for tag in ("SOV", "ENG", "USA", "JAP"):
                low, high, guess = _invert(fog.show("factories", true, tag, {"civilian": level},
                                                    "1941.6.1"), level)
                assert low <= true <= high
                half = WIDEST * (HIGH - level) / (HIGH - LOW)
                errors.append(abs(guess - true) / true / half)
    errors.sort()
    # the error of the best inversion is a sizeable share of the define's own half-width
    assert errors[len(errors) // 2] > 0.2


def test_averaging_many_days_does_not_converge_on_the_truth():
    # review: the offset was re-seeded each game day, so 336 daily midpoints averaged to the truth
    days = [f"1941.{m}.{d}" for m in range(1, 13) for d in range(1, 29)]
    seen = {fog.show("divisions", 237, "SOV", {"army": 0.3}, day) for day in days}
    assert len(seen) == 1
    # it moves when intel crosses a step, not with the date
    assert len({fog.show("divisions", 237, "SOV", {"army": a}, "1941.1.1")
                for a in (0.21, 0.26, 0.31, 0.36, 0.41, 0.46, 0.51)}) > 3


def test_unreadable_defines_hide_every_foreign_number(tmp_path):
    fog.use(None)
    table = fog.load(tmp_path / "missing.lua", force=True)
    assert table.error and fog.status()
    assert fog.show("divisions", 5, "GER", {"army": 1.0}, "d") == "???"
    assert not fog.allowed("ideas", {"civilian": 1.0})
    assert fog.show("anything", 5, "GER", {"army": 1.0}, "d") == "???"


def test_items_the_ledger_never_reveals():
    for item in fog.NEVER:
        assert not fog.allowed(item, {"army": 1, "navy": 1, "air": 1, "civilian": 1})


def test_tagging_wraps_and_strip_removes():
    with fog.tagging():
        text = "divisions " + fog.show("divisions", 5, "GER", {"army": 1.0}, "d")
    assert text == "divisions \u27e65\u27e7" and fog.strip_tagged(text).strip() == "divisions"
    assert fog.show("divisions", 5, "GER", {"army": 1.0}, "d") == "5"


def test_percent_and_share_and_airforce_are_read_alike():
    assert fog.level({"army": 55}, "army") == 0.55
    assert fog.level({"airforce": 0.3}, "air") == 0.3
    assert fog.level(Intel(navy=0.1), "navy") == 0.1
    assert fog.level(None, "army") is None


def test_the_ledger_from_save_text_by_country_order():
    save = ('HOI4txt\ndate="1941.5.1.1"\ncountries={\n\tSOV={\n\t\tintel={\n\t\t\tintel={\n'
            '\t\t\t\t{\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t\tcivilian=37.4\n\t\t\t\t\tarmy=59.2\n\t\t\t\t\tnavy=10\n'
            '\t\t\t\t\tairforce=24.3\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n\tGER={\n\t}\n}\n')
    # The save lists SOV then GER: entry 1 is SOV itself (left out), entry 2 (GER) is empty.
    assert fog.ledger(save, "SOV") == {}
    save2 = save.replace("\tSOV={", "\tGER={\n\t}\n\tSOV={", 1).replace("\tGER={\n\t}\n}", "}", 1)
    got = fog.ledger(save2, "SOV")
    assert got["GER"].army == pytest.approx(0.592) and got["GER"].air == pytest.approx(0.243)


def test_published_ledger_is_the_only_intel_the_live_readers_get():
    fog.publish("SOV", {"GER": Intel(army=0.59)}, "1941.5.1")
    raw_log_line = {"GER": {"army": 0.216}}          # the broken mod line (F1)
    assert fog.intel_for("SOV", raw_log_line)["GER"]["army"] == 0.59
    assert fog.intel_for("GER") == {}
    assert fog.seed_date("SOV") == "1941.5.1" and fog.latest_seed_date() == "1941.5.1"


def test_an_intelb_line_that_agrees_is_used_and_one_that_disagrees_is_dropped():
    base = {"GER": Intel(civilian=0.36, army=0.59, navy=0.27, air=0.46),
            "ITA": Intel(civilian=0.1, army=0.1, navy=0.1, air=0.1)}
    lines = ["[x][1941.05.10.01]: LLMB|v5|intelb|tag=SOV|of=GER|civ=0.3|army=0.5|navy=0.1|air=0.3",
             "[x][1941.05.10.01]: LLMB|v5|intelb|tag=SOV|of=ITA|civ=0.9|army=0.1|navy=0.1|air=0.1",
             "[x][1941.05.10.01]: LLMB|v5|intelb|tag=GER|of=SOV|civ=0.9|army=0.9|navy=0.9|air=0.9"]
    merged, problems = fog.reconcile(base, lines, "SOV")
    assert merged["GER"].army == 0.5 and merged["GER"].civilian == 0.3
    assert merged["ITA"] is base["ITA"]
    assert len(problems) == 1 and "SOV->ITA dropped" in problems[0] and "civilian 0.90" in problems[0]


def test_map_vision_by_army_intel():
    assert fog.map_vision({"army": 0.05}) == 0
    assert fog.map_vision({"army": 0.2}) == -50
    assert fog.map_vision({"army": 0.7}) == 50


@pytest.mark.skipif(not (INSTALL / "common/defines/00_defines.lua").is_file(), reason="no game install")
def test_the_installed_defines():
    fog.use(None)
    table = fog.load(INSTALL, force=True)
    assert not table.error and not table.missing, table.missing
    rule = table.rules["factories"]
    assert (rule.low, rule.high, rule.widest) == (0.1, 0.5, 0.5) and rule.line.endswith(":4010")
    assert (table.rules["divisions"].low, table.rules["divisions"].high) == (0.05, 0.7)
    assert table.rules["current_focus"].low == 0.7 and table.rules["focus_tree"].low == 0.5
    assert table.rules["convoys"].high == 1.0           # no MAX row in 1.20: never exact
    assert table.rules["ideas"].low == 0.0
    # 36% civilian (GER's real ledger value on SOV) hides both focus lines
    assert not fog.allowed("current_focus", {"civilian": 0.36})
    assert not fog.allowed("focus_tree", {"civilian": 0.36})


# --- alerts -------------------------------------------------------------------------------------


class Ctx:
    def __init__(self, **kw):
        self.tag, self.date, self.save_date, self.problems, self.contradictions = "SOV", "", "", [], []
        self.own_log_date = self.log_date_any = ""
        self.fog = fog
        self.__dict__.update(kw)


def test_the_staleness_alert_fires_when_own_lines_stop_while_the_log_runs():
    found = A.run(None, Ctx(own_log_date="1941-05-02", log_date_any="1941-05-14", date="1941-05-14",
                            save_date="1941-05-01"))
    stale = [a for a in found if a.kind == "stale_log"]
    assert stale and stale[0].severity == A.WAKE and "1941-05-02" in stale[0].text
    assert not [a for a in A.run(None, Ctx(own_log_date="1941-05-13", log_date_any="1941-05-14",
                                           date="1941-05-14")) if a.kind == "stale_log"]


def test_an_old_ledger_and_a_broken_table_are_alerts(tmp_path):
    found = {a.kind for a in A.run(None, Ctx(date="1941-07-01", save_date="1941-05-01"))}
    assert "stale_ledger" in found
    fog.use(None)
    fog.load(tmp_path / "none.lua", force=True)
    assert "fog_unreadable" in {a.kind for a in A.run(None, Ctx(date="1941-05-02"))}


def test_detectors_register_fail_alone_and_debounce():
    calls = []

    def boom(prev, ctx):
        raise RuntimeError("x")

    def breakthrough(prev, ctx):
        calls.append((prev, ctx))
        return [A.Alert("breakthrough", A.URGENT, "GER", "GER broke through at Kursk", "1941-05-14")]

    A.register_detector(boom, "test.boom")
    A.register_detector(breakthrough, "test.breakthrough")
    try:
        found = A.run("prev", Ctx(date="1941-05-14"))
        assert found[0].kind == "breakthrough" and calls == [("prev", calls[0][1])]
        assert any(a.kind == "detector_failed" and "test.boom" in a.text for a in found)
        clock = [0.0]
        gate = A.Debounce(seconds=600, clock=lambda: clock[0])
        assert [a.kind for a in gate.wake(found)] == ["breakthrough"]
        assert gate.wake(found) == []
        clock[0] = 601
        assert [a.kind for a in gate.wake(found)] == ["breakthrough"]
    finally:
        A.unregister("test.boom")
        A.unregister("test.breakthrough")


def test_the_intel_shim_keeps_what_frontodds_calls():
    # review: intel.py lost WIDEST and half_width, frontodds.defender raised AttributeError for
    # every enemy between MIN and MAX army intel and the odds vanished from the brief.
    from hoi4_harness import intel as I

    assert I.WIDEST == WIDEST
    assert I.half_width(LOW, "army") == pytest.approx(WIDEST)
    assert I.half_width((LOW + HIGH) / 2, "army") == pytest.approx(WIDEST / 2)
    assert I.half_width(HIGH, "army") == 0.0


def test_a_country_that_never_logs_while_the_log_runs_is_stale():
    # review: own date empty meant no alert, and the tree said there were no LLMB lines at all
    found = A.run(None, Ctx(own_log_date="", log_date_any="1941-05-12", date="1941-05-12"))
    stale = [a for a in found if a.kind == "stale_log"]
    assert stale and stale[0].severity == A.WAKE and "no log line from your country" in stale[0].text
    assert not [a for a in A.run(None, Ctx(date="1941-05-12")) if a.kind == "stale_log"]
    from types import SimpleNamespace

    from hoi4_harness import world_file as W

    assert "1941-05-12" in W._no_log(SimpleNamespace(log_date_any="1941-05-12"))
    assert W._no_log(SimpleNamespace(log_date_any="")) == W.NO_LOG


def test_two_days_behind_already_fires():
    # the overnight check reads "within 2 game days": 2 behind is the first stale gap
    found = A.run(None, Ctx(own_log_date="1941-05-10", log_date_any="1941-05-12", date="1941-05-12"))
    assert [a for a in found if a.kind == "stale_log"]
    found = A.run(None, Ctx(own_log_date="1941-05-11", log_date_any="1941-05-12", date="1941-05-12"))
    assert not [a for a in found if a.kind == "stale_log"]
