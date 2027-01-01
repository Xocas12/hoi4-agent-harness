"""#1431: our own raid cancelled between two saves wakes the LLM, as the game's "Raid Canceled"
message tells a player (EDIT-A: USA's raid 549, its target passed to a faction member)."""

from __future__ import annotations

from hoi4_harness import projects_raids
from hoi4_harness.alerts import WAKE
from test_855_raid_alerts import _ctx, _raid, _save

LAND = "building={ template=land_facility location=3776 }"
BEFORE = _save("1945.1.1.2", {
    "USA": [_raid(549, "USA", "ITA", "PREPARING", where=LAND)],
    "GER": [_raid(4, "GER", "USA", "PREPARING", detected=True)]})
AFTER = _save("1945.1.4.11", {
    "USA": [_raid(549, "USA", "D07", "ENDED", "CANCELED", where=LAND)],
    "GER": [_raid(4, "GER", "USA", "ENDED", "CANCELED", True)]})


def test_1431_our_raid_cancelled_wakes_with_the_raid_its_target_and_why():
    got = projects_raids.detect_raids(_ctx(BEFORE, "USA"), _ctx(AFTER, "USA"))
    canceled = [a for a in got if a.kind == "raid_canceled"]
    assert len(canceled) == 1 and canceled[0].severity == WAKE
    text = canceled[0].text
    assert "raid 549" in text and "land_facility at province 3776" in text
    assert "if you did not cancel it, the game did" in text


def test_1431_an_enemy_raid_cancelled_and_an_old_cancel_give_no_alert():
    got = projects_raids.detect_raids(_ctx(BEFORE, "USA"), _ctx(AFTER, "USA"))
    assert [a.kind for a in got] == ["raid_canceled"]
    later = AFTER.replace('date="1945.1.4.11"', 'date="1945.2.1.11"')
    assert projects_raids.detect_raids(_ctx(AFTER, "USA"), _ctx(later, "USA")) == []
