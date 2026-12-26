"""#782: kick_from_faction applies the same rules on both routes, the 90-day rule included.

* The plan route (baked_effects.compile_order) checks the member against
  llm_bridge_faction_may_dismiss, as the live op does (faction_detail, llm_bridge_kick_<TAG>).
* That trigger refuses a member that joined fewer than
  NUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION days ago, the define read from the install.
* The join date is the flag llmb_wd_joined, set by the daily faction poll on every join it sees
  (on_join_faction does not fire on add_to_faction, so the poll is the one place that sees all).
"""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import baked_effects
from hoi4_harness import faction_detail as F
from world_vm import MOD, World

FLAG = "llmb_wd_joined"


def _committed_trigger() -> str:
    text = (MOD / F.TRIGGERS_FILE).read_text(encoding="utf-8")
    start = text.index(f"{F.DISMISS_TRIGGER} = {{")
    return text[start:text.index("\n}\n", start)]


def test_782_plan_route_checks_the_dismissal_rules_like_the_live_op():
    plan = "\n".join(baked_effects.compile_order("kick_from_faction", {"target": "HUN"}, "GER"))
    assert f"HUN = {{ {F.DISMISS_TRIGGER} = yes }}" in plan
    assert "remove_from_faction = HUN" in plan
    live = (MOD / F.EFFECTS_FILE).read_text(encoding="utf-8")
    assert f"HUN = {{ {F.DISMISS_TRIGGER} = yes }} }} remove_from_faction = HUN" in live


def test_782_the_dismissal_trigger_refuses_a_member_of_fewer_than_90_days():
    body = _committed_trigger()
    assert f"NOT = {{ has_country_flag = {{ flag = {FLAG} days < 90 }} }}" in body


def test_782_the_days_come_from_the_installs_define(tmp_path):
    defines = tmp_path / "common" / "defines"
    defines.mkdir(parents=True)
    (defines / "00_defines.lua").write_text(
        "NDefines = {\nNDiplomacy = {\n\tNUM_DAYS_TO_ENABLE_KICKING_NEW_MEMBERS_OF_FACTION = 45,"
        "\t\t\t-- Number of days\n}\n}\n", encoding="utf-8")
    assert F.kick_days(tmp_path) == 45
    assert F.kick_days(tmp_path / "nothing") == F.KICK_DAYS_120 == 90
    assert F.JOINED_FLAG == FLAG


def test_782_the_daily_poll_dates_every_join():
    w = World()
    w.add("GER", harness=True, major=True, leader="GER")
    w.add("ENG", major=True, leader="ENG")
    w.add("ITA", major=True, leader="GER")
    for tag in ("HUN", "FIN"):
        w.add(tag)
    w.tick(7)
    w.lines()
    # members since the start carry no join date: the game's start is not a join
    assert FLAG not in w.countries["ITA"].flags
    w.countries["HUN"].leader = "GER"           # add_to_faction: no hook, only the poll sees it
    w.tick()
    assert FLAG in w.countries["HUN"].flags
    w.countries["FIN"].leader = "GER"
    w.tick()
    w.countries["FIN"].flags.discard(FLAG)      # as if its 90 days were long past
    w.countries["FIN"].leader = "ENG"           # moved from one faction to another
    w.tick()
    assert FLAG in w.countries["FIN"].flags


def test_782_world_script_clears_the_flag_before_setting_it():
    """A second join restarts the count: set_country_flag on a flag already set is not documented
    to reset its date, so the poll clears it first."""
    text = (Path(MOD) / "common" / "scripted_effects" / "llm_bridge_world.txt").read_text(
        encoding="utf-8")
    flat = " ".join(text.split())
    assert flat.count(f"clr_country_flag = {FLAG} set_country_flag = {FLAG}") == 2
