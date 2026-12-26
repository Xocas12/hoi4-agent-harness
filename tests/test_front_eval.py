"""S11 offline pieces: the comparison of two runs' saves and logs, the reaction timer and the
staged breakthrough, on small text saves and log lines."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from front_fakes import GridLayer
from hoi4_harness import front_eval as FE
from hoi4_harness import front_model as FM

ROOT = Path(__file__).resolve().parents[1]


def _save(path: Path, date: str, ctl: dict[int, str], own_cas: int, their_cas: int) -> Path:
    states = "\n".join(f'\t{s}={{\n\t\towner="SOV"\n\t\tcontroller="{c}"\n\t}}' for s, c in ctl.items())
    path.write_text(
        f'HOI4txt\ndate="{date}"\nstates={{\n{states}\n}}\n'
        'countries={\n\tGER={\n\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tSOV={\n'
        '\t\t\t\t\twar_relation={\n\t\t\t\t\t\tfirst="GER"\n\t\t\t\t\t\tsecond="SOV"\n'
        f'\t\t\t\t\t\tstart_date="1941.6.22.1"\n\t\t\t\t\t\tfirst_casualties={their_cas}\n'
        f'\t\t\t\t\t\tsecond_casualties={own_cas}\n\t\t\t\t\t\tfirst_unknown_casualties=0\n'
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n', encoding="utf-8")
    return path


def _run(tmp_path, name, end_ctl, own_cas, their_cas, log_lines=()):
    d = tmp_path / name
    d.mkdir()
    start = _save(d / "start.hoi4", "1941.6.22.1", {1: "SOV", 2: "SOV", 3: "SOV", 4: "SOV"}, 0, 0)
    end = _save(d / "end.hoi4", "1941.8.1.1", end_ctl, own_cas, their_cas)
    log = d / "game.log"
    log.write_text("\n".join(log_lines) + "\n", encoding="utf-8")
    return [start, end], log


def test_states_casualties_and_reaction_decide_the_verdict(tmp_path):
    llm_lines = ["[10:00:00][1941.06.30.5]: LLMB|v5|ctl|state=2|to=GER|from=SOV|owner=SOV",
                 "[10:00:01][1941.06.30.6]: LLMB|v5|frefl|tag=SOV|rule=lost|state=2",
                 "[10:00:09][1941.07.01.3]: LLMB|v5|forder|tag=SOV|state=1|order=hold"]
    saves, log = _run(tmp_path, "llm", {1: "SOV", 2: "GER", 3: "SOV", 4: "SOV"}, 900, 1000, llm_lines)
    base_saves, base_log = _run(tmp_path, "base", {1: "SOV", 2: "GER", 3: "GER", 4: "SOV"}, 1200, 1000)
    layer = GridLayer(1, 4)                       # states 1-2-3-4 in a row
    llm = FE.run_facts("llm", "SOV", ["GER"], saves, log, layer=layer)
    base = FE.run_facts("base", "SOV", ["GER"], base_saves, base_log, layer=layer)
    assert llm.summary()["states_end"] == 3 and base.summary()["states_end"] == 2
    assert llm.summary()["casualty_ratio"] == 0.9 and base.summary()["casualty_ratio"] == 1.2
    (row,) = llm.reactions
    assert (row["state"], row["reflex_hours"], row["model_hours"]) == (2, 1, 22)   # 30.5 -> 1.7.3
    # encircled needs --pockets: unmeasured, so no PASS until it is skipped by name
    unskipped = FE.compare(llm, base)
    assert unskipped["verdict"] == "INCOMPLETE" and unskipped["missing"] == ["encircled"]
    result = FE.compare(llm, base, skip=["encircled"])
    assert result["verdict"] == "PASS" and result["missing"] == [] and result["skipped"] == ["encircled"]
    assert "S11 front evaluation: **PASS**" in FE.report_md(result)
    assert "Skipped by choice: encircled" in FE.report_md(result)
    # the baseline as "llm": more states lost, worse ratio, and no reaction at all
    flipped = FE.compare(base, llm)
    assert flipped["verdict"] == "FAIL"
    assert not flipped["checks"]["casualties"]["pass"]


def test_a_reaction_after_a_day_fails_and_a_far_away_order_does_not_count(tmp_path):
    lines = ["[1][1941.06.30.5]: LLMB|v5|ctl|state=2|to=GER|from=SOV|owner=SOV",
             "[2][1941.06.30.9]: LLMB|v5|forder|tag=SOV|state=4|order=push",      # not next to 2
             "[3][1941.07.02.6]: LLMB|v5|forder|tag=SOV|state=3|order=hold"]
    lost, _gained, reacts = FE.log_events(lines, "SOV", ["GER"])
    graph = FM.state_graph(GridLayer(1, 4))
    (row,) = FE.reaction_times(lost, reacts, graph)
    assert row["model_hours"] == 49 and row["reflex_hours"] is None
    llm = FE.RunFacts("llm", "SOV", ["GER"], reactions=[row])
    assert FE.compare(llm, FE.RunFacts("base", "SOV", ["GER"]))["checks"]["reaction"]["pass"] is False


def test_786_a_new_layer_at_a_dead_layers_address_gets_its_own_state_graph():
    """#786: state_graph cached by id(layer) alone. A layer an earlier test built and dropped
    left its graph behind, and the GridLayer(1, 4) above could be allocated at the same address
    (CPython reuses freed memory), so it got the old layer's neighbours: state 3 was not next to
    2, and model_hours came back None on the macOS job. Here the reuse is sought on purpose
    (before the fix the first new layer took the slot); with the fix the cache keeps its layer
    alive, the address is not reused, and the new layer must still get its own graph."""
    old = GridLayer(1, 2)                          # states 1-2 only
    FM.state_graph(old)
    dead = id(old)
    del old
    keep = [GridLayer(1, 4)]
    while id(keep[-1]) != dead and len(keep) < 1000:     # the freed slot is normally the first
        keep.append(GridLayer(1, 4))
    layer = keep[-1] if id(keep[-1]) == dead else keep[0]
    assert FM.state_graph(layer) == {1: {2}, 2: {1, 3}, 3: {2, 4}, 4: {3}}


def test_staged_states_come_from_the_thinnest_sector_and_the_effect_is_documented():
    model = FM.FrontModel("SOV", None, None, None)
    model.fronts["GER"] = FM.Front("GER", [
        FM.Sector("GER:R1", "GER", "a", 1, [5, 2], [9], own_divs=10),
        FM.Sector("GER:R2", "GER", "b", 2, [7, 8, 6], [10], own_divs=3)])
    assert FE.pick_staged(model) == [6, 7]
    assert FE.staged_effect("GER", [6, 7]) == ("GER = { set_state_controller = 6 } "
                                               "GER = { set_state_controller = 7 }")


def test_the_cli_prints_the_comparison_and_exits_by_verdict(tmp_path, capsys):
    saves, log = _run(tmp_path, "a", {1: "SOV", 2: "SOV", 3: "SOV", 4: "SOV"}, 100, 100)
    base, base_log = _run(tmp_path, "b", {1: "SOV", 2: "SOV", 3: "SOV", 4: "SOV"}, 100, 100)
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import front_eval as cli
    finally:
        sys.path.pop(0)
    code = cli.main(["--tag", "SOV", "--enemy", "GER", "--llm-saves", *map(str, saves), "--llm-log", str(log),
                     "--base-saves", *map(str, base), "--base-log", str(base_log),
                     "--out", str(tmp_path / "r.md"), "--skip", "encircled", "--skip", "reaction"])
    assert code == 0                                   # equal runs: not worse; no loss to react to
    assert "| states | 4 | 4 | yes |" in capsys.readouterr().out
    assert (tmp_path / "r.md").read_text(encoding="utf-8").startswith("S11 front evaluation: **PASS**")


def test_an_unanswered_or_unmeasured_criterion_never_passes(tmp_path, capsys):
    # States held equal, no casualties read, no reaction row (the reflex never fired): the
    # states check alone must not PASS the S11 gate, and the script exits 2.
    facts = FE.SaveFacts("1941-06-22", set(range(100)), {})
    end = FE.SaveFacts("1941-08-01", set(range(95)), {})
    llm = FE.RunFacts("llm", "SOV", ["GER"], start=facts, end=end, saves=[facts, end])
    base = FE.RunFacts("base", "SOV", ["GER"], start=facts, end=end, saves=[facts, end])
    result = FE.compare(llm, base)
    assert result["checks"]["states"]["pass"]
    assert result["verdict"] == "INCOMPLETE"
    assert result["missing"] == ["casualties", "encircled", "reaction"]
    assert "Not measured (required for a PASS): casualties, encircled, reaction" in FE.report_md(result)
    # a measured failure is a FAIL whatever else is missing
    worse = FE.RunFacts("llm", "SOV", ["GER"], start=facts, end=FE.SaveFacts("x", set(range(80)), {}))
    assert FE.compare(worse, base)["verdict"] == "FAIL"
    with pytest.raises(ValueError, match="not an S11 criterion"):
        FE.compare(llm, base, skip=["vibes"])
    # the script: the same equal runs with no staged loss answered exit 2, not 0
    saves, log = _run(tmp_path, "a", {1: "SOV", 2: "SOV", 3: "SOV", 4: "SOV"}, 100, 100)
    base_saves, base_log = _run(tmp_path, "b", {1: "SOV", 2: "SOV", 3: "SOV", 4: "SOV"}, 100, 100)
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import front_eval as cli
    finally:
        sys.path.pop(0)
    code = cli.main(["--tag", "SOV", "--enemy", "GER", "--llm-saves", *map(str, saves), "--llm-log", str(log),
                     "--base-saves", *map(str, base_saves), "--base-log", str(base_log), "--staged", "2"])
    assert code == 2
    assert "**INCOMPLETE**" in capsys.readouterr().out
