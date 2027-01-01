"""#1551: an officer corps spirit the picks view offers can be taken (take_spirit), from the plan
and live, with its own conditions and the screen's experience price; the orders that cannot take
one say which does. In the recorded full game FRA and ENG tried hire_advisor on three spirits."""

from __future__ import annotations

import inspect

import pytest

from hoi4_harness import baked_effects, live_routes, mb_ops, picks
from hoi4_harness import politics_live as P
from hoi4_harness.adapters import console
from test_416_politics_live import MOD, needs_game
from test_416_politics_live import ger as ger  # noqa: F401 - the fixture
from test_851_picks import FILES, index  # noqa: F401 - the fixture

SECOND = """ideas = {
\tacademy_spirit = {
\t\tquick_march_spirit = {
\t\t\tledger = army
\t\t\tmodifier = { army_speed_factor = 0.05 }
\t\t}
\t}
}
"""


def test_1551_the_order_takes_the_spirit_with_its_conditions_price_and_slot(index, tmp_path):  # noqa: F811
    (tmp_path / "game" / "common" / "ideas" / "more_spirits.txt").write_text(SECOND, encoding="utf-8")
    assert "common/ideas/army_spirits.txt" in FILES
    known = baked_effects.spirit_list(index)
    assert {"bold_attack_spirit", "quick_march_spirit"} <= set(known)
    before, guard, body = baked_effects.spirit_parts("bold_attack_spirit", known)
    assert "set_temp_variable = { llmb_sp_c = 20 }" in before
    assert "modifier@academy_spirit_cost_factor" in before
    assert "modifier@army_spirit_category_type_cost_factor" in before
    assert "NOT = { has_idea = bold_attack_spirit }" in guard and "swe_has_academy = yes" in guard
    assert "has_army_experience > llmb_sp_n" in guard
    assert "remove_ideas = quick_march_spirit" in body and "add_ideas = bold_attack_spirit" in body
    assert "army_experience = llmb_sp_c" in body
    text = "\n".join(baked_effects.compile_order("take_spirit", {"spirit": "bold_attack_spirit"},
                                                 "SWE", index=index))
    assert before in text and guard in text and body in text
    with pytest.raises(baked_effects.OrderError, match="no officer corps spirit"):
        baked_effects.compile_order("take_spirit", {"spirit": "war_economy"}, "SWE", index=index)


def test_1551_another_order_given_a_spirit_says_which_order_takes_it(index):  # noqa: F811
    assert "take_spirit (spirit=bold_attack_spirit)" in console._spirit_hint(index, "bold_attack_spirit")
    assert console._spirit_hint(index, "SWE_per_edvin_skold") is None
    assert "take_spirit a spirit" in inspect.getsource(picks.view)


def test_1551_the_order_is_live_and_the_committed_mod_has_every_vanilla_spirit():
    live_routes.refresh()
    try:
        assert live_routes.route("take_spirit") == live_routes.Live("politics_live.take_spirit")
    finally:
        live_routes.refresh()
    names = P.shared_names()
    for ident in ("flexible_contracts_spirit", "naval_refit_yards_spirit", "continuous_strike_spirit"):
        assert P.spirit_effect(ident) in names, ident
    assert (MOD / P.EFFECTS_FILE).exists()


@needs_game
def test_1551_a_live_post_takes_charges_and_refuses(ger, tmp_path):  # noqa: F811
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
    vm = game.vm.countries["GER"]

    def post(spirit):
        return s.deliver_order("GER", {"name": "take_spirit", "arguments": {"spirit": spirit}}).ok

    assert post("flexible_contracts_spirit") == 2                   # no navy experience
    vm.xp["navy"] = 40
    assert post("flexible_contracts_spirit") == 1
    assert "flexible_contracts_spirit" in vm.ideas and vm.xp["navy"] == 5
    assert post("flexible_contracts_spirit") == 2                   # held already
    vm.xp["navy"] = 35                                              # exactly enough
    assert post("naval_refit_yards_spirit") == 2                    # its doctrine condition
    vm.doctrines.add("new_fleet_in_being")
    assert post("naval_refit_yards_spirit") == 1
    assert "naval_refit_yards_spirit" in vm.ideas and "flexible_contracts_spirit" not in vm.ideas
    assert vm.xp["navy"] == 0
    assert game.vm.unknown == []
