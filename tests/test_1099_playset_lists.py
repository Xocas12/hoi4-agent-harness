"""#1099: the bridge mod's lists of country tags, ideologies, strategic regions and faction goals
come from the session's playset, not from vanilla.

The fixture (tests/fixtures/kx_playset) is a tiny conversion mod in the shape of KaiserreduX: it
replace_paths country_tags (RUS instead of SOV; no YUG or RAJ), ideologies (totalist,
syndicalist, paternal_autocrat), map/strategicregions (regions 1 and 200 only) and the faction
goals and rules. The vanilla tests need the 1.20 install; the KaiserreduX one also needs the
Workshop copy and HOI4_REAL_FILES=1 (both read only).
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

import pytest

from hoi4_harness import (
    air_navy,
    diplo_live,
    faction_detail,
    modgen,
    party_watch,
    playset_static,
    projects_raids,
)
from hoi4_harness import playset_vocab as V
from hoi4_harness.identifiers import IdentifierIndex, Mod, Playset

ROOT = Path(__file__).resolve().parents[1]
MOD = ROOT / "mod" / "llm_bridge"
FIX = ROOT / "tests" / "fixtures" / "kx_playset"
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
KX = Path(os.environ.get("HOI4_KX_DIR") or
          "C:/Program Files (x86)/Steam/steamapps/workshop/content/394360/2076426030")
needs_game = pytest.mark.skipif(not (GAME / "common" / "country_tags").is_dir(),
                                reason="needs the 1.20 install")


@pytest.fixture
def fixture_playset():
    playset = Playset(FIX / "game", [Mod.load(FIX / "mod")])
    yield playset
    modgen.use_playset_tags(None)


@pytest.fixture
def vanilla_fixture():
    return V.of(Playset(FIX / "game", []))


def _generated(playset, tmp_path: Path) -> Path:
    """The fixture's playset files, written the way an install writes them (no politics: it
    needs a full install's characters)."""
    vocab = V.of(playset)
    tags = sorted(vocab.tags)
    modgen.write_playset_tags(tmp_path, tags)
    files = {diplo_live.INDEX_PATH: diplo_live.index_text(tags),
             projects_raids.RAID_LADDER_FILE: projects_raids.mod_texts(tags)[projects_raids.RAID_LADDER_FILE],
             party_watch.EFFECT_FILE: party_watch.mod_text(
                 vocab.ideologies, (MOD / party_watch.EFFECT_FILE).read_text(encoding="utf-8")),
             diplo_live.strategy_file("GER"): diplo_live.strategy_text("GER"),
             **faction_detail.mod_texts(FIX / "game", playset), **air_navy.static_files(playset)}
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    return tmp_path


def test_1099_vocab_respects_replace_path(fixture_playset):
    vocab = V.of(fixture_playset)
    assert vocab.tags == {"GER", "FRA", "RUS", "ENG"}
    assert vocab.ideologies == ("totalist", "syndicalist", "paternal_autocrat")
    assert vocab.regions == {"1", "200"} and vocab.sea == {"200"}
    assert vocab.faction_ids == {"faction_goal_rule_the_waves", "dismissal_rule_ideology_not_totalist",
                                 "faction_goal_RUS_restore_1925_borders", "call_to_war_rule_any_country"}


def test_1099_generated_files_name_nothing_the_playset_lacks(fixture_playset, vanilla_fixture, tmp_path):
    out = _generated(fixture_playset, tmp_path)
    assert V.check(out, V.of(fixture_playset), vanilla_fixture) == []
    text = V._COMMENT.sub("", "\n".join(p.read_text(encoding="utf-8") for p in out.rglob("*.txt")))
    for name in ("= YUG", "_YUG", "= SOV", "has_government = communism", "@democratic",
                 "faction_goal_align_china", "dismissal_rule_ideology_not_democratic", "id = 248"):
        assert name not in text, name


