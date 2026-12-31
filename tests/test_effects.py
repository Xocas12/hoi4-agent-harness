"""#1283: a run is graded by what its orders changed. Made-up runs, each red flag failing."""

from __future__ import annotations

import json

import pytest

from hoi4_harness import effects, effects_state, mod_coverage, soak_saves

SAVE = """HOI4txt
date="1936.3.1.1"
countries={
\tGER={
\t\tflags={
\t\t\tllmb_invade_FRA={
\t\t\t}
\t\t}
\t}
\tSOV={
\t\tflags={
\t\t\tllmb_invade_POL={
\t\t\t}
\t\t}
\t}
}
"""


def _block(flag: str, tags) -> str:
    allowed = " ".join(f"tag = {t} original_tag = {t}" for t in tags)
    return (f"{flag} = {{\n\tallowed = {{ OR = {{ {allowed} }} }} # llmb-allowed (#699)\n"
            f"\tenable = {{ has_country_flag = {flag} }}\n}}\n")


def _run(tmp_path, orders: dict, allowed=("GER", "SOV"), saves=(SAVE,)):
    run = tmp_path / "run"
    session = run / "session" / "play"
    session.mkdir(parents=True)
    (session / "session.json").write_text(json.dumps({"ais": ["GER", "SOV"]}), encoding="utf-8")
    (run / "watch.jsonl").write_text(json.dumps({"wall": 1, "date": "1936-01-05"}), encoding="utf-8")
    for tag, rows in orders.items():
        (session / tag.lower()).mkdir()
        (session / tag.lower() / "deliver.jsonl").write_text(
            "".join(json.dumps({"ts": 2, **row}) + "\n" for row in rows), encoding="utf-8")
    mod = tmp_path / "mod"
    (mod / "common" / "ai_strategy").mkdir(parents=True)
    (mod / "common" / "ai_strategy" / "llm_bridge_targets.txt").write_text(
        _block("llmb_invade_FRA", allowed) + _block("llmb_invade_POL", allowed), encoding="utf-8")
    paths = []
    for n, text in enumerate(saves):
        paths.append(run / f"s{n}.hoi4")
        paths[-1].write_text(text, encoding="utf-8")
    return run, paths, mod


def _order(name, ok=True, channel="live", why="", **arguments):
    return {"order": {"name": name, "arguments": arguments}, "channel": channel, "ok": ok,
            "why": why}


def _invade(target):
    return [_order("set_ai_directive", directive="invade", target=target)] * 3


ORDERS = {"GER": _invade("FRA"), "SOV": _invade("POL")}


def test_1283_one_country_only_and_no_effect(tmp_path):
    run, saves, mod = _run(tmp_path, ORDERS, allowed=("GER",))
    text, flags = effects.grade(run, saves, mod)
    assert any(f.startswith("NO EFFECT: SOV set_ai_directive") for f in flags)
    assert "ONE COUNTRY ONLY: set_ai_directive works for GER and not for SOV" in flags
    assert any(f.startswith("MOD: ") and "SOV" in f for f in flags)
    assert "| SOV | set_ai_directive | 3 | 3 | 0 | 0 | 0 | 3 | 0 |" in text


def test_1283_a_whole_mod_is_never_counted_as_seen(tmp_path):
    run, saves, mod = _run(tmp_path, ORDERS)
    text, flags = effects.grade(run, saves, mod)
    assert flags == []
    assert "| GER | set_ai_directive | 3 | 3 | 0 | 0 | 0 | 0 | 3 |" in text
    assert "its effect cannot be read" in text


def test_1283_never_posted_unless_the_game_named_the_condition(tmp_path):
    lost = _order("take_decision", channel="plan", ok=False, decision_id="x")
    named = _order("press", channel="plan", ok=False, why="the game refused y: greyed", item="y")
    run, saves, mod = _run(tmp_path, {"GER": [lost] * 3 + [named] * 3, "SOV": []})
    _text, flags = effects.grade(run, saves, mod)
    assert flags == ["NEVER POSTED: GER take_decision: 3 orders not taken, no condition named"]


def test_1283_the_launch_record_outlives_a_later_install(tmp_path):
    run, saves, mod = _run(tmp_path, ORDERS, allowed=("GER",))
    session = run / "session" / "play"
    warned = mod_coverage.record(mod, ["GER", "SOV"], session)
    assert len(warned) == 1 and "leaves out SOV" in warned[0]
    (mod / "common" / "ai_strategy" / "llm_bridge_targets.txt").write_text("", encoding="utf-8")
    text, flags = effects.grade(run, saves)
    assert "record from launch" in text
    assert "ONE COUNTRY ONLY: set_ai_directive works for GER and not for SOV" in flags


def test_1283_no_save_late_enough_is_not_a_pass(tmp_path):
    order = _order("production_target", equipment="infantry_equipment", factories=5)
    run, _saves, mod = _run(tmp_path, {"GER": [order], "SOV": []}, saves=())
    text, _flags = effects.grade(run, [], mod)
    assert "| GER | production_target | 1 | 1 | 0 | 0 | 0 | 0 | 1 |" in text


def test_1283_snapshots_count_a_broken_copy_and_try_again(tmp_path):
    auto = tmp_path / "autosave.hoi4"
    shots = soak_saves.Snapshots(auto, tmp_path / "run")
    auto.write_bytes(b'HOI4txt\ndate="1936.2.1.1"\nx={\n')
    shots.tick()
    assert shots.kept == 0 and shots.failed == 0      # not yet stood still
    shots.tick()
    shots.tick()
    assert shots.kept == 0 and shots.failed == 2      # tried again, both counted
    auto.write_bytes(b'HOI4txt\ndate="1936.2.1.1"\nx={\n}\n')
    shots.tick()
    shots.tick()
    assert shots.state()["kept"] == 1
    assert [p.name for p in (tmp_path / "run" / "saves").iterdir()] == ["1936-02-01.hoi4.gz"]


@pytest.mark.parametrize("free_gb,fits", [(11.0, False), (20.0, True), (5.0, True)])
def test_1283_the_disk_is_checked_at_the_start(tmp_path, free_gb, fits):
    why = soak_saves.room(tmp_path, "1936-01-01", "1949-01-01", 30, 10.0, int(free_gb * 2**30))
    assert (why is None) is fits


def test_1352_a_line_with_no_factory_is_not_reported_as_missing():
    state = {"lines": {"small_plane_airframe_2": 0}}
    args = {"equipment": "fighter", "factories": 20}
    verdict, why = effects_state.judge("production_target", args, state, 6)
    assert verdict is False and "gets no factory" in why


def test_1352_the_record_says_whether_the_country_had_a_design_at_the_order():
    def save(date, *designs):
        return {"date": date, "countries": {"ENG": {"designs": set(designs)}}}

    saves = [save(10), save(20, "large_plane_airframe_1"), save(30, "large_plane_airframe_1")]
    owned = effects_state.design_owned
    assert owned("strategic_bomber", 5, saves, "ENG") == "no"
    assert owned("strategic_bomber", 15, saves, "ENG") == "unknown"
    assert owned("strategic_bomber", 25, saves, "ENG") == "yes"
    assert owned("infantry_equipment_1", 25, saves, "ENG") == "no"
