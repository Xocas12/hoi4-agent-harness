"""#428 Pressing what a country can press (wave 3b): the ``surface`` op and the ``press`` kind.

The invented mod in tests/fixtures/surface_mod (on the small fixture game) runs in CI; the real
HOI4 1.20 install is read only and those tests are skipped where it is absent.
"""

from __future__ import annotations

import json
import re
import sys
import types
from pathlib import Path

import pytest

import hoi4_harness
from hoi4_harness import live_routes, mb_ops, mod_docs, surface_ops, tools
from hoi4_harness.modcontext.catalog import SurfaceCatalog
from hoi4_harness.surface_ops import PressError


def _steer_patch(monkeypatch, module) -> None:
    """Stand in for steer_patch (None: absent). ``from . import steer_patch`` reads the package
    attribute before sys.modules, so both are replaced once the real module exists (#417)."""
    monkeypatch.setitem(sys.modules, "hoi4_harness.steer_patch", module)
    if module is None:
        monkeypatch.delattr(hoi4_harness, "steer_patch", raising=False)
    else:
        monkeypatch.setattr(hoi4_harness, "steer_patch", module, raising=False)

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
BRIDGE = HERE.parent / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.fixture(scope="module")
def cat():
    return SurfaceCatalog.from_paths(GAME, [FIXTURE_MOD])


@pytest.fixture(scope="module")
def vanilla():
    if not INSTALL.exists():
        pytest.skip("HOI4 1.20 install not on this machine")
    return SurfaceCatalog.from_paths(INSTALL)


def press(cat, tag, args, kind="press"):
    item, target, row, times = surface_ops.resolve(cat, tag, kind, args)
    return surface_ops.press_script(cat, item, tag, target, row, times)


def branches(script: str) -> list[tuple[str, str]]:
    """``(failing test, label)`` of each guard branch, in order."""
    return re.findall(r"(?:if|else_if) = \{ limit = \{ NOT = \{ (.*?) \} \} log = "
                      r'"LLMB\|v5\|act\|[^"]*\|ok=0\|fail=([\w.]+)"', script)


def success(script: str) -> str:
    return script[script.rindex("else = { ") + len("else = { "):]


def _fixture_defined() -> set[str]:
    files = [(p.relative_to(FIXTURE_MOD).as_posix(), p.read_text(encoding="utf-8"))
             for p in FIXTURE_MOD.rglob("*.txt")]
    return mod_docs.defined_names(files)


# --- the route table and the order kinds -------------------------------------------------------------


def test_428_the_op_is_registered_and_its_kinds_go_live_only_once_installed(monkeypatch):
    """The op is collected; its kinds stay Hidden until the live install writes the press tree
    (a Live kind would be promised now and then fall back to the next launch, #349). With the
    routes it carries once wired, the route table lists all three as Live on the op."""
    live_routes.refresh()
    ops = {op.name: op for op in mb_ops.all_ops()}
    op = ops[surface_ops.OP_NAME]
    assert [a.name for a in op.args_schema] == ["item", "target", "times", "row"]
    assert surface_ops.ROUTES == () and mb_ops.route_kinds(op) == ()
    assert not live_routes.is_live("take_decision")
    assert {"press", "take_decision", "click_gui_button"} <= set(tools.kinds())
    monkeypatch.setattr(surface_ops, "ROUTES", surface_ops.LIVE_KINDS)
    wired = surface_ops._live_ops()
    monkeypatch.setattr(surface_ops, "LIVE_OPS", wired)
    live_routes.refresh()
    try:
        for kind in ("press", "take_decision", "click_gui_button"):
            assert live_routes.route(kind) == live_routes.Live(surface_ops.OP_NAME), kind
    finally:
        monkeypatch.undo()
        live_routes.refresh()


def test_428_the_op_leaf_is_one_call_per_country_and_ok_0_until_the_tree_matches():
    op = next(o for o in mb_ops.all_ops() if o.name == surface_ops.OP_NAME)
    text = mb_ops.dispatch_text("FIN", [op], mb_ops.Tables(tags=("FIN", "GER", "SWE")))
    assert "llmb_sf_press_FIN = yes" in text and text.count("llmb_sf_press_FIN") == 1
    # ran_body sets 1, the leaf puts back 0 (unknown): the press tree sets 2 or 1 itself
    assert re.search(r"llmb_mb_ok = 1 \}\s+set_variable = \{ llmb_mb_ok = 0 \}\s+llmb_sf_press_FIN = yes",
                     text)


# --- presses: guard clauses in order, the first failing one logged, cost, action -------------------