def test_1099_check_reports_the_committed_vanilla_files(fixture_playset, vanilla_fixture):
    """The negative side: the committed (vanilla) files name what the fixture lacks, and the check
    says which file, kind and name."""
    problems = V.check(MOD, V.of(fixture_playset), vanilla_fixture)
    seen = {(p.file, p.kind, p.name) for p in problems}
    assert ("common/scripted_effects/llm_bridge_diplo.txt", "tag", "YUG") in seen
    assert ("common/scripted_effects/llm_bridge_raid_ladder.txt", "tag", "RAJ") in seen
    assert ("common/scripted_effects/llm_bridge_party_watch.txt", "ideology", "fascism") in seen
    assert any(p.kind == "region" and p.file.endswith("llm_bridge_air_regions.txt") for p in problems)
    assert any(p.kind == "faction goal or rule" for p in problems)


def test_1099_numbers_stay_where_vanilla_put_them(fixture_playset):
    """A country the playset lacks leaves its number unused: the live ops number countries by the
    vanilla list (diplo_live.targets, the slot table), so the rest keep theirs."""
    tags = sorted(V.tags(fixture_playset))
    vanilla_index = diplo_live.index_text()
    playset_index = diplo_live.index_text(tags)
    for line in playset_index.splitlines():
        if "llmb_dl_n" in line:
            assert line in vanilla_index
    assert "YUG =" in vanilla_index and "YUG =" not in playset_index
    slots = modgen.mailbox_slots(modgen.slot_tags(tags), tags)
    for line in slots.splitlines():
        if "tag = " in line and line.split("tag = ")[1][:3] in modgen.MB_SLOT_TAGS:
            vanilla = modgen.mailbox_slots()
            assert line.replace("\tif = ", "\telse_if = ") in vanilla or line in vanilla
    assert "tag = SOV" in modgen.mailbox_slots() and "tag = SOV" not in slots


def test_1099_pick_file_calls_only_ladders_that_exist(fixture_playset):
    tags = sorted(V.tags(fixture_playset))
    modgen.use_playset_tags(tags)
    ladder = projects_raids.mod_texts(tags)[projects_raids.RAID_LADDER_FILE]
    pick = projects_raids.pick_text((), {}, ("FRA", "SOV", "GER"))
    called = {w for w in pick.split() if w.startswith("llm_bridge_raid_ladder_")}
    assert called == {"llm_bridge_raid_ladder_FRA", "llm_bridge_raid_ladder_GER"}
    assert all(f"{c} = {{" in ladder for c in called)
    assert "llm_bridge_raid_ladder_SOV" not in ladder


def test_1099_party_watch_logs_the_playset_ideologies():
    committed = (MOD / party_watch.EFFECT_FILE).read_text(encoding="utf-8")
    assert party_watch.mod_text(V.VANILLA_IDEOLOGIES, committed) == committed
    text = party_watch.mod_text(("totalist", "syndicalist"), committed)
    assert "party_popularity_100@totalist" in text and "@fascism" not in text
    assert "|p_totalist=[?llmb_pw_i1]|p_syndicalist=[?llmb_pw_i2]|" in text
    r = party_watch.parse("LLMB|v5|pw|tag=GER|of=FRA|maj=1|rul=2|p_totalist=10|p_syndicalist=90|el=-1"
                          "|name=Commune")
    assert r["ruling"] == "syndicalist" and r["shares"] == {"totalist": 10, "syndicalist": 90}
    assert party_watch.pie(r) == "totalist 10%, syndicalist 90%"


def test_1099_foreign_names_for_a_generator_filter(fixture_playset):
    vocab = V.names_only(fixture_playset)
    assert V.foreign("has_government = communism original_tag = YUG tag = GER # SOV", vocab) == [
        "YUG", "communism"]


