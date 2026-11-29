"""The meta nudge: a lever (production, templates, designs, research, laws) not pulled for 90 days
is named in the memory block, among the levers this run offers; it survives a save and load."""

from __future__ import annotations

from hoi4_harness.agent.memory import Memory


def _played(memory: Memory, start: str, end: str) -> None:
    memory.record_turn(start, [])
    memory.record_turn(end, [])


def test_nothing_in_the_first_ninety_days():
    m = Memory()
    _played(m, "1936-01-01", "1936-03-01")
    assert m.levers_block() == ""


def test_never_and_long_ago_are_named_recent_ones_are_not():
    m = Memory()
    m.record_turn("1936-01-01", [])
    m.record_result("1936-01-10", "change_law", {"law": "partial_economic_mobilisation"}, True, "ok", "")
    m.record_result("1936-05-20", "set_production", {"equipment": "infantry_equipment"}, True, "ok", "")
    m.record_result("1936-05-21", "design_equipment", {}, False, "rejected", "no")   # failed: not a pull
    m.record_turn("1936-06-01", [])
    block = m.levers_block()
    assert "division templates never" in block and "equipment designs never" in block
    assert "laws and advisors not for" in block
    assert "production" not in block.split(".")[0].replace("production for", "")
    assert "research never" in block


def test_only_offered_levers():
    m = Memory()
    _played(m, "1936-01-01", "1936-06-01")
    block = m.levers_block(offered={"start_research", "set_front_order"})
    assert block.startswith("Levers you have not pulled: research never.")
    assert m.levers_block(offered={"set_front_order"}) == ""


def test_in_the_context_block_and_kept_across_save(tmp_path):
    m = Memory()
    _played(m, "1936-01-01", "1936-06-01")
    m.record_result("1936-05-30", "start_research", {"technology": "x"}, True, "ok", "")
    path = tmp_path / "memory.json"
    m.save(path)
    loaded = Memory.load(path)
    assert loaded.lever_last == {"research": "1936-05-30"}
    text = loaded.context_block()
    assert "Levers you have not pulled" in text and "research" not in text.split("Levers")[1].split(".")[0]
