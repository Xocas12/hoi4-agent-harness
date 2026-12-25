"""#459: the live ops and the generated mod files.

(5) mod_docs reads ``collection`` and ``original_tag_to_check`` as the parameters the 1.20
documentation shows (triggers_documentation.md:1295, :1392), so the 45 faction goals they kept
out are in the live faction file; (7) collect_domain_ops keeps the tables a LiveOp brings; (8a) a
subdoctrine with more than one matching track goes to an empty one first, not to "the first
matching track" set_sub_doctrine's simple form picks (effects_documentation.md:7781-7784);
(8b) an idea_tags category defined twice counts once; (8c) politics_live leaves compile against
the index its tables were read from.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

from hoi4_harness import baked, baked_effects, mb_ops, mod_docs, policy_effects, politics_live
from hoi4_harness.mb_ops import Arg, LiveOp

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def _missing(text: str) -> list[str]:
    checker = mod_docs.Checker(mod_docs.load_snapshot(), set())
    checker.file("common/scripted_triggers/t.txt", f"t = {{ {text} }}")
    return sorted({k for _r, k, _w in checker.missing})


# --- (5) mod_docs ------------------------------------------------------------------------------


def test_459_collection_and_original_tag_to_check_are_iterator_parameters():
    assert _missing("any_collection_element = { collection = { input = game:scope operators = "
                    "{ faction_members controlled_states } name = X } count = 3 is_core_of = PREV }") == []
    assert _missing("all_collection_elements = { collection = { input = game:scope } "
                    "is_core_of = PREV }") == []
    assert _missing("any_country_with_original_tag = { original_tag_to_check = GER "
                    "NOT = { has_government = democratic } }") == []
    # still unknown where no iterator takes them, and a typo inside one is still caught
    assert _missing("collection = { input = game:scope }") == ["collection"]
    assert _missing("any_owned_state = { original_tag_to_check = GER }") == ["original_tag_to_check"]
    assert _missing("any_collection_element = { collection = { } is_cor_of = PREV }") == ["is_cor_of"]


def test_459_the_45_goals_are_in_the_live_faction_file():
    text = (MOD / "common/scripted_effects/llm_bridge_faction.txt").read_text(encoding="utf-8")
    assert "which the game's documentation does not list" not in text
    for goal in ("faction_goal_control_malta", "faction_goal_control_suez_canal",
                 "faction_goal_disarm_aggression_central_powers"):
        assert f"add_faction_goal = {goal} set_variable" in text, goal
    checker = mod_docs.check(MOD)
    assert [m for m in checker.missing if "faction" in m[0]] == []


# --- (7) collect_domain_ops --------------------------------------------------------------------


def test_459_collect_domain_ops_keeps_the_tables_a_liveop_brings(monkeypatch):
    module = types.ModuleType("hoi4_harness.fake459")
    module.LIVE_OPS = [LiveOp("pick", (Arg("thing", "fake459.things"),), lambda tag, args: "",
                              order="pick", tables=(("fake459.things", ("a", "b")),))]
    monkeypatch.setitem(sys.modules, "hoi4_harness.fake459", module)
    (op,) = mb_ops.collect_domain_ops(["fake459"])
    assert op.tables == (("fake459.things", ("a", "b")),)
    tables = mb_ops.with_op_tables(mb_ops.Tables(), [op])
    assert tables.extra["fake459.things"] == ("a", "b")


def test_459_an_op_table_of_the_same_name_replaces_the_schema_one(monkeypatch):
    module = types.ModuleType("hoi4_harness.fake459b")
    module.LIVE_OPS = [LiveOp("pick", {"type": "object", "properties": {
        "thing": {"type": "string", "enum": ["x"]}}}, lambda tag, args: "", order="pick",
        tables=(("fake459b.pick.thing", ("x", "y")),))]
    monkeypatch.setitem(sys.modules, "hoi4_harness.fake459b", module)
    (op,) = mb_ops.collect_domain_ops(["fake459b"])
    assert op.tables == (("fake459b.pick.thing", ("x", "y")),)


# --- (8a) the subdoctrine's track ----------------------------------------------------------------


KNOWN = {
    "special_forces_quality": {"kind": "grand", "folder": "special_forces", "tracks":
                               ["special_forces_first", "special_forces_second"]},
    "mobile_warfare": {"kind": "grand", "folder": "land", "tracks": ["infantry", "armor"]},
    "marines_1": {"kind": "sub", "tracks": ["special_forces_first", "special_forces_second"]},
    "mobile_infantry": {"kind": "sub", "tracks": ["infantry"]},
}


def test_459_a_multi_track_subdoctrine_goes_to_an_empty_track_first():
    effect = baked_effects.doctrine_effect("marines_1", KNOWN)
    assert effect == (
        "if = { limit = { has_doctrine = special_forces_quality NOT = { has_subdoctrine_in_track = "
        "special_forces_first } } set_sub_doctrine = { sub_doctrine = marines_1 folder = "
        "special_forces track = 0 } } else_if = { limit = { has_doctrine = special_forces_quality "
        "NOT = { has_subdoctrine_in_track = special_forces_second } } set_sub_doctrine = { "
        "sub_doctrine = marines_1 folder = special_forces track = 1 } } "
        "else = { set_sub_doctrine = marines_1 }")
    # one matching track: the simple form is that track already
    assert baked_effects.doctrine_effect("mobile_infantry", KNOWN) == "set_sub_doctrine = mobile_infantry"
    assert baked_effects.doctrine_effect("mobile_warfare", KNOWN) == "set_grand_doctrine = mobile_warfare"


def test_459_the_committed_politics_file_places_marines_in_a_free_track():
    text = (MOD / politics_live.EFFECTS_FILE).read_text(encoding="utf-8")
    block = text.split("llm_bridge_pl_doctrine_marines_1 = {", 1)[1].split("\n}\n", 1)[0]
    assert "NOT = { has_subdoctrine_in_track = special_forces_second } } set_sub_doctrine = { " \
           "sub_doctrine = marines_1 folder = special_forces track = 1 }" in block
    assert "navy_experience = -60" in block


# --- (8b) slot capacity ------------------------------------------------------------------------------


def _index(tmp_path, files: dict[str, str]):
    paths = []
    for name, text in sorted(files.items()):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        paths.append(path)
    playset = types.SimpleNamespace(layered=lambda folder: list(paths))
    return types.SimpleNamespace(playset=playset)


GOVERNMENT = ("idea_categories = { government = { character_slot = political_advisor "
              "character_slot = political_advisor character_slot = political_advisor } "
              "military_staff = { character_slot = army_chief } }")


def test_459_a_category_a_mod_defines_again_counts_once(tmp_path):
    index = _index(tmp_path, {"00_idea.txt": GOVERNMENT, "zz_mod_idea.txt": (
        "idea_categories = { government = { character_slot = political_advisor "
        "character_slot = political_advisor character_slot = political_advisor "
        "character_slot = political_advisor } }")})
    assert policy_effects.slot_capacity(index) == {"political_advisor": 4, "army_chief": 1}
    alone = _index(tmp_path, {"00_idea.txt": GOVERNMENT})
    assert policy_effects.slot_capacity(alone) == {"political_advisor": 3, "army_chief": 1}


# --- (8c) one index for tables and leaves -----------------------------------------------------------


def test_459_politics_leaves_compile_against_the_table_index(monkeypatch):
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    fix = Path(__file__).parent / "fixtures" / "modctx" / "game"
    bound = IdentifierIndex.build(Playset.from_paths(fix))
    other = types.SimpleNamespace(index=object())
    monkeypatch.setitem(baked._CHANNELS, "SWE", other)
    politics_live.bind_index(bound)
    try:
        channel = politics_live._channel("SWE")
        assert channel is not other and channel.index is bound
        same = types.SimpleNamespace(index=bound)
        monkeypatch.setitem(baked._CHANNELS, "SWE", same)
        assert politics_live._channel("SWE") is same
    finally:
        politics_live.bind_index(None)