def test_428_decision_press_runs_guard_in_order_then_charges_then_activates(cat):
    script = press(cat, "FIN", {"item": "FIN_hold_a_vote"})
    item = cat.item("FIN", "FIN_hold_a_vote")
    assert [label for _t, label in branches(script)] == [c.label for c in item.guard]
    assert [label for _t, label in branches(script)] == ["category.allowed", "available", "cost",
                                                        "not_active"]
    assert ("AND = { has_political_power > 10 }", "available") in branches(script)
    ok = success(script)
    assert ok.index("add_political_power = -25") < ok.index("activate_decision = FIN_hold_a_vote")
    assert script.count("add_political_power") == 1
    assert '"LLMB|v5|act|tag=FIN|item=FIN_hold_a_vote|ok=1"' in ok
    assert re.search(r'log = "LLMB\|v5\|click\|sf[0-9a-f]+"', ok)


def test_428_targeted_decision_runs_target_trigger_in_the_country_scope_with_from_as_target(cat):
    """The decisions documentation: THIS = the country, FROM = the target. execute._plan_targeted
    ran target_trigger inside the target's scope; the press writes FROM as the target instead."""
    script = press(cat, "FIN", {"item": "FIN_court_a_neighbour", "target": "SWE"})
    tests = dict((label, test) for test, label in branches(script))
    # target_trigger = { FROM = { is_neighbor_of = ROOT } }: evaluated in FIN's scope
    assert tests["target_trigger"] == "AND = { SWE = { is_neighbor_of = ROOT } }"
    assert tests["available"] == "AND = { SWE = { has_government = democratic } }"
    assert tests["target_exists"] == "SWE = { exists = yes }"
    assert "activate_targeted_decision = { target = SWE decision = FIN_court_a_neighbour }" in success(script)
    assert "|target=SWE|ok=1" in success(script)
    listed = press(cat, "FIN", {"item": "FIN_court_a_listed_one", "target": "GER"})
    assert ("GER = { OR = { tag = SWE tag = GER } }", "target_in_list") in branches(listed)
    with pytest.raises(PressError, match="not one of"):
        press(cat, "FIN", {"item": "FIN_court_a_listed_one", "target": "SOV"})
    with pytest.raises(PressError, match="name a target"):
        press(cat, "FIN", {"item": "FIN_court_a_neighbour"})


def test_428_mod_gui_button_press_charges_nothing_its_effect_pays(cat):
    script = press(cat, "FIN", {"item": "FIN_council_gui.fin_call_session_click"})
    assert [label for _t, label in branches(script)] == ["category.allowed", "window.visible",
                                                        "element.visible", "click_enabled"]
    # the click effect itself takes the 20 political power: charged once, by the effect
    assert script.count("add_political_power = -20") == 1
    assert success(script).startswith("add_political_power = -20 set_country_flag = FIN_session_running "
                                      "FIN_council_refresh = yes")
    twice = press(cat, "FIN", {"item": "FIN_council_gui.fin_call_session_click", "times": 2})
    assert twice.startswith("for_loop_effect = { end = 2 ")


def test_428_list_row_button_runs_in_the_row_scope(cat):
    script = press(cat, "FIN", {"item": "FIN_council_gui.fin_member_pick_click", "row": 2})
    assert script.startswith("set_temp_variable = { llmb_sf_hit = 0 }")
    assert "for_each_scope_loop = { array = FIN_council_members break = llmb_sf_rb" in script
    assert "check_variable = { llmb_sf_k = 2 }" in script
    tests = dict((label, test) for test, label in branches(script))
    # the window's own clauses stay in the country's scope; the element's run in the row's
    assert tests["window.visible"] == "FIN = { has_country_flag = FIN_council_open }"
    assert tests["click_enabled"] == "AND = { exists = yes }"
    assert "ROOT = { set_variable = { FIN_picked_member = PREV } }" in script
    assert script.endswith('log = "LLMB|v5|act|tag=FIN|item=FIN_council_gui.fin_member_pick_click'
                           '|row=2|ok=0|fail=row" }')
    with pytest.raises(PressError, match="give row"):
        press(cat, "FIN", {"item": "FIN_council_gui.fin_member_pick_click"})


def test_428_inlay_button_press(cat):
    script = press(cat, "FIN", {"item": "fin_reform_inlay.fin_push_reform"}, kind="click_gui_button")
    assert [label for _t, label in branches(script)] == ["focus_tree", "inlay.visible", "available"]
    assert ("AND = { has_focus_tree = fin_council_tree }", "focus_tree") in branches(script)
    assert script.count("add_political_power = -50") == 1


