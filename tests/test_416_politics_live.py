"""#416 (parity audit wave 1a): hire_advisor, fire_advisor, set_occupation_law and set_doctrine go
live through per-country tables (politics_live.LIVE_OPS), with the costs and conditions the game's
screens enforce, and the same script the launch plan compiles."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import air_navy, baked, baked_effects, live_routes, mb_ops, mod_docs, policy_effects
from hoi4_harness import politics_live as P

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
needs_game = pytest.mark.skipif(not INSTALL.exists(), reason="needs the HOI4 install (read only)")
KINDS = ("hire_advisor", "fire_advisor", "set_occupation_law", "set_doctrine",
         "take_spirit")  # #1551


def test_416_the_four_kinds_are_live_from_their_own_module():
    live_routes.refresh()
    try:
        for kind in KINDS:
            assert live_routes.route(kind) == live_routes.Live(f"politics_live.{kind}"), kind
            assert live_routes.is_live(kind)
        # derived, not hand-listed: live_routes.py still has its old Hidden entries, and loses
        assert isinstance(live_routes.HIDDEN["hire_advisor"], live_routes.Hidden)
        assert "politics_live" in mb_ops.domain_modules()
    finally:
        live_routes.refresh()


def test_416_unbound_tables_hold_a_placeholder_and_no_leaf_is_written(monkeypatch):
    monkeypatch.setattr(air_navy, "_LIVE_INDEX", [None])
    monkeypatch.setattr(baked, "_CHANNELS", {})
    P.bind_index(None)
    ops = {op.name: op for op in mb_ops.collect_domain_ops(["politics_live"])}
    assert set(ops) == {f"politics_live.{k}" for k in KINDS}
    hire = ops["politics_live.hire_advisor"]
    tables = mb_ops.with_op_tables(mb_ops.Tables(), [hire])
    assert tables.table("politics_live.hire_advisor.advisor_id") == (P.NONE,)
    assert mb_ops.op_tree(hire, "GER", tables) == []
    with pytest.raises(ValueError):
        hire.effect_body("GER", {"advisor_id": P.NONE})


def test_416_the_slot_test_counts_the_other_candidates_against_the_slot():
    assert policy_effects.slot_free_trigger("army_chief", 1, []) == ""          # cannot be full
    got = policy_effects.slot_free_trigger("army_chief", 1, ["b", "a", "a"])
    assert got == "NOT = { count_triggers = { amount = 1 has_idea = a has_idea = b } }"
    assert policy_effects.slot_free_trigger("political_advisor", 3, ["a", "b"]) == ""
    assert policy_effects.slot_free_trigger(None, 3, ["a", "b", "c"]) == ""
    plan = policy_effects.plan_advisor("x", "GER_x", "x_tok", 50, {}, "GER", slot_free=got)
    assert got in plan.line and "add_political_power = -50" in plan.line
    assert not any("whether the slot is free" in u for u in plan.unchecked)
    old = policy_effects.plan_advisor("x", "GER_x", "x_tok", 50, {}, "GER")
    assert any("whether the slot is free" in u for u in old.unchecked)


def test_416_a_subdoctrine_needs_a_grand_doctrine_that_opens_its_track_and_no_xor(tmp_path):
    from types import SimpleNamespace

    root = tmp_path / "common" / "doctrines"
    for folder in ("grand_doctrines", "subdoctrines/special", "folders"):
        (root / folder).mkdir(parents=True)
    (root / "grand_doctrines" / "g.txt").write_text(
        "sf_grand = {\n folder = special_forces\n xp_cost = 50\n xp_type = army\n"
        " tracks = { first second }\n}\nother = {\n folder = land\n xp_cost = 100\n xp_type = army\n"
        " tracks = { infantry }\n visible = { has_dlc = \"No Step Back\" }\n}\n")
    (root / "subdoctrines" / "special" / "s.txt").write_text(
        "mountaineers_1 = {\n track = { first second }\n xp_cost = 25\n xp_type = army\n"
        " xor = { mountaineers_2 }\n}\norphan = {\n track = nowhere\n xp_cost = 25\n xp_type = army\n}\n")
    (root / "folders" / "f.txt").write_text(
        "special_forces = {\n allowed = { has_dlc = \"Arms Against Tyranny\" }\n}\n")

    class Playset:
        game_dir = tmp_path

        def layered(self, folder):
            return sorted((tmp_path / folder).rglob("*.txt"))

    index = SimpleNamespace(playset=Playset(), tags=None)
    sub = baked_effects.compile_order("set_doctrine", {"doctrine": "mountaineers_1"}, "GER", index)[0]
    assert "OR = { has_doctrine = sf_grand }" in sub
    assert "NOT = { has_doctrine = mountaineers_2 }" in sub
    assert 'has_dlc = "Arms Against Tyranny"' in sub                 # the folder's allowed
    assert "has_army_experience > 24.99" in sub and "army_experience = -25" in sub
    grand = baked_effects.compile_order("set_doctrine", {"doctrine": "other"}, "GER", index)[0]
    assert 'has_dlc = "No Step Back"' in grand                        # its visible block
    with pytest.raises(baked_effects.OrderError, match="no grand doctrine opens"):
        baked_effects.compile_order("set_doctrine", {"doctrine": "orphan"}, "GER", index)


# --- on the 1.20 playset ------------------------------------------------------------------------


def shared(name: str, rel: str = P.EFFECTS_FILE) -> str:
    """One block of the committed politics mod files."""
    text = (MOD / rel).read_text(encoding="utf-8")
    start = text.index(f"\n{name} = {{") + 1
    return text[start:text.index("\n}\n", start) + 2]


@pytest.fixture(scope="module")
def ger():
    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    channel = baked.offline_channel(INSTALL, "GER")
    baked.use_channel("GER", channel)
    P.bind_index(channel.index)
    ops = mb_ops.collect_domain_ops(["politics_live"])
    tables = mb_ops.with_op_tables(mb_ops.Tables.from_index(channel.index), ops)
    text = mb_ops.dispatch_text("GER", ops, tables)
    yield {"channel": channel, "ops": {op.name: op for op in ops}, "tables": tables, "text": text}
    P.bind_index(None)


@needs_game
def test_416_ger_gets_leaves_for_its_own_names_only(ger):
    hire = ger["ops"]["politics_live.hire_advisor"]
    own = P.own_advisors("GER")
    foreign = sorted(P.own_advisors("ENG") - own)[0]
    with pytest.raises(ValueError, match="not one of GER's advisors"):
        hire.effect_body("GER", {"advisor_id": foreign})
    leaf = mb_ops._leaf(hire, "GER", {"advisor_id": "GER_albert_kesselring"})
    # one call per leaf (the 12 MB budget); the body is the committed mod's, written once
    assert leaf.strip().endswith("llm_bridge_pl_hire_albert_kesselring = yes") and len(leaf) < 80, leaf
    assert "has_political_power" not in leaf        # the guard is the effect's, not the dispatch's
    body = shared("llm_bridge_pl_hire_albert_kesselring")
    # the slot (air_chief: one place) must have room, the cost is tested and charged, the role's
    # idea token is hired, and the mailbox is answered 2 unless the guard holds
    assert "llm_bridge_pl_slot_free_air_chief = yes" in body
    # the price is the slot's (#487): base 100 times one plus air_chief_cost_factor
    assert "llmb_adv_c = 100 } llm_bridge_pl_price_air_chief = yes" in body
    assert "check_variable = { llmb_adv_left > -0.01 }" in body and "llm_bridge_pl_pay = yes" in body
    assert "activate_advisor = albert_kesselring" in body and "NOT = { has_idea = albert_kesselring }" in body
    assert body.index("llmb_mb_ok = 2") < body.index("if = {") < body.index("llmb_mb_ok = 1")
    slot = shared("llm_bridge_pl_slot_free_air_chief", P.TRIGGERS_FILE)
    assert "check_variable = { llmb_pl_sn < 1 }" in slot
    # #1152: the slot counts the country's own characters' ideas, has_idea only behind
    # has_character (a foreign role's idea is "not a valid Idea" to the game)
    counted = body.index("llm_bridge_pl_slot_count_air_chief = yes")
    assert counted < body.index("llm_bridge_pl_slot_free_air_chief")
    count = shared("llm_bridge_pl_slot_count_air_chief")
    assert ("if = { limit = { has_character = GER_hermann_goring } if = { limit = { has_idea = goering "
            "GER_hermann_goring = { is_hired_as_advisor = yes } } "
            "add_to_temp_variable = { llmb_pl_sn = 1 } } }") in count
    sub = shared("llm_bridge_pl_doctrine_armored_spearhead")
    assert "OR = { has_doctrine = " in sub and "set_sub_doctrine = armored_spearhead" in sub
    text = ger["text"]
    assert "not generated" not in text and "refused every combination" not in text
    for kind, least, word in (("hire_advisor", 30, "llm_bridge_pl_hire_"),
                              ("fire_advisor", 30, "llm_bridge_pl_fire_"),
                              ("set_doctrine", 50, "llm_bridge_pl_doctrine_"),
                              ("set_occupation_law", 5, "click|")):
        op = ger["ops"][f"politics_live.{kind}"]
        lines = mb_ops.op_tree(op, "GER", ger["tables"])
        assert "\n".join(lines).count(word) >= least, kind
    # a few hundred bytes a leaf at most: GER's four ops stay small
    assert len(text.encode("utf-8")) < 80_000, len(text)


@needs_game
def test_416_the_generated_ops_are_documented_script(ger):
    checker = mod_docs.check(MOD, extra=[(mb_ops.ops_file("GER"), ger["text"])],
                             also_defined=mod_docs.playset_defined(INSTALL))
    assert checker.missing == [], checker.missing[:5]
    for word in ("activate_advisor", "deactivate_advisor", "set_sub_doctrine",
                 # the default law: where_available since rehearsal 8 (#416)
                 "set_grand_doctrine", "has_doctrine", "army_experience",
                 "set_occupation_law_where_available",
                 "has_idea", "has_army_experience"):
        assert word in checker.used, word
    # #1152: no trigger tests another country's advisor idea (the slot is counted in an effect)
    triggers = (MOD / P.TRIGGERS_FILE).read_text(encoding="utf-8")
    assert "count_triggers" not in triggers and "has_idea =" not in triggers.split("\n\n", 1)[1]
    assert "has_character" in checker.used


@needs_game
def test_416_what_the_tables_cannot_carry_fails_the_encode_and_is_never_dropped(ger, tmp_path):
    mb_ops.install(tmp_path, ["GER"], ger["tables"], list(ger["ops"].values()))
    tables, op_table = mb_ops.load_installed(tmp_path, "GER")

    def encode(order):
        name, args = mb_ops.order_to_op(order, op_table)
        return mb_ops.encode_installed(name, args, tables, op_table)

    op, numbers = encode({"name": "hire_advisor", "arguments": {"advisor_id": "GER_albert_kesselring"}})
    assert op == op_table["politics_live.hire_advisor"]["op"] and numbers[0] > 0
    encode({"name": "set_occupation_law", "arguments": {"law": "martial_law_occupation"}})
    encode({"name": "set_doctrine", "arguments": {"doctrine": "new_mobile_warfare"}})
    for order in ({"name": "set_occupation_law", "arguments": {"law": "martial_law_occupation",
                                                               "occupied": "POL"}},
                  {"name": "set_occupation_law", "arguments": {"law": "martial_law_occupation",
                                                               "state": "10"}},
                  {"name": "hire_advisor", "arguments": {"advisor_id": "albert_kesselring"}}):
        with pytest.raises(mb_ops.OpError):
            encode(order)


@needs_game
def test_416_posts_ack_ok_1_when_the_guard_holds_and_ok_2_when_it_does_not(ger, tmp_path):
    from hoi4_harness.fakememgame import FakeGame
    from memgame_helpers import session, session_ready

    mod = tmp_path / "mod"
    mb_ops.install(mod, ["GER"], ger["tables"], list(ger["ops"].values()))
    extra = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("GER"), mb_ops.DISPATCH_TAGS_FILE)]
    extra.append((MOD / P.EFFECTS_FILE).read_text(encoding="utf-8"))
    game = FakeGame(("GER",), seed=7, extra_texts=extra, rate=2.0)
    game.vm.load((MOD / P.TRIGGERS_FILE).read_text(encoding="utf-8"), triggers=True)
    game.advance(2)
    s = session(game, ("GER",), tmp_path / "run", mod_dir=mod)
    session_ready(game, s)
    ger_vm = game.vm.countries["GER"]

    def post(name, **args):
        return s.deliver_order("GER", {"name": name, "arguments": args}).ok

    # the doctrine costs 100 army experience: refused at 0, taken and charged at 150
    assert post("set_doctrine", doctrine="new_mobile_warfare") == 2
    assert "new_mobile_warfare" not in ger_vm.doctrines
    ger_vm.xp["army"] = 150
    assert post("set_doctrine", doctrine="new_mobile_warfare") == 1
    assert "new_mobile_warfare" in ger_vm.doctrines and ger_vm.xp["army"] == 50
    assert post("set_doctrine", doctrine="new_mobile_warfare") == 2        # held already
    # the air chief's slot is full (Goering): refused, nothing spent
    ger_vm.pp = 500
    ger_vm.characters.add("GER_hermann_goring")
    ger_vm.hired.add("GER_hermann_goring")
    ger_vm.ideas.add("goering")
    assert post("hire_advisor", advisor_id="GER_albert_kesselring") == 2
    assert ger_vm.pp == 500 and not ger_vm.advisors
    ger_vm.ideas.discard("goering")
    ger_vm.pp = 50                                                          # costs 100
    assert post("hire_advisor", advisor_id="GER_albert_kesselring") == 2
    ger_vm.pp = 100                                                         # exactly enough
    assert post("hire_advisor", advisor_id="GER_albert_kesselring") == 1
    assert ger_vm.advisors == {"albert_kesselring"} and ger_vm.pp == 0
    ger_vm.pp = 400
    assert post("hire_advisor", advisor_id="GER_albert_kesselring") == 2   # hired already
    assert post("fire_advisor", advisor_id="GER_albert_kesselring") == 1
    assert not ger_vm.advisors and ger_vm.pp == 400                         # firing is free
    assert post("fire_advisor", advisor_id="GER_albert_kesselring") == 2   # not hired
    assert post("set_occupation_law", law="martial_law_occupation") == 1
    assert ger_vm.occupation_law == "martial_law_occupation"
    assert game.vm.unknown == []


@needs_game
def test_416_the_committed_files_are_what_the_install_gives(ger):
    for rel, text in P.mod_texts(INSTALL, ger["channel"].index).items():
        assert (MOD / rel).read_text(encoding="utf-8") == text, f"{rel}: regenerate with " \
            "python -m hoi4_harness.politics_live <game dir>"


def test_416_every_leaf_name_is_defined_by_the_committed_mod():
    names = P.shared_names()
    assert len([n for n in names if n.startswith("llm_bridge_pl_hire_")]) > 3000
    assert P.doctrine_effect("new_mobile_warfare") in names
    triggers = (MOD / P.TRIGGERS_FILE).read_text(encoding="utf-8")
    for slot in ("political_advisor", "high_command", "army_chief", "navy_chief", "air_chief", "theorist"):
        assert f"{P.slot_trigger(slot)} = {{" in triggers, slot