@needs_game
def test_1099_vanilla_playset_output_is_byte_identical():
    index = IdentifierIndex.build(Playset(GAME, []))
    try:
        out = playset_static.texts(index)
    finally:
        modgen.use_playset_tags(None)
    assert len(out) >= 11
    for rel, text in out.items():
        assert (MOD / rel).read_text(encoding="utf-8") == text, rel
    assert V.check(MOD, V.of(index.playset), V.of(index.playset)) == []


@pytest.mark.skipif(not (os.environ.get("HOI4_REAL_FILES") and (KX / "descriptor.mod").is_file()
                         and (GAME / "common").is_dir()),
                    reason="needs HOI4_REAL_FILES=1, the 1.20 install and KaiserreduX from the Workshop")
def test_1099_kaiserredux_install_names_nothing_it_lacks(tmp_path):
    index = IdentifierIndex.build(Playset(GAME, [Mod.load(KX)]))
    mod = tmp_path / "llm_bridge"
    shutil.copytree(MOD, mod)
    try:
        modgen.write_probe(mod, index)      # writes the pick file too (P9: a launch without a session)
    finally:
        modgen.use_playset_tags(None)
        faction_detail.bind_mod_dir(None)
    problems = V.check(mod, V.of(index.playset), V.of(Playset(GAME, [])))
    assert problems == [], "\n".join(map(str, problems[:40]))


def test_1099_a_second_install_does_not_inherit_the_first_playsets_lists(fixture_playset, tmp_path):
    """One process may install a conversion mod and then vanilla (setup window, play again, soak
    legs): the second install's session files are what a fresh process writes for it."""
    vanilla_tags = sorted(V.tags(Playset(FIX / "game", [])))
    modgen.write_playset_tags(tmp_path / "fresh", vanilla_tags)
    fresh = (diplo_live.strategy_text("GER"), projects_raids.pick_text((), {}, ("FRA", "SOV", "YUG")),
             modgen.default_tags())
    modgen.write_playset_tags(tmp_path / "kx", sorted(V.tags(fixture_playset)))
    faction_detail.bind_mod_dir(_generated(fixture_playset, tmp_path / "kx"))
    assert "YUG" not in modgen.default_tags()
    modgen.write_playset_tags(tmp_path / "vanilla", vanilla_tags)
    again = (diplo_live.strategy_text("GER"), projects_raids.pick_text((), {}, ("FRA", "SOV", "YUG")),
             modgen.default_tags())
    assert again == fresh
    # the committed files never depend on what this process installed last
    assert diplo_live.index_text() == (MOD / diplo_live.INDEX_PATH).read_text(encoding="utf-8")


@needs_game
def test_1099_vanilla_after_a_conversion_mod_is_byte_identical(tmp_path):
    kx_like = IdentifierIndex.build(Playset(GAME, [Mod.load(FIX / "mod")]))
    playset_static.write(tmp_path / "kx", kx_like)
    vanilla = IdentifierIndex.build(Playset(GAME, []))
    mod = tmp_path / "vanilla"
    playset_static.write(mod, vanilla)
    for rel, text in playset_static.texts(vanilla).items():
        assert (mod / rel).read_text(encoding="utf-8") == text, rel
        assert text == (MOD / rel).read_text(encoding="utf-8"), rel
    committed = (MOD / faction_detail.EFFECTS_FILE).read_text(encoding="utf-8")
    assert faction_detail.live_goals() == set(re.findall(r"^llm_bridge_add_(\w+) = \{", committed, re.M))


def test_1099_a_plans_diplomacy_steers_use_the_plans_own_playset(fixture_playset):
    """P9: the steer files written before the install set the process's tags named YUG in KX."""
    modgen.use_playset_tags(None)

    class Index:
        tags = sorted(V.tags(fixture_playset))

    text = diplo_live.files(Index(), "GER", {}, [])[diplo_live.strategy_file("GER")]
    assert " FRA " in text or "= FRA" in text
    assert "YUG" not in text and "RAJ" not in text


