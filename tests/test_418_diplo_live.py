"""#418 (parity audit wave 1f): diplomacy goes live. The diplomacy-screen clicks with no consent
step run as guarded effects with the game's own costs; the ones that ask the other side are
steered through the country's AI, per target; every button of the 1.20 screen has a route or a
stated reason (diplo_live.py)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import diplo_live, hooks, live_routes, mb_ops, mod_docs, modgen, tools

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
needs_install = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 1.20 install")

LIVE = ("trade_embargo", "recall_volunteers", "grant_license", "recall_attache",
        "revoke_guarantee", "diplomacy_steer")


@pytest.fixture
def fresh_routes():
    live_routes.refresh()
    yield
    live_routes.refresh()


def _ops():
    return [op for op in mb_ops.all_ops() if op.name.startswith("diplo_live.")]


def _tables(ops):
    return mb_ops.with_op_tables(mb_ops.Tables(tags=tuple(modgen.DEFAULT_TAGS)), ops)


def _leaves(name: str, tag: str = "GER") -> str:
    ops = _ops()
    op = next(o for o in ops if o.name == f"diplo_live.{name}")
    return "\n".join(mb_ops.op_tree(op, tag, _tables(ops)))


# --- clause 1: the route table -------------------------------------------------------------------


def test_418_the_route_table_lists_the_diplomacy_kinds_live(fresh_routes):
    for kind in LIVE:
        assert live_routes.route(kind) == live_routes.Live(f"diplo_live.{kind}"), kind
    assert set(LIVE) <= set(tools.kinds())
    # no button frees a subject in 1.20: release_subject stays hidden, and the module says why
    assert isinstance(live_routes.route("release_subject"), live_routes.Hidden)
    assert "release_subject" in diplo_live.__doc__ and "no button" in diplo_live.__doc__


def test_418_an_order_posts_to_its_op_with_the_country_as_its_number(fresh_routes):
    ops = _ops()
    tables = _tables(ops)
    table = {op.name: {"op": op.op, "order": op.order,
                       "args": [[a.name, a.table, a.limit, a.optional] for a in op.args_schema]}
             for op in ops}
    name, args = mb_ops.order_to_op({"name": "grant_license", "arguments": {
        "target": "ITA", "equipment": "infantry_equipment_1"}}, table)
    assert (name, args) == ("diplo_live.grant_license", {"target": "ITA"})
    number, cells = mb_ops.encode(name, args, ops, tables)
    assert cells[0] == list(diplo_live.targets()).index("ITA") + 1
    # the static index gives ITA the same number
    assert f"ITA = {{ set_variable = {{ llmb_dl_n = {cells[0]} }} }}" in diplo_live.index_text()


# --- clause 2: documented script, within the budget ----------------------------------------------


def test_418_the_country_is_carried_so_the_ops_stay_small():
    for op in _ops():
        target = next(a for a in op.args_schema if a.name == "target")
        assert target.carry, op.name
    total = sum(len(_leaves(op.name.split(".", 1)[1])) for op in _ops())
    assert total < 60_000, total          # branching on the country was 2.3 MB a country


def test_418_the_static_index_file_is_the_generated_one():
    path = MOD / diplo_live.INDEX_PATH
    assert path.read_text(encoding="utf-8") == diplo_live.index_text()


def _plan_samples():
    return [("trade_embargo", {"target": "POL"}), ("trade_embargo", {"target": "POL", "lift": True}),
            ("recall_volunteers", {"target": "SPR"}), ("recall_attache", {"target": "CHI"}),
            ("revoke_guarantee", {"target": "POL"}), ("grant_license", {"target": "ITA"}),
            *(("diplomacy_steer", {"target": "SOV", "action": a, "answer": ans})
              for a in diplo_live.STEER_ACTIONS for ans in diplo_live.ANSWERS)]


def test_418_live_leaves_plan_lines_and_steer_triggers_are_documented_script():
    extra = [(f"common/scripted_effects/zz_418_live_{op.name}.txt",
              f"zz_{op.op} = {{ {_leaves(op.name.split('.', 1)[1])} }}") for op in _ops()]
    for i, (kind, args) in enumerate(_plan_samples()):
        extra.append((f"common/scripted_effects/zz_418_plan_{i}.txt",
                      f"zz_p{i} = {{ {' '.join(diplo_live.plan_lines(kind, args, 'GER'))} }}"))
    # mod_docs does not walk common/ai_strategy: the blocks' triggers are checked as a limit
    blocks = re.findall(r"enable = \{ (.*?) \}\n", diplo_live.strategy_text("GER", ("POL",)))
    extra.append(("common/scripted_effects/zz_418_enable.txt",
                  "zz_e = { " + " ".join(f"if = {{ limit = {{ {b} }} }}" for b in blocks) + " }"))
    checker = mod_docs.check(MOD, extra=extra)
    assert checker.missing == [], checker.missing[:5]
    for word in ("send_embargo", "break_embargo", "is_embargoed_by", "has_added_tension_amount",
                 "recall_volunteers_from", "has_volunteers_amount_from", "recall_attache",
                 "has_attache_from", "is_guaranteed_by", "diplomatic_relation",
                 "every_other_country", "set_variable", "check_variable"):
        assert word in checker.used, word
    # the effect every live leaf calls first is the static mod file's
    assert diplo_live.INDEX_EFFECT in mod_docs.defined_names(
        [(diplo_live.INDEX_PATH, (MOD / diplo_live.INDEX_PATH).read_text(encoding="utf-8"))])


@needs_install
def test_418_the_steer_blocks_use_the_ai_strategy_words_the_install_has():
    doc = (INSTALL / "common" / "ai_strategy" / "_documentation.md").read_text(encoding="utf-8")
    assert "`diplo_action_desire`" in doc and "`diplo_action_acceptance`" in doc
    vanilla = "\n".join(p.read_text(encoding="utf-8-sig", errors="replace")
                        for p in (INSTALL / "common" / "ai_strategy").glob("*.txt"))
    plans = "\n".join(p.read_text(encoding="utf-8-sig", errors="replace")
                      for p in (INSTALL / "common" / "ai_strategy_plans").glob("*.txt"))
    for key in ("allowed", "enable", "abort_when_not_enabled"):
        assert re.search(rf"\b{key}\s*=", vanilla), key
    used = set(re.findall(r"target\s*=\s*([a-z_]+)", vanilla + plans))
    for action, (_what, proven) in diplo_live.STEER_ACTIONS.items():
        assert (action in used) == proven, action
    exe = (INSTALL / "hoi4.exe").read_bytes()
    for action in diplo_live.STEER_ACTIONS:     # the unproven ones are the engine's own names
        assert re.search(rb"\x00" + action.encode() + rb"\x00", exe), action


@needs_install
def test_418_the_whole_offline_install_stays_documented(tmp_path):
    from hoi4_harness import baked

    channel = baked.offline_channel(INSTALL, "GER")
    baked.use_channel("GER", channel)
    mb_ops.install_live(tmp_path, ["GER"], channel, person="POL", first=["POL"])
    text = (tmp_path / mb_ops.ops_file("GER")).read_text(encoding="utf-8")
    for op in _ops():
        assert f"check_variable = {{ llmb_mb_op = {op.op} }}" in text or \
            f"llmb_mb_op < {op.op + 1}" in text, op.name
    assert text.count(diplo_live.INDEX_EFFECT) >= len(_ops())


# --- clause 3: the game's costs and conditions are in each guard ---------------------------------


@needs_install
def test_418_the_costs_are_the_installs_defines():
    defines = (INSTALL / "common" / "defines" / "00_defines.lua").read_text(encoding="utf-8",
                                                                             errors="replace")

    def value(name):
        return float(re.search(rf"\b{name}\s*=\s*([\d.]+)", defines).group(1))

    assert value("EMBARGO_COST") == diplo_live.EMBARGO_COST
    assert value("REVOKE_EMBARGO_COST") == diplo_live.REVOKE_EMBARGO_COST
    assert value("EMBARGO_THREAT_THRESHOLD") == diplo_live.EMBARGO_THREAT_THRESHOLD
    assert value("REVOKE_GUARANTEE_COST") == diplo_live.REVOKE_GUARANTEE_COST


def _guard_and_effect(text: str, effect: str) -> tuple[str, str]:
    """(the limit of the ``if`` the effect sits in, the text from the effect on)."""
    at = text.index(effect)
    start = text.rindex("if = { limit = {", 0, at)
    return text[start:at], text[at:]


def test_418_an_embargo_charges_100_and_needs_30_tension_a_lift_is_free():
    send = diplo_live.in_target(diplo_live.embargo_inner("GER", lift=False))
    guard, rest = _guard_and_effect(send, "send_embargo = PREV")
    assert "NOT = { is_embargoed_by = GER }" in guard
    # #674: the price and threshold are the sender's, worked out before the guard
    assert "check_variable = { llmb_em_tn > -0.001 }" in guard
    assert "GER = { check_variable = { llmb_em_left > -0.01 } }" in guard
    assert "add_political_power = llmb_em_c send_embargo" in send
    send = diplo_live.embargo_before("GER") + " " + send
    assert rest.index("log = ") > 0                      # the marker is inside the same guard
    lift = diplo_live.in_target(diplo_live.embargo_inner("GER", lift=True))
    guard, _ = _guard_and_effect(lift, "break_embargo = PREV")
    assert "is_embargoed_by = GER" in guard and "political_power" not in lift


def test_418_revoke_guarantee_charges_15_and_recalls_need_something_there():
    revoke = diplo_live.in_target(diplo_live.revoke_guarantee_inner("GER"))
    guard, _ = _guard_and_effect(revoke, "diplomatic_relation")
    assert "is_guaranteed_by = GER" in guard and "has_political_power > 14.99" in guard
    assert "add_political_power = -15 diplomatic_relation = { country = PREV relation = guarantee "\
           "active = no }" in revoke
    volunteers = diplo_live.in_target(diplo_live.recall_volunteers_inner("GER"))
    guard, _ = _guard_and_effect(volunteers, "recall_volunteers_from")
    assert "has_volunteers_amount_from = { tag = GER count > 0 }" in guard
    attache = diplo_live.in_target(diplo_live.recall_attache_inner("GER"))
    guard, _ = _guard_and_effect(attache, "recall_attache = PREV")
    assert "has_attache_from = GER" in guard


def test_418_a_failed_guard_acks_2_and_a_click_acks_1_only_inside_it():
    for name in ("trade_embargo", "recall_volunteers", "recall_attache", "revoke_guarantee"):
        text = _leaves(name)
        leaves = [leaf.split("\n", 1)[1] for leaf in re.split(r"\n(?=if|else_if)", text)] \
            if text.startswith("if = { limit = { check_variable = { llmb_mb_a") else [text]
        for body in leaves:
            assert body.lstrip().startswith("set_variable = { llmb_mb_ok = 2 }"), name
            # ok=1 is set only next to the marker, in the acting country's scope, inside the
            # guard inside the country the post names
            one = body.index("GER = { set_variable = { llmb_mb_ok = 1 } }")
            assert body.index("every_other_country") < body.index("if = { limit", 0) < one
            assert body.index('log = "LLMB|v5|click|', one) > one
            assert "check_variable = { llmb_dl_n = GER.llmb_mb_a0 }" in body


def test_418_the_leaf_numbers_the_countries_before_it_looks_one_up():
    leaf = _leaves("recall_attache")
    assert leaf.index(f"{diplo_live.INDEX_EFFECT} = yes") < leaf.index("every_other_country")
    text = diplo_live.index_text()
    assert "every_country = { set_variable = { llmb_dl_n = 0 } }" in text   # stale numbers go
    numbers = [int(n) for n in re.findall(r"llmb_dl_n = (\d+) \} \} \}", text)]
    assert numbers == list(range(1, len(diplo_live.targets()) + 1))


# --- the steered actions ----------------------------------------------------------------------------


def test_418_a_steer_is_one_variable_on_the_target_so_answers_replace_each_other():
    for answer, number in (("send", 1), ("accept", 2), ("refuse", 3), ("stop", 4)):
        got = diplo_live.in_target(diplo_live.steer_inner("GER", "non_aggression_pact", answer))
        assert got.startswith(f"set_variable = {{ llmb_dl_GER_non_aggression_pact = {number} }} ")
    # stop (4) matches no block's enable
    text = diplo_live.strategy_text("GER", ("POL",))
    assert "llmb_dl_GER_non_aggression_pact = 4" not in text
    with pytest.raises(hooks.OrderError):
        hooks.ORDERS["diplomacy_steer"].fn({"target": "SOV", "action": "annex", "answer": "send"},
                                           "GER", None)
    with pytest.raises(hooks.OrderError):
        hooks.ORDERS["diplomacy_steer"].fn({"target": "GER", "action": "improve_relation",
                                            "answer": "send"}, "GER", None)
    mark = diplo_live.marker("diplomacy_steer", {"me": "GER", "action": "improve_relation",
                                                 "answer": "send"})
    assert diplo_live.plan_lines("diplomacy_steer", {"target": "sov", "action": "improve_relation",
                                                     "answer": "send"}, "GER") == [
        "if = { limit = { country_exists = SOV  } SOV = { set_variable = { "
        f"llmb_dl_GER_improve_relation = 1 }} }} {mark} }}"]


def test_418_the_strategy_file_has_one_block_per_answer_action_and_country():
    text = diplo_live.strategy_text("GER", ("POL", "GER", "SOV"))
    blocks = re.findall(r"^(llmb_dl_\w+) = \{", text, re.M)
    # send, accept, refuse per action we send; accept and refuse per request we only answer (#1028)
    per_country = 3 * len(diplo_live.STEER_ACTIONS) + 2 * len(diplo_live.REQUESTS)
    assert len(blocks) == len(set(blocks)) == per_country * 2   # not GER
    assert "llmb_dl_GER_s_non_aggression_pact_POL = {\n\tallowed = { original_tag = GER }\n" \
           "\tenable = { country_exists = POL POL = { check_variable = { " \
           "llmb_dl_GER_non_aggression_pact = 1 } } }\n\tabort_when_not_enabled = yes\n" \
           '\tai_strategy = { type = diplo_action_desire id = "POL" target = non_aggression_pact ' \
           "value = 300 }" in text
    assert 'type = diplo_action_acceptance id = "SOV" target = send_attache value = -1000000' in text
    assert diplo_live.files in hooks.MOD_FILES
    assert set(diplo_live.files(None, "GER", None, [])) == {"common/ai_strategy/llmb_GER_diplo.txt"}


def test_418_grant_license_answers_their_licence_requests_yes():
    leaf = _leaves("grant_license")
    assert "set_variable = { llmb_dl_GER_request_licensed_production = 2 }" in leaf   # accept
    assert "create_production_license" not in leaf     # no button offers a licence unasked


# --- clause 4: every button has a route or a reason ----------------------------------------------


@needs_install
def test_418_every_diplomacy_button_of_the_install_has_a_route_or_a_reason():
    loc = (INSTALL / "localisation" / "english" / "diplomacy_l_english.yml").read_text(
        encoding="utf-8-sig", errors="replace")
    keys = set(re.findall(r"^ DIPLOMACY_([A-Z_]+?)_ACTION_DESC:", loc, re.M))
    assert keys - diplo_live.NOT_BUTTONS == set(diplo_live.BUTTONS)
    known = set(tools.kinds(include_refused=True))
    for key, (route, fidelity) in diplo_live.BUTTONS.items():
        assert fidelity in ("direct", "steered", "unproven", "plan", "none"), key
        if fidelity != "none":
            assert route.split()[0] in known, (key, route)
        else:
            assert route.startswith("none"), key
    for action in diplo_live.STEER_ACTIONS:         # every steer action is some button's route
        assert any(action in route for route, _f in diplo_live.BUTTONS.values()), action


def test_418_the_model_is_told_what_the_live_route_does():
    from hoi4_harness.tools import LIVE_NOTES

    assert "100 political power before your embargo_cost_factor" in LIVE_NOTES["trade_embargo"]
    assert "licence requests" in LIVE_NOTES["grant_license"]
    assert "180-day" in LIVE_NOTES["recall_volunteers"]


def test_418_a_plan_click_sets_its_done_flag_on_the_acting_country():
    """Review: the plan's done-flag goes where the marker is (baked._done_flag); a marker inside
    the target's scope set the flag on the target, and the rule ran again every pass."""
    from hoi4_harness import baked
    from hoi4_harness import mb_ops as mb

    for kind, args in _plan_samples():
        line = " ".join(diplo_live.plan_lines(kind, args, "GER"))
        at = mb.CLICK_MARKER.search(line).start()
        assert not mb._scope_moved(line, at), (kind, line)
        flagged = baked._done_flag(line, "llmb_r_x_o1")[0]
        assert not mb._scope_moved(flagged, flagged.index("set_country_flag = llmb_r_x_o1")), kind
    guard_line = diplo_live.plan_lines("revoke_guarantee", {"target": "POL"}, "GER")[0]
    assert guard_line.startswith("if = { limit = { country_exists = POL POL = { is_guaranteed_by "
                                 "= GER GER = { has_political_power > 14.99 } } }")


