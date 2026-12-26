"""#669, #670: leaving and dismantling a faction follow the diplomacy screen's rules.

The install's own words (localisation/english/diplomacy_l_english.yml):
  DIPLOMACY_DISMANTLE_FACTION_LEADER_NOT_ALONE: "Faction leader may only dismantle a faction
  containing only itself and its puppets"
  DIPLOMACY_LEAVE_FACTION_FIGHTING_WAR_TOGETHER: "Not allowed when fighting war together"
"""

from __future__ import annotations

from hoi4_harness import baked_effects, faction_detail, policy_effects
from test_interaction import _do, _rig


def test_669_dismantle_runs_only_when_nobody_but_subjects_is_in_the_faction():
    (line,) = baked_effects.compile_order("dismantle_faction", {"confirm": True}, "GER", None)
    assert "is_faction_leader = yes" in line and "dismantle_faction = yes" in line
    guard = line.split("dismantle_faction = yes")[0]
    assert ("NOT = { any_other_country = { is_in_faction_with = GER "
            "NOT = { is_subject_of = GER } } }") in guard
    assert "nobody but you and your subjects" in baked_effects.ORDERS["dismantle_faction"].description


def test_669_the_live_op_carries_the_same_guard():
    body = faction_detail._live_dismantle("GER", {"confirm": True})
    assert "NOT = { is_subject_of = GER }" in body.split("dismantle_faction = yes")[0]


def test_669_the_fake_game_refuses_a_leader_with_a_free_member_and_lets_one_with_subjects(tmp_path):
    game, _channel, _ = _rig(tmp_path)
    (line,) = baked_effects.compile_order("dismantle_faction", {"confirm": True}, game.country, None)
    limit = _limit(line)
    game.faction_leader = True
    game.faction_members = {"ITA": {"subject": False}}
    assert game._triggers(limit, {"country": True}) is False
    game.faction_members = {"SLO": {"subject": True}}
    assert game._triggers(limit, {"country": True}) is True
    game.faction_members = {}
    assert game._triggers(limit, {"country": True}) is True


def test_670_a_member_cannot_leave_while_fighting_beside_the_faction(tmp_path):
    game, channel, _ = _rig(tmp_path)
    game.faction_leader = False
    game.faction_members = {"ITA": {"war_together": True}}
    refused = _do(channel, "diplomacy_act", action="leave_faction")
    assert not refused.ok and game.faction == "demo_faction"
    game.faction_members = {"ITA": {"war_together": False}}          # the war is over
    left = _do(channel, "diplomacy_act", action="leave_faction")
    assert left.ok and game.faction is None


def test_670_the_guard_and_the_note_say_the_screens_rule():
    plan = policy_effects.plan_diplomacy("leave_faction", None, "ITA")
    text = " ".join(str(part) for part in (plan.line, plan.unchecked))
    assert ("NOT = { any_other_country = { is_in_faction_with = ITA "
            "has_war_together_with = ITA } }") in text
    assert "penalty" not in text


def _limit(line: str):
    from hoi4_harness.fakegame import parse_script

    (entry,) = parse_script(line)
    return next(e.value for e in entry.value if e.key == "limit")