def test_428_failing_clause_log_names_each_clause_in_order(cat):
    """Each clause is its own branch (if, else_if, ...), so exactly the first failing one logs."""
    for args in ({"item": "FIN_hold_a_vote"}, {"item": "FIN_court_a_listed_one", "target": "SWE"},
                 {"item": "fin_reform_inlay.fin_push_reform"}):
        script = press(cat, "FIN", args)
        found = branches(script)
        assert script.startswith("if = { limit = { NOT = {")
        assert script.count("else_if = {") == len(found) - 1
        assert script.count("|ok=0|fail=") == len(found)
        assert len(re.findall(r"\|ok=1\"", script)) == 1


def test_428_fire_only_once_and_cooldowns_track_the_harness_own_takes(cat):
    script = press(cat, "FIN", {"item": "FIN_once_only"})
    flag = "llmb_sf_once_FIN_FIN_once_only"
    assert (f"AND = {{ NOT = {{ has_country_flag = {flag} }} }}", "fire_only_once") in branches(script)
    assert f"set_country_flag = {flag}" in success(script)
    item = cat.item("FIN", "FIN_hold_a_vote")
    cooled = item.__class__(**{**item.__dict__, "extra": {"days_re_enable": 30, "days_remove": 10}})
    script = surface_ops.press_script(cat, cooled, "FIN")
    assert "fail=cooldown" in script
    assert "set_country_flag = { flag = llmb_sf_busy_FIN_FIN_hold_a_vote days = 40 value = 1 }" in script
    # a targeted decision keeps its records on the target
    listed = cat.item("FIN", "FIN_court_a_listed_one")
    once = listed.__class__(**{**listed.__dict__, "extra": {"fire_only_once": True}})
    script = surface_ops.press_script(cat, once, "FIN", "GER")
    assert "GER = { NOT = { has_country_flag = llmb_sf_once_FIN_FIN_court_a_listed_one } }" in script
    assert "GER = { set_country_flag = llmb_sf_once_FIN_FIN_court_a_listed_one }" in script


def test_428_refused_items_say_why_and_steered_items_go_to_the_ai(cat, monkeypatch):
    with pytest.raises(PressError, match="script value 'FIN_vote_cost'"):
        press(cat, "FIN", {"item": "FIN_priced_by_script"})
    with pytest.raises(PressError, match="has no item"):
        press(cat, "FIN", {"item": "FIN_no_such_thing"})
    with pytest.raises(PressError, match="not a decision"):
        press(cat, "FIN", {"decision_id": "fin_reform_inlay.fin_push_reform"}, kind="take_decision")
    _steer_patch(monkeypatch, None)
    with pytest.raises(PressError, match="game's AI.*steer_patch.py"):
        press(cat, "FIN", {"item": "FIN_council_continuous"})
    fake = types.SimpleNamespace(
        STEPS=("clear", "forbid", "more", "much_more", "only"),
        lookup=lambda index, kind, ident: types.SimpleNamespace(row=7),
        variable=lambda kind, row: f"llmb_w_{kind}_{row}")
    _steer_patch(monkeypatch, fake)
    script = press(cat, "FIN", {"item": "FIN_council_continuous"})
    assert script.startswith("set_variable = { llmb_w_continuous_7 = 4 }")
    assert "|ok=1|via=ai_steer|note=steered: the game's AI picks it" in script
    diplo = press(cat, "FIN", {"item": "fin_offer_council_seat", "target": "SWE"})
    assert "llmb_w_diplo_7 = 3" in diplo and "via=ai_steer" in diplo


def test_428_aliases_keep_their_old_arguments(cat):
    assert tools.validate("take_decision", {"decision_id": "FIN_hold_a_vote"}) == []
    assert tools.validate("click_gui_button", {"gui": "w", "button": "b", "row": 2}) == []
    assert tools.validate("press", {"item": "FIN_hold_a_vote", "times": 2}) == []
    old = press(cat, "FIN", {"decision_id": "FIN_hold_a_vote"}, kind="take_decision")
    assert old == press(cat, "FIN", {"item": "FIN_hold_a_vote"})
    click = press(cat, "FIN", {"gui": "FIN_council_gui", "button": "fin_call_session_click"},
                  kind="click_gui_button")
    assert click == press(cat, "FIN", {"item": "FIN_council_gui.fin_call_session_click"})


def test_428_plan_order_compiles_through_the_hooks_registry(cat):
    from hoi4_harness import hooks

    index = cat.ctx.index
    lines = hooks.ORDERS["press"].fn({"item": "FIN_hold_a_vote"}, "FIN", index)
    assert lines == [press(cat, "FIN", {"item": "FIN_hold_a_vote"})]
    with pytest.raises(ValueError):
        hooks.ORDERS["press"].fn({}, "TAG", None)


