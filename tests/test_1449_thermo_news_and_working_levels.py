"""#1449: a thermonuclear drop reads as one (its kind, its effect range, the bombs-left count named
by kind), and the construction view and the industry brief line show working levels next to built
levels where a bombed state's buildings stand but do not work (EDIT-B2: state 790 after USA's
thermonuclear strike kept arms_factory level 4 with healthy_levels 0)."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import industry_save, nuclear, production
from hoi4_harness import perception as P
from hoi4_harness.world_news import parse
from test_production import SAVE, _ctx, game  # noqa: F401 - the fixture

ON_ACTIONS = Path(__file__).parent.parent / "mod" / "llm_bridge" / "common" / "on_actions"

# The EDIT-B2 line (game.log 1945.06.16.16) as the new mod writes it: nk=2 for thermonuclear.
LINE = ("[x][1945.6.16.16]: LLMB|v5|evt|tag=USA|other=SPR|owner=SPR|kind=36|state=790"
        "|detail=Asturias|left=2")
THERMO = LINE + "|nk=2"
FISSION = LINE + "|nk=1"


def _block(text: str, hook: str) -> str:
    return text.split(f"\t{hook} = {{")[1].split("\n\t}")[0]


def test_1449_the_mod_line_carries_the_bomb_kind():
    block = _block((ON_ACTIONS / "llm_bridge_on_actions.txt").read_text(encoding="utf-8"),
                   "on_nuke_drop")
    line = re.search(r'log = "(LLMB\|v5\|evt\|[^"]*)"', block).group(1)
    assert line.endswith("|nk=[?llmb_nk_kind]")
    # thermonuclear: the raid's fallout_thermonuclear, with the fission fallout it removes absent
    assert "has_dynamic_modifier = { modifier = fallout_thermonuclear }" in block
    assert "NOT = { has_dynamic_modifier = { modifier = fallout_atomic } }" in block
    assert "set_temp_variable = { llmb_nk_kind = 2 }" in block


def test_1449_the_dropper_is_told_it_was_thermonuclear_with_its_range_and_both_kinds():
    text = parse(THERMO, "USA")[0].text
    assert text.startswith("you dropped a thermonuclear bomb on Asturias (state 790), SPR's")
    assert "you have 2 atomic (fission) bombs left" in text
    assert "thermonuclear bombs are counted in view=nukes" in text
    assert "60-90%" in text and "10-90%" not in text


def test_1449_the_country_hit_is_told_it_was_thermonuclear():
    text = parse(THERMO, "SPR")[0].text
    assert text.startswith("USA dropped a thermonuclear bomb on Asturias (state 790), yours")
    assert "60-90%" in text and "10-90%" not in text and "left" not in text
    p = P.Perception(None, "SPR")
    p.feed([THERMO])
    full = p.take()[0].text
    assert "thermonuclear bomb" in full and "730 days" in full and "-75%" in full


def test_1449_a_fission_drop_reads_as_before():
    for me in ("USA", "SPR", "ITA"):
        assert parse(FISSION, me)[0].text == parse(LINE, me)[0].text
    text = parse(FISSION, "USA")[0].text
    assert "nuclear bomb on Asturias" in text and "you have 2 bombs left" in text
    assert "10-90%" in text and not nuclear.from_fields({"kind": "36", "tag": "USA", "nk": "1"}).thermo


HEAD = "\t\t\tindustrial_complex={\n\t\t\t\tlevel=2\n"
DAMAGED = HEAD + "\t\t\t\tpartial_health=0.25\n\t\t\t\thealthy_levels=0\n"
WHOLE = HEAD + "\t\t\t\tpartial_health=0\n\t\t\t\thealthy_levels=2\n"


def _with(game, block):  # noqa: F811
    assert SAVE.count(HEAD) == 1
    game.save.write_text(SAVE.replace(HEAD, block), encoding="utf-8")
    industry_save._CACHE.clear()


def test_1449_the_construction_view_shows_working_next_to_built_levels(game):  # noqa: F811
    _with(game, DAMAGED)
    out = production.construction_view(_ctx(game), None)
    moskva = next(s for s in out["states"] if s.startswith("1 Moskva"))
    assert "civ 2 (0 working)" in moskva and "mil 1," in moskva
    assert out["factories_in_states_you_control"]["civilian"] == 2
    assert out["of_them_damaged_not_working"] == {"civilian": 2}
    one = production.construction_view(_ctx(game), "1")
    assert one["buildings"]["industrial_complex"] == "2/20, 0 working"
    assert one["buildings"]["arms_factory"] == "1/20"
    assert one["damaged"] == {"industrial_complex": "2 of 2 not working, next level 25% repaired"}
    assert "repair" in one["damaged_note"] and "75%" in one["damaged_note"]


def test_1449_the_industry_brief_line_counts_the_damaged(game):  # noqa: F811
    _with(game, DAMAGED)
    assert production.industry_line(_ctx(game))[0].startswith(
        "- industry: 2 (2 damaged, not working) civilian, 1 military factories, 0 dockyards")


def test_1449_whole_buildings_read_as_before(game):  # noqa: F811
    _with(game, WHOLE)
    out = production.construction_view(_ctx(game), None)
    assert "working" not in " ".join(out["states"]) and "of_them_damaged_not_working" not in out
    one = production.construction_view(_ctx(game), "1")
    assert one["buildings"]["industrial_complex"] == "2/20" and "damaged" not in one
    assert production.industry_line(_ctx(game))[0].startswith("- industry: 2 civilian, 1 military")