def test_1099_a_done_flag_inside_a_state_scope_is_set_on_root():
    """P9: set_country_flag in a state scope (a province building's order) is a script error."""
    from hoi4_harness.baked import _done_flag

    body = ('779 = { if = { limit = { is_owned_by = GER } add_building_construction = { type = bunker '
            'level = 1 province = 11516 instant_build = no } log = "LLMB|v5|click|q10882959e8" } }')
    out, _ = _done_flag(body, "llmb_plan_x_o1")
    assert "ROOT = { set_country_flag = llmb_plan_x_o1 } log" in out
    flat, _ = _done_flag('if = { limit = { has_political_power > 50 } add_ideas = x '
                         'log = "LLMB|v5|click|q1" }', "llmb_plan_y_o2")
    assert "set_country_flag = llmb_plan_y_o2 log" in flat and "ROOT = {" not in flat


def test_1099_politics_leaves_call_only_what_the_installed_file_defines(tmp_path):
    """P9: KX's politics file left llm_bridge_pl_doctrine_peoples_war out, but the leaf called it."""
    from hoi4_harness import politics_live as P

    rel = tmp_path / P.EFFECTS_FILE
    rel.parent.mkdir(parents=True)
    rel.write_text("llm_bridge_pl_doctrine_mass_assault = {\n}\n", encoding="utf-8")
    assert P.doctrine_effect("peoples_war") in P.shared_names()
    P.bind_mod_dir(tmp_path)
    assert P.shared_names() == {"llm_bridge_pl_doctrine_mass_assault"}
    with pytest.raises(ValueError):
        P._call(P.doctrine_effect("peoples_war"))


def test_1099_the_kick_check_names_a_game_rule_only_if_the_playset_has_it(fixture_playset):
    trig = faction_detail.mod_texts(FIX / "game", fixture_playset)[faction_detail.TRIGGERS_FILE]
    assert "has_game_rule = { rule = allow_kick_faction" not in trig


def test_1156_a_mods_own_faction_goals_and_rules_are_live(fixture_playset, tmp_path):
    """Audit: KaiserreduX's own goals (7) and rules (17) were plan-only, the live tables held only
    the 1.20 ids. The effects file now covers them, and the tables list them after the 1.20 rows."""
    files = faction_detail.mod_texts(FIX / "game", fixture_playset)
    eff = files[faction_detail.EFFECTS_FILE]
    assert "llm_bridge_add_faction_goal_RUS_restore_1925_borders = {" in eff
    assert "llm_bridge_rule_prefer_call_to_war_rule_any_country = {" in eff
    assert "has_faction_goal = faction_goal_RUS_restore_1925_borders" in files[faction_detail.TRIGGERS_FILE]
    (tmp_path / faction_detail.EFFECTS_FILE).parent.mkdir(parents=True)
    (tmp_path / faction_detail.EFFECTS_FILE).write_text(eff, encoding="utf-8")
    ops = {op.name: op for op in faction_detail.LIVE_OPS}
    vanilla_goals = ops["add_faction_goal"].args_schema["goal"]["enum"]
    assert vanilla_goals == list(faction_detail.GOALS_120)
    assert ops["set_faction_rule"].args_schema["rule"]["enum"] == list(faction_detail.RULES_120)
    faction_detail.bind_mod_dir(tmp_path)
    goals = ops["add_faction_goal"].args_schema["goal"]["enum"]
    assert goals[:len(vanilla_goals)] == vanilla_goals
    assert goals[len(vanilla_goals):] == ["faction_goal_RUS_restore_1925_borders"]
    rules = ops["set_faction_rule"].args_schema["rule"]["enum"]
    assert rules[len(faction_detail.RULES_120):] == ["call_to_war_rule_any_country",
                                                     "dismissal_rule_ideology_not_totalist"]
    assert ops["set_faction_rule"].args_schema["level"]["enum"] == list(faction_detail.RULE_LEVELS)