def test_418_a_steer_names_only_a_country_with_steer_blocks():
    with pytest.raises(diplo_live.DiploError, match="no steer blocks"):
        diplo_live.plan_lines("diplomacy_steer", {"target": "XYZ", "action": "improve_relation",
                                                  "answer": "send"}, "GER")
    with pytest.raises(diplo_live.DiploError):
        diplo_live.plan_lines("grant_license", {"target": "XYZ"}, "GER")
    assert diplo_live.plan_lines("recall_attache", {"target": "XYZ"}, "GER")   # direct: any tag


def test_418_a_steer_carries_action_and_answer_in_the_numbers_its_tree_reads(fresh_routes):
    """The steer branches on the action inside the country loop (steer_tree), not in the op
    tree, and copies the answer's number into the variable: the cells a post carries must be the
    numbers that tree tests, and the answer's cell must be its code."""
    ops = _ops()
    tables = _tables(ops)
    tree = diplo_live.steer_tree("GER")
    assert tree.count("every_other_country") == 0
    assert tree.count("LLMB|v5|click") == len(diplo_live.ANSWERABLE)     # one per branch
    for action in ("improve_relation", "request_foreign_manpower"):
        for answer in diplo_live.ANSWERS:
            _n, cells = mb_ops.encode("diplo_live.diplomacy_steer",
                                      {"action": action, "target": "ITA", "answer": answer},
                                      ops, tables)
            assert cells[1] == list(diplo_live.targets()).index("ITA") + 1
            assert cells[2] == diplo_live.code(answer)
            assert (f"{{ limit = {{ GER = {{ check_variable = {{ llmb_mb_a0 = {cells[0]} }} }} }} "
                    f"set_variable = {{ llmb_dl_GER_{action} = GER.llmb_mb_a2 }} "
                    f"{diplo_live.marker('diplomacy_steer', {'me': 'GER'})} }}") in tree
    leaf = _leaves("diplomacy_steer")
    assert leaf.count("every_other_country") == 1          # one leaf, not one per action/answer
