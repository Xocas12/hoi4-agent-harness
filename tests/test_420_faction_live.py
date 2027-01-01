"""#420 (parity audit wave 1e): the faction screen's buttons go live, behind the screen's own
conditions, and a rule change is steered so the game's AI pays its faction initiative."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import faction_detail as F
from hoi4_harness import hooks, live_routes, mb_ops, mod_docs, modgen

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
KINDS = ("add_faction_goal", "kick_from_faction", "dismantle_faction", "faction_initiative_priority",
         "set_faction_rule")
#: Effects that would make a faction change free or skip the other side's answer.
FREE_MAKERS = ("set_faction_rule =", "add_to_faction", "create_faction", "add_faction_initiative",
               "add_faction_goal_slot", "set_faction_leader")


def committed(rel: str) -> str:
    return (MOD / rel).read_text(encoding="utf-8")


def faction_ops() -> dict[str, mb_ops.LiveOp]:
    return {op.name.split(".", 1)[1]: op for op in mb_ops.collect_domain_ops(["faction_detail"])}


def tables() -> mb_ops.Tables:
    ops = faction_ops().values()
    return mb_ops.with_op_tables(mb_ops.Tables(tags=("GER", "ITA", "HUN"),
                                               extra={"ai.targets": tuple(modgen.DEFAULT_TAGS)}), ops)


@pytest.fixture
def fresh_routes():
    live_routes.refresh()
    yield
    live_routes.refresh()


def test_420_the_route_table_lists_the_five_faction_kinds_live(fresh_routes):
    for kind in KINDS:
        assert live_routes.route(kind) == live_routes.Live(f"faction_detail.{kind}"), kind
        assert live_routes.text(kind).startswith("live:"), kind
    # each op's arguments fit the mailbox (none was dropped as plan-only)
    assert set(faction_ops()) == set(KINDS)
    table = mb_ops.op_table(faction_ops().values())
    examples = {"add_faction_goal": {"goal": "faction_goal_one_germany"},
                "kick_from_faction": {"target": "HUN"}, "dismantle_faction": {"confirm": True},
                "faction_initiative_priority": {"spend_on": "program", "value": 5},
                "set_faction_rule": {"rule": "joining_rule_same_ideology", "level": "prefer"}}
    for kind, arguments in examples.items():
        op, args = mb_ops.order_to_op({"name": kind, "arguments": arguments}, table)
        assert op == f"faction_detail.{kind}" and args == arguments, kind
        mb_ops.encode(op, args, list(faction_ops().values()), tables())


def test_420_a_live_post_encodes_and_its_leaf_is_one_call():
    ops, t = list(faction_ops().values()), tables()
    goal = sorted(F.live_goals())[0]
    number, args = mb_ops.encode("faction_detail.add_faction_goal", {"goal": goal}, ops, t)
    assert number == faction_ops()["add_faction_goal"].op and args[0] == F.GOALS_120.index(goal) + 1
    mb_ops.encode("faction_detail.faction_initiative_priority", {"spend_on": "program", "value": 10},
                  ops, t)
    mb_ops.encode("faction_detail.dismantle_faction", {"confirm": True}, ops, t)
    mb_ops.encode("faction_detail.set_faction_rule",
                  {"rule": "joining_rule_same_ideology", "level": "prefer"}, ops, t)
    with pytest.raises(mb_ops.OpError):
        mb_ops.encode("faction_detail.faction_initiative_priority", {"spend_on": "program",
                                                                     "value": 11}, ops, t)
    with pytest.raises(mb_ops.OpError):
        mb_ops.encode("faction_detail.add_faction_goal", {"goal": "faction_goal_made_up"}, ops, t)
    by = faction_ops()
    assert by["add_faction_goal"].effect_body("GER", {"goal": goal}) == f"llm_bridge_add_{goal} = yes"
    assert by["kick_from_faction"].effect_body("GER", {"target": "HUN"}) == "llm_bridge_kick_HUN = yes"
    with pytest.raises(hooks.OrderError):
        by["kick_from_faction"].effect_body("GER", {"target": "GER"})
    with pytest.raises(hooks.OrderError):
        by["dismantle_faction"].effect_body("GER", {"confirm": "no"})
    assert "dismantle_faction = yes" in by["dismantle_faction"].effect_body("GER", {"confirm": "yes"})
    assert by["set_faction_rule"].effect_body("GER", {"rule": "joining_rule_same_ideology",
                                                      "level": "avoid"}) == \
        "llm_bridge_rule_avoid_joining_rule_same_ideology = yes"
    left_out = sorted(set(F.GOALS_120) - F.live_goals())
    if left_out:
        with pytest.raises(hooks.OrderError):
            by["add_faction_goal"].effect_body("GER", {"goal": left_out[0]})


def test_420_the_leaves_are_small_and_never_make_a_change_free():
    t = tables()
    text = mb_ops.dispatch_text("GER", list(faction_ops().values()), t)
    assert "not generated" not in text and "refused every" not in text
    # the per-country file has a 12 MB budget and was at 11.80 MB (#349): these five stay small
    assert len(text.encode("utf-8")) < 120_000, len(text)
    for rel in (F.EFFECTS_FILE, F.TRIGGERS_FILE):
        body = "\n".join(line.split("#", 1)[0] for line in committed(rel).splitlines())
        for token in FREE_MAKERS:
            assert token not in body, (rel, token)
    for token in FREE_MAKERS:
        assert token not in "\n".join(line.split("#", 1)[0] for line in text.splitlines()), token
    # every leaf answers the mailbox: the effects set ok=2 first and ok=1 only where they acted
    effects = committed(F.EFFECTS_FILE)
    rules = re.findall(r"^(llm_bridge_rule_\w+) = \{\n\tset_variable = \{ llmb_fr_\w+ = -?\d \}\n"
                       r"\tset_variable = \{ llmb_mb_ok = 2 \}\n\tif = \{ limit = \{ [^\n]+ \} "
                       r"set_variable = \{ llmb_mb_ok = 1 \} \}\n\}", effects, re.M)
    assert len(rules) == 3 * len(F.RULES_120)
    assert "llm_bridge_rule_prefer_joining_rule_same_ideology = {\n\tset_variable = { " \
           "llmb_fr_joining_rule_same_ideology = 1 }\n\tset_variable = { llmb_mb_ok = 2 }\n\tif = { " \
           "limit = { is_faction_leader = yes NOT = { has_active_rule = joining_rule_same_ideology } }" \
        in effects
    for block in re.finditer(r"^(llm_bridge_(?:add|kick)_\w+) = \{\n(.*?)\n\}", effects, re.M | re.S):
        lines = block.group(2).splitlines()
        assert lines[0].strip() == "set_variable = { llmb_mb_ok = 2 }", block.group(1)
        if block.group(1).startswith("llm_bridge_add_"):     # #486: the term is counted first
            assert re.fullmatch(r"\tllm_bridge_faction_count_\w+ = yes", lines.pop(1)), block.group(1)
        assert re.fullmatch(r"\tif = \{ limit = \{ is_faction_leader = yes .*\} "
                            r"(add_faction_goal|remove_from_faction) = \w+ set_variable = \{ "
                            r"llmb_mb_ok = 1 \} log = \"LLMB\|v5\|click\|e[0-9a-f]+\" \}", lines[1]), lines[1]


def test_420_a_goal_is_added_behind_its_visible_available_and_a_free_term_slot():
    effects = committed(F.EFFECTS_FILE)
    triggers = committed(F.TRIGGERS_FILE)
    assert "FROM" not in "\n".join(line.split("#", 1)[0] for line in effects.splitlines())
    for term, goals in F.GOAL_TERMS_120.items():
        # #486: the term's unfinished goals are counted in an effect, against the slots
        assert f"{F.term_trigger(term)} = {{\n\tcheck_variable = {{ llmb_fg_n < llmb_fg_cap }}\n}}" \
            in triggers
        block = effects[effects.index(f"{F.term_count(term)} = {{"):]
        block = block[:block.index("\n}\n")]
        for goal in goals:
            assert (f"has_faction_goal = {goal} NOT = {{ has_completed_faction_goal = "
                    f"{goal} }}") in block
    for goal in F.live_goals():
        line = re.search(rf"^llm_bridge_add_{goal} = \{{\n.*\n.*\n(.*)\n", effects, re.M).group(1)
        term = next(t for t, goals in F.GOAL_TERMS_120.items() if goal in goals)
        assert f"{F.term_trigger(term)} = yes NOT = {{ has_faction_goal = {goal} }}" in line
        assert f"add_faction_goal = {goal}" in line
    # a goal only one country sees keeps that check (vanilla: FROM = { original_tag = GER })
    one = re.search(r"^llm_bridge_add_faction_goal_one_germany = \{\n.*\n.*\n(.*)\n", effects, re.M)
    assert one and "ROOT = { original_tag = GER }" in one.group(1)
    # every goal the table offers is either live or named with the reason it is not
    for goal in F.GOALS_120:
        assert goal in F.live_goals() or f"# - {goal}: " in effects, goal


def test_420_a_member_is_removed_only_as_the_dismissal_rules_allow():
    triggers = committed(F.TRIGGERS_FILE)
    block = triggers[triggers.index(f"{F.DISMISS_TRIGGER} = {{"):]
    assert "NOT = { has_active_rule = dismissal_rule_world_tension }" in block
    # the diplomacy screen's other refusals: a subject, and the game rule
    assert block.startswith(f"{F.DISMISS_TRIGGER} = {{\n\tis_subject = no\n\tNOT = {{ has_game_rule = "
                            "{ rule = allow_kick_faction option = BLOCKED } }\n")
    assert ("AND = { has_active_rule = dismissal_rule_offensive_war "
            "has_offensive_war_without_friend = ROOT }") in block
    effects = committed(F.EFFECTS_FILE)
    assert ("llm_bridge_kick_HUN = {\n\tset_variable = { llmb_mb_ok = 2 }\n\tif = { limit = { "
            "is_faction_leader = yes is_in_faction_with = HUN HUN = { "
            "llm_bridge_faction_may_dismiss = yes } } remove_from_faction = HUN") in effects
    for tag in modgen.DEFAULT_TAGS:
        assert f"llm_bridge_kick_{tag} = {{" in effects, tag


def test_420_the_committed_files_are_documented_script():
    files = [(rel, committed(rel)) for rel in (F.EFFECTS_FILE, F.TRIGGERS_FILE)]
    leaves = mb_ops.dispatch_text("GER", list(faction_ops().values()), tables())
    checker = mod_docs.check(MOD, extra=[("common/scripted_effects/llm_bridge_mb_ops_GER.txt", leaves)])
    assert checker.missing == [], checker.missing[:5]
    for rel, text in files:
        body = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
        assert body.count("{") == body.count("}"), rel
    for word in ("add_faction_goal", "remove_from_faction", "has_faction_goal",
                 "has_completed_faction_goal", "has_active_rule", "is_faction_leader",
                 "is_in_faction_with", "dismantle_faction"):
        assert word in mod_docs.load_snapshot(), word


def test_420_set_faction_rule_steers_the_rules_ai_will_do():
    sample = ("rule_a = {\n\ttype = joining_rules\n\tai_will_do = {\n\t\tbase = 0\n\t}\n}\n"
              "rule_b = {\n\ttype = dismissal_rules\n\tai_will_do = { base = 1 }\n"
              "\tdismiss_member_trigger = { has_offensive_war_without_friend = FROM }\n"
              "\tai_will_do = { base = 0 }\n}\nrule_c = {\n\ttype = member_rules\n}\n"
              "rule_d = {\n\tai_will_do = {\n\t\tbase = 0 # no weight\n\t}\n}\n")
    once = F.patch_rules(sample)
    assert F.patch_rules(once) == once                     # a second install does not stack
    assert once.count("check_variable = { llmb_fr_rule_a > 0 }") == 1
    assert F._strip_injected(once) == sample
    assert once.count("check_variable = { llmb_fr_rule_b > 0 }") == 2       # both blocks
    assert "llmb_fr_rule_c" not in once                    # no ai_will_do: left alone
    # a comment on the block's last line: the terms go on their own line, not into the comment
    assert "base = 0 # no weight\n\t\tmodifier = { add = 1000 check_variable = { llmb_fr_rule_d" in once
    assert "modifier = { add = 1000 check_variable = { llmb_fr_rule_a > 0 } } modifier = { factor = 0 " \
           "check_variable = { llmb_fr_rule_a < 0 } }" in once
    assert once.replace("\t", "").count("{") == once.count("}")
    assert F.set_faction_rule({"rule": "joining_rule_same_ideology", "level": "prefer"}, "GER",
                              None) == ["set_variable = { llmb_fr_joining_rule_same_ideology = 1 }"]
    with pytest.raises(hooks.OrderError):
        F.set_faction_rule({"rule": "joining_rule_same_ideology", "level": "now"}, "GER", None)
    with pytest.raises(hooks.OrderError):
        F.set_faction_rule({"rule": "goals_only_faction_leader", "level": "prefer"}, "GER", None)
    assert "set_faction_rule" in hooks.ORDERS and "set_faction_rule" not in F.REFUSED


def test_420_the_rule_files_are_written_with_the_plan(tmp_path):
    root = tmp_path / "game"
    rules = root / "common" / "factions" / "rules"
    (rules / "groups").mkdir(parents=True)
    (rules / "joining_rules.txt").write_text(
        "joining_rule_x = {\n\ttype = joining_rules\n\tai_will_do = { base = 2 }\n}\n", encoding="utf-8")
    (rules / "groups" / "rule_groups.txt").write_text("rule_group_x = { rules = { joining_rule_x } }\n",
                                                       encoding="utf-8")
    index = SimpleNamespace(playset=SimpleNamespace(
        layered=lambda folder, pattern="*.txt": sorted((root / folder).rglob(pattern))))
    out = F.rule_steer_files(index, "GER", {}, [])
    assert list(out) == ["common/factions/rules/joining_rules.txt"]
    text = out["common/factions/rules/joining_rules.txt"]
    # owned by no country: one country's uninstall must not take another's steer away
    assert text.startswith(hooks.patched_header("faction_detail", F.SHARED))
    (tmp_path / "mod" / "common").mkdir(parents=True)
    (tmp_path / "mod" / "common" / "x.txt").write_text(text, encoding="utf-8")
    assert hooks.owned_files(tmp_path / "mod", "GER") == []
    assert "llmb_fr_joining_rule_x > 0" in text
    # bound to that playset, the order checks the rule exists and can be steered
    F.bind_index(index)
    try:
        F.set_faction_rule({"rule": "joining_rule_x", "level": "prefer"}, "GER", None)
        with pytest.raises(hooks.OrderError):
            F.set_faction_rule({"rule": "joining_rule_same_ideology", "level": "prefer"}, "GER", None)
    finally:
        F.bind_index(None)


def test_420_the_view_offers_the_live_buttons_and_the_steer_for_create_and_invite():
    assert "set_ai_directive ally" in F.REFUSED["create_faction"]
    assert "set_ai_directive ally" in F.REFUSED["invite_to_faction"]
    assert "add_to_faction skips" in F.REFUSED["invite_to_faction"]
    assert set(F.WEIGHTS) >= set(range(1, 11))
    assert F.faction_initiative_priority({"spend_on": "program", "value": 7.6}, "GER", None)[0] \
        .count("value = 8 }") == 1


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_420_the_tables_and_the_committed_files_match_the_install():
    index = SimpleNamespace(playset=SimpleNamespace(
        layered=lambda folder, pattern="*.txt": sorted((INSTALL / folder).rglob(pattern))))
    defs = F.faction_defs(index)
    for term, goals in F.GOAL_TERMS_120.items():
        assert set(goals) == {g for g, d in defs["goals"].items() if d["category"] == term}, term
    assert set(F.RULES_120) == {r for r, d in defs["rules"].items() if d["ai"]}
    for rel, text in F.mod_texts(INSTALL).items():
        assert committed(rel) == text, f"{rel}: regenerate with faction_detail.mod_texts"


def test_420_the_generator_on_a_small_install(tmp_path):
    """mod_texts without the real install (CI): goal conditions with FROM read as ROOT, a game
    scripted trigger inlined, an unknown keyword left out with the reason, a rule's three steers."""
    root = tmp_path / "game"
    goals = root / "common" / "factions" / "goals"
    rules = root / "common" / "factions" / "rules"
    for folder in (goals, rules, root / "common" / "scripted_triggers", root / "common" / "country_tags"):
        folder.mkdir(parents=True)
    (root / "common" / "country_tags" / "00_countries.txt").write_text("GER = x\nHUN = y\n", encoding="utf-8")
    (root / "common" / "scripted_triggers" / "t.txt").write_text(
        "is_big = { num_of_factories > 50 }\n", encoding="utf-8")
    (goals / "g.txt").write_text(
        "faction_goal_one_germany = { category = short_term visible = { FROM = { original_tag = GER } } "
        "available = { is_big = yes } }\n"
        "faction_goal_a_great_fortress = { category = short_term visible = { made_up_trigger = yes } }\n",
        encoding="utf-8")
    (rules / "r.txt").write_text("joining_rule_same_ideology = { type = joining_rules "
                                 "ai_will_do = { base = 1 } }\n"
                                 "dismissal_rule_x = { type = dismissal_rules ai_will_do = { base = 0 } "
                                 "dismiss_member_trigger = { has_offensive_war_without_friend = FROM } }\n",
                                 encoding="utf-8")
    files = F.mod_texts(root)
    effects, triggers = files[F.EFFECTS_FILE], files[F.TRIGGERS_FILE]
    assert ("if = { limit = { is_faction_leader = yes llm_bridge_faction_short_term_slot_free = yes NOT = { "
            "has_faction_goal = faction_goal_one_germany } ROOT = { original_tag = GER } AND = { "
            "num_of_factories > 50 } } add_faction_goal = faction_goal_one_germany") in effects
    assert "llm_bridge_add_faction_goal_a_great_fortress = {" not in effects
    assert "# - faction_goal_a_great_fortress: its conditions use made_up_trigger" in effects
    assert "AND = { has_active_rule = dismissal_rule_x has_offensive_war_without_friend = ROOT }" in triggers
    for level in F.RULE_LEVELS:
        assert f"llm_bridge_rule_{level}_joining_rule_same_ideology = {{" in effects
    assert "llm_bridge_kick_HUN = {" in effects and "llm_bridge_kick_GER = {" in effects


@pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
def test_420_the_real_rule_files_patch_and_round_trip():
    index = SimpleNamespace(playset=SimpleNamespace(
        layered=lambda folder, pattern="*.txt": sorted((INSTALL / folder).rglob(pattern))))
    out = F.rule_steer_files(index, "GER", {}, [])
    assert len(out) == 9
    for rel, text in out.items():
        original = (INSTALL / rel).read_text(encoding="utf-8-sig")
        body = text.split("\n", 1)[1]
        assert F._strip_injected(body) == original.replace("\r\n", "\n") or \
            F._strip_injected(body) == original, rel
        assert F.patch_rules(body) == body, rel
        stripped = "\n".join(line.split("#", 1)[0] for line in body.splitlines())
        assert stripped.count("{") == stripped.count("}"), rel
    joined = "".join(out.values())
    for rule in F.RULES_120:
        assert f"llmb_fr_{rule} > 0" in joined, rule
