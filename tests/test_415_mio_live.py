"""#415 (parity audit wave 1c): the MIO orders go live through per-country tables."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import air_navy, baked, hooks, industry_save, live_routes, mb_ops, mio, tools
from hoi4_harness.identifiers import Playset

GAME = Path(r"C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KINDS = ("unlock_mio_trait", "prefer_mio_trait", "attach_mio_policy")

ORGS = {
    "SOV_organization.txt": """SOV_tank_org = {
	allowed = { original_tag = SOV }
	equipment_type = { mio_cat_eq_all_light_tank }
	trait = { token = t_root name = t_root }
	trait = { token = t_left any_parent = { t_root } mutually_exclusive = { t_right } }
	trait = { token = t_right any_parent = { t_root } mutually_exclusive = { t_left } }
	trait = { token = t_deep any_parent = { t_left } }
}
""",
    "GER_organization.txt": """GER_works_org = {
	allowed = { OR = { tag = GER AND = { tag = ITA has_dlc = "By Blood Alone" } } }
	trait = { token = g_one name = g_one }
}
""",
    "00_generic_organization.txt": """generic_org = {
	allowed = { NOT = { OR = { original_tag = GER original_tag = SOV } } }
	trait = { token = x_one name = x_one }
}
""",
}

POLICIES = """mio_policy_a = {
	allowed = { always = yes }
}
mio_policy_b = {
	allowed = { always = yes }
	ai_will_do = { base = 3 }
}
"""


def _index(tmp_path):
    root = tmp_path / "game"
    folder = root / "common/military_industrial_organization"
    (folder / "organizations").mkdir(parents=True)
    (folder / "policies").mkdir(parents=True)
    for name, text in ORGS.items():
        (folder / "organizations" / name).write_text(text, encoding="utf-8")
    (folder / "policies" / "_general_policies.txt").write_text(POLICIES, encoding="utf-8")
    (folder / "policies" / "_documentation.md").write_text("# not = { a policy }\n", encoding="utf-8")
    return SimpleNamespace(playset=Playset.from_paths(root), tags={"SOV", "GER", "ITA"}, states={})


@pytest.fixture
def bound(tmp_path):
    index = _index(tmp_path)
    mio.bind_index(index)
    yield index
    mio.bind_index(None)


@pytest.fixture
def fresh_routes():
    live_routes.refresh()
    yield
    live_routes.refresh()


def test_415_the_three_kinds_are_live_mio_ops_and_offered_while_live(fresh_routes):
    assert live_routes.route("unlock_mio_trait") == live_routes.Live("mio.unlock_mio_trait")
    assert live_routes.route("prefer_mio_trait") == live_routes.Live("mio.unlock_mio_trait")
    assert live_routes.route("attach_mio_policy") == live_routes.Live("mio.attach_mio_policy")
    offered = {spec.name for spec in tools.order_specs("GER", live=True)}
    assert set(KINDS) <= offered
    # The order a model writes becomes the op's arguments unchanged (mio, trait/policy, clear).
    assert mb_ops.order_to_op({"name": "prefer_mio_trait", "arguments": {
        "mio": "SOV_tank_org", "trait": "t_deep"}}) == ("mio.unlock_mio_trait",
                                                        {"mio": "SOV_tank_org", "trait": "t_deep"})


def test_415_a_countrys_table_holds_only_the_mios_it_can_have(bound):
    lib = mio.library(bound)
    assert mio.allowed_tags(lib, "GER_works_org") == ({"GER", "ITA"}, set())
    assert mio.allowed_tags(lib, "generic_org") == (set(), {"GER", "SOV"})
    assert mio.tag_mios(lib, "SOV") == ("SOV_tank_org",)
    assert mio.tag_mios(lib, "GER") == ("GER_works_org",)
    assert mio.tag_mios(lib, "ITA") == ("GER_works_org", "generic_org")      # a foreign MIO too
    assert mio.tag_mios(lib, "ENG") == ("generic_org",)


def _dispatch(tag: str):
    ops = mb_ops.collect_domain_ops(["mio"])
    tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
    return ops, tables, mb_ops.dispatch_text(tag, ops, tables)


def test_415_the_live_leaf_loops_the_flag_up_to_the_traits_row(bound):
    ops, tables, text = _dispatch("SOV")
    assert "not generated" not in text and "refused every combination" not in text
    # Leaves only for SOV's MIO: three per op (no clear, clear=no, clear=yes).
    assert "GER_works_org" not in text and "generic_org" not in text
    assert text.count("for_loop_effect = { end = llmb_mb_a1 value = llmb_mb_i") == 2 * 3
    # The leaf: per-row guard, then the first pass sets the flag and every later one adds 1. The
    # guard and the passes are SOV's scripted triggers and effects (out of the 12 MB dispatch).
    assert ("if = { limit = { llmb_mio_SOV_t1 = yes } if = { limit = { check_variable = { llmb_mb_i = 0 } } "
            "llmb_mio_SOV_ts1 = yes llmb_r1 = yes log = ") in text
    assert "else = { llmb_mio_SOV_ta1 = yes }" in text and "else = { llmb_mio_SOV_pa1 = yes }" in text
    script = mio.live_script_files(bound, "SOV")
    triggers = script["common/scripted_triggers/llmb_mio_live_SOV.txt"]
    effects = script["common/scripted_effects/llmb_mio_live_SOV.txt"]
    assert set(re.findall(r"(?m)^(llmb_mio_\w+) = ", triggers)) == {"llmb_mio_SOV_t1", "llmb_mio_SOV_p1"}
    # A live trait order also drops the plan's preferences of the MIO: the latest order wins.
    assert ("llmb_mio_SOV_ts1 = { every_military_industrial_organization = { limit = { "
            "is_military_industrial_organization = SOV_tank_org } set_mio_flag = { flag = llmb_live "
            "value = 1 } clr_mio_flag = llmb_pref_t_deep clr_mio_flag = llmb_pref_t_left "
            "clr_mio_flag = llmb_pref_t_right clr_mio_flag = llmb_pref_t_root } }") in effects
    assert ("llmb_mio_SOV_ta1 = { every_military_industrial_organization = { limit = { "
            "is_military_industrial_organization = SOV_tank_org } modify_mio_flag = { flag = llmb_live "
            "value = 1 } } }") in effects
    assert ("llmb_mio_SOV_pc1 = { every_military_industrial_organization = { limit = { "
            "is_military_industrial_organization = SOV_tank_org } clr_mio_flag = llmb_pol } }") in effects
    # The guard is per row: only this MIO's own traits (rows 2-5, not g_one or x_one), each while
    # it and the traits exclusive with it are not taken; policies only where has_mio_policy allows.
    assert ("AND = { check_variable = { llmb_mb_a1 = 3 } any_military_industrial_organization = { "
            "is_military_industrial_organization = SOV_tank_org is_mio_available = yes NOT = { "
            "is_mio_trait_completed = t_left } NOT = { is_mio_trait_completed = t_right } } }") in triggers
    trait_rows = set(re.findall(r"check_variable = \{ llmb_mb_a1 = (\d+) \} any_military_industrial_"
                                r"organization = \{ is_military_industrial_organization = SOV_tank_org "
                                r"is_mio_available = yes NOT", triggers))
    assert trait_rows == {"2", "3", "4", "5"}
    assert ("AND = { check_variable = { llmb_mb_a1 = 2 } any_military_industrial_organization = { "
            "is_military_industrial_organization = SOV_tank_org is_mio_available = yes has_mio_policy = "
            "mio_policy_b } }") in triggers
    # They are installed with the other live MIO files.
    assert set(script) <= set(mio.live_mod_files(bound, "SOV"))
    # The trait travels as its row in the sorted trait table: the loop count.
    assert mio.trait_table(mio.library(bound)) == ("g_one", "t_deep", "t_left", "t_right", "t_root",
                                                   "x_one")
    op, cells = mb_ops.encode("mio.unlock_mio_trait", {"mio": "SOV_tank_org", "trait": "t_deep"},
                              ops, tables)
    assert cells[1] == 2 == mio.row(mio.trait_table(mio.library(bound)), "t_deep")
    # ... and the organisation file weighs t_deep's path on llmb_live = 2.
    org = mio.live_mod_files(bound, "SOV")[
        "common/military_industrial_organization/organizations/SOV_organization.txt"]
    assert org.count(f"modifier = {{ factor = 1000 {mio.flag_is('llmb_live', 2)} NOT = {{ "
                     "is_mio_trait_completed = t_deep } }") == 3
    # A policy likewise: its row, which the patched policy file weighs on.
    _op, cells = mb_ops.encode("mio.attach_mio_policy", {"mio": "SOV_tank_org", "policy": "mio_policy_b"},
                               ops, tables)
    assert cells[1] == 2
    policy = mio.live_mod_files(bound, "SOV")[
        "common/military_industrial_organization/policies/_general_policies.txt"]
    assert f"modifier = {{ add = 100 {mio.flag_is('llmb_pol', 2)} }}" in policy
    assert "_documentation.md" not in " ".join(mio.live_mod_files(bound, "SOV"))
    # Each leaf acks ok=1 only past the guard (the marker is inside it), ok=2 otherwise.
    assert re.search(r"llmb_r1 = yes log = \"LLMB\|v5\|click\|e[0-9a-f]{10}\"", text)


def test_415_ger_gets_no_leaf_for_a_soviet_mio(bound):
    _ops, _tables, text = _dispatch("GER")
    assert "SOV_tank_org" not in text and "GER_works_org" in text


def test_415_without_a_playset_the_ops_exist_but_compile_no_leaf(fresh_routes):
    mio.bind_index(None)
    saved = air_navy._LIVE_INDEX[0]
    air_navy._LIVE_INDEX[0] = None
    try:
        ops = mb_ops.collect_domain_ops(["mio"])
        assert [o.name for o in ops] == ["mio.attach_mio_policy", "mio.unlock_mio_trait"]
        text = mb_ops.dispatch_text("SOV", ops, mb_ops.with_op_tables(mb_ops.Tables(), ops))
        assert text.count("refused every combination") == 2
    finally:
        air_navy._LIVE_INDEX[0] = saved


def test_415_install_live_binds_the_playset_the_tables_come_from(tmp_path, monkeypatch):
    """mb_ops.install_live binds the channel's index (air_navy's) before it collects the ops, and
    the MIO ops build their tables from it."""
    index = _index(tmp_path)
    mio.bind_index(None)
    saved = air_navy._LIVE_INDEX[0]
    air_navy._LIVE_INDEX[0] = None
    seen = {}

    def tables(_index, tag, **_kw):
        return mb_ops.Tables(tags=("GER", "SOV")), {"province": []}

    def install(_mod_dir, _tags, _tables, ops, **_kw):
        seen["ops"] = {o.name: o for o in ops}
        return []

    monkeypatch.setattr(mb_ops, "live_tables", tables)
    monkeypatch.setattr(mb_ops, "install", install)
    try:
        mb_ops.install_live(tmp_path / "mod", ["SOV"], SimpleNamespace(index=index),
                            modules=["mio"])
    finally:
        air_navy._LIVE_INDEX[0] = saved
    op = seen["ops"]["mio.unlock_mio_trait"]
    assert dict(op.tables)["mio.unlock_mio_trait.mio"] == ("GER_works_org", "SOV_tank_org", "generic_org")
    assert op.repeat == "trait" and op.routes == ("unlock_mio_trait", "prefer_mio_trait")


def test_415_plan_orders_reach_the_countrys_own_mio_guarded(tmp_path):
    index = _index(tmp_path)
    line, = mio.attach_mio_policy({"mio": "SOV_tank_org", "policy": "mio_policy_b"}, "SOV", index)
    assert line.startswith("if = { limit = { any_military_industrial_organization = { "
                           "is_military_industrial_organization = SOV_tank_org is_mio_available = yes "
                           "has_mio_policy = mio_policy_b } } ")
    assert "set_mio_flag = { flag = llmb_pol value = 2 }" in line and "mio:" not in line
    line, = mio.unlock_mio_trait({"mio": "SOV_tank_org", "trait": "t_deep"}, "SOV", index)
    # t_deep is open only while neither it nor anything exclusive with it is taken (none here).
    assert "NOT = { is_mio_trait_completed = t_deep } } }" in line
    line, = mio.unlock_mio_trait({"mio": "SOV_tank_org", "trait": "t_left"}, "SOV", index)
    assert "NOT = { is_mio_trait_completed = t_left } NOT = { is_mio_trait_completed = t_right }" in line
    # In a plan, the rule's done-flag goes in front of the marker, in the country's scope.
    plan = {"rules": [{"id": "r1", "do": [{"name": "attach_mio_policy", "arguments": {
        "mio": "SOV_tank_org", "policy": "mio_policy_b"}}]}]}
    compiled = baked.compile_plan(plan, "SOV", SimpleNamespace(index=index))
    assert not compiled.refused, compiled.refused
    effects = compiled.files[baked.effects_file("SOV")]
    assert re.search(r"value = 2 \} \} set_country_flag = \S+ log = \"LLMB\|v5\|click\|", effects)


SAVE = """HOI4txt
date="1939.1.1.12"
player="SOV"
countries={
	SOV={
		production={
			industrial_organisations={
				SOV_tank_org={
					id={ id=44 type=79 }
					research_bonus=0.1
					funds=10
					size=1
					points=0
					allowed_policies={
						mio_policy_a
						mio_policy_b
					}
					flags={
						llmb_live={
							value=2
							date=1939.1.1.12
						}
						llmb_pol={
							value=1
						}
					}
				}
			}
		}
	}
}
"""


def test_415_the_view_reads_back_the_standing_orders(tmp_path):
    index = _index(tmp_path)
    save = tmp_path / "save.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    industry_save._CACHE.clear()
    out = mio.mio_view(hooks.ViewContext(index, "SOV", "GER", save, None), "SOV_tank_org")
    assert out["live_trait_order"] == "t_deep"
    assert out["policy_order"] == "mio_policy_a"
    assert out["research_bonus"] == 0.1


# --- against the 1.20 install ------------------------------------------------------------------

_STRUCTURE = {"if", "else", "else_if", "limit", "NOT", "AND", "OR", "flag", "value", "end", "base",
              "factor", "add", "modifier", "ai_will_do", "token", "override_trait", "start"}


def _keywords(text: str) -> set[str]:
    text = re.sub(r"#[^\n]*", "", re.sub(r'"[^"]*"', '""', text))
    return {w for w in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:=|>|<)", text)
            if w not in _STRUCTURE and not w.startswith("llm")}


@pytest.mark.skipif(not (GAME / "documentation").is_dir(), reason="needs the HOI4 install")
def test_415_every_effect_and_trigger_the_mio_orders_write_is_documented_in_1_20():
    docs = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                     for p in (GAME / "documentation").glob("*.md"))
    headings = set(re.findall(r"(?m)^## (\w+)", docs))
    index = SimpleNamespace(playset=Playset.from_paths(GAME), tags=set(), states={})
    mio.bind_index(index)
    try:
        ops = mb_ops.collect_domain_ops(["mio"])
        tables = mb_ops.with_op_tables(mb_ops.Tables(), ops)
        live = mb_ops.dispatch_text("GER", ops, tables)
    finally:
        mio.bind_index(None)
    lib = mio.library(index)
    henschel = "GER_henschel_organization"
    assert henschel in mio.tag_mios(lib, "GER") and "SOV_tula_arms_plant_organization" not in \
        mio.tag_mios(lib, "GER")
    trait = sorted(lib.tree(henschel))[0]
    plan = " ".join(mio.prefer_mio_trait({"mio": henschel, "trait": trait}, "GER", index)
                    + mio.attach_mio_policy({"mio": henschel,
                                             "policy": "mio_policy_general_ruthless_contracts"},
                                            "GER", index))
    words = _keywords(live) | _keywords(plan) | _keywords("\n".join(
        mio.live_script_files(index, "GER").values()))
    assert {"for_loop_effect", "modify_mio_flag", "set_mio_flag", "clr_mio_flag", "has_mio_policy",
            "every_military_industrial_organization", "any_military_industrial_organization",
            "is_military_industrial_organization", "is_mio_available", "check_variable"} <= words
    # #1285: the guards copy each trait's own visible/available blocks (FROM written as owner,
    # a scope vanilla's own available blocks use 63 times); their words are the game's, not ours
    copied = _keywords(" ".join(mio.conditions_text(t) for token in mio.tag_mios(lib, "GER")
                                for t in lib.tree(token).values()))
    assert "owner" in copied
    missing = sorted(w for w in words - copied if w not in headings)
    assert not missing, missing
    # The patched files add only documented triggers on top of the game's own text.
    patched = mio.live_mod_files(index, "GER")
    ours = [m for m in re.findall(r"modifier = \{[^{}]*(?:\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}[^{}]*)*\}",
                                  " ".join(patched.values())) if "llmb_" in m]
    assert ours
    added = _keywords(" ".join(ours))
    assert not sorted(w for w in added if w not in headings)
    # GER's MIO ops stay small: leaves are its MIOs times clear, not times every trait.
    assert len(live) < 1_500_000, len(live)
    assert live.count("for_loop_effect = {") == 2 * 3 * len(mio.tag_mios(lib, "GER"))