def test_428_press_tool_offers_the_country_item_list(cat, monkeypatch):
    _steer_patch(monkeypatch, types.SimpleNamespace())
    text = surface_ops.offer_text("FIN", cat)
    assert "FIN has 9 items to press (5 more are listed but cannot be pressed)" in text
    assert "FIN_court_a_listed_one (target: SWE, GER)" in text
    assert "FIN_council_gui.fin_member_pick_click (row)" in text
    assert "FIN_council_continuous (AI-steered)" in text
    assert "FIN_priced_by_script" not in text
    _steer_patch(monkeypatch, None)
    bare = surface_ops.offer_text("FIN", cat)
    assert "FIN has 7 items to press (7 more are listed but cannot be pressed)" in bare
    assert "AI-steered" not in bare
    surface_ops.bind(catalog=cat)
    try:
        spec = next(s for s in tools.order_specs("FIN") if s.name == "press")
        assert "FIN_hold_a_vote" in spec.description
    finally:
        surface_ops._BOUND["catalog"] = None


# --- the live install: the tree, the rows, the encode -----------------------------------------------


def test_428_install_writes_a_documented_tree_and_items_encode_to_their_rows(cat, tmp_path, monkeypatch):
    fake = types.SimpleNamespace(
        STEPS=("clear", "forbid", "more", "much_more", "only"),
        lookup=lambda index, kind, ident: types.SimpleNamespace(row=3),
        variable=lambda kind, row: f"llmb_w_{kind}_{row}")
    _steer_patch(monkeypatch, fake)
    op = next(o for o in mb_ops.all_ops() if o.name == surface_ops.OP_NAME)
    tables = mb_ops.Tables(tags=("FIN", "GER", "SWE"))
    mb_ops.install(tmp_path, ["FIN"], tables, [op])
    written = surface_ops.install(tmp_path, cat.ctx.index, ["FIN"], cat=cat)
    assert {p.name for p in written} >= {"llmb_surface_FIN.txt", "llmb_surface_FIN.json",
                                         "llmb_mb_tables_FIN.json"}
    rows = json.loads((tmp_path / "llmb_surface_FIN.json").read_text(encoding="utf-8"))
    assert rows["playset_hash"] == cat.playset_hash and rows["op"] == surface_ops.OP_NAME
    ids = [r["id"] for r in rows["rows"]]
    assert "FIN_priced_by_script" not in ids
    # the installed number tables now encode an order's item id to its row
    loaded, op_table = mb_ops.load_installed(tmp_path, "FIN")
    order = {"name": "press", "arguments": {"item": "FIN_court_a_listed_one", "target": "SWE"}}
    name, args = mb_ops.order_to_op(order, op_table)
    assert name == surface_ops.OP_NAME
    number, cells = mb_ops.encode_installed(name, args, loaded, op_table)
    row = ids.index("FIN_court_a_listed_one") + 1
    assert number == op.op and cells[:4] == [row, 3, 0, 0]
    text = (tmp_path / surface_ops.dispatch_file("FIN")).read_text(encoding="utf-8")
    leaf = text[text.index(f"check_variable = {{ llmb_mb_a0 = {row} }}"):]
    leaf = leaf[:leaf.index("activate_targeted_decision = { target = SWE")]
    assert "check_variable = { llmb_mb_a1 = 3 }" in leaf
    # an any-target decision goes through the target resolver (a1 -> var:FIN.llmb_sf_target)
    assert "set_variable = { llmb_sf_target = SWE }" in text
    assert "var:llmb_sf_target = { exists = yes }" in text
    assert "AND = { var:llmb_sf_target = { is_neighbor_of = ROOT } }" in text
    assert "target = var:FIN.llmb_sf_target decision = FIN_court_a_neighbour" in text
    cells = mb_ops.encode_installed(name, {"item": "FIN_council_gui.fin_member_pick_click", "row": 4,
                                           "times": 2}, loaded, op_table)[1]
    assert cells[2:4] == [2, 4]
    with pytest.raises(mb_ops.OpError):
        mb_ops.encode_installed(name, {"item": "FIN_priced_by_script"}, loaded, op_table)
    # every effect and trigger the two files use is documented (1.20) or defined
    optext = (tmp_path / mb_ops.ops_file("FIN")).read_text(encoding="utf-8")
    checker = mod_docs.check(BRIDGE, extra=[(surface_ops.dispatch_file("FIN"), text),
                                            (mb_ops.ops_file("FIN"), optext)],
                             also_defined=_fixture_defined())
    assert checker.missing == [], checker.missing[:8]
    assert surface_ops.uninstall(tmp_path)


