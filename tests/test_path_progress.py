"""Where the tree's territorial focuses stand, for the brief. Live 11-29 Germany's model waited two
years for "the Anschluss focus to fire"; its prerequisite was long done and the brief never said
so, or what the focus still checked (a deployed army stronger than Austria's)."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness.adapters.savegame import parse_clausewitz
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.pathchoice import _gates, _territorial, path_progress

GAME = Path(__file__).parent / "fixtures" / "paths" / "game"


def index():
    return IdentifierIndex.build(Playset.from_paths(GAME))


def test_nothing_done_lists_the_nearest_first_with_steps_days_and_the_chain():
    lines = path_progress(index(), "SWE", [])
    assert lines[0] == "Territorial focuses of your tree (nearest first):"
    assert lines[1] == ("  Finnish Protectorate [SWE_puppet_finland]: 2 focuses away, ~140 days "
                        "(via Northern Mines)")
    assert lines[2] == ("  Claim Norway [SWE_take_norway]: 3 focuses away, ~210 days "
                        "(via Expand Industry -> Join the Axis)")


def test_a_focus_whose_prerequisites_are_done_is_takeable_now():
    lines = path_progress(index(), "SWE", ["SWE_north_root"], current="SWE_expand_industry")
    assert lines[0].endswith("; the current focus is Expand Industry):")
    assert "[SWE_puppet_finland]: takeable now (prerequisites done), 70 days to complete" in lines[1]


def test_a_path_closed_by_a_mutually_exclusive_focus_is_left_out():
    lines = path_progress(index(), "SWE", ["SWE_expand_industry", "SWE_red_turn"])
    assert not any("SWE_take_norway" in line for line in lines)
    assert any("SWE_puppet_finland" in line for line in lines)


def test_done_focuses_are_not_listed_and_a_finished_tree_gives_nothing():
    everything = ["SWE_expand_industry", "SWE_north_root", "SWE_axis_pact", "SWE_take_norway",
                  "SWE_puppet_finland"]
    assert path_progress(index(), "SWE", everything) == []
    assert path_progress(index(), "XXX", []) == []


ANSCHLUSS = parse_clausewitz("""
focus = {
    id = GER_anschluss
    search_filters = { FOCUS_FILTER_HISTORICAL FOCUS_FILTER_ANNEXATION }
    available = {
        has_war = no
        is_subject = no
        IF = {
            limit = { has_dlc = "Gotterdammerung" }
            custom_trigger_tooltip = {
                tooltip = GER_anschluss_army_trigger_tt
                fighting_army_strength_ratio = { tag = AUS ratio > 1 }
            }
        }
        ELSE = { has_army_manpower = { size > 499999 } }
        AUS = { is_in_faction = no }
    }
    completion_reward = { country_event = { id = anschluss.1 } }
}
""")["focus"]


def test_the_annexation_filter_marks_a_focus_with_no_war_goal_reward():
    assert _territorial("GER_anschluss", ANSCHLUSS)
    assert not _territorial("x", {"completion_reward": {"add_political_power": 50}})


def test_the_gates_are_the_triggers_not_their_arguments():
    assert _gates(ANSCHLUSS) == ["has_war", "is_subject", "fighting_army_strength_ratio",
                                 "has_army_manpower", "is_in_faction"]


def test_the_current_focus_reads_as_in_progress():
    lines = path_progress(index(), "SWE", ["SWE_north_root"], current="SWE_puppet_finland")
    assert "  Finnish Protectorate [SWE_puppet_finland]: in progress now" in lines
