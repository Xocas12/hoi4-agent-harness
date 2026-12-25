"""The own country's picture against the real screens (visibility audit 12-16, SOV 1940.1.1).

Each test fails on the code before the fix: opinions read the wrong way round with the AI's
attitude, no line for a land neighbour out of sight, "?" for any state off the border, cached
delivery paths sold as trade, requested factories read as running, and noise in the gaps.

The map is the 4x3 grid of orders_helpers (states are columns: 10, 11 Swedish; 12, 13 German in
1936). The save is written here in a 1.20 text save's layout.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import world as W
from hoi4_harness.observation import mechanics
from hoi4_harness.types import GameState
from orders_helpers import load_layer, write_grid_game


def _division(ident, province, template, org=50.0):
    return (f"\t\t\tdivision={{\n\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\tlocation={province}\n"
            f"\t\t\t\tdivision_template_id={{ id={template} type=52 }}\n"
            f"\t\t\t\torganisation={org}\n\t\t\t\tstrength=200\n\t\t\t}}\n")


def _relations(entries: dict[str, tuple[int, str]]) -> str:
    body = "".join(f"\t\t\t\t{tag}={{\n\t\t\t\t\tcached_sum={op}\n\t\t\t\t\tattitude=\"attitude_{att}\"\n"
                   f"\t\t\t\t}}\n" for tag, (op, att) in entries.items())
    return f"\t\tdiplomacy={{\n\t\t\tactive_relations={{\n{body}\t\t\t}}\n\t\t}}\n"


def _export(to: str, resource: str, amount: int, civ: int) -> str:
    return (f"\t\t\texport={{\n\t\t\t\tid={{ id=1 type=4713 }}\n\t\t\t\tcountry=\"{to}\"\n"
            f"\t\t\t\treceiver=\"{to}\"\n\t\t\t\tresource=\"{resource}\"\n\t\t\t\tdelivered={amount}\n"
            f"\t\t\t\tlended_cic={civ}\n\t\t\t}}\n")


SWE_PRODUCTION = (
    "\t\tproduction={\n"
    "\t\t\tmilitary_lines={\n\t\t\t\tid={ id=1 type=56 }\n\t\t\t\tactive_factories=2\n"
    "\t\t\t\trequested_factories=5\n\t\t\t\tspeed=4\n\t\t\t\tcost=1\n"
    "\t\t\t\tequipment_variant_index={ id=5 type=70 }\n"
    "\t\t\t\tfactory_efficiencies={\n\t\t\t\t\t40.0 60.0 10.0 10.0 10.0\n\t\t\t\t}\n\t\t\t}\n"
    "\t\t\tgeneral_lines={\n\t\t\t\tbuilding={\n\t\t\t\t\tid={ id=9 type=59 }\n\t\t\t\t\tproduced=5400\n"
    "\t\t\t\t\tactive_factories=15\n\t\t\t\t\tamount=2\n\t\t\t\t\tspeed=200\n\t\t\t\t\tcost=10800\n"
    "\t\t\t\t\tbuilding={\n\t\t\t\t\t\ttemplate=industrial_complex\n\t\t\t\t\t\tlocation=10\n"
    "\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n"
    "\t\t}\n")


def save_text(*, ger_owns=(12, 13), ger_units=True) -> str:
    owners = {10: "SWE", 11: "SWE", 12: "SWE", 13: "SWE"}
    owners.update({s: "GER" for s in ger_owns})
    states = "".join(f"\t{sid}={{\n\t\towner=\"{owner}\"\n\t}}\n" for sid, owner in owners.items())
    # SWE: divisions in 6 (state 11, on the border with 12) and 1 (state 10); GER far off in
    # state 13 (provinces 4, 8, 12): nothing of Germany's is in sight.
    swe_units = _division(1, 6, 1) + _division(2, 6, 1) + _division(3, 1, 1)
    ger = _division(10, 8, 2) + _division(11, 12, 2) if ger_units else ""
    swe = ("\tSWE={\n\t\tcapital=10\n\t\tstability=0.7\n\t\twar_support=0.35\n"
           "\t\tfuel_status={\n\t\t\tfuel=5000\n\t\t\tmax_fuel=5000\n\t\t\tfuel_gain=2\n\t\t}\n"
           + _relations({"GER": (-85, "allied"), "NOR": (60, "friendly")})
           + "\t\tresources={\n" + _export("GER", "steel", 16, 2) + _export("GER", "aluminium", 8, 1)
           + "\t\t\tdelivery_routes={\n" + "".join(
               f"\t\t\t\t{t}={{\n\t\t\t\t\ttype=1\n\t\t\t\t\tsender=\"SWE\"\n\t\t\t\t\treceiver=\"{t}\"\n"
               f"\t\t\t\t}}\n" for t in ("GER", "NOR", "ENG")) + "\t\t\t}\n\t\t}\n"
           + "\t\ttechnology={\n\t\t\tslots={\n\t\t\t\tradio={\n\t\t\t\t\tx=1\n\t\t\t\t}\n\t\t\t}\n"
           "\t\t\ttechnologies={\n\t\t\t\tradio={\n\t\t\t\t\tresearch_points=55\n\t\t\t\t}\n\t\t\t}\n\t\t}\n"
           "\t\tfocus={\n\t\t\tcurrent=SWE_rearm\n\t\t\tprogress=30\n\t\t}\n"
           + SWE_PRODUCTION
           + f"\t\tunits={{\n{swe_units}\t\t}}\n\t}}\n")
    ger_block = ("\tGER={\n" + _relations({"SWE": (-10, "hostile")})
                 + "\t\tresources={\n" + _export("SWE", "rubber", 8, 1) + "\t\t}\n"
                 + f"\t\tunits={{\n{ger}\t\t}}\n\t}}\n")
    nor_block = "\tNOR={\n" + _relations({"SWE": (40, "friendly")}) + "\t}\n"
    return (
        'HOI4txt\ndate="1940.1.1.12"\n'
        "equipments={\n\tinfantry_equipment_1={\n\t\tid={ id=5 type=70 }\n\t}\n}\n"
        f"states={{\n{states}}}\n"
        "division_templates={\n"
        + "".join(f'\tdivision_template={{\n\t\tid={{ id={i} type=52 }}\n\t\tname="{n}"\n'
                  f'\t\tcountry="{c}"\n\t}}\n'
                  for i, n, c in ((1, "Infantry", "SWE"), (2, "Infanterie", "GER")))
        + "}\ncountries={\n" + swe + ger_block + nor_block + "}\n")


@pytest.fixture
def game(tmp_path):
    return write_grid_game(tmp_path / "game")


@pytest.fixture
def grid(game):
    return load_layer(game)


def _index(game):
    focus = SimpleNamespace(cost=10)                    # 70 days
    ctx = SimpleNamespace(feature_gap=lambda key, tag: "",
                          _technologies=lambda playset: {"radio": {"research_cost": "1",
                                                                   "start_year": "1940"}})
    return SimpleNamespace(playset=SimpleNamespace(game_dir=game), states={}, _focus_raw={},
                           mod_context=lambda: ctx, focuses_for=lambda tag: {"SWE_rearm": focus})


def _pic(tmp_path, grid, intel=None, **kw):
    path = tmp_path / "save.hoi4"
    path.write_text(save_text(**kw), encoding="utf-8")
    world = W.read_world(path, "SWE", layer=grid, also=("GER",))
    return W.picture(world, "SWE", intel or {}, grid)


# --- gap 5: opinions ---------------------------------------------------------------------------


def test_gap5_a_countrys_page_gives_its_opinion_of_you_and_never_the_ai_attitude(tmp_path, grid, game):
    pic = _pic(tmp_path, grid)
    ger = W.query(pic, "diplomacy", "GER", _index(game), grid)
    # GER thinks -10 of SWE; -85 is SWE's own opinion of GER (and "allied" its AI's attitude)
    assert ger["opinion"] == {"their_opinion_of_you": -10, "your_opinion_of_them": -85}
    assert "attitude" not in json.dumps(ger) and "towards_you" not in ger
    mine = W.query(pic, "diplomacy", None, _index(game), grid)
    assert mine["opinions"]["GER"] == {"of_you": -10, "yours_of_them": -85}
    assert "attitude" not in json.dumps(mine)


def test_gap5_every_countrys_opinion_of_you_is_read_from_its_own_block(tmp_path):
    path = tmp_path / "save.hoi4"
    path.write_text(save_text(), encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    assert W.opinions_of(text, "SWE") == {"GER": -10, "NOR": 40}
    assert W.opinions_of(text, "GER") == {"SWE": -85, "NOR": 0}


# --- gap 6: land borders -------------------------------------------------------------------------


def test_gap6_a_land_neighbour_out_of_sight_gets_a_border_line_and_a_country_line(tmp_path, grid, game):
    pic = _pic(tmp_path, grid)
    assert "GER" not in pic.contact                       # nothing of Germany's in sight
    lines = W.brief_lines(pic, _index(game), grid, countries=0, always=("GER",))
    text = "\n".join(lines)
    border = next(line for line in lines if line.strip().startswith("GER ("))
    assert "at peace; the other player" in border
    # SWE's state 11 touches GER's 12; two SWE divisions stand in it; none of GER's in sight
    assert border.endswith(": state 12 | 1 states of yours touch; yours there 2, theirs in sight 0")
    assert "\n  GER: divisions" in text                   # the country line, with no contact at all


def test_gap6_foes_are_grouped_by_country(tmp_path):
    a = W.Division("1", "SWE", "Infantry", 6, state=11, terrain="plains")
    foes = [W.Division("7", "GER", "Infanterie", 7), W.Division("8", "GER", "Infanterie", 7),
            W.Division("9", "DEN", "Infantry", 7)]
    line = W._group_line(None, 11, [a], foes)
    assert line.endswith("| facing 2 GER (2 Infanterie), 1 DEN (1 Infantry)")


# --- gap 11: any state, a country that is gone ---------------------------------------------------


def test_gap11_any_state_shows_its_owner_from_the_save(tmp_path, grid, game):
    pic = _pic(tmp_path, grid)
    deep = W.query(pic, "state", "13", _index(game), grid)    # German, off the border, no units of ours
    assert deep["owner"] == "GER" and deep["held_by"] == "GER" and deep["terrain"] == "plains"
    home = W.query(pic, "state", "10", _index(game), grid)
    assert home["owner"] == "you" and home["held_by"] == "you"


def test_gap11_a_country_that_owns_nothing_says_so_and_who_holds_its_land(tmp_path, grid, game):
    pic = _pic(tmp_path, grid, ger_owns=(), ger_units=False)
    for view in ("country", "diplomacy"):
        out = W.query(pic, view, "GER", _index(game), grid)
        assert out["exists"] is False
        assert out["note"].startswith("GER no longer exists; its 1936 land is held by SWE: 2 state(s)")


def test_gap11_a_country_asked_by_name_is_found_and_never_called_gone(tmp_path, grid, game, monkeypatch):
    monkeypatch.setattr(W, "country_names", lambda index: {"GER": "Germany", "SWE": "Sweden"})
    pic = _pic(tmp_path, grid)
    by_name = W.query(pic, "diplomacy", "Germany", _index(game), grid)
    assert by_name.get("exists") is not False and by_name["tag"] == "GER"
    assert by_name["opinion"]["their_opinion_of_you"] == -10
    page = W.query(pic, "country", "germany", _index(game), grid)
    assert page.get("exists") is not False and page["tag"] == "GER"
    odd = W.query(pic, "country", "Narnia", _index(game), grid)
    assert "exists" not in odd and "three-letter tag" in odd["error"]


# --- gap 12: the economy screen --------------------------------------------------------------------


def test_gap12_trade_is_the_export_deals_both_ways_not_the_delivery_routes(tmp_path, grid, game):
    pic = _pic(tmp_path, grid)
    eco = W.query(pic, "economy", None, _index(game), grid)
    assert "trade_routes" not in eco
    assert eco["trade"]["exports"] == {"GER": "steel 16, aluminium 8 (3 civ)"}
    assert eco["trade"]["imports"] == {"GER": "rubber 8 (1 civ)"}
    assert eco["trade"]["civ_factories_from_buyers"] == 3
    keys = list(eco)
    assert keys.index("political_power") < keys.index("trade") < keys.index("stockpile")


def test_gap12_a_long_screen_is_cut_and_says_what_was_cut():
    data = {"view": "economy", "a": 1, "big": {f"k{i}": "x" * 50 for i in range(400)}}
    out = W._fit(data, 2000)
    assert len(json.dumps(out)) <= 2200 and "big" in out["trimmed"] and out["a"] == 1


# --- gap 13: production, construction, stability ---------------------------------------------------


def test_gap13_lines_show_running_of_requested_at_efficiency_and_the_queue(tmp_path, grid, game):
    pic = _pic(tmp_path, grid)
    text = "\n".join(W.brief_lines(pic, _index(game), grid))
    # #490: the gap is explained, not a bare "running 2 of 5"
    assert "all 2 military factories are assigned; the lines ask for 5, 3 more than you have" in text
    assert "infantry_equipment_1 2/5 @50%" in text
    assert "Construction: 1 projects on 15 civilian factories (industrial_complex x2 state 10 50%)" in text
    eco = W.query(pic, "economy", None, _index(game), grid)
    assert eco["production_lines"] == ["infantry_equipment_1 2/5 @50%"]
    assert eco["construction"] == ["industrial_complex x2 in state 10: 15 civ, 50%, 27d"]
    assert "base, before modifiers" in eco["stability_base"]


def test_gap13_the_top_bars_stability_replaces_the_base_when_the_mod_logged_it(tmp_path, grid, game):
    path = tmp_path / "saves"
    path.mkdir()
    (path / "a.hoi4").write_text(save_text(), encoding="utf-8")
    obs = W.WorldObserver("SWE", path, index=_index(game), layer=grid)
    live = GameState(country="SWE", date="1940-01-02", stability=0.789, war_support=0.715, telemetry_ticks=3)
    eco = obs.query(live, "economy", None)
    assert eco["stability"].startswith("78.9%") and "stability_base" not in eco
    bare = obs.query(GameState(country="SWE", date="1940-01-02"), "economy", None)
    assert "stability" not in bare and "base" in bare["stability_base"]


# --- gap 17: noise, fuel, days, intel ---------------------------------------------------------------


def test_gap17_a_gap_the_stock_covers_or_under_one_percent_is_no_gap():
    assert W.real_gap({"stock": 2442, "army": 99, "need": 100, "short": 1}) is False
    assert W.real_gap({"stock": 0, "army": 2990, "need": 3000, "short": 10}) is False
    assert W.real_gap({"stock": 0, "army": 3000, "need": 3716, "short": 716}) is True
    observed = SimpleNamespace(equipment={"support_equipment": {"stock": 2442, "army": 99, "need": 100},
                                          "light_tank": {"stock": 0, "army": 3000, "need": 3716}})
    assert [g[0] for g in mechanics.deficits(observed)] == ["light_tank"]


def test_gap17_fuel_full_and_no_save_gain_or_cost(tmp_path, grid, game):
    eco = W.query(_pic(tmp_path, grid), "economy", None, _index(game), grid)
    assert eco["fuel"] == {"stock": 5000, "max": 5000, "state": "full"}


def test_gap17_research_and_focus_days_left(tmp_path, grid, game):
    research = W.query(_pic(tmp_path, grid), "research", None, _index(game), grid)
    radio = research["researching"][0]
    assert radio["technology"] == "radio" and radio["done"] == "50%"     # 55 of 1 x 110
    assert radio["days_left_at_base_speed"] == 55
    assert research["focus_days_total"] == 70 and research["focus_days_left"] == 40


def test_gap17_an_intel_range_never_goes_below_what_is_in_sight():
    assert W.at_least("0-32", 11) == "11-32"
    assert W.at_least("~3", 5) == "~5"
    assert W.at_least("4-9", 2) == "4-9"
    assert W.at_least("unknown", 3) == "unknown"