# --- the real install (read only; skipped without it) -----------------------------------------------


def test_428_vanilla_decision_and_rom_list_row_button(vanilla):
    ger = vanilla.pressable("GER")
    plain = next(it for it in ger if it.kind == "decision" and it.fidelity == "yes"
                 and it.cost.political_power > 0)
    script = press(vanilla, "GER", {"item": plain.id})
    assert [label for _t, label in branches(script)] == [c.label for c in plain.guard]
    assert f"add_political_power = -{plain.cost.political_power:g} activate_decision = {plain.id}" in script
    rom = vanilla.item("ROM", "ROM_diplomacy_ui_container.rom_relation_background_click")
    assert rom is not None and rom.args == ("row",) and rom.row_array == "global.rom_diplomacy_partners"
    script = press(vanilla, "ROM", {"item": rom.id, "row": 3})
    assert "for_each_scope_loop = { array = global.rom_diplomacy_partners" in script
    assert "check_variable = { llmb_sf_k = 3 }" in script
    labels = [label for _t, label in branches(script)]
    assert labels[-1] == "click_enabled" and "ROM_diplo_start_improving_tier = yes" in script
    # the UI-only is_ai = no of the window is stripped (the catalog's steered verdict)
    assert "is_ai" not in script


def test_428_vanilla_press_tree_is_documented_script(vanilla, monkeypatch):
    """The harness's own script around every GER and ROM item is documented 1.20 script. The
    items' clauses and click effects are the playset's own, verbatim (the checker's vocabulary
    does not cover all of vanilla's, e.g. ``communism > 0.5``), so they are blanked here."""
    import dataclasses

    from hoi4_harness.modcontext.catalog import TARGET, Clause

    def blank(item):
        guard = tuple(Clause(c.label, f"always = yes {TARGET} = {{ exists = yes }}"
                             if TARGET in c.script else "always = yes", c.readable, c.scope)
                      for c in item.guard)
        action = item.action if item.action.startswith("activate_") else "add_stability = 0.01"
        return dataclasses.replace(item, guard=guard, action=action)

    real = surface_ops.item_table
    monkeypatch.setattr(surface_ops, "item_table", lambda cat, tag: [blank(it) for it in real(cat, tag)])
    tags = list(mb_ops.Tables.from_index(vanilla.ctx.index).tags)
    checks = []
    for tag in ("GER", "ROM"):
        text = surface_ops.dispatch_text(vanilla, tag, tags)
        checks.append((surface_ops.dispatch_file(tag), text))
        assert len(text.encode("utf-8")) < 3_000_000, tag
    checker = mod_docs.check(BRIDGE, extra=checks, also_defined=mod_docs.playset_defined(INSTALL))
    assert checker.missing == [], checker.missing[:8]


def test_428_plan_done_flag_of_a_list_row_press_lands_on_the_country(cat):
    """baked._done_flag puts the rule's done flag right before the click marker: in a list row's
    scope the marker sits inside ``FIN = { ... }``, so the flag is the country's, not the row's."""
    from hoi4_harness import baked

    script = press(cat, "FIN", {"item": "FIN_council_gui.fin_member_pick_click", "row": 2})
    body, _done = baked._done_flag(script, "llmb_done_x")
    assert re.search(r'FIN = \{ set_country_flag = llmb_done_x log = "LLMB\|v5\|click\|sf[0-9a-f]+" \}',
                     body)


def test_428_a_target_inside_another_scope_is_qualified(cat):
    script = "OR = { $TARGET$ = { has_war = no } ROM = { $TARGET$ = { exists = yes } } }"
    out = surface_ops._substitute(script, "var:FIN.llmb_sf_target")
    assert out == ("OR = { var:llmb_sf_target = { has_war = no } "
                   "ROM = { var:FIN.llmb_sf_target = { exists = yes } } }")
    nested = surface_ops._substitute("$TARGET$ = { exists = yes }", "var:FIN.llmb_sf_target", nested=True)
    assert nested == "var:FIN.llmb_sf_target = { exists = yes }"


def test_428_a_live_repeat_that_fails_later_acks_ok_2(cat):
    item = cat.item("FIN", "FIN_hold_a_vote")
    live = surface_ops.guarded(item, "FIN", live=True)
    assert live.count("set_temp_variable = { llmb_sf_tb = 1 } FIN = { set_variable = { llmb_mb_ok = 2 } }") \
        == len(item.guard)
    assert "FIN = { set_variable = { llmb_mb_ok = 1 } }" in success(live)
