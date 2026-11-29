"""An action that was unverified when sent is followed up in the next briefs. Live 11-29 an
add_production_line for medium tanks came back "sent, but the click's log line has not
appeared yet ... until a later brief shows its effect", and no later brief said anything."""

from __future__ import annotations

from hoi4_harness.adapters.console import ConsoleChannel
from hoi4_harness.types import ActionCall


def channel():
    ch = ConsoleChannel.__new__(ConsoleChannel)
    ch.late_clicks = []
    return ch


def test_a_click_that_lands_later_is_confirmed_once(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("old line\n", encoding="utf-8")
    ch = channel()
    call = ActionCall("add_production_line", {"equipment": "medium_tank_chassis_2", "factories": 3})
    ch._remember_late(call, "p1a2b3", log, log.stat().st_size)
    assert ch.late_brief_lines() == []                     # not yet: kept, nothing to say
    with log.open("a", encoding="utf-8") as fh:
        fh.write("[05:00:00][1939.11.17.01]: LLMB|v5|click|p1a2b3\n")
    lines = ch.late_brief_lines()
    assert lines == ["Earlier unverified actions:",
                     "  confirmed after all: add_production_line(equipment=medium_tank_chassis_2, "
                     "factories=3) (the game logged it late)"]
    assert ch.late_brief_lines() == [] and ch.late_clicks == []


def test_a_click_that_never_lands_is_called_not_run_after_two_briefs(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    ch = channel()
    ch._remember_late(ActionCall("click_gui_button", {"gui": "x", "button": "y"}), "n9", log, 0)
    assert ch.late_brief_lines() == []
    lines = ch.late_brief_lines()
    assert lines[1].startswith("  never ran: click_gui_button(button=y, gui=x)")
    assert "send it again" in lines[1] and ch.late_clicks == []


def test_a_marker_from_before_the_call_does_not_count(tmp_path):
    log = tmp_path / "game.log"
    log.write_text("LLMB|v5|click|n9\n", encoding="utf-8")     # same nonce, earlier in the log
    ch = channel()
    ch._remember_late(ActionCall("x", {}), "n9", log, log.stat().st_size)
    ch.late_brief_lines()
    assert "never ran" in ch.late_brief_lines()[1]
